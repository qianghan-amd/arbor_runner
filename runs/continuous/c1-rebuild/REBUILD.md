# c1 24 h kept tree, rebuilt with its aiter side (2026-12-03, Qiang via master)

Run 20261201-074102_619dd4ce_abbase-musespark-c1, cell muse_spark__c1_p90 (Arbor 619dd4ce, image
lmsysorg/sglang-rocm:muse-spark-open @ sha256:72065dfc, TP4, hold node v3-207). 24 h result: e2e_norm P90 65.46 -> 68.36.

## What the campaign kept (logs/campaign.log, "KEEP:" lines; 5 KEEPs, 8 REVERTs)

| iteration | KEEP | tree |
|---|---|---|
| 6 | fused router tail behind SGLANG_MUSE_ROUTER_TAIL (off) | sglang |
| 10 | small-M MXFP4 FlyDSL expert tiles behind SGLANG_MUSE_FLYDSL_SMALLM (off) | sglang |
| 17 | pre_expert_norm on AITER's prebuilt rms_norm behind SGLANG_MUSE_AITER_PRE_EXPERT_NORM (off) | sglang |
| 22 | AITER SWA verify 3D split-K behind AITER_UA_SWA_SPLITK (off) | **aiter** |
| 25 | AITER_UA_SWA_SPLITK=1 in the config; re-landed iteration 24's AITER full-attention verify packing behind AITER_UA_VERIFY_PACK (off) | config + **aiter** |

The S5 A/Bs that turned the other switches on (iterations 7, 11, 13, 18, 26) were REVERTs.

## How the kept tree is rebuilt (folder kept/)

1. sglang: the export's tree.patch.gz (Arbor's checkpoint tree.patch = landed.patch, root 9578cb1) and
   kept_arbor_config.json (AITER_UA_SWA_SPLITK=1), as on branch kept-trees.
2. aiter (/sgl-workspace/aiter, the repository of the editable tree /sgl-workspace/aiter/aiter; not in Arbor's
   checkpoint, and the container is gone): the two diffs the agent saved of its own aiter changes, applied in order:
   - trees/aiter_iter22.patch = the campaign's scratch file eval/swa_verify/iter22_aiter.diff (scratch.patch of the
     export): unified_attention.py blob 8218bf7 -> ca0444c, _triton_kernels/.../unified_attention.py 3cd6300 -> 4c6cf11.
   - trees/aiter_iter24.patch = sessions/full/iter_24/verify_pack/iter24_aiter.diff: unified_attention.py ca0444c ->
     d8b775f (on top of iteration 22's).
   The blob ids chain (8218bf7 -> ca0444c -> d8b775f), so the two are the cumulative aiter state of KEEP 22 + KEEP 25.
3. runner.sh apply_kept / apply_kept_trees (arbor-ci 43fb715 and later) apply both in the container; `git apply --check`
   refuses a base that differs from the image's.

Caveat: Arbor also "committed in /sgl-workspace/aiter/aiter" at iterations 6 (888d3d1) and 8 (02895fd) with no agent
change there (both iterations' diffs are sglang-only; the launcher warns that a commit in that repository takes the whole
repository, built files included). Nothing of those is rebuilt; the after measure tells whether anything is missing.

## Proof

Mode after (3600 s AgentX, then GSM8K sglang_few_shot 1319 on the same server, real acceptance: the record has no
SGLANG_SIMULATE_ACC_*), against the 24 h run's own after (P90 68.36). Pristine reference: mode baseline, same record.
