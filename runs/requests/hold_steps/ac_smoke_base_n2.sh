#!/bin/bash
# arbor-continuous: smoke 2, mode baseline c58 TP4 hicache pristine (one 3600 s AgentX), hold 374644 node2 v3-128; 240 min at most. Foreground; the result is logged at the end.
for i in $(seq 1 40); do v=$(rocm-smi --showmemuse 2>/dev/null | awk '/VRAM%/ {s = 1; x = $NF + 0; if (x > m) m = x} END {print (s ? int(m + 0.999) : 100)}'); [ "${v:-100}" -le 2 ] && break; echo "$(date -u +%FT%TZ) GPUs busy (VRAM ${v}%), waiting"; sleep 15; done
[ "${v:-100}" -le 2 ] || { echo "$(date -u +%FT%TZ) GPUs still busy after 10 min: not started"; exit 0; }
echo "$(date -u +%FT%TZ) GPUs idle (VRAM ${v}%) on $(hostname -s): starting; containers: $(docker ps --format '{{.Names}}' | tr '\n' ' ')"
d=/shared_nfs/qiangh/arbor_ab/runs/20261203-092636_a95813cd_smoke-base-c58/muse_spark__c58_tput
mkdir -p $d/logs; date -u +%FT%TZ > $d/hold_start; hostname -s > $d/hold_node
timeout --signal=TERM --kill-after=15m 240m bash $d/job.sbatch > $d/logs/hold.out 2>&1
rc=$?; echo $rc > $d/hold_exit
echo "$(date -u +%FT%TZ) ended: exit $rc, state $(cat $d/state 2>/dev/null)"
grep -aE 'kept|GSM8K|AgentX|failed|FATAL|real acceptance' $d/logs/runner.log | tail -10
