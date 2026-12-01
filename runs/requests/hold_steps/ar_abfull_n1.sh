#!/bin/bash
# arbor-ab Muse Spark FULL baseline (arbor-runner-16; Qiang 12-01): run 20261201-074122_619dd4ce_abbase-musespark-c16, 1760 min at most, hold 374644 node1
for i in $(seq 1 40); do v=$(rocm-smi --showmemuse 2>/dev/null | awk '/VRAM%/ {s = 1; x = $NF + 0; if (x > m) m = x} END {print (s ? int(m + 0.999) : 100)}'); [ "${v:-100}" -le 2 ] && break; echo "$(date -u +%FT%TZ) GPUs busy (VRAM ${v}%), waiting"; sleep 15; done
[ "${v:-100}" -le 2 ] || { echo "$(date -u +%FT%TZ) GPUs still busy after 10 min: not started"; exit 0; }
echo "$(date -u +%FT%TZ) GPUs idle (VRAM ${v}%) on $(hostname -s): starting"
# arbor-ci cell /shared_nfs/qiangh/arbor_ab/runs/20261201-074122_619dd4ce_abbase-musespark-c16/muse_spark__c16_tput (scripts/arbor_ab/backends/slurm.py hold mode)
d=/shared_nfs/qiangh/arbor_ab/runs/20261201-074122_619dd4ce_abbase-musespark-c16/muse_spark__c16_tput
mkdir -p $d/logs; date -u +%FT%TZ > $d/hold_start; hostname -s > $d/hold_node
timeout --signal=TERM --kill-after=15m 1760m bash $d/job.sbatch > $d/logs/hold.out 2>&1
echo $? > $d/hold_exit
