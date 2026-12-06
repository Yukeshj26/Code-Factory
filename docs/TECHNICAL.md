# Technical explanation

## Design goals
The judging criteria reward (1) a pipeline that runs repeatably in a standard Docker environment, (2) validity backed by
evidence, and (3) realistic, clear, varied tasks. Each stage exists to defend one of those.

## Stages and why they exist
| stage | module | what it does | failure it prevents |
|---|---|---|---|
| Ideation | `ideate.py` | asks the model for features per click subsystem; greedy selection by subsystem coverage and word-set Jaccard < 0.35 | five near-identical tasks |
| Novelty gate | `novelty.py` | greps source, docs, changelog and history of `HEAD` and `origin/main` for the idea's distinctive identifiers; a judge call reads the hits | features that already exist upstream |
| Authoring | `author.py` | instruction written first; tests written **from the instruction alone**; reference solution as verbatim search/replace edits turned into a `git diff`; repair loop (≤4 rounds) uses the instruction as source of truth | tests coupled to one implementation; unapplicable patches |
| Validation | `package.py`, `runners.py` | nop and oracle each run twice; `fail_to_pass` = fails in every nop run and passes in every oracle run; `pass_to_pass` = passes in every run of both | flaky or environment-dependent tests in the lists; patches that break existing tests |
| Audit | `audit.py` | every test must be justified by a sentence of the instruction; unjustified tests are removed, uncovered requirements reported | tests that check behaviour the agent could not know |
| Mutation | `mutate.py` | mutates each added source line (operators in `OPERATORS`), runs the feature tests; survivors feed `harden_tests` | tests that pass for wrong implementations |
| Harbor / blind | `validate.py` | real `harbor run` for nop/oracle; optional independent agent run | divergence between local and judged results |

## Key decisions and assumptions
* **Tests are derived from the instruction, not the patch.** If an independent implementation of the instruction can fail the
  tests, the task is unfair; deriving tests from the spec and then checking them against the patch makes disagreement visible.
* **Lists come from real runs.** The repo has a baseline failure on a host without `less`; computing `pass_to_pass` from the
  actual image (`--docker`) removes such tests instead of shipping a task whose oracle can never reach 1.0.
* **`task.toml`** uses Harbor schema 1.4; `base_commit` (40 hex chars) is stored under `[metadata]`.
* **The verifier is stdlib-only Python** (`grade.py`) so the task image needs nothing beyond the repo's own dependencies.
* **Reuse:** Harbor (task runner, `nop`/`oracle`/`claude-code` agents), pytest; mutation operators and diff parsing are our own.
* **Models:** the Anthropic API via `specforge/llm.py`; the model id comes from `SPECFORGE_MODEL` (default `claude-sonnet-5-5`)
  and every prompt/reply is logged to `work/llm_log.jsonl`. The blind-solve stage uses Harbor's `claude-code` agent.
  Declare the exact models used in the final submission.

## Task variation strategy
Candidates are spread over click's subsystems (parser, types, shell completion, help formatting, termui, testing, context).
The selection step rejects ideas whose title/summary/behaviours overlap another selected idea, so tasks differ in rules and
interactions rather than naming.

## Known limitations
* Mutation operators are line-level and syntactic; equivalent mutants are possible and are reported, not hidden.
* The novelty gate relies on identifier search plus a model judgement; it cannot see unreleased work outside the clone.
* Only the click profile exists. Authoring reads Python via `ast`; zod/jsoncpp would need new context extraction.
