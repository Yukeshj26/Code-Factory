"""Turn a task *draft* (instruction + patch + feature tests) into a Harbor task package."""
from __future__ import annotations

import json
import shutil
import stat
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from string import Template

from . import __version__
from .runners import CLICK, TEMPLATES, DockerRunner, LocalRunner, RepoProfile, classify, git


@dataclass
class TaskDraft:
    slug: str
    title: str
    subsystem: str
    summary: str
    instruction: str
    patch: str
    test_files: dict = field(default_factory=dict)  # file name -> source text
    difficulty: str = "medium"
    keywords: list = field(default_factory=list)

    # ---- (de)serialisation of the on-disk draft format ----
    @classmethod
    def load(cls, draft_dir) -> "TaskDraft":
        d = Path(draft_dir)
        meta = json.loads((d / "meta.json").read_text())
        tests = {p.name: p.read_text() for p in sorted((d / "tests").glob("test_*.py"))}
        return cls(instruction=(d / "instruction.md").read_text(), patch=(d / "solution.patch").read_text(),
                   test_files=tests, **meta)

    def save(self, draft_dir) -> Path:
        d = Path(draft_dir)
        (d / "tests").mkdir(parents=True, exist_ok=True)
        (d / "instruction.md").write_text(self.instruction)
        (d / "solution.patch").write_text(self.patch)
        for name, text in self.test_files.items():
            (d / "tests" / name).write_text(text)
        meta = {k: getattr(self, k) for k in ("slug", "title", "subsystem", "summary", "difficulty", "keywords")}
        (d / "meta.json").write_text(json.dumps(meta, indent=2))
        return d


def _toml_str(s: str) -> str:
    return s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")


def write_package(out_dir, draft: TaskDraft, profile: RepoProfile, base_commit: str, repo_tag: str,
                  fail_to_pass=(), pass_to_pass=(), author="SpecForge") -> Path:
    """Write the five Harbor components into ``out_dir/<slug>/``."""
    root = Path(out_dir) / draft.slug
    for sub in ("environment", "solution", "tests"):
        (root / sub).mkdir(parents=True, exist_ok=True)

    (root / "instruction.md").write_text(draft.instruction.rstrip() + "\n", encoding="utf-8", newline="\n")

    subs = dict(slug=draft.slug, repo_name=profile.name, repo_url=profile.url, base_commit=base_commit,
                python_version=profile.python_version, repo_tag=repo_tag, license=profile.license,
                subsystem=draft.subsystem, difficulty=draft.difficulty, version=__version__,
                description=_toml_str(draft.summary), author=_toml_str(author),
                keywords=", ".join(f'"{_toml_str(k)}"' for k in [profile.name, "feature", *draft.keywords]))
    (root / "environment" / "Dockerfile").write_text(
        Template((TEMPLATES / "Dockerfile.tmpl").read_text()).substitute(subs), encoding="utf-8", newline="\n")
    (root / "task.toml").write_text(Template((TEMPLATES / "task.toml.tmpl").read_text()).substitute(subs),
                                    encoding="utf-8", newline="\n")

    (root / "solution" / "solution.patch").write_text(draft.patch, encoding="utf-8", newline="\n")
    for name in ("solve.sh",):
        shutil.copy(TEMPLATES / name, root / "solution" / name)
    for name in ("test.sh", "grade.py"):
        shutil.copy(TEMPLATES / name, root / "tests" / name)
    for name, text in draft.test_files.items():
        (root / "tests" / name).write_text(text, encoding="utf-8", newline="\n")
    (root / "tests" / "fail_to_pass.json").write_text(json.dumps(sorted(fail_to_pass), indent=1))
    (root / "tests" / "pass_to_pass.json").write_text(json.dumps(sorted(pass_to_pass), indent=1))
    for script in (root / "solution" / "solve.sh", root / "tests" / "test.sh"):
        script.chmod(script.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return root


def check_with_harbor(task_dir) -> str | None:
    """Load the package with Harbor's own Task model. Returns an error string, or None if valid."""
    try:
        from harbor.models.task.task import Task
    except ImportError:
        return "harbor not installed (pip install 'harbor==0.25.*')"
    try:
        Task(task_dir)
    except Exception as exc:  # noqa: BLE001 - surface any schema problem
        return f"{type(exc).__name__}: {exc}"
    return None


def build_image(task_dir, tag: str) -> None:
    subprocess.run(["docker", "build", "-t", tag, str(Path(task_dir) / "environment")], check=True)


def assemble(draft: TaskDraft, repo_dir, out_dir, profile: RepoProfile = CLICK, repeats: int = 2,
             docker: bool = False, author: str = "SpecForge"):
    """Validate a draft (nop vs oracle, repeated for flake detection) and write the package.

    Returns ``(task_dir | None, Classification)``.
    """
    repo_dir = Path(repo_dir)
    base_commit = git(repo_dir, "rev-parse", "HEAD").strip()
    repo_tag = git(repo_dir, "describe", "--tags", "--exact-match", check=False).strip()

    root = write_package(out_dir, draft, profile, base_commit, repo_tag, author=author)
    scratch = Path(out_dir) / f".{draft.slug}.scratch"
    scratch.mkdir(exist_ok=True)
    patch_file = scratch / "solution.patch"
    patch_file.write_text(draft.patch, encoding="utf-8", newline="\n")
    test_files = []
    for name, text in draft.test_files.items():
        (scratch / name).write_text(text, encoding="utf-8", newline="\n")
        test_files.append(scratch / name)

    if docker:
        build_image(root, f"specforge/{draft.slug}")
        runner = DockerRunner(f"specforge/{draft.slug}", profile)
    else:
        runner = LocalRunner(repo_dir, profile)

    nop_runs = [runner.run(test_files) for _ in range(repeats)]
    oracle_runs = [runner.run(test_files, patch_file) for _ in range(repeats)]
    prefixes = [f"{profile.test_dir}/{f.name}" for f in test_files]
    c = classify(nop_runs, oracle_runs, prefixes)
    shutil.rmtree(scratch, ignore_errors=True)

    if not c.ok:
        shutil.rmtree(root, ignore_errors=True)
        return None, c
    write_package(out_dir, draft, profile, base_commit, repo_tag, c.fail_to_pass, c.pass_to_pass, author)
    return root, c
