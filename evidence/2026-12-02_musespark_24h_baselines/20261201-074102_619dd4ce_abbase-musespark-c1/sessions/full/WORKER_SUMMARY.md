# Worker summary: round 1, iterations 2-26

The stretch ended on the deadline after iteration 26. The best e2e_norm_intvty_p90 is **67.11 at iteration 25, +8.9% on
the 61.64 baseline** (report bar scale 1.0). There were 5 KEEPs, but only iteration 25 changes what is served: it turns on
AITER_UA_SWA_SPLITK=1. KEEPs 6, 10, 17 and 22 land code behind switches that are off by default, so their metrics
(61.92, 62.77, 62.19, 63.13) are switch-off reruns of the baseline, not gains. **The master should know this first: two
earlier REVERTs (iterations 13 and 19) came from a harness artifact.** The short-prompt "second process" was the same warm
server probed again (ledger `short-prompt-check-warm-repeat`, `warm-repeat-greedy-flip`). That artifact killed
m-moe-decode's S5. The A+C MoE switch pair measured 65.51 (+6.3%) at iteration 13 and has no determinism defect
(`moe-decode-ac-nondeterminism`, iteration 20), so it can be retried.

## What held
- **SWA verify attention on the 3D split-K kernel with window tile pruning** (port of C5 it 7). It first served at
  iteration 19 (66.20, +7.4%) and was reverted only by the warm-repeat check. Iteration 21 re-landed it behind a switch:
  61.05, a REVERT on noise. Iteration 22 re-landed it again (63.13, off path 7/7 bitwise). Iteration 25 turned it on:
  **67.11 KEEP**. It works because it takes ~1.4 ms off the ~23.3 ms verify step (`swa-verify-3d-p90`). Cold and flushed
  probes are deterministic, 32/32 (iteration 23).
  - Caveat: iteration 25 also re-landed the off-by-default AITER_UA_VERIFY_PACK code. This was done on purpose so the
    harness would run a switch serve, which makes the short-prompt relaunch a real boot. It breaks one-change-at-a-time
    (`verify-pack-swa-disjoint`, `switch-serve-declared-existing`).
- **In-tree, off-by-default switches** (KEEPs with no measured gain): SGLANG_MUSE_ROUTER_TAIL (it 6), SGLANG_MUSE_FLYDSL_SMALLM
  (it 10) and SGLANG_MUSE_AITER_PRE_EXPERT_NORM (it 17). Each was checked bitwise or at high SNR offline, warmed, and
  checked for no JIT after health.

## What did not, and what it showed
- **m-moe-decode** (iterations 2-14):
  - **S1** (its 2-3): the reference harness reproduces the decode MoE region at 6655 us/step with real routing.
    In situ, each layer hits 8.35 distinct local experts, not the 14.2 of uniform routing
    (`moe-decode-s1-reference`, `moe-decode-insitu-distinct-experts`).
  - **Solo A/Bs:** A alone scored 62.34 (+0.7%, it 7) and C alone 62.72 (-0.1% per the reason, it 11). Both are
    inconclusive and inside the noise band. The report lists them under revisit.
  - **A+C together** (it 13): 65.51 and +7% mean gen throughput (154.1 -> 165.4 tok/s), reverted by the warm-repeat
    artifact (`moe-decode-ac-combined-ab`).
  - **Design B** (one-launch glue): slower than A, 19.7 vs 14.0 us/layer at M=8 (`moe-decode-b-handoff-cost`, it 12, 14).
  - **Dead ends:** grid compaction buys nothing (`moe-decode-c-grid-compaction`). K_UNROLL=32 crashes LLVM
    (`moe-decode-c-ku32-crash`). rocprofv3 hangs on the 108 GiB harness (`rocprofv3-harness-hang`).
- **m-boundary-ar** (iterations 15-18):
  - S1 found a 1.37 ms removable gap, provided a fused kernel hides the norms' 0.89 ms (`boundary-ar-norm-compute-hidden`).
  - Design C (AITER rms_norm) served at 61.49, -2.0%, and was reverted (it 18). Its expected ~126 us/step (~+0.4%)
    is below what one replay resolves (`boundary-ar-c-s5-expectation`), so the -2.0% is most likely noise. It is not
    evidence of a regression.
  - 3 of 12 plan items are done.
- **m-attn-full-verify-pack** (iterations 24, 26):
  - S4 (it 24) scored 62.40 (-1.2%) with the switch off, which is noise.
  - S5 (it 26) turned it on with SWA on and scored 65.66, -2.2% against the 67.11 bar.
  - The expected gain was ~0.6 ms/step, ~+2% (`verify-pack-s5-expectation`), smaller than one replay's resolution.
    One try is unresolved, not a refutation.

## The directions
- **Closed:** m-attn-swa-verify, done. The win is at iteration 25.
- **Left open:**
  - m-moe-decode: the map says its S5 was "killed", but the kill rested on the warm-repeat artifact (ledger
    `moe-decode-ac-nondeterminism`, it 20). The A+C pair is ready to re-serve.
  - m-attn-full-verify-pack: one S5 so far, -2.2%.
  - m-boundary-ar: status `plan` in directions.json. The report lists it as neither open nor closed. Items a.s2 onward
    remain.
  - Untouched: m-host-parallel-encode, m-prefill-attn-config, m-moe-ep-balance, m-host-sync, m-gemm8-tuned-rows,
    m-pooler-shard, m-qknorm-rope-kv, m-accept-tail, m-drafter-attn-splitk, m-prefill-graph, m-positions-add,
    m-frontend-flags, m-prefill-mixed-chunk, m-prefill-moe-config, m-attn-verify-fused, m-prefill-attn-kernel.
- **Proposed:** none.

## For the next map
- **Re-serve A+C** (SGLANG_MUSE_ROUTER_TAIL=1 + SGLANG_MUSE_FLYDSL_SMALLM=1) on top of the SWA split-K. It is the
  strongest unrealised lead: 65.51 at it 13 before SWA, ~1.1 ms/step offline.
- **Fix the harness first.** The short-prompt relaunch only really reboots after a switch serve (112 s vs 1.0 s,
  `short-prompt-relaunch-warm`). stop_own_server is missing its pid file in container mode (it 25 note). Until both
  are fixed, S5s depend on the switch-serve workaround.
- **Measurement noise:** one replay's P90 resolves only about ±9% (`moe-decode-c-s5-ab`). Sub-1 ms changes (C alone,
  pre_expert_norm, verify-pack) cannot be decided on P90 from one sample. Judge them by repeats or by server-log
  gen throughput.
- The next untouched ranks are m-host-parallel-encode (~+3.4% ceiling) and m-prefill-attn-config (C5 +3.8%). Neither
  has a measurement in this stretch.
