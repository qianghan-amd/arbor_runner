#!/bin/bash
# arbor-ci campaign resume GPU RE-SMOKE 3 (smoke 2 with the fixed KEEP trigger, 3b27b8c; master 2026-12-05 05:10Z) (Qiang 2026-12-04 merge gate; branch feat/campaign-resume @ 4489b11),
# hold 374644 node2 v3-128 (idle after c58 aborted; master 03:50Z).
# 1. run the cell (mode full, 480-min campaign, benches 900 s, resume_time budget) in the background;
# 2. at its first KEEP only (once the checkpoint after it is written; none by 12:30Z: stop, KEEP not shown): snapshot,
#    kill the runner and every process below it (timeout, Arbor, its agents) and remove the container: a node loss as
#    the runner sees it;
# 3. start the runner again on this node (a new container): it must resume, restore Arbor's checkpoint and continue
#    the session; once Arbor has written a checkpoint after the resume (iteration N+1 done), or at 13:30Z, the runner
#    is stopped the same way: node2 is needed for cycle 1's TP4 AFTER points after c6's campaign (~14:17Z).
d=/shared_nfs/qiangh/arbor_ab/runs/20261205-050614_fd94274c_resume-smoke3/muse_spark__c16_tput
S=$d/smoke; mkdir -p $S $d/logs
say() { echo "$(date -u +%FT%TZ) $*" | tee -a $S/smoke.log; }
epoch() { date -u -d "$1" +%s; }
tree() { local p=$1 c; echo $p; for c in $(ps -eo pid=,ppid= | awk -v p=$p '$2 == p {print $1}'); do tree $c; done; }
stop_runner() {   # stop_runner <runner pid>: its whole tree, then the container
    local victims; victims=$(tree $1 | sort -u | tr '\n' ' ')
    ps -o pid=,args= -p $(echo $victims | tr ' ' ',') 2>/dev/null | cut -c1-160 >> $S/killed_processes.txt
    for p in $victims; do kill -9 $p 2>/dev/null; done
    docker rm -f $CONT >/dev/null 2>&1
    sleep 20
    say "stopped: $(echo $victims | wc -w) processes; container $CONT $(docker ps -a --format '{{.Names}}' | grep -cx $CONT) (0 = gone); state $(cat $d/state)"
}
for i in $(seq 1 40); do v=$(rocm-smi --showmemuse 2>/dev/null | awk '/VRAM%/ {s = 1; x = $NF + 0; if (x > m) m = x} END {print (s ? int(m + 0.999) : 100)}'); [ "${v:-100}" -le 2 ] && break; sleep 15; done
[ "${v:-100}" -le 2 ] || { say "GPUs still busy after 10 min: not started"; exit 0; }
sed -i 's/^DUR_FULL=.*/DUR_FULL=900/' $d/cell.env      # smoke only: BEFORE/AFTER 900 s
say "start on $(hostname -s); $(grep -E '^(DUR_FULL|RESUME|RESUME_TIME|CAMPAIGN_MINUTES)=' $d/cell.env | tr '\n' ' ')"
date -u +%FT%TZ > $d/hold_start; hostname -s > $d/hold_node
CONT=$(sed -n 's/^CONTAINER=//p' $d/cell.env | tr -d "'\"")
bash $d/job.sbatch > $d/logs/hold.out 2>&1 &
RUNNER=$!
why=""
while :; do
    sleep 60
    if ! kill -0 $RUNNER 2>/dev/null; then why="the runner ended before a kill (state $(cat $d/state))"; break; fi
    if grep -q '^\[arbor\] KEEP: ' $d/logs/campaign.log 2>/dev/null; then
        k=$(awk '/=== Iteration/ {it = $0} /^\[arbor\] KEEP: / {print it; exit}' $d/logs/campaign.log | grep -o '[0-9]\+')   # the first KEEP's iteration (smoke 2: a -B200 window missed it, the KEEP came 352 lines after its header)
        l=$(cat $d/sessions/full/checkpoints/LATEST 2>/dev/null | grep -o '[0-9]\+' | sed 's/^0*//')
        [ -n "$k" ] && [ -n "$l" ] && [ "$l" -ge "$k" ] && { why="first KEEP (iteration $k), checkpoint $l written"; break; }
    fi
    if [ "$(date +%s)" -ge "$(epoch '2026-12-05 13:20')" ]; then why="13:20Z without a KEEP: stop"; break; fi
done
say "kill point: $why"
case "$why" in
    the\ runner\ ended*) say "smoke ends without a resume: $why"; exit 0 ;;
    13:20Z*) stop_runner $RUNNER; say "smoke ends without a resume: $why"; exit 0 ;;
esac
{
  echo "{\"at\": \"$(date -u +%FT%TZ)\", \"state\": \"$(cat $d/state)\", \"latest\": \"$(cat $d/sessions/full/checkpoints/LATEST)\","
  echo " \"heartbeat\": $(tr -d '\n' < $d/sessions/full/heartbeat.json),"
  echo " \"head\": \"$(docker exec $CONT bash -c 'cd /sgl-workspace/sglang && git rev-parse HEAD' 2>/dev/null)\","
  echo " \"keeps\": $(grep -ac '^\[arbor\] KEEP: ' $d/logs/campaign.log),"
  echo " \"last_iteration_line\": \"$(grep -a '=== Iteration' $d/logs/campaign.log | tail -1)\"}"
} > $S/prekill.json
docker exec $CONT bash -c 'cd /sgl-workspace/sglang && git log --oneline -8 && git diff --stat HEAD~1 HEAD | tail -3' > $S/prekill_git.txt 2>&1
cp $d/sessions/full/kept.json $S/prekill_kept.json 2>/dev/null
cp $d/logs/campaign.log $S/prekill_campaign.log 2>/dev/null
pre=$(cat $d/sessions/full/checkpoints/LATEST | grep -o '[0-9]\+' | sed 's/^0*//')
stop_runner $RUNNER
for i in $(seq 1 40); do v=$(rocm-smi --showmemuse 2>/dev/null | awk '/VRAM%/ {x = $NF + 0; if (x > m) m = x} END {print int(m + 0.999)}'); [ "${v:-100}" -le 2 ] && break; sleep 15; done
say "GPUs after the kill: VRAM ${v}%; resuming (the runner again, new container); checkpoint before the kill: $pre"
bash $d/job.sbatch > $d/logs/hold2.out 2>&1 &
RUNNER=$!
while kill -0 $RUNNER 2>/dev/null; do
    sleep 60
    l=$(cat $d/sessions/full/checkpoints/LATEST 2>/dev/null | grep -o '[0-9]\+' | sed 's/^0*//')
    if [ -n "$l" ] && [ "$l" -gt "${pre:-0}" ]; then
        docker exec $CONT bash -c 'cd /sgl-workspace/sglang && git log --oneline -8' > $S/postresume_git.txt 2>&1
        say "after the resume Arbor wrote checkpoint $l (> $pre): stopping the resumed runner"; break
    fi
    if [ "$(date +%s)" -ge "$(epoch '2026-12-05 15:30')" ]; then say "15:30Z: stopping the resumed runner"; break; fi
done
if kill -0 $RUNNER 2>/dev/null; then stop_runner $RUNNER; echo stopped > $d/hold_exit
else wait $RUNNER; echo $? > $d/hold_exit; fi
say "resumed runner ended: $(cat $d/hold_exit), state $(cat $d/state)"
grep -aE 'resume|restore|Resumed|deadline|campaign exit|FATAL' $d/logs/runner.log | tail -12 | tee -a $S/smoke.log
grep -a '=== Iteration\|No session.json\|Root baseline\|Resumed' $d/logs/campaign.log | head -6 | tee -a $S/smoke.log
