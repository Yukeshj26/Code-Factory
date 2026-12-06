"""End-to-end test of the factory with a scripted LLM (no API key needed).

Requires a click checkout at the base tag:  SPECFORGE_TEST_REPO=/path/to/click pytest tests/
"""
import json
import os
from pathlib import Path

import pytest

from specforge.audit import remove_tests
from specforge.author import apply_edits, EditError
from specforge.ideate import diversify
from specforge.llm import extract_json
from specforge.package import TaskDraft
from specforge.pipeline import Options, generate
from specforge.runners import CLICK

ROOT = Path(__file__).resolve().parent.parent
REPO = os.environ.get("SPECFORGE_TEST_REPO", "")
DRAFT = TaskDraft.load(ROOT / "drafts" / "click-exclusive-options")

EDITS = [
    {"path": "src/click/core.py",
     "old": "        show_envvar: bool = False,\n        deprecated: bool | str = False,\n        **attrs: t.Any,\n    ) -> None:",
     "new": "        show_envvar: bool = False,\n        deprecated: bool | str = False,\n        exclusive_group: str | None = None,\n        **attrs: t.Any,\n    ) -> None:"},
    {"path": "src/click/core.py",
     "old": "        # Phase 1: prompt-related attributes.",
     "new": "        if exclusive_group is not None and (\n            not isinstance(exclusive_group, str) or not exclusive_group\n        ):\n            raise TypeError(\"'exclusive_group' must be a non-empty string or None.\")\n\n        self.exclusive_group = exclusive_group\n\n        # Phase 1: prompt-related attributes."},
]


FULL_EDITS = EDITS + [
    {"path": "src/click/core.py",
     "old": "            _, args = param.handle_parse_result(ctx, opts, args)\n\n        # We now have all parameters' values into",
     "new": "            _, args = param.handle_parse_result(ctx, opts, args)\n\n        self._check_exclusive_groups(ctx)\n\n        # We now have all parameters' values into"},
    {"path": "src/click/core.py",
     "old": "    def invoke(self, ctx: Context) -> t.Any:\n        \"\"\"Given a context, this invokes the attached callback (if it exists)\n        in the right way.\n        \"\"\"\n        if self.deprecated:",
     "new": "    def _check_exclusive_groups(self, ctx: Context) -> None:\n        if ctx.resilient_parsing:\n            return\n\n        seen: dict[str, Option] = {}\n\n        for param in self.get_params(ctx):\n            group = getattr(param, \"exclusive_group\", None)\n\n            if group is None or not isinstance(param, Option) or param.name is None:\n                continue\n\n            if ctx.get_parameter_source(param.name) is not ParameterSource.COMMANDLINE:\n                continue\n\n            first = seen.setdefault(group, param)\n\n            if first is not param:\n                raise UsageError(\n                    _(\"Options {first!r} and {second!r} are mutually exclusive.\").format(\n                        first=first.opts[0], second=param.opts[0]\n                    ),\n                    ctx=ctx,\n                )\n\n    def invoke(self, ctx: Context) -> t.Any:\n        \"\"\"Given a context, this invokes the attached callback (if it exists)\n        in the right way.\n        \"\"\"\n        if self.deprecated:"},
]


class FakeLLM:
    usage = {"calls": 0}

    def __init__(self):
        self.stages = []

    def json(self, system, user, stage="", **kw):
        self.stages.append(stage)
        if stage == "novelty":
            return {"exists_upstream": False, "reason": "no such feature"}
        if stage == "locate":
            return [{"path": "src/click/core.py", "symbol": "Option.__init__"}]
        if stage == "edits":
            return EDITS
        if stage == "repair":  # the first attempt only had half of the implementation
            return {"diagnosis": "patch", "edits": FULL_EDITS, "tests": None}
        if stage == "audit":
            return {"tests": [{"name": "test_attribute_is_exposed", "justification": "req 1", "unspecified": False}], "uncovered": []}
        raise AssertionError(f"unexpected json stage {stage}")

    def complete(self, system, user, stage="", **kw):
        self.stages.append(stage)
        if stage == "instruction":
            return DRAFT.instruction
        if stage in ("tests", "harden"):
            return "```python\n" + next(iter(DRAFT.test_files.values())) + "```"
        raise AssertionError(f"unexpected stage {stage}")


def test_extract_json_handles_fences_and_chatter():
    assert extract_json('Sure!\n```json\n{"a": [1, 2]}\n```') == {"a": [1, 2]}
    assert extract_json("noise [1,2,3] tail") == [1, 2, 3]


def test_diversify_prefers_distinct_subsystems():
    ideas = [{"slug": "a", "subsystem": "parser", "title": "x y z w", "summary": "alpha beta gamma delta"},
             {"slug": "b", "subsystem": "parser", "title": "x y z w", "summary": "alpha beta gamma delta"},
             {"slug": "c", "subsystem": "types", "title": "q", "summary": "epsilon zeta theta iota"}]
    assert [i["slug"] for i in diversify(ideas, 2)] == ["a", "c"]


def test_remove_tests_drops_decorated_functions():
    src = "import pytest\n\n@pytest.mark.parametrize('x', [1])\ndef test_a(x):\n    assert x\n\n\ndef test_b():\n    pass\n"
    out = remove_tests(src, {"test_a"})
    assert "test_a" not in out and "def test_b" in out


def test_apply_edits_requires_unique_match(tmp_path):
    (tmp_path / "f.py").write_text("a\na\n")
    with pytest.raises(EditError):
        apply_edits(tmp_path, [{"path": "f.py", "old": "a", "new": "b"}])


@pytest.mark.skipif(not REPO, reason="set SPECFORGE_TEST_REPO to a click checkout at tag 8.5.1")
def test_factory_end_to_end_with_scripted_llm(tmp_path):
    ideas = tmp_path / "ideas.json"
    ideas.write_text(json.dumps([{"slug": "click-exclusive-options", "subsystem": "parser", "title": "Exclusive option groups",
                                  "summary": DRAFT.summary, "behaviours": ["conflict -> error"],
                                  "api_sketch": "Option(exclusive_group=...)", "files_touched": ["src/click/core.py"]}]))
    opts = Options(repo_dir=REPO, out_dir=str(tmp_path / "tasks"), work_dir=str(tmp_path / "work"), n=1,
                   ideas_file=str(ideas), mutation_limit=6)
    llm = FakeLLM()
    results = generate(llm, CLICK, opts, log=lambda *_: None)
    assert results[0]["accepted"], results[0]
    task = tmp_path / "tasks" / "click-exclusive-options"
    assert {p.name for p in task.iterdir()} == {"instruction.md", "solution", "tests", "environment", "task.toml"}
    assert results[0]["local_validation"]["nop"] == 0.0 and results[0]["local_validation"]["oracle"] == 1.0
    assert "repair" in llm.stages, "the repair loop should have fixed the incomplete first attempt"
    assert "novelty" in llm.stages and "instruction" in llm.stages and "audit" in llm.stages
