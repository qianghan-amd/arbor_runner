"""Records for every AgentX CI point of a model, built from the InferenceX srt recipe itself (arbor-continuous, 2026-12-03).

Usage:
  python scripts/records_from_recipe.py --recipe runs/continuous/infx-<sha8>/agentic.yaml --infx-commit <sha> \
      --golden runs/continuous/infx-<sha8>/<golden AL>.yaml --model muse_spark \
      --template 8=runs/drafts/<a TP8 CI draft>/draft.json --template 4=runs/drafts/<a TP4 CI draft>/draft.json \
      --point 8:6:c6_p90 --point 8:10:c10_p90 ... --out-dir runs/requests/continuous [--check <key>=<CI draft.json> ...]

Why: the CI conc-list has points no recent CI run measured (Muse Spark MI355X SGLang: TP8 c10, TP4 c28/c36/c40), so
run_from_ci.py cannot draft them. Each point's launch is the recipe's `base` merged with its `override_tp<TP>_c<C>`,
as srtctl applies it: server flags from roles.agg.args (ci_baseline.parse_srt_recipe), server env from roles.agg.env.
On top, what the CI harness adds (infx/srt_slurm/synthetic_acceptance.py): for an AgentX speculative throughput run,
SGLANG_SIMULATE_ACC_LEN = the golden acceptance length at the recipe's draft length, METHOD match-expected, TOKEN_MODE
real-draft-token. Everything else (model and draft revisions, corpus, image digest, the bench env of the KV mode) comes
from the template: a CI draft of the same TP. --check compares a built record with a CI run's own draft (flags and
server env must be equal), so the builder is proven on the points CI did measure.
"""
import argparse
import copy
import hashlib
import json
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
from arbor_ab import baseline, ci_baseline, config  # noqa: E402

SIMULATE = ("SGLANG_SIMULATE_ACC_LEN", "SGLANG_SIMULATE_ACC_METHOD", "SGLANG_SIMULATE_ACC_TOKEN_MODE")
# harness keys a record carries besides the recipe's own server env (CI drafts: after the recipe env and SIMULATE)
HARNESS_KEYS = ("MODEL_PREFIX", "FRAMEWORK", "IMAGE", "TP", "EP_SIZE", "PRECISION", "DP_ATTENTION", "KV_OFFLOADING",
                "SPEC_DECODING", "KV_OFFLOAD_BACKEND_METADATA", "KV_OFFLOAD_BACKEND", "TOTAL_CPU_DRAM_GB", "PP_SIZE",
                "DCP_SIZE", "PCP_SIZE", "HF_HUB_CACHE", "INFMAX_CONTAINER_WORKSPACE", "AIPERF_DATASET_MMAP_CACHE_DIR")


def merge(base, over):
    """srtctl's override: mappings merge key by key (a key keeps its place in base), anything else replaces."""
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        out[k] = merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else copy.deepcopy(v)
    return out


def point_recipe(recipe, tp, conc):
    key = f"override_tp{tp}_c{conc}"
    if key not in recipe:
        raise ValueError(f"recipe has no {key} (overrides: {sorted(k for k in recipe if k.startswith('override_'))})")
    return merge(recipe["base"], recipe[key])


def golden_al(golden, draft_tokens):
    """The golden AL for a DFlash verify block of `draft_tokens` (the current token plus draft_tokens - 1 drafts)."""
    curve = next(v for k, v in golden.items() if k != "collection" and isinstance(v, dict))
    return float(curve["thinking_on"][int(draft_tokens) - 1])


def build(recipe, tp, conc, key, template, golden, infx_commit, recipe_sha, model):
    cfg = point_recipe(recipe, tp, conc)
    parsed, env, _ = ci_baseline.parse_srt_recipe(yaml.safe_dump(cfg, sort_keys=False))
    if parsed["tp"] != tp:
        raise ValueError(f"tp{tp} c{conc}: the recipe serves TP {parsed['tp']}")
    args = cfg["roles"]["agg"]["args"]
    server_env = dict(env)
    if args.get("speculative-algorithm"):
        al = golden_al(golden, args["speculative-num-draft-tokens"])
        server_env.update(zip(SIMULATE, (f"{al:g}", "match-expected", "real-draft-token")))
    bench = (cfg.get("benchmark") or {}).get("env") or {}
    t_env = template["host"]["server_env"]
    if (bench.get("KV_OFFLOADING") or "none") != t_env.get("KV_OFFLOADING", "none"):
        raise ValueError(f"tp{tp} c{conc}: KV offloading {bench.get('KV_OFFLOADING')} but the template's is "
                         f"{t_env.get('KV_OFFLOADING')}: use a template of the same KV mode")
    for k in HARNESS_KEYS:
        if k in t_env:
            server_env[k] = t_env[k]
    server_env.update(TP=str(tp), EP_SIZE=str(args.get("expert-parallel-size", t_env.get("EP_SIZE"))))
    tgt = config.load_matrix()["models"][model]["targets"][key]
    if tgt["conc"] != conc or tgt["expected_host"]["tp"] != tp:
        raise ValueError(f"matrix {model}/{key} is conc {tgt['conc']} tp {tgt['expected_host']['tp']}, not c{conc} tp{tp}")
    kind = config.load_matrix()["target_kinds"][tgt["kind"]]
    r = copy.deepcopy(template)
    r["host"].update(server_flags=parsed["flags"], server_env=server_env, tp=tp,
                     ep=int(args.get("expert-parallel-size", r["host"].get("ep") or tp)), num_gpus=tp,
                     recipe_point=f"override_tp{tp}_c{conc}", recipe_sh=None)
    r["target"] = {"key": key, "conc": conc, **kind}
    r["launch"]["concurrency"] = conc
    r["launch"]["gpu_ids"] = ",".join(str(i) for i in range(tp))
    # user_custom (schemas/baseline.schema.json): no CI run measured this launch; ci_commit is the InferenceX whose
    # recipe it is, and whose AgentX client the runner fetches
    r["fingerprint"].update(ci_commit=infx_commit, ci_run_id=None, ci_commit_date=None, recipe_fingerprint=recipe_sha,
                            source_type="user_custom")
    r["provenance"] = {"_source": f"scripts/records_from_recipe.py: InferenceX {infx_commit[:10]} srt recipe "
                                  f"override_tp{tp}_c{conc} (sha256 {recipe_sha[:12]}); revisions, corpus, image digest and "
                                  f"harness env from the TP{tp} template {template.get('epoch_id')}"}
    for k in ("measured", "metrics"):
        r[k] = template_nulls(r.get(k))
    r["measured"]["bench_client_commit"] = infx_commit   # the AgentX client of the same InferenceX as the recipe
    r["ceiling"] = None
    r["epoch_id"] = baseline.derive_epoch_id(r)
    return r


def template_nulls(x):
    """The template's measured values, emptied: a built record has measured nothing yet."""
    if isinstance(x, dict):
        return {k: template_nulls(v) for k, v in x.items()}
    return None


def differences(built, ci):
    """What differs between a built record and a CI draft in what the launch uses: flags and server env."""
    out = []
    if built["host"]["server_flags"] != ci["host"]["server_flags"]:
        out.append(f"server_flags:\n  built {built['host']['server_flags']}\n  ci    {ci['host']['server_flags']}")
    b, c = built["host"]["server_env"], ci["host"]["server_env"]
    for k in sorted(set(b) | set(c)):
        if b.get(k) != c.get(k) and k != "TOTAL_CPU_DRAM_GB":
            out.append(f"server_env {k}: built {b.get(k)!r}, ci {c.get(k)!r}")
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--recipe", type=Path, required=True)
    ap.add_argument("--infx-commit", required=True)
    ap.add_argument("--golden", type=Path, required=True)
    ap.add_argument("--model", required=True)
    ap.add_argument("--template", action="append", required=True, help="TP=draft.json")
    ap.add_argument("--point", action="append", required=True, help="TP:CONC:matrix target key")
    ap.add_argument("--out-dir", type=Path, required=True)
    ap.add_argument("--check", action="append", default=[], help="target key=CI draft.json to compare with")
    a = ap.parse_args()
    raw = a.recipe.read_bytes()
    recipe, golden = yaml.safe_load(raw), yaml.safe_load(a.golden.read_text(encoding="utf-8"))
    sha = hashlib.sha256(raw).hexdigest()
    templates = {int(t.split("=", 1)[0]): json.loads(Path(t.split("=", 1)[1]).read_text(encoding="utf-8")) for t in a.template}
    checks = {c.split("=", 1)[0]: json.loads(Path(c.split("=", 1)[1]).read_text(encoding="utf-8")) for c in a.check}
    a.out_dir.mkdir(parents=True, exist_ok=True)
    bad = 0
    for p in a.point:
        tp, conc, key = p.split(":")
        r = build(recipe, int(tp), int(conc), key, templates[int(tp)], golden, a.infx_commit, sha, a.model)
        out = a.out_dir / f"{a.model}-{key}.record.json"
        out.write_text(json.dumps(r, indent=2) + "\n", encoding="utf-8", newline="\n")
        line = f"{key}: tp{tp} c{conc} -> {out}"
        if key in checks:
            d = differences(r, checks[key])
            bad += bool(d)
            line += " | vs CI draft: " + ("identical flags and server env" if not d else "DIFFERS\n  " + "\n  ".join(d))
        print(line)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
