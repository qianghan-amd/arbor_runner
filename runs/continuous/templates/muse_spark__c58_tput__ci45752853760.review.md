# Baseline draft: muse_spark/c58_tput from InferenceX CI run 45752853760

epoch `muse_spark__c58_tput__61873d9a6f_afdd060e`, CI commit `61873d9a6fb5fc16914246b86d070eae344001fb` (2026-11-26T04:04:20Z), artifact `bmk_agentic_musespark_tp4_conc58_kvdram-hicache_spec-draft_model_fp4_sglang_tp4-pp1-dcp1-pcp1-ep4-dpafalse_disa-b3f2e18fd89ff94aa3ef`.

**Confirm every `copied` and `derived` row before `make_baseline.py measure`.** Edit `draft.json` to fix one.

| field | value | source | kind |
|---|---|---|---|
| fingerprint.ci_commit | `61873d9a6fb5fc16914246b86d070eae344001fb` | CI run 45752853760: Actions API head_sha | exact |
| fingerprint.image | `lmsysorg/sglang-rocm:muse-spark-open-mi355-1106` | CI run 45752853760: bmk_agentic_musespark_tp4_conc58_kvdram-hicache_spec-draft_model_fp4_sglang_tp4-pp1-dcp1-pcp1-ep4-dpafalse_disa-b3f2e18fd89ff94aa3ef image | exact |
| fingerprint.image_digest | `sha256:d231181df079a5b271a0459d024492c84a36caf8cb26ee019abad29e17eea4d2` | CI run 45752853760: bmk_agentic_musespark_tp4_conc58_kvdram-hicache_spec-draft_model_fp4_sglang_tp4-pp1-dcp1-pcp1-ep4-dpafalse_disa-b3f2e18fd89ff94aa3ef image | exact |
| host.framework/tp/ep/num_gpus | `sglang/4/4/4` | CI run 45752853760: bmk_agentic_musespark_tp4_conc58_kvdram-hicache_spec-draft_model_fp4_sglang_tp4-pp1-dcp1-pcp1-ep4-dpafalse_disa-b3f2e18fd89ff94aa3ef | exact |
| host.dcp | `1` | server flags (--decode-context-parallel-size) | exact |
| host.server_flags | `--tensor-parallel-size 4 --expert-parallel-size 4 --revision c7bc74fd64371315a091bc15f9723882eead0dc1 --attention-backend aiter --page-size 128 --kv-cache-dtype fp8_e4m3 --mem-fraction-static 0.86 --max-running-requests 80 --speculative-algorithm DFLASH --speculative-draft-model-path RadixArk/Muse-S` | CI run 45752853760: server_logs_musespark_tp4_conc58_kvdram-hicache_spec-draft_m.../srt-single-node-logs.tar.gz: logs/config.yaml + server log | exact |
| launch.model_id/model_rev | `amd/Muse-Spark-Open-816B-A42B-Quark-MXFP4 @ c7bc74fd64371315a091bc15f9723882eead0dc1` | CI run 45752853760: server_logs_musespark_tp4_conc58_kvdram-hicache_spec-draft_m.../srt-single-node-logs.tar.gz: logs/config.yaml + server log (server log snapshot path) | exact |
| launch.draft_id/draft_rev | `RadixArk/Muse-Spark-Open-DFlash2 @ 46c90f412549c472941a68382d91a99e5e6372a0` | CI run 45752853760: server_logs_musespark_tp4_conc58_kvdram-hicache_spec-draft_m.../srt-single-node-logs.tar.gz: logs/config.yaml + server log (server log snapshot path) | exact |
| launch.corpus_id/corpus_rev | `semianalysisai/cc-traces-weka-062126 @ 23f152f6f0f9399a85901b89a6458def0ef16729` | bmk dataset name + HF commit history at the CI run | **derived** |
| host.server_env | `AIPERF_DATASET_MMAP_CACHE_DIR=/aiperf_mmap_cache; DCP_SIZE=1; DP_ATTENTION=false; EP_SIZE=4; FRAMEWORK=sglang; HF_HUB_CACHE=/hf-hub; HF_HUB_OFFLINE=1; HSA_ENABLE_SCRATCH_ASYNC_RECLAIM=0; IMAGE=lmsysorg/sglang-rocm:muse-spark-open-mi355-1106; INFMAX_CONTAINER_WORKSPACE=/workspace/InferenceX; KV_OFFLO` | server keys exact from CI run 45752853760 (server_logs_musespark_tp4_conc58_kvdram-hicache_spec-draft_m.../srt-single-node-logs.tar.gz: logs/config.yaml + server log); bench keys copied from muse_spark__c16_tput__8a76a78e41_11ba158f | **exact+copied** |
| launch.workspace_root/editable_packages/gsm8k | `/sgl-workspace/sglang / None / {'tool': 'sglang_few_shot', 'num_questions': 1319, 'concurrency': 64}` | copied from muse_spark__c16_tput__8a76a78e41_11ba158f | **copied** |
| host.model_path | `amd/Muse-Spark-Open-816B-A42B-Quark-MXFP4` | the template's convention (repo id) | **derived** |
| check: server's own arguments | `every parsed flag matches; 538 logged arguments read` | CI run 45752853760: server log `server_args=` dump | exact |

## Notes

- bmk dataset entries: 393 (the runner's offline corpus load must print the same number in prepare)
- CI aiperf command: /tmp/inferencex-agentic-55374/venv/bin/agentx profile --url http://10.24.112.136:8000 --model amd/Muse-Spark-Open-816B-A42B-Quark-MXFP4 --tokenizer amd/Muse-Spark-Open-816B-A42B-Quark-MXFP4 --concurrency 58 --benchmark-duration 3600 --tokenizer-trust-remote-code --server-metrics http://10.24.112.136
