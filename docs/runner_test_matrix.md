# Runner test matrix

Setups the runner has been run on end to end, and what each run found. A smoke run goes through fetch, prepare,
`arbor check` and a campaign that starts and is stopped by the runner at its budget (`campaign_smoke`, 15 min), or one
measurement (`smoke`). Request files: `runs/requests/sm-*.yaml` (and their `*.record.json`). Arbor `020767ac` unless
noted. Dates are 2026-11.

## Smoke matrix (2026-11-22)

| Id | Site | Model / target | Framework | AgentX CI run (date) | Path tested | Job | Result |
|---|---|---|---|---|---|---|---|
| C1 | crusoe | DSv4.1 Flash C1 | vLLM | 34657748450 (09-11) | oldest CI format (`vllm_command.txt`), InferenceX lib layout | 303721 | pass |
| C2 | crusoe | DSv4.1 Flash C1 | SGLang | 44231353783 (11-18) | first SGLang run of a model: layout of another model, checked on the image | 303722 | pass |
| C3 | crusoe | GLM-5.2 C1 TP8 | SGLang | 43487923974 (11-13) | | 303723 | pass |
| C4 | crusoe | MiniMax M3.1 Flash C1 | vLLM | 39929767608 (10-23) | | 303724 | pass |
| K1c | crusoe | Kimi K3 C1 TP8 | vLLM | 40037005947 (10-23) | 1.56 TB weights from the shared hub; image tag deleted upstream, pulled by digest; vLLM draft model pinned | 303803 | pass |
| K2b | crusoe | Kimi K3.1 Pro C1 TP8 | vLLM | 41954410041 (11-05) | 1.56 TB download (shared hub incomplete); layout corrected (vLLM in /opt/runtime-venv) | 303804 | pass |
| K3 | crusoe | Muse Spark C1 | SGLang | 38877885539 (10-16) | SGLang draft model | 303761 | pass |
| K4 | crusoe | DSv4.1 C1 + MiniMax C1 | vLLM | stored baselines | two cells in one request, `run_pr_test.py` | 303762/3 | pass |
| M1 | meta64 | DSv4.1 Flash C32 | vLLM | 44699914609 (11-20) | throughput target | 147550 | pass |
| M2 | meta64 | DSv4.1 Flash C1 | SGLang | 43344632854 (11-13) | | 147551 | pass |
| M3 | meta64 | GLM-5.2 C16 TP4 | SGLang | 43487923974 (11-13) | | 147552 | pass |
| M4 | meta64 | MiniMax M3.1 Flash C1 | vLLM | 43171131215 (11-12) | | 147554 | pass |
| M5 | meta64 | Kimi K3 C1 | vLLM | 40037005947 (10-23) | 1.57 TB > the node's cache cap: refused by the disk guard before any download (intended) | 147564 | pass |
| M6 | meta64 | DSv4.1 Flash C1 | vLLM | 34657748450 (09-11) | oldest CI format on meta64 (uv Python 3.12) | 147555 | pass |
| M7 | meta64 | Muse Spark C16 | SGLang | 38877885539 (10-16) | | 147557 | pass |
| G1 | meta64 | DSv4.1 Flash C1 | vLLM | stored baseline | `smoke` with `gsm8k: true` (GSM8K 200 Q: 0.965 / 0.940) | 147578 | pass |
| G2b | meta64 | MiniMax M3.1 Flash C1 | vLLM | 43171131215 (11-12) | `--partition interactive` | 147618 | pass |
| G3 | meta64 | DSv4.1 Flash C1 | vLLM | 44689368479 (11-20) | default `campaign` mode, `--follow` (report printed) | 147576 | pass |

Refused up front, as intended (`run_from_ci --dry-run`): NVIDIA runs (GB200 44906527874), gfx942 runs (MI325X
44880730346), the `atom` framework (43387638995), a run that reused older results (44864673715, no artifacts).

## Earlier end-to-end runs

| What | Site | Job | Result |
|---|---|---|---|
| P6: before / campaign / after, DSv4.1 C1, Arbor f7abce97 | crusoe | 302311 | pass: e2e_norm P90 13.875 -> 52.437 |
| First use case, CI + Arbor commit, 8 h campaign (one process) | crusoe | 302501 | pass: Arbor done, 5 iterations, 1 KEEP |
| `full` via run_from_ci, 30-min campaign | meta64 | 146989 | pass (nothing kept: an A/A reading) |
| `make_baseline measure` + `finalize` | crusoe | 303240 | pass (gate refused +5.9 %, as designed) |
| SIGKILL / cancel while the server starts: container gone, GPUs free | both | 303340, 147007, 147008 | pass |

## Restart, preemption, launcher, full mode (2026-11-23/24)

| What | Site | Job | Result |
|---|---|---|---|
| Restart after a requeue (requeued by hand in smoke) | meta64 | 149586 | pass: attempt 1 archived, started over on another node |
| Attempt limit (3 requeues) | meta64 | 149688 | pass: "attempt 4 of at most 3 ... giving up", FAILED, no endless requeue |
| SIGKILL on Crusoe: which cleanup ran | crusoe | 308348 + probe 308361 | pass: the dead-man switch (no trap line in the node-local log) |
| `poll_status --extend` | both | 147758, 308285 | Spur: owner may raise the limit; meta64 Slurm: refused (operator only) |
| `full` via run_from_ci, SGLang GLM-5.2 C16 | meta64 | 148019 | pass: A/A +0.2 % |
| `full` via run_from_ci, MiniMax C1 | crusoe | 309597 | pass after 2 automatic resubmits (JobHoldMaxRequeue): A/A -0.55 % |
| #74: Arbor 7c211696 under its launcher, DSv4.1 C1 | meta64, crusoe | 149931, 308827 | pass: root-baseline bench passed, exit deadline rc 0 (3 Crusoe tries before: burst preemption) |
| Baseline store path (`make_baseline measure` + `finalize`) | crusoe | 308511 | pass: gate -0.24 %, stored, then baselines/ restored |
| duckdb/pyarrow before the campaign | meta64 | 150380 | pass: duckdb 2.0.1, pyarrow 23.0.1 |

## User objective, start methods, newest CI (2026-11-24/25, Arbor 7c211696)

| Test | Site | Job | Result |
|---|---|---|---|
| `--objective "P50 interactivity"` (DSv4.1 C1, a P90 cell) | meta64 | 151742 | pass: objective.json e2e_norm_intvty_p50, asked "P50 interactivity" |
| `--objective "total throughput" --goal ...` at conc 16 (GLM-5.2 c16_tput) | meta64 | 151743 | pass: total_throughput; the goal in session.json |
| structured `objective:` P50 +2 % with two guards (MiniMax C1) | meta64 | 151749 | pass: threshold 1.02, guards total_token_throughput 5 %, request_error_rate 10 % |
| `--objective "banana speed"` | meta64 | 151747 | refused at `arbor check` with Arbor's message (intended) |
| stored baseline GLM-5.2 c1 (SGLang) | meta64 | 151756 | pass: AgentX ok 36/47 |
| stored baseline Muse Spark c1 (SGLang, draft) | meta64 | 151757 | pass: AgentX ok 80/91 |
| stored baseline DSv4.1 c32 | meta64 | 151758 | failed: no bench_client_commit -> now refused before submit |
| stored baseline Kimi K3 c1 (1.56 TB, shared hub) | crusoe | 311115 | pass after a preemption resubmit: AgentX ok 59/71 |
| hand-edited SGLang launch record (GLM-5.2 C16, env added) | meta64 | 151751 | pass: the env in launch.json and serve.sh; AgentX ok |
| newest CI 45233004275 (MiniMax 11-23) | meta64 | 151754 | pass: arbor run rc 0 |

Stored baselines usable as a start (`check_runnable`): 5 of 12 (dsv41flash c1, glm52 c1, kimik3 c1, minimax c1,
muse c1). The others lack a launch block, the corpus pins, bench env or the bench client commit: start them from a
CI run.

## Startup methods and mode bench (2026-11-25/26, Arbor 7c211696)

| Test | How it was started | Site | Job | Result |
|---|---|---|---|---|
| B1 | `run_from_ci --mode bench --conc 1 2 4 --duration 300`, a job URL | crusoe | 312862 | pass: one server, bench/c1 c2 c4, summary.json, a report row each |
| B2 | `run_pr_test.py --request` (submit, wait, report), stored DSv4.1 c1, smoke | crusoe | 312869 | pass; the report said "incomplete" -> a smoke row (fixed) |
| B3 | `run_from_ci` with no `--site` (default crusoe) and `--follow` | crusoe | 312871 | pass |
| B4 | one request, two cells: an edited record + a stored baseline (GLM-5.2) | crusoe | 312916, 312917 | pass: the edit in launch.json |
| B5 | `cancel_run` on a running smoke | crusoe | 312964, 313020, 313303 | Spur's scancel is a SIGKILL (no trap) -> TERM to the runner: 313303 stopped its server and removed its container |
| T1 | `run_from_ci --mode bench`, no `--conc` (the CI's 32), `--follow` | crusoe | 313154 | pass |
| T2 | request `record:` (launch JSON), mode bench, `submit_ab_test.py` | crusoe | 313396 | pass (after a preemption and a dirty node, v3-172) |
| T3 | stored baseline, mode bench, `run_pr_test.py --request` | crusoe | 313506 | pass |
| T4 | meta64, mode bench, `--gsm8k` | meta64 | 153110 | refused in prepare (infx layout has no benchmark_lib.sh) -> now refused before submit |
| - | dry run; `--conc` without mode bench; `--conc 0` | - | - | pass; both refused with a clear message |

Formal live test (approved by the user, 2026-11-26): CI 45587499093 (DSv4.1 Flash vLLM, 11-25), Arbor main
619dd4ce, campaign mode, Crusoe 314584: SUCCEEDED 7:10:59, arbor run rc 0, exit deadline, 6 iterations, kept 0.
**Corrected 2026-11-28: the campaign measured nothing.** Arbor's root baseline and iterations 2/3/6 all logged
"Missing required environment variable: GPU_COUNT" (InferenceX client 7d826199 needs it; CI sets it, the runner did
not). Fixed in bc8359d (runner bench) and ac5bf11 (Arbor's benches, through server_env); the report now flags such a
campaign as "NOT MEASURED" (7a6e487). Found on the way: github_relay left zip files open, so NFS refused the temp-dir
cleanup and the hardware check read "None" (fixed, 7c16670).

**Rerun (2026-11-30, J1): measured, 2 kept.** Same CI point and Arbor commit, campaign 480 min, Crusoe burst, run
20261130-014423_619dd4ce_live2-dsv41-45587499093. Job 352384 on v3-242 (attempt 4) SUCCEEDED 7:33: Arbor exit deadline,
8 iterations, **kept 2**; root baseline e2e_norm P90 212.186 (its AgentX aggregate saved: the GPU_COUNT fix works inside
Arbor). Attempts 1-3 ended on node faults (v3-195 containerd, v3-188 /tmp full -> fetch fix 3dfed7b), a launch failure on
a node with unfinished cgroup cleanup, and a preemption. A cluster-side keeper (backends/slurm_watch.sh in hold 346215's
node3) resubmitted each time; the full A/B (J2) was stopped after 4 preemptions in 'before' (burst cannot hold ~11.5 h).

J2 before-only (2026-12-01 20:56Z, request runs/requests/j2before-dsv41-45587499093.yaml, mode baseline, burst job
375894): **cancelled by the user** at ~21:05Z while still pending (never ran); the first version moves to Muse Spark.

**Muse Spark 24 h baseline, c1_p90** (Qiang 12-01; hold 374644 node0 v3-207, run 20261201-074102_619dd4ce_abbase-musespark-c1,
Arbor 619dd4ce, full mode, campaign 1440 min): Arbor exit deadline, 26 iterations, **5 KEEPs**; before -> after on the same node:
e2e_norm P90 65.46 -> 68.36 (**+4.44 %**), P50 102.77 -> 107.77 (+4.87 %); after vs ceiling -9.3 %; GSM8K skipped. Kept tree:
branch kept-trees, kept-tree/20261201-074102_619dd4ce_abbase-musespark-c1/.

**Muse Spark 24 h baseline, c16_tput** (Qiang 12-01; hold 374644 node1 v3-036, run 20261201-074122_619dd4ce_abbase-musespark-c16,
Arbor 619dd4ce, full mode, campaign 1440 min): Arbor exit deadline, 24 iterations, **6 KEEPs**; before -> after on the same node:
total tput 46361.00 -> 56013.80 tok/s (**+20.82 %**), tput/GPU 11590.25 -> 14003.45, e2e_norm P50 38.68 -> 51.54 (+33.3 %); after
vs ceiling -8.5 %; GSM8K skipped. Kept tree: branch kept-trees, kept-tree/20261201-074122_619dd4ce_abbase-musespark-c16/.

**Muse Spark v1 (CI 42879019953 c6_p90) BEFORE** (2026-12-01/02, request runs/requests/v1-musespark-c6p90-before.yaml, mode
baseline, Arbor 619dd4ce, record muse_spark__c6_p90__4caa8fbd6a_8bf3039b = the CI's own c6 TP8 EP8 recipe): burst job 375928 on
v3-140, image `muse-spark-open-mi355-1106@sha256:d231181d...`, before 22:56-00:20Z: AgentX ok, total tput/GPU 5035.96,
e2e_norm P50 242.06 / P90 28.63, intvty P90 496.04, 922/987 requests, GSM8K skipped. Campaign + GSM8K on the kept tree +
AFTER pending (after may be on another node: cross-node noise applies).

**Muse Spark v1 campaign + AFTER** (12-02, hold 374644 node1 v3-036, run 20261202-093255_619dd4ce_v1-musespark-c6p90-campaign,
mode campaign_after, 240 min, GSM8K off): Arbor exit deadline, 5 iterations, **0 KEEPs** (iteration 5 not measured; root on
v3-036 e2e_norm P90 33.244). AFTER (v3-036): tput/GPU 5139.42, e2e_norm P50 232.03 / P90 30.65, intvty P90 496.66 vs BEFORE
(v3-140): +2.1 %, P90 +7.1 %, P50 -4.1 %, intvty P90 +0.1 %: a cross-node A/A (nothing kept). GSM8K on the kept tree skipped
(nothing kept). Kept-tree folder has NO_KEEPS.md.

**Muse Spark v1b campaign + AFTER** (12-02, hold 374644 node0 v3-207, run 20261202-154457_619dd4ce_v1b-musespark-c6p90-campaign,
240 min, GSM8K on): deadline after 2 iterations (1 REVERT), **0 KEEPs**; root e2e_norm P90 30.68. AFTER (same node, same
unchanged tree): P90 28.03 (-8.6 % vs root: same server args, env and AgentX command; TTFT tail, one replay each; v1 had
-7.8 % the same way), tput/GPU 5146, vs BEFORE (v3-140) 28.63: A/A. GSM8K 0.869 under the CI's SIMULATED acceptance
(SGLANG_SIMULATE_ACC_*): not a real-acceptance number.

**Muse Spark real-acceptance GSM8K on the 24 h kept trees** (12-02, hold 374644, mode after with a saved kept tree, first live
use): c16 kept tree rebuilt on v3-036 (run 20261202-211813): GSM8K **0.948**, tput/GPU 14090 vs the campaign's own after 14003
(+0.6 %, same node). Pristine c16 recipe reference on v3-207 (run 20261202-210716, mode baseline): GSM8K **0.948**, tput/GPU
11662. Both real acceptance (no SGLANG_SIMULATE_ACC_*), both >= 0.94. Needed two fixes: submit takes tree.patch.gz (f9c6243),
apply_kept starts from Arbor's root commit (fb31fcb). c1 kept tree not rebuildable: its aiter edits were not saved.

**Muse Spark c1 24 h kept tree rebuilt with its aiter side** (12-03, hold 374644 node1 v3-036; runs/continuous/c1-rebuild):
SGLang patch + the agent's own aiter diffs (KEEP 22, KEEP 25's re-landed iteration 24). Rebuilt after (run 20261203-180709):
e2e_norm P90 68.50 vs the campaign's after 68.36 (+0.2 %), GSM8K **0.948**; pristine (20261203-180732) P90 62.87, GSM8K
**0.949**. Same node: P90 +9.0 %, tput/GPU +14.2 %, no accuracy cost. Fix on the way: apply_kept_trees parses JSON.

**Campaign resume (branch feat/campaign-resume, Qiang 2026-12-03)** - unit (all pass): resume on the same node keeps
the session and the BEFORE (fetch/prepare again; attempts/<n>/resume.json); on another node the BEFORE moves to
attempts/<n>/ and is measured again (crossed_nodes true); resume same_node on another node and resume never start
over; a cell that broke in `after` after its campaign gets the restore phase first; campaign_remaining wall and
budget; campaign() restores before `arbor run` and runs with the remaining minutes; keeper and poll_status send
a same_node cell back with --nodelist (any keeps --exclude); submit/render keys; report row "resumed".
GPU smokes (Muse Spark c16, mode full, 480-min campaign, resume_time budget): 20261203-222008 failed at the restore
(workspace not at Arbor's root; fix 4489b11); 20261204-035806 never killed (KEEP trigger looked 200 lines back; fixed
and tested 3b27b8c); **20261205-050614 passed all six checks** on node2 v3-128: KEEP at iteration 5, kill 09:23:10Z,
resumed 09:23:38Z from checkpoint 0005, Arbor "restored (exact history)" at head 42153ad8, iteration 6 next with the
KEEP count carried, BEFORE kept (crossed_nodes false), report row "resumed", deadline moved by the 89 s lost.
**Merged into main: 0975b85** (2026-12-05). Cross-node path on a GPU: not tested (one free node).

Mode bench caveat: on one server the second concurrency read much lower than the first (B1 c2 5041 < c1 11136
tok/s/GPU; T3 c2 1990 < c1 5779) at 300 s each, Arbor 7c211696.

Bench A/B (approved by the user, 2026-11-28): one shared server vs `restart_each` (a fresh server per concurrency).
DSv4.1 Flash c1_p90 from CI 45587499093, Arbor 619dd4ce, concurrencies 1 and 2 at 1800 s, Crusoe burst.

| Arm | job, node | c1 tok/s/GPU | c2 tok/s/GPU | c2/c1 |
|---|---|---|---|---|
| shared server | 334619, v3-019 (after one preemption) | 6262.28 | 6820.19 | 1.089 |
| restart_each | 334582, v3-188 | 6260.89 | 6795.26 | 1.085 |

Round 1 (raw aiperf, GPU_COUNT bug, nodes v3-138/v3-188): 1.083 and 1.092. **Verdict: state on a shared server is not
the cause**; at 1800 s with this Arbor, c2 > c1 in both arms. `restart_each` stays an option; the default stays one
server. Use >= 1800 s. The same runs checked on nodes: the GPU_COUNT fix, the restart_each path, preempt -> requeue ->
start over -> success.

## Runner bugs these runs found (all fixed)

| Found by | Bug | Fix |
|---|---|---|
| campaign smoke 300088 | Arbor's time budget does not bound a running iteration | runner stops Arbor at the budget (`timeout`) |
| P6 302311 | after found Arbor's last server still up | container restarted after the campaign |
| 300404 (preempted) | a KILL skips the cleanup trap | container dead-man switch |
| 302466 | Arbor's launcher mode killed the job | `ARBOR_STANDALONE=1` (Arbor issue #74 on the board) |
| meta64 146743 | /scratch not writable; job /tmp private | node cache in /var/tmp |
| 302455 | InferenceX infx layout | layout detection, infx client venv |
| dry runs | CI hardware / framework not checked | gfx950 guard, clean refusals |
| C2 dry run | no SGLang template for DSv4.1 | layout from another model, checked on the image |
| M5 | model loaded by repo id; vLLM drafts unpinned | revision from HF history; vLLM draft pinned |
| K1 | image tag deleted upstream | digest from a stored record; registry check before submit |
| K2 | CI prefix differs from the record's | several prefixes per model |
| G2 | disk eviction freed nothing (shared `<hub>/blobs`) | blob-level eviction, orphan cleanup |
| K2 | shared hub snapshot without shards | every shard checked before use |
| G3 | piped output out of order | flush before the report |
| meta64 147754 | orphan scan saw only the sharded blob store's prefix dirs | recursive walk, sidecars removed |
| meta64 147755 | CI drafts kept the template's KV backend (none + hicache) | KV + PP/DCP/PCP from the CI point; refused at submit |
| meta64 147783 | a requeued job resumed on another node without its container | start over (attempts/<n>), max 3 |
| meta64 149589 | SGLang (hicache) held 2 % VRAM > 120 s after stop | 300 s for SGLang; holders logged |
| CI 44550646425 | a glm5.2 cell served GLM-5.3 weights | refused unless --allow-other-model; KV backend as an object |
| Crusoe 308407 | make_baseline measure could not skip a refused node | --exclude-nodes |
| Crusoe burst | every run > 20 min preempted | --requeue + poll_status --resubmit-preempted |
| Crusoe 308822 | Spur held a requeued job forever (JobHoldMaxRequeue) | reported as over; resubmit cancels it first |
| meta64 151758 | stored baseline without bench_client_commit passed the check | check_runnable requires it |
| B2 312869 | a smoke run reported "incomplete" | a smoke row in generate_report |
| B5 312964, 313020 | Spur's scancel kills with SIGKILL: no cleanup trap | cancel TERMs the runner (srun --overlap pkill), scancel after 90 s; state "cancelled" |
| Crusoe v3-179 | python3 without ensurepip; a half-built venv reused; no docker | uv fallback, .ok venv markers, docker checked first, bad_nodes |
| bench A/B 334497/334501, live test 314584 | no GPU_COUNT for InferenceX client 7d826199: every AgentX measurement lost its aggregate | GPU_COUNT = host.num_gpus in cell.env and server_env (bc8359d, ac5bf11) |
| live test 314584 | a campaign that measured nothing read as SUCCEEDED | report flags "NOT MEASURED" (7a6e487) |
| Crusoe slog-006 down | every poll and submit failed | backend uses the first login host that answers (2a70c2a) |
| Crusoe v3-202, v3-194 | containerd snapshot dir missing: docker pull fails | bad_nodes |
| Crusoe v3-172 | another user's container holds the GPUs | bad_nodes |
| meta64 153110 | --gsm8k with the infx layout failed after the fetch | refused before submit |
| Crusoe c6 cycle 1 (374644) | another session removed the campaign's container; the runner's FATAL said only "phase returned non-zero"; a resubmit would have started over | die writes fatal.json (class infra/other, fatal_class); failed:campaign resumes only when infra (Qiang 2026-12-05) |
