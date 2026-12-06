"""specforge command line."""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

from .package import TaskDraft, assemble, check_with_harbor
from .pipeline import Options, evaluate_task, generate
from .report import render
from .runners import PROFILES, baseline_pass_to_pass, LocalRunner, git


def _opts(a) -> Options:
    keys = Options.__dataclass_fields__.keys()
    return Options(**{k: v for k, v in vars(a).items() if k in keys and v is not None})


def cmd_init(a):
    repo = Path(a.repo_dir)
    profile = PROFILES[a.repo]
    if not repo.exists():
        subprocess.run(["git", "clone", profile.url, str(repo)], check=True)
    git(repo, "checkout", "--detach", a.tag)
    commit = git(repo, "rev-parse", "HEAD").strip()
    print(f"{profile.name} @ {a.tag} = {commit}")
    n = len(baseline_pass_to_pass(LocalRunner(repo, profile)))
    print(f"baseline: {n} tests pass on the untouched checkout (stable across 2 runs)")


def cmd_assemble(a):
    profile, opts = PROFILES[a.repo], _opts(a)
    task, c = assemble(TaskDraft.load(a.draft), a.repo_dir, a.out_dir, profile, docker=a.docker)
    if task is None:
        sys.exit("draft rejected:\n  " + "\n  ".join(c.errors))
    print(f"assembled {task}  (f2p={len(c.fail_to_pass)}, p2p={len(c.pass_to_pass)})")
    for w in c.warnings:
        print("  warning:", w)
    ev = evaluate_task(task, a.repo_dir, profile, opts, Path(a.out_dir).parent / "evidence")
    print(json.dumps({k: ev[k] for k in ("schema_check", "local_validation", "accepted")}, indent=1))
    print(f"mutation: {ev['mutation']['killed']}/{ev['mutation']['valid']} killed")


def cmd_validate(a):
    from .validate import harbor_validate, local_validate
    res = harbor_validate(a.task, Path(a.work_dir) / "harbor_runs" / Path(a.task).name) if a.harbor \
        else local_validate(a.task, a.repo_dir, PROFILES[a.repo])
    print(json.dumps(res, indent=1))
    sys.exit(0 if res["ok"] else 1)


def cmd_check(a):
    err = check_with_harbor(a.task)
    print(err or "ok: Harbor loads the task package")
    sys.exit(1 if err else 0)


def cmd_mutate(a):
    from .mutate import run_mutation
    r = run_mutation(a.task, a.repo_dir, PROFILES[a.repo])
    print(json.dumps({k: v for k, v in r.items() if k != "survivors"}, indent=1))
    for s in r["survivors"]:
        print(f"SURVIVED {s['path']}:{s['line']} [{s['operator']}] {s['original'].strip()}  ->  {s['mutated'].strip()}")


def cmd_generate(a):
    from .llm import LLM
    profile, opts = PROFILES[a.repo], _opts(a)
    llm = LLM(a.model, log_path=Path(a.work_dir) / "llm_log.jsonl")
    results = generate(llm, profile, opts)
    evidence = Path(a.out_dir).parent / "evidence"
    Path("REPORT.md").write_text(render(evidence, llm.usage))
    ok = sum(1 for r in results if r.get("accepted"))
    print(f"\n{ok}/{opts.n} tasks accepted. Report: REPORT.md   Model usage: {llm.usage}")
    sys.exit(0 if ok >= opts.n else 1)


def cmd_report(a):
    Path(a.output).write_text(render(a.evidence))
    print("wrote", a.output)


def main(argv=None):
    p = argparse.ArgumentParser(prog="specforge", description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp, repo_dir=True):
        sp.add_argument("--repo", default="click", choices=sorted(PROFILES))
        if repo_dir:
            sp.add_argument("--repo-dir", default="work/click")

    s = sub.add_parser("init", help="clone the repo and check out the base tag"); common(s)
    s.add_argument("--tag", default="8.5.1"); s.set_defaults(fn=cmd_init)

    s = sub.add_parser("assemble", help="validate a hand-written draft and build its Harbor package"); common(s)
    s.add_argument("draft"); s.add_argument("--out-dir", default="tasks"); s.add_argument("--work-dir", default="work")
    s.add_argument("--docker", action="store_true"); s.add_argument("--harbor", action="store_true")
    s.set_defaults(fn=cmd_assemble)

    s = sub.add_parser("validate", help="nop -> 0.0 / oracle -> 1.0"); common(s)
    s.add_argument("task"); s.add_argument("--harbor", action="store_true"); s.add_argument("--work-dir", default="work")
    s.set_defaults(fn=cmd_validate)

    s = sub.add_parser("check", help="load a package with Harbor's own Task model")
    s.add_argument("task"); s.set_defaults(fn=cmd_check)

    s = sub.add_parser("mutate", help="mutation-test a task's tests"); common(s)
    s.add_argument("task"); s.set_defaults(fn=cmd_mutate)

    s = sub.add_parser("generate", help="run the whole factory"); common(s)
    s.add_argument("--n", type=int, default=5); s.add_argument("--out-dir", default="tasks")
    s.add_argument("--work-dir", default="work"); s.add_argument("--ideas-file", dest="ideas_file")
    s.add_argument("--model"); s.add_argument("--docker", action="store_true")
    s.add_argument("--harbor", action="store_true"); s.add_argument("--blind", action="store_true")
    s.add_argument("--blind-k", type=int, dest="blind_k"); s.add_argument("--blind-agent", dest="blind_agent")
    s.add_argument("--blind-model", dest="blind_model")
    s.set_defaults(fn=cmd_generate)

    s = sub.add_parser("report", help="render REPORT.md from evidence/")
    s.add_argument("--evidence", default="evidence"); s.add_argument("--output", default="REPORT.md")
    s.set_defaults(fn=cmd_report)

    args = p.parse_args(argv)
    args.fn(args)


if __name__ == "__main__":
    main()
