#!/bin/bash
# arbor-ab Muse Spark v1b campaign (CI 42879019953 c6_p90; campaign 240 min then the after with GSM8K on the kept tree), hold 374644 node0 v3-207 (master decision 12-02 15:45Z); 475 min at most
for i in $(seq 1 40); do v=$(rocm-smi --showmemuse 2>/dev/null | awk '/VRAM%/ {s = 1; x = $NF + 0; if (x > m) m = x} END {print (s ? int(m + 0.999) : 100)}'); [ "${v:-100}" -le 2 ] && break; echo "$(date -u +%FT%TZ) GPUs busy (VRAM ${v}%), waiting"; sleep 15; done
[ "${v:-100}" -le 2 ] || { echo "$(date -u +%FT%TZ) GPUs still busy after 10 min: not started"; exit 0; }
echo "$(date -u +%FT%TZ) GPUs idle (VRAM ${v}%) on $(hostname -s): starting"
# arbor-ci cell /shared_nfs/qiangh/arbor_ab/runs/20261202-154457_619dd4ce_v1b-musespark-c6p90-campaign/muse_spark__c6_p90 (scripts/arbor_ab/backends/slurm.py hold mode)
d=/shared_nfs/qiangh/arbor_ab/runs/20261202-154457_619dd4ce_v1b-musespark-c6p90-campaign/muse_spark__c6_p90
mkdir -p $d/logs; date -u +%FT%TZ > $d/hold_start; hostname -s > $d/hold_node
timeout --signal=TERM --kill-after=15m 475m bash $d/job.sbatch > $d/logs/hold.out 2>&1
echo $? > $d/hold_exit
