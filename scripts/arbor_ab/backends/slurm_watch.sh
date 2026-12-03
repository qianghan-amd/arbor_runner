#!/bin/bash
# slurm_watch.sh: a cluster-side watcher for unattended windows, when the machine that runs poll_status.py is offline
# (2026-11-30: the laptop goes offline for ~15 h; local crons stop; user crontab is not allowed on Crusoe login nodes).
# It runs on a login node under setsid/nohup. One copy acts at a time: a mkdir lock on NFS with a heartbeat; a copy on
# the other login node takes over only when the heartbeat is older than STALE_S. It sleeps between passes and calls
# squeue/sacct/sbatch only, so it stays light on the login node (design.md section 6 keeps node work in jobs).
#
# It acts only on the cells in $W/items, one per line: "<cell remote dir> <job id | queued> <resubmits>".
# - "queued": submitted (in items order) once QUEUE_FREE of the user's QOS_LIMIT jobs in its QOS are free (gate())
# - a refused sbatch (QOS submit limit) is tried again next pass; the cell is never dropped for it
# - job held by Spur after 5 requeues (PENDING, reason JobHoldMaxRequeue): scancel, sbatch again
# - job over (sacct) in failed:fetch / failed:prepare: a node fault (no docker, broken containerd: v3-179, v3-202,
#   v3-194): sbatch again with that node excluded
# - job over with the runner still in a phase (killed, preempted without requeue, node lost): sbatch again; the runner
#   resumes the cell from its Arbor checkpoint or starts it over (runner.sh resume_or_start_over); a cell whose
#   request says resume same_node goes back to its node (--nodelist, waiting for it), not away from it
# - done, cancelled (by our cancel or a person's scancel), timeout, any other failure: stop watching it (a campaign or
#   runner failure needs a person)
# A job must look over on two passes in a row before the watcher acts. At most MAX_RESUB resubmits per cell. PENDING for QOS limits, priority or resources is waiting: never acted on.
# A failed squeue/sacct call skips the pass (a scheduler hiccup must not cause a second job for a cell).
#
# Usage: slurm_watch.sh <watch dir> [--once]. Stop: touch <watch dir>/stop, or the deadline (<watch dir>/deadline,
# epoch seconds). Log: <watch dir>/watch.log; new job ids also in <cell>/watch_jobs.
set -u
W=$1; ONCE=${2:-}
INTERVAL=${INTERVAL:-600}; STALE_S=${STALE_S:-1800}; MAX_RESUB=${MAX_RESUB:-16}   # 16: node faults and launch failures used 5 in 4 h on 11-30
QOS_LIMIT=${QOS_LIMIT:-4}; QUEUE_FREE=${QUEUE_FREE:-2}   # gate() for queued cells
MAX_LAUNCH_RESTARTS=${MAX_LAUNCH_RESTARTS:-2}            # a pending job relaunched this often: move it off its node
# the lock owner: $$ alone is not unique (a job step runs in its own PID namespace: pid 1 on v3-207, 2026-11-30)
ME="$(hostname -s) $$ $RANDOM$RANDOM"
# Update the deployed copy with a new file and mv, never in place: bash reads a running script from disk as it goes
wlog() { echo "$(date -u +%FT%TZ) [$ME] $*" >> "$W/watch.log"; }

lock() {   # 0 = this copy is the one that acts
    if mkdir "$W/lock" 2>/dev/null; then echo "$ME" > "$W/lock/owner"; touch "$W/lock/hb"; wlog "lock taken"; return 0; fi
    [ "$(cat "$W/lock/owner" 2>/dev/null)" = "$ME" ] && { touch "$W/lock/hb"; return 0; }
    local age=$(( $(date +%s) - $(stat -c %Y "$W/lock/hb" 2>/dev/null || echo 0) ))
    [ "$age" -gt "$STALE_S" ] || return 1
    wlog "lock of '$(cat "$W/lock/owner" 2>/dev/null)' is stale ($age s): taking over"
    rm -rf "$W/lock"; mkdir "$W/lock" 2>/dev/null || return 1
    echo "$ME" > "$W/lock/owner"; touch "$W/lock/hb"
}

submit() {   # submit <cell dir>: prints the new job id; 2 = sbatch refused (e.g. the QOS submit limit: retried next pass)
    local d=$1 ex id where
    # sbatch's --exclude replaces the script's: give both lists
    ex=$( { grep -m1 '^#SBATCH --exclude=' "$d/job.sbatch" | cut -d= -f2 | tr ',' '\n'; cat "$d/watch_exclude" 2>/dev/null; } \
          | grep . | sort -u | paste -sd, )
    where=${ex:+--exclude=$ex}
    # resume same_node (cell.env RESUME): back to the node the cell ran on (waiting for it), once it has run somewhere
    if grep -qx 'RESUME=same_node' "$d/cell.env" 2>/dev/null; then
        local node; node=$(grep -o 'start on [^ ]*' "$d/logs/runner.log" 2>/dev/null | tail -1 | cut -d' ' -f3)
        [ -n "$node" ] && where="--nodelist=$node"
    fi
    id=$(sbatch --parsable $where "$d/job.sbatch" </dev/null 2>>"$W/watch.log") \
        || { wlog "$d: sbatch refused: retry next pass"; return 2; }
    id=${id%%;*}
    echo "$(date -u +%FT%TZ) $id" >> "$d/watch_jobs"; echo "$id"
}

again() {   # again [node to exclude]: resubmit the cell of check()'s loop ($d, $job, $n); 1 = limit reached (stop)
    [ "$n" -ge "$MAX_RESUB" ] && { wlog "$d: not resubmitted (already $n times): stop"; job=stop; return 1; }
    [ -n "${1:-}" ] && echo "$1" >> "$d/watch_exclude"
    local new
    if new=$(submit "$d"); then wlog "$d: resubmitted as $new"; job=$new; n=$((n + 1)); fi
    return 0   # a refused sbatch keeps $job: the next pass tries again
}

gate() {   # gate <cell dir>: 0 = a queued cell may be submitted now. Only while QUEUE_FREE of the user's QOS_LIMIT jobs in
    # the cell's QOS are free: it takes at most one slot and leaves one to other projects (burst, offline window
    # 2026-11-30: 4 jobs per user, submitted or running, shared by every project of the user; master's order puts
    # arborrunner last)
    local q used
    q=$(grep -m1 '^#SBATCH --qos=' "$1/job.sbatch" | cut -d= -f2)
    used=$(squeue -u "$(id -un)" -h ${q:+-q "$q"} </dev/null 2>/dev/null | wc -l) || return 1
    [ $((QOS_LIMIT - used)) -ge "$QUEUE_FREE" ]
}

check() {   # one pass over $W/items; rewrites it
    local out="" d job n info st reason acct rs node new sc restarts
    while read -r d job n; do
        [ -z "${d:-}" ] && continue
        # a CR (a file edited on Windows) made $((n + 1)) an arithmetic error, which aborts the whole pass
        job=${job%$'\r'}; n=${n%$'\r'}; [[ "$n" =~ ^[0-9]+$ ]] || n=0
        case "$job" in done|stop) out+="$d $job $n"$'\n'; continue ;; esac
        if [ "$job" = queued ]; then   # not submitted yet: submit when the gate allows (order: as in items)
            if gate "$d" && new=$(submit "$d"); then wlog "$d: queued cell submitted as $new"; job=$new; fi
            out+="$d $job $n"$'\n'; continue
        fi
        # </dev/null on every call here: the loop's stdin is the items file
        info=$(squeue -h -j "$job" -o "%T|%R" </dev/null 2>/dev/null) || { wlog "squeue failed: pass skipped"; return 1; }
        if [ -n "$info" ]; then
            st=${info%%|*}; reason=${info#*|}
            if [ "$st" = PENDING ]; then
                # Spur retries a failed launch on the same node ("node has unfinished job cgroup cleanup", v3-120,
                # job 350715, 2026-11-30: Restarts=4) and holds the job after 5 (JobHoldMaxRequeue). Burst preemption
                # is a cancel, so Restarts > 0 here means launch failures: move away from that node early
                sc=$(scontrol show job "$job" </dev/null 2>/dev/null)
                restarts=$(echo "$sc" | grep -o 'Restarts=[0-9]*' | head -1 | cut -d= -f2)
                node=$(echo "$sc" | grep -o 'SchedNodeList=[^ ]*' | head -1 | cut -d= -f2)
                [[ "$node" =~ ^[A-Za-z0-9.-]+$ ]] || node=   # one plain host name only ("(null)" or a range: none)
                # Spur often names no node (352319, 352354: SchedNodeList empty). They failed right after 351100 was
                # preempted on v3-017: the freed node, its cgroup cleanup unfinished, is picked again. So fall back to
                # the node the cell's last job ran on
                [ -z "$node" ] && node=$(grep -o 'start on [^ ]*' "$d/logs/runner.log" 2>/dev/null | tail -1 | cut -d' ' -f3)
                if [[ "$reason" == *JobHoldMaxRequeue* ]] || [ "${restarts:-0}" -ge "$MAX_LAUNCH_RESTARTS" ]; then
                    wlog "$d: job $job launch failed ${restarts:-?} times (reason $reason) on ${node:-?}: cancel, resubmit without it"
                    touch "$d/.watch_ours_$job"; scancel "$job" </dev/null   # our cancel, not a person's (see below)
                    again "$node"
                fi
            fi
            out+="$d $job $n"$'\n'; continue
        fi
        # not in the queue: act only when sacct says the job is over
        acct=$(sacct -n -j "$job" -o JobID,State </dev/null 2>/dev/null) || { wlog "sacct failed: pass skipped"; return 1; }
        st=$(echo "$acct" | awk -v j="$job" '$1 == j {print $2; exit}')
        case "$st" in
            COMPLETED|FAILED|CANCELLED*|PREEMPTED|NODE_FAIL|TIMEOUT|OUT_OF_MEMORY|BOOT_FAIL) ;;
            *) wlog "$d: job $job not in the queue, sacct state '${st:-none}': wait"; out+="$d $job $n"$'\n'; continue ;;
        esac
        # over on two passes in a row before acting: a requeue in progress may show a job as over for a moment
        if [ ! -e "$d/.watch_over_$job" ]; then
            touch "$d/.watch_over_$job"; wlog "$d: job $job is $st: act next pass if still over"
            out+="$d $job $n"$'\n'; continue
        fi
        rs=$(cat "$d/state" 2>/dev/null)
        [ -e "$d/.watch_ours_$job" ] && st=OURS   # we cancelled it (held by Spur) and the resubmit was refused
        case "$st:$rs" in
            *:done) wlog "$d: job $job done"; job=done ;;
            OURS:*) wlog "$d: job $job (held, cancelled by this watcher): resubmit"; again ;;
            *:cancelled) wlog "$d: job $job cancelled (runner state cancelled): stop"; job=stop ;;
            # a person's scancel (a pending job has no runner state; Spur's scancel KILLs a running one): their call.
            # Spur's preemption reads PREEMPTED, not CANCELLED (Crusoe 334573, 2026-11-28)
            CANCELLED*:*) wlog "$d: job $job CANCELLED by a person in '${rs:-no state}': stop"; job=stop ;;
            TIMEOUT:*) wlog "$d: job $job hit its time limit in '$rs': needs a person, stop"; job=stop ;;
            *:failed:fetch|*:failed:prepare)
                node=$(grep -o 'start on [^ ]*' "$d/logs/runner.log" 2>/dev/null | tail -1 | cut -d' ' -f3)
                wlog "$d: job $job $st in $rs on ${node:-?}: a node fault, resubmit without that node"
                again "$node" ;;
            *:failed:*) wlog "$d: job $job $st in $rs: needs a person, stop"; job=stop ;;
            *)
                # without the node it ran on: a resubmit placed there again failed its launch 5 times ("unfinished job
                # cgroup cleanup": v3-017 for J1, v3-030 for J2, 2026-11-30), ~30 min lost each time
                node=$(grep -o 'start on [^ ]*' "$d/logs/runner.log" 2>/dev/null | tail -1 | cut -d' ' -f3)
                wlog "$d: job $job $st with the runner in '${rs:-no state}' (killed, preempted or node lost) on ${node:-?}: resubmit without it"
                again "$node" ;;
        esac
        out+="$d $job $n"$'\n'
    done < "$W/items"
    printf '%s' "$out" > "$W/items.tmp" && mv "$W/items.tmp" "$W/items"
}

mkdir -p "$W"; touch "$W/items"
if [ "$ONCE" = --once ]; then   # one pass; a lock it took is given back (a running copy keeps its own)
    if lock; then check; [ "$(cat "$W/lock/owner" 2>/dev/null)" = "$ME" ] && rm -rf "$W/lock"; fi
    exit 0
fi
DEADLINE=$(cat "$W/deadline" 2>/dev/null || echo 0)
echo $$ > "$W/watch.$(hostname -s).pid"
wlog "start: interval $INTERVAL s, deadline $(date -u -d "@$DEADLINE" +%FT%TZ)"
while [ "$(date +%s)" -lt "$DEADLINE" ] && [ ! -e "$W/stop" ]; do
    lock && check
    sleep "$INTERVAL"
done
wlog "exit ($([ -e "$W/stop" ] && echo 'stop file' || echo deadline))"
[ "$(cat "$W/lock/owner" 2>/dev/null)" = "$ME" ] && rm -rf "$W/lock"
rm -f "$W/watch.$(hostname -s).pid"
