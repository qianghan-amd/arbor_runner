#!/bin/bash
# One PR-test cell, end to end, on the Slurm node that runs it (docs/design.md sections 5-7). Deterministic: every
# parameter comes from <cell_dir>/cell.env and <cell_dir>/arbor_config.json, both rendered from the baseline record by
# scripts/submit_ab_test.py. Nothing runs on the login node; nothing here asks a person anything.
#
# usage (from the sbatch script): bash runner.sh <cell_dir>
# modes:  smoke = fetch, prepare, smoke (600 s AgentX + 200 GSM8K questions)
#         full  = fetch, prepare, before, campaign, after (3600 s AgentX + full GSM8K each side)
# state:  <cell_dir>/state holds the phase running now, `done`, or `failed:<phase>`; <cell_dir>/phases/<p>.{start,done}
#         mark each phase. A restarted job (requeued after preemption, or re-submitted) resumes a cell that broke in
#         or after its campaign from Arbor's checkpoint, else it starts over (resume_or_start_over below).
# output: <cell_dir>/<phase>/{agg.json, bench_output.json, acceptance.json, gsm8k.log, phase.json, launch.json, ...}
#
# Sources (each step's proven original): skills/legacy/arbor-ci-campaign-setup/templates/{dl,prepare,ab,campaign}.sh and their
# filled versions for dsv41f-c1-p90-sa2 / musespark-c16-ab (evidence/2026-11-19_0830_launch). Fixes over those: GSM8K
# with no result is fatal; the after-launch is Arbor's own live launch (serve_cmd.py), not a hand patch; no HF token in
# any container; corpus offline-load is a hard gate; arbor check runs first with the same flags as arbor run.
#
# The container is removed when the job exits, so a job that dies between `campaign` and `after` loses the kept tree
# inside it: that is one reason a restart starts over.
set -uo pipefail
CELL_DIR=${1:?usage: runner.sh <cell_dir>}
. "$CELL_DIR/cell.env"
LOGS=$CELL_DIR/logs; mkdir -p "$LOGS" "$CELL_DIR/phases"
# every error message goes where the job's output goes: a scheduler may send stderr elsewhere (Spur wrote it to
# $HOME/spur-<job>.out, so smoke job 299452's real error was not in the run's logs)
exec 2>&1
NL=$NL_ROOT; HUB=$NL/hf-hub
ARBOR=$CELL_DIR/arbor; INFX=$CELL_DIR/infx; VENV=$CELL_DIR/.venv; PY=$VENV/bin/python
PHASE=start; SERVER_UP=0
# the CI harness's synthetic acceptance env (InferenceX infx/srt_slurm/synthetic_acceptance.py SGLANG_VARIABLES)
SIMULATE_KEYS="SGLANG_SIMULATE_ACC_LEN SGLANG_SIMULATE_ACC_METHOD SGLANG_SIMULATE_ACC_TOKEN_MODE"
# caches on node-local disk, never in $HOME (meta64's homes are 100 GB and some are full; 2026-11-21)
export PIP_CACHE_DIR=$NL/pip-cache UV_CACHE_DIR=$NL/uv-cache UV_PYTHON_INSTALL_DIR=$NL/uv-python

# Every log line goes to node-local disk first, then to the cell dir on shared storage: job 302466 (#74) left no
# FATAL or trap line on /shared_nfs, likely because the node's writes there had stopped; the node-local copy does not
# depend on shared storage. NL_LOG also gets `arbor run`'s return code (arbor_rc).
NL_LOG=$NL/runlogs/$(basename "$(dirname "$CELL_DIR")")_$(basename "$CELL_DIR"); mkdir -p "$NL_LOG"
log() {
    local line; line="[runner] $(date -u +%FT%TZ) $*"
    echo "$line" >> "$NL_LOG/runner.log"
    echo "$line" | tee -a "$LOGS/runner.log"
}
# fatal_class <message>: prints "<class> <why>" for a FATAL, read by resume_or_start_over (Qiang 2026-12-05: a FATAL in
# a campaign resumes only when it is infrastructure, every other FATAL starts over). infra: the docker daemon does not
# answer; our container is gone in a phase that needs it (c6, 2026-12-04: another session's step removed it, Arbor
# could not measure, then `docker restart` failed); or the message or the last runner.log lines carry a docker/daemon
# error or a host that cannot be reached. A node that goes down leaves no FATAL at all (the job dies with it): its state
# stays the phase, which resumes as before. Anything else: other.
fatal_class() {
    docker info >/dev/null 2>&1 || { echo "infra the docker daemon does not answer"; return 0; }
    case "$PHASE" in
        start|restart|fetch|prepare) ;;
        *) if [ -n "${CONTAINER:-}" ] && ! docker container inspect "$CONTAINER" >/dev/null 2>&1; then
               echo "infra container $CONTAINER is gone"; return 0
           fi ;;
    esac
    local hit
    hit=$( { echo "$*"; tail -n 20 "$LOGS/runner.log" 2>/dev/null; } | grep -aiE 'No such container|Cannot connect to the Docker daemon|Error response from daemon|docker restart .* failed|No route to host|Network is unreachable|Host is unreachable|Could not resolve host' | tail -1 | cut -c1-200)
    [ -n "$hit" ] && { echo "infra $hit"; return 0; }
    echo "other $*"
}
die() {
    log "FATAL ($PHASE): $*"
    local c why; c=$(fatal_class "$*"); why=${c#* }
    why=$(printf '%s' "$why" | tr -d '\000-\037' | sed 's/\\/\\\\/g; s/"/\\"/g')
    printf '{"phase": "%s", "class": "%s", "why": "%s", "at": "%s"}\n' "$PHASE" "${c%% *}" "$why" "$(date -u +%FT%TZ)" \
        > "$CELL_DIR/fatal.json"
    log "FATAL class: ${c%% *} ($why)"
    echo "failed:$PHASE" > "$CELL_DIR/state"; exit 1
}
in_c() { docker exec "$CONTAINER" bash -c "$1"; }
# retry <tries> <command...>: for network steps (image pull, downloads, pip). A transient registry/CDN error must not
# end a multi-hour job (smoke job 299452: Docker Hub CDN "504 Gateway Time-out" on the first try). Backoff 30 s, 60 s, ...
retry() {
    local max=$1 n=1; shift
    until "$@"; do
        [ "$n" -ge "$max" ] && { log "gave up after $n tries: $*"; return 1; }
        log "try $n/$max failed, retrying in $((30 * n)) s: $*"; sleep $((30 * n)); n=$((n + 1))
    done
}

cleanup() {
    # 143 = ended by SIGTERM: cancel_run stops the runner that way (the scheduler then records the job FAILED, rc 143;
    # Crusoe 313303, 2026-11-26), so the state says it was cancelled, and poll_status reports CANCELLED
    [ "$?" = 143 ] && { echo cancelled > "$CELL_DIR/state"; log "cancelled (SIGTERM) in $PHASE"; }
    [ "$SERVER_UP" = 1 ] && stop_server
    # our container only (by its unique name); other users' containers are never touched
    docker rm -f "$CONTAINER" >/dev/null 2>&1 && log "container $CONTAINER removed"
    kill "$BEAT_PID" 2>/dev/null
}
trap cleanup EXIT

# Dead-man switch. A Slurm KILL skips the EXIT trap: P6 rerun job 300404 was preempted (burst, PreemptMode cancel),
# Arbor exited on TERM, then signal 9 came before the trap logged anything, so the container may have outlived the job
# on a node now in another user's job. This loop is in the job (it dies with it); the container's main process
# (docker run below) exits once the beat is 120 s old, which stops everything in it, a server included.
ALIVE=$NL/alive/$CONTAINER; mkdir -p "$ALIVE" && touch "$ALIVE/beat"
( while :; do touch "$ALIVE/beat"; sleep 20; done ) &
BEAT_PID=$!

run_phase() {   # run_phase <name> <function> [args...]: skipped when already done
    PHASE=$1; shift
    if [ -f "$CELL_DIR/phases/$PHASE.done" ]; then log "$PHASE: done earlier, skipped"; return 0; fi
    echo "$PHASE" > "$CELL_DIR/state"; date -u +%FT%TZ > "$CELL_DIR/phases/$PHASE.start"
    log "$PHASE: start on $(hostname -s) job=${SLURM_JOB_ID:-none}"
    "$@" || die "phase returned non-zero"
    date -u +%FT%TZ > "$CELL_DIR/phases/$PHASE.done"; log "$PHASE: done"
}

# A restart of an unfinished cell. meta64 preempts by QOS with PreemptMode=REQUEUE (job 147783, 2026-11-23: preempted
# in `after`, requeued on two other nodes; `prepare` was skipped as done, so its container did not exist there). The
# container, and the campaign's kept tree in it, is gone; the node-local cache may be on another node.
# Resume (Qiang 2026-12-03, plan reports/2026-12-03_arbor_ci_campaign_resume_plan.md): a cell that broke in its campaign
# or after it, with an Arbor checkpoint on shared storage, keeps its Arbor session, its Arbor checkout and the other
# trees' saved diffs; the node work (fetch, prepare) and the broken phase run again; campaign() restores the checkpoint
# into the new container and Arbor continues the session. Request `resume` (cell.env RESUME): any (default: on this
# job's node; on another node the BEFORE is measured again there and the cell is marked "crossed nodes", since the
# campaign's bars were measured on the first), same_node (resume only on the same node, else start over), never.
# A cell whose campaign ended in a runner FATAL (state failed:campaign) resumes only when fatal.json says the class is
# infra (fatal_class; Qiang 2026-12-05). Any other FATAL, or one with no fatal.json (written before this rule), starts over.
# Anything else, or no checkpoint: start over, as before: the attempt goes to attempts/<n>/. MAX_ATTEMPTS bounds both.
ATTEMPT_PATHS="phases before after smoke bench sessions agent_home arbor kept_trees campaign_check.json campaign_exit.json fatal.json logs/campaign.log"
resume_or_start_over() {
    PHASE=restart
    ls "$CELL_DIR/phases"/*.start >/dev/null 2>&1 || return 0          # first attempt
    [ "$(cat "$CELL_DIR/state" 2>/dev/null)" = done ] && return 0
    local n=1 p; while [ -e "$CELL_DIR/attempts/$n" ]; do n=$((n + 1)); done
    local was now broken why=""
    was=$(grep -o 'start on [^ ]*' "$LOGS/runner.log" 2>/dev/null | tail -1 | cut -d' ' -f3); now=$(hostname -s)
    broken=$(cat "$CELL_DIR/state" 2>/dev/null)
    [ "$n" -ge "${MAX_ATTEMPTS:-3}" ] && die "attempt $((n + 1)) of at most ${MAX_ATTEMPTS:-3} (preempted or restarted each time): giving up"
    case "${RESUME:-any}" in
        never) why="request resume: never" ;;
        any|same_node) ;;
        *) why="unknown resume '${RESUME}'" ;;
    esac
    [ -n "$why" ] || [ -f "$CELL_DIR/sessions/full/checkpoints/LATEST" ] || why="no Arbor checkpoint"
    local fclass fwhy
    fclass=$(sed -n 's/.*"class": *"\([^"]*\)".*/\1/p' "$CELL_DIR/fatal.json" 2>/dev/null | head -1)
    fwhy=$(sed -n 's/.*"why": *"\(.*\)", "at".*/\1/p' "$CELL_DIR/fatal.json" 2>/dev/null | head -1)
    [ -n "$why" ] || case "$broken" in
        campaign|restore|after) ;;
        failed:campaign) [ "$fclass" = infra ] \
            || why="its campaign ended in a FATAL that is not infrastructure (${fclass:-no class}: ${fwhy:-no fatal.json})" ;;
        *) why="it stopped in '$broken', not in or after its campaign" ;;
    esac
    [ -n "$why" ] || [ "${RESUME:-any}" != same_node ] || [ "$was" = "$now" ] || why="resume same_node: this job is on $now, the cell was on ${was:-?}"
    mkdir -p "$CELL_DIR/attempts/$n/logs"
    if [ -n "$why" ]; then
        for p in $ATTEMPT_PATHS; do [ -e "$CELL_DIR/$p" ] && mv "$CELL_DIR/$p" "$CELL_DIR/attempts/$n/$p"; done
        mkdir -p "$CELL_DIR/phases"
        log "restart (job ${SLURM_JOB_ID:-none}, restart count ${SLURM_RESTART_COUNT:-?}): attempt $n (on ${was:-?}, stopped" \
            "in $broken) moved to attempts/$n/; starting over on $now ($why)"
        return 0
    fi
    # resume: the node work and the broken phase run again; the session, the Arbor checkout and kept_trees stay
    local crossed=false; [ "$was" = "$now" ] || crossed=true
    mkdir -p "$CELL_DIR/attempts/$n/phases"
    RESUME_AFTER=; [ -f "$CELL_DIR/phases/campaign.done" ] && RESUME_AFTER=1     # the campaign ended in an earlier job
    for p in fetch prepare restore after; do
        for f in "$CELL_DIR/phases/$p".*; do [ -e "$f" ] && mv "$f" "$CELL_DIR/attempts/$n/phases/"; done
    done
    [ -f "$CELL_DIR/phases/campaign.done" ] || { [ -e "$CELL_DIR/phases/campaign.start" ] && mv "$CELL_DIR/phases/campaign.start" "$CELL_DIR/attempts/$n/phases/"; }
    [ -e "$CELL_DIR/after" ] && mv "$CELL_DIR/after" "$CELL_DIR/attempts/$n/after"
    [ -e "$CELL_DIR/campaign_check.json" ] && mv "$CELL_DIR/campaign_check.json" "$CELL_DIR/attempts/$n/"
    [ -e "$CELL_DIR/fatal.json" ] && mv "$CELL_DIR/fatal.json" "$CELL_DIR/attempts/$n/" \
        && log "resume: the FATAL was infrastructure ($fwhy)"
    [ -e "$LOGS/campaign.log" ] && mv "$LOGS/campaign.log" "$CELL_DIR/attempts/$n/logs/campaign.log"
    if [ "$crossed" = true ]; then   # the BEFORE is measured again on this node (before/after stay one node's pair)
        for p in before smoke bench; do
            [ -e "$CELL_DIR/$p" ] && mv "$CELL_DIR/$p" "$CELL_DIR/attempts/$n/$p"
            for f in "$CELL_DIR/phases/$p".*; do [ -e "$f" ] && mv "$f" "$CELL_DIR/attempts/$n/phases/"; done
        done
    fi
    local hb; hb=$(sed -n 's/.*"ts": *"\([^"]*\)".*/\1/p' "$CELL_DIR/sessions/full/heartbeat.json" 2>/dev/null | head -1)
    printf '{"attempt": %s, "from_node": "%s", "to_node": "%s", "crossed_nodes": %s, "broken_phase": "%s",\n "checkpoint": "%s", "last_heartbeat": "%s", "resumed_at": "%s", "job": "%s", "resume": "%s", "resume_time": "%s"}\n' \
        "$n" "${was:-?}" "$now" "$crossed" "$broken" "$(cat "$CELL_DIR/sessions/full/checkpoints/LATEST")" "${hb:-?}" \
        "$(date -u +%FT%TZ)" "${SLURM_JOB_ID:-none}" "${RESUME:-any}" "${RESUME_TIME:-wall}" > "$CELL_DIR/attempts/$n/resume.json"
    RESUMED=$n
    log "resume (job ${SLURM_JOB_ID:-none}): attempt $n stopped in $broken on ${was:-?}; resuming on $now from Arbor" \
        "checkpoint $(cat "$CELL_DIR/sessions/full/checkpoints/LATEST")$([ "$crossed" = true ] && echo "; crossed nodes: the BEFORE is measured again here")" \
        "(attempts/$n/resume.json)"
}
RESUMED=; RESUME_AFTER=
resume_or_start_over
log "node-local copy of this log: $NL_LOG on $(hostname -s)"

# ---- fetch: pinned model / draft / corpus into node-local NVMe ----------------------------------------------------------
fetch_once() {   # one attempt; fetch.py skips what is already pinned and complete, so a retry resumes
    # options first, then the items; the served model is the first `model` item
    local items=(--provenance "$CELL_DIR/weights.json" --min-free-gb "${NL_MIN_FREE_GB:-}" --max-cache-gb "${NL_MAX_CACHE_GB:-}")
    # WEIGHTS_PATH (request `weights_path`): pre-downloaded weights, checked against the pin and linked, not downloaded
    [ -n "${WEIGHTS_PATH:-}" ] && items+=(--user-model "$WEIGHTS_PATH")
    items+=("$MODEL_ID:$MODEL_REV:model" "$CORPUS_ID:$CORPUS_REV:dataset")
    [ -n "$DRAFT_ID" ] && items+=("$DRAFT_ID:$DRAFT_REV:model")
    # the token, if this user has one, stays in this one process's environment on the host
    local tok=; [ -f ~/.cache/huggingface/token ] && tok=$(cat ~/.cache/huggingface/token)
    if [ -n "$tok" ]; then   # an env assignment, not an argument: it never shows in `ps`
        HF_TOKEN="$tok" "$NL/dlvenv/bin/python" "$CELL_DIR/fetch.py" "$HUB" "${SHARED_HUB:--}" "${items[@]}" 2>&1 | tee -a "$LOGS/fetch.log"
    else
        "$NL/dlvenv/bin/python" "$CELL_DIR/fetch.py" "$HUB" "${SHARED_HUB:--}" "${items[@]}" 2>&1 | tee -a "$LOGS/fetch.log"
    fi
    return "${PIPESTATUS[0]}"
}

# host_python: prints a python >= 3.10 that can make a venv, for the host-side venvs (Arbor and claude-agent-sdk,
# fetch.py). Most Crusoe nodes have one; meta64's have 3.9 (probe job 146738, 2026-11-21), and Crusoe v3-179's python3
# has no ensurepip (python3.12-venv missing; jobs 308137, 313035: fetch failed at once): then uv brings 3.12 onto
# node-local disk.
host_python() {
    if python3 -c 'import sys, ensurepip; sys.exit(sys.version_info < (3, 10))' 2>/dev/null; then command -v python3; return 0; fi
    mkdir -p "$NL" || return 1
    if [ ! -x "$NL/uv/uv" ]; then
        retry 3 bash -c "curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR='$NL/uv' UV_NO_MODIFY_PATH=1 sh" \
            >> "$LOGS/uv_install.log" 2>&1 || { log "uv install failed (see logs/uv_install.log)"; return 1; }
    fi
    retry 3 "$NL/uv/uv" python install 3.12 >> "$LOGS/uv_install.log" 2>&1 \
        || { log "uv python install 3.12 failed (see logs/uv_install.log)"; return 1; }
    "$NL/uv/uv" python find 3.12
}

fetch() {
    # a node without a working docker cannot run the cell: say so before any download (Crusoe v3-179, job 313218,
    # 2026-11-26: fetch done, then prepare found "no working docker daemon")
    docker info >/dev/null 2>&1 || { log "no working docker daemon on $(hostname -s): resubmit with exclude_nodes"; return 1; }
    mkdir -p "$NL" || return 1
    # .ok is written last: a venv a failed build left (v3-179: `python3 -m venv` made bin/python, then ensurepip failed;
    # job 313074 reused it and had no huggingface_hub) is rebuilt
    if [ ! -f "$NL/dlvenv/.ok" ]; then
        local hp; hp=$(host_python) || return 1
        rm -rf "$NL/dlvenv"
        "$hp" -m venv "$NL/dlvenv" && retry 3 "$NL/dlvenv/bin/pip" -q install 'huggingface_hub==2.4.0' \
            && touch "$NL/dlvenv/.ok" || return 1
    fi
    # rc 3 = not enough room on the node (fetch.py make_room): final, a retry cannot change it (meta64 Kimi K3 1.57 TB)
    fetch_once; local rc=$?
    [ "$rc" = 3 ] && { log "fetch: not enough room on this node (logs/fetch.log): not retried"; return 1; }
    [ "$rc" = 0 ] || retry 2 fetch_once || return 1
    [ -s "$CELL_DIR/weights.json" ] || { log "fetch wrote no weights.json (provenance of the served weights)"; return 1; }
    log "weights: $(tr -d '\n' < "$CELL_DIR/weights.json" | cut -c1-200)"
}

# archive_tree <repo> <commit> <dest>: the commit's files, plus every submodule at the commit its gitlink records,
# recursively. `git archive` alone leaves submodules empty: InferenceX's utils/aiperf is one, and aiperf's install then
# fails ("does not appear to be a Python project"; smoke job 299333, 2026-11-19). REQUIRED_SUBMODULES must be there;
# any other one (newer InferenceX adds inferencex-e2e/utils/srt-slurm, the CI's own launcher, and
# pretraining/torchtitan; CI run 44689368479) is extracted when the clone has it and skipped otherwise.
REQUIRED_SUBMODULES=" utils/aiperf "
archive_tree() {
    local repo=$1 sha=$2 dest=$3 mode type gsha path
    mkdir -p "$dest" && git -C "$repo" archive "$sha" | tar -x -C "$dest" || return 1
    while read -r mode type gsha path; do
        [ "$type" = commit ] || continue
        if ! git -C "$repo/$path" cat-file -e "$gsha^{commit}" 2>/dev/null; then
            case "$REQUIRED_SUBMODULES" in *" $path "*)
                log "submodule $path @ $gsha is not available in $repo/$path (git submodule update there)"; return 1 ;;
            esac
            log "submodule $path @ ${gsha:0:10} not in the clone: skipped (not needed to run AgentX)"; continue
        fi
        archive_tree "$repo/$path" "$gsha" "$dest/$path" || return 1
        log "submodule $path @ ${gsha:0:10} extracted"
    done < <(git -C "$repo" ls-tree -r "$sha")
}

# ---- prepare: image, Arbor tree, InferenceX client, venv, container, framework tree, aiperf, corpus gate ----------------
prepare() {
    docker info >/dev/null 2>&1 || { log "no working docker daemon"; return 1; }
    # A measurement needs a clean node: a foreign server competes for CPU, memory bandwidth and network even on GPUs
    # we do not use. Other users' containers are listed, never touched (smoke job 299476 met a leftover vLLM server
    # of another user on an exclusive node: resubmit with the request's exclude_nodes).
    local c; while read -r c; do [ -n "$c" ] && log "other container on this node (not ours, not touched): $c"; done \
        < <(docker ps --format '{{.Names}} {{.Image}}' | grep -v "^$CONTAINER ")
    local vram; vram=$(rocm-smi --showmemuse 2>/dev/null | awk '/VRAM%/ {print $NF}' | sort -n | tail -1)
    log "highest GPU VRAM% before start: ${vram:-?}"
    if [ "${vram:-0}" -gt 1 ]; then
        log "per GPU: $(rocm-smi --showmemuse 2>/dev/null | awk '/VRAM%/ {printf "%s=%s%% ", $1, $NF}')"
        log "node $(hostname -s) is not clean (a GPU is in use): resubmit with exclude_nodes: [$(hostname -s)]"
        return 1
    fi

    local repo=${IMAGE_TAG%:*}
    mkdir -p "$CELL_DIR/.docker_anon"   # anonymous pulls: no registry credential of anyone's is used
    if [ -n "$IMAGE_DIGEST" ]; then
        docker image inspect "$repo@$IMAGE_DIGEST" >/dev/null 2>&1 || \
            retry 3 env DOCKER_CONFIG="$CELL_DIR/.docker_anon" docker pull -q "$repo@$IMAGE_DIGEST" || { log "image pull"; return 1; }
        docker tag "$repo@$IMAGE_DIGEST" "$IMAGE_TAG" || return 1
        docker image inspect --format '{{join .RepoDigests " "}}' "$IMAGE_TAG" | grep -q "$IMAGE_DIGEST" \
            || { log "image digest mismatch"; return 1; }
    else
        retry 3 env DOCKER_CONFIG="$CELL_DIR/.docker_anon" docker pull -q "$IMAGE_TAG" || return 1
    fi
    log "image $IMAGE_TAG @ ${IMAGE_DIGEST:-<tag only>}"

    if [ ! -f "$ARBOR/SOURCE_COMMIT" ]; then
        [ "$(sha256sum "$ARBOR_TAR" | cut -d' ' -f1)" = "$ARBOR_TAR_SHA256" ] || { log "$ARBOR_TAR checksum mismatch"; return 1; }
        mkdir -p "$ARBOR" && tar -xf "$ARBOR_TAR" -C "$ARBOR" || return 1
        echo "$ARBOR_SHA" > "$ARBOR/SOURCE_COMMIT"
        git -C "$ARBOR" init -q && git -C "$ARBOR" -c user.email=ab@local -c user.name=arbor-ab add -A \
            && git -C "$ARBOR" -c user.email=ab@local -c user.name=arbor-ab commit -q -m "AMD-AGI/Arbor $ARBOR_SHA (git archive)" || return 1
    fi
    [ "$(cat "$ARBOR/SOURCE_COMMIT")" = "$ARBOR_SHA" ] || { log "$ARBOR is not Arbor $ARBOR_SHA"; return 1; }
    # Arbor stamps its records with this local commit (arbor/version.py provenance: HEAD of its own checkout), not
    # with $ARBOR_SHA: the mapping is logged here and kept in SOURCE_COMMIT
    log "Arbor $ARBOR_SHA at $ARBOR (local commit $(git -C "$ARBOR" rev-parse HEAD) in Arbor's own records)"

    if [ ! -f "$INFX/.source_commit" ]; then   # the marker is written last, so a half-built tree is rebuilt on resume
        git -C "$INFX_CLONE" cat-file -e "$INFX_SHA^{commit}" || { log "InferenceX $INFX_SHA not in $INFX_CLONE"; return 1; }
        rm -rf "$INFX" && archive_tree "$INFX_CLONE" "$INFX_SHA" "$INFX" || return 1
        echo "$INFX_SHA" > "$INFX/.source_commit"
    fi
    # Two InferenceX layouts, as Arbor's packs/agentx/validator/bench_agentx.sh tells them apart (the older wins when
    # both are there): `lib` = benchmarks/benchmark_lib.sh; `infx` = the infx package at the root or under
    # inferencex-e2e/ (InferenceX 8f15ac71, CI run 44689368479), which builds its own uv venv for the AgentX client.
    INFX_LAYOUT=; INFX_HOME_C=
    if [ -f "$INFX/benchmarks/benchmark_lib.sh" ]; then INFX_LAYOUT=lib
    else
        for sub in "" /inferencex-e2e; do
            [ -d "$INFX$sub/infx/bench" ] && { INFX_LAYOUT=infx; INFX_HOME_C=/workspace/InferenceX$sub; break; }
        done
    fi
    [ -n "$INFX_LAYOUT" ] || { log "InferenceX client has neither benchmarks/benchmark_lib.sh nor infx/bench"; return 1; }
    # only the infx_lm_eval GSM8K sources benchmark_lib.sh; sglang_few_shot runs in the image (Muse Spark v1, 2026-12-02)
    if [ "$INFX_LAYOUT" = infx ] && [ "${NQ_FULL:-0}" != 0 ] && [ "${GSM8K_TOOL:-}" = infx_lm_eval ]; then
        log "GSM8K (infx_lm_eval) needs benchmarks/benchmark_lib.sh, which this InferenceX ($INFX_SHA) does not have: run without gsm8k"
        return 1
    fi
    log "InferenceX client $INFX_SHA at $INFX (layout $INFX_LAYOUT${INFX_HOME_C:+, $INFX_HOME_C})"

    # rebuilt when its python does not run here (a venv made on another node points at that node's uv python) or its
    # build did not finish (.ok, written last)
    if [ ! -f "$VENV/.ok" ] || ! "$PY" -c 'import yaml' 2>/dev/null; then
        local hp; hp=$(host_python) || return 1
        rm -rf "$VENV"
        "$hp" -m venv "$VENV" && retry 3 "$PY" -m pip install -q --upgrade pip \
            && retry 3 "$PY" -m pip install -q pyyaml claude-agent-sdk && touch "$VENV/.ok" || return 1
    fi
    "$PY" -c 'import importlib.metadata as m; print("[runner] venv: pyyaml", m.version("pyyaml"), "claude-agent-sdk", m.version("claude-agent-sdk"))'

    # only the directories root in the container writes to are opened up (NFS root squash)
    mkdir -p "$CELL_DIR/sessions" "$CELL_DIR/mmap" "$CELL_DIR/agent_home" && chmod 777 "$CELL_DIR/sessions" "$CELL_DIR/mmap"
    if [ "$(docker inspect -f '{{.State.Running}}' "$CONTAINER" 2>/dev/null)" != true ]; then
        docker rm -f "$CONTAINER" >/dev/null 2>&1
        local render video; render=$(getent group render | cut -d: -f3); video=$(getent group video | cut -d: -f3)
        # user-supplied weights: the hub's snapshots/<rev> is a symlink to them (fetch.py), so they are mounted
        # read-only at the same absolute path for the link to resolve in the container
        local wmount=() wroot
        if [ -n "${WEIGHTS_PATH:-}" ]; then
            wroot=$WEIGHTS_PATH
            # an HF hub snapshot's files are relative links into ../../blobs, and some of those blobs link on into the
            # hub's own sharded store <hub>/blobs/<xx>/ (Muse Spark tokenizer.json, 2026-12-01: dangling in the
            # container, sglang could not build its tokenizer): mount the whole hub, read-only
            case "$WEIGHTS_PATH" in */models--*/snapshots/*) wroot=${WEIGHTS_PATH%/models--*} ;; esac
            wmount=(-v "$wroot:$wroot:ro")
        fi
        docker run -d --name "$CONTAINER" --entrypoint /bin/bash ${wmount[@]+"${wmount[@]}"} \
            --network host --ipc host --device /dev/kfd --device /dev/dri \
            --group-add "${render:-109}" --group-add "${video:-44}" \
            --cap-add SYS_PTRACE --security-opt seccomp=unconfined --security-opt label=disable \
            --shm-size 64g --ulimit memlock=-1 --ulimit stack=67108864 \
            -v "$HUB":/hf-hub -v "$INFX":/workspace/InferenceX -v "$ARBOR":/workspace/Arbor \
            -v "$CELL_DIR/sessions":/workspace/sessions -v "$CELL_DIR/mmap":/aiperf_mmap_cache -v "$CELL_DIR":/workspace/exp \
            -v "$ARBOR/.claude/skills/profiler/ruppell":/ruppell:ro -e RUPPELL_BUILD=/root/ruppell-work/build \
            -e HF_HUB_CACHE=/hf-hub -e HF_HOME=/root/.cache/huggingface -e HF_HUB_OFFLINE=1 \
            -v "$ALIVE":/ab_alive:ro \
            "$IMAGE_TAG" -c 'while [ $(( $(date +%s) - $(stat -c %Y /ab_alive/beat) )) -lt 120 ]; do sleep 15; done' \
            >/dev/null || { log "docker run"; return 1; }
    fi
    case "$MODEL_PATH" in
        /*) in_c "find -L '$MODEL_PATH' -maxdepth 1 -name '*.safetensors' -type f | head -1 | grep -q ." \
                || { log "no shards at $MODEL_PATH in the container"; return 1; } ;;
    esac

    local pkg=vllm; [ "$FRAMEWORK" = sglang ] && pkg=sglang
    # __path__, not __file__: SGLang can be a namespace package (None __file__); cd /tmp so the cwd cannot shadow it
    local where; where=$(in_c "cd /tmp && python3 -c 'import $pkg; print(list($pkg.__path__)[0])'" 2>/dev/null | tail -1)
    [ -n "$where" ] || { log "no $pkg importable in $IMAGE_TAG"; return 1; }
    # The layout the record gives (workspace_root, editable_packages) is a stored baseline's: for a CI run of another
    # model it is copied from a baseline of the same framework (ci_baseline.template_record), and images differ. The
    # image decides: the framework tree is where its package is installed, and an editable package the image does
    # not have is dropped. arbor_config.json is updated to match, and each change is logged.
    case "$WORKSPACE_ROOT" in "$where"|"${where%/python/$pkg}"|"${where%/$pkg}") ;; *)
        local root=$where; [ "${where%/python/$pkg}" != "$where" ] && root=${where%/python/$pkg}   # SGLang's repo layout
        log "layout: workspace_root $WORKSPACE_ROOT does not hold the installed $pkg ($where): using $root"
        WORKSPACE_ROOT=$root ;; esac
    local present=() p
    for p in $("$PY" -c 'import json,sys; [print(e["path"]) for e in json.load(open(sys.argv[1])).get("editable_packages") or []]' "$CELL_DIR/arbor_config.json"); do
        if in_c "test -d '$p'"; then present+=("$p"); else log "layout: editable package $p is not in $IMAGE_TAG: dropped"; fi
    done
    "$PY" - "$CELL_DIR/arbor_config.json" "$WORKSPACE_ROOT" "${present[@]}" <<'PY' || return 1
import json, sys
path, root, keep = sys.argv[1], sys.argv[2], set(sys.argv[3:])
c = json.load(open(path))
c["workspace_root"] = root
c["editable_packages"] = [e for e in c.get("editable_packages") or [] if e["path"] in keep]
open(path, "w").write(json.dumps(c, indent=2) + "\n")
PY
    in_c "cd '$WORKSPACE_ROOT' && { git rev-parse --git-dir >/dev/null 2>&1 || { git init -q . && git config user.email arbor@local \
          && git config user.name Arbor && git config core.fileMode false && printf '__pycache__/\n*.pyc\n' > .git/info/exclude \
          && git add -A 2>/dev/null && git commit -q -m 'baseline: framework as shipped in $IMAGE_TAG'; }; } \
          && echo \"framework tree $(basename "$WORKSPACE_ROOT") at \$(git rev-parse --short HEAD), dirty: \$(git status --porcelain --untracked-files=no | wc -l)\"" \
        | sed 's/^/[runner] /' || return 1
    [ -f "$CELL_DIR/kept/tree.patch" ] && { apply_kept || return 1; }

    local aienv
    if [ "$INFX_LAYOUT" = lib ]; then
        retry 3 in_c 'export INFMAX_CONTAINER_WORKSPACE=/workspace/InferenceX AIPERF_RUNTIME_DIR=/root/inferencex-agentic
              [ -f "$AIPERF_RUNTIME_DIR/.ready" ] && exit 0
              source /workspace/InferenceX/benchmarks/benchmark_lib.sh && install_agentic_deps && touch "$AIPERF_RUNTIME_DIR/.ready"' \
            >> "$LOGS/aiperf_install.log" 2>&1 || { log "aiperf install (see logs/aiperf_install.log)"; return 1; }
        aienv="cd /tmp && export INFMAX_CONTAINER_WORKSPACE=/workspace/InferenceX AIPERF_RUNTIME_DIR=/root/inferencex-agentic \
              && source /workspace/InferenceX/benchmarks/benchmark_lib.sh >/dev/null && export HF_HUB_CACHE=/hf-hub"
    else
        # infx builds the client venv itself at every bench (uv, pinned agentx-harness from PyPI): build it once here
        # with the same code, so a node that cannot build it fails now, and the corpus check runs in that python
        retry 3 in_c "cd '$INFX_HOME_C' && AIPERF_RUNTIME_DIR=/root/inferencex-agentic python3 -c \
              'import os; from infx.bench.agentic.venv import Runtime, bootstrap; raise SystemExit(bootstrap(Runtime.for_job(os.environ)))'" \
            >> "$LOGS/aiperf_install.log" 2>&1 || { log "infx AgentX client venv (see logs/aiperf_install.log)"; return 1; }
        aienv="cd /tmp && export AIPERF_PYTHON=/root/inferencex-agentic/venv/bin/python HF_HUB_CACHE=/hf-hub"
    fi

    # The corpus as the bench loads it: aiperf's weka loader calls datasets.load_dataset(<corpus>, split="train") with
    # the launch's HF_HUB_OFFLINE=1 (recorded server_env; Arbor gives the bench the server's env, claude_loop.py
    # _bench_env). Offline, `datasets` needs its own cache of the dataset (smoke job 299461 failed exactly there; the
    # baseline campaigns' patched bench had unset HF_HUB_OFFLINE instead, which would also let the server resolve
    # repo ids online). So: warm the container's datasets cache ONLINE at the pinned full revision, then prove the
    # OFFLINE load the bench will do. The bench's python is InferenceX's own $AIPERF_PYTHON (benchmark_lib.sh; its path
    # differs between InferenceX versions: smoke job 299409).
    local crev; crev=$(cat "$HUB/datasets--${CORPUS_ID//\//--}/refs/main" 2>/dev/null)
    [ -n "$crev" ] || { log "no pinned corpus revision in $HUB"; return 1; }
    retry 3 in_c "$aienv && echo \"aiperf python: \$AIPERF_PYTHON\" && HF_HUB_OFFLINE=0 \"\$AIPERF_PYTHON\" -c \
          \"from datasets import load_dataset; d = load_dataset('$CORPUS_ID', revision='$crev', split='train'); print('corpus cache warmed:', len(d))\"" \
        >> "$LOGS/corpus_check.log" 2>&1 || { log "corpus cache warm-up failed (see logs/corpus_check.log)"; return 1; }
    in_c "$aienv && HF_HUB_OFFLINE=1 \"\$AIPERF_PYTHON\" -c \
          \"from datasets import load_dataset; d = load_dataset('$CORPUS_ID', split='train'); print('corpus offline load ok:', len(d))\"" \
        >> "$LOGS/corpus_check.log" 2>&1
    tail -1 "$LOGS/corpus_check.log" | tee -a "$LOGS/runner.log" | grep -q 'offline load ok' \
        || { log "corpus does not load offline after warm-up (see logs/corpus_check.log)"; return 1; }

    if [ "$MODE" = full ] || [ "$MODE" = campaign ] || [ "$MODE" = campaign_smoke ] || [ "$MODE" = campaign_after ]; then
        # the stock agentx pack loads the `profiler` skill and requires a profile before any change (pack.yaml);
        # build its vendored ruppell, as the earlier campaigns' prepare.sh did (not fatal: Arbor's check decides)
        in_c '[ -f /ruppell/runtime/build.sh ] || { echo "no vendored ruppell at /ruppell"; exit 0; }
              mkdir -p /root/ruppell-work && bash /ruppell/runtime/build.sh > /root/ruppell-work/build.log 2>&1 \
              && bash /ruppell/runtime/build_cpu_ops.sh >> /root/ruppell-work/build.log 2>&1; echo "rc=$? (RUPPELL_BUILD=$RUPPELL_BUILD)"' \
            2>&1 | tail -1 | sed 's/^/ruppell build: /' | while read -r l; do log "$l"; done
        # fail fast: a start Arbor would refuse must not cost the 2+ h of the `before` measurement first
        ( campaign_env && arbor_check ) || { log "arbor check refuses this campaign (see campaign_check.json)"; return 1; }
    fi
    return 0
}

# ---- one measurement: fresh server (Arbor's own launch), AgentX replay, GSM8K ---------------------------------------
stop_server() {   # returns non-zero if the GPUs are not free afterwards: the next phase must start on a clean node
    local pidf=/workspace/exp/$TAG/server.pid
    in_c "pid=\$(cat $pidf 2>/dev/null); [ -n \"\$pid\" ] && kill -TERM -- -\$pid 2>/dev/null; for i in \$(seq 1 24); do kill -0 \$pid 2>/dev/null || exit 0; sleep 5; done; exit 1" \
        || { log "$TAG: server group still alive 120 s after SIGTERM"
             # vLLM may be SIGKILLed (arbor/frameworks/vllm.py); smoke jobs 299522/299608 needed it. SGLang never:
             # it holds KFD memory until a clean exit (arbor/frameworks/sglang.py), so it gets more time instead
             if [ "$FRAMEWORK" = vllm ]; then
                 in_c "kill -KILL -- -\$(cat $pidf) 2>/dev/null; true"; log "$TAG: server group SIGKILLed"
             else
                 in_c "pid=\$(cat $pidf); for i in \$(seq 1 36); do kill -0 \$pid 2>/dev/null || exit 0; sleep 5; done; exit 1" \
                     || log "$TAG: SGLang server still alive after 300 s (not SIGKILLed)"
             fi; }
    if [ "$FRAMEWORK" = vllm ]; then   # vLLM engine workers can outlive the API server; ours carry our GPU mask
        in_c "for p in \$(pgrep -f VLLM::); do grep -qa 'ROCR_VISIBLE_DEVICES=$GPUS' /proc/\$p/environ 2>/dev/null && kill -9 \$p; done; true"
    fi
    in_c "pkill -9 -f '[a]iperf' 2>/dev/null; true"
    SERVER_UP=0
    local vram i t0=$SECONDS
    # wait for the memory to be released: 120 s; SGLang 300 s (meta64 149589, 2026-11-24: GLM-5.3 with dram KV
    # offload / hicache still held 2 % VRAM 120 s after its process group ended)
    local tries=24; [ "$FRAMEWORK" = sglang ] && tries=60
    for i in $(seq 1 $tries); do
        vram=$(rocm-smi --showmemuse 2>/dev/null | awk '/VRAM%/ {print $NF}' | sort -n | tail -1)
        [ "${vram:-0}" -le 1 ] && { log "$TAG: server stopped, GPUs free ($((SECONDS - t0)) s)"; return 0; }
        sleep 5
    done
    log "$TAG: server stopped but a GPU still holds memory (VRAM ${vram}%) after $((SECONDS - t0)) s"
    log "$TAG: GPU processes: $(rocm-smi --showpids 2>/dev/null | grep -E '^[0-9]+' | tr -s ' ' | head -8 | tr '\n' ';')"
    log "$TAG: left in the container: $(docker top "$CONTAINER" -eo pid,etime,args 2>/dev/null | tail -n +2 | cut -c1-120 | head -8 | tr '\n' ';')"
    return 1
}

# A saved kept tree (scripts/export_kept_tree.py, branch kept-trees), staged in $CELL_DIR/kept by submit_ab_test.py:
# its tree.patch is Arbor's cumulative diff from the campaign's root commit (run.json base_commit). That root is not
# always the framework tree as the image ships it: Muse Spark's image is at c722c0a plus 3 edited files, Arbor's root
# is the older 9578cb1 (2026-12-02: the patch did not apply to the image's tree). So the files go to the root's tree
# first (git read-tree: index and files, HEAD stays on prepare's commit), then the patch, plus the kept launch where
# serve_cmd.py looks for it (<workspace>/arbor/config.json, as a campaign leaves it): the 'after' measures the kept tree.
# An image whose framework dir is no git repo (Kimi K3.1 Pro's vLLM image) gets one from prepare (`git init`, commit
# "baseline: framework as shipped"): that commit's hash differs in every container, so the campaign's root commit is never
# in a new one (kept AFTER replay 2, 2026-12-05). Its tree hash depends on the files only: when HEAD's tree is the
# campaign's root tree (run.json root_tree), the patch goes on HEAD.
apply_kept() {
    local k=/workspace/exp/kept base rtree htree
    base=$(sed -n 's/.*"base_commit": *"\([0-9a-f]\{7,\}\)".*/\1/p' "$CELL_DIR/kept/run.json" 2>/dev/null | head -1)
    rtree=$(sed -n 's/.*"root_tree": *"\([0-9a-f]\{7,\}\)".*/\1/p' "$CELL_DIR/kept/run.json" 2>/dev/null | head -1)
    if [ -n "$base" ]; then
        if in_c "cd '$WORKSPACE_ROOT' && git cat-file -e '$base^{commit}'" 2>/dev/null; then
            in_c "cd '$WORKSPACE_ROOT' && git read-tree -u --reset '$base'" || { log "kept: read-tree $base failed"; return 1; }
        else
            htree=$(in_c "cd '$WORKSPACE_ROOT' && git rev-parse 'HEAD^{tree}'" 2>/dev/null)
            if [ -n "$rtree" ] && [ "$htree" = "$rtree" ]; then
                log "kept: the campaign's root commit $base is not here (this container committed the image's tree" \
                    "itself), but HEAD's tree is the campaign's root tree $rtree: the patch goes on HEAD"
            else
                log "kept: the campaign's root commit $base is not in the image's framework repo, and HEAD's tree" \
                    "${htree:-?} is not its root tree ${rtree:-(none in run.json)}"
                return 1
            fi
        fi
    fi
    # Files the patch creates that the image has untracked (Muse Spark: 15 hipified sources the image's build wrote,
    # which Arbor's commits picked up): the patch writes them; tracked files are never removed here. Renamed and copied
    # targets too (Muse Spark c6 cycle 1, 2026-12-04: two renames in the root -> image delta, "already exists")
    awk '/^diff --git /{p=$4; sub(/^b\//, "", p)} /^new file mode/{print p} /^(rename|copy) to /{print substr($0, index($0, " to ") + 4)}' \
        "$CELL_DIR/kept/tree.patch" > "$CELL_DIR/kept/new_files.txt"
    in_c "cd '$WORKSPACE_ROOT' && n=0 && while IFS= read -r f; do if [ -e \"\$f\" ] && ! git ls-files --error-unmatch -- \"\$f\" >/dev/null 2>&1; then rm -f -- \"\$f\" && n=\$((n + 1)); fi; done < '$k/new_files.txt' && echo \"kept: \$n untracked file(s) the patch creates were removed first\"" \
        | sed 's/^/[runner] /'
    in_c "cd '$WORKSPACE_ROOT' && git apply --check '$k/tree.patch'" \
        || { in_c "cd '$WORKSPACE_ROOT' && git read-tree -u --reset HEAD"
             log "kept: tree.patch does not apply to the campaign's root ${base:-(none in run.json)} in the image's framework tree"; return 1; }
    in_c "cd '$WORKSPACE_ROOT' && git apply '$k/tree.patch' && git add -A && git commit -q -m 'kept tree (scripts/export_kept_tree.py)' \
          && echo \"kept tree applied: \$(git diff --stat HEAD~1 HEAD | tail -1); framework tree at \$(git rev-parse --short HEAD)\"" \
        | sed 's/^/[runner] /'
    [ "${PIPESTATUS[0]}" = 0 ] || { log "kept: applying tree.patch failed"; return 1; }
    apply_kept_trees kept/trees || return 1
    # more kept trees (arbor-continuous: the cycle's second campaign), merged on the first file by file; a file the
    # 3-way merge cannot settle keeps the first tree's version (merge_apply.py; listed in kept/extra/<n>/merge.json)
    local x n
    for x in "$CELL_DIR"/kept/extra/*/; do
        [ -f "$x/tree.patch" ] || continue
        n=$(basename "$x")
        in_c "cd '$WORKSPACE_ROOT' && python3 /workspace/exp/merge_apply.py '$WORKSPACE_ROOT' $k/extra/$n/tree.patch \
              $k/extra/$n/merge.json 'kept tree $n' && git add -A && git commit -q --allow-empty -m 'kept tree $n merged'" \
            | sed 's/^/[runner] /'
        [ "${PIPESTATUS[0]}" = 0 ] || { log "kept: merging kept tree $n failed"; return 1; }
        apply_kept_trees "kept/extra/$n/trees" soft || return 1
    done
    in_c "cd '$WORKSPACE_ROOT' && mkdir -p arbor && cp '$k/kept_arbor_config.json' arbor/config.json && git add -A \
          && git commit -q -m 'kept launch'" || { log "kept: writing the kept launch failed"; return 1; }
    log "kept: launch from kept_arbor_config.json (sha256 $(sha256sum "$CELL_DIR/kept/kept_arbor_config.json" | cut -c1-12))"
}

# The other editable trees' KEEPs (a trees.json and its patches, from save_trees): `git diff` in a tree gives paths
# from its repository's top, so each patch is applied there (a subdirectory's `git apply` would skip what lies outside).
# apply_kept_trees <trees dir under the cell: kept/trees, kept/extra/<n>/trees, kept_trees (a resumed campaign's own)>
# [soft]: soft (a merged second tree): a patch that does not apply on the first tree's is left out and logged.
apply_kept_trees() {
    local t=$CELL_DIR/$1 ct=/workspace/exp/$1 path patch
    [ -f "$t/trees.json" ] || return 0
    while read -r path patch; do
        patch=${patch%$'\r'}
        if in_c "top=\$(git -C '$path' rev-parse --show-toplevel 2>/dev/null || echo '$path') && cd \"\$top\" \
              && git apply --check '$ct/$patch' && git apply '$ct/$patch'"; then
            log "kept: tree $path: $1/$patch applied"
        elif [ "${2:-}" = soft ]; then
            log "kept: tree $path: $1/$patch does not apply on the first kept tree: left out (conflict)"
        else
            log "kept: $1/$patch does not apply to $path in the image"; return 1
        fi
    done < <("$PY" -c 'import json, sys
for r in json.load(open(sys.argv[1]))["trees"]:
    if r.get("patch"):
        print(r["path"], r["patch"])' "$t/trees.json")
}

# A measured phase is serve_up (launch, health, bench env), one agentx_bench per concurrency, gsm8k_eval, stop_server
# and phase_record. measure = one bench at the cell's CONC; bench_sweep = a bench per BENCH_CONCS entry, on one
# server (default) or a fresh server each (BENCH_RESTART=1).
serve_up() {   # serve_up <tag> <duration_s> [real]: sets OUT (host) and CIN (container) to the phase dir
    # real: the CI's synthetic acceptance env (SGLANG_SIMULATE_ACC_*) is left out, as CI's evals do (infx/srt_slurm/
    # synthetic_acceptance.py: throughput runs simulate the golden acceptance length, EVAL_ONLY runs verify for real)
    TAG=$1; local dur=$2; OUT=$CELL_DIR/$1; CIN=/workspace/exp/$1
    local out=$OUT cin=$CIN unset=() k
    [ "${3:-}" = real ] && for k in $SIMULATE_KEYS; do unset+=(--unset "$k"); done
    mkdir -p "$out" && chmod 777 "$out"
    in_c "curl -sf -m 3 localhost:$PORT/health >/dev/null" && { log "$TAG: a server already answers on $PORT"; return 1; }
    in_c "git -C '$WORKSPACE_ROOT' log -1 --format='%H %s'; git -C '$WORKSPACE_ROOT' status --porcelain --untracked-files=no | head -20" > "$out/tree.txt"
    (cd "$ARBOR" && PYTHONPATH=$ARBOR "$PY" "$CELL_DIR/serve_cmd.py" "$CELL_DIR/arbor_config.json" "$out" "$cin" --set "DURATION=$dur" "${unset[@]}") \
        | tee -a "$LOGS/runner.log" || return 1
    docker exec -d "$CONTAINER" bash "$cin/serve.sh" || return 1
    SERVER_UP=1; local T0; T0=$(date +%s)
    for i in $(seq 1 160); do
        in_c "curl -sf -m 5 localhost:$PORT/health >/dev/null" && break
        in_c "kill -0 \$(cat $cin/server.pid 2>/dev/null) 2>/dev/null" || { log "$TAG: server died"; tail -30 "$out/server.log"; return 1; }
        sleep 15
    done
    in_c "curl -sf -m 5 localhost:$PORT/health >/dev/null" || { log "$TAG: not healthy after 40 min"; return 1; }
    log "$TAG: healthy after $(( $(date +%s) - T0 )) s"
    in_c "tr '\0' ' ' < /proc/\$(cat $cin/server.pid)/cmdline" > "$out/cmdline.txt"

    # the bench gets the static config's server_env (Arbor: claude_loop.py _bench_env), DURATION set per phase
    "$PY" - "$CELL_DIR/arbor_config.json" "$dur" "${3:-}" "$SIMULATE_KEYS" > "$out/bench.env" <<'PY' || return 1
import json, shlex, sys
c = json.load(open(sys.argv[1])); env = {k: str(v) for k, v in c["server_env"].items() if not k.startswith("_")}
env["DURATION"] = sys.argv[2]
if sys.argv[3] == "real":
    env = {k: v for k, v in env.items() if k not in sys.argv[4].split()}
print("".join(f"export {k}={shlex.quote(v)}\n" for k, v in env.items()), end="")
PY
    [ "${3:-}" = real ] && log "$TAG: real acceptance (left out: $SIMULATE_KEYS)"
    return 0
}

agentx_bench() {   # agentx_bench <concurrency> <host dir> <container dir>: one AgentX run on the server serve_up started
    local conc=$1 out=$2 cin=$3
    mkdir -p "$out" && chmod 777 "$out"
    [ -f "$out/agg.json" ] && { log "$TAG: $out already has a result"; return 1; }
    local T1; T1=$(date +%s)
    # GPU_COUNT: InferenceX's agentic aggregation (infx.results.agentic, client 7d826199) exits without it; CI sets it
    # from gpus-per-worker, Arbor's bench_agentx.sh does not (jobs 334497/334501, 2026-11-28: no aggregate)
    timeout "$BENCH_TIMEOUT" docker exec "$CONTAINER" bash -c ". $CIN/bench.env; export PORT=$PORT MODEL_PATH='$MODEL_PATH' \
        MODEL_NAME='$MODEL_NAME' CONCURRENCY=$conc NUM_PROMPTS=$NUM_PROMPTS BENCH_OUTPUT=$cin/bench_output.json \
        GPU_COUNT=$GPU_COUNT; \
        cd /tmp && bash /workspace/Arbor/packs/agentx/validator/bench_agentx.sh" > "$out/bench.log" 2>&1
    log "$TAG: AgentX (concurrency $conc) rc=$? after $(( $(date +%s) - T1 )) s"
    "$PY" - "$out" "$cin" <<'PY' | tee -a "$LOGS/runner.log" || { log "$TAG: no AgentX aggregate"; return 1; }
import json, shutil, sys
out, cin = sys.argv[1:3]
b = json.load(open(f"{out}/bench_output.json"))
agg = b.get("agg_json_path") or ""
host = agg.replace(cin, out, 1) if agg.startswith(cin) else None
assert host, f"agg_json_path {agg!r} is not under {cin}"
shutil.copyfile(host, f"{out}/agg.json")
print(f"[runner] AgentX status={b.get('status')} total_throughput_per_gpu={b.get('total_throughput_per_gpu')} "
      f"e2e_norm_intvty_p90={b.get('e2e_norm_intvty_p90')} requests={b.get('num_requests_successful')}/{b.get('num_requests_total')}")
PY
    # the realized acceptance length, from the export aiperf wrote (never fails the phase): the same AgentX test read
    # 20 % apart at Kimi K3.1 Pro c1 and only AL 2.49 vs 2.91 explained it (2026-12-04)
    "$PY" "$CELL_DIR/acceptance.py" "$out/agentic_run/aiperf_artifacts" "$FRAMEWORK" "$out/acceptance.json" 2>&1 \
        | sed "s/^/[runner] $TAG: /" | tee -a "$LOGS/runner.log"
    return 0
}

gsm8k_eval() {   # gsm8k_eval <questions>: on the server serve_up started; results in $OUT (0 = skipped)
    local nq=$1 out=$OUT cin=$CIN
    local T2; T2=$(date +%s)
    if [ "$nq" = 0 ]; then   # request skip_gsm8k: recorded in phase.json (gsm8k_questions 0); the report says "skipped"
        log "$TAG: GSM8K skipped (request skip_gsm8k)"
    elif [ "$GSM8K_TOOL" = infx_lm_eval ]; then   # public dataset fetched by lm-eval itself; no token in the container
        docker exec -e PORT="$PORT" -e MODEL="$MODEL_NAME" -e MODEL_NAME="$MODEL_NAME" -e EVAL_MAX_MODEL_LEN=4096 \
            -e EVAL_CONCURRENT_REQUESTS="$GSM8K_CONC" -e EVAL_RESULT_DIR="$cin/gsm8k" -e EVAL_LIMIT="$nq" -e HF_HUB_OFFLINE=0 \
            "$CONTAINER" bash -c "cd /workspace/InferenceX && timeout 5400 bash -c 'source benchmarks/benchmark_lib.sh && \
            run_lm_eval --port $PORT --task infx/evals/gsm8k.yaml --results-dir $cin/gsm8k'" > "$out/gsm8k.log" 2>&1
        # lm-eval writes results_*.json directly in the dir or one level below; `ls a b` fails when either is absent
        # (smoke job 299522 had results and was failed by that), so: any match at depth 1-2
        [ -n "$(find "$out/gsm8k" -maxdepth 2 -name 'results_*.json' -print -quit 2>/dev/null)" ] \
            || { log "$TAG: GSM8K produced no results"; return 1; }
    elif [ "$GSM8K_TOOL" = infx_eval ]; then
        # the CI's own eval (InferenceX infx/evals/EVALS.md: `python3 -m infx.bench eval`, lm-eval GSM8K, all 1319
        # questions) at the point's concurrency, against the server serve_up started; lm-eval installs its pinned
        # harness and fetches the public dataset itself; no token in the container (OPENAI_API_KEY=EMPTY, as CI)
        [ -n "$INFX_HOME_C" ] || { log "$TAG: infx_eval needs an InferenceX client with infx/bench (layout infx)"; return 1; }
        # online (the dataset, the tokenizer) with caches of its own in the phase dir: with the shared /hf-hub it rewrote
        # the node-local hub's refs/main as root, and the next cell's fetch stopped (smoke 3, 2026-12-03)
        timeout 5400 docker exec "$CONTAINER" bash -c ". $cin/bench.env; export MODEL='$MODEL_NAME' MODEL_NAME='$MODEL_NAME' \
            EVAL_ONLY=true IS_MULTINODE=false OPENAI_API_KEY=EMPTY HF_HUB_OFFLINE=0 PYTHONSAFEPATH=1 \
            HF_HUB_CACHE=$cin/hf-eval/hub HF_HOME=$cin/hf-eval/home HF_DATASETS_CACHE=$cin/hf-eval/datasets; \
            cd $INFX_HOME_C && PYTHONPATH=$INFX_HOME_C python3 -m infx.bench eval --endpoint http://localhost:$PORT \
            --concurrency $CONC --stage-to $cin/gsm8k" > "$out/gsm8k.log" 2>&1
        local rc=$?
        "$PY" - "$out/gsm8k" >> "$out/gsm8k.log" <<'PY' || { log "$TAG: GSM8K (infx_eval rc=$rc) produced no score"; return 1; }
import glob, json, sys
rows = []
for f in sorted(glob.glob(f"{sys.argv[1]}/**/results*.json", recursive=True)):
    for task, m in (json.load(open(f)).get("results") or {}).items():
        for k, v in m.items():
            if k.startswith("exact_match,") and isinstance(v, (int, float)):   # lm-eval's table row form (agentx.py)
                rows.append(f"|{task} (results json)|-|{k.split(',', 1)[1]}|-|exact_match|-|{v:.4f}|")
assert rows, "no exact_match in any results*.json"
print("\n".join(rows))
PY
    else
        in_c "cd /tmp && timeout 5400 python3 -m sglang.test.few_shot_gsm8k --num-questions $nq --port $PORT --parallel $GSM8K_CONC" \
            > "$out/gsm8k.log" 2>&1
        grep -qa '^Accuracy:' "$out/gsm8k.log" || { log "$TAG: GSM8K printed no accuracy"; return 1; }
    fi
    [ "$nq" = 0 ] || log "$TAG: GSM8K ($nq) after $(( $(date +%s) - T2 )) s: $(grep -aE '^Accuracy:|^\|.*(flexible-extract|strict-match)' "$out/gsm8k.log" | tr -s ' ' | tr '\n' ' ' | cut -c1-200)"
}

phase_record() {   # phase_record <duration_s> <gsm8k_questions> [concurrencies]: $OUT/phase.json
    "$PY" - "$OUT/phase.json" "$TAG" "$PHASE_T0" "$(date -u +%FT%TZ)" "$(head -1 "$OUT/tree.txt")" "$OUT/launch.json" \
        "$(hostname -s)" "${SLURM_JOB_ID:-}" "$1" "$2" "${3:-$CONC}" <<'PY'
import json, sys
p, tag, t0, t1, tree, launch, node, job, dur, nq, concs = sys.argv[1:12]
kept = json.load(open(launch))["live_workspace_config"]
json.dump({"phase": tag, "started_at": t0, "ended_at": t1, "tree": tree, "launch_from": "kept" if kept else "pristine",
           "node": node, "job": job, "duration_s": int(dur), "gsm8k_questions": int(nq),
           "concurrencies": [int(c) for c in concs.split()]}, open(p, "w"), indent=2)
PY
}

accept() {   # accept <tag> <gsm8k_questions>: GSM8K alone, real acceptance, on a server of its own (no AgentX)
    PHASE_T0=$(date -u +%FT%TZ)
    [ "$2" != 0 ] || { log "$1: mode accept needs GSM8K (request gsm8k: true)"; return 1; }
    [ -f "$CELL_DIR/$1/phase.json" ] && { log "$1: $CELL_DIR/$1 already has a result"; return 1; }
    serve_up "$1" 0 real || return 1
    gsm8k_eval "$2" || return 1
    stop_server || return 1
    phase_record 0 "$2"
}

# probe: Arbor's short-prompt probe (arbor/measure/short_prompts.py: 32 prompts one at a time, 32 batched; greedy, 32
# tokens, token ids) on PROBE_BOOTS fresh server processes of one tree (the cell's launch, real acceptance; a kept tree
# applied in prepare). Every pair of boots compared; probe/summary.json. Kimi K3.1 Pro c1 (2026-12-05): two KEEPs were
# re-applied over the short-prompt check, the agent calling it noise ("the kept tree disagrees with itself on 19-26 of
# 32"); the spread of a tree against itself settles that with data. Prompts: probe/prompts.json, staged from a session.
probe_boots() {
    PHASE_T0=$(date -u +%FT%TZ)
    local i n=${PROBE_BOOTS:-4} p=$CELL_DIR/probe
    [ -f "$p/prompts.json" ] || { log "probe: no probe/prompts.json staged"; return 1; }
    for i in $(seq 1 "$n"); do
        [ -f "$p/boot_$i/probe.json" ] && { log "probe: boot $i done earlier"; continue; }
        serve_up "probe/boot_$i" 0 real || return 1
        "$PY" - "$ARBOR/arbor/measure/short_prompts.py" "$p/prompts.json" "$PORT" "$OUT/probe.json" <<'PY' | tee -a "$LOGS/runner.log"
import importlib.util, json, sys
mod, prompts, port, out = sys.argv[1:5]
spec = importlib.util.spec_from_file_location("short_prompts", mod)
sp = importlib.util.module_from_spec(spec); spec.loader.exec_module(sp)
r = sp.probe(f"http://localhost:{port}", json.load(open(prompts))["prompts"], 900)
json.dump(r, open(out, "w"), indent=1)
print(f"[runner] probe: answered {r['answered']}/{r['prompts']}, complete {r['complete']}")
sys.exit(0 if r["complete"] else 1)
PY
        local rc=${PIPESTATUS[0]}
        stop_server || return 1
        [ "$rc" = 0 ] || { log "probe: boot $i: the probe did not complete"; return 1; }
    done
    "$PY" - "$ARBOR/arbor/measure/short_prompts.py" "$p" "$n" <<'PY' | tee -a "$LOGS/runner.log"
import importlib.util, itertools, json, statistics, sys
mod, p, n = sys.argv[1], sys.argv[2], int(sys.argv[3])
spec = importlib.util.spec_from_file_location("short_prompts", mod)
sp = importlib.util.module_from_spec(spec); spec.loader.exec_module(sp)
runs = {i: json.load(open(f"{p}/boot_{i}/probe.json")) for i in range(1, n + 1)}
def half(doc, mode):
    return {**doc, "outputs": [o for o in doc["outputs"] if o["id"].startswith(mode[0])]}
pairs = []
for a, b in itertools.combinations(sorted(runs), 2):
    pairs.append({"boots": [a, b], **{m: sp.compare(half(runs[a], m), half(runs[b], m))["differ"]
                                     for m in (sp.SEQUENTIAL, sp.BATCHED)}})
seq = [x[sp.SEQUENTIAL] for x in pairs]
doc = {"generator": sp.GENERATOR, "boots": n, "pairs": pairs,
       "sequential_differ": {"min": min(seq), "max": max(seq), "mean": round(statistics.mean(seq), 2)} if seq else None}
json.dump(doc, open(f"{p}/summary.json", "w"), indent=1)
print(f"[runner] probe: {n} boots, {len(pairs)} pairs; sequential prompts answered differently: {doc['sequential_differ']}")
PY
    OUT=$p/boot_$n; TAG=probe
    phase_record 0 0
}

measure() {   # measure <tag> <duration_s> <gsm8k_questions>: one AgentX run at the cell's CONC
    PHASE_T0=$(date -u +%FT%TZ)
    [ -f "$CELL_DIR/$1/agg.json" ] && { log "$1: $CELL_DIR/$1 already has a result"; return 1; }
    serve_up "$1" "$2" || return 1
    agentx_bench "$CONC" "$OUT" "$CIN" || return 1
    gsm8k_eval "$3" || return 1
    stop_server || return 1
    phase_record "$2" "$3"
}

# ---- bench: the AgentX bench alone, at the concurrencies the request names (mode bench) -------------------------------
# One server for all of them (a start costs 4-35 min: Kimi K3 1997 s, 2026-11-25), then GSM8K once if asked. Each
# concurrency writes bench/c<N>/{bench.log, bench_output.json, agg.json}; bench/summary.json lists them. A failed
# concurrency does not stop the others; the phase fails if any failed.
# BENCH_RESTART=1 (request bench.restart_each): a fresh server for each concurrency, GSM8K on the last one. On one
# server the second concurrency read far lower than the first (B1 c2 5041 < c1 11136, T3 c2 1990 < c1 5779
# tok/s/GPU, 2026-11-26): state left by the run before is the suspect; a restart rules it out, at a server start each.
bench_sweep() {
    PHASE_T0=$(date -u +%FT%TZ)
    local c failed="" last=${BENCH_CONCS##* }
    if [ "${BENCH_RESTART:-0}" = 1 ]; then
        # a fresh server per concurrency (bench.restart_each); a failed start is stopped too: it may still hold the GPUs
        for c in $BENCH_CONCS; do
            if serve_up bench "$BENCH_DUR"; then
                agentx_bench "$c" "$OUT/c$c" "$CIN/c$c" || { failed="$failed $c"; log "bench: concurrency $c failed"; }
                [ "$c" = "$last" ] && { gsm8k_eval "$NQ_BENCH" || failed="$failed gsm8k"; }
            else
                failed="$failed $c"; log "bench: server for concurrency $c did not start"
                [ "$c" = "$last" ] && [ "$NQ_BENCH" != 0 ] && failed="$failed gsm8k"
            fi
            stop_server || return 1
            mkdir -p "$OUT/c$c"; mv -f "$OUT/server.log" "$OUT/c$c/server.log" 2>/dev/null   # next start overwrites it
        done
    else
        serve_up bench "$BENCH_DUR" || return 1
        for c in $BENCH_CONCS; do
            agentx_bench "$c" "$OUT/c$c" "$CIN/c$c" || { failed="$failed $c"; log "bench: concurrency $c failed"; }
        done
        gsm8k_eval "$NQ_BENCH" || failed="$failed gsm8k"
        stop_server || return 1
    fi
    phase_record "$BENCH_DUR" "$NQ_BENCH" "$BENCH_CONCS"
    "$PY" - "$OUT" "$BENCH_CONCS" "$failed" "${BENCH_RESTART:-0}" <<'PY' | tee -a "$LOGS/runner.log"
import json, os, sys
out, concs, failed, restart = sys.argv[1], sys.argv[2].split(), sys.argv[3].split(), sys.argv[4] == "1"
rows = []
for c in concs:
    b = os.path.join(out, f"c{c}", "bench_output.json")
    d = json.load(open(b)) if os.path.exists(b) else {}
    rows.append({"concurrency": int(c), "ok": c not in failed and os.path.exists(os.path.join(out, f"c{c}", "agg.json")),
                 **{k: d.get(k) for k in ("status", "total_throughput_per_gpu", "output_throughput_per_gpu",
                                          "e2e_norm_intvty_p50", "e2e_norm_intvty_p90", "num_requests_successful",
                                          "num_requests_total")}})
json.dump({"concurrencies": rows, "gsm8k_failed": "gsm8k" in failed, "server_per_concurrency": restart},
          open(os.path.join(out, "summary.json"), "w"), indent=2)
for r in rows:
    print(f"[runner] bench c{r['concurrency']}: ok={r['ok']} tput/GPU={r['total_throughput_per_gpu']} "
          f"e2e_norm P50={r['e2e_norm_intvty_p50']} P90={r['e2e_norm_intvty_p90']} "
          f"requests={r['num_requests_successful']}/{r['num_requests_total']}")
PY
    [ -z "$failed" ]
}

# ---- campaign: Arbor under test, unattended (design.md section 7) ---------------------------------------------------
campaign_env() {   # what Arbor's driver and agents run with (skills/legacy/crusoe-arbor-run, section 2)
    [ -n "$GATEWAY_ENV" ] && [ -f "$GATEWAY_ENV" ] || { log "no LLM gateway env file configured (local.yaml arbor.gateway_env)"; return 1; }
    export HOME=$CELL_DIR/agent_home              # pins ~/.arbor/settings.env and the agents' ~/.claude
    # the config lives in the cell dir, outside the Arbor tree: without ARBOR_ROOT, Arbor looks for
    # <config dir>/packs/agentx and refuses the start (arbor/cli/iterate.py _find_arbor_root; seen in a P6 preview)
    export ARBOR_ROOT=$ARBOR
    # Arbor's launcher (its default since arbor.host 2.59, Arbor bdd3bc6), unless the request asks for one process.
    # Job 302466 died silently under it once (25 min in, mid root-baseline bench; boards/ArborDevelopment#74). The
    # 2026-11-24 test runs on Arbor 7c211696 did not repeat it: meta64 149931 and Crusoe 308827 (/shared_nfs) passed
    # the root-baseline bench and ended by their deadline, rc 0; #74 closed as not reproduced, the one-process guard
    # removed (agreed on the board). The node-local logs (NL_LOG) stay, so a repeat leaves a trace.
    # ARBOR_STANDALONE=1 (request arbor_standalone) is kept by Arbor "for one release" only.
    if [ "${ARBOR_LAUNCHER:-1}" = 1 ]; then
        unset ARBOR_STANDALONE; log "campaign: Arbor under its launcher"
    else
        export ARBOR_STANDALONE=1; log "campaign: Arbor in one process (request arbor_standalone)"
    fi
    mkdir -p "$HOME/.claude" && printf '{"env": {"BASH_DEFAULT_TIMEOUT_MS": "7200000", "BASH_MAX_TIMEOUT_MS": "7200000"}}\n' > "$HOME/.claude/settings.json"
    export BASH_DEFAULT_TIMEOUT_MS=7200000 BASH_MAX_TIMEOUT_MS=7200000
    set -a; . "$GATEWAY_ENV"; set +a             # variables only; never echoed, never written into a container
    unset ROCR_VISIBLE_DEVICES HIP_VISIBLE_DEVICES CUDA_VISIBLE_DEVICES
}

arbor_flags() {   # the same flags for `arbor check` and `arbor run` (Arbor's AGENTS.md, step 3)
    ARBOR_FLAGS=(--config "$CELL_DIR/arbor_config.json" --no-review-gate)   # unattended by design (design.md section 7)
    [ -n "$OPT_OBJECTIVE" ] && ARBOR_FLAGS+=(--opt-objective "$OPT_OBJECTIVE")
    return 0
}

arbor_check() {   # Arbor's AGENTS.md: check first; exit 2 refuses; nothing may wait; `lacks` must be empty
    arbor_flags
    (cd "$ARBOR" && "$PY" -m arbor check "${ARBOR_FLAGS[@]}") > "$CELL_DIR/campaign_check.json" 2> "$LOGS/campaign_check.err"
    local rc=$?
    "$PY" - "$CELL_DIR/campaign_check.json" "$rc" "${ALLOW_LACKS:-0}" "${ARBOR_LAUNCHER:-1}" <<'PY' | tee -a "$LOGS/runner.log" || return 1
import json, sys
doc = json.load(open(sys.argv[1])); rc = int(sys.argv[2]); allow_lacks = sys.argv[3] == "1"; launcher = sys.argv[4] == "1"
lacks = (doc.get("makeup") or {}).get("lacks") or []
ru = doc.get("runs_under") or (doc.get("bounds") or {}).get("runs_under")   # arbor.host 2.59+; absent before
print(f"[runner] arbor check rc={rc} ok={doc.get('ok')} refused={doc.get('refused')} waits={doc.get('waits')} "
      f"lacks={lacks} warnings={len(doc.get('warnings') or [])} runs_under={ru}")
for w in doc.get("warnings") or []:
    print(f"[runner] arbor check warning: {w}")
if ru not in (None, "process") and not launcher:   # the request asked for one process (arbor_standalone)
    print(f"[runner] arbor would run under {ru!r}, not in one process: refused")
    sys.exit(1)
sys.exit(0 if rc == 0 and doc.get("ok") and not doc.get("waits") and (allow_lacks or not lacks) else 1)
PY
}

analysis_extras() {   # ruppell's analysis side needs duckdb and pyarrow, which the CI images lack
    # #74 c10021 (jiawei): each campaign's first measure turn spent time installing them (meta64 149931: the agent's
    # `import duckdb` failed, its editable install failed, it pip-installed both). The user approved (2026-11-24) the
    # install here: after the pristine `before` measurement (the baseline stays on CI's image as shipped), before the
    # campaign, --no-deps so no installed package moves; the versions go into runner.log, so the `after` phase's extra
    # packages are on record. A failure is logged, not fatal: the agent can still install them itself.
    local out
    if out=$(in_c 'python3 -m pip install --retries 5 -q --no-deps "duckdb>=2.0" pyarrow >/tmp/analysis_extras.log 2>&1 && python3 -c "import duckdb, pyarrow; print(\"duckdb\", duckdb.__version__, \"pyarrow\", pyarrow.__version__)"'); then
        log "campaign: analysis extras installed in the container (--no-deps): $out"
    else
        log "campaign: analysis extras NOT installed (pip failed; Arbor's agent may install them): $(in_c 'tail -2 /tmp/analysis_extras.log' 2>/dev/null | tr '\n' ' ' | cut -c1-200)"
    fi
}

# The KEEPs in editable trees other than the served one (aiter, flydsl, ...): Arbor's checkpoint holds only the served
# tree's history, and the container goes at the job's end (Muse Spark c1 24 h, 2026-12-02: its aiter edits were lost).
# sessions/full/trees.json has each tree's commit at the start, kept.json its kept commit: save the diff of each that
# moved, in the container while it is up, to $CELL_DIR/kept_trees/ (export_kept_tree.py takes them along).
save_trees() {
    local s=$CELL_DIR/sessions/full out=$CELL_DIR/kept_trees path start kept patch n=0
    [ -f "$s/trees.json" ] && [ -f "$s/kept.json" ] || { log "campaign: no other editable trees (no trees.json)"; return 0; }
    mkdir -p "$out"
    while read -r path start kept patch; do
        patch=${patch%$'\r'}
        [ "$patch" != - ] || continue
        in_c "git -C '$path' diff --binary '$start' '$kept'" > "$out/$patch" \
            || { log "campaign: tree $path: git diff $start..$kept failed"; return 1; }
        n=$((n + 1)); log "campaign: tree $path: ${start:0:8} -> ${kept:0:8}, kept_trees/$patch ($(wc -c < "$out/$patch") bytes)"
    done < <("$PY" - "$s/trees.json" "$s/kept.json" "$out/trees.json" <<'PYEOF'
import json, re, sys
start = (json.load(open(sys.argv[1])).get("trees") or {})
kept = (json.load(open(sys.argv[2])).get("trees") or {})
rows = [{"path": p, "start": start[p], "kept": kept.get(p),
         "patch": re.sub(r"[^A-Za-z0-9._-]", "_", p.lstrip("/")) + ".patch" if kept.get(p) not in (None, start[p]) else None}
        for p in sorted(start)]
json.dump({"trees": rows}, open(sys.argv[3], "w"), indent=1)
for r in rows:
    print(r["path"], r["start"], r["kept"] or "-", r["patch"] or "-")
PYEOF
)
    log "campaign: other editable trees: $n moved (kept_trees/trees.json)"
}

# A resumed cell's Arbor session into this job's new container: `arbor restore` lays the latest checkpoint into the
# workspace (HEAD rebuilt commit for commit from the checkpoint's bundle, the live arbor/config.json, scratch; refused on
# another image's root), then the other trees saved during the campaign (kept_trees/, save_trees).
restore_session() {
    local out=$CELL_DIR/attempts/${RESUMED:-0}/restore.json cp=$CELL_DIR/sessions/full/checkpoints root
    # `arbor restore` lays a checkpoint only on a workspace at Arbor's root, clean (arbor/checkpoints.py restore_into;
    # its root is the repository's first commit, arbor/execute/workspace.py base_commit). A new container is at the
    # image's own commit with its own edits (resume smoke 2026-12-04: "the workspace is not at its root (HEAD
    # c722c0a16098, root 9578cb1c63bb, with uncommitted changes)"). So the workspace goes to the root the checkpoint
    # names first, as `restore --force` would, but without --force: that would also skip the same-image check.
    # The newest checkpoint that captured a tree: a pass run without its container (Muse Spark c6, 2026-12-04: another
    # session removed it) saves checkpoints with tree None, and `arbor restore` refuses LATEST then ("holds no tree").
    # With no tree anywhere, LATEST (Arbor says why it refuses). Prints "<number> <root>".
    local pick n
    pick=$("$PY" -c 'import glob, json, os, sys
d = sys.argv[1]
latest = int(open(d + "/LATEST").read().strip().removesuffix(".json"))
docs = {}
for p in glob.glob(d + "/[0-9]*.json"):
    try:
        docs[int(os.path.basename(p)[:-5])] = json.load(open(p))
    except (ValueError, OSError):
        pass
treed = [k for k in sorted(docs, reverse=True) if k <= latest and ((docs[k].get("tree") or {}).get("files"))]
n = treed[0] if treed else latest
print(n, latest, ((docs.get(n) or {}).get("history") or {}).get("root") or "-")' "$cp" 2>/dev/null)
    local latest
    read -r n latest root <<< "$pick"
    [ -n "$root" ] && [ "$root" != - ] || { log "restore: the latest checkpoint names no root commit"; return 1; }
    [ "$n" = "$latest" ] || log "restore: checkpoint $latest captured no tree; restoring checkpoint $n, the newest that did"
    in_c "cd '$WORKSPACE_ROOT' && git cat-file -e '$root^{commit}' && git reset -q --hard '$root' && git clean -fdq" \
        || { log "restore: cannot put the workspace at the checkpoint's root $root"; return 1; }
    log "restore: workspace at the checkpoint's root ${root:0:12} (clean)"
    (cd "$ARBOR" && "$PY" -m arbor restore --config "$CELL_DIR/arbor_config.json" --checkpoint "$n" --json) > "$out" 2>> "$LOGS/restore.err" \
        || { log "restore: arbor restore failed: $(tail -3 "$LOGS/restore.err" 2>/dev/null | tr '\n' ' ' | cut -c1-300)"; return 1; }
    log "restore: $(tr -d '\n' < "$out" | tr -s ' ' | cut -c1-300)"
    apply_kept_trees kept_trees || return 1
}

# The after of a campaign that ended in an earlier job (resume_or_start_over RESUME_AFTER): its kept tree, restored.
restore_after() {
    campaign_env || return 1
    restore_session
}

# Minutes from now to the resumed campaign's deadline: "<minutes> <new deadline epoch or -> <seconds lost>". Under a
# host Arbor's deadline is its first start + the budget (arbor/component.py, component.json deadline_epoch), so a break
# costs its time (resume_time wall); resume_time budget moves the deadline by the time since the last heartbeat.
campaign_remaining() {
    "$PY" - "$CELL_DIR/sessions/full/component.json" "$CELL_DIR/sessions/full/heartbeat.json" "${RESUME_TIME:-wall}" \
        "$CAMPAIGN_MINUTES" <<'PY'
import datetime as dt, json, sys, time
comp, hb, how, budget = sys.argv[1:5]
now = time.time()
try:
    last = dt.datetime.strptime(json.load(open(hb))["ts"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc).timestamp()
except Exception:
    last = now
lost = max(0, int(now - last))
try:
    deadline = float(json.load(open(comp))["deadline_epoch"])
except Exception:
    print(f"{int(budget)} - {lost}")      # no host deadline: Arbor's own clock.json keeps the spent budget
    sys.exit(0)
new = deadline + lost if how == "budget" else None
left = ((new or deadline) - now) / 60
print(f"{max(10, int(left))} {int(new) if new else '-'} {lost}")
PY
}

campaign() {
    campaign_env || return 1
    analysis_extras
    arbor_check || return 1                     # again, right before the start, with the run's own flags
    arbor_flags
    # Arbor checks time_budget_minutes only before an iteration starts, and a standalone agent turn may run 240 min
    # (arbor/component.py STANDALONE_TURN_MINUTES): campaign smoke job 300088 asked for 20 min and was still in its
    # first iteration's dossier:measure at the 140-min job limit. The hard stop is ours: SIGTERM at the budget (Arbor
    # stops its own server, records the iteration as not measured, writes exit.json), KILL 15 min later, so the
    # `after` phase keeps its time.
    # `arbor run` writes its output to node-local disk only (#74, jiawei c9996: the launcher's last lines, its stop
    # signals, exit codes and tracebacks, must survive shared storage that stops taking writes); a copy loop puts it in
    # logs/campaign.log every 30 s, so Arbor never waits on shared storage
    local minutes=$CAMPAIGN_MINUTES
    if [ -n "${RESUMED:-}" ] && [ -f "$CELL_DIR/sessions/full/session.json" ]; then   # resume_or_start_over
        restore_session || return 1
        local rem; rem=$(campaign_remaining) || { log "campaign: resume: no deadline to resume to"; return 1; }
        read -r minutes newdl lost <<< "$rem"
        if [ "$newdl" != - ]; then   # resume_time budget: the time the break took is given back (Arbor inbox `deadline`)
            (cd "$ARBOR" && "$PY" -m arbor send --config "$CELL_DIR/arbor_config.json" --kind deadline \
                --body "{\"epoch\": $newdl}" --from arbor-ci-resume) >> "$LOGS/runner.log" 2>&1 \
                || { log "campaign: resume: the deadline message failed"; return 1; }
        fi
        log "campaign: resumed (attempt $RESUMED): Arbor continues its session; ${lost} s since its last heartbeat;" \
            "${minutes} min to its deadline (resume_time ${RESUME_TIME:-wall})"
    fi
    ( while :; do cp "$NL_LOG/campaign.log" "$LOGS/campaign.log" 2>/dev/null; sleep 30; done ) &
    local copier=$!
    # the other editable trees' KEEPs are in no Arbor checkpoint: saved every 30 min too, so a resume restores them
    ( while sleep 1800; do save_trees >/dev/null 2>&1; done ) &
    local saver=$!
    (cd "$ARBOR" && timeout --signal=TERM --kill-after=15m "${minutes}m" \
        "$PY" -m arbor run "${ARBOR_FLAGS[@]}" --cooldown 30) > "$NL_LOG/campaign.log" 2>&1
    local rc=$?
    kill "$copier" "$saver" 2>/dev/null; cp "$NL_LOG/campaign.log" "$LOGS/campaign.log"
    echo "$rc $(date -u +%FT%TZ)" > "$NL_LOG/arbor_rc"
    log "campaign: arbor run rc=$rc$([ $rc = 124 ] && echo " (stopped by the runner at the ${CAMPAIGN_MINUTES}-min budget)")"
    local ex=$CELL_DIR/sessions/full/exit.json
    [ -f "$ex" ] && cp "$ex" "$CELL_DIR/campaign_exit.json" && log "campaign exit: $(tr -d '\n' < "$ex" | cut -c1-300)"
    [ -f "$ex" ] || { log "campaign wrote no exit.json"; return 1; }
    # into runner.log (brought home; campaign.log is not): a clean exit can hide that Arbor measured nothing (live
    # test of CI 45587499093: "Root baseline: not measured", GPU_COUNT); generate_report.py flags it
    local rb; rb=$(grep '^\[arbor\] Root baseline: ' "$NL_LOG/campaign.log" | grep -v ': serving ' | head -1 | cut -c1-300)
    log "campaign: ${rb:-no root baseline result line in campaign.log}"
    save_trees || log "campaign: saving the other editable trees failed (the kept tree cannot be rebuilt in full)"
    # A standalone run that ends on its own leaves its last iteration's server up (P6 job 301447: exit reason done,
    # then `after` found a server on $PORT and failed). Restart our container: every process in it ends (Arbor's
    # server too), its files stay (the kept framework tree, JIT caches). Then the GPUs must be free, as after
    # stop_server.
    docker restart -t 60 "$CONTAINER" >/dev/null || { log "campaign: docker restart $CONTAINER failed"; return 1; }
    local vram i
    for i in $(seq 1 24); do
        vram=$(rocm-smi --showmemuse 2>/dev/null | awk '/VRAM%/ {print $NF}' | sort -n | tail -1)
        [ "${vram:-0}" -le 1 ] && { log "campaign: container restarted (Arbor's processes ended), GPUs free"; return 0; }
        sleep 5
    done
    log "campaign: container restarted but a GPU still holds memory (VRAM ${vram}%)"; return 1
}

case "$MODE" in
    smoke) run_phase fetch fetch; run_phase prepare prepare; run_phase smoke measure smoke "$DUR_SMOKE" "$NQ_SMOKE" ;;
    full)  run_phase fetch fetch; run_phase prepare prepare; run_phase before measure before "$DUR_FULL" "$NQ_FULL"
           run_phase campaign campaign; [ -n "$RESUME_AFTER" ] && run_phase restore restore_after
           run_phase after measure after "$DUR_FULL" "$NQ_FULL" ;;
    campaign|campaign_smoke) run_phase fetch fetch; run_phase prepare prepare; run_phase campaign campaign ;;
    # the before ran as its own baseline run; the after must follow the campaign in this job (the kept tree)
    campaign_after) run_phase fetch fetch; run_phase prepare prepare; run_phase campaign campaign
           [ -n "$RESUME_AFTER" ] && run_phase restore restore_after   # resumed after a campaign that ended earlier
           run_phase after measure after "$DUR_FULL" "$NQ_FULL" ;;
    bench) run_phase fetch fetch; run_phase prepare prepare; run_phase bench bench_sweep ;;
    baseline) run_phase fetch fetch; run_phase prepare prepare; run_phase before measure before "$DUR_FULL" "$NQ_FULL" ;;
    # the after of a campaign that ran elsewhere: its saved kept tree applied in prepare (apply_kept)
    after) run_phase fetch fetch; run_phase prepare prepare; run_phase after measure after "$DUR_FULL" "$NQ_FULL" ;;
    # accuracy as CI's evals take it (arbor-continuous, 2026-12-03): the pristine recipe, or a kept tree applied in prepare
    accept) run_phase fetch fetch; run_phase prepare prepare; run_phase accept accept accept "$NQ_FULL" ;;
    # the short-prompt probe on PROBE_BOOTS fresh processes of one tree (pristine, or a kept tree applied in prepare)
    probe) run_phase fetch fetch; run_phase prepare prepare; run_phase probe probe_boots ;;
    *) die "unknown MODE '$MODE'" ;;
esac
echo done > "$CELL_DIR/state"; PHASE=end; log "cell $CELL: all phases done"
