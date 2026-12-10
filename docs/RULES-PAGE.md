# The rules page: the one place you decide

`pai worktree web` serves a page at `/rules`. It is where the owner decides everything a round leaves open, and where
anyone can see which rules a worker really loads. It does not chat, does not edit code and never decides for you.
First walk-through, offline: `pai guide --round` (the section for it in [FIRST-USE.md](FIRST-USE.md) is the init lane's to add). Design of the boss view and
the notes: [REVIEW-NOTES.md](REVIEW-NOTES.md). The rule layers (L0–L3): [AGENTS-LAYERS.md](AGENTS-LAYERS.md).

## Start it

```sh
pai worktree web --repo PATH --round "<vault>/Agent Inbox/<ROUND>/ROUND.json" --no-browser
```

It prints `open: http://127.0.0.1:PORT/open?t=…`; open that once (it signs you in), then go to `/rules`. `--round` takes
a ROUND.json or its folder; without it the page uses `$PAI_ROUND`, else the newest open round under `$VAULT`. A round
folder kept by hand, without ROUND.json, works too, without lane data. From another machine: `ssh -N -L PORT:127.0.0.1:PORT you@host`.

## What is on it

| Part | Shows | Data |
| --- | --- | --- |
| Boss view (top) | per lane: done?, can I accept it?, what is mine (a sealed handoff, a proposal, a question; **a lane stopped at a trust or permission dialog comes first, with the command you run: the page presses no key for you**), and how many notes are not processed yet | `GET /api/round/boss` |
| Decision ledger | one row per decision (sheet item, handoff, AGENTS proposal): the evidence (path + sha256), the version approved (sha256), who decided (owner / mastermind with the owner's words, via web / note), and the default the sheet names with whether it was taken. Read from the files that already hold the decision; the page stores nothing | `GET /api/round/ledger` |
| Pending | AGENTS proposals (diff, lanes it touches, applies check, JEV hint), sealed handoffs not decided, decision-sheet questions | `GET /api/round/decisions` |
| Notes | a note box on every sealed handoff card | `GET /api/round/notes`, `POST /api/round/note` |
| Rules panel | the files a worker in a chosen worktree loads (L0/L1/L2), the rules, conflicts, a stale-L2 warning | `GET /api/rules/effective` |

**Pending is the union of three commands**, so the page and the terminal cannot disagree: `pai decide list SHEET --open`,
`pai handoff list` (sealed, not approved) and `pai agents inbox ROUND` (sealed, not decided). A test compares them id by id.

## What the buttons do

| Button | Does | Terminal twin |
| --- | --- | --- |
| Approve / Reject / Modify (proposal) | `POST /api/rules/decide`: records DECISION.json for the proposal's sealed sha256; Modify takes your edited patch | `pai agents approve|reject|modify FILE --expect-sha …` |
| Approve / Reject (handoff) | `POST /api/round/handoff` | `pai handoff approve|reject PROJECT DIR --expect-sha …` |
| Answer (decision) | `POST /api/round/answer`: ticks the box, records who answered (`by owner, via web`) | `pai decide answer SHEET ID --sha … --choice …` |
| Save note | `POST /api/round/note`: writes a new Markdown file in `<round>/_notes/` | `pai agents notes add|list|draft|done` turns the open notes into the next step's input; `withdraw` takes a wrong one back |

Every POST needs the signed-in session **and** the CSRF header, and a Host/Origin that is the page's own. Every decision
carries the sha256 the page showed; if the bytes changed meanwhile the server refuses (`409`) and nothing is written, so
you always decide exactly what you read. Ticking a decision-sheet box alone never approves a proposal; the proposal's own
button does both. Approving changes no rule file: `pai agents prplan` then plans one commit per approved proposal, in a
temporary clone, for you to review and publish; `pai agents log --merged SHA` records the merge as a rules version.

## In Obsidian

`pai agents vault ROUND --write` writes `PAI/rules/<ROUND>-<lane>.md` for each lane: what that worker loads, the rule
counts, and the proposals waiting with the lanes they touch. It is a managed note like the others in `PAI/` (front matter
`pai_managed: rules/1` and `pai_sha256`; a note you edit by hand is never overwritten). It is **display only**: it has
no `choice:` field, because approving needs the proposal's sealed sha256 on this page (or `--expect-sha` in the
terminal), not a tick in a note.

## What it never does

- Starts, stops or messages a worker. (`pai round stop`, `pai round inject` are terminal commands.)
- Edits `AGENTS.md`, `CLAUDE.md` or `docs/contracts/` (L0/L1 change only through an approved proposal and its PR).
- Calls JEV on its own. Scores shown beside a proposal were made by `pai agents seal --jev` and only order the list.
- Accepts a request without the session cookie, the CSRF header, or the sha256 it showed.

## Files and routes

`swarm/rules_web.py` (routes), `swarm/mdserver/static/rules.{html,js,css}` (the page), `swarm/agents_inbox.py` (proposals),
`swarm/review_notes.py` (boss view, ledger, notes and their processing), `swarm/rules_vault.py` (Obsidian notes). `GET /api/rules/inbox?round=` lists
proposals alone. A `round` parameter is a folder name like `R7-20261123`, never a path.
