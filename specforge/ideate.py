"""Stage 1 - diversity-aware feature ideation."""
from __future__ import annotations

import re
from pathlib import Path

from .runners import RepoProfile, git

SUBSYSTEMS = {
    "click": {
        "parser": "option/argument parsing and usage errors (core.py, parser.py, exceptions.py)",
        "types": "parameter types and conversion (types.py)",
        "shell-completion": "shell completion (shell_completion.py)",
        "help-formatting": "help/usage rendering (formatting.py, _textwrap.py)",
        "termui": "terminal UI helpers: prompts, progress bars, pager (termui.py, _termui_impl.py)",
        "testing": "the CliRunner test utilities (testing.py)",
        "context": "Context, groups, chaining and decorators (core.py, decorators.py)",
    }
}

IDEATION_SYSTEM = """You design realistic FEATURE-DEVELOPMENT tasks for benchmarking AI coding agents.
Each task adds a new capability, or changes existing behaviour, in a real open-source repository.
Hard rules:
- Feature work only (no bug fixes). The feature must NOT already exist in the repository or upstream.
- Observable through the public API or CLI behaviour, deterministic, no network, no real credentials.
- Small but non-trivial: a reference solution of roughly 20-150 changed lines in 1-3 source files.
- It must not require changing existing behaviour that existing tests assert (e.g. keep info_dict and help output unchanged).
- Tasks must differ substantively in behaviour/rules/interactions, not just naming. Use DIFFERENT subsystems."""


def repo_digest(repo_dir, profile: RepoProfile) -> str:
    repo = Path(repo_dir)
    files = git(repo, "ls-files", profile.src_dir).split()
    sizes = [f"{f} ({len((repo / f).read_text(errors='ignore').splitlines())} lines)" for f in files if f.endswith(".py")]
    init = repo / profile.src_dir / profile.name / "__init__.py"
    api = re.findall(r"import (\w+)", init.read_text()) if init.exists() else []
    changes = next(iter(sorted(repo.glob("CHANGES*"))), None)
    recent = "\n".join(changes.read_text(errors="ignore").splitlines()[:60]) if changes else ""
    return f"Source files:\n" + "\n".join(sizes) + f"\n\nPublic names:\n{', '.join(sorted(set(api)))}\n\nRecent changelog:\n{recent}"


def ideate(llm, repo_dir, profile: RepoProfile, count: int, avoid: list[str] | None = None) -> list[dict]:
    subsystems = SUBSYSTEMS[profile.name]
    user = (f"Repository: {profile.name} ({profile.url}).\n\n{repo_digest(repo_dir, profile)}\n\n"
            f"Subsystems to spread ideas across:\n" + "\n".join(f"- {k}: {v}" for k, v in subsystems.items())
            + f"\n\nPropose {count} candidate tasks, each from a different subsystem where possible."
            + (f"\nDo not repeat these already-used ideas: {avoid}" if avoid else "")
            + '\n\nReturn a JSON list of objects with keys: slug (kebab-case, prefix "click-"), title, subsystem, '
              'summary (1-2 sentences), behaviours (5-8 concrete observable rules), api_sketch (new public names '
              "and signatures), files_touched (likely source files).")
    ideas = llm.json(IDEATION_SYSTEM, user, stage="ideate", max_tokens=6000)
    return [i for i in ideas if isinstance(i, dict) and i.get("slug") and i.get("summary")]


def _words(idea: dict) -> set[str]:
    text = " ".join([idea.get("title", ""), idea.get("summary", "")] + list(idea.get("behaviours", [])))
    return {w for w in re.findall(r"[a-z]{4,}", text.lower())}


def similarity(a: dict, b: dict) -> float:
    wa, wb = _words(a), _words(b)
    return len(wa & wb) / len(wa | wb) if wa | wb else 0.0


def diversify(ideas: list[dict], n: int, threshold: float = 0.35) -> list[dict]:
    """Greedy pick: prefer unseen subsystems, reject near-duplicates (word-set Jaccard >= threshold)."""
    chosen: list[dict] = []
    for pass_unseen in (True, False):
        for idea in ideas:
            if len(chosen) >= n or idea in chosen:
                continue
            if pass_unseen and idea.get("subsystem") in {c.get("subsystem") for c in chosen}:
                continue
            if all(similarity(idea, c) < threshold for c in chosen):
                chosen.append(idea)
    return chosen
