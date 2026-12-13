# 配置：三个文件、每个字段、每种报错

[English](CONFIG.md) | 简体中文

<!-- doc_check: pending pai init --api, pai init --where, pai round new --origin-url -->

pai 的设置放在三个文件里。`pai init` 一次把三个都写好，项目名和 vault 都相同，每个文件开头都写明另外两个在哪里（设计见源码仓库里的 `docs/INIT.md`）。之后需要你手工改的只有 **core** 配置；另外两个，跑第一轮不用改。

| 文件 | 管什么 | 谁读它 | 谁写它 |
|---|---|---|---|
| **core**（`config.toml`） | 仓库和 vault 在哪里，`pai context` 能读哪些文件，JEV key 放在哪里 | `pai context`、`pai handoff …`、`pai handoff seal`、`pai doctor PROJECT` | `pai init`；你 |
| **round**（`round.toml`） | `pai round` 怎么找到主 clone 和它的 origin，lane 的 worktree 和工作目录放在哪里，每条 lane 用哪个模型 | `pai round …` | `pai init`；你（很少） |
| **workbench**（`projects/NAME.toml`） | 默认 agent、模型和强度，remote 和基准分支，任务笔记，批准过的审查检查 | `pai run`、`status`、`pr`、`next`；`pai round integrate --test` 读其中的 `test` 检查 | `pai init`、`pai config edit` |

三个文件里的项目名相同：`[projects.NAME]`（core）、`[project.NAME]`（round）、`projects/NAME.toml`（workbench）。`pai doctor` 会检查三者是否一致。

## pai 怎么找到它们

每个文件单独决定，按顺序第一条成立的规则说了算。完整的理由见 `docs/INIT.md` 第 4 节。

| 顺序 | core | round | workbench |
|---|---|---|---|
| 1 | `--config FILE` | `--config FILE` | — |
| 2 | `$PAI_CONFIG` | `$PAI_ROUND_CONFIG`，否则 `$PAI_ROUND_HOME/round.toml` | `$PAI_WORKBENCH_HOME` |
| 3 | `$PAI_HOME/config.toml` | `$PAI_HOME/round.toml` | `$PAI_HOME/workbench` |
| 4 | 仓库 Git 配置里的 `pai.config` | 同处的 `pai.roundconfig` | 同处的 `pai.workbenchhome` |
| 5 | pai checkout 旁边的 `pai.local.toml`（没有它时用 `~/.config/pai/config.toml`）；安装成包的 pai 用 `~/.config/pai/config.toml` | `~/.config/pai/round.toml`（设了 `XDG_CONFIG_HOME` 时是 `$XDG_CONFIG_HOME/pai/round.toml`） | `~/.config/pai-workbench` |

第 3、4 行是 R7 新加的：`pai init` 把第 4 行的几个 key 写进仓库自己的 Git 配置，这个仓库的每个 worktree 都共用它，所以 lane 里的 worker 不用设任何变量，就能找到同样的文件。core 命令自己就按这几行找；运行 `pai round` 或工作台命令之前，`pai` 启动器按第 3、4 行把没设的环境变量设好。`pai init --where` 打印三个文件的路径，以及每个是由哪一行决定的。

## 错误怎么报

每个字段都有类型和规则（见下面的表）。`pai doctor PROJECT` 检查三个文件的每个字段，有任何问题就以 1 退出；所用项目里有字段写错时，每个 core 命令（`pai context`、`pai handoff …`）都拒绝运行。每个问题是一行，再加一行改法：

```
round.toml line 4: project.practice.orign_url: unknown field (did you mean origin_url?)
  fix: remove it or correct its name; known here: github, origin_url, base_branch, ...
```

| 哪里错了 | 提示（原文照屏幕上的英文） |
|---|---|
| 文件不是合法的 TOML | `not valid TOML: <parser message>`（带行号） |
| pai 不认识的名字 | `unknown field (did you mean X?)` / `unknown table (did you mean X?)` |
| 缺少必填字段 | `NAME is missing; it is required` |
| 应该是文字 | `must be a string (got an integer)`（或者 a list、a table、true/false） |
| 应该是绝对路径 | `must be an absolute path (got '…')` |
| 应该是绝对路径或以 `~/` 开头 | `must be an absolute path or start with ~/ (got '…')` |
| 应该是某个根目录下的相对路径 | `must be a path relative to its root, without '..' (got '…')` |
| 数字超出范围 | `must be between LO and HI (got N)` |
| 应该是整数 | `must be a whole number (got …)` |
| 只能是几个词之一 | `must be one of a, b, c (got '…')` |
| `[pai] format` | `must be "pai-config/1" (got '…')` |
| GitHub 仓库 | `must be "OWNER/NAME" (got '…')` |
| 分支 | `must be a branch name such as main (got '…')` |
| 模型 | `must be a model name such as sonnet or claude-sonnet-5-5 (got '…')` |
| URL 里带了密码 | `contains a password: give the URL without it (Git's credential helper keeps it)` |
| 某个字段看起来像 key | `looks like a key or password: keys never belong in a configuration file` |
| 该写值的地方写成了表 | `must be a table (got …)` |
| core 里没有项目 | `no [projects.NAME] table` |
| core 的项目名 | `project name must be 1-32 characters of a-z, 0-9, _ and -, starting with a letter or digit` |
| round 的项目没有 origin | 警告：`neither github nor origin_url: pai round new needs --github or --origin-url each time` |

这些检查只读文件本身。`pai doctor` 还会检查磁盘：仓库和 vault 存在，inbox 存在且可写，三个文件一致，mastermind 手册已经装好而且是最新的。

三个文件里都从不存放 key：`[secrets] jev` 只记 JEV key 放在哪里。`pai init --api` 用隐藏输入更换 key 或它的存放位置，从不把 key 打印出来。

## core 配置（`config.toml`）

模板：`pai/templates/init/example.config`。

### `[pai]`（可选）

| 字段 | 类型 | 默认值 | 是什么 |
|---|---|---|---|
| `format` | 文字，必须是 `pai-config/1` | `pai-config/1` | 这个文件的格式 |
| `home` | 绝对路径 | — | pai home：这个文件、round.toml、key 文件、init 记录所在的目录 |
| `round_config` | 绝对路径 | — | 这个项目的 round.toml |
| `workbench_project` | 绝对路径 | — | 这个项目的工作台文件 |

### `[secrets]`（可选）

| 字段 | 类型 | 默认值 | 是什么 |
|---|---|---|---|
| `jev` | `store`、`file`、`env`、`none` 之一 | `none` | JEV key 放在哪里：系统凭据库、pai home 里的 `jev.env`（权限 0600）、你自己的环境变量，或者哪里都不放 |

### `[projects.NAME]`（一个或多个）

NAME：1–32 个 `a-z 0-9 _ -` 字符，以字母或数字开头（`pai init` 还不用 `_`，这样同一个名字也能用在工作台上）。

| 字段 | 类型 | 默认值 | 是什么 |
|---|---|---|---|
| `name` | 文字 | 表名 | 显示名 |
| `repo` | 绝对路径，必填 | — | 主 clone |
| `vault` | 绝对路径，必填 | — | Markdown 目录（Obsidian vault，或者 pai 自己的目录） |
| `memory` | vault 里的路径，必填 | — | 记忆包；`pai init` 用 `PAI/memory` |
| `inbox` | vault 里的路径，必填，必须存在 | — | 交接和轮次放在这里；通常是 `Agent Inbox` |
| `instructions` | 仓库里的路径列表 | `["AGENTS.md"]` | `pai context` 读的指令文件 |
| `repo_docs` | 仓库里的路径列表 | `[]` | `pai context` 额外读的仓库文档 |
| `instruction_always` | 文字列表 | `[]` | 总是带上的指令小节标题 |
| `markdown_roots` | vault 里的路径列表 | `[]` | 项目笔记可以来自的 vault 目录 |
| `project_notes` | vault 里的路径列表 | `[]` | 项目笔记 |
| `proposal_files` | 文字列表 | `["knowledge-proposals.md"]` | 存放提议的记忆文件 |
| `exclude` | 文件名模式列表 | `[]` | 从不读取（密钥类文件本来就从不读取） |
| `always_include` | 文字列表 | 内置列表 | `pai context` 总是保留的小节关键词 |
| `budget_chars` | 整数，2000–200000 | 16000（`pai init`：24000） | `pai context` 输出的字数上限 |
| `max_section_chars` | 整数，100–200000 | 2500 | 单个小节最多保留的字数 |
| `required_section_chars` | 整数，0–200000 | 1500 | 给必需小节预留的字数 |

## round 配置（`round.toml`）

模板：`pai/templates/init/round.example.config`。手册：`docs/ROUND.md`。下面的字段表和代码共用一份（`pai/config.py` 的 `ROUND_FIELDS`）；哪条线给 round.toml 加字段，也要在那里加一行。

### 文件开头

| 字段 | 类型 | 默认值 | 是什么 |
|---|---|---|---|
| `vault` | 绝对路径或 `~/` 路径 | `--vault`、prompt 所在的目录，或 `$VAULT` | vault；里面必须有 `Agent Inbox` 目录 |
| `search` | 绝对路径或 `~/` 路径的列表 | `["~", "/srv"]` | `pai round` 在哪里找主 clone |
| `search_depth` | 整数，1–10 | 5 | 每个搜索目录往下找几层 |

### `[pai]`（可选）

| 字段 | 类型 | 默认值 | 是什么 |
|---|---|---|---|
| `core_config` | 绝对路径 | — | 这个项目的 core 配置 |
| `workbench_project` | 绝对路径 | — | 这个项目的工作台文件 |

### `[project.NAME]`

NAME：字母、数字、`.`、`_`、`-`；和 core、工作台用同一个项目名。

| 字段 | 类型 | 默认值 | 是什么 |
|---|---|---|---|
| `github` | `OWNER/NAME` | — | GitHub 上的 origin |
| `origin_url` | URL 或路径，不能有空格，不能带密码 | — | origin 不是 GitHub 时的确切 URL：本地 bare 仓库、镜像、GitLab（F4；`pai round new --origin-url` 是只用一次的同一个设置） |
| `base_branch` | 分支名 | `main` | 每一轮从哪个分支开始 |
| `prompt` | 文字 | — | 这一轮的 prompt 笔记，相对 vault 的路径或绝对路径 |
| `trusted_root` | 绝对路径或 `~/` 路径 | `~/workspace/{project}-workers/{round}` | lane 的 worktree；放在主 clone 外面 |
| `work_root` | 绝对路径或 `~/` 路径 | `~/.cache/{project}-{round}` | lane 的工作目录 |
| `tmux_session` | 文字 | `PROJECT-ROUND` | 这一轮的 tmux 会话 |
| `window_prefix` | 文字 | 空 | 每条 lane 的 tmux 窗口名前缀 |
| `session_name` | 文字 | `{PROJECT} {round} {lane}` | agent 会话名 |
| `lanes` | lane 名列表 | `[]` | `--lane` 和 LANES.toml 都没写时用的 lane |
| `core_project` | 文字 | 项目名 | 它在 core 配置里的 key，和项目名不同时才写（`pai round new` 会检查并补上） |

设了 `$PAI_ROUND_HOME` 时，`trusted_root` 和 `work_root` 的默认值是 `$PAI_ROUND_HOME/workers/{round}` 和 `$PAI_ROUND_HOME/cache/{project}-{round}`。无论哪种情况，`pai init` 都会把两者明确写出来（F13）。

### `[routing]`、`[routing.kinds.KIND]`、`[routing.lanes.LANE]`、`[budget]`、`[headless]`、`[run]`

| 字段 | 类型 | 默认值 | 是什么 |
|---|---|---|---|
| `routing.default_model` | 模型名 | agent 自己的默认值 | 没单独设模型的 lane 用的模型（F17） |
| `routing.default_effort` | `low`、`medium`、`high`、`xhigh`、`max` 之一 | agent 自己的默认值 | 没单独设强度的 lane 用的强度 |
| `routing.kinds.KIND.who` | 文字 | 见 ROUND.md | 这类工作由谁做 |
| `routing.kinds.KIND.model` | 模型名 | 见 ROUND.md | 这类工作用的模型 |
| `routing.kinds.KIND.effort` | 强度 | 见 ROUND.md | 这类工作用的强度 |
| `routing.lanes.LANE.model` | 模型名 | `routing.default_model` | 这条 lane 的模型（以 LANES.toml 为准） |
| `routing.lanes.LANE.effort` | 强度 | `routing.default_effort` | 这条 lane 的强度（以 LANES.toml 为准） |
| `budget.jev_usd_per_mtok` | 数字，0–1000 | 0.042 | JEV 每百万 token 的价格，美元 |
| `budget.pause_at_usd` | 数字，0.01–1000000 | 不设（关） | 本轮记下的花费到这个数（美元）就自动暂停（同 `pai round pause --write`）；同一个门槛只触发一次 |
| `headless.max_budget_usd` | 数字，0.01–1000 | 没有：要给 `--max-budget-usd` | 一次 `pai round launch LANE --headless` 的花费上限（美元）；由 owner 定 |
| `headless.allowed_tools` | 字符串列表 | 没有（四条只读默认规则照样生效） | 无头运行的 Claude Code 放行规则，例如 `"Bash(go test:*)"`；由 owner 定；排在内置只读默认规则前面传（O14：`Bash(git apply --check:*)`、`Bash(git status:*)`、`Bash(git log:*)`、`Bash(git show:*)`；这里也写了的默认规则只传一次；要停掉某条默认规则就把它加进 `disallowed_tools`，预览标 `(default; also denied: no effect)`）；放行任意命令的规则会被拒；空规则、以 `-` 开头的规则也会被拒（`pai doctor` 同样报出）；同时在 deny 里、或比 deny 的 `Tool(prefix:*)` 更窄的规则不起作用（deny 优先），launch 预览会标 `(also denied: no effect)` 或 `(covered by deny RULE: no effect)` |
| `headless.mcp_config` | 绝对路径（或 `~/…`） | 没有：不加载任何 MCP 服务器 | 无头运行允许加载的 MCP 服务器文件（JSON，传给 `--mcp-config`）；`--strict-mcp-config` 总是开着，没有开关；文件不存在或不是 JSON 就拒绝开跑，`pai doctor` 也会报 |
| `headless.disallowed_tools` | 字符串列表 | 没有 | **追加**到内置清单（NAS runner 的 20 条，加上 `git apply --check` 会写文件的几种写法）上的 deny 规则，每次无头运行都以 `--disallowedTools` 传；不能去掉内置的；有窗口的 launch 不受影响；不是沙箱：放行的解释器（`Bash(python3:*)`）、`git fetch`、`gh` 仍能联网 |
| `headless.quiet_after_s` | 数字，1–10000000 | 900 | 无头运行多少秒没有任何输出，`pai round status` 就标 QUIET（见 ROUND.zh-CN.md） |
| `run.add_round_docs` | true/false | false | 给 `pai round launch` 起的每条 lane 加上本轮状态目录（INTAKE.md、DECISIONS.md，连带所有 lane 的交接和批注）和 prompt 库的 `--add-dir`；守卫允许写的目录不变 |

## 工作台项目文件（`projects/NAME.toml`）

规则是工作台自己的（`swarm/wbconfig.py`，文件也由它写）；`pai doctor` 报告时带行号。用 `pai config edit` 改整个文件，用 `pai init --update` 改单个值。

| 字段 | 类型 | 默认值 | 是什么 |
|---|---|---|---|
| `project.name` | 文字 | 由 `pai init` 设置 | 项目名 |
| `project.repo` | 路径 | 由 `pai init` 设置 | 这个 checkout |
| `project.common_dir` | 路径 | 由 `pai init` 设置 | 它的 Git 目录 |
| `project.github` | `OWNER/NAME` | 来自 GitHub remote | 给 `gh` 用（pr open、next） |
| `run.default_agent` | `claude` 或 `codex` | 未设置 | 没加 `--agent` 时每条 lane 用的 agent |
| `run.workers` | 整数 | 1（`pai init`：2） | 每次运行开几条 lane |
| `run.remote` | 文字 | `origin` | 运行时拉取的 remote |
| `run.base` | 文字 | remote 的默认分支 | 基准分支 |
| `run.tasks` | 路径 | 未设置 | 任务笔记目录 |
| `run.worktree_root` | 路径 | checkout 旁边 | `pai run` 的 lane worktree 放在哪里 |
| `run.tmux_socket` | 文字 | `pai-NAME` | tmux socket |
| `run.add_dirs` | 路径列表 | 无 | 每条 Claude lane 除了自己的 worktree 和任务笔记目录以外还能读写的目录（也可以用 `--add-dir`、`PAI_RUN_ADD_DIRS`） |
| `run.guard` | true/false | true | Remote Control 的 Claude lane 在守卫下运行（`pai run --no-guard` 只关这一次） |
| `run.wait` | 数字 | 10.0 | 等 lane 启动的秒数 |
| `run.dispatch` | true/false | true | lane 准备好后把任务发给它 |
| `review.checks` | 表 `NAME = [command]` | 无 | 批准过的检查；只有这些会被运行 |
| `review.required_checks` | 列表 | 无 | `pr open` 之前总要跑的检查 |
| `review.check_timeout_min` | 整数 | 45 | 检查运行多少分钟后被停掉 |
| `review.integrate_copy_dirs` | 相对仓库的目录列表 | 无 | `pai round integrate --test` 从主 clone 复制进合并副本的已安装依赖（比如 `node_modules`） |
| `review.strip_trailers` | 列表 | 无 | 从 PR 文字里去掉的 trailer key |
| `logs.tail` | 整数 | 60 | `pai logs --tail` |
| `agents.AGENT.mode` | 该 agent 支持的模式 | agent 的默认值 | 启动模式 |
| `agents.AGENT.model` | 文字 | agent 自己的默认值 | 模型 |
| `agents.AGENT.effort` | 该 agent 支持的强度 | agent 自己的默认值 | 推理强度 |
