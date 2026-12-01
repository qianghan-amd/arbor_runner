# Kept tree: 20261130-014423_619dd4ce_live2-dsv41-45587499093 / dsv41flash__c1_p90

dsv41flash c1_p90, Arbor 619dd4ce55fe07a70cba63dd9e7eaa80c8d53d2d, CI run 45587499093, record dsv41flash__c1_p90__7d82619914_495cfc8a.
Image `vllm/vllm-openai-rocm:nightly-c2cc003c5b644095cabcd5212d2967546ce344f8` @ `sha256:1dd7481dddd4f71bc3fa61cb86e713a6547aec7e607c26b2af16a04f8001b271`. Node(s): crsuse2-m2m-v3-017, crsuse2-m2m-v3-188, crsuse2-m2m-v3-195, crsuse2-m2m-v3-242.
Arbor bars: baseline 215.967, best 225.02123 (e2e_norm_intvty_p90, max).

## Rebuild the kept tree
1. Start the image above (by digest). Its served tree is Arbor's workspace; the campaign's root commit is
   `48db39d171e33c3a7284441b95bc7136d884eca0` (root tree `6c423fb0a73e4bc5896f084127e27ce63b73a98c`): the image's tree as Arbor first committed it.
2. In that tree: `git apply tree.patch` (the cumulative diff root -> kept; profiler output and binaries are not in it,
   see manifest.json `notes`).
   Or take the exact commits: `git fetch <path>/history.bundle` and check out `5a61d57395b2a8e9333650ba5c132941cc31be54`.
3. Serve with kept_arbor_config.json (its `server_flags` and `server_env`): the kept launch.
4. outside.json lists edits outside the served tree (other editable packages); apply them as it says.

results.json: before/after AgentX numbers and GSM8K where they exist; keeps.json: the KEEPs and Arbor's bars.
manifest.json: every file's sha256; dropped files and patch sections; credential-shaped strings replaced.
