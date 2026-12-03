"""BEFORE vs AFTER throughput-vs-interactivity curve of one arbor-continuous cycle (2026-12-03).

Usage: python scripts/plot_curve.py --before runs/<before run> [...] --after runs/<after run> [...] --out <dir>
       [--label "cycle 1"] [--trend runs/continuous/trend.jsonl]

Each run is fetched home (poll_status.py / backend.fetch). Each cell is one CI point (model, target): its AgentX
aggregate in before/ (mode baseline) or after/ (mode after). Writes <out>/curve.json (every point, both sides),
<out>/curve.md (a table: tput/GPU and e2e_norm interactivity P50/P90, change %), and <out>/curve_p50.svg and
<out>/curve_p90.svg: tput/GPU (y) against e2e_norm interactivity (x, tok/s/user), one line per side, each point
labelled with its concurrency and TP. --trend appends one line per cycle (the change at every point). No plotting
package: the SVG is written here (none is in the project's requirements).
"""
import argparse
import datetime as dt
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from arbor_ab import report  # noqa: E402


def points(run_dirs, phase):
    """{target key: {conc, tp, tput_per_gpu, p50, p90, node, run}} from each run's cells."""
    out = {}
    for rd in run_dirs:
        rd = Path(rd)
        rc = json.loads((rd / "run_config.json").read_text(encoding="utf-8"))
        for c in rc["cells"]:
            d = rd / f"{c['model']}__{c['target']}"
            agg = d / phase / "agg.json"
            rec = json.loads((d / "baseline_record.json").read_text(encoding="utf-8"))
            row = {"conc": rec["launch"]["concurrency"], "tp": rec["host"]["tp"], "run": rc["run_id"]}
            if agg.exists():
                m = report.phase_metrics(json.loads(agg.read_text(encoding="utf-8")), [])
                ph = json.loads((d / phase / "phase.json").read_text(encoding="utf-8")) if (d / phase / "phase.json").exists() else {}
                row.update(tput_per_gpu=m["tput_per_gpu"], p50=m["e2e_norm_intvty"]["p50"],
                           p90=m["e2e_norm_intvty"]["p90"], node=ph.get("node"))
            out[c["target"]] = row
    return out


def pct(a, b):
    return None if a is None or not b else round((a - b) / b * 100.0, 2)


def svg(rows, key, title):
    """A line per side (before grey, after blue), x = e2e_norm interactivity `key`, y = tput/GPU."""
    W, H, L, R, T, B = 760, 480, 80, 30, 50, 60
    pts = [(r[s].get(key), r[s].get("tput_per_gpu")) for r in rows for s in ("before", "after")
           if r.get(s) and r[s].get(key) is not None and r[s].get("tput_per_gpu") is not None]
    if not pts:
        return f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="80"><text x="10" y="40">{title}: no data</text></svg>'
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    x0, x1, y0, y1 = 0, max(xs) * 1.1, 0, max(ys) * 1.1
    X = lambda x: L + (x - x0) / (x1 - x0) * (W - L - R)
    Y = lambda y: H - B - (y - y0) / (y1 - y0) * (H - T - B)
    s = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" font-family="sans-serif" font-size="12">',
         f'<text x="{W / 2}" y="24" text-anchor="middle" font-size="15">{title}</text>',
         f'<line x1="{L}" y1="{H - B}" x2="{W - R}" y2="{H - B}" stroke="black"/>',
         f'<line x1="{L}" y1="{T}" x2="{L}" y2="{H - B}" stroke="black"/>',
         f'<text x="{(L + W - R) / 2}" y="{H - 15}" text-anchor="middle">e2e_norm interactivity {key.upper()} (tok/s/user)</text>',
         f'<text x="18" y="{(T + H - B) / 2}" text-anchor="middle" transform="rotate(-90 18 {(T + H - B) / 2})">'
         'throughput per GPU (tok/s)</text>']
    for i in range(6):
        xv, yv = x0 + (x1 - x0) * i / 5, y0 + (y1 - y0) * i / 5
        s.append(f'<text x="{X(xv):.0f}" y="{H - B + 16}" text-anchor="middle">{xv:.0f}</text>')
        s.append(f'<text x="{L - 6}" y="{Y(yv) + 4:.0f}" text-anchor="end">{yv:.0f}</text>')
        s.append(f'<line x1="{L}" y1="{Y(yv):.0f}" x2="{W - R}" y2="{Y(yv):.0f}" stroke="#eee"/>')
    for side, color in (("before", "#888"), ("after", "#1f6fd1")):
        seq = sorted((r[side][key], r[side]["tput_per_gpu"], f"c{r['conc']} TP{r['tp']}") for r in rows
                     if r.get(side) and r[side].get(key) is not None and r[side].get("tput_per_gpu") is not None)
        if len(seq) > 1:
            s.append(f'<polyline fill="none" stroke="{color}" stroke-width="2" points="'
                     + " ".join(f"{X(a):.1f},{Y(b):.1f}" for a, b, _ in seq) + '"/>')
        for a, b, lab in seq:
            s.append(f'<circle cx="{X(a):.1f}" cy="{Y(b):.1f}" r="4" fill="{color}"/>')
            if side == "after":
                s.append(f'<text x="{X(a) + 6:.1f}" y="{Y(b) - 6:.1f}" fill="{color}">{lab}</text>')
    s.append(f'<text x="{W - R - 140}" y="{T + 10}" fill="#888">&#9679; BEFORE</text>')
    s.append(f'<text x="{W - R - 140}" y="{T + 28}" fill="#1f6fd1">&#9679; AFTER</text>')
    s.append("</svg>")
    return "\n".join(s)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--before", nargs="+", required=True)
    ap.add_argument("--after", nargs="*", default=[])
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--label", default="")
    ap.add_argument("--trend", type=Path)
    a = ap.parse_args()
    before, after = points(a.before, "before"), points(a.after, "after")
    keys = sorted(set(before) | set(after), key=lambda k: ((before.get(k) or after.get(k))["tp"],
                                                            (before.get(k) or after.get(k))["conc"]))
    rows = []
    for k in keys:
        b, f = before.get(k) or {}, after.get(k) or {}
        meta = b or f
        rows.append({"target": k, "conc": meta["conc"], "tp": meta["tp"], "before": b or None, "after": f or None,
                     "change_pct": {m: pct(f.get(m), b.get(m)) for m in ("tput_per_gpu", "p50", "p90")}})
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "curve.json").write_text(json.dumps({"label": a.label, "points": rows}, indent=1) + "\n", encoding="utf-8",
                                      newline="\n")
    md = [f"# Curve {a.label}".rstrip(), "",
          "| point | BEFORE tput/GPU | AFTER tput/GPU | change | BEFORE P50 | AFTER P50 | change | BEFORE P90 | AFTER P90 | change | nodes |",
          "|---|---|---|---|---|---|---|---|---|---|---|"]
    fmt = lambda v: "-" if v is None else f"{v:,.2f}"
    for r in rows:
        b, f, c = r["before"] or {}, r["after"] or {}, r["change_pct"]
        cp = lambda m: "-" if c[m] is None else f"{c[m]:+.2f} %"
        md.append(f"| c{r['conc']} TP{r['tp']} | {fmt(b.get('tput_per_gpu'))} | {fmt(f.get('tput_per_gpu'))} | {cp('tput_per_gpu')} "
                  f"| {fmt(b.get('p50'))} | {fmt(f.get('p50'))} | {cp('p50')} | {fmt(b.get('p90'))} | {fmt(f.get('p90'))} "
                  f"| {cp('p90')} | {b.get('node') or '-'} / {f.get('node') or '-'} |")
    md += ["", "One 3600 s AgentX replay per point (CI duration). P90 of one replay varies about 5-9 % (memory c1-p90-noise); "
           "tput/GPU about 1 %. A point whose BEFORE and AFTER ran on different nodes adds cross-node noise."]
    (a.out / "curve.md").write_text("\n".join(md) + "\n", encoding="utf-8", newline="\n")
    for key in ("p50", "p90"):
        (a.out / f"curve_{key}.svg").write_text(svg(rows, key, f"{a.label} tput/GPU vs interactivity {key.upper()}".strip()),
                                                encoding="utf-8", newline="\n")
    if a.trend:
        a.trend.parent.mkdir(parents=True, exist_ok=True)
        with a.trend.open("a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps({"label": a.label, "at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                                "points": {r["target"]: r["change_pct"] for r in rows}}) + "\n")
    print("\n".join(md))
    return 0


if __name__ == "__main__":
    sys.exit(main())
