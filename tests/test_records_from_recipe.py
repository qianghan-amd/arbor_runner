"""scripts/records_from_recipe.py: a CI point's launch from the srt recipe (base + override), plus the CI harness's
synthetic acceptance (arbor-continuous, 2026-12-03)."""
import copy
import json
import sys

import pytest

from arbor_ab import REPO_ROOT

sys.path.insert(0, str(REPO_ROOT / "scripts"))
import records_from_recipe as rfr  # noqa: E402

RECIPE = {
    "base": {"engine": "sglang", "frontend": {"type": "sglang"},
             "roles": {"agg": {"args": {"tensor-parallel-size": 8, "expert-parallel-size": 8, "served-model-name": "m",
                                        "page-size": 16, "max-running-requests": 128, "speculative-algorithm": "DFLASH",
                                        "speculative-num-draft-tokens": 8, "enable-metrics": True},
                               "env": {"SGLANG_USE_AITER": "1"}}}},
    "override_tp8_c6": {"roles": {"agg": {"args": {"max-running-requests": 1, "stream-interval": 50}}},
                        "benchmark": {"env": {"CONC": "6", "KV_OFFLOADING": "none"}}},
    "override_tp4_c58": {"roles": {"agg": {"args": {"tensor-parallel-size": 4, "expert-parallel-size": 4, "page-size": 128},
                                           "env": {"HSA_ENABLE_SCRATCH_ASYNC_RECLAIM": "0"}}},
                         "benchmark": {"env": {"CONC": "58", "KV_OFFLOADING": "dram"}}},
}
GOLDEN = {"muse": {"thinking_on": {6: 3.93, 7: 4.05}}, "collection": {}}


def template(kv="none", tp=8):
    t = json.loads((REPO_ROOT / "runs/requests/v1-musespark-c6p90-before.record.json").read_text(encoding="utf-8"))
    t["host"]["server_env"].update(KV_OFFLOADING=kv, TP=str(tp))
    return t


def test_override_merges_into_base_and_keeps_flag_order():
    cfg = rfr.point_recipe(RECIPE, 8, 6)
    args = cfg["roles"]["agg"]["args"]
    assert args["max-running-requests"] == 1 and args["page-size"] == 16 and list(args)[-1] == "stream-interval"
    assert RECIPE["base"]["roles"]["agg"]["args"]["max-running-requests"] == 128   # base untouched
    with pytest.raises(ValueError, match="no override_tp8_c10"):
        rfr.point_recipe(RECIPE, 8, 10)


def test_build_adds_the_golden_acceptance_and_the_templates_harness_env():
    r = rfr.build(RECIPE, 8, 6, "c6_p90", template(), GOLDEN, "f" * 40, "a" * 64, "muse_spark")
    assert r["host"]["server_flags"] == ("--tensor-parallel-size 8 --expert-parallel-size 8 --page-size 16 "
                                         "--max-running-requests 1 --speculative-algorithm DFLASH "
                                         "--speculative-num-draft-tokens 8 --enable-metrics --stream-interval 50")
    env = r["host"]["server_env"]
    assert (env["SGLANG_SIMULATE_ACC_LEN"], env["SGLANG_SIMULATE_ACC_METHOD"]) == ("4.05", "match-expected")
    assert env["SGLANG_USE_AITER"] == "1" and env["MODEL_PREFIX"] == "musespark" and env["TP"] == "8"
    assert r["fingerprint"]["source_type"] == "user_custom" and r["measured"]["bench_client_commit"] == "f" * 40
    assert r["target"]["key"] == "c6_p90" and r["launch"]["concurrency"] == 6 and r["metrics"]["e2e_norm_intvty"]["p90"] is None
    assert rfr.differences(r, copy.deepcopy(r)) == []
    other = copy.deepcopy(r)
    other["host"]["server_env"]["SGLANG_SIMULATE_ACC_LEN"] = "3.5"
    assert rfr.differences(r, other) == ["server_env SGLANG_SIMULATE_ACC_LEN: built '4.05', ci '3.5'"]


def test_build_refuses_a_template_of_another_kv_mode():
    with pytest.raises(ValueError, match="KV offloading dram but the template's is none"):
        rfr.build(RECIPE, 4, 58, "c58_tput", template("none", 4), GOLDEN, "f" * 40, "a" * 64, "muse_spark")
    r = rfr.build(RECIPE, 4, 58, "c58_tput", template("dram", 4), GOLDEN, "f" * 40, "a" * 64, "muse_spark")
    assert r["host"]["tp"] == 4 and r["launch"]["gpu_ids"] == "0,1,2,3" and "--page-size 128" in r["host"]["server_flags"]
    assert r["host"]["server_env"]["HSA_ENABLE_SCRATCH_ASYNC_RECLAIM"] == "0"
