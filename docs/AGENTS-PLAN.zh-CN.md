# `pai agents plan`：AGENTS.md 的拆分计划

[English](AGENTS-PLAN.md) | 简体中文

<!-- doc_check: pending pai agents -->

`pai agents plan` 读一个仓库的指令文件（`AGENTS.md`、`CLAUDE.md` 和相关文件），建议怎样按
[AGENTS-LAYERS.zh-CN.md](AGENTS-LAYERS.zh-CN.md) 的四层拆开：一份短的宪法（L0）、每个领域一份契约（L1）、
只属于某一轮的 lane 指令（L2），以及该删的行。它只**建议**：写出计划文件和草稿，从不改仓库。人看过、
改过计划，再由 owner 以提议（L3）的方式批准改动。

它不是 `pai init`（那是给项目装 PAI）。工作台的 `pai init` 最后一行会提示运行 `pai agents plan`。

## 1. 它做什么

| 步骤 | 产出 | 状态 |
| --- | --- | --- |
| detect | 每个入口文件的形态（普通文件、`@` 导入、符号链接、被检出成文本的符号链接、不存在）、行数、字节、换行符，以及按文档规则谁读什么 | 可用 |
| plan | `AGENTS-SPLIT.json`：源文件在每个标题处切成段，每段一个默认的层，理由写"按标题，待人改" | 可用 |
| check | 覆盖、sha256、去向、大小预算、lint；`--schema` 还会校验 JSON | 可用 |
| render | 去向草稿（`AGENTS.md`、`docs/contracts/*.md`、`l2/<lane>.md`）和行号映射 | 可用；`LINE-MAP.json` 是 `pai-agents-line-map/1`（`--per-line` 时逐行） |
| view | 给 Obsidian 看的计划表 | 可用；`--view PLAN OUT` 写出 `AGENTS-SPLIT.view.md`（文件或文件夹；不覆盖不是它写的页面） |
| 进度报告、过期内容、契约路径 | 删除候选（日期、轮次编号、done / 已废弃的文字）和根据仓库里的名字给出的 `paths` / `triggers` 候选，都标 `候选，待人改` | 可用；启发式，只在 1 个样本上测过 |

这里不调用任何 agent，也不调用 JEV。JEV 分（`segments[].jev`）是可选的提示，由别的工具填。

## 2. 命令

`pai agents` 的分派合并之前，直接运行模块，参数相同。

```sh
pai agents plan [REPO] [--source AGENTS.md] [--out AGENTS-SPLIT.json]
pai agents plan --check AGENTS-SPLIT.json [SOURCE] [--schema]
pai agents plan --render AGENTS-SPLIT.json SOURCE OUTDIR
pai agents plan --view AGENTS-SPLIT.json
pai agents plan --detect [REPO]
python3 -B swarm/agents_plan.py --check examples/agents-split/b1/AGENTS-SPLIT.json examples/agents-split/b1/AGENTS.source.md --schema
```

| 形式 | 状态 |
| --- | --- |
| `--check PLAN --rendered DIR`：把渲染结果和源文件逐行比较（N7） | 可用 |
| `--routing PATHS`：每个改动路径归哪个契约，以及不管任何文件的契约（N15）；PATHS 是文本文件、`-` 或逗号列表 | 可用 |
| `--refs`：报告仓库里其他地方会被拆分弄断的链接和章节名；只报告，不改写；默认跳过历史目录；`--history`、`--skip DIR`（N13） | 可用 |

退出码：0 正常；1 `--check` 有错误，或者没有源文件；2 用法错误。

## 3. 计划文件

`AGENTS-SPLIT.json`，格式 `pai-agents-split`，版本 1。JSON 是状态；view 和渲染草稿随时可以重新生成。
Schema：[agents-split.schema.json](agents-split.schema.json)（JSON Schema 2020-12；`pai agents plan --check --schema`
用标准库按它校验）。

| 字段 | 必填 | 含义 |
| --- | --- | --- |
| `format`、`version` | 是 | `pai-agents-split`、1 |
| `generated_by`、`created` | 是 | `pai agents plan`、`worker:<lane>` 或 `hand`；UTC 时间 |
| `source` | 是 | 被拆文件的路径、sha256（CRLF 按 LF 算）、行数、字节数 |
| `entry.files[]` | 是 | 每个入口文件的 `form`、git 模式、导入、大小；`readers` 和 `recommendation`（例如 `create-agents-md`，CLAUDE.md 内容 `@AGENTS.md`） |
| `segments[]` | 是 | 从第 1 行到最后一行连续的行范围：`id`（S001…）、`lines`、`heading`、`sha256`、`layer`、`kind`、`dest`、`transform`、`new_text`、`reason`、`evidence`、`conflicts[]`、`jev` |
| `segments[].copies[]` | 否 | 一个标题再写进其他去向；只用于 `kind: heading`（N1） |
| `segments[].mentions_l0[]` | 否 | 契约段里读起来像宪法规则的句子，展示给 owner（N8） |
| `inserts[]` | 否 | 没有源行的新文字：契约头、契约一节的说明（N2） |
| `index` | 否 | 宪法在哪里、用什么形式列出契约：列表或表格、锚点、兜底行（N3） |
| `dests[]` | 是 | 去向文件：`layer`、`title`、`paths`（只放 glob）、`triggers`（自由文本）、`referenced_from`、`link`（N3、N6） |
| `budget` | 否 | `constitution_max_lines`（250）、`codex_max_bytes`（32768）、`exception: {reason, decision}`（N10） |
| `rendered_allowlist` | 否 | 渲染比较时额外允许的 `old` / `new` / `merged` 行（N7） |
| `decisions[]`、`outputs` | 否 | 计划依赖的决策单 ID；patch、行号映射、宪法的两种大小（N11） |

放置（`dest`、`copies[]`、`inserts[]`、`index`）：`order` 是同一去向内的排序键（可以是小数；相同时按源顺序），
不是行号。`after: S012` 把这一块放在同一去向里另一个段或插入块的紧后面（N4）。lane 文字的去向是
`@L2:<lane>`，加一个 `key`（`goal_and_scope`、`checks`、`overrides`、`notes`）；`@L2:defaults` 指本轮的
`[defaults]` 表。

## 4. 层和类别

| 层 | 去向 | 常见 kind |
| --- | --- | --- |
| `constitution` | 唯一的 `AGENTS.md`（恰好一个宪法去向） | `rule`、`heading`、`conflict` |
| `contract` | `docs/contracts/<领域>.md`，由宪法引用（`referenced_from`） | `rule`、`heading`、`conflict` |
| `lane` | `@L2:<lane>`：本轮的 lane 定义，渲染进该 lane 的 L2；从不进 git | `rule`、`environment` |
| `delete` | 不去任何地方；必须写 `reason` | `status-report`、`outdated`、`environment`、`duplicate` |

`duplicate` 指同样的文字、同样的作用范围。同一句话留在几个契约里各一份，不算重复（N9）。`environment` 是某一台
机器的路径、主机和负载说明，永远不进宪法。

`plan` 的默认值：1、2 级标题归 `constitution`，更深的标题和块标签（空行之后的一行，例如 `Review Today:`）
归 `contract` 候选。含本机路径的顶层段归 `delete` / `environment`。每个默认值都写"按标题，待人改"：由人决定。

## 5. 检查规则

| # | 规则 | 级别 |
| --- | --- | --- |
| 1 | 段从第 1 行覆盖到最后一行，不缺、不重叠、id 不重复 | 错误 |
| 2 | 每段的 sha256 和源文件那几行一致（源文件变了，计划作废） | 错误 |
| 3 | 保留的段有 `dest.file` 且列在 `dests` 里（`@L2:` 除外）；删除的段有 `reason` | 错误 |
| 4 | `edited` / `summarized` 带 `new_text`：审批的人看到的是确切文字 | 错误 |
| 5 | 恰好一个宪法去向；每个契约都有 `referenced_from` | 错误 |
| 6 | 进宪法的文字里没有本机路径（`/home/`、`/srv/`、`~/`…） | 错误 |
| 7 | 冲突有 `decision` ID（否则原样照抄） | 警告 |
| 8 | 进宪法的文字里没有轮次或条目编号（`R6-RND-080`、`round 4`） | 警告 |
| 9 | 宪法不超过 250 行、不超过 Codex 字节上限；有 `budget.exception` 时降为提示（N10） | 警告 |
| 10 | 每个去向都收到一个段、一个标题副本或一个插入块 | 警告 |
| 11 | 标题段的排序和它那一块的规则段一致（N5） | 警告 |
| 12 | `copies` 只用于 `kind: heading`（N1）；`paths` 里不许有反引号（N6：`--schema`） | 错误 |

规则 6 和 8 读的是真正落进宪法的文字：改写段的 `new_text`，不是被替换的旧行。大小报两个数（N11）：
来自源文件的行数，和带着文件头、链接、表格的渲染文件。

## 6. 渲染

`--render` 写每个去向时，先把它的各块（段、标题副本、插入块、契约索引）按 `order` 排序，再放 `after` 块。
没有 `index` 时，每个契约在宪法末尾、它的 `referenced_from` 标题下得到一行列表项，和格式的第一版一样。
`link-only` 段什么都不写；`edited` 段写它的 `new_text`。

`--check --rendered DIR` 证明没有误改文字：渲染文件里的非空行，作为多重集合，必须和源文件相同；
例外只有计划本身改的（改写文字、副本、插入块、生成的链接）和 `rendered_allowlist`。它移植自 owner 在另一个
项目里已经在用的一个标准库检查器（N7）。

## 7. JEV 提示

`segments[].jev` 存歧义分和冲突分（0–1）、语言和状态。它们只用来排序，从不拦计划或提议。两个分数相差不到
0.05 算噪声（同一请求重复几次，波动最多 0.05：reported-by-agents，FLH 实测，99 条规则，1 个样本），所以规则页
不按它重排（N14）。中文和英文规则分开显示：中文规则的分数系统性偏低。

## 8. 例子

| 例子 | 展示什么 |
| --- | --- |
| [`examples/agents-split/b1/`](../examples/agents-split/README.md) | 25 行的玩具文件：3 段宪法、1 段带本机路径的进度报告（删除）、两个契约（其中一个改写以解决规则和实践的冲突）、1 段 lane |
| PAI 自己（提议 R7-AGT-P001） | 把今天约束 PAI 工作的规则从 prompt 库、轮次 prompt 和 publish_check 收集成一份 131 行的"假如有的"`AGENTS.md`；计划留下 95 行宪法和 3 个契约，把轮次和机器说明移到 L2（`@L2:defaults`、`@L2:agents`），删掉一段进度报告和两行过期内容，并记下 5 处规则和实践、规则和规则的冲突 |

PAI 的例子是提议，不在本仓库里：owner 批准之前，PAI 没有 `AGENTS.md`。

## 9. 版本 1 的修订

格式仍是版本 1：新增的都是可选字段。唯一收紧的是 N6（`paths` 里不许有反引号）。这些行来自对一次真实
手工拆分的实测（1 个样本）。

| # | 修订 | 落在哪里 |
| --- | --- | --- |
| N1 | 一个标题复制到几个去向：`segments[].copies` | schema |
| N2 | 没有源行的文字：`inserts[]` | schema |
| N3 | 契约索引用列表或表格，带兜底行：`index`、`dests[].link` | schema |
| N4 | `order` 是排序键；`after: S###` | schema |
| N5 | 标题顺序检查 | check |
| N6 | `paths`（glob）和 `triggers`（自由文本） | schema |
| N7 | 渲染比较和 `rendered_allowlist` | schema；check |
| N8 | `mentions_l0` | schema |
| N9 | `duplicate` = 同文字、同范围 | schema、本页 |
| N10 | `budget.exception` | schema；check |
| N11 | `outputs.constitution`：源行数和渲染大小 | schema；check |
| N12 | `pai-agents-line-map/1`：按范围，`--per-line` 时逐行 | schema（`$defs.line_map`）；render |
| N13 | `--refs` 只报告、不改写 | 命令 |
| N14 | JEV 差值小于 0.05 算噪声 | 本页 |
| N15 | `--routing PATHS` | 命令 |
