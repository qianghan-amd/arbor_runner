# Kept tree: 20261203-104820_fd94274c_cycle1-camp-c58 / muse_spark__c58_tput

muse_spark c58_tput, Arbor fd94274ce2c0c2f0738aa52e759173a27c027d83, CI run None, record muse_spark__c58_tput__custom_a23f2d94.
Image `lmsysorg/sglang-rocm:muse-spark-open-mi355-1106` @ `sha256:d231181df079a5b271a0459d024492c84a36caf8cb26ee019abad29e17eea4d2`. Node(s): crsuse2-m2m-v3-128.
Arbor bars: baseline 55900.73627, best 55900.73627 (total_throughput, max).

**No KEEPs: nothing to rebuild.** The kept tree is the image above with the record launch, unchanged.

## Rebuild the kept tree
1. Start the image above (by digest). Its served tree is Arbor's workspace; the campaign's root commit is
   `9578cb1c63bbe3f92aa96467a406947403c24f37` (root tree `9ef4c9755f12fd9dd2952baa3b7898cae28117ee`): the image's tree as Arbor first committed it.
2. In that tree: `git apply tree.patch` (or `gunzip -k tree.patch.gz` first; the cumulative diff root -> kept; profiler
   output and binaries are not in it, see manifest.json `notes`).
3. Serve with kept_arbor_config.json (its `server_flags` and `server_env`): the kept launch.
4. outside.json lists edits outside the served tree (other editable packages); apply them as it says.

results.json: before/after AgentX numbers and GSM8K where they exist; keeps.json: the KEEPs and Arbor's bars.
manifest.json: every file's sha256; dropped files and patch sections; credential-shaped strings replaced.
