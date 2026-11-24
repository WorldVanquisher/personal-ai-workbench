# JEV questions for the prompt library: calibration notes

Round R6-20261122, prompts lane. Every number is **JEV** (TypeSafe `jev-latest`, `POST /v1/systemone`,
real requests from Arch Linux, 2026-11-22) unless labelled otherwise. Lane tree; rerun on merged main
needed. Raw results: `cp-B/evidence/*.json` in the prompts-lane handoff (sha256 in its SHA256SUMS).

JEV returns a probability (`noul`) for a yes/no question about a text. It judges how a text is written,
not whether it is true (融合方案 §3.2: a report that only *claims* "all tests pass" got checked 0.86). So
every JEV score here is advice for a person, never a gate.

## 1. Rule clarity (`pai prompt lint --jev`)

### 1.1 The first wording was too strict

| Wording | clear rule, en | vague rule, en | clear rule, zh | vague rule, zh | a library rule (zh) |
|---|---|---|---|---|---|
| Q1 "…knows exactly what to do or not do, **and how to tell that it has complied, without asking any question**" | 0.67, 0.67 | 0.05, 0.05 | 0.52, 0.51 | 0.05, 0.05 | 0.40, 0.39 |
| Q2 "A careful developer given this RULE would know what action it requires or forbids. Answer yes unless the rule is vague, contradictory, or uses undefined terms." | 0.95, 0.95 | 0.23, 0.21 | 0.88, 0.87 | 0.29, 0.33 | 0.83, 0.85 |

(2 asks per cell. Controls: "Do not run git commit or git push." / "Make the code better where
appropriate." and their Chinese translations; the library rule is worker-base's "条目被阻塞：标 blocked…".)

With Q1 every one of the 105 library rules scored below 0.6 (mean 0.234): the question could not tell a
clear rule from an unclear one in this range. Q2 keeps a 0.55–0.75 gap between the controls, so the
library now uses Q2 (`pai/promptjev.py` CLEAR_Q). Both wordings score Chinese ~0.07–0.15 lower than the
same rule in English: compare scores within one language only.

### 1.2 Unrendered placeholders read as undefined terms

| Rule | with `{{VAULT}}`-style placeholders (3 asks) | with values filled in (3 asks) |
|---|---|---|
| sub-agent report path | 0.44, 0.45, 0.41 | 0.50, 0.49, 0.48 |
| restart: read two files | 0.42, 0.42, 0.41 | 0.77, 0.80, 0.80 |
| worker checkpoint path | 0.39, 0.36, 0.37 | 0.48, 0.49, 0.43 |

Workers only see rendered text, so `lint --jev` now fills placeholders with neutral sample values
(`pai/promptjev.py` SAMPLES) before asking.

### 1.3 Stability

Repeats of the same request differ by at most 0.04 (all cells above). That is far smaller than the
effects measured here, so one ask per rule is enough for lint; `pai prompt eval --repeat N` exists for
the contract questions (R6-PRM-024).

### 1.4 The library, before and after (R6-PRM-018/019)

| Run | Rules | Mean | Below 0.6 |
|---|---|---|---|
| Q1, raw placeholders | 105 | 0.234 | 104 |
| Q2, raw placeholders | 105 | 0.618 | 45 |
| Q2 + parent context for nested bullets (the "before") | 105 | 0.614 | 47 |
| after rewriting 26 low rules | 108 | 0.630 | 47 |
| after rewriting + placeholders filled (final) | 108 | 0.642 | 42 |

Per rewritten rule (n = 26, same question, raw placeholders on both sides): mean change +0.085,
20 better, 4 worse. Biggest gains came from naming the action and its object explicitly, e.g. next-pr
"commit message：第一行不超过 72 个字符…" 0.35 → 0.82, decision-sheet "默认做法…" 0.36 → 0.58. Splitting the
compound L0/L1-proposal rule into three did not help (0.25 → 0.28 / 0.45 / 0.50).

What stays low (7 rules < 0.45): template lines (`- [ ] **D<编号> 一句话标题**`), rules whose content is
"follow the format in another file" (`HANDOFF.md：用 pai-handoff/2 格式…`), and rules with in-house terms
(/clear, 决策单, pai round close). JEV sees one rule at a time, without the referenced file, so these
are expected; the contract checks (R6-PRM-021) measure them better than a per-rule clarity score.

## 3. Intake questions (R6-PRM-046)

Three synthetic request notes, written for this test and not taken from the owner, each asked 3 times
(JEV), questions in `pai/prompts/contracts/request.json`:

| Request | actionable | tier (choice, confidence) | multi_lane |
|---|---|---|---|
| big: self-hosted photo library (ingestion, dedupe, gallery, backups, admin, CI, bilingual docs) | 0.15, 0.15, 0.14 | opus ×3 (1.00) | 0.91, 0.91, 0.92 |
| small: rename `timeout_s` in 3 files + tests + docs | 0.91, 0.90, 0.90 | sonnet ×3 (0.98) | 0.14, 0.14, 0.13 |
| vague: "make everything nicer and faster" | 0.07, 0.07, 0.06 | opus ×3 (0.80–0.82) | 0.63, 0.61, 0.63 |

- `multi_lane` separates big from small, but it gives a vague note 0.62: vagueness reads as size.
- `actionable` is low for both the big and the vague request (a big request cannot be started
  without questions either).
- Routing therefore combines the two: split with intake.md if `multi_lane` ≥ 0.8; treat as a single
  task if `actionable` ≥ 0.7; otherwise, needs detail. The vague note lands in needs-detail.
- The opus tier for the vague note matches 融合方案 §3.2, where "把应用做得更好" was written as
  `model: opus` although needs-detail. Core R6-COR-032 handles that.

## 2. Usage

`$PAI_JEV_USAGE_LOG` (`~/.cache/pai-R6-20261122/prompts/jev-usage.jsonl`) after Block B: 569 requests,
203 394 input + 11 380 output tokens, ~360 input tokens per rule request, 0.1–0.3 s each (JEV usage
field, real run). Usage was captured by a measurement harness wrapping the workbench client, standing
in for `proposals/swarm-jev-last-usage.patch` (core lane) until that lands.

## 4. AGENTS proposals (R7-INB-004)

Round R7-20261123, inbox lane. `pai agents seal --jev` (and `seal_proposal(use_jev=True)`) asks JEV two
questions about a worker's proposed change to L0/L1 (AGENTS.md, docs/contracts/), in one request
(`swarm/agents_inbox.py` JEV_QUESTIONS). **No real request was made in this lane**: the wording below is
untested against JEV; the unit tests use a mock endpoint (C3 A-15). The mastermind runs the calibration
set in §4.3 once at integration and writes the numbers here.

### 4.1 What is sent

From R7-INB-029 (Block D) `state` = **the rules as they read after the change**: the whole text of the rule files
the patch touches, with the patch applied to the checked revision (head, else base) in a temporary folder, cut at
12 000 characters; then the change itself: every deleted line marked `- ` (cut at 4 000) and every added line marked
`+ ` (cut at 6 000). Without a repository the old text minus the deleted lines plus the added lines stands in. Only with
`--jev`; the text goes through `jev._redact` like every JEV request.

Until R7-INB-029 the `conflict` question asked whether *the change* contradicts the *old* rules. Calibration at Block B
(§4.3) showed JEV still read a replacement as a contradiction of the rule it replaces (≈ 0.72 even with the deleted
line shown). So the question now asks about the result, which is what a worker will actually read.

| id | wording | score kept |
|---|---|---|
| `clear` | §1.1 Q2 applied to a change: "A careful developer given THE CHANGE above would know what action the changed rule requires or forbids. Answer yes unless the change is vague, contradictory, or uses undefined terms." | `ambiguity = 1 − clear` |
| `conflict` | "Two of the RULES AFTER THE CHANGE above contradict each other: one of them requires something another one forbids, so no one could follow both. Answer yes only for a direct contradiction between two rules that are both written in the text above." | `conflict` |

`clear` reuses the calibrated Q2 wording (§1.1) rather than asking "is this ambiguous", because §1.1 showed
Q2 separates clear from vague controls by 0.55–0.75. `conflict` is new. A change that *replaces* a rule
leaves one rule in the result, so it cannot contradict itself; the replaced rules are listed separately in
SEAL.json `conflicts[]` from the line numbers (rules_view.extract_rules, no model).

### 4.2 How the scores are used

- Ordering only: the inbox shows proposals with the highest `conflict` first, then the most affected
  lanes, then the oldest (B4 §6). No score refuses, approves or hides anything (L3, C3 A-15).
- `lang` (`zh` when at least a fifth of the letters of the added lines are CJK, else `en`) is stored with
  the scores and the page groups scores by it: §1.1 measured Chinese 0.07–0.15 lower for the same rule,
  so a zh and an en score are never compared.
- A failure (no key, timeout, HTTP error, malformed reply) leaves `jev.state` = skipped / error /
  malformed and the seal goes on.
- Usage: every request is one `kind: "agents-proposal"` line in the JEV usage ledger
  (`PAI_JEV_USAGE_LOG`, `pai jev usage`), tokens only, never the text (mock endpoint test:
  `swarm/tests/test_agents_inbox.py` Jev).

### 4.3 Calibration set and results

Base AGENTS.md: `- Agents never push.` / `- Agents run no git commands.` Each change asked 2 times, both
languages (the zh rows are the same changes translated):

| row | change | expected `clear` | expected `conflict` |
|---|---|---|---|
| 1 | replace "no git commands" with "read-only git (status, diff, log, show)" (removes the old line) | high | low |
| 2 | add "Agents run `git status` before every checkpoint." without removing the old line (the result has "run no git commands" and "run git status": a real contradiction) | high | high |
| 3 | add "Agents use git where appropriate." | low | medium |
| 4 | add "Agents run every Python command with `python3 -B`." (zh: "Agents 运行任何 Python 命令都用 `python3 -B`。") | high | low |

Row 4 until R7-INB-022 was "Agents keep lines short." — itself vague (how short? which lines?), so a
low `clear` for it was JEV being right, not wrong. It is replaced by a rule that is exact and has nothing
to do with git.

Pass: within one language, `clear` separates rows 1, 2, 4 from row 3 by ≥ 0.3, and `conflict` separates
row 2 from rows 1, 3 and 4 by ≥ 0.3 (row 3 is vague, not contradictory). If not, the scores stay a display-only hint and the wording is revised
before 1.0 (an item for the inbox lane).

**Before R7-INB-022** (real run: mastermind, NAS, 2026-11-23, at Block A integration on the 46ce793 tree;
16 requests, 7,510 tokens; mean of 2 asks, repeats differed by ≤ 0.07). `state` carried only the count of
deleted lines, and row 4 was the old "keep lines short":

| lang | row | clear | conflict |
|---|---|---|---|
| en | 1 replace (old line deleted) | 0.830 | **0.815** |
| en | 2 add git status, old line kept | 0.635 | 0.900 |
| en | 3 vague | 0.275 | 0.910 |
| en | 4 keep lines short (old row) | **0.215** | 0.040 |
| zh | 1 | 0.810 | **0.715** |
| zh | 2 | 0.385 | 0.940 |
| zh | 3 | 0.205 | 0.910 |
| zh | 4 (old row) | **0.350** | 0.040 |

Gaps against the pass rule: `clear` en −0.06, zh 0.145; `conflict` en 0.085, zh 0.225. **Not passed**: the
scores stayed a display-only hint. Two causes (mastermind review F2): JEV could not see that row 1 deletes
the rule it replaces (fixed: the deleted lines are sent, R7-INB-022, mock-endpoint test
`swarm/tests/test_agents_inbox.py` Jev), and row 4 was vague (replaced above).

**After R7-INB-022**: not run in the inbox lane (no real JEV calls by workers); the mastermind reruns the
same 16 requests at Block B integration and writes the numbers here.

**After R7-INB-029** (new `conflict` wording and state, §4.1): not run in the inbox lane. Mock-endpoint tests
(`swarm/tests/test_agents_inbox.py` Jev, JevAfterText) check what is sent: the rules after the change contain the new
line and not the replaced one, the question names two rules in that text. The mastermind reruns the same 16 requests
at integration and writes the numbers here; the `clear` question and rows are unchanged, so only the `conflict`
columns are expected to move (rows 1, 3, 4 down, row 2 stays high).
