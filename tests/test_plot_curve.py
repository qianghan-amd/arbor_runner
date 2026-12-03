"""scripts/plot_curve.py: BEFORE vs AFTER points of a cycle, the table, the SVGs and the trend line."""
import json
import subprocess
import sys

from arbor_ab import REPO_ROOT


def run_dir(root, name, phase, points):
    d = root / name
    cells = []
    for key, (conc, tp, tput, p50, p90) in points.items():
        c = d / f"muse_spark__{key}"
        (c / phase).mkdir(parents=True)
        (c / "baseline_record.json").write_text(json.dumps({"launch": {"concurrency": conc}, "host": {"tp": tp}}))
        agg = {"request_metrics": {"throughput": {"per_gpu": {"total_tput_tps": tput}},
                                   "latency": {"e2e_norm_intvty": {"p50": p50, "p90": p90}}}}
        (c / phase / "agg.json").write_text(json.dumps(agg))
        (c / phase / "phase.json").write_text(json.dumps({"node": f"node-{phase}"}))
        cells.append({"model": "muse_spark", "target": key})
    (d / "run_config.json").write_text(json.dumps({"run_id": name, "cells": cells}))
    return d


def test_plot_curve_writes_table_svgs_and_trend(tmp_path):
    b = run_dir(tmp_path, "b", "before", {"c6_p90": (6, 8, 3000.0, 480.0, 30.0), "c58_tput": (58, 4, 40000.0, 90.0, 20.0)})
    a = run_dir(tmp_path, "a", "after", {"c6_p90": (6, 8, 3300.0, 500.0, 33.0)})
    out, trend = tmp_path / "out", tmp_path / "trend.jsonl"
    p = subprocess.run([sys.executable, str(REPO_ROOT / "scripts" / "plot_curve.py"), "--before", str(b), "--after", str(a),
                        "--out", str(out), "--label", "cycle t", "--trend", str(trend)], capture_output=True, text=True)
    assert p.returncode == 0, p.stderr
    rows = {r["target"]: r for r in json.loads((out / "curve.json").read_text())["points"]}
    assert rows["c58_tput"]["after"] is None and rows["c6_p90"]["change_pct"]["p90"] == 10.0
    assert "<svg" in (out / "curve_p90.svg").read_text() and "c6 TP8" in (out / "curve_p50.svg").read_text()
    assert json.loads(trend.read_text().splitlines()[0])["points"]["c6_p90"]["p90"] == 10.0
