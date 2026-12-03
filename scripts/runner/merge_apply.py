"""Apply a second kept tree's patch on top of the first, file by file (arbor-continuous, 2026-12-03).

Usage (in the container, from runner.sh apply_kept): python3 merge_apply.py <repo top> <patch> <report.json> <label>

Two campaigns of a cycle start from the same root and each keeps its own changes. The first kept tree is applied in
full (apply_kept). Each file section of the second is then applied on its own: as is when it applies cleanly, else
with git's 3-way merge (the patch's index lines name the root's blobs, which the image's repository holds). A file
the 3-way merge cannot settle keeps the first tree's version: no conflict is resolved by hand or by guess (INTENT
D3: the code a cycle measures is code a campaign kept). The report lists each file: applied, merged, conflict.
"""
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path


def sections(patch):
    """[(path, text)] per `diff --git` section; the path is the b/ side."""
    parts = re.split(r"(?m)^(?=diff --git )", patch)
    out = []
    for p in parts:
        m = re.match(r"diff --git a/(\S+) b/(\S+)", p)
        if m:
            out.append((m.group(2), p))
    return out


def git(repo, *args, stdin=None):
    return subprocess.run(["git", "-C", repo, *args], input=stdin, capture_output=True, text=True)


def merge(repo, patch_text):
    rows = []
    for path, text in sections(patch_text):
        with tempfile.NamedTemporaryFile("w", suffix=".patch", delete=False, newline="\n") as f:
            f.write(text)
        try:
            if git(repo, "apply", "--check", f.name).returncode == 0:
                ok = git(repo, "apply", f.name).returncode == 0
                rows.append({"path": path, "result": "applied" if ok else "conflict"})
                continue
            r = git(repo, "apply", "--3way", f.name)
            unmerged = git(repo, "ls-files", "-u", "--", path).stdout.strip()
            if r.returncode == 0 and not unmerged:
                rows.append({"path": path, "result": "merged"})
                continue
            # keep the first tree's version of this file: back to HEAD (index and file), or gone if HEAD lacks it
            if git(repo, "cat-file", "-e", f"HEAD:{path}").returncode == 0:
                git(repo, "checkout", "-q", "HEAD", "--", path)
            else:
                git(repo, "rm", "-q", "-f", "--cached", "--ignore-unmatch", "--", path)
                Path(repo, path).unlink(missing_ok=True)
            rows.append({"path": path, "result": "conflict", "detail": (r.stderr or "").strip()[-300:]})
        finally:
            Path(f.name).unlink(missing_ok=True)
    return rows


def main(argv):
    repo, patch, report, label = argv
    rows = merge(repo, Path(patch).read_text(encoding="utf-8", errors="replace"))
    Path(report).write_text(json.dumps({"label": label, "files": rows}, indent=1) + "\n", encoding="utf-8")
    n = {k: sum(r["result"] == k for r in rows) for k in ("applied", "merged", "conflict")}
    print(f"merge {label}: {len(rows)} file(s): {n['applied']} applied, {n['merged']} merged (3-way), "
          f"{n['conflict']} conflict(s) kept from the first tree" + (
              ": " + ", ".join(r["path"] for r in rows if r["result"] == "conflict")[:600] if n["conflict"] else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
