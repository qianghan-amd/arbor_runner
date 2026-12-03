#!/bin/bash
# arbor-continuous: write a hold ctrl-dir step for one staged cell (same form as the arbor-ab hold steps):
# wait up to 10 min for idle GPUs, run the cell's job.sbatch in the foreground with a time limit, log the result.
# Usage: mkstep.sh <out.sh> <what> <hold node text> <remote cell dir> <minutes>
set -euo pipefail
out=$1 what=$2 node=$3 d=$4 min=$5
cat > "$out" <<STEP
#!/bin/bash
# arbor-continuous: $what, hold $node; $min min at most. Foreground; the result is logged at the end.
for i in \$(seq 1 40); do v=\$(rocm-smi --showmemuse 2>/dev/null | awk '/VRAM%/ {s = 1; x = \$NF + 0; if (x > m) m = x} END {print (s ? int(m + 0.999) : 100)}'); [ "\${v:-100}" -le 2 ] && break; echo "\$(date -u +%FT%TZ) GPUs busy (VRAM \${v}%), waiting"; sleep 15; done
[ "\${v:-100}" -le 2 ] || { echo "\$(date -u +%FT%TZ) GPUs still busy after 10 min: not started"; exit 0; }
echo "\$(date -u +%FT%TZ) GPUs idle (VRAM \${v}%) on \$(hostname -s): starting; containers: \$(docker ps --format '{{.Names}}' | tr '\n' ' ')"
d=$d
mkdir -p \$d/logs; date -u +%FT%TZ > \$d/hold_start; hostname -s > \$d/hold_node
timeout --signal=TERM --kill-after=15m ${min}m bash \$d/job.sbatch > \$d/logs/hold.out 2>&1
rc=\$?; echo \$rc > \$d/hold_exit
echo "\$(date -u +%FT%TZ) ended: exit \$rc, state \$(cat \$d/state 2>/dev/null)"
grep -aE 'kept|GSM8K|AgentX|failed|FATAL|real acceptance' \$d/logs/runner.log | tail -10
STEP
bash -n "$out"
