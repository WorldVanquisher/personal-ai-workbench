# LANES.toml：一轮的各条 lane（`pai-lanes/1`）

[English](LANES.md) | 简体中文

一轮的各条 lane 只在 `LANES.toml` 里定义一次，由拆分工作的人来写（day 0 的 mastermind）。`pai round new` 把每条 lane 的定义
复制进 ROUND.json，并生成这条 lane 的 **L2**：只对这一轮、这一条 lane 有效的指令，放在 lane worktree 里一个被 git 排除的文件中
（L0–L3 见 [AGENTS-LAYERS.zh-CN.md](AGENTS-LAYERS.zh-CN.md)）。

放在哪里：`<vault>/Agent Inbox/<ROUND>/LANES.toml`。`pai round new` 在它存在时从这里读取，也可以用
`--lanes PATH` 指定。worker 只读不改：要改动就写成提议（`<handoff_dir>/proposals/LANES.toml.patch`）。

## 示例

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

## 各个 key

| Key | 位置 | 必填 | 含义 |
| --- | --- | --- | --- |
| `format` | 顶层 | 是 | `"pai-lanes/1"` |
| `round` | 顶层 | 是 | 这一轮的 id；必须等于 `pai round new` 的 ROUND |
| `[defaults]` | 顶层 | 否 | 任何 lane 的 key；合并进每条 lane（`scope` 这样的表合并一层） |
| `prefix` | lane | 是 | 条目 ID 的前缀，各 lane 之间不能重复：用短横线分隔的若干段，由大写字母和数字组成（`R7-RUL`） |
| `goal` | lane | 是 | 一行：这条 lane 要交付什么 |
| `items` | lane | 是 | `"PREFIX-001..PREFIX-020"`（前缀相同、位数相同），或者完整 ID 的列表 |
| `scope.write` | lane | 是* | 这条 lane 可以改动的、相对仓库根目录的文件或文件夹（*或者填 `scope.append_only`） |
| `scope.append_only` | lane | 否 | 热点文件，这条 lane 只能加自己的行（注册项、allowlist） |
| `scope.read` | lane | 否 | 值得读的参考路径 |
| `checks` | lane | 否 | `[["name", "command"], ...]`，每个 checkpoint 之前都要运行 |
| `contracts` | lane | 否 | 这条 lane 的 L1 契约文件；为空 = 从仓库的 `AGENTS-SPLIT.json` 推出 |
| `agent` | lane | 否 | `claude`（默认）或 `codex` |
| `git` | lane | 否 | `read-only`（默认：worker prompt 允许只读 git）或 `none`（prompt 写明任何 git、gh 都不运行） |
| `permission_mode`, `model`, `effort` | lane | 否 | 给 `pai round launch` 用 |
| `decisions_worker` | lane | 否 | implementation、testing、design 三类里，worker 可以自己决定哪几类；其余归 owner |
| `add_dirs` | lane | 否 | worktree 之外、agent 可以使用的文件夹；`{handoff_dir}`、`{work_dir}`、`{worktree}`、`{state_dir}`、`{vault}` 会被填入实际路径。默认只有交接目录和工作目录：lane 读不到本轮的 INTAKE.md、DECISIONS.md、别的 lane 的交接，也读不到 prompt 库里的格式文件（`checkpoint.md`、`next-pr.md`、`decision-sheet.md`），需要的话在这里加上 `{state_dir}` 和 `{vault}/PAI/prompts`（守卫仍然拦截 lane 自己文件夹以外的写入；a12 F2）。round.toml 里 `[run] add_round_docs = true` 会给每条 lane 加上状态目录和 prompt 库（[ROUND.md](ROUND.md)） |
| `review` | lane | 否 | `true` 会多建一条名为 `<lane>rev` 的复核线（默认 `false`；不写它的文件行为和以前完全一样），见下面的“复核线” |
| `review_template` | lane | 否 | 配合 `review = true`：复核线自己的任务书文件路径（相对 LANES.toml 所在文件夹）；默认用内置的 `review-lane.md` |
| `overrides` | lane | 否 | owner 为这一轮定的临时规则，在 L2 里排在最后 |

`pai round new` 会拒绝这个文件，并一次列出所有问题，情形包括：某个 scope 路径是绝对路径、含有 `..` 或反斜杠、指向 `.git`，或带有
`{placeholder}`；`items` 不是这条 lane 前缀的完整 ID；两条 lane 共用同一个前缀；出现未知的 key（`scope.wirte` 这样的拼写错误是错误，不会被忽略）；
`agent` 不是 claude 或 codex。

### 写范围重叠（警告）

两条 lane 可能写同一个文件时，`pai round new` 不拒绝，只给警告：预览里每一对条目打印一行 `warning     lanes: ...`，`--json`
在 `lane_warnings` 里列出同样的文字，退出码不变；`--write` 也打印这些行，并照常创建轮次。

会报：两条 lane 的 `scope.write` 里有同一路径，或一条的 `scope.write` 和另一条的 `scope.append_only` 里有同一路径；同一路径只是
写法不同（`./`、重复斜杠）或只差大小写（在 Windows 和 macOS 上是同一个文件）；一条 lane 的文件夹包含另一条 lane 的路径。不报：两条
lane 里都是 `append_only` 的条目，以及 `scope.read`。文件里的所有 lane 都参与比较，`--lane` 没选的也算。路径按文字比较：不展开
`*`、`?`、`[`，也不跟随符号链接。所以只由通配符造成的重叠**不报**（一条 lane 写 `swarm/*.py`，另一条写
`swarm/round.py`）：没有警告不等于两条 lane 不会撞，验收检查仍把匹配这种通配符的文件算在那条 lane 的范围内。

## 复核线（`review = true`）

```toml
[lanes.alpha]
prefix = "R9-ALP"
goal = "..."
items = "R9-ALP-001..R9-ALP-005"
scope.write = ["src/alpha/"]
review = true                       # 多建一条 lane：alpharev
# review_template = "my-review.md"  # 可选：自己的任务书，代替内置的
```

`pai round new` 读到这个文件后，在 `alpha` 后面多加一条普通的 lane `alpharev`。它和其他 lane 一样被创建、显示、计数：有自己的
worktree、分支 `worker/<ROUND>/alpharev`、queue、L2、worker prompt 和交接目录；`pai round status` 和 `web`
都把它当作一条普通的 lane，没有特殊判断。生成的定义：

| key | 值 |
| --- | --- |
| `prefix`、`items` | 被复核 lane 的前缀加 `-REV`（`R9-ALP-REV`），一个条目 `R9-ALP-REV-001` |
| `goal` | 对 lane `alpha` 的独立复核 |
| `scope` | `write = ["review-scratch-nothing-here/<lane>rev"]`，一个在仓库里不对应任何东西的路径：守卫拦截它 worktree 里除这个占位路径之外的所有写入，并允许写自己的交接目录和工作目录，L2 里也这样写（完全不写路径的 lane，守卫反而放开整个 worktree 的写入） |
| `agent`、`permission_mode`、`model`、`effort` | 被复核 lane 写了就照抄，没写就用默认 |
| `git` | `read-only` |

复核线的 worker prompt = 通用 worker 规则 + 任务书：内置模板 `pai/prompts/review-lane.md`（或你的 `review_template`）。内置任务书是中性的、
和具体项目无关：重做检查而不是相信报告；探测边界（空值、重复、超大、恶意输入、再跑一次）；改坏产品代码，看测试是否变红；把文档和交接里的每句话
对到代码或输出；每个 blocker 和 major 附补丁；交 `REVIEW.md` 和 `DONE`。自定义模板可以用这些占位符：`{{RUN_ID}}`、`{{LANE}}`（复核线）、
`{{REVIEWED_LANE}}`、`{{REVIEWED_ITEMS}}`、`{{REVIEWED_HANDOFF}}`、`{{REVIEW_INPUT}}`（复核线的 `input/` 文件夹，见 [ROUND.md](ROUND.md)
里的 `pai round review-input`）、`{{HANDOFF_DIR}}`、`{{WORK_DIR}}`，以及本轮通用的那些；写了别的占位符，`pai round new` 会拒绝。
用了 round prompt note（`--prompt`）时，lane 的 prompt 来自 note，不使用模板。

`pai round new` 会拒绝这个文件，并一次列出所有问题，情形包括：`review` 不是 `true` 或 `false`；文件里已经有名为 `<lane>rev` 的 lane
（改名，或者去掉 `review`）；复核线自己又写了 `review = true`（`alpha` 存在时 `alpharev` 上写它）；生成的名字不是合法的 lane 名（最长 40 个字符），
或者前缀 `<prefix>-REV` 已被别的 lane 用了；写了 `review_template` 但没有 `review = true`，或者文件不存在、读不了、是空的。
在 `[defaults]` 里写 `review = true` 会给每条 lane 都建复核线，所以文件里已有手写的 `<lane>rev` 时同样会拒绝。

预览里复核线和其他 lane 一样列出，并多一行 `review lane of alpha (...)`。`--lane NAME` 仍然只创建你点名的 lane：`--lane alpha`
**不会**带上 `alpharev`（要写 `--lane alpha --lane alpharev`）。

故意不做：`pai round new` 不启动复核线，pai 也不自动合并它的结果。`alpha` 交活后，运行 `pai round review alpha --write`（见 [ROUND.zh-CN.md](ROUND.zh-CN.md)）：
它等 `alpha`、生成输入、启动 `alpharev` 并等它做完。手工分步是：`pai round review-input alpha alpharev --write`，再 `pai round launch alpharev`。

## 它会变成什么

`pai round new` 还按 `items` 建这条 lane 的 queue（`<work_dir>/queue`，ROUND.json 的 `queue`）；没有轮次 prompt 笔记时，按这个定义渲染 worker prompt（见 [ROUND.md](ROUND.zh-CN.md) 的 *pai round prompt render*）。

ROUND.json 里每条 lane 的内容（格式 `pai-round/1`，见 [ROUND.md](ROUND.md)）：

```json
"def": { ...the lane's merged definition, without "name"... },
"def_sha256": "sha256 of the canonical JSON of def (sorted keys, no spaces, UTF-8)",
"l2": {"target": "CLAUDE.local.md", "sha256": "…", "l0_sha256": "…", "def_sha256": "…", "generated": "UTC"}
```

以及轮级别的 `"lanes_file": {"path", "sha256", "how"}`。在 L2 写出之前，`l2` 一直是 `null`。

L2 本身（`pai-lane-l2/1`）：

| lane 的 agent | worktree 里的文件（被 git 排除） | 第一部分 | 依据 |
| --- | --- | --- | --- |
| claude | `CLAUDE.local.md` | 当仓库没有 `CLAUDE.md` / `.claude/CLAUDE.md` 时是 `@AGENTS.md`（有了 CLAUDE.local.md，Claude 就不再回退去读 AGENTS.md），或者当 CLAUDE.md 读不出来时（符号链接被 checkout 成了文本） | 文档 + 真实运行（Claude Code 2.1.330） |
| codex | `AGENTS.override.md` | `AGENTS.md` 的逐字副本（override 会取代它），后面接 L2；总共最多 32 KiB，超过就拒绝 | 仅文档：**没有经过真实运行验证** |

然后是一个由模板 `pai/prompts/lane-l2.md` 生成的受管区块（标题 `## This worktree (pai): lane LANE, round
ROUND`；包括目标、lane、条目、范围——写成 `Change only files under: ...`，让 `pai plan` 能看到它——契约、检查命令、handoff 和提议放在哪里、决定权、owner 的 overrides），
位于 `<!-- pai:managed:begin pai-lane-l2/1 round=… lane=… l0=… def=… -->`
和 `<!-- pai:managed:end -->` 之间。仓库自己的规则不会被逐条复制。

文件名会在文件出现之前，先写进仓库共享的 `info/exclude`，所以 `git status` 保持为空，`git add -A` 也永远不会把它暂存；pai 写完之后会检查 `git status --porcelain -- FILE`，如果 git 仍然看得到它，就回滚。
同样的字节还保存在 worktree 之外的 `<work_dir>/L2.md`，记录保存在 `<work_dir>/L2.json`，所以 worktree 被删掉之后（`git worktree remove` 连被排除的文件也一起删），可以用 `pai round l2 LANE --write` 把 L2 找回来。

当目标文件被 git 跟踪、是符号链接、或者存在但没有 pai 标记时，pai 拒绝写入（你自己的 CLAUDE.local.md 永远不会被替换）；pai 写的文件如果被手动改过，会被替换，而改过的那份会保存为 `<work_dir>/L2.replaced-<time>.md`。

命令：`pai round new --write` 写出每条已定义 lane 的 L2（`--no-l2` 跳过），`pai round l2 LANE [--write |
--check]` 重新生成或检查其中一条，`pai round status` 显示 `l2` 列，而当某条 lane 的 L2 缺失或已过期时，`pai round launch` 会拒绝运行（见 [ROUND.md](ROUND.md)）。没有 round 时，`pai worktree init PATH --target claude-local`
会为单个 worktree 渲染同样的 L2（没有 LANES.toml：目标、范围、检查命令和已接受的规则来自它的参数）。
