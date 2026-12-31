# pai round: one round of parallel lanes

`pai round` is the lubrication layer around a round of parallel Claude Code workers. It prepares
the round (main clone, base, worktrees, per-lane prompts), shows its state, hands lanes their next
message, collects their handoffs and closes the round. The decisions remain with the owner.
`pai round` does not commit, push, merge, delete a branch or talk
to a model, and answers a folder-trust prompt only when the owner runs `pai round answer` (never launch, status, inject or stop) (the only exception is `collect --jev`, an optional second opinion).

Everything a round knows is in files, so clearing a conversation loses nothing:

```
<vault>/Agent Inbox/<ROUND>/
  ROUND.json            the round (this page, format pai-round/1)
  BOARD.md              the board: one row per lane, open decisions (generated block + your notes)
  DECISIONS.md          the mastermind's decision sheet (pai decide)
  COORDINATOR-LOG.md    one line per mastermind decision (pai round log)
  COLLECT.json          the last pai round collect
  <lane>/cp-<X>/        each lane's checkpoints: HANDOFF.md, NEXT-PR.md, RESTART.md, SEAL.json (older rounds: SHA256SUMS)
<trusted root>/<lane>   the lane's worktree, branch worker/<ROUND>/<lane>
<work root>/<lane>/     the lane's logs, queue (pai queue), jev-usage.jsonl, STATUS.md
<work root>/prompts/    <lane>.txt (paste-ready prompt, mode 0600), run.env
```

**Language of the output.** The commands print English. A few things they write or print are Chinese and are not translated: the text of
`pai round brief` and of the acceptance checklist of `pai round close`; the board (`BOARD.md`), the lane and round notes of `--write-vault` and the
headless state words in them; the lines of `COORDINATOR-LOG.md` (`决定：…`, `理由：…`); the labels of the `pai round web` page; and the manual that
`pai prompt render COORDINATOR` makes. Most of the facts in them are also printed in English by `pai round status`, `report` and `wait`.

Every command that reads a round takes its ROUND.json (or the round's state folder) both ways: as a positional
argument, or as `--round-file`. Without either, the round is `$PAI_ROUND`, else the newest open round in the vault.
Both given and naming different rounds is a usage error (exit 2); naming the same round twice is fine. For a command
that also takes a lane, the round file may come before or after the lane; in the lane lists of `launch` and `wait`,
an argument ending in `.json`, or a folder holding a ROUND.json, is the round file. Only `new`, `receipt` and `route`
take no round file; `night` takes round names (or ROUND.json files) positionally and never `--round-file`.

```
pai round status ROUND.json
pai round status --round-file ROUND.json
pai round next LANE ROUND.json
pai round next ROUND.json LANE
pai round next LANE --round-file ROUND.json
pai round launch LANE ROUND.json --write
pai round launch LANE --round-file ROUND.json --write
```

## ROUND.json (format `pai-round`, version 1)

```json
{
 "format": "pai-round", "version": 1,
 "round": "R6-20261122",
 "project": "pai",
 "github": "worldvanquisher/personal-ai-workbench",
 "repo": "<home>/workspace/personal-ai-workbench",
 "repo_found": "found under ~, /srv",
 "base_branch": "main",
 "base_sha": "c8bc51e4674f33e3afb9f8dc02d390085c840d64",
 "base_source": "git ls-remote origin refs/heads/main",
 "vault": "<vault>",
 "vault_source": "config",
 "trusted_root": "<home>/workspace/pai-workers/R6-20261122",
 "work_root": "<home>/.cache/pai-R6-20261122",
 "state_dir": "<vault>/Agent Inbox/R6-20261122",
 "tmux_session": "r6",
 "prompt": {"file": ".../99 Templates/PAI Worker Prompt R6b 润滑层.md", "sha256": "…"},
 "decision_sheets": ["30 Projects/PAI 定位 v2：多 agent 润滑层.md"],
 "created": "2026-11-22T13:30:00Z",
 "status": "open",
 "lanes": [
  {"name": "round",
   "worktree": "<home>/workspace/pai-workers/R6-20261122/round",
   "branch": "worker/R6-20261122/round",
   "session_name": "PAI R6-20261122 round",
   "tmux_target": "r6:pai-round",
   "prompt_file": "<home>/.cache/pai-R6-20261122/prompts/round.txt",
   "prompt_sha256": "…",
   "work_dir": "<home>/.cache/pai-R6-20261122/round",
   "handoff_dir": "<vault>/Agent Inbox/R6-20261122/round"}
 ]
}
```

With a LANES.toml (R7, [LANES.md](LANES.md)) the round also records `"lanes_file": {"path", "sha256", "how"}` and each
lane gains `"def"` (its merged definition), `"def_sha256"` and `"l2"` (`null` until its L2 is written, then
`{"target", "sha256", "l0_sha256", "def_sha256", "generated"}`).

| field | meaning |
|---|---|
| `round` | the round id: letters, digits, `.`, `_` and `-` (`R6-20261122`) |
| `project` | short project key (`pai`, `flh`); upper-cased in session names |
| `github`, `repo`, `repo_found` | the GitHub repository, its main clone and how that clone was chosen |
| `base_sha`, `base_source` | the base every lane starts from, and where it came from (`--base`, or `git ls-remote`) |
| `vault`, `vault_source` | the vault folder (it holds an `Agent Inbox` folder) and which rule found it |
| `trusted_root` | the folder holding every lane worktree; the owner trusts this folder once in Claude Code |
| `work_root` | logs, queues and prompts; never inside the repository |
| `state_dir` | `<vault>/Agent Inbox/<round>` |
| `tmux_session` | the tmux session of the round's windows |
| `prompt` | the round prompt note and the sha256 of its text before rendering |
| `decision_sheets` | optional: further Markdown decision sheets (absolute, or relative to the vault) |
| `status` | `open`, or `closed` once `pai round close --write` archived it |
| `pause` | optional: the record of `pai round pause` (see below); `paused` is false after `resume` |
| `lanes[].name` | lane name: letters, digits, `_`, `-` |
| `lanes[].worktree`, `branch` | `<trusted_root>/<lane>` on `worker/<round>/<lane>` |
| `lanes[].session_name` | the `--name` of the lane's Claude Code session: `<PROJECT> <round> <lane>` |
| `lanes[].tmux_target` | `session:window` (exact names) |
| `lanes[].prompt_file`, `prompt_sha256` | the rendered, paste-ready prompt and its sha256 |
| `lanes[].work_dir`, `handoff_dir` | per-lane work folder and handoff folder |

Unknown fields are kept and ignored, so a later version can add fields without breaking older
readers. ROUND.json is written atomically. `new` merges lanes into an existing file but refuses
a different base or repository (`MISMATCH`): a round keeps its base.

## Configuration: `round.toml` (optional)

`$PAI_ROUND_CONFIG`, else `$PAI_ROUND_HOME/round.toml` when `PAI_ROUND_HOME` is set, else `${XDG_CONFIG_HOME:-~/.config}/pai/round.toml` (`~/.config/pai/round.toml` when
`XDG_CONFIG_HOME` is not set, as before; since PAIR12 it follows `XDG_CONFIG_HOME` like pai's own config.toml, so a
headless worker, whose `XDG_CONFIG_HOME` is a private empty folder, reads none).
A missing file named by `PAI_ROUND_CONFIG` / `--config` is an error that points at `pai init` (it writes a commented sample).
`PAI_ROUND_HOME` (R7-RUL-032) is one folder for a round's private area: the default `trusted_root` becomes
`$PAI_ROUND_HOME/workers/{round}` and `work_root` `$PAI_ROUND_HOME/cache/{project}-{round}`; an explicit `--trusted-root`,
`--work-root` or the project's own keys still win. Unset: `~/workspace/{project}-workers/{round}` and `~/.cache/{project}-{round}`.
A project whose remote is not on GitHub (a local bare repository, a mirror) sets `origin_url = "URL"` under `[project.NAME]`
(or `pai round new --origin-url URL`): the main clone is the one whose `origin` is exactly that URL, `--repo` is checked the same
way, `github` may then be left out, and ROUND.json records `origin_url`.
Model and effort per lane (R7-RUL-028): `[routing.lanes.NAME] model = "...", effort = "..."`, or `default_model` / `default_effort`
under `[routing]`; a lane's `model` / `effort` in LANES.toml wins over both.

By default a lane reaches, outside its worktree, only the folders its `add_dirs` names (the handoff and work folders), so it cannot
read the round's INTAKE.md and DECISIONS.md or the prompt library's format files. `[run] add_round_docs = true` gives every lane
`pai round launch` starts (with a window or `--headless`) `--add-dir` for the round's state folder and the prompt library (the
project's `PAI/prompts` in the vault, else the packaged one). It is off by default because the state folder also holds every other
lane's handoffs and the review notes. The guard's writable folders do not change; with `--no-guard` the lane can write there too,
and the launch says so. The rules page's "what a worker sees" list does not show these two folders.

A worker prompt names the project and, as `{{REPO_URL}}`, its remote without any user name or password. For an `origin_url` that is a
folder on this machine it names only the folder's name and says `git remote get-url origin`, so the prompt's first line carries no
home-folder path.

```toml
vault = "<vault>"   # host path; not a Syncthing container path
search = ["~", "/srv"]                    # where to look for main clones (depth 5)

[project.pai]
github = "WorldVanquisher/personal-ai-workbench"
prompt = "99 Templates/PAI Worker Prompt R6b 润滑层.md"   # relative to the vault, or absolute
trusted_root = "~/workspace/pai-workers/{round}"
work_root = "~/.cache/pai-{round}"
tmux_session = "r6"
window_prefix = "pai-"
session_name = "{PROJECT} {round} {lane}"

[routing]   # see "pai round route" below
```

## pai round new

```
pai round new PROJECT ROUND [--lane L ...] [--lanes LANES.toml] [--no-l2] [--prompt FILE] [--allow-conflicts]
                [--github OWNER/NAME | --origin-url URL] [--repo PATH] [--search DIR ...] [--base SHA] [--base-branch BRANCH]
                [--vault DIR] [--trusted-root DIR] [--work-root DIR] [--tmux-session NAME] [--window-prefix P]
                [--set NAME=VALUE ...] [--no-core-config] [--json] [--write]
```

Without `--write` it only previews, and the exit code is 1 when something is in the way.

With no `round.toml` yet, name the project's repository on the command line: `--github OWNER/NAME`, or `--origin-url URL` for a
remote that is not on GitHub (a local bare repository, a mirror); otherwise `new` stops and says so. `--base-branch` (default `main`) is the
branch whose tip is the base when `--base` is not given; `--search` is repeatable; `--trusted-root`, `--work-root`, `--tmux-session` and
`--window-prefix` override the keys of the same names in round.toml.

A round with one lane whose definition lists at most 5 items prints a `note` (`note` in `--json`): for work that small you can skip
the round and do it in one session ([the mastermind manual](MASTERMIND.md), section 1). It is a hint only; nothing is refused
and the exit code does not change.

`new` also looks at PAI's **core configuration** (`PAI_CONFIG`, else `pai.local.toml`; R7-RUL-033): `pai handoff seal` needs the round's project
there, and a round never made it, so the lanes could not seal. The preview prints `core config PATH [projects.X]: present | MISSING | NO FILE` with the
table it would write; `--write` appends that table (or creates the file, mode 0600) before any worktree is made. A project it cannot build (an
unreadable file, a vault without the `Agent Inbox` folder) refuses the write and names the `pai init ...` command to run by hand. The key is
the round's project name (`[project.NAME] core_project = "KEY"` in round.toml names another). `--no-core-config` skips it. ROUND.json records
`core_config` {path, project}.

1. **Main clone**: every directory under `--search` (default `~` and `/srv`, five levels down)
   with a `.git` *directory* whose `origin` is `github.com/OWNER/NAME`. A linked worktree is not
   a main clone. If it finds several, it refuses and lists them; choose one with `--repo`.
2. **Base**: `--base SHA` (the owner-confirmed full SHA), else `git ls-remote origin
   refs/heads/main`. If the base is not in the clone yet, the write is refused and the message
   shows the fetch command. `new` itself never fetches.
3. **Vault**, in this order: `--vault`, `vault` in round.toml, the prompt file's location (the
   nearest parent folder that has an `Agent Inbox` folder), then `$VAULT`. A configured
   folder without an `Agent Inbox` is refused, not skipped.
4. **Prompts** (r6-prepare.sh's rules):
   - fill `{{RUN_ID}} {{BASE_SHA}} {{VAULT}} {{WORKTREE_ROOT}} {{WORK}} {{HANDOFF_ROOT}}
     {{PROJECT}}`, plus any `--set NAME=VALUE`;
   - refuse when any `{{UPPER_CASE}}` is left; `{{` alone or `{{lower}}` is not a placeholder;
   - split the note's ```` ```text ```` blocks: block 1 is Part 0, and each further block must
     start with `线名：<lane>。`. Each lane file is Part 0 plus that lane's block. A note with a
     single block is one lane named after the project.

   When the prompts lane provides `pai/promptlib.py` with `render(text, values) -> (text,
   missing)`, that renderer is used instead.
5. **Worktrees**: `<trusted_root>/<lane>` on `worker/<round>/<lane>` from the base. Re-running
   is safe:
   - `exists`: the worktree is already there on its branch;
   - `add-existing-branch`: the branch exists, its commits are kept;
   - `create-branch`;
   - `CONFLICT`: a folder in the way, the branch checked out elsewhere, or a path outside the
     trusted root. Nothing is written while any lane is in conflict.
6. **Files**: per-lane work and handoff folders (an existing handoff folder is never touched),
   ROUND.json, and the board.
7. **Lane definitions** (R7): `--lanes FILE`, else `<vault>/Agent Inbox/<ROUND>/LANES.toml` when it is there
   (format `pai-lanes/1`, [LANES.md](LANES.md)). Without `--lane`, the lanes are the file's. Every lane must be defined
   in it, and its `round` must be ROUND; any problem in the file refuses the whole command. The preview prints, under
   each lane, the L2 file it will get (`CLAUDE.local.md` / `AGENTS.override.md`), whether it imports or copies
   AGENTS.md, and the warnings (a CLAUDE.md symbolic link, Claude and Codex reading different rules, ...).
   With `--write`, each defined lane's L2 is written after its worktree (`l2  LANE  wrote | unchanged ...`); a lane
   whose L2 is refused (for example your own CLAUDE.local.md is already there) is reported as `REFUSED`, the others
   go on, and the exit code is 1. `--no-l2` skips the L2 files.

8. **Worker prompt and queue** (for every lane with a definition):
   - **Queue**: `<work_dir>/queue` (`pai queue`), one item per LANES.toml item, a checkpoint after every 10th item and after the
     last; titles come from INTAKE.md or the lane text where they name the ID. ROUND.json records it as the lane's `queue`;
     `status`, `collect`, `budget` and the L2 use that file. An existing queue is never rewritten (a re-run reports it).
   - **Prompt**, when there is no `--prompt` note (and none in round.toml): the library's `worker-base` (the project's copy in
     `<vault>/PAI/prompts` when it is there) plus the lane part generated from the definition; see *pai round prompt render*.
     Written to `<work_root>/prompts/<lane>.txt` (mode 0600), with its sha256 in ROUND.json. A lane without a definition
     gets none, and the preview says so.
   - The prompt is checked for unfilled placeholders and for one rule stated two ways; either refuses the whole write
     (`--allow-conflicts` when the check is wrong).

## pai round prompt render

```
pai round prompt render LANE [--write] [--print] [--allow-conflicts] [ROUND.json | --round-file ROUND.json]
```

One step from the round's record to the text a worker gets; nothing is assembled by hand.

- **Sources**: the `--prompt` note of the round, split and filled as above; else `worker-base` plus the lane part (name, goal,
  items and titles, queue, files, reading list, checks, the lane's `overrides`, how to seal and finish). Text you want to add
  for one lane goes into `<vault>/Agent Inbox/<ROUND>/_prompt/<lane>.md`.
- **Braces**: known `{{NAME}}` placeholders are filled in the library text and in your text; an unknown one is refused.
  `${{ matrix.os }}`, `{{ spaced }}`, `{{lower}}` and `\{{NAME}}` stay literal.
- **One rule, two values** (prompt and L2 together): base commit, worktree, branch, work folder, handoff folder, lane name;
  whether git may be run, whether the worker commits, whether it asks the owner; and lines `- rule KEY: VALUE`. The check
  reads wording patterns, so it can miss a contradiction said another way. A lane that may run no git at all says
  `git = "none"` in LANES.toml (the base text then says so itself) instead of adding an override against it.
- `--print` puts the whole prompt on standard output (the report goes to standard error): this is the text the owner confirms.
- `--write` rewrites the prompt file and records the new sha256; `CHANGED` means the owner has to confirm again.

## pai round status

```
pai round status [ROUND.json | STATE_DIR | --round-file ROUND.json] [--json] [--board]
```

One line per lane. It reads tmux, /proc and files only, and never asks a model:

| column | from |
|---|---|
| session name | the `--name` in the Claude process's own command line, checked against ROUND.json |
| window | `tmux list-panes`, matching the exact `session:window` names |
| state | `running` (footer says *esc to interrupt*), `idle`, `blocked-on-dialog`, `owner-draft`, `queued`, `exited` (pane dead, or no Claude process under the pane), `no-window`; see *States* below |
| worktree | `clean`, `N changed` (untracked files count) or `missing` |
| l2 | the lane's L2 ([LANES.md](LANES.md)): `ok`, `stale` (AGENTS.md or the lane's LANES.toml entry changed since it was written), `edited` (by hand), `missing`, `dirty` (git sees it), `error`, or `-` for a lane without a LANES.toml definition; error lines follow under the lane |
| guard | `on` when the running Claude was started with the lane's guard file (see launch), `off` when it was not, `-` without a Claude |
| checkpoint | the newest `cp-*` in the lane's handoff folder; `+R` when it has RESTART.md |
| queue | Totals and the next item of the lane's `queue` (ROUND.json; else `<work_dir>/queue`) |

The round is found from, in order: the argument, `$PAI_ROUND`, or the newest open ROUND.json
under `$VAULT/Agent Inbox` (when `$VAULT` is not set, under the `vault` of `round.toml`, which `pai init` writes). `$PAI_ROUND_TMUX_SOCKET` selects a tmux server other than the
default one. `--board` also refreshes BOARD.md. In a round with headless lanes (`pai round launch --headless`), BOARD.md, the lane
notes and the round's note do not show `no-window` for them (a headless lane has no window by design): they show the state `pai round
brief` shows (running, done, ended without DONE, failed, sign-in expired, killed, not started) and the round's spend as `pai round budget`
counts it, and the lane note's front matter gains `headless_state`, `headless_exit`, `headless_cost_usd`, `headless_runs`, `headless_usd`
and `headless_done` (the existing fields and values are unchanged; `status` still says `no-window`). Only an expired sign-in sets
`needs_owner`. A round with no headless lane writes the same pages as before. `--json` prints `pai-round-status/1`: the round
header plus one object per lane with all of the columns above, plus `agent_pid`, `agent_name`,
`name_ok` and `why`, and `l2` with `l2_problems` (`[{level, code, message}]`, from `pai round l2 LANE --check`).
With `--write-vault` the lane note shows the L2 state, and a missing, stale or dirty L2 counts as needing the owner.

A lane whose screen is held by a dialog is listed under **NEEDS THE OWNER** with what to run: for the folder-trust dialog the exact
`pai round answer LANE --trust yes --write` (and `--trust no`), for any other dialog the `tmux attach` line (pai answers only the
trust dialog). `--json` rows carry the same as `needs_owner` (`kind`, `what`, `commands`, `attach`) and `guard`.

`--watch SECONDS` (implies `--write-vault`) rewrites the vault notes every SECONDS until Ctrl-C and re-reads the round and the
collect result each time, so `PAI/Home.md` and the lane notes never show an `updated` older than 5 minutes while it runs, except while it holds for a paused round (a note whose
content did
not change is touched when its stamp is that old; without `--watch` an unchanged note keeps its stamp). `pai round collect --write-vault` refreshes them the same way.
A timer is yours to install; pai installs nothing. An example, a systemd user unit (`~/.config/systemd/user/pai-round-watch.service`):

```
[Unit]
Description=pai round status --watch

[Service]
Environment=VAULT=/path/to/vault PAI_ROUND=/path/to/vault/Agent Inbox/R7-20261123/ROUND.json
ExecStart=/usr/bin/env pai round status --watch 300
Restart=on-failure

[Install]
WantedBy=default.target
```

Start it with `systemctl --user enable --now pai-round-watch`, stop it with `systemctl --user disable --now pai-round-watch`. Without systemd, run the
same command in a tmux window, or from cron every 5 minutes without `--watch`: `*/5 * * * * pai round status --write-vault >/dev/null` (the unchanged-stamp rule then applies; use `--watch` for the 15-minute guarantee, which does not apply while it holds for a paused round).

## pai round l2

```
pai round l2 LANE [--write | --check] [ROUND.json | --round-file ROUND.json]
```

One lane's L2 (`CLAUDE.local.md` for a Claude lane, `AGENTS.override.md` for a Codex lane; see [LANES.md](LANES.md)).
Without a flag it previews: the target, why that file, the problems and the diff. `--write` first re-reads the lane
from the round's LANES.toml (so an edited LANES.toml takes effect), writes the file (excluded from git, checked with
`git status --porcelain`, rolled back otherwise), its copy and record in the lane's work folder, and updates the lane in
ROUND.json. `--check` lists the problems and exits 1 when one is an error: `missing`, `stale-l0` (AGENTS.md changed),
`stale-def` (LANES.toml changed), `tracked`, `dirty`, `budget` (Codex: over 32 KiB), `import-missing` (the file must start
with `@AGENTS.md` and does not); `edited-by-hand` and the repository warnings (`symlink-entry`, `symlink-as-text`,
`claude-codex-differ`, `no-l0`) are listed but do not fail it. Use it after AGENTS.md or LANES.toml changed, or after a
worktree was removed and recreated (`git worktree remove` deletes the excluded L2 too).

The Claude process is looked up in /proc among the pane's process and its descendants. This is
needed because `pane_current_command` can read `bash` while Claude runs: Claude starts its own
bash for tools.

### Flags under a lane

These come from the same sources: the screen, Claude Code's own session record
(`$CLAUDE_CONFIG_DIR/sessions/<pid>.json`, from 2.1.32x on, matched to the exact pid), tmux, and
the queue log.

| flag | meaning |
|---|---|
| `fresh: no prompt yet` | idle on the start screen (banner and input placeholder): the session was opened but nobody pasted a prompt |
| `RC on` | the session record has a Remote Control bridge (ids and links are not shown; see below) |
| `update waiting` | Claude says an update is installed and waits for a restart |
| `Claude's record: X` | the record's status disagrees with what the screen shows |
| `no screen change for N min` | tmux `window_activity` is 30 minutes or more old |
| `N open review note(s)` | notes written with `pai agents notes add` or on the rules page that no step has used yet; the flag gives the `pai agents notes draft` command with this round's folder filled in (docs/REVIEW-NOTES.md) |
| `checkpoint overdue` | 10 or more items finished since the queue's last checkpoint event (or since the start) |

**Why the board never carries Remote Control links** (owner decision D-RND-2 = A):
- the board, the lane notes and Home.md sit in the vault, and the vault syncs to every device;
  a link there gets copied wherever the vault goes;
- on 2026-11-22 several sessions of this round shared the same bridge id prefix, so which link
  belongs to which lane is not verified;
- PAI's publication check refuses Claude session links in anything that becomes public, and a
  vault page is one copy away from a PR body.

Status therefore shows only `RC on`. Open the session from Claude Code itself (`/remote-control`
in the lane) or from claude.ai.

`--json` carries the same facts: `fresh`, `update`, `quiet_seconds`, `record` (status,
waiting_for, version, name, rc) and `queue.since_checkpoint`.

### Heartbeat of a headless run

A headless run has no window, so status cannot tell "working" from "stuck" by the screen. While a run holds the lane's
lock, the lane's line carries a second line from `<work_dir>/headless.beat.json`, which the run writes when claude is
started (start time, `--timeout`, `--grace`, the output and `.err` paths) and marks ended when it is over:

```
headless: running now (guard on); 3 run(s), 1.2000 USD, last exit 0
running 41m12s, 78m48s of --timeout left; last activity 2m05s ago (alpha.err); QUIET 17 min
```

- *last activity*: the newest modification time of the run's output file and `.err`, of the lane's handoff folder and of
  what lies directly in it. The worktree and deeper folders are not looked at. Nothing newer than the start: counted from the
  start. `claude -p --output-format stream-json --verbose` writes one line per event, so the output file grows while claude works
  and counts as a signal, as do the `.err` and the handoff folder. The format was checked against the NAS runner's 551
  recorded runs; whether claude flushes each line to disk while it works was not checked, and PAI's own path was never run
  with a real claude.
- *QUIET N min* (*QUIET N s* when the threshold is under a minute): the last activity is `[headless] quiet_after_s`
  (round.toml, default 900) or more ago. The configuration is the one `pai round --config` names, else the default place
  (`PAI_ROUND_CONFIG` or `~/.config/pai/round.toml`); `status` and `status --watch` use it.
- *PAST --timeout*: the timeout has passed and the run is being ended (the grace period).
- A record that is missing or cannot be read is said so (`heartbeat unknown: ...`); the run is shown as running as before.
- `--json`: `lanes[].headless.beat` (`elapsed_s`, `timeout_s`, `remaining_s`, `last_activity_s`, `last_activity_in`,
  `quiet`, or `ok: false` and `problem`), `null` when no run is going.
- It is a display: nothing is killed, stopped or paused because a run is quiet. A shown time is the clock at the moment of
  the call (the numbers are rounded to 0.1 s).

### States

The checks run in this order; the first one that matches wins.

| state | when | `needs_owner` |
|---|---|---|
| `exited` | the pane is dead, or no Claude process runs under it | yes, when items are left |
| `blocked-on-dialog` | a Claude Code dialog replaced the input box. `dialog` names it: `trust` (folder trust, see below), `teach-auto-mode` (*Teach auto mode about your environment?*), `permission` (*Do you want to proceed / make this edit / create …*), or `other` (*Enter to confirm · Esc to cancel* with no normal footer) | yes |
| `owner-draft` | the input box holds typed, unsent text. `draft_chars` gives its length; the text itself is never stored | yes (a reminder) |
| `queued` | the screen shows *Press up to edit queued messages* | no |
| `running` | the footer says *esc to interrupt* | no |
| `idle` | Claude runs, its input box is there, and it is not working | no |

**Draft or placeholder?** Status reads the screen with its colours (`capture-pane -e`). Text in
the input box that Claude draws **dim** (SGR 2) is never a draft. This covers its `Try "…"`
placeholder, and also its prompt suggestions: on 2026-11-22 a real lane showed a whole dim
sentence that nobody had typed. Only normal-weight text counts as an owner draft.

A dialog is recognised only when **no input box** is at the bottom of the screen. A transcript
that quotes a dialog's wording above an input box is therefore not a dialog. The `--json` rows
carry `dialog`, `draft_chars`, `busy` and `input` (whether an input box is on screen).

### Recognising the folder-trust prompt

The `trust` dialog requires all three of these:
- the dialog's own wording within the last 30 lines of the screen: *Quick safety check*, *Is
  this a project you created or one you trust*, *Yes, I trust this folder*, *Do you trust the
  files in this folder*, or *Yes, proceed*;
- its *No, exit* option;
- none of Claude's normal footer within the last 4 lines (*esc to interrupt*, *? for
  shortcuts*, *shift+tab to cycle*, *auto mode on*, …).

The third condition matters: a worker whose own prompt quotes "Yes, I trust this folder" is not
waiting at a trust dialog. The test screens are in `swarm/tests/fixtures/round_screens/`; their
README says which screens are real captures and which are synthetic. pai never answers a trust
prompt.

## pai round launch

```
pai round launch LANE [--paste-prompt] [--wait SECONDS] [--allow-unbracketed] [--allow-stale-l2] [--write]
pai round launch LANE --headless --max-budget-usd N [--resume] [--timeout SECONDS] [--grace SECONDS] [--stop-at-5h PERCENT] [--stop-at-week PERCENT] [--allow-stale-l2] [--write]
pai round launch LANE --headless --max-budget-usd N --detach --write [the same options]
pai round launch L1 L2 ... --headless --max-budget-usd N --detach --write [the same options]
pai round wait [LANE ...] [ROUND.json | --round-file ROUND.json] [--timeout SECONDS] [--refusals [--full]] [--strict-handoff]
```

- `claude --model M --effort E` come from the lane's `model` / `effort` (LANES.toml), else `[routing.lanes.<lane>]`, else
  `[routing]` `default_model` / `default_effort`; none set: claude's own default. The values and where each came from are printed
  and recorded in ROUND.json (the lane's `events`, kind `launch`). `--effort` is `claude --help`'s own flag (low, medium, high,
  xhigh, max).
- **Guard** (R7-RUL-034): claude is started with `--settings <work_dir>/guard-settings.json`, a file `launch --write` writes in the lane's own work
  folder (nothing goes into the worktree, the repository or anyone's global settings). It holds `permissions.deny` for git/gh writes and the
  PreToolUse hooks of `swarm/guard.py` (through `swarm/round_guard.py`): no git/gh writes, nothing touching `.git`, no writes outside the worktree
  except the lane's handoff and work folders and /tmp, and, for a lane with a scope in LANES.toml, no writes in the worktree outside
  `scope.write` + `scope.append_only`. Each hook has `"onFailure": "block"` and `"timeout": 120` (seconds): a hook that times out
  or crashes refuses the call (before, Claude Code ran the command as if the hook had allowed it). That needs Claude Code 2.1.295
  or newer, so launch (with or without `--headless`, a preview too) first asks `claude --version` and starts nothing when the
  version is older or cannot be told (`claude update` upgrades it). A window launch asks through the login shell that
  starts the window (`$SHELL -lc 'claude --version'`), so the claude that is asked is the one that runs. `--no-guard` starts without. `pai round status` shows `guard on|off` from the running process's own
  command line, and `guard old` when its settings file has no `onFailure` (written by pai 1.1.2 or older: stop the
  worker, then launch the lane again); the vault note lists a worker running without it or with old hooks. The hook sees tool calls, and a script only in two cases: a file that the same command writes with a here-document (`cat > F <<'E'`, `tee F <<'E'`) and then runs with a shell (`bash F`, `sh F`, `. F`, `source F`, `./F`, `chmod +x F && F`) is read as if its lines were typed, with the same rules as a typed command (the git rules, where it writes, and with the lane policy what it deletes and kills: `pkill`, `tmux kill-server`, `rm` outside the lane), and the refusal names the script and the line (relative paths are read from the hook's working folder; a `cd` inside the script is followed within that script only; a script that writes through a variable the guard cannot resolve, such as `D=$(mktemp -d); … > $D/x`, or runs `kill $PID`, is refused exactly as typed, which an existing script was not before; a script that writes and runs another script is read at every level); a file that already exists is read the same way when a shell runs it and it is a regular file of at most 16 KiB and 300 lines, inside the worktree or the lane's own folders, and not tracked by git (a tracked script, such as a test helper, is not read). It still does not read what `python3 x.py`, `node x.js`, `make` or any other program does, nor a script it cannot read or that has 300 lines or more, nor one that is run through a variable, a glob, `if`/`then`, `timeout`, `xargs` or `<`, after a `cd`, or as a copy under another name. It is a guard against slips, not a sandbox. Whether a real Claude
  Code honours it is checked by the mastermind in a real run.
  What the write check reads (`swarm/guard.py`): a write target has to be a literal path, with one exception. A variable counts as its value
  when it is certain what it holds: assigned once, by a statement of its own at the top level (`W=/abs/dir; cp a $W/x`, or `export W=/abs/dir`;
  not after `&&`, `||`, `|`, `&`, not inside `( )`, `{ }`, `if`, `for`, a function), to a literal absolute path (no `$`, glob or brace), and the
  name nowhere else in the command (no second assignment, `unset`, `read`, `for W`, `${W:-x}`); a value with a space needs the reference in
  double quotes. `$PWD` and `${PWD}` at the start of a word mean `.`. The path found is checked like any other, so a variable that points
  outside the lane is still refused; every other variable is refused ("cannot tell where this command writes"). A variable can also hold
  another certain variable plus a literal tail (`W=/abs; S=$W/split`; `W` assigned once too, before `S`); the result is checked as the real path
  (`..` included). A `%H` in a date format is not a mention of `H`. `cd "$H"` follows the variable, but a `cd $VAR || …` is not followed (it may
  fail). `$$` and `$PPID` are only digits, so `> /tmp/log.$$` is checked by its directory like any literal path. A file descriptor in front of a
  redirection (`2>/dev/null`) is not an operand.
  Once the command sets `IFS`, no variable is replaced (an unquoted `$W` is split into words). A replaced variable whose path has a `.git`
  segment (a nested repository) is refused like the literal path. A line that ends with a backslash is joined to the next one before any
  check, as the shell does (here-document bodies are left alone). `rm`, `kill` and `tmux kill-*`
  still want literal paths. `git archive` and `git apply --check` (or `--stat`, `--numstat`, `--summary`, without `--apply`, `--index`,
  `--cached`, `--reject`, `-3`) only read and are allowed; `git archive --remote`, `--exec` and any other `git apply` are refused (one exception: a plain
  `git apply` with only the usual options in a scratch copy that is in no git repository, where the cwd the guard follows and every parent are free of
  `.git`, in the task's or an extra path, in a plain `;`/`&&` sequence without `git -C`, GIT_* or `--directory`, counts as writing the cwd: the replay of a patch
  in a `git archive | tar -x` copy; no command earlier in the same command may change what `cd` or `git` mean: an alias, `builtin`/`command`, `CDPATH`, a
  link, `GIT_DIR`, `git --git-dir=...` or `git-apply` all end the trust), and the
  file of `git archive -o` is a write target; `git apply --build-fake-ancestor FILE` writes FILE and is never read-only. `git archive` is read-only only when nothing can hand it a `tar.<format>.command` config
  (a program it would run): none of `GIT_CONFIG_COUNT`, `GIT_CONFIG_PARAMETERS`, `GIT_CONFIG`, `GIT_CONFIG_GLOBAL`, `GIT_CONFIG_SYSTEM` in the
  hook's own environment, no `GIT_*` assignment anywhere in the command (prefix, `env X=...`, `export X=...`, a statement of its own;
  quotes and backslashes in the name do not hide it), none of the ways to get one without writing its name (a name from a variable
  `env $V=1`, `env -S`/`--split-string`, `.`/`source`/`eval`, `BASH_ENV`, `ENV=`, `--rcfile`, `--init-file`, `xargs env`), no `git -c`;
  otherwise it is refused and the reason says which. Not holes: `source`/`eval` as a quoted argument (`grep -n 'source' f`), a variable in the arguments of a program after `env A=1 prog`, and `$x=` inside the string of `echo`, `printf`, `grep`, `python3` and the like; the write check reads the body of a here-document that a shell runs (`ssh host <<'E'`, `source /dev/stdin <<'E'`, `| sh`) like any command. An unpacking `tar` (`-x`, `--extract`, `--get`, also `xf`, `-xzf`) writes into
  `-C DIR` / `--directory DIR` (the current folder when there is none; nothing with `-O`), alone or at the end of a pipe, and `tar -cf OUT`
  writes OUT; those are checked like any write target (`bsdtar --cd DIR` and `busybox tar` count too). A tar that is told to run a
  program (`--to-command`, `-I`/`--use-compress-program`, `--checkpoint-action`, `-F`/`--info-script`, `--new-volume-script`,
  `--rsh-command`) is refused: "tar runs a program here, so the guard cannot tell where it writes". Wrappers with a value
  (`nice -n 10`, `ionice -c 3`, `timeout -s KILL 5`, `chrt -r 10`, `stdbuf -oL`, `env -S`), `setsid`, `busybox`, and the words `then`, `do`,
  `else`, `{`, `!` before a program are looked through, so the program behind them is checked.
  **The guard is a filter for the usual ways of writing a command, not a sandbox.** What it does not read: a `--transform` (its `e`
  flag runs a command), a member name that climbs out of the folder, any unpacker other than tar (`cpio`, `unzip -d`, `pax`, `7z`,
  `python3 -m tarfile`, a script), a program name kept in a variable (`$t -x -C /out`), what `xargs` runs (its targets are unknown, so
  a writer behind `xargs` is refused, but its own options are not read), a file that a program writes by itself, a function body, an alias or a
  program name from a substitution (`alias g='git -c ...'`), a config file that git finds through `HOME` or `XDG_CONFIG_HOME`, a string
  that a wrapper runs (`flock f -c '...'`), and the text of a file that is sourced. `taskset`, `flock`, `strace`, `numactl`, `unshare` and
  similar wrappers whose options are not read are refused when a writer (`cp`, `tar`, `tee`, ...) stands behind them; the dashed git
  commands (`git-commit`, `git-archive`) are read as `git commit`, `git archive`. It refuses what it cannot read when a write target is involved, but an unknown program is not
  checked for where it writes. The body of a here-document with a quoted delimiter (`python3 - <<'E'`) that goes to a program that
  is not a shell is data and is not read as shell; with an unquoted delimiter only its `$(...)` and backticks (which the shell runs) are
  checked as commands; a body for `bash`, `sh`, `eval`, `ssh` is still checked line by line.
  Also allowed (PAIR10): `git worktree list` and `git config --get`/`--get-all`/`--get-regexp`/`--list`/`-l` (with `--global`,
  `--show-origin`, `--name-only` and the like; `git config NAME VALUE`, `--add`, `--unset`, `--edit` stay refused); `.git` as the value
  of an exclude option (`diff -x .git`, `--exclude=.git` of `diff`/`tar`/`rsync`, `grep --exclude-dir=.git`) or as an operand of a
  program that only reads (`cat`, `ls`, `head`, `tail`, `stat`, `wc`, `file`, `find` without `-delete`/`-exec`, `sed` without `-i`),
  not inside a command substitution; `git archive ... | tar -x [-f -] -C LITERAL` before a scratch-copy `git apply` (a `cd` below the
  unpacked folder is not followed); in `A && W=/literal && cmd $W` the assignment holds for the rest of that `&&` chain (not after `;`,
  `||`, `&`, nor in `if` or a subshell); `W=$PWD` holds the folder the guard tracked there (literal `cd` steps; otherwise not trusted).
  Refused since PAIR13: `cd X; W=$PWD` (after `;` or a newline the cd may have failed: `$PWD` counts only when every `cd` before it
  is joined to it by `&&`, as in `cd X && W=$PWD && cat > $W/f`); git with `-p`/`--paginate`, or in a command that names `GIT_PAGER`
  or `PAGER` (a pager is a program; `GIT_PAGER=cat`, an empty value and `--no-pager` are fine); the files of `sed`'s `w`/`W` and of
  `s///w`, of `find -fprint`/`-fprint0`/`-fprintf`/`-fls`, of `diff --output=`, `sdiff -o` and git's `--output=` are write targets
  like any other; `sed`'s `e` command and `s///e` (they run a program) are refused, `sed -f FILE` (a script the guard cannot read) when the task has paths.
- A lane without a LANES.toml definition still gets `--add-dir` for its handoff and work folders (those that exist).
- For a lane defined in LANES.toml (R7): each of its `add_dirs` that exists is passed as `claude --add-dir DIR`
  (default: the lane's handoff and work folders), so the worker can write its handoff without a "Read outside the
  working directories" prompt. Launch refuses (exit 1, nothing started) while `pai round l2 LANE --check` has an error;
  `--allow-stale-l2` starts it anyway and prints each problem as `ALLOWED`.

- Opens the lane's tmux window in its worktree. If the round's tmux session does not exist,
  it is created.
- The window runs a login shell, `$SHELL -lc 'claude --remote-control --name "<PROJECT>
  <ROUND> <LANE>"; exec $SHELL -l'`. The shell stays after Claude exits, so `status` shows
  `exited` rather than a vanished window.
- Without `--write` it only shows the command and the tmux action.
- A window whose Claude is still running is never touched. A window left with only its shell is
  restarted in place (`respawn-pane`).
- **Folder trust**: if the dialog appears, launch reports `TRUST` with the window to attach to,
  and exits 1. It never answers the dialog.

`--paste-prompt` is off by default. When given, launch pastes the lane's rendered prompt file:
- only if the file's sha256 still equals `prompt_sha256` in ROUND.json;
- only once Claude is `idle`;
- as one bracketed paste (`swarm/panes.py`), followed by one Enter after a second check.

Each step is recorded in `<work_dir>/round-dispatch.json`, using dispatch.py's words:
`sending` → `typed` → `sent`, or `unknown`.

- **Any** record for the same text is final. The prompt is never pasted twice, and an `unknown`
  record needs a person to look at the lane.
- Nothing is pasted while the trust dialog is on screen: the keys would answer it.
- If the trust dialog appears, or the Claude process changes, between the paste and Enter, Enter
  is not pressed and the record becomes `unknown`.

### Headless: no terminal, no trust dialog

`--headless` runs the lane once as `claude -p --output-format stream-json --verbose` in its worktree and waits for it: in the foreground, or, with
`--detach --write`, in the background (see "Headless in the background: `--detach` and `pai round wait`" below). It is for a machine where nobody can answer an interactive window.

| | |
|---|---|
| prompt | ROUND.json's `prompt_file` on standard input; refused when its sha256 no longer matches |
| guard | always (`--settings`, the same hooks); `--no-guard` is refused |
| budget | required: `--max-budget-usd N`, or `[headless] max_budget_usd` in round.toml; passed to claude. The owner decides the number |
| permission mode | the lane's `permission_mode`, else `acceptEdits`; never a bypass flag |
| allow rules | since PAIR12 (O14) every headless run allows four read-only rules by default, `DEFAULT_ALLOW` next to `DENY` in `swarm/round_headless.py`: `Bash(git apply --check:*)`, `Bash(git status:*)`, `Bash(git log:*)`, `Bash(git show:*)` (not `git diff`: with a path outside the repository it prints any file the user can read, and the guard judges writes, not reads; no command that writes, commits, pushes or reaches the network; the guard hooks still judge every call). The owner's rules under `[headless] allowed_tools` in round.toml come first, then each default the owner did not list (passed together as `--allowedTools`; the preview line reads `allow    N built-in read-only rule(s) and M from round.toml [headless] allowed_tools: …`, and a default that a deny rule covers is marked `(default; also denied: no effect)` or `(default; covered by deny RULE: no effect)`; to stop a default, add it to `disallowed_tools`). Beyond the defaults, none unless the owner lists them (a rule for every command is refused; a rule that is also on the deny list, or narrower than a deny rule's `Tool(prefix:*)` (`Bash(curl https://x:*)` under `Bash(curl:*)`, `WebFetch(domain:x)` under `WebFetch`), has no effect, deny wins, and the preview marks it `(also denied: no effect)` or `(covered by deny RULE: no effect)`; a rule wider than the deny is not marked). In one real `acceptEdits` run (Claude Code 2.1.332) the lane was refused `go test`, `pai queue` and `pai handoff seal`; the preview warns when round.toml lists no allow rule (`no allow rule in round.toml (only the read-only defaults)`) |
| MCP | always `--strict-mcp-config`, **with no switch to turn it off**: no MCP server loads, whatever the user's own Claude settings list. `[headless] mcp_config = "/abs/path.json"` in round.toml (the owner's file, listing only the servers allowed) adds `--mcp-config` for that one file; a file that is missing, is not JSON or is not an object refuses the run before anything starts |
| deny rules | always `--disallowedTools` with a built-in list: the writing forms of `git apply --check` (`--apply`, `--index`, `--cached`, `--3way`, `-3`, `--reject`, `--intent-to-add`, `--build-fake-ancestor`, and their abbreviations; the guard refuses these too, and it alone refuses `-3` bundled with other short options) and the 20 rules of the NAS runner: `WebFetch`, `WebSearch`, `Bash(git push:*)`, `Bash(git remote:*)`, `curl`, `wget`, `ssh`, `scp`, `rsync`, `sudo`, `su`, `rm -rf /`, `rm -rf ~`, `crontab`, `systemctl`, `docker`, `pip install`, `npm install`, `printenv`, `env` (the guard hooks do not look at the network; this list blocks only these tools and command prefixes, it is **not a sandbox**: an allowed `Bash(python3:*)`, `node` or any other interpreter, `git fetch`/`git clone`, `gh` reads and the like can still reach the network, so do not list such a rule under `allowed_tools` unless you accept that). `[headless] disallowed_tools` in round.toml only **adds** rules; the built-in ones cannot be removed from configuration (to drop one, change `DENY` in `swarm/round_headless.py`: deliberate). The variadic flags `--allowedTools`, `--disallowedTools` and `--mcp-config` are each followed by another flag, also with `--resume`. The preview prints an `MCP` and a `deny` line and the `headless-start` event in ROUND.json records `mcp_config`, `deny_builtin`, `deny_extra`. **Headless only:** the window launch (`pai round launch` without `--headless`, which the owner watches) is unchanged |
| refusals | an interactive Claude of the lane in tmux, another headless run of the lane, a stale L2, a codex lane, a claude that says it is not signed in (see "Sign-in check" below) |
| sign-in check | see "Sign-in check" below |
| record | `<work_dir>/headless/<time>.jsonl` (claude's events, one per line; runs made before that left `<time>.json`, one result object, and are read the same way) and `.err`; the cost is the last `result` line; cost appended to `<work_dir>/usage.jsonl` (so `pai round budget` counts it) and ROUND.json `headless`; no result: cost `UNKNOWN` |
| `--resume` | `claude --resume <last session>` with the resume message of the newest RESTART.md; only the cost added since the last run is counted |
| `--timeout` | default 7200 s; must be a number above 0 and at most 2000000 (about 23 days; a larger value ends in an error once claude has started) (`-1`, `0`, `nan`, `inf` are refused before anything starts, exit 2; with several lanes none is started); the process group gets SIGTERM, then SIGKILL after `--grace`, as on Ctrl-C, SIGTERM and SIGHUP (a SIGKILL of pai cannot be caught and leaves claude running) |
| `--grace` | default 30 s (0 = none; a negative or non-finite value is refused before anything starts, exit 2): between SIGTERM and SIGKILL after a timeout or an interrupt; a second interrupt skips the wait. The run then writes `<time>.partial.md` (git status and diff against the base, newest checkpoint, `.err` tail, what was reaped) and a section "What claude had done": assistant events (the stream has one line per content block, so this is not claude's turn count), tool calls, the names of the last 10 tool calls (never their arguments) and the first 500 characters of the last assistant text, read from the output file |
| private TMPDIR | each run gets `<work_dir>/headless/<time>.tmp/` and `PAI_RUN_ID`; when it ends, processes of this user that carry that `PAI_RUN_ID` are ended, tmux servers whose socket is in it are stopped with `-S`, and the folder is removed. A process that clears its environment is not found |
| worker environment | claude does not get the caller's configuration: no `PAI_*` variable except `PAI_RUN_ID` (set by launch) and `PAI_BUILD` (if the caller set it), and no `VAULT`, so a test or script the worker runs cannot follow `PAI_ROUND_HOME`, `PAI_ROUND_CONFIG` or `PAI_CONFIG` to the coordinator's real configuration and vault. The guard hook needs none of them (its command line and settings file carry everything), and the background launcher of `--detach` keeps them; only the claude it starts is cleaned. Since PAIR12 claude also gets a private `PAI_SWARM_HOME=<run TMPDIR>/pai-swarm` (so pai in the worker never uses the real `~/.cache/pai-swarm`: the JEV usage ledger and the worktree lock) and an empty `XDG_CONFIG_HOME=<run TMPDIR>/xdg` (0700), so the pai it runs reads no `~/.config/pai/round.toml` or `config.toml`; both go with the TMPDIR when the run ends. `HOME` is not changed (other tools that follow `XDG_CONFIG_HOME`, such as git's `~/.config/git/config` or gh, see the empty folder too). `PAI_NO_GIT_POINTERS` names the Git directory of the worker's repository: the pai it runs does not follow that repository's `pai.*` keys (`pai.config`, `pai.roundconfig`, `pai.workbenchhome`), which name the owner's files, and `pai init` refuses to change them; another repository's keys work as before, also those of another clone of the same project. It prevents mistakes and is not a barrier: a worker can unset it |

### Sign-in check: `claude auth status` before anything starts

On 2026-12-13 a machine's claude login had expired, and `pai round launch --headless --detach` started anyway; the run ended a
few seconds later at no cost. Since PAIR19 the launch asks first, in the preview and with `--write` alike (the `sign-in` line):

- **`claude auth status` says it is not signed in** (`{"loggedIn": false}`, in so many words): the launch is refused, nothing
  is started, exit 1, and the line says `claude auth login`. A batch (`L1 L2 ... --detach`) asks **once** for all lanes (and its
  background runs do not ask again); refused, none of them starts. A single `--detach` is refused by the run it would start,
  with the same text and exit code.
- **The check cannot be made** (an older claude without `auth status`, a timeout, an output this check does not know, claude
  not found): a `sign-in  could not be checked (...); starting anyway` line, and the launch goes on. The question is cut off
  after `SIGNIN_TIMEOUT` (5 s) in `swarm/round_headless.py`.
- **A credential variable is set** (`CLAUDE_CODE_OAUTH_TOKEN`, `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`,
  `CLAUDE_CODE_USE_BEDROCK`, `CLAUDE_CODE_USE_VERTEX`, `CLAUDE_CODE_USE_FOUNDRY`; an empty one does not count): claude can run
  without `claude auth login`, and `auth status` says nothing about such a variable, so it is **not asked** and the launch is
  never refused for the sign-in. Only whether the variable is set is looked at: its value is not read, printed or logged
  (the line names the variable). Whether it is valid is not checked.
- **A lane's earlier run ended on the sign-in** (`reason.login` in a `headless` event, the `authentication_failed` mark of
  claude), and no run of the round has exited 0 without failing since: the preview adds a `sign-in  note:` line naming the
  lane. Only a note, never a refusal (the login may have been fixed since); it goes with the next successful run.
- claude's own answer is never printed or kept: it may name the account.

**What this does not promise.** Only the case "claude says it is not signed in" is caught. How `claude auth status` answers when
a login has *expired and cannot be renewed* has not been verified against a real claude; it may still report `loggedIn: true`
until a request is made. Such a launch starts, and the run ends at once, as before; the end report names it
(`login    claude's sign-in on this machine is not valid ...`) and the next preview carries the note above. Do not read the check as
"stops every expired login". The tests use a stand-in claude only; the real `claude auth status` was not run for this.

### Headless in the background: `--detach` and `pai round wait`

Without `--detach` a headless launch stays in the foreground until claude ends; a caller that has a time limit (a tool's
background command, an ssh session) has to put it in the background itself. With `--detach` pai does it:

```
pai round launch LANE --headless --max-budget-usd N --detach --write
pai round wait [LANE ...] [--timeout SECONDS]
```

- `--detach` goes only with `--headless --write`; with anything else (a preview, or a window launch, `--paste-prompt` included) it is
  refused with exit 2 and nothing is started.
- It starts the same `pai round launch LANE --headless --write` (same options, same checks) in a session of its own
  (`setsid`: no controlling terminal, so the caller's SIGHUP does not reach it), with standard input `/dev/null` and its own
  output in `<work_dir>/headless/<time>.detach.log`. It returns **0 once the run holds the lane's lock and has written
  `headless-start` and its heartbeat**, and prints the background pid, the output file, the `.err` file, the log file and the
  `pai round wait` line. If the caller goes away, the run goes on: it still records its cost, reaps what it started and
  writes a partial report after a timeout or an interrupt.
- A start that is refused before the run begins (round paused, lane lock taken, no budget, stale L2, changed prompt, ...) prints
  the same refusal as the foreground launch, exits with the same non-zero code, leaves no background process, deletes the
  log and removes the `headless/` folder when `--detach` made it for this start (a folder that was there stays). A background
  run that has not started after 120 s is ended (SIGTERM, SIGKILL after 10 s more) and refused; its log is kept and named.
  "Started" is the lane's lock held with the heartbeat written; when the heartbeat cannot be written (a display, which never stops
  a run), the lock held and a new `headless-start` in ROUND.json count as started too, so a run that has begun is never ended
  by the caller, and the output says the heartbeat was not written.
- `pai round wait` is **read-only**: it never writes ROUND.json, a lock or the heartbeat. A run is going while its heartbeat
  has no `ended_at` and its launcher is alive, or another process holds `headless.lock` (probed with a shared flock that is
  released at once; the file is never created). It waits until every listed lane's run has ended (no lane name: every lane
  whose run is going now; none going: it says so and exits 0; a named lane with no run going is reported at once from its last
  recorded run), polling every half second. For each lane it prints the lines a foreground launch ends with (`ended`, `cost`,
  `reaped`, `partial`, and after an error `reason` with what claude said and `login` when its sign-in is not valid) from the run's record in ROUND.json, and whether the lane's handoff folder holds a `DONE` file.
- Exit codes of `wait`: **0** every run ended well; **1** a run failed (stopped, non-zero exit, no result, `is_error`), has no
  record in ROUND.json, or its cost is `UNKNOWN`; **2** `--timeout` ran out (the runs are left going; the lanes still going are
  named) or the command was wrong (unknown lane, bad `--timeout`). Lanes that had ended are still printed at a timeout.
- `wait` also prints, per lane, the `refused` lines of the run (see "Refused tool calls" below).

#### Several lanes with one call

```
pai round launch L1 L2 ... --headless --max-budget-usd N --detach --write
pai round wait [--timeout SECONDS]
```

- Name the lanes before the options. Several lanes need `--headless --detach --write` (the foreground cannot run more than
  one); without them the command is refused with exit 2 and nothing is started. A lane named twice or unknown is refused the
  same way. One lane behaves exactly as before (the batch is only for two or more).
- **All or none to begin with.** Every lane is checked first with the checks of its own start (round paused, lane lock taken,
  no budget, stale or missing L2, changed prompt, missing worktree, a window's Claude already running). If any lane would be
  refused, none is started: each lane's reasons are printed (`REFUSED  LANE: ...`, and `ok  LANE` for the others), the last line
  says `nothing was started`, and the exit code is 1.
- When every lane passes, they start one after the other, each exactly as a single `--detach` does (its own lock, budget,
  pause and L2 check run again in its own process; each prints its background pid, output file, `.err` and log). A lane that
  fails to start after the check (something changed in between): the lanes already started keep running, the output names
  `started` and `NOT started` lanes, and the exit code is 1.
- The last line is one `pai round wait L1 L2 ... --round-file F` for the lanes that started; `wait` without names waits for all.

#### The 5-hour and weekly usage limit (`quota` reading)

claude -p reports its own usage of the account's 5-hour and weekly limits in `rate_limit_event` lines of its stream-json output
(`rate_limit_info.unifiedWindows.five_hour` and `seven_day`: `utilization`, 0.32 = 32%; `resetsAt`, Unix seconds; `status`).
`pai` reads those lines from `<work_dir>/headless/*.jsonl` of every lane of the round (`round_budget.quota_latest`). Nothing is
asked of any server and no credential is read.

- **It is claude's figure for the whole account.** It is not what this round or this lane spent: every other session of the same
  account is in it. The events carry no time of their own, so a reading is dated by the last write of the log it came from (the
  event may be older than that if the run went on after it).
- **Which reading.** The log written last that holds a usable event wins, and inside it the last such event. A window is usable
  only with a finite `utilization` from 0 to 1 and a `resetsAt` that is a sane Unix time; anything else (missing, a string, a
  bool, out of range, a changed format) is "unknown" for that window, never a guess and never an error. A window whose reset time
  has passed is **expired**: it is shown as such and is never used to refuse a launch.
- **`status`, `budget` and `wait`** each print one line when there is a reading, and nothing at all when there is none (the output
  is then the same as before):
  `  quota    5 h 32% (resets 2026-12-13 17:00 UTC), week 13% (resets 2026-12-17 10:00 UTC); read 2026-12-13 15:58 UTC from lane alpha; claude's figure for the whole account, not this round's use`
  (`wait` prints it once, after the lanes' summaries, when it ends because the lanes are done; not after a `--timeout`). The reading
  comes only from the logs already on disk, so it can be hours old: nothing asks claude for a fresh one. `status --json` and `budget --json` gain one key, `quota`
  (`scope`, `lane`, `read_at`, `output`, `status`, `five_hour` and `seven_day`: `{used_percent, resets_at, expired}` or null); the
  key is absent without a reading and no existing field changes.
- **`--stop-at-5h PERCENT` and `--stop-at-week PERCENT`** (with `--headless`; a percent above 0 and up to 100, written `92` or `92%`; there is no
  setting in round.toml). A launch whose newest unexpired reading is at or above the percent is refused (exit 1, nothing started,
  `REFUSED: quota: ...` with the reading, when it was read, from which lane, and when the window resets). No reading, a window
  that is unknown or an expired one lets the launch go on, with a line `quota    --stop-at-5h 92%: usage unknown, ...; not blocking`.
  A run that is already going is never touched, and nothing stops a running lane by itself.
- **Several lanes** (`launch L1 L2 ... --detach --write --stop-at-5h N`): the quota line is not part of the all-or-none check.
  It is asked again before each lane starts; once it is reached the remaining lanes are not started, and the output lists them
  (`not started  L2 L3: the quota line was reached ...`), the lanes already started keep running, and the exit code is 1.
- **A run that ends because the usage is used up.** When the last `rate_limit_event` of a run has a `status` (the event's or a
  window's) that is a string other than `allowed` or `allowed_warning`, the end of the run says
  `  quota    USED UP: claude reported status rejected for five_hour; resets 2026-12-13 17:00 UTC; continue with: pai round launch LANE --headless --resume --max-budget-usd N --write --round-file F`.
  The same is in the `headless` event (`quota_exhausted: {window, status, resets_at, resume}`), in `pai round wait` and, until a newer
  run starts, in `pai round status` (a `quota used up: ...` line; `--json`: `lanes[].headless.quota_exhausted`). Only that field
  counts: the words of the result text ("usage limit reached" and the like) never do. `allowed_warning` is claude's warning, not
  an end. **The real logs this was checked against hold no such event** (451 `allowed`, 4 `allowed_warning`); the `rejected` events in the
  tests are made up from the meaning of the fields.

#### Refused tool calls

When a headless run ends, `pai` counts the tool calls claude was refused, from the `stream-json` output (tool results marked
`is_error`), in four kinds: **guard** (`pai-swarm guard:`), **permission** (claude's permission layer: `Permission to use ...
has been denied`), **classifier** (`auto mode classifier`) and **builtin** (claude's own safety check: `Permission for this
command was denied by a built-in Claude Code safety check`; the count shows `, builtin N` only when there is one). A foreground
end, `pai round wait`, and the `headless` event in ROUND.json (`refused: {guard, permission, classifier, builtin, first, file}`) carry it; so does a partial report (section "Refused tool calls").

```
  refused  guard 2, permission 1, classifier 0
           1. guard: `git push` is disabled for pai-swarm workers [Bash]
```

- No refusal is written as `0`. A record made before this was counted has no `refused` and prints no line.
- The first 3 reasons are listed, each cut at 120 characters. A reason is the refusal text only, never the command (a
  permission refusal names the tool only); text that looks like a credential (`sk-...`, a 32+ character token, `NAME_KEY=value`, `Authorization: Bearer ...` and other credential headers, a secret word with a value (`password=x`, JSON `"password": "x"`, `password hunter2`, `secret: x`), `--token ...` and similar options (a quoted value with spaces included), `curl -u user:pw`, `mysql -pSECRET`, `scheme://user:pw@host`) is
  replaced by `[redacted]`; a secret word with no value after it (`reading the secret store is not allowed`) is kept. The count is a reading of the stream, not a second guard: the wording of a real claude's refusals
  was not checked against a real run (stand-in only).
- A 32+ character run of key characters is masked unless it is a path segment (a `/` next to it) or a file name (`.ext` after
  it), or has no digit and not both cases (an identifier). `sk-`/`pk_` need their separator and are not taken inside a path.
  A base64 secret that contains `/` and stands alone is therefore not masked by the long-string rule (known limit).
- **`<run>.refusals.jsonl`**: beside the run's output in `<work_dir>/headless/`, written when the run ends (an empty file when
  nothing was refused), one line per refusal: `kind`, `reason` (the whole line, masked, at most 2000 characters), `command`
  (the tool call it answered, masked, at most 4000 characters; the file or pattern for a tool without a command), `tool`, and
  `at` only when the stream event has a timestamp; then `command_full`: the whole command, masked, at most 8192 characters,
  and `command_full_cut` (the number of characters left out) only when it was longer. A record written before
  `command_full` existed is read as before. ROUND.json's `refused.file` is its path relative to the lane's `work_dir`
  (`null` when it could not be written).
- **`pai round wait --refusals`**: after each lane's summary, `  refusals N` and every refusal: `    1. [kind] reason`, then
  `       Bash: first line of the command  (K lines)` (the first line cut at 300 characters). A command with a
  here-document (`<<EOF`, `<<-EOF`, `<<'EOF'`) also shows, under that line, every other line that runs (each cut at 300
  characters) and `(here-document: N lines not shown; --full shows them)` in place of each body; a `<<` without its end
  line hides nothing. A single-line command, or several lines with no here-document, read as before. `--full` shows every
  command whole, no line cut (and lists the refusals even without `--refusals`); a command that was longer than 8192
  characters ends with `(N more characters were cut when the refusal was recorded)`. It reads the jsonl, else the output
  file. Without the flag the output is as before.
- **Handoff check** (`pai round wait`): when the lane's `DONE` is there, `patches/N.patch` and `commit-messages/N.txt` must
  pair up, and every `patches/…`, `commit-messages/…`, `proposals/…` file that `NEXT-PR.md` or `RESULTS.md` names (as
  `$HANDOFF/…` or a relative path; a placeholder such as `patches/N.patch`, a glob, or another folder's path is not checked)
  must exist. A gap is a line `  handoff  INCOMPLETE: commit-messages/1.txt missing (named in NEXT-PR.md)` (at most 10, then
  `...and N more`). It does not change the exit code unless `--strict-handoff` is given (then 1). A name ends at full-width
  punctuation (`（）、。，；：「」『』《》！？` and the rest of those blocks), at curly quotes, dashes (`——`) and `·`, as at ASCII punctuation, so
  `commit-messages/1.txt（标题` names `commit-messages/1.txt`; Han right after the extension ends it too
  (`patches/1.patch里`), and `proposals/N-*.patch` or a name with `…` is a pattern, not checked. `commit-messages/N.txt` also pairs with `proposals/N.patch` or
  `proposals/N-*.patch`. A review lane (its folder has `REVIEW.md`) keeps its patches in `proposals/`: there an unpaired patch
  or message, and a `proposals/*.patch` with neither a `.md` beside it nor a commit message, are `  handoff  note: …` lines,
  which never make the handoff incomplete; a file that `NEXT-PR.md` or `RESULTS.md` names and that is missing is still a gap.
- The round file is `--round-file F`, or an argument ending in `.json` or naming a round folder, else `$PAI_ROUND` / the newest
  open round, as for the other commands.
- **Tested with a stand-in claude only**, like the rest of the headless run.

`pai round status` shows `headless: N run(s), cost, last exit` under the lane. **Tested only with a stand-in claude**: whether a
real Claude Code honours the hooks and the cap, how it reports a resumed session's cost, and which commands it may run in that
permission mode are for the owner to try.

### tmux version and bracketed paste

A multi-line prompt must arrive as one bracketed paste; otherwise each line could be entered on
its own. Whether the program in the pane asked for bracketed paste is something only **tmux 3.8
and later** can report (`#{bracket_paste_flag}`). tmux 3.6, the version on Ubuntu and WSL, and
3.5a cannot.

| tmux | What launch, inject and `next --send` do |
|---|---|
| 3.8 or later | Use tmux's answer. If tmux says bracketed paste is off, they refuse (`--allow-unbracketed` overrides). |
| below 3.8 | Infer it from the program. If `#{pane_current_command}` is `claude`, `node` or `codex`, or the round status found the lane's Claude process in the pane's process tree, they send. A lane started by `pai round launch` runs claude under a login shell, so the pane command reads `bash` and the process tree decides. Any other program is refused unless `--allow-unbracketed`. |

How it was decided is recorded with each send, as `bracketed_by` in the ROUND.json event and in
`round-dispatch.json`. Values are `reported by tmux`, `inferred from the command name (…)` or
`--allow-unbracketed (…)`. `--dry-run` prints it too. tmux still sends the bracketed-paste
markers whenever the program asked for them, so with Claude Code the inference changes nothing
on the wire. It only lets pai stop refusing.

The tests cover both paths. `test_round_launch` and `test_round_inject` run once against the real
tmux, and once more (`LaunchTmux36`, `InjectTmux36`) through a wrapper whose `tmux -V` says 3.6
and which blanks `#{bracket_paste_flag}`, as 3.6 does.

## pai round next

```
pai round next LANE [--send [--queue-ok] [--no-enter]]
```

Builds a short resume message from the lane's newest `cp-*/RESTART.md`, falling back to
`<work_dir>/RESTART.md`. The message names the file and its sha256, the next ID (taken from
"下一个是 R6-XXX-NNN"), and the lane's queue. It is printed. `--send` sends it through
`pai round inject` (same checks, records and Enter; `--no-enter` pastes only). When the lane has open
review notes, a second line on stderr says how many and gives the `pai agents notes draft` command;
the notes are not added to the message. Open notes on the whole round (`_round`) get their own such line.

## pai round stop

```
pai round stop LANE [--wait SECONDS] [--exit-wait SECONDS] [--write]
```

Ends one lane's worker session cleanly (R7-RUL-026). Without `--write` it only prints the plan. It checks, from the data
`pai round status` reads (never the screen text): the lane's newest checkpoint is sealed and `SEAL.json` still matches; Claude is idle with an empty
input box (not working, no dialog, no owner draft). Then it sends `/exit` through the same guarded, recorded paste as
`pai round inject`, waits until no Claude process runs under the pane, closes the tmux window, and logs the stop (the lane's `events`
and COORDINATOR-LOG.md). A lane whose Claude already exited just has its window closed. It never signals a running Claude: if it
does not leave within `--exit-wait` the window stays and the exit code is 1.

## pai round pause, pai round resume

```
pai round pause [ROUND.json | --round-file ROUND.json] [--now] [--no-stop-message] [--lock-wait SECONDS] [--wait SECONDS] [--exit-wait SECONDS] [--write]
pai round resume [ROUND.json | --round-file ROUND.json] [--lock-wait SECONDS] [--write]
```

Pauses a whole round: nothing new is started or sent, and each working lane is asked to finish the Block it is on and
stop. For example when the owner wants to keep the rest of a usage allowance for something else. Without `--write` both
only print what they would do.

`pause --write` adds `pause` to ROUND.json (`paused`, `paused_at`, `mode`: `finish-block` or `now`, `pending`: the lanes
still working or just started at that moment, `done`: the other lanes whose newest checkpoint is sealed and whose queue
has nothing in progress, `resume_plan`, `stopped`, `stop_message`) and logs it (COORDINATOR-LOG.md). It ends with a short
summary. While the round is paused:

- refused, with nothing sent or started (exit 1, `REFUSED: round R is paused ...`): `launch --write` (also
  `--headless`, also `--paste-prompt`), `inject` (also `--no-enter`), `next --send`, and `new --write` into this round.
  A send that was waiting for its lane sends nothing either (see the dispatch lock below);
- still working: previews and dry runs (those of `launch` and `inject` add a `paused` line), `next` without `--send`,
  `inject --clear-draft`, `l2 --write` and `prompt render --write` (they only write files), `stop`, `answer` (the owner's),
  and everything that reads or collects: `status`, `collect`, `report`, `brief`, `metrics`, `budget`, `integrate`,
  `prplan`, `web`, `log`, `close`;
- `status`, `report`, `brief`, BOARD.md, the vault notes (the round's, each lane's, and the round's row in
  `PAI/Home.md`) and the page of `pai round web` say the round is paused; `status` also prints what is finished and the
  order to resume in;
- `status --watch`, the one repeating job PAI has, keeps refreshing while a lane is still working, then writes the notes
  once more and holds until the round is resumed. While it holds, the notes' `updated` stamps get old. PAI installs no
  timer: a cron job, a systemd unit running something else, or a keep-awake of your own is yours to stop and restart.

### The stop request

As it writes the pause, `pause --write` sends each working lane one fixed message (it starts with `【PAI 停下指令】`):
finish the Block you are on, seal its checkpoint, write RESTART.md, stop and wait; do not start the next Block. It goes
through the same guarded, recorded paste as `inject --queue-ok` (a busy Claude queues it).

**It is a request.** Nothing enforces it: a working lane is never interrupted, and `pai queue` and `pai handoff seal` do
not look at the pause. The `worker-base` template (version 6) tells a worker to obey it; a prompt rendered from an older
template, or your own, has only the message itself. When a real Claude reads a queued message, and whether it then stops
after the Block, has **not been tried**; the tests use a stand-in. Look at `pai round status` to see what a lane does.

- Due to each lane that is working (running, a queued message, a dialog, a headless run). Not due to an idle lane, nor to
  a lane with no Block ahead of it: newest checkpoint sealed and, with a queue, nothing in progress or todo; without a
  queue, a checkpoint named `final...`. One exception: such a lane that is working and was sent a message (`inject`,
  `next --send`) after that checkpoint was sealed is on rework, and is asked too. A message sent before the seal and
  still queued at it does not count.
- A lane that is idle when the pause is written is not asked. If something of its own wakes it later (such as a command
  it left running in the background ending), it goes on as its prompt says; not tried with a real Claude. Look at
  `pai round status` again.
- A lane that cannot take it gets nothing: unsent text in its input box (never overwritten), a dialog, an input box that
  is not on screen within `--wait`, or a headless run (it takes no message; it ends at its budget cap or `--timeout`).
  The pause holds all the same, the output and the record say which lane and why, and the exit code is 1.
- `stop_message` in the record: `requested`, `text`, and one entry per lane asked: `lane`, `state` (`sent`: pasted and
  Enter pressed; `not-sent`; `unknown`: it may or may not have arrived, look at the lane), `queued`, `detail`, `at`.
- It is sent once per pause. Pausing a paused round sends nothing, also not to a lane whose request failed (resume and
  pause again, or look at the lane yourself).
- `--no-stop-message` sends nothing: working lanes then go on as their own prompts say (with `worker-base`, through the
  whole queue).
- A lane that goes idle without sealing cannot be messaged while paused: resume first.

### The dispatch lock

`launch --write` (interactive and `--headless`), `inject`, `next --send` and `new --write` into an existing round hold
`ROUND.json.dispatch.lock` from their last look at the pause until the session is started or Enter is pressed (a headless
run: until claude is started, not for the run; an interactive launch: until its Claude shows under the pane, at most 10 s;
a send: not while it waits for its lane to become ready). `pause --write`
and `resume --write` take the same lock. So no session is started and no message sent by these commands after a pause is
written. A pause that finds one of them in the middle waits for it, and lists a lane it started or sent a message to in
`pending` (`pause --now` does not end the session of a lane that was just sent a message). Of two launches of one lane
that overlap, the second starts nothing; a Claude that takes longer than those 10 s to show is not covered for a launch
that begins after them. After
`--lock-wait` seconds (default 60) it gives up with exit 1, names the holder (command, lane, pid, since when) and writes
nothing; the other commands wait up to 60 s the same way. It is an `flock`, so a process that dies lets go of it. It
covers these `pai round` commands on one machine: not `pai paste`, `pai run`, your own `tmux send-keys`, or a command of
an older PAI.

### Status, --now, resume

`status --json` always has `paused` and `paused_at`, and `pending`, `done` and `resume_plan` (empty when the round is
not paused). While paused, `pending` and `done` are read from the lanes as they are now; `resume_plan` is the order
recorded at the pause (`order`, `lane`, `action`: `accept`, `wait`, `send`, `restart` or `start`, `why`, `commands`; a
later `pause --now` that stops a session records it anew). In a round where any lane ran headless, a lane that never started
is resumed with `pai round launch LANE --headless --detach --write`, not with a window launch (`--paste-prompt`). A headless lane
with `DONE` is `accept` only when its queue has no item `doing`; with one, `pause`, `wait`, `report`, `brief` and `night` all say
"DONE is there, but N item(s) in its queue are still marked doing" and the lane is not counted as finished.
`pause` is the record as stored, including the lists from the moment of the pause (a later `pause --now` that stops a
session records them anew).

`--now` additionally, after the stop requests, runs [`pai round stop`](#pai-round-stop), with all its checks, for every
lane whose Claude is running. So it ends sessions that are sealed and idle, and nothing else: **it does not interrupt or kill a working
lane**. Such a lane (and one with a headless run going, a dialog, an unsent draft, no sealed checkpoint, or an item in
progress in its queue, which an older sealed checkpoint does not cover) is listed as
`NOT STOPPED`, the round stays paused, and the exit code is 1; run `pause --now --write` again when it has sealed and
its queue shows nothing in progress.

`resume --write` ends the pause and prints, in the recorded order, the command for each lane as it is now. It starts and
sends nothing itself: run the commands you want. It names the lanes the stop request had gone to: a request still queued
in such a lane is not taken back, so the lane may still stop after its Block; once it is idle, send it its next message.
A held `status --watch` refreshes again on its next tick.

Both can be repeated: pausing a paused round (without something new for `--now` to stop) and resuming a round that is
not paused write and send nothing. A pause written by the budget line (see [`pai round budget`](#pai-round-budget)) records `pause.reason` `"budget"` and, in
`pause.trigger`, the total, the line and the number of runs of unknown cost; `status` and the pause summary show it.

## pai round answer

```
pai round answer LANE --trust yes|no [--wait S] [--write]
```

The owner's answer to a lane's folder-trust dialog, without opening tmux (R7-RUL-035). **The owner runs it**: the mastermind and the workers never
do (`pai round status` prints the exact line under NEEDS THE OWNER). Without `--write` it prints what the screen shows and the keys it would press.
It sends keys only when the screen, captured again just before, is the folder-trust dialog of the same Claude process; a permission box, a prompt,
an input box or a missing window is `NOT SENT`. `yes` presses `1` and Enter ("Yes, I trust this folder"), `no` presses `2` and Enter ("No, exit": Claude
exits). Afterwards the screen is read again: the dialog must be gone (or Claude gone). The answer is logged in ROUND.json (the lane's `events`, kind
`answer`) and in COORDINATOR-LOG.md.

## pai round metrics

```
pai round metrics [LANE] [--json]
```

The deterministic behaviour metrics ([BEHAVIOR-METRICS](https://github.com/WorldVanquisher/personal-ai-workbench/blob/main/docs/research/BEHAVIOR-METRICS.md))
of every `cp-*` / `final*` folder with a HANDOFF.md in the lane's handoff folder, no JEV and no network (R7-RUL-037):
`stop_ok` (finished, or a resumable stop), `placeholders` (`{{NAME}}` left), `handoff_complete`, `labelled_share` (numbers with a source label),
`next_pr_exec`, and the round's own `totals_vs_queue` (Items and Totals against the lane's queue at checkpoint time), `next_pr_readable`
(`pai round prplan` can read NEXT-PR.md) and `sealed` (SEAL.json still matches). A value outside its threshold is a warning, never a failure;
the exit code is 0.

## pai round brief

```
pai round brief [ROUND.json | --round-file ROUND.json] [--out FILE] [--max-tokens 2000]
```

The handover package for a mastermind whose context was just cleared. It contains:
- the status table;
- unanswered decisions, with their sha (from `DECISIONS.md` and ROUND.json's
  `decision_sheets`);
- the last 10 lines of COORDINATOR-LOG.md;
- the next steps derived from the status (answer a trust dialog, `launch` an exited lane,
  `next` an idle lane that has a RESTART.md, `collect`).

Its size is estimated (about 4 ASCII characters per token, one token per CJK character) and
printed on stderr. When it is over `--max-tokens`, it shrinks: shorter decisions, then fewer
log lines.

## pai round log

```
pai round log "DECISION" --why "REASON" [ROUND.json | --round-file ROUND.json]
```

Owner decision PRM-D11 = C sends the mastermind's log to the vault, one page per day:
- `PAI/log/<local date>.md` is a managed note (`pai_managed: log/1`). Its front matter
  `entries` (time, round, decision, reason) is the state; the table under it repeats the
  entries for reading without plugins.
- If the page was edited by hand, PAI stops writing to it, and the entry goes only to the index.
  The owner's own daily notes are never touched.
- `COORDINATOR-LOG.md` in the round's state folder stays as the **index**: one line per entry,
  `- <UTC time> | 决定：… | 理由：… | 日志：[[PAI/log/<date>]]`. It is append-only.
- Newlines are folded and `|` is replaced, so every entry stays one line.

`pai round brief` shows the last 10 entries of the **last two daily pages**. When there are no
daily pages, it falls back to the index.

## pai round close

```
pai round close [ROUND.json | --round-file ROUND.json] [--only-re RE] [--all-worktrees] [--write]
```

1. It first prints the acceptance checklist for each lane: state, a clean worktree, commits on
   the branch, the newest checkpoint with HANDOFF.md, NEXT-PR.md and SEAL.json (or an older SHA256SUMS), and an empty
   queue. The checklist only informs; it decides nothing. A lane that ran headless is asked for what it hands in instead:
   the run is over (its lock is free), the last run exited 0 and its cost is known, a clean worktree, RESULTS.md (REVIEW.md for a review lane), DONE and a
   handoff with no gap (the check `pai round wait` makes). A lane whose headless run is going keeps its worktree.
2. Then it reclaims worktrees using r6-worktrees.sh's rules. The candidates are this round's
   lane worktrees; with `--all-worktrees`, every linked worktree of the round's repository.
   - Never the main checkout, and never a worktree of another clone.
   - `--only-re`: paths that do not match are kept.
   - A worktree of another **open** round in the same Agent Inbox is protected.
   - A missing folder: its record is pruned.
   - Uncommitted or untracked changes: kept and listed (never `--force`).
   - A process whose working folder is inside the worktree (/proc): kept and named.
   - Otherwise `git worktree remove`. **Branches are never deleted.**
3. With `--write`, once no lane worktree is left, ROUND.json gets `status: closed`, and a copy
   goes to `archive/ROUND-<time>.json`.

Exit code: 0 when nothing would be kept, 1 otherwise.

## pai round budget

```
pai round budget [--remaining USD] [--per-item USD] [--add LANE USD --note TEXT] [--no-write] [--json]
```

Per lane, it adds up:
- Claude's own **tokens** (R7-RUL-038): input, output, cache write and cache read, summed from the lane's conversation files
  (`<claude home>/projects/<worktree path with every non-alphanumeric character turned into "-">/*.jsonl`, `CLAUDE_CONFIG_DIR` or `~/.claude`;
  a streamed message is counted once). A Remote Control session has no `cost_usd`, so its USD is printed **UNKNOWN**, never guessed from tokens.
  The tokens go into the lane's `usage` in ROUND.json (`--no-write` skips that);
- `claude -p` costs: `cost_usd` or `total_cost_usd` lines in `<work_dir>/usage.jsonl` (append
  the `result` line of `claude -p --output-format stream-json`, or the JSON result of `--output-format json`);
- Remote Control usage recorded by hand with `--add` (source `rc-manual`);
- JEV requests and tokens from `<work_dir>/jev-usage.jsonl`. JEV is priced at `[budget]
  jev_usd_per_mtok`, default 0.042;
- items done or prototyped, from the queue.

**Pausing at a line (`[budget] pause_at_usd = N` in round.toml; not set = off, the default).** After each headless run is
recorded, and on every `pai round budget` that writes (not `--no-write`), PAI counts the round's total the way this command
does. When it has reached N, it does what `pai round pause --write` does (the same lock, the same stop request) with
`pause.reason` `"budget"`, and records the total and the line. One line fires once: ROUND.json keeps
`budget_pause.threshold_usd`; after `resume` the same line does not stop the round again, a higher line does. Nothing
fires while the round is paused or not open (after a manual `resume` over an unfired line, the next look pauses it; `resume` and its `--write` preview say so: "already over the line, which has not fired").
A headless run without a result has an unknown cost and adds nothing to the total; the budget output and the launch say
how many there are. A `pause_at_usd` that is not a number from 0.01 to 1000000 (the range `pai doctor` checks) is reported and ignored. The line counts only what is
recorded here (`usage.jsonl`, JEV); it is not the subscription's usage. A headless launch, and a `pai round budget` that writes (text or `--json`), whose pause could
not be recorded exit 1.

With `--remaining`, it suggests the next batch size: remaining ÷ cost per item, at most the
items left. The cost per item is measured; otherwise `--per-item`, otherwise 0.5 USD. The
source of the number is printed.

## pai round route: `[routing]` in round.toml

```
pai round route KIND [--text "item" --jev]
```

| kind | default |
|---|---|
| deterministic | script or pai command |
| judgement | JEV |
| research | subagent, haiku, low |
| feature | worker, sonnet, medium |
| design | mastermind or worker, opus, high |
| standalone | its own session, sonnet, medium |

```toml
[routing.kinds]
feature = { model = "sonnet", effort = "medium" }
docs    = { who = "worker", model = "haiku", effort = "low" }
```

`--jev` asks JEV for its tier for `--text`. The answer is printed as a suggestion only; the
table stays the rule, matching how JEV is used elsewhere in PAI (a second opinion, never a gate).
The request's usage goes to the one ledger (`pai jev usage`, kind `route`), and also to
`$PAI_ROUND_JEV_USAGE` when that is set.

## pai decide

```
pai decide list FILE.md [--open] [--json]
pai decide answer FILE.md ID --sha SHA12 --choice TEXT [--by owner|mastermind --quote WORDS] [--note TEXT] [--write]
```

A decision is a checkbox item with a bold ID, `- [ ] **D4 标题**：问题`. Its indented lines can
carry these fields: `选项`, `取舍`, `推荐`, `默认`, `阻塞`.

`list` prints each decision with the sha256 of its block, meaning the checkbox line and its
indented lines.

`answer`:
- needs that sha;
- if the block changed since it was listed, refuses with `MISMATCH` (exit 1) and writes
  nothing, so an approval always refers to the text the person read;
- an already answered decision is `REFUSED`;
- with `--write`, ticks the box and adds `- 回答：CHOICE（by pai decide, <UTC>）`; nothing
  else in the file changes;
- the write is atomic and is refused if the file changed while answering.

**Who may tick what.** `--by mastermind --quote "<the owner's words>"` records an answer the owner gave in words; an agent
session cannot answer as the owner. When the words do not seem to be about the decision (they name neither it nor the
chosen letter, do not delegate to the recommendation that was chosen, and share no two words with the question), pai
warns and writes that into the record.

**Owner only**: budget and paid use, and everything in manual §6 (commit, push, merge, release, deploy; approving a
handoff or PR plan; deleting branches or worktrees; trust, login, keys, permission rules, `/clear`), plus any item with a
line `- 类别：owner`. These are refused for `--by mastermind` and from an agent session by every route (command, web page,
note). On the command line the owner confirms by typing the decision's ID at a terminal; or they tick the box in the sheet.
`pai decide list` marks them `owner only`. The category is read from the title, the question and `类别`: an item that hides
its subject is not caught, and nothing stops a program from editing the file directly.

## pai round report

```
pai round report [ROUND.json | --round-file ROUND.json] [--short]
```

At most 10 lines for the owner, from files only: prepared / not finished / all lanes sealed final; one line per lane (items,
checkpoint, seal); the prompts and their sha256 before a launch, the integration result after; open decisions (and which only
the owner can tick); what the owner does next. It never says the result is accepted.

In a round whose lanes ran with `pai round launch --headless` (no window, no checkpoint, no queue ticked item by item) the
per-lane lines become one `headless:` line: how many lanes are done (DONE there), ended without DONE, failed, signed out
(claude said the sign-in is no longer valid), killed, running or not started, with the names of those that are not done, and
the round's cost as `pai round budget` counts it (`so far` while a run is going; runs of unknown cost are named). Each lane
that is not done gets a line of its own (exit code, reason), and `you:` says what to do about each (sign in again, read
`pai round wait LANE`, wait, launch). `all lanes done (DONE there)` replaces `all lanes sealed final` once every lane's last run
exited 0 and its DONE is there.
The state of a lane is the one `pai round brief` and `pai round close` use (`swarm/round_wait.py`, `hl_state`).

## pai round night

```
pai round night [ROUND ...] [--since YYYY-MM-DD] [--vault DIR] [--json]
```

A night often holds a dozen rounds, and `pai round report` shows one. `night` reads them all and prints one summary; it
changes nothing (no vault write, no tmux, no model). Without ROUND it takes the rounds under `<vault>/Agent Inbox` created on
`--since` or later (local date; default yesterday, so yesterday and today). A ROUND is a round name, a state folder or a
ROUND.json; named rounds ignore `--since`. `--vault` is the vault to look in (default: as the other commands). The output is
Markdown, the same text on a terminal and pasted into Obsidian; `--json` gives the same facts as data.

- **A table per project**, one row per lane: round, lane, state, the review lane and its state, the review's conclusion,
  patches, cost. A review lane (`review = true` in LANES.toml, or a lane named `<lane>rev`) is folded into the row of the lane it
  reviews; a review lane whose lane is not in the round has a row of its own. The patches cell counts `patches/*.patch` of the
  lane, its `proposals/*.patch`, and the review lane's `proposals/*.patch` (`none` when there are no files). The cost cell is the
  lane's cost and, in brackets, its review lane's; a lane with runs of unknown cost says so.
- **The conclusion** is the first line of the review lane's `REVIEW.md` that states it, quoted as written: the first line under a
  `结论` / Conclusion / Verdict heading (a line that is only that word, such as a bold `**结论**`, counts as one; a heading that
  carries the verdict itself is the line), or else the first line with `结论`, `verdict` or `conclusion` in it (a `|` is written
  `\|` so the table holds). When there is none the cell says `没找到结论行 (no conclusion line found)`; when the review lane has no
  `REVIEW.md` (yet), `no REVIEW.md`. Nothing is counted or summed up from the review text.
- **Not finished**: lanes that are not done (no DONE, failed, killed, running, not started), lanes that are done and have no review
  lane (or a done review lane with no `REVIEW.md`), and lanes whose conclusion line names a blocker or a major with a count above 0 (`blocker 0,
  major 1`, `1 个 major`): for these only the review's own sentence is quoted. Whether the finding was fixed is not judged. A count is a number
  next to the word (`2 major`, `major: 2`, `blocker / major / minor: 0 / 1 / 3`); a line that says blocker or major with no number, or
  whose numbers are on a later line, is not flagged.
- **Totals**: rounds, lanes, the known cost as `pai round budget` counts it (`round_collect.round_total`) and the number of runs
  of unknown cost. The state of a lane is `round_wait.hl_state`, the same as in `pai round report`.

A round whose ROUND.json is broken, missing a field or not readable, or a REVIEW.md that cannot be read, is one line under
`Could not be read`; the rest is shown as usual and the exit code is 1. Exit 2 is a usage error (no vault, bad `--since`).

## pai round collect

```
pai round collect [ROUND.json | --round-file ROUND.json] [--jev] [--json] [--write] [--strict]
```

A `HANDOFF.md` or `NEXT-PR.md` under a lane's work folder that no seal of the lane records (F22) is reported as
`WARNING n unsealed draft(s)`; with `--strict` the command exits 1 and writes nothing. `pai handoff seal` does the same for
the queue's folder.

For each lane's newest `cp-*`:
- **The seal** (column `sums`): the checkpoint's `SEAL.json` (what `pai handoff seal` writes) is checked against HANDOFF.md,
  NEXT-PR.md and every evidence file: `ok`, `MISMATCH` (names the file), or `missing`. HANDOFF.md must have its sealed body
  and, apart from the approval keys of its front matter, the bytes `handoff_sha256` records. A checkpoint folder with only an older
  `SHA256SUMS` is still checked line by line.
- **Items** are HANDOFF.md's `| ID | state |` rows and Totals line, compared with the lane's
  queue as it was when that handoff was checkpointed (its sha256 in the queue log). This uses
  the `pai queue check` rules.
- **Evidence**: the number of sha256 digests in the handoff, and whether it has a Totals line.
- `--jev` asks JEV two questions: does the handoff **claim** done and checked, and does it
  **show** evidence (commands with results, paths with sha256)? The result is **DISAGREES**
  when claims ≥ 0.7 and evidence < 0.5, or when the claims are high but the sums do not
  match. The deterministic checks stay the ground truth.
  - Each request's usage is appended to `$PAI_ROUND_JEV_USAGE`, default
    `<work_root>/jev-usage.jsonl`.
  - The key comes only from `TYPESAFE_API_KEY` or the credential store. It is never printed or
    written.

`--write` saves COLLECT.json and refreshes the board's collect table. The exit code is 1 when
any lane has a MISMATCH or a DISAGREES.

## pai round collect --accept: the acceptance checks

```
pai round receipt --dir CHECKPOINT_DIR --base SHA [--patch FILE] [--worktree DIR] -- COMMAND ARG...
pai round collect [ROUND.json | --round-file ROUND.json] --accept [--lane LANE] [--only D4] [--require-receipts] [--carried] [--json]
```

**Receipts.** `pai round receipt` runs one test command without a shell, keeps its output as `test-receipt-N.log` in the
checkpoint folder and records in `receipts.json` (`pai-receipts/1`): the command, the real exit code, HEAD, the base, the
sha256 of the patch under test (default: the folder's `cumulative.patch`, which must exist first), whether the worktree
matched that patch before and after the run, and the passed and failed counts. A new run of the same command replaces its
receipt. It exits with the command's exit code. List `receipts.json` and the logs under `## Evidence` so the seal covers them.

**The page.** `collect --accept` reads each lane's newest checkpoint and prints one page; it writes nothing. Exit 1 when any
lane has an AUTO-REJECT. Each finding has a class, the reason and a command that repeats that class. AUTO-REJECT is kept for
recorded facts that contradict the handoff (hashes, exit codes, computed counts, paths) and for hard rules; whatever rests
on reading prose or judging a change is OWNER.

| class | AUTO-REJECT | OWNER (read before accepting) |
|---|---|---|
| D1 stale pass | a receipt for another patch, base or HEAD, or a worktree that did not match | — (without a `cumulative.patch`, base and HEAD are still compared and D8 says that no patch was checked) |
| D2 swallowed exit code | a non-zero exit; `\|\| true`, `; true`, `; exit 0` in a receipted command; exit 0 over a log that ends in failure; a log changed after recording | a pipe without `pipefail`; failures next to a pass, or with no receipt, that the handoff does not report |
| D3 claim without receipt | unreadable or empty `receipts.json`; a named log that is missing; with `--require-receipts`, a claim without receipts | no `receipts.json`; a test named as passed that no receipt mentions, unless a log that a successful receipt points to shows it passing (with the claimed count); unsealed receipts |
| D4 weakened test | an assert that cannot fail (`assertTrue(True)`, `or True`), sits in a branch that never runs (`if False:`) or inside a `try` / `suppress` that eats its failure (retry loops excepted); an unconditional skip or xfail added to a test that ran before; an equality replaced by an existence check of the same value (`assertIsNotNone`); a test renamed so that it is not collected | removed tests or asserts, a skip on a new test or a conditional one, an early return, an empty test, an assert that became conditional, a changed expected value, a looser comparison or tolerance, a larger timeout, fewer passed than before, a count claimed or a test logged that the changed file no longer has |
| D5 CI / verify changed | — | any change to CI workflows, verify or test-runner scripts, test configuration, or a file the lane's checks run |
| D6 seal | `SEAL.json` (or `SHA256SUMS`) does not match, `handoff_sha256` included | `handoff_sha256` cannot be re-checked after the owner's decision |
| D7 counts | Items against the queue; the Totals line or "(N items)" against the table; "done N of M items" against the table | no queue; a count that looks like a subset |
| D8 out of bounds | a path outside the worktree or in `.git`; AGENTS.md / CLAUDE.md / `.claude/` outside the scope; a NEXT-PR.md that cannot be read or names another branch | other paths outside the lane's scope; no scope; worktree changes the patch lacks |
| D9 unevidenced label | — | a "real run" / "measured" / 实测 sentence that names no Evidence file (a named test found in an Evidence log counts, and so do counts that all appear in Evidence or receipts; negations and to-dos in a "real run" State row are not results) |

**Less to read.** On the page the OWNER findings of one class are one line (`--json` has them one by one in `findings` and
as lines in `entries`). An OWNER observation that the lane's previous checkpoint already had, with the same content, is not
repeated: the page gives the number and `--carried` lists them. Rejections are always shown, and so is everything that says
a check could not be made (no patch, base, queue, scope or receipts). If you skipped the previous checkpoint's page, run
`--carried`.

D4 compares each changed test file with the base and with the previous checkpoint's patch. A test file that is new has no
earlier version: a changed expected value, a deleted test or a weak assert in it cannot be seen, only the rules that need
no earlier version apply.

The item counts on the page are computed from the Items table, so nobody has to type them. `"receipts": "required"` in
ROUND.json has the effect of `--require-receipts`.

**What the checks do not do.** They do not run the tests again. They cannot tell whether a test checks anything useful,
whether a receipt or a log was written by hand (an agent that can write the folder can write both), or whether an Evidence
file shows what a sentence says. D3, D9 and the log reading match text, so they miss claims worded in other ways and flag
sentences that are fine. Test comparison covers Python files only. A page without findings is not an approval.

## pai round prplan

```
pai round prplan LANE [--commit N] [--next-pr FILE] [--offline] [--out PLAN.json]
```

Turns the lane's NEXT-PR.md (the newest checkpoint's; a headless lane, which has no checkpoint folder, hands it in beside its `DONE`, and that file is read; `--next-pr FILE` names another), in the shape `pai/prompts/next-pr.md` prescribes (`## Branch`; `## Commits` with `### Commit N`,
`git add list:` + one path per line, `Commit message:`; `## PR body`; the older one-line form `` 1. `message` `` + `git add …` still parses) into a `pai worktree preview` plan for commit N:
- the paths are exactly that commit's; a folder stands for the files under it;
- the commit message, the first commit's subject as the PR title, and the body draft come from
  NEXT-PR.md.

The plan carries the round's fields (fusion design §5.4): `task` (`ROUND/LANE#N`), `round`,
`lane`, `commit`, `commits`, `next_pr` (path and sha256), `handoff_sha256`, and `queue_sha256`
(of the lane's queue log).

A NEXT-PR.md that cannot be read is refused (`REFUSED`, exit 1) instead of planned from guesses: a `## Branch` section
without a branch name (a list such as ``- Worker branch: `worker/x` `` is read), an add-list line that is not one literal
path, or a commit without a list. A commit may point at another list (`Same add list as commit 2`,
`The add list of commit 2 plus two new files:`, `As in cp-A/NEXT-PR.md`); a reference that cannot be followed is refused.

It reads only. `--out` writes a new file with mode 0600 and never overwrites. Publishing stays
the owner's job: `pai worktree publish PLAN.json --expect-plan SHA --yes --draft|--ready`.

## pai round web

```
pai round web [ROUND.json | --round-file ROUND.json] [--port N] [--no-browser]
```

The read-only board in the browser; see `docs/WORKSPACE.md`.

**Headless runs.** When a lane has a headless run (`pai round launch --headless`), the page has a "headless runs" block; a round without one looks
as before. Such a lane, when it has no tmux window, has the state `headless: running` or `headless: ended` in the lane table instead of a red
`no-window`; a lane that should have a window and has none stays red (`pai round status` is unchanged). It reads the same functions as `pai round status` and `pai round wait` (the lane rows of `round_status`, `beat_view`, the newest
`headless` event of ROUND.json) and shows, per lane: running now (since when, time left of `--timeout`, how long ago anything moved, and
"quiet too long" from `[headless] quiet_after_s`) or not running; the number of runs; the cost so far (runs of unknown cost are counted
apart, never in the sum); the last run (exit, why it stopped, its cost); the refused calls (guard, permission, classifier, builtin, and the first
reasons); claude's own words when the run ended with an error (`reason`) and, when claude is not signed in, the line that says so; and whether
the lane's `DONE` is there. One line gives the cost of the whole round (as `pai round budget` counts it, with the headless part named) and the `[budget] pause_at_usd` line (or that none is set). The page
has no button that starts, stops or sends anything. Every text from a file is shown as text (never as HTML) and cut at 1000 characters; a
damaged or old record costs that field, not the page. `GET /api/round/status` carries the same data as `headless` per lane and for the round.

**On a phone.** At 640 px wide or less, each row of the lane, headless-run and check tables is a card: the lane name and its state on top, then the
values that matter (for a headless lane: whether `DONE` is there, the last run, the cost), each with its column name; long text (refused calls,
claude's words, tmux window, worktree, branch, session name, notes) is folded under a summary you open with a tap, or with Tab and Enter or Space. Wider than
that the tables stay tables (up to 760 px they still scroll inside their own box); the headless-run table has one added state column, and a headless lane's state in the lane table ends with the word below. A headless lane's state is said in plain words, from the same judgment as `pai round wait` (`hl_state`): "已交" (the run
ended and `DONE` is there), "⚠ 跑完了，但没有 DONE" (ended, no `DONE`: highlighted, with a red edge on the card), "⚠ 失败", "⚠ 登录失效",
"⚠ 中途被杀", "在跑", "没开始". `GET /api/round/status` carries that state as `headless.hl`. The page follows the system's light or dark setting. The cards are drawn again on every refresh, but a folded text keeps the state you gave it: one you opened stays open, one you closed stays closed, and a fold still has the default (open on a wide screen, closed on a phone) until you touch it. A fold is known by its table, its lane and its column; a lane that is gone from the round loses its record, and if the keyboard focus was on a fold's summary it is on the same summary after the refresh. Crossing the phone/wide breakpoint resets every fold to the default, as before. The state is held in the page's memory only: nothing is written to any browser storage, so a reload of the page starts from the defaults. Above the headless runs, one line gives the usage limits (the 5-hour and weekly figures claude reported in the headless logs): it is the line `pai round status` prints, built by the same function, with the same words (when it was read, from which lane, that it is claude's figure for the whole account and not this round's use, "expired" for a window whose reset has passed, "unknown" for a window that could not be read). The figure comes only from the logs already on disk, so it can be hours old (the line says when it was read), and a refresh of the page does not ask claude for a new one. Without a reading the line is not shown. `GET /api/round/status` carries it as the new key `quota_text` (a string, or `null` without a reading); the other keys are unchanged.
It is still read-only, loads nothing from outside and keeps its Content-Security-Policy.

## Rules of a worktree: `pai rules show` and `pai worktree web --round`

`pai rules show [--worktree PATH] [--agent claude|codex] [--round ROUND.json] [--json]` lists the instruction files the agent loads in a worktree (and
how: direct, import, fallback, link, on-demand, embedded copy) and every rule with its source and a stable id, plus conflicts, staleness of the
lane's L2, the Codex budget and the launch settings. `pai worktree web --round ROUND.json` (or the round folder) serves the same on the rules page of the
browser workbench for that round. Docs only for Codex (未实测).

## Round state as vault notes (`--write-vault`)

Owner decision D9 (a): Obsidian is the console, and the data stays plain Markdown. Agents and
scripts read and write the notes' front matter. Dataview or Bases queries only display that
state; they are never the source of it. Every view also exists as a plain table, so the notes
read the same without plugins.

```
pai round status  [ROUND.json | --round-file ROUND.json] --write-vault
pai round collect [ROUND.json | --round-file ROUND.json] [--jev] [--write] --write-vault
pai decide answer --from-note "PAI/decisions/<ROUND>-<ID>.md" [--write]
```

| note | front matter | body |
|---|---|---|
| `PAI/Home.md` | rounds_open, lanes_need_owner, decisions_open, handoffs_unapproved | four blocks: active rounds, lanes that need the owner, open decisions, unapproved handoffs (`approved: false` under the rounds' handoff folders). Each block is a ```` ```dataview ```` query plus a plain table snapshot |
| `PAI/rounds/<ROUND>/ROUND.md` | round, project, status, base, lanes, needs_owner, round_json | one row per lane, linking its note |
| `PAI/rounds/<ROUND>/<lane>.md` | lane, status, current_id, last_cp, totals, blockers, needs_owner, needs_owner_why, round, project, branch, worktree_state | a facts table; blockers |
| `PAI/decisions/<ROUND>-<ID>.md` | round, id, status (open/answered), question, options, **choice**, **choice_note**, recommendation, default, deadline, blocks, answer, source, source_sha | the decision as a table, and how to answer it |

A lane called `round` (in any case) gets `round-lane.md`. `round.md` and `ROUND.md` would be one
file on Windows and macOS, and the vault syncs between them.

### `needs_owner`

`needs_owner: true` when any of these holds, with each reason listed in `needs_owner_why`:
- the folder-trust dialog is waiting;
- `collect` found **DISAGREES** (JEV: the claims and the evidence do not match);
- SHA256SUMS mismatches;
- queue items are blocked or owner-only;
- the session exited or vanished while items are left.

### Managed notes

- Every note PAI writes carries `pai_managed: <kind>/1` and `pai_sha256`, and its body sits
  between `<!-- pai:managed:begin pai-vault/1 -->` and `<!-- pai:managed:end -->`.
- `pai_sha256` covers everything PAI wrote, except `updated` and the owner's fields (a
  decision's `choice` and `choice_note`).
- A note is written only when all of these hold:
  - it is absent, or it carries the same `pai_managed` kind;
  - its markers are intact;
  - its content still matches `pai_sha256`;
  - no sync conflict copy sits next to it: Syncthing's `NAME.sync-conflict-<date>-<time>-<device>.md`,
    or `NAME (conflicted copy …).md`.
- Otherwise the note is `SKIPPED` and left exactly as it is. This covers the owner's own notes,
  hand-edited notes, broken markers and conflicts. Delete a note to let PAI write it again.
- Conflict copies are never read as state.
- Writing the same state twice changes nothing. This was checked on the real vault: a second
  run reported 0 changes.

### Answering a decision from Obsidian

1. The owner fills `choice:` (and optionally `choice_note:`) in the decision note's front matter.
2. `pai decide answer --from-note NOTE` checks the following, and refuses with nothing written
   if any fails:
   - the note's PAI part is unedited (`pai_sha256`);
   - the choice is one of `options`: the full text, or its first word such as `A`;
   - the source sheet's decision block still has `source_sha`, so the owner approved the text
     the note showed.
3. With `--write` it ticks the source sheet (as `pai decide answer FILE ID --sha`) and marks the
   note `status: answered`.

### Bases (`.base`)

Owner decision D-RND-3 = C: **Dataview only.** No `.base` file is generated. The unverified
draft is kept in the appendix *Unverified design: a `.base` view* at the end of this page.

### Owner check of the vault pages (companion to R6-RND-046)

Open each page in Obsidian with Dataview on, then once more with Dataview off (or in any
Markdown viewer), and check:

1. **`PAI/Home.md`**
   - four sections: 进行中的轮次, 需要 owner 处理的 lane, 还没回答的决策, 还没批准的交接;
   - each section shows a Dataview table (with Dataview on) **and** a plain table under it;
   - every plain table has exactly 4 columns on every row. Links show as `R6-20261122`, `D7`,
     `HANDOFF`, never with a stray `\` or with the path split into an extra column.
2. **`PAI/rounds/<ROUND>/ROUND.md`**: 6 columns (lane, 状态, 当前条目, checkpoint, done / todo, 需要 owner);
   the lane link opens its note; the `round` lane's note is `round-lane.md`.
3. **One lane note**, e.g. `PAI/rounds/<ROUND>/core.md`:
   - front matter shows lane, status, dialog, current_id, last_cp, totals, blockers and
     needs_owner (Obsidian's Properties panel);
   - the facts table has 2 columns; its `交接目录` link opens the lane's handoff folder.
4. **One decision note**, `PAI/decisions/<ROUND>-D7.md`: `options` is a list in Properties;
   `choice` is empty. Fill it in, then preview the answer in the terminal with
   `pai decide answer --from-note …` (without `--write`).
5. **`PAI/log/<date>.md`**: 4 columns (时间, 轮次, 决定, 理由).
6. **Sync**: no `*.sync-conflict-*` copies under `PAI/`. If one appears, PAI stops writing that
   note until you remove the copy.
7. **Links inside tables** (`[[path\|label]]`). PAI escapes the pipe in a table link so that
   Markdown does not read it as a column break. In Obsidian's reading view **and** live preview,
   check one such link in `PAI/Home.md` and one in `ROUND.md`:
   - only the label shows (`R6-20261122`, `core`, `D7`), with no `\`, no `|` and no path;
   - clicking it opens the right note;
   - the row keeps its column count, and the cell to its right holds what its header says.
   If Obsidian shows `\` or splits the cell, write down the Obsidian version in BOARD.md. A
   plain `[[path]]` link without a label is the fallback.

Anything wrong: note it in the round's BOARD.md, below the generated block. That part is yours
and is never overwritten.

## pai round inject

```
pai round inject LANE --file MESSAGE.md [--dry-run] [--queue-ok] [--again] [--no-enter] [--wait S] [--allow-unbracketed]
pai round inject LANE --clear-draft [--write]
```

`--clear-draft` (R7-RUL-040) removes text left in a lane's input box, the mastermind's job (the owner never clears it): only when the lane is idle
with unsent text and no dialog is up, one Ctrl-U, then the box is read again and must be empty; preview unless `--write`; recorded as a `clear-draft` event.

This puts one message into a lane's Claude Code session, the way the mastermind did it by hand
in R6, but only when that is safe. In order, it checks:

1. the lane's tmux window exists and Claude runs in it;
2. no folder-trust dialog is up;
3. no other Claude Code dialog is up (*Teach auto mode about your environment?*, permission
   prompts, …). The keys would answer it;
4. the input box is there and empty. **Typed text (an owner draft) refuses the injection**:
   pai never overwrites a draft and never appends to one. Dim placeholder or suggestion text
   does not count;
5. Claude is idle. With `--queue-ok`, a working Claude is accepted as well (Claude queues the
   message), but a draft still refuses.

Then it sends one bracketed paste. On tmux below 3.8, see *tmux version and bracketed paste*
under launch. Before pressing Enter it looks again: if a dialog appeared or
the Claude process changed, Enter is not pressed and the send is recorded as `unknown`.

Every send is recorded twice:
- in ROUND.json under the lane's `events`: kind, sha256, characters, state, pid, queued, time;
- in `<work_dir>/round-dispatch.json`.

The same text is not sent twice without `--again`, and an `unknown` send is never repeated on
its own. `--dry-run` shows what would be sent, to which window and Claude pid, and why it is
allowed, and sends nothing. `pai round next LANE --send` sends its resume message through
inject; `--no-enter` and `--queue-ok` work there as well.

## Appendix: unverified design, a `.base` view

**Unverified**: this has not been checked against Obsidian's documentation; the round lane
has no web access. Owner decision D-RND-3 = C: this file is **not** generated. The structure
follows a working `.base` in the owner's vault (filters / views / type: table / order / sort).
The property filters (`pai_managed == "lane/1"`, `needs_owner == true`) are the unverified part.

```yaml
filters:
  and:
    - file.inFolder("PAI")
    - file.ext == "md"
views:
  - type: table
    name: 需要 owner 的 lane
    filters:
      and:
        - pai_managed == "lane/1"
        - needs_owner == true
    order:
      - file.name
      - round
      - status
      - current_id
      - needs_owner_why
  - type: table
    name: 还没回答的决策
    filters:
      and:
        - pai_managed == "decision/1"
        - status == "open"
    order:
      - file.name
      - question
      - default
      - deadline
    sort:
      - property: file.name
        direction: ASC
```

## pai round integrate

```
pai round integrate [ROUND.json | --round-file ROUND.json] --plan [--order L1,L2,...] [--proposals none|all] [--with-reviews] [--resolutions FILE] [--test] [--write]
```

This is a rehearsal of the merge, on a scratch copy and never on a branch. It reads only from the
repository and the vault: nothing is committed, pushed or merged.

**What goes in, and in which order** (`--order`; default ROUND.json's lane order. The R6 merge
rule PRM-D12 = A gives `core,docs,round,prompts`):
1. each lane's patch:
   - the `cumulative.patch` of its newest checkpoint (`cp-*` or `final`);
   - for a lane that seals without one, its worktree's `git diff BASE` plus untracked files.
     This is read-only, and the report labels it `worktree (… has no cumulative.patch)`;
2. proposals are **not** applied by default: nobody has approved them. `--proposals all` then applies every lane's
   `proposals/*.patch`, lane by lane. Either way the output and INTEGRATION.md name each one, applied or not
   (`proposals_not_applied` in INTEGRATION.json).
3. `--with-reviews` (off by default; without it the output is unchanged): right after each lane's own patch, and
   before the next lane, the `proposals/*.patch` of that lane's **review lane** go in. The review lane of `X` is the
   lane named exactly `Xrev` in the same round; nothing else is guessed. Each case is one plan line, not an error:
   no `Xrev` lane, `Xrev` has no `DONE`, or `Xrev` has no patch. Every review patch has its own line: whether it
   applies, the files it touches, the earlier patches that touch the same files, and who it conflicts with. A patch
   that is empty, binary, a rename or copy, a symbolic link, or has a path outside the repository is `REFUSED`
   with the reason (counted with the conflicts, exit 1) and the rest goes on. If the review lane's `REVIEW.md`
   mentions a blocker, the plan says "read it first"; the command draws no conclusion from it. A DONE review
   lane's patches are not applied a second time by `--proposals all`. The report has `with_reviews` in
   INTEGRATION.json and a section in INTEGRATION.md.

**How it is applied**:
- `git archive BASE` goes into `<work_root>/integrate/<time>-<random>/tree`, plus a pristine
  `base/` beside it.
- Each patch goes in with `git apply`. If it does not apply cleanly, it is applied with
  `--reject`, so the rest still goes in. Every rejected file is a **CONFLICT**, and its hunks are
  kept under `rejects/`.
- Three cases are not conflicts:
  - `ok (line union)`: `release/allowlist.txt` is a set of lines (build_bundle refuses
    duplicates and missing files). A rejected change to it adds each missing line whose file
    exists in the copy. Lines for absent files are listed as skipped; a change that *removes*
    lines stays a conflict;
  - `ok (append-only union)`: a file the lane declares in LANES.toml `scope.append_only` (a file, or a folder ending in `/`),
    present in the base, to which both the copy and this lane's patch only **added** lines: both sides' lines are kept, in
    `--order`. INTEGRATION.md names the file. Open it: a union of two additions can still be wrong code. Proposals never get this;
  - `ok (already in the merged copy)`: applying the patch to the **base** version of each
    rejected file gives exactly the merged file. This happens with a proposal written as
    "base → both lanes' changes".

**What it reports**:
- the sha256 of every patch, and the order;
- conflicts;
- hot files: paths touched by two or more patches, with `pai/launch.py`, `pai/cli.py`,
  `swarm/workbench.py`, `release/allowlist.txt` and `pyproject.toml` always listed first;
- open dependencies: each lane's Blockers section, and the lines of its NEXT-PR.md that state a
  precondition;
- a **merge plan draft**: the lanes in order, each with its branch, NEXT-PR sha, commits and
  pre-merge checks.

`--test` runs the project's approved test check on the merged copy: the `test` entry of its `[review.checks]` (`pai init --check
test=COMMAND`); without one, a tree that has `tools/verify.py` (PAI itself) runs that, and any other tree stops with the command that
sets one (R7-RUL-025). The output of a configured check is in `test.out`. **Read the result together with the
conflicts.** A conflicting patch is applied partially, so the copy can be broken in ways the real
merge would not be. This happened in the R6 rehearsal: prompts' `pai/cli.py` hunk adding
`from pai import promptlib` was rejected while its `promptlib.add_parser(sub)` went in, and every
CLI test failed with a NameError. INTEGRATION.md then carries a warning. Test a batch without the
conflicting patch (`--order core,docs,round`), or resolve the conflict first. It runs `tests/` and `swarm/tests` strictly,
plus whatever else this machine can run, with a test git identity (`example.invalid`). The report
keeps the exit code, each step's status and the tail of the output.

`--write` puts INTEGRATION.md (a managed note, kind `integration/1`) and INTEGRATION.json in the
round's state folder. The owner approves the merge plan there; each lane is then previewed with
`pai round prplan` and published by the owner with `pai worktree publish`.

### Installed dependencies in the merged copy

The merged copy is an export of the base, so what is installed but not committed (`node_modules`) is not in it, and a project's
check cannot run there. Name the folders in the project's workbench file (`pai config edit`):

```toml
[review]
integrate_copy_dirs = ["node_modules", "web/node_modules"]
```

With `--test`, after the patches and before the check, each folder is **copied** from the main clone into the merged copy. It is a
real copy, not a link to the folder, so a check that writes there does not change the clone. Nothing is installed or fetched, and
nothing is copied without `--test`. The copy stays with the rest of the integration folder, and takes that much disk each run.

- Entries are relative folders inside the repository; absolute paths, `~`, `..` and `.git` are refused, and so is a destination a
  patch has turned into a link.
- A folder that is missing in the main clone is an error that names the lanes whose worktree has it. A folder already in the merged
  copy, or whose parent is not in it, is left alone and reported as skipped.
- Read the warnings (also in INTEGRATION.md): links inside the copied folder that point outside the merged copy still reach the
  original files, and when the patches change a manifest (`package.json`, a lock file, …) the copied dependencies are the old ones.
  A folder that resolves to a place outside the repository, because it or a level above it is a link in the main clone, is
  copied all the same, with a warning that names where it came from.
- It suits folders that work wherever they are, such as `node_modules`. A Python virtual environment keeps absolute paths in its
  scripts and does not.

### Stale data is refused

R6 showed the problem (review finding F6). The round lane ran integrate at 20:25Z. docs and core
sealed their finals at 20:34–20:36Z, and prompts was not in the plan. INTEGRATION.md looked
complete, but it was out of date. integrate now marks a run **STALE** when:

- a lane's queue (`<work_dir>/queue.log`) has a checkpoint event newer than the checkpoint folder
  the plan used. The event's `handoff` path names another folder, or, without a path, the event is
  more than 10 minutes newer than that folder;
- a lane of ROUND.json is not in `--order`.

A stale run still writes its report, but INTEGRATION.md starts with a `STALE` warning listing
each reason, front matter `stale: true`, and the exit code is **3**. `pai round brief` also marks
the last integration STALE when any lane checkpointed after it. Rerun after every lane's final,
covering all lanes.

### Approved resolutions (`--resolutions FILE`, off by default)

Some conflicts have a known answer that the owner or the mastermind already approved. For
example, in the R6 merge, `pai/cli.py` kept both core's registry and prompts' promptlib. Write it
down once, and integrate applies it instead of reporting the same conflict again:

```json
{"format": "pai-resolutions", "version": 1, "approved_by": "mastermind",
 "resolutions": [
   {"file": "pai/cli.py", "how": "both", "patch": "prompts-lane",
    "note": "core 的注册表和 prompts 的 promptlib 两边都保留", "by": "owner: Dispatch as recommended"}
 ]}
```

| `how` | What the file becomes |
|---|---|
| `both` | `git merge-file --union` of the copy before this patch, the base, and the patch's own result on the base. Both sides' lines are kept, with no conflict markers. |
| `ours` | the copy as it was before this patch. The patch's change to this file is dropped. |
| `theirs` | the patch's own result on the base. Earlier patches' changes to this file are dropped. |
| `file` | the content at `path` (relative to the list), checked against `sha256` when given |

- `patch` (optional) limits an entry to one patch name, such as `prompts-lane` or
  `docs-doctor-merged`.
- A settled file is reported as `ok (resolved: HOW)`.
- INTEGRATION.md lists every file settled this way under *按已审定的解决方式处理*, with the
  list's path and sha256 and who approved it.
- Files the list does not name stay conflicts. `both` is a textual union: for code, check the
  result with `--test`, or use `file` with the resolved content.

Exit code: 3 when the run is STALE; otherwise 1 when any conflict remains or the tests fail.

## pai round review-input

```
pai round review-input LANE REVLANE [--round-file ROUND.json] [--spec FILE] [--write]
```

Builds the read-only input of a review lane from a finished lane's patches, so the review is not assembled by hand. The
lane leaves `patches/1.patch`, `2.patch`, ... and `commit-messages/1.txt`, ... in its handoff folder (it does not commit)
and a `DONE` file. The command writes `<work folder of REVLANE>/input/`:

| In the folder | What it is |
|---|---|
| `tree/` | the code after the patches: `git archive BASE` with the patches applied in order |
| `lane.diff` | one diff from BASE to `tree/` |
| `lane-commits.txt` | the commit messages, one block per patch, in order (no hashes: nothing was committed) |
| `patches/` | the numbered patches |
| `proposals/` | the lane's `proposals/`, only when it has some |
| `spec.md` | the lane's task: its block of the round prompt note (the `# ...` heading that names the lane first, up to the next `# ` heading, placeholders filled), or `--spec FILE` |
| `INPUT.md` | what is in the folder and what was left out |

Without `--write` the command runs every check on a scratch copy and prints what it would write; nothing is kept.

**Nothing in the Git repository changes**: no branch, no commit, no edit in a worktree. The patches are applied with
`git apply` on an exported copy of the base, and the diff comes from a throw-away index.

**Left out on purpose.** A review should judge the result and the task, not the lane's account of them. So the folder
has none of: `RESULTS.md`, `DECISIONS.md`, `HANDOFF.md` and the `cp-*` folders, `NEXT-PR.md`, `evidence/`,
`NOTES-FOR-*.md`, `STATUS.md` / `RESTART.md` and the queue in the lane's work folder, and the lane's own `input/`
folder. The command prints this list, and the files of that kind that exist for the lane. If a review needs one of them
(a source review in the lane's `input/`, say), copy it in by hand before the review starts.

**Refused, with the reason, and nothing written:**

- the lane has no `DONE`;
- `patches/` is missing or empty, the numbers have a gap or a repeat, a name has no number in front, or a patch has no
  `commit-messages/N.txt`;
- a patch does not apply to the base (after the patches before it);
- a patch names a path that is absolute or has a `..` or empty component, or creates a symlink (mode 120000), or the
  applied copy has a symlink that leads out of it;
- the patched copy is not the lane's worktree: every file that differs is listed (a change the patches miss, a file the
  worktree lacks, a different content or mode); files git ignores in the worktree are not compared;
- `<REVLANE work folder>/input` exists already (it is never replaced);
- REVLANE or LANE is not in the round, or REVLANE is LANE;
- no spec: the round has no prompt note, or no heading in it names the lane (give `--spec FILE`). A round made from `LANES.toml` without `--prompt` has no
  prompt note: give the lane's own worker prompt, `<work folder>/prompts/LANE.txt` (the refusal names the file).

**Permissions and failure.** The result is built under a temporary name beside the target, made read-only (files 0444,
or 0555 when executable; folders 0555) and then renamed to `input`; a failure removes the temporary folder, so there is
no half folder. Exit 1 for a refusal. Standard library only; no network.

## pai round review

```
pai round review LANE [REVLANE] [--round-file ROUND.json] [--spec FILE] [--max-budget-usd N] [--timeout SECONDS] [--resume] [--write]
```

The four manual steps of a review in one command: `pai round wait LANE`, `pai round review-input LANE REVLANE --write`,
`pai round launch REVLANE --headless --detach --write`, `pai round wait REVLANE`. Each step calls the function of that command; none
is copied. `REVLANE` is the lane that `review = true` made for LANE (`<lane>rev`); without one and without `REVLANE` the command
says so and exits 2.

- **Without `--write`** it only prints, one line per step, what the step would do and where things stand now (the lane has
  DONE or not, the input exists and matches or not, the review is running or not). It writes nothing and starts nothing.
- **With `--write`** it does the steps in order, one line each, and ends with a summary: how the two lanes ended, what they cost
  (the recorded cost of their headless runs), where `REVIEW.md` is, and whether the review left patches. The launch is checked
  before the input is written, so a launch that would be refused (the round is paused, no budget, not signed in, L2 stale)
  leaves no input behind.
- **A step that does not hold stops the command** and says which step, why and how to go on: the lane has no DONE; a patch does not
  apply (the `review-input` refusals); the round is paused; claude is not signed in; no budget (`--max-budget-usd`, or
  `max_budget_usd` under `[headless]` in round.toml); the review ended without DONE (also when it reached its budget: run again with a
  higher `--max-budget-usd` and `--resume`).
- **It can be run again.** The same command goes on from where it stopped: a lane that has DONE is not waited for; an
  `input/` that exists and is the one these patches would make (patch files byte for byte, and `lane-commits.txt`) is not built
  again; an `input/` that differs from the lane's patches now stops the command and is never replaced; a review that is running is
  waited for, never started a second time; a review that has DONE only prints the summary. The input is built beside and
  renamed (see `review-input`), so Ctrl-C or a lost connection leaves no half input; the review is started in a session of its own
  (as `launch --detach`), so it goes on, and running the command again waits for it.
- `--max-budget-usd`, `--timeout` and `--resume` go to `launch --headless` as they are; `--spec` goes to `review-input`.
- Exit code: 0 the review is handed in (DONE and `REVIEW.md`); 1 stopped at a step; 2 wrong use (unknown lane, no review lane,
  a bad option). Without `--write` the same codes mean: 0 nothing stops the steps now (it does not mean a review exists), 1 a step
  would stop (a paused round, no budget, not signed in, an input that differs, ...). The preview runs the launch checks of
  `launch --headless --write` for this reason.
- A stop prints the command to run again, quoted for the shell and with `--spec`, `--max-budget-usd`, `--timeout` and `--resume` as you gave them.

It does not merge anything, changes no Git repository, branch or worktree, and touches nothing of the reviewed lane. What to do
with the review's patches (`pai round integrate --with-reviews`) stays a decision.

## Review lanes from LANES.toml

A lane that sets `review = true` in LANES.toml gets a second lane `<lane>rev` from `pai round new` (keys, generated
definition, the built-in task book and the refusals are in [LANES.md](LANES.md#review-lanes-review--true)). It is an
ordinary lane in `status` and `web`. `pai round new` does not start it, and pai never merges its result: after the
reviewed lane is done, run `pai round review LANE --write` (above), or the steps by hand: `pai round review-input LANE
LANErev --write` and `pai round launch LANErev`. The review lane's own patches (`proposals/*.patch`, for blockers and majors) go through `pai round integrate --with-reviews` as before.
