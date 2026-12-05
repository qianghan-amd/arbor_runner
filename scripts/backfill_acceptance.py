"""Backfill the realized speculative acceptance length (AL) of runs made before the runner wrote acceptance.json.

Usage: python scripts/backfill_acceptance.py <run_id or remote run dir> [...] [--out runs/acceptance_backfill.md]
Read-only on the runs' result files: on the login node it finds every AgentX run in each cell (any dir with
agentic_run/aiperf_artifacts/server_metrics_export.json: before/, after/, smoke/, bench/c<N>/, Arbor's
sessions/full/root_baseline/, attempts/), computes AL with the runner's own acceptance.py (InferenceX's reader), and
writes one NEW file per cell, <cell>/acceptance_backfill.json; no existing file is changed. The local copy of the run
(runs/<run_id>/<cell>/) gets the same file when it exists. Prints one table row per AgentX run.
"""
import argparse
import json
import sys
from pathlib import Path

from arbor_ab import REPO_ROOT, backends, config, remote

RUNNER = REPO_ROOT / "scripts" / "runner"

# runs on the login node: the two modules arrive as source text and load from a temp dir
PROGRAM = r'''
import datetime, glob, json, os, sys, tempfile
UTC = datetime.timezone.utc
tmp =tempfile.mkdtemp(prefix="al-backfill-")
for name, text in PAYLOAD["modules"].items():
    open(os.path.join(tmp, name), "w").write(text)
sys.path.insert(0, tmp)
import acceptance
out = []
for run in PAYLOAD["runs"]:
    for cell in sorted(glob.glob(os.path.join(run, "*__*"))):
        if not os.path.isdir(cell):
            continue
        fw = None
        for rec in ("baseline_record.json",):
            try:
                fw = (json.load(open(os.path.join(cell, rec))).get("host") or {}).get("framework")
            except (OSError, ValueError):
                pass
        rows = []
        for exp in sorted(glob.glob(os.path.join(cell, "**", "agentic_run", "aiperf_artifacts", "server_metrics_export.json"),
                                    recursive=True)):
            rel = os.path.relpath(exp, cell).split(os.sep + "agentic_run")[0]
            if rel.startswith("agent_home") or "/kb/" in rel:
                continue
            d = acceptance.from_path(exp, fw or "")
            d["phase_dir"] = rel
            d["measured_at"] = datetime.datetime.fromtimestamp(os.path.getmtime(exp), UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
            rows.append(d)
        if not rows:
            continue
        doc = {"schema": "arbor-ci acceptance_backfill/1", "cell": cell, "framework": fw,
               "written_at": datetime.datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
               "how": "scripts/backfill_acceptance.py: runner acceptance.py (InferenceX 1e6dd5bc spec_decode reader) "
                      "over each AgentX run's server_metrics_export.json; read-only on the run's own files",
               "runs": rows}
        target = os.path.join(cell, "acceptance_backfill.json")
        try:
            with open(target, "w") as f:
                json.dump(doc, f, indent=2)
            doc["written"] = target
        except OSError as e:
            doc["written"] = f"not written: {e}"
        out.append(doc)
print(json.dumps(out))
'''


def remote_run_dir(backend, run):
    return run if run.startswith("/") else backend.run_dir(run)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("runs", nargs="+", help="run ids (under the site's remote runs dir) or absolute remote run dirs")
    ap.add_argument("--site", default=None)
    ap.add_argument("--out", type=Path, default=None, help="also write the table (markdown) here")
    args = ap.parse_args()
    local = config.load_local()
    backend = backends.for_site(local, args.site)
    modules = {n: (RUNNER / n).read_text(encoding="utf-8") for n in ("acceptance.py", "spec_decode.py")}
    runs = [remote_run_dir(backend, r) for r in args.runs]
    docs = remote.run_python(backend.host, PROGRAM, {"runs": runs, "modules": modules}, timeout=900)
    lines = ["| run | cell | phase | AL | accepted | verifications | note |", "|---|---|---|---|---|---|---|"]
    for doc in docs:
        run_id, cell = Path(doc["cell"]).parent.name, Path(doc["cell"]).name
        mine = REPO_ROOT / "runs" / run_id / cell
        if mine.is_dir():
            (mine / "acceptance_backfill.json").write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8", newline="\n")
        for r in doc["runs"]:
            lines.append(f"| {run_id} | {cell} | {r['phase_dir']} | {r['acceptance_length']} | "
                         f"{r['spec_decode_accepted_tokens']} | {r['spec_decode_drafts']} | {r.get('reason') or ''} |")
    text = "\n".join(lines) + "\n"
    print(text)
    if args.out:
        args.out.write_text(text, encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
