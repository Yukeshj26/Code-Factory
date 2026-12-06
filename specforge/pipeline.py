"""The task factory: ideate -> novelty -> author -> validate -> audit -> harden -> evidence."""
from __future__ import annotations

import json
import shutil
import time
from dataclasses import dataclass
from pathlib import Path

from . import audit, author, ideate, novelty
from .mutate import run_mutation
from .package import TaskDraft, assemble, check_with_harbor
from .runners import RepoProfile
from .validate import blind_solve, harbor_validate, local_validate


@dataclass
class Options:
    repo_dir: str
    out_dir: str = "tasks"
    work_dir: str = "work"
    n: int = 5
    ideas_file: str | None = None
    docker: bool = False          # classify tests inside the task image
    harbor: bool = False          # run the real nop/oracle checks through Harbor
    blind: bool = False           # run an independent agent through Harbor
    blind_k: int = 3
    blind_agent: str = "claude-code"
    blind_model: str | None = None
    mutation_threshold: float = 0.8
    mutation_limit: int = 40
    max_rounds: int = 4
    author_name: str = "SpecForge"


def evaluate_task(task_dir, repo_dir, profile: RepoProfile, opts: Options, evidence_dir) -> dict:
    """Collect all validation evidence for one assembled task."""
    task_dir, slug = Path(task_dir), Path(task_dir).name
    ev = {"slug": slug, "created": time.strftime("%Y-%m-%d %H:%M:%S")}
    ev["schema_check"] = check_with_harbor(task_dir) or "ok"
    ev["local_validation"] = local_validate(task_dir, repo_dir, profile)
    ev["mutation"] = run_mutation(task_dir, repo_dir, profile, limit=opts.mutation_limit)
    ev["tests"] = {"fail_to_pass": len(json.loads((task_dir / "tests/fail_to_pass.json").read_text())),
                   "pass_to_pass": len(json.loads((task_dir / "tests/pass_to_pass.json").read_text()))}
    runs = Path(opts.work_dir) / "harbor_runs" / slug
    if opts.harbor:
        ev["harbor_validation"] = harbor_validate(task_dir, runs)
    if opts.blind:
        ev["blind_solve"] = blind_solve(task_dir, runs, opts.blind_agent, opts.blind_model, opts.blind_k)
    ms = ev["mutation"]["score"]
    val_ok = ev["harbor_validation"]["ok"] if opts.harbor else ev["local_validation"]["ok"]
    ev["accepted"] = (ev["schema_check"] == "ok" and val_ok
                      and (ms is None or ms >= opts.mutation_threshold))
    Path(evidence_dir).mkdir(parents=True, exist_ok=True)
    (Path(evidence_dir) / f"{slug}.json").write_text(json.dumps(ev, indent=2))
    return ev


def _reassemble(draft, opts, profile, log):
    task, c = assemble(draft, opts.repo_dir, opts.out_dir, profile, docker=opts.docker, author=opts.author_name)
    if task is None:
        log(f"  validation failed: {c.errors}")
    return task, c


def process_idea(llm, idea: dict, profile: RepoProfile, opts: Options, log=print) -> dict:
    """Run one idea through every gate. Returns an evidence dict (accepted or rejected)."""
    slug = idea["slug"]
    evidence_dir = Path(opts.out_dir).parent / "evidence"
    trail = {"slug": slug, "idea": idea, "stages": []}

    nov = novelty.check(llm, opts.repo_dir, idea)
    trail["novelty"] = nov
    if not nov["novel"]:
        log(f"  rejected (already exists): {nov['reason']}")
        return {**trail, "accepted": False, "rejected_because": "not novel"}

    try:
        draft = author.author_task(llm, opts.repo_dir, profile, idea, opts.max_rounds, log)
    except author.AuthoringFailed as exc:
        log(f"  rejected: {exc}")
        return {**trail, "accepted": False, "rejected_because": str(exc)}

    task, cls = _reassemble(draft, opts, profile, log)
    if task is None:
        return {**trail, "accepted": False, "rejected_because": "; ".join(cls.errors)}
    trail["stages"].append({"stage": "assemble", "fail_to_pass": len(cls.fail_to_pass), "warnings": cls.warnings})

    # --- spec <-> test traceability: drop tests that assert unspecified behaviour
    tests_name = next(iter(draft.test_files))
    report = audit.traceability(llm, draft.instruction, draft.test_files[tests_name])
    new_src, removed = audit.apply_audit(draft.test_files[tests_name], report)
    uncovered = report.get("uncovered", [])
    trail["audit"] = {"removed_unspecified": removed, "uncovered_requirements": uncovered}
    if removed:
        log(f"  audit removed {len(removed)} test(s) that assert unspecified behaviour")
        draft.test_files[tests_name] = new_src

    # --- mutation-driven hardening (one round), then final assembly
    task, cls = _reassemble(draft, opts, profile, log)
    if task is None:
        return {**trail, "accepted": False, "rejected_because": "; ".join(cls.errors)}
    mut = run_mutation(task, opts.repo_dir, profile, limit=opts.mutation_limit)
    trail["mutation_before_hardening"] = {k: v for k, v in mut.items() if k != "survivors"}
    if (mut["survivors"] or uncovered) and (mut["score"] is None or mut["score"] < 1.0 or uncovered):
        log(f"  hardening tests against {len(mut['survivors'])} surviving mutant(s)")
        hardened = audit.harden_tests(llm, draft.instruction, draft.test_files[tests_name], mut["survivors"], uncovered)
        candidate = TaskDraft(**{**draft.__dict__, "test_files": {tests_name: hardened}})
        task2, cls2 = _reassemble(candidate, opts, profile, log)
        if task2 is not None:
            draft, task = candidate, task2
        else:
            log("  hardened tests rejected; keeping previous tests")
            task, _ = _reassemble(draft, opts, profile, log)

    ev = evaluate_task(task, opts.repo_dir, profile, opts, evidence_dir)
    ev.update({k: v for k, v in trail.items() if k != "slug"})
    Path(evidence_dir, f"{slug}.json").write_text(json.dumps(ev, indent=2))
    drafts = Path(opts.work_dir) / "drafts"
    draft.save(drafts / slug)
    return ev


def generate(llm, profile: RepoProfile, opts: Options, log=print) -> list[dict]:
    """Produce ``opts.n`` accepted, mutually different tasks from the repository."""
    if opts.ideas_file:
        ideas = json.loads(Path(opts.ideas_file).read_text())
    else:
        ideas = ideate.ideate(llm, opts.repo_dir, profile, opts.n * 2)
    ideas = ideate.diversify(ideas, len(ideas))
    log(f"{len(ideas)} candidate idea(s) after de-duplication")
    results, accepted = [], 0
    for idea in ideas:
        if accepted >= opts.n:
            break
        log(f"\n[{accepted}/{opts.n}] {idea['slug']} ({idea.get('subsystem')})")
        try:
            ev = process_idea(llm, idea, profile, opts, log)
        except Exception as exc:  # noqa: BLE001 - a failed idea must never stop the factory
            log(f"  crashed: {type(exc).__name__}: {exc}")
            ev = {"slug": idea["slug"], "accepted": False, "rejected_because": f"crash: {exc}"}
            shutil.rmtree(Path(opts.out_dir) / idea["slug"], ignore_errors=True)
        results.append(ev)
        accepted += bool(ev.get("accepted"))
    if accepted < opts.n:
        log(f"\nonly {accepted}/{opts.n} accepted - re-run with more ideas (--ideas) or a different seed")
    return results
