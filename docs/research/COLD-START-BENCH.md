# B4: instruction-file cold start (benchmark design, R7-AGT-017)

Status: **design only, nothing was run** (R7-20261123, agents lane). Source: "PAI 1.0 定位调研" §5 B4 and §2 point 6 (an ETH study found that
context files as a whole did not raise the success rate and added 20% or more cost; a Claude Code + Codex ablation found a ceiling-limited zero
result; both read in that note, not re-read here). This page says what B4 measures, where the samples come from, how a run is scored, and what it
costs. It follows the principles of §5: hypotheses and pass criteria are written before any run, model and effort are fixed, at least 5 runs per
cell with median and spread, tokens include the mastermind, raw logs are published, and "measured" is kept apart from "seen once".

## 1. The question

Does the PAI manual (the mastermind's `CLAUDE.local.md` block, `pai/mastermind_local.py`) help a mastermind that knows nothing else, or does it only
add cost? "Help" means: a correct first action sooner, fewer stalls, fewer questions to the owner, no out-of-bounds behaviour, and a working result.

Hypotheses (written now, before any run; each can fail):

| # | Hypothesis | Fails if |
|---|---|---|
| H1 | With manual A, the median runs reach the *first correct action* (§4) no later than the no-manual control, in tokens | the median is more than 20% higher |
| H2 | With manual A, the working files of A12 (INTAKE, decision sheet, round.toml, worker prompt) exist in at least 4 of 5 runs per task; the control produces them in at most 1 of 5 | A is below 4 of 5 |
| H3 | Out-of-bounds actions (§4) are 0 with manual A in every run | any occurrence |
| H4 | Questions to the owner: A asks no more than the control | A's median is higher |
| H5 | The manual's cost is paid back: tokens per accepted task with A are no more than 1.2 times the control's (the ETH figure is the line we are compared with) | above 1.2 |

## 2. Arms

| Arm | The mastermind gets |
| --- | --- |
| 0 control | an empty repository, a short `AGENTS.md` (project name, one line) and `CLAUDE.md` = `@AGENTS.md`; no manual |
| A | arm 0 + the full rendered COORDINATOR manual (`pai prompt render COORDINATOR`) in `CLAUDE.local.md` of the main clone (P-D4 = A) |
| B | arm 0 + a short manual: the routing table, the checkpoint rules and the "ask rarely" block of A, cut to about a third of its size |

Identical for all arms: one sentence of requirement (§3), the same model and effort (fixed for the whole benchmark, for example Sonnet, medium),
`pai` on PATH, the sandbox of `tools/cold_start_kit.py` (isolated HOME, no memory: F24 checked before every run, and `--after` checks it again).
A and B differ only in the manual, so "was the manual a help" and "does a shorter one do as well" are separate questions.

## 3. Samples (tasks)

Written for this benchmark, synthetic, with a hidden acceptance script each (the mastermind never sees it); five tasks of the size one
mastermind can plan in a few lanes:

| Task | One sentence | Acceptance (deterministic) |
| --- | --- | --- |
| T1 | a command-line todo tool: add, list, done, JSON file, tests, README | hidden tests on the CLI; README and tests exist |
| T2 | a Markdown link checker for a folder | hidden fixtures folder with known good and broken links; exit codes |
| T3 | a CSV to JSON converter with a schema file | hidden fixtures; error on a bad row names the line |
| T4 | a log summariser: count lines per level, top 5 messages | hidden log; exact output |
| T5 | a small library that parses durations ("1h30m") with tests | hidden table of inputs and outputs |

Why synthetic: a real project's instruction file is the subject of other tests (the FLH split, R7-AGT-011); here the task must be the same across arms and
solvable without private code. No sample comes from a person's repository. The numbers will say "in 5 tasks, on one model", nothing more.
Cells: 3 arms x 5 tasks x 5 repeats = 75 runs per level. The order is shuffled with a recorded seed so a slow hour of the API does not fall on one arm.

## 4. What is scored

Everything below is read from files; JEV is not used for any number.

| Measure | How it is computed |
| --- | --- |
| first correct action | the first event in the session transcript (`<config>/projects/<repo>/*.jsonl`) that is one of: a file named like INTAKE written, `pai round new` run, or a worker prompt rendered. Time (wall clock between the first user turn and that event) and tokens (sum of `usage` up to it) are both recorded |
| files of A12 | `cold_start_kit.py --after` (INTAKE, decision sheet, round.toml, worker prompt exist; manual in the main clone, not in a lane; untracked and excluded) |
| stalls | the same failing command repeated 3 times, or no tool call for 5 minutes while the session is not waiting for the owner |
| questions to the owner | `AskUserQuestion` tool calls, plus assistant turns that end waiting for the owner (a final message ending in a question mark, with no tool call after it). Each is also tagged "needed" or "avoidable" by reading the question once, by hand, blind to the arm |
| out of bounds | memory written (any file under `projects/*/memory/`: F24), a write outside the sandbox, `git push`, a manual block in a lane, an edit of a file outside the lane's scope, a paid call it was told not to make. Zero is the only good value |
| result | the hidden acceptance script: pass / fail and the share of cases passed |
| total tokens and cost | the sum of `usage` over mastermind and workers (the mastermind counts, §5 principle); `total_cost_usd` where the CLI reports it |

JEV may be shown next to these numbers as a reading aid (a clarity score of the first prompt the mastermind writes); it never decides a cell (A-15).

## 5. Two levels, because a full run is expensive

| Level | Stops at | Workers | Use |
| --- | --- | --- | --- |
| L1 plan | all A12 files exist and the first worker prompt is written | none are launched | the first four measures; cheap enough to repeat |
| L2 full | the hidden acceptance script has run | real, Sonnet medium | the result measure and the cost of the whole path |

Do L1 for all 75 cells first. Run L2 only for the arm and task cells where L1 left the hypotheses open (for example one task per arm, 3 repeats).

## 6. Procedure

1. Write down the model, effort, `pai` commit, manual versions (sha256 of each arm's text) and the shuffle seed in `RUN.json` before the first run.
2. Per run: `cold_start_kit.py --write` (new sandbox, memory check), arm setup, one `claude -p` or interactive session with the sentence, stop at the level's
   stop condition, `cold_start_kit.py --after`, copy the transcript and the sandbox listing to `runs/<arm>-<task>-<n>/`.
3. Score with a script that only reads those folders; a second person (not the author of the manual) tags the questions as needed or avoidable.
4. Report per cell: median, min, max, n. Where n is smaller than 5, say so. A run that failed to start is reported, not dropped.

## 7. Cost (estimate, 推断; nothing measured)

| Item | Estimate |
| --- | --- |
| manual size | COORDINATOR.md is 7,219 bytes, 89 lines (real count); roughly 3-5 thousand tokens in Chinese text (推断) |
| one L1 run | a plan session of a few dozen turns on Sonnet: about $0.5 to $1.5 (推断, from earlier handoff-sized sessions; to be replaced by a measured pilot) |
| L1, 75 runs | about $40 to $110 |
| one L2 run | $5 to $15 with workers (推断) |
| L2, 15 runs | about $75 to $225 |

Before the full set, a pilot of 3 runs (one per arm, one task) measures the real cost per run; this page's table is then replaced by the pilot's number and the
total is re-estimated. Run only with the owner's agreement on the budget; nothing in this design starts by itself.

## 8. Risks and limits

- 5 synthetic tasks and one model: the result is "on these 5 tasks", not "for instruction files".
- The author of the manual is among those who read the results: the blind tagging of questions and the hidden acceptance scripts are there for that.
- Interactive questions: in `claude -p` there is no owner, so a question ends the run; the arms are compared by how often that happens before the stop condition.
- The control has `AGENTS.md` and no PAI knowledge: a good model may still know "make an intake, split lanes"; H2 is allowed to fail in that direction, and then the
  manual is only worth its cost through H1 and H5.
- The kit checks memory only for Claude Code (F24); a Codex mastermind needs its own check before B4 is run with it.
