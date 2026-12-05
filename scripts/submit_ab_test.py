"""Submit a PR test: request YAML -> run_id -> runs/<run_id>/ -> one job per cell -> exit (design.md sections 4-6).

Usage:
  python scripts/submit_ab_test.py --request runs/requests/<name>.yaml [--dry-run]
Request:
  commit: <Arbor commit SHA>             # identified by commit, not PR number (design.md section 4)
  mode: campaign                         # default. campaign = fetch + prepare + the Arbor campaign, no measurement;
                                         # full = before + campaign + after (3600 s AgentX each side; the A/B);
                                         # smoke = 600 s AgentX, no campaign; campaign_smoke = a short campaign
  gsm8k: true                            # optional, default false: GSM8K in the measured phases (else "skipped")
  campaign_minutes: 480                  # campaign modes (Arbor's time_budget_minutes; the runner stops Arbor then)
  exclude_nodes: [crsuse2-m2m-v3-177]    # optional: hosts not to use (e.g. left dirty by another user)
  site: meta64                           # optional: a local.yaml site (default: local.yaml default_site)
  backend_options: { qos: amd-burst-qos, account: amd-hyperloom }   # optional, backend-specific (slurm: partition/qos/account)
  targets:
    - { model: dsv41flash, target: c1_p90 }
    - { model: glm52, target: c1_p90, weights_path: /shared_nfs/<...>/snapshots/<rev> }   # optional, see README
    - { model: dsv41flash, target: c1_p90, record: runs/requests/x.record.json }   # optional: launch from this record
                                         # JSON (run_from_ci's draft, or one you wrote/edited), not the stored baseline
Where the jobs run is the execution backend's business (local.yaml `backend`, default crusoe_slurm; design.md 5.1).
Stateless: everything it decides is written to runs/<run_id>/run_config.json; it never waits for results.
--dry-run renders every file locally and touches no cluster. A cell that is not runnable (render.check_runnable)
refuses the whole submission, with the reasons.
"""
import argparse
import datetime as dt
import gzip
import hashlib
import json
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

import yaml

from arbor_ab import REPO_ROOT, backends, baseline, ci_baseline, config, render

RUNNER_FILES = ("runner.sh", "serve_cmd.py", "fetch.py", "merge_apply.py", "acceptance.py", "spec_decode.py")
SHELL_EXT = (".sh", ".bash", ".sbatch")


def is_shell(name, data):
    first = data.split(b"\n", 1)[0]
    return name.endswith(SHELL_EXT) or (first.startswith(b"#!") and first.rstrip(b"\r").endswith((b"sh", b"bash")))


def archive_crlf_files(tar_path):
    """(shell scripts with CRLF line ends, other text members with CRLF). Binary members are skipped.

    Upstream commits some files with CRLF (reference docs, a skill's .py, a package.json; verified 2026-11-19 against
    the blobs of f7abce97): they ship byte-exact as committed, and Python/JSON/YAML parsers accept CRLF. bash does not,
    so a shell script with CRLF refuses the submission.
    """
    bad, other = [], []
    with tarfile.open(tar_path) as t:
        for m in t.getmembers():
            if m.isfile() and m.size < 5_000_000:
                b = t.extractfile(m).read()
                if b"\r\n" in b and b"\0" not in b:
                    (bad if is_shell(m.name, b) else other).append(m.name)
    return bad, other


def arbor_archive(clone, commit, dest):
    """LF bytes whatever this machine's git settings (core.autocrlf=true on Windows would write CRLF)."""
    subprocess.run(["git", "-c", "core.autocrlf=false", "-c", "core.eol=lf", "-C", str(clone), "archive", "--format=tar",
                    "-o", str(dest), commit], check=True)
    bad, other = archive_crlf_files(dest)
    if bad:
        sys.exit(f"arbor.tar has CRLF shell scripts, e.g. {bad[:3]}: refusing to ship it")
    if other:
        print(f"note: {len(other)} non-script files are committed upstream with CRLF (shipped as committed), e.g. {other[0]}")
    return hashlib.sha256(dest.read_bytes()).hexdigest()


def write(p, text):
    p.write_text(text, encoding="utf-8", newline="\n")


def load_record_file(t):
    """(record, problems) for a target's `record:` (a launch record JSON, path relative to the repo or absolute).
    It must be schema-valid (schemas/baseline.schema.json) and name the target's model and target."""
    p = Path(t["record"])
    p = p if p.is_absolute() else REPO_ROOT / p
    if not p.is_file():
        return None, [f"record {t['record']}: no such file"]
    try:
        r = json.loads(p.read_text(encoding="utf-8"))
    except ValueError as e:
        return None, [f"record {t['record']}: not JSON ({e})"]
    why = [f"record {t['record']}: {e}" for e in baseline.validation_errors(r)]
    if not why and (r["model"], r["target"]["key"]) != (t["model"], t["target"]):
        why.append(f"record {t['record']} is for {r['model']}/{r['target']['key']}, the target says {t['model']}/{t['target']}")
    kv = None if why else ci_baseline.kv_env_problem(r["host"].get("server_env") or {}, strict=False)
    if kv:   # AgentX's aggregation would refuse it only after the whole benchmark
        why.append(f"record {t['record']}: host.server_env: {kv}")
    if not why and r["epoch_id"] != baseline.derive_epoch_id(r):   # a hand edit of the image or CI fields
        print(f"note: {t['record']}: epoch_id {r['epoch_id']} does not match its fingerprint; using "
              f"{baseline.derive_epoch_id(r)}")
        r["epoch_id"] = baseline.derive_epoch_id(r)
    return r, why


KEPT_FILES = ("kept_arbor_config.json", "outside.json", "run.json", "keeps.json", "manifest.json")


def kept_patch(d):
    """The kept tree's patch: tree.patch, or tree.patch.gz (the exporter compresses a patch over 1 MB; Muse Spark c16)."""
    return next((d / f for f in ("tree.patch", "tree.patch.gz") if (d / f).is_file()), None)


def manifest_files(d):
    """Every file the folder's manifests list (manifest.json, then the --complete additions manifest.<n>.json)."""
    files = {}
    for m in sorted(d.glob("manifest*.json")):
        files.update(json.loads(m.read_text(encoding="utf-8")).get("files") or {})
    return files


def kept_tree_problems(kept, record, mode):
    """Why a target's kept_tree (a folder of branch kept-trees, scripts/export_kept_tree.py) cannot be measured."""
    if mode not in ("after", "accept", "probe"):
        return [f"kept_tree is for mode after, accept or probe, not {mode}"]
    if not kept and mode in ("accept", "probe"):
        return []                            # mode accept without a kept tree: the pristine recipe
    if not kept:
        return ["mode after needs the target's kept_tree (a kept-tree/<run>/<cell> folder of branch kept-trees)"]
    d = Path(kept)
    miss = [f for f in ("kept_arbor_config.json", "run.json") if not (d / f).is_file()]
    if not kept_patch(d):
        miss.insert(0, "tree.patch")
    if miss:
        return [f"kept_tree {d}: missing {miss}"]
    run = json.loads((d / "run.json").read_text(encoding="utf-8"))
    why = []
    p = kept_patch(d)   # the manifest's sha256 (scripts/export_kept_tree.py) guards a truncated or edited patch
    want = ((manifest_files(d).get(p.name)) or {}).get("sha256")
    if want and hashlib.sha256(p.read_bytes()).hexdigest() != want:
        why.append(f"kept_tree {d}: {p.name} does not match its manifest sha256")
    digest = (record.get("fingerprint") or {}).get("image_digest")
    if run.get("image_digest") and digest and run["image_digest"] != digest:
        why.append(f"kept_tree {d}: its campaign ran image {run['image_digest'][:19]}, this record serves {digest[:19]}: "
                   "the patch applies to the campaign's image")
    keeps = json.loads((d / "keeps.json").read_text(encoding="utf-8")) if (d / "keeps.json").is_file() else {}
    if ((keeps.get("kept") or {}).get("trees")):
        # other editable trees (aiter, ...): their KEEP diffs come in trees/ (runner.sh save_trees, 2026-12-03); an older
        # export has none (Muse Spark c1 24 h: its aiter edits were never saved)
        if not (d / "trees" / "trees.json").is_file():
            why.append(f"kept_tree {d}: KEEPs in other editable trees {sorted(keeps['kept']['trees'])}, and no "
                       "trees/trees.json: their edits were not saved, the kept tree cannot be rebuilt")
        else:
            miss = [r["patch"] for r in kept_trees(d) if not tree_patch(d, r)]
            if miss:
                why.append(f"kept_tree {d}: trees/trees.json lists {miss}, not in trees/")
    return why


def kept_list(t):
    """A target's kept trees: `kept_tree` is one folder, or a list (the first applied in full, the rest merged on it)."""
    k = t.get("kept_tree")
    return [] if not k else [k] if isinstance(k, str) else list(k)


def stage_kept(src, dst):
    """One kept tree into the cell: its small files, tree.patch and the other trees' patches unpacked."""
    src = Path(src)
    dst.mkdir(parents=True)
    for f in KEPT_FILES + ("record.json",):
        if (src / f).exists():
            shutil.copyfile(src / f, dst / f)
    p = kept_patch(src)
    (dst / "tree.patch").write_bytes(gzip.decompress(p.read_bytes()) if p.suffix == ".gz" else p.read_bytes())
    rows = kept_trees(src)
    if rows:
        (dst / "trees").mkdir()
        shutil.copyfile(src / "trees" / "trees.json", dst / "trees" / "trees.json")
        for row in rows:
            s = tree_patch(src, row)
            (dst / "trees" / row["patch"]).write_bytes(gzip.decompress(s.read_bytes()) if s.suffix == ".gz" else s.read_bytes())


# device and per-run keys that are never a kept switch
NOT_SWITCHES = {"HIP_VISIBLE_DEVICES", "ROCR_VISIBLE_DEVICES", "CUDA_VISIBLE_DEVICES", "GPU_COUNT", "DURATION"}


def record_launch(record, trees, skip=()):
    """kept_launch: record (arbor-continuous, 2026-12-03): a point other than the campaign's runs its own CI launch
    (flags and env of the record), plus the env switches the kept trees' launches added over their campaign's own
    record (a kept code path that an env key turns on, e.g. SGLANG_AMD_MONO_MUSE_DEFER_K1). A tuned value of a key the
    campaign's record already had stays with that campaign's point. Needs each tree's record.json (export_kept_tree.py).
    skip (the target's kept_env_skip): added keys that are a tuning, not a switch, and stay at the campaign's point. The
    record does not hold the image's own env: Muse Spark c6 cycle 1 kept ROCM_QUICK_REDUCE_QUANTIZATION=NONE over the
    image's INT8, which looks like an added key (2026-12-04)."""
    base = json.loads((Path(trees[0]) / "kept_arbor_config.json").read_text(encoding="utf-8"))
    env = {k: str(v) for k, v in (record["host"].get("server_env") or {}).items()}
    added = {}
    for d in trees:
        rec_p = Path(d) / "record.json"
        if not rec_p.is_file():
            sys.exit(f"kept_launch record: {d} has no record.json (the campaign's own record): its switches are unknown")
        own = (json.loads(rec_p.read_text(encoding="utf-8"))["host"].get("server_env") or {})
        kept_env = json.loads((Path(d) / "kept_arbor_config.json").read_text(encoding="utf-8")).get("server_env") or {}
        added.update({k: str(v) for k, v in kept_env.items() if k not in own and k not in NOT_SWITCHES})
    skipped = sorted(k for k in added if k in skip)
    added = {k: v for k, v in added.items() if k not in skip}
    return {**base, "server_flags": record["host"].get("server_flags") or "", "server_env": {**env, **added},
            "_kept_launch": {"from": "record", "record": record.get("epoch_id"), "switches_added": sorted(added),
                             "skipped": skipped}}


def kept_trees(d):
    """The other editable trees that moved: trees/trees.json rows with a patch."""
    p = Path(d) / "trees" / "trees.json"
    return [r for r in json.loads(p.read_text(encoding="utf-8"))["trees"] if r.get("patch")] if p.is_file() else []


def tree_patch(d, row):
    return next((Path(d) / "trees" / f for f in (row["patch"], row["patch"] + ".gz") if (Path(d) / "trees" / f).is_file()),
                None)


def submit(req, request_file, backend, clone, gateway_needed=True, dry_run=False, now=None, records=None, stage_only=False):
    """Render runs/<run_id>/ and (unless dry_run) start one job per cell through `backend`. Returns run_config."""
    mode = req.get("mode", "campaign")   # default: campaign only (user decision 2026-11-20)
    # GSM8K is off unless the request asks for it (user decision 2026-11-20); `skip_gsm8k: true` (older requests) still wins
    skip_gsm8k = not req.get("gsm8k", False) or bool(req.get("skip_gsm8k"))
    if mode not in render.MODES:
        sys.exit(f"mode must be one of {render.MODES}")
    gsm8k_tool = req.get("gsm8k_tool")   # another GSM8K tool than the record's; mode accept: infx_eval (the CI's eval)
    if gsm8k_tool not in (None, "sglang_few_shot", "infx_lm_eval", "infx_eval"):
        sys.exit(f"gsm8k_tool: sglang_few_shot, infx_lm_eval or infx_eval, not {gsm8k_tool!r}")
    resume, resume_time = req.get("resume", "any"), req.get("resume_time", "wall")
    if resume not in ("any", "same_node", "never") or resume_time not in ("wall", "budget"):
        sys.exit(f"resume: any | same_node | never (got {resume!r}); resume_time: wall | budget (got {resume_time!r})")
    if mode == "accept" and skip_gsm8k:
        sys.exit("mode accept is GSM8K with real acceptance: it needs `gsm8k: true`")
    if render.check_objective(req.get("objective")):
        sys.exit(render.check_objective(req.get("objective")))
    bench = req.get("bench")
    if bench is not None and (not isinstance(bench, dict) or set(bench) - {"concurrencies", "duration_s", "restart_each"}
                              or not (isinstance(bench.get("duration_s", 600), int) and bench.get("duration_s", 600) > 0)
                              or not all(isinstance(c, int) and c > 0 for c in bench.get("concurrencies") or [])
                              or not isinstance(bench.get("restart_each", False), bool)):
        sys.exit("bench: {concurrencies: [N, ...], duration_s: S, restart_each: true|false} "
                 "(all optional; positive integers)")
    probe = req.get("probe")
    if mode == "probe" and not (isinstance(probe, dict) and set(probe) <= {"boots", "prompts"} and probe.get("prompts")
                                and isinstance(probe.get("boots", 4), int) and 2 <= probe.get("boots", 4) <= 12
                                and Path(probe["prompts"]).is_file()):
        sys.exit("mode probe needs probe: {prompts: <a session's short_prompts/prompts.json>, boots: 2..12 (default 4)}")
    max_attempts = req.get("max_attempts", 3)
    if not (isinstance(max_attempts, int) and not isinstance(max_attempts, bool) and 1 <= max_attempts <= 20):
        sys.exit(f"max_attempts: an integer 1..20 (attempts of a cell in all), got {max_attempts!r}")
    minutes = int(req.get("campaign_minutes", 1440)) if mode in render.CAMPAIGN_MODES else 0
    try:
        commit = subprocess.run(["git", "-C", str(clone), "rev-parse", "--verify", f"{req['commit']}^{{commit}}"],
                                capture_output=True, text=True, check=True).stdout.strip()
    except subprocess.CalledProcessError:
        sys.exit(f"commit {req['commit']} not found in {clone} (git fetch it first)")
    site = backend.site()
    if mode in render.CAMPAIGN_MODES and gateway_needed and not site.get("gateway_env"):
        sys.exit("full mode needs local.yaml arbor.gateway_env (the LLM gateway for Arbor's agents; setup_remote.py)")

    given, records, refusals = records, [], []   # records: measure these (e.g. a make_baseline.py draft), not the stored ones
    for i, t in enumerate(req["targets"]):
        why = []
        if given:
            r = given[i]
        elif t.get("record"):
            # a launch record JSON instead of the stored baseline (run_from_ci's draft, or one a person wrote or edited)
            r, why = load_record_file(t)
        else:
            r = baseline.load_latest(t["model"], t["target"])
        why = why or (["no baseline record"] if r is None else render.check_runnable(r))
        if t.get("weights_path") and not str(t["weights_path"]).startswith("/"):
            why.append(f"weights_path {t['weights_path']!r} must be an absolute path on the node")
        if r is not None and (t.get("kept_tree") or mode in ("after", "accept", "probe")):
            for k in kept_list(t) or [None]:
                why += kept_tree_problems(k, r, mode)
            if t.get("kept_launch", "own") not in ("own", "record"):
                why.append(f"kept_launch: own (the first kept tree's launch) or record, not {t['kept_launch']!r}")
            skip = t.get("kept_env_skip")
            if skip is not None and (t.get("kept_launch", "own") != "record" or not isinstance(skip, list)
                                     or not all(isinstance(k, str) for k in skip)):
                why.append("kept_env_skip: a list of env keys, with kept_launch: record only")
            roots = {json.loads((Path(k) / "run.json").read_text(encoding="utf-8")).get("base_commit")
                     for k in kept_list(t) if (Path(k) / "run.json").is_file()}
            if len(roots) > 1:
                why.append(f"kept trees from different roots {sorted(map(str, roots))}: they cannot be merged")
        if why:
            refusals.append(f"{t['model']}/{t['target']}: " + "; ".join(why))
        records.append(r)
    if refusals:
        sys.exit("not submitted, cells not runnable:\n  " + "\n  ".join(refusals))
    if not skip_gsm8k and not dry_run:
        # the runner's GSM8K needs benchmarks/benchmark_lib.sh; the newer infx layout lacks it (meta64 153110,
        # 2026-11-26: refused in prepare after a 6-min fetch). Checked on the cluster's InferenceX clone, before submit.
        # Only the infx_lm_eval tool sources it; sglang_few_shot runs in the image (Muse Spark v1 c6, 2026-12-02: a
        # sglang_few_shot cell was refused here for nothing)
        shas = sorted({r["measured"]["bench_client_commit"] for r in records if r["measured"].get("bench_client_commit")
                       and (gsm8k_tool or ("infx_eval" if mode == "accept" else None)
                            or ((r.get("launch") or {}).get("gsm8k") or {}).get("tool")) == "infx_lm_eval"})
        got = backend.ensure_bench_commits(shas) if shas else {}
        no_lib = [s[:10] for s in shas if (got.get(s) or {}).get("benchmark_lib") is False]
        if no_lib:
            sys.exit(f"gsm8k: InferenceX {', '.join(no_lib)} (the bench client of a cell whose GSM8K is infx_lm_eval) has "
                     "the newer infx layout without benchmarks/benchmark_lib.sh, which that GSM8K needs: drop `gsm8k: true`")

    run_id =f"{(now or dt.datetime.now(dt.timezone.utc)):%Y%m%d-%H%M%S}_{commit[:8]}_{Path(request_file).stem}"
    run_dir, remote_run = REPO_ROOT / "runs" / run_id, backend.run_dir(run_id)
    tmp = Path(tempfile.mkdtemp(prefix="arbor-ab-"))
    tar = tmp / "arbor.tar"
    tar_sha = arbor_archive(clone, commit, tar)

    cells = []
    for t, r in zip(req["targets"], records):
        cell = render.cell_name(r["model"], r["target"]["key"])
        cdir, rcdir = run_dir / cell, f"{remote_run}/{cell}"
        cdir.mkdir(parents=True)
        container = render.container_name(run_id, r["model"], r["target"]["key"])
        env = render.cell_env(r, run_id, commit, mode, rcdir, container, minutes, site, f"{remote_run}/arbor.tar", tar_sha,
                              weights_path=t.get("weights_path"), skip_gsm8k=skip_gsm8k,
                              arbor_launcher=not req.get("arbor_standalone"), objective=req.get("objective"),
                              bench=bench, max_attempts=max_attempts, gsm8k_tool=gsm8k_tool,
                              probe_boots=(probe or {}).get("boots", 4),
                              resume=resume, resume_time=resume_time)
        write(cdir / "cell.env", render.env_file(env))
        if t.get("kept_tree"):   # staged with the cell: runner.sh apply_kept (prepare) applies it in the container
            trees = kept_list(t)
            stage_kept(trees[0], cdir / "kept")
            for i, extra in enumerate(trees[1:], 1):   # merged on top of the first, file by file (merge_apply.py)
                stage_kept(extra, cdir / "kept" / "extra" / str(i))
            if t.get("kept_launch", "own") == "record":
                write(cdir / "kept" / "kept_arbor_config.json", json.dumps(record_launch(r, trees, t.get("kept_env_skip") or ()), indent=2) + "\n")
        # the exact record this cell runs from (a stored baseline, or a CI draft not stored anywhere): the report reads it
        write(cdir / "baseline_record.json", json.dumps(r, indent=2) + "\n")
        write(cdir / "arbor_config.json", json.dumps(render.arbor_config(r, run_id, commit, rcdir, container, minutes,
                                                                            objective=req.get("objective"),
                                                                            goal=req.get("goal"),
                                                                            agent_model=req.get("agent_model")),
                                     indent=2) + "\n")
        wall = render.job_minutes(mode, minutes, r, bench, probe_boots=(probe or {}).get("boots", 4))
        if mode == "probe":   # the same prompt ids in every boot (runner.sh probe_boots)
            (cdir / "probe").mkdir(parents=True, exist_ok=True)
            shutil.copyfile(probe["prompts"], cdir / "probe" / "prompts.json")
        jname, jtext = backend.job_script(rcdir, f"ab-{cell}"[:40], wall, exclude=tuple(req.get("exclude_nodes") or ()),
                                          options=req.get("backend_options"))
        write(cdir / jname, jtext)
        for f in RUNNER_FILES:
            shutil.copyfile(REPO_ROOT / "scripts" / "runner" / f, cdir / f)
        cells.append({"model": r["model"], "target": r["target"]["key"], "epoch_id": r["epoch_id"], "cell": cell,
                      "remote_dir": rcdir, "container": container, "job_minutes": wall, "job_id": None,
                      "weights_path": t.get("weights_path"), "backend_options": req.get("backend_options")})

    run_config = {"schema_version": 1, "run_id": run_id, "created_at": dt.datetime.now(dt.timezone.utc).isoformat(),
                  "request": req, "request_file": Path(request_file).as_posix(), "commit": commit, "arbor_repo": "AMD-AGI/Arbor",
                  "arbor_tar_sha256": tar_sha, "mode": mode, "campaign_minutes": minutes, "backend": backend.name,
                  "remote_run_dir": remote_run, "site": {k: v for k, v in site.items() if k != "gateway_env"},
                  "gateway_configured": bool(site.get("gateway_env")), "reference": req.get("reference"),
                  "exclude_nodes": list(req.get("exclude_nodes") or []), "backend_options": req.get("backend_options"),
                  "skip_gsm8k": skip_gsm8k, "ci_run": req.get("ci_run"),
                  "objective": req.get("objective"), "goal": req.get("goal"), "agent_model": req.get("agent_model"), "resume": resume, "resume_time": resume_time,
                  "bench": bench,
                  "site_name": getattr(backend, "site_name", None), "gpu_type": getattr(backend, "gpu_type", None),
                  "cells": cells, "submitted": False}
    rc_path = run_dir / "run_config.json"
    write(rc_path, json.dumps(run_config, indent=2) + "\n")
    print(f"run {run_id}: {len(cells)} cell(s), mode {mode}, Arbor {commit[:12]} (tar sha256 {tar_sha[:12]}), "
          f"backend {backend.name}, local {run_dir}")
    if dry_run:
        shutil.rmtree(tmp)
        print("dry run: nothing sent")
        return run_config

    backend.stage(run_id, run_dir, cells, [tar])
    shutil.rmtree(tmp)
    if stage_only:
        # --stage-only: everything is on the cluster, no job yet; a cluster-side watcher submits it later
        # (backends/slurm_watch.sh, items line "<remote dir> queued 0"; offline window 2026-11-30)
        for c in cells:
            c["job_id"] = None
        run_config["staged_only"] = True
        write(rc_path, json.dumps(run_config, indent=2) + "\n")
        print("staged, not submitted; queue with: " + "; ".join(f"{c['remote_dir']} queued 0" for c in cells))
        return run_config
    ids, err = backend.submit(cells)
    for c, j in zip(cells, ids):
        c["job_id"] = j
    run_config["submitted"] = all(ids)
    run_config["submit_stderr"] = err
    write(rc_path, json.dumps(run_config, indent=2) + "\n")
    print(f"submitted: {[(c['cell'], c['job_id']) for c in cells]}" if run_config["submitted"] else f"submit failed: {err}")
    return run_config


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--request", type=Path, required=True)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--stage-only", action="store_true", help="copy the run to the cluster, submit nothing (a watcher does)")
    ap.add_argument("--site", help="local.yaml site (default: the request's `site`, else local.yaml default_site)")
    args = ap.parse_args()
    local = config.load_local()
    req = yaml.safe_load(args.request.read_text(encoding="utf-8"))
    backend = backends.for_site(local, args.site or req.get("site"))
    rc = submit(req, args.request, backend, (REPO_ROOT / local["arbor"]["clone"]).resolve(), dry_run=args.dry_run,
                stage_only=args.stage_only)
    return 0 if args.dry_run or args.stage_only or rc["submitted"] else 1


if __name__ == "__main__":
    sys.exit(main())
