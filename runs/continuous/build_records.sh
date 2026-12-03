#!/bin/bash
# arbor-continuous: the 7 Muse Spark MI355X SGLang CI point records, rebuilt from the pinned InferenceX files.
# Templates: CI drafts (run_from_ci.py, 2026-12-03) of runs 42879019953 (TP8 c6, c28) and 45752853760 (TP4 c58).
set -euo pipefail
cd "$(dirname "$0")/../.."
D=runs/continuous/infx-1e6dd5bc; T=runs/continuous/templates
python scripts/records_from_recipe.py --recipe $D/agentic.yaml --infx-commit 1e6dd5bc3e58962e33c8f70eae342744280ca271 \
  --golden $D/muse-spark-open-816b-a42b-nvfp4__dflash__muse-spark-open-dflash2__default-default.yaml --model muse_spark \
  --template 8=$T/muse_spark__c28_tp8_tput__ci42879019953.draft.json --template 4=$T/muse_spark__c58_tput__ci45752853760.draft.json \
  --point 8:6:c6_p90 --point 8:10:c10_p90 --point 8:28:c28_tp8_tput \
  --point 4:28:c28_tp4_tput --point 4:36:c36_tput --point 4:40:c40_tput --point 4:58:c58_tput \
  --out-dir runs/requests/continuous \
  --check c6_p90=$T/muse_spark__c6_p90__ci42879019953.draft.json \
  --check c28_tp8_tput=$T/muse_spark__c28_tp8_tput__ci42879019953.draft.json \
  --check c58_tput=$T/muse_spark__c58_tput__ci45752853760.draft.json
