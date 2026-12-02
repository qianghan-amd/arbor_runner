# Result: Muse Spark v1b c6_p90 (CI 42879019953, TP8, Arbor 619dd4ce), hold 374644 node0 v3-207, 2026-12-02

**0 KEEPs: nothing to export.** The campaign hit its deadline after 2 iterations (1 REVERT). The kept tree is the
image with the record's launch, unchanged. This folder holds the run record, not a patch.

| | where | e2e_norm P90 | P50 | tput/GPU | intvty P90 | requests |
|---|---|---|---|---|---|---|
| BEFORE (job 375928, runner) | v3-140 | 28.63 | 242.06 | 5035.96 | 496.04 | |
| Arbor root (gate bench, 1 replay) | v3-207 | 30.68 | 252.23 | 5196.43 | | 955/1020 |
| AFTER (runner, same unchanged tree) | v3-207 | 28.03 | 256.38 | 5146.05 | 496.09 | 945/1010 |

- AFTER vs root, same node, same tree: -8.6 % on P90. Both measurements used the same server arguments (diffed:
  identical), the same env (apart from DURATION and the GPU list) and the same AgentX command (3600 s, conc 6,
  semianalysis_cc_traces_weka_062126). Decode speed is the same (TPOT P90 2.01 vs 2.02 ms). The gap is in the TTFT tail
  (P90 9.20 -> 9.90 s) and in which requests fell in the 3600 s window. This is the noise of one replay: Arbor's own
  worker summary gives about ±9 % for one P90 replay. v1 (v3-036) showed the same gap (root 33.24, after 30.65,
  -7.8 %), so a systematic part is not ruled out. Repeats would settle it.
- AFTER vs BEFORE: -2.1 % P90, on other nodes. The campaign kept nothing, so this is an A/A test.
- GSM8K 0.869 (1319 questions, sglang few-shot, 0 invalid) ran under the CI's **simulated** acceptance. The server
  env has SGLANG_SIMULATE_ACC_LEN=4.05, SGLANG_SIMULATE_ACC_METHOD=match-expected and
  SGLANG_SIMULATE_ACC_TOKEN_MODE=real-draft-token from the CI recipe. It is not a real-acceptance number, so do not
  check it against the 0.94 gate.
