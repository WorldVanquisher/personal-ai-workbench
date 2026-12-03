# `pai agents plan`: a split plan for AGENTS.md

English | [简体中文](AGENTS-PLAN.zh-CN.md)

<!-- doc_check: pending pai agents -->

`pai agents plan` reads a repository's instruction files (`AGENTS.md`, `CLAUDE.md` and their
relatives) and proposes how to split them into the four layers of
[AGENTS-LAYERS.md](AGENTS-LAYERS.md): a short constitution (L0), one contract per area (L1), lane
instructions that belong to one round (L2), and lines to delete. It only **proposes**: it writes a
plan file and drafts, never the repository. A person reads the plan, edits it, and the owner
approves the change as a proposal (L3).

It is not `pai init` (which sets PAI up for a project). The workbench's `pai init` ends with a hint
to run `pai agents plan`.

## 1. What it does

| Step | What you get | Status |
| --- | --- | --- |
| detect | each entry file's form (plain file, `@` import, symlink, symlink checked out as text, absent), lines, bytes, line ends, and who reads what by the documented rules | works |
| plan | `AGENTS-SPLIT.json`: the source cut into segments at every heading, each with a default layer and the reason `按标题，待人改` ("by heading, to be edited by a person") | works |
| check | coverage, sha256, destinations, size budget, lint; `--schema` also validates the JSON | works |
| render | the destination drafts (`AGENTS.md`, `docs/contracts/*.md`, `l2/<lane>.md`) and a line map | works; `LINE-MAP.json` is `pai-agents-line-map/1` (per source line with `--per-line`) |
| view | a Markdown table of the plan for Obsidian | works; `--view PLAN OUT` writes `AGENTS-SPLIT.view.md` to a file or folder (never over a page it did not write) |
| status reports, outdated text, contract paths | delete candidates (dates, round ids, done / deprecated text) and `paths` / `triggers` candidates from the repository's names, all marked `候选，待人改` | works; heuristics, measured on one sample only |

Nothing here runs an agent or JEV. JEV scores (`segments[].jev`) are optional hints filled in by
other tools.

## 2. Commands

Until the `pai agents` dispatcher is merged, run the module directly; the arguments are the same.

```sh
pai agents plan [REPO] [--source AGENTS.md] [--out AGENTS-SPLIT.json]
pai agents plan --check AGENTS-SPLIT.json [SOURCE] [--schema]
pai agents plan --render AGENTS-SPLIT.json SOURCE OUTDIR
pai agents plan --view AGENTS-SPLIT.json
pai agents plan --detect [REPO]
python3 -B swarm/agents_plan.py --check examples/agents-split/b1/AGENTS-SPLIT.json examples/agents-split/b1/AGENTS.source.md --schema
```

| Form | Status |
| --- | --- |
| `--check PLAN --rendered DIR`: compare the rendered files with the source line by line (N7) | works |
| `--routing PATHS`: which contract each changed path falls under, and contracts that govern no file (N15); PATHS is a text file, `-` or a comma list | works |
| `--refs`: report links and section names elsewhere in the repository that the split would break; report only, never rewrite; historical folders are skipped by default; `--history`, `--skip DIR` (N13) | works |

Exit codes: 0 fine; 1 `--check` found an error, or there is no source file; 2 usage.

## 3. The plan file

`AGENTS-SPLIT.json`, format `pai-agents-split`, version 1. The JSON is the state; the view and the
rendered drafts can always be generated again. Schema: [agents-split.schema.json](agents-split.schema.json)
(JSON Schema 2020-12; `pai agents plan --check --schema` validates against it with the standard
library).

| Field | Required | Meaning |
| --- | --- | --- |
| `format`, `version` | yes | `pai-agents-split`, 1 |
| `generated_by`, `created` | yes | `pai agents plan`, `worker:<lane>` or `hand`; UTC time |
| `source` | yes | path, sha256 (CRLF read as LF), lines, bytes of the file being split |
| `entry.files[]` | yes | each entry file's `form`, git mode, imports, size; `readers` and `recommendation` (for example `create-agents-md` with the CLAUDE.md text `@AGENTS.md`) |
| `segments[]` | yes | contiguous line ranges from line 1 to the last line: `id` (S001…), `lines`, `heading`, `sha256`, `layer`, `kind`, `dest`, `transform`, `new_text`, `reason`, `evidence`, `conflicts[]`, `jev` |
| `segments[].copies[]` | no | a heading written again into other destinations; only for `kind: heading` (N1) |
| `segments[].mentions_l0[]` | no | clauses in a contract segment that read like constitution rules, shown to the owner (N8) |
| `inserts[]` | no | new text with no source line: contract headers, the contracts section intro (N2) |
| `index` | no | where and how the constitution lists the contracts: bullets or a table, an anchor, a catch-all row (N3) |
| `dests[]` | yes | destination files: `layer`, `title`, `paths` (globs only), `triggers` (free text), `referenced_from`, `link` (N3, N6) |
| `budget` | no | `constitution_max_lines` (250), `codex_max_bytes` (32768), `exception: {reason, decision}` (N10) |
| `rendered_allowlist` | no | extra `old` / `new` / `merged` lines for the rendered comparison (N7) |
| `decisions[]`, `outputs` | no | decision-sheet IDs the plan relies on; patch, line map, and both constitution sizes (N11) |

Placement (`dest`, `copies[]`, `inserts[]`, `index`): `order` is a sort key inside one destination
(it may be fractional; ties keep source order), never a line number. `after: S012` puts a piece
right after another segment or insert of the same destination (N4). Lane text goes to
`@L2:<lane>` with a `key` (`goal_and_scope`, `checks`, `overrides`, `notes`); `@L2:defaults` means
the round's `[defaults]` table.

## 4. Layers and kinds

| Layer | Goes to | Typical kinds |
| --- | --- | --- |
| `constitution` | the one `AGENTS.md` (exactly one constitution destination) | `rule`, `heading`, `conflict` |
| `contract` | `docs/contracts/<area>.md`, linked from the constitution (`referenced_from`) | `rule`, `heading`, `conflict` |
| `lane` | `@L2:<lane>`: the round's lane definition, rendered into that lane's L2; never into git | `rule`, `environment` |
| `delete` | nowhere; `reason` is required | `status-report`, `outdated`, `environment`, `duplicate` |

`duplicate` means the same text with the same scope. The same sentence kept in several contracts is
not a duplicate (N9). `environment` is one machine's paths, hosts and load notes; it never goes into
the constitution.

The default from `plan`: heading levels 1 and 2 become `constitution`, deeper headings and block
labels (a line such as `Review Today:` after a blank line) become `contract` candidates. A top
segment that holds a local path becomes `delete` / `environment`. Every default says
`按标题，待人改`: a person decides.

## 5. Check rules

| # | Rule | Level |
| --- | --- | --- |
| 1 | segments cover the source from line 1 to the end, no gap, no overlap, no repeated id | error |
| 2 | each segment's sha256 matches the source lines (a changed source voids the plan) | error |
| 3 | a kept segment has `dest.file` listed in `dests` (`@L2:` excepted); a deleted one has a `reason` | error |
| 4 | `edited` / `summarized` carry `new_text`: the exact words the reviewer approves | error |
| 5 | exactly one constitution destination; every contract has `referenced_from` | error |
| 6 | no local machine path (`/home/`, `/srv/`, `~/`, …) in text that lands in the constitution | error |
| 7 | a conflict has a `decision` id (otherwise it is copied as is) | warning |
| 8 | no round or item id (`R6-RND-080`, `round 4`) in text that lands in the constitution | warning |
| 9 | the constitution within 250 lines and the Codex byte limit; with `budget.exception` this is info (N10) | warning |
| 10 | every destination receives a segment, a heading copy or an insert | warning |
| 11 | a heading segment sorts consistently with the rules of its block (N5) | warning |
| 12 | `copies` only on `kind: heading` (N1); no backticks in `paths` (N6: `--schema`) | error |

Rules 6 and 8 read the text that lands: the `new_text` of an edited segment, not the lines it
replaces. Sizes are reported twice (N11): the lines that come from the source, and the
rendered file with headers, links and tables.

## 6. Rendering

`--render` writes each destination by sorting its pieces (segments, heading copies, inserts, the
contracts index) by `order`, then placing every `after` piece. Without an `index`, each contract
gets a bullet under its `referenced_from` heading at the end of the constitution, as in the first
version of the format. `link-only` segments write nothing; `edited` ones write their `new_text`.

`--check --rendered DIR` proves that nothing was reworded by accident: the non-empty lines
of the rendered files must equal the source's, counted as a multiset, except for what the plan
itself changes (edited text, copies, inserts, generated links) and `rendered_allowlist`. It is a
port of a standard-library checker the owner already uses in another project (N7).

## 7. JEV hints

`segments[].jev` holds an ambiguity and a conflict score (0–1), the language and the state. They only
order the list; they never block a plan or a proposal. Two scores that differ by less than 0.05 are
noise (repeated identical requests vary by up to 0.05: reported-by-agents, FLH field test, 99 rules,
1 sample), so the rules page does not reorder by them (N14). Chinese and English rules are shown
apart: Chinese rules score systematically lower.

## 8. Examples

| Example | What it shows |
| --- | --- |
| [`examples/agents-split/b1/`](../examples/agents-split/README.md) | a 25-line toy file: 3 constitution segments, a deleted status report with a local path, two contracts (one edited to settle a rule-practice conflict), one lane segment |
| PAI itself (proposal R7-AGT-P001) | the rules that bind PAI work today, collected from the prompt library, the round prompts and publish_check into a 131-line would-be `AGENTS.md`; the plan keeps a 95-line constitution plus 3 contracts, moves the round and machine notes to L2 (`@L2:defaults`, `@L2:agents`), deletes a status report and two outdated lines, and records 5 rule-practice and rule-rule conflicts |

The PAI example is a proposal, not part of this repository: PAI has no `AGENTS.md` until the owner
approves one.

## 9. Changes in version 1

The format kept version 1: every addition is optional. The only tightened rule is N6 (no backticks
in `paths`). The rows come from a field test on one real hand split (1 sample).

| # | Change | Where |
| --- | --- | --- |
| N1 | a heading copied into several destinations: `segments[].copies` | schema |
| N2 | text without a source line: `inserts[]` | schema |
| N3 | the contracts index as bullets or a table, with a catch-all: `index`, `dests[].link` | schema |
| N4 | `order` is a sort key; `after: S###` | schema |
| N5 | heading order check | check |
| N6 | `paths` (globs) and `triggers` (free text) | schema |
| N7 | rendered comparison and `rendered_allowlist` | schema; check |
| N8 | `mentions_l0` | schema |
| N9 | `duplicate` = same text, same scope | schema, this page |
| N10 | `budget.exception` | schema; check |
| N11 | `outputs.constitution`: source and rendered size | schema; check |
| N12 | `pai-agents-line-map/1`: ranges, per line with `--per-line` | schema (`$defs.line_map`); render |
| N13 | `--refs` reports, never rewrites | command |
| N14 | JEV differences below 0.05 are noise | this page |
| N15 | `--routing PATHS` | command |
