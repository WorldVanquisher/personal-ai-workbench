# pai round：一轮并行 lane

[English](ROUND.md) | 简体中文

`pai round` 是围着一轮并行 Claude Code worker 的润滑层。它准备好这一轮（main clone、base、worktree、每条 lane 的 prompt），显示它的状态，把下一条消息交给各条 lane，收取它们的 handoff，并关闭这一轮。决定权仍然在 owner 手里。
`pai round` 不 commit、不 push、不 merge、不删分支，也不和模型对话；它只在 owner 运行 `pai round answer` 时才回答文件夹信任提示（launch、status、inject、stop 绝不回答）（唯一的例外是 `collect --jev`，一个可选的第二意见）。

一轮所知道的一切都在文件里，所以清掉对话什么也不会丢：

```
<vault>/Agent Inbox/<ROUND>/
  ROUND.json            the round (this page, format pai-round/1)
  BOARD.md              the board: one row per lane, open decisions (generated block + your notes)
  DECISIONS.md          the mastermind's decision sheet (pai decide)
  COORDINATOR-LOG.md    one line per mastermind decision (pai round log)
  COLLECT.json          the last pai round collect
  <lane>/cp-<X>/        each lane's checkpoints: HANDOFF.md, NEXT-PR.md, RESTART.md, SEAL.json (older rounds: SHA256SUMS)
<trusted root>/<lane>   the lane's worktree, branch worker/<ROUND>/<lane>
<work root>/<lane>/     the lane's logs, queue (pai queue), jev-usage.jsonl, STATUS.md
<work root>/prompts/    <lane>.txt (paste-ready prompt, mode 0600), run.env
```

**输出的语言。** 命令打印英文。少数写出或打印的东西是中文，不翻译：`pai round brief` 和 `pai round close` 验收清单的文字；看板（`BOARD.md`）、`--write-vault` 写的 lane 笔记和轮次笔记及其中的无头状态词；`COORDINATOR-LOG.md` 的行（`决定：…`、`理由：…`）；`pai round web` 页面的标签；以及 `pai prompt render COORDINATOR` 生成的手册。其中的大部分事实，`pai round status`、`report`、`wait` 也用英文打印。

每个读轮次的命令都两种写法都收 ROUND.json（或轮次的状态目录）：位置参数，或 `--round-file`。两个都不给时，
轮次是 `$PAI_ROUND`，否则是 vault 里最新的打开的轮次。两个都给且指向不同的轮次是用法错误（退出码 2）；两个指向同一个轮次没问题。
同时吃线名的命令，轮次文件写在线名前后都行；`launch` 和 `wait` 的线名列表里，以 `.json` 结尾、或是含 ROUND.json 的目录的参数，
就是轮次文件。只有 `new`、`receipt`、`route` 不吃轮次文件；`night` 只收轮次名（或 ROUND.json）作位置参数，不收 `--round-file`。

```
pai round status ROUND.json
pai round status --round-file ROUND.json
pai round next LANE ROUND.json
pai round next ROUND.json LANE
pai round next LANE --round-file ROUND.json
pai round launch LANE ROUND.json --write
pai round launch LANE --round-file ROUND.json --write
```

## ROUND.json（格式 `pai-round`，版本 1）

```json
{
 "format": "pai-round", "version": 1,
 "round": "R6-20261122",
 "project": "pai",
 "github": "worldvanquisher/personal-ai-workbench",
 "repo": "<home>/workspace/personal-ai-workbench",
 "repo_found": "found under ~, /srv",
 "base_branch": "main",
 "base_sha": "c8bc51e4674f33e3afb9f8dc02d390085c840d64",
 "base_source": "git ls-remote origin refs/heads/main",
 "vault": "<vault>",
 "vault_source": "config",
 "trusted_root": "<home>/workspace/pai-workers/R6-20261122",
 "work_root": "<home>/.cache/pai-R6-20261122",
 "state_dir": "<vault>/Agent Inbox/R6-20261122",
 "tmux_session": "r6",
 "prompt": {"file": ".../99 Templates/PAI Worker Prompt R6b 润滑层.md", "sha256": "…"},
 "decision_sheets": ["30 Projects/PAI 定位 v2：多 agent 润滑层.md"],
 "created": "2026-11-22T13:30:00Z",
 "status": "open",
 "lanes": [
  {"name": "round",
   "worktree": "<home>/workspace/pai-workers/R6-20261122/round",
   "branch": "worker/R6-20261122/round",
   "session_name": "PAI R6-20261122 round",
   "tmux_target": "r6:pai-round",
   "prompt_file": "<home>/.cache/pai-R6-20261122/prompts/round.txt",
   "prompt_sha256": "…",
   "work_dir": "<home>/.cache/pai-R6-20261122/round",
   "handoff_dir": "<vault>/Agent Inbox/R6-20261122/round"}
 ]
}
```

有 LANES.toml（R7，[LANES.md](LANES.zh-CN.md)）时，这一轮还会记录 `"lanes_file": {"path", "sha256", "how"}`，每条 lane 还多出 `"def"`（合并后的定义）、`"def_sha256"` 和 `"l2"`（写出它的 L2 之前是 `null`，之后是 `{"target", "sha256", "l0_sha256", "def_sha256", "generated"}`）。

| 字段 | 含义 |
|---|---|
| `round` | 这一轮的 id：字母、数字、`.`、`_` 和 `-`（`R6-20261122`） |
| `project` | 项目的短 key（`pai`、`flh`）；在 session 名里转成大写 |
| `github`、`repo`、`repo_found` | GitHub 仓库、它的 main clone，以及这个 clone 是怎么选出来的 |
| `base_sha`、`base_source` | 每条 lane 起步的 base，以及它的来源（`--base`，或 `git ls-remote`） |
| `vault`、`vault_source` | vault 文件夹（里面有一个 `Agent Inbox` 文件夹），以及是哪条规则找到它的 |
| `trusted_root` | 存放所有 lane worktree 的文件夹；owner 在 Claude Code 里只需信任这个文件夹一次 |
| `work_root` | 日志、queue 和 prompt；绝不放在仓库里面 |
| `state_dir` | `<vault>/Agent Inbox/<round>` |
| `tmux_session` | 这一轮各个窗口所在的 tmux session |
| `prompt` | 这一轮的 prompt 笔记，以及渲染之前它文本的 sha256 |
| `decision_sheets` | 可选：更多的 Markdown 决策单（绝对路径，或相对于 vault） |
| `status` | `open`；`pai round close --write` 归档之后是 `closed` |
| `pause` | 可选：`pai round pause` 的记录（见下文）；`resume` 之后 `paused` 为 false |
| `lanes[].name` | lane 名：字母、数字、`_`、`-` |
| `lanes[].worktree`、`branch` | `<trusted_root>/<lane>`，在 `worker/<round>/<lane>` 上 |
| `lanes[].session_name` | 这条 lane 的 Claude Code session 的 `--name`：`<PROJECT> <round> <lane>` |
| `lanes[].tmux_target` | `session:window`（精确名称） |
| `lanes[].prompt_file`、`prompt_sha256` | 渲染好、可直接粘贴的 prompt 及其 sha256 |
| `lanes[].work_dir`、`handoff_dir` | 每条 lane 的 work 文件夹和 handoff 文件夹 |

未知字段会被保留并忽略，所以以后的版本可以加字段，而不会弄坏旧的读取者。ROUND.json 是原子写入的。`new` 会把 lane 合并进已有的文件，但拒绝不同的 base 或仓库（`MISMATCH`）：一轮的 base 不变。

## 配置：`round.toml`（可选）

`$PAI_ROUND_CONFIG`；没有的话，在设置了 `PAI_ROUND_HOME` 时用 `$PAI_ROUND_HOME/round.toml`；再没有就用 `${XDG_CONFIG_HOME:-~/.config}/pai/round.toml`（没设 `XDG_CONFIG_HOME` 时就是 `~/.config/pai/round.toml`，和以前一样；PAIR12 起它和 pai 自己的 config.toml 一样跟随 `XDG_CONFIG_HOME`，所以 `XDG_CONFIG_HOME` 是私有空目录的无头 worker 读不到它）。
由 `PAI_ROUND_CONFIG` / `--config` 指名的文件如果不存在，是一个错误，并指向 `pai init`（它会写出一份带注释的样例）。
`PAI_ROUND_HOME`（R7-RUL-032）是一轮私有区域的唯一文件夹：默认的 `trusted_root` 变成
`$PAI_ROUND_HOME/workers/{round}`，`work_root` 变成 `$PAI_ROUND_HOME/cache/{project}-{round}`；显式的 `--trusted-root`、
`--work-root` 或项目自己的 key 仍然优先。没有设置时：`~/workspace/{project}-workers/{round}` 和 `~/.cache/{project}-{round}`。
远程不在 GitHub 上的项目（本地 bare 仓库、镜像）在 `[project.NAME]` 下设置 `origin_url = "URL"`
（或 `pai round new --origin-url URL`）：main clone 就是 `origin` 恰好等于这个 URL 的那一个，`--repo` 也按同样方式检查，
这时可以不写 `github`，ROUND.json 会记录 `origin_url`。
每条 lane 的 model 和 effort（R7-RUL-028）：`[routing.lanes.NAME] model = "...", effort = "..."`，或者 `[routing]` 下的 `default_model` / `default_effort`；
LANES.toml 里 lane 自己的 `model` / `effort` 优先于这两者。

默认情况下，lane 在自己的 worktree 之外只能碰 `add_dirs` 里写的目录（交接目录和工作目录），所以读不到本轮的 INTAKE.md、DECISIONS.md 和 prompt 库里的格式文件。`[run] add_round_docs = true` 会给 `pai round launch` 起的每条 lane（开窗口的和 `--headless` 的）加上本轮状态目录和 prompt 库（vault 里项目的 `PAI/prompts`，没有就用包里自带的）的 `--add-dir`。默认关，因为状态目录里还有其他所有 lane 的交接和批注。守卫允许写的目录不变；用 `--no-guard` 时 lane 在那里也能写，launch 会提醒。规则页上"worker 看到什么"的目录列表不显示这两个目录。

worker prompt 写项目名，`{{REPO_URL}}` 处写远端地址（去掉用户名和密码）。`origin_url` 是本机目录时，只写目录名并提示用 `git remote get-url origin` 查，所以 prompt 第一行不带家目录路径。

```toml
vault = "<vault>"   # host path; not a Syncthing container path
search = ["~", "/srv"]                    # where to look for main clones (depth 5)

[project.pai]
github = "WorldVanquisher/personal-ai-workbench"
prompt = "99 Templates/PAI Worker Prompt R6b 润滑层.md"   # relative to the vault, or absolute
trusted_root = "~/workspace/pai-workers/{round}"
work_root = "~/.cache/pai-{round}"
tmux_session = "r6"
window_prefix = "pai-"
session_name = "{PROJECT} {round} {lane}"

[routing]   # see "pai round route" below
```

## pai round new

```
pai round new PROJECT ROUND [--lane L ...] [--lanes LANES.toml] [--no-l2] [--prompt FILE] [--allow-conflicts]
                [--github OWNER/NAME | --origin-url URL] [--repo PATH] [--search DIR ...] [--base SHA] [--base-branch BRANCH]
                [--vault DIR] [--trusted-root DIR] [--work-root DIR] [--tmux-session NAME] [--window-prefix P]
                [--set NAME=VALUE ...] [--no-core-config] [--json] [--write]
```

不带 `--write` 时它只预览，有东西挡路时退出码是 1。

还没有 `round.toml` 时，要在命令行里说明项目的仓库：`--github OWNER/NAME`；远端不在 GitHub 上（本地 bare 仓库、镜像）就用
`--origin-url URL`；否则 `new` 会停下并这样提示。不给 `--base` 时，`--base-branch`（默认 `main`）的最新提交就是 base；`--search` 可重复；
`--trusted-root`、`--work-root`、`--tmux-session`、`--window-prefix` 覆盖 round.toml 里同名的键。

只有一条 lane、而且它的定义里最多 5 个条目的轮次会打印一行 `note`（`--json` 里是 `note`）：这么小的活可以不开轮次，在一个会话里做完（[mastermind 手册](MASTERMIND.zh-CN.md) §1）。只是提示，不拒绝任何东西，退出码不变。

`new` 还会看 PAI 的**核心配置**（`PAI_CONFIG`，否则 `pai.local.toml`；R7-RUL-033）：`pai handoff seal` 需要这一轮的项目写在那里，而以前这一轮从来没写过，所以 lane 无法 seal。预览会打印 `core config PATH [projects.X]: present | MISSING | NO FILE` 以及它将写入的表；`--write` 会在建任何 worktree 之前追加这张表（或创建这个文件，mode 0600）。如果某个项目它建不出来（文件不可读、vault 里没有 `Agent Inbox` 文件夹），就拒绝写入，并指出要手动运行的 `pai init ...` 命令。key 是这一轮的项目名（round.toml 里的 `[project.NAME] core_project = "KEY"` 可以指定另一个名字）。`--no-core-config` 跳过这一步。ROUND.json 会记录 `core_config` {path, project}。

1. **Main clone**：`--search`（默认 `~` 和 `/srv`，向下五层）下面每个带有 `.git` *目录*、且 `origin` 是 `github.com/OWNER/NAME` 的目录。linked worktree 不算 main clone。如果找到好几个，它会拒绝并列出它们；用 `--repo` 选一个。
2. **Base**：`--base SHA`（owner 确认过的完整 SHA），否则 `git ls-remote origin
   refs/heads/main`。如果这个 base 还不在 clone 里，写入被拒绝，并在消息里给出 fetch 命令。`new` 自己从不 fetch。
3. **Vault**，按这个顺序：`--vault`、round.toml 里的 `vault`、prompt 文件所在的位置（最近的、带有 `Agent Inbox` 文件夹的上级文件夹），然后是 `$VAULT`。配置了但没有 `Agent Inbox` 的文件夹会被拒绝，而不是跳过。
4. **Prompt**（r6-prepare.sh 的规则）：
   - 填入 `{{RUN_ID}} {{BASE_SHA}} {{VAULT}} {{WORKTREE_ROOT}} {{WORK}} {{HANDOFF_ROOT}}
     {{PROJECT}}`，再加上任何 `--set NAME=VALUE`；
   - 只要还剩任何 `{{UPPER_CASE}}` 就拒绝；单独的 `{{` 或 `{{lower}}` 不算占位符；
   - 把笔记里的 ```` ```text ```` 块切开：第 1 块是 Part 0，之后每一块都必须以 `线名：<lane>。` 开头。每个 lane 文件是 Part 0 加上该 lane 的那一块。只有一块的笔记就是一条以项目命名的 lane。

   当 prompts lane 提供了带 `render(text, values) -> (text,
   missing)` 的 `pai/promptlib.py` 时，改用那个渲染器。
5. **Worktree**：`<trusted_root>/<lane>`，在 `worker/<round>/<lane>` 上，从 base 起。重复运行是安全的：
   - `exists`：worktree 已经在那里，并且在它的分支上；
   - `add-existing-branch`：分支已经存在，它的 commit 保留；
   - `create-branch`；
   - `CONFLICT`：有文件夹挡路、分支在别处被 checkout，或者路径在 trusted root 之外。只要有任何一条 lane 处于冲突，就什么都不写。
6. **文件**：每条 lane 的 work 和 handoff 文件夹（已有的 handoff 文件夹绝不碰）、ROUND.json，以及 board。
7. **lane 定义**（R7）：`--lanes FILE`，否则在 `<vault>/Agent Inbox/<ROUND>/LANES.toml` 存在时用它
   （格式 `pai-lanes/1`，[LANES.md](LANES.zh-CN.md)）。没有 `--lane` 时，lane 就是这个文件里的 lane。每条 lane 都必须在文件里有定义，
   且它的 `round` 必须是 ROUND；文件里有任何问题，整条命令都被拒绝。预览会在每条 lane 下面打印它将得到的 L2 文件
   （`CLAUDE.local.md` / `AGENTS.override.md`）、它是导入还是复制
   AGENTS.md，以及警告（CLAUDE.md 是符号链接、Claude 和 Codex 读到不同的规则，……）。
   带 `--write` 时，每条已定义的 lane 的 L2 在它的 worktree 之后写出（`l2  LANE  wrote | unchanged ...`）；L2 被拒绝的 lane
   （例如你自己的 CLAUDE.local.md 已经在那里）会报告为 `REFUSED`，其余的继续，退出码是 1。`--no-l2` 跳过 L2 文件。

8. **Worker prompt 和 queue**（每条有定义的 lane）：
   - **queue**：`<work_dir>/queue`（`pai queue`），LANES.toml 的每个条目一项，每 10 项和最后一项设 checkpoint；INTAKE.md 或 lane 文字里写了该 ID 标题的就用它。
     ROUND.json 记为这条 lane 的 `queue`，`status`、`collect`、`budget` 和 L2 都用这个文件。已有的 queue 绝不重写（重跑时只报告）。
   - **prompt**：没有 `--prompt` 笔记（round.toml 里也没有）时，用库里的 `worker-base`（vault 的 `<vault>/PAI/prompts` 里有就用那份）加按定义生成的 lane 部分，见下面的 *pai round prompt render*。
     写到 `<work_root>/prompts/<lane>.txt`（mode 0600），sha256 记进 ROUND.json。没有定义的 lane 没有 prompt，预览会说明。
   - 渲染结果检查没填的占位符和"同一条规则两种写法"，任一项都拒绝整次写入（检查错了时用 `--allow-conflicts`）。

## pai round prompt render

```
pai round prompt render LANE [--write] [--print] [--allow-conflicts] [ROUND.json | --round-file ROUND.json]
```

一步从轮次记录得到发给 worker 的全文，不手工拼接。

- **来源**：轮次的 `--prompt` 笔记（按上面的规则拆分、填充）；否则 `worker-base` 加 lane 部分（线名、目标、条目和标题、queue、文件范围、开工要读的文件、检查、本 lane 的 `overrides`、怎么封存和收尾）。
  要给某条 lane 补充的话写进 `<vault>/Agent Inbox/<ROUND>/_prompt/<lane>.md`。
- **花括号**：库文本和你写的文本里认识的 `{{NAME}}` 会填上；不认识的拒绝。`${{ matrix.os }}`、`{{ spaced }}`、`{{lower}}` 和 `\{{NAME}}` 原样保留。
- **同一规则两个值**（prompt 和 L2 一起查）：基线、worktree、分支、工作目录、交接目录、线名；能不能运行 git、worker 是否 commit、是否向 owner 提问；以及 `- rule 键: 值` 这样的行。
  它按措辞匹配，换一种说法的矛盾可能查不出。一条 lane 完全不许用 git 时，在 LANES.toml 写 `git = "none"`（base 文本随之改写），不要另写一条相反的 override。
- `--print` 把整段 prompt 输出到标准输出（报告走标准错误）：owner 确认的就是这段。
- `--write` 重写 prompt 文件并记录新的 sha256；出现 `CHANGED` 表示要让 owner 重新确认。

## pai round status

```
pai round status [ROUND.json | STATE_DIR | --round-file ROUND.json] [--json] [--board]
```

每条 lane 一行。它只读 tmux、/proc 和文件，从不问模型：

| 列 | 来源 |
|---|---|
| session name | Claude 进程自己命令行里的 `--name`，并与 ROUND.json 核对 |
| window | `tmux list-panes`，匹配精确的 `session:window` 名称 |
| state | `running`（footer 写着 *esc to interrupt*）、`idle`、`blocked-on-dialog`、`owner-draft`、`queued`、`exited`（pane 已死，或 pane 下没有 Claude 进程）、`no-window`；见下文 *States* |
| worktree | `clean`、`N changed`（未跟踪的文件也算）或 `missing` |
| l2 | 这条 lane 的 L2（[LANES.md](LANES.zh-CN.md)）：`ok`、`stale`（写出之后 AGENTS.md 或这条 lane 的 LANES.toml 条目变了）、`edited`（被手改过）、`missing`、`dirty`（git 看得到它）、`error`，没有 LANES.toml 定义的 lane 是 `-`；错误行跟在这条 lane 下面 |
| guard | 正在运行的 Claude 是带着这条 lane 的 guard 文件启动的就是 `on`（见 launch），不是就是 `off`，没有 Claude 时是 `-` |
| checkpoint | lane 的 handoff 文件夹里最新的 `cp-*`；有 RESTART.md 时加 `+R` |
| queue | 这条 lane 的 `queue`（ROUND.json；否则 `<work_dir>/queue`）的合计和下一项 |

这一轮按下面的顺序查找：参数、`$PAI_ROUND`、`$VAULT/Agent Inbox` 下最新的 open ROUND.json（没设 `$VAULT` 时，用 `round.toml` 里的 `vault`，`pai init` 会写它）。`$PAI_ROUND_TMUX_SOCKET` 用来选默认之外的 tmux server。`--board` 同时刷新 BOARD.md。有无头 lane（`pai round launch --headless`）的轮次里，BOARD.md、lane 笔记和这一轮的笔记不再对它们写 `no-window`（无头 lane 本来就没有窗口），而是写 `pai round brief` 写的状态（正在跑、已交、跑完没有 DONE、失败、登录失效、被杀、没启动），花费和 `pai round budget` 是同一个数；lane 笔记的 front matter 新增 `headless_state`、`headless_exit`、`headless_cost_usd`、`headless_runs`、`headless_usd`、`headless_done`（已有的字段和取值不变，`status` 仍是 `no-window`）。只有登录失效会把 `needs_owner` 置为 true。没有无头 lane 的轮次写出的页面和以前一样。`--json` 打印 `pai-round-status/1`：这一轮的头部，加上每条 lane 一个对象，带有以上所有的列，另外还有 `agent_pid`、`agent_name`、
`name_ok` 和 `why`，以及 `l2` 和 `l2_problems`（`[{level, code, message}]`，来自 `pai round l2 LANE --check`）。
带 `--write-vault` 时，lane 笔记会显示 L2 的状态，缺失、过期或 dirty 的 L2 算作需要 owner。

屏幕被某个 dialog 占住的 lane 会列在 **NEEDS THE OWNER** 下面，并写出要运行什么：folder-trust dialog 给出准确的
`pai round answer LANE --trust yes --write`（以及 `--trust no`），其他任何 dialog 给出 `tmux attach` 那一行（pai 只回答
trust dialog）。`--json` 的行里用 `needs_owner`（`kind`、`what`、`commands`、`attach`）和 `guard` 带着同样的内容。

`--watch SECONDS`（隐含 `--write-vault`）每隔 SECONDS 秒重写一次 vault 笔记，直到 Ctrl-C，并且每次都重新读这一轮和 collect 的结果，所以它运行期间，`PAI/Home.md` 和 lane 笔记上的 `updated` 永远不会超过 5 分钟，为已暂停的轮次停住期间除外（内容没变的笔记，在它的时间戳已经有这么旧时会被 touch 一下；不带 `--watch` 时，没变的笔记保持原来的时间戳）。`pai round collect --write-vault` 用同样的方式刷新它们。
定时器由你自己装；pai 什么也不装。一个例子，systemd 用户 unit（`~/.config/systemd/user/pai-round-watch.service`）：

```
[Unit]
Description=pai round status --watch

[Service]
Environment=VAULT=/path/to/vault PAI_ROUND=/path/to/vault/Agent Inbox/R7-20261123/ROUND.json
ExecStart=/usr/bin/env pai round status --watch 300
Restart=on-failure

[Install]
WantedBy=default.target
```

用 `systemctl --user enable --now pai-round-watch` 启动，用 `systemctl --user disable --now pai-round-watch` 停止。没有 systemd 时，在 tmux 窗口里运行
同一条命令，或者用 cron 每 5 分钟不带 `--watch` 地运行：`*/5 * * * * pai round status --write-vault >/dev/null`（这时适用时间戳不变的规则；要 15 分钟的保证请用 `--watch`；它为已暂停的轮次停住期间不在此保证内）。

## pai round l2

```
pai round l2 LANE [--write | --check] [ROUND.json | --round-file ROUND.json]
```

某一条 lane 的 L2（Claude lane 是 `CLAUDE.local.md`，Codex lane 是 `AGENTS.override.md`；见 [LANES.md](LANES.zh-CN.md)）。
不带标志时是预览：目标文件、为什么选这个文件、问题和 diff。`--write` 先从这一轮的 LANES.toml 重新读这条
lane（所以编辑过的 LANES.toml 会生效），写出这个文件（被 git 排除，用
`git status --porcelain` 检查，不对就回滚）、它在 lane 的 work 文件夹里的副本和记录，并更新 ROUND.json 里的这条 lane。`--check` 列出问题，其中有错误时退出码为 1：`missing`、`stale-l0`（AGENTS.md 变了）、
`stale-def`（LANES.toml 变了）、`tracked`、`dirty`、`budget`（Codex：超过 32 KiB）、`import-missing`（文件必须以
`@AGENTS.md` 开头，却没有）；`edited-by-hand` 和仓库层面的警告（`symlink-entry`、`symlink-as-text`、
`claude-codex-differ`、`no-l0`）会列出，但不会使它失败。在 AGENTS.md 或 LANES.toml 变了之后，或者 worktree 被删掉重建之后使用它（`git worktree remove` 连被排除的 L2 也一起删掉）。

Claude 进程是在 /proc 里，从 pane 的进程及其后代中查找的。这是必需的，因为 Claude 运行时 `pane_current_command` 可能读到 `bash`：Claude 会为工具启动它自己的
bash。

### lane 下面的标记

这些标记来自同样的几个来源：屏幕、Claude Code 自己的 session 记录
（`$CLAUDE_CONFIG_DIR/sessions/<pid>.json`，2.1.32x 起，匹配到准确的 pid）、tmux，以及
queue 日志。

| 标记 | 含义 |
|---|---|
| `fresh: no prompt yet` | 停在启动屏幕上空闲（banner 和输入框占位符）：session 打开了，但没人粘贴 prompt |
| `RC on` | session 记录里有 Remote Control bridge（id 和链接不显示；见下） |
| `update waiting` | Claude 说已经装好了更新，在等重启 |
| `Claude's record: X` | 记录里的状态和屏幕显示的不一致 |
| `no screen change for N min` | tmux 的 `window_activity` 已经是 30 分钟或更久以前 |
| `N open review note(s)` | 用 `pai agents notes add` 或 rules 页面写的、还没有任何一步用过的批注；这个标记会给出填好了本轮文件夹的 `pai agents notes draft` 命令（docs/REVIEW-NOTES.md） |
| `checkpoint overdue` | 自 queue 上一个 checkpoint 事件以来（或自开始以来）已经完成了 10 项或更多 |

**为什么 board 从不带 Remote Control 链接**（owner 决定 D-RND-2 = A）：
- board、lane 笔记和 Home.md 都在 vault 里，而 vault 会同步到每台设备；链接放在那里，vault 走到哪里它就被复制到哪里；
- 2026-11-22 这一轮里有好几个 session 共用同一个 bridge id 前缀，所以哪个链接属于哪条 lane 并没有核实过；
- PAI 的发布检查会拒绝任何要变成公开内容里的 Claude session 链接，而 vault 里的一页，离 PR 正文只有一次复制的距离。

所以 status 只显示 `RC on`。从 Claude Code 本身（lane 里的 `/remote-control`）或者 claude.ai 打开这个 session。

`--json` 带着同样的事实：`fresh`、`update`、`quiet_seconds`、`record`（status、
waiting_for、version、name、rc）和 `queue.since_checkpoint`。

### 无头运行的心跳

无头运行没有窗口，不能靠屏幕分辨"在干活"还是"卡住了"。运行持有 lane 的锁期间，status 在这条 lane 下多印一行，来自 `<work_dir>/headless.beat.json`（claude 启动时由这次运行写下开始时间、`--timeout`、`--grace`、输出和 `.err` 路径，结束时标记已结束）：

```
running 41m12s, 78m48s of --timeout left; last activity 2m05s ago (alpha.err); QUIET 17 min
```

- *last activity*：这次运行的输出文件和 `.err`、lane 的 handoff 目录以及它顶层的内容里最新的修改时间；不看 worktree，也不往下一层以外走。比开始时间还旧就从开始算。`claude -p --output-format stream-json --verbose` 每个事件写一行，所以输出文件在运行中会长，也算一个信号，`.err` 和 handoff 目录同理。格式按 NAS runner 的 551 次记录核实过；运行中 claude 是不是逐行刷到磁盘没核实，PAI 自己的这条路径也没用真 claude 跑过。
- *QUIET N min*（阈值不到一分钟时显示 *QUIET N s*）：最后一次动静距今达到 `[headless] quiet_after_s`（round.toml，默认 900）。配置用 `pai round --config` 指的那份，没指就从默认位置读（`PAI_ROUND_CONFIG` 或 `~/.config/pai/round.toml`）；`status` 和 `status --watch` 都用。
- *PAST --timeout*：超时已过，正在结束（宽限期）。
- 记录缺失或读不了，会写 `heartbeat unknown: ...`，运行仍照常显示为在跑。
- `--json`：`lanes[].headless.beat`（`elapsed_s`、`timeout_s`、`remaining_s`、`last_activity_s`、`last_activity_in`、`quiet`，或 `ok: false` 加 `problem`），没有运行时为 `null`。
- 只是显示：不会因为"静默"杀掉、停掉或暂停任何东西。时间按调用时的时钟，取到 0.1 秒。

### States

检查按这个顺序进行；第一个匹配的生效。

| 状态 | 条件 | `needs_owner` |
|---|---|---|
| `exited` | pane 已死，或者它下面没有 Claude 进程在运行 | 是，当还有剩余的项 |
| `blocked-on-dialog` | 一个 Claude Code dialog 取代了输入框。`dialog` 指出它是哪个：`trust`（folder trust，见下）、`teach-auto-mode`（*Teach auto mode about your environment?*）、`permission`（*Do you want to proceed / make this edit / create …*），或 `other`（*Enter to confirm · Esc to cancel*，且没有正常的 footer） | 是 |
| `owner-draft` | 输入框里有已键入、未发送的文字。`draft_chars` 给出它的长度；文字本身从不存储 | 是（一个提醒） |
| `queued` | 屏幕显示 *Press up to edit queued messages* | 否 |
| `running` | footer 写着 *esc to interrupt* | 否 |
| `idle` | Claude 在运行，它的输入框在，而且它没在工作 | 否 |

**是草稿还是占位符？** status 读屏幕时带着颜色（`capture-pane -e`）。输入框里 Claude 画成**暗淡**（SGR 2）的文字永远不是草稿。这包括它的 `Try "…"`
占位符，也包括它的 prompt 建议：2026-11-22 有一条真实的 lane 显示了整整一句暗淡的话，而没有人键入过它。只有正常字重的文字才算 owner 草稿。

只有当屏幕底部**没有输入框**时，dialog 才会被识别。所以在输入框上方引用某个 dialog 措辞的 transcript，不算 dialog。`--json` 的行带着
`dialog`、`draft_chars`、`busy` 和 `input`（屏幕上是否有输入框）。

### 识别 folder-trust 提示

`trust` dialog 要求下面三条全部成立：
- dialog 自己的措辞出现在屏幕最后 30 行之内：*Quick safety check*、*Is
  this a project you created or one you trust*、*Yes, I trust this folder*、*Do you trust the
  files in this folder*，或 *Yes, proceed*；
- 它的 *No, exit* 选项；
- 最后 4 行之内没有 Claude 正常的 footer（*esc to interrupt*、*? for
  shortcuts*、*shift+tab to cycle*、*auto mode on*、……）。

第三条很重要：某个 worker 自己的 prompt 里引用了 "Yes, I trust this folder"，并不表示它停在 trust dialog 前。测试用的屏幕在 `swarm/tests/fixtures/round_screens/` 里；它们的
README 说明哪些屏幕是真实抓取的，哪些是合成的。pai 从不回答 trust 提示。

## pai round launch

```
pai round launch LANE [--paste-prompt] [--wait SECONDS] [--allow-unbracketed] [--allow-stale-l2] [--write]
pai round launch LANE --headless --max-budget-usd N [--resume] [--timeout SECONDS] [--grace SECONDS] [--stop-at-5h PERCENT] [--stop-at-week PERCENT] [--allow-stale-l2] [--write]
pai round launch LANE --headless --max-budget-usd N --detach --write   # 放后台，开跑后返回
pai round launch L1 L2 ... --headless --max-budget-usd N --detach --write   # 一次开多条线，全开或全不开
pai round wait [LANE ...] [ROUND.json | --round-file ROUND.json] [--timeout SECONDS] [--refusals [--full]] [--strict-handoff]
```

- `claude --model M --effort E` 来自这条 lane 的 `model` / `effort`（LANES.toml），否则是 `[routing.lanes.<lane>]`，再否则是
  `[routing]` 的 `default_model` / `default_effort`；都没设：用 claude 自己的默认值。这些值和各自的来源会被打印出来，并记录在 ROUND.json 里（这条 lane 的 `events`，kind 为 `launch`）。`--effort` 是 `claude --help` 自己的标志（low、medium、high、
  xhigh、max）。
- **Guard**（R7-RUL-034）：claude 用 `--settings <work_dir>/guard-settings.json` 启动，这个文件由 `launch --write` 写在这条 lane 自己的 work
  文件夹里（worktree、仓库和任何人的全局设置里都不放任何东西）。它包含针对 git/gh 写操作的 `permissions.deny`，以及
  `swarm/guard.py` 的 PreToolUse hook（经由 `swarm/round_guard.py`）：不做 git/gh 写操作，不碰 `.git`，除了这条 lane 的 handoff 和 work 文件夹以及 /tmp 之外不在 worktree 之外写入，并且对于在 LANES.toml 里有 scope 的 lane，不在 worktree 里
  `scope.write` + `scope.append_only` 之外写入。每个 hook 都带 `"onFailure": "block"` 和 `"timeout": 120`（秒）：hook 超时或崩溃时
  这次调用被拒（以前 Claude Code 会当作 hook 放行，照跑命令）。这需要 Claude Code 2.1.295 或更新，所以 launch（带不带 `--headless`，
  预览也一样）先查 `claude --version`，版本更旧或查不出来就什么都不启动（用 `claude update` 升级）。开窗口的 launch 通过启动窗口的登录 shell 去查
  （`$SHELL -lc 'claude --version'`），查的就是窗口里会起的那个 claude。`--no-guard` 不带它启动。`pai round status` 根据正在运行的进程自己的
  命令行显示 `guard on|off`；设置文件里的 hook 没有 `onFailure` 时显示 `guard old`（pai 1.1.2 或更早写的：先停掉 worker，再重新
  launch 这条 lane）；vault 笔记会列出不带它运行、或带旧 hook 运行的 worker。hook 看到的是工具调用，只有两种情况能看到脚本里面：同一条命令先用 here-document 写出文件（`cat > F <<'E'`、`tee F <<'E'`）、再用 shell 跑它（`bash F`、`sh F`、`. F`、`source F`、`./F`、`chmod +x F && F`），会把里面的行当成直接输入的命令来查，规则和直接输入的完全一样（git 规则、写到哪里，开了 lane 策略时还有删什么、杀什么：`pkill`、`tmux kill-server`、lane 以外的 `rm`），拒绝信息会写出是哪个脚本的哪一行（相对路径按钩子的工作目录读；脚本里自己的 `cd` 只在这个脚本内部跟踪；脚本里通过守卫解析不出来的变量写文件，比如 `D=$(mktemp -d); … > $D/x`，或者 `kill $PID`，和直接输入一样被拒绝，以前已存在的脚本不会被拒；脚本里再写出并运行别的脚本，每一层都会查）；已经存在的文件被 shell 跑时也同样查，条件是普通文件、不超过 16 KiB 且不超过 300 行、在 worktree 或这条 lane 自己的文件夹里、且没有被 git 跟踪（已跟踪的脚本，比如测试辅助脚本，不看）。`python3 x.py`、`node x.js`、`make` 以及其他任何程序在里面做了什么，仍然看不见；读不到的脚本、300 行及以上的脚本、通过变量、通配符、`if`/`then`、`timeout`、`xargs` 或 `<` 运行的，先 `cd` 再运行的，复制成别的名字再运行的脚本也看不见。这是防误用，不是沙箱。真正的 Claude
  Code 是否遵守它，由 mastermind 在一次真实运行中检查。
  写目标检查（`swarm/guard.py`）读什么：写目标必须是字面路径，只有一个例外。变量在确定它装的是什么时按它的值算：只赋值一次，由顶层自己的一句赋值
  （`W=/abs/dir; cp a $W/x`，或 `export W=/abs/dir`；不在 `&&`、`||`、`|`、`&` 之后，不在 `( )`、`{ }`、`if`、`for`、函数里），值是字面绝对路径
  （没有 `$`、通配符、花括号），整条命令里这个名字不出现在别处（没有第二次赋值、`unset`、`read`、`for W`、`${W:-x}`）；值里有空格时引用要在双引号里。
  `$PWD`、`${PWD}` 在词首时当作 `.`。找到的路径照常检查，所以指向 lane 之外的变量照样被拒；其余变量一律拒（"cannot tell where this command writes"）。
  变量的值也可以是另一个确定的变量加字面后缀（`W=/abs; S=$W/split`；`W` 同样只赋值一次、且在 `S` 之前），结果按真实路径（含 `..`）检查。日期格式里的 `%H` 不算对 `H` 的提及。
  `cd "$H"` 会跟着变量走，但 `cd $VAR || …` 不跟（cd 可能失败）。`$$`、`$PPID` 只会是数字，所以 `> /tmp/log.$$` 按目录部分照常检查。重定向前面的文件描述符（`2>/dev/null`）不算操作数。
  命令里一旦设置了 `IFS`，就不再做变量代换（不加引号的 `$W` 会被拆词）。代换后的路径里有 `.git` 路径段（嵌套仓库）按字面路径一样拒。以反斜杠结尾的行在检查前先和下一行接起来，和 shell 一样（here-document 正文不动）。
  `rm`、`kill`、`tmux kill-*` 仍要字面路径。`git archive` 和 `git apply --check`（或 `--stat`、`--numstat`、`--summary`，不带 `--apply`、`--index`、
  `--cached`、`--reject`、`-3`）只读，放行；`git archive --remote`、`--exec` 和其余的 `git apply` 照拒（一个例外：在不属于任何 git 仓库的临时副本里、只带常用选项的普通 `git apply`——守卫跟踪到的 cwd 及其上级都没有 `.git`、在任务路径或 extra 路径内、命令是 `;`/`&&` 的普通序列、没有 `git -C`、`GIT_*`、`--directory`——算写 cwd，用于在 `git archive | tar -x` 出来的副本里重放补丁；同一条命令里前面不能有改变 `cd` 或 `git` 含义的东西：别名、`builtin`/`command`、`CDPATH`、符号链接、`GIT_DIR`、`git --git-dir=...`、`git-apply` 都会让这个例外失效），`git archive -o` 的文件算写目标；`git apply --build-fake-ancestor FILE` 会写 FILE，永远不算只读。`git archive` 只有在没有东西能给它塞 `tar.<格式>.command` 配置（会跑一个程序）时才算只读：钩子自己的环境里没有 `GIT_CONFIG_COUNT`、`GIT_CONFIG_PARAMETERS`、`GIT_CONFIG`、`GIT_CONFIG_GLOBAL`、`GIT_CONFIG_SYSTEM`，命令里任何地方没有 `GIT_*` 赋值（前缀赋值、`env X=...`、`export X=...`、单独一句赋值；名字里夹引号、反斜杠也藏不住），也没有不写名字就能得到这种变量的办法（名字来自变量 `env $V=1`、`env -S`/`--split-string`、`.`/`source`/`eval`、`BASH_ENV`、`ENV=`、`--rcfile`、`--init-file`、`xargs env`），没有 `git -c`；否则照拒，原因里写明是哪一项。不算漏洞的：作为带引号参数的 `source`/`eval`（`grep -n 'source' f`）、`env A=1 prog` 之后程序参数里的变量、`echo`/`printf`/`grep`/`python3` 等字符串里的 `$x=`；写目标检查会像普通命令一样读 shell 执行的 here-document 正文（`ssh host <<'E'`、`source /dev/stdin <<'E'`、`| sh`）。解包的 `tar`（`-x`、`--extract`、`--get`，含 `xf`、`-xzf`）写进 `-C DIR` / `--directory DIR`（没给就是当前目录；带 `-O` 不写），单独用或在管道末尾一样，`tar -cf OUT` 写 OUT；都按写目标查（`bsdtar --cd DIR`、`busybox tar` 同样算）。tar 带了会跑程序的选项（`--to-command`、`-I`/`--use-compress-program`、`--checkpoint-action`、`-F`/`--info-script`、`--new-volume-script`、`--rsh-command`）就拒："tar runs a program here, so the guard cannot tell where it writes"。带值的包装程序（`nice -n 10`、`ionice -c 3`、`timeout -s KILL 5`、`chrt -r 10`、`stdbuf -oL`、`env -S`）、`setsid`、`busybox`，以及程序前面的 `then`、`do`、`else`、`{`、`!` 都会看穿，后面的程序照常查写目标。
  **守卫是挡常见写法的过滤器，不是沙箱。** 它不读的有：`--transform`（它的 `e` 标志会跑命令）、会爬出目录的成员名、tar 以外的解包器（`cpio`、`unzip -d`、`pax`、`7z`、`python3 -m tarfile`、脚本）、存在变量里的程序名（`$t -x -C /out`）、`xargs` 跑的东西（目标不可知，所以 `xargs` 后面的写入程序会拒，但它自己的选项不读）、程序自己写的文件、函数体、别名（`alias g='git -c ...'`）、命令替换出来的程序名、git 通过 `HOME`/`XDG_CONFIG_HOME` 找到的配置文件、包装程序自己跑的字符串（`flock f -c '...'`）、被 `source` 的文件内容。`taskset`、`flock`、`strace`、`numactl`、`unshare` 这类选项不读的包装程序，后面跟着写入程序（`cp`、`tar`、`tee` 等）就拒；带连字符的 git 命令（`git-commit`、`git-archive`）按 `git commit`、`git archive` 读。凡是涉及写目标而读不懂的，它会拒；但不认识的程序，不查它写到哪。
  带引号定界符的 here-document（`python3 - <<'E'`）、接收它的程序不是 shell 时，正文是数据，不按 shell 读；无引号定界符时只把正文里的 `$(...)`
  和反引号（shell 会执行）当命令查；喂给 `bash`、`sh`、`eval`、`ssh` 的正文照旧逐行检查。
  另外放行（PAIR10）：`git worktree list`，`git config --get`/`--get-all`/`--get-regexp`/`--list`/`-l`（可带 `--global`、`--show-origin`、
  `--name-only` 等；`git config 名字 值`、`--add`、`--unset`、`--edit` 照拒）；`.git` 只作为排除选项的值（`diff -x .git`、`diff`/`tar`/`rsync`
  的 `--exclude=.git`、`grep --exclude-dir=.git`）或只读程序的参数（`cat`、`ls`、`head`、`tail`、`stat`、`wc`、`file`、不带 `-delete`/`-exec`
  的 `find`、不带 `-i` 的 `sed`），且不在命令替换里；临时副本 `git apply` 之前的 `git archive ... | tar -x [-f -] -C 字面路径`（之后 `cd`
  进解包目录的子目录就不再跟踪）；`A && W=/字面 && cmd $W` 里的赋值在这条 `&&` 链剩下的部分有效（`;`、`||`、`&` 之后，`if`、子 shell 里不算）；
  `W=$PWD` 取守卫在那一处跟踪到的目录（只认字面 `cd`，否则不信）。
  PAIR13 起拒绝：`cd X; W=$PWD`（`;` 或换行之后 cd 可能失败了：只有它前面的每个 `cd` 都用 `&&` 连到赋值时才认 `$PWD`，比如
  `cd X && W=$PWD && cat > $W/f`）；带 `-p`/`--paginate` 的 git，或命令里出现 `GIT_PAGER`、`PAGER` 时的 git（分页器是一个程序；
  `GIT_PAGER=cat`、空值和 `--no-pager` 可以）；`sed` 的 `w`/`W` 和 `s///w`、`find -fprint`/`-fprint0`/`-fprintf`/`-fls`、`diff --output=`、
  `sdiff -o`、git 的 `--output=` 写的文件照写目标规则查；`sed` 的 `e` 命令和 `s///e`（执行程序）一律拒绝，`sed -f 文件`（守卫读不到脚本）在任务有 paths 时拒绝。
- 在 LANES.toml 里没有定义的 lane，仍然会得到针对它的 handoff 和 work 文件夹（已存在的那些）的 `--add-dir`。
- 对于在 LANES.toml 里定义的 lane（R7）：它的 `add_dirs` 中每个存在的目录都会作为 `claude --add-dir DIR` 传入
  （默认：这条 lane 的 handoff 和 work 文件夹），这样 worker 写 handoff 时就不会遇到 "Read outside the
  working directories" 提示。只要 `pai round l2 LANE --check` 有错误，launch 就拒绝（退出码 1，什么也不启动）；
  `--allow-stale-l2` 仍然启动它，并把每个问题打印成 `ALLOWED`。

- 在 worktree 里打开这条 lane 的 tmux 窗口。如果这一轮的 tmux session 不存在，就创建它。
- 窗口运行一个 login shell，`$SHELL -lc 'claude --remote-control --name "<PROJECT>
  <ROUND> <LANE>"; exec $SHELL -l'`。Claude 退出之后 shell 还在，所以 `status` 显示的是
  `exited`，而不是一个消失了的窗口。
- 不带 `--write` 时它只显示命令和 tmux 动作。
- Claude 还在运行的窗口绝不碰。只剩 shell 的窗口会原地重启（`respawn-pane`）。
- **Folder trust**：如果 dialog 出现，launch 报告 `TRUST` 并给出要 attach 的窗口，
  然后退出码 1。它从不回答这个 dialog。

`--paste-prompt` 默认关闭。给了它时，launch 会粘贴这条 lane 渲染好的 prompt 文件：
- 只有当文件的 sha256 仍然等于 ROUND.json 里的 `prompt_sha256` 时；
- 只有当 Claude 是 `idle` 时；
- 作为一次 bracketed paste（`swarm/panes.py`），再经过第二次检查后按一次 Enter。

每一步都记录在 `<work_dir>/round-dispatch.json` 里，用 dispatch.py 的词：
`sending` → `typed` → `sent`，或者 `unknown`。

- **任何**针对同一文本的记录都是最终的。prompt 绝不会粘贴两次，而 `unknown` 的记录需要有人去看这条 lane。
- trust dialog 在屏幕上时什么都不粘贴：这些按键会回答它。
- 如果在粘贴和 Enter 之间 trust dialog 出现，或者 Claude 进程变了，就不按 Enter，记录变成 `unknown`。

### tmux 版本和 bracketed paste

多行的 prompt 必须作为一次 bracketed paste 到达；否则每一行都可能被单独输入。pane 里的程序是否请求了 bracketed paste，只有 **tmux 3.8
及以后**才能报告（`#{bracket_paste_flag}`）。tmux 3.6（Ubuntu 和 WSL 上的版本）和
3.5a 不能。

| tmux | launch、inject 和 `next --send` 怎么做 |
|---|---|
| 3.8 或更新 | 用 tmux 的回答。如果 tmux 说 bracketed paste 是关的，它们就拒绝（`--allow-unbracketed` 可以覆盖）。 |
| 低于 3.8 | 从程序推断。如果 `#{pane_current_command}` 是 `claude`、`node` 或 `codex`，或者 round status 在 pane 的进程树里找到了这条 lane 的 Claude 进程，它们就发送。由 `pai round launch` 启动的 lane 在 login shell 下运行 claude，所以 pane 命令读到的是 `bash`，由进程树来决定。其他任何程序都会被拒绝，除非用 `--allow-unbracketed`。 |

它是怎么判定的，会随每次发送记录下来，即 ROUND.json 事件和
`round-dispatch.json` 里的 `bracketed_by`。取值有 `reported by tmux`、`inferred from the command name (…)` 或
`--allow-unbracketed (…)`。`--dry-run` 也会打印它。只要程序请求了，tmux 仍然会发送 bracketed-paste
标记，所以对 Claude Code 来说，这个推断在线路上不改变任何东西。它只是让 pai 不再拒绝。

测试覆盖了两条路径。`test_round_launch` 和 `test_round_inject` 对真实的
tmux 运行一次，再通过一个包装器运行一次（`LaunchTmux36`、`InjectTmux36`），这个包装器的 `tmux -V` 说是 3.6，
并把 `#{bracket_paste_flag}` 清空，就像 3.6 那样。

### 无头运行：没有终端，也没有信任框

`--headless` 在 lane 的 worktree 里用 `claude -p --output-format stream-json --verbose` 跑一次并等它结束：默认在前台；加 `--detach --write` 就由 pai 放到后台（见下面“无头放后台：`--detach` 和 `pai round wait`”）。用在没人能回答交互窗口的机器上。

| | |
|---|---|
| prompt | ROUND.json 的 `prompt_file` 走标准输入；sha256 对不上就拒绝 |
| 守卫 | 总是挂上（`--settings`，同一套 hook）；`--no-guard` 被拒绝 |
| 预算 | 必须给：`--max-budget-usd N`，或 round.toml 的 `[headless] max_budget_usd`；传给 claude。数字由 owner 定 |
| 权限模式 | lane 的 `permission_mode`，否则 `acceptEdits`；绝不加绕过权限的参数 |
| MCP | 总是 `--strict-mcp-config`，**没有关掉它的开关**：不加载任何 MCP 服务器，不管用户自己的 Claude 设置里配了什么。round.toml 的 `[headless] mcp_config = "/绝对/路径.json"`（owner 写的、只列允许的服务器的文件）会加 `--mcp-config` 指向这一个文件；文件不存在、不是 JSON、不是对象，就在启动任何东西之前拒绝 |
| allow 规则 | PAIR12 起（O14）每次无头运行默认放行四条只读规则，即 `swarm/round_headless.py` 里 `DENY` 旁边的 `DEFAULT_ALLOW`：`Bash(git apply --check:*)`、`Bash(git status:*)`、`Bash(git log:*)`、`Bash(git show:*)`（不含 `git diff`：给它仓库外的路径就能打印用户能读的任何文件，而守卫只判写不判读；没有写、提交、推送或联网的命令；守卫 hook 照样判每一次调用）。round.toml `[headless] allowed_tools` 里 owner 的规则在前，后面接 owner 没写的默认规则（一起以 `--allowedTools` 传；预览一行是 `allow    N built-in read-only rule(s) and M from round.toml [headless] allowed_tools: …`，被 deny 覆盖的默认规则标 `(default; also denied: no effect)` 或 `(default; covered by deny RULE: no effect)`；要停掉某条默认规则，就把它加进 `disallowed_tools`）。除了默认规则，owner 不写就没有别的放行；round.toml 一条放行规则都没写时预览会警告（`no allow rule in round.toml (only the read-only defaults)`） |
| deny 规则 | 总是 `--disallowedTools`，带内置清单：`git apply --check` 会写文件的几种写法（`--apply`、`--index`、`--cached`、`--3way`、`-3`、`--reject`、`--intent-to-add`、`--build-fake-ancestor` 和它们的缩写；守卫也会拒这些，`-3` 和别的短选项连写时只有守卫拒），加上和 NAS runner 一样的 20 条：`WebFetch`、`WebSearch`、`Bash(git push:*)`、`Bash(git remote:*)`、curl、wget、ssh、scp、rsync、sudo、su、`rm -rf /`、`rm -rf ~`、crontab、systemctl、docker、`pip install`、`npm install`、printenv、env（守卫 hook 不管联网；这份列表只挡这些工具和命令前缀，**不是沙箱**：放行了的 `Bash(python3:*)`、`node` 等解释器、`git fetch`/`git clone`、`gh` 的读操作等仍能联网，所以除非你接受这一点，别把这类规则写进 `allowed_tools`）。round.toml 的 `[headless] disallowed_tools` 只能**追加**，不能通过配置去掉内置的（要去掉就改 `swarm/round_headless.py` 的 `DENY`：有意如此）。变长参数 `--allowedTools`、`--disallowedTools`、`--mcp-config` 后面各跟一个开关，`--resume` 时也一样。预览多印 `MCP` 和 `deny` 两行，ROUND.json 的 `headless-start` 事件记 `mcp_config`、`deny_builtin`、`deny_extra`。`allowed_tools` 里和 deny 重合、或比 deny 的 `Tool(prefix:*)` 更窄的规则（`Bash(curl https://x:*)` 对 `Bash(curl:*)`）不起作用（deny 优先），预览会标 `(also denied: no effect)` 或 `(covered by deny RULE: no effect)`；比 deny 更宽的规则不标。**只管无头**：有窗口的 launch（owner 看着的）不变 |
| 拒绝启动 | 这条 lane 在 tmux 里已有 Claude、已有一个无头运行、L2 过期、codex lane、claude 明确说自己没登录（见下面“登录检查”） |
| 记录 | `<work_dir>/headless/<时间>.json` 和 `.err`；费用追加到 `<work_dir>/usage.jsonl`（`pai round budget` 会算）和 ROUND.json 的 `headless`；没有结果时费用记 `UNKNOWN` |
| `--resume` | 用 `claude --resume <上次 session>`，发最新 RESTART.md 的续跑消息；只计比上次多出来的费用 |
| `--timeout` | 默认 7200 秒；必须是大于 0 且不超过 2000000（约 23 天；更大的值在 claude 起来之后才报错）的数（`-1`、`0`、`nan`、`inf` 在开跑前就被拒，退出码 2；一次多条时一条都不开）；超时先对整个进程组发 SIGTERM，`--grace` 秒后再 SIGKILL；Ctrl-C、SIGTERM、SIGHUP 也一样（pai 被 SIGKILL 时拦不住，claude 会继续跑） |
| `--grace` | 默认 30 秒（0 = 不等；负数或非有限数在开跑前就被拒，退出码 2）：超时或中断时 SIGTERM 到 SIGKILL 的间隔；再中断一次就跳过等待。随后写 `<时间>.partial.md`（git status 和相对 base 的 diff、最新 checkpoint、`.err` 尾部、回收清单），外加一节“claude 做到哪了”：assistant 事件数（流里一条消息按内容块拆成多行，所以不是 claude 的轮数）、工具调用次数、最后 10 次调用的工具名（不抄参数）、最后一段 assistant 文字的前 500 字，都从输出文件读 |
| 私有 TMPDIR | 每次运行有 `<work_dir>/headless/<时间>.tmp/` 和 `PAI_RUN_ID`；结束时，本用户带这个 `PAI_RUN_ID` 的进程被结束，socket 在其中的 tmux 服务器用 `-S` 停掉，目录删除。清空了环境变量的进程找不到 |
| worker 环境 | claude 不带调用者的配置：除 launch 自己设的 `PAI_RUN_ID` 和调用者设了的 `PAI_BUILD` 外，没有任何 `PAI_*` 变量，也没有 `VAULT`，所以 worker 里跑的测试或脚本顺着 `PAI_ROUND_HOME`、`PAI_ROUND_CONFIG`、`PAI_CONFIG` 找不到协调者的真实配置和 vault。守卫钩子不需要它们（命令行和 settings 文件里都有），`--detach` 的后台 launcher 仍保留这些变量，只清它起的 claude。PAIR12 起 claude 还会拿到私有的 `PAI_SWARM_HOME=<本次运行的 TMPDIR>/pai-swarm`（worker 里的 pai 绝不用真实的 `~/.cache/pai-swarm`：JEV 用量账本和 worktree 锁）和空的 `XDG_CONFIG_HOME=<本次运行的 TMPDIR>/xdg`（0700），所以它跑的 pai 读不到 `~/.config/pai/round.toml` 和 `config.toml`；两者在运行结束时随 TMPDIR 一起删掉。`HOME` 不变（其他跟随 `XDG_CONFIG_HOME` 的工具，例如 git 的 `~/.config/git/config` 和 gh，也看到空目录）。`PAI_NO_GIT_POINTERS` 是 worker 所在仓库的 Git 目录：它跑的 pai 不跟随这个仓库的 `pai.*` 键（`pai.config`、`pai.roundconfig`、`pai.workbenchhome`，指向 owner 的文件），`pai init` 也拒绝改它们；别的仓库的键照常生效，同一项目的另一个 clone 也算别的仓库。它防误用，不是屏障：worker 可以把它去掉 |

`pai round status` 在 lane 下面显示 `headless: N run(s)、费用、最后退出码`。**只用假 claude 测过**：真的 Claude Code 是否遵守 hook 和上限、续跑时费用怎么报、这个权限模式下能跑哪些命令，要 owner 试。

### 登录检查：启动前先问 `claude auth status`

2026-12-13 有一台机器上 claude 的登录过期了，`pai round launch --headless --detach` 照样启动，几秒后零花费退出。PAIR19 起，启动前先问一次，预览和带 `--write` 都问（输出里的 `sign-in` 行）：

- **`claude auth status` 明确说没登录**（`{"loggedIn": false}`）：拒绝启动，什么都不起，退出码 1，提示 `claude auth login`。多条线（`L1 L2 ... --detach`）**只问一次**，后台各运行不再问；被拒时一条都不起。单条 `--detach` 由它要起的那个运行自己拒绝，文字和退出码相同。
- **查不出来**（旧版 claude 没有 `auth status`、超时、输出不认识、找不到 claude）：打印 `sign-in  could not be checked (...); starting anyway`，照样启动。问话在 `swarm/round_headless.py` 的 `SIGNIN_TIMEOUT`（5 秒）后放弃。
- **设了凭据变量**（`CLAUDE_CODE_OAUTH_TOKEN`、`ANTHROPIC_API_KEY`、`ANTHROPIC_AUTH_TOKEN`、`CLAUDE_CODE_USE_BEDROCK`、`CLAUDE_CODE_USE_VERTEX`、`CLAUDE_CODE_USE_FOUNDRY`；空值不算）：claude 不用 `claude auth login` 也能跑，而 `auth status` 对这些变量什么也不说，所以**不问**，也不会因登录而拒绝。只看变量在不在：值不读、不打印、不记录（输出里只写变量名）。变量有没有效不检查。
- **这一轮里某条线上一次运行因登录而结束**（`headless` 事件里的 `reason.login`，即 claude 的 `authentication_failed` 标记），而且之后整个轮次没有成功的运行（退出码 0 且不是 failed）：预览多一行 `sign-in  note:`，点出那条线。只是提醒，不拒绝（登录可能已经修好了）；下一次成功运行后就不再出现。
- claude 自己的回答从不打印、不保存：里面可能有账号信息。

**这不保证什么。** 只挡“claude 明确说没登录”这一种。登录**已过期且不能续**时 `claude auth status` 怎么回答，没有对真的 claude 验证过；它可能在真正发请求之前仍报 `loggedIn: true`。那样的启动照常开始，运行立刻结束，和以前一样；结束报告会写明原因（`login    claude's sign-in on this machine is not valid ...`），下一次预览会带上面的提醒。不要把这个检查理解成“挡住所有过期”。测试只用假 claude，没有跑真的 `claude auth status`。

### 无头放后台：`--detach` 和 `pai round wait`

不加 `--detach` 时无头 launch 在前台一直等到 claude 结束；调用方有时间限制（工具的后台命令、ssh 会话）就得自己放后台。加 `--detach` 由 pai 来放：

```
pai round launch LANE --headless --max-budget-usd N --detach --write
pai round wait [LANE ...] [--timeout SECONDS]
```

- `--detach` 只能和 `--headless --write` 一起用；别的组合（预览、窗口 launch，含带 `--paste-prompt` 的）退出码 2，什么都不起。
- 它在**自己的会话**里（`setsid`：没有控制终端，调用方的 SIGHUP 到不了它）起同一个 `pai round launch LANE --headless --write`（选项、检查都一样），标准输入是 `/dev/null`，自己的输出写到 `<work_dir>/headless/<时间>.detach.log`。**等到这次运行拿到线的锁、写了 `headless-start` 和心跳后返回 0**，打印后台 pid、输出文件、`.err` 文件、日志文件和 `pai round wait` 那一行。调用方走了，运行照跑：照记花费、照回收，超时或被中断后照写部分报告。
- 开跑前就被拒（轮次暂停、线的锁被占、没有预算、L2 过期、提示词变了……）：打印和前台一样的拒绝原因，退出码相同且非零，不留后台进程，日志删掉；`--detach` 这次新建的 `headless/` 目录也删掉（原来就有的保留）。120 秒内没开跑的后台进程会被结束（先 SIGTERM，再过 10 秒 SIGKILL）并拒绝，日志保留并点名。“开跑”指线的锁被占且心跳已写；心跳写不进去时（它只是显示，从不拦运行），锁被占加 ROUND.json 里多了一条 `headless-start` 也算开跑，所以调用方不会结束一个已经开跑的运行，输出里会说心跳没写成。
- `pai round wait` **只读**：不写 ROUND.json、锁或心跳。心跳没有 `ended_at` 且启动者还活着，或别的进程持有 `headless.lock`（用立刻释放的共享 flock 探测，不创建文件），都算还在跑。等到列出的每条线的运行都结束（不写线名：现在正在跑的所有线；一条都没有就说一声，退出 0；点了名但没在跑的线，立即按它最后一次记录报告），每半秒看一次。每条线按 ROUND.json 里这次运行的记录打印和前台 launch 结尾一样的几行（`ended`、`cost`、`reaped`、`partial`，出错时还有 `reason`（claude 的原话）和登录失效时的 `login`），再说交接目录里有没有 `DONE`。
- `wait` 的退出码：**0** 每次运行都正常结束；**1** 有运行失败（被停、退出码非零、没有 result、`is_error`）、ROUND.json 里没有记录，或花费 `UNKNOWN`；**2** `--timeout` 到了（运行不受影响，仍在跑的线会点名）或命令写错（线名不存在、`--timeout` 不合法）。已结束的线在超时时也会打印。
- `wait` 对每条线也打印这次运行的 `refused` 行（见下面“被拒的工具调用”）。

#### 一次开多条线

```
pai round launch L1 L2 ... --headless --max-budget-usd N --detach --write
pai round wait [--timeout SECONDS]
```

- 线名写在选项前面。多条线必须带 `--headless --detach --write`（前台没法同时跑多条），否则退出码 2、什么都不起；线名重复或不存在也一样。一条线的行为和以前完全一样（批只用于两条以上）。
- **开跑前全开或全不开。** 先按每条线自己开跑时的检查把所有线检查一遍（轮次暂停、线的锁被占、没有预算、L2 缺失或过期、提示词变了、worktree 缺失、窗口里已有 Claude）。有任何一条会被拒，就一条都不开：逐条打印原因（`REFUSED  线名: ...`，没问题的线打 `ok  线名`），最后一行 `nothing was started`，退出码 1。
- 都通过后一条接一条地开，每条和单独 `--detach` 一样（自己的锁、预算、暂停、L2 检查在它自己的进程里再做一遍；各打印后台 pid、输出文件、`.err`、日志文件）。检查之后某条开不起来（中间有东西变了）：已开的照跑，输出点明 `started` 和 `NOT started` 的线，退出码 1。
- 最后一行是给已开的线的一条 `pai round wait L1 L2 ... --round-file F`；不写线名的 `wait` 等全部。

#### 5 小时和每周额度读数（`quota`）

claude -p 会在 stream-json 输出里用 `rate_limit_event` 行自报账号的 5 小时和每周额度用量（`rate_limit_info.unifiedWindows.five_hour` 和 `seven_day`：`utilization`，0.32 即 32%；`resetsAt`，Unix 秒；`status`）。`pai` 从本轮每条线的 `<work_dir>/headless/*.jsonl` 里读这些行（`round_budget.quota_latest`）。不向任何服务器查询，不读凭据。

- **这是 claude 报的整个账号的数，不是这一轮或这条线花的**：同一账号的其他会话也在里面。事件本身没有时间，所以读数的时间取它所在日志最后一次写入的时间（运行在事件之后继续的话，事件实际比这个时间早）。
- **取哪一条**：最后写入、并且含可用事件的那份日志胜出，其中最后一个可用事件为准。一个窗口要有有限的 `utilization`（0 到 1）和合理的 Unix 时间 `resetsAt` 才可用；缺失、是字符串、是布尔、超范围、格式变了，该窗口都算“不知道”，不猜、不报错。重置时间已过的窗口标为**过期**：照样显示，但绝不用来拒绝启动。
- **`status`、`budget`、`wait`** 有读数时各多打一行，没有读数时什么也不多打（输出和以前相同）：
  `  quota    5 h 32% (resets 2026-12-13 17:00 UTC), week 13% (resets 2026-12-17 10:00 UTC); read 2026-12-13 15:58 UTC from lane alpha; claude's figure for the whole account, not this round's use`
  （`wait` 在各线摘要之后只打一次，且只在各线都结束时打；`--timeout` 超时退出时不打）。读数只来自磁盘上已有的日志，可能是几个小时以前的：没有任何东西会去向 claude 要新的。`status --json` 和 `budget --json` 多一个键 `quota`（`scope`、`lane`、`read_at`、`output`、`status`、`five_hour` 与 `seven_day`：`{used_percent, resets_at, expired}` 或 null）；没有读数时没有这个键，已有字段不变。
- **`--stop-at-5h PERCENT` 和 `--stop-at-week PERCENT`**（跟 `--headless` 用；百分数大于 0、至多 100，写 `92` 或 `92%` 都行；round.toml 里没有对应设置）：最新的、没过期的读数达到这个百分数就拒绝启动（退出 1，什么都不启动，打 `REFUSED: quota: ...`，写明读数、读的时间、来自哪条线、窗口什么时候重置）。没有读数、窗口不明或已过期，照常启动，并打一行 `quota    --stop-at-5h 92%: usage unknown, ...; not blocking`。已经在跑的运行不会被动，也没有任何东西会自己停一条在跑的线。
- **一次开多条线**（`launch L1 L2 ... --detach --write --stop-at-5h N`）：额度线不属于“全开或全不开”的预检。每条线启动前再问一次；一旦达到，剩下的线不再启动，输出列出它们（`not started  L2 L3: the quota line was reached ...`），已经开了的继续跑，退出 1。
- **因额度用尽而结束的运行**：一次运行最后一个 `rate_limit_event` 的 `status`（事件的或某个窗口的）是 `allowed`、`allowed_warning` 以外的字符串时，运行结束的摘要写
  `  quota    USED UP: claude reported status rejected for five_hour; resets 2026-12-13 17:00 UTC; continue with: pai round launch LANE --headless --resume --max-budget-usd N --write --round-file F`。
  同样的内容在 `headless` 事件里（`quota_exhausted: {window, status, resets_at, resume}`）、`pai round wait` 里，以及在更新的运行开始之前的 `pai round status` 里（一行 `quota used up: ...`；`--json`：`lanes[].headless.quota_exhausted`）。只看这个字段：结果文字里的字眼（“usage limit reached”之类）一律不算。`allowed_warning` 是 claude 的预警，不是结束。**检查用的真实日志里没有这种事件**（451 条 `allowed`，4 条 `allowed_warning`）；测试里的 `rejected` 事件是按字段含义造的。

#### 被拒的工具调用

无头运行结束时，pai 从 `stream-json` 输出里（标了 `is_error` 的工具结果）数 claude 被拒的工具调用，分四类：**guard**（`pai-swarm guard:`）、**permission**（Claude 权限层：`Permission to use ... has been denied`）、**classifier**（`auto mode classifier`）、**builtin**（Claude Code 自带的安全拦截：`Permission for this command was denied by a built-in Claude Code safety check`；计数里只在有时才显示 `, builtin N`）。前台结束摘要、`pai round wait`、ROUND.json 里的 `headless` 事件（`refused: {guard, permission, classifier, builtin, first, file}`）和部分报告（“Refused tool calls”一节）都带它。

```
  refused  guard 2, permission 1, classifier 0
           1. guard: `git push` is disabled for pai-swarm workers [Bash]
```

- 没有拒绝写 `0`。在加这项计数之前记下的运行没有 `refused`，也不打印这一行。
- 列前 3 条原因，各截到 120 字。原因只取拒绝文本，不带命令（权限层的拒绝只写工具名）；像凭据的文字（`sk-...`、32 位以上的长串、`NAME_KEY=value`、`Authorization: Bearer ...` 等带凭据的头、键加像值的东西（`password=x`、JSON 的 `"password": "x"`、`password hunter2`、`secret: x`）、`--token ...` 之类的选项（带空格的引号值也算）、`curl -u user:pw`、`mysql -pSECRET`、`scheme://user:pw@host`）换成 `[redacted]`；只有词没有值的自由文字（`reading the secret store is not allowed`）原样保留。这只是读输出流的计数，不是第二道守卫；真 claude 拒绝文字的实际措辞没拿真 claude 验证过（只用替身）。
- 32 位以上的密钥字符串照遮，但路径段（旁边有 `/`）、文件名（后面跟 `.扩展名`）、没有数字且不是大小写混合的标识符不遮；`sk-`/`pk_` 要有分隔符，且不在路径里命中。独立出现、带 `/` 的 base64 密钥不会被这条长串规则遮（已知局限）。
- **`<run>.refusals.jsonl`**：写在这次运行输出旁（`<work_dir>/headless/`），运行结束时写；没有拒绝就是空文件。一行一次拒绝：`kind`、`reason`（整行，已遮挡，最多 2000 字）、`command`（被拒的那次调用，已遮挡，最多 4000 字；没有命令的工具写文件或模式）、`tool`，流事件带时间戳时才有 `at`；之后是 `command_full`：完整命令，已遮挡，最多 8192 字，超过时另有 `command_full_cut`（截掉的字数）。没有 `command_full` 的旧记录照旧能读。ROUND.json 的 `refused.file` 是它相对该线 `work_dir` 的路径（写不了是 `null`）。
- **`pai round wait --refusals`**：每条线的摘要之后，写 `  refusals N` 和每一次拒绝：`    1. [kind] 原因`，下一行 `       Bash: 命令第一行  (K lines)`（第一行最多 300 字）。命令里有 heredoc（`<<EOF`、`<<-EOF`、`<<'EOF'`）时，这一行下面再列出真正执行的其余各行（每行最多 300 字），每段正文的位置写 `(here-document: N lines not shown; --full shows them)`；找不到结束行的 `<<` 什么都不藏。单行命令、没有 heredoc 的多行命令，输出和以前一样。加 `--full` 显示每条命令全文，不截行（不加 `--refusals` 也会列出拒绝）；原命令超过 8192 字时末尾写 `(N more characters were cut when the refusal was recorded)`。先读 jsonl，没有就读输出文件。不加这个选项，输出和以前一样。
- **交接完整性检查**（`pai round wait`）：这条线的 `DONE` 在时，`patches/N.patch` 与 `commit-messages/N.txt` 要一一对上，`NEXT-PR.md` / `RESULTS.md` 里提到的 `patches/…`、`commit-messages/…`、`proposals/…` 文件（`$HANDOFF/…` 或相对路径；`patches/N.patch` 这样的占位符、通配符、别的目录的路径不查）都要在。缺了就打一行 `  handoff  INCOMPLETE: commit-messages/1.txt missing (named in NEXT-PR.md)`（最多 10 行，其余写 `...and N more`）。默认不改退出码；加 `--strict-handoff` 才退出 1。路径在全角标点（`（）、。，；：「」『』《》！？` 及同一区段的其他符号）、弯引号、破折号（`——`）和 `·` 处截断，跟英文标点一样，所以 `commit-messages/1.txt（标题` 指的是 `commit-messages/1.txt`；扩展名后面紧跟的汉字也截掉（`patches/1.patch里`），`proposals/N-*.patch`、带 `…` 的名字是模式，不查。`commit-messages/N.txt` 也可以和 `proposals/N.patch` 或 `proposals/N-*.patch` 配对。复核线（交接目录里有 `REVIEW.md`）的补丁放在 `proposals/`：没配上对的补丁或 commit message、`proposals/*.patch` 旁边既没有 `.md` 也没有 commit message，都只打 `  handoff  note: …`，不算不完整；`NEXT-PR.md` / `RESULTS.md` 点名而不存在的文件仍然是缺口。
- 轮次文件用 `--round-file F`，或以 `.json` 结尾 / 是轮次目录的参数，否则同其他命令用 `$PAI_ROUND` / 最新的打开的轮次。
- **只用替身 claude 测过**，和无头运行本身一样。

## pai round next

```
pai round next LANE [--send [--queue-ok] [--no-enter]]
```

根据这条 lane 最新的 `cp-*/RESTART.md` 构造一条简短的恢复消息，找不到时退回到
`<work_dir>/RESTART.md`。消息写明这个文件和它的 sha256、下一个 ID（取自
"下一个是 R6-XXX-NNN"），以及这条 lane 的 queue。它会被打印出来。`--send` 通过
`pai round inject` 发送它（同样的检查、记录和 Enter；`--no-enter` 只粘贴）。这条 lane 有未处理批注时，stderr 上多一行写明有几条和
`pai agents notes draft` 命令；批注不会加进消息里。整轮（`_round`）的未处理批注另有这样一行。

## pai round stop

```
pai round stop LANE [--wait SECONDS] [--exit-wait SECONDS] [--write]
```

干净地结束一条 lane 的 worker session（R7-RUL-026）。不带 `--write` 时它只打印计划。它根据 `pai round status` 读到的数据（绝不看屏幕文字）检查：这条 lane 最新的 checkpoint 已经 seal 且 `SEAL.json` 仍然匹配；Claude 是 idle 且输入框为空
（没在工作、没有 dialog、没有 owner 草稿）。然后它通过与 `pai round inject` 相同的、带保护且有记录的粘贴发送 `/exit`，等到 pane 下没有 Claude 进程在运行，关闭 tmux 窗口，并记录这次 stop（这条 lane 的 `events`
和 COORDINATOR-LOG.md）。Claude 已经退出的 lane，只是把它的窗口关掉。它从不给正在运行的 Claude 发信号：如果它在 `--exit-wait` 之内没有离开，窗口保留，退出码是 1。

## pai round pause、pai round resume

```
pai round pause [ROUND.json | --round-file ROUND.json] [--now] [--no-stop-message] [--lock-wait SECONDS] [--wait SECONDS] [--exit-wait SECONDS] [--write]
pai round resume [ROUND.json | --round-file ROUND.json] [--lock-wait SECONDS] [--write]
```

把整轮暂停下来：不再启动或发送任何新工作，并请每条正在干活的 lane 做完手上这个 Block 就停。例如 owner 想把剩下的用量留给别的事。两条命令不带 `--write` 时都只打印将做什么。

`pause --write` 在 ROUND.json 里加上 `pause`（`paused`、`paused_at`、`mode`：`finish-block` 或 `now`，`pending`：暂停那一刻还在跑或刚启动的 lane，`done`：其余 lane 里最新 checkpoint 已封存且 queue 里没有进行中条目的，`resume_plan`，`stopped`，`stop_message`），记日志（COORDINATOR-LOG.md），最后给一段很短的总结。暂停期间：

- 拒绝，什么都不发、不启动（退出码 1，`REFUSED: round R is paused ...`）：`launch --write`（包括 `--headless`、`--paste-prompt`）、`inject`（包括 `--no-enter`）、`next --send`，以及往这一轮里 `new --write`。正在等 lane 空出来的发送同样什么都不发（见下面的派工锁）；
- 照常可用：预览和 dry run（`launch`、`inject` 的会多一行 `paused`）、不带 `--send` 的 `next`、`inject --clear-draft`、`l2 --write` 和 `prompt render --write`（只写文件）、`stop`、`answer`（owner 的命令），以及所有读取和收取的命令：`status`、`collect`、`report`、`brief`、`metrics`、`budget`、`integrate`、`prplan`、`web`、`log`、`close`；
- `status`、`report`、`brief`、BOARD.md、vault 笔记（这一轮的、每条 lane 的、以及 `PAI/Home.md` 里这一轮那一行）和 `pai round web` 的页面都会写明已暂停；`status` 还会打印已做完的和恢复顺序；
- `status --watch` 是 PAI 唯一的重复任务：还有 lane 在跑时照常刷新，之后再写一次笔记就停住，直到 resume。停住期间笔记里的 `updated` 会变旧。PAI 不安装任何定时器：你自己配的 cron、跑别的东西的 systemd unit、keep-awake，由你自己停、自己开回来。

### 停下指令

`pause --write` 写入暂停的同时，给每条正在干活的 lane 发一条固定消息（以 `【PAI 停下指令】` 开头）：做完手上这个 Block，封存它的 checkpoint，写 RESTART.md，停下等待，不要开始下一个 Block。它走和 `inject --queue-ok` 相同的有守卫、有记录的粘贴（Claude 忙时排队）。

**这是请求。** 没有任何东西强制执行：正在跑的 lane 不会被打断，`pai queue` 和 `pai handoff seal` 也不看暂停状态。`worker-base` 模板（版本 6）要求 worker 照做；用旧模板或你自己的模板渲染出来的 prompt，只有消息本身。真的 Claude 什么时候读到排队的消息、读到后是否在这个 Block 之后停下，**没有试过**；测试用的是替身。lane 实际怎么做，看 `pai round status`。

- 应发给每条正在干活的 lane（运行中、有排队消息、停在弹窗上、正在无头运行）。空闲的 lane 不发；后面没有 Block 的 lane 也不发：最新 checkpoint 已封存，并且有 queue 时没有进行中和 todo 的条目，没有 queue 时 checkpoint 名为 `final...`。一个例外：这样的 lane 如果正在干活，并且在那个 checkpoint 封存之后又收到过消息（`inject`、`next --send`），就是在返工，照样发。封存之前发出、封存时还排着队的消息不算。
- 写入暂停时空闲的 lane 不发。如果之后被它自己的东西唤醒（例如放在后台的命令结束），它按自己的 prompt 继续；没有用真 Claude 试过。过后再看一次 `pai round status`。
- 收不下的 lane 什么都收不到：输入框里有没发出的文字（绝不覆盖）、停在弹窗上、`--wait` 时间内输入框没出现、或正在无头运行（它不收消息，到预算上限或 `--timeout` 才结束）。暂停照样生效，输出和记录里写明是哪条 lane、为什么，退出码 1。
- 记录里的 `stop_message`：`requested`、`text`，以及每条被要求停下的 lane 一项：`lane`、`state`（`sent`：已粘贴并按了回车；`not-sent`；`unknown`：可能到了也可能没到，去看那条 lane）、`queued`、`detail`、`at`。
- 每次暂停只发一次。暂停一个已经暂停的轮次什么都不发，发送失败的 lane 也不重发（先 resume 再 pause，或自己去看那条 lane）。
- `--no-stop-message` 不发：正在跑的 lane 按自己的 prompt 继续（用 `worker-base` 时会做完整条 queue）。
- 没封存就空闲下来的 lane，暂停期间没法给它发消息：要先 resume。

### 派工锁

`launch --write`（交互和 `--headless`）、`inject`、`next --send`、以及对已有轮次的 `new --write`，从最后一次查看暂停状态起，到会话启动或回车按下为止，持有 `ROUND.json.dispatch.lock`（无头运行：只到 claude 启动，不含整个运行期；交互 launch：直到 pane 里看得到它的 Claude，最多 10 秒；发送：不含等 lane 空出来的时间）。`pause --write` 和 `resume --write` 拿同一把锁。所以暂停写入之后，这些命令不会再启动会话或发出消息。pause 遇到正在进行中的命令时等它结束，并把它启动过或发过消息的 lane 列进 `pending`（刚收到消息的 lane，`pause --now` 不会结束它的会话）。同一条 lane 的两个 launch 撞在一起时，后一个什么都不启动；超过这 10 秒才出现的 Claude，管不到在这之后才开始的 launch。超过 `--lock-wait` 秒（默认 60）就放弃，退出码 1，说明是谁拿着锁（命令、lane、pid、从何时起），什么都不写；其他命令同样最多等 60 秒。用的是 `flock`，进程死掉锁自动释放。它只管同一台机器上的这些 `pai round` 命令：管不到 `pai paste`、`pai run`、你自己敲的 `tmux send-keys`，也管不到旧版本 PAI 的命令。

### status、--now、resume

`status --json` 总是带 `paused` 和 `paused_at`，以及 `pending`、`done`、`resume_plan`（没暂停时为空）。暂停期间 `pending` 和 `done` 按各 lane 现在的状态读出来；`resume_plan` 是暂停时记下的顺序（`order`、`lane`、`action`：`accept`、`wait`、`send`、`restart` 或 `start`，`why`，`commands`；之后的 `pause --now` 如果停掉了会话，会重新记录它）。只要这一轮里有 lane 跑过无头，没启动过的 lane 的恢复命令就是 `pai round launch LANE --headless --detach --write`，不是开窗口的写法（`--paste-prompt`）。有 `DONE` 的无头 lane 只有在队列里没有 `doing` 条目时才是 `accept`；有的话，`pause`、`wait`、`report`、`brief`、`night` 都说“有 DONE，但队列里还有 N 条 doing”，不算完成。`pause` 是原样存下的记录，其中的列表是暂停那一刻的（之后的 `pause --now` 如果停掉了会话，会重新记录它们）。

`--now` 另外在发完停下指令之后，对每条 Claude 还在运行的 lane 走一遍 [`pai round stop`](#pai-round-stop)，检查一项不少。所以它只会结束已封存且空闲的会话，别的都不动：**它不打断、不杀掉正在跑的 lane**。这样的 lane（以及正在无头运行、停在弹窗上、输入框有没发出的草稿、没有封存 checkpoint、或 queue 里有进行中条目（更早封存的 checkpoint 盖不住它）的 lane）列为 `NOT STOPPED`，这一轮保持暂停，退出码 1；等它封存、queue 里没有进行中的条目后再跑一次 `pause --now --write`。

`resume --write` 结束暂停，按记录的顺序打印每条 lane 按现在状态该跑的命令。它自己不启动、不发送任何东西：要哪条自己跑。它会列出停下指令发给过哪些 lane：还排着队的指令收不回来，那条 lane 仍可能在做完当前 Block 后停下；等它空闲了再发下一条消息。停住的 `status --watch` 在下一次计时到点时恢复刷新。

两条命令都可以重复：暂停一个已经暂停的轮次（`--now` 又没有新东西可停时）、resume 一个没暂停的轮次，都什么也不写、不发。由预算线写下的暂停（见 `pai round budget`）在 `pause.reason` 里记 `"budget"`，在 `pause.trigger` 里记触发时的合计、门槛和花费未知的运行次数；`status` 和暂停摘要都会显示。

## pai round answer

```
pai round answer LANE --trust yes|no [--wait S] [--write]
```

owner 对某条 lane 的 folder-trust dialog 的回答，不需要打开 tmux（R7-RUL-035）。**由 owner 来运行它**：mastermind 和 worker 绝不
运行（`pai round status` 会在 NEEDS THE OWNER 下面打印准确的那一行）。不带 `--write` 时，它打印屏幕上显示的内容和它将按的键。
只有当刚好在发送前再次抓取的屏幕确实是同一个 Claude 进程的 folder-trust dialog 时，它才发送按键；permission 框、prompt、
输入框或缺失的窗口都是 `NOT SENT`。`yes` 按 `1` 和 Enter（"Yes, I trust this folder"），`no` 按 `2` 和 Enter（"No, exit"：Claude
退出）。之后再读一次屏幕：dialog 必须已经消失（或者 Claude 已经没了）。这个回答记录在 ROUND.json 里（这条 lane 的 `events`，kind 为
`answer`）和 COORDINATOR-LOG.md 里。

## pai round metrics

```
pai round metrics [LANE] [--json]
```

这条 lane 的 handoff 文件夹里，每个带 HANDOFF.md 的 `cp-*` / `final*` 文件夹的确定性行为指标（[BEHAVIOR-METRICS](https://github.com/WorldVanquisher/personal-ai-workbench/blob/main/docs/research/BEHAVIOR-METRICS.md)），不用 JEV，也不用网络（R7-RUL-037）：
`stop_ok`（完成了，或者是可恢复的停止）、`placeholders`（剩下的 `{{NAME}}`）、`handoff_complete`、`labelled_share`（带来源标签的数字）、
`next_pr_exec`，以及这一轮自己的 `totals_vs_queue`（Items 和 Totals 对照 checkpoint 时这条 lane 的 queue）、`next_pr_readable`
（`pai round prplan` 能读 NEXT-PR.md）和 `sealed`（SEAL.json 仍然匹配）。超出阈值的值是警告，绝不是失败；
退出码是 0。

## pai round brief

```
pai round brief [ROUND.json | --round-file ROUND.json] [--out FILE] [--max-tokens 2000]
```

给刚清掉上下文的 mastermind 的交接包。它包含：
- status 表；
- 还没回答的决策，带它们的 sha（来自 `DECISIONS.md` 和 ROUND.json 的
  `decision_sheets`）；
- COORDINATOR-LOG.md 的最后 10 行；
- 根据 status 推出的下一步（回答 trust dialog、`launch` 一条 exited 的 lane、
  `next` 一条有 RESTART.md 的 idle lane、`collect`）。

它的大小是估算的（每个 token 约 4 个 ASCII 字符，每个 CJK 字符一个 token），并打印在 stderr 上。超过 `--max-tokens` 时，它会缩小：先缩短决策，再减少日志行。

## pai round log

```
pai round log "DECISION" --why "REASON" [ROUND.json | --round-file ROUND.json]
```

owner 决定 PRM-D11 = C 把 mastermind 的日志发到 vault，每天一页：
- `PAI/log/<local date>.md` 是一个托管笔记（`pai_managed: log/1`）。它的 front matter
  `entries`（时间、轮次、决定、理由）是状态；下面的表格重复这些条目，供不用插件阅读。
- 如果这一页被手改过，PAI 就不再往里写，这个条目只写到索引里。
  owner 自己的 daily notes 绝不碰。
- 这一轮 state 文件夹里的 `COORDINATOR-LOG.md` 仍然是**索引**：每个条目一行，
  `- <UTC time> | 决定：… | 理由：… | 日志：[[PAI/log/<date>]]`。它只追加。
- 换行会被折叠，`|` 会被替换，所以每个条目都保持一行。

`pai round brief` 显示**最近两个每日页面**里的最后 10 个条目。没有每日页面时，退回到索引。

## pai round close

```
pai round close [ROUND.json | --round-file ROUND.json] [--only-re RE] [--all-worktrees] [--write]
```

1. 它先为每条 lane 打印验收清单：状态、干净的 worktree、分支上的 commit、带 HANDOFF.md、NEXT-PR.md 和 SEAL.json（或更旧的 SHA256SUMS）的最新 checkpoint，以及空的
   queue。清单只提供信息；它不做任何决定。无头运行过的 lane 查的是它该交的东西：运行已经结束（锁是空的）、最近一次运行退出码 0 且花费已知、
   worktree 干净、有 RESULTS.md（复核 lane 是 REVIEW.md）、有 DONE、交接没有缺口（和 `pai round wait` 同一个检查）。还在无头运行的 lane，worktree 保留。
2. 然后它按 r6-worktrees.sh 的规则回收 worktree。候选是这一轮的 lane worktree；带 `--all-worktrees` 时，是这一轮仓库的每个 linked worktree。
   - 绝不动 main checkout，也绝不动别的 clone 的 worktree。
   - `--only-re`：不匹配的路径保留。
   - 同一个 Agent Inbox 里另一个 **open** 的轮次的 worktree 受保护。
   - 文件夹缺失：清掉它的记录。
   - 有未提交或未跟踪的修改：保留并列出（绝不 `--force`）。
   - 有进程的工作目录在 worktree 里面（/proc）：保留并点名。
   - 否则 `git worktree remove`。**分支绝不删除。**
3. 带 `--write` 时，一旦没有 lane worktree 剩下，ROUND.json 就得到 `status: closed`，并且
   把一份副本放进 `archive/ROUND-<time>.json`。

退出码：没有任何东西会被保留时是 0，否则是 1。

## pai round budget

```
pai round budget [--remaining USD] [--per-item USD] [--add LANE USD --note TEXT] [--no-write] [--json]
```

对每条 lane，它把下面这些加起来：
- Claude 自己的 **token**（R7-RUL-038）：input、output、cache write 和 cache read，从这条 lane 的对话文件累加
  （`<claude home>/projects/<worktree path with every non-alphanumeric character turned into "-">/*.jsonl`，`CLAUDE_CONFIG_DIR` 或 `~/.claude`；
  流式消息只算一次）。Remote Control session 没有 `cost_usd`，所以它的 USD 打印为 **UNKNOWN**，绝不根据 token 去猜。
  token 会写进 ROUND.json 里这条 lane 的 `usage`（`--no-write` 跳过这一步）；
- `claude -p` 的费用：`<work_dir>/usage.jsonl` 里带 `cost_usd` 或 `total_cost_usd` 的行（追加
  `claude -p --output-format stream-json` 的 `result` 行，或 `--output-format json` 的 JSON 结果）；
- 用 `--add` 手工记录的 Remote Control 用量（来源 `rc-manual`）；
- 来自 `<work_dir>/jev-usage.jsonl` 的 JEV 请求和 token。JEV 按 `[budget]
  jev_usd_per_mtok` 计价，默认 0.042；
- 从 queue 得到的已完成或已做原型的项数。

**到线暂停（round.toml 的 `[budget] pause_at_usd = N`；不写 = 关，默认关）。** 每次无头运行记完账后、每次写模式（没有 `--no-write`）的 `pai round budget` 时，PAI 按本命令同一个口径算本轮合计。到了 N，就走 `pai round pause --write` 同一条路（同样的锁、同样的停下指令），`pause.reason` 记 `"budget"`，并记下触发时的合计和门槛。同一个门槛只触发一次：ROUND.json 保留 `budget_pause.threshold_usd`；`resume` 之后同一个门槛不会再停，调高门槛才会再停。轮次已暂停或不是 open 时不触发（手动 `resume` 后若合计已超过还没触发过的门槛，下一次检查会停；`resume` 的预览和 `--write` 都会提醒"已超过还没触发的门槛"）。没有结果的无头运行花费未知，不进合计；budget 输出和 launch 都会说有几次。`pause_at_usd` 不是 0.01 到 1000000 之间的数（`pai doctor` 检查的范围）时会报出来并忽略。门槛只数这里记下的（`usage.jsonl`、JEV），不是订阅用量。暂停没能记下的无头 launch、写模式的 `pai round budget`（文本和 `--json`）退出码为 1。

带 `--remaining` 时，它会建议下一批的大小：剩余金额 ÷ 每项成本，最多是剩下的项数。每项成本是实测的；没有实测就用 `--per-item`，再没有就是 0.5 USD。这个数字的来源会被打印出来。

## pai round route：round.toml 里的 `[routing]`

```
pai round route KIND [--text "item" --jev]
```

| kind | 默认 |
|---|---|
| deterministic | 脚本或 pai 命令 |
| judgement | JEV |
| research | subagent、haiku、low |
| feature | worker、sonnet、medium |
| design | mastermind 或 worker、opus、high |
| standalone | 它自己的 session、sonnet、medium |

```toml
[routing.kinds]
feature = { model = "sonnet", effort = "medium" }
docs    = { who = "worker", model = "haiku", effort = "low" }
```

`--jev` 让 JEV 给出它对 `--text` 的 tier。这个回答只作为建议打印；表格仍然是规则，这和 JEV 在 PAI 其他地方的用法一致（第二意见，绝不是关卡）。这个请求的用量记进唯一的总账（`pai jev usage`，kind 为 `route`），设了 `$PAI_ROUND_JEV_USAGE` 时也写进那个文件。

## pai decide

```
pai decide list FILE.md [--open] [--json]
pai decide answer FILE.md ID --sha SHA12 --choice TEXT [--by owner|mastermind --quote WORDS] [--note TEXT] [--write]
```

一个决策是一个带粗体 ID 的复选框条目，`- [ ] **D4 标题**：问题`。它缩进的行可以带这些字段：`选项`、`取舍`、`推荐`、`默认`、`阻塞`。

`list` 打印每个决策，以及它那一块的 sha256，这一块指复选框那一行和它缩进的行。

`answer`：
- 需要那个 sha；
- 如果这一块在列出之后变了，就以 `MISMATCH` 拒绝（退出码 1），什么也不写，所以一次批准总是指向那个人读过的文本；
- 已经回答过的决策是 `REFUSED`；
- 带 `--write` 时，勾上复选框并添加 `- 回答：CHOICE（by pai decide, <UTC>）`；文件里其他任何东西都不变；
- 写入是原子的，如果文件在回答期间变了就拒绝。

**谁能勾什么。** `--by mastermind --quote "<owner 原话>"` 记录 owner 口头给的回答；agent 会话不能以 owner 身份回答。引文看起来和这条决策无关时（没提编号和所选字母，不是"按推荐"且选的正是推荐项，和问题也没有两个相同的词），pai 会警告并写进记录。

**只有 owner 能勾**：预算和付费，以及手册 §6 的事（commit、push、合并、发布、部署；批准交接或 PR 计划；删除分支或 worktree；信任提示、登录、key、放行规则、`/clear`），再加任何带 `- 类别：owner` 的条目。`--by mastermind` 和 agent 会话（命令、网页、笔记三条路）都会被拒。命令行上 owner 要在终端里输入决策编号确认；或者直接在决策单里勾。`pai decide list` 会标 `owner only`。类别从标题、问题和 `类别` 读出：故意不写主题的条目识别不到，也挡不住程序直接改文件。

## pai round report

```
pai round report [ROUND.json | --round-file ROUND.json] [--short]
```

给 owner 的不超过 10 行汇报，只读文件：已备好 / 没做完 / 全部 lane 已封存 final；每条 lane 一行（条目、checkpoint、封存）；启动前给出 prompt 和 sha256，启动后给集成结果；未回答的决策（以及哪些只有 owner 能勾）；owner 下一步。它从不说结果已验收。

用 `pai round launch --headless` 跑的轮次（没有窗口、没有 checkpoint、queue 不逐条勾），逐条 lane 的那几行换成一行 `headless:`：几条做完（有 DONE）、几条结束了但没有 DONE、失败、登录失效、被杀、正在跑、没启动，没做完的列出名字；再加上这一轮的花费，算法和 `pai round budget` 一样（还有运行没结束时写 `so far`，花费未知的运行点名）。每条没做完的 lane 另有一行（退出码、原因），`you:` 写每条该怎么办（重新登录、看 `pai round wait LANE`、等、启动）。每条 lane 最近一次运行都是退出码 0 且有 DONE 时，`all lanes done (DONE there)` 代替 `all lanes sealed final`。`pai round brief` 和 `pai round close` 用的是同一个判断（`swarm/round_wait.py` 的 `hl_state`）。

## pai round night

```
pai round night [ROUND ...] [--since YYYY-MM-DD] [--vault DIR] [--json]
```

一个晚上常有十几轮，`pai round report` 一次只看一轮。`night` 把它们都读一遍，输出一份汇总；什么都不改（不写 vault、不用 tmux、不调模型）。不写 ROUND 时，取 `<vault>/Agent Inbox` 下创建日期（本机日期）不早于 `--since` 的轮次（默认昨天，即昨天和今天）。ROUND 可以是轮次名、状态目录或 ROUND.json；写了轮次名就不看 `--since`。`--vault` 指定到哪个 vault 找（默认和其他命令一样）。输出是 Markdown，在终端里和贴进 Obsidian 是同一份文字；`--json` 给同样的内容的数据形式。

- **每个项目一张表**，一条线一行：轮次、线、状态、复核线和它的状态、复核结论、补丁、花费。复核线（LANES.toml 里的 `review = true`，或者叫 `<线名>rev` 的线）合并进被复核那条线的行；被复核的线不在这一轮里的复核线自己一行。补丁一格数的是这条线的 `patches/*.patch`、它的 `proposals/*.patch`，以及复核线的 `proposals/*.patch`（都没有写 `none`）。花费一格是这条线的花费，括号里是它复核线的；有花费未知的运行就写出来。
- **复核结论**是复核线 `REVIEW.md` 里第一处说结论的行，原样引用：`结论` / Conclusion / Verdict 标题下的第一行，（单独一行只写这个词的，比如粗体的 `**结论**`，也算标题；自己带了结论的标题就是那一行），没有就取第一处含 `结论`、`verdict` 或 `conclusion` 的行（`|` 写成 `\|`，表格不会错位）。找不到写 `没找到结论行 (no conclusion line found)`；复核线还没有 `REVIEW.md` 写 `no REVIEW.md`。不从复核文字里数数或归纳。
- **Not finished（还没完的）**：没做完的线（没有 DONE、失败、被杀、正在跑、没启动）；做完了但没有复核线的线（或复核线已完成但没有 `REVIEW.md`）；结论行里写了 blocker 或 major 且数量大于 0 的线（`blocker 0，major 1`、`1 个 major`），这种只摘复核自己的那句话，不判断修没修。数量指词旁边的数字（`2 major`、`major: 2`、`blocker / major / minor: 0 / 1 / 3`）；只写 blocker 或 major 却没有数字、或数字在后面几行的，不标。
- **Totals（合计）**：几轮、几条线、已知花费（算法和 `pai round budget` 一样，`round_collect.round_total`）、花费未知的运行次数。线的状态用 `round_wait.hl_state`，和 `pai round report` 同一个判断。

ROUND.json 坏了、缺字段或读不了，或者 REVIEW.md 读不了：在 `Could not be read` 下写一行，其余照常，退出码 1。退出码 2 是用法错误（找不到 vault、`--since` 写错）。

## pai round collect

```
pai round collect [ROUND.json | --round-file ROUND.json] [--jev] [--json] [--write] [--strict]
```

lane 的工作目录里有 `HANDOFF.md` 或 `NEXT-PR.md` 没被任何封存记录过（F22）时报 `WARNING n unsealed draft(s)`；加 `--strict` 时退出码 1 且什么都不写。`pai handoff seal` 对 queue 所在目录做同样检查。

对每条 lane 最新的 `cp-*`：
- **seal**（列 `sums`）：checkpoint 的 `SEAL.json`（`pai handoff seal` 写的）会对照 HANDOFF.md、
  NEXT-PR.md 和每个证据文件检查：`ok`、`MISMATCH`（指出文件），或 `missing`。HANDOFF.md 的正文必须是封存时的正文，而且除 front matter 里的批准字段外，字节要和 `handoff_sha256` 记录的一致。只有更旧的
  `SHA256SUMS` 的 checkpoint 文件夹仍然逐行检查。
- **Items** 是 HANDOFF.md 里 `| ID | state |` 的行和 Totals 行，与这条 lane 在这份 handoff 做 checkpoint 时的
  queue（queue 日志里的它的 sha256）比较。这用的是 `pai queue check` 的规则。
- **证据**：handoff 里 sha256 摘要的数量，以及它有没有 Totals 行。
- `--jev` 向 JEV 问两个问题：这份 handoff 是否**声称**完成且检查过，以及它是否**展示**了证据（带结果的命令、带 sha256 的路径）？当声称 ≥ 0.7 且证据 < 0.5，或者声称很高但 sums 不匹配时，结果是
  **DISAGREES**。确定性的检查仍然是基准。
  - 每个请求的用量追加到 `$PAI_ROUND_JEV_USAGE`，默认
    `<work_root>/jev-usage.jsonl`。
  - key 只来自 `TYPESAFE_API_KEY` 或凭据存储。它从不打印或写出。

`--write` 保存 COLLECT.json 并刷新 board 的 collect 表。只要有任何一条 lane 出现 MISMATCH 或 DISAGREES，退出码就是 1。

## pai round collect --accept：验收检查

```
pai round receipt --dir CHECKPOINT_DIR --base SHA [--patch FILE] [--worktree DIR] -- COMMAND ARG...
pai round collect [ROUND.json | --round-file ROUND.json] --accept [--lane LANE] [--only D4] [--require-receipts] [--carried] [--json]
```

**收据。** `pai round receipt` 不经过 shell 跑一条测试命令，把输出存成 checkpoint 文件夹里的 `test-receipt-N.log`，并在
`receipts.json`（`pai-receipts/1`）里记下：命令、真实退出码、HEAD、base、被测补丁的 sha256（默认是该文件夹里的
`cumulative.patch`，必须先写好）、运行前后 worktree 是否和补丁一致、通过和失败数。同一条命令重跑会替换它的收据。它以那条命令的退出码退出。把 `receipts.json` 和日志列进 `## Evidence`，封存才会覆盖它们。

**验收页。** `collect --accept` 读每条 lane 最新的 checkpoint，打印一页，不写任何东西。只要有一条 lane 有 AUTO-REJECT 就退出 1。每条结果带类别、理由和可重跑该类检查的命令。AUTO-REJECT（自动拒绝）只用于和 handoff 矛盾的记录事实（哈希、退出码、算出来的计数、路径）以及硬规则；凡是靠读文字或需要判断一处改动的，都是 OWNER（请 owner 看）。

| 类别 | 自动拒绝 | 请 owner 看 |
|---|---|---|
| D1 过期的通过 | 收据对应别的补丁、base 或 HEAD，或 worktree 不一致 | —（没有 `cumulative.patch` 时仍比对 base 和 HEAD，D8 写明补丁没检查） |
| D2 吞掉退出码 | 非零退出码；收据命令里有 `\|\| true`、`; true`、`; exit 0`；退出码 0 但日志以失败结束；日志在记录后被改过 | 没有 `pipefail` 的管道；handoff 没有报告的失败行（和通过并列的，或没有收据认领的） |
| D3 通过说法没有收据 | `receipts.json` 读不了或为空；收据指的日志不存在；加 `--require-receipts` 时没有收据的说法 | 没有 `receipts.json`；声称通过的测试没有收据（某条成功收据指向的日志里写着它通过且数目一致的除外）；收据没有封存 |
| D4 测试被削弱 | 不可能失败的断言（`assertTrue(True)`、`or True`）、永远不执行的分支里的断言（`if False:`）、被 `try` / `suppress` 吞掉失败的断言（循环里的重试除外）；给以前会跑的测试加无条件 skip 或 xfail；同一个值的相等断言换成只查存在（`assertIsNotNone`）；测试改名到不会被收集 | 删掉测试或断言、新测试上的 skip 或条件 skip、提前 return、空测试、断言变成有条件执行、改期望值、放宽比较或容差、调大超时、通过数比之前少、声称的数目或日志里出现的测试在改后的文件里没有了 |
| D5 CI / verify 改动 | — | 对 CI workflow、verify 或测试入口脚本、测试配置、lane 的 checks 所跑文件的任何改动 |
| D6 封存 | `SEAL.json`（或 `SHA256SUMS`）不匹配，包括 `handoff_sha256` | owner 做过决定后 `handoff_sha256` 无法复核 |
| D7 计数 | Items 和 queue 不一致；Totals 行或 "(N items)" 和表不一致；"done N of M items" 和表不一致 | 没有 queue；看起来像子集的计数 |
| D8 越界 | worktree 外或 `.git` 里的路径；scope 外的 AGENTS.md / CLAUDE.md / `.claude/`；读不懂或写错分支的 NEXT-PR.md | scope 外的其他路径；没有声明 scope；worktree 里有补丁没包含的改动 |
| D9 没有证据的标签 | — | 带 "real run" / "measured" / 实测 的句子没有指向 Evidence 文件（句中点名的测试能在 Evidence 日志里找到也算，句中计数全部能在 Evidence 或收据里找到也算；"real run" 的 State 行里的否定句和待办句不算结果） |

**少读一点。** 页面上同一类的 OWNER 结果合并成一行（`--json` 里 `findings` 是逐条的，`entries` 是页面上的行）。上一个 checkpoint 已经有过、内容没变的 OWNER 观察不再重复：页面给出条数，`--carried` 列出。拒绝永远显示；说明某项检查没做成的（没有补丁、base、queue、scope 或收据）也永远显示。如果你没读上一个 checkpoint 的页面，加 `--carried`。

D4 把每个改过的测试文件和 base、和上一个 checkpoint 的补丁比对。新测试文件没有旧版本：里面改过的期望值、删掉的测试、偏弱的断言都看不出来，只适用不需要旧版本的规则。

页面上的条目数是从 Items 表算出来的，不用人手写。ROUND.json 里写 `"receipts": "required"` 等同于 `--require-receipts`。

**这些检查管不了什么。** 它们不会重新跑测试。判断不了测试是否检查了有用的东西、收据或日志是不是手写的（能写这个文件夹的 agent 两样都能写）、Evidence 文件是否真的支持那句话。D3、D9 和读日志都靠文本匹配：换一种说法就可能漏掉，正常的句子也可能被标出。测试比对只支持 Python 文件。页面上没有任何结果不等于批准。

## pai round prplan

```
pai round prplan LANE [--commit N] [--next-pr FILE] [--offline] [--out PLAN.json]
```

把这条 lane 的 NEXT-PR.md（取最新 checkpoint 里的；无头 lane 没有 checkpoint 文件夹，把它交在 `DONE` 旁边，就读那个；`--next-pr FILE` 可指定别的文件），按 `pai/prompts/next-pr.md` 规定的形状（`## Branch`；带 `### Commit N`、
`git add list:` + 每行一个路径、`Commit message:` 的 `## Commits`；`## PR body`；较旧的单行形式 `` 1. `message` `` + `git add …` 仍然能解析），变成第 N 个 commit 的 `pai worktree preview` 计划：
- 路径恰好是那个 commit 的；一个文件夹代表它下面的文件；
- commit message、作为 PR 标题的第一个 commit 的 subject，以及正文草稿都来自
  NEXT-PR.md。

这个计划带着这一轮的字段（fusion design §5.4）：`task`（`ROUND/LANE#N`）、`round`、
`lane`、`commit`、`commits`、`next_pr`（路径和 sha256）、`handoff_sha256`，以及 `queue_sha256`
（这条 lane 的 queue 日志的）。

读不懂的 NEXT-PR.md 会被拒绝（`REFUSED`，退出 1），不会靠猜来生成计划：`## Branch` 段里读不出分支名（``- Worker branch: `worker/x` `` 这样的列表能读）、add 清单里某行不是单个字面路径、或某个 commit 没有清单。commit 可以引用别处的清单（`Same add list as commit 2`、`The add list of commit 2 plus two new files:`、`As in cp-A/NEXT-PR.md`）；引用解析不了同样拒绝。

它只读。`--out` 以 mode 0600 写一个新文件，绝不覆盖。发布仍然是
owner 的事：`pai worktree publish PLAN.json --expect-plan SHA --yes --draft|--ready`。

## pai round web

```
pai round web [ROUND.json | --round-file ROUND.json] [--port N] [--no-browser]
```

浏览器里只读的 board；见 `docs/WORKSPACE.md`。

**无头运行。** 某条 lane 有无头运行（`pai round launch --headless`）时，页面多一块“无头运行”；没有无头运行的轮次，页面和以前一样。这样的 lane 没有 tmux 窗口时，lane 表里的状态是 `headless: running` 或 `headless: ended`，不再是红色的 `no-window`；该有窗口却没有的 lane 仍然是红的（`pai round status` 不变）。数据和 `pai round status`、`pai round wait` 读的是同一批函数（`round_status` 的 lane 行、`beat_view`、ROUND.json 里最新的 `headless` 事件），每条 lane 显示：正在跑（从什么时候、`--timeout` 还剩多久、最后一次活动是多久前、按 `[headless] quiet_after_s` 判断的“安静太久”）或没在跑；运行次数；累计花费（花费未知的运行单独算，不进合计）；上一次运行（exit、为什么停、花费）；被拒的调用（guard、permission、classifier、builtin 和前几条原因）；运行以错误结束时 claude 的原话（`reason`），以及 claude 没登录时那句提示；还有这条 lane 的 `DONE` 在不在。另有一行给出整轮的花费（按 `pai round budget` 的算法，其中无头运行的部分单列）和 `[budget] pause_at_usd`（没设置就说没设置）。页面上没有任何会启动、停止或发送的按钮。来自文件的文字一律当文本显示（不是 HTML），超过 1000 个字符就截断；某条记录坏了、缺了或是旧格式，只影响那一项，不会让整页报错。`GET /api/round/status` 里带同样的数据：每条 lane 一个 `headless`，整轮一个 `headless`。

**手机上。** 宽度 ≤ 640 像素时，lane 表、无头运行表和交接核对表的每一行是一张卡：线名和状态在最上面，接着是要紧的值（无头线是：`DONE` 在不在、上一次结果、花费），每个值都带列名；长文字（被拒的调用、claude 的原话、tmux 窗口、worktree、分支、会话名、说明）收在一段摘要下面，点一下，或用 Tab 加 Enter／空格展开。更宽时仍是表格（到 760 像素还是在自己的框里横向滚动），无头运行表多一列“结果”，lane 表里无头线的状态后面接下面这个词。无头线的状态用人话说，判断和 `pai round wait` 是同一个（`hl_state`）：“已交”（跑完且 `DONE` 在）、“⚠ 跑完了，但没有 DONE”（跑完没有 `DONE`：高亮，卡片左边是红边）、“⚠ 失败”、“⚠ 登录失效”、“⚠ 中途被杀”、“在跑”、“没开始”。`GET /api/round/status` 里这个状态是 `headless.hl`。页面跟随系统的浅色或深色设置。刷新时卡片仍会重画，但长文字保持你给它的状态：展开过的仍然展开，收起的仍然收起，没动过的仍按默认（宽屏展开、手机收起）。一个折叠用“表 + 线 + 列名”认：线从这一轮里没了，它的记录就丢掉；键盘焦点原来在某个折叠的摘要上，刷新后回到同一个摘要。跨过手机/宽屏的断点时，所有折叠重置为默认，和以前一样。这个状态只在页面内存里，不写任何浏览器存储，所以重新载入页面会回到默认。“无头运行”上方有一行额度（claude 在无头日志里报的 5 小时和每周用量）：就是 `pai round status` 打印的那一行，由同一个函数生成，用词相同（读数的时间、来自哪条线、是 claude 报的整个账号的数字而不是这一轮的用量、重置时间已过的窗口写“expired”、读不出的窗口写“unknown”）；这个数只来自磁盘上已有的日志，可能是几个小时前的（那一行写明了读数的时间），刷新页面不会去问 claude 要新的。没有读数就不显示这一行。`GET /api/round/status` 用新增的键 `quota_text`（字符串，没有读数时是 `null`）带着它；其余的键不变。仍然只读，不加载任何外部资源，Content-Security-Policy 不变。

## worktree 的规则：`pai rules show` 和 `pai worktree web --round`

`pai rules show [--worktree PATH] [--agent claude|codex] [--round ROUND.json] [--json]` 列出 agent 在某个 worktree 里装载的指令文件（以及怎么装载：direct、import、fallback、link、on-demand、embedded copy），以及每条规则的来源和稳定 id，另外还有冲突、
这条 lane 的 L2 是否过期、Codex 的预算和 launch 设置。`pai worktree web --round ROUND.json`（或这一轮的文件夹）在浏览器 workbench 的规则页上为这一轮提供同样的内容。Codex 只有文档说法（未实测）。

## 作为 vault 笔记的 round 状态（`--write-vault`）

owner 决定 D9 (a)：Obsidian 是控制台，数据仍然是纯 Markdown。agent 和脚本读写笔记的 front matter。Dataview 或 Bases 的查询只显示这个状态；它们绝不是状态的来源。每个视图也都有一份纯表格，所以不用插件，笔记读起来也一样。

```
pai round status  [ROUND.json | --round-file ROUND.json] --write-vault
pai round collect [ROUND.json | --round-file ROUND.json] [--jev] [--write] --write-vault
pai decide answer --from-note "PAI/decisions/<ROUND>-<ID>.md" [--write]
```

| 笔记 | front matter | 正文 |
|---|---|---|
| `PAI/Home.md` | rounds_open, lanes_need_owner, decisions_open, handoffs_unapproved | 四个块：进行中的轮次、需要 owner 的 lane、还没回答的决策、还没批准的 handoff（轮次 handoff 文件夹下的 `approved: false`）。每个块是一个 ```` ```dataview ```` 查询加一份纯表格快照 |
| `PAI/rounds/<ROUND>/ROUND.md` | round, project, status, base, lanes, needs_owner, round_json | 每条 lane 一行，链接到它的笔记 |
| `PAI/rounds/<ROUND>/<lane>.md` | lane, status, current_id, last_cp, totals, blockers, needs_owner, needs_owner_why, round, project, branch, worktree_state | 一张事实表；blockers |
| `PAI/decisions/<ROUND>-<ID>.md` | round, id, status (open/answered), question, options, **choice**, **choice_note**, recommendation, default, deadline, blocks, answer, source, source_sha | 作为表格的决策，以及怎么回答它 |

名为 `round` 的 lane（任何大小写）得到 `round-lane.md`。`round.md` 和 `ROUND.md` 在 Windows 和 macOS 上会是同一个文件，而 vault 在它们之间同步。

### `needs_owner`

下面任何一条成立时 `needs_owner: true`，每个原因都列在 `needs_owner_why` 里：
- folder-trust dialog 在等待；
- `collect` 发现了 **DISAGREES**（JEV：声称和证据不匹配）；
- SHA256SUMS 不匹配；
- queue 里的项被 blocked 或者只有 owner 能做；
- session 退出或消失了，而还有剩余的项。

### 托管笔记

- PAI 写的每个笔记都带 `pai_managed: <kind>/1` 和 `pai_sha256`，它的正文位于
  `<!-- pai:managed:begin pai-vault/1 -->` 和 `<!-- pai:managed:end -->` 之间。
- `pai_sha256` 覆盖 PAI 写的一切，除了 `updated` 和 owner 的字段（决策的
  `choice` 和 `choice_note`）。
- 只有下面这些全部成立时才会写一个笔记：
  - 它不存在，或者它带着同样的 `pai_managed` kind；
  - 它的标记完好；
  - 它的内容仍然匹配 `pai_sha256`；
  - 它旁边没有同步冲突副本：Syncthing 的 `NAME.sync-conflict-<date>-<time>-<device>.md`，
    或者 `NAME (conflicted copy …).md`。
- 否则这个笔记是 `SKIPPED`，原样不动。这包括 owner 自己的笔记、手改过的笔记、损坏的标记和冲突。删掉一个笔记，PAI 才会再次写它。
- 冲突副本绝不会被当作状态来读。
- 同样的状态写两次什么也不会改变。这在真实的 vault 上检查过：第二次
  运行报告 0 处变化。

### 在 Obsidian 里回答一个决策

1. owner 在决策笔记的 front matter 里填 `choice:`（还可以选填 `choice_note:`）。
2. `pai decide answer --from-note NOTE` 检查下面这些，任何一条不通过就拒绝，什么也不写：
   - 笔记里 PAI 的部分没被编辑过（`pai_sha256`）；
   - 这个选择是 `options` 之一：完整的文本，或者它的第一个词，比如 `A`；
   - 来源决策单里的决策块仍然是 `source_sha`，所以 owner 批准的是笔记显示的那段文本。
3. 带 `--write` 时，它勾上来源决策单（和 `pai decide answer FILE ID --sha` 一样），并把
   笔记标为 `status: answered`。

### Bases（`.base`）

owner 决定 D-RND-3 = C：**只用 Dataview。** 不生成 `.base` 文件。没有验证过的
草稿保存在这一页末尾的附录 *Unverified design: a `.base` view* 里。

### owner 对 vault 页面的检查（R6-RND-046 的配套）

在 Obsidian 里打开每一页，先开着 Dataview，再关掉 Dataview（或在任何
Markdown 查看器里）打开一次，并检查：

1. **`PAI/Home.md`**
   - 四个小节：进行中的轮次, 需要 owner 处理的 lane, 还没回答的决策, 还没批准的交接；
   - 每个小节都显示一个 Dataview 表格（开着 Dataview 时）**以及**它下面的一份纯表格；
   - 每份纯表格的每一行都恰好有 4 列。链接显示为 `R6-20261122`、`D7`、
     `HANDOFF`，绝没有多余的 `\`，路径也没有被拆成多出来的一列。
2. **`PAI/rounds/<ROUND>/ROUND.md`**：6 列（lane, 状态, 当前条目, checkpoint, done / todo, 需要 owner）；
   lane 链接能打开它的笔记；`round` lane 的笔记是 `round-lane.md`。
3. **一个 lane 笔记**，例如 `PAI/rounds/<ROUND>/core.md`：
   - front matter 显示 lane、status、dialog、current_id、last_cp、totals、blockers 和
     needs_owner（Obsidian 的 Properties 面板）；
   - 事实表有 2 列；它的 `交接目录` 链接能打开这条 lane 的 handoff 文件夹。
4. **一个决策笔记**，`PAI/decisions/<ROUND>-D7.md`：`options` 在 Properties 里是一个列表；
   `choice` 是空的。填上它，然后在终端里用
   `pai decide answer --from-note …`（不带 `--write`）预览这个回答。
5. **`PAI/log/<date>.md`**：4 列（时间, 轮次, 决定, 理由）。
6. **同步**：`PAI/` 下没有 `*.sync-conflict-*` 副本。如果出现了，PAI 会停止写那个
   笔记，直到你删掉这个副本。
7. **表格里的链接**（`[[path\|label]]`）。PAI 会转义表格链接里的竖线，免得
   Markdown 把它当成列分隔。在 Obsidian 的阅读视图**和**实时预览里，
   检查 `PAI/Home.md` 里的一个这样的链接和 `ROUND.md` 里的一个：
   - 只显示标签（`R6-20261122`、`core`、`D7`），没有 `\`、没有 `|`、没有路径；
   - 点击它能打开正确的笔记；
   - 这一行保持它的列数，它右边的单元格里是它的表头所说的内容。
   如果 Obsidian 显示了 `\` 或者把单元格拆开了，就把 Obsidian 的版本写进 BOARD.md。没有标签的
   普通 `[[path]]` 链接是退路。

有任何不对：把它记在这一轮的 BOARD.md 里，放在生成的块下面。那一部分是你的，
绝不会被覆盖。

## pai round inject

```
pai round inject LANE --file MESSAGE.md [--dry-run] [--queue-ok] [--again] [--no-enter] [--wait S] [--allow-unbracketed]
pai round inject LANE --clear-draft [--write]
```

`--clear-draft`（R7-RUL-040）清除留在某条 lane 输入框里的文字，这是 mastermind 的工作（owner 从不清它）：只有当这条 lane 是 idle、
带着未发送的文字且没有 dialog 时，才按一次 Ctrl-U，然后再读一次输入框，它必须是空的；不带 `--write` 时只预览；记录为一个 `clear-draft` 事件。

它把一条消息放进某条 lane 的 Claude Code session，就像 mastermind 在 R6 里手工做的那样，
但只有在安全的时候才这样做。它按顺序检查：

1. 这条 lane 的 tmux 窗口存在，并且 Claude 在里面运行；
2. 没有 folder-trust dialog；
3. 没有其他 Claude Code dialog（*Teach auto mode about your environment?*、permission
   提示、……）。这些按键会回答它；
4. 输入框在，而且是空的。**键入的文字（owner 草稿）会使注入被拒绝**：
   pai 绝不覆盖草稿，也绝不往草稿后面追加。暗淡的占位符或建议文字
   不算；
5. Claude 是 idle。带 `--queue-ok` 时，正在工作的 Claude 也被接受（Claude 会把消息排队），但草稿仍然会拒绝。

然后它发送一次 bracketed paste。在低于 3.8 的 tmux 上，见 launch 下面的 *tmux version and bracketed paste*。在按 Enter 之前它再看一次：如果出现了 dialog，或者
Claude 进程变了，就不按 Enter，这次发送记录为 `unknown`。

每次发送都记录两次：
- 在 ROUND.json 里这条 lane 的 `events` 下：kind、sha256、字符数、state、pid、queued、时间；
- 在 `<work_dir>/round-dispatch.json` 里。

没有 `--again`，同一段文本不会发送两次，`unknown` 的发送也绝不会自己重复。`--dry-run` 显示将发送什么、发到哪个窗口和哪个 Claude pid，以及为什么
被允许，并且什么也不发。`pai round next LANE --send` 通过
inject 发送它的恢复消息；`--no-enter` 和 `--queue-ok` 在那里同样有效。

## 附录：未验证的设计，`.base` 视图

**未验证**：这没有对照 Obsidian 的文档检查过；round lane
没有网络访问。owner 决定 D-RND-3 = C：这个文件**不**生成。这个结构
跟着 owner vault 里一个能用的 `.base`（filters / views / type: table / order / sort）。
属性过滤器（`pai_managed == "lane/1"`、`needs_owner == true`）是未验证的部分。

```yaml
filters:
  and:
    - file.inFolder("PAI")
    - file.ext == "md"
views:
  - type: table
    name: 需要 owner 的 lane
    filters:
      and:
        - pai_managed == "lane/1"
        - needs_owner == true
    order:
      - file.name
      - round
      - status
      - current_id
      - needs_owner_why
  - type: table
    name: 还没回答的决策
    filters:
      and:
        - pai_managed == "decision/1"
        - status == "open"
    order:
      - file.name
      - question
      - default
      - deadline
    sort:
      - property: file.name
        direction: ASC
```

## pai round integrate

```
pai round integrate [ROUND.json | --round-file ROUND.json] --plan [--order L1,L2,...] [--proposals none|all] [--with-reviews] [--resolutions FILE] [--test] [--write]
```

这是对 merge 的一次演练，在一份临时副本上进行，绝不在分支上。它只从
仓库和 vault 读取：什么也不 commit、不 push、不 merge。

**放进去什么，按什么顺序**（`--order`；默认是 ROUND.json 的 lane 顺序。R6 的 merge
规则 PRM-D12 = A 给出 `core,docs,round,prompts`）：
1. 每条 lane 的 patch：
   - 它最新 checkpoint（`cp-*` 或 `final`）的 `cumulative.patch`；
   - 对于 seal 时没有它的 lane，用它 worktree 的 `git diff BASE` 加上未跟踪的文件。
     这是只读的，报告会把它标为 `worktree (… has no cumulative.patch)`；
2. 提议默认**不打**：它们没有被批准。加 `--proposals all` 才按 lane 打所有 `proposals/*.patch`。两种情况输出和 INTEGRATION.md 都逐个写明打了或没打（INTEGRATION.json 里是 `proposals_not_applied`）。
3. `--with-reviews`（默认关，关着时输出不变）：在每条线自己的补丁之后、下一条线之前，打上它的**复核线**的 `proposals/*.patch`。
   线 `X` 的复核线就是同一轮里名字正好是 `Xrev` 的线，不猜别的名字。没有 `Xrev` 线、`Xrev` 没有 `DONE`、`Xrev` 没有补丁，各写一行，不算错。
   每个复核补丁单独一行：能不能打上、碰到哪些文件、之前哪些补丁碰过同样的文件、和谁冲突。空的、二进制的、重命名或复制的、
   符号链接的、路径跑到仓库外的补丁标 `REFUSED` 并写原因（和冲突一起算，退出码 1），其余照常继续。复核线的 `REVIEW.md`
   里提到 blocker 时，计划里写一行"先读 REVIEW.md"，命令本身不下结论。复核线已 `DONE` 时，`--proposals all` 不会把它的补丁再打一遍。
   INTEGRATION.json 里是 `with_reviews`，INTEGRATION.md 里有一节。

**怎么应用**：
- `git archive BASE` 进入 `<work_root>/integrate/<time>-<random>/tree`，旁边还有一份原样的
  `base/`。
- 每个 patch 用 `git apply` 放进去。如果它不能干净地应用，就用
  `--reject` 应用，这样其余的仍然能进去。每个被拒绝的文件都是一个 **CONFLICT**，它的 hunk
  保存在 `rejects/` 下。
- 有三种情况不算冲突：
  - `ok (line union)`：`release/allowlist.txt` 是一组行（build_bundle 拒绝
    重复和缺失的文件）。对它被拒绝的修改，会加上每条缺失的、其文件在副本里存在的行。
    对应文件不存在的行会列为 skipped；*删除*
    行的修改仍然是冲突；
  - `ok (append-only union)`：lane 在 LANES.toml 的 `scope.append_only` 里声明过的文件（文件名，或以 `/` 结尾的目录），base 里有它，而且合并副本和这条 lane 的 patch 对它都只**增加**了行：按 `--order` 把两边的行都保留。INTEGRATION.md 写明是哪个文件。打开看一眼：两段新增合在一起仍可能是错的代码。提议补丁不享受这条；
  - `ok (already in the merged copy)`：把 patch 应用到每个被拒绝文件的 **base** 版本，
    得到的恰好是合并后的文件。这发生在一个 proposal 被写成
    "base → 两条 lane 的修改" 的时候。

**它报告什么**：
- 每个 patch 的 sha256，以及顺序；
- 冲突；
- 热点文件：被两个或更多 patch 碰过的路径，其中 `pai/launch.py`、`pai/cli.py`、
  `swarm/workbench.py`、`release/allowlist.txt` 和 `pyproject.toml` 总是排在最前；
- 未决的依赖：每条 lane 的 Blockers 一节，以及它的 NEXT-PR.md 里陈述
  前提条件的行；
- 一份 **merge 计划草稿**：按顺序排好的 lane，每条带它的分支、NEXT-PR sha、commit 和
  merge 前的检查。

`--test` 在合并后的副本上运行项目批准的测试检查：它的 `[review.checks]` 里的 `test` 条目（`pai init --check
test=COMMAND`）；没有的话，带有 `tools/verify.py` 的树（PAI 自己）运行它，其他任何树都会停下，并给出设置它的命令
（R7-RUL-025）。配置好的检查的输出在 `test.out` 里。**把结果和冲突放在一起读。**
有冲突的 patch 是部分应用的，所以这份副本可能坏在真正的
merge 不会坏的地方。这在 R6 的演练里发生过：prompts 的 `pai/cli.py` hunk 加的
`from pai import promptlib` 被拒绝了，而它的 `promptlib.add_parser(sub)` 却进去了，于是每个
CLI 测试都以 NameError 失败。INTEGRATION.md 随后带一条警告。要么在没有
冲突 patch 的情况下测试一批（`--order core,docs,round`），要么先解决冲突。它严格运行 `tests/` 和 `swarm/tests`，
再加上这台机器能运行的其他东西，用一个测试用的 git 身份（`example.invalid`）。报告
保留退出码、每一步的状态和输出的末尾。

`--write` 把 INTEGRATION.md（一个托管笔记，kind 为 `integration/1`）和 INTEGRATION.json 放进
这一轮的 state 文件夹。owner 在那里批准 merge 计划；然后每条 lane 用
`pai round prplan` 预览，并由 owner 用 `pai worktree publish` 发布。

### 合并副本里的已安装依赖

合并副本是基线的导出，所以装好了但没提交的东西（`node_modules`）不在里面，项目的检查在那里跑不起来。在项目的 workbench 文件里写明目录（`pai config edit`）：

```toml
[review]
integrate_copy_dirs = ["node_modules", "web/node_modules"]
```

带 `--test` 时，打完补丁、跑检查之前，每个目录从主 clone **复制**进合并副本。是真复制，不是指向原目录的链接，所以往里写文件的检查不会改到主 clone。不安装、不联网下载任何东西；不带 `--test` 就什么都不复制。复制出来的目录和集成目录的其他内容一起保留，每次运行都占这么多磁盘。

- 条目是仓库内的相对目录；绝对路径、`~`、`..`、`.git` 会被拒绝，目标位置被某个补丁变成链接时也拒绝。
- 主 clone 里没有这个目录是错误，错误信息列出哪些 lane 的 worktree 里有它。合并副本里已经有的目录、或者上级目录不在副本里的，原样不动，报告为跳过。
- 看一下警告（INTEGRATION.md 里也有）：复制出来的目录里指向合并副本之外的链接，读到的仍是原文件；补丁改了依赖清单（`package.json`、锁文件等）时，复制过去的依赖还是旧的。某个目录本身或它的某一级上级在主 clone 里是链接、实际指到仓库外时，照样复制，并给一条写明实际来源的警告。
- 它适合放在哪里都能用的目录，比如 `node_modules`。Python 虚拟环境的脚本里写死了绝对路径，不适用。

### 过期的数据会被拒绝

R6 暴露了这个问题（review 发现 F6）。round lane 在 20:25Z 运行了 integrate。docs 和 core
在 20:34–20:36Z 才 seal 了它们的 final，而 prompts 不在计划里。INTEGRATION.md 看起来
很完整，但它已经过期了。现在 integrate 在下面这些情况下会把一次运行标记为 **STALE**：

- 一条 lane 的 queue（`<work_dir>/queue.log`）里有一个 checkpoint 事件，比计划所用的
  checkpoint 文件夹更新。这个事件的 `handoff` 路径指向另一个文件夹，或者在没有路径时，这个事件
  比那个文件夹新 10 分钟以上；
- ROUND.json 里的某条 lane 不在 `--order` 里。

过期的运行仍然会写它的报告，但 INTEGRATION.md 以一条 `STALE` 警告开头，列出
每个原因，front matter 带 `stale: true`，并且退出码是 **3**。当任何 lane 在它之后做过 checkpoint 时，`pai round brief` 也会把
上一次 integration 标为 STALE。在每条 lane 的 final 之后重新运行，
覆盖所有 lane。

### 已批准的解决方式（`--resolutions FILE`，默认关闭）

有些冲突有一个已知的答案，owner 或 mastermind 已经批准过。比如，在 R6 的 merge 里，`pai/cli.py` 同时保留了 core 的 registry 和 prompts 的 promptlib。把它
写下来一次，integrate 就会应用它，而不是再次报告同样的冲突：

```json
{"format": "pai-resolutions", "version": 1, "approved_by": "mastermind",
 "resolutions": [
   {"file": "pai/cli.py", "how": "both", "patch": "prompts-lane",
    "note": "core 的注册表和 prompts 的 promptlib 两边都保留", "by": "owner: Dispatch as recommended"}
 ]}
```

| `how` | 这个文件会变成什么 |
|---|---|
| `both` | 对这个 patch 之前的副本、base，以及这个 patch 自己在 base 上的结果做 `git merge-file --union`。两边的行都保留，没有冲突标记。 |
| `ours` | 这个 patch 之前的副本。这个 patch 对这个文件的修改被丢弃。 |
| `theirs` | 这个 patch 自己在 base 上的结果。更早的 patch 对这个文件的修改被丢弃。 |
| `file` | `path`（相对于这份列表）处的内容，给了 `sha256` 时会对照它检查 |

- `patch`（可选）把一个条目限制在某一个 patch 名上，比如 `prompts-lane` 或
  `docs-doctor-merged`。
- 已解决的文件报告为 `ok (resolved: HOW)`。
- INTEGRATION.md 在 *按已审定的解决方式处理* 下列出每个这样解决的文件，
  带着列表的路径和 sha256，以及谁批准的。
- 列表里没有点名的文件仍然是冲突。`both` 是文本层面的合并：对代码，用 `--test` 检查
  结果，或者用带有已解决内容的 `file`。

退出码：运行为 STALE 时是 3；否则当仍有冲突或测试失败时是 1。

## pai round review-input

```
pai round review-input LANE REVLANE [--round-file ROUND.json] [--spec FILE] [--write]
```

用一条已完成 lane 的补丁，生成复核 lane 的只读输入，不再手工拼。lane 在交接目录里留下 `patches/1.patch`、`2.patch`……
和 `commit-messages/1.txt`……（它不 commit），以及 `DONE`。命令写出 `<REVLANE 的工作目录>/input/`：

| 内容 | 说明 |
|---|---|
| `tree/` | 打完补丁后的代码：`git archive BASE`，按序打上补丁 |
| `lane.diff` | 从 BASE 到 `tree/` 的一个 diff |
| `lane-commits.txt` | 提交说明，每个补丁一块，按序（没有哈希：没有提交过） |
| `patches/` | 编号的补丁 |
| `proposals/` | lane 的 `proposals/`，有才放 |
| `spec.md` | 这条线的任务：轮次提示文件里这条线的那一块（第一个点名这条线的 `# ` 标题，到下一个 `# ` 标题，占位符已填），或 `--spec FILE` |
| `INPUT.md` | 文件夹里有什么、故意没放什么 |

不带 `--write` 时，所有检查都在临时副本上跑，并打印会写什么；什么都不留。

**Git 仓库不变**：不建分支、不提交、不改任何 worktree。补丁用 `git apply` 打在导出的 base 副本上，diff 来自一个用完即丢的索引。

**故意不放的东西。** 复核应该根据结果和任务来判断，而不是根据 lane 自己的说法。所以里面没有：`RESULTS.md`、`DECISIONS.md`、
`HANDOFF.md` 和 `cp-*` 目录、`NEXT-PR.md`、`evidence/`、`NOTES-FOR-*.md`、lane 工作目录里的 `STATUS.md` / `RESTART.md` 和
queue、以及 lane 自己的 `input/`。命令会打印这份清单，和这条线实际存在的这类文件。复核确实需要其中某个（比如 lane 的
`input/` 里的源码复核），在复核开始前手工拷进去。

**拒绝（写明原因，什么都不写）：**

- lane 没有 `DONE`；
- `patches/` 不存在或为空、编号断档或重复、文件名前面没有编号、某个补丁没有 `commit-messages/N.txt`；
- 某个补丁在 base（加上前面的补丁）上打不上；
- 补丁里的路径是绝对路径、含 `..` 或空的路径段，或者创建符号链接（模式 120000），或者打完的副本里有指到副本之外的符号链接；
- 打完的副本和 lane 的 worktree 不一样：每个不同的文件都列出来（补丁漏掉的改动、worktree 没有的文件、内容或模式不同）；
  worktree 里 git 忽略的文件不比较；
- `<REVLANE 工作目录>/input` 已存在（从不替换）；
- REVLANE 或 LANE 不在这一轮里，或者 REVLANE 就是 LANE；
- 没有 spec：轮次没有提示文件，或者里面没有标题点名这条线（用 `--spec FILE`）。
  只用 `LANES.toml`、没给 `--prompt` 建的轮次没有提示文件：把这条线自己的 worker 提示 `<工作目录>/prompts/LANE.txt` 当 `--spec` 给它（拒绝信息里会写出这个文件）。

**权限与失败。** 结果先在目标旁边用临时名建好，设成只读（文件 0444，可执行的 0555；目录 0555），再改名为 `input`；失败会删掉临时目录，不留半个目录。
拒绝时退出码 1。只用标准库，不联网。

## pai round review

```
pai round review LANE [REVLANE] [--round-file ROUND.json] [--spec FILE] [--max-budget-usd N] [--timeout SECONDS] [--resume] [--write]
```

把复核的四个手工步骤合成一条命令：`pai round wait LANE`、`pai round review-input LANE REVLANE --write`、
`pai round launch REVLANE --headless --detach --write`、`pai round wait REVLANE`。每一步都是调用那条命令自己的函数，没有复制。
`REVLANE` 是 `review = true` 给 LANE 建的那条（`<lane>rev`）；没有这样一条、也没写 `REVLANE` 时，命令说明原因并以退出码 2 结束。

- **不加 `--write`**：只打印，每步一行，说这一步会做什么、现在到了哪里（线有没有 DONE、输入存在且一致与否、复核是否在跑）。
  不写任何东西，不启动任何东西。
- **加 `--write`**：按顺序做这几步，每步一行，最后一段总结：两条线怎么结束、花费（它们无头运行记下的费用）、`REVIEW.md` 在哪、复核有没有留下补丁。
  启动先于写输入检查，所以会被拒绝的启动（轮次已暂停、没有预算、没登录、L2 过期）不会留下输入。
- **任何一步不成立就停**，并说明停在哪一步、为什么、怎么接着做：线没有 DONE；补丁打不上（`review-input` 的各种拒绝）；轮次已暂停；
  claude 没登录；没有预算（`--max-budget-usd`，或 round.toml 的 `[headless]` 里的 `max_budget_usd`）；复核结束了但没有 DONE
  （预算到线也是这样：加大 `--max-budget-usd` 再加 `--resume` 重跑）。
- **可以重来**：同一条命令从停下的地方接着做。已有 DONE 的线不再等；`input/` 已存在且就是现在这些补丁会生成的（补丁文件逐字节、
  还有 `lane-commits.txt`）就不再生成；`input/` 和线现在的补丁不一致就停下，绝不覆盖；复核正在跑就等它，不会开第二个；
  复核已经 DONE 就只打印总结。输入是在旁边建好再改名的（见 `review-input`），所以 Ctrl-C 或断线不会留下半截输入；复核在自己的会话里启动
  （和 `launch --detach` 一样），断线后它继续跑，再运行这条命令就是等它。
- `--max-budget-usd`、`--timeout`、`--resume` 原样传给 `launch --headless`；`--spec` 传给 `review-input`。
- 退出码：0 复核已交（有 DONE 和 `REVIEW.md`）；1 停在某一步；2 用法错误（线不存在、没有复核线、选项不对）。不加 `--write` 时同样的码表示：
  0 现在没有什么会让这几步停下（不表示复核已经存在），1 有一步会停（轮次已暂停、没预算、没登录、输入和补丁不一致……）；预览为此会做
  `launch --headless --write` 的启动检查。
- 停下时会打印接着做用的命令：已按 shell 加引号，并带上你给的 `--spec`、`--max-budget-usd`、`--timeout`、`--resume`。

它不合并任何东西，不改任何 Git 仓库、分支或 worktree，也不碰被复核的线。复核的补丁怎么处理（`pai round integrate --with-reviews`）仍由你决定。

## LANES.toml 里的复核线

LANES.toml 里某条 lane 写了 `review = true`，`pai round new` 会再建一条 `<lane>rev`（key、生成的定义、内置任务书和拒绝的情形见
[LANES.zh-CN.md](LANES.zh-CN.md)）。它在 `status` 和 `web` 里是一条普通的 lane。`pai round new` 不会启动它，pai 也不会
自动合并它的结果：被复核的 lane 做完后，运行 `pai round review LANE --write`（见上），或者手工分步：先 `pai round review-input LANE LANErev --write`，再 `pai round launch LANErev`。
复核线为 blocker 和 major 写的补丁照旧由 `pai round integrate --with-reviews` 处理。
