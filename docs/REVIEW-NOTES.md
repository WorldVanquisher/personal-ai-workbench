# Review notes and the boss view (W7 design)

Status: design with a working prototype on the `/rules` page (R7-INB-026, R7-INB-027). Written for the
owner and the mastermind; the data formats below are what the prototype already reads and writes, so they
are the interface, not a wish list.

Two requests from the owner's real-run notes meet here:

- **A7, developer notes.** While a person reviews, they can write a note on any step and any handoff, and the
  note becomes input to the next step.
- **A17, the owner is the boss.** The owner wants to know three things: is it done, can I accept it, which step
  is mine. Worker-level detail stays out of the way unless asked for.

Both are one feature on one page: the page the owner already decides on (R7-D4: `pai worktree web`, `/rules`).
Nothing here adds a second place to look.

## 1. Developer notes (A7)

### 1.1 Where a note lives

One note is one Markdown file, written once and never edited (append-only; Obsidian can open and search it):

```
<round folder>/_notes/<lane>/<checkpoint>/<UTC stamp>-<n>.md        e.g. Agent Inbox/R7-20261123/_notes/inbox/cp-B/20261123T081500Z-1.md
<round folder>/_notes/<lane>/USED.jsonl                              which notes a later step consumed (append-only)
```

- The folder starts with `_`, so `/api/round/decisions`, `pai handoff list` and the lane scan never mistake it for a
  lane (they accept names that start with a letter or digit).
- A note on the round as a whole has `<lane>` = `_round` and `<checkpoint>` = `round` (`_notes/_round/round/…`). It belongs to
  no sealed handoff, so it carries no `target_sha256`.
- Written with `O_EXCL` and fsync, like `DECISION.json`: two people writing at the same second get two files.

```markdown
---
format: pai-review-note/1
round: R7-20261123
lane: inbox
checkpoint: cp-B
target: handoff              # handoff | item | proposal | round
target_ref: R7-INB-014       # an item id, a proposal id, or empty
target_sha256: 5e080627...   # sealed_sha256 of the handoff the writer was looking at (64 hex)
author: owner                # owner | mastermind (who typed it; same words as `pai decide --by`)
at: 2026-11-23T08:15:00Z
via: web                     # web | file
---

The page says R7-INB-012 is done, but I could not find where CSRF is checked. Show me the test name.
```

The body is free Markdown, at most 4000 characters in the prototype (a note is a request, not a document).

### 1.2 How a note becomes the next step's input

A note is never read by an agent on its own, except when a lane is given a folder that holds `_notes/`: round.toml sets
`[run] add_round_docs = true`, or the lane's `add_dirs` has `{state_dir}`, `{vault}` or another folder above the round's
state folder. Then the lane can read `_notes/`, so it may see a note before anyone passes it on. Two
routes pass a note on, both started by a person or the mastermind:

1. **The resume message.** `pai queue restart` (and the mastermind's "continue" message) gets a block built from the
   unused notes of that lane:
   `Review notes since cp-B (3): N1 ... N2 ...`, each with its id (the file name) and its `target_ref`. The worker
   answers every note in the next handoff (Decisions within authority, one line per note id) or says why not. This is
   the only way a note is sent to a running session; apart from the exception above, the mastermind sees it first.
2. **The next Block.** A note whose answer is "do this" is turned into an item of the next Block
   (`pai queue add`), with `Source: note <id>` in the item text. The mastermind does that, not the worker.

When a step has consumed a note it appends `{"note": "<file name>", "in": "cp-C", "at": "<UTC>"}` to `USED.jsonl`.
A note is "open" until it has a line there. Nothing is ever deleted or edited, so the page can always show
"written, read in cp-C, answered". The line also names the note's `checkpoint`, since two checkpoints can hold a note file of
the same name (an older line without it counts for every note of that name).

Built (NIGHT-20261201): `pai agents notes add ROUND LANE/CP (--text T | --file F) [--target-ref ID] [--by owner|mastermind --quote WORDS]
[--expect-sha SHA] [--write]` writes the same note from a terminal (`via: file`). Without `--write` it is a preview and prints the sha of
the sealed handoff; `--write` needs it. The signature follows `pai decide answer --by`: in an agent session only `--by mastermind`
with the owner's words, kept in a `quote:` line and repeated in the resume draft (question R7-INB-D2 = A, by recommendation).

Built (R7-INB-031): `pai agents notes list ROUND [--lane L] [--all]` lists the notes nobody used yet; `pai agents notes draft ROUND LANE
[--write]` prints, and with `--write` saves as `_notes/<lane>/DRAFT-resume.txt` and `DRAFT-items.txt`, the resume message for the mastermind
and the lines for the next Block (`PREFIX-NNN. first line (Source: note ID)`, numbered after the lane's last item; readable by
`pai queue add --from`); `pai agents notes done ROUND NOTE_ID --in cp-C` appends the `USED.jsonl` line (once per note; a second mark is
refused). Nothing is sent from here: the mastermind reads the draft and sends it. The boss view shows "N notes, M not processed".

Taking a note back (a wrong or outdated remark): `pai agents notes withdraw ROUND NOTE_ID [--reason T] [--by mastermind --quote
WORDS] [--write]` appends `{"note", "checkpoint", "in": "withdrawn", "withdrawn": true, "by", ...}` to `USED.jsonl`. The note leaves
the drafts and the counts; its file stays as written, and `list --all` shows it as withdrawn. To correct one, `pai agents notes add ...
--replaces NOTE_ID` writes the new note (its front matter says `replaces:`) and withdraws the old one in the same command. Only an
open note can be taken back: one a step already used has been read. Who may do it follows the rule for writing a note. An older PAI
reads a withdrawn note as used, never as open.

A note on the whole round: `pai agents notes add ROUND _round --text T [--write]` (no `--expect-sha`: there is no sealed handoff
to match). `pai agents notes draft ROUND _round` drafts from them, with `PREFIX-NNN` item lines for the mastermind to assign to a
lane; a lane's own draft only says how many there are, `pai round next` names them on stderr, and the boss view counts them. They are
written from the terminal only; the page has no box for them.

### 1.3 Notes and `sealed_sha256`

A sealed handoff is frozen: `SEAL.json` and `sealed_sha256` pin the body, and `pai handoff seal` checks them again.
A note **never touches** the handoff folder. It lives next to it in `_notes/`, and carries the handoff's
`sealed_sha256` in `target_sha256`, so a note says exactly which bytes it was written against.

- The page writes a note only with the sha it showed (`expect_sha`, the same discipline as approve). If the handoff
  was replaced or re-sealed since the page loaded, the write is refused and the page reloads.
- A note on a re-sealed checkpoint is marked **older version** on the page; it still shows.
- Approve/reject of the handoff is independent of notes: a note does not block an approval and an approval does not
  close notes. (Open question 2 asks whether it should.)

## 2. The boss view (A17)

### 2.1 What it shows, what it hides

One screen at the top of `/rules`. For each lane, one row with four cells:

| Cell | Meaning | Derived from |
| --- | --- | --- |
| Lane | the lane name and its goal (one line) | `ROUND.json` `def.goal` |
| Done? | `done`, `working`, `waiting for you`, `no handoff yet` and "N of M items" | the latest sealed checkpoint: its items and Totals |
| Can I accept it? | `yes` / `not yet` / `already accepted`, with one reason | `sealed_state`: status, problems, approval |
| What do I do? | at most one sentence and one button, or `nothing` | open decisions that block this lane, an unapproved handoff |

Hidden by default (one "details" link per lane goes to the worker-level view that exists today):
item ids, test counts, hashes, evidence paths, diffs, JEV scores, checkpoint internals, notes for the mastermind.

Rules for what may appear:

1. A sentence on the boss view must be answerable by "done or not", "acceptable or not", or "your step". Anything
   else goes under details.
2. Every "your step" has a button on the same page (approve, reject, answer) with the sha, as today. The boss view
   adds no new way to decide.
3. Routine traffic between the mastermind and workers (resume messages, notes addressed to the mastermind) is logged,
   not shown, unless a person opens the details.

### 2.2 How it joins the one decision page (R7-D4)

`/rules` becomes: **boss view (top) → pending decisions (as today) → details (the rules a worker sees, as today)**.
The pending list is unchanged (`/api/round/decisions`); the boss view is a summary on top of the same data, so the
two cannot disagree:

- "What do I do?" counts items of `/api/round/decisions` for that lane.
- "Can I accept it?" reads the same `sealed_state` the approve button uses.
- A note is written from a handoff row (either list), in the same panel, with the same CSRF header and session.

## 3. Data format and interface

New files only; the lane and decision formats stay as they are.

| Interface | Shape |
| --- | --- |
| `GET /api/round/boss?round=R` | `{format: "pai-round-boss", version: 1, round, lanes: [{lane, goal, state, checkpoint, items: {done, total}, accept: {state, reason}, todo: [{kind: handoff|proposal|decision|dialog, id, text, dir?, sha?, dialog?, command?}], notes: n, notes_open: n}], pending: n, round_notes_open: n}` (a lane's `notes` leaves withdrawn ones out) |
| `GET /api/round/notes?round=R[&dir=lane/cp]` | `{format: "pai-round-notes", version: 1, notes: [{id, lane, checkpoint, target, target_ref, target_sha256, author, at, via, current: bool, used_in: null | "cp-C" | "withdrawn", withdrawn: bool, replaces, replaced_by, text}]}` |
| `POST /api/round/note` | `{dir: "lane/cp", expect_sha, text, target?, target_ref?}` → `{state: "written", id}`; login, the `X-PAI-CSRF` header and Host/Origin checks as every POST; refused `409` on a sha mismatch, `400` on an empty or over-long text, `404` on a checkpoint that is not sealed |
| `GET /api/round/ledger?round=R` | section 3.1 |
| `swarm/review_notes.py` | `boss(round_rec, pending, rows)`, `ledger(round_rec)`, `notes(state_dir, dir=None)`, `write_note(...)`, `write_round_note(...)`, `open_notes`, `mark_used`, `withdraw`, `drafts`, `write_drafts`; standard library only |

`lane.state` is derived, never stored: `done` (the last checkpoint is `cp-final` or the Totals have nothing todo),
`working` (a queue with open items and no unapproved handoff), `waiting for you` (a sealed, unapproved handoff or an open
decision blocks it), `no handoff yet` (no sealed checkpoint), `unknown` (a file could not be read).

Failure behaviour: a missing or unreadable file makes that lane's row say `unknown` with the reason; the page never
shows a green state it could not read.

### 3.1 The decision ledger (R7-INB-030, P6)

`GET /api/round/ledger` (`pai-decision-ledger/1`) is the boss view's second table: every decision of the round with four things —
evidence (path + sealed sha256), the version approved (sha256), who decided (`owner`, or `mastermind` with the owner's quoted words;
`via web`/`note`; from the `by` of `pai decide`, DECISION.json), and the default (the sheet's 默认 line; `applied` only when
the answer says it took it). No new state: it is computed from decision sheets, handoff SEAL/DECISION.json and proposal seals.
Owner decisions R7-INB-D2, D3, D4: A (mastermind, 2026-11-23; pending the owner).

## 4. What is built, and what is not

Built: `pai round status` flags each lane with open notes and names the draft command, and `pai round next` names it beside its message; the boss screen above `/rules` (done?, can I accept it?, what is mine, notes open) and, under it, the decision ledger
(section 3.1); a note box on every sealed handoff (sha-checked, CSRF, login), stored as plain Markdown in the round folder with the
handoff bytes untouched; processing notes (1.2); lanes stopped at a trust or permission dialog listed as the owner's first task with the
command to run (`pai round answer LANE --trust yes|no --write` for the folder-trust dialog; for any other dialog the `tmux attach` line of
`pai round status`: pai answers only the trust dialog. The page runs nothing and sends no key).

Also built: withdrawing and replacing an open note, and notes on a whole round (1.2), from the terminal.

Not built: notes on items and proposals as targets of their own (a note can name one with `--target-ref`; its target is always the
handoff), notes attached automatically to `pai round next` or `pai queue restart` (the mastermind sends the
draft), refusing or warning an approval because of
open notes (R7-INB-D3 = warn: the count is shown, nothing blocks), notification, changing or deleting a note file (by design:
withdraw or replace it), and writing, withdrawing or replacing from the page.

## 5. Questions for the owner (decision sheet form; by recommendation, pending)

- [ ] **R7-INB-D2 Who may write a note**: the owner only, or the mastermind too.
  - 选项：A owner and mastermind (the `author` field says which); B owner only
  - 取舍：A lets the mastermind record "the owner said X in chat" so it reaches the worker through the resume block, the same idea as `pai decide --by mastermind --quote`; B keeps the notes pure but the mastermind has nowhere to put the owner's chat remarks.
  - 推荐：A, with the same rule as `--by`: a mastermind note needs the owner's words quoted.
  - 默认：A (the page writes `author: owner`; `pai agents notes add` is the other route, section 1.2)
- [ ] **R7-INB-D3 Does an open note block accepting a handoff**: warn, or refuse.
  - 选项：A warn only: the boss view shows "2 open notes" next to the accept button; B refuse approval until every note has a `USED.jsonl` line
  - 取舍：B guarantees the owner's remarks were read, but one forgotten note stops a round and the owner is the one who cannot clear it (only a later step can).
  - 推荐：A. The owner is the boss; a button that does not work is worse than a warning.
  - 默认：A
- [ ] **R7-INB-D4 Where the boss view is the default**: the first screen of `/rules`, or its own page.
  - 选项：A the top of `/rules` (one page, as R7-D4 says); B a separate `/boss` page and `/rules` stays worker-level
  - 取舍：A keeps one place to look; B hides worker detail completely, at the cost of a second link to remember.
  - 推荐：A, with details collapsed.
  - 默认：A
