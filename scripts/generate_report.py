"""Build comparison.json for every cell of a PR-test run that has both phases (docs/design.md section 8).
A campaign-only run (mode campaign / campaign_smoke) has no before/after: its row shows the campaign's exit instead.

Usage: python scripts/generate_report.py --run-dir runs/<run_id> [--print]
Reads runs/<run_id>/run_config.json (written by submit_ab_test.py) and each <model>__<target>/{before,after}/ dir.
Stateless and idempotent: re-running rewrites the same comparison.json (only `generated_at` changes).
A cell missing a phase is reported as incomplete and gets no comparison.json.
"""
import argparse
import datetime as dt
import json
import sys
from pathlib import Path

from arbor_ab import agentx, baseline, config, report


def read_json(p):
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def read_phase(d):
    if not (d / "agg.json").exists():
        return None, None
    log = d / "gsm8k.log"
    lines = log.read_text(encoding="utf-8", errors="replace").replace("\r", "\n").splitlines() if log.exists() else []
    return report.phase_metrics(read_json(d / "agg.json"), lines), read_json(d / "phase.json")


def al_txt(d, record):
    """`, AL <x> (<real|synthetic>)` from the runner's <phase>/acceptance.json; empty for a run made before it existed."""
    acc = read_json(d / "acceptance.json")
    if acc is None:
        return ""
    m = report.acceptance_mode(record)
    mode = m["mode"] if m["mode"] != "synthetic" else f"synthetic {m['simulated_length']}"
    if acc.get("acceptance_length") is None:
        return f", AL n/a ({acc.get('reason')})"
    return f", AL {acc['acceptance_length']} ({mode})"


def accept_cmp(acc):
    """`, AL <before> -> <after> (<delta>; <mode>)` of a full-mode comparison; empty when neither side has one."""
    if acc.get("before") is None and acc.get("after") is None:
        return ""
    mode = acc["mode"] if acc["mode"] != "synthetic" else f"synthetic {acc['simulated_length']}"
    return f", AL {acc.get('before')} -> {acc.get('after')} ({acc.get('delta')}; {mode})"


def campaign_warnings(cell_dir, ex):
    """What Arbor could not measure in the campaign: a clean exit (rc 0, reason deadline) can hide that it measured
    nothing (live test of CI 45587499093, 2026-11-26: root baseline and iterations 2/3/6 not measured, GPU_COUNT)."""
    warn = []
    for name in ("campaign.log", "runner.log"):   # runner.sh copies the line into runner.log, which poll brings home
        log = cell_dir / "logs" / name
        if log.exists() and "[arbor] Root baseline: not measured" in log.read_text(encoding="utf-8", errors="replace"):
            warn.append(f"Arbor's root baseline was NOT measured (logs/{name})")
            break
    nm = [r.get("iteration") for r in (ex or {}).get("revisit") or [] if r.get("why") == "not_measured"]
    if nm:
        warn.append(f"iteration(s) {nm} NOT measured (campaign_exit.json revisit)")
    return warn


def resumed_rows(model, target, d):
    """One row per resume of the cell (runner.sh resume_or_start_over writes attempts/<n>/resume.json): where it broke,
    where it went on, and whether the campaign crossed nodes (its bars are then the first node's)."""
    rows = []
    for p in sorted(d.glob("attempts/*/resume.json"), key=lambda p: int(p.parent.name)):
        r = read_json(p)
        where = ("CROSSED NODES: BEFORE measured again on the new node; the campaign's bars are the first node's"
                 if r.get("crossed_nodes") else "same node: BEFORE and bars kept")
        rows.append((model, target, f"resumed (attempt {r.get('attempt')})",
                     f"broke in {r.get('broken_phase')} on {r.get('from_node')} (last Arbor heartbeat "
                     f"{r.get('last_heartbeat')}); resumed {r.get('resumed_at')} on {r.get('to_node')} from Arbor checkpoint "
                     f"{r.get('checkpoint')}; {where}; resume {r.get('resume')}, resume_time {r.get('resume_time')}"))
    return rows


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run-dir", type=Path, required=True)
    ap.add_argument("--print", action="store_true", help="also print each comparison.json")
    args = ap.parse_args()
    rc = read_json(args.run_dir / "run_config.json")
    if rc is None:
        sys.exit(f"{args.run_dir}/run_config.json not found")
    matrix = config.load_matrix()
    rows = []
    for cell in rc["cells"]:
        model, target = cell["model"], cell["target"]
        d = args.run_dir / f"{model}__{target}"
        rows += resumed_rows(model, target, d)
        # the record the cell ran from (written by submit since 2026-11-21; a CI draft is not in baselines/)
        record = (read_json(d / "baseline_record.json")
                  or baseline.load(baseline.cell_dir(model, target) / f"{cell['epoch_id']}.json"))
        src = report.baseline_source(record)
        src_txt = f"from {src['source_type']} run {src['ci_run_id']} ({src['ci_commit_date']})"
        if rc.get("mode") == "smoke":     # one measurement, no before/after (B2 t-burst-runprtest-dsv41, 2026-11-25:
            m, ph = read_phase(d / "smoke")  # it was reported "incomplete | missing before, after")
            if m is None:
                rows.append((model, target, "smoke", "no result (see logs/runner.log)"))
            else:
                g = m["gsm8k"].get("accuracy")
                rows.append((model, target, "smoke", f"tput/GPU {m['tput_per_gpu']}, e2e_norm P50 {m['e2e_norm_intvty']['p50']} "
                             f"P90 {m['e2e_norm_intvty']['p90']}; launch {src_txt}, {(ph or {}).get('duration_s')} s"
                             + (f", GSM8K {g}" if g is not None else ", GSM8K skipped") + al_txt(d / "smoke", record)))
            continue
        if rc.get("mode") == "bench":     # one row per concurrency (runner.sh bench_sweep: bench/c<N>/agg.json)
            ph = read_json(d / "bench" / "phase.json") or {}
            for c in ph.get("concurrencies") or (rc.get("bench") or {}).get("concurrencies") or []:
                m, _ = read_phase(d / "bench" / f"c{c}")
                if m is None:
                    rows.append((model, target, f"bench c{c}", "no result (see logs/runner.log)"))
                    continue
                rows.append((model, target, f"bench c{c}", f"tput/GPU {m['tput_per_gpu']}, e2e_norm P50 "
                             f"{m['e2e_norm_intvty']['p50']} P90 {m['e2e_norm_intvty']['p90']}, intvty P90 "
                             f"{m['intvty']['p90']}; launch {src_txt}, {ph.get('duration_s')} s each" + al_txt(d / "bench" / f"c{c}", record)))
            log = d / "bench" / "gsm8k.log"
            if log.exists():
                g = agentx.gsm8k_from_log(log.read_text(encoding="utf-8", errors="replace").replace("\r", "\n").splitlines())
                rows.append((model, target, "bench GSM8K", str(g)))
            continue
        if rc.get("mode") == "baseline":   # before only (Muse Spark v1, 2026-12-01: it read "incomplete | missing after")
            m, ph = read_phase(d / "before")
            g = (m or {}).get("gsm8k", {}).get("accuracy") if m else None
            rows.append((model, target, "before only", "no result (see logs/runner.log)" if m is None else
                         f"tput/GPU {m['tput_per_gpu']}, e2e_norm P50 {m['e2e_norm_intvty']['p50']} P90 "
                         f"{m['e2e_norm_intvty']['p90']}, intvty P90 {m['intvty']['p90']}; launch {src_txt}, "
                         f"{(ph or {}).get('duration_s')} s; " + (f"GSM8K {g}" if g is not None else "GSM8K skipped")
                         + "; the after is a separate run" + al_txt(d / "before", record)))
            continue
        if rc.get("mode") == "after":   # a saved kept tree measured on any node (runner.sh apply_kept)
            m, ph = read_phase(d / "after")
            kept = read_json(d / "kept" / "run.json") or {}
            g = (m or {}).get("gsm8k", {}).get("accuracy") if m else None
            rows.append((model, target, "after (kept tree)", "no result (see logs/runner.log)" if m is None else
                         f"tput/GPU {m['tput_per_gpu']}, e2e_norm P50 {m['e2e_norm_intvty']['p50']} P90 "
                         f"{m['e2e_norm_intvty']['p90']}, intvty P90 {m['intvty']['p90']}; "
                         + (f"GSM8K {g}" if g is not None else "GSM8K skipped")
                         + f"; kept tree of run {kept.get('run_id')} (campaign on {', '.join(kept.get('nodes') or []) or '?'}"
                         "; cross-node noise vs its before)" + al_txt(d / "after", record)))
            continue
        if rc.get("mode") == "probe":   # the short-prompt probe on fresh processes of one tree (runner.sh probe_boots)
            s = read_json(d / "probe" / "summary.json")
            kept = read_json(d / "kept" / "run.json")
            rows.append((model, target, "probe (short prompts)", "no result (see logs/runner.log)" if not s else
                         f"{s['boots']} boots, {len(s['pairs'])} pairs; sequential prompts answered differently "
                         f"{s['sequential_differ']}; {'kept tree of run ' + kept.get('run_id', '?') if kept else 'pristine'}"))
            continue
        if rc.get("mode") == "accept":   # GSM8K alone, real acceptance, CI's eval (runner.sh accept; 2026-12-03)
            log = d / "accept" / "gsm8k.log"
            g = agentx.gsm8k_from_log(log.read_text(encoding="utf-8", errors="replace").replace("\r", "\n").splitlines()) \
                if log.exists() else None
            kept = read_json(d / "kept" / "run.json")
            score = None if g is None else (g.get("flexible_extract"), g.get("strict_match"), g.get("accuracy"))
            rows.append((model, target, "accept (real acceptance)", "no result (see logs/runner.log)" if not score or
                         not any(x is not None for x in score) else
                         f"GSM8K flexible-extract {score[0]}, strict-match {score[1]}"
                         + (f", accuracy {score[2]}" if score[2] is not None else "")
                         + f"; {'kept tree of run ' + kept.get('run_id', '?') if kept else 'pristine recipe'}; "
                         f"concurrency {(record.get('launch') or {}).get('concurrency')}; CI floor 0.90, ours 0.94"))
            continue
        if rc.get("mode") == "campaign_after":   # campaign + after in one job; the before is another (baseline) run
            ex = read_json(d / "campaign_exit.json") or {}
            warn = campaign_warnings(d, ex)
            rows.append((model, target, "campaign" + (", NOT MEASURED" if warn else ""),
                         f"baseline {src_txt}; Arbor exit {ex.get('reason')}, iterations {ex.get('iteration')}, "
                         f"kept {ex.get('keeps')}" + "".join(f"; {w}" for w in warn)))
            m, ph = read_phase(d / "after")
            g = (m or {}).get("gsm8k", {}).get("accuracy") if m else None
            rows.append((model, target, "after", "no result (see logs/runner.log)" if m is None else
                         f"tput/GPU {m['tput_per_gpu']}, e2e_norm P50 {m['e2e_norm_intvty']['p50']} P90 "
                         f"{m['e2e_norm_intvty']['p90']}, intvty P90 {m['intvty']['p90']}; "
                         + (f"GSM8K {g}" if g is not None else "GSM8K skipped")
                         + "; the before is a separate baseline run (another node: cross-node noise)" + al_txt(d / "after", record)))
            continue
        if rc.get("mode") in ("campaign", "campaign_smoke"):   # no before/after by design: the campaign's own result
            ex = read_json(d / "campaign_exit.json") or {}
            warn = campaign_warnings(d, ex)
            rows.append((model, target, "campaign" + (", NOT MEASURED" if warn else ""),
                         f"baseline {src_txt}; Arbor exit {ex.get('reason')}, iterations {ex.get('iteration')}, "
                         f"kept {ex.get('keeps')}" + "".join(f"; {w}" for w in warn)))
            continue
        before, before_meta = read_phase(d / "before")
        after, after_meta = read_phase(d / "after")
        if before is None or after is None:
            rows.append((model, target, "incomplete", f"missing: {[p for p, x in (('before', before), ('after', after)) if x is None]}"))
            continue
        comp = report.comparison(rc["run_id"], record, before, after, config.gsm8k_max_drop(matrix, model, target),
                                 rc["commit"], reference=rc.get("reference"),
                                 phases={"before": before_meta, "after": after_meta}, weights=read_json(d / "weights.json"),
                                 acceptance=report.acceptance_block(record, read_json(d / "before" / "acceptance.json"),
                                                                    read_json(d / "after" / "acceptance.json")))
        site = rc.get("site_name") or "crusoe"
        if not config.load_cluster(config.local_view(site).get("cluster", site)).get("baselines"):
            comp["ceiling"]["after_vs_ceiling_pct"] = None
            comp["ceiling"]["note"] = (f"run on {site} ({rc.get('gpu_type')}), a runner-only site: the ceiling is a baseline "
                                       "site's number and is not compared; before vs after (same node) still holds")
        ex = read_json(d / "campaign_exit.json") or {}
        comp["campaign_exit"] = {k: ex.get(k) for k in ("reason", "iteration", "keeps")} if ex else None
        if ex and not ex.get("keeps"):
            # nothing kept: after ran the same launch as before (the workspace config Arbor seeds is the pristine one),
            # so the difference is run-to-run noise (an A/A reading; meta64 test C 2026-11-21: P90 +5.5 %, P50 +0.6 %)
            comp["note"] = "the campaign kept nothing: after is the same launch as before, so before vs after is noise"
        if campaign_warnings(d, ex):
            comp["campaign_warnings"] = campaign_warnings(d, ex)
        comp["generated_at"] = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        (d / "comparison.json").write_text(json.dumps(comp, indent=2) + "\n", encoding="utf-8", newline="\n")
        p = comp["deltas"][record["target"]["primary_metric_path"].split(".", 1)[1]]
        rows.append((model, target, "ok" if not comp.get("note") else "ok, NOTHING KEPT (A/A)", f"baseline {src_txt}; primary {p['before']} -> {p['after']} ({p['change_pct']}%), "
                                          f"after vs ceiling {comp['ceiling']['after_vs_ceiling_pct']}%, GSM8K {comp['gsm8k']['status']}, "
                                          f"weights {comp['weights']['weights_source']}" + accept_cmp(comp["acceptance"])))
        if args.print:
            print(json.dumps(comp, indent=2))
    if rc.get("objective") or rc.get("goal"):
        # the request asked Arbor for its own objective/goal: the rows above still compare the cell's primary metric;
        # the campaign's effective objective is <cell>/sessions/full/objective.json (arbor/objective.py)
        print(f"note: the request set objective={rc.get('objective')!r} goal={rc.get('goal')!r}; 'primary' above is "
              "the cell's metric, compare the asked one in comparison.json deltas")
    for r in rows:
        print(" | ".join(map(str, r)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
