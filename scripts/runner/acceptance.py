"""Realized speculative acceptance length (AL) of one AgentX run, from the export aiperf wrote.

Usage: python3 acceptance.py <aiperf_artifacts dir or server_metrics_export.json> <framework> [<out.json>]
AL = 1 + accepted draft tokens / verification steps, by InferenceX's own reader (spec_decode.py beside this file,
vendored from InferenceX 1e6dd5bc). aiperf's server_metrics_export.json holds each counter series' increase over the
measured window (`stats.total`; Kimi K3.1 Pro c1 2026-12-04: rate_avg x 3600 s = total), so it is read as the reader's
`increase` result; the live server is never scraped. A run without spec decode or without counters gets
acceptance_length null and a reason; this never fails a run (Kimi c1 BEFORE vs Arbor's root baseline, 2026-12-04:
the same AgentX test differed by 20 % in e2e_norm P90 and the cause, AL 2.49 vs 2.91, was found only by hand).
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import spec_decode  # noqa: E402

# the run's framework -> spec_decode.READERS key (InferenceX infx/srt_slurm/synthetic_acceptance.py ENGINES, 1e6dd5bc)
ENGINES = {"sglang": "sglang", "sglang-disagg": "sglang", "vllm-disagg": "vllm", "vllm": "vllm", "dynamo-vllm": "vllm",
           "llmd-vllm": "vllm", "dynamo-sglang": "sglang", "trt": "trtllm", "dynamo-trt": "trtllm", "atom": "atom",
           "atom-disagg": "atom", "tilert": "tilert", "tokenspeed": "tokenspeed"}
# the extra counters the report shows, by engine: drafted tokens and accepted tokens per draft position
DRAFT_TOKENS = {"vllm": "vllm:spec_decode_num_draft_tokens", "tokenspeed": "tokenspeed:spec_decode_num_draft_tokens",
                "sglang": "sglang:spec_num_draft_tokens"}
PER_POSITION = {"vllm": "vllm:spec_decode_num_accepted_tokens_per_pos",
                "tokenspeed": "tokenspeed:spec_decode_num_accepted_tokens_per_pos"}


def increase_from_export(export):
    """aiperf's export -> spec_decode.Increase ({family: [(labels, increase)]}) from the counters' window totals."""
    out = {}
    for name, entry in ((export or {}).get("metrics") or {}).items():
        if not isinstance(entry, dict) or entry.get("type") != "counter":
            continue
        for s in entry.get("series") or []:
            total = (s.get("stats") or {}).get("total")
            if isinstance(total, (int, float)):
                out.setdefault(name.removesuffix("_total"), []).append((dict(s.get("labels") or {}), float(total)))
    return out


def _total(counters, family):
    series = counters.get(family)
    return sum(v for _, v in series) if series else None


def _per_position(counters, family):
    rows = {}
    for labels, v in counters.get(family) or []:
        pos = labels.get("position")
        if pos is not None and str(pos).lstrip("-").isdigit():
            rows[int(pos)] = rows.get(int(pos), 0.0) + v
    return [rows[k] for k in sorted(rows)] or None


def from_export(export, framework):
    """{acceptance_length, spec_decode_accepted_tokens, spec_decode_drafts, spec_decode_draft_tokens,
    spec_decode_accepted_per_position, engine, reason}; acceptance_length None (with a reason) when it cannot be read."""
    engine = ENGINES.get((framework or "").lower())
    doc = {"acceptance_length": None, "spec_decode_accepted_tokens": None, "spec_decode_drafts": None,
           "spec_decode_draft_tokens": None, "spec_decode_accepted_per_position": None, "engine": engine,
           "framework": framework, "reader": "InferenceX 1e6dd5bc infx/results/agentic/spec_decode.py", "reason": None}
    if not export:
        doc["reason"] = "no server_metrics_export.json"
        return doc
    reader = spec_decode.READERS.get(engine)
    if reader is None:
        doc["reason"] = f"no spec-decode reader for framework {framework!r}"
        return doc
    counters = increase_from_export(export)
    reading = reader(counters)
    if reading is None:
        doc["reason"] = "no spec-decode counters in the export (no speculative decoding, or the engine exports none)"
        return doc
    accepted, steps = reading
    doc.update(spec_decode_accepted_tokens=accepted, spec_decode_drafts=steps,
               spec_decode_draft_tokens=_total(counters, DRAFT_TOKENS.get(engine, "")),
               spec_decode_accepted_per_position=_per_position(counters, PER_POSITION.get(engine, "")))
    if steps <= 0:
        doc["reason"] = "no verification step in the measured window"
        return doc
    doc["acceptance_length"] = round(1.0 + accepted / steps, 4)
    return doc


def from_path(path, framework):
    """from_export for an aiperf_artifacts dir or the export file itself; a missing or unreadable file gives a reason."""
    p = os.path.join(path, "server_metrics_export.json") if os.path.isdir(path) else path
    try:
        with open(p, encoding="utf-8") as f:
            export = json.load(f)
    except (OSError, ValueError) as e:
        doc = from_export(None, framework)
        doc["reason"] = f"server_metrics_export.json not read: {type(e).__name__}: {e}"[:300]
        return doc
    doc = from_export(export, framework)
    doc["source"] = p
    return doc


def main(argv):
    if len(argv) not in (3, 4):
        sys.exit(__doc__)
    try:
        doc = from_path(argv[1], argv[2])
    except Exception as e:   # never fails a run: the reason says what went wrong
        doc = {"acceptance_length": None, "framework": argv[2], "reason": f"{type(e).__name__}: {e}"[:300]}
    text = json.dumps(doc, indent=2) + "\n"
    if len(argv) == 4:
        with open(argv[3], "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
    print(f"acceptance: AL {doc.get('acceptance_length')} (accepted {doc.get('spec_decode_accepted_tokens')}, "
          f"verifications {doc.get('spec_decode_drafts')})" + (f"; {doc['reason']}" if doc.get("reason") else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
