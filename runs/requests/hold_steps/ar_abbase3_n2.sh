#!/bin/bash
# arbor-ab Muse Spark baseline (arbor-runner-16; Qiang 11-30; relaunch 3 after the bench-env fix (WEKA_LOADER_OVERRIDE etc. from the c1 record)): run 20261201-061202_619dd4ce_abbase-musespark-c16, 740 min at most.
# Waits for curveuplift's go file /shared_nfs/qiangh/mywork/hold4/cvr6/ctrl/node2/ar_go (until 08:30Z), then for idle GPUs, then runs the cell.
G=/shared_nfs/qiangh/mywork/hold4/cvr6/ctrl/node2/ar_go; DL=$(date -u -d 2026-12-01T08:30:00Z +%s)
while [ ! -e $G ]; do [ $(date +%s) -gt $DL ] && { echo "$(date -u +%FT%TZ) no go file by 08:30Z: not started"; exit 0; }; sleep 30; done
echo "$(date -u +%FT%TZ) go file seen on $(hostname -s)"
for i in $(seq 1 40); do v=$(rocm-smi --showmemuse 2>/dev/null | awk '/VRAM%/ {s = 1; x = $NF + 0; if (x > m) m = x} END {print (s ? int(m + 0.999) : 100)}'); [ "${v:-100}" -le 2 ] && break; echo "$(date -u +%FT%TZ) GPUs busy (VRAM ${v}%), waiting"; sleep 15; done
[ "${v:-100}" -le 2 ] || { echo "$(date -u +%FT%TZ) GPUs still busy after 10 min: not started"; exit 0; }
echo "$(date -u +%FT%TZ) GPUs idle (VRAM ${v}%): starting"
# arbor-ci cell /shared_nfs/qiangh/arbor_ab/runs/20261201-061202_619dd4ce_abbase-musespark-c16/muse_spark__c16_tput (scripts/arbor_ab/backends/slurm.py hold mode)
d=/shared_nfs/qiangh/arbor_ab/runs/20261201-061202_619dd4ce_abbase-musespark-c16/muse_spark__c16_tput
mkdir -p $d/logs; date -u +%FT%TZ > $d/hold_start; hostname -s > $d/hold_node
timeout --signal=TERM --kill-after=15m 740m bash $d/job.sbatch > $d/logs/hold.out 2>&1
echo $? > $d/hold_exit
