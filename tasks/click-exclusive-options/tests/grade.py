#!/usr/bin/env python3
"""SpecForge task verifier (SWE-bench-style grading). Standard library only.

Runs the repository's test-suite plus the task's feature tests, then writes
``/logs/verifier/reward.txt``:

* any ``pass_to_pass`` test not passing  -> 0.0
* otherwise                              -> share of ``fail_to_pass`` tests passing
"""
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
REPO_DIR = Path(os.environ.get("REPO_DIR", "/app"))
LOG_DIR = Path(os.environ.get("VERIFIER_LOG_DIR", "/logs/verifier"))
SUMMARY_LINE = re.compile(r"^(PASSED|FAILED|ERROR)\s+(.+?)(?:\s+-\s+.*)?$")


def parse_summary(text):
    """Map pytest ``-rA`` summary lines to {node_id: PASSED|FAILED|ERROR}."""
    results = {}
    for line in text.splitlines():
        m = SUMMARY_LINE.match(line.rstrip())
        if m:
            results[m.group(2).strip()] = m.group(1)
    return results


def grade(results, fail_to_pass, pass_to_pass):
    """Return (reward, details) for a {node_id: status} mapping."""
    regressions = [t for t in pass_to_pass if results.get(t) != "PASSED"]
    passed = [t for t in fail_to_pass if results.get(t) == "PASSED"]
    if regressions:
        reward = 0.0
    else:
        reward = len(passed) / len(fail_to_pass) if fail_to_pass else 0.0
    return reward, {
        "reward": reward,
        "feature_passed": len(passed),
        "feature_total": len(fail_to_pass),
        "regressions": regressions[:50],
        "regression_count": len(regressions),
    }


def main():
    f2p = json.loads((TESTS_DIR / "fail_to_pass.json").read_text())
    p2p = json.loads((TESTS_DIR / "pass_to_pass.json").read_text())
    for f in TESTS_DIR.glob("test_*.py"):
        shutil.copy(f, REPO_DIR / "tests" / f.name)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    cmd = [sys.executable, "-m", "pytest", "tests", "-rA", "-q", "-p", "no:cacheprovider"]
    try:
        proc = subprocess.run(cmd, cwd=REPO_DIR, capture_output=True, text=True, timeout=1500)
        out = proc.stdout
    except subprocess.TimeoutExpired as exc:
        out = (exc.stdout or b"").decode() if isinstance(exc.stdout, bytes) else (exc.stdout or "")
    (LOG_DIR / "pytest_output.txt").write_text(out)
    reward, details = grade(parse_summary(out), f2p, p2p)
    (LOG_DIR / "details.json").write_text(json.dumps(details, indent=2))
    (LOG_DIR / "reward.txt").write_text(f"{reward}\n")
    print(json.dumps(details))


if __name__ == "__main__":
    main()
