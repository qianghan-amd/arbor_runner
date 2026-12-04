"""Save a campaign's KEPT TREE into arbor-ci, branch `kept-trees`, folder kept-tree/<run-id>/<cell>/ (Qiang, 2026-12-01).

Not the source tree: what rebuilds it. Arbor writes all of it to shared storage on every KEEP (arbor/checkpoints.py),
so it survives the container, a preemption or a deadline:
- tree.patch: the whole served tree's cumulative diff against the campaign's root commit (`git apply` on the image's
  tree at that commit); history.bundle: the workspace history root..kept HEAD (the KEEP commits), when small enough
- kept_arbor_config.json: the kept launch (server_flags, server_env); outside.json: edits outside the served tree
- checkpoint.json: Arbor's fingerprint, bars (baseline, best), history refs; keeps.json: the KEEPs
- run.json: run, cell, mode, Arbor commit, CI run, record epoch, image + digest, node, times
- results.json: before/after AgentX numbers, GSM8K, the campaign's exit (what exists)
- README.md: how to rebuild; manifest.json: every file with sha256 and size, and what was dropped and why

Filters: patch sections of profiler output or binaries are dropped (a round-1 c16 kept tree once held 324 MB of
.rocprofv3 traces); a file over MAX_FILE is dropped, the run over MAX_RUN stops adding; credential-shaped strings are
replaced. The branch is append-only: a run folder that exists is never rewritten; pushes retry, never force.

Usage: python scripts/export_kept_tree.py --run-dir runs/<run_id> [--no-push] [--worktree DIR]
"""
import argparse
import base64
import datetime as dt
import hashlib
import json
import re
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from arbor_ab import REPO_ROOT, backends, config, remote  # noqa: E402

BRANCH = "kept-trees"
TEAM = "git@github.com:AMD-BRAIN-Internal/arbor-ci.git"
MAX_FILE = 2 * 1024 * 1024
MAX_RUN = 20 * 1024 * 1024
MAX_TRANSFER = 64 * 1024 * 1024    # a patch's size on the wire (gzip), before the filter
GZ_OVER = 1024 * 1024              # a patch bigger than this is saved as <name>.gz
PROFILER_OR_BINARY = re.compile(r"\.(rocprofv3|pftrace|perfetto|rpd|db|sqlite3?|csv\.gz|pb|bin|so|o|a|pt|pth|safetensors|"
                                r"npz|npy|pkl|whl|tar|tgz|gz|zip|png|jpg|pdf)$|(^|/)(rocprof|profiles?|traces?)/", re.I)
SECRETS = [re.compile(p) for p in (
    r"sk-ant-[A-Za-z0-9_\-]{20,}", r"sk-[A-Za-z0-9]{32,}", r"gh[pousr]_[A-Za-z0-9]{30,}", r"github_pat_[A-Za-z0-9_]{40,}",
    r"AKIA[0-9A-Z]{16}", r"hf_[A-Za-z0-9]{30,}", r"xox[baprs]-[A-Za-z0-9\-]{10,}",
    # key = "value": quoted values only. Unquoted, it took code for a credential and broke Muse Spark c16's patch
    # (`token = _bucket_token(bucket)`, `req_to_token = self.req_to_token_pool...`, 2026-12-02)
    # A lowercase snake_case name or module path is not a credential: `"rmsnorm_scale_shift_per_token":
    # "norm.rmsnorm_scale_shift_triton"` was redacted on a context line of Muse Spark c6 cycle 1's patch, which then
    # would not apply (2026-12-04). A random 16+ character key is lowercase letters and _ . only with odds about 1e-6.
    r"(?i)((?:api[_-]?key|subscription[_-]?key|token|secret|password|passwd|authorization)[\"']?\s*[:=]\s*[\"'])"
    r"(?!dummy|<REDACTED>)(?-i:(?![a-z]*[_.][a-z_.]*[\"']))[A-Za-z0-9+/_\-.]{16,}(?=[\"'])")]

# runs on the login node: reads the cell's latest Arbor checkpoint and result files; prints one JSON document
COLLECT = r'''
import base64, glob, gzip, json, os, re, zlib
d = PAYLOAD["cell_dir"]; S = f"{d}/sessions/full"; cap = PAYLOAD["max_file"]; wire = PAYLOAD["max_transfer"]
out = {"files": {}, "gz": [], "sizes": {}, "skipped": {}, "errors": []}
def put(name, data):
    # patches are filtered and capped at home (a raw cap here dropped Muse Spark c16's 2.6 MB tree.patch, 2026-12-02);
    # the rest is capped here; big files travel gzip-compressed
    out["sizes"][name] = len(data)
    limit = wire if name.endswith(".patch") else cap
    if len(data) > limit:
        out["skipped"][name] = f"{len(data)} bytes > {limit}"
    elif len(data) > 256 * 1024:
        out["files"][name] = base64.b64encode(gzip.compress(data)).decode(); out["gz"].append(name)
    else:
        out["files"][name] = base64.b64encode(data).decode()
def read(p):
    with open(p, "rb") as f:
        return f.read()
def obj(sha):
    raw = read(f"{S}/checkpoints/objects/{sha}")
    try:
        return zlib.decompress(raw)
    except zlib.error:
        return raw
try:
    n = read(f"{S}/checkpoints/LATEST").decode().strip()
    cp = json.loads(read(f"{S}/checkpoints/{n}.json"))
    # a pass whose container was gone saves no tree (Muse Spark c6 cycle 1, 2026-12-04: 0018-0020 had tree None, the
    # 7 KEEPs were in 0017): take the newest checkpoint that captured one
    if not (cp.get("tree") or {}).get("files"):
        for p in sorted(glob.glob(f"{S}/checkpoints/[0-9]*.json"), reverse=True):
            c = json.loads(read(p))
            if (c.get("tree") or {}).get("files"):
                out["errors"].append(f"checkpoint {n} (LATEST) captured no tree; used {os.path.basename(p)[:-5]}")
                cp = c
                break
    out["checkpoint"] = {k: cp.get(k) for k in ("id", "at", "arbor", "bars", "fingerprint", "iteration", "iter_max", "history")}
    for name, sha in ((cp.get("tree") or {}).get("files") or {}).items():
        put("tree/" + name, obj(sha))
    for name, sha in ((cp.get("history") or {}).get("files") or {}).items():
        put("history/" + name, obj(sha))
except Exception as e:
    out["errors"].append(f"checkpoint: {type(e).__name__}: {e}")
for rel in ("sessions/full/kept.json", "sessions/full/exit.json", "sessions/full/objective.json", "campaign_exit.json",
            "baseline_record.json", "arbor_config.json", "state",
            "before/phase.json", "before/agg.json", "before/launch.json", "after/phase.json", "after/agg.json",
            "after/launch.json", "before/gsm8k.log", "after/gsm8k.log"):
    p = f"{d}/{rel}"
    if os.path.isfile(p):
        put("cell/" + rel, read(p))
for p in sorted(glob.glob(f"{d}/kept_trees/*")):   # runner.sh save_trees: the other editable trees' KEEP diffs
    put("cell/kept_trees/" + os.path.basename(p), read(p))
rl = f"{d}/logs/runner.log"   # the node names only (the log itself can be large)
out["nodes"] = sorted(set(re.findall(r"start on (\S+) job=", read(rl).decode(errors="replace")))) if os.path.isfile(rl) else []
led = f"{S}/ledger.jsonl"
if os.path.isfile(led):
    rows = [json.loads(l) for l in read(led).decode(errors="replace").splitlines() if l.strip()]
    out["ledger_keeps"] = [r for r in rows if str(r.get("type", "")).upper() in ("KEEP", "REVERT")]
print(json.dumps(out))
'''


def scrub(text):
    """Credential-shaped strings replaced; returns (text, count)."""
    n = 0
    for rx in SECRETS:
        def sub(m):
            nonlocal n
            n += 1
            return (m.group(1) if m.re.groups else "") + "<REDACTED>"
        text = rx.sub(sub, text)
    return text, n


def filter_patch(patch):
    """Drop sections of profiler output and binaries; returns (patch, dropped paths)."""
    parts = re.split(r"(?m)^(?=diff --git )", patch)
    keep, dropped = [], []
    for part in parts:
        m = re.match(r"diff --git a/(\S+) b/(\S+)", part)
        if m and (PROFILER_OR_BINARY.search(m.group(2)) or "GIT binary patch" in part or "Binary files " in part):
            dropped.append(m.group(2))
            continue
        keep.append(part)
    return "".join(keep), dropped


def build(run_dir, cell, got, rc):
    """The files of kept-tree/<run>/<cell>/ (name -> bytes) and the manifest's notes."""
    files, notes = {}, {"dropped": dict(got.get("skipped") or {}), "redacted": {}, "patch_sections_dropped": []}
    import gzip
    raw = {k: base64.b64decode(v) for k, v in (got.get("files") or {}).items()}
    raw = {k: gzip.decompress(v) if k in (got.get("gz") or []) else v for k, v in raw.items()}

    def text(name, data):
        t, n = scrub(data.decode("utf-8", errors="replace"))
        if n:
            notes["redacted"][name] = n
        return t.encode("utf-8")

    if "tree/tree.patch" in raw:
        p, dropped = filter_patch(raw["tree/tree.patch"].decode("utf-8", errors="replace"))
        notes["patch_sections_dropped"] = dropped
        files["tree.patch"] = text("tree.patch", p.encode())
    if raw.get("tree/scratch.patch"):
        p, dropped = filter_patch(raw["tree/scratch.patch"].decode("utf-8", errors="replace"))
        files["scratch.patch"] = text("scratch.patch", p.encode())
        notes["patch_sections_dropped"] += [f"scratch:{x}" for x in dropped]
    for src, dst in (("tree/config.json", "kept_arbor_config.json"), ("tree/outside.json", "outside.json")):
        if src in raw:
            files[dst] = text(dst, raw[src])
    # the other editable trees (runner.sh save_trees, 2026-12-03): trees/trees.json says which path each patch is for
    for k in sorted(raw):
        if k.startswith("cell/kept_trees/"):
            name = "trees/" + k.rsplit("/", 1)[1]
            if name.endswith(".patch"):
                p, dropped = filter_patch(raw[k].decode("utf-8", errors="replace"))
                notes["patch_sections_dropped"] += [f"{name}:{x}" for x in dropped]
                files[name] = text(name, p.encode())
            else:
                files[name] = raw[k]
    if "history/history.bundle" in raw:
        files["history.bundle"] = raw["history/history.bundle"]     # git's own format; the KEEP commits
    cp = got.get("checkpoint") or {}
    files["checkpoint.json"] = (json.dumps(cp, indent=2) + "\n").encode()
    kept = json.loads(raw["cell/sessions/full/kept.json"]) if "cell/sessions/full/kept.json" in raw else None
    ex = json.loads(raw["cell/campaign_exit.json"]) if "cell/campaign_exit.json" in raw else (
        json.loads(raw["cell/sessions/full/exit.json"]) if "cell/sessions/full/exit.json" in raw else None)
    if ex is not None and ex.get("keeps") == 0:
        # nothing kept: the kept tree is the image's own tree with the record's launch. The checkpoint's patch and
        # config are then a state Arbor did NOT keep (Muse Spark v1 c6, 2026-12-02: iteration 4's probe), never saved
        for n in ("tree.patch", "scratch.patch", "history.bundle", "kept_arbor_config.json", "outside.json"):
            files.pop(n, None)
        for n in [n for n in files if n.startswith("trees/")]:
            files.pop(n)
        notes["no_keeps"] = ("the campaign kept nothing (keeps 0): the kept tree is the image's tree with the record's "
                             "launch; the checkpoint's patch/config are a not-kept state and are not saved")
    files["keeps.json"] = (json.dumps({"kept": kept, "keeps": (ex or {}).get("keeps"), "bars": cp.get("bars"),
                                       "ledger": got.get("ledger_keeps") or []}, indent=2) + "\n").encode()
    rec = json.loads(raw["cell/baseline_record.json"]) if "cell/baseline_record.json" in raw else {}
    if rec:   # the campaign's own launch: submit's kept_launch record tells the switches the kept launch added to it
        files["record.json"] = text("record.json", raw["cell/baseline_record.json"])
    nodes = got.get("nodes") or []
    fp = rec.get("fingerprint") or {}
    run = {"run_id": rc["run_id"], "cell": cell, "mode": rc.get("mode"), "arbor_commit": rc.get("commit"),
           "arbor_repo": rc.get("arbor_repo"), "ci_run": rc.get("ci_run"), "record_epoch": rec.get("epoch_id"),
           "image": fp.get("image"), "image_digest": fp.get("image_digest"), "model": rec.get("model"),
           "target": (rec.get("target") or {}).get("key"), "nodes": nodes, "campaign_minutes": rc.get("campaign_minutes"),
           "base_commit": (cp.get("history") or {}).get("root"), "kept_head": (cp.get("history") or {}).get("head"),
           "root_tree": (cp.get("fingerprint") or {}).get("root_tree"), "exported_at": dt.datetime.now(dt.timezone.utc)
           .strftime("%Y-%m-%dT%H:%M:%SZ")}
    files["run.json"] = (json.dumps(run, indent=2) + "\n").encode()
    res = {"campaign_exit": ex}
    for ph in ("before", "after"):
        if f"cell/{ph}/agg.json" in raw:
            res[ph] = {"agg": json.loads(raw[f"cell/{ph}/agg.json"]),
                       "phase": json.loads(raw[f"cell/{ph}/phase.json"]) if f"cell/{ph}/phase.json" in raw else None}
        if f"cell/{ph}/gsm8k.log" in raw:
            res.setdefault(ph, {})["gsm8k_tail"] = raw[f"cell/{ph}/gsm8k.log"].decode("utf-8", "replace")[-3000:]
    files["results.json"] = text("results.json", (json.dumps(res, indent=2) + "\n").encode())
    if got.get("errors"):
        notes["collect_errors"] = got["errors"]
    files["README.md"] = readme(run, cp, notes, "history.bundle" in files).encode()
    for name in ["tree.patch", "scratch.patch"] + [n for n in files if n.startswith("trees/") and n.endswith(".patch")]:
        # a big text patch is kept, compressed (git apply <(gunzip -c ...))
        if name in files and len(files[name]) > GZ_OVER:
            files[name + ".gz"] = gzip.compress(files.pop(name), mtime=0)
            notes.setdefault("compressed", []).append(name + ".gz")
    total, out = 0, {}
    # tree.patch first, then the other trees' patches: they are the kept tree
    for name in sorted(files, key=lambda n: (not n.startswith("tree.patch"), not n.startswith("trees/"), n)):
        data = files[name]
        # the kept tree's own patches are capped by the run cap only: the per-file cap dropped Muse Spark c6 cycle 1's
        # tree.patch.gz (2.6 MB: the diff from the shallow root 9578cb1 carries the image's own delta, 2026-12-04)
        if len(data) > MAX_FILE and not (name.startswith("tree.patch") or name.startswith("trees/")):
            notes["dropped"][name] = f"{len(data)} bytes > {MAX_FILE}"
            continue
        if total + len(data) > MAX_RUN:
            notes["dropped"][name] = f"run cap {MAX_RUN} reached"
            continue
        out[name] = data
        total += len(data)
    manifest = {"run": run, "files": {n: {"sha256": hashlib.sha256(d).hexdigest(), "bytes": len(d)} for n, d in out.items()},
                "notes": notes, "caps": {"file": MAX_FILE, "run": MAX_RUN}}
    out["manifest.json"] = (json.dumps(manifest, indent=2) + "\n").encode()
    return out


def readme(run, cp, notes, has_bundle):
    bars = cp.get("bars") or {}
    return f"""# Kept tree: {run['run_id']} / {run['cell']}

{run.get('model')} {run.get('target')}, Arbor {run.get('arbor_commit')}, CI run {run.get('ci_run')}, record {run.get('record_epoch')}.
Image `{run.get('image')}` @ `{run.get('image_digest')}`. Node(s): {', '.join(run.get('nodes') or []) or '?'}.
Arbor bars: baseline {bars.get('baseline')}, best {bars.get('best_metric')} ({bars.get('metric_name')}, {bars.get('metric_direction')}).

{'**No KEEPs: nothing to rebuild.** The kept tree is the image above with the record launch, unchanged.' + chr(10) + chr(10) if notes.get('no_keeps') else ''}## Rebuild the kept tree
1. Start the image above (by digest). Its served tree is Arbor's workspace; the campaign's root commit is
   `{run.get('base_commit')}` (root tree `{run.get('root_tree')}`): the image's tree as Arbor first committed it.
2. In that tree: `git apply tree.patch` (or `gunzip -k tree.patch.gz` first; the cumulative diff root -> kept; profiler
   output and binaries are not in it, see manifest.json `notes`).{'''
   Or take the exact commits: `git fetch <path>/history.bundle` and check out `''' + str(run.get('kept_head')) + '`.' if has_bundle else ''}
3. Serve with kept_arbor_config.json (its `server_flags` and `server_env`): the kept launch.
4. outside.json lists edits outside the served tree (other editable packages); apply them as it says.

results.json: before/after AgentX numbers and GSM8K where they exist; keeps.json: the KEEPs and Arbor's bars.
manifest.json: every file's sha256; dropped files and patch sections; credential-shaped strings replaced.
"""


def collect(backend, cell_dir):
    return remote.run_python(backend.host, COLLECT, {"cell_dir": cell_dir, "max_file": MAX_FILE, "max_transfer": MAX_TRANSFER},
                             timeout=900)


def git(wt, *args, check=True):
    return subprocess.run(["git", "-C", str(wt), *args], capture_output=True, text=True, check=check)


def ensure_worktree(wt):
    """A worktree of this repo on branch kept-trees (created as an orphan branch, or from the team remote's)."""
    if (wt / ".git").exists():
        return
    subprocess.run(["git", "-C", str(REPO_ROOT), "fetch", "-q", TEAM, f"{BRANCH}:{BRANCH}"], capture_output=True)
    has = subprocess.run(["git", "-C", str(REPO_ROOT), "rev-parse", "--verify", "-q", BRANCH], capture_output=True).returncode == 0
    if has:
        subprocess.run(["git", "-C", str(REPO_ROOT), "worktree", "add", "-q", str(wt), BRANCH], check=True)
    else:
        subprocess.run(["git", "-C", str(REPO_ROOT), "worktree", "add", "-q", "--detach", str(wt)], check=True)
        git(wt, "switch", "-q", "--orphan", BRANCH)
        (wt / "README.md").write_text("# arbor-ci kept trees\n\nOne folder per campaign run: kept-tree/<run-id>/<cell>/ "
                                      "(scripts/export_kept_tree.py on main). Append-only.\n", encoding="utf-8", newline="\n")
        git(wt, "add", "README.md")
        git(wt, "commit", "-q", "-m", "kept-trees: start the branch\n\nCo-Authored-By: Claude <noreply@anthropic.com>")


def write(wt, run_id, cell, files, complete=False):
    """Append-only: a new folder; or, with complete, only the files the folder lacks plus manifest.<n>.json."""
    d = wt / "kept-tree" / run_id / cell
    if d.exists() and not complete:
        raise SystemExit(f"{d} exists: the branch is append-only (a run folder is never rewritten; --complete adds missing files)")
    if not d.exists():
        d.mkdir(parents=True)
        for name, data in files.items():
            (d / name).parent.mkdir(parents=True, exist_ok=True)   # trees/<tree>.patch
            (d / name).write_bytes(data)
        return d, sorted(files)
    new = {n: b for n, b in files.items() if n != "manifest.json" and not (d / n).exists()}
    if not new:
        return d, []
    n = 2
    while (d / f"manifest.{n}.json").exists():
        n += 1
    man = json.loads(files["manifest.json"])
    man["files"] = {k: v for k, v in man["files"].items() if k in new}
    man["completes"] = "manifest.json"
    new[f"manifest.{n}.json"] = (json.dumps(man, indent=2) + "\n").encode()
    for name, data in new.items():
        (d / name).parent.mkdir(parents=True, exist_ok=True)
        (d / name).write_bytes(data)
    return d, sorted(new)


def push(wt, tries=4):
    env_ssh = "ssh -o BatchMode=yes -o IdentitiesOnly=yes -i ~/.ssh/id_ed25519_amdeng"
    for i in range(tries):
        subprocess.run(["git", "-C", str(wt), "pull", "-q", "--rebase", TEAM, BRANCH], capture_output=True)
        p = subprocess.run(["git", "-C", str(wt), "push", "-q", TEAM, f"{BRANCH}:{BRANCH}"], capture_output=True, text=True,
                           env={**__import__("os").environ, "GIT_SSH_COMMAND": env_ssh})
        if p.returncode == 0:
            subprocess.run(["git", "-C", str(wt), "push", "-q", "origin", f"{BRANCH}:{BRANCH}"], capture_output=True)
            return True
        print(f"push try {i + 1} failed: {p.stderr.strip()[-300:]}", file=sys.stderr)
        time.sleep(10 * (i + 1))
    return False


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run-dir", type=Path, required=True)
    ap.add_argument("--worktree", type=Path, default=REPO_ROOT.parent / "arbor-ci-kept-trees")
    ap.add_argument("--no-push", action="store_true")
    ap.add_argument("--complete", action="store_true", help="add the files an exported folder lacks (never rewrites one)")
    args = ap.parse_args()
    rc = json.loads((args.run_dir / "run_config.json").read_text(encoding="utf-8"))
    backend = backends.for_site(config.load_local(), rc.get("site_name"))
    ensure_worktree(args.worktree)
    done = []
    for c in rc["cells"]:
        got = collect(backend, c["remote_dir"])
        if not got.get("checkpoint"):
            print(f"{c['cell']}: no Arbor checkpoint ({got.get('errors')}): nothing to export")
            continue
        files = build(args.run_dir, c["cell"], got, rc)
        d, written = write(args.worktree, rc["run_id"], c["cell"], files, complete=args.complete)
        if written:
            done.append((c["cell"], d, json.loads(files["manifest.json"])))
            print(f"{c['cell']}: wrote {written}")
    if not done:
        return 1
    git(args.worktree, "add", "kept-tree")
    names = ", ".join(c for c, _, _ in done)
    git(args.worktree, "commit", "-q", "-m", f"kept tree: {rc['run_id']} ({names})\n\nCo-Authored-By: Claude <noreply@anthropic.com>")
    for cell, d, man in done:
        print(f"{cell}: {d} ({len(man['files'])} files, {sum(f['bytes'] for f in man['files'].values())} bytes; "
              f"dropped {sorted(man['notes']['dropped'])}; patch sections dropped {len(man['notes']['patch_sections_dropped'])})")
    if args.no_push:
        return 0
    return 0 if push(args.worktree) else 1


if __name__ == "__main__":
    sys.exit(main())
