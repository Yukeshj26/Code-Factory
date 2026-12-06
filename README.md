# SpecForge — a self-validating task factory for Harbor (Track 1)

SpecForge reads a local clone of **pallets/click** (pinned to tag `8.5.1`, commit
`cf19179e8e2fd54c601378cec9e0d21bb12b6fb1`) and produces realistic **feature-development** task
packages in Harbor 0.25.x format. It does not just generate tasks — it *proves* each one is valid,
novel, fair and hard to game before accepting it.

```
ideate → novelty gate → author (instruction · patch · tests) → validate → spec↔test audit
       → mutation testing + hardening → evidence report   (+ Harbor nop/oracle, blind-solve)
```

## Requirements
Python ≥ 3.10, Git, Docker (running), `ANTHROPIC_API_KEY` in the environment (for `generate`).

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[harbor,dev]"            # installs specforge + harbor==0.25.*
specforge init --tag 8.5.1                # clones pallets/click into work/click, checks the baseline
```

## Run the whole factory
```bash
export ANTHROPIC_API_KEY=...              # optional: export SPECFORGE_MODEL=<model>
specforge generate --n 5 --docker --harbor --blind     # 5 accepted tasks -> tasks/, REPORT.md, evidence/
```
* `--docker` classifies fail_to_pass / pass_to_pass **inside each task image** (recommended for submission).
* `--harbor` additionally runs the judges' two checks through Harbor and gates on them.
* `--blind` runs an independent agent (`claude-code` via Harbor) that sees only `instruction.md`.
* Without those flags everything runs on the host (fast iteration); Harbor/Docker stays the final authority.

Useful single commands:

| command | purpose |
|---|---|
| `specforge assemble drafts/<slug> --docker` | validate a hand-written draft and build its package |
| `specforge validate tasks/<slug> [--harbor]` | nop → 0.0, oracle → 1.0 |
| `specforge mutate tasks/<slug>` | mutation score of the task's tests |
| `specforge check tasks/<slug>` | load the package with Harbor's own `Task` model |
| `specforge report` | rebuild `REPORT.md` from `evidence/` |

The exact judge commands are:
```bash
harbor run -p tasks/<slug> -a nop    -k 1 -o out/nop    --no-delete -y   # expect reward 0.0
harbor run -p tasks/<slug> -a oracle -k 1 -o out/oracle --no-delete -y   # expect reward 1.0
```

## Task package layout (per task)
```
instruction.md                 only file the evaluated agent sees
solution/solve.sh, solution.patch   reference implementation (oracle applies it)
tests/test.sh, grade.py        verifier; writes /logs/verifier/reward.txt
tests/fail_to_pass.json, pass_to_pass.json, test_feature_*.py
environment/Dockerfile         builds click at the recorded commit (installs git, less)
task.toml                      repository, base_commit (full 40-char hash), license, difficulty
```
Reward: any `pass_to_pass` failure → 0.0; otherwise the share of `fail_to_pass` passing.

## Status of this repository
* **Golden task `tasks/click-exclusive-options`** (mutually exclusive option groups): built by hand with the same
  templates the pipeline uses. Verified on the host: nop = 0.0, oracle = 1.0 (real `solve.sh`/`test.sh`),
  25 fail_to_pass / 2410 pass_to_pass, mutation score 19/19, loads with Harbor 0.25.0's `Task` model.
* **Not yet executed:** Docker builds and `harbor run` (no Docker where this was written), and the LLM stages against the
  live API (they are covered by a scripted-LLM end-to-end test: `SPECFORGE_TEST_REPO=work/click pytest tests/`).
* Before submitting, regenerate with `--docker --harbor` so the test lists are computed in the real image,
  then keep the logs under `evidence/` and `work/harbor_runs/` as validation evidence.
* Only `pallets/click` has a repo profile; `zod`/`jsoncpp` would need a new `RepoProfile` plus runner command.
