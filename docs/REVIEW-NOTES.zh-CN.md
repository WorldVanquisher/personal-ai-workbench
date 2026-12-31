# 审查批注和老板视角（W7 设计）

[English](REVIEW-NOTES.md) | 简体中文

状态：设计，外加 `/rules` 页上能用的实现（R7-INB-026、R7-INB-027，后续 R7-INB-030 到 032）。写给 owner 和 mastermind；下面的数据格式就是实现现在读写的格式，是接口，不是愿望清单。

owner 真实演练笔记里的两个要求在这里汇合：

- **A7，开发者批注。** 人在审查时，可以对每一步、每份交接写批注，批注成为下一步的输入。
- **A17，owner 是老板。** owner 只想知道三件事：做完没有、能不能验收、要我做哪一步。worker 层面的细节，不问就不出现。

两者是同一个功能，在同一页上：owner 本来就在这一页上做决定（R7-D4：`pai worktree web`，`/rules`）。这里没有再加第二个要看的地方。

## 1. 开发者批注（A7）

### 1.1 批注存在哪里

一条批注就是一个 Markdown 文件，写一次，从不修改（只追加；Obsidian 能打开和搜索）：

```
<round 目录>/_notes/<lane>/<checkpoint>/<UTC 时间戳>-<n>.md        例：Agent Inbox/R7-20261123/_notes/inbox/cp-B/20261123T081500Z-1.md
<round 目录>/_notes/<lane>/USED.jsonl                              后面哪一步用了哪条批注（只追加）
```

- 文件夹以 `_` 开头，所以 `/api/round/decisions`、`pai handoff list` 和 lane 扫描不会把它当成 lane（它们只接受以字母或数字开头的名字）。
- 针对整轮的批注 `<lane>` = `_round`、`<checkpoint>` = `round`（`_notes/_round/round/…`）。它不属于任何封存交接，所以不带 `target_sha256`。
- 用 `O_EXCL` 加 fsync 写入，和 `DECISION.json` 一样：同一秒两个人写，就是两个文件。

```markdown
---
format: pai-review-note/1
round: R7-20261123
lane: inbox
checkpoint: cp-B
target: handoff              # handoff | item | proposal | round
target_ref: R7-INB-014       # 条目 id、提议 id，或者留空
target_sha256: 5e080627...   # 写批注的人当时看的那份交接的 sealed_sha256（64 位十六进制）
author: owner                # owner | mastermind（谁写的；用词和 `pai decide --by` 一致）
at: 2026-11-23T08:15:00Z
via: web                     # web | file
---

页面说 R7-INB-012 做完了，但我没找到 CSRF 是在哪里检查的。给我看测试名。
```

正文是自由的 Markdown，现在最多 4000 个字符（批注是一条请求，不是一篇文档）。

### 1.2 批注怎么变成下一步的输入

agent 从不自己去读批注。例外：lane 拿到了包含 `_notes/` 的目录时，也就是 round.toml 里设了 `[run] add_round_docs = true`，或某条 lane 的 `add_dirs` 里写了 `{state_dir}`、`{vault}` 或本轮状态目录的其他上级目录时，lane 能读 `_notes/`，所以可能在有人转给它之前就看到批注。把批注转给 worker 有两条路，都由人或 mastermind 发起：

1. **续跑消息。** `pai queue restart`（以及 mastermind 的"继续"消息）会带上一段由这条 lane 未处理的批注拼成的内容：`Review notes since cp-B (3): N1 ... N2 ...`，每条带 id（文件名）和 `target_ref`。worker 在下一份交接里逐条回答（"Decisions within authority"里每个批注 id 一行），或者说明为什么不做。这是批注发到运行中会话的唯一途径；除上面的例外，mastermind 一定先看到。
2. **下一个 Block。** 回答是"去做"的批注，变成下一个 Block 的一个条目（`pai queue add`），条目文字里写 `Source: note <id>`。这件事由 mastermind 做，不是 worker。

某一步用掉一条批注后，会往 `USED.jsonl` 追加 `{"note": "<文件名>", "in": "cp-C", "at": "<UTC>"}`。在那里有一行之前，这条批注就是"未处理"。什么都不删除、不修改，所以页面始终能显示"写了、在 cp-C 里读了、回答了"。这一行还记下批注所在的 `checkpoint`，因为两个 checkpoint 里可能有同名的批注文件（以前没有这个字段的行，对所有同名批注都算数）。

已实现（NIGHT-20261201）：`pai agents notes add ROUND LANE/CP (--text T | --file F) [--target-ref ID] [--by owner|mastermind --quote WORDS] [--expect-sha SHA] [--write]` 在终端里写同样的批注（`via: file`）。不带 `--write` 是预览，会打印已封存交接的 sha；`--write` 必须带上它。署名规则同 `pai decide answer --by`：agent 会话里只能用 `--by mastermind` 加 owner 原话，原话记在 `quote:` 行并出现在续跑草稿里（问题 R7-INB-D2 = A，按推荐）。

已实现（R7-INB-031）：`pai agents notes list ROUND [--lane L] [--all]` 列出没人用过的批注；`pai agents notes draft ROUND LANE [--write]` 打印，加 `--write` 时保存为 `_notes/<lane>/DRAFT-resume.txt` 和 `DRAFT-items.txt`：一份给 mastermind 的续跑消息，和下一个 Block 的条目行（`PREFIX-NNN. 第一行 (Source: note ID)`，编号接在这条 lane 最后一个条目之后；`pai queue add --from` 能直接读）；`pai agents notes done ROUND NOTE_ID --in cp-C` 追加 `USED.jsonl` 一行（每条批注只能标一次，第二次会被拒绝）。这里什么都不会自动发送：mastermind 读草稿，自己发。老板视角显示"N 条批注，M 条还没处理"。

撤回批注（写错了或过时了）：`pai agents notes withdraw ROUND NOTE_ID [--reason T] [--by mastermind --quote WORDS] [--write]` 往 `USED.jsonl` 追加 `{"note", "checkpoint", "in": "withdrawn", "withdrawn": true, "by", ...}`。这条批注从草稿和计数里消失；文件保持原样，`list --all` 显示为 withdrawn。要改正一条，用 `pai agents notes add ... --replaces NOTE_ID`：同一条命令写新批注（front matter 里有 `replaces:`）并撤回旧的。只能撤回未处理的批注：某一步用过的已经被读过了。谁能撤回和谁能写是同一条规矩。旧版 PAI 把撤回的批注当作"已处理"，不会当作未处理。

整轮批注：`pai agents notes add ROUND _round --text T [--write]`（不要 `--expect-sha`：没有可对的封存交接）。`pai agents notes draft ROUND _round` 用它们出草稿，条目行是 `PREFIX-NNN`，由 mastermind 分给某条 lane；lane 自己的草稿只说有几条，`pai round next` 在 stderr 写出来，老板视角计数。只能在终端里写，页面上没有它的输入框。

### 1.3 批注和 `sealed_sha256`

封存的交接是冻结的：`SEAL.json` 和 `sealed_sha256` 钉住正文，`pai handoff seal` 会再次检查。批注**从不碰**交接的文件夹。它放在旁边的 `_notes/` 里，并在 `target_sha256` 里带着交接的 `sealed_sha256`，所以一条批注明确说明了它是针对哪一份字节写的。

- 页面只在带着它显示过的 sha（`expect_sha`，和批准同样的规矩）时才写批注。如果交接在页面加载之后被替换或重新封存，写入会被拒绝，页面重新加载。
- 写在重新封存的 checkpoint 上的批注，页面上标成**旧版本**；它仍然会显示。
- 批准或拒绝交接和批注互不相干：批注不会拦住批准，批准也不会关闭批注。（待 owner 定的问题 2 问的就是要不要改。）

## 2. 老板视角（A17）

### 2.1 显示什么，隐藏什么

`/rules` 最上面的一屏。每条 lane 一行，四格：

| 格 | 含义 | 来源 |
| --- | --- | --- |
| Lane | lane 名和它的目标（一行） | `ROUND.json` 的 `def.goal` |
| 做完没有 | `done`、`working`、`waiting for you`、`no handoff yet`，以及"N / M 条" | 最近一个封存的 checkpoint：它的条目和 Totals |
| 能不能验收 | `yes` / `not yet` / `already accepted`，附一条理由 | `sealed_state`：状态、问题、批准情况 |
| 要我做什么 | 至多一句话和一个按钮，或者"不用你做什么" | 卡住这条 lane 的未决决定、未批准的交接 |

默认隐藏（每条 lane 有一个"细节"入口，通向现在已有的 worker 层面的页面）：条目 id、测试数量、hash、证据路径、diff、JEV 分数、checkpoint 内部信息、写给 mastermind 的批注。

什么可以出现的规矩：

1. 老板视角上的每一句话都必须能回答"做完没有""能不能验收"或"你的哪一步"。其他的都放到细节里。
2. 每个"你的哪一步"在同一页上都有一个按钮（批准、拒绝、回答），带着 sha，和现在一样。老板视角没有增加任何新的决定方式。
3. mastermind 和 worker 之间的例行往来（续跑消息、写给 mastermind 的批注）只记录，不显示，除非有人打开细节。

### 2.2 它怎么并进做决定的那一页（R7-D4）

`/rules` 变成：**老板视角（上）→ 待决（和现在一样）→ 细节（worker 看到的规则，和现在一样）**。待决列表不变（`/api/round/decisions`）；老板视角是建立在同一份数据之上的摘要，所以两者不会不一致：

- "要我做什么"统计 `/api/round/decisions` 里属于这条 lane 的条目。
- "能不能验收"读的是批准按钮用的同一个 `sealed_state`。
- 批注从交接那一行写（两个列表里都有），在同一个面板里，用同样的 CSRF 请求头和会话。

## 3. 数据格式和接口

只有新增的文件；lane 和决策的格式保持不变。

| 接口 | 形状 |
| --- | --- |
| `GET /api/round/boss?round=R` | `{format: "pai-round-boss", version: 1, round, lanes: [{lane, goal, state, checkpoint, items: {done, total}, accept: {state, reason}, todo: [{kind: handoff|proposal|decision|dialog, id, text, dir?, sha?, dialog?, command?}], notes: n, notes_open: n}], pending: n, round_notes_open: n}`（lane 的 `notes` 不含已撤回的） |
| `GET /api/round/notes?round=R[&dir=lane/cp]` | `{format: "pai-round-notes", version: 1, notes: [{id, lane, checkpoint, target, target_ref, target_sha256, author, at, via, current: bool, used_in: null | "cp-C" | "withdrawn", withdrawn: bool, replaces, replaced_by, text}]}` |
| `POST /api/round/note` | `{dir: "lane/cp", expect_sha, text, target?, target_ref?}` → `{state: "written", id}`；和每个 POST 一样要登录、`X-PAI-CSRF` 请求头和 Host/Origin 检查；sha 不符返回 `409`，文字为空或太长返回 `400`，checkpoint 不是封存的返回 `404` |
| `GET /api/round/ledger?round=R` | 见 3.1 |
| `swarm/review_notes.py` | `boss(round_rec, pending, rows)`、`ledger(round_rec)`、`notes(state_dir, dir=None)`、`write_note(...)`、`write_round_note(...)`、`open_notes`、`mark_used`、`withdraw`、`drafts`、`write_drafts`；只用标准库 |

`lane.state` 是推导出来的，从不存储：`done`（最后一个 checkpoint 是 `cp-final`，或者 Totals 里没有未做的）、`working`（队列里还有未做的条目，且没有未批准的交接）、`waiting for you`（有封存未批的交接，或者有未决决定卡住它）、`no handoff yet`（没有封存的 checkpoint）、`unknown`（某个文件读不出来）。

出错时的行为：缺失或读不出的文件会让这条 lane 的行显示 `unknown` 和原因；页面从不显示一个它没读到的"绿色"状态。

### 3.1 决策台账（R7-INB-030，P6）

`GET /api/round/ledger`（`pai-decision-ledger/1`）是老板视角的第二张表：本轮每个决定，附四样东西——依据（路径 + sealed sha256）、批准的版本（sha256）、谁做的决定（`owner`，或 `mastermind` 加 owner 原话；`via web`/`note`；来自 `pai decide` 的 `by` 和 DECISION.json），以及默认做法（决策单的"默认"一行；只有答案写明按默认执行时才算 `applied`）。没有新的状态：它由决策单、交接的 SEAL/DECISION.json 和提议的封存记录算出来。owner 决定 R7-INB-D2、D3、D4：A（mastermind 定，2026-11-23；待 owner 确认）。

## 4. 已经做了什么，没做什么

已做：`pai round status` 在有未处理批注的 lane 下标出数量和草稿命令，`pai round next` 在它的消息旁边也写出来；`/rules` 上方的老板视角（做完没有、能不能验收、哪些是我的事、未处理批注数），以及它下面的决策台账（3.1 节）；每份封存交接上的批注框（带 sha 检查、CSRF、登录），存成 round 目录里的纯 Markdown，交接的字节不动；批注的处理（1.2 节）；停在信任框或权限框的 lane 作为 owner 的第一件事列出，并写明要运行的命令（信任框用 `pai round answer LANE --trust yes|no --write`；其他框用 `pai round status` 给出的 `tmux attach` 那一行，pai 只回答信任框；页面不运行任何命令，也不发送任何按键）。

另外已做：撤回和替换未处理的批注、整轮批注（1.2 节），都在终端里。

没做：针对条目和提议的批注（格式允许，但页面现在只写交接批注）、批注自动附进 `pai round next` 或 `pai queue restart`（草稿由 mastermind 自己发；终端里写批注和 mastermind 途径见 1.2 的 `pai agents notes add`）、因为有未处理批注而拒绝或警告批准（R7-INB-D3 = 只警告：显示数量，不拦任何东西）、通知、修改或删除批注文件（按设计：撤回或替换），以及在页面上写整轮批注、撤回或替换。

## 5. 要 owner 定的问题（决策单格式；按推荐，待确认）

- [ ] **R7-INB-D2 谁可以写批注**：只有 owner，还是 mastermind 也可以。
  - 选项：A owner 和 mastermind 都可以（`author` 字段写明是谁）；B 只有 owner
  - 取舍：A 让 mastermind 可以记下"owner 在聊天里说了 X"，通过续跑消息传给 worker，和 `pai decide --by mastermind --quote` 同一个思路；B 保持批注纯粹，但 mastermind 没地方放 owner 在聊天里的话。
  - 推荐：A，规矩和 `--by` 一样：mastermind 写的批注要引用 owner 原话。
  - 默认：A（页面写 `author: owner`；另一条途径是 `pai agents notes add`，见 1.2）
- [ ] **R7-INB-D3 有未处理的批注时，能不能验收交接**：只警告，还是拒绝。
  - 选项：A 只警告：老板视角在验收按钮旁边显示"2 条未处理批注"；B 在每条批注都有 `USED.jsonl` 一行之前，拒绝批准
  - 取舍：B 保证 owner 的话被读过了，但一条被忘掉的批注就会卡住一轮，而 owner 自己清不掉它（只有后面的某一步能清）。
  - 推荐：A。owner 是老板；一个按了没用的按钮比一个警告更糟。
  - 默认：A
- [ ] **R7-INB-D4 老板视角放哪里**：`/rules` 的第一屏，还是单独一页。
  - 选项：A `/rules` 的最上面（一页，R7-D4 就这么说）；B 单独的 `/boss` 页，`/rules` 保持 worker 层面
  - 取舍：A 只有一个地方要看；B 完全隐藏 worker 细节，代价是多记一个链接。
  - 推荐：A，细节折叠起来。
  - 默认：A
