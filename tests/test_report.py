import json
import subprocess
import sys

from arbor_ab import REPO_ROOT, report

RAW = REPO_ROOT / "evidence" / "2026-11-19_0432_port" / "raw" / "dsv41flash__c1_p90.json"
EPOCH = "dsv41flash__c1_p90__86699be610_55915fb0"


def make_run(tmp_path):
    """A run dir built from the real DSv4.1 C1 campaign's before/after files (evidence bundle)."""
    raw = json.loads(RAW.read_text(encoding="utf-8"))
    run = tmp_path / "r1"
    for phase in ("before", "after"):
        d = run / "dsv41flash__c1_p90" / phase
        d.mkdir(parents=True)
        (d / "agg.json").write_text(json.dumps(raw[f"{phase}_agg"][0]["json"]), encoding="utf-8")
        (d / "gsm8k.log").write_text("\n".join(raw[f"{phase}_gsm8k"][0]["gsm8k_lines"]) + "\n", encoding="utf-8")
    (run / "dsv41flash__c1_p90" / "weights.json").write_text(json.dumps({"weights_source": "user_path", "path": "/w"}))
    (run / "run_config.json").write_text(json.dumps({
        "run_id": "r1", "commit": "f7abce978dc2d3f98f3efc6102cf4bb37983b537",
        "cells": [{"model": "dsv41flash", "target": "c1_p90", "epoch_id": EPOCH}]}), encoding="utf-8")
    return run


def test_generate_report_reproduces_known_result(tmp_path):
    run = make_run(tmp_path)
    p = subprocess.run([sys.executable, str(REPO_ROOT / "scripts" / "generate_report.py"), "--run-dir", str(run)],
                       capture_output=True, text=True)
    assert p.returncode == 0, p.stderr
    c = json.loads((run / "dsv41flash__c1_p90" / "comparison.json").read_text(encoding="utf-8"))
    d = c["deltas"]["e2e_norm_intvty.p90"]
    assert (d["before"], d["after"], d["change_pct"]) == (13.81163, 124.05897, 798.221)
    assert c["ceiling"]["after_vs_ceiling_pct"] == 0.0            # this campaign's after IS the stored ceiling
    g = c["gsm8k"]
    assert g["scores"]["strict_match"]["drop"] == 0.0083 and g["status"] == "pass"   # 0.9522 -> 0.9439 at max_drop 0.01
    assert c["verdict"] is None and c["baseline_flags"]["numeric_gate"] == "pass"
    assert c["weights"] == {"weights_source": "user_path", "path": "/w"}


def test_gsm8k_skipped_when_both_phases_skipped():
    from arbor_ab import baseline
    r = baseline.load_latest("dsv41flash", "c1_p90")
    m = {"total_tput_tps": 1.0, "tput_per_gpu": 1.0, "intvty": {"p50": 1, "p90": 1, "p95": 1},
         "e2e_norm_intvty": {"p50": 1, "p90": 1, "p95": 1},
         "gsm8k": {"flexible_extract": None, "strict_match": None, "accuracy": None, "num_questions": None}}
    c = report.comparison("r", r, m, m, 0.01, "x", phases={"before": {"gsm8k_questions": 0}, "after": {"gsm8k_questions": 0}})
    assert c["gsm8k"]["status"] == "skipped"
    c = report.comparison("r", r, m, m, 0.01, "x", phases={"before": {"gsm8k_questions": 1319}, "after": {"gsm8k_questions": 0}})
    assert c["gsm8k"]["status"] == "missing"


def test_incomplete_cell_gets_no_comparison(tmp_path):
    run = make_run(tmp_path)
    (run / "dsv41flash__c1_p90" / "after" / "agg.json").unlink()
    p = subprocess.run([sys.executable, str(REPO_ROOT / "scripts" / "generate_report.py"), "--run-dir", str(run)],
                       capture_output=True, text=True)
    assert p.returncode == 0 and "incomplete" in p.stdout
    assert not (run / "dsv41flash__c1_p90" / "comparison.json").exists()


def test_gsm8k_check_fail_and_missing():
    def m(flex, strict):
        x = {"gsm8k": {"flexible_extract": flex, "strict_match": strict, "accuracy": None, "num_questions": 1319}}
        return x
    assert report.gsm8k_check(m(0.96, 0.95), m(0.94, 0.95), 0.01)["status"] == "fail"
    assert report.gsm8k_check(m(0.96, 0.95), m(None, 0.95), 0.01)["status"] == "missing"
    assert report.gsm8k_check(m(None, None), m(None, None), 0.01)["status"] == "missing"


def report_of(tmp_path, mode, layout):
    """generate_report on a smoke / bench run built from the real DSv4.1 C1 before agg (evidence bundle)."""
    raw = json.loads(RAW.read_text(encoding="utf-8"))
    run = tmp_path / mode
    for sub in layout:
        d = run / "dsv41flash__c1_p90" / sub
        d.mkdir(parents=True)
        (d / "agg.json").write_text(json.dumps(raw["before_agg"][0]["json"]), encoding="utf-8")
    rc = {"run_id": mode, "commit": "x", "mode": mode, "cells": [{"model": "dsv41flash", "target": "c1_p90", "epoch_id": EPOCH}]}
    if mode == "bench":
        (run / "dsv41flash__c1_p90" / "bench" / "phase.json").write_text(json.dumps({"concurrencies": [1, 4, 16],
                                                                                   "duration_s": 300}))
    (run / "run_config.json").write_text(json.dumps(rc), encoding="utf-8")
    p = subprocess.run([sys.executable, str(REPO_ROOT / "scripts" / "generate_report.py"), "--run-dir", str(run)],
                       capture_output=True, text=True)
    assert p.returncode == 0, p.stderr
    return p.stdout


def test_report_smoke_row(tmp_path):
    # B2 (2026-11-25): a smoke run was reported "incomplete | missing before, after"
    out = report_of(tmp_path, "smoke", ["smoke"])
    assert "| smoke | tput/GPU" in out and "e2e_norm P50" in out and "incomplete" not in out


def test_report_bench_rows(tmp_path):
    out = report_of(tmp_path, "bench", ["bench/c1", "bench/c4"])        # c16 has no result
    assert "| bench c1 | tput/GPU" in out and "| bench c4 | tput/GPU" in out and "300 s each" in out
    assert "| bench c16 | no result" in out


def test_campaign_row_flags_what_arbor_did_not_measure(tmp_path):
    # live test of CI 45587499093 (2026-11-26): Arbor exited rc 0 (deadline, kept 0) and the report read as clean, but
    # its root baseline and iterations 2/3/6 were never measured (InferenceX aggregation: GPU_COUNT missing)
    run = tmp_path / "c"
    cell = run / "dsv41flash__c1_p90"
    (cell / "logs").mkdir(parents=True)
    # runner.sh copies Arbor's line into runner.log, the log poll brings home
    (cell / "logs" / "runner.log").write_text("[runner] 2026-11-26T20:52:00Z campaign: [arbor] Root baseline: not measured "
                                              "(the bench exited 1 ...)\n", encoding="utf-8")
    (cell / "campaign_exit.json").write_text(json.dumps({"reason": "deadline", "iteration": 6, "keeps": 0, "revisit": [
        {"iteration": 2, "why": "not_measured"}, {"iteration": 4, "why": "worse"}, {"iteration": 6, "why": "not_measured"}]}))
    (run / "run_config.json").write_text(json.dumps({"run_id": "c", "commit": "x", "mode": "campaign", "cells": [
        {"model": "dsv41flash", "target": "c1_p90", "epoch_id": EPOCH}]}), encoding="utf-8")
    p = subprocess.run([sys.executable, str(REPO_ROOT / "scripts" / "generate_report.py"), "--run-dir", str(run)],
                       capture_output=True, text=True)
    assert p.returncode == 0, p.stderr
    assert "campaign, NOT MEASURED" in p.stdout and "root baseline was NOT measured" in p.stdout
    assert "iteration(s) [2, 6] NOT measured" in p.stdout


def test_report_campaign_after_rows(tmp_path):
    # campaign_after: the campaign's exit and the after measurement; the before is a separate baseline run
    out = report_of(tmp_path, "campaign_after", ["after"])
    assert "| campaign |" in out and "| after | tput/GPU" in out and "cross-node noise" in out and "incomplete" not in out


def test_report_after_mode_row(tmp_path):
    # mode after: the kept tree of another run measured on any node
    out = report_of(tmp_path, "after", ["after"])
    assert "| after (kept tree) | tput/GPU" in out and "cross-node noise" in out


def test_report_baseline_row(tmp_path):
    # mode baseline (before only): Muse Spark v1 read "incomplete | missing ['after']" (2026-12-02)
    out = report_of(tmp_path, "baseline", ["before"])
    assert "| before only | tput/GPU" in out and "incomplete" not in out


def test_resumed_cell_gets_a_row(tmp_path):
    # runner.sh resume_or_start_over writes attempts/<n>/resume.json; the report says where it broke and went on
    import json as _json
    import sys as _sys
    _sys.path.insert(0, str(REPO_ROOT / "scripts"))
    import generate_report
    a = tmp_path / "attempts" / "1"
    a.mkdir(parents=True)
    a.joinpath("resume.json").write_text(_json.dumps({"attempt": 1, "from_node": "n1", "to_node": "n2", "crossed_nodes": True,
                                                       "broken_phase": "campaign", "checkpoint": "0007"}))
    rows = generate_report.resumed_rows("m", "t", tmp_path)
    assert rows[0][2] == "resumed (attempt 1)" and "CROSSED NODES" in rows[0][3] and "checkpoint 0007" in rows[0][3]
