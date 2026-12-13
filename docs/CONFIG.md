# Configuration: three files, every field, every error

English | [简体中文](CONFIG.zh-CN.md)

<!-- doc_check: pending pai init --api, pai init --where, pai round new --origin-url -->

pai keeps its settings in three files. `pai init` writes all three in one go, with the same
project name and the same vault, and each file names the other two at its top (design:
`docs/INIT.md` in the source repository). After that, the file you are expected to edit by hand is the **core**
configuration; the other two need no edit for a first round.

| file | what it is for | read by | written by |
|---|---|---|---|
| **core** (`config.toml`) | where the repository and the vault are, which files `pai context` may read, where the JEV key is kept | `pai context`, `pai handoff …`, `pai handoff seal`, `pai doctor PROJECT` | `pai init`; you |
| **round** (`round.toml`) | how `pai round` finds the main clone and its origin, where lane worktrees and work folders go, which model each lane runs | `pai round …` | `pai init`; you, rarely |
| **workbench** (`projects/NAME.toml`) | default agent, model and effort, remote and base branch, task notes, approved review checks | `pai run`, `status`, `pr`, `next`; `pai round integrate --test` reads its `test` check | `pai init`, `pai config edit` |

The project name is the same in all three: `[projects.NAME]` (core), `[project.NAME]` (round),
`projects/NAME.toml` (workbench). `pai doctor` checks that they agree.

## Where pai finds them

Each line is decided on its own; the first rule that applies wins. Full reasoning: `docs/INIT.md`,
section 4.

| order | core | round | workbench |
|---|---|---|---|
| 1 | `--config FILE` | `--config FILE` | — |
| 2 | `$PAI_CONFIG` | `$PAI_ROUND_CONFIG`, else `$PAI_ROUND_HOME/round.toml` | `$PAI_WORKBENCH_HOME` |
| 3 | `$PAI_HOME/config.toml` | `$PAI_HOME/round.toml` | `$PAI_HOME/workbench` |
| 4 | `pai.config` in the repository's Git configuration | `pai.roundconfig` there | `pai.workbenchhome` there |
| 5 | `pai.local.toml` beside a pai checkout (when it has none: `~/.config/pai/config.toml`), or `~/.config/pai/config.toml` for an installed pai | `~/.config/pai/round.toml` (`$XDG_CONFIG_HOME/pai/round.toml` when that is set) | `~/.config/pai-workbench` |

Rows 3 and 4 are new in R7: `pai init` writes the row-4 keys into the repository's own Git
configuration, which every worktree of it shares, so a worker in a lane finds the same files without
any variable. The core commands follow these rows themselves; before `pai round` or a workbench
command, the `pai` launcher sets the unset variables from rows 3 and 4. `pai init --where` prints
the three paths and the row that chose each.

## How a mistake is reported

Every field has a type and a rule (tables below). `pai doctor PROJECT` checks every field of the
three files and exits 1 on any problem; every core command (`pai context`, `pai handoff …`) refuses
to run while the project it uses has a wrong field. Each problem is one line plus a fix:

```
round.toml line 4: project.practice.orign_url: unknown field (did you mean origin_url?)
  fix: remove it or correct its name; known here: github, origin_url, base_branch, ...
```

| what is wrong | the message |
|---|---|
| the file is not TOML | `not valid TOML: <parser message>` (with its line) |
| a name pai does not know | `unknown field (did you mean X?)` / `unknown table (did you mean X?)` |
| a required field is missing | `NAME is missing; it is required` |
| text expected | `must be a string (got an integer)` (or a list, a table, true/false) |
| an absolute path expected | `must be an absolute path (got '…')` |
| an absolute or `~/` path expected | `must be an absolute path or start with ~/ (got '…')` |
| a path inside a root expected | `must be a path relative to its root, without '..' (got '…')` |
| a number out of range | `must be between LO and HI (got N)` |
| a whole number expected | `must be a whole number (got …)` |
| one of a few words | `must be one of a, b, c (got '…')` |
| `[pai] format` | `must be "pai-config/1" (got '…')` |
| GitHub repository | `must be "OWNER/NAME" (got '…')` |
| branch | `must be a branch name such as main (got '…')` |
| model | `must be a model name such as sonnet or claude-sonnet-5-5 (got '…')` |
| a URL with a password in it | `contains a password: give the URL without it (Git's credential helper keeps it)` |
| a field that looks like a key | `looks like a key or password: keys never belong in a configuration file` |
| a table where a value is | `must be a table (got …)` |
| core without a project | `no [projects.NAME] table` |
| core project name | `project name must be 1-32 characters of a-z, 0-9, _ and -, starting with a letter or digit` |
| round project with no origin | warning: `neither github nor origin_url: pai round new needs --github or --origin-url each time` |

These checks read only the files. `pai doctor` also checks the disk: the repository and vault
exist, the inbox exists and is writable, the three files agree, the mastermind manual is
installed and current.

Keys are never stored in any of the three files: `[secrets] jev` records only where the JEV key
is kept. `pai init --api` changes the key or its place, with a hidden prompt; it never prints it.

## Core configuration (`config.toml`)

Template: `pai/templates/init/example.config`.

### `[pai]` (optional)

| field | type | default | what it is |
|---|---|---|---|
| `format` | text, exactly `pai-config/1` | `pai-config/1` | format of this file |
| `home` | absolute path | — | the pai home: this file, round.toml, the key file, init records |
| `round_config` | absolute path | — | this project's round.toml |
| `workbench_project` | absolute path | — | this project's workbench file |

### `[secrets]` (optional)

| field | type | default | what it is |
|---|---|---|---|
| `jev` | one of `store`, `file`, `env`, `none` | `none` | where the JEV key is kept: the credential store, `jev.env` in the pai home (mode 0600), your own environment, or nowhere |

### `[projects.NAME]` (one or more)

NAME: 1–32 characters of `a-z 0-9 _ -`, starting with a letter or digit (`pai init` also leaves
out `_`, so the same name works for the workbench).

| field | type | default | what it is |
|---|---|---|---|
| `name` | text | the table name | display name |
| `repo` | absolute path, required | — | the main clone |
| `vault` | absolute path, required | — | the Markdown folder (an Obsidian vault, or pai's own) |
| `memory` | path inside the vault, required | — | memory package; `pai init` uses `PAI/memory` |
| `inbox` | path inside the vault, required, must exist | — | handoffs and rounds; usually `Agent Inbox` |
| `instructions` | list of paths inside the repo | `["AGENTS.md"]` | instruction files `pai context` reads |
| `repo_docs` | list of paths inside the repo | `[]` | more repository documents for `pai context` |
| `instruction_always` | list of text | `[]` | instruction headings always included |
| `markdown_roots` | list of paths inside the vault | `[]` | vault folders project notes may come from |
| `project_notes` | list of paths inside the vault | `[]` | project notes |
| `proposal_files` | list of text | `["knowledge-proposals.md"]` | memory files that hold proposals |
| `exclude` | list of file name patterns | `[]` | never read (secrets are never read anyway) |
| `always_include` | list of text | built-in list | section words `pai context` always keeps |
| `budget_chars` | whole number, 2000–200000 | 16000 (`pai init`: 24000) | `pai context` output budget |
| `max_section_chars` | whole number, 100–200000 | 2500 | longest single section kept |
| `required_section_chars` | whole number, 0–200000 | 1500 | room kept for required sections |

## Round configuration (`round.toml`)

Template: `pai/templates/init/round.example.config`. Manual: `docs/ROUND.md`. The field list
below is shared with the code (`pai/config.py`, `ROUND_FIELDS`); a lane that adds a round.toml
field adds it there too.

### Top of the file

| field | type | default | what it is |
|---|---|---|---|
| `vault` | absolute or `~/` path | `--vault`, the prompt's folder, or `$VAULT` | the vault; it must have an `Agent Inbox` folder |
| `search` | list of absolute or `~/` paths | `["~", "/srv"]` | where `pai round` looks for the main clone |
| `search_depth` | whole number, 1–10 | 5 | folder levels below each search entry |

### `[pai]` (optional)

| field | type | default | what it is |
|---|---|---|---|
| `core_config` | absolute path | — | this project's core configuration |
| `workbench_project` | absolute path | — | this project's workbench file |

### `[project.NAME]`

NAME: letters, digits, `.`, `_`, `-`; the same name as the core and workbench project.

| field | type | default | what it is |
|---|---|---|---|
| `github` | `OWNER/NAME` | — | a GitHub origin |
| `origin_url` | URL or path, no spaces, no password | — | the exact origin URL when it is not GitHub: a local bare repository, a mirror, GitLab (F4; `pai round new --origin-url` is the same once) |
| `base_branch` | branch name | `main` | the branch rounds start from |
| `prompt` | text | — | the round prompt note, relative to the vault or absolute |
| `trusted_root` | absolute or `~/` path | `~/workspace/{project}-workers/{round}` | lane worktrees; outside the main clone |
| `work_root` | absolute or `~/` path | `~/.cache/{project}-{round}` | lane work folders |
| `tmux_session` | text | `PROJECT-ROUND` | tmux session of the round |
| `window_prefix` | text | empty | prefix of each lane's tmux window |
| `session_name` | text | `{PROJECT} {round} {lane}` | agent session name |
| `lanes` | list of lane names | `[]` | lanes when neither `--lane` nor LANES.toml names them |
| `core_project` | text | the project name | its key in the core configuration, when that differs (`pai round new` checks and adds it) |

With `$PAI_ROUND_HOME` set, the defaults of `trusted_root` and `work_root` are
`$PAI_ROUND_HOME/workers/{round}` and `$PAI_ROUND_HOME/cache/{project}-{round}`. `pai init` writes
both explicitly either way (F13).

### `[routing]`, `[routing.kinds.KIND]`, `[routing.lanes.LANE]`, `[budget]`, `[headless]`, `[run]`

| field | type | default | what it is |
|---|---|---|---|
| `routing.default_model` | model name | the agent's own | model for a lane without its own (F17) |
| `routing.default_effort` | one of `low`, `medium`, `high`, `xhigh`, `max` | the agent's own | effort for a lane without its own |
| `routing.kinds.KIND.who` | text | see ROUND.md | who does this kind of work |
| `routing.kinds.KIND.model` | model name | see ROUND.md | model for this kind |
| `routing.kinds.KIND.effort` | effort | see ROUND.md | effort for this kind |
| `routing.lanes.LANE.model` | model name | `routing.default_model` | this lane's model (LANES.toml wins) |
| `routing.lanes.LANE.effort` | effort | `routing.default_effort` | this lane's effort (LANES.toml wins) |
| `budget.jev_usd_per_mtok` | number, 0–1000 | 0.042 | JEV price per million tokens, in USD |
| `budget.pause_at_usd` | number, 0.01–1000000 | unset (off) | pause the round (as `pai round pause --write`) once the round's recorded spending reaches this many USD; one line fires once |
| `headless.max_budget_usd` | number, 0.01–1000 | none: give `--max-budget-usd` | cap of one `pai round launch LANE --headless` run, in USD; the owner decides it |
| `headless.allowed_tools` | list of strings | none (the four read-only defaults still apply) | Claude Code allow rules of headless runs, for example `"Bash(go test:*)"`; the owner decides them; they are passed before the built-in read-only defaults (O14: `Bash(git apply --check:*)`, `Bash(git status:*)`, `Bash(git log:*)`, `Bash(git show:*)`; a default listed here too is passed once; to stop a default, add it to `disallowed_tools` and the preview marks it `(default; also denied: no effect)`); a rule for every command is refused; an empty rule or one starting with `-` is refused (`pai doctor` says so too); a rule that is also denied, or narrower than a deny rule's `Tool(prefix:*)`, has no effect (deny wins), and the launch preview marks it `(also denied: no effect)` or `(covered by deny RULE: no effect)` |
| `headless.mcp_config` | absolute path (or `~/…`) | none: no MCP server loads | the one JSON file of MCP servers headless runs may load (`--mcp-config`); `--strict-mcp-config` is always on and has no switch; a missing or non-JSON file refuses the run, and `pai doctor` reports it |
| `headless.disallowed_tools` | list of strings | none | deny rules **added** to the built-in list (the NAS runner's 20 rules and the writing forms of `git apply --check`) that every headless run passes as `--disallowedTools`; a built-in rule cannot be removed; the window launch is not affected; not a sandbox: an allowed interpreter (`Bash(python3:*)`), `git fetch` or `gh` can still reach the network |
| `headless.quiet_after_s` | number, 1–10000000 | 900 | seconds without any output after which `pai round status` marks a headless run QUIET (see ROUND.md) |
| `run.add_round_docs` | true/false | false | give every lane `pai round launch` starts `--add-dir` for the round's state folder (INTAKE.md, DECISIONS.md, and with them every lane's handoffs and the review notes) and the prompt library; the guard's writable folders do not change |

## Workbench project file (`projects/NAME.toml`)

The workbench's own rules (`swarm/wbconfig.py`, which also writes the file); `pai doctor` reports
them with line numbers. Edit with `pai config edit`; change single values with `pai init --update`.

| field | type | default | what it is |
|---|---|---|---|
| `project.name` | text | set by `pai init` | project name |
| `project.repo` | path | set by `pai init` | the checkout |
| `project.common_dir` | path | set by `pai init` | its Git directory |
| `project.github` | `OWNER/NAME` | from a GitHub remote | for `gh` (pr open, next) |
| `run.default_agent` | `claude` or `codex` | not set | agent for every lane without `--agent` |
| `run.workers` | whole number | 1 (`pai init`: 2) | lanes per run |
| `run.remote` | text | `origin` | remote a run fetches |
| `run.base` | text | the remote's default | base branch |
| `run.tasks` | path | not set | task notes folder |
| `run.worktree_root` | path | beside the checkout | lane worktrees of `pai run` |
| `run.tmux_socket` | text | `pai-NAME` | tmux socket |
| `run.add_dirs` | list of paths | none | folders every Claude lane may read and write, besides its worktree and the task notes folder (also `--add-dir`, `PAI_RUN_ADD_DIRS`) |
| `run.guard` | true/false | true | run Remote Control Claude lanes under the guard (`pai run --no-guard` turns it off once) |
| `run.wait` | number | 10.0 | seconds to wait for lanes to start |
| `run.dispatch` | true/false | true | send each lane its task when ready |
| `review.checks` | table `NAME = [command]` | none | approved checks; only these ever run |
| `review.required_checks` | list | none | checks that always run before `pr open` |
| `review.check_timeout_min` | whole number | 45 | minutes before a check is stopped |
| `review.integrate_copy_dirs` | list of folders relative to the repository | none | installed dependencies (such as `node_modules`) that `pai round integrate --test` copies from the main clone into the merged copy |
| `review.strip_trailers` | list | none | trailer keys removed from PR text |
| `logs.tail` | whole number | 60 | `pai logs --tail` |
| `agents.AGENT.mode` | that agent's modes | the agent's default | launch mode |
| `agents.AGENT.model` | text | the agent's own | model |
| `agents.AGENT.effort` | that agent's efforts | the agent's own | reasoning effort |
