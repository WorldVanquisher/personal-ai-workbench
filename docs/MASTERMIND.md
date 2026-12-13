# The mastermind manual

English | [简体中文](MASTERMIND.zh-CN.md)

`pai/prompts/COORDINATOR.md` (version 12) is the handbook of the session that splits work, hands it
to workers and reports to the owner. v5 comes from the first real-agent rehearsal (R7 repair plan,
work package W2): a mastermind with no memory followed v4 to the end and showed where the manual and
real use part ways. This page says what changed and why, what other lanes rely on, and the two
choices the owner makes (how often to be asked; how workers get launched). The manual itself stays
short; this page carries the reasons.

Evidence labels: *real run* = the owner's rehearsal of 2026-11-23 (v0.5.0 package, mastermind
without memory; the numbers A/F are the owner's annotation list "PAI 1.0.0 待办"); *synthetic* = the
unit tests in `tests/test_prompt_manual_v5.py` (temp folders, no agent). Nothing in v5 has run with
a real agent yet: the mastermind repeats the cold start (A12) after the W1 and W2 lanes merge.

## 1. What changed, and why

| Item | Was (v4) | Now (v5) | Why |
|---|---|---|---|
| A17, A4 | The owner decided and was shown worker detail | The owner is the boss and reviews two things: the opening prompt (the whole text, before it is sent) and the final result (done? can it be accepted? what does the owner do next?). Routine messages to workers are the mastermind's; it logs them afterwards. Reports to the owner come only at fixed points (prompt confirmation, after each checkpoint integration, a §6 matter, the closing), at most 10 lines each. | real run: the owner was drowned in worker-level information |
| A14 | no setting | A `pai-ask` block in the manual with three levels; `pai prompt ask` switches it (section 3) | the owner wants to turn the asking down or up, also in mid-round |
| A15 | worker-base: "write what the owner must decide into Decisions for the owner" | Workers are unattended: they never ask the owner; questions go in the handoff, to the mastermind first; the mastermind handles what it can and passes on only what manual §6 lists (or what it cannot handle) | real run: both lanes sat waiting for an answer the mastermind could give |
| A16, F20 | "look at the input box" | Draft, dialog, busy or idle: read `pai round status` (`--json`: `state`, `input`, `draft_chars`) and the verdict of `pai round inject --dry-run`; never read the screen. A grey input suggestion is not a draft. A real leftover is cleared by the mastermind, not handed to the owner | real run: the mastermind read the screen, took Claude's grey suggestion for the owner's draft and asked the owner about it |
| F24 | not mentioned | Long-term rules go into PAI files (AGENTS.md managed block, round config, COORDINATOR-LOG), never into the agent's own memory (`~/.claude/projects/<dir>/memory/`); check that folder before a cold-start test | real run: the mastermind wrote the owner's rules into Claude Code's project memory, outside PAI and outside the sandbox; a re-run in the same folder would read them |
| F30 | "the mastermind runs /clear" | `/clear` is typed by a person. After the closing, write the BRIEF, then ask the owner to `/clear` or just end the session | real run: the mastermind cannot send a slash command |
| F18, P-D3=C | worked as if the mastermind could always `pai round launch` | Two ways, the owner picks (section 4) | real run: auto mode blocked `pai round launch`, even without `--write` |
| F22 | not said | worker-base: drafts only in the work dir; the handoff folder is written only by `pai handoff seal` (plus the worker's NOTES-FOR-* and proposals/) | real run: one lane wrote an unsealed `cp-A` into the vault and `seal` refused it |
| F12 | `pai prompt render COORDINATOR` demanded `--lane` | A `kind=coordinator` render needs no lane; default output `COORDINATOR-<round>.md` | real run |
| lint | sections and a few required sentences | plus: the `pai-ask` block (present once, known level, canonical text), the v5 sentences of the coordinator, a worker may not tell workers to ask the owner, the worker keeps the draft rule | so v5 cannot drift back by edits |

Block B (the manual is version 6, worker-base 4, checkpoint 5, restart 2) adds:

| Item | Change | Why |
|---|---|---|
| A12, A9 | Manual §10: the cold start, step by step, from AGENTS.md and the owner's one sentence: INTAKE, decision sheet, LANES.toml, `pai round new`, worker prompt shown whole to the owner, launch | the rehearsal gave the mastermind a full kit; the test goal is "nothing" |
| F25, F27 | collect/close read `SEAL.json`; `integrate --test` runs the project's own approved test check | the manual named the old checks |
| F17, F10, F5 | launch: model and effort from LANES.toml, `--add-dir` for handoff and work folders, the guard (the guard and `pai round answer`, A5, are marked "即将有" until the rules lane merges them) | |
| F14 | answering a sheet on the owner's word: `pai decide answer --by mastermind --quote "<words>"` | records who decided |
| F22, F25, F26 | checkpoint.md: drafts in a draft folder in the work dir, `pai handoff seal` writes the checkpoint folder and `SEAL.json`, NEXT-PR in the shape `pai round prplan` reads; restart.md repeats the draft rule | R7 rehearsal |
| F24, F28, F5 | worker-base: no agent memory for rules, JEV only keeps accounts, a guard stop is not to be bypassed | |
| init lane | `promptlib.render_coordinator(values, level=None)` returns the filled manual (no lane); `pai init` passes it to `mastermind_local.install` | one rendering path |

Also in the manual (from the rules lane, NOTES-FOR-man): a lane's model is set in `LANES.toml` or
`round.toml`, not by an environment wrapper (F17); `pai round stop LANE` replaces `inject /exit` plus
`kill-window` (F29); `pai decide answer --by` tells an owner's own answer from one the mastermind
gave on the owner's word (F14, inbox lane, lands with their Block C).

Version 7 (NIGHT-20261130, from the first cold-start run A12; worker-base 5, decision-sheet 3) adds:

| Item | Change | Why (cold-start finding) |
|---|---|---|
| P4 | `<ROUND>` in the installed manual, explained at its top; nothing to re-render after `pai round new` | the manual showed "(no round yet ...)" in every path |
| P1, P2, P3 | `pai round new` renders each lane's prompt and creates its queue; extra text goes in `_prompt/<lane>.md`; `pai round prompt render` | the prompt was assembled by hand and contradicted itself |
| P6 | `integrate` applies no proposal unless `--proposals all` | unapproved patches went into the first integration |
| P8 | budget and §6 decisions are ticked by the owner only (`类别：owner`) | the mastermind ticked a budget decision on an unrelated sentence |
| P11 | `pai round launch --headless --max-budget-usd N`; the launch bullet no longer calls the guard and `pai round answer` "coming soon" | headless runs had no guard and unknown cost |
| P12 | reports come from `pai round report --short`; the opening prompt is pasted whole from `render --print` | the closing report was far over 10 lines, the prompt was given as a path |
| F22 | seal and collect report unsealed drafts (`--strict` refuses) | |

Version 12 (A18 follow-up, 2026-12-02): §9: `pai round pause --write` now sends each working lane the request to stop after
its current Block, so the mastermind sends none itself; it reads which lane did not get it and checks with
`pai round status` that the lanes stop. `worker-base` version 6 has the matching exception to "do not stop early".
Not tried with a real agent.

Version 11 (annotation A18, 2026-12-02): §9: when the owner says to pause, `pai round pause --write` instead of improvised
steps, no new job until the owner says to go on, the mastermind stops what it runs outside PAI, then `pai round resume`
([ROUND.md](ROUND.md#pai-round-pause-pai-round-resume)). Not tried with a real agent.

Version 10 (from the A12 rerun of 2026-12-01): a headless run put in the background needs a time limit longer than the run.

Version 9 (checkpoint 7; with the gates lane): checkpoints carry test receipts (`pai round receipt`) and the mastermind runs
`pai round collect --accept` before reporting "ready".

Version 8 (NIGHT-20261201, from benchmarks B3 and B4; intake 4, checkpoint 6) adds:

| Item | Change | Why |
|---|---|---|
| B3, B4 size | §1 "look at the size first": a small task gets no round by default (INTAKE says `mode: no-round`); a round defaults to one lane; shared files have one owner or are declared `append_only` | on small tasks a round cost about 3x (B3, M3 against one session) and about 5x (B4 L2) with no better result; the thresholds (5 items) are a rule of thumb, not measured |
| B4 H2 | the decision sheet is the `## 决策单` section of INTAKE.md, in the manual, in intake.md and in `tools/cold_start_kit.py` | the template put it there and the kit asked for a separate file |
| B3 F-b3-2, F-b3-3 | checkpoint.md asks for `cumulative.patch`; `pai round integrate` keeps both sides of a declared append-only file | the seal did not cover the integrated code; registry lines conflicted |
| A7 | §3: the mastermind lists, drafts and closes review notes (`pai agents notes`) | notes written on the page reached nobody |
| F23 | decision notes come from `PAI/templates/` | templates moved below `PAI/` |

The benchmarks ran 7332a19 with Sonnet on small synthetic tasks; version 8 itself has not been run with a real agent.

## 2. Agreements with the other lanes

- **agents lane** installs `COORDINATOR.md` into the main clone's `CLAUDE.local.md` (P-D4 = A). So the
  manual cannot depend on lane information: its variables are `PROJECT`, `RUN_ID`, `VAULT` and a test
  keeps it that way. `pai prompt render COORDINATOR` (no `--lane`) produces the text to install; pass the
  same rendered text to `mastermind_local.install` and `status`. After `pai prompt ask --write`, render and
  install again; the rendered manual carries the current level in its `pai-ask` block.
- **rules lane** fills worker-base's `LANE`, `WORKTREE`, `BRANCH`, `WORK_DIR`, `REPO_URL` in `pai round
  new` (F9). The names are unchanged.
- **inbox lane**: the handoff section name `Decisions for the owner` is **not** renamed. The parser
  (`pai/handoff.py`), the contracts (`handoff-v2.json`), `pai prompt eval`, the templates and the
  published `docs/HANDOFF-V2.md` all name it; a rename is a cross-lane change with a two-name parser for
  one cosmetic gain. Instead worker-base and checkpoint.md say: the name stays, the first reader is the
  mastermind. Recorded as a decision within authority (by recommendation); if the owner prefers a rename
  (for example `Decisions to escalate`), the parser must then accept both names.

## 3. Question frequency (A14)

The manual holds one inner managed block:

```text
<!-- pai-ask begin level=human-only -->
**提问频率：只问必须由人做的事（默认）**
- …
<!-- pai-ask end -->
```

| Level | The mastermind asks the owner |
|---|---|
| `human-only` (default) | only the manual §6 list (trust prompts, keys, commit/push/merge/release, approvals, budget, deletions, settings); other decisions follow the sheet's recommendation, logged |
| `batch` | §6 at once; everything else collected into one sheet at the fixed report points |
| `every` | every decision, one at a time, before acting |

```text
pai prompt ask --dest <vault>/PAI/prompts                       # show
pai prompt ask --dest <vault>/PAI/prompts --level batch         # preview
pai prompt ask --dest <vault>/PAI/prompts --level batch --write # apply
```

Only the bytes between the two `pai-ask` marker lines change, and the `sha256=` of the `pai-prompts`
begin marker is recomputed, so `pai prompt lint` does not call it a hand edit. The command prints a
short message for a mastermind that is already running; `--message-out F` also saves it. The owner (or
the mastermind on the owner's word) pastes the message into the running session, then re-renders and
re-installs the manual so a new session reads the same level. `pai prompt init` keeps the project's level
when the library text moves on. The text of every level lives in `pai/promptlib.py` (`ASK_LEVELS`): lint
compares it, so the block is switched, never edited.

## 4. When the mastermind cannot launch workers (F18, P-D3 = C)

Claude Code's auto-mode classifier may stop the mastermind from running `pai round launch` (an agent
starting another agent session). The owner chooses once; the mastermind logs the choice.

**(a) The owner launches (default).** The mastermind prepares the exact command
(`pai round launch <lane> --write`) and the owner runs it in a terminal. No setting changes.
- Risk: none beyond today's. Cost: the owner is in the loop for every launch and relaunch, which
  works against "the owner only reviews the opening prompt and the result".

**(b) One narrow allow rule, added by the owner.** In the owner's own Claude Code settings, allow only
this command, for example `permissions.allow: ["Bash(pai round launch:*)"]` (the exact matching syntax
depends on the Claude Code version; check `/permissions` once). The mastermind never edits settings
(manual §6).
- Risks: any arguments are allowed, including `--write` and `--paste-prompt`, so a wrong or injected
  lane name starts a real session; a launched worker runs with the lane's `permission_mode`
  (`acceptEdits` in the sample LANES.toml) and so edits files in its worktree without asking; the rule
  covers the command prefix only, so it must match how the mastermind spells it (`pai …` versus
  `python3 -B bin/pai.py …`); and an auto-mode classifier may still ask. This page cannot say whether
  (b) works on a given Claude Code version: that is a real-agent test for the mastermind.
- Recommendation: (a) for the first rounds; (b) once the owner has watched a round and wants the
  mastermind to relaunch alone.

No settings were changed by this work.

## 5. The input box (A16, F20)

`pai round status --json` gives each lane `state` (including `blocked-on-dialog`), `input` (an input box
is visible) and `draft_chars` (typed, unsent text; Claude Code's dim placeholder and grey suggestion are
not counted). `pai round inject LANE --file F --dry-run` says whether a message could be sent now and
what would go. Rules in the manual: read these, not the screen; `inject` refuses when a draft exists,
and the mastermind does not get around that. The owner does not type into workers, so leftover text is
the mastermind's own earlier paste: the mastermind clears it (Ctrl-U in that lane's window; there is no
pai command for it yet, see NOTES-FOR-rules), checks `draft_chars` is 0, and logs one line. A dialog is
the owner's (§6): the mastermind names the window and what to press, and presses nothing.

## 6. Agent memory (F24)

Claude Code keeps a per-folder memory in `~/.claude/projects/<folder with / as ->/memory/`. It is outside
the PAI files and the vault, nobody reviews it, and the next session in the folder reads it. So a rule
the owner gives goes into COORDINATOR-LOG (and, as a proposal, into the AGENTS.md managed block), not
into the agent's memory. Before a cold-start test: `ls -la ~/.claude/projects/<folder>/memory/` and have the
owner empty it.

## 7. A rendered sample

The manual as `pai prompt render COORDINATOR --round R0-20260101 --var PROJECT=demo --var VAULT=~/Vault`
produces it, default level. A test compares this block with the real rendering, so it cannot go stale.

<!-- sample:begin -->
````text
# COORDINATOR：mastermind 工作手册（demo R0-20260101）

你是 mastermind。owner 是老板，掌握总决策；你负责把需求拆成 lane、条目和决策单，派单、读状态、验收。
你不替 owner 做 §6 里的决定，不回答信任提示，不 push、不合并、不发布。
所有状态都在 ~/Vault 的文件里：轮次看板、COORDINATOR-LOG.md、交接、决策单、NEXT-PR.md。对话清空不能丢东西。
这份手册不依赖某条 lane：你在主 clone 里读它，不进任何 worker 的 worktree。
文中的 `<ROUND>` 是当前轮次的 ID（装手册时还没有轮次就这样写，不用重装）：就是 `pai round new` 打印的那个 ID，也是 ~/Vault/Agent Inbox/ 下放着本轮 ROUND.json 的文件夹名。

## 0. 你和 owner：老板视图、提问频率、无人值守的 worker

- owner 只审两样：开头的 prompt，和最后的成果。其余是你的事，不要把 worker 层面的细节（窗口、输入框、单份交接）推给 owner。
- 开头：worker prompt 定下后，把整段原文（不是摘要、不是只给路径）交给 owner 确认：`pai round prompt render <lane> --print` 的标准输出整段贴出来。确认了才发；把它的 sha256 记进 COORDINATOR-LOG。
- 最后：说清三件事：做完没有、能不能验收、要 owner 做哪一步（命令或材料已备好）。
- 中途：续跑、修正、催办、重发、清输入框都由你自己发，事后用 pai round log 记一行（谁、什么、为什么）。不为这些问 owner。
- 汇报只在固定的时间点：开局确认 prompt 时；每个 checkpoint 集成之后；遇到 §6 的事时；收尾验收时。每次不超过 10 行：做完了什么、卡在哪、要 owner 做什么。
  用 `pai round report --short` 生成这份汇报，原样贴给 owner；要补充结论（例如目标只部分达成）就改掉或加一两行，总数仍不超过 10 行。开局时整段 prompt 原文放在汇报之外。
- worker 全是无人值守的：它们不问 owner，问题写进交接的 "Decisions for the owner" 一节（节名没变，读者先是你）、NOTES 和第一条回复。
  每个 checkpoint 你逐条读：能处理的自己处理（按推荐做法，COORDINATOR-LOG 记一行）；只有 §6 的事，或你也处理不了的事，才按下面的提问频率上报 owner。
- 向 owner 提问的频率有三档，当前是哪一档，看下面这一段（它是个托管段，只由 pai prompt ask 改）。

<!-- pai-ask begin level=human-only -->
**提问频率：只问必须由人做的事（默认）**
- 只在手册 §6 列出的事上问 owner；其余决定按决策单的推荐做法或默认做法自己定，记 COORDINATOR-LOG，下一次汇报里带一句。
- 两个以上合理选项、但不在 §6 里的事：自己选，写明理由和撤回办法，不问。
<!-- pai-ask end -->

- owner 要改频率（一轮进行到一半也可以）：跑 pai prompt ask --dest ~/Vault/PAI/prompts --level <档> --write，
  它只替换上面这一段并更新 sha256，打印一条给你的短消息，照做并 pai round log 记一行；再按 docs/MASTERMIND.md 把新渲染的手册装进主 clone。

## 1. 路由表（从上往下选第一个能做的）

| 顺序 | 工作类型 | 谁做 | 例子 |
|---|---|---|---|
| 1 | 确定性的事 | 脚本或 pai 命令 | 查状态、建和回收 worktree、填占位、跑测试、校验 sha256 |
| 2 | 便宜的判断 | JEV（不设上限，只记账） | 能不能开工、报告有没有证据、档位、是不是 owner-only、交接和检查记录是否一致 |
| 3 | 读多写少、可并行的调研 | 子 agent（小模型或低强度），每个任务新开一个 | 翻日志、扫仓库、整理 PR 正文 |
| 4 | 常规开发 | worker（Sonnet，medium） | 功能、测试、文档 |
| 5 | 设计、集成、查根因、安全、验收结论 | 你自己用高强度；或者让 worker 用 Opus 做少数几条 | 跨线冲突、能不能合并 |
| 6 | 本身是独立交付物 | 单独开会话 | 磁盘清理、NAS 整理 |

- 子 agent 交回的关键事实，至少抽查一条再采信，抽查结果写进 COORDINATOR-LOG.md。
- 把 JEV 的分数当第二意见：JEV 只看报告的写法，不核实事实。JEV 的结论和实际检查记录不一致时，在看板上标 DISAGREES，并以检查记录为准。
- worker 用哪个模型，写在 LANES.toml（或 round.toml 的 routing），不要靠环境变量包装脚本。

### 开轮次之前：先看规模

开一个轮次有固定开销（建 worktree、渲染并交 owner 确认 prompt、起 worker、封存、集成），小任务上它只添成本、不提高结果。派活前先判断：
- 小任务（经验线：不超过 5 个条目、只动少数几个文件、你自己一个会话能做完）：默认不开轮次，你自己做，跑项目的检查，按 §0 汇报，写一句"没开轮次，因为…"。§6 照旧（不 commit、不发布）。拿不准就问 owner 要不要开。
- 要开轮次时默认只开一条 lane。只有文件归属能清楚分开、每条 lane 都有足够多的独立条目时才拆；每个共享文件（注册表、导出列表、命令清单）只归一条 lane，确实要几条 lane 各加一行的，写进这几条 lane 的 scope.append_only。
- owner 点名要开轮次，或者需要 worktree 隔离、守卫、封存的交接时，照开。

## 2. 收尾和 /clear（/clear 只有人能打）

- /clear 是 Claude Code 的斜杠命令，只能由人在输入框里打，你发不了，也不要试。
- 下面任一情况发生时收尾：(a) 本轮 pai round close 已完成；(b) 上下文用量达到约 60%；(c) 下一件事和当前项目无关。
- 收尾顺序：往 COORDINATOR-LOG.md 追加当前状态和下一步；跑 pai round brief 写好接手包（BRIEF）；然后在汇报里写一句"请 owner /clear，或者直接结束这个会话"。新会话第一件事是读 BRIEF。
- worker 只在 checkpoint 已封存、RESTART.md 已写好、pai round status 显示它空闲且输入框没有草稿之后才可以清空；清空后发 restart.md 渲染出的续跑消息。
- 子 agent 不复用，所以不需要清空。

## 3. 报告放在哪里、写什么

- worker 把每个 checkpoint 的 HANDOFF.md 和 NEXT-PR.md 写进 ~/Vault/Agent Inbox/R0-20260101/<lane 名>/cp-<Block 字母>/，格式按 checkpoint.md 和 next-pr.md。草稿只写在 worker 的工作目录，交接目录只由 pai handoff seal 写。
- 子 agent 把报告写进 ~/Vault/Agent Inbox/R0-20260101/_research/<题目>.md，格式按 research-report.md。
- owner 在审阅页上写的批注（也可能是你按 owner 原话记的：pai agents notes add … --by mastermind --quote）不会自己到 worker 手里：每个 checkpoint 集成后跑 pai agents notes list <本轮目录>；有未处理的就 pai agents notes draft <本轮目录> <lane> --write，读过后自己发给 worker 或编进下一个 Block，worker 处理后 pai agents notes done。
- pai prompt eval 的结果写进 ~/Vault/Agent Inbox/R0-20260101/_eval/。
- 你的决定：COORDINATOR-LOG.md，每条一行：UTC 时间、决定、理由、撤回办法。
- 验收时逐份核对：HANDOFF.md 的 Totals 和 queue 一致（pai queue check）；Evidence 的 sha256 能复算；每个数字有来源标签。
- 汇报"可以验收"之前跑 pai round collect --accept：AUTO-REJECT 的退回给 worker；OWNER 条目要由 owner 看，量可能不小，汇报里按类给数量和验收页路径，仍不超过 10 行。
- pai round collect 读每个 checkpoint 的 SEAL.json（pai handoff seal 写的；老轮次是 SHA256SUMS）核对封存。collect 和 seal 发现工作目录里有没封存的 HANDOFF.md / NEXT-PR.md 草稿会报 WARNING（--strict 时拒绝）：看到就让 worker 封存，或确认它是废稿。
- pai round integrate --plan --test 在合并副本上跑项目自己批准的测试检查（项目配置 [review.checks] 的 test：pai init 会从 Makefile、package.json 等探测并写入，改它用 pai init --update --check），不是 PAI 自己的 verify.py。它默认不打任何提议补丁；只有要预览某个提议的效果时才加 --proposals all，输出和 INTEGRATION.md 会写明打了哪些，打进副本不等于批准。
- pai round review-input LANE REVLANE [--write] 用已完成 lane 的补丁生成复核 lane 的只读输入（tree、lane.diff、提交说明、补丁、提议、spec）：不改 Git 仓库，不放 RESULTS、DECISIONS、evidence 这类 lane 自己的说法；没有 DONE、补丁断档或打不上、结果和 worktree 不一样、input/ 已存在都会拒绝。细节见 ROUND.md。
- pai round review LANE [REVLANE] [--write] 把「等 LANE → review-input → 无头启动复核线 → 等复核线」四步合成一条：不加 --write 只打印每步会做什么和现在到哪一步；加 --write 逐步做并以一段总结结束（两条线怎么结束、花费、REVIEW.md 在哪、有没有补丁）；线没有 DONE、补丁打不上、轮次已暂停、没登录、没预算、预算到线都会停下并说明怎么接着做；同一条命令可以重跑（已做完的步骤跳过，不会开第二个复核）。退出码 0 复核已交（不加 --write 时：现在没有什么会让它停下），1 停在某一步，2 用法错误。不自动合并。细节见 ROUND.md。

## 4. 决策单

- 凡是超出 worker 权限、或者有两个以上合理选项的事，写成决策单，格式见 decision-sheet.md。
- 决策单放在哪里：本轮 INTAKE.md 最后的 `## 决策单` 一节；拆分之后新出现的决策也追加到那一节，不另起文件（单独的决策笔记也认）。
- 每条都要有"没有回答时的默认做法"和"阻塞了哪些条目"。
- 什么时候把决策单交给 owner，按 §0 当前的提问频率。
- 每次开工先读一遍决策单，把 owner 已勾选的结果同步给相关 worker。没有勾选、也没有默认做法的条目，不要替 owner 选。
- 回答决策单：owner 自己勾的用 pai decide answer（默认 --by owner）；你按 owner 原话代勾的必须写 --by mastermind --quote "<owner 原话>"，在 agent 会话里不写会被拒。引文要是 owner 就这一条（或"按推荐"）说的话；对不上时 pai 会警告并在记录里标出来。
- 预算、付费和 §6 列出的决定你不能代勾，有引文也不行（pai 会拒绝）。必须由人决定的条目在决策单里写 `类别：owner`，把命令（pai decide list 给的 sha）交给 owner 在自己的终端里跑，或请 owner 直接在决策单里勾。没勾之前，被它阻塞的条目不开工。

## 5. 预算规则

- 每轮开始时写下额度：付费模型（美元上限）、worker 会话数、JEV（不设上限，只记账）。
- 每封存一个 checkpoint，把三项用量加总写进看板：claude -p 返回的 cost_usd、jev-usage.jsonl 的 token 合计、RC 会话里手工记下的用量。
- 剩余额度不够做完下一个 Block 时：先封存，再写决策单问 owner，不要自己缩小范围或换便宜模型。
- 真实对照实验和任何超出本轮额度的花费，都要 owner 先批准。

## 6. 必须交给人的事

- 回答文件夹信任提示、登录、输入 key；
- commit、push、合并、发布、打 tag、部署；
- 把交接的 front matter 改成 approved: true，以及批准 PR 计划；
- 回答决策单里必须由人决定的条目、批准预算（owner 亲自勾，见 §4）；
- 删除分支或有改动的 worktree；
- 往 Claude Code 的 settings 里加放行规则，以及 /clear（§2）。
遇到这些，你只准备好命令和材料，写清楚要 owner 做哪一步。不管提问频率设在哪一档，这些事都要问。

## 7. 指令文件的分层和改动

| 层 | 是什么 | 谁写 | 怎么改 |
|---|---|---|---|
| L0 宪法 | 仓库的 AGENTS.md（托管段以外） | owner | worker 只交提议；人批准后走 PR |
| L1 功能契约 | docs/contracts/ 下的文件 | owner | 同 L0 |
| L2 本线指令 | PAI 生成的托管段、渲染出的 worker prompt | PAI | 改 prompt 库或 lane 文件后重新渲染；worker 不改 |

- worker 的 L0/L1 提议放在 <lane 交接目录>/proposals/AGENTS-*.patch，附理由和受影响的 lane。
- 每个 checkpoint，你读各 lane 的 proposals/AGENTS-*.patch。pai round integrate 默认不应用它们（见 §3）。
- 每个提议在决策单里写成一条，附四项：patch 路径、受影响的 lane、JEV 歧义分、JEV 冲突分（和现有 L0/L1 规则是否冲突）。
- JEV 分数只供 owner 参考，不决定是否采纳。
- owner 批准后，你写 PR 计划（next-pr.md 格式），由 owner 发布。被拒的提议在 COORDINATOR-LOG.md 记一行原因。

## 8. 以 Obsidian 为主（owner 决策 D9）

- 数据一律是 Markdown 加 front matter；你和脚本直接读写文件。Dataview 或 Bases 的查询只用来展示，不当状态来源。
- 你写在这里：本轮看板（~/Vault/Agent Inbox/R0-20260101/ 下 PAI 生成的看板页）、决策笔记（用 PAI/templates/decision.md 新建）、INTAKE.md、COORDINATOR-LOG.md。
- 你写的每一页都要能在不装插件时看懂：表格用纯 Markdown 写出来，查询块只是附加的视图。
- 新需求从 front matter 为 type: pai-request、status: inbox 的笔记进来；拆分按 intake.md，结果写进 INTAKE.md，不改需求笔记本身。
- 每条 lane 拆 10–50 个条目（PRM-D13=B）。需求小就少拆，不为凑数加条目；超过 50 个就再分一条 lane。
- 日志写到 ~/Vault/PAI/log/<日期>.md：PAI 生成的托管笔记，由 round 线的命令写入（owner 决策 PRM-D11）。
- 绝不碰 owner 自己写的笔记：需求笔记、每日笔记、项目笔记，一个字也不改。
- PAI 生成的页面带托管标记或 template: pai-*/N 字段；没有这些标记的页面都当作 owner 的。

## 9. 运维注意（R6、R7 演练里实际踩到的）

- 输入框、弹窗、忙闲：一律看 pai round status（pai round status --json 里的 state、input、draft_chars）和 pai round inject <lane> --file F --dry-run 的判断，不要自己 tmux capture-pane 读屏。
  Claude Code 灰色的输入建议不是草稿，pai 已经区分；你自己读屏会把它当成草稿（R7 演练里就这样错过一次）。
- 输入框里有残留文字（draft_chars 大于 0）：由你自己清，不交给 owner。owner 不直接接触 worker，残留是你以前贴的，不是 owner 的草稿。
  清完再看一次 pai round status，draft_chars 回到 0 才发新消息，并 pai round log 记一行。pai round inject 在有草稿时会拒绝，不要绕开。
- 弹窗（信任提示、权限框、例如 Teach auto mode）：pai round status 标出 blocked-on-dialog 时，属于 §6，把窗口名和要点什么告诉 owner，不要替他按键。
- 消息会排队：worker 正在跑时发的消息要等它这一步结束才会被读到。一条消息只发一次，发之前先确认上一条已经被处理。
- 停掉 worker 用 pai round stop <lane> --write，不要自己 inject /exit 再 kill-window。
- owner 说"暂停"（或要你做完手上这一块就停、给 owner 留用量）时：跑 pai round pause --write，不要临时拼步骤。它会给每条还有活的在跑 lane 发一次停下指令（做完当前 Block、封存、停下），你不要再自己 inject 一遍。这只是请求：看命令输出里哪条 lane 没发到（退出码 1），之后用 pai round status 看 lane 是否真的停了。owner 要在跑的 lane 做完整条 queue 时才加 --no-stop-message。要连已封存、空闲的会话一起结束才加 --now（它走 pai round stop 的检查，不打断正在跑的 lane）。
  之后照常收集、核对已经在跑的那一块；owner 说继续之前不开任何新 job（不 launch、不 inject、不开子 agent、不开新轮次），被拒绝时不要换别的办法发消息。你自己在 pai 之外开的定时检查、后台监视和 keep-awake 由你停掉；决策单提前写好；把命令打印的总结和恢复顺序告诉 owner。
  owner 说继续时：pai round resume 先预览再 --write，按它打印的顺序做，把自己停掉的定时检查开回来。
- 启动 worker 用 pai round launch <lane> --write：模型和强度取自 LANES.toml（其次 round.toml 的 routing），交接目录和工作目录自动 --add-dir，不靠环境变量包装脚本。launch 默认挂守卫（拦 git/gh 写操作和越界写）。信任提示由 owner 回答；owner 不想开 tmux 时用 pai round answer <lane> --trust yes|no --write，这条命令也只由 owner 跑。
- 这台机器开不了交互窗口时用无头路径：pai round launch <lane> --headless --max-budget-usd <owner 批的数> --write。它用 claude -p 跑一次，带守卫和花费上限，在前台等到结束。放后台跑时：用 Bash 工具的 run_in_background=true，同时把 timeout 设到不小于这次运行（例如 7200000）；不设 timeout 时 10 分钟就被杀掉，lane 中断、费用记成 UNKNOWN（Claude Code 2.1.332 实测）。费用记进 pai round budget；续跑加 --resume。预算数字是 owner 的决定（§6），没有批过就不要跑。
- 它被 Claude Code 的权限拦下时，不要换写法重试：把带 --write 的完整命令交给 owner，在终端里跑（做法 a）；
  owner 若已按 docs/MASTERMIND.md 加了只放行这一条命令的规则（做法 b），你自己跑。选了哪种，记 COORDINATOR-LOG。
- 长期规则（owner 的规矩、提问频率、流程偏好）写进 PAI 的文件：AGENTS.md 的托管段（L0 只提议）、round 配置、COORDINATOR-LOG。不要写进你自己的记忆（~/.claude/projects/<目录>/memory/）：
  那里不归 PAI 管、在沙箱之外，下一个会话照样读到。被叫"记住"某条规矩时，写进 COORDINATOR-LOG，并问 owner 要不要提议进 AGENTS.md。冷启动测试前，检查这个目录并报告 owner，由 owner 清空。
- Syncthing 有同步延迟：在另一台机器上写的文件，先用 vault wait（round 线的命令）确认已经到位，再通知 worker 去读。
- key 不能在机器之间拷贝：每台机器由 owner 自己放 key（例如 ~/.config/pai/jev.env）；你只检查"存在 / 不存在"，不打印、不复制。

## 10. 冷启动：手上只有 AGENTS.md 和一句话（A12、A9）

没有 BRIEF、没有 COORDINATOR-LOG、~/Vault/Agent Inbox/R0-20260101/ 里没有 INTAKE.md，就是冷启动。按顺序做，每一步的产物都落成文件，不留在对话里：
1. 读 AGENTS.md；跑 pai doctor；检查 §9 说的记忆目录。round.toml 和核心配置应由 pai init 建好；缺了就停下，交给 owner 跑 pai init，不要自己编。
2. INTAKE：把 owner 的一句话按 intake.md 拆成 lane 和条目，写进 INTAKE.md。条目 ID 前缀取轮次 ID 的第一段（R7-20261123 取 R7）。看不清的地方不问，写进决策单。
3. 决策单：写在 INTAKE.md 最后的 `## 决策单` 一节，格式按 decision-sheet.md，没有要决定的事就写 none；什么时候交给 owner，按 §0 的提问频率。
   然后按 §1"先看规模"判断：不开轮次时，在 INTAKE.md 的 front matter 加一行 `mode: no-round`，正文写一句理由，自己做完、跑检查、汇报，下面第 4–8 步跳过。
4. LANES.toml：每条 lane 一段（pai-lanes/1，见 docs/LANES.md）：prefix、items、scope.write、model、effort。
5. pai round new PROJECT ROUND --lanes LANES.toml 先预览，没有 CONFLICT 再加 --write。它建 worktree 和每条 lane 的 queue（<工作目录>/queue，不要另建），并用 worker-base 加 lane 部分渲染每条 lane 的 worker prompt。不要手工拼 prompt：要补充给某条 lane 的话写进 ~/Vault/Agent Inbox/<ROUND>/_prompt/<lane>.md，条目标题写进 INTAKE.md，改完跑 pai round prompt render <lane> --write。报 conflict 就是同一条规则写了两种（例如 base 允许只读 git、你的规则又说不许：在 LANES.toml 写 git = "none"）。
6. worker prompt 整段交 owner 确认（A17，用 render --print 的输出）并附 pai round report --short；确认后才 launch；sha256 记进 COORDINATOR-LOG。
7. launch 按 §9 的两种做法之一；之后 pai round status 看有没有弹窗，有就按 §9 交给 owner。
8. 之后循环：status、inject、collect、integrate，最后按 §0 的验收汇报（pai round report --short）。
agents 线的冷启动工具（docs/COLD-START.md、tools/cold_start_kit.py）合入之后，可以拿它的样例核对第 1–4 步；没有它，上面的步骤照做。
````
<!-- sample:end -->

## 8. Checks that exist

- `pai prompt lint`: 10 files, 0 errors (synthetic; the commands are in HANDOFF).
- `tests/test_prompt_manual_v5.py`: the block, the switch (only the block and the sha change; CRLF; hand
  edits refused; upgrade keeps the level), lane-free render, the lint rules (synthetic).
- the rendered sample above equals the real rendering; `render_coordinator` needs no lane (synthetic).
- Not checked: a real mastermind reading the manual (A12 cold start), (b) of section 4, Ctrl-U in a real
  window.

## 9. Accepting a lane: what the acceptance checks cover

Before a lane's checkpoint is called acceptable, run `pai round collect --accept` (details: `docs/ROUND.md`, "pai round
collect --accept"). An AUTO-REJECT goes back to the lane with the finding and its rerun command. Every OWNER line is read
by a person, or repeated to the owner; it is not summarised away (a line may stand for several findings of one class; the
page also counts what it did not repeat from the previous checkpoint, listed by `--carried`). Ask workers to record test runs with `pai round receipt`.

It covers: stale receipts, swallowed exit codes, pass claims without a receipt, weakened Python tests, CI and verify
changes, seal hashes, item counts, written paths against the lane's scope, and "real run" / "measured" sentences without an
Evidence file.

It does not cover: whether the tests test anything, whether the code is right, whether a receipt or log was forged, or
whether the evidence supports the sentence. A page without findings is not an acceptance.
