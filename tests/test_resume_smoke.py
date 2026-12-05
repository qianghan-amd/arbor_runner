"""The resume smoke steps' kill trigger (runs/continuous/resume-smoke/*.sh), run in real bash on synthetic campaign logs.

Re-smoke 2 (run 20261204-035806, 2026-12-04): iteration 5's KEEP came 352 lines after its "=== Iteration 5" line; the
trigger looked only 200 lines back, found no iteration and never fired, so the smoke ended without a resume.
"""
import re
import subprocess

import pytest

from arbor_ab import REPO_ROOT
from test_runner_sh import BASH

pytestmark = pytest.mark.skipif(BASH is None, reason="no bash")
SMOKES = sorted((REPO_ROOT / "runs" / "continuous" / "resume-smoke").glob("ac_resume_smoke*.sh"))


def trigger(script):
    """The script's own `k=$(...)` line (the first KEEP's iteration), as it is in the file."""
    m = re.search(r"^\s*(k=\$\(.*?\))(\s+#.*)?$", script.read_text(encoding="utf-8"), re.M)
    assert m, f"no k=$(...) line in {script.name}"
    return m.group(1)


def first_keep_iteration(script, tmp_path, log):
    d = tmp_path / "cell"
    (d / "logs").mkdir(parents=True)
    (d / "logs" / "campaign.log").write_text(log, encoding="utf-8", newline="\n")
    out = subprocess.run([BASH, "-c", f'd="$1"; {trigger(script)}; echo "k=$k"', "_", d.as_posix()],
                         capture_output=True, text=True, timeout=30)
    return out.stdout.strip()


@pytest.mark.parametrize("script", SMOKES, ids=lambda p: p.name)
def test_the_trigger_finds_a_keep_far_below_its_iteration_line(script, tmp_path):
    agent = "".join(f"[run:agent] TOOL: Bash line {i}\n" for i in range(352))
    log = ("[arbor] === Iteration 4 ===\n[arbor] PROBE: x\n[arbor] === Iteration 5 ===\n" + agent
           + "[arbor] KEEP: m-verify-attn-full.a.s4\n[arbor] === Iteration 6 ===\n[arbor] KEEP: later\n")
    assert first_keep_iteration(script, tmp_path, log) == "k=5"


@pytest.mark.parametrize("script", SMOKES, ids=lambda p: p.name)
def test_the_trigger_is_empty_without_a_keep(script, tmp_path):
    log = "[arbor] === Iteration 1 ===\n[arbor] PROBE: x\n[arbor] === Iteration 2 ===\n"
    assert first_keep_iteration(script, tmp_path, log) == "k="
