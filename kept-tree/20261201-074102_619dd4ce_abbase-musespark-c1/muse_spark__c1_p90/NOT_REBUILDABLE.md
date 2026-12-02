# This folder does not hold the whole kept tree

Found 2026-12-02. The KEEPs of this campaign also changed /sgl-workspace/aiter/aiter: the tree moved from 27e77606
(start) to b3948a0f (iteration 25, a KEEP; session trees.json and kept.json). Only the served sglang tree is saved here
(tree.patch.gz). Arbor's checkpoint holds only the sglang history (history.bundle, root.commit), and the
campaign container is gone. So the aiter edits are lost, and tree.patch.gz plus kept_arbor_config.json rebuild only
part of the kept tree. submit_ab_test.py refuses this folder for mode after ("KEEPs in other editable trees").
The /opt/venv/.../flydsl tree has the same commit at the start and at the end (b7b14d3d): it is unchanged.
The c1 24 h result itself (after e2e_norm P90 65.46 -> 68.36, same node) was measured in the campaign's own container,
with the aiter edits in place.
