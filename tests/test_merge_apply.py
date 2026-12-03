"""scripts/runner/merge_apply.py: the second kept tree on top of the first, file by file; a conflict keeps the first."""
import json
import subprocess
import sys

from arbor_ab import REPO_ROOT

sys.path.insert(0, str(REPO_ROOT / "scripts" / "runner"))
import merge_apply  # noqa: E402


def git(repo, *a):
    return subprocess.run(["git", "-C", str(repo), "-c", "user.email=t@t", "-c", "user.name=t", "-c", "core.autocrlf=false", *a],
                          check=True, capture_output=True, text=True).stdout


def diff_of(repo, change):
    """The patch `change` (path -> new text) makes on the repo's HEAD, as the campaign's tree.patch would be."""
    for p, t in change.items():
        (repo / p).write_bytes(t.encode())
    git(repo, "add", "-A")
    d = git(repo, "diff", "--cached", "--full-index")
    git(repo, "reset", "-q", "--hard", "HEAD")
    return d


def test_merge_applies_merges_and_keeps_the_first_tree_on_a_conflict(tmp_path):
    repo = tmp_path / "ws"
    repo.mkdir()
    git(repo, "init", "-q")
    lines = [f"line {i}\n" for i in range(12)]
    (repo / "a.py").write_bytes("".join(lines).encode())
    (repo / "b.py").write_bytes(b"B = 1\n")
    (repo / "c.py").write_bytes(b"C = 1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "root")
    first = diff_of(repo, {"a.py": "".join(["FIRST 0\n"] + lines[1:]), "c.py": "C = 2\n"})
    second = diff_of(repo, {"a.py": "".join(lines[:10] + ["SECOND 10\n", lines[11]]), "b.py": "B = 2\n",
                            "c.py": "C = 3\n"})
    p1 = tmp_path / "first.patch"
    p1.write_bytes(first.encode())
    git(repo, "apply", str(p1))
    git(repo, "commit", "-q", "-am", "first kept tree")
    p2 = tmp_path / "second.patch"
    p2.write_bytes(second.encode())
    report = tmp_path / "merge.json"
    assert merge_apply.main([str(repo), str(p2), str(report), "second"]) == 0
    got = {r["path"]: r["result"] for r in json.loads(report.read_text())["files"]}
    assert got["b.py"] == "applied" and got["a.py"] in ("applied", "merged") and got["c.py"] == "conflict"
    a = (repo / "a.py").read_text()
    assert a.startswith("FIRST 0\n") and "SECOND 10\n" in a                  # both trees' edits of a.py
    assert (repo / "b.py").read_text() == "B = 2\n" and (repo / "c.py").read_text() == "C = 2\n"   # c.py: the first's
    assert not git(repo, "ls-files", "-u").strip()                          # nothing left unmerged
