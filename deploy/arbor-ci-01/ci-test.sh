#!/bin/bash
# The one CPU test entrypoint of arbor-ci-01 (plan v3 section 8, Qiang 2026-12-05): the systemd timer
# (test_poll.py) calls it today; a GitHub Actions job on the self-hosted runner calls the same script later
# (actions/checkout, then `ci-test.sh "$GITHUB_WORKSPACE" "$RUNNER_TEMP/out"`). Same account (arbortest: no cluster key,
# no sudo), same venv cache, same result.json, whichever triggers it.
#
#   ci-test.sh <source dir> <output dir> [base ref]
#
# The kind of tree decides what runs: Arbor (scripts/dev/checks.sh, as its GitHub workflow) or arbor-ab-system
# (pytest tests). The venv is cached per dependency set under $CI_CACHE (default /srv/arbor-test/cache).
# Writes <out>/result.json and <out>/test.log; exits 0 when the tests pass, 1 when they fail, 2 when they could not run.
set -u
src=$(cd "$1" && pwd) || { echo "no source dir $1"; exit 2; }
out=$2; base=${3:-}
mkdir -p "$out" || exit 2
CACHE=${CI_CACHE:-/srv/arbor-test/cache}
LOCK=${CI_LOCK:-/srv/arbor-test/run.lock}
log=$out/test.log
t0=$(date -u +%FT%TZ); s0=$(date +%s)
sha=$(git -C "$src" rev-parse HEAD 2>/dev/null || echo unknown)

venv_for() {   # venv_for <name> <requirements text>: a cached venv for exactly this dependency set
    local key; key=$(printf '%s\n%s' "$(python3 -V 2>&1)" "$2" | sha256sum | cut -c1-16)
    local v=$CACHE/venv-$1-$key
    if [ ! -x "$v/bin/python" ]; then
        rm -rf "$v.tmp" && python3 -m venv "$v.tmp" >>"$log" 2>&1 \
            && "$v.tmp/bin/pip" install -q --upgrade pip >>"$log" 2>&1 \
            && printf '%s\n' "$2" > "$v.tmp/requirements.txt" \
            && "$v.tmp/bin/pip" install -q -r "$v.tmp/requirements.txt" >>"$log" 2>&1 \
            && mv "$v.tmp" "$v" || { echo "venv $1 could not be built (see $log)" >&2; return 1; }
    fi
    echo "$v"
}

# one test at a time on this machine, whoever started it (timer or Actions runner)
exec 9>"$LOCK"
flock 9

if [ -f "$src/scripts/dev/checks.sh" ] && [ -d "$src/arbor" ]; then
    kind=arbor
    v=$(venv_for arbor "pyyaml
pytest") || exit 2
    [ -n "$base" ] || base=$(git -C "$src" rev-parse -q --verify origin/main >/dev/null && echo origin/main || echo HEAD~1)
    (cd "$src" && GIT_CONFIG_GLOBAL=${CI_GITCONFIG:-/srv/arbor-test/gitconfig} PYTHON="$v/bin/python" \
        bash scripts/dev/checks.sh "$base") >>"$log" 2>&1
    rc=$?
elif [ -f "$src/requirements.txt" ] && [ -d "$src/scripts/arbor_ab" ]; then
    kind=arbor-ab-system
    v=$(venv_for arbor-ab-system "$(cat "$src/requirements.txt")") || exit 2
    # the tests read a local.yaml (machine settings, gitignored): the example is enough for them
    [ -f "$src/local.yaml" ] || cp "$src/local.yaml.example" "$src/local.yaml"
    (cd "$src" && GIT_CONFIG_GLOBAL=${CI_GITCONFIG:-/srv/arbor-test/gitconfig} "$v/bin/python" -m pytest -q tests) >>"$log" 2>&1
    rc=$?
else
    echo "unknown tree at $src: neither Arbor nor arbor-ab-system" >>"$log"; kind=unknown; rc=2
fi

python3 - "$out/result.json" "$kind" "$sha" "$base" "$t0" "$s0" "$rc" "$log" <<'PY'
import datetime as dt, json, re, sys, time
path, kind, sha, base, t0, s0, rc, log = sys.argv[1:9]
text = open(log, errors="replace").read()
tail = [l for l in text.splitlines() if l.strip()][-1:] or [""]
# pytest's last summary line: "3258 passed, 11 skipped in 619.20s" (with or without "=" padding)
summary = [l for l in text.splitlines() if re.search(r"\b\d+ (passed|failed|errors?)\b.* in [\d.]+s", l)]
counts = {w: int(n) for n, w in re.findall(r"(\d+) (passed|failed|skipped|errors?|xfailed|xpassed|deselected)",
                                           summary[-1])} if summary else {}
failed = sorted(set(re.findall(r"^FAILED (\S+)", text, re.M)))
json.dump({"schema": "arbor-ci-01 ci-test/1", "kind": kind, "sha": sha, "base": base or None, "started_at": t0,
           "ended_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
           "seconds": int(time.time() - int(s0)), "rc": int(rc),
           "status": "pass" if rc == "0" else "fail" if rc == "1" else "error",
           "counts": counts, "failed": failed[:200], "last_line": tail[0][:300]},
          open(path, "w"), indent=1)
PY
echo "ci-test: $kind $sha rc=$rc ($(($(date +%s) - s0)) s); $out/result.json"
exit $(( rc > 2 ? 1 : rc ))
