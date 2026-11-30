#!/bin/bash
# slurm_watch.sh: a cluster-side watcher for unattended windows, when the machine that runs poll_status.py is offline
# (2026-11-30: the laptop goes offline for ~15 h; local crons stop; user crontab is not allowed on Crusoe login nodes).
# It runs on a login node under setsid/nohup. One copy acts at a time: a mkdir lock on NFS with a heartbeat; a copy on
# the other login node takes over only when the heartbeat is older than STALE_S. It sleeps between passes and calls
# squeue/sacct/sbatch only, so it stays light on the login node (design.md section 6 keeps node work in jobs).
#
# It acts only on the cells in $W/items, one per line: "<cell remote dir> <job id> <resubmits>".
# - job held by Spur after 5 requeues (PENDING, reason JobHoldMaxRequeue): scancel, sbatch again
# - job over (sacct) in failed:fetch / failed:prepare: a node fault (no docker, broken containerd: v3-179, v3-202,
#   v3-194): sbatch again with that node excluded
# - job over with the runner still in a phase (killed, preempted without requeue, node lost): sbatch again; the runner
#   starts the cell over (runner.sh start_over)
# - done, cancelled, timeout, any other failure: stop watching it (a campaign or runner failure needs a person)
# A job must look over on two passes in a row before the watcher acts. At most MAX_RESUB resubmits per cell. PENDING for QOS limits, priority or resources is waiting: never acted on.
# A failed squeue/sacct call skips the pass (a scheduler hiccup must not cause a second job for a cell).
#
# Usage: slurm_watch.sh <watch dir> [--once]. Stop: touch <watch dir>/stop, or the deadline (<watch dir>/deadline,
# epoch seconds). Log: <watch dir>/watch.log; new job ids also in <cell>/watch_jobs.
set -u
W=$1; ONCE=${2:-}
INTERVAL=${INTERVAL:-600}; STALE_S=${STALE_S:-1800}; MAX_RESUB=${MAX_RESUB:-3}
ME="$(hostname -s) $$"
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

resubmit() {   # resubmit <cell dir> <resubmits so far> [node to exclude]: prints the new job id
    local d=$1 n=$2 bad=${3:-} ex id
    [ "$n" -ge "$MAX_RESUB" ] && { wlog "$d: not resubmitted (already $n times)"; return 1; }
    [ -n "$bad" ] && echo "$bad" >> "$d/watch_exclude"
    # sbatch's --exclude replaces the script's: give both lists
    ex=$( { grep -m1 '^#SBATCH --exclude=' "$d/job.sbatch" | cut -d= -f2 | tr ',' '\n'; cat "$d/watch_exclude" 2>/dev/null; } \
          | grep . | sort -u | paste -sd, )
    id=$(sbatch --parsable ${ex:+--exclude=$ex} "$d/job.sbatch" </dev/null 2>>"$W/watch.log") || { wlog "$d: sbatch failed"; return 1; }
    id=${id%%;*}
    echo "$(date -u +%FT%TZ) $id" >> "$d/watch_jobs"; echo "$id"
}

check() {   # one pass over $W/items; rewrites it
    local out="" d job n info st reason acct rs node new
    while read -r d job n; do
        [ -z "${d:-}" ] && continue
        # a CR (a file edited on Windows) made $((n + 1)) an arithmetic error, which aborts the whole pass
        job=${job%$'\r'}; n=${n%$'\r'}; [[ "$n" =~ ^[0-9]+$ ]] || n=0
        case "$job" in done|stop) out+="$d $job $n"$'\n'; continue ;; esac
        # </dev/null on every call here: the loop's stdin is the items file
        info=$(squeue -h -j "$job" -o "%T|%R" </dev/null 2>/dev/null) || { wlog "squeue failed: pass skipped"; return 1; }
        if [ -n "$info" ]; then
            st=${info%%|*}; reason=${info#*|}
            if [ "$st" = PENDING ] && [[ "$reason" == *JobHoldMaxRequeue* ]]; then
                wlog "$d: job $job held by Spur after 5 requeues: cancel and resubmit"
                scancel "$job" </dev/null
                if new=$(resubmit "$d" "$n"); then wlog "$d: resubmitted as $new"; job=$new; n=$((n + 1)); else job=stop; fi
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
        case "$st:$rs" in
            *:done) wlog "$d: job $job done"; job=done ;;
            *:cancelled) wlog "$d: job $job cancelled (runner state cancelled): stop"; job=stop ;;
            TIMEOUT:*) wlog "$d: job $job hit its time limit in '$rs': needs a person, stop"; job=stop ;;
            *:failed:fetch|*:failed:prepare)
                node=$(grep -o 'start on [^ ]*' "$d/logs/runner.log" 2>/dev/null | tail -1 | cut -d' ' -f3)
                wlog "$d: job $job $st in $rs on ${node:-?}: a node fault, resubmit without that node"
                if new=$(resubmit "$d" "$n" "$node"); then wlog "$d: resubmitted as $new"; job=$new; n=$((n + 1)); else job=stop; fi ;;
            *:failed:*) wlog "$d: job $job $st in $rs: needs a person, stop"; job=stop ;;
            *)
                wlog "$d: job $job $st with the runner in '${rs:-no state}' (killed, preempted or node lost): resubmit"
                if new=$(resubmit "$d" "$n"); then wlog "$d: resubmitted as $new"; job=$new; n=$((n + 1)); else job=stop; fi ;;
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
