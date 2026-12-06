"""Stage 2 - novelty gate: prove the feature does not already exist (here or upstream)."""
from __future__ import annotations

import re
from pathlib import Path

from .runners import git

GENERIC = {"click", "option", "options", "command", "commands", "group", "value", "values", "param", "params",
           "string", "default", "none", "true", "false", "return", "class", "import", "self", "name", "type",
           "types", "error", "usage", "context", "callback", "argument", "arguments", "parameter", "parameters"}


def candidate_terms(idea: dict, limit: int = 8) -> list[str]:
    """Distinctive identifiers from the API sketch (what a duplicate feature would be called)."""
    text = " ".join([str(idea.get("api_sketch", "")), idea.get("title", "")])
    terms = []
    for t in re.findall(r"[A-Za-z_][A-Za-z0-9_]{4,}", text):
        if t.lower() not in GENERIC and t not in terms:
            terms.append(t)
    return terms[:limit]


def _refs(repo: Path) -> list[str]:
    refs = ["HEAD"]
    for ref in ("origin/main", "origin/stable", "origin/master"):
        if git(repo, "rev-parse", "--verify", "--quiet", ref, check=False).strip():
            refs.append(ref)
    return refs


def gather_evidence(repo_dir, idea: dict) -> dict:
    repo, hits = Path(repo_dir), {}
    for term in candidate_terms(idea):
        found = []
        for ref in _refs(repo):
            out = git(repo, "grep", "-n", "-i", "-w", "-e", term, ref, "--", "src", "docs", "CHANGES.rst", check=False)
            found += out.splitlines()[:3]
        log = git(repo, "log", "--all", "-i", "--oneline", "-n", "3", f"--grep={term}", check=False).splitlines()
        if found or log:
            hits[term] = {"code": found[:6], "history": log}
    return hits


JUDGE_SYSTEM = """You decide whether a proposed feature ALREADY EXISTS in a library (in the checked-out version or
upstream). You get the proposal and search hits for its distinctive identifiers. Matches on generic words do not
count; the question is whether the same user-visible capability exists."""


def check(llm, repo_dir, idea: dict) -> dict:
    hits = gather_evidence(repo_dir, idea)
    if not hits:
        return {"novel": True, "reason": "no occurrence of any distinctive identifier in source, docs, changelog or history", "hits": {}}
    verdict = llm.json(JUDGE_SYSTEM, f"Proposal:\n{idea}\n\nSearch hits:\n{hits}\n\n"
                       'Return {"exists_upstream": bool, "reason": str}.', stage="novelty", max_tokens=600)
    return {"novel": not verdict.get("exists_upstream", False), "reason": verdict.get("reason", ""), "hits": hits}
