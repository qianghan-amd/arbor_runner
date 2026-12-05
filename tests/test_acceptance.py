"""The realized speculative acceptance length (scripts/runner/acceptance.py, spec_decode.py vendored from InferenceX).

Fixtures (tests/fixtures/acceptance/): trimmed aiperf server_metrics_export.json files (spec families, no timeslices)
of Kimi K3.1 Pro c1 run 20261204-205123 (the runner's BEFORE and Arbor's root baseline: the same AgentX test, 20 %
apart in e2e_norm P90, AL 2.49 vs 2.91), a Muse Spark c16 SGLang BEFORE (run 20261201-074122), and one without spec
counters.
"""
import hashlib
import json
import shutil
import sys
from pathlib import Path

import pytest

from arbor_ab import REPO_ROOT, report
from test_runner_sh import BASH, func, run

sys.path.insert(0, str(REPO_ROOT / "scripts" / "runner"))
import acceptance  # noqa: E402

FIX = REPO_ROOT / "tests" / "fixtures" / "acceptance"


def test_vendored_reader_is_the_inferencex_file_byte_for_byte():
    vendored = (REPO_ROOT / "scripts" / "runner" / "spec_decode.py").read_bytes()
    header, sep, body = vendored.partition(b"# --- upstream file starts here ---\n")
    upstream = (REPO_ROOT / "tests" / "fixtures" / "infx" / "spec_decode_1e6dd5bc.py").read_bytes()
    assert sep and body == upstream
    assert hashlib.sha256(upstream).hexdigest().encode() in header   # the header names the upstream sha256


@pytest.mark.parametrize("name, al, accepted, steps", [
    ("kimik31pro_c1_before", 2.4885, 245642, 165026),
    ("kimik31pro_c1_root_baseline", 2.9143, 292036, 152558),
])
def test_kimi_c1_acceptance_length(name, al, accepted, steps):
    d = acceptance.from_path(str(FIX / f"{name}.json"), "vllm")
    assert (d["acceptance_length"], d["spec_decode_accepted_tokens"], d["spec_decode_drafts"]) == (al, accepted, steps)
    assert d["reason"] is None and d["engine"] == "vllm"
    pos = d["spec_decode_accepted_per_position"]
    assert len(pos) == 7 and sum(pos) == accepted                  # 7 draft tokens at c1; positions sum to the total
    assert d["spec_decode_draft_tokens"] == 7 * steps                # vLLM drafts 7 tokens at every verification


def test_sglang_acceptance_length_muse_c16():
    # SGLang: accepted = generation tokens - requests - verifications (InferenceX _sglang); no per-position counter
    d = acceptance.from_path(str(FIX / "musespark_c16_before_sglang.json"), "sglang")
    assert (d["acceptance_length"], d["spec_decode_drafts"], d["engine"]) == (3.4473, 447266, "sglang")
    assert d["spec_decode_accepted_per_position"] is None


def test_no_spec_counters_gives_null_and_a_reason():
    d = acceptance.from_path(str(FIX / "no_spec_counters.json"), "vllm")
    assert d["acceptance_length"] is None and "no spec-decode counters" in d["reason"]


def test_missing_export_or_unknown_framework_never_raises(tmp_path):
    d = acceptance.from_path(str(tmp_path / "nothing"), "vllm")
    assert d["acceptance_length"] is None and "not read" in d["reason"]
    d = acceptance.from_path(str(FIX / "kimik31pro_c1_before.json"), "llama.cpp")
    assert d["acceptance_length"] is None and "no spec-decode reader" in d["reason"]
    out = tmp_path / "a.json"
    assert acceptance.main(["acceptance.py", str(tmp_path / "nothing"), "vllm", str(out)]) == 0
    assert json.loads(out.read_text())["acceptance_length"] is None


def test_an_artifact_dir_is_read_like_the_file(tmp_path):
    (tmp_path / "aiperf_artifacts").mkdir()
    shutil.copyfile(FIX / "kimik31pro_c1_before.json", tmp_path / "aiperf_artifacts" / "server_metrics_export.json")
    assert acceptance.from_path(str(tmp_path / "aiperf_artifacts"), "vllm")["acceptance_length"] == 2.4885


def test_acceptance_mode_real_or_synthetic():
    kimi = json.loads((REPO_ROOT / "runs/requests/abbase-kimik31pro-c1.record.json").read_text(encoding="utf-8"))
    assert report.acceptance_mode(kimi)["mode"] == "real"
    ci = json.loads((REPO_ROOT / "runs/kimi-abbase/templates/kimik31pro__c1_p90__ci44640765021.draft.json")
                    .read_text(encoding="utf-8"))
    assert report.acceptance_mode(ci) == {"mode": "synthetic", "simulated_length": 4.16,
                                          "how": "speculative-config synthetic_acceptance_length=4.16"}
    muse = json.loads((REPO_ROOT / "runs/requests/continuous/muse_spark-c6_p90.record.json").read_text(encoding="utf-8"))
    assert report.acceptance_mode(muse)["mode"] == "synthetic" and report.acceptance_mode(muse)["simulated_length"] == "4.05"
    assert report.acceptance_mode({"host": {"server_flags": "--tp 8", "server_env": {}}})["mode"] == "none"


def test_acceptance_block_gives_both_sides_and_the_change():
    kimi = json.loads((REPO_ROOT / "runs/requests/abbase-kimik31pro-c1.record.json").read_text(encoding="utf-8"))
    b = acceptance.from_path(str(FIX / "kimik31pro_c1_before.json"), "vllm")
    a = acceptance.from_path(str(FIX / "kimik31pro_c1_root_baseline.json"), "vllm")
    blk = report.acceptance_block(kimi, b, a)
    assert (blk["mode"], blk["before"], blk["after"], blk["delta"], blk["delta_pct"]) == ("real", 2.4885, 2.9143, 0.4258, 17.111)
    assert report.acceptance_block(kimi, None, {"acceptance_length": None, "reason": "x"})["reasons"] == {"after": "x"}


@pytest.mark.skipif(BASH is None, reason="no bash")
def test_agentx_bench_writes_acceptance_json_and_never_fails_on_it(tmp_path):
    py = Path(sys.executable).as_posix()
    out = tmp_path / "out"
    art = out / "agentic_run" / "aiperf_artifacts"
    art.mkdir(parents=True)
    shutil.copyfile(FIX / "kimik31pro_c1_before.json", art / "server_metrics_export.json")
    (art / "agg.json").write_text("{}")
    (out / "bench_output.json").write_text(json.dumps({"agg_json_path": "/c/agentic_run/aiperf_artifacts/agg.json",
                                                       "status": "ok"}))
    stubs = (f'PY="{py}"\nGPU_COUNT=8; BENCH_TIMEOUT=60; CONTAINER=c; PORT=1; MODEL_PATH=/m; MODEL_NAME=m; NUM_PROMPTS=1; '
             'TAG=before; CIN=/c; FRAMEWORK=vllm\n'
             'timeout() { :; }\n'
             'cp_runner() { :; }\n')
    body = (stubs + f'cp "{(REPO_ROOT / "scripts" / "runner" / "acceptance.py").as_posix()}" '
            f'"{(REPO_ROOT / "scripts" / "runner" / "spec_decode.py").as_posix()}" $CELL_DIR/\n'
            + func("agentx_bench").replace('[ -f "$out/agg.json" ] && { log "$TAG: $out already has a result"; return 1; }', ":")
            + f'\nagentx_bench 1 {out.as_posix()} /c\necho rc=$?\n')
    p, cell, log = run(tmp_path, body)
    assert "rc=0" in p.stdout, p.stdout + p.stderr + log
    doc = json.loads((out / "acceptance.json").read_text())
    assert doc["acceptance_length"] == 2.4885 and "before: acceptance: AL 2.4885" in log
    # no export: AL null with a reason, the phase still succeeds
    (art / "server_metrics_export.json").unlink()
    (out / "acceptance.json").unlink()
    p, cell, log = run(tmp_path, body)
    assert "rc=0" in p.stdout and json.loads((out / "acceptance.json").read_text())["acceptance_length"] is None


def test_backfill_program_writes_a_new_file_per_cell_and_changes_nothing_else(tmp_path):
    # scripts/backfill_acceptance.py's login-node program, run here on a fake run dir
    import contextlib
    import io
    sys.path.insert(0, str(REPO_ROOT / "scripts"))
    import backfill_acceptance as bf
    cell = tmp_path / "run1" / "kimik31pro__c1_p90"
    for rel in ("before", "sessions/full/root_baseline"):
        art = cell / rel / "agentic_run" / "aiperf_artifacts"
        art.mkdir(parents=True)
        shutil.copyfile(FIX / ("kimik31pro_c1_before.json" if rel == "before" else "kimik31pro_c1_root_baseline.json"),
                        art / "server_metrics_export.json")
    (cell / "baseline_record.json").write_text(json.dumps({"host": {"framework": "vllm"}}))
    before = {p: p.read_bytes() for p in cell.rglob("*") if p.is_file()}
    modules = {n: (REPO_ROOT / "scripts" / "runner" / n).read_text(encoding="utf-8") for n in ("acceptance.py", "spec_decode.py")}
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        exec(bf.PROGRAM, {"PAYLOAD": {"runs": [str(tmp_path / "run1")], "modules": modules}, "__name__": "bf"})
    docs = json.loads(buf.getvalue())
    assert [(r["phase_dir"].replace("\\", "/"), r["acceptance_length"]) for r in docs[0]["runs"]] == [
        ("before", 2.4885), ("sessions/full/root_baseline", 2.9143)]
    assert all(p.read_bytes() == b for p, b in before.items())                       # old files unchanged
    assert sorted(p.name for p in cell.iterdir() if p.is_file()) == ["acceptance_backfill.json", "baseline_record.json"]
