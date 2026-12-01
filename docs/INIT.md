# `pai init` in one step: from an empty folder to a repository that can act as mastermind

English | [简体中文](INIT.zh-CN.md)

<!-- doc_check: pending pai init --yes, pai init --api, pai init --new, pai init --clone, pai init --where, pai init --edit, pai init --remote-url, pai init --no-manual -->

Status: **built** in R7-20261123 (R7-INIT-001 to R7-INIT-015) on base 384605a; the pieces that
waited for other lanes' files (section 6) are in since NIGHT-20261201, with D-INIT-1 = A
(*by recommendation, pending the owner's confirmation*). Configuration fields and their errors:
[CONFIG.md](CONFIG.md). Code: `pai/initcfg.py` (flow, writers, preview), `pai/config.py` (checks,
lookup), `pai/doctor.py`, `pai/cli.py`; tests: `tests/test_init_flow.py`, `tests/test_doctor_strict.py`.

Target experience (owner note A12): a user runs `pai init` in an empty folder, answers a few
questions (or presses Enter for each default), then opens Claude Code in that folder and says in
one sentence what they want. Nothing else is prepared by hand: no opening prompt, no note format,
no `round.toml`, no `source env.sh`.

Today it takes three tools and a hand-written file to get there (dogfood run DF1-20261123):
`git init` and a local remote by hand (A1, A13), the workbench's `pai init` (project defaults),
the core `pai init PROJECT --repo … --vault … --memory … --inbox …` (handoffs), a hand-written
`round.toml` (F13, F4), and an `env.sh` that every shell must source (F19). A worker then still
stopped at `pai handoff seal` because nobody had created the core configuration (F21).

## 1. What `pai init` does, in order

Each step names the notes it answers. Every step first computes what it would do; nothing is
written until the preview in step 9 is confirmed. Exit codes as everywhere in pai: 0 done,
1 refused or needs you, 2 usage error (nothing changed).

| step | asks (default in brackets) | writes | notes |
|---|---|---|---|
| 1 repository | only when the folder is not in a Git repository: `new here` / `clone URL` / `cancel` [new here] | nothing yet | A1, A13 |
| 2 remote | only when there is no `origin`: `local bare` / `URL` / `none` [local bare] | nothing yet | A1, A13, F4 |
| 3 project | name [folder name], base branch [main or the remote's default] | nothing yet | F21 |
| 4 agent | default agent [the one installed, else none]; model and effort only by flag [agent's own] | nothing yet | A2 |
| 5 checks | review check `test=COMMAND` [none] | nothing yet | A2, F27 |
| 6 notes | vault: `pai's own folder` / `my Obsidian vault at PATH` [pai's own] | nothing yet | A6, F23 |
| 7 key | where the JEV key lives: `credential store` / `key file` / `environment` / `none` [none] | nothing yet | A2 |
| 8 manual | write the mastermind manual into this clone's CLAUDE.local.md [yes] | nothing yet | A10, A11 |
| 9 preview | the full list of files, three groups (repository, configuration, vault), each marked new / exists / update; one confirmation, plus a separate one for an Obsidian vault | nothing | F23 |
| 10 write | | everything in the preview, in the order of section 2 | A1, A2, A8, A10, A11, F13, F19, F21 |
| 11 report | | nothing; prints the configuration files, how to edit them, the next command | A2, A12 |

`pai init --yes` answers every question with its default and confirms the preview; it is for CI,
the newbie lane and scripts. It never asks for a key (step 7 default is `none`) and never writes
into an Obsidian vault unless `--vault PATH` was given on the command line.

### Step 1: the repository (A1, A13)

- **In a Git repository already**: use its main clone (`git rev-parse --git-common-dir`). A linked
  worktree is refused with the path of the main clone: the mastermind manual belongs only there
  (agents lane contract; `pai.mastermind_local.install` refuses a linked worktree too). Existing
  files are never overwritten (step 10).
- **Not in a repository, folder empty or not**: `new here` runs `git init -b main` in it, after
  the preview is confirmed (the preview lists it as `.git/`). `clone URL` (or
  `pai init --clone URL`) clones into it when it is empty, else into `./NAME`, and continues
  there; it asks `Clone URL into DEST? (y/n) [y]` first and clones before the preview, so the
  preview can show which of the clone's files exist. A clone's base branch is its own default
  branch unless `--base` says otherwise. `pai init --new` chooses `new here` without asking. Inside a
  `.git` folder or a bare repository init refuses (exit 2).
- **Undo**: a new repository is the folder's `.git`: remove it (`rm -rf .git`) or the cloned
  folder. init prints this line itself after a new repository or clone.

### Step 2: the remote (A1, A13, F4)

pai starts every run from a fetched `origin/<base>`, so a repository without `origin` cannot run
yet. init never rewrites an existing `origin`.

- **local bare** (default; made after the preview, listed in it as `origin`; when that folder already
  exists init stops before writing anything): `git init --bare -b main DATA/remotes/NAME.git` (DATA is `$PAI_HOME`,
  else `~/.local/share/pai`; section 4) and `git remote add origin` that path. This is FIRST-USE 2a's practice setup,
  done by init. round.toml gets `origin_url` = that path (F4).
- **URL** (`--remote-url URL`): `git remote add origin URL`. init does not push to it; it prints
  `git push -u origin main` for you (a push is outward-facing).
- **none**: nothing; the report says `pai run` and `pai round` need one, and how to add it.
- **The first commit** (new repository only, so that `origin/main` exists): after step 10 has
  written the repository files, init asks `Make the first commit with AGENTS.md, …, .gitignore and
  push it to the local remote? (y/n) [y]`. It needs a Git identity; when there is none it stops before the
  commit and prints the two `git config` lines (it never sets an identity). In an existing
  repository init never commits: it prints the `git add … && git commit` line instead.
- **Undo**: `git remote remove origin`; remove `DATA/remotes/NAME.git`.

### Step 3: the project (F21)

One name, used everywhere: `[projects.NAME]` in the core configuration, `[project.NAME]` in
round.toml, `projects/NAME.toml` of the workbench. `pai round integrate --test` reads the
workbench project of the round's project name (rules lane, F27), so the three must agree; doctor
checks it (CONFIG.md). Rule: 1–32 characters of `a-z 0-9 -`, starting with a letter or digit (the
stricter of the core and workbench rules). Default: the folder name, lower-cased.

### Step 4 and 5: agent and checks (A2)

The workbench's own settings, unchanged in meaning: default agent (claude, codex, none), model
and effort for that agent only (`--model`, `--effort`), remote, base branch, review checks. init
asks the agent and one check in its question list, then runs the workbench's own `pai init`
(in-process, `--no-input`) with those values, so the workbench file has one writer and its format
does not fork. A project that already has a workbench file is left alone (`pai init --update`
changes it).

**The test check is read from the repository** when no `--check` is given (NIGHT-20261130, PFX-005):
the first of a Makefile `verify` or `test` target, `tools/verify.py`, `package.json`'s `test`
script (not npm's placeholder), `go.mod` (`go test ./...`), pytest configuration
(`python3 -B -m pytest`), or `tests/test*.py` (`python3 -B -m unittest discover -s tests`). It is the
default answer of the check question; `--yes` writes it as `review.checks.test` (and, like any
`--check`, as a required review check) and the write list says where it was found. Nothing is run.
`pai round integrate --test` uses this check. With nothing found, with no remote (no workbench file)
or with an existing workbench file, init says so and prints the `pai init --update --check` command.

**Which `pai init` runs** (D-INIT-1 = A, section 7). Every `pai init` is this one-step flow (a project argument or
`--memory`/`--inbox` selects the older core-only form), except an invocation that carries an option only the
workbench's init acts on (`--no-input`, `--update`, `--tasks`, `--worktree-root`, `--workers`, `--remote`,
`--jev ask|skip`) and no one-step option (`--yes`, `--new`, `--clone`, `--where`, `--api`, `--edit`, `--remote-url`,
`--no-manual`, `--vault`, `--jev none|store|file|env`): that one is the workbench's own init (project defaults only),
as scripts used it before. Mixed with a one-step option, `--tasks`, `--worktree-root`, `--workers` and `--remote` are
refused rather than dropped. `--project` is not an init option: pai refuses it and prints the command to type
(`pai init --yes --name NAME`).

### Step 6: notes and vault (A6, F23)

pai keeps handoffs, the prompt library and round state in a Markdown folder. Obsidian is not
required (A6).

- **pai's own folder** (default): `DATA/vault`. pai owns it; init creates `Agent Inbox/`,
  `PAI/memory/`, `PAI/prompts/` (the prompt library) and `PAI/templates/` in it.
- **my Obsidian vault at PATH**: the owner's folder. init writes **only below `PATH/PAI/`**
  (memory, prompts, templates), plus the one empty folder `PATH/Agent Inbox/` when it is missing:
  `pai round` and the handoffs keep their files there (rules lane, `round.INBOX`). Every item is in
  the preview, and the vault has its own question
  (`Write N item(s) into your vault under PATH (...)? (y/n) [n]`). A file of that name refuses
  before anything is written. `99 Templates/` is never written (F23; see section 6, proposal to move
  the Obsidian templates to `PAI/templates/`).
- **Undo**: `DATA/vault` is pai's: remove it. In an Obsidian vault: remove `PATH/PAI/`, and
  `PATH/Agent Inbox/` if init made it and it is still empty.

### Step 7: the API key (A2)

Only the place is recorded, never the key. The JEV key (`TYPESAFE_API_KEY`, optional) is the one
pai uses itself; agent logins stay with `claude` / `codex` (pai only checks them).

| answer | the key goes to | the configuration records |
|---|---|---|
| credential store | secret-tool / macOS Keychain (`jev.store_put`) | `[secrets] jev = "store"` |
| key file | `jev.env` in the configuration folder (`$PAI_HOME`, else `~/.config/pai`), mode 0600, outside every repository | `[secrets] jev = "file"` |
| environment | nowhere; you export it yourself | `[secrets] jev = "env"` |
| none | nowhere; JEV stays off | `[secrets] jev = "none"` |

For `credential store` and `key file`, init asks for the key at the end (`--yes` or no terminal:
it says to run `pai init --api` instead). The key is read with a hidden prompt (`getpass`), is never printed, logged or put in a preview,
and never goes into the repository's `.env` (that file is the project's, and only its template is
written, step 10). `pai init --api` repeats only this step: new place and/or new key, hidden
prompt, Enter keeps the current key. `pai init --edit` prints the core configuration's path and the
line that opens it in `$EDITOR` (`nano` when unset): pai's core starts no programs (a rule its tests
enforce), so it does not open the editor itself.

- **Undo**: `pai init --api` with `none` (it removes the key from where pai put it: the store
  entry, or `jev.env`), or delete it yourself.

### Step 8: the mastermind manual (A10, A11; P-D4 = A)

The COORDINATOR manual goes into the main clone's `CLAUDE.local.md`, inside a managed block, by
the agents lane's `pai.mastermind_local.install(repo_root, coordinator_text, write=...)`:

- `CLAUDE.local.md` is untracked and listed in `.git/info/exclude` (install does that first), so
  a lane worktree, which is a separate checkout, never has it: workers do not read "you are the
  mastermind". Lanes live next to the clone, never inside it (`trusted_root`, section 3), because
  Claude Code also reads CLAUDE.local.md of parent folders (agents NOTES-FOR-init).
- `MastermindError` (linked worktree, tracked or symlinked CLAUDE.local.md, damaged block) is
  printed as it is: it names the fix. The rest of init still runs; the report lists the manual as
  not installed.
- Real-agent proof that the mastermind reads it and a worker does not: agents lane,
  `docs/research/tools/verify_mastermind_local.py` (mastermind runs it). init does not repeat it.
- `--no-manual` skips the step. **Undo**: delete the block between the `pai-mastermind/1` markers
  (or the file, when init created it).

The manual text is `initcfg.coordinator_text(project, vault)`: the man lane's
`promptlib.render_coordinator` with PROJECT, VAULT and a RUN_ID that says no round exists yet, when
this pai has it; else the packaged COORDINATOR.md as it is. Doctor passes the same text to
`status()`, so both agree on `stale`.

### Step 9: the preview (F23)

One plain function, `initcfg.plan_files(...)`, computes the list without writing anything (R7-INIT-004).
Three groups, each line `new` / `exists` (left alone) / `update` (only the named block or lines
are added):

```
repository  ~/code/practice
  new      AGENTS.md                 constitution skeleton (L0)
  new      CLAUDE.md                 @AGENTS.md
  new      .env.example              template values only
  update   .gitignore                + .env, .env.*, !.env.example
  new      CLAUDE.local.md           mastermind manual (untracked; .git/info/exclude)
  update   .git/config               [pai] config, roundconfig, workbenchhome
configuration  ~/.config/pai
  new      config.toml               core: [projects.practice]
  new      round.toml                round: [project.practice]
  new      ~/.config/pai-workbench/projects/practice.toml
vault  ~/.local/share/pai/vault   (pai's own folder)
  new      Agent Inbox/              folder
  new      PAI/memory/               folder
  new      PAI/prompts/              folder
  new      PAI/templates/            folder
```

In an owner's vault a path outside `PAI/` is a programming error: `plan_files` raises instead of
listing it.

### Step 10: what is written, and how each part is undone

Repository files (A8). Templates in `pai/templates/init/` (R7-INIT-002). **An existing file is
never overwritten**: it is shown as `exists`, with one hint line when it lacks something pai
needs.

| file | content | existing file | undo |
|---|---|---|---|
| `AGENTS.md` | the L0 constitution skeleton: goal, how to test, git rules, what only a person does, where proposals go (≤ 60 lines) | left alone | delete it |
| `CLAUDE.md` | one line: `@AGENTS.md` (Claude Code does not read AGENTS.md when a CLAUDE.md exists) | left alone; hint when it has no `@AGENTS.md` line | delete it |
| `.env.example` | variable names with empty values; never a real value | left alone | delete it |
| `.gitignore` | `.env`, `.env.*`, `!.env.example` | only the missing lines are appended, under a `# pai init` comment | remove those lines |
| `CLAUDE.local.md` | step 8 | the managed block only | step 8 |
| `.git/config` | `pai.config`, `pai.roundconfig`, `pai.workbenchhome` (section 4) | the three keys only | `git config --remove-section pai` |

Configuration (F21, F13, F4): the core configuration and round.toml from their templates
(`example.config`, `round.example.config`), and the workbench project file through the
workbench's writer. Each one names the other two in its header (section 3). An existing core
configuration or round.toml gets only the new `[projects.NAME]` / `[project.NAME]` table
appended; a table of the same name is left as it is (shown as `exists`; edit it by hand).

init also writes `init/NAME.json` in the configuration folder: every file and folder it created or
updated, with the sha256 of each file, one entry list per run. An undo command that removes the
unchanged ones is designed but **not built** in R7; until then the undo lines above, which init also
prints, are the way back. Nothing of init rewrites Git history.

### Step 11: the report (A2, A12)

```
config      core      ~/.config/pai/config.toml
config      round     ~/.config/pai/round.toml
config      workbench ~/.config/pai-workbench/projects/practice.toml
Edit any of them with nano; `pai doctor practice` checks every field (docs/CONFIG.md).
JEV key: none (change it with `pai init --api`).
Next: pai doctor practice; then open Claude Code here (`claude`) and say what you want in one sentence.
```

A step that could not be done is a `PROBLEM` line above `Next`, and init exits 1; running it again
continues (what was written shows as `exists`).

## 2. Order of the writes

1. new repository (step 1; a clone was made before the preview); 2. remote and bare (step 2); 3. vault folders (the core
configuration needs its inbox to exist); 4. core configuration, round.toml, then the workbench
project file (through the workbench's own init); 5. the `.git/config` pointers, only those that
differ; 6. the prompt library and templates (pai's own vault folder only); 7. repository files
(AGENTS.md, CLAUDE.md, .env.example, .gitignore); 8. mastermind manual (after AGENTS.md: install
puts `@AGENTS.md` into CLAUDE.local.md only when there is no CLAUDE.md); 9. first commit (new
repository only, asked; never in an existing one); 10. the `NAME.json` record.

Every git command goes through the workbench's `swarm/gitprep.py` (non-interactive; clone and push
through its network wrapper): pai's core package imports no process module. A failed step is a
`PROBLEM` line in the report and exit 1; the steps after it still run where they can, and running
`pai init` again continues: written files are now `exists`.

## 3. Three configuration files that know each other (F21; newbie 3's finding)

| file | default place | read by | holds |
|---|---|---|---|
| core | `$PAI_CONFIG`, else `config.toml` in the pai home | `pai context`, `pai handoff`, `pai handoff seal`, `pai doctor PROJECT` | repo, vault, memory, inbox, sources, budget, `[secrets]` |
| round | `$PAI_ROUND_CONFIG`, else `round.toml` in the round home | `pai round …` | vault, clone search, origin (`github` or `origin_url`), base, lane and work roots, routing |
| workbench | `$PAI_WORKBENCH_HOME/projects/NAME.toml` | `pai run`, `status`, `pr`, `next`, `round integrate --test` | agent, model, remote, base, task folder, review checks |

They stay three files in 1.0: each has one reader family, and merging them means changing every
reader (decision D-INIT-3). What init changes: one question list writes all three with the
same project name and vault; each file's header names the other two; `pai doctor` checks that
they agree (the same vault in round.toml and the core file, the same repo in the workbench file); `pai init --where` prints the three paths
and where each was found. After init the one file a user is expected to touch is the core
configuration (paths, vault, key place); agent and check defaults are edited with `pai config
edit`; round.toml needs no edit for a first round. [CONFIG.md](CONFIG.md) is the reference.

## 4. Finding the configuration without `source env.sh` (F19, F13)

Each file is decided on its own; the first rule that applies wins:

1. a command-line option of the command itself (`--config`), as before;
2. the variable already set: `PAI_CONFIG`, `PAI_ROUND_CONFIG`, `PAI_ROUND_HOME`,
   `PAI_WORKBENCH_HOME`;
3. `PAI_HOME` (one isolated area, for drills and tests): `PAI_CONFIG=$PAI_HOME/config.toml`,
   `PAI_ROUND_HOME=$PAI_HOME` (rules lane: round.toml, `workers/{round}`, `cache/{project}-{round}`
   below it), `PAI_WORKBENCH_HOME=$PAI_HOME/workbench`;
4. the repository around the current folder: `pai.config`, `pai.roundconfig`,
   `pai.workbenchhome` in its Git configuration (written by init). Git keeps them in the main
   clone's `.git/config`, which every lane worktree shares: a worker in a lane finds the core
   configuration it needs for `pai handoff seal` (F21) without any variable. pai reads that file
   itself (`config.git_pointers`), it runs no git for it;
5. the built-in defaults: core `pai.local.toml` beside a checkout (or, when a checkout has none,
   `~/.config/pai/config.toml`), `~/.config/pai/config.toml` for an installed package; round
   `~/.config/pai/round.toml`; workbench `~/.config/pai-workbench`.

`pai/config.py` implements it: `discover_env()` (rules 3 and 4), `config_path()` (the core file,
used by every core command), `round_config_path()` and `workbench_home()`. The core commands use
it directly. For `pai round` and the workbench commands the launcher exports `discover_env()` before the
command runs, so a worker started by pai inherits the same files. `pai init --where` prints the three files and the rule that chose
each. A separate shell command ("pai shell") is not needed and not added (decision D-INIT-2).

`pai: command not found` (the other half of F19) is PATH, not configuration: `pai install` already
prints the PATH line when the launcher's folder is not on it.

Where init writes: the configuration folder is `$PAI_HOME`, else `~/.config/pai` (core file,
round.toml, `jev.env`, `init/`); the data folder is `$PAI_HOME`, else `~/.local/share/pai`
(`remotes/`, `vault/`). The core file is `$PAI_CONFIG`, else `$PAI_HOME/config.toml`, else an
existing file at the built-in place, else `~/.config/pai/config.toml`. The exact paths are recorded
in the repository's pointers, so nothing depends on the defaults staying the same.

Lane and work folders (F13): round.toml always gets explicit `trusted_root` and `work_root`:
`$PAI_ROUND_HOME/workers/{round}` and `$PAI_ROUND_HOME/cache/{project}-{round}` when a home is set,
else `<folder above the clone>/NAME-workers/{round}` (outside the clone, see step 8) and
`~/.cache/pai/{project}-{round}`.

## 5. Strict configuration (A3)

Every field of the three files has a type, a default and an error text: [CONFIG.md](CONFIG.md).
`pai/config.py` has one function per file (`check_core`, `check_round`, `check_workbench`) that
returns every problem with its line number, the field, what is wrong and how to fix it. They read
only the text, never the disk paths it names. Three places use them:

- **every core command** that loads a project (`config.load`: context, handoff, seal, check):
  a wrong field in that project's table, a wrong top-level table or `[pai]` / `[secrets]` entry,
  or a syntax error stops the command (exit 2) with the lines. Another project's mistake does not
  stop this one; doctor reports it;
- **`pai doctor PROJECT`**: all three files, plus the paths exist, the files agree (same vault in
  round.toml and the core file, same repo in the workbench file), and the manual is installed,
  current, untracked and not in a lane. Exit 1 on any problem;
- **the workbench's `pai doctor`**: two rows, `config core` and `config round`, with the first
  problem and `nano PATH` as the repair line.

`pai round` and the workbench read their files themselves (rules' and fix's code); making them stop
on a wrong field at every command, as the core does, is theirs to adopt (`config.check_round`,
`config.check_workbench` are ready). The writers (`initcfg.core_project`, `round_project`) refuse to
write a table that would not pass.

## 6. Interfaces with other lanes

| lane | what | state at cp-C |
|---|---|---|
| agents | `pai.mastermind_local.install(repo_root, text, *, write=False)`, raises `MastermindError`; `status(repo_root, text)` | used by init and doctor; absent on 384605a (init says skipped) |
| man | `promptlib.render_coordinator(values, level=None)` (F12) | used when present (`initcfg.coordinator_text`) |
| rules | round.toml as init writes it: `[project.NAME] origin_url` or `github` (F4), `trusted_root` / `work_root` (F13), `[pai]` (ignored by round); `PAI_ROUND_HOME`; the same project name as the workbench file (F27); `[routing]` (F17); `core_project` | init writes, rules reads; `ROUND_FIELDS` in `pai/config.py` lists every field |
| rules | `pai round new` adds `[projects.KEY]` to the core file (R7-RUL-033) | in (R7 integration) |
| fix | `pai/launch.py`: `pai init` to `pai/cli.py`; export `discover_env()`; the `--help` lines | in (NIGHT-20261201): D-INIT-1 = A; the workbench keeps the forms with its own options; the export runs before workbench commands only |
| fix | `swarm/workbench.py cmd_doctor`: the config rows | in (R7 integration) |
| inbox | FIRST-USE section 10 | merged into FIRST-USE (both languages) |
| man / promptlib | Obsidian templates to `<vault>/PAI/templates/` instead of `99 Templates/PAI/` for the older core init (F23); the one-step init already uses `PAI/templates` | in (NIGHT-20261201), by recommendation, pending |
| mastermind | `pyproject.toml` package data `templates/init/*` | in (NIGHT-20261201) |

## 7. Decisions for the owner

Each is decided by the recommendation for now (marked *by recommendation, pending*); Block B
follows it unless the owner says otherwise.

**D-INIT-1 Which `pai init` is the one step.** Today `pai init` without `--vault` is the
workbench's (`swarm/workbench.py`, not this lane's file) and `pai init PROJECT --vault …` is the
core's.
- A (recommended): every `pai init` goes to the core command line (`pai/cli.py`), which runs the
  one-step flow and calls the workbench's writer as a library; the old core form
  (`--memory/--inbox`) and `pai init --update …` keep working as they are. Cost: one routing line
  in `launch.py` outside "configuration lookup only".
- B: the workbench's `cmd_init` calls the one-step flow first. Cost: an edit in `workbench.py`,
  which agents and fix already share.
- C: a new command name (for example "pai new"). Cost: FIRST-USE and the newbie lane learn a third init.
- Default: A. **Applied in NIGHT-20261201 (pending the owner's confirmation):** every `pai init` is the core's, except the
  forms that carry an option only the workbench's init acts on (`--no-input`, `--update`, `--tasks`, `--worktree-root`,
  `--workers`, `--remote`, `--jev ask|skip`) without a one-step option; those still run the workbench's init.

**D-INIT-2 How the launcher finds configuration (F19).** A (recommended): the lookup order of
section 4, with the paths kept in the repository's Git configuration; no shell setup. B: a "pai
shell" command that opens a subshell with the variables set. C: both. Trade-off: B is visible and easy to
explain but is one more thing to forget; A works for workers in lanes without anyone setting a
variable. Default: A.

**D-INIT-3 One file or three.** A (recommended for 1.0): three files, written together, naming
each other, checked by doctor for agreement; the core file is the one users edit. B: one file
with three tables, every reader changed (a later round). Trade-off: B is what newbie 3 asked for,
but touches every lane's reader at once. Default: A.

**D-INIT-4 Who applies the patches for other lanes' files.** A (recommended): each owner applies
its own (fix: launcher and workbench doctor; rules: the shared writer), the mastermind applies the
pyproject one; each was checked on a scratch tree. B: the mastermind applies all of them at
integration. Default: A, with B for whatever is left at integration.

**D-INIT-5 Instructions file in a table made by `pai round new`.** A (recommended): always
`AGENTS.md` (init writes one; a missing one is only a doctor warning). B: keep rules' AGENTS.md,
else README.md, choice (one more argument to `core_project`). Default: A.
