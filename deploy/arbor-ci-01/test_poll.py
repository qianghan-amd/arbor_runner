#!/usr/bin/env python3
"""The CPU test timer of arbor-ci-01 (plan v3 P7b; systemd arbor-test.timer, every 10 min, as arbortest).

    test_poll.py --config /etc/arbor-ci/test-sources.json [--root /srv/arbor-test] [--once-sha <name>=<sha>]

For each source whose `via` is "timer" (a source moved to GitHub Actions says "actions" and is skipped, so no commit is
tested twice): fetch its mirror, pick the refs to test, and run deploy/arbor-ci-01/ci-test.sh (the same entrypoint an
Actions job calls) on every head not tested yet, in a fresh worktree. Refs: the source's `refs`, plus each other branch
whose head commit's author email is in `branch_authors` (D7 A: branches Qiang pushes). Only branches of the repository
itself are seen; a fork's pull request never reaches this machine. Results: <root>/out/<name>/<sha12>/, a line in
<root>/state/history.jsonl, the last tested head per ref in <root>/state/<name>.json. Standard library only.
"""
import argparse
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent


def git(*args, cwd=None, check=True):
    p = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    if check and p.returncode:
        raise RuntimeError(f"git {' '.join(args)}: {p.stderr.strip()[-300:]}")
    return p.stdout.strip()


def mirror(root, src):
    m = root / "mirrors" / f"{src['name']}.git"
    if not m.exists():
        m.parent.mkdir(parents=True, exist_ok=True)
        git("clone", "-q", "--mirror", src["url"], str(m))
    else:
        git("-C", str(m), "fetch", "-q", "--prune")
    return m


def heads(m):
    """{ref: sha} of every branch in the mirror."""
    out = git("-C", str(m), "for-each-ref", "--format=%(refname) %(objectname)", "refs/heads")
    return dict(line.split(" ", 1) for line in out.splitlines() if line)


def pick(m, src, all_heads):
    """The refs to test: the listed ones, and the branches whose head is by a listed author."""
    want = {r: all_heads[r] for r in src.get("refs") or [] if r in all_heads}
    authors = {a.lower() for a in src.get("branch_authors") or []}
    if authors:
        for ref, sha in all_heads.items():
            if ref not in want and git("-C", str(m), "log", "-1", "--format=%ae", sha).lower() in authors:
                want[ref] = sha
    return want


def base_for(m, ref, sha, last, main_ref):
    """The ref the change sits on: the last tested head of the same ref, else its merge base with main, else sha~1."""
    if last and last != sha and subprocess.run(["git", "-C", str(m), "merge-base", "--is-ancestor", last, sha],
                                               capture_output=True).returncode == 0:
        return last
    if ref != main_ref and main_ref:
        b = git("-C", str(m), "merge-base", sha, main_ref, check=False)
        if b and b != sha:
            return b
    return f"{sha}~1"


def run_one(root, m, src, ref, sha, base, ci_test, timeout):
    short = sha[:12]
    out = root / "out" / src["name"] / short
    wt = root / "work" / f"{src['name']}-{short}"
    if wt.exists():
        git("-C", str(m), "worktree", "remove", "--force", str(wt), check=False)
        shutil.rmtree(wt, ignore_errors=True)
    git("-C", str(m), "worktree", "add", "-q", "--detach", str(wt), sha)
    try:
        p = subprocess.run(["bash", str(ci_test), str(wt), str(out), base], capture_output=True, text=True,
                           timeout=timeout)
        rc = p.returncode
    except subprocess.TimeoutExpired:
        rc = 124
    finally:
        git("-C", str(m), "worktree", "remove", "--force", str(wt), check=False)
        shutil.rmtree(wt, ignore_errors=True)
    res = {}
    if (out / "result.json").is_file():
        res = json.loads((out / "result.json").read_text())
    return rc, res, out


def prune(root, days):
    cut = time.time() - days * 86400
    for d in (root / "out").glob("*/*"):
        if d.is_dir() and d.stat().st_mtime < cut:
            shutil.rmtree(d, ignore_errors=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", type=Path, required=True)
    ap.add_argument("--root", type=Path, default=Path("/srv/arbor-test"))
    ap.add_argument("--ci-test", type=Path, default=HERE / "ci-test.sh")
    ap.add_argument("--timeout", type=int, default=45 * 60)
    ap.add_argument("--keep-days", type=int, default=30)
    args = ap.parse_args()
    root = args.root
    (root / "state").mkdir(parents=True, exist_ok=True)
    import fcntl   # POSIX only; the helpers above are tested on Windows too
    lock = open(root / "poll.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("another poll is running")
        return 0
    cfg = json.loads(args.config.read_text())
    worst = 0
    for src in cfg["sources"]:
        if src.get("via", "timer") != "timer":
            print(f"{src['name']}: via {src.get('via')}: skipped (tested elsewhere)")
            continue
        try:
            m = mirror(root, src)
            all_heads = heads(m)
            want = pick(m, src, all_heads)
        except Exception as e:   # one source's network or git failure is that source's, not the poll's
            print(f"{src['name']}: {e}")
            worst = max(worst, 2)
            continue
        sf = root / "state" / f"{src['name']}.json"
        state = json.loads(sf.read_text()) if sf.exists() else {}
        for ref, sha in sorted(want.items()):
            if state.get(ref) == sha:
                continue
            base = base_for(m, ref, sha, state.get(ref), src.get("main_ref", "refs/heads/main"))
            t0 = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            rc, res, out = run_one(root, m, src, ref, sha, base, args.ci_test, args.timeout)
            prev = (state.get("_status") or {}).get(ref)
            status = res.get("status") or ("timeout" if rc == 124 else "error")
            row = {"at": t0, "source": src["name"], "ref": ref, "sha": sha, "base": base, "rc": rc, "status": status,
                   "previous_status": prev, "counts": res.get("counts"), "failed": (res.get("failed") or [])[:20],
                   "seconds": res.get("seconds"), "out": str(out)}
            with open(root / "state" / "history.jsonl", "a") as f:
                f.write(json.dumps(row) + "\n")
            state[ref] = sha
            state.setdefault("_status", {})[ref] = status
            sf.write_text(json.dumps(state, indent=1) + "\n")
            print(f"{src['name']} {ref} {sha[:12]}: {status} {res.get('counts')}")
            worst = max(worst, 0 if status == "pass" else 1)
    prune(root, args.keep_days)
    return worst


if __name__ == "__main__":
    sys.exit(main())
