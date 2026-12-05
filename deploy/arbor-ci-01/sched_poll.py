#!/usr/bin/env python3
"""The scheduler poll of arbor-ci-01 (plan v3 P7; systemd arbor-poll.timer, every 10 min, as arborci).

    sched_poll.py --repo /srv/arbor-ci/arbor-ab-system

For every run this machine submitted (runs/<run_id>/run_config.json with `submitted`, no `.done` marker): poll it
(scripts/poll_status.py --resubmit-preempted: states, result files fetched home, a preempted cell submitted again), and
once every cell has ended, write its report (scripts/generate_report.py) and mark it `.done`. A run is followed here or
by an agent, never both (plan v3 P6: one writer per run): a run with a `.followed-elsewhere` marker is skipped.
"""
import argparse
import json
import subprocess
import sys
from pathlib import Path

TERMINAL = {"SUCCEEDED", "FAILED", "CANCELLED"}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", type=Path, required=True)
    args = ap.parse_args()
    py = args.repo / ".venv" / "bin" / "python"
    worst = 0
    for rc_path in sorted((args.repo / "runs").glob("*/run_config.json")):
        rd = rc_path.parent
        if (rd / ".done").exists() or (rd / ".followed-elsewhere").exists():
            continue
        rc = json.loads(rc_path.read_text())
        if not rc.get("submitted"):
            continue
        p = subprocess.run([str(py), "scripts/poll_status.py", "--run-dir", str(rd), "--resubmit-preempted"],
                           cwd=args.repo, capture_output=True, text=True, timeout=1200)
        print(f"{rd.name}: poll rc={p.returncode}\n{p.stdout.strip()[-2000:]}")
        if p.returncode:
            print(p.stderr.strip()[-1500:])
            worst = 1
            continue
        st = json.loads((rd / "status.json").read_text())
        if all(c.get("state") in TERMINAL for c in st.get("cells") or [{}]):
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
