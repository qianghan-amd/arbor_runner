"""scripts/arbor_ab/backends/slurm_watch.sh (the cluster-side watcher for the offline window 2026-11-30) with squeue,
sacct, sbatch, scancel and hostname stubbed: the scheduler's answers come from files in the test dir."""
import os
import subprocess

from arbor_ab import REPO_ROOT

from test_runner_sh import BASH

WATCH = (REPO_ROOT / "scripts" / "arbor_ab" / "backends" / "slurm_watch.sh").as_posix()

STUBS = {   # stub executables on PATH (exported functions do not reach a child bash on Git Bash)
    # -j <id>: that job's line; without -j (squeue -u me -q qos): the user's jobs, one line each
    "squeue": 'j=; while [ $# -gt 0 ]; do [ "$1" = -j ] && j=$2; shift; done; '
              'if [ -n "$j" ]; then cat "$T/sq_$j" 2>/dev/null; else cat "$T/sq_user" 2>/dev/null; fi; exit 0',
    "sacct": 'j=; while [ $# -gt 0 ]; do [ "$1" = -j ] && j=$2; shift; done; '
             '[ -f "$T/sa_$j" ] && echo "$j $(cat "$T/sa_$j")"; exit 0',
    "sbatch": '[ -e "$T/refuse" ] && { echo "QOSMaxSubmitJobPerUserLimit" >&2; exit 1; }; echo "sbatch $*" >> "$T/calls"; '
              'n=$(( $(cat "$T/next" 2>/dev/null || echo 900) + 1 )); echo $n > "$T/next"; echo "$n;cluster"',
    "id": 'echo qiangh',
    "scancel": 'echo "scancel $*" >> "$T/calls"',
    "scontrol": 'cat "$T/sc_$3" 2>/dev/null; exit 0',   # scontrol show job <id>

    "hostname": 'echo slog-005',   # Git Bash's hostname has no -s
}


def cell(t, name, state, node="crsuse2-m2m-v3-150"):
    d = t / name
    (d / "logs").mkdir(parents=True)
    (d / "state").write_text(state)
    (d / "job.sbatch").write_text("#!/bin/bash\n#SBATCH --exclude=crsuse2-m2m-v3-199,crsuse2-m2m-v3-204\n")
    (d / "logs" / "runner.log").write_text(f"[runner] x prepare: start on {node} job=1\n")
    return d


def once(t):
    b = t / "bin"
    if not b.exists():
        b.mkdir()
        for name, body in STUBS.items():
            (b / name).write_bytes(f"#!/bin/bash\n{body}\n".encode())
            (b / name).chmod(0o755)   # Linux runs PATH stubs only when executable (arbor-ci-01, 2026-12-05)
    # PATH needs the POSIX form on Git Bash ("C:/..." splits at its colon)
    script = (f"export T={t.as_posix()}\nB='{b.as_posix()}'; command -v cygpath >/dev/null && B=$(cygpath -u \"$B\")\n"
              f"export PATH=$B:$PATH\nbash {WATCH} {(t / 'w').as_posix()} --once\n")
    p = subprocess.run([BASH, "-c", script], capture_output=True, text=True, timeout=900,
                       env={**os.environ, "MSYS_NO_PATHCONV": "1"})
    assert p.returncode == 0, p.stdout + p.stderr
    items = (t / "w" / "items").read_text().split("\n")
    return {line.split()[0].rsplit("/", 1)[-1]: line.split()[1:] for line in items if line.strip()}


def test_watch_acts_on_each_case_and_never_on_pending(tmp_path):
    t = tmp_path
    run = cell(t, "running", "campaign")                 # in the queue: nothing
    (t / "sq_101").write_text("RUNNING|None\n")
    pend = cell(t, "pending", "")                        # QOS limit: waiting, nothing
    (t / "sq_102").write_text("PENDING|QOSMaxJobsPerUserLimit\n")
    held = cell(t, "held", "campaign")                   # Spur held it after 5 requeues: cancel + resubmit
    (t / "sq_103").write_text("PENDING|JobHoldMaxRequeue\n")
    bad = cell(t, "badnode", "failed:prepare", node="crsuse2-m2m-v3-202")   # node fault: resubmit without the node
    (t / "sa_104").write_text("FAILED")
    killed = cell(t, "killed", "campaign")               # over with the runner mid-phase: resubmit
    (t / "sa_105").write_text("PREEMPTED")
    done = cell(t, "done", "done")
    (t / "sa_106").write_text("COMPLETED")
    arbor = cell(t, "arborfail", "failed:campaign")      # needs a person
    (t / "sa_107").write_text("FAILED")
    gone = cell(t, "nosacct", "campaign")                # not in squeue, sacct knows nothing yet: wait
    person = cell(t, "person", "")                       # a person cancelled it while pending: their call, stop
    (t / "sa_109").write_text("CANCELLED")
    # Spur relaunching on a node that fails the launch (350715, 2026-11-30): off that node before it is held
    relaunch = cell(t, "relaunch", "")
    (t / "sq_110").write_text("PENDING|Resources\n")
    (t / "sc_110").write_text("   Requeue=1 Restarts=4 BatchFlag=1 Exclusive=1\n"
                              "   NodeList=(null) SchedNodeList=crsuse2-m2m-v3-120\n")
    once_relaunched = cell(t, "relaunch1", "")           # one restart: not yet
    (t / "sq_111").write_text("PENDING|Resources\n")
    (t / "sc_111").write_text("   Restarts=1\n   NodeList=(null) SchedNodeList=crsuse2-m2m-v3-121\n")
    # Spur names no node (352354): the node the cell's last job ran on (runner.log) is excluded
    nameless = cell(t, "nameless", "campaign", node="crsuse2-m2m-v3-017")
    (t / "sq_112").write_text("PENDING|JobHoldMaxRequeue\n")
    (t / "sc_112").write_text("   Restarts=5\n   NodeList=(null)\n")
    (t / "w").mkdir()
    (t / "w" / "items").write_text("".join(f"{d.as_posix()} {j} 0\n" for d, j in [
        (run, 101), (pend, 102), (held, 103), (bad, 104), (killed, 105), (done, 106), (arbor, 107), (gone, 108),
        (person, 109), (relaunch, 110), (once_relaunched, 111), (nameless, 112)]))

    first = once(t)
    # the held and the relaunched job are acted on at once; a job that looks over waits one pass
    assert first["held"] == ["901", "1"] and first["badnode"] == ["104", "0"] and first["killed"] == ["105", "0"]
    assert first["running"] == ["101", "0"] and first["pending"] == ["102", "0"] and first["nosacct"] == ["108", "0"]
    assert first["relaunch"] == ["902", "1"] and first["relaunch1"] == ["111", "0"]
    assert first["nameless"] == ["903", "1"] and "v3-017" in (nameless / "watch_exclude").read_text()
    assert "v3-120" in (relaunch / "watch_exclude").read_text()

    second = once(t)
    assert second["badnode"] == ["904", "1"] and second["killed"] == ["905", "1"]
    assert "crsuse2-m2m-v3-150" in (killed / "watch_exclude").read_text()   # preempted: not back on the same node
    assert second["done"][0] == "done" and second["arborfail"][0] == "stop" and second["person"][0] == "stop"
    assert second["running"] == ["101", "0"] and second["pending"] == ["102", "0"] and second["nosacct"] == ["108", "0"]
    calls = (t / "calls").read_text().splitlines()
    assert calls[0] == "scancel 103" and "scancel 110" in calls and "scancel 111" not in calls
    assert len([c for c in calls if c.startswith("sbatch")]) == 5
    assert any("crsuse2-m2m-v3-120" in c and "relaunch/job.sbatch" in c for c in calls)
    # the node fault: both exclude lists, the bad node added
    assert any("--exclude=crsuse2-m2m-v3-199,crsuse2-m2m-v3-202,crsuse2-m2m-v3-204" in c and "badnode/job.sbatch" in c
               for c in calls)
    assert (bad / "watch_jobs").read_text().split()[-1] == "904"
    assert "QOSMaxJobsPerUserLimit" not in (t / "w" / "watch.log").read_text()   # pending is never acted on


def test_watch_resubmit_limit_and_lock(tmp_path):
    t = tmp_path
    k = cell(t, "killed", "campaign")
    (t / "sa_105").write_text("NODE_FAIL")
    (k / ".watch_over_105").touch()
    (t / "w").mkdir()
    (t / "w" / "items").write_text(f"{k.as_posix()} 105 16\n")    # already resubmitted 16 times (MAX_RESUB): stop
    assert once(t)["killed"][0] == "stop" and not (t / "calls").exists()
    # another live copy holds the lock: this one does nothing
    (t / "w" / "items").write_text(f"{k.as_posix()} 105 0\n")
    (t / "w" / "lock").mkdir()
    (t / "w" / "lock" / "owner").write_text("slog-006 4242")
    (t / "w" / "lock" / "hb").touch()
    assert once(t)["killed"] == ["105", "0"] and not (t / "calls").exists()


def test_refused_sbatch_is_retried_and_queued_cells_wait_for_two_free_slots(tmp_path):
    # 2026-11-30 live test: burst's submit limit (4 per user) refused the resubmit and the watcher dropped the cell
    t = tmp_path
    k = cell(t, "killed", "campaign")
    (t / "sa_105").write_text("PREEMPTED")
    (k / ".watch_over_105").touch()
    held = cell(t, "held", "campaign")
    (t / "sq_103").write_text("PENDING|JobHoldMaxRequeue\n")
    j1, j2 = cell(t, "j1", ""), cell(t, "j2", "")
    (t / "w").mkdir()
    (t / "w" / "items").write_bytes("".join(f"{d.as_posix()} {j} 0\n" for d, j in [
        (k, 105), (held, 103), (j1, "queued"), (j2, "queued")]).encode())
    (t / "refuse").touch()
    (t / "sq_user").write_text("a\nb\nc\nd\n")                 # 4 of 4 used
    first = once(t)
    assert first["killed"] == ["105", "0"] and first["held"] == ["103", "0"]      # kept, not dropped
    assert first["j1"] == ["queued", "0"] and first["j2"] == ["queued", "0"]
    # the held job is gone now (we cancelled it); a slot frees: 3 of 4 used, still not 2 free -> queued cells wait
    (t / "sq_103").unlink()
    (t / "sa_103").write_text("CANCELLED")
    (t / "refuse").unlink()
    (t / "sq_user").write_text("a\nb\nc\n")
    second = once(t)
    assert second["killed"] == ["901", "1"]
    assert second["held"] == ["103", "0"]                     # over once: acts next pass
    assert second["j1"] == ["queued", "0"] and second["j2"] == ["queued", "0"]
    (t / "sq_user").write_text("a\nb\n")                     # 2 free: one queued cell (the first) goes
    third = once(t)
    assert third["held"] == ["902", "1"]                      # our own cancel, not a person's: resubmitted
    assert third["j1"] == ["903", "0"]
    # j2 saw the same 2 free slots in this pass (the stub's count does not grow): in the real queue j1 now uses one
    assert third["j2"] in (["queued", "0"], ["904", "0"])


def test_watch_sends_a_resume_same_node_cell_back_to_its_node(tmp_path):
    # runner.sh resume_or_start_over (2026-12-03): resume same_node keeps the BEFORE only on the node it ran on, so the
    # resubmit asks for that node (--nodelist) instead of any node with the failed one excluded
    t = tmp_path
    k = cell(t, "killed", "campaign", node="crsuse2-m2m-v3-036")
    (k / "cell.env").write_text("MODE=full\nRESUME=same_node\n")
    (t / "sa_105").write_text("NODE_FAIL")
    a = cell(t, "anynode", "campaign")
    (a / "cell.env").write_text("MODE=full\nRESUME=any\n")
    (t / "sa_106").write_text("CANCELLED by 0")
    (t / "w").mkdir()
    (t / "w" / "items").write_text(f"{k.as_posix()} 105 0\n{a.as_posix()} 106 0\n")
    once(t); once(t)
    calls = (t / "calls").read_text()
    assert f"--nodelist=crsuse2-m2m-v3-036 {k.as_posix()}/job.sbatch" in calls
    assert "--exclude" not in [l for l in calls.splitlines() if "killed" in l][0]
