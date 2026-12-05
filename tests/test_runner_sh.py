"""Unit tests of scripts/runner/runner.sh functions, run in real bash with stubbed commands (no docker, no GPU).

Each test takes the function bodies from runner.sh as they are (no copy), defines stubs as bash functions (docker,
rocm-smi, sleep, hostname, in_c, the Arbor CLI), and checks files, return codes and log lines. Bugs these guard:
resume after a requeue (meta64 147783), SGLang slow to free GPU memory (meta64 149589), the launcher guard (#74),
the analysis extras install (#74 c10021).
"""
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from arbor_ab import REPO_ROOT

RUNNER = (REPO_ROOT / "scripts" / "runner" / "runner.sh").read_text(encoding="utf-8")


def find_bash():
    if os.name == "nt":   # not WSL's System32\bash.exe: Git Bash
        for c in (shutil.which("bash"), r"C:\Program Files\Git\bin\bash.exe", r"C:\Program Files\Git\usr\bin\bash.exe"):
            if c and "system32" not in c.lower() and Path(c).exists():
                return c
        return None
    return shutil.which("bash")


BASH = find_bash()
pytestmark = pytest.mark.skipif(BASH is None, reason="no bash")


def func(name):
    """The text of runner.sh's `name() {` ... first line that is exactly `}`."""
    m = re.search(rf"^{re.escape(name)}\(\) \{{.*?^\}}$", RUNNER, re.M | re.S)
    assert m, f"{name} not found in runner.sh"
    return m.group(0)


def attempt_paths():
    return re.search(r"^ATTEMPT_PATHS=.*$", RUNNER, re.M).group(0)


STUBS = r'''
log() { echo "[runner] $*" >> "$LOGS/runner.log"; echo "[runner] $*"; }
die() { log "FATAL ($PHASE): $*"; echo "failed:$PHASE" > "$CELL_DIR/state"; exit 1; }
sleep() { :; }
hostname() { echo testnode; }
'''


def run(tmp_path, body, env=None):
    cell = tmp_path / "cell"
    (cell / "logs").mkdir(parents=True, exist_ok=True)
    script = ("set -uo pipefail\n" + f"CELL_DIR={cell.as_posix()}\nLOGS=$CELL_DIR/logs\n" + STUBS + body + "\n")
    f = tmp_path / "t.sh"
    f.write_bytes(script.encode("utf-8"))
    # 900 s: a bash start can take minutes on a loaded Windows box (2026-11-26: two of these at 300 s timed out in a
    # 37-min suite run); the scripts themselves do no waiting (sleep is stubbed)
    p = subprocess.run([BASH, f.as_posix()], capture_output=True, text=True, timeout=900,
                       env={**os.environ, "MSYS_NO_PATHCONV": "1", **(env or {})})
    log = (cell / "logs" / "runner.log").read_text(encoding="utf-8") if (cell / "logs" / "runner.log").exists() else ""
    return p, cell, log


# ---- start_over -------------------------------------------------------------------------------------------------------

def start_over_body(setup, env=""):
    return (attempt_paths() + "\nRESUMED=; RESUME_AFTER=\n" + func("resume_or_start_over") + "\n" + env + "\n" + setup
            + "\nresume_or_start_over\necho rc=$? RESUMED=$RESUMED RESUME_AFTER=$RESUME_AFTER\n")


CAMPAIGN_BROKE = ("mkdir -p $CELL_DIR/phases $CELL_DIR/before $CELL_DIR/sessions/full/checkpoints $CELL_DIR/arbor "
                  "$CELL_DIR/kept_trees\n"
                  "for x in fetch prepare before; do touch $CELL_DIR/phases/$x.start $CELL_DIR/phases/$x.done; done\n"
                  "touch $CELL_DIR/phases/campaign.start; echo campaign > $CELL_DIR/state; echo c > $LOGS/campaign.log\n"
                  "echo 0007 > $CELL_DIR/sessions/full/checkpoints/LATEST\n"
                  "echo '{\"ts\": \"2026-12-03T22:00:00Z\", \"iteration\": 8}' > $CELL_DIR/sessions/full/heartbeat.json\n")


def test_resume_on_the_same_node_keeps_the_session_and_the_before(tmp_path):
    # Qiang 2026-12-03: a campaign that broke resumes from its Arbor checkpoint; same node: BEFORE and bars stay
    p, cell, log = run(tmp_path, start_over_body(CAMPAIGN_BROKE + "log 'campaign: start on testnode job=1'"))
    assert "rc=0 RESUMED=1 RESUME_AFTER=" in p.stdout, p.stdout + p.stderr
    a = cell / "attempts" / "1"
    assert (cell / "sessions" / "full" / "checkpoints" / "LATEST").exists() and (cell / "arbor").is_dir()
    assert (cell / "before").is_dir() and (cell / "phases" / "before.done").exists() and (cell / "kept_trees").is_dir()
    assert not (cell / "phases" / "fetch.done").exists() and (a / "phases" / "prepare.done").exists()   # node work again
    assert not (cell / "phases" / "campaign.start").exists() and (a / "logs" / "campaign.log").exists()
    r = json.loads((a / "resume.json").read_text())
    assert (r["crossed_nodes"], r["from_node"], r["to_node"], r["checkpoint"], r["broken_phase"]) == (
        False, "testnode", "testnode", "0007", "campaign")
    assert "resuming on testnode from Arbor checkpoint 0007" in log and "crossed" not in log


def test_resume_on_another_node_measures_the_before_again(tmp_path):
    p, cell, log = run(tmp_path, start_over_body(CAMPAIGN_BROKE + "log 'campaign: start on nodeA job=1'"))
    assert "rc=0 RESUMED=1" in p.stdout, p.stdout + p.stderr
    a = cell / "attempts" / "1"
    assert not (cell / "before").exists() and (a / "before").is_dir() and (a / "phases" / "before.done").exists()
    assert (cell / "sessions" / "full").is_dir()                               # the campaign continues all the same
    assert json.loads((a / "resume.json").read_text())["crossed_nodes"] is True
    assert "crossed nodes: the BEFORE is measured again here" in log


def test_resume_same_node_or_never_starts_over(tmp_path):
    p, cell, log = run(tmp_path, start_over_body(CAMPAIGN_BROKE + "log 'campaign: start on nodeA job=1'", "RESUME=same_node"))
    assert "rc=0 RESUMED= " in p.stdout and not (cell / "sessions").exists() and "resume same_node" in log
    p2, cell2, log2 = run(tmp_path / "n", start_over_body(CAMPAIGN_BROKE + "log 'campaign: start on testnode job=1'", "RESUME=never"))
    assert "rc=0 RESUMED= " in p2.stdout and not (cell2 / "sessions").exists() and "request resume: never" in log2


def test_resume_after_a_finished_campaign_restores_before_the_after(tmp_path):
    setup = CAMPAIGN_BROKE + ("touch $CELL_DIR/phases/campaign.done $CELL_DIR/phases/after.start; mkdir -p $CELL_DIR/after;"
                              " echo after > $CELL_DIR/state\nlog 'after: start on testnode job=1'")
    p, cell, _ = run(tmp_path, start_over_body(setup))
    assert "rc=0 RESUMED=1 RESUME_AFTER=1" in p.stdout, p.stdout + p.stderr
    assert (cell / "phases" / "campaign.done").exists() and not (cell / "after").exists()
    assert (cell / "attempts" / "1" / "after").is_dir()


def test_campaign_remaining_wall_and_budget(tmp_path):
    # Arbor's host deadline is first start + budget (component.json): wall keeps it, budget adds the time lost
    import time as _t
    now = int(_t.time())
    s = tmp_path / "cell" / "sessions" / "full"
    s.mkdir(parents=True)
    (s / "component.json").write_text(json.dumps({"deadline_epoch": now + 3600}))
    hb = _t.strftime("%Y-%m-%dT%H:%M:%SZ", _t.gmtime(now - 1200))
    (s / "heartbeat.json").write_text(json.dumps({"ts": hb}))
    py = f'PY="{sys.executable.replace(os.sep, "/")}"\nCAMPAIGN_MINUTES=1440\n'
    p, _, _ = run(tmp_path, py + func("campaign_remaining") + "\ncampaign_remaining\nRESUME_TIME=budget campaign_remaining\n")
    wall, budget = [l.split() for l in p.stdout.strip().splitlines()]
    assert 58 <= int(wall[0]) <= 60 and wall[1] == "-" and 1195 <= int(wall[2]) <= 1260, p.stdout + p.stderr
    assert 77 <= int(budget[0]) <= 80 and abs(int(budget[1]) - (now + 3600 + int(budget[2]))) <= 2


def test_campaign_resume_path_restores_then_runs_with_the_remaining_time():
    body = func("campaign")
    assert body.index("restore_session") < body.index("-m arbor run")
    assert 'timeout --signal=TERM --kill-after=15m "${minutes}m"' in body and "--kind deadline" in body
    assert "save_trees >/dev/null" in body and 'kill "$copier" "$saver"' in body
    assert "apply_kept_trees kept_trees" in func("restore_session") and "arbor restore" in func("restore_session")
    case = re.search(r"^\s*full\)(.*?);;", RUNNER, re.M | re.S).group(1)
    assert case.index("run_phase campaign") < case.index("run_phase restore restore_after") < case.index("run_phase after")


def test_start_over_first_attempt_moves_nothing(tmp_path):
    p, cell, _ = run(tmp_path, start_over_body("mkdir -p $CELL_DIR/phases"))
    assert "rc=0" in p.stdout and not (cell / "attempts").exists()


def test_start_over_archives_and_starts_fresh(tmp_path):
    setup = ("mkdir -p $CELL_DIR/phases $CELL_DIR/before $CELL_DIR/sessions/full $CELL_DIR/arbor $CELL_DIR/infx\n"
             "for x in fetch prepare before campaign; do touch $CELL_DIR/phases/$x.start $CELL_DIR/phases/$x.done; done\n"
             "touch $CELL_DIR/phases/after.start; echo after > $CELL_DIR/state; echo c > $LOGS/campaign.log\n"
             "log 'after: start on nodeA job=1'")
    p, cell, log = run(tmp_path, start_over_body(setup))
    assert "rc=0" in p.stdout, p.stderr
    a = cell / "attempts" / "1"
    assert (a / "phases" / "before.done").exists() and (a / "before").is_dir() and (a / "sessions" / "full").is_dir()
    assert (a / "logs" / "campaign.log").exists() and (a / "arbor").is_dir()
    assert (cell / "phases").is_dir() and not list((cell / "phases").iterdir())
    assert not (cell / "before").exists() and (cell / "infx").is_dir()          # shared trees stay
    assert "attempt 1 (on nodeA, stopped in after) moved to attempts/1/; starting over on testnode" in log


def test_start_over_leaves_a_done_cell(tmp_path):
    setup = "mkdir -p $CELL_DIR/phases; touch $CELL_DIR/phases/fetch.start; echo done > $CELL_DIR/state"
    p, cell, _ = run(tmp_path, start_over_body(setup))
    assert "rc=0" in p.stdout and not (cell / "attempts").exists()


def test_start_over_gives_up_after_max_attempts(tmp_path):
    setup = ("mkdir -p $CELL_DIR/phases $CELL_DIR/attempts/1 $CELL_DIR/attempts/2; touch $CELL_DIR/phases/fetch.start;"
             " echo fetch > $CELL_DIR/state")
    p, cell, log = run(tmp_path, start_over_body(setup))
    assert p.returncode == 1 and "rc=" not in p.stdout                          # die exits
    assert (cell / "state").read_text().strip() == "failed:restart"
    assert "attempt 4 of at most 3" in log and not (cell / "attempts" / "3").exists()


# ---- FATAL class: a FATAL in a campaign resumes only when it is infrastructure (Qiang 2026-12-05) ----------------------

# docker stub: NO_DAEMON=1 -> `docker info` fails; HAVE_CONTAINER=1 -> `docker container inspect` finds ours
DOCKER = ('docker() { case "$1" in info) [ -z "${NO_DAEMON:-}" ] ;; container) [ -n "${HAVE_CONTAINER:-}" ] ;;'
          ' *) return 1 ;; esac; }\nCONTAINER=ab_cell\n')


def fatal_then_restart(setup, msg, env=""):
    """The real fatal_class + die in a subshell (the job's FATAL), then the next job's resume_or_start_over."""
    return (attempt_paths() + "\nRESUMED=; RESUME_AFTER=\n" + func("resume_or_start_over") + "\n" + func("fatal_class")
            + "\n" + func("die") + "\n" + DOCKER + env + "\n" + setup + f"\n( die '{msg}' )\n"
            + "echo state=$(cat $CELL_DIR/state)\nresume_or_start_over\necho rc=$? RESUMED=$RESUMED\n")


IN_CAMPAIGN = CAMPAIGN_BROKE + "log 'campaign: start on testnode job=1'\nPHASE=campaign\n"


def fatal(cell):
    return json.loads(next(cell.glob("**/fatal.json")).read_text())


def test_fatal_container_gone_c6_is_infra_and_resumes(tmp_path):
    # c6 2026-12-04: another session's step removed our container; Arbor measured nothing, `docker restart` failed,
    # the runner died with only "phase returned non-zero"
    setup = IN_CAMPAIGN + "log 'campaign: docker restart ab_cell failed'"
    p, cell, log = run(tmp_path, fatal_then_restart(setup, "phase returned non-zero"))
    assert "state=failed:campaign" in p.stdout and "rc=0 RESUMED=1" in p.stdout, p.stdout + p.stderr
    a = cell / "attempts" / "1"
    f = json.loads((a / "fatal.json").read_text())
    assert (f["phase"], f["class"], f["why"]) == ("campaign", "infra", "container ab_cell is gone")
    assert not (cell / "fatal.json").exists() and (cell / "sessions" / "full" / "checkpoints" / "LATEST").exists()
    assert json.loads((a / "resume.json").read_text())["broken_phase"] == "failed:campaign"
    assert "resume: the FATAL was infrastructure (container ab_cell is gone)" in log


def test_fatal_docker_daemon_down_is_infra_and_resumes(tmp_path):
    p, cell, log = run(tmp_path, fatal_then_restart(IN_CAMPAIGN, "phase returned non-zero", "NO_DAEMON=1"))
    assert "rc=0 RESUMED=1" in p.stdout, p.stdout + p.stderr
    assert fatal(cell)["class"] == "infra" and "the docker daemon does not answer" in log


def test_fatal_docker_error_in_the_log_is_infra_and_resumes(tmp_path):
    setup = IN_CAMPAIGN + "log 'campaign: Error response from daemon: OCI runtime exec failed: unable to start'"
    p, cell, _ = run(tmp_path, fatal_then_restart(setup, "phase returned non-zero", "HAVE_CONTAINER=1"))
    assert "rc=0 RESUMED=1" in p.stdout, p.stdout + p.stderr
    f = fatal(cell)
    assert f["class"] == "infra" and "Error response from daemon" in f["why"]


def test_fatal_host_unreachable_is_infra_and_resumes(tmp_path):
    msg = "restore: ssh: connect to host crsuse2-m2m-v3-036 port 22: No route to host"
    p, cell, _ = run(tmp_path, fatal_then_restart(IN_CAMPAIGN, msg, "HAVE_CONTAINER=1"))
    assert "rc=0 RESUMED=1" in p.stdout, p.stdout + p.stderr
    assert fatal(cell)["class"] == "infra" and "No route to host" in fatal(cell)["why"]


def test_fatal_other_in_a_campaign_starts_over(tmp_path):
    setup = IN_CAMPAIGN + "log 'campaign: arbor run rc=1'"
    p, cell, log = run(tmp_path, fatal_then_restart(setup, 'campaign wrote no "exit.json"', "HAVE_CONTAINER=1"))
    assert "state=failed:campaign" in p.stdout and "rc=0 RESUMED=\n" in p.stdout, p.stdout + p.stderr
    a = cell / "attempts" / "1"
    f = json.loads((a / "fatal.json").read_text())                       # valid JSON with the quotes in the message
    assert (f["class"], f["why"]) == ("other", 'campaign wrote no "exit.json"')
    assert (a / "sessions" / "full").is_dir() and not (cell / "sessions").exists()      # started over
    assert "its campaign ended in a FATAL that is not infrastructure (other: campaign wrote no" in log


def test_failed_campaign_without_fatal_json_starts_over(tmp_path):
    # cells that failed before this rule have no fatal.json: the old policy (start over) holds for them
    setup = IN_CAMPAIGN + "echo failed:campaign > $CELL_DIR/state"
    body = (attempt_paths() + "\nRESUMED=; RESUME_AFTER=\n" + func("resume_or_start_over") + "\n" + setup
            + "\nresume_or_start_over\necho rc=$? RESUMED=$RESUMED\n")
    p, cell, log = run(tmp_path, body)
    assert "rc=0 RESUMED=\n" in p.stdout, p.stdout + p.stderr
    assert "not infrastructure (no class: no fatal.json)" in log


def test_fatal_infra_outside_the_campaign_still_starts_over(tmp_path):
    # the rule is for failed:campaign only: an infra FATAL in `after` starts over as before
    setup = IN_CAMPAIGN + "touch $CELL_DIR/phases/campaign.done\nPHASE=after"
    p, cell, log = run(tmp_path, fatal_then_restart(setup, "phase returned non-zero"))
    assert "state=failed:after" in p.stdout and "rc=0 RESUMED=\n" in p.stdout, p.stdout + p.stderr
    assert fatal(cell)["class"] == "infra" and "stopped in 'failed:after'" in log


def test_fatal_class_does_not_look_for_the_container_before_it_exists(tmp_path):
    # in fetch/prepare (and restart) there is no container yet: its absence is not a finding
    body = func("fatal_class") + "\n" + DOCKER + "PHASE=prepare\nfatal_class 'image pull failed'\nPHASE=campaign\nfatal_class x\n"
    p, _, _ = run(tmp_path, body)
    assert p.stdout.splitlines() == ["other image pull failed", "infra container ab_cell is gone"], p.stdout + p.stderr


# ---- stop_server ------------------------------------------------------------------------------------------------------

def stop_body(framework, vram_seq):
    """rocm-smi --showmemuse prints the next value of vram_seq (the last repeats); calls are counted."""
    seq = " ".join(str(v) for v in vram_seq)
    return f'''
FRAMEWORK={framework}; TAG=smoke; GPUS=0,1; CONTAINER=c; SERVER_UP=1
VR=({seq}); echo 0 > $CELL_DIR/calls
in_c() {{ return 0; }}
docker() {{ echo "PID ELAPSED COMMAND"; echo "123 01:00 python3 -m sglang.launch_server"; }}
rocm-smi() {{
  if [ "$1" = --showpids ]; then echo "4567 python3 1 2147483648"; return; fi
  local n; read -r n < $CELL_DIR/calls; echo $((n + 1)) > $CELL_DIR/calls   # builtins: forks are slow on Windows
  local i=$n; [ $i -ge ${{#VR[@]}} ] && i=$((${{#VR[@]}} - 1))
  echo "GPU[0]		: GPU Memory Allocated (VRAM%): ${{VR[$i]}}"
}}
{func("stop_server")}
stop_server; echo rc=$?
read -r calls < $CELL_DIR/calls; echo calls=$calls
'''


def test_stop_server_gpus_free(tmp_path):
    p, _, log = run(tmp_path, stop_body("vllm", [5, 3, 0]))
    assert "rc=0" in p.stdout and "calls=3" in p.stdout, p.stderr
    assert "smoke: server stopped, GPUs free" in log


@pytest.mark.skipif(os.name == "nt", reason="24-60 polls of forking pipes take minutes under Git Bash; Linux runs it")
@pytest.mark.parametrize("framework,tries", [("vllm", 24), ("sglang", 60)])
def test_stop_server_memory_held(tmp_path, framework, tries):
    # SGLang gets 300 s (60 polls), vLLM 120 s (24): meta64 149589 (hicache) held 2 % past 120 s
    p, _, log = run(tmp_path, stop_body(framework, [2]))
    assert "rc=1" in p.stdout and f"calls={tries}" in p.stdout, p.stderr
    assert "still holds memory (VRAM 2%)" in log
    assert "smoke: GPU processes: 4567 python3" in log and "smoke: left in the container: 123 01:00 python3" in log


# ---- arbor_check -----------------------------------------------------------------------------------------------------

def check_body(doc, launcher=None):
    py = Path(sys.executable).as_posix()
    lines = [f"CHECK_DOC='{json.dumps(doc)}'", f'REALPY="{py}"', "ARBOR=$CELL_DIR; OPT_OBJECTIVE=''",
             'pystub() { if [ "$1" = -m ]; then echo "$CHECK_DOC"; return 0; fi; "$REALPY" "$@"; }', "PY=pystub"]
    if launcher is not None:
        lines.append(f"ARBOR_LAUNCHER={launcher}")
    return "\n".join(lines) + "\n" + func("arbor_flags") + "\n" + func("arbor_check") + "\narbor_check; echo rc=$?\n"


OK = {"ok": True, "refused": [], "waits": [], "makeup": {"lacks": []}, "warnings": []}


@pytest.mark.parametrize("doc,launcher,rc", [
    ({**OK, "runs_under": "process"}, None, 0),
    ({**OK, "runs_under": "launcher"}, None, 0),       # the launcher is the default since #74 closed (1eef607)
    ({**OK, "runs_under": "launcher"}, "1", 0),
    ({**OK, "runs_under": "launcher"}, "0", 1),        # request arbor_standalone: one process only
    ({**OK, "runs_under": "process", "waits": ["gpu"]}, None, 1),
    ({**OK, "runs_under": "process", "makeup": {"lacks": ["x"]}}, None, 1),
    ({**OK, "ok": False}, None, 1),
])
def test_arbor_check(tmp_path, doc, launcher, rc):
    p, _, log = run(tmp_path, check_body(doc, launcher))
    assert f"rc={rc}" in p.stdout, (p.stdout, p.stderr)
    assert "[runner] arbor check rc=0" in log
    if launcher == "0":
        assert "not in one process: refused" in log


# ---- analysis_extras -------------------------------------------------------------------------------------------------

def test_analysis_extras_logs_versions(tmp_path):
    body = ('in_c() { echo "duckdb 2.0.1 pyarrow 23.0.1"; }\n' + func("analysis_extras") + "\nanalysis_extras; echo rc=$?\n")
    p, _, log = run(tmp_path, body)
    assert "rc=0" in p.stdout
    assert "analysis extras installed in the container (--no-deps): duckdb 2.0.1 pyarrow 23.0.1" in log


def test_analysis_extras_failure_is_not_fatal(tmp_path):
    body = ('in_c() { case "$1" in *"pip install"*) return 1;; *) echo "ERROR: no network";; esac; }\n'
            + func("analysis_extras") + "\nanalysis_extras; echo rc=$?\n")
    p, _, log = run(tmp_path, body)
    assert "rc=0" in p.stdout
    assert "analysis extras NOT installed" in log and "ERROR: no network" in log


# ---- agentx_bench ---------------------------------------------------------------------------------------------------

def test_agentx_bench_exports_gpu_count(tmp_path):
    # jobs 334497/334501 (2026-11-28): InferenceX client 7d826199's aggregation exits "Missing required environment
    # variable: GPU_COUNT"; Arbor's bench_agentx.sh does not set it, so the runner exports cell.env's GPU_COUNT
    py = Path(sys.executable).as_posix()
    stubs = (f'PY="{py}"\nGPU_COUNT=4; BENCH_TIMEOUT=60; CONTAINER=c; PORT=31400; MODEL_PATH=/m; MODEL_NAME=m; '
             'NUM_PROMPTS=10; TAG=bench; CIN=/workspace/exp/bench\n'
             'timeout() { shift; "$@"; }\n'
             'docker() { printf "%s\\n" "$@" > $CELL_DIR/docker_args; }\n')
    p, cell, log = run(tmp_path, stubs + func("agentx_bench") + f'\nagentx_bench 2 {(tmp_path / "out").as_posix()} '
                       '/workspace/exp/bench/c2\necho rc=$?\n')
    cmd = (cell / "docker_args").read_text()
    assert "GPU_COUNT=4;" in cmd and "CONCURRENCY=2 " in cmd and "bench_agentx.sh" in cmd, cmd
    assert "rc=1" in p.stdout and "no AgentX aggregate" in log   # the stub wrote no bench_output.json


# ---- bench_sweep (mode bench) -----------------------------------------------------------------------------------------

def test_bench_sweep_one_server_all_concurrencies_and_a_failure(tmp_path):
    # the real bench_sweep with its steps stubbed: one serve_up/stop_server, an agentx_bench per concurrency, the
    # failed one (4) does not stop the others, the phase fails, summary.json lists every concurrency
    py = Path(sys.executable).as_posix()
    stubs = (f'PY="{py}"\nBENCH_CONCS="1 4 16"; BENCH_DUR=300; NQ_BENCH=0\n'
             'serve_up() { OUT=$CELL_DIR/$1; CIN=/workspace/exp/$1; mkdir -p "$OUT"; echo serve_up >> $CELL_DIR/calls; }\n'
             'stop_server() { echo stop >> $CELL_DIR/calls; }\n'
             'gsm8k_eval() { echo "gsm8k $1" >> $CELL_DIR/calls; }\n'
             'phase_record() { echo "phase $*" >> $CELL_DIR/calls; }\n'
             'agentx_bench() { echo "bench $1 $3" >> $CELL_DIR/calls; mkdir -p "$2"; [ "$1" = 4 ] && return 1; '
             'echo "{\\"status\\": \\"ok\\", \\"total_throughput_per_gpu\\": $1000, \\"e2e_norm_intvty_p90\\": 9.5, '
             '\\"num_requests_successful\\": 9, \\"num_requests_total\\": 10}" > "$2/bench_output.json"; echo "{}" > "$2/agg.json"; }\n')
    p, cell, log = run(tmp_path, stubs + func("bench_sweep") + "\nbench_sweep\necho rc=$?\n")
    assert "rc=1" in p.stdout, p.stdout + p.stderr
    calls = (cell / "calls").read_text().splitlines()
    assert calls == ["serve_up", "bench 1 /workspace/exp/bench/c1", "bench 4 /workspace/exp/bench/c4",
                     "bench 16 /workspace/exp/bench/c16", "gsm8k 0", "stop", "phase 300 0 1 4 16"]
    s = json.loads((cell / "bench" / "summary.json").read_text())
    assert [(r["concurrency"], r["ok"]) for r in s["concurrencies"]] == [(1, True), (4, False), (16, True)]
    assert s["concurrencies"][2]["total_throughput_per_gpu"] == 16000 and "bench c4: ok=False" in log
    assert s["server_per_concurrency"] is False


def test_bench_sweep_restart_each_server_per_concurrency(tmp_path):
    # BENCH_RESTART=1: serve_up/stop_server around each concurrency, GSM8K once on the last server, each server log kept
    # in its c<N>/; a server that does not start (4) is still stopped (it may hold the GPUs) and the sweep goes on
    py = Path(sys.executable).as_posix()
    stubs = (f'PY="{py}"\nBENCH_CONCS="1 4 16"; BENCH_DUR=300; NQ_BENCH=5; BENCH_RESTART=1; N=0\n'
             'serve_up() { OUT=$CELL_DIR/$1; CIN=/workspace/exp/$1; mkdir -p "$OUT"; N=$((N+1)); echo "server $N" > "$OUT/server.log"; '
             'echo serve_up >> $CELL_DIR/calls; [ $N = 2 ] && return 1; true; }\n'
             'stop_server() { echo stop >> $CELL_DIR/calls; }\n'
             'gsm8k_eval() { echo "gsm8k $1" >> $CELL_DIR/calls; }\n'
             'phase_record() { echo "phase $*" >> $CELL_DIR/calls; }\n'
             'agentx_bench() { echo "bench $1" >> $CELL_DIR/calls; mkdir -p "$2"; '
             'echo "{\\"status\\": \\"ok\\", \\"total_throughput_per_gpu\\": $1000}" > "$2/bench_output.json"; echo "{}" > "$2/agg.json"; }\n')
    p, cell, log = run(tmp_path, stubs + func("bench_sweep") + "\nbench_sweep\necho rc=$?\n")
    assert "rc=1" in p.stdout, p.stdout + p.stderr
    calls = (cell / "calls").read_text().splitlines()
    assert calls == ["serve_up", "bench 1", "stop", "serve_up", "stop", "serve_up", "bench 16", "gsm8k 5", "stop",
                     "phase 300 5 1 4 16"]
    s = json.loads((cell / "bench" / "summary.json").read_text())
    assert [(r["concurrency"], r["ok"]) for r in s["concurrencies"]] == [(1, True), (4, False), (16, True)]
    assert s["server_per_concurrency"] is True and s["gsm8k_failed"] is False
    assert [(cell / "bench" / f"c{c}" / "server.log").read_text().strip() for c in (1, 4, 16)] == \
        ["server 1", "server 2", "server 3"]
    assert "server for concurrency 4 did not start" in log


def test_weights_mount_is_the_whole_hub():
    # 2026-12-01: Muse Spark's tokenizer.json -> models--X/blobs/<sha> -> <hub>/blobs/7a/<sha>; mounting only models--X
    # left it dangling in the container (sglang: "Couldn't instantiate the backend tokenizer")
    line = re.search(r'^\s*case "\$WEIGHTS_PATH" in .*esac$', RUNNER, re.M).group(0).strip()
    w = "/shared_nfs/huggingface/hub/models--amd--Muse-Spark-Open/snapshots/17159bf7"
    p = subprocess.run([BASH, "-c", f'WEIGHTS_PATH={w}; wroot=$WEIGHTS_PATH; {line}; echo "$wroot"'],
                       capture_output=True, text=True, timeout=900, env={**os.environ, "MSYS_NO_PATHCONV": "1"})
    assert p.stdout.strip() == "/shared_nfs/huggingface/hub", p.stdout + p.stderr


def test_campaign_after_runs_campaign_then_after():
    case = re.search(r"^\s*campaign_after\)(.*?);;", RUNNER, re.M | re.S).group(1)
    assert case.index("run_phase campaign campaign") < case.index("run_phase after measure after")
    assert "run_phase before" not in case
    assert '[ "$MODE" = campaign_after ]' in RUNNER   # gets the profiler build like the other campaign modes


def test_apply_kept_applies_the_saved_tree_and_the_kept_launch(tmp_path):
    # mode after (2026-12-01): the kept tree saved by export_kept_tree.py, applied to the image's framework tree
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "mod.py").write_bytes(b"A = 1\n")
    for a in (["init", "-q"], ["-c", "user.email=t@t", "-c", "user.name=t", "add", "-A"],
              ["-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "base"]):
        subprocess.run(["git", "-C", str(ws), *a], check=True)
    patch = ("diff --git a/mod.py b/mod.py\n--- a/mod.py\n+++ b/mod.py\n@@ -1 +1 @@\n-A = 1\n+A = 2\n")
    stubs = (f'WORKSPACE_ROOT={ws.as_posix()}\n'
             'in_c() { bash -c "$(echo "$1" | sed "s|/workspace/exp|$CELL_DIR|g")"; }\n'
             'git() { command git -c user.email=t@t -c user.name=t "$@"; }; export -f git\n')
    p, cell, log = run(tmp_path, stubs + func("apply_kept_trees") + "\n" + func("apply_kept") +"\nmkdir -p $CELL_DIR/kept\n"
                       f"printf '%s' '{patch}' > $CELL_DIR/kept/tree.patch\n"
                       "echo '{\"server_flags\": \"--x\", \"server_env\": {}}' > $CELL_DIR/kept/kept_arbor_config.json\n"
                       "apply_kept; echo rc=$?\n")
    assert "rc=0" in p.stdout, p.stdout + p.stderr
    assert (ws / "mod.py").read_text() == "A = 2\n" and '"--x"' in (ws / "arbor" / "config.json").read_text()
    assert "kept tree applied" in p.stdout and "kept: launch from kept_arbor_config.json" in log
    # a patch from another base refuses before touching anything
    (cell / "kept" / "tree.patch").write_text(patch.replace("-A = 1", "-A = 9"))
    p2, _, log2 = run(tmp_path, stubs + func("apply_kept_trees") + "\n" + func("apply_kept") +"\napply_kept; echo rc=$?\n")
    assert "rc=1" in p2.stdout and "does not apply" in log2 and (ws / "mod.py").read_text() == "A = 2\n"


def test_apply_kept_starts_from_the_campaigns_root_commit(tmp_path):
    # Muse Spark c16 (2026-12-02): Arbor's root (9578cb1) was older than the image's tree (c722c0a + 3 edited files), so
    # the patch did not apply to the image's tree; it applies to the root's tree, which run.json base_commit names
    ws = tmp_path / "ws"
    ws.mkdir()
    g = ["git", "-C", str(ws), "-c", "user.email=t@t", "-c", "user.name=t"]
    subprocess.run(g[:3] + ["init", "-q"], check=True)
    (ws / "mod.py").write_bytes(b"A = 1\n")
    subprocess.run(g + ["add", "-A"], check=True)
    subprocess.run(g + ["commit", "-q", "-m", "root"], check=True)
    root = subprocess.run(g + ["rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    (ws / "mod.py").write_bytes(b"A = 5\n")
    (ws / "img.py").write_bytes(b"I = 1\n")
    subprocess.run(g + ["add", "-A"], check=True)
    subprocess.run(g + ["commit", "-q", "-m", "image"], check=True)
    (ws / "gen.hip").write_bytes(b"old\n")   # untracked, written by the image's build; the patch creates it
    patch = ("diff --git a/mod.py b/mod.py\n--- a/mod.py\n+++ b/mod.py\n@@ -1 +1 @@\n-A = 1\n+A = 2\n"
             "diff --git a/gen.hip b/gen.hip\nnew file mode 100644\n--- /dev/null\n+++ b/gen.hip\n@@ -0,0 +1 @@\n+new\n")
    stubs = (f'WORKSPACE_ROOT={ws.as_posix()}\n'
             'in_c() { bash -c "$(echo "$1" | sed "s|/workspace/exp|$CELL_DIR|g")"; }\n'
             'git() { command git -c user.email=t@t -c user.name=t "$@"; }; export -f git\n')
    body = (stubs + func("apply_kept_trees") + "\n" + func("apply_kept") +"\nmkdir -p $CELL_DIR/kept\n"
            f"printf '%s' '{patch}' > $CELL_DIR/kept/tree.patch\n"
            "echo '{\"server_flags\": \"--x\", \"server_env\": {}}' > $CELL_DIR/kept/kept_arbor_config.json\n"
            f"echo '{{\"run_id\": \"r\", \"base_commit\": \"{root}\"}}' > $CELL_DIR/kept/run.json\n"
            "apply_kept; echo rc=$?\n")
    p, _, log = run(tmp_path, body)
    assert "rc=0" in p.stdout, p.stdout + p.stderr + log
    assert (ws / "mod.py").read_text() == "A = 2\n" and not (ws / "img.py").exists()   # the root's tree + the patch
    assert (ws / "gen.hip").read_text() == "new\n" and "1 untracked file(s) the patch creates were removed" in p.stdout
    # a root the image's repo lacks refuses before touching anything
    subprocess.run(g + ["reset", "-q", "--hard", "HEAD~2"], check=True)   # back to the image's commit (kept tree, launch)
    p2, _, log2 = run(tmp_path, body.replace(root, "f" * 40))
    assert "rc=1" in p2.stdout and "not in the image's framework repo" in log2 and (ws / "mod.py").read_text() == "A = 5\n"


def test_apply_kept_on_a_git_init_image_matches_the_root_tree(tmp_path):
    # Kimi K3.1 Pro (2026-12-05): the vLLM image's framework dir is no git repo; prepare commits it in each container, so
    # the campaign's root commit is never in a new one. The same files give the same tree hash (run.json root_tree).
    ws = tmp_path / "ws"
    ws.mkdir()
    g = ["git", "-C", str(ws), "-c", "user.email=other@t", "-c", "user.name=other"]
    subprocess.run(g[:3] + ["init", "-q"], check=True)
    (ws / "mod.py").write_bytes(b"A = 1\n")
    subprocess.run(g + ["add", "-A"], check=True)
    subprocess.run(g + ["commit", "-q", "-m", "baseline: framework as shipped (this container)"], check=True)
    tree = subprocess.run(g + ["rev-parse", "HEAD^{tree}"], capture_output=True, text=True, check=True).stdout.strip()
    patch = "diff --git a/mod.py b/mod.py\n--- a/mod.py\n+++ b/mod.py\n@@ -1 +1 @@\n-A = 1\n+A = 2\n"
    stubs = (f'WORKSPACE_ROOT={ws.as_posix()}\n'
             'in_c() { bash -c "$(echo "$1" | sed "s|/workspace/exp|$CELL_DIR|g")"; }\n'
             'git() { command git -c user.email=t@t -c user.name=t "$@"; }; export -f git\n')

    def body(rtree):
        return (stubs + func("apply_kept_trees") + "\n" + func("apply_kept") + "\nmkdir -p $CELL_DIR/kept\n"
                f"printf '%s' '{patch}' > $CELL_DIR/kept/tree.patch\n"
                "echo '{\"server_flags\": \"--x\", \"server_env\": {}}' > $CELL_DIR/kept/kept_arbor_config.json\n"
                f"echo '{{\"base_commit\": \"{'e' * 40}\", \"root_tree\": \"{rtree}\"}}' > $CELL_DIR/kept/run.json\n"
                "apply_kept; echo rc=$?\n")
    p, _, log = run(tmp_path, body("f" * 40))                      # another tree: refused, nothing touched
    assert "rc=1" in p.stdout and "is not its root tree " + "f" * 40 in log and (ws / "mod.py").read_text() == "A = 1\n"
    p, _, log = run(tmp_path, body(tree))
    assert "rc=0" in p.stdout, p.stdout + p.stderr + log
    assert f"HEAD's tree is the campaign's root tree {tree}: the patch goes on HEAD" in log
    assert (ws / "mod.py").read_text() == "A = 2\n" and "kept tree applied" in p.stdout


def test_runner_refuses_gsm8k_on_infx_layout_only_for_infx_lm_eval():
    line = re.search(r'^\s*if \[ "\$INFX_LAYOUT" = infx \] && .*$', RUNNER, re.M).group(0)
    assert '"${GSM8K_TOOL:-}" = infx_lm_eval' in line


def test_save_trees_keeps_the_diff_of_every_moved_editable_tree(tmp_path):
    # Muse Spark c1 24 h (2026-12-02): its KEEPs changed /sgl-workspace/aiter, which nothing saved; the container went
    g = lambda repo, *a: subprocess.run(["git", "-C", str(repo), "-c", "user.email=t@t", "-c", "user.name=t", *a],
                                        check=True, capture_output=True, text=True).stdout.strip()
    trees = {}
    for name in ("aiter", "flydsl"):
        repo = tmp_path / name
        repo.mkdir()
        g(repo, "init", "-q")
        (repo / "k.py").write_bytes(b"A = 1\n")
        g(repo, "add", "-A")
        g(repo, "commit", "-q", "-m", "start")
        trees[name] = [repo.as_posix(), g(repo, "rev-parse", "HEAD")]
    aiter = tmp_path / "aiter"
    (aiter / "k.py").write_bytes(b"A = 2\n")
    g(aiter, "commit", "-q", "-am", "keep")
    kept_aiter = g(aiter, "rev-parse", "HEAD")
    s = tmp_path / "cell" / "sessions" / "full"
    s.mkdir(parents=True)
    (s / "trees.json").write_text(json.dumps({"trees": {p: c for p, c in trees.values()}}))
    (s / "kept.json").write_text(json.dumps({"trees": {trees["aiter"][0]: kept_aiter, trees["flydsl"][0]: trees["flydsl"][1]}}))
    stubs = f'PY="{sys.executable.replace(os.sep, "/")}"\nin_c() {{ bash -c "$1"; }}\n'
    p, cell, log = run(tmp_path, stubs + func("save_trees") + "\nsave_trees; echo rc=$?\n")
    assert "rc=0" in p.stdout, p.stdout + p.stderr + log
    patches = sorted(x.name for x in (cell / "kept_trees").glob("*.patch"))
    assert len(patches) == 1 and "aiter" in patches[0]                      # flydsl did not move: no patch
    assert "+A = 2" in (cell / "kept_trees" / patches[0]).read_text()
    rows = json.loads((cell / "kept_trees" / "trees.json").read_text())["trees"]
    assert {r["path"].rsplit("/", 1)[-1]: r["kept"] == r["start"] for r in rows} == {"aiter": False, "flydsl": True}
    assert "other editable trees: 1 moved" in log
    # no trees.json: nothing to do
    shutil.rmtree(cell / "kept_trees")
    (s / "trees.json").unlink()
    p2, _, log2 = run(tmp_path, stubs + func("save_trees") + "\nsave_trees; echo rc=$?\n")
    assert "rc=0" in p2.stdout and "no other editable trees" in log2


def test_apply_kept_trees_applies_each_tree_patch_at_its_repository_top(tmp_path):
    # the aiter tree is a subdirectory (/sgl-workspace/aiter/aiter) of its repository; its patch has paths from the top
    g = lambda repo, *a: subprocess.run(["git", "-C", str(repo), "-c", "user.email=t@t", "-c", "user.name=t", *a],
                                        check=True, capture_output=True, text=True).stdout.strip()
    repo = tmp_path / "aiter"
    (repo / "aiter").mkdir(parents=True)
    g(repo, "init", "-q")
    (repo / "aiter" / "k.py").write_bytes(b"A = 1\n")
    g(repo, "add", "-A")
    g(repo, "commit", "-q", "-m", "image")
    patch = "diff --git a/aiter/k.py b/aiter/k.py\n--- a/aiter/k.py\n+++ b/aiter/k.py\n@@ -1 +1 @@\n-A = 1\n+A = 2\n"
    t = tmp_path / "cell" / "kept" / "trees"
    t.mkdir(parents=True)
    (t / "aiter.patch").write_bytes(patch.encode())
    (t / "trees.json").write_text(json.dumps({"trees": [
        {"path": (repo / "aiter").as_posix(), "start": "1", "kept": "2", "patch": "aiter.patch"},
        {"path": "/opt/flydsl", "start": "3", "kept": "3", "patch": None}]}))   # one line: the runner parses JSON (c1 rebuild)
    stubs = (f'PY="{sys.executable.replace(os.sep, "/")}"\n'
             'in_c() { bash -c "$(echo "$1" | sed "s|/workspace/exp|$CELL_DIR|g")"; }\n')
    p, cell, log = run(tmp_path, stubs + func("apply_kept_trees") + "\napply_kept_trees kept/trees; echo rc=$?\n")
    assert "rc=0" in p.stdout, p.stdout + p.stderr + log
    assert (repo / "aiter" / "k.py").read_text() == "A = 2\n" and "trees/aiter.patch applied" in log
    p2, _, log2 = run(tmp_path, stubs + func("apply_kept_trees") + "\napply_kept_trees kept/trees; echo rc=$?\n")   # again: refused
    assert "rc=1" in p2.stdout and "does not apply" in log2


def test_accept_mode_serves_with_real_acceptance_and_runs_the_ci_eval():
    case = re.search(r"^\s*accept\)(.*?);;", RUNNER, re.M | re.S).group(1)
    assert "run_phase accept accept accept \"$NQ_FULL\"" in case and "run_phase before" not in case
    body = func("accept")
    assert 'serve_up "$1" 0 real' in body and "agentx_bench" not in body and 'gsm8k_eval "$2"' in body
    assert re.search(r'^SIMULATE_KEYS="SGLANG_SIMULATE_ACC_LEN SGLANG_SIMULATE_ACC_METHOD SGLANG_SIMULATE_ACC_TOKEN_MODE"$',
                     RUNNER, re.M)
    assert "--unset" in func("serve_up") and "python3 -m infx.bench eval" in func("gsm8k_eval")
    assert "EVAL_ONLY=true" in func("gsm8k_eval") and "--concurrency $CONC" in func("gsm8k_eval")


def test_serve_cmd_unset_drops_env_keys():
    src = (REPO_ROOT / "scripts" / "runner" / "serve_cmd.py").read_text(encoding="utf-8")
    assert 'flag in ("--set", "--unset")' in src and "if k not in unset" in src


def test_apply_kept_merges_a_second_kept_tree_and_writes_the_launch_last(tmp_path):
    # arbor-continuous (2026-12-03): the cycle's two campaigns' kept trees, the second merged on the first
    ws = tmp_path / "ws"
    ws.mkdir()
    g = lambda *a: subprocess.run(["git", "-C", str(ws), "-c", "user.email=t@t", "-c", "user.name=t", *a],
                                  check=True, capture_output=True, text=True).stdout
    g("init", "-q")
    (ws / "a.py").write_bytes(b"A = 1\n")
    (ws / "b.py").write_bytes(b"B = 1\n")
    g("add", "-A")
    g("commit", "-q", "-m", "root")
    first = "diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-A = 1\n+A = 2\n"
    second = ("diff --git a/b.py b/b.py\n--- a/b.py\n+++ b/b.py\n@@ -1 +1 @@\n-B = 1\n+B = 2\n"
              "diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-A = 1\n+A = 3\n")
    cell = tmp_path / "cell"
    (cell / "kept" / "extra" / "1").mkdir(parents=True)
    (cell / "kept" / "tree.patch").write_bytes(first.encode())
    (cell / "kept" / "extra" / "1" / "tree.patch").write_bytes(second.encode())
    (cell / "kept" / "kept_arbor_config.json").write_text('{"server_flags": "--x", "server_env": {}}')
    shutil.copyfile(REPO_ROOT / "scripts" / "runner" / "merge_apply.py", cell / "merge_apply.py")
    stubs = (f'WORKSPACE_ROOT={ws.as_posix()}\n'
             f'python3() {{ "{sys.executable.replace(os.sep, "/")}" "$@"; }}; export -f python3\n'
             'in_c() { bash -c "$(echo "$1" | sed "s|/workspace/exp|$CELL_DIR|g")"; }\n'
             'git() { command git -c user.email=t@t -c user.name=t "$@"; }; export -f git\n')
    p, cell, log = run(tmp_path, stubs + func("apply_kept_trees") + "\n" + func("apply_kept") + "\napply_kept; echo rc=$?\n")
    assert "rc=0" in p.stdout, p.stdout + p.stderr + log
    assert (ws / "a.py").read_text() == "A = 2\n" and (ws / "b.py").read_text() == "B = 2\n"   # a.py: the first's
    assert "1 applied, 0 merged (3-way), 1 conflict(s) kept from the first tree: a.py" in p.stdout
    assert '"--x"' in (ws / "arbor" / "config.json").read_text()
    assert [r["result"] for r in json.loads((cell / "kept" / "extra" / "1" / "merge.json").read_text())["files"]] == [
        "applied", "conflict"]


def test_apply_kept_removes_untracked_rename_targets(tmp_path):
    # Muse Spark c6 cycle 1 (2026-12-04): the root -> image delta renames two files; the image has them untracked at the
    # new path, and git apply refused ("already exists in working directory"): rename/copy targets count as created
    ws = tmp_path / "ws"
    (ws / "old").mkdir(parents=True)
    g = ["git", "-C", str(ws), "-c", "user.email=t@t", "-c", "user.name=t"]
    subprocess.run(g[:3] + ["init", "-q"], check=True)
    (ws / "old" / "num.py").write_bytes(b"N = 1\n")
    subprocess.run(g + ["add", "-A"], check=True)
    subprocess.run(g + ["commit", "-q", "-m", "root"], check=True)
    root = subprocess.run(g + ["rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    (ws / "num.py").write_bytes(b"N = 1\n")   # untracked at the rename's target, as in the image
    patch = "diff --git a/old/num.py b/num.py\nsimilarity index 100%\nrename from old/num.py\nrename to num.py\n"
    stubs = (f'WORKSPACE_ROOT={ws.as_posix()}\n'
             'in_c() { bash -c "$(echo "$1" | sed "s|/workspace/exp|$CELL_DIR|g")"; }\n'
             'git() { command git -c user.email=t@t -c user.name=t "$@"; }; export -f git\n')
    body = (stubs + func("apply_kept_trees") + "\n" + func("apply_kept") + "\nmkdir -p $CELL_DIR/kept\n"
            f"printf '%s' '{patch}' > $CELL_DIR/kept/tree.patch\n"
            "echo '{\"server_flags\": \"--x\", \"server_env\": {}}' > $CELL_DIR/kept/kept_arbor_config.json\n"
            f"echo '{{\"run_id\": \"r\", \"base_commit\": \"{root}\"}}' > $CELL_DIR/kept/run.json\n"
            "apply_kept; echo rc=$?\n")
    p, _, log = run(tmp_path, body)
    assert "rc=0" in p.stdout, p.stdout + p.stderr + log
    assert (ws / "num.py").read_text() == "N = 1\n" and not (ws / "old" / "num.py").exists()
    assert "1 untracked file(s) the patch creates were removed" in p.stdout


def test_restore_session_puts_the_workspace_at_the_checkpoints_root_first(tmp_path):
    # resume smoke 2026-12-04: `arbor restore` refused a new container ("the workspace is not at its root (HEAD
    # c722c0a16098, root 9578cb1c63bb, with uncommitted changes)"): a fresh image tree is at the image's commit with
    # edits; Arbor's root is the repository's first commit. restore_session resets to the checkpoint's root first.
    ws = tmp_path / "ws"
    ws.mkdir()
    g = lambda *a: subprocess.run(["git", "-C", str(ws), "-c", "user.email=t@t", "-c", "user.name=t", *a],
                                  check=True, capture_output=True, text=True).stdout.strip()
    g("init", "-q")
    (ws / "a.py").write_bytes(b"A = 1\n")
    g("add", "-A")
    g("commit", "-q", "-m", "root")
    root = g("rev-parse", "HEAD")
    (ws / "a.py").write_bytes(b"A = 5\n")
    g("commit", "-q", "-am", "image")
    (ws / "a.py").write_bytes(b"A = 6\n")                                  # the image's own uncommitted edit
    (ws / "gen.hip").write_bytes(b"x\n")                                   # an untracked build output
    cell = tmp_path / "cell"
    cp = cell / "sessions" / "full" / "checkpoints"
    cp.mkdir(parents=True)
    (cp / "LATEST").write_text("0003")
    (cp / "0003.json").write_text(json.dumps({"history": {"root": root, "head": "h"}}))
    (cell / "attempts" / "1").mkdir(parents=True)
    # a stand-in for Arbor's restore with its precondition: HEAD at the root and a clean tree
    fake = tmp_path / "arbor" / "arbor"
    fake.mkdir(parents=True)
    (fake / "__init__.py").write_text("")
    (fake / "__main__.py").write_text(
        "import json, subprocess, sys\n"
        f"ws = {ws.as_posix()!r}\n"
        "head = subprocess.run(['git', '-C', ws, 'rev-parse', 'HEAD'], capture_output=True, text=True).stdout.strip()\n"
        "dirty = subprocess.run(['git', '-C', ws, 'status', '--porcelain'], capture_output=True, text=True).stdout.strip()\n"
        f"if head != {root!r} or dirty:\n"
        "    print('[arbor] restore refused: the workspace is not at its root', file=sys.stderr); sys.exit(2)\n"
        "print(json.dumps({'action': 'restored (exact history)', 'iteration': 3}))\n")
    stubs = (f'WORKSPACE_ROOT={ws.as_posix()}\nRESUMED=1\nARBOR={(tmp_path / "arbor").as_posix()}\n'
             f'PY="{sys.executable.replace(os.sep, "/")}"\n'
             'in_c() { bash -c "$1"; }\n'
             'git() { command git -c user.email=t@t -c user.name=t "$@"; }; export -f git\n')
    p, cell, log = run(tmp_path, stubs + func("apply_kept_trees") + "\n" + func("restore_session")
                       + "\nrestore_session; echo rc=$?\n")
    assert "rc=0" in p.stdout, p.stdout + p.stderr + log
    assert g("rev-parse", "HEAD") == root and not (ws / "gen.hip").exists() and (ws / "a.py").read_text() == "A = 1\n"
    assert f"restore: workspace at the checkpoint's root {root[:12]} (clean)" in log and "restored (exact history)" in log
    # a checkpoint without a root: refused before touching the workspace
    (cp / "0003.json").write_text(json.dumps({"history": {}}))
    p2, _, log2 = run(tmp_path, stubs + func("apply_kept_trees") + "\n" + func("restore_session")
                      + "\nrestore_session; echo rc=$?\n")
    assert "rc=1" in p2.stdout and "names no root commit" in log2


def test_restore_session_takes_the_newest_checkpoint_that_captured_a_tree(tmp_path):
    # Muse Spark c6 cycle 1 (2026-12-04): another session removed the container; passes 18-20 saved checkpoints with
    # tree None and no root, and `arbor restore` refuses LATEST then ("holds no tree"). The KEEPs are in 0017.
    ws = tmp_path / "ws"
    ws.mkdir()
    g = lambda *a: subprocess.run(["git", "-C", str(ws), "-c", "user.email=t@t", "-c", "user.name=t", *a],
                                  check=True, capture_output=True, text=True).stdout.strip()
    g("init", "-q")
    (ws / "a.py").write_bytes(b"A = 1\n")
    g("add", "-A")
    g("commit", "-q", "-m", "root")
    root = g("rev-parse", "HEAD")
    cell = tmp_path / "cell"
    cp = cell / "sessions" / "full" / "checkpoints"
    cp.mkdir(parents=True)
    (cp / "0017.json").write_text(json.dumps({"tree": {"files": {"tree.patch": "x"}}, "history": {"root": root}}))
    for n in ("0018", "0019", "0020"):
        (cp / f"{n}.json").write_text(json.dumps({"tree": None, "history": {}}))
    (cp / "LATEST").write_text("0020")
    (cell / "attempts" / "1").mkdir(parents=True)
    fake = tmp_path / "arbor" / "arbor"                    # a stand-in Arbor that records the checkpoint it was asked for
    fake.mkdir(parents=True)
    (fake / "__init__.py").write_text("")
    (fake / "__main__.py").write_text(
        "import json, sys\n"
        f"open({(tmp_path / 'argv').as_posix()!r}, 'w').write(' '.join(sys.argv[1:]))\n"
        "print(json.dumps({'action': 'restored (exact history)'}))\n")
    stubs = (f'WORKSPACE_ROOT={ws.as_posix()}\nRESUMED=1\nARBOR={(tmp_path / "arbor").as_posix()}\n'
             f'PY="{sys.executable.replace(os.sep, "/")}"\n'
             'in_c() { bash -c "$1"; }\n'
             'git() { command git -c user.email=t@t -c user.name=t "$@"; }; export -f git\n')
    p, _, log = run(tmp_path, stubs + func("apply_kept_trees") + "\n" + func("restore_session")
                    + "\nrestore_session; echo rc=$?\n")
    assert "rc=0" in p.stdout, p.stdout + p.stderr + log
    assert "checkpoint 20 captured no tree; restoring checkpoint 17, the newest that did" in log
    assert "--checkpoint 17" in (tmp_path / "argv").read_text()
    # no tree anywhere: LATEST, and Arbor says why it refuses (here the stand-in accepts it)
    (cp / "0017.json").write_text(json.dumps({"tree": None, "history": {"root": root}}))
    (cp / "0020.json").write_text(json.dumps({"tree": None, "history": {"root": root}}))
    p2, _, log2 = run(tmp_path, stubs + func("apply_kept_trees") + "\n" + func("restore_session")
                      + "\nrestore_session; echo rc=$?\n")
    assert "rc=0" in p2.stdout and "--checkpoint 20" in (tmp_path / "argv").read_text()
    assert log2.count("captured no tree") == 1                              # the runner.log line of the first run only


def test_probe_boots_probes_each_fresh_process_and_compares_every_pair(tmp_path):
    # Kimi K3.1 Pro c1 (2026-12-05): the short-prompt check was called noise; mode probe measures a tree against itself
    arbor = tmp_path / "arbor" / "arbor" / "measure"
    arbor.mkdir(parents=True)
    (arbor / "short_prompts.py").write_text(
        "import os\n"
        "GENERATOR, SEQUENTIAL, BATCHED = 'g/1', 'sequential', 'batched'\n"
        "def probe(base, prompts, seconds, model=None):\n"
        "    boot = int(open(os.environ['BOOT_FILE']).read())\n"
        "    outs = [{'id': p['id'], 'tokens': [1, boot if p['id'] == 's00' else 2]} for p in prompts]\n"
        "    return {'prompts': len(prompts), 'answered': len(outs), 'complete': True, 'outputs': outs}\n"
        "def compare(a, b):\n"
        "    oa = {o['id']: o['tokens'] for o in a['outputs']}; ob = {o['id']: o['tokens'] for o in b['outputs']}\n"
        "    return {'differ': sum(oa[i] != ob[i] for i in oa)}\n")
    cell = tmp_path / "cell"
    (cell / "probe").mkdir(parents=True)
    (cell / "probe" / "prompts.json").write_text(json.dumps({"prompts": [{"id": "s00"}, {"id": "s01"}, {"id": "b00"}]}))
    stubs = (f'ARBOR={(tmp_path / "arbor").as_posix()}\nPORT=1\nPROBE_BOOTS=3\n'
             f'PY="{sys.executable.replace(os.sep, "/")}"\n'
             f'export BOOT_FILE={(tmp_path / "boot").as_posix()}\n'
             'serve_up() { TAG=$1; OUT=$CELL_DIR/$1; mkdir -p $OUT; echo "${1##*_}" > $BOOT_FILE; '
             'echo up $1 >> $CELL_DIR/calls; }\n'
             'stop_server() { echo stop >> $CELL_DIR/calls; }\n'
             'phase_record() { echo "record $OUT" >> $CELL_DIR/calls; }\n')
    p, _, log = run(tmp_path, stubs + func("probe_boots") + "\nprobe_boots; echo rc=$?\n")
    assert "rc=0" in p.stdout, p.stdout + p.stderr + log
    calls = (cell / "calls").read_text().split("\n")
    assert [c for c in calls if c.startswith("up")] == ["up probe/boot_1", "up probe/boot_2", "up probe/boot_3"]
    assert calls.count("stop") == 3 and calls[-2] == f"record {cell.as_posix()}/probe/boot_3"
    s = json.loads((cell / "probe" / "summary.json").read_text())
    assert [x["boots"] for x in s["pairs"]] == [[1, 2], [1, 3], [2, 3]]
    assert all(x["sequential"] == 1 and x["batched"] == 0 for x in s["pairs"])   # s00 differs between every two boots
    assert s["sequential_differ"] == {"min": 1, "max": 1, "mean": 1}
    assert "probe: 3 boots, 3 pairs" in log
    # a rerun skips the boots already probed
    (cell / "calls").unlink()
    p, _, log = run(tmp_path, stubs + func("probe_boots") + "\nprobe_boots; echo rc=$?\n")
    assert "rc=0" in p.stdout and "up" not in (cell / "calls").read_text() and "probe: boot 1 done earlier" in log
