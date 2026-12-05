"""The execution-backend boundary (design.md 5.1): the orchestrator works through the contract alone."""
import json
import shutil
import subprocess
import sys

import pytest

from arbor_ab import REPO_ROOT, backends
from arbor_ab.backends import crusoe_slurm

sys.path.insert(0, str(REPO_ROOT / "scripts"))
import poll_status  # noqa: E402
import submit_ab_test  # noqa: E402

LOCAL = {"backend": "crusoe_slurm", "ssh": {"login_host": "h", "github_relay_host": "r"},
         "remote": {"work_root": "/w", "infx_clone": "/x/InferenceX", "node_local_root": "/nl", "shared_hf_hub": "/hub"},
         "slurm": {"qos": "amd-agentx-qos", "account": "amd-agentx"}, "arbor": {"clone": "../Arbor", "gateway_env": None}}
CLUSTER = {"partition": "amd-spur-v2", "qos_max_wall_minutes": {"amd-burst-qos": 1440, "amd-agentx-qos": 2880}}


class FakeBackend(backends.Backend):
    """In memory: 'stages' by copying into a directory, every job 'succeeds' and leaves a result file."""
    name = "fake"

    def __init__(self, root):
        self.root, self.submitted = root, []

    def site(self):
        return {"node_local_root": "/nl", "shared_hf_hub": "-", "infx_clone": "/x", "gateway_env": None}

    def run_dir(self, run_id):
        return str(self.root / run_id)

    def job_script(self, cell_dir, job_name, minutes, exclude=(), options=None):
        return "job.sh", f"#!/bin/bash\nexec bash {cell_dir}/runner.sh {cell_dir}\n"

    def stage(self, run_id, local_run_dir, cells, extra_files):
        for c in cells:
            shutil.copytree(local_run_dir / c["cell"], c["remote_dir"])
        for f in extra_files:
            shutil.copy(f, self.run_dir(run_id))

    def submit(self, cells):
        self.submitted += [c["cell"] for c in cells]
        for c in cells:   # the 'job' runs at once and writes what a runner writes
            (self.root / c["remote_dir"]).mkdir(parents=True, exist_ok=True)
            open(f"{c['remote_dir']}/state", "w").write("done")
        return [f"j{i}" for i, _ in enumerate(cells)], None

    def status(self, cells):
        return [{"state": "SUCCEEDED", "raw": "ok", "node": "local", "elapsed": "0", "time_limit": "", "reason": "",
                 "runner_state": open(f"{c['remote_dir']}/state").read(), "phases_done": [], "log_tail": []} for c in cells]

    def fetch(self, cell, local_dir):
        shutil.copy(f"{cell['remote_dir']}/state", local_dir / "state")
        return 1

    def cancel(self, cell):
        return "cancelled"


def _git_repo(path):
    path.mkdir()
    for args in (["init", "-q"], ["config", "user.email", "t@t"], ["config", "user.name", "t"]):
        subprocess.run(["git", "-C", str(path), *args], check=True)
    (path / "run.sh").write_bytes(b"echo hi\n")
    subprocess.run(["git", "-C", str(path), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(path), "commit", "-q", "-m", "x"], check=True)
    return subprocess.run(["git", "-C", str(path), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()


def test_orchestrator_runs_on_any_backend(tmp_path):
    sha = _git_repo(tmp_path / "arbor")
    fake = FakeBackend(tmp_path / "cluster")
    (tmp_path / "cluster").mkdir()
    req = {"commit": sha, "mode": "smoke",
           "targets": [{"model": "dsv41flash", "target": "c1_p90", "weights_path": "/shared/weights/dsv41"}]}
    rc = submit_ab_test.submit(req, "fake-test.yaml", fake, tmp_path / "arbor")
    run_dir = REPO_ROOT / "runs" / rc["run_id"]
    try:
        assert rc["submitted"] and rc["backend"] == "fake" and fake.submitted == ["dsv41flash__c1_p90"]
        cell_dir = tmp_path / "cluster" / rc["run_id"] / "dsv41flash__c1_p90"
        assert (cell_dir / "job.sh").exists() and (cell_dir / "runner.sh").exists()
        env = (cell_dir / "cell.env").read_text()
        assert f"CELL_DIR={rc['cells'][0]['remote_dir']}" in env.replace("'", "") and "MODE=smoke" in env
        assert "WEIGHTS_PATH=/shared/weights/dsv41" in env and rc["cells"][0]["weights_path"] == "/shared/weights/dsv41"
        doc = poll_status.poll(run_dir, fake)
        assert doc["cells"][0]["state"] == "SUCCEEDED" and (run_dir / "dsv41flash__c1_p90" / "state").read_text() == "done"
        assert json.loads((run_dir / "status.json").read_text())["backend"] == "fake"
    finally:
        shutil.rmtree(run_dir, ignore_errors=True)


def test_stage_only_copies_and_submits_nothing(tmp_path):
    # offline window 2026-11-30: the run goes to the cluster now, a cluster-side watcher submits it later
    sha = _git_repo(tmp_path / "arbor")
    fake = FakeBackend(tmp_path / "cluster")
    (tmp_path / "cluster").mkdir()
    req = {"commit": sha, "mode": "smoke", "targets": [{"model": "dsv41flash", "target": "c1_p90"}]}
    rc = submit_ab_test.submit(req, "fake-test.yaml", fake, tmp_path / "arbor", stage_only=True)
    run_dir = REPO_ROOT / "runs" / rc["run_id"]
    try:
        assert fake.submitted == [] and rc["staged_only"] and not rc["submitted"] and rc["cells"][0]["job_id"] is None
        assert (tmp_path / "cluster" / rc["run_id"] / "dsv41flash__c1_p90" / "runner.sh").exists()
    finally:
        shutil.rmtree(run_dir, ignore_errors=True)


def test_relative_weights_path_refused(tmp_path):
    import pytest
    sha = _git_repo(tmp_path / "arbor")
    req = {"commit": sha, "mode": "smoke", "targets": [{"model": "dsv41flash", "target": "c1_p90", "weights_path": "w/x"}]}
    with pytest.raises(SystemExit, match="absolute path"):
        submit_ab_test.submit(req, "fake-test.yaml", FakeBackend(tmp_path / "cluster"), tmp_path / "arbor")


def test_target_record_file_is_the_launch(tmp_path):
    """`record:` in a target: that JSON (a run_from_ci draft, or one a person wrote/edited) is launched, not the stored
    baseline; it must be schema-valid and name the target's cell."""
    from arbor_ab import baseline
    sha = _git_repo(tmp_path / "arbor")
    rec = baseline.load_latest("dsv41flash", "c1_p90")
    rec["host"]["server_flags"] += " --max-num-seqs 3"                 # a person's edit
    rec_file = tmp_path / "my.record.json"
    rec_file.write_text(json.dumps(rec), encoding="utf-8")
    (tmp_path / "cluster").mkdir()
    req = {"commit": sha, "mode": "smoke", "targets": [{"model": "dsv41flash", "target": "c1_p90", "record": str(rec_file)}]}
    rc = submit_ab_test.submit(req, "fake-test.yaml", FakeBackend(tmp_path / "cluster"), tmp_path / "arbor", dry_run=True)
    run_dir = REPO_ROOT / "runs" / rc["run_id"]
    try:
        used = json.loads((run_dir / "dsv41flash__c1_p90" / "baseline_record.json").read_text())
        assert used["host"]["server_flags"].endswith("--max-num-seqs 3")
        cfg = json.loads((run_dir / "dsv41flash__c1_p90" / "arbor_config.json").read_text())
        assert cfg["server_flags"].endswith("--max-num-seqs 3")
    finally:
        shutil.rmtree(run_dir, ignore_errors=True)
    import pytest
    wrong = dict(req, targets=[{"model": "dsv41flash", "target": "c32_tput", "record": str(rec_file)}])
    with pytest.raises(SystemExit, match="is for dsv41flash/c1_p90"):
        submit_ab_test.submit(wrong, "fake-test.yaml", FakeBackend(tmp_path / "cluster"), tmp_path / "arbor", dry_run=True)
    rec_file.write_text(json.dumps({**rec, "schema_version": 1}), encoding="utf-8")
    with pytest.raises(SystemExit, match="record"):
        submit_ab_test.submit(req, "fake-test.yaml", FakeBackend(tmp_path / "cluster"), tmp_path / "arbor", dry_run=True)


def test_get_selects_backend():
    b = backends.get(LOCAL, CLUSTER)
    assert b.name == "crusoe_slurm" and b.run_dir("r1") == "/w/runs/r1"


def test_crusoe_job_script():
    b = crusoe_slurm.CrusoeSlurm(LOCAL, CLUSTER)
    name, text = b.job_script("/w/runs/r1/c", "ab-c", 1890)
    assert name == "job.sbatch" and "--exclude" not in text
    assert "#SBATCH --exclude=n1,n2" in b.job_script("/w/c", "ab-c", 150, exclude=("n1", "n2"))[1]
    burst = b.job_script("/w/c", "ab-c", 150, options={"qos": "amd-burst-qos", "account": "amd-hyperloom"})[1]
    with pytest.raises(ValueError, match="allows 1440 min"):
        b.job_script("/w/c", "ab-c", 1441, options={"qos": "amd-burst-qos"})
    assert "#SBATCH --qos=amd-burst-qos" in burst and "#SBATCH --account=amd-hyperloom" in burst
    with pytest.raises(ValueError, match="unknown"):
        b.job_script("/w/c", "ab-c", 150, options={"nodes": 2})
    for line in ("#SBATCH --partition=amd-spur-v2", "#SBATCH --qos=amd-agentx-qos", "#SBATCH --account=amd-agentx",
                 "#SBATCH --exclusive", "#SBATCH --time=1-07:30:00", "#SBATCH --error=/w/runs/r1/c/logs/slurm-%j.err",
                 "exec bash /w/runs/r1/c/runner.sh /w/runs/r1/c 2>&1"):
        assert line in text


SITES = {"backend": "slurm", "arbor": {"clone": "../Arbor", "gateway_env": None}, "default_site": "crusoe",
         "sites": {"crusoe": {"ssh": {"login_host": "c", "github_relay_host": "r"}, "remote": {"work_root": "/c/w"},
                              "slurm": {"qos": "q1", "account": "a1"}, "arbor": {"gateway_env": "/c/w/gw.env"}},
                   "meta64": {"ssh": {"login_host": "m", "github_relay_host": "r"}, "remote": {"work_root": "/m/w"}}}}


def test_sites_and_a_cluster_without_qos():
    name, view = backends.site_local(SITES)
    assert name == "crusoe" and view["cluster"] == "crusoe" and view["arbor"] == {"clone": "../Arbor", "gateway_env": "/c/w/gw.env"}
    name, view = backends.site_local(SITES, "meta64")
    assert view["ssh"]["login_host"] == "m" and view["arbor"]["clone"] == "../Arbor" and "sites" not in view
    with pytest.raises(KeyError, match="not in local.yaml sites"):
        backends.site_local(SITES, "nowhere")
    assert backends.site_local(LOCAL) == ("crusoe", LOCAL)                       # the older flat local.yaml: one site
    meta = backends.for_site(SITES, "meta64")                                   # config/cluster/meta64.yaml
    assert meta.site_name == "meta64" and meta.gpu_type == "mi350x" and meta.run_dir("r1") == "/m/w/runs/r1"
    text = meta.job_script("/m/w/runs/r1/c", "ab-c", 600)[1]
    assert "#SBATCH --partition=meta64" in text and "--qos" not in text and "--account" not in text
    assert "#SBATCH --nodelist=n7" in meta.job_script("/m/w/c", "ab-c", 60, options={"nodelist": "n7"})[1]
    with pytest.raises(ValueError, match="partition meta64 allows 7200 min"):
        meta.job_script("/m/w/c", "ab-c", 7201)


def test_crusoe_time_conversions():
    assert crusoe_slurm.to_minutes("1-07:30:00") == 1890 and crusoe_slurm.to_minutes("02:30:00") == 150
    assert crusoe_slurm.to_minutes("45:00") == 45 and crusoe_slurm.slurm_time(150) == "0-02:30:00"


def test_crusoe_status_normalizes(monkeypatch):
    raw = [{"job": {"raw": "RUNNING", "elapsed": "1:15", "time_limit": "02:30:00", "node": "n1"}, "runner_state": "fetch",
            "phases_done": [], "log_tail": []},
           {"job": {"raw": "CANCELLED+", "elapsed": "0", "time_limit": "", "node": ""}, "runner_state": None,
            "phases_done": [], "log_tail": []},
           {"job": {}, "runner_state": None, "phases_done": [], "log_tail": []}]
    monkeypatch.setattr(crusoe_slurm.remote, "run_python", lambda host, prog, payload, timeout=600: raw)
    b = crusoe_slurm.CrusoeSlurm(LOCAL, CLUSTER)
    s = b.status([{"job_id": "1", "remote_dir": "/a"}, {"job_id": "2", "remote_dir": "/b"}, {"job_id": None, "remote_dir": "/c"}])
    assert [x["state"] for x in s] == ["RUNNING", "CANCELLED", "UNKNOWN"]
    assert b.extend({"job_id": "1", "job_minutes": 150}, s[0]) is None          # already has its wall time


def test_hold_mode_pieces():
    # hold job mode (Crusoe hold4-arbor 304634, 2026-11-23): one node of the user's own hold job, through its node agent
    from arbor_ab.backends import slurm
    b = crusoe_slurm.CrusoeSlurm(LOCAL, CLUSTER)
    with pytest.raises(ValueError, match="needs nodelist"):
        b.job_script("/w/c", "ab-c", 150, options={"hold_job": 304634})
    with pytest.raises(ValueError, match="needs nodelist"):
        slurm.hold_options({"hold_job": 304634, "nodelist": "n[1-2]"})
    assert slurm.hold_options({"hold_job": 304634, "nodelist": "n1"}) == ("304634", "n1")
    assert slurm.hold_options({"qos": "q"}) is None
    s = slurm.hold_script("/w/runs/r1/c", 150)
    assert "timeout --signal=TERM --kill-after=15m 150m bash $d/job.sbatch" in s and "echo $? > $d/hold_exit" in s
    assert "\r" not in s
    # every cell of a request goes to the same hold node, or none is sent
    cells = [{"backend_options": {"hold_job": 1, "nodelist": "n1"}}, {"backend_options": {"qos": "q"}}]
    ids, err = b.submit(cells)
    assert ids == [None, None] and "same hold job" in err
    # extend never touches a hold cell
    assert b.extend({"job_id": "hold:1:n1", "job_minutes": 999}, {"state": "RUNNING", "time_limit": "1:00:00"}) is None


def test_resubmit_preempted(tmp_path):
    # Crusoe burst cancels a preempted job (2026-11-24: every run > 20 min): poll_status --resubmit-preempted sends it
    # again, at most MAX_RESUBMITS times; other states and hold cells are left alone
    class Fake:
        sent = []
        def submit(self, cells):
            self.sent += [c["cell"] for c in cells]
            return [f"new{len(self.sent)}"], None
    rc = {"cells": [{"cell": "a", "job_id": "1"}, {"cell": "b", "job_id": "2"}, {"cell": "c", "job_id": "hold:9:n1"},
                    {"cell": "d", "job_id": "4", "previous_jobs": ["x", "y"]}]}
    status = [{"raw": "PREEMPTED"}, {"raw": "FAILED"}, {"raw": "PREEMPTED (hold 9)"}, {"raw": "PREEMPTED"}]
    b = Fake()
    notes = poll_status.resubmit_preempted(tmp_path, rc, b, status)
    assert b.sent == ["a"] and rc["cells"][0]["job_id"] == "new1" and rc["cells"][0]["previous_jobs"] == ["1"]
    assert "resubmitted as job new1" in notes["a"] and "not resubmitted" in notes["d"] and set(notes) == {"a", "d"}
    assert json.loads((tmp_path / "run_config.json").read_text(encoding="utf-8"))["cells"][0]["job_id"] == "new1"


def test_resubmit_held_job_cancels_it_first(tmp_path):
    # Crusoe 308822 (2026-11-24): JobHoldMaxRequeue after 5 requeues; status says PREEMPTED (held), and the resubmit
    # cancels the held job before submitting a new one
    class Fake:
        calls = []
        def cancel(self, c):
            self.calls.append(("cancel", c["job_id"])); return "cancelled"
        def submit(self, cells):
            self.calls.append(("submit", cells[0]["cell"])); return ["new1"], None
    rc = {"cells": [{"cell": "a", "job_id": "308822"}]}
    b = Fake()
    notes = poll_status.resubmit_preempted(tmp_path, rc, b, [{"raw": "PREEMPTED (JobHoldMaxRequeue: requeued 5 times, then held)"}])
    assert b.calls == [("cancel", "308822"), ("submit", "a")] and "new1" in notes["a"]


def test_cancel_sends_term_first(monkeypatch):
    # Spur's scancel defaults to SIGKILL (no EXIT trap): cancel sends TERM to the batch step, waits, then cancels
    from arbor_ab.backends import slurm
    s = slurm.cancel_script("312964", "/w/runs/r/c")
    assert "srun --jobid=$J --overlap" in s and "pkill -TERM -f 'runner[.]sh /w/runs/r/c$'" in s
    assert "seq 1 18" in s and s.strip().endswith("echo killed; }") and s.startswith("J=312964;")
    assert "echo already-ended" in s.splitlines()[0]
    # the state says cancelled after either path (354908, 2026-11-30: the trap kept "before"), never over a done cell
    mark = "S=/w/runs/r/c/state; [ \"$(cat $S 2>/dev/null)\" = done ] || echo cancelled > $S"
    assert s.count(mark) == 2
    b = crusoe_slurm.CrusoeSlurm(LOCAL, CLUSTER)
    seen = []
    class P:
        def __init__(self, out): self.stdout, self.stderr, self.returncode = out.encode(), b"", 0
    monkeypatch.setattr(slurm.remote, "run_bash", lambda host, script, timeout=None: seen.append(script) or P("ended-on-term\n"))
    assert b.cancel({"job_id": "312964", "remote_dir": "/w/c"}) == "cancelled (runner stopped on SIGTERM)" and "pkill -TERM" in seen[0]
    monkeypatch.setattr(slurm.remote, "run_bash", lambda host, script, timeout=None: P("killed\n"))
    assert "SIGKILL after 90 s" in b.cancel({"job_id": "312964", "remote_dir": "/w/c"})
    monkeypatch.setattr(slurm.remote, "run_bash", lambda host, script, timeout=None: P("already-ended\n"))
    assert b.cancel({"job_id": "312964", "remote_dir": "/w/c"}) == "not cancelled: the job had already ended"


def test_bad_nodes_excluded_unless_pinned():
    # Crusoe v3-179 (2026-11-26): no docker, no ensurepip; config bad_nodes keeps jobs off it
    b = crusoe_slurm.CrusoeSlurm(LOCAL, {**CLUSTER, "bad_nodes": {"n9": "no docker"}})
    assert "#SBATCH --exclude=n1,n9" in b.job_script("/w/c", "ab-c", 150, exclude=("n1",))[1]
    pinned = b.job_script("/w/c", "ab-c", 150, options={"nodelist": "n9"})[1]
    assert "--exclude" not in pinned and "#SBATCH --nodelist=n9" in pinned


def test_login_host_falls_back_to_one_that_answers(monkeypatch):
    # 2026-11-28: Crusoe slog-006 timed out for minutes while slog-005 answered; polls and submits all failed
    import subprocess
    tried = []

    def fake_run(argv, **k):
        tried.append(argv[-2])
        if "slog-006" in argv[-2]:
            raise subprocess.TimeoutExpired(argv, 60)
        return subprocess.CompletedProcess(argv, 0, b"", b"")
    monkeypatch.setattr(subprocess, "run", fake_run)
    local = {**LOCAL, "ssh": {"login_host": "u@slog-006", "github_relay_host": "r"}}
    b = crusoe_slurm.CrusoeSlurm(local, {**CLUSTER, "login_hosts": ["slog-006", "slog-005"]})
    assert b.login_candidates() == ["u@slog-006", "u@slog-005"]
    assert b.host == "u@slog-005" and b.host == "u@slog-005" and tried == ["u@slog-006", "u@slog-005"]   # probed once
    assert crusoe_slurm.CrusoeSlurm(LOCAL, CLUSTER).host == "h"   # no choice: no probe


def test_cancel_script_marks_the_state(tmp_path):
    # run the real script with a pending job (scancel path): the state becomes cancelled; a done cell stays done
    import os
    from arbor_ab.backends import slurm
    from test_runner_sh import BASH
    b = tmp_path / "bin"
    b.mkdir()
    (b / "squeue").write_bytes(b"#!/bin/bash\ncase \"$*\" in *%T*) echo PENDING;; esac\nexit 0\n")
    (b / "scancel").write_bytes(b"#!/bin/bash\nexit 0\n")
    for f in ("squeue", "scancel"):
        (b / f).chmod(0o755)   # Linux runs PATH stubs only when executable (arbor-ci-01, 2026-12-05)
    for start, end in (("before", "cancelled"), ("done", "done")):
        cell = tmp_path / f"c_{start}"
        cell.mkdir()
        (cell / "state").write_text(start)
        script = slurm.cancel_script("1", cell.as_posix())
        run = (f"B='{b.as_posix()}'; command -v cygpath >/dev/null && B=$(cygpath -u \"$B\")\nexport PATH=$B:$PATH\n" + script)
        p = subprocess.run([BASH, "-c", run], capture_output=True, text=True, timeout=900,
                           env={**os.environ, "MSYS_NO_PATHCONV": "1"})
        assert "killed" in p.stdout, p.stdout + p.stderr
        assert (cell / "state").read_text().strip() == end


def test_after_mode_stages_the_kept_tree_and_checks_it(tmp_path):
    import pytest
    sha = _git_repo(tmp_path / "arbor")
    fake = FakeBackend(tmp_path / "cluster")
    (tmp_path / "cluster").mkdir()
    from arbor_ab import baseline as bl
    rec = bl.load_latest("dsv41flash", "c1_p90")
    kept = tmp_path / "kept"
    kept.mkdir()
    (kept / "tree.patch").write_text("diff --git a/x b/x\n")
    (kept / "kept_arbor_config.json").write_text("{}")
    (kept / "run.json").write_text(json.dumps({"image_digest": rec["fingerprint"]["image_digest"]}))
    req = {"commit": sha, "mode": "after", "targets": [{"model": "dsv41flash", "target": "c1_p90", "kept_tree": str(kept)}]}
    rc = submit_ab_test.submit(req, "fake-test.yaml", fake, tmp_path / "arbor", stage_only=True)
    try:
        staged = tmp_path / "cluster" / rc["run_id"] / "dsv41flash__c1_p90" / "kept"
        assert (staged / "tree.patch").exists() and (staged / "kept_arbor_config.json").exists()
    finally:
        shutil.rmtree(REPO_ROOT / "runs" / rc["run_id"], ignore_errors=True)
    (kept / "run.json").write_text(json.dumps({"image_digest": "sha256:" + "f" * 64}))
    with pytest.raises(SystemExit, match="the patch applies to the campaign's image"):
        submit_ab_test.submit(req, "fake-test.yaml", fake, tmp_path / "arbor", dry_run=True)
    with pytest.raises(SystemExit, match="mode after needs the target's kept_tree"):
        submit_ab_test.submit({**req, "targets": [{"model": "dsv41flash", "target": "c1_p90"}]}, "fake-test.yaml", fake,
                              tmp_path / "arbor", dry_run=True)
    # Muse Spark c16 (2026-12-02): the exporter saves a patch over 1 MB as tree.patch.gz; it is staged unpacked, and
    # checked against the manifest's sha256 first
    import gzip
    (kept / "run.json").write_text(json.dumps({"image_digest": rec["fingerprint"]["image_digest"]}))
    (kept / "tree.patch").unlink()
    gz = gzip.compress(b"diff --git a/y b/y\n")
    (kept / "tree.patch.gz").write_bytes(gz)
    (kept / "manifest.json").write_text(json.dumps({"files": {"tree.patch.gz": {"sha256": "0" * 64}}}))
    with pytest.raises(SystemExit, match="tree.patch.gz does not match its manifest sha256"):
        submit_ab_test.submit(req, "fake-test.yaml", fake, tmp_path / "arbor", dry_run=True)
    import hashlib
    (kept / "manifest.json").write_text(json.dumps({"files": {"tree.patch.gz": {"sha256": hashlib.sha256(gz).hexdigest()}}}))
    import datetime as dt
    rc = submit_ab_test.submit(req, "fake-test.yaml", fake, tmp_path / "arbor", stage_only=True,
                               now=dt.datetime(2026, 12, 2, 21, 0, 1))   # not the first staging's run id (same second)
    try:
        staged = tmp_path / "cluster" / rc["run_id"] / "dsv41flash__c1_p90" / "kept"
        assert (staged / "tree.patch").read_bytes() == b"diff --git a/y b/y\n"
    finally:
        shutil.rmtree(REPO_ROOT / "runs" / rc["run_id"], ignore_errors=True)


def test_gsm8k_needs_benchmark_lib_only_for_infx_lm_eval(tmp_path):
    # Muse Spark v1 c6 (2026-12-02): a sglang_few_shot cell was refused for an infx-layout client; that GSM8K runs in
    # the image and never sources benchmark_lib.sh. An infx_lm_eval cell is still refused.
    import copy
    import pytest
    from arbor_ab import baseline as bl
    sha = _git_repo(tmp_path / "arbor")

    class NoLibBackend(FakeBackend):
        def ensure_bench_commits(self, shas):
            self.asked = list(shas)
            return {s: {"benchmark_lib": False} for s in shas}
    rec = copy.deepcopy(bl.load_latest("dsv41flash", "c1_p90"))
    rec_file = tmp_path / "rec.json"
    for tool, refused in (("sglang_few_shot", False), ("infx_lm_eval", True)):
        rec["launch"]["gsm8k"]["tool"] = tool
        rec_file.write_text(json.dumps(rec), encoding="utf-8")
        be = NoLibBackend(tmp_path / "cluster")
        (tmp_path / "cluster").mkdir(exist_ok=True)
        req = {"commit": sha, "mode": "smoke", "gsm8k": True,
               "targets": [{"model": "dsv41flash", "target": "c1_p90", "record": str(rec_file)}]}
        if refused:
            with pytest.raises(SystemExit, match="infx_lm_eval"):
                submit_ab_test.submit(req, "fake-test.yaml", be, tmp_path / "arbor", stage_only=True)
        else:
            rc = submit_ab_test.submit(req, "fake-test.yaml", be, tmp_path / "arbor", stage_only=True)
            shutil.rmtree(REPO_ROOT / "runs" / rc["run_id"], ignore_errors=True)
            assert getattr(be, "asked", []) == []     # not even asked: this tool does not need it


def test_after_mode_stages_the_other_editable_trees(tmp_path):
    # runner.sh save_trees (2026-12-03): a kept tree with aiter KEEPs carries trees/; an older export without it is refused
    import gzip
    import pytest
    sha = _git_repo(tmp_path / "arbor")
    fake = FakeBackend(tmp_path / "cluster")
    (tmp_path / "cluster").mkdir()
    from arbor_ab import baseline as bl
    rec = bl.load_latest("dsv41flash", "c1_p90")
    kept = tmp_path / "kept"
    (kept / "trees").mkdir(parents=True)
    (kept / "tree.patch").write_text("diff --git a/x b/x\n")
    (kept / "kept_arbor_config.json").write_text("{}")
    (kept / "run.json").write_text(json.dumps({"image_digest": rec["fingerprint"]["image_digest"]}))
    (kept / "keeps.json").write_text(json.dumps({"kept": {"trees": {"/sgl-workspace/aiter/aiter": "b394"}}}))
    req = {"commit": sha, "mode": "after", "targets": [{"model": "dsv41flash", "target": "c1_p90", "kept_tree": str(kept)}]}
    with pytest.raises(SystemExit, match="their edits were not saved"):
        submit_ab_test.submit(req, "fake-test.yaml", fake, tmp_path / "arbor", dry_run=True)
    (kept / "trees" / "trees.json").write_text(json.dumps({"trees": [
        {"path": "/sgl-workspace/aiter/aiter", "start": "27e7", "kept": "b394", "patch": "aiter.patch"}]}))
    with pytest.raises(SystemExit, match=r"lists \['aiter.patch'\], not in trees/"):
        submit_ab_test.submit(req, "fake-test.yaml", fake, tmp_path / "arbor", dry_run=True)
    (kept / "trees" / "aiter.patch.gz").write_bytes(gzip.compress(b"diff --git a/k b/k\n"))
    rc = submit_ab_test.submit(req, "fake-test.yaml", fake, tmp_path / "arbor", stage_only=True)
    try:
        staged = tmp_path / "cluster" / rc["run_id"] / "dsv41flash__c1_p90" / "kept" / "trees"
        assert (staged / "aiter.patch").read_bytes() == b"diff --git a/k b/k\n" and (staged / "trees.json").exists()
    finally:
        shutil.rmtree(REPO_ROOT / "runs" / rc["run_id"], ignore_errors=True)


def test_accept_mode_needs_gsm8k_and_takes_an_optional_kept_tree(tmp_path):
    import pytest
    sha = _git_repo(tmp_path / "arbor")
    fake = FakeBackend(tmp_path / "cluster")
    req = {"commit": sha, "mode": "accept", "targets": [{"model": "dsv41flash", "target": "c1_p90"}]}
    with pytest.raises(SystemExit, match="needs `gsm8k: true`"):
        submit_ab_test.submit(req, "fake-test.yaml", fake, tmp_path / "arbor", dry_run=True)
    with pytest.raises(SystemExit, match="gsm8k_tool: sglang_few_shot, infx_lm_eval or infx_eval"):
        submit_ab_test.submit({**req, "gsm8k": True, "gsm8k_tool": "x"}, "fake-test.yaml", fake, tmp_path / "arbor", dry_run=True)
    rc = submit_ab_test.submit({**req, "gsm8k": True}, "fake-test.yaml", fake, tmp_path / "arbor", dry_run=True)
    try:
        env = (REPO_ROOT / "runs" / rc["run_id"] / "dsv41flash__c1_p90" / "cell.env").read_text()
        assert "MODE=accept" in env and "GSM8K_TOOL=infx_eval" in env and "NQ_FULL=1319" in env
    finally:
        shutil.rmtree(REPO_ROOT / "runs" / rc["run_id"], ignore_errors=True)


def test_two_kept_trees_and_the_record_launch(tmp_path):
    # arbor-continuous (2026-12-03): the second kept tree is staged as kept/extra/1; kept_launch record = the point's CI
    # launch plus the env switches each kept launch added over its campaign's own record
    sha = _git_repo(tmp_path / "arbor")
    fake = FakeBackend(tmp_path / "cluster")
    (tmp_path / "cluster").mkdir()
    from arbor_ab import baseline as bl
    rec = bl.load_latest("dsv41flash", "c1_p90")
    dirs = []
    for i, (own_env, kept_env) in enumerate((({"A": "1"}, {"A": "9", "SW1": "1"}), ({"B": "1"}, {"B": "1", "SW2": "on"}))):
        d = tmp_path / f"k{i}"
        d.mkdir()
        (d / "tree.patch").write_text(f"diff --git a/x{i} b/x{i}\n")
        (d / "kept_arbor_config.json").write_text(json.dumps({"server_flags": f"--tuned {i}", "server_env": kept_env}))
        (d / "run.json").write_text(json.dumps({"image_digest": rec["fingerprint"]["image_digest"], "base_commit": "r00t"}))
        (d / "record.json").write_text(json.dumps({"host": {"server_env": own_env}}))
        dirs.append(str(d))
    req = {"commit": sha, "mode": "after", "targets": [{"model": "dsv41flash", "target": "c1_p90", "kept_tree": dirs,
                                                         "kept_launch": "record"}]}
    rc = submit_ab_test.submit(req, "fake-test.yaml", fake, tmp_path / "arbor", stage_only=True)
    try:
        k = tmp_path / "cluster" / rc["run_id"] / "dsv41flash__c1_p90" / "kept"
        assert (k / "extra" / "1" / "tree.patch").read_text() == "diff --git a/x1 b/x1\n"
        launch = json.loads((k / "kept_arbor_config.json").read_text())
        assert launch["server_flags"] == rec["host"]["server_flags"]          # the point's own CI flags
        assert launch["server_env"]["SW1"] == "1" and launch["server_env"]["SW2"] == "on" and "A" not in launch["server_env"]
        assert launch["_kept_launch"]["switches_added"] == ["SW1", "SW2"]
    finally:
        shutil.rmtree(REPO_ROOT / "runs" / rc["run_id"], ignore_errors=True)
    (tmp_path / "k1" / "run.json").write_text(json.dumps({"image_digest": rec["fingerprint"]["image_digest"], "base_commit": "other"}))
    import pytest
    with pytest.raises(SystemExit, match="different roots"):
        submit_ab_test.submit(req, "fake-test.yaml", fake, tmp_path / "arbor", dry_run=True)


def test_kept_env_skip_keeps_a_tuning_at_the_campaigns_point(tmp_path):
    # Muse Spark c6 cycle 1 (2026-12-04): ROCM_QUICK_REDUCE_QUANTIZATION=NONE over the image's INT8 looked like an added
    # switch (the record has no image env); kept_env_skip leaves it at the c6 point
    rec = {"epoch_id": "e1", "host": {"server_flags": "--ci", "server_env": {"A": "1"}}}
    d = tmp_path / "k"
    d.mkdir()
    (d / "kept_arbor_config.json").write_text(json.dumps({"server_flags": "--tuned", "server_env": {
        "A": "1", "SW": "on", "ROCM_QUICK_REDUCE_QUANTIZATION": "NONE", "GPU_COUNT": "8"}}))
    (d / "record.json").write_text(json.dumps({"host": {"server_env": {"A": "1"}}}))
    launch = submit_ab_test.record_launch(rec, [str(d)], ["ROCM_QUICK_REDUCE_QUANTIZATION"])
    assert launch["server_env"] == {"A": "1", "SW": "on"} and launch["server_flags"] == "--ci"
    assert launch["_kept_launch"]["switches_added"] == ["SW"]
    assert launch["_kept_launch"]["skipped"] == ["ROCM_QUICK_REDUCE_QUANTIZATION"]
    sha = _git_repo(tmp_path / "arbor")
    fake = FakeBackend(tmp_path / "cluster")
    import pytest
    req = {"commit": sha, "mode": "after", "targets": [{"model": "dsv41flash", "target": "c1_p90", "kept_tree": str(d),
                                                         "kept_env_skip": ["X"]}]}
    with pytest.raises(SystemExit, match="kept_env_skip"):
        submit_ab_test.submit(req, "fake-test.yaml", fake, tmp_path / "arbor", dry_run=True)


def test_resubmit_preempted_resume_same_node_goes_back_to_its_node(tmp_path):
    class Fake:
        def __init__(self):
            self.cells = []

        def submit(self, cells):
            self.cells += cells
            return ["new1"], None
    rc = {"resume": "same_node", "cells": [{"cell": "a", "job_id": "1"}]}
    b = Fake()
    notes = poll_status.resubmit_preempted(tmp_path, rc, b, [{"raw": "PREEMPTED", "node": "crsuse2-m2m-v3-036"}])
    assert b.cells[0]["sbatch_extra"] == "--nodelist=crsuse2-m2m-v3-036" and "on crsuse2-m2m-v3-036" in notes["a"]
    rc2 = {"cells": [{"cell": "a", "job_id": "1"}]}                       # default resume any: anywhere
    b2 = Fake()
    poll_status.resubmit_preempted(tmp_path, rc2, b2, [{"raw": "PREEMPTED", "node": "n1"}])
    assert "sbatch_extra" not in b2.cells[0]


def test_resume_keys_reach_the_cell(tmp_path):
    import pytest
    sha = _git_repo(tmp_path / "arbor")
    fake = FakeBackend(tmp_path / "cluster")
    req = {"commit": sha, "mode": "baseline", "targets": [{"model": "dsv41flash", "target": "c1_p90"}]}
    with pytest.raises(SystemExit, match="resume: any | same_node | never"):
        submit_ab_test.submit({**req, "resume": "maybe"}, "fake-test.yaml", fake, tmp_path / "arbor", dry_run=True)
    rc = submit_ab_test.submit({**req, "resume": "same_node", "resume_time": "budget"}, "fake-test.yaml", fake,
                               tmp_path / "arbor", dry_run=True)
    try:
        env = (REPO_ROOT / "runs" / rc["run_id"] / "dsv41flash__c1_p90" / "cell.env").read_text()
        assert "RESUME=same_node" in env and "RESUME_TIME=budget" in env and rc["resume"] == "same_node"
    finally:
        shutil.rmtree(REPO_ROOT / "runs" / rc["run_id"], ignore_errors=True)


def test_probe_mode_stages_the_prompts_and_the_boots(tmp_path):
    # mode probe (2026-12-05): fresh processes of one tree probed with Arbor's short-prompt probe; the session's prompts
    import pytest
    sha = _git_repo(tmp_path / "arbor")
    fake = FakeBackend(tmp_path / "cluster")
    (tmp_path / "cluster").mkdir()
    req = {"commit": sha, "mode": "probe", "targets": [{"model": "dsv41flash", "target": "c1_p90"}]}
    with pytest.raises(SystemExit, match="mode probe needs probe"):
        submit_ab_test.submit(req, "fake-test.yaml", fake, tmp_path / "arbor", dry_run=True)
    prompts = tmp_path / "prompts.json"
    prompts.write_text(json.dumps({"prompts": [{"id": "s00", "tokens": [1]}]}))
    with pytest.raises(SystemExit, match="mode probe needs probe"):
        submit_ab_test.submit({**req, "probe": {"prompts": str(prompts), "boots": 1}}, "fake-test.yaml", fake,
                              tmp_path / "arbor", dry_run=True)
    rc = submit_ab_test.submit({**req, "probe": {"prompts": str(prompts), "boots": 5}}, "fake-test.yaml", fake,
                               tmp_path / "arbor", stage_only=True)
    try:
        c = tmp_path / "cluster" / rc["run_id"] / "dsv41flash__c1_p90"
        assert (c / "probe" / "prompts.json").read_text() == prompts.read_text()
        assert "PROBE_BOOTS=5" in (c / "cell.env").read_text()
        assert rc["cells"][0]["job_minutes"] == 60 + 30 + 55 * 5 + 20
    finally:
        shutil.rmtree(REPO_ROOT / "runs" / rc["run_id"], ignore_errors=True)
