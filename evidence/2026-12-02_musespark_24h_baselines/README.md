<!-- Copy of master's summary of record (master/reports/2026-12-03_musespark_arbor_ab_24h_baselines.md, 2026-12-03 18:00 UTC); section 6 points to the files here. Keep in sync. -->
# Muse Spark Open: Arbor-AB 24 h baselines (c16 total throughput, c1 interactivity p90)

Status: 2026-12-03 18:00 UTC. Owner of the runs: arborrunner (arbor-ab / arbor-ci runner). Compiled by master from the
run directories, the kept-trees branch and the runner logs (sources in section 6).

## 1. Result at a glance

| Code name | Target | Before | After | Change | GSM8K (real acceptance) | Kept tree |
|---|---|---|---|---|---|---|
| `abbase-musespark-c16` | c16 total throughput (high conc) | 11,590 tok/s/GPU | **14,003 tok/s/GPU** | **+20.8 %** | **0.948** (pristine 0.948) | rebuilt and verified (+0.6 % vs after) |
| `abbase-musespark-c1` | c1 e2e_norm interactivity p90 (low conc) | 65.46 tok/s/user | **68.36 tok/s/user** | **+4.4 %** | **0.948** (pristine 0.949) | rebuilt incl. aiter and verified (P90 68.50 vs after 68.36) |

Both: one 24 h Arbor campaign (1440 min), before and after on the same node, 3600 s AgentX replay each, real
acceptance (no simulated acceptance), Arbor 619dd4ce. The campaign ended at its deadline both times.

## 2. Setup (same for both)

| Item | Value |
|---|---|
| Model | `amd/Muse-Spark-Open-816B-A42B-Quark-MXFP4` (weights snapshot 17159bf7) + draft `RadixArk/Muse-Spark-Open-DFlash2` (46c90f41) |
| Image | `lmsysorg/sglang-rocm:muse-spark-open` @ `sha256:72065dfc...` (the **day-0** image, no decode monokernel) |
| Recipe | InferenceX CI run **38877885539** (commit 8a76a78e41, 2026-10-16), `srt-slurm-recipes/musespark/sglang/mi355x-fp4-mtp/agentic.yaml`, points `override_tp4_c16` / `override_tp4_c1` |
| Parallelism | TP4 / EP4 on GPUs 0-3 of an 8-GPU MI355X node |
| Benchmark | AgentX replay, InferenceX client 86699be610, corpus `semianalysisai/cc-traces-weka-062126-256k` (256k-capped) @ 8fecd2fc, 3600 s, fresh server per phase |
| Acceptance | real (DFlash2 verifies for real; no `SGLANG_SIMULATE_ACC_*`) |
| Arbor | AMD-AGI/Arbor main **619dd4ce** (0.11.0.dev0), `arbor run` under the launcher, pack `agentx`, 1440 min |
| Runner | arbor-ab (arbor-ci) `mode: full` = before -> campaign -> after; GSM8K skipped in the runs themselves (`skip_gsm8k`) |
| Hold | 374644 (hold3-cvr7, Crusoe, 3 x MI355X nodes) |
| Requests | `arbor-ab-system/runs/requests/abbase-musespark-c16.yaml`, `abbase-musespark-c1.yaml` |

## 3. c16 total throughput (`20261201-074122_619dd4ce_abbase-musespark-c16`)

Node v3-036. Timeline (UTC): before 12-01 07:44-09:18 -> campaign 09:18 -> 12-02 07:48 (deadline) -> after 07:48-08:55.

| Metric | Before | After | Change |
|---|---|---|---|
| total throughput / GPU (target) | 11,590.3 | **14,003.4** | **+20.8 %** |
| e2e_norm interactivity p50 | 38.68 | 51.54 | +33.3 % |
| e2e_norm interactivity p90 | 17.49 | 22.56 | +29.0 % |
| requests completed in the window | 1,696 | 2,085 | +22.9 % |
| KV cache hit rate | 0.918 | 0.915 | -0.3 pt |

Campaign: 24 iterations; 6 KEEP, 3 REVERT, 14 PROBE, 1 INVALID; map 17 closed / 16 open (not exhausted).
In-session: root 11,596 -> best 14,251 (Arbor's own reading); the runner's after on a fresh server: 14,003.

| Iter | KEEP (all kernel tier; each "s4" lands code behind a default-off switch, the "s5" turns it on) | In-session tput/GPU |
|---|---|---|
| 5 | packed prefill attention kernel (design A) in the aiter backend's extend path, `SGLANG_AITER_PREFILL_PACKED` (off) | 11,665 |
| 9 | switch on `SGLANG_AITER_PREFILL_PACKED=1` | 12,003 |
| 13 | a16w4 2-stage MXFP4 MoE with store-once stage 2, `SGLANG_MUSE_MOE_A16W4` (off) | 12,083 |
| 15 | switch on `SGLANG_MUSE_MOE_A16W4=1` | 13,412 |
| 21 | wide-M split-K verify attention, segment merge in one launch per layer, `SGLANG_AITER_VERIFY_WIDE` (off) | 13,392 |
| 22 | switch on `SGLANG_AITER_VERIFY_WIDE=1` (verify region 16.3 -> 7.4 ms per decode step) | 14,251 |

Left for a revisit: iteration 24, SWA cold rebuild at the LRU end (inconclusive).

**Correctness (12-02, hold 374644):** the kept tree was rebuilt in a fresh container of the same image
(runner `apply_kept`, arbor-ci fb31fcb: files of the campaign root 9578cb1, remove 15 generated sources, `git apply
tree.patch`; 25 files changed vs the image) and served with `kept_arbor_config.json`, real acceptance:

| | Run | Node | GSM8K (1319) | tput/GPU | e2e_norm p50 / p90 |
|---|---|---|---|---|---|
| kept tree | `20261202-211813_619dd4ce_acc-musespark-c16-kept` | v3-036 | **0.948** | 14,090.4 | 52.10 / 23.13 |
| pristine recipe | `20261202-210716_619dd4ce_acc-musespark-c16-pristine` | v3-207 | **0.948** | 11,662.2 | 38.06 / 17.34 |

Both pass the 0.94 gate with equal accuracy. The rebuilt tree reproduces the campaign's after (+0.6 %), and the
same-day pristine run reproduces the before (+0.6 %): **+20.8 % at equal accuracy holds.**

## 4. c1 interactivity p90 (`20261201-074102_619dd4ce_abbase-musespark-c1`)

Node v3-207. Timeline (UTC): before 12-01 07:48-09:14 -> campaign 09:14 -> 12-02 08:14 (deadline) -> after 08:14-09:18.

| Metric | Before | After | Change |
|---|---|---|---|
| e2e_norm interactivity p90 (target) | 65.46 | **68.36** | **+4.4 %** |
| e2e_norm interactivity p50 | 102.77 | 107.77 | +4.9 % |
| total throughput / GPU | 2,631.1 | 2,931.7 | +11.4 % |
| requests completed in the window | 412 | 442 | +7.3 % |
| KV cache hit rate | 0.935 | 0.939 | +0.4 pt |

Campaign: 26 iterations; 5 KEEP, 8 REVERT, 13 PROBE; map 23 closed / 18 open (not exhausted).
In-session: root 61.64 -> best 67.11 (Arbor's own reading); the runner's before / after: 65.46 / 68.36.

| Iter | KEEP (kernel tier) | In-session e2e_norm p90 |
|---|---|---|
| 6 | fused MoE router tail (fused reduce + top-8 + align) in rocm_muse_spark, `SGLANG_MUSE_ROUTER_TAIL` (off) | 61.92 |
| 10 | small-M MXFP4 FlyDSL expert tiles (gate_up BN16 at 4<M<=16, down K_UNROLL 8 at 8<M<=16), `SGLANG_MUSE_FLYDSL_SMALLM` (off) | 62.77 |
| 17 | pre_expert_norm on AITER's prebuilt rms_norm, `SGLANG_MUSE_AITER_PRE_EXPERT_NORM` (off) | 62.19 |
| 22 | AITER SWA verify 3D split-K (re-landed from iteration 21), `AITER_UA_SWA_SPLITK` (off) | 63.13 |
| 25 | switch on `AITER_UA_SWA_SPLITK=1` (iteration 19 measured +7.4 % p90); also re-landed iteration 24's AITER full-attention verify packing (off) | 67.11 |

Left for a revisit (inconclusive): iteration 7 (`SGLANG_MUSE_ROUTER_TAIL=1`), iteration 11 (`SGLANG_MUSE_FLYDSL_SMALLM=1`).
So only one switch is on in the kept launch (`AITER_UA_SWA_SPLITK=1`); the other KEEPs are code behind off switches.

## 5. Correctness status and open work

### 5.1 c16: done (section 3).

### 5.2 c1: done (2026-12-03, arborrunner, v3-036)
- The kept tree changed `/sgl-workspace/aiter/aiter` (27e77606 -> b3948a0f, iterations 22/24/25). The kept-tree export
  saved only the SGLang tree and the container is gone (`NOT_REBUILDABLE.md`, kept-trees 59f8aba).
- The session still holds each iteration's `patch.diff` (aiter hunks in iterations 15-25) and the campaign's own
  `eval/swa_verify/iter22_aiter.diff`, so the aiter side can be rebuilt from the KEEP iterations only.
- Rebuild (arbor-ci `runs/continuous/c1-rebuild/REBUILD.md`, commit 4df0841): Arbor's SGLang patch + the kept launch,
  plus two aiter diffs the campaign agent saved itself: KEEP 22 = `eval/swa_verify/iter22_aiter.diff` (scratch),
  KEEP 25 re-landed `iter_24/verify_pack/iter24_aiter.diff`. Their blob ids chain (8218bf7 -> ca0444c -> d8b775f), so
  together they are the kept aiter state. KEEPs 6, 10 and 17 are SGLang-only.
- Runs on node1 v3-036: (1) mode after on the rebuilt tree: 3600 s AgentX, then GSM8K sglang_few_shot 1319 on the
  same server (same harness as c16's 0.948), real acceptance; compared with the 24 h after (68.36). (2) the pristine
  c1 reference, mode baseline + GSM8K.
- Result (one 3600 s replay each, real acceptance, GSM8K sglang few-shot 1319, 0 invalid):

| | Run | Node | e2e_norm p90 | p50 | tput/GPU | GSM8K |
|---|---|---|---|---|---|---|
| rebuilt kept tree | `20261203-180709_619dd4ce_c1rb-after` | v3-036 | **68.50** | 110.63 | 3,012.0 | **0.948** |
| pristine recipe | `20261203-180732_619dd4ce_c1rb-pristine` | v3-036 | 62.87 | 102.45 | 2,638.0 | **0.949** |

  The rebuild reproduces the campaign's after (68.50 vs 68.36, +0.2 %; tput/GPU +2.7 %, other node). Same node
  v3-036: p90 +9.0 %, p50 +8.0 %, tput/GPU +14.2 %; the 24 h pair on v3-207 read +4.4 % (one p90 replay varies about
  5-9 %). Accuracy unchanged (0.948 vs 0.949): both pass the 0.94 gate. Kept-trees `RESULT_GSM8K.md` (64eec31).

### 5.3 Lesson applied
The kept-tree export now keeps the KEEPs of every editable tree, not only the served one (arbor-ab 43fb715, "step 2").

## 6. Artifacts

In this folder (one folder per run; every file with its sha256 in `MANIFEST.md`, which also lists what stays on Crusoe NFS):

| What | Where |
|---|---|
| c16 24 h run | `20261201-074122_619dd4ce_abbase-musespark-c16/` |
| c1 24 h run | `20261201-074102_619dd4ce_abbase-musespark-c1/` (+ `aiter_diffs/`: the two aiter diffs of the rebuild) |
| c16 GSM8K runs | `20261202-211813_619dd4ce_acc-musespark-c16-kept/`, `20261202-210716_619dd4ce_acc-musespark-c16-pristine/` |
| c1 rebuild + GSM8K runs | `20261203-180709_619dd4ce_c1rb-after/`, `20261203-180732_619dd4ce_c1rb-pristine/` (added when they end) |
| Runner log (phases, numbers) | `<run>/logs/runner.log`; Arbor log `<run>/logs/campaign.log.gz` |
| Before / after measurements | `<run>/before/bench_output.json`, `<run>/after/bench_output.json` (+ `agg*.json`, `phase.json` with node and times) |
| Arbor session | `<run>/sessions/full/` (`session.json`, `kept.json`, `exit.json`, `trees.json`, `ledger.jsonl.gz`, `landed.patch.gz`, `scratch.patch.gz`, `keep_iterations.json`; `iter_<KEEP>/patch.diff` etc. for the KEEP iterations only) |
| Campaign exit | `<run>/campaign_exit.json` |
| Launch configs | `<run>/arbor_config.json`, `<run>/baseline_record.json`; kept launch `<run>/kept/kept_arbor_config.json` (kept-tree runs) |
| Kept trees | github AMD-BRAIN-Internal/arbor-ci, branch `kept-trees`: `kept-tree/20261201-074122_619dd4ce_abbase-musespark-c16/muse_spark__c16_tput/` and `kept-tree/20261201-074102_619dd4ce_abbase-musespark-c1/muse_spark__c1_p90/` |
| c1 rebuild recipe | `runs/continuous/c1-rebuild/` (REBUILD.md, kept/, requests) in this repo |
| Requests and records | `runs/requests/abbase-musespark-c{1,16}.yaml`, `runs/requests/abbase-musespark-c16.record.json`, `runs/requests/acc-musespark-c16-{kept,pristine}.yaml`; stored baselines `baselines/muse_spark/{c1_p90,c16_tput}/` |
| Left on Crusoe NFS | server logs, checkpoints, traces, transcripts, bench dirs, non-KEEP iterations: `/shared_nfs/qiangh/arbor_ab/runs/<run>/<cell>/` (see MANIFEST.md) |
| Test matrix / runner commits | arbor-ab `bb2fb3c` (c16 GSM8K), kept-trees `18f9829`, `59f8aba` |

## 7. How to read these numbers

- **Same node, same image, same client, same corpus; only the tree and the launch differ** between before and after.
  Each number is one 3600 s replay on a fresh server.
- **Not on the curve's scale.** These baselines run the day-0 image at TP4 with the 256k-capped corpus and real
  acceptance; the curve work uses the 1106 image, the uncapped CI corpus and simulated acceptance 4.05. Compare these
  two runs only before vs after.
- **e2e_norm interactivity** is the AgentX end-to-end normalized metric (the arbor-ci target axis), not the CI
  intvty p90 used on the curve; c1's target is e2e_norm p90.
- In-session readings (Arbor's root / best) and the runner's before / after differ because they are different
  servers and windows; the before / after pair is the result of record.
