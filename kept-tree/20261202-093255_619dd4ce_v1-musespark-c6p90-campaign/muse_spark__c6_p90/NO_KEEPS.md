# No KEEPs: nothing to rebuild

This campaign (Muse Spark v1, CI 42879019953 c6_p90, 240 min) kept nothing: campaign_exit keeps 0, 5 iterations
(iteration 5 not measured), best = the root baseline (e2e_norm P90 33.244).

The kept tree is the image's own tree with the record's launch, unchanged. kept_arbor_config.json, outside.json and
scratch.patch.gz here come from Arbor's last checkpoint, which held iteration 4's PROBE (kept.json verdict 'probe'), a state
Arbor did not keep: do not apply or serve them as the kept tree. README.md's rebuild steps do not apply.
(scripts/export_kept_tree.py now saves no patch or config for a 0-KEEP run, 2026-12-02.)
