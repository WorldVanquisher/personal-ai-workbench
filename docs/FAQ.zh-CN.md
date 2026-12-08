# 常见问题

[English](FAQ.md) | 简体中文

这里是一些不属于操作步骤的问题，每个都给简短的回答。操作步骤见 [FIRST-USE.zh-CN.md](FIRST-USE.zh-CN.md) 和 [REFRESH.zh-CN.md](REFRESH.zh-CN.md)；术语见 [GLOSSARY.zh-CN.md](GLOSSARY.zh-CN.md)。

## 1. 一定要装 Obsidian 吗？

不需要。vault 就是一个放 Markdown 文件的文件夹，Obsidian 只是查看它的一种工具，任何编辑器都行。`pai init` 问笔记放在哪里时，直接回车，pai 就用它自己的文件夹。

## 2. PAI 会替我回答 agent 的文件夹信任提示吗？

永远不会。`pai status` 会显示 `waiting for folder trust`，`pai trust` 会把提示打开，由你来回答。`pai web` 和 `pai paste` 都拒绝往这个提示里粘贴。所有轮次都放在同一个 [trusted root](GLOSSARY.zh-CN.md#trusted-root已信任的根目录) 下面，提示就会少很多。

## 3. PAI 能替我 push 或合并吗？

- **push**：只有你运行 `pai pr open LANE` 时才会推送，而且前提是你配置的检查已经通过（`pai pr check LANE`）。永远不会强推。
- **合并**：永远不会，由你在 GitHub 上合并。
- **worker**：一轮里的 worker 根本不跑任何 git 写操作。

## 4. 能在 Windows 上用吗？

核心功能（`pai context`、`pai handoff`、`pai queue`、`pai edit`、`pai doctor --agents`）可以在原生 Windows 上运行。workbench（`pai run`、`pai status`、`pai web` 等）需要 tmux，所以在 Windows 上要把 pai 装进 WSL；在原生 Windows 上运行 workbench 命令，会停下并给出提示。各平台实际跑过什么，见 [FIRST-USE-PLATFORMS.md](FIRST-USE-PLATFORMS.md)（英文）。

## 5. 需要 JEV 吗？要花多少钱？

不需要。JEV 是可选的第二意见；`pai init` 问 JEV key 放在哪里时直接回车（`none`）就跳过。

- **花费**：2026-11-22 实测，每次请求大约 480 个输入 token，耗时 0.1–0.4 秒。
- **它判断什么**：它判断的是报告怎么写，不核实内容是不是真的，所以 pai 从不让它推翻真实的检查结果。

## 6. PAI 把状态存在哪里？

都存在文件里：

- **配置**：`~/.config/pai-workbench`（核心功能用 `~/.config/pai`）；
- **任务笔记**：你的笔记文件夹；
- **运行状态**：`~/.cache/pai-swarm`；
- **queue**：每个 queue 两个文件，queue 本身和只追加的 `.log`；
- **交接和 checkpoint**：vault 的 `Agent Inbox/` 里。

清空对话或者重启机器，都不会丢东西。见 [REFRESH.zh-CN.md](REFRESH.zh-CN.md#e-恢复)。

## 7. PAI 会把我的代码发到别处吗？

- **核心功能**：不联网，不调用模型，也不执行任何命令。
- **workbench**：会访问你的 Git 远端（fetch；只有 `pai pr open` 时才 push），并启动你配置的 agent。agent 会发送什么，是你和它的服务商之间的事。
- **JEV（启用时）**：只发送它要判断的那一段文字，triage 时是笔记，verify 时是报告。发送前会先去掉邮箱、密钥和会话链接。

## 8. `pai status` 为什么以 1 退出？

因为有 lane 需要你看一眼：在等你（信任提示、任务还没送达），或者 agent 已经退出（干完活的 worker 也是这个样子）。0 表示每条 lane 的 agent 都在运行、也都拿到了任务，哪怕还在干活。具体情况看每条 lane 的 `lifecycle` 那一行。

## 9. 信任提示已经回答了，任务却还是 `queued`

你回答的时候 `pai run` 已经返回了，所以没有谁在负责发送任务。运行 `pai resume` 即可。（如果是用 `pai trust` 回答的，它会自己把等着的任务发出去。）

## 10. 能用 Codex 代替 Claude Code 吗？

可以。`pai init` 会问默认 agent，也可以每次运行时用 `pai run --agent codex` 指定。Codex 的 lane 没有 Remote Control 模式（`pai status` 显示 `rc not-supported`），要用 `pai attach` 或 `pai web` 来跟进。

## 11. 在服务器上用 `pai web` 安全吗？

它只监听 127.0.0.1，登录链接只能用一次。要从另一台电脑访问，用 SSH 隧道：在服务器上运行 `pai web --no-browser --port 8766`，然后在你的笔记本上运行 `ssh -N -L 8766:127.0.0.1:8766 YOU@SERVER`。这个功能还是实验性的。

## 12. 怎么卸载？

| 安装方式 | 删除 |
| --- | --- |
| 发布归档 | `rm ~/.local/bin/pai` 和 `rm -r ~/.local/share/pai-workbench` |
| uv | `uv tool uninstall pai-workbench` |
| venv 里的 pip | `rm ~/.local/bin/pai` 和 `rm -r ~/.venvs/pai` |

你的配置、任务笔记、交接和运行状态都会保留，要你自己删除。

## 13. 该看 QUICKSTART 还是 FIRST-USE？

- **QUICKSTART** 是给已经熟悉 Git、tmux 和自己的 agent 的人看的短路径。
- **FIRST-USE** 是完整路径：每一步都写了预期输出，以及输出不一样时怎么办。它是在一个空的 home 目录里实际走一遍之后写出来的。

## 14. 为什么说 AGENTS.md 是心脏？

每个 agent 会话在每个任务开始时都先读它，所以它写得好不好，决定了每个 worker 干得好不好：

- 这里写错一条规则，每条 lane 都会照着错；
- 这里有一段过时的进度说明，每条 lane 都会被误导；
- 一份 1000 行的文件，会让每个会话在打开第一个源文件之前，就先花掉一大块上下文。

所以 PAI 把它拆成四层：简短的宪法（L0）、按领域分的契约（L1）、PAI 为每条 lane 写的指令（L2），以及等你决定的提议（L3）。见 [AGENTS-LAYERS.zh-CN.md](AGENTS-LAYERS.zh-CN.md)；一份真实的 1074 行文件怎么拆，见 [research/FLH-AGENTS-ANALYSIS.md](https://github.com/WorldVanquisher/personal-ai-workbench/blob/v0.5.0/docs/research/FLH-AGENTS-ANALYSIS.md)（英文）。

## 15. 为什么叫"润滑层"？

PAI 不替代 agent，也不替你做决定。每一轮工作所需的东西，由它准备好、串起来、收回来交给你，让你能快速、有依据地做决定。见 [WHY-PAI.md](WHY-PAI.md)（英文）。

## 16. `pai status` 说某条 lane `blocked on a dialog`，怎么办？

Claude Code 在等一个回答（权限框、"Teach auto mode"，或别的对话框），所以不管进程还在不在，这条 lane
并没有在干活。`pai status` 把它标成 `not-accepting-input`，打印 `NEEDS YOU` 和确切的命令
（`pai attach LANE --run RUN`），并以 1 退出。到窗口里回答，再用 Ctrl-b d 脱离。pai 和 mastermind
都不会替你回答。

## 17. `pai logs LANE` 显示什么？

Claude 的 lane：显示 Claude 自己的对话记录里最后一条回复（回答和交接），不是屏幕最后几行（全屏界面的
底部是输入框）。`--tail N` 只取最后 N 行。`pai logs LANE --screen` 和 `--follow` 显示屏幕，二者都会去掉
Claude 的灰色输入建议和空行。找不到对话记录时，退回显示屏幕。

## 18. 没有 GitHub PR，lane 能接下一个任务吗？

能，适用于本地远端，或者你自己在本地合并的情况。`pai task done NOTE` 表示任务完成（由你确认，pai 记下
`done_by: owner` 和时间）。`pai cleanup --apply --stop-running` 把它停掉的 worker 的笔记标成 `stopped`，
Obsidian 就不会一直显示"在做"。然后 `pai next LANE --confirm-merged`：你声明这条 lane 的工作已经合并到
base 分支，git 必须认同（分支的 tip 在 base 分支里，或者你已用 `pai task done` 关掉笔记，squash 合并就这样
确认）。不加这个参数时，`pai next` 仍然等 GitHub 上已合并的 PR。

## 19. 有 lane 在等信任框，而我不在终端前

没有谁会替你回答，Remote Control 也不能：Remote Control 会话要信任框回答之后才连上。`pai status` 会写出
是哪条 lane 和命令：`pai attach LANE --run RUN`，或者在终端里用 `pai trust --run RUN` 依次走完每个信任框。
没有终端时运行 `pai trust` 不会打开任何东西，只打印同样的命令。之后 `pai resume` 把任务送过去。

## 20. 守卫是什么，怎么看？

对 Remote Control 的 Claude lane，`pai run` 用 `--settings` 启动 Claude，指向 `swarm/guard.py` 的钩子：
不能执行改变任何东西的 git 或 `gh` 命令，不能写 `.git`，不能写 lane 的 worktree 之外（笔记有 `paths:` 时，
是这些路径之外）。`pai status` 每条 lane 打印一行 `guard`，读的是正在运行的进程，所以没带守卫启动的
lane 会写 `off` 和原因。`pai run --no-guard` 只对这一次关掉；项目设置 `run.guard = false` 对所有 run 关掉。

设了 `paths:` 时，写目标必须是字面路径；例外是只赋值一次、自己单独一句、值是字面绝对路径的变量
（`W=/abs/dir; cp a $W/x`）和 `$PWD`；`git archive` 和 `git apply --check` 算只读。完整规则见 [ROUND.zh-CN.md](ROUND.zh-CN.md) 的 Guard 一条。

## 21. Claude 的 lane 除了 worktree 还能用哪些目录？

任务笔记所在的目录（lane 在那里读自己的笔记）会给每条 Claude lane 加上 `--add-dir`。要多加，例如前端
和 lane 共用的目录：`pai run --add-dir DIR`（可重复）、`PAI_RUN_ADD_DIRS`（用 `:` 分隔的列表），或项目
设置 `run.add_dirs`。不存在的目录会被略过。哪一项都不依赖 Obsidian vault。
