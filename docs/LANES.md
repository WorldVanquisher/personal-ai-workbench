# LANES.toml: the lanes of a round (`pai-lanes/1`)

A round's lanes are defined once, in `LANES.toml`, by whoever splits the work (the mastermind, on day 0). `pai round new`
copies each lane's definition into ROUND.json and generates the lane's **L2**: the instructions for this round and this
lane only, in a git-excluded file of the lane's worktree (see [AGENTS-LAYERS.md](AGENTS-LAYERS.md) for L0–L3).

Where it lives: `<vault>/Agent Inbox/<ROUND>/LANES.toml`. `pai round new` reads it from there when it is present, or from
`--lanes PATH`. Workers read it, never edit it: a change is a proposal (`<handoff_dir>/proposals/LANES.toml.patch`).

## Example

```toml
format = "pai-lanes/1"
round = "R7-20261123"

[defaults]                       # merged into every lane; a lane's own key wins
agent = "claude"                 # claude | codex
permission_mode = "acceptEdits"
decisions_worker = ["implementation", "testing", "design"]
add_dirs = ["{handoff_dir}", "{work_dir}"]          # passed to `claude --add-dir`
overrides = ["Unattended: decide by the recommended option, mark it 'by recommendation, pending owner'."]

[lanes.rules]
prefix = "R7-RUL"
goal = "L2 generation, pai round wiring, rules-page data"
items = "R7-RUL-001..R7-RUL-020"
scope.write = ["swarm/lane_l2.py", "swarm/rules_view.py", "docs/LANES.md"]
scope.append_only = ["release/allowlist.txt"]       # hot files: add your own lines only
checks = [["unit", "python3 -B -m unittest discover -s swarm/tests -p 'test_lane_l2.py'"]]
contracts = []                                       # empty: taken from AGENTS-SPLIT.json (dests[].paths x scope.write)
```

## Keys

| Key | Where | Required | Meaning |
| --- | --- | --- | --- |
| `format` | top | yes | `"pai-lanes/1"` |
| `round` | top | yes | the round id; must equal `pai round new`'s ROUND |
| `[defaults]` | top | no | any lane key; merged into each lane (tables such as `scope` one level deep) |
| `prefix` | lane | yes | item-ID prefix, unique across lanes: capitals and digits in dash-separated parts (`R7-RUL`) |
| `goal` | lane | yes | one line: what the lane delivers |
| `items` | lane | yes | `"PREFIX-001..PREFIX-020"` (same prefix, same width) or a list of full IDs |
| `scope.write` | lane | yes* | repository-relative files or folders the lane may change (*or `scope.append_only`) |
| `scope.append_only` | lane | no | hot files where the lane only adds its own lines (registrations, allowlist) |
| `scope.read` | lane | no | reference paths worth reading |
| `checks` | lane | no | `[["name", "command"], ...]`, run before every checkpoint |
| `contracts` | lane | no | L1 contract files for this lane; empty = derived from the repository's `AGENTS-SPLIT.json` |
| `agent` | lane | no | `claude` (default) or `codex` |
| `git` | lane | no | `read-only` (default: the worker prompt allows read-only git) or `none` (the prompt says no git or gh at all) |
| `permission_mode`, `model`, `effort` | lane | no | for `pai round launch` |
| `decisions_worker` | lane | no | which of implementation, testing, design the worker decides; the rest is the owner's |
| `add_dirs` | lane | no | folders outside the worktree the agent may use; `{handoff_dir}`, `{work_dir}`, `{worktree}`, `{state_dir}`, `{vault}` are filled in. The default is the handoff and work folders only: a lane cannot read the round's INTAKE.md and DECISIONS.md, other lanes' handoffs, or the prompt library's format files (`checkpoint.md`, `next-pr.md`, `decision-sheet.md`) unless you add `{state_dir}` and `{vault}/PAI/prompts` here (the guard still blocks writes outside the lane's own folders; a12 F2). `[run] add_round_docs = true` in round.toml adds the state folder and the prompt library to every lane ([ROUND.md](ROUND.md)) |
| `review` | lane | no | `true` adds a review lane named `<lane>rev` (default `false`; a file without it behaves exactly as before). See *Review lanes* below |
| `review_template` | lane | no | with `review = true`: the path of your own task-book file for the review lane (relative to LANES.toml's folder); default is the built-in `review-lane.md` |
| `overrides` | lane | no | the owner's temporary rules for this round, shown last in the L2 |

`pai round new` refuses the file, listing every problem at once, when: a scope path is absolute, uses `..` or
backslashes, points into `.git` or has a `{placeholder}`; `items` are not full IDs of the lane's prefix; two lanes share a
prefix; a key is unknown (a typo such as `scope.wirte` is an error, not ignored); `agent` is not claude or codex.

### Overlapping write scopes (a warning)

When two lanes of the file may write one file, the `pai round new` preview prints one `warning     lanes: ...` line per
pair of entries, and `--json` lists the same texts under `lane_warnings`. Nothing is refused and the exit code does not
change; `--write` prints the lines too and creates the round.

Reported: the same path in two lanes' `scope.write`, or in one lane's `scope.write` and another's `scope.append_only`;
the same path spelled with `./` or repeated slashes, or differing only in case (one file on Windows and macOS); a folder
in one lane that holds a path of another. Not reported: entries that are `append_only` in both lanes, and `scope.read`.
All lanes of the file are compared, also those `--lane` leaves out. Paths are compared as text: `*`, `?` and `[` are not
expanded, and symbolic links are not followed. So an overlap that only a wildcard makes is **not** reported
(`swarm/*.py` in one lane and `swarm/round.py` in another): no warning does not mean the lanes cannot collide,
and the acceptance check still counts a file that matches such a pattern as inside that lane's scope.

## Review lanes (`review = true`)

```toml
[lanes.alpha]
prefix = "R9-ALP"
goal = "..."
items = "R9-ALP-001..R9-ALP-005"
scope.write = ["src/alpha/"]
review = true                       # adds the lane `alpharev`
# review_template = "my-review.md"  # optional: your own task book, instead of the built-in one
```

`pai round new` reads the file and adds, right after `alpha`, an ordinary lane `alpharev`. It is created, shown and
counted like any other lane: it has its own worktree, branch `worker/<ROUND>/alpharev`, queue, L2, worker prompt and
handoff folder, and `pai round status` and `web` treat it as an ordinary lane (no special case). What the
generated definition holds:

| Key | Value |
| --- | --- |
| `prefix`, `items` | the reviewed lane's prefix plus `-REV` (`R9-ALP-REV`), one item `R9-ALP-REV-001` |
| `goal` | independent review of lane `alpha` |
| `scope` | `write = ["review-scratch-nothing-here/<lane>rev"]`, a path that names nothing in the repository: the lane's guard blocks every write in its worktree except under that placeholder path, and allows its own handoff and work folders, and its L2 says so (a lane with no path at all would get a guard that lets the whole worktree be written) |
| `agent`, `permission_mode`, `model`, `effort` | copied from the reviewed lane when it sets them (else the default) |
| `git` | `read-only` |

The worker prompt of the review lane is the common worker rules plus a task book: the built-in template
`pai/prompts/review-lane.md` (or your `review_template`). The built-in book is neutral and not tied to a project: redo
the checks instead of believing the report; probe the boundaries (empty, duplicate, oversized, hostile input, a second
run); damage the product code and see that a test turns red; check every sentence of the docs and the handoff against code
or output; patches for every blocker and major finding; deliver `REVIEW.md` and `DONE`. A custom template may use these
placeholders: `{{RUN_ID}}`, `{{LANE}}` (the review lane), `{{REVIEWED_LANE}}`, `{{REVIEWED_ITEMS}}`,
`{{REVIEWED_HANDOFF}}`, `{{REVIEW_INPUT}}` (the review lane's `input/` folder, see `pai round review-input` in
[ROUND.md](ROUND.md)), `{{HANDOFF_DIR}}`, `{{WORK_DIR}}`, plus the usual round ones; any other placeholder makes `pai round
new` refuse. With a round prompt note (`--prompt`), the lane's prompt comes from the note and the template is not used.

`pai round new` refuses the file, with every problem listed, when: `review` is not `true` or `false`; the file already
defines a lane named `<lane>rev` (rename it or drop `review`); a review lane asks for a review of its own (`review = true`
on `alpharev` while `alpha` exists); the generated name is not a valid lane name (at most 40 characters) or the prefix
`<prefix>-REV` belongs to another lane; `review_template` is set without `review = true`, or the file does not exist, cannot
be read or is empty. Setting `review = true` in `[defaults]` reviews every lane, so it also refuses a file that already has a
hand-written `<lane>rev`.

The preview prints the review lane like the others, with a line `review lane of alpha (...)`. `--lane NAME` still names
exactly the lanes to create: `--lane alpha` does **not** add `alpharev` (write `--lane alpha --lane alpharev`).

Not done, on purpose: `pai round new` never starts the review lane, and pai never merges its result. When `alpha` has delivered,
run `pai round review alpha --write` (see [ROUND.md](ROUND.md#pai-round-review)): it waits for `alpha`, builds the input, starts
`alpharev` and waits for it. The same steps by hand: `pai round review-input alpha alpharev --write`, then `pai round launch alpharev`.

## What it becomes

`pai round new` also creates the lane's queue (`<work_dir>/queue`, ROUND.json `queue`) from `items` and, without a round
prompt note, renders the lane's worker prompt from this definition ([ROUND.md](ROUND.md), *pai round prompt render*).

ROUND.json, per lane (format `pai-round/1`, see [ROUND.md](ROUND.md)):

```json
"def": { ...the lane's merged definition, without "name"... },
"def_sha256": "sha256 of the canonical JSON of def (sorted keys, no spaces, UTF-8)",
"l2": {"target": "CLAUDE.local.md", "sha256": "…", "l0_sha256": "…", "def_sha256": "…", "generated": "UTC"}
```

and at the round level `"lanes_file": {"path", "sha256", "how"}`. `l2` stays `null` until the L2 is written.

The L2 itself (`pai-lane-l2/1`):

| Lane agent | File in the worktree (git-excluded) | First part | Evidence |
| --- | --- | --- | --- |
| claude | `CLAUDE.local.md` | `@AGENTS.md` when the repository has no `CLAUDE.md` / `.claude/CLAUDE.md` (a CLAUDE.local.md turns off Claude's AGENTS.md fallback), or when CLAUDE.md cannot be read (a symbolic link checked out as text) | docs + real run (Claude Code 2.1.330) |
| codex | `AGENTS.override.md` | a verbatim copy of `AGENTS.md` (the override replaces it), then the L2; at most 32 KiB in all, else refused | docs only: **not verified by a real run** |

Then one managed block from the template `pai/prompts/lane-l2.md` (heading `## This worktree (pai): lane LANE, round
ROUND`; goal, lane, items, scope as `Change only files under: ...` so `pai plan` sees it, contracts, checks, where
handoffs and proposals go, decisions, owner overrides), between `<!-- pai:managed:begin pai-lane-l2/1 round=… lane=… l0=… def=… -->`
and `<!-- pai:managed:end -->`. The repository's own rules are never copied rule by rule.

The file name goes into the repository's shared `info/exclude` before the file exists, so `git status` stays empty and
`git add -A` never stages it; pai checks `git status --porcelain -- FILE` after writing and rolls back if git still sees it.
The same bytes are kept outside the worktree in `<work_dir>/L2.md`, with the record `<work_dir>/L2.json`, so a worktree that
was removed (`git worktree remove` deletes excluded files too) gets its L2 back with `pai round l2 LANE --write`.

pai refuses to write when the target file is tracked by git, is a symbolic link, or exists without a pai marker (your
own CLAUDE.local.md is never replaced); a pai-written file that was edited by hand is replaced, and the edited copy is
kept as `<work_dir>/L2.replaced-<time>.md`.

Commands: `pai round new --write` writes every defined lane's L2 (`--no-l2` skips it), `pai round l2 LANE [--write |
--check]` regenerates or checks one, `pai round status` shows the `l2` column, and `pai round launch` refuses while a
lane's L2 is missing or stale (see [ROUND.md](ROUND.md)). Without a round, `pai worktree init PATH --target claude-local`
renders the same L2 for one worktree (no LANES.toml: goal, scope, checks and accepted rules come from its flags).
