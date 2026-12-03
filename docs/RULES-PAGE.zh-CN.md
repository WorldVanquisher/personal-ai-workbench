# 规则页：做决定的那一页

[English](RULES-PAGE.md) | 简体中文

`pai worktree web` 在 `/rules` 提供一个页面。本轮留下的所有要 owner 决定的事都在这里决定；任何人也可以在这里看到某个 worker 实际加载了哪些规则。它不聊天、不改代码，也从不替你做决定。
离线的第一次演练：`pai guide --round`（[FIRST-USE.zh-CN.md](FIRST-USE.zh-CN.md) 里对应的小节由 init 线负责补）。老板视角和批注的设计：[REVIEW-NOTES.zh-CN.md](REVIEW-NOTES.zh-CN.md)。规则的层次（L0–L3）：[AGENTS-LAYERS.zh-CN.md](AGENTS-LAYERS.zh-CN.md)。

## 启动

```sh
pai worktree web --repo PATH --round "<vault>/Agent Inbox/<ROUND>/ROUND.json" --no-browser
```

它会打印 `open: http://127.0.0.1:PORT/open?t=…`；打开这个链接一次（让你登录），再去 `/rules`。`--round` 接受 ROUND.json 或它所在的文件夹；不带 `--round` 时，页面用 `$PAI_ROUND`，再不然用 `$VAULT` 下最新的未关闭轮次。手工保留的、没有 ROUND.json 的轮次文件夹也能用，只是没有 lane 数据。从另一台机器访问：`ssh -N -L PORT:127.0.0.1:PORT you@host`。

## 页面上有什么

| 部分 | 显示什么 | 数据 |
| --- | --- | --- |
| 老板视角（最上面） | 每条 lane：做完没有、能不能验收、哪些是你的事（封存的交接、提议、问题；**停在信任框或权限框的 lane 排在最前面，并写明你要运行的命令：页面不会替你按任何键**），以及还有几条批注没处理 | `GET /api/round/boss` |
| 决策台账 | 每个决定一行（决策单条目、交接、AGENTS 提议）：依据（路径 + sha256）、批准的版本（sha256）、谁做的决定（owner / mastermind 加 owner 原话，via web / note），以及决策单写的默认做法和有没有按默认执行。数据读自已有的文件，页面不另存状态 | `GET /api/round/ledger` |
| 待决 | AGENTS 提议（diff、影响的 lane、能不能打上、JEV 提示）、封存未批的交接、决策单里的问题 | `GET /api/round/decisions` |
| 批注 | 每份封存交接的卡片上有一个批注框 | `GET /api/round/notes`、`POST /api/round/note` |
| 规则面板 | 所选 worktree 里的 worker 加载的文件（L0/L1/L2）、规则、冲突、L2 过期提醒 | `GET /api/rules/effective` |

**待决是三条命令的并集**，所以页面和终端不会不一致：`pai decide list SHEET --open`、`pai handoff list`（已封存、未批准）和 `pai agents inbox ROUND`（已封存、未决定）。有测试逐个 id 对比。

## 按钮做什么

| 按钮 | 做什么 | 终端里的对应命令 |
| --- | --- | --- |
| 批准 / 拒绝 / 修改（提议） | `POST /api/rules/decide`：为这份提议的 sealed sha256 记录 DECISION.json；修改会采用你改过的 patch | `pai agents approve|reject|modify FILE --expect-sha …` |
| 批准 / 拒绝（交接） | `POST /api/round/handoff` | `pai handoff approve|reject PROJECT DIR --expect-sha …` |
| 回答（决策） | `POST /api/round/answer`：勾上方框，记录是谁回答的（`by owner, via web`） | `pai decide answer SHEET ID --sha … --choice …` |
| 保存批注 | `POST /api/round/note`：在 `<round>/_notes/` 下写一个新的 Markdown 文件 | `pai agents notes add|list|draft|done` 把未处理的批注变成下一步的输入；`withdraw` 撤回写错的 |

每个 POST 都需要已登录的会话**和** CSRF 请求头，并且 Host/Origin 必须是页面自己的。每个决定都带着页面当时显示的 sha256；如果这期间内容变了，服务器会拒绝（`409`），什么都不写，所以你批准的永远是你看到的那份。单独勾决策单的方框从不等于批准提议；提议自己的按钮会一起做这两件事。批准本身不改任何规则文件：之后 `pai agents prplan` 在临时克隆里一个提议一个 commit 做出计划，由你审查和发布；`pai agents log --merged SHA` 把合并记成一个规则版本。

## 在 Obsidian 里

`pai agents vault ROUND --write` 为每条 lane 写一份 `PAI/rules/<ROUND>-<lane>.md`：这个 worker 加载什么、规则数量、等你处理的提议以及它们影响哪些 lane。它和 `PAI/` 里的其他笔记一样是托管笔记（front matter 有 `pai_managed: rules/1` 和 `pai_sha256`；你手工改过的笔记从不会被覆盖）。它**只用来看**：没有 `choice:` 字段，因为批准需要在这一页上看到提议的 sealed sha256（或者在终端里写 `--expect-sha`），而不是在笔记里打一个勾。

## 它从不做的事

- 启动、停止 worker，或者给 worker 发消息。（`pai round stop`、`pai round inject` 是终端命令。）
- 修改 `AGENTS.md`、`CLAUDE.md` 或 `docs/contracts/`（L0/L1 只通过批准的提议和它的 PR 来改）。
- 自己调用 JEV。提议旁边显示的分数来自 `pai agents seal --jev`，只用来排序。
- 接受没有会话 cookie、没有 CSRF 请求头、或者没带它显示过的 sha256 的请求。

## 文件和路由

`swarm/rules_web.py`（路由）、`swarm/mdserver/static/rules.{html,js,css}`（页面）、`swarm/agents_inbox.py`（提议）、`swarm/review_notes.py`（老板视角、台账、批注和它们的处理）、`swarm/rules_vault.py`（Obsidian 笔记）。`GET /api/rules/inbox?round=` 只列提议。`round` 参数是形如 `R7-20261123` 的文件夹名，不是路径。
