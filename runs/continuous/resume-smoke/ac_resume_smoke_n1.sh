#!/bin/bash
# arbor-ci campaign resume GPU smoke (Qiang 2026-12-03; branch feat/campaign-resume), hold 374644 node1 v3-036.
# 1. run the cell (mode full, 240-min campaign, benches 900 s) in the background;
# 2. at its first KEEP (once the checkpoint after it is written), or at 02:45Z after any checkpoint: snapshot the state,
#    kill the runner and every process below it (timeout, Arbor, its agents) and remove the container:
#    a node loss as the runner sees it;
# 3. start the runner again on this node (a new container): it must resume (resume_or_start_over), restore Arbor's
#    checkpoint and continue the session; foreground until it ends or 06:15Z.
d=/shared_nfs/qiangh/arbor_ab/runs/20261203-222008_fd94274c_resume-smoke/muse_spark__c16_tput
S=$d/smoke; mkdir -p $S $d/logs
say() { echo "$(date -u +%FT%TZ) $*" | tee -a $S/smoke.log; }
epoch() { date -u -d "$1" +%s; }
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
    if [ "$(date +%s)" -ge "$(epoch '2026-12-04 02:45')" ] && [ -f $d/sessions/full/checkpoints/LATEST ] \
       && [ "$(cat $d/state)" = campaign ]; then why="02:45Z, no KEEP yet; checkpoint $(cat $d/sessions/full/checkpoints/LATEST)"; break; fi
    if [ "$(date +%s)" -ge "$(epoch '2026-12-04 05:30')" ]; then why="05:30Z without a kill point: stop"; break; fi
done
say "kill point: $why"
case "$why" in the\ runner\ ended*|05:30Z*)
    pkill -TERM -P $RUNNER 2>/dev/null; sleep 30; say "smoke ends without a resume: $why"; exit 0 ;;
esac
# snapshot before the kill
{
  echo "{\"at\": \"$(date -u +%FT%TZ)\", \"state\": \"$(cat $d/state)\", \"latest\": \"$(cat $d/sessions/full/checkpoints/LATEST)\","
  echo " \"heartbeat\": $(tr -d '\n' < $d/sessions/full/heartbeat.json),"
  echo " \"head\": \"$(docker exec $CONT bash -c 'cd /sgl-workspace/sglang && git rev-parse HEAD' 2>/dev/null)\","
  echo " \"keeps\": $(grep -ac '^\[arbor\] KEEP: ' $d/logs/campaign.log),"
  echo " \"last_iteration_line\": \"$(grep -a '=== Iteration' $d/logs/campaign.log | tail -1)\"}"
} > $S/prekill.json
cp $d/sessions/full/kept.json $S/prekill_kept.json 2>/dev/null
cp $d/logs/campaign.log $S/prekill_campaign.log 2>/dev/null
# the kill: the runner and every process below it (timeout, Arbor, its launcher workers, its agents), never anything
# else on the node; then the container (the server in it)
tree() { local p=$1 c; echo $p; for c in $(ps -eo pid=,ppid= | awk -v p=$p '$2 == p {print $1}'); do tree $c; done; }
victims=$(tree $RUNNER | sort -u | tr '\n' ' ')
say "killing the runner's tree: $(echo $victims | wc -w) processes"
ps -o pid=,args= -p $(echo $victims | tr ' ' ',') 2>/dev/null | cut -c1-160 > $S/killed_processes.txt
for p in $victims; do kill -9 $p 2>/dev/null; done
docker rm -f $CONT >/dev/null 2>&1
sleep 20
say "killed: processes left $(ps -eo pid= | wc -l); container $CONT $(docker ps -a --format '{{.Names}}' | grep -cx $CONT) (0 = gone); state $(cat $d/state)"
for i in $(seq 1 40); do v=$(rocm-smi --showmemuse 2>/dev/null | awk '/VRAM%/ {x = $NF + 0; if (x > m) m = x} END {print int(m + 0.999)}'); [ "${v:-100}" -le 2 ] && break; sleep 15; done
say "GPUs after the kill: VRAM ${v}%; resuming (the runner again, new container)"
left=$(( ($(epoch '2026-12-04 06:15') - $(date +%s)) / 60 ))
timeout --signal=TERM --kill-after=10m ${left}m bash $d/job.sbatch > $d/logs/hold2.out 2>&1
rc=$?; echo $rc > $d/hold_exit
say "resumed runner ended: exit $rc, state $(cat $d/state)"
grep -aE 'resume|restore|Resumed|campaign exit|AgentX status|FATAL' $d/logs/runner.log | tail -12 | tee -a $S/smoke.log
grep -a '=== Iteration\|No session.json\|Root baseline' $d/logs/campaign.log | head -5 | tee -a $S/smoke.log
