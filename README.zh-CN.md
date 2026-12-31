# pai：个人 AI 工作台

[English](README.md) | 简体中文

**PAI 是多个编码 agent 并行工作的润滑层。** 每一轮工作所需的东西，由它准备好、串起来、收回来交给你。所有最终决定都由你来做。它不替换、也不包装 Claude Code 或 Codex，而是在它们旁边工作。

和 LangGraph、CrewAI、AutoGen、OpenAI Agents SDK 这类"主 agent 统领子 agent"的框架相比（依据它们自己的文档，见 [docs/WHY-PAI.md](docs/WHY-PAI.md)），区别有三点：

1. **由人决定，不由主 agent 决定。** agent 只提建议；悬而未决的问题会做成决策单交给你，附上选项和推荐。
2. **状态是文件，不在运行时里。** 交接、queue 和决策都是文件夹里的 Markdown。清空对话或者重启机器都不会丢，任何编辑器都能读。
3. **不换引擎。** PAI 驱动的就是你已经在用的 Claude Code 和 Codex 会话。驱动它们的 prompt 是一个带版本号的库，只有经你批准才会改。

| 你现在是…… | 去读 |
| --- | --- |
| **第一次使用 PAI** | [docs/FIRST-USE.zh-CN.md](docs/FIRST-USE.zh-CN.md)：从零到跑完第一轮，每一步都写了预期输出 |
| **开始新的一轮，或者要升级** | [docs/REFRESH.zh-CN.md](docs/REFRESH.zh-CN.md)：升级和回滚、从合并后的 main 开新一轮、常见的坑、恢复 |
| **查资料** | [docs/README.md](docs/README.md)：每份文档回答什么问题；术语见 [docs/GLOSSARY.zh-CN.md](docs/GLOSSARY.zh-CN.md) |

**赶时间？** [QUICKSTART.zh-CN.md](QUICKSTART.zh-CN.md)：安装、第一个任务、浏览器控制台、升级、卸载。

**安装。** 拿不准用哪种，就用发布归档，[docs/FIRST-USE.zh-CN.md](docs/FIRST-USE.zh-CN.md#2-安装-pai) 里一步一步写了（方式 A：会校验 sha256，下载之后不需要联网，并保留上一个版本方便回滚）。**如果你已经在用 [uv](https://docs.astral.sh/uv/)**，一行就能装（Linux、macOS 或 WSL；需要 git）：

```sh
uv tool install git+https://github.com/WorldVanquisher/personal-ai-workbench@v1.1.0
```

如果 uv 提示它的 bin 目录不在 PATH 里，运行它打印的那行 `export PATH=…`（或 `uv tool update-shell`），然后打开一个新终端。接着在你的 Git checkout 里依次运行：`pai doctor` → `pai init` → `pai task new "标题" --write` → `pai run --dry-run`。升级：把这一行里的版本号换成新版本再运行一次。卸载：`uv tool uninstall pai-workbench`（配置和任务笔记会保留）。压缩包在 [v1.1.0 发布页](https://github.com/WorldVanquisher/personal-ai-workbench/releases/tag/v1.1.0) 上，用法见下面的“快速开始”。

PAI 把一个 AI 辅助项目的“工作记忆”保存在普通的 Markdown 文件里，并在你的控制下让编码 agent 基于它干活。

- **核心**（`pai context`、`pai handoff`）：为 agent 会话提供它必须遵守的项目上下文（规则、人的决定、状态、限制），结束时生成一份 handoff 草稿。支持 Windows、macOS、Linux；需要 Python 3.11+；只用标准库；不联网、不调用模型；不执行任何命令，包括 Git。
- **工作台**（`pai doctor`、`init`、`task`、`run`、`status`、`pr`、`next`、`cleanup`；从 0.3.0 起在同一个压缩包里，位于 `swarm/`）：并行运行 Claude Code 和 Codex，每条 lane 一个 tmux 窗口、一个 Git worktree、一个分支。任务来自 Markdown 笔记；发布只经过你批准的检查和你自己合并的 PR。支持 Linux、macOS 和 WSL（需要 tmux）。
- **在浏览器里**（0.4.0 新增，实验性）：`pai web` 在 127.0.0.1 上显示一次运行的所有 lane：实时显示每个 agent 的屏幕，可以直接往里打字（支持 Ctrl、方向键和输入法），把剪贴板内容作为一整段粘贴进去，每条 lane 的 worktree 里还可以开一个 shell，任务笔记在 Markdown 编辑器里打开。`pai paste LANE FILE` 在终端里用同样的方式发送很长或多行的消息。`pai edit FILE.md` 打开单个 Markdown 文件，带实时预览，保存前需要确认；它在原生 Windows 上也能用。三者都拒绝往 agent 的“是否信任此文件夹”提示里粘贴；这个提示由你自己回答。

## 快速开始：从压缩包到第一个任务

Linux、macOS 或 WSL，需要 Python 3.11+、git 和 tmux。全程不需要 sudo，也不需要把脚本管道给 shell：

```sh
sha256sum -c pai-workbench-1.1.0.tar.gz.sha256      # macOS：shasum -a 256 -c pai-workbench-1.1.0.tar.gz.sha256
tar -xzf pai-workbench-1.1.0.tar.gz
pai-workbench-1.1.0/bin/pai install                  # 校验后复制到 ~/.local/share/pai-workbench，`pai` 放在 ~/.local/bin
```

如果 `install` 提示 `~/.local/bin is not on PATH`，运行它为你的 shell 打印的那一行（bash：`echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.bashrc`），然后打开一个新终端。接着在你的 Git checkout 里：

```sh
pai doctor               # 工具、agent 登录、远程访问；不做任何改动
pai init                 # 问几个问题；直接回车即采用建议的默认值
pai task new "Add a --json flag to export" --body "Done when: make test passes" --write
pai run --workers 1 --dry-run   # 只显示将要做什么；不做任何改动（不加 --workers 1 会规划两条 lane，第二条空闲）
pai run --workers 1             # 启动 agent，一个 tmux 窗口
pai status               # 每条 lane：进程、信任提示、输入框、任务派发、Remote Control
pai web                  # 在浏览器里查看同一次运行（Ctrl-C 停止）
```

`pai guide` 会在一个可删除的文件夹里，用一个假的 worker 离线走完这整条路径（不需要账号或网络）。单独运行 `pai` 会再次显示这条路径；`pai --help` 列出所有命令。如果某条 lane 在等 agent 首次使用时的“是否信任此文件夹”提示，`pai status` 会说明，`pai trust` 会逐个打开提示让你回答，任务随后送达。升级就是用新压缩包重复上面三行：任何一步失败，旧版本都照常可用；你的配置和任务笔记不会被改动。

**获取压缩包。** 从 [v1.1.0 发布页](https://github.com/WorldVanquisher/personal-ai-workbench/releases/tag/v1.1.0) 下载 `pai-workbench-1.1.0.tar.gz` 和它的 `.sha256`（`.zip` 内容相同，供 Windows 使用）。也可以在仓库的 Git clone 里构建同样的压缩包（压缩包里没有 `tools/`）：`python3 -B tools/build_bundle.py --out dist`。

从远程仓库开始时，pai 会克隆到它管理的 checkout，在你审阅之前不启动任何 agent：`pai run --repo https://github.com/OWNER/REPO.git --workers 2 --agent claude --agent codex`。

## 平台

| | 核心 | 工作台 worker |
| --- | --- | --- |
| Linux（Debian/Ubuntu、Arch、Fedora/RHEL 系、Amazon Linux） | 支持 | 支持（tmux） |
| macOS | 支持 | 支持（tmux） |
| WSL | 支持 | 支持（tmux，在发行版内部） |
| 原生 Windows | 支持（`pai context`、`pai handoff`、`pai doctor --agents`、`pai edit`） | **不支持**：worker（以及 `pai web`）需要 tmux；请在 WSL 里安装 pai |

在原生 Windows 上，工作台命令会停下并提示改用 WSL。核心在 Windows 上的安装步骤见 INSTALL.md。

## 已测试、尚未实测、可选

- **已测试：** 核心、两种压缩包、`pai install` 和用 uv 安装的包，在 CI 中于 Windows、macOS、Linux 上测试（见 RELEASE_NOTES.md）。工作台用假 agent、假 GitHub、假 SSH 和隔离的 tmux server 在 Linux 上测试：分别从压缩包和在干净容器里 `uv tool install` 发布 tag 开始，一直到第一个任务送达。
- **开发者尚未实测：** 工作台对接真实的 Claude Code、Codex、GitHub 和 SSH；工作台在 macOS 上的运行与派发（那里的 CI 只检查安装、核心以及工作台能否加载）。由所有者执行的检查清单是 `swarm/SMOKE.md` 和 `swarm/LIVE-VALIDATION.md`。
- **可选：** JEV（TypeSafe）作为任务分诊和审阅的参考信号；它永远不能推翻检查结果。目前只对模拟端点测试过；`pai jev check` 会在你决定时发送那一次真实请求。
- **实验性：** `pai web` 和 `pai edit` 只监听 127.0.0.1，并用一个只能用一次的登录链接保护；从另一台电脑访问请用 SSH 隧道。已在 Linux 上用假 agent 和一个记录终端输入的程序测试（逐字节核对每次粘贴和按键、拒绝粘贴到信任提示、各项安全检查）；CI 会在 Linux、macOS 和原生 Windows 上从安装好的包运行一次完整的 `pai edit` 会话（实际运行结果见 RELEASE_NOTES.md）。尚未用真实的 Claude Code 或 Codex 试过，也没有在 macOS 或 Windows 的桌面浏览器里手动试过。
- **仅限源码 checkout，实验性：** 面向多个文件夹、长期运行的 Markdown 服务器（`pai setup --experimental server`）；见 `swarm/mdserver/README.md`。

## 文档

- [INSTALL.md](INSTALL.md)：用 uv 或压缩包安装、升级、Windows；[REFERENCE.md](REFERENCE.md)：核心命令。
- `swarm/WORKBENCH.md`（压缩包和 checkout 里都有）：工作台指南，包括平台安装、配置、文件夹信任、SSH、清理和 JEV 费用。
- 提交审阅前检查改动：`python3 -B tools/verify.py` 运行核心和工作台测试套件（文件句柄泄漏也算失败），构建两种压缩包并做冒烟测试，然后运行 headless 测试、从刚构建的压缩包开始的新用户验收、QUICKSTART 演练、浏览器控制台演练和安装包检查（安装、升级、卸载）。测试目录自动发现（`--list`）；缺少所需工具（tmux、uv、setuptools）的步骤会标为跳过；汇总给出每一步的耗时和每个被跳过的测试及原因。`--quick` 只运行核心套件和压缩包检查。
- `swarm/RUN-STATE.md`（运行状态名称、标识符以及每种状态背后的证据）和 `swarm/BACKENDS.md`（每个代理后端提供的能力，以及如何新增一个）；两者都随压缩包发布。
- [docs/1.0/](https://github.com/WorldVanquisher/personal-ai-workbench/tree/v0.5.0/docs/1.0/)：给所有者的 1.0 提案：验收清单、平台、兼容性承诺、实验功能政策、能力矩阵、从 0.4.x 迁移、真实代理冒烟清单、待办列表（英文）。
- [SESSION_START.md](SESSION_START.md)：agent 会话的开场提示；[RELEASE_NOTES.md](RELEASE_NOTES.md)：变更与测试记录。

许可证：MIT，见 [LICENSE](LICENSE)。
