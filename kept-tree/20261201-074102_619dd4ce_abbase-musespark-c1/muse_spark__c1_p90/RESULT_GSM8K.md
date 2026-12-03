# The c1 kept tree rebuilt with its aiter side, and its real-acceptance GSM8K (2026-12-03, Qiang via master)

NOT_REBUILDABLE.md (12-02) said the aiter edits were lost. They were not: the campaign agent saved its own aiter diffs.
The kept tree was rebuilt from them and measured on hold 374644 node1 v3-036.

## How it was rebuilt (arbor-ci runs/continuous/c1-rebuild/REBUILD.md, commit 4df0841)

- KEEPs (campaign.log): 6 router tail, 10 FlyDSL small-M tiles, 17 AITER rms_norm for pre_expert_norm (all SGLang,
  each behind a switch that is off); 22 AITER SWA verify 3D split-K (aiter, off); 25 AITER_UA_SWA_SPLITK=1 on in the
  launch, plus iteration 24's AITER verify packing re-landed (aiter, off).
- SGLang side: tree.patch.gz of this folder (Arbor's landed patch) and kept_arbor_config.json.
- aiter side, applied in order at /sgl-workspace/aiter: the scratch file eval/swa_verify/iter22_aiter.diff (KEEP 22),
  then sessions/full/iter_24/verify_pack/iter24_aiter.diff (re-landed by KEEP 25). Their blob ids chain (8218bf7 ->
  ca0444c -> d8b775f). Both applied cleanly to the image's aiter (runner apply_kept_trees).
- Caveat: Arbor also committed in the aiter repository at iterations 6 and 8 with no agent change; nothing of that is
  rebuilt. The measurement below shows nothing is missing.

## Result (one 3600 s AgentX replay each, real acceptance: no SGLANG_SIMULATE_ACC_*; GSM8K sglang few-shot 1319)

| | run | node | e2e_norm P90 | P50 | tput/GPU | GSM8K |
|---|---|---|---|---|---|---|
| 24 h BEFORE | 20261201-074102 before | v3-207 | 65.46 | 102.77 | 2,631.1 | - |
| 24 h AFTER (campaign's container) | 20261201-074102 after | v3-207 | 68.36 | 107.77 | 2,931.7 | - |
| pristine recipe | 20261203-180732_619dd4ce_c1rb-pristine | v3-036 | 62.87 | 102.45 | 2,638.0 | **0.949** |
| rebuilt kept tree (mode after) | 20261203-180709_619dd4ce_c1rb-after | v3-036 | **68.50** | 110.63 | 3,012.0 | **0.948** |

- Rebuild check: 68.50 vs the campaign's own 68.36 (+0.2 %), tput/GPU +2.7 % (other node): faithful.
- Same-node pair on v3-036: P90 62.87 -> 68.50 (+9.0 %), P50 +8.0 %, tput/GPU +14.2 %. The 24 h pair on v3-207 read
  +4.4 % P90; one P90 replay varies by about 5-9 %, so the c1 gain is between those.
- GSM8K: kept 0.948, pristine 0.949, both 0 invalid: no accuracy cost. Both pass our 0.94 gate and the CI floor 0.90.
