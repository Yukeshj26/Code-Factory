"""Run a repository's test-suite (locally or inside its Docker image) and
classify the outcome into SWE-bench-style fail_to_pass / pass_to_pass lists."""
from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

TEMPLATES = Path(__file__).parent / "templates"


def _load_grade_module():
    spec = importlib.util.spec_from_file_location("specforge_grade", TEMPLATES / "grade.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


grade_mod = _load_grade_module()  # same parser the task-side verifier uses
parse_summary = grade_mod.parse_summary


@dataclass(frozen=True)
class RepoProfile:
    """Everything repo-specific the pipeline needs to know."""

    name: str
    url: str
    license: str
    language: str = "python"
    src_dir: str = "src"
    test_dir: str = "tests"
    python_version: str = "3.12"
    pythonpath: str = "src"
    test_cmd: tuple = ("python", "-m", "pytest", "-rA", "-q", "-p", "no:cacheprovider")


CLICK = RepoProfile(name="click", url="https://github.com/pallets/click", license="BSD-3-Clause")
PROFILES = {"click": CLICK}


def git(repo: Path, *args: str, check: bool = True) -> str:
    proc = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True)
    if check and proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {proc.stderr.strip()}")
    return proc.stdout


class Workspace:
    """A throw-away copy of a repository checkout, so runs never dirty the original."""

    def __init__(self, repo_dir, profile: RepoProfile, test_files=(), patch=None):
        self.repo_dir, self.profile = Path(repo_dir), profile
        self.test_files, self.patch = [Path(f) for f in test_files], patch
        self.root = Path(tempfile.mkdtemp(prefix="specforge-ws-"))
        self.path = self.root / "repo"

    def __enter__(self):
        shutil.copytree(self.repo_dir, self.path, symlinks=True,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".pytest_cache"))
        if self.patch:
            git(self.path, "apply", str(Path(self.patch).resolve()))
        for f in self.test_files:
            shutil.copy(f, self.path / self.profile.test_dir / f.name)
        return self

    def __exit__(self, *exc):
        shutil.rmtree(self.root, ignore_errors=True)

    def pytest(self, targets=None, extra=(), timeout=1800):
        """Run the profile's test command; returns (returncode, combined output)."""
        env = {**os.environ, "PYTHONPATH": str(self.path / self.profile.pythonpath), "PYTHONDONTWRITEBYTECODE": "1"}
        head, *tail = self.profile.test_cmd
        cmd = [sys.executable if head == "python" else head, *tail, *extra, *(targets or [self.profile.test_dir])]
        try:
            proc = subprocess.run(cmd, cwd=self.path, env=env, capture_output=True, text=True,
                                  encoding="utf-8", errors="replace", timeout=timeout)
            return proc.returncode, proc.stdout + proc.stderr
        except subprocess.TimeoutExpired:
            return 124, "TIMEOUT"


class LocalRunner:
    """Runs on the host (fast, no Docker). Harbor/Docker remains the final authority."""

    def __init__(self, repo_dir, profile: RepoProfile = CLICK):
        self.repo_dir, self.profile = Path(repo_dir), profile

    def run(self, test_files=(), patch=None) -> dict[str, str]:
        with Workspace(self.repo_dir, self.profile, test_files, patch) as ws:
            _, out = ws.pytest()
        return parse_summary(out)


class DockerRunner:
    """Runs inside the task image, so environment-specific failures show up."""

    def __init__(self, image: str, profile: RepoProfile = CLICK):
        self.image, self.profile = image, profile

    def run(self, test_files=(), patch=None) -> dict[str, str]:
        tmp = Path(tempfile.mkdtemp(prefix="specforge-dk-"))
        try:
            (tmp / "tests").mkdir()
            for f in test_files:
                shutil.copy(f, tmp / "tests" / Path(f).name)
            if patch:
                shutil.copy(patch, tmp / "solution.patch")
            script = (
                "cd /app; "
                "if [ -f /sf/solution.patch ]; then git apply /sf/solution.patch || { echo APPLY_FAILED; exit 99; }; fi; "
                f"cp /sf/tests/*.py {self.profile.test_dir}/ 2>/dev/null; "
                + " ".join(self.profile.test_cmd) + f" {self.profile.test_dir}"
            )
            proc = subprocess.run(["docker", "run", "--rm", "-v", f"{tmp}:/sf:ro", self.image, "bash", "-lc", script],
                                  capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=3600)
            return parse_summary(proc.stdout)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


def passed(results: dict[str, str]) -> set[str]:
    return {k for k, v in results.items() if v == "PASSED"}


def baseline_pass_to_pass(runner, repeats: int = 2) -> list[str]:
    """Tests that pass on the untouched repo in *every* run (flaky/env-dependent ones drop out)."""
    runs = [passed(runner.run()) for _ in range(repeats)]
    return sorted(set.intersection(*runs))


@dataclass
class Classification:
    fail_to_pass: list[str] = field(default_factory=list)
    pass_to_pass: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


def classify(nop_runs: list[dict], oracle_runs: list[dict], feature_prefixes: list[str]) -> Classification:
    """Split results of nop runs (repo + feature tests) and oracle runs (repo + patch + feature tests)."""
    c = Classification()
    is_feature = lambda t: any(t.startswith(p) for p in feature_prefixes)
    nop_all = set.intersection(*[passed(r) for r in nop_runs])
    nop_any = set.union(*[passed(r) for r in nop_runs])
    oracle_all = set.intersection(*[passed(r) for r in oracle_runs])
    oracle_seen = set().union(*[set(r) for r in oracle_runs])

    feature_tests = {t for t in oracle_seen if is_feature(t)}
    c.fail_to_pass = sorted(t for t in oracle_all if is_feature(t) and t not in nop_any)
    c.pass_to_pass = sorted(nop_all & oracle_all)

    not_passing = sorted(feature_tests - oracle_all)
    if not_passing:
        c.errors.append(f"{len(not_passing)} feature test(s) fail/flake with the reference solution: {not_passing[:5]}")
    broken = sorted(nop_all - oracle_all)
    if broken:
        c.errors.append(f"reference solution breaks {len(broken)} existing test(s): {broken[:5]}")
    if not c.fail_to_pass:
        c.errors.append("no fail_to_pass tests: feature tests do not distinguish nop from oracle")
    weak = sorted(t for t in feature_tests if t in nop_any)
    if weak:
        c.warnings.append(f"{len(weak)} feature test(s) already pass without the feature: {weak[:5]}")
    return c
