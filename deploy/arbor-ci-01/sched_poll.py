#!/usr/bin/env python3
"""The scheduler poll of arbor-ci-01 (plan v3 P7; systemd arbor-poll.timer, every 10 min, as arborci).

    sched_poll.py --repo /srv/arbor-ci/arbor-ab-system

For every run handed to this machine (runs/<run_id>/ with a `.follow-here` marker, `submitted` in run_config.json, no
`.done` marker): poll it (scripts/poll_status.py --resubmit-preempted: states, result files fetched home, a preempted
cell submitted again), and once every cell has ended, write its report (scripts/generate_report.py) and mark it `.done`.
Opt-in: a run is followed here or by an agent, never both (plan v3 P6: one writer per run). Whoever submits a run on
this machine writes `.follow-here` into its run dir. Runs committed to the repo (submitted elsewhere, often long
ended) have no marker and are never touched: the first install, with an opt-out marker, polled two of them.
"""
import argparse
import datetime as dt
import json
import subprocess
import sys
from pathlib import Path

TERMINAL = {"SUCCEEDED", "FAILED", "CANCELLED"}
MARK = ".follow-here"


def followed(repo):
    """The run dirs this machine follows: marked `.follow-here`, submitted, not `.done`."""
    out = []
    for m in sorted((repo / "runs").glob(f"*/{MARK}")):
        rd = m.parent
        if (rd / ".done").exists() or not (rd / "run_config.json").is_file():
            continue
        if json.loads((rd / "run_config.json").read_text()).get("submitted"):
            out.append(rd)
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", type=Path, required=True)
    ap.add_argument("--alerts", type=Path, default=Path("/srv/arbor-ci/alerts/alerts.jsonl"))
    args = ap.parse_args()
    py = args.repo / ".venv" / "bin" / "python"
    worst = 0
    for rd in followed(args.repo):
        p = subprocess.run([str(py), "scripts/poll_status.py", "--run-dir", str(rd), "--resubmit-preempted"],
                           cwd=args.repo, capture_output=True, text=True, timeout=1200)
        print(f"{rd.name}: poll rc={p.returncode}\n{p.stdout.strip()[-2000:]}")
        if p.returncode:
            print(p.stderr.strip()[-1500:])
            worst = 1
            continue
        st = json.loads((rd / "status.json").read_text())
        if all(c.get("state") in TERMINAL for c in st.get("cells") or [{}]):
            bad = [f"{c.get('cell')} {c.get('state')}" for c in st.get("cells") or [] if c.get("state") != "SUCCEEDED"]
            if bad:   # plan v3 P8: a cell FAILED or CANCELLED is an alert (health.py's file; relayed off this machine)
                args.alerts.parent.mkdir(parents=True, exist_ok=True)
                with open(args.alerts, "a") as f:
                    f.write(json.dumps({"at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                                        "key": f"run {rd.name}", "level": "crit", "previous": "running",
                                        "detail": "; ".join(bad)}) + "\n")
            r = subprocess.run([str(py), "scripts/generate_report.py", "--run-dir", str(rd)], cwd=args.repo,
                               capture_output=True, text=True, timeout=600)
            (rd / "report.txt").write_text(r.stdout + r.stderr)
            if r.returncode == 0:
                (rd / ".done").write_text("")
                print(f"{rd.name}: all cells ended; report written")
            else:
                worst = 1
    return worst


if __name__ == "__main__":
    sys.exit(main())
