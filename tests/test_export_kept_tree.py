"""scripts/export_kept_tree.py: filters, scrubbing, caps and the append-only rule (offline: the collected data is built
here as the login-node program returns it)."""
import base64
import json
import sys

import pytest

from arbor_ab import REPO_ROOT

sys.path.insert(0, str(REPO_ROOT / "scripts"))
import export_kept_tree as ekt  # noqa: E402

PATCH = ("diff --git a/models/x.py b/models/x.py\n--- a/models/x.py\n+++ b/models/x.py\n@@ -1 +1 @@\n-a\n+b\n"
         "diff --git a/arbor/prof/run.rocprofv3 b/arbor/prof/run.rocprofv3\nnew file mode 100644\n+huge trace\n"
         "diff --git a/lib/k.so b/lib/k.so\nGIT binary patch\nliteral 3\nabc\n")


def got(patch=PATCH, extra=None, keeps=2):
    files = {"tree/tree.patch": patch.encode(), "tree/config.json": json.dumps(
                 {"server_flags": "--tp 4", "server_env": {"API_KEY": "sk-ant-" + "a" * 40, "X": "1"}}).encode(),
             "tree/outside.json": b"{}", "tree/scratch.patch": b"",
             "cell/campaign_exit.json": json.dumps({"reason": "deadline", "iteration": 8, "keeps": keeps}).encode(),
             "cell/sessions/full/kept.json": json.dumps({"workspace": "5a61d57", "iteration": 8}).encode(),
             "cell/baseline_record.json": json.dumps({"epoch_id": "e1", "model": "dsv41flash",
                                                      "target": {"key": "c1_p90"},
                                                      "fingerprint": {"image": "img", "image_digest": "sha256:ab"}}).encode()}
    files.update(extra or {})
    return {"files": {k: base64.b64encode(v).decode() for k, v in files.items()}, "skipped": {}, "nodes": ["v3-242"],
            "checkpoint": {"bars": {"baseline": 215.9, "best_metric": 225.0, "metric_name": "p90"},
                           "history": {"root": "48db39d", "head": "5a61d57"}, "fingerprint": {"root_tree": "6c42"}},
            "ledger_keeps": [{"type": "KEEP", "iteration": 7}]}


RC = {"run_id": "r1", "mode": "campaign", "commit": "619dd4ce", "ci_run": "45587499093", "cells": []}


def test_patch_filter_drops_profiler_output_and_binaries():
    p, dropped = ekt.filter_patch(PATCH)
    assert "models/x.py" in p and "rocprofv3" not in p and "GIT binary patch" not in p
    assert dropped == ["arbor/prof/run.rocprofv3", "lib/k.so"]


def test_scrub_replaces_credential_shaped_strings():
    t, n = ekt.scrub('key=sk-ant-' + 'b' * 40 + ' token: "' + 'z' * 24 + '" ghp_' + 'c' * 36 + ' api_key=dummy')
    assert n == 3 and "sk-ant-bbbb" not in t and "zzzz" not in t and "ghp_cccc" not in t and "api_key=dummy" in t


def test_scrub_leaves_a_module_path_alone():
    # Muse Spark c6 cycle 1 (2026-12-04): a context line was redacted, and the patch would not apply
    line = '     "rmsnorm_scale_shift_per_token": "norm.rmsnorm_scale_shift_triton",'
    assert ekt.scrub(line) == (line, 0)
    assert ekt.scrub('"api_token": "aB3dE5gH7jK9mN1pQ"')[1] == 1


def test_build_writes_the_rebuild_set_with_a_manifest():
    files = ekt.build(None, "c", got(), RC)
    for name in ("tree.patch", "kept_arbor_config.json", "outside.json", "checkpoint.json", "keeps.json", "run.json",
                 "results.json", "README.md", "manifest.json"):
        assert name in files, name
    assert "scratch.patch" not in files                              # empty: not written
    man = json.loads(files["manifest.json"])
    assert man["notes"]["patch_sections_dropped"] == ["arbor/prof/run.rocprofv3", "lib/k.so"]
    assert man["notes"]["redacted"] == {"kept_arbor_config.json": 1} and b"sk-ant-aaaa" not in files["kept_arbor_config.json"]
    import hashlib
    assert all(man["files"][n]["sha256"] == hashlib.sha256(files[n]).hexdigest() for n in man["files"])
    run = json.loads(files["run.json"])
    assert (run["base_commit"], run["kept_head"], run["image_digest"], run["nodes"]) == ("48db39d", "5a61d57", "sha256:ab", ["v3-242"])
    assert "git apply tree.patch" in files["README.md"].decode() and json.loads(files["keeps.json"])["keeps"] == 2


def test_caps_drop_big_files_and_keep_the_patch_first(monkeypatch):
    monkeypatch.setattr(ekt, "MAX_FILE", 400)
    files = ekt.build(None, "c", got(extra={"history/history.bundle": b"B" * 1000}), RC)
    man = json.loads(files["manifest.json"])
    assert "history.bundle" not in files and "history.bundle" in man["notes"]["dropped"] and "tree.patch" in files


def test_the_kept_patch_is_not_dropped_by_the_file_cap(monkeypatch):
    # Muse Spark c6 cycle 1 (2026-12-04): tree.patch.gz 2.6 MB > MAX_FILE 2 MB was dropped; only the run cap holds it
    monkeypatch.setattr(ekt, "MAX_FILE", 50)
    files = ekt.build(None, "c", got(extra={"history/history.bundle": b"B" * 1000}), RC)
    man = json.loads(files["manifest.json"])
    assert len(files["tree.patch"]) > 50 and "tree.patch" not in man["notes"]["dropped"]
    assert "history.bundle" in man["notes"]["dropped"]
    monkeypatch.setattr(ekt, "MAX_RUN", 50)
    man = json.loads(ekt.build(None, "c", got(), RC)["manifest.json"])
    assert man["notes"]["dropped"]["tree.patch"] == "run cap 50 reached"


def test_append_only_and_complete(tmp_path):
    ekt.write(tmp_path, "r1", "c", {"a.txt": b"1", "manifest.json": b'{"files": {"a.txt": {}}}'})
    with pytest.raises(SystemExit, match="append-only"):
        ekt.write(tmp_path, "r1", "c", {"a.txt": b"2"})
    # --complete (Muse Spark c16, 2026-12-02: its first export lacked tree.patch): adds what is missing, rewrites nothing
    man = json.dumps({"files": {"a.txt": {"sha256": "x"}, "tree.patch.gz": {"sha256": "y"}}}).encode()
    d, written = ekt.write(tmp_path, "r1", "c", {"a.txt": b"2", "tree.patch.gz": b"P", "manifest.json": man}, complete=True)
    assert written == ["manifest.2.json", "tree.patch.gz"] and (d / "a.txt").read_bytes() == b"1"
    assert list(json.loads((d / "manifest.2.json").read_text())["files"]) == ["tree.patch.gz"]
    assert ekt.write(tmp_path, "r1", "c", {"a.txt": b"3", "manifest.json": man}, complete=True)[1] == []


def test_big_patch_is_kept_compressed_and_gzip_transport(monkeypatch):
    # Muse Spark c16 (2026-12-02): a 2.6 MB tree.patch was dropped by the raw cap before the filter
    import gzip
    monkeypatch.setattr(ekt, "GZ_OVER", 200)
    big = "diff --git a/m.py b/m.py\n--- a/m.py\n+++ b/m.py\n@@ -1 +1 @@\n-a\n" + "+x = 1\n" * 200
    g = got(patch=big)
    g["files"]["tree/tree.patch"] = base64.b64encode(gzip.compress(big.encode())).decode()
    g["gz"] = ["tree/tree.patch"]                                   # as the login-node program sends a big file
    files = ekt.build(None, "c", g, RC)
    assert "tree.patch" not in files and gzip.decompress(files["tree.patch.gz"]).decode() == big
    assert json.loads(files["manifest.json"])["notes"]["compressed"] == ["tree.patch.gz"]


def test_scrub_leaves_code_alone():
    # Muse Spark c16 (2026-12-02): two code lines were taken for credentials and the patch no longer applied
    code = "+    token = _bucket_token_for(bucket)\n+        req_to_token = self.req_to_token_pool.req_to_token\n"
    assert ekt.scrub(code) == (code, 0)
    t, n = ekt.scrub('api_key = "abcdefghijklmnopqrstuvwx"')
    assert n == 1 and "abcdefghij" not in t


def test_no_keeps_saves_no_patch_or_config():
    # Muse Spark v1 c6 (2026-12-02): 0 KEEPs, the checkpoint held iteration 4's probe; it must not pass for a kept tree
    files = ekt.build(None, "c", got(keeps=0), RC)
    assert not {"tree.patch", "kept_arbor_config.json", "outside.json"} & set(files)
    man = json.loads(files["manifest.json"])
    assert "kept nothing" in man["notes"]["no_keeps"] and "No KEEPs" in files["README.md"].decode()


def test_other_editable_trees_travel_with_the_kept_tree(tmp_path):
    # Muse Spark c1 24 h (2026-12-02): its aiter KEEPs were lost; runner.sh save_trees now leaves kept_trees/ in the cell
    trees = json.dumps({"trees": [{"path": "/sgl-workspace/aiter/aiter", "start": "27e7", "kept": "b394"}]}).encode()
    aiter = "diff --git a/k.py b/k.py\n--- a/k.py\n+++ b/k.py\n@@ -1 +1 @@\n-a\n+b\n"
    files = ekt.build(None, "c", got(extra={"cell/kept_trees/sgl-workspace_aiter_aiter.patch": aiter.encode(),
                                            "cell/kept_trees/trees.json": trees}), RC)
    assert files["trees/sgl-workspace_aiter_aiter.patch"].decode() == aiter and files["trees/trees.json"] == trees
    d, written = ekt.write(tmp_path, "r1", "c", files)
    assert (d / "trees" / "sgl-workspace_aiter_aiter.patch").read_text() == aiter
    assert not any(n.startswith("trees/") for n in ekt.build(None, "c", got(keeps=0, extra={
        "cell/kept_trees/trees.json": trees}), RC))                         # 0 KEEPs: nothing of the trees either


def test_collect_takes_the_newest_checkpoint_with_a_tree(tmp_path):
    # Muse Spark c6 cycle 1 (2026-12-04): the container was removed, passes 18-20 saved tree None; the 7 KEEPs are in 0017
    import zlib
    cps = tmp_path / "sessions" / "full" / "checkpoints"
    (cps / "objects").mkdir(parents=True)
    (cps / "objects" / "p17").write_bytes(zlib.compress(b"diff --git a/x b/x\n"))
    (cps / "0017.json").write_text(json.dumps({"id": "0017", "iteration": 17, "tree": {"files": {"tree.patch": "p17"}},
                                               "history": {"root": "9578", "head": "8c61"}}))
    for n in ("0018", "0019", "0020"):
        (cps / f"{n}.json").write_text(json.dumps({"id": n, "iteration": int(n), "tree": None, "history": {}}))
    (cps / "LATEST").write_text("0020\n")
    import contextlib
    import io
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        exec(ekt.COLLECT, {"PAYLOAD": {"cell_dir": str(tmp_path), "max_file": 1 << 20, "max_transfer": 1 << 20}})
    out = json.loads(buf.getvalue())
    assert out["checkpoint"]["id"] == "0017" and out["checkpoint"]["history"]["head"] == "8c61"
    assert base64.b64decode(out["files"]["tree/tree.patch"]) == b"diff --git a/x b/x\n"
    assert any("0020 (LATEST) captured no tree; used 0017" in e for e in out["errors"])
