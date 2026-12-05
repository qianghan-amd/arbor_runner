# Kept tree: 20261204-205123_619dd4ce_abbase-kimik31pro-c1 / kimik31pro__c1_p90

kimik31pro c1_p90, Arbor 619dd4ce55fe07a70cba63dd9e7eaa80c8d53d2d, CI run 44640765021, record kimik31pro__c1_p90__2bf834d5d3_552f7496.
Image `vllm/vllm-openai-rocm:kimi-k31-712d9eb` @ `sha256:7c167350f127a3019ac2c2fc99f6d3229356e8e8e033a7634c3201f072f0ecf4`. Node(s): crsuse2-m2m-v3-036.
Arbor bars: baseline 68.64461, best 94.66459 (e2e_norm_intvty_p90, max).

## Rebuild the kept tree
1. Start the image above (by digest). Its served tree is Arbor's workspace; the campaign's root commit is
   `57c52736fe0dc9710d08bd91e56ea5a2e797c458` (root tree `05d1579a657a143359d2c4dda9e46606ef78237e`): the image's tree as Arbor first committed it.
2. In that tree: `git apply tree.patch` (or `gunzip -k tree.patch.gz` first; the cumulative diff root -> kept; profiler
   output and binaries are not in it, see manifest.json `notes`).
   Or take the exact commits: `git fetch <path>/history.bundle` and check out `d2f10d70e8472f4b94ff916a2686151f516424c8`.
3. Serve with kept_arbor_config.json (its `server_flags` and `server_env`): the kept launch.
4. outside.json lists edits outside the served tree (other editable packages); apply them as it says.

results.json: before/after AgentX numbers and GSM8K where they exist; keeps.json: the KEEPs and Arbor's bars.
manifest.json: every file's sha256; dropped files and patch sections; credential-shaped strings replaced.
