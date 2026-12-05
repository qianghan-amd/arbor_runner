"""deploy/arbor-ci-01/test_poll.py: which heads it tests, the base it gives, and one run through a stand-in ci-test.sh
(offline: local git repositories)."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from arbor_ab import REPO_ROOT
from test_runner_sh import BASH

sys.path.insert(0, str(REPO_ROOT / "deploy" / "arbor-ci-01"))
import health as hc  # noqa: E402
import sched_poll as sp  # noqa: E402
import test_poll as tp  # noqa: E402


def fake(answers):
    """A stand-in for health.sh: the first key found in the joined argv picks (rc, stdout, stderr)."""
    def run(argv, timeout=60):
        s = " ".join(argv)
        return next((v for k, v in answers.items() if k in s), (1, "", "no answer"))
    return run


def test_health_login_nfs_and_unit_levels():
    cfg = {**hc.DEFAULTS, "login_hosts": ["a", "b"]}
    assert hc.check_login(cfg, fake({" a true": (0, "", "")})) == ("warn", "down: b", "a")
    assert hc.check_login(cfg, fake({}))[0] == "crit"
    df = "Filesystem 1024-blocks Used Available Capacity Mounted\nnfs 1 1 {} 100% /shared_nfs"
    assert hc.check_nfs(cfg, "a", fake({"df": (0, df.format(int(0.79 * 1024 ** 3)), "")})) == ("crit", "0.79 TB free")
    assert hc.check_nfs(cfg, "a", fake({"df": (0, df.format(7 * 1024 ** 3), "")}))[0] == "warn"
    assert hc.check_nfs(cfg, None) == ("warn", "not checked: no login host")
    show = "Result={}\nActiveState={}\nExecMainExitTimestamp=@{}"
    assert hc.check_unit("u", 30, fake({"show": (0, show.format("exit-code", "inactive", 1000), "")}))[0] == "crit"
    assert hc.check_unit("u", 30, fake({"show": (0, show.format("success", "activating", 1000), "")})) == ("ok", "running")
    assert hc.check_unit("u", 30, fake({"show": (0, show.format("success", "inactive", 1000), "")}), now=1000 + 45 * 60) \
        == ("crit", "last run ended 45 min ago")


def test_health_alerts_once_per_level_change_and_on_a_test_regression(tmp_path):
    hist = tmp_path / "history.jsonl"
    hist.write_text(json.dumps({"source": "Arbor", "ref": "r", "sha": "a" * 40, "status": "pass", "previous_status": None})
                    + "\n")
    seen, regs = hc.test_regressions(hist, 0)
    assert (seen, regs) == (1, [])
    with open(hist, "a") as f:
        f.write(json.dumps({"source": "Arbor", "ref": "r", "sha": "b" * 40, "status": "fail", "previous_status": "pass"})
                + "\n")
    seen, regs = hc.test_regressions(hist, seen)
    assert seen == 2 and [r["sha"][0] for r in regs] == ["b"]
    root = tmp_path / "root"
    (root / "state").mkdir(parents=True)
    doc, out = hc.record(root, {"nfs": ("crit", "0.79 TB free"), "srv": ("ok", "1 % used")})
    assert [(a["key"], a["previous"], a["level"]) for a in out] == [("nfs", "ok", "crit")]
    (root / "state" / "health.json").write_text(json.dumps(doc))
    _, out = hc.record(root, {"nfs": ("crit", "0.70 TB free"), "srv": ("ok", "1 % used")})
    assert out == []                                                       # no repeat while the level stays
    lines = (root / "alerts" / "alerts.jsonl").read_text().splitlines()
    assert len(lines) == 1


def test_sched_poll_follows_only_the_runs_marked_follow_here(tmp_path):
    def run(name, submitted=True, *marks):
        rd = tmp_path / "runs" / name
        rd.mkdir(parents=True)
        (rd / "run_config.json").write_text(json.dumps({"submitted": submitted}))
        for m in marks:
            (rd / m).write_text("")
    run("a-committed-elsewhere")                                   # no marker: never touched
    run("b-here", True, ".follow-here")
    run("c-here-done", True, ".follow-here", ".done")
    run("d-here-not-submitted", False, ".follow-here")
    assert [rd.name for rd in sp.followed(tmp_path)] == ["b-here"]


def git(cwd, *a, email="dev@example.com"):
    # the author through the environment: a pre-commit hook exports GIT_AUTHOR_EMAIL, which beats `-c user.email`
    env = {**os.environ, "GIT_AUTHOR_EMAIL": email, "GIT_COMMITTER_EMAIL": email,
           "GIT_AUTHOR_NAME": "dev", "GIT_COMMITTER_NAME": "dev"}
    return subprocess.run(["git", "-C", str(cwd), *a], check=True, capture_output=True, text=True,
                          env=env).stdout.strip()


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "src"
    r.mkdir()
    git(r, "init", "-q", "-b", "main")
    (r / "a.txt").write_text("1\n")
    git(r, "add", "-A")
    git(r, "commit", "-q", "-m", "one")
    git(r, "checkout", "-q", "-b", "qiang-branch")
    (r / "a.txt").write_text("2\n")
    git(r, "commit", "-q", "-am", "two", email="qiangh@amd.com")
    git(r, "checkout", "-q", "-b", "other-branch", "main")
    (r / "b.txt").write_text("x\n")
    git(r, "add", "-A")
    git(r, "commit", "-q", "-m", "other", email="someone@example.com")
    git(r, "checkout", "-q", "main")
    return r


def test_pick_tests_main_and_the_listed_authors_branches_only(repo, tmp_path):
    src = {"name": "S", "url": repo.as_posix(), "refs": ["refs/heads/main"], "branch_authors": ["QiangH@amd.com"]}
    m = tp.mirror(tmp_path / "root", src)
    want = tp.pick(m, src, tp.heads(m))
    assert sorted(want) == ["refs/heads/main", "refs/heads/qiang-branch"]      # other-branch: another author


def test_base_is_the_last_tested_head_else_the_merge_base_with_main(repo, tmp_path):
    src = {"name": "S", "url": repo.as_posix()}
    m = tp.mirror(tmp_path / "root", src)
    h = tp.heads(m)
    main, qb = h["refs/heads/main"], h["refs/heads/qiang-branch"]
    assert tp.base_for(m, "refs/heads/qiang-branch", qb, None, "refs/heads/main") == main
    assert tp.base_for(m, "refs/heads/qiang-branch", qb, main, "refs/heads/main") == main   # last tested, an ancestor
    assert tp.base_for(m, "refs/heads/main", main, None, "refs/heads/main") == f"{main}~1"


@pytest.mark.skipif(BASH is None or os.name == "nt", reason="the poll itself runs on Linux (fcntl)")
def test_poll_runs_each_new_head_once_and_skips_actions_sources(repo, tmp_path):
    stub = tmp_path / "ci-test.sh"
    stub.write_text('#!/bin/bash\nmkdir -p "$2"; echo "$1 $3" >> "$CALLS"\n'
                    'echo \'{"status": "pass", "counts": {"passed": 3}}\' > "$2/result.json"\n')
    cfg = tmp_path / "sources.json"
    cfg.write_text(json.dumps({"sources": [
        {"name": "S", "url": repo.as_posix(), "refs": ["refs/heads/main"], "via": "timer"},
        {"name": "T", "url": repo.as_posix(), "refs": ["refs/heads/main"], "via": "actions"}]}))
    root = tmp_path / "root"
    env = {**os.environ, "CALLS": str(tmp_path / "calls")}
    cmd = [sys.executable, str(REPO_ROOT / "deploy" / "arbor-ci-01" / "test_poll.py"), "--config", str(cfg),
           "--root", str(root), "--ci-test", str(stub)]
    p = subprocess.run(cmd, capture_output=True, text=True, env=env)
    assert p.returncode == 0, p.stdout + p.stderr
    assert "T: via actions: skipped" in p.stdout
    assert len((tmp_path / "calls").read_text().splitlines()) == 1
    hist = [json.loads(l) for l in (root / "state" / "history.jsonl").read_text().splitlines()]
    assert [(h["source"], h["status"]) for h in hist] == [("S", "pass")]
    p = subprocess.run(cmd, capture_output=True, text=True, env=env)                     # nothing new: no second run
    assert p.returncode == 0 and len((tmp_path / "calls").read_text().splitlines()) == 1
    assert not list((root / "work").glob("*"))                                          # worktrees removed
