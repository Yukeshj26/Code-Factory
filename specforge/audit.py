"""Stage 5 - spec-to-test traceability audit and mutation-driven test hardening."""
from __future__ import annotations

import ast
import re

TRACE_SYSTEM = """You audit pytest feature tests against the task statement agents will receive.
For every test function decide whether ALL of its assertions are justified by a sentence of the statement.
A test is `unspecified` if it asserts anything the statement does not state or imply (exact message text not given,
ordering not given, internal attributes, incidental formatting). Also list statement requirements that no test covers.
Return JSON: {"tests": [{"name": str, "justification": str, "unspecified": bool}], "uncovered": [str]}."""

HARDEN_SYSTEM = """You strengthen a pytest file. Surviving mutants are small deliberate bugs in the reference solution that
the tests failed to detect. For each survivor, add tests (or tighten existing ones) that would fail on that bug, but ONLY
by asserting behaviour the statement specifies. If a survivor is behaviourally equivalent to the original, ignore it.
Also add tests for the listed uncovered requirements. Keep all existing tests. Return the COMPLETE new Python test file only."""


def remove_tests(source: str, names: set[str]) -> str:
    """Delete top-level test functions by name (keeps everything else byte-for-byte)."""
    tree = ast.parse(source)
    lines = source.splitlines(keepends=True)
    drop = []
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name in names:
            start = min([node.lineno] + [d.lineno for d in node.decorator_list]) - 1
            drop.append((start, node.end_lineno))
    for start, end in sorted(drop, reverse=True):
        del lines[start:end]
    return "".join(lines)


def traceability(llm, instruction: str, tests_src: str) -> dict:
    return llm.json(TRACE_SYSTEM, f"Statement:\n{instruction}\n\nTests:\n{tests_src}", stage="audit", max_tokens=6000)


def apply_audit(tests_src: str, audit: dict) -> tuple[str, list[str]]:
    flagged = {t["name"] for t in audit.get("tests", []) if t.get("unspecified")}
    return (remove_tests(tests_src, flagged) if flagged else tests_src), sorted(flagged)


def harden_tests(llm, instruction: str, tests_src: str, survivors: list[dict], uncovered: list[str]) -> str:
    desc = "\n".join(f"- line {s['line']} [{s['operator']}]: `{s['original'].strip()}` -> `{s['mutated'].strip()}`" for s in survivors)
    text = llm.complete(HARDEN_SYSTEM, f"Statement:\n{instruction}\n\nCurrent tests:\n{tests_src}\n\n"
                        f"Surviving mutants:\n{desc or '(none)'}\n\nUncovered requirements:\n{uncovered or '(none)'}",
                        stage="harden", max_tokens=9000)
    fence = re.search(r"```(?:python)?\n(.*?)```", text, re.S)
    return (fence.group(1) if fence else text).strip() + "\n"
