"""Stage 3 - author a task: instruction, reference solution (as edits -> patch) and tests, with repair loops."""
from __future__ import annotations

import ast
import re
import tempfile
from pathlib import Path

from .package import TaskDraft
from .runners import RepoProfile, Workspace, git


class EditError(Exception):
    pass


class AuthoringFailed(Exception):
    pass


# ---------------------------------------------------------------- code context for the LLM
def _qualified_spans(source: str) -> dict[str, tuple[int, int]]:
    spans, tree = {}, ast.parse(source)

    def visit(node, prefix=""):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                name = prefix + child.name
                spans[name] = (child.lineno, child.end_lineno)
                visit(child, name + ".")

    visit(tree)
    return spans


def outline(repo_dir, files: list[str]) -> str:
    lines = []
    for f in files:
        p = Path(repo_dir) / f
        if p.exists() and f.endswith(".py"):
            lines.append(f"## {f}")
            lines += [f"  {name}  (lines {a}-{b})" for name, (a, b) in _qualified_spans(p.read_text()).items()]
    return "\n".join(lines)


def extract_symbols(repo_dir, wanted: list[dict]) -> str:
    """Source of requested ``{"path":..., "symbol": "Class.method"}`` items, with line numbers."""
    out = []
    if isinstance(wanted, dict):
        wanted = [wanted]
    for w in wanted or []:
        if not isinstance(w, dict) or "path" not in w or "symbol" not in w:
            continue
        p = Path(repo_dir) / w["path"]
        if not p.exists():
            continue
        src = p.read_text()
        span = _qualified_spans(src).get(w["symbol"])
        if span:
            body = src.splitlines()[span[0] - 1:span[1]]
            out.append(f"### {w['path']} :: {w['symbol']}\n" + "\n".join(body))
    return "\n\n".join(out)


# ---------------------------------------------------------------- applying edits
def apply_edits(root, edits: list[dict]) -> None:
    if isinstance(edits, dict):
        edits = [edits]
    if not isinstance(edits, list) or not edits or not all(isinstance(e, dict) and {"path", "old", "new"} <= e.keys() for e in edits):
        raise EditError("edits must be a non-empty list of {path, old, new} objects")
    for e in edits:
        if not e["old"]:
            raise EditError(f"'old' text must be non-empty for {e['path']}")
        path = Path(root) / e["path"]
        if not path.exists():
            raise EditError(f"{e['path']} does not exist")
        text = path.read_text()
        count = text.count(e["old"])
        if count != 1:
            raise EditError(f"'old' text must match exactly once in {e['path']} (found {count}): {e['old'][:80]!r}")
        path.write_text(text.replace(e["old"], e["new"], 1))


def build_patch(repo_dir, profile: RepoProfile, edits: list[dict]) -> str:
    with Workspace(repo_dir, profile) as ws:
        apply_edits(ws.path, edits)
        patch = git(ws.path, "diff")
    if not patch.strip():
        raise EditError("edits produced an empty diff")
    return patch


def run_feature_tests(repo_dir, profile: RepoProfile, patch: str, test_name: str, test_src: str, timeout=300):
    """Run only the feature file against repo+patch. Returns (returncode, output)."""
    try:
        ast.parse(test_src)
    except SyntaxError as exc:
        return 2, f"SyntaxError in tests: {exc}"
    with tempfile.TemporaryDirectory() as tmp:
        tfile, pfile = Path(tmp) / test_name, Path(tmp) / "p.patch"
        tfile.write_text(test_src, encoding="utf-8", newline="\n")
        pfile.write_text(patch, encoding="utf-8", newline="\n")
        with Workspace(repo_dir, profile, [tfile], pfile) as ws:
            return ws.pytest([f"{profile.test_dir}/{test_name}"], timeout=timeout)


# ---------------------------------------------------------------- prompts
INSTRUCTION_SYSTEM = """You write the task statement (instruction.md) shown to an AI coding agent that must implement a
feature in a repository it can see. It is the ONLY thing the agent reads, and hidden tests will be derived from it, so:
- State the exact interface (names, signatures, defaults) and EVERY observable behaviour, edge case and error message
  that a test could check, using exact strings where they matter. Number the behaviours.
- Do not describe where or how to implement it, and never mention tests or a reference solution.
- Include a Constraints section (existing behaviour and tests must keep passing; list outputs that must not change).
- Markdown, under 90 lines, precise rather than chatty."""

EDITS_SYSTEM = """You implement the feature in the repository as minimal, idiomatic, well-documented changes
(include docstrings and a `.. versionadded::`-style note where the codebase does so). Return edits as JSON:
a list of {"path": str, "old": str, "new": str}. `old` must be copied VERBATIM from the provided code and occur exactly
once in that file; keep `old` short but unique. Do not edit tests. Do not change existing behaviour."""

TESTS_SYSTEM = """You write pytest feature tests from a task statement ALONE (you have not seen any implementation).
Rules:
- Test only behaviour the statement specifies; exact strings only where the statement fixes them.
- Cover every numbered behaviour, plus edge cases the statement implies; use at least 12 test functions.
- Each test must FAIL when the feature is absent: start with a positive control that uses the new interface so a
  mere TypeError/AttributeError from an unknown name can never make a test pass by accident.
- Public API / CLI behaviour only (click.testing.CliRunner is fine). Deterministic: no network, sleeps, or timing.
- Output a complete Python file; no explanations."""

REPAIR_SYSTEM = """A task consists of: a statement, a reference implementation (edits) and tests. The statement is the
source of truth. Given failing test output or an edit error, decide whether the implementation, the tests, or both
are wrong relative to the statement, and fix them. Each edit's `old` must be a non-empty verbatim snippet occurring
exactly once in its file from Existing code. Return JSON:
{"diagnosis": "patch"|"tests"|"both", "edits": [full replacement edit list] or null, "tests": "full file" or null}."""


def write_instruction(llm, idea: dict) -> str:
    user = f"Feature idea:\n{idea}\n\nWrite instruction.md."
    return llm.complete(INSTRUCTION_SYSTEM, user, stage="instruction", max_tokens=3000).strip()


def _propose_edits_with_code(llm, repo_dir, profile: RepoProfile, idea: dict, instruction: str) -> tuple[list[dict], str]:
    files = [f for f in idea.get("files_touched", []) if f.endswith(".py")] or [f"{profile.src_dir}/{profile.name}/core.py"]
    files = [f if f.startswith(profile.src_dir) else f"{profile.src_dir}/{profile.name}/{Path(f).name}" for f in files]
    wanted = llm.json("Pick the existing functions/classes you need to read to implement the feature. "
                      'Return a list of {"path": str, "symbol": "Class.method" or "function"} (at most 8).',
                      f"Statement:\n{instruction}\n\nOutline:\n{outline(repo_dir, files)}", stage="locate", max_tokens=800)
    code = extract_symbols(repo_dir, wanted)
    if not code:
        code = "\n".join(f"### {f}\n" + "\n".join((Path(repo_dir) / f).read_text().splitlines()[:120])
                         for f in files if (Path(repo_dir) / f).exists())
    edits = llm.json(EDITS_SYSTEM, f"Statement:\n{instruction}\n\nExisting code:\n{code}", stage="edits", max_tokens=8000)
    return ([edits] if isinstance(edits, dict) else edits), code


def propose_edits(llm, repo_dir, profile: RepoProfile, idea: dict, instruction: str) -> list[dict]:
    return _propose_edits_with_code(llm, repo_dir, profile, idea, instruction)[0]


def write_tests(llm, instruction: str, slug: str) -> str:
    text = llm.complete(TESTS_SYSTEM, f"Statement:\n{instruction}\n\nTest file for task '{slug}'.", stage="tests", max_tokens=8000)
    fence = re.search(r"```(?:python)?\n(.*?)```", text, re.S)
    return (fence.group(1) if fence else text).strip() + "\n"


def author_task(llm, repo_dir, profile: RepoProfile, idea: dict, max_rounds: int = 4, log=print) -> TaskDraft:
    slug = idea["slug"]
    test_name = f"test_feature_{slug.removeprefix(profile.name + '-').replace('-', '_')}.py"
    instruction = write_instruction(llm, idea)
    edits, code = _propose_edits_with_code(llm, repo_dir, profile, idea, instruction)
    tests = write_tests(llm, instruction, slug)
    feedback = None
    for rnd in range(1, max_rounds + 1):
        try:
            patch = build_patch(repo_dir, profile, edits)
        except EditError as exc:
            log(f"  round {rnd}: edit error: {exc}")
            feedback = f"The edits could not be applied: {exc}"
        else:
            rc, out = run_feature_tests(repo_dir, profile, patch, test_name, tests)
            if rc == 0:
                log(f"  round {rnd}: reference solution passes its feature tests")
                return TaskDraft(slug=slug, title=idea.get("title", slug), subsystem=idea.get("subsystem", ""),
                                 summary=idea["summary"], instruction=instruction, patch=patch,
                                 test_files={test_name: tests}, keywords=[idea.get("subsystem", "")])
            log(f"  round {rnd}: feature tests fail with the reference solution; repairing")
            feedback = f"Failing pytest output:\n{out[-4000:]}"
        fix = llm.json(REPAIR_SYSTEM, f"Statement:\n{instruction}\n\nExisting code:\n{code[:6000]}\n\n"
                                      f"Edits:\n{edits}\n\nTests:\n{tests}\n\n{feedback}",
                       stage="repair", max_tokens=9000)
        if isinstance(fix, dict):
            edits = fix.get("edits") or edits
            tests = fix.get("tests") or tests
        elif isinstance(fix, list):
            edits = fix
    raise AuthoringFailed(f"{slug}: could not reach a consistent solution + tests in {max_rounds} rounds")
