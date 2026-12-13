# mastermind 手册

[English](MASTERMIND.md) | 简体中文

`pai/prompts/COORDINATOR.md` 是负责拆分工作、派给 worker、向 owner 汇报的那个会话的手册。v5 来自第一次真 agent 演练（R7 修复计划，工作包 W2）：一个没有记忆的 mastermind 照着 v4 跑到底，暴露出手册和实际使用之间的差距。本页说明改了什么、为什么，其他线依赖什么，以及 owner 要做的两个选择（被问的频率；worker 怎么启动）。手册本身保持简短，原因都写在这里。

证据标签：*real run* = owner 2026-11-23 的演练（v0.5.0 发布包，没有记忆的 mastermind；编号 A/F 是 owner 批注清单"PAI 1.0.0 待办"里的）；*synthetic* = `tests/test_prompt_manual_v5.py` 里的单元测试（临时目录，没有 agent）。v5 还没有用真 agent 跑过：W1 和 W2 两条线合入后，由 mastermind 重跑冷启动（A12）。

## 1. 改了什么，为什么

| 编号 | v4 | v5 | 原因 |
|---|---|---|---|
| A17, A4 | owner 要做决定，还会看到 worker 层面的细节 | owner 是老板，只审两样：开头的 prompt（发出之前看整段原文）和最后的成果（做完没有？能不能验收？owner 要做哪一步？）。给 worker 的例行消息由 mastermind 自己发，事后记日志。给 owner 的汇报只在固定的时间点（确认 prompt、每个 checkpoint 集成之后、遇到 §6 的事、收尾），每次不超过 10 行 | real run：owner 被 worker 层面的信息淹没 |
| A14 | 没有这个设置 | 手册里有一个 `pai-ask` 托管段，分三档；`pai prompt ask` 切换（第 3 节） | owner 想把提问调少或调多，一轮进行到一半也要能改 |
| A15 | worker-base："把要 owner 决定的事写进 Decisions for the owner" | worker 无人值守：从不问 owner；问题写进交接，先交给 mastermind；mastermind 能处理的自己处理，只把手册 §6 列出的事（或它处理不了的事）上报 | real run：两条线都在等一个 mastermind 本可以给出的答复 |
| A16, F20 | "看一眼输入框" | 草稿、弹窗、忙闲：看 `pai round status`（`--json` 的 `state`、`input`、`draft_chars`）和 `pai round inject --dry-run` 的判断，不要读屏。灰色的输入建议不是草稿。真有残留由 mastermind 清，不交给 owner | real run：mastermind 读屏，把 Claude 灰色的输入建议当成 owner 的草稿，还拿去问 owner |
| F24 | 没有提到 | 长期规则写进 PAI 的文件（AGENTS.md 托管段、round 配置、COORDINATOR-LOG），绝不写进 agent 自己的记忆（`~/.claude/projects/<目录>/memory/`）；冷启动测试前检查那个目录 | real run：mastermind 把 owner 的规矩写进 Claude Code 的项目记忆，在 PAI 之外也在沙箱之外；同一目录重跑会读到 |
| F30 | "mastermind 执行 /clear" | `/clear` 由人来打。收尾后写好 BRIEF，请 owner `/clear` 或直接结束会话 | real run：mastermind 发不了斜杠命令 |
| F18, P-D3=C | 默认 mastermind 总能 `pai round launch` | 两种做法，由 owner 选（第 4 节） | real run：auto mode 拦下了 `pai round launch`，连不加 `--write` 的也拦 |
| F22 | 没说 | worker-base：草稿只写在工作目录；交接目录只由 `pai handoff seal` 写（外加 worker 自己的 NOTES-FOR-* 和 proposals/） | real run：一条线把没封存的 `cp-A` 写进 vault，`seal` 拒绝了 |
| F12 | `pai prompt render COORDINATOR` 要求 `--lane` | `kind=coordinator` 的渲染不要 lane；默认输出 `COORDINATOR-<round>.md` | real run |
| lint | 必备部分和几句必须有的话 | 另加：`pai-ask` 段（只有一个、档位已知、文字是标准文字）、coordinator 的 v5 句子、worker 不得写问 owner、worker 保留草稿规则 | 防止 v5 被后来的修改改回去 |

Block B（手册 version 6，worker-base 4，checkpoint 5，restart 2）新增：

| 编号 | 改动 | 原因 |
|---|---|---|
| A12, A9 | 手册 §10：冷启动，从 AGENTS.md 和 owner 的一句话出发，一步步：INTAKE、决策单、LANES.toml、`pai round new`、worker prompt 整段交 owner、launch | 演练里给了 mastermind 一整套材料；测试的目标是"什么都没有" |
| F25, F27 | collect 和 close 读 `SEAL.json`；`integrate --test` 跑项目自己批准的测试检查 | 手册写的是旧的检查 |
| F17, F10, F5 | launch：模型和强度取自 LANES.toml，交接目录和工作目录自动 `--add-dir`，守卫（守卫和 `pai round answer`，A5，在 rules 线合入前标"即将有"） | |
| F14 | 按 owner 的话代答决策单：`pai decide answer --by mastermind --quote "<原话>"` | 记录是谁决定的 |
| F22, F25, F26 | checkpoint.md：草稿放在工作目录的草稿夹，`pai handoff seal` 写 checkpoint 目录和 `SEAL.json`，NEXT-PR 用 `pai round prplan` 读得了的形状；restart.md 重复草稿规则 | R7 演练 |
| F24, F28, F5 | worker-base：规则不写进 agent 记忆，JEV 只记账，守卫拦下不得绕开 | |
| init 线 | `promptlib.render_coordinator(values, level=None)` 返回填好的手册（不要 lane）；`pai init` 把它交给 `mastermind_local.install` | 只有一条渲染路径 |

手册里还有（来自 rules 线的 NOTES-FOR-man）：lane 的模型写在 `LANES.toml` 或 `round.toml`，不靠环境变量包装脚本（F17）；`pai round stop LANE` 取代 `inject /exit` 加 `kill-window`（F29）；`pai decide answer --by` 区分 owner 自己的答复和 mastermind 按 owner 的话代答的（F14，inbox 线，随它们的 Block C 合入）。

Version 7（NIGHT-20261130，来自第一次冷启动 A12；worker-base 5，decision-sheet 3）新增：

| 条目 | 改动 | 原因（冷启动发现） |
|---|---|---|
| P4 | 装好的手册用 `<ROUND>`，开头解释；`pai round new` 之后不用重装 | 手册每个路径里都是 "(no round yet ...)" |
| P1、P2、P3 | `pai round new` 渲染每条 lane 的 prompt 并建 queue；补充内容写 `_prompt/<lane>.md`；`pai round prompt render` | prompt 靠手工拼，拼出来自相矛盾 |
| P6 | `integrate` 默认不打提议，要打须 `--proposals all` | 没批准的补丁进了第一次集成 |
| P8 | 预算和 §6 的决策只有 owner 能勾（`类别：owner`） | mastermind 用一句无关的话代勾了预算 |
| P11 | `pai round launch --headless --max-budget-usd N`；启动那一条不再把守卫和 `pai round answer` 写成"即将有" | 无头运行没有守卫，费用未知 |
| P12 | 汇报用 `pai round report --short`；开局 prompt 用 `render --print` 整段贴 | 收尾远超 10 行，prompt 只给了路径 |
| F22 | seal 和 collect 报告没封存的草稿（`--strict` 拒绝） | |

Version 12（A18 后续，2026-12-02）：§9：`pai round pause --write` 现在会给每条正在干活的 lane 发“做完当前 Block 就停”的请求，mastermind 不再自己发；它要看哪条 lane 没收到，并用 `pai round status` 确认 lane 是否停下。`worker-base` 版本 6 在“不要提前停”下加了对应的例外。没有用真 agent 试过。

Version 11（批注 A18，2026-12-02）：§9：owner 说暂停时用 `pai round pause --write`，不临时拼步骤；owner 说继续之前不开新 job；自己在 PAI 之外开的东西由 mastermind 停掉；继续时用 `pai round resume`（[ROUND.zh-CN.md](ROUND.zh-CN.md#pai-round-pausepai-round-resume)）。没有用真 agent 试过。

Version 10（来自 2026-12-01 的 A12 重跑）：放到后台的无头运行要设比运行更长的超时。

Version 9（checkpoint 7；配合 gates 线）：checkpoint 带测试回执（`pai round receipt`），mastermind 汇报"可以验收"前跑 `pai round collect --accept`。

Version 8（NIGHT-20261201，来自基准 B3、B4；intake 4，checkpoint 6）新增：

| 条目 | 改动 | 原因 |
|---|---|---|
| B3、B4 规模 | §1 "先看规模"：小任务默认不开轮次（INTAKE 写 `mode: no-round`）；要开轮次默认一条 lane；共享文件只归一条 lane 或声明 `append_only` | 小任务上轮次约 3 倍费用（B3，M3 对单会话）、约 5 倍（B4 L2），结果没有更好；阈值（5 个条目）是经验线，没有实测 |
| B4 H2 | 决策单就是 INTAKE.md 的 `## 决策单` 一节：手册、intake.md、`tools/cold_start_kit.py` 一致 | 模板写在 INTAKE 里，kit 却要单独的文件 |
| B3 F-b3-2、F-b3-3 | checkpoint.md 要 `cumulative.patch`；`pai round integrate` 对声明过的 append-only 文件保留两边的行 | 封存没盖住被集成的代码；注册表行冲突 |
| A7 | §3：mastermind 列出、起草、关掉审阅批注（`pai agents notes`） | 页面上写的批注到不了任何人手里 |
| F23 | 决策笔记从 `PAI/templates/` 新建 | 模板挪到了 `PAI/` 下面 |

基准跑的是 7332a19、Sonnet、小的合成任务；版本 8 本身没有用真 agent 跑过。

## 2. 和其他线的约定

- **agents 线**把 `COORDINATOR.md` 装进主 clone 的 `CLAUDE.local.md`（P-D4 = A）。所以手册不能依赖 lane 信息：变量只有 `PROJECT`、`RUN_ID`、`VAULT`，有测试守着。`pai prompt render COORDINATOR`（不带 `--lane`）产生要安装的文字；同一份渲染文字交给 `mastermind_local.install` 和 `status`。`pai prompt ask --write` 之后，重新渲染并重新安装；渲染出的手册在 `pai-ask` 段里带着当前档位。
- **rules 线**在 `pai round new` 里填 worker-base 的 `LANE`、`WORKTREE`、`BRANCH`、`WORK_DIR`、`REPO_URL`（F9）。名字不变。
- **inbox 线**：交接的节名 `Decisions for the owner` **不改**。解析器（`pai/handoff.py`）、契约（`handoff-v2.json`）、`pai prompt eval`、模板和已发布的 `docs/HANDOFF-V2.md` 都写死了它；改名是跨线改动，解析器要两个名字都认，只换来一点外观上的好处。取而代之，worker-base 和 checkpoint.md 写明：名字不变，第一个读的人是 mastermind。作为权限内的决定记录（按推荐）；owner 如果想改名（例如 `Decisions to escalate`），解析器必须新旧两个名字都认。

## 3. 提问频率（A14）

手册里有一个内层托管段：

```text
<!-- pai-ask begin level=human-only -->
**提问频率：只问必须由人做的事（默认）**
- …
<!-- pai-ask end -->
```

| 档位 | mastermind 向 owner 提问的范围 |
|---|---|
| `human-only`（默认） | 只问手册 §6 的清单（信任提示、密钥、commit/push/合并/发布、批准、预算、删除、settings）；其他决定按决策单的推荐做法，记日志 |
| `batch` | §6 的事马上问；其余攒成一张决策单，在固定的汇报时间点一起交 |
| `every` | 每个决定都问，一次一件，先问再做 |

```text
pai prompt ask --dest <vault>/PAI/prompts                       # 查看
pai prompt ask --dest <vault>/PAI/prompts --level batch         # 预览
pai prompt ask --dest <vault>/PAI/prompts --level batch --write # 应用
```

只有两条 `pai-ask` 标记行之间的字节会变，`pai-prompts` 开头标记里的 `sha256=` 会重算，所以 `pai prompt lint` 不会把它当成手改。命令会为正在跑的 mastermind 打印一条短消息；`--message-out F` 同时存到文件。owner（或按 owner 的话行事的 mastermind）把这条消息贴进正在跑的会话，再重新渲染并重新安装手册，让新会话读到同一档。库里的文字更新时，`pai prompt init` 会保留项目选的档。每一档的文字在 `pai/promptlib.py`（`ASK_LEVELS`）里：lint 会比对，所以这一段只能切换，不能手改。

## 4. mastermind 启动不了 worker 时（F18，P-D3 = C）

Claude Code 的 auto mode 分类器可能拦下 mastermind 运行 `pai round launch`（一个 agent 启动另一个 agent 会话）。owner 选一次；mastermind 把选择记进日志。

**(a) owner 来 launch（默认）。**mastermind 准备好完整命令（`pai round launch <lane> --write`），owner 在终端里跑。不改任何设置。
- 风险：没有比现在更多的风险。代价：每次 launch 和重启 owner 都在回路里，和"owner 只审开头的 prompt 和最后的成果"相违背。

**(b) owner 自己加一条窄的放行规则。**在 owner 自己的 Claude Code settings 里，只放行这一条命令，例如 `permissions.allow: ["Bash(pai round launch:*)"]`（具体匹配语法随 Claude Code 版本而定；用 `/permissions` 确认一次）。mastermind 永远不改 settings（手册 §6）。
- 风险：任何参数都被放行，包括 `--write` 和 `--paste-prompt`，所以写错或被注入的 lane 名会启动一个真会话；被启动的 worker 以该 lane 的 `permission_mode`（示例 LANES.toml 里是 `acceptEdits`）运行，会不经询问地改它 worktree 里的文件；规则只匹配命令前缀，必须和 mastermind 的写法一致（`pai …` 还是 `python3 -B bin/pai.py …`）；auto mode 分类器仍可能询问。本页无法判断 (b) 在某个 Claude Code 版本上是否可行：这要由 mastermind 用真 agent 测。
- 推荐：头几轮用 (a)；owner 看过一轮、想让 mastermind 自己重启时再用 (b)。

这项工作没有改任何 settings。

## 5. 输入框（A16, F20）

`pai round status --json` 给每条 lane 一个 `state`（包括 `blocked-on-dialog`）、`input`（看得到输入框）和 `draft_chars`（输入了但没发的文字；Claude Code 暗色的占位和灰色的建议不算）。`pai round inject LANE --file F --dry-run` 说明现在能不能发、会发什么。手册里的规矩：看这些，不读屏；有草稿时 `inject` 会拒绝，mastermind 不绕开。owner 不往 worker 里打字，所以残留的文字是 mastermind 自己以前贴的：由 mastermind 清（在那条 lane 的窗口里按 Ctrl-U；目前没有对应的 pai 命令，见 NOTES-FOR-rules），确认 `draft_chars` 为 0，记一行日志。弹窗归 owner（§6）：mastermind 说明是哪个窗口、要按什么，自己什么都不按。

## 6. agent 的记忆（F24）

Claude Code 在 `~/.claude/projects/<把 / 换成 - 的目录>/memory/` 里为每个目录保存记忆。它在 PAI 文件和 vault 之外，没人审，同一目录里的下一个会话会读到。所以 owner 给的规矩写进 COORDINATOR-LOG（以及作为提议写进 AGENTS.md 托管段），不写进 agent 的记忆。冷启动测试之前：`ls -la ~/.claude/projects/<目录>/memory/`，请 owner 清空。

## 7. 渲染好的样例

用 `pai prompt render COORDINATOR --round R0-20260101 --var PROJECT=demo --var VAULT=~/Vault` 渲染出的手册，默认档位。测试会把这一块和真实渲染比对，所以不会过期。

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

## 8. 现有的检查

- `pai prompt lint`：10 个文件，0 错（synthetic；命令写在 HANDOFF 里）。
- `tests/test_prompt_manual_v5.py`：这一段、切换（只有这一段和 sha 变；CRLF；手改被拒；升级保留档位）、不要 lane 的渲染、lint 规则（synthetic）。
- 上面的渲染样例等于真实渲染；`render_coordinator` 不要 lane（synthetic）。
- 没检查过：真 mastermind 读这份手册（A12 冷启动）、第 4 节的 (b)、真窗口里的 Ctrl-U。

## 9. 验收一条 lane：验收检查管什么

说某条 lane 的 checkpoint 可以验收之前，跑 `pai round collect --accept`（细节见 `docs/ROUND.zh-CN.md` 的 "pai round collect --accept"）。AUTO-REJECT 带着结果和重跑命令退回给 lane。每一条 OWNER 都要有人看，或原样转给 owner，不能总结掉（一行可能代表同一类的多条；和上一个 checkpoint 相同而没重复列出的，页面会给条数，`--carried` 列出）。让 worker 用 `pai round receipt` 记录测试运行。

管：过期收据、吞掉的退出码、没有收据的通过说法、被削弱的 Python 测试、CI 和 verify 改动、封存哈希、条目计数、写入路径对照 lane 的 scope、没有指向 Evidence 文件的 "real run" / "measured" 句子。

不管：测试是否真的在测东西、代码对不对、收据或日志是否伪造、证据是否支持那句话。页面上没有结果不等于验收通过。
