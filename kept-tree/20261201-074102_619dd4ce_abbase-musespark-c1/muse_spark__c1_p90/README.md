# Kept tree: 20261201-074102_619dd4ce_abbase-musespark-c1 / muse_spark__c1_p90

muse_spark c1_p90, Arbor 619dd4ce55fe07a70cba63dd9e7eaa80c8d53d2d, CI run None, record muse_spark__c1_p90__8a76a78e41_11ba158f.
Image `lmsysorg/sglang-rocm:muse-spark-open` @ `sha256:72065dfc0b87818ab415f96c0fc08848233d25f22b002ac8f28c33fad6ec82a4`. Node(s): crsuse2-m2m-v3-207.
Arbor bars: baseline 61.63662, best 67.10971 (e2e_norm_intvty_p90, max).

## Rebuild the kept tree
1. Start the image above (by digest). Its served tree is Arbor's workspace; the campaign's root commit is
   `9578cb1c63bbe3f92aa96467a406947403c24f37` (root tree `9ef4c9755f12fd9dd2952baa3b7898cae28117ee`): the image's tree as Arbor first committed it.
2. In that tree: `git apply tree.patch` (or `gunzip -k tree.patch.gz` first; the cumulative diff root -> kept; profiler
   output and binaries are not in it, see manifest.json `notes`).
3. Serve with kept_arbor_config.json (its `server_flags` and `server_env`): the kept launch.
4. outside.json lists edits outside the served tree (other editable packages); apply them as it says.

results.json: before/after AgentX numbers and GSM8K where they exist; keeps.json: the KEEPs and Arbor's bars.
manifest.json: every file's sha256; dropped files and patch sections; credential-shaped strings replaced.
