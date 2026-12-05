#!/usr/bin/env python3
"""The health check of arbor-ci-01 (plan v3 P7 arbor-health.timer, P8 alerts; systemd, every 20 min, as arborci).

    health.py --config /etc/arbor-ci/health.json [--root /srv/arbor-ci]

Checks: each Crusoe login host answers ssh; /shared_nfs free space (through the first login host that answers); this
machine's /srv use; the last run of arbor-poll and arbor-test; a CPU test that went from pass to fail
(/srv/arbor-test/state/history.jsonl; arborci reads it as a member of group arbortest). Each check has a level: ok, warn
or crit. <root>/state/health.json holds the levels now; a level that changed is appended to <root>/alerts/alerts.jsonl,
once (no repeat while it stays). Delivery (Qiang did not choose by 2026-12-05 22:50Z, default B): an agent off this
machine reads alerts.jsonl and posts to Teams; no Teams credential is on this machine. Standard library only.
"""
import argparse
import datetime as dt
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

DEFAULTS = {
    "login_hosts": ["crsuse2-slog-005.crusoe.amd.com", "crsuse2-slog-006.crusoe.amd.com"],
    "nfs_path": "/shared_nfs",
    "nfs_warn_tb": 10, "nfs_crit_tb": 5,              # plan v3 P8
    "srv_path": "/srv", "srv_warn_pct": 80,
    "units": {"arbor-poll.service": 30, "arbor-test.service": 30},   # minutes without a successful end -> crit
    "test_history": "/srv/arbor-test/state/history.jsonl",
}


def now_utc():
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sh(argv, timeout=60):
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout.strip(), p.stderr.strip()
    except subprocess.TimeoutExpired:
        return 124, "", "timeout"


def check_login(cfg, run=sh):
    up, down = [], []
    for h in cfg["login_hosts"]:
        rc, _, _ = run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=20", h, "true"])
        (up if rc == 0 else down).append(h)
    if not up:
        return "crit", f"no login host answers ssh ({', '.join(down)})", None
    return ("warn" if down else "ok"), (f"down: {', '.join(down)}" if down else "all answer"), up[0]


def check_nfs(cfg, host, run=sh):
    if not host:
        return "warn", "not checked: no login host"
    rc, out, err = run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=20", host, f"df -Pk {cfg['nfs_path']}"])
    try:
        avail_kb = int(out.splitlines()[-1].split()[3])
    except (IndexError, ValueError):
        return "warn", f"df failed (rc {rc}): {(err or out)[-200:]}"
    tb = avail_kb / 1024 ** 3
    level = "crit" if tb < cfg["nfs_crit_tb"] else "warn" if tb < cfg["nfs_warn_tb"] else "ok"
    return level, f"{tb:.2f} TB free"


def check_srv(cfg):
    u = shutil.disk_usage(cfg["srv_path"])
    pct = 100 * u.used / u.total
    return ("warn" if pct > cfg["srv_warn_pct"] else "ok"), f"{pct:.0f} % used"


def check_unit(unit, minutes, run=sh, now=None):
    """crit when the unit's last run failed, or no run ended in `minutes` while it is not running now."""
    rc, out, _ = run(["systemctl", "show", unit, "-p", "Result", "-p", "ActiveState", "-p",
                      "ExecMainExitTimestamp", "--timestamp=unix"])
    p = dict(line.split("=", 1) for line in out.splitlines() if "=" in line)
    if rc or not p:
        return "warn", "systemctl show failed"
    if p.get("Result") not in ("success", None):
        return "crit", f"last run: {p.get('Result')}"
    if p.get("ActiveState") in ("activating", "active"):
        return "ok", "running"
    ts = p.get("ExecMainExitTimestamp", "").lstrip("@")
    if not ts.isdigit():
        return "warn", "no run ended yet"
    age = ((now or time.time()) - int(ts)) / 60
    return ("crit" if age > minutes else "ok"), f"last run ended {age:.0f} min ago"


def test_regressions(path, seen):
    """(lines in the file now, the rows after line `seen` whose status went from pass to not pass)."""
    p = Path(path)
    if not p.is_file():
        return seen, []
    lines = p.read_text().splitlines()
    rows = [json.loads(l) for l in lines[seen:] if l.strip()]
    return len(lines), [r for r in rows if r.get("status") != "pass" and r.get("previous_status") == "pass"]


def record(root, levels, extra_alerts=()):
    """Write the levels now; append an alert for each level that changed, and for each extra alert."""
    sf = root / "state" / "health.json"
    prev = json.loads(sf.read_text()) if sf.exists() else {}
    out = []
    for key, (level, detail) in levels.items():
        before = (prev.get("checks") or {}).get(key, {}).get("level", "ok")
        if level != before:
            out.append({"at": now_utc(), "key": key, "level": level, "previous": before, "detail": detail})
    out.extend(extra_alerts)
    (root / "alerts").mkdir(parents=True, exist_ok=True)
    with open(root / "alerts" / "alerts.jsonl", "a") as f:
        for a in out:
            f.write(json.dumps(a) + "\n")
    doc = {"at": now_utc(), "checks": {k: {"level": l, "detail": d} for k, (l, d) in levels.items()},
           "test_history_seen": prev.get("test_history_seen", 0)}
    return doc, out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", type=Path, default=Path("/etc/arbor-ci/health.json"))
    ap.add_argument("--root", type=Path, default=Path("/srv/arbor-ci"))
    args = ap.parse_args()
    cfg = {**DEFAULTS, **(json.loads(args.config.read_text()) if args.config.is_file() else {})}
    root = args.root
    (root / "state").mkdir(parents=True, exist_ok=True)
    levels = {}
    lv, detail, host = check_login(cfg)
    levels["login"] = (lv, detail)
    levels["nfs"] = check_nfs(cfg, host)
    levels["srv"] = check_srv(cfg)
    for unit, minutes in cfg["units"].items():
        levels[unit] = check_unit(unit, minutes)
    sf = root / "state" / "health.json"
    seen = (json.loads(sf.read_text()) if sf.exists() else {}).get("test_history_seen", 0)
    seen, regs = test_regressions(cfg["test_history"], seen)
    extra = [{"at": now_utc(), "key": "cpu-test", "level": "crit", "previous": "pass",
              "detail": f"{r['source']} {r['ref']} {r['sha'][:12]}: {r['status']} {r.get('counts')}; "
                        f"failed {r.get('failed', [])[:5]}"} for r in regs]
    doc, out = record(root, levels, extra)
    doc["test_history_seen"] = seen
    sf.write_text(json.dumps(doc, indent=1) + "\n")
    for k, (l, d) in levels.items():
        print(f"{k}: {l} ({d})")
    for a in out:
        print(f"ALERT {a['key']}: {a['previous']} -> {a['level']}: {a['detail']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
