# Worker summary: round 1, iterations 2-24

The stretch ended at the deadline (`ended: deadline`). The best total_throughput is 14,250.9 at iteration 22, up from a
baseline of 11,596.0. That is +22.9 % on the report's scale of 1.0. There were 6 KEEPs. Three of them (iterations 5, 13
and 21) are S4 landings with the switch off by default. The other three (9, 15 and 22) turned a switch on and carry the
gain. The kernel lane finished three directions in a row: attention prefill, MoE prefill and attention verify. The
framework/config directions are almost untouched. The one exception is m-kv-swa-cold-lru, which got a single REVERT
inside the noise band (iteration 24, 14,113.7, −1.0 %).

**The master should know this first:** the harness's short-prompt relaunch does not stop the server in container mode,
because no PID file is written. A change that declares no new switch is therefore re-probed on the warm first server.
It fails the floor-0 short-prompt check with false differences. This caused the REVERTs at iteration 6 (12,216.1) and
iteration 14 (13,474.6) (ledger `harness-relaunch-no-pid-still-open`, `harness-s4-gives-fresh-second-probe`). Each was
then re-landed by declaring a dummy/extra switch. A person still needs to fix the relaunch.

## What held
- **Iteration 5 (KEEP, 11,664.7).** Design A packed prefill attention went into the tree behind
  `SGLANG_AITER_PREFILL_PACKED`, default off. This was S4: ≥54 dB vs stock, 0 JIT after healthy. The metric is
  baseline-level, as expected with the switch off.
- **Iteration 9 (KEEP, 12,003.2).** The switch was turned on, for about +3.5 % on baseline. It works because design A
  closes about half the full-attention prefill gap (gap_share 0.512 at 16k/92k; iterations 3-4). An FMA-fused softmax
  also landed, default off. It runs 0.89-0.92x design A in-tree (ledger `attn-prefill-a-fma-intree`) and has not been
  A/B'd.
- **Iteration 13 (KEEP, 12,082.8).** The a16w4 2-stage MXFP4 MoE (design A) went in behind `SGLANG_MUSE_MOE_A16W4`,
  default off. It measured ≥73.3 dB and 0 JIT.
- **Iteration 15 (KEEP, 13,412.5).** The MoE switch was turned on, the largest single step (+11.0 % over iteration 13).
  S3 had it at 0.52-0.68x stock across the prefill MoE region (iteration 12). The tile_m 16 decode variant also landed,
  default off and unmeasured end-to-end (`moe-a16w4-m16-intree`).
- **Iteration 21 (KEEP, 13,392.0).** Design F, wide-M split-K verify attention, went in behind
  `SGLANG_AITER_VERIFY_WIDE`, default off. It ran 8.15 vs 20.44 ms for 16 layers in-tree.
- **Iteration 22 (KEEP, 14,250.9, best).** The verify switch was turned on (+6.4 % over iteration 21). S3 put it at
  16.3→7.4 ms of the verify region per decode step (iteration 20). Design W also landed, default off.

## What did not, and what it showed
- **m-attn-prefill-kernel.** Design B (fp8 Q) was stopped at iteration 7. Q quantization caps it at 23.6 dB, against a
  30 dB gate (`attn-prefill-b-fp8q-snr`). Iteration 8 found design A is VALU-bound: 72 % VALU vs 36 % MFMA active
  (`attn-prefill-a-valu-bound`). That is why FMA fusion helped.
- **m-moe-prefill-kernel.** Design B (a8w4 MXFP8) was stopped at iteration 16. One MXFP8 round trip has a 31.5 dB
  floor, so a stage-1 MXFP8 input can't pass 30 dB (`mxfp8-roundtrip-floor`). The variant that passes saves about 0.3 %
  e2e (`moe-prefill-b-speed`). Iteration 14 also showed that shrinking moe_buf saves about 0.6 ms per prefill step,
  which was not landed (`moe-a16w4-sorting-moebuf`).
- **m-attn-verify-kernel.** Design W was stopped at iteration 23 without an A/B. In-tree it runs 8.88 ms vs F's 8.60 ms
  on the C16 mix and wins only on skewed steps (`attn-verify-w-on-served`, DEAD_END with a revisit_if). Iteration 19
  was INVALID: the agent timed out at 14,400 s. Iteration 20 redid its S3 and came within 0.5 %.
- **m-kv-swa-cold-lru.** At iteration 24 the change was ported, on by default, and REVERTed at 14,113.7 (−1.0 %). The
  verdict was "within 2x the 1 % noise band", and one sample settles nothing. The hit-rate gain assumption
  (`swa-cold-rebuild-hit-gain`) is still untested; whether the hit rate actually moved is not recorded in the verdict.
  The report lists this iteration under "still unmeasured (inconclusive)".
- **Side finding.** Greedy output depends on cache state. A 17.8k-token turn loops in reasoning from a flushed cache on
  both trees (`muse-multiturn-reasoning-loop`, `warm-cache-greedy-shift`).

## The directions
- **Closed:**
  - **m-attn-prefill-kernel** (done, kept at a.s5)
  - **m-moe-prefill-kernel** (done, kept at a.s5)
  - **m-attn-verify-kernel** (done, kept at f.s5)
  - **m-attn-verify-port** (done: superseded by kernel F; stock verify is no longer served)
- **Left open:**
  - **m-kv-swa-cold-lru** has one inconclusive sample (iteration 24). It is due a second sample at the revisit.
  - The rest are untried this stretch: m-kv-memfrac, m-kv-swa-ratio, m-spec-block-verify, m-ep-balance,
    m-attn-prefill-port, m-gemm-dense-tune, m-sched-spf, m-ar-qr-prefill, m-swa-verify-port, m-kv-swa-oow,
    m-host-hip-sync, m-moe-decode-tile, m-ar-norm-fuse, m-sched-chunk and m-upstream-1106.
- **Proposed:** none (`directions.json` proposals is empty).

## For the next map
- **Re-price the ceilings.** The order's ceilings were set against the old baseline of 11,596. Prefill attention, prefill
  MoE and verify attention have now moved. m-attn-prefill-port is likely superseded by design A, as verify-port was by
  F. Check before spending on it.
- **Cheap off-by-default switches already in the tree, worth an A/B:**
  - `SGLANG_AITER_PREFILL_PACKED_FMA`: in-tree 0.89-0.92x design A.
  - `SGLANG_MUSE_MOE_A16W4_M16`: decode 0.85x/0.74x at T=8/32.

  Neither has been measured end-to-end. m-moe-decode-tile overlaps the second.
- **Measure m-kv-swa-cold-lru a second time,** and read the cache hit rate and the `SGLANG_MUSE_SWA_LRU_STATS` logs.
  These test the hit-rate assumption directly. The config-tier KV directions (m-kv-memfrac, m-kv-swa-ratio) share the
  same ≤+9.6 % prefix-miss component and are untried.
- **Measurement concerns.**
  - The short-prompt relaunch bug (above) will falsely REVERT any no-switch change until it is fixed.
  - Noise is about 1 %, and KEEPs vs REVERTs at the same arm differ by about 0.5 %. Iteration 14 measured 13,474.6 and
    iteration 15 measured 13,412.5 for the same switch.
  - Iteration 19 shows the agent phase can hit the 14,400 s cap.
