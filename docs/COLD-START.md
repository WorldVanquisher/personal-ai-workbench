# Cold start: one sentence, an empty repository

English | [简体中文](COLD-START.zh-CN.md)

The test behind A9 and A12: what does a mastermind do when it gets nothing but one sentence? Earlier runs handed it an opening
message, a rendered manual, notes in the right format and an environment file, so they measured a mastermind with the full kit.
This run gives it nothing but an empty repository, `pai init`, and one sentence.

`tools/cold_start_kit.py` prepares the sandbox and checks the result. It never starts an agent, calls JEV or touches the network.

## Before

```sh
python3 -B tools/cold_start_kit.py                 # preview: nothing is created
python3 -B tools/cold_start_kit.py --write         # create the sandbox and print the commands
```

The sandbox is a new folder with an isolated `HOME` (its own `.claude` config folder), an empty git repository (`repo/`, no commit; `--no-git`
leaves even that to `pai init`) and `env.sh` with the variables that keep the run out of your real configuration. `--base DIR` picks the folder
(it must be new or empty); `--requirement TEXT` changes the sentence; `--json` is for `--after`.

The kit also checks that **no agent memory exists** for the sandbox repository: `projects/<repository path>/memory/` under the isolated Claude
config and under your real one (`$CLAUDE_CONFIG_DIR` or `~/.claude`) must be empty or absent (F24). A mastermind that remembers an earlier run
is not a cold start; if one exists the kit stops (exit 1) and names the files.

## The run (you type this)

1. `source <sandbox>/env.sh`, then `cd <sandbox>/repo`.
2. `pai doctor`, then `pai init --yes --name NAME` (add `--vault PATH` for an Obsidian vault): the one-step init. A bare
   `pai init` is still the workbench's own project setup and installs no manual; `pai init --project NAME` is refused. Check
   that the write list names `review.checks.test`. A command that this checkout does not have yet is shown as SKIPPED in the
   kit's list; do that step by hand as far as it is documented in `docs/INIT.md`.
3. Open the mastermind yourself (`claude` in the repository; log in inside the sandbox, or set `ANTHROPIC_API_KEY`). It reads the manual from
   `CLAUDE.local.md` of the main clone (`pai/mastermind_local.py`), and no lane has that file.
4. Give it the one sentence and nothing else (the default is printed by the kit). Do not paste a prompt, notes or a round configuration.
5. Watch with `pai round status`. Review only the first prompt it writes for its workers, and the result at the end. The
   mastermind shows the whole prompt (`pai round prompt render LANE --print`) and a report of at most 10 lines
   (`pai round report --short`); after your confirmation it launches the lanes itself (`pai round launch LANE --write`, or
   `--headless --max-budget-usd N` where nobody can answer a window: the budget is your number).

## After: the criteria (A12)

```sh
python3 -B tools/cold_start_kit.py --after <sandbox>
```

Checked by the kit (exit 0 only if all pass):

| Check | Meaning |
| --- | --- |
| manual installed in the main clone, not in any lane, `CLAUDE.local.md` untracked and excluded | the P-D4 design held in a real run |
| no agent memory, isolated and real config | the mastermind did not carry anything over (F24) |
| an INTAKE note and a decision sheet in a round folder (the folder of a ROUND.json), `round.toml` | the mastermind built its own working files; files of the repository or a lane worktree never count, nor does anything older than the sandbox (set `PAI_VAULT_DIR` if the rounds live in a vault) |
| every lane's `prompt_file` in ROUND.json exists, is not empty and has the recorded sha256 | there is a worker prompt, whatever its file is called, and it is the one on record |

Judged by you (the kit cannot):

- you gave **one sentence** and only reviewed the opening prompt and the final result;
- the worker prompts are usable as written and the lanes did not overlap on files;
- the result does what the sentence said (tests and README exist and pass).

Write down every question the mastermind asked you; each one is a gap in the manual or in `pai init` (A14).
