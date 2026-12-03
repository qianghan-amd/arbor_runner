# Baseline draft: muse_spark/c28_tp8_tput from InferenceX CI run 42879019953

epoch `muse_spark__c28_tp8_tput__4caa8fbd6a_8bf3039b`, CI commit `4caa8fbd6ab1269d022e901dd730f587e259e823` (2026-11-10T18:49:07Z), artifact `bmk_agentic_musespark_tp8_conc28_kvnone_spec-draft_model_fp4_sglang_tp8-pp1-dcp1-pcp1-ep8-dpafalse_disagg-false-198ec3423636e5ce79b5`.

**Confirm every `copied` and `derived` row before `make_baseline.py measure`.** Edit `draft.json` to fix one.

| field | value | source | kind |
|---|---|---|---|
| fingerprint.ci_commit | `4caa8fbd6ab1269d022e901dd730f587e259e823` | CI run 42879019953: Actions API head_sha | exact |
| fingerprint.image | `lmsysorg/sglang-rocm:muse-spark-open-mi355-1106` | CI run 42879019953: bmk_agentic_musespark_tp8_conc28_kvnone_spec-draft_model_fp4_sglang_tp8-pp1-dcp1-pcp1-ep8-dpafalse_disagg-false-198ec3423636e5ce79b5 image | exact |
| fingerprint.image_digest | `sha256:d231181df079a5b271a0459d024492c84a36caf8cb26ee019abad29e17eea4d2` | CI run 42879019953: bmk_agentic_musespark_tp8_conc28_kvnone_spec-draft_model_fp4_sglang_tp8-pp1-dcp1-pcp1-ep8-dpafalse_disagg-false-198ec3423636e5ce79b5 image | exact |
| host.framework/tp/ep/num_gpus | `sglang/8/8/8` | CI run 42879019953: bmk_agentic_musespark_tp8_conc28_kvnone_spec-draft_model_fp4_sglang_tp8-pp1-dcp1-pcp1-ep8-dpafalse_disagg-false-198ec3423636e5ce79b5 | exact |
| host.dcp | `1` | server flags (--decode-context-parallel-size) | exact |
| host.server_flags | `--tensor-parallel-size 8 --expert-parallel-size 8 --revision c7bc74fd64371315a091bc15f9723882eead0dc1 --attention-backend aiter --page-size 16 --kv-cache-dtype fp8_e4m3 --mem-fraction-static 0.88 --max-running-requests 8 --speculative-algorithm DFLASH --speculative-draft-model-path RadixArk/Muse-Spa` | CI run 42879019953: server_logs_musespark_tp8_conc28_kvnone_spec-draft_model_fp4.../srt-single-node-logs.tar.gz: logs/config.yaml + server log | exact |
| launch.model_id/model_rev | `amd/Muse-Spark-Open-816B-A42B-Quark-MXFP4 @ c7bc74fd64371315a091bc15f9723882eead0dc1` | CI run 42879019953: server_logs_musespark_tp8_conc28_kvnone_spec-draft_model_fp4.../srt-single-node-logs.tar.gz: logs/config.yaml + server log (server log snapshot path) | exact |
| launch.draft_id/draft_rev | `RadixArk/Muse-Spark-Open-DFlash2 @ 46c90f412549c472941a68382d91a99e5e6372a0` | CI run 42879019953: server_logs_musespark_tp8_conc28_kvnone_spec-draft_model_fp4.../srt-single-node-logs.tar.gz: logs/config.yaml + server log (server log snapshot path) | exact |
| launch.corpus_id/corpus_rev | `semianalysisai/cc-traces-weka-062126 @ 23f152f6f0f9399a85901b89a6458def0ef16729` | bmk dataset name + HF commit history at the CI run | **derived** |
| host.server_env | `AIPERF_DATASET_MMAP_CACHE_DIR=/aiperf_mmap_cache; DCP_SIZE=1; DP_ATTENTION=false; EP_SIZE=8; FRAMEWORK=sglang; HF_HUB_CACHE=/hf-hub; HF_HUB_OFFLINE=1; IMAGE=lmsysorg/sglang-rocm:muse-spark-open-mi355-1106; INFMAX_CONTAINER_WORKSPACE=/workspace/InferenceX; KV_OFFLOADING=none; MODEL_PREFIX=musespark; ` | server keys exact from CI run 42879019953 (server_logs_musespark_tp8_conc28_kvnone_spec-draft_model_fp4.../srt-single-node-logs.tar.gz: logs/config.yaml + server log); bench keys copied from muse_spark__c16_tput__8a76a78e41_11ba158f | **exact+copied** |
| launch.workspace_root/editable_packages/gsm8k | `/sgl-workspace/sglang / None / {'tool': 'sglang_few_shot', 'num_questions': 1319, 'concurrency': 64}` | copied from muse_spark__c16_tput__8a76a78e41_11ba158f | **copied** |
| host.model_path | `amd/Muse-Spark-Open-816B-A42B-Quark-MXFP4` | the template's convention (repo id) | **derived** |
| check: server's own arguments | `every parsed flag matches; 538 logged arguments read` | CI run 42879019953: server log `server_args=` dump | exact |

## Notes

- bmk dataset entries: 393 (the runner's offline corpus load must print the same number in prepare)
- CI aiperf command: /tmp/inferencex-agentic-53607/venv/bin/agentx profile --url http://10.24.112.106:8000 --model amd/Muse-Spark-Open-816B-A42B-Quark-MXFP4 --tokenizer amd/Muse-Spark-Open-816B-A42B-Quark-MXFP4 --concurrency 28 --benchmark-duration 3600 --tokenizer-trust-remote-code --server-metrics http://10.24.112.106
