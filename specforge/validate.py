"""Validation matrix: nop must score 0.0 and oracle 1.0 (locally and through Harbor)."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from .runners import CLICK, RepoProfile, Workspace


def _find_bash() -> str:
    """Resolve bash executable, preferring Git Bash over WSL's System32\\bash.exe on Windows."""
    if os.name == "nt":
        git_exe = shutil.which("git")
        candidates = []
        if git_exe:
            candidates.append(Path(git_exe).resolve().parent.parent / "bin" / "bash.exe")
        candidates += [Path(r"C:\Program Files\Git\bin\bash.exe"), Path(r"C:\Git\bin\bash.exe")]
        for cand in candidates:
            if cand.exists():
                return str(cand)
    return shutil.which("bash") or "bash"


def _find_harbor() -> str:
    cand = Path(sys.executable).with_name("harbor.exe" if os.name == "nt" else "harbor")
    return str(cand) if cand.exists() else (shutil.which("harbor") or "harbor")


def _grade_in_workspace(task_dir: Path, repo_dir, profile: RepoProfile, run_oracle: bool) -> float | None:
    """Mimic Harbor locally: (optionally) run solution/solve.sh, then tests/test.sh, read the reward."""
    bash = _find_bash()
    py_bin = str(Path(sys.executable).parent)
    with Workspace(repo_dir, profile) as ws:
        logs = ws.root / "logs"
        env = {**os.environ, "REPO_DIR": str(ws.path), "VERIFIER_LOG_DIR": str(logs),
               "PATH": py_bin + os.pathsep + os.environ.get("PATH", ""),
               "PYTHONPATH": str(ws.path / profile.pythonpath), "PYTHONDONTWRITEBYTECODE": "1"}
        if run_oracle:
            subprocess.run([bash, str(task_dir / "solution" / "solve.sh")], env=env, check=True,
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        subprocess.run([bash, str(task_dir / "tests" / "test.sh")], env=env,
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
        reward_file = logs / "reward.txt"
        return float(reward_file.read_text()) if reward_file.exists() else None


def local_validate(task_dir, repo_dir, profile: RepoProfile = CLICK) -> dict:
    """Docker-free dry run of the two Harbor checks using the real solve.sh / test.sh."""
    task_dir = Path(task_dir)
    nop = _grade_in_workspace(task_dir, repo_dir, profile, run_oracle=False)
    oracle = _grade_in_workspace(task_dir, repo_dir, profile, run_oracle=True)
    return {"mode": "local", "nop": nop, "oracle": oracle, "ok": nop == 0.0 and oracle == 1.0}


# ----------------------------------------------------------------------------- Harbor
def collect_rewards(out_dir) -> list:
    """Read per-trial rewards from a Harbor jobs directory (None = environment crash)."""
    rewards = []
    for f in Path(out_dir).rglob("result.json"):
        try:
            data = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict) or "trial_name" not in data:
            continue  # job-level summary, not a trial
        vr = data.get("verifier_result") or {}
        rewards.append((vr.get("rewards") or {}).get("reward"))
    return rewards


def harbor_run(task_dir, agent: str, out_dir, model: str | None = None, k: int = 1, timeout: int = 7200) -> dict:
    cmd = [_find_harbor(), "run", "-p", str(task_dir), "-a", agent, "-k", str(k), "-o", str(out_dir), "--no-delete", "-y"]
    if model:
        cmd += ["-m", model]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    return {"agent": agent, "returncode": proc.returncode, "rewards": collect_rewards(out_dir),
            "log_tail": (proc.stdout + proc.stderr)[-2000:]}


def harbor_validate(task_dir, out_root) -> dict:
    """The two checks the judges run: nop -> 0.0, oracle -> 1.0."""
    out_root = Path(out_root)
    nop = harbor_run(task_dir, "nop", out_root / "nop")
    oracle = harbor_run(task_dir, "oracle", out_root / "oracle")
    n, o = (nop["rewards"] or [None])[0], (oracle["rewards"] or [None])[0]
    return {"mode": "harbor", "nop": n, "oracle": o, "ok": n == 0.0 and o == 1.0,
            "nop_log": nop["log_tail"], "oracle_log": oracle["log_tail"]}


def blind_solve(task_dir, out_root, agent: str = "claude-code", model: str | None = None, k: int = 3) -> dict:
    """An independent agent implements the feature from instruction.md alone (never sees solution/).

    A high pass rate shows the instruction is sufficient and the tests are not tied to the
    reference implementation; the rate doubles as a difficulty signal.
    """
    res = harbor_run(task_dir, agent, Path(out_root) / "blind", model=model, k=k)
    rewards = [r for r in res["rewards"] if r is not None]
    mean = sum(rewards) / len(rewards) if rewards else None
    full = sum(1 for r in rewards if r == 1.0)
    difficulty = None if mean is None else ("easy" if mean >= 0.8 else "medium" if mean >= 0.4 else "hard")
    return {"agent": agent, "model": model, "trials": len(rewards), "full_passes": full,
            "mean_reward": mean, "difficulty": difficulty, "crashes": len(res["rewards"]) - len(rewards)}
