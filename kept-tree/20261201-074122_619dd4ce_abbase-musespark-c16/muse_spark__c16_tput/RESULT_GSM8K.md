# Real-acceptance GSM8K on this kept tree (2026-12-02, hold 374644)

The kept tree was rebuilt from this folder in a fresh container of the same image and served with
kept_arbor_config.json (TP4). The server env has no SGLANG_SIMULATE_ACC_*, so speculative decoding verifies for
real. GSM8K: 1319 questions, sglang few-shot, the same harness as the runner's after phases.

| | run | node | GSM8K | invalid | tput/GPU | e2e_norm P50 / P90 |
|---|---|---|---|---|---|---|
| kept tree (mode after) | 20261202-211813_619dd4ce_acc-musespark-c16-kept | v3-036 | **0.948** | 0.000 | 14090.37 | 52.10 / 23.13 |
| pristine recipe, reference (mode baseline) | 20261202-210716_619dd4ce_acc-musespark-c16-pristine | v3-207 | **0.948** | 0.000 | 11662.17 | 38.06 / 17.34 |

- Both pass the real-acceptance gate (>= 0.94). The kept tree's accuracy equals the pristine reference.
- Rebuild check: the rebuilt tree gives 14090 tput/GPU vs this campaign's own after, 14003 (same node v3-036, in the
  campaign's container): +0.6 %. The rebuild reproduces the kept tree's speed.
- How it was rebuilt (runner apply_kept, arbor-ci fb31fcb): the files of the campaign's root commit 9578cb1 first
  (the image's tree is c722c0a plus 3 edited files, not the root), then the 15 untracked hipified sources that the
  patch creates are removed, then `git apply tree.patch`. The result is 25 files changed vs the image.
