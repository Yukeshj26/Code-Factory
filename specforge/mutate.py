"""Mutation testing of a task's reference solution.

The oracle patch is applied, then each *added* source line is mutated one operator at a time.
A mutant is "killed" if the task's feature tests fail. Survivors reveal behaviour the tests do
not pin down, so the pipeline feeds them back to the test author (see ``author.harden_tests``).
"""
from __future__ import annotations

import ast
import random
import re
from dataclasses import asdict, dataclass
from pathlib import Path

from .runners import CLICK, RepoProfile, Workspace

_STR = re.compile(r"(\"[^\"\n]*\"|'[^'\n]*')")

# (name, regex on the string-masked line, replacement)
OPERATORS = [
    ("== -> !=", r"==", "!="),
    ("!= -> ==", r"!=", "=="),
    ("is not -> is", r"\bis not\b", "is"),
    ("is -> is not", r"\bis\b(?! not)", "is not"),
    ("and -> or", r"\band\b", "or"),
    ("or -> and", r"\bor\b", "and"),
    ("drop not", r"\bnot\s+", ""),
    ("True -> False", r"\bTrue\b", "False"),
    ("False -> True", r"\bFalse\b", "True"),
    ("< -> <=", r"(?<![<-])<(?![<=])", "<="),
    ("> -> >=", r"(?<![>-])>(?![>=])", ">="),
    ("+ -> -", r"(?<=\w) \+ (?=\w)", " - "),
    ("continue -> pass", r"^\s*continue\b", None),   # keeps indentation, handled below
    ("negate if", r"^(\s*)(if|elif) (.+):$", None),   # handled below
    ("[0] -> [1]", r"\[0\]", "[1]"),
]


@dataclass
class Mutant:
    path: str
    line: int
    operator: str
    original: str
    mutated: str
    status: str = "pending"  # killed | survived | invalid


def added_lines(patch: str, src_prefix: str) -> list[tuple[str, int, str]]:
    """(path, new_line_number, text) for every line a unified diff adds under ``src_prefix``."""
    out, path, new_no = [], None, 0
    for raw in patch.splitlines():
        if raw.startswith("+++ "):
            path = raw[4:].removeprefix("b/")
        elif raw.startswith("@@"):
            new_no = int(re.search(r"\+(\d+)", raw).group(1)) - 1
        elif raw.startswith("+") and not raw.startswith("+++"):
            new_no += 1
            if path and path.startswith(src_prefix):
                out.append((path, new_no, raw[1:]))
        elif raw.startswith("-") or raw.startswith("\\"):
            continue
        else:
            new_no += 1
    return out


def _mask(line: str) -> str:
    return _STR.sub(lambda m: "S" * len(m.group()), line)


def _is_code(line: str, in_doc: list) -> bool:
    s = line.strip()
    if s.count('"""') % 2 == 1:
        in_doc[0] = not in_doc[0]
        return False
    return bool(s) and not in_doc[0] and not s.startswith("#") and not s.startswith('"""')


def generate_mutants(patch: str, src_prefix: str = "src/", limit: int = 40, seed: int = 7) -> list[Mutant]:
    mutants, in_doc = [], [False]
    for path, no, text in added_lines(patch, src_prefix):
        if not _is_code(text, in_doc):
            continue
        masked = _mask(text)
        for name, pattern, repl in OPERATORS:
            m = re.search(pattern, masked)
            if not m:
                continue
            if name == "continue -> pass":
                mutated = text.replace("continue", "pass", 1)
            elif name == "negate if":
                mutated = f"{m.group(1)}{m.group(2)} not ({text.strip()[len(m.group(2)) + 1:-1]}):"
            else:
                mutated = text[: m.start()] + repl + text[m.end():]
            if mutated != text:
                mutants.append(Mutant(path, no, name, text, mutated))
    random.Random(seed).shuffle(mutants)
    return sorted(mutants[:limit], key=lambda x: (x.path, x.line))


def run_mutation(task_dir, repo_dir, profile: RepoProfile = CLICK, limit: int = 40) -> dict:
    """Kill-rate of the task's feature tests against mutants of its reference patch."""
    task_dir = Path(task_dir)
    patch_file = task_dir / "solution" / "solution.patch"
    feature_tests = sorted((task_dir / "tests").glob("test_*.py"))
    mutants = generate_mutants(patch_file.read_text(), profile.src_dir + "/", limit)
    targets = [f"{profile.test_dir}/{f.name}" for f in feature_tests]

    with Workspace(repo_dir, profile, feature_tests, patch_file) as ws:
        rc, out = ws.pytest(targets, extra=("-x",))
        if rc != 0:
            raise RuntimeError("feature tests fail on the unmutated reference solution:\n" + out[-1500:])
        for mu in mutants:
            target = ws.path / mu.path
            original = target.read_text()
            lines = original.splitlines(keepends=True)
            if lines[mu.line - 1].rstrip("\n") != mu.original:
                mu.status = "invalid"
                continue
            lines[mu.line - 1] = mu.mutated + ("\n" if lines[mu.line - 1].endswith("\n") else "")
            mutated_src = "".join(lines)
            try:
                ast.parse(mutated_src)
            except SyntaxError:
                mu.status = "invalid"
                continue
            target.write_text(mutated_src)
            rc, _ = ws.pytest(targets, extra=("-x",), timeout=300)
            mu.status = "killed" if rc != 0 else "survived"
            target.write_text(original)

    killed = sum(m.status == "killed" for m in mutants)
    survived = [m for m in mutants if m.status == "survived"]
    valid = killed + len(survived)
    return {"mutants_total": len(mutants), "valid": valid, "killed": killed, "survived": len(survived),
            "invalid": len(mutants) - valid, "score": (killed / valid) if valid else None,
            "survivors": [asdict(m) for m in survived]}
