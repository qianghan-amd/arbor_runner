#!/bin/bash
# arbor-continuous: write one hold ctrl-dir step that runs staged cells one after another on one node (a cycle's
# BEFORE cells, then its campaign). Each cell: idle-GPU check, its job.sbatch in the foreground with its own time
# limit, hold_exit and a result line in the step log. A cell that fails does not stop the next: the campaign still
# runs when a BEFORE point fails (its curve point is then missing, and the report says so).
# Usage: mkchain.sh <out.sh> <what> <hold node text> <remote cell dir>:<minutes> [...]
set -euo pipefail
out=$1 what=$2 node=$3
shift 3
{
cat <<STEP
#!/bin/bash
# arbor-continuous: $what, hold $node. $# cell(s) in order; each with its own time limit. Foreground.
run_cell() {   # run_cell <cell dir> <minutes>
    local d=\$1 min=\$2 i v
    for i in \$(seq 1 40); do v=\$(rocm-smi --showmemuse 2>/dev/null | awk '/VRAM%/ {s = 1; x = \$NF + 0; if (x > m) m = x} END {print (s ? int(m + 0.999) : 100)}'); [ "\${v:-100}" -le 2 ] && break; echo "\$(date -u +%FT%TZ) GPUs busy (VRAM \${v}%), waiting"; sleep 15; done
    [ "\${v:-100}" -le 2 ] || { echo "\$(date -u +%FT%TZ) \$d: GPUs still busy after 10 min: not started"; return 1; }
    echo "\$(date -u +%FT%TZ) \$d: starting on \$(hostname -s); containers: \$(docker ps --format '{{.Names}}' | tr '\n' ' ')"
    mkdir -p \$d/logs; date -u +%FT%TZ > \$d/hold_start; hostname -s > \$d/hold_node
    timeout --signal=TERM --kill-after=15m \${min}m bash \$d/job.sbatch > \$d/logs/hold.out 2>&1
    local rc=\$?; echo \$rc > \$d/hold_exit
    echo "\$(date -u +%FT%TZ) \$d: ended: exit \$rc, state \$(cat \$d/state 2>/dev/null)"
    grep -aE 'AgentX status|GSM8K|campaign exit|failed|FATAL' \$d/logs/runner.log | tail -4
}
STEP
for c in "$@"; do
    echo "run_cell ${c%:*} ${c##*:}"
done
echo 'echo "$(date -u +%FT%TZ) chain done"'
} > "$out"
bash -n "$out"
