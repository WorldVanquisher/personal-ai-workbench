# 第一次使用：从零到跑完第一轮

[English](FIRST-USE.md) | 简体中文


这一页带你从一台什么都没装的机器开始，跑完一轮只有一个 worker 的工作。每一步都写了三样东西：命令、应该看到什么、看到别的怎么办。

没有任何背景的新用户在空的 home 目录里，用 pai 0.5.0 的发布归档照这一页走过第 1 到 5 节（2026-11-23，Linux，没有装 Claude Code 或 Codex）。之后第 2a 节和第 5 节按一步到位的 `pai init` 重写了：仓库、本地远端和所有配置文件现在都由它自己建（R7，2026-11-24；有一个从空目录开始的自动测试，还没有人亲自走过）。

*lane*、*worker*、*handoff*、*trusted root* 这些词见[术语表](GLOSSARY.zh-CN.md)。这些步骤真正在哪些平台上跑过，见 [FIRST-USE-PLATFORMS.md](FIRST-USE-PLATFORMS.md)（英文）。

> **必须由人来做的事。** 其余的准备工作 pai 都会做好，但下面五件事 pai 从不替你做，worker 也不能做：
>
> 1. **回答文件夹信任提示。** agent 问要不要信任某个文件夹时，由你读问题、回答（`pai trust`）。见[第 6 步](#6-第一轮一个-worker)。
> 2. **登录。** `claude` 然后 `/login`，或者 `codex login`。pai 只检查你有没有登录。
> 3. **合并。** 检查通过后 pai 可以开 PR（`pai pr open`），在 GitHub 上合并由你来做。
> 4. **定预算。** 开几个 worker、用哪个模型、每轮花多少钱。pai 显示它能看到的花费，但从不替你提高上限。
> 5. **回答决策单。** 每个问题都附了选项和推荐，由你勾选。

## 1. 需要准备什么

- Linux、WSL（Ubuntu）或 macOS。workbench 在 macOS 上还没实际跑过，见平台页。原生 Windows 上请把 pai 装进 WSL。
- Python 3.11 或更新、`git`、`tmux`。用下面的命令检查：

  ```sh
  python3 --version && git --version && tmux -V
  ```

  预期：三行输出，例如 `Python 3.12.3`、`git version 2.43.0`、`tmux 3.4`。要求是 Python 3.11 或更高、任意 git 2.x、任意 tmux 3.x。

  **tmux 低于 3.8**（Ubuntu 和 WSL 自带的是 3.6）时，这一页的所有步骤照常可用。只有 `pai round`（第 9 节）受影响：3.8 以前的 tmux 无法报告 agent 有没有开启 bracketed paste，所以 `pai round launch`、`inject` 和 `next --send` 只往运行着 Claude Code 或 Codex 的 pane 里粘贴，其他程序一律拒绝（见 [`docs/ROUND.md`](https://github.com/WorldVanquisher/personal-ai-workbench/blob/v0.5.0/docs/ROUND.md) 的 tmux version and bracketed paste 一节）。

  如果缺了某一个（`command not found`），或者版本太旧：

  - Ubuntu 或 WSL：`sudo apt-get install -y python3 git tmux`
  - Fedora：`sudo dnf install -y python3 git tmux`
  - Arch：`sudo pacman -S python git tmux`
  - macOS：`brew install python git tmux`

  装好后再跑一遍上面的检查命令。装好 pai（第 2 步）之后，`pai setup --install-missing` 也能帮你装 git 和 tmux。Python 低于 3.11 时，`pai` 会停下，并说出它找到的版本。
- **从第 6 节开始**需要装好并登录 Claude Code 或 Codex。第 1 到 5 节没有它们也能做完：第 4 步的演练用的是假 worker，`pai doctor` 把缺的 agent 列在 `FOR YOUR FIRST RUN` 下面，不算失败。怎么装，第 6 节开头有说明。

## 2. 安装 pai

下面两种方式选**一种**。拿不准就选方式 A：下载之后不再需要联网，而且会保留上一个版本，方便回滚。如果你已经在用 uv，方式 B1 就是 README 里的一行安装。

### 方式 A：发布归档（下载完就不需要联网，也不需要 Python 打包工具）

从[发布页](https://github.com/WorldVanquisher/personal-ai-workbench/releases)下载 `pai-workbench-<版本>.tar.gz` 和对应的 `.sha256`，或者直接用下面的命令下载。在仓库的 Git clone 里也可以自己生成（压缩包里没有 `tools/`）：`python3 -B tools/build_bundle.py --out dist`。

```sh
mkdir -p ~/Downloads && cd ~/Downloads
U=https://github.com/WorldVanquisher/personal-ai-workbench/releases/download/v1.1.3
curl -fLO "$U/pai-workbench-1.1.3.tar.gz" && curl -fLO "$U/pai-workbench-1.1.3.tar.gz.sha256"
sha256sum -c pai-workbench-1.1.3.tar.gz.sha256     # macOS：shasum -a 256 -c …
tar -xzf pai-workbench-1.1.3.tar.gz
pai-workbench-1.1.3/bin/pai install
```

预期：

- 先看到 `pai-workbench-1.1.3.tar.gz: OK`；
- 然后 `install` 打印 `N files match SHA256SUMS`（N 随版本不同）、版本目录（`~/.local/share/pai-workbench/versions/1.1.3`）和启动器（`~/.local/bin/pai`）。

如果它说 **`~/.local/bin is not on PATH`**，就运行它打印的这两行：

```sh
echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.bashrc    # 以后每个新终端都生效
export PATH="$HOME/.local/bin:$PATH"                          # 当前这个终端立即生效
```

如果 `sha256sum -c` 显示 `FAILED`，删掉两个文件重新下载，不要安装。如果 `bin/pai install` 报错停下，说明什么都没改；错误信息里会写出是哪个文件或文件夹的问题（例如 `~/.local/share` 不可写）。处理好之后，再运行同一行命令。

手册（README、QUICKSTART、INSTALL 和本页）留在解压出来的文件夹里，安装后的版本目录里也有一份。

### 方式 B：Python 包

这个包里**没有手册的本地副本**，请到 GitHub 上的 `docs/` 目录看。先看看有没有 uv：运行 `uv --version`。打印出版本号就用 B1；显示 `command not found` 就用 B2。

**B1，用 [uv](https://docs.astral.sh/uv/)：**

```sh
uv tool install git+https://github.com/WorldVanquisher/personal-ai-workbench@v1.1.3
```

成功时显示 `Installed 1 executable: pai`。如果 uv 提示它的 bin 目录不在 PATH 里，运行 `uv tool update-shell`，然后开一个新终端。

**B2，没有 uv（用虚拟环境加 pip）：**

```sh
python3 -m venv ~/.venvs/pai
~/.venvs/pai/bin/pip install git+https://github.com/WorldVanquisher/personal-ai-workbench@v1.1.3
mkdir -p ~/.local/bin && ln -s ~/.venvs/pai/bin/pai ~/.local/bin/pai
```

成功时，pip 的最后一行是 `Successfully installed pai-workbench-1.1.3`，`ln` 什么都不输出。`~/.local/bin` 必须在 PATH 里，用方式 A 里那两行 `PATH` 命令；这种方式不会替你打印它们。

B2 出错时：

- `python3 -m venv` 报 `ensurepip is not available`：先装 venv 模块（Ubuntu 或 WSL 上是 `sudo apt-get install -y python3-venv`），再重来。
- pip 报 `Cannot import 'setuptools.build_meta'`：pip 构建这个包需要 setuptools，但没能下载下来。连上网络，或者先运行 `~/.venvs/pai/bin/pip install setuptools`，再重跑安装那一行。
- `ln` 报 `File exists`：那里已经有一个旧的 `pai`。用 `ls -l ~/.local/bin/pai` 看一下，如果是你自己装的就删掉，再重跑 `ln` 那一行。

### 确认安装成功

```sh
pai --version
```

预期：`pai 1.1.3`。如果看到 **`pai: command not found`**，开一个新终端，或者运行上面那行 `export PATH=…`。

## 2a. 一个带远端的 Git 仓库

pai 要在一个 Git checkout 里运行，而且它的 `origin` 上要有基准分支（通常是 `main`），因为每一轮都从它开始。这些不用你手工准备：缺什么，`pai init`（第 5 步）就建什么。

- **你自己的项目**：用它的 clone。

  ```sh
  git clone https://github.com/YOU/yourproject.git ~/code/yourproject
  cd ~/code/yourproject
  ```

- **想练习、又不想碰真实项目**：一个空目录就够了。第 5 步里，`pai init` 会把它变成 Git 仓库，给它一个放在本机目录里的"远端"，写好起步用的文件，再做第一次提交。

  ```sh
  mkdir -p ~/code/practice && cd ~/code/practice
  ```

- **一个有文件、但还不是 Git 仓库的文件夹**（静态网站、Go 或 JavaScript 项目、一些脚本）：先自己 `git init`，先写好 `.gitignore`（`.env` 这类密钥、`node_modules/`、构建产物），看一眼 `git status`，只 `git add` 你要保留的文件，再 `git commit`。如果让 `pai init` 来建仓库，它的第一次提交只包含它自己的起始文件（`AGENTS.md`、`CLAUDE.md`、`.env.example`、`.gitignore`），而 agent 的 worktree 是从这次提交建出来的，里面就没有你的文件。你的项目不需要是 Python，也不需要有测试。

  然后，在 `pai init`（第 5 步）之后、第一个 round 之前，提交它写的文件（这两行 `pai init` 会打印出来）：

  ```sh
  git add AGENTS.md CLAUDE.md .env.example .gitignore
  git commit -m "pai init"
  ```

  只有 `pai init` 打印了 `created local remote … as origin` 这一行时才推：这时 `origin` 是 pai 在本机建的一个文件夹，文件夹里已经有提交时它是空的，第一次 `pai round new` 会停下，报 `cannot read origin/main with git ls-remote: the remote has no branch main`。先用 `git remote -v` 看一下（那个文件夹在 `~/.local/share/pai/remotes/` 下面），再把你的分支推上去（分支不叫 main 的话，推你的分支名）：

  ```sh
  git remote -v
  git push -u origin main
  ```

  如果 `origin` 是你自己的远端（GitHub 或别的服务器），不要做这一步推送。pai 从不替你推：如果第一个 round 说远端没有 `main` 分支，要不要、什么时候把 `main` 推上去由你决定；这个分支到远端之前，round 开不起来。

在新机器上，先确认 git 知道你的名字，不然 `pai init` 会在第一次提交之前停下，并打印下面这两行。每一行要么显示你已经设好的值，要么设一个（换成你自己的）：

```sh
git config --global user.name  || git config --global user.name "Your Name"
git config --global user.email || git config --global user.email "you@example.com"
```

远端是本机目录时，pai 开不了 GitHub PR；本页其余的步骤都能照常做。

## 3. 检查机器：`pai doctor`

```sh
cd ~/code/practice        # 你的 checkout，或者练习用的空目录
pai doctor
```

预期输出：

- `ESSENTIAL` 段：pai、pai on PATH、git、tmux、ps 各一行，都是 `ok`。
- `OPTIONAL` 段：gh。
- 缺 claude 或 codex 时，还有一段 `FOR YOUR FIRST RUN`。
- 最后是：

```
info           project                …/practice is not inside a Git checkout   -> cd /path/to/your/checkout && pai init
doctor changed nothing. (No pai project here: `pai init` in your checkout.)
Next: …/docs/FIRST-USE.md, section 5 "Save this checkout's defaults: pai init".
中文：…/docs/FIRST-USE.zh-CN.md 第 5 节「保存这个仓库的默认设置」。
```

（在你自己项目的 clone 里，`project` 那一行写的是 `… is a Git checkout without pai defaults yet   -> pai init`。）

`Next:` 那一行指向安装目录里的英文页，下面 `中文：` 那一行指向这一页（中文页）；它跳过了第 4 步的演练，因为演练是可选的。`pai doctor` 什么都不改，以 0 退出。到第 6 节之前，缺 `claude` 或 `codex` 都没关系：doctor 把它列在 `FOR YOUR FIRST RUN` 下面，安装命令放在 `REPAIR` 里（标着 `# before pai run`），不算失败。现在先不用管。`OPTIONAL` 下面如果有一行 `NOT LOGGED IN  gh login`，也没关系：只有 `pai pr open` 需要它（第 7 步）。

如果 `ESSENTIAL` 里有一行不是 `ok`，这一行末尾会有 `->`，后面跟着修复它的命令。运行那条命令，再跑 `pai doctor`，直到 `ESSENTIAL` 这一段全是 `ok`。常见的几种：

- 缺 `tmux` 或 `git`：`pai setup --install-missing`。
- "pai on PATH" 那一行指向的是另一个 pai：按第 2 步改 PATH。
- `pai` 那一行本身不是 `ok`（文件和 SHA256SUMS 或包的 RECORD 对不上）：安装的副本被改过了，重新安装（第 2 步）。

## 4. 离线演练：`pai guide`

```sh
pai guide
```

大约 5 秒跑完。pai 会在 `/tmp/pai-guided-demo-…` 下建一个用完就扔的演示：一个合成项目、一份任务笔记、一个**假的** worker。然后用正常的命令走一遍：预演（dry-run）、正式运行、看状态、看 worker 的交接、收尾。

预期的最后几行：

```
Done: the guided run went plan -> dispatch -> delivered -> completed, with a fake worker.
Next, with your own project: …/docs/FIRST-USE.md, section 5 "Save this checkout's defaults: pai init", then section 6 …
中文：…/docs/FIRST-USE.zh-CN.md 第 5 节「保存这个仓库的默认设置」，然后第 6 节「第一轮：一个 worker」。…
Remove this demo: pai guide --cleanup /tmp/pai-guided-demo-XXXX
```

看完之后，运行它打印的那行 `--cleanup`。这个命令一次只接受**一个**文件夹，有两个演示就运行两次。

如果最后没有出现 `Done:`：

- 显示 `pai guide needs tmux (the run itself uses them). Nothing was created.`（或者缺的是 `git`）：先把它装上（第 1 步），再运行 `pai guide`。
- 卡在第 3 步（dispatch）大约 20 秒后停下：运行 `pai doctor`，把所有不是 `ok` 的行修好。重试之前，用它打印的 `pai guide --cleanup …` 删掉做了一半的演示，然后再运行 `pai guide`。
- 其他情况：保留演示文件夹，把输出的最后 20 行和 `pai doctor` 的输出一起报告。

## 5. 保存这个仓库的默认设置：`pai init`

```sh
cd ~/code/practice
pai init
```

`pai init` 一次把这个目录为 pai 准备好。它会问几个问题，直接回车就保留 `[方括号]` 里的值。你看过要写的文件清单、回答"是"之前，它什么都不写。按下表回答：

| 问题 | 输入什么 |
| --- | --- |
| `No Git repository here (…). new here / clone URL / cancel [new]` | 回车。（只在还不是仓库的目录里问；`clone URL` 则改为 clone 一个仓库，clone 之前会问 `Clone … into …?`） |
| `Project name [practice]` | 回车 |
| `No origin remote. local (a bare repository at …) / url / none [local]` | 回车：远端放在本机的一个目录里。（只在没有 `origin` 时问） |
| `Base branch [main]` | 回车 |
| `Default agent (claude, codex, none) [none]` | `claude`（或 `codex`）。现在还没装也没关系，第 6 节之前装上就行 |
| `Review check NAME=COMMAND (- for none) [-]` | 练习目录：`test=test -f CONTRIBUTING.md`；你自己的项目：跑测试的那条命令，例如 `test=make test`（原因见下） |
| `Notes folder: own (pai's own folder …) or the absolute path of your Obsidian vault [own]` | 回车。**不需要** Obsidian，笔记就是普通的 Markdown 文件 |
| `Where to keep the JEV key (optional): none, store, file, env [none]` | 回车。JEV 是可选的第二意见（见[术语表](GLOSSARY.zh-CN.md#jev)） |
| `Write these? (y/n) [y]` | 看过上面的清单后回车（见下） |
| `Make the first commit with AGENTS.md, CLAUDE.md, .env.example, .gitignore and push it to the local remote? (y/n) [y]` | 回车。（只在 `pai init` 刚建的仓库里问） |

问 `Write these?` 之前，它把要写的每个文件分三组列出来，每个标明 `new`（新建）、`exists`（已存在，不动）或 `update`（只加写明的那几行）：

```
repository  …/practice
  new      AGENTS.md                    constitution skeleton (L0)
  new      CLAUDE.md                    @AGENTS.md
  new      .env.example                 variable names only
  new      .gitignore                   ignores .env
  new      CLAUDE.local.md              mastermind manual (untracked; .git/info/exclude)
  update   .git/config                  [pai] config, roundconfig, workbenchhome
configuration  ~/.config/pai
  new      config.toml                  core: [projects.practice]
  new      round.toml                   round: [project.practice]
  new      ~/.config/pai-workbench/projects/practice.toml workbench project practice
vault  ~/.local/share/pai/vault   (pai's own folder)
  new      Agent Inbox/                 folder
  …
```

- `AGENTS.md` 是一份写给所有 agent 的简短规则骨架，"Goal" 一节由你自己填。`CLAUDE.md` 里只有 `@AGENTS.md`，这样 Claude Code 会读它。`.env.example` 只放变量名，从不放值；`.gitignore` 让 `.env` 不进 Git。已经存在的文件从不覆盖。
- `CLAUDE.local.md` 里是 mastermind 手册。它不提交，lane 的 worktree 里也没有，所以只有你在这个目录里打开的会话会读到它。
- 三个配置文件的说明见 [CONFIG.zh-CN.md](CONFIG.zh-CN.md)。每个文件开头都写明了另外两个在哪里。
- 用你自己的 Obsidian vault 时，pai 只在其中的 `PAI/` 下面写文件，写之前还会再问一次。

**现在就设一个检查。** 没有检查时，`pai pr` 什么都不会发布，会报 `BLOCKED no approved check is configured`。检查是在每次 `pai run` 开始时复制进去的，所以之后再加的检查，要到**下一次** `pai run` 才生效。检查的名字用 `test`（第 7 步的预期输出用的就是这个名字）。练习仓库里没有测试，所以 `test=test -f CONTRIBUTING.md` 只检查 worker 有没有建出第 6 步要的那个文件；你自己的项目里，填跑测试的那条命令（`make test`、`npm test`、`pytest` 等）。

**项目里没有测试？** 检查不一定是测试：它是你批准的任意一条命令，worker 的改动可以接受时它以 0 退出。名字保持 `test`，命令用你的项目里最严的那一条，例如 `test=make build`、`test=npm run build`、`test=go build ./...`，或者 `test=sh -n scripts/deploy.sh`（只检查一个脚本的语法）。pai 把你写的这几个词当作一个程序和它的参数来运行，**不是**一行 shell：`pai init` 接受 `test=make build && sh -n x.sh` 而不报警告，但会把 `&&` 当成 `make` 的又一个参数存起来。要跑两条命令或用管道，请包一层：`--check "test=sh -c 'make build && sh -n scripts/deploy.sh'"`。在 `Review check` 那个问题里答 `-`（不设），或者不给检查，都会让 `pai pr` 一直 BLOCKED；命令行上的 `--check -` 不被接受（`pai init` 会回答 "a review check looks like NAME=COMMAND"）。`pai init` 写进 `AGENTS.md` 的 `Tests:` 一行和它下面的"测试通过才算完成"这句话，对不是测试的检查就不准了：把那一行改成你的命令；`AGENTS.md` 是你的文件。

预期的结尾：

```
config      core      ~/.config/pai/config.toml
config      round     ~/.config/pai/round.toml
config      workbench ~/.config/pai-workbench/projects/practice.toml
Edit any of them with nano; `pai doctor practice` checks every field (docs/CONFIG.md).
JEV key: none (change it with `pai init --api`).
Next: pai doctor practice; then open Claude Code here (`claude`) and say what you want in one sentence.
```

最后一行是最短的路：在这个目录里打开的 Claude Code 会话会读到 mastermind 手册，和你一起规划工作。这一页走的是一步一步的路（第 6 节）。`pai init` 还把 `workers = 2` 存为这个项目的默认值；`pai run --workers N` 只对这一次运行改掉它（第 6 步用 1）。

然后检查两次：

```sh
pai doctor practice
pai doctor
```

`pai doctor practice` 检查三个配置文件的每个字段，以及三者是否一致，最后一行是 `NO PROBLEMS FOUND`。有错时，每个错是一行 `PROBLEM`，写明文件、行号和字段，下面一行 `→` 说怎么改；这时 doctor 以 1 退出。

`pai doctor` 再检查一遍你的工具，现在还会多出 `ok  remote access` 和 `ok  project  practice: …` 两行。从这时起，你选的 agent 就算 `ESSENTIAL` 了：它还没装或者没登录的话，doctor 以 1 退出，最后一行是 `Next: install and log in to claude …`。这是第 6 节之前要做的一步。

如果 `pai init` 中途停下了：

- `… is a linked worktree. Run pai init in the main clone (…)`：`cd` 到它写的那个目录。
- `git does not know who you are, so pai init made no commit.`：运行第 2a 步的两行 `git config`，再运行一次 `pai init`。已经写好的部分会保留，显示为 `exists`。
- `your vault has no 'Agent Inbox' folder`：运行它打印的那行 `mkdir`，再运行一次 `pai init`。
- `not a terminal, so pai init cannot ask`：加上 `--yes`（见下）。

以后：

- 看三个文件在哪里：`pai init --where`。打开主配置：`pai init --edit` 会打印路径和 `nano` 那一行。
- 改某个回答：用 `pai init --update`，只传要改的值，例如 `pai init --update --check "test=make test"`。`pai config edit` 会打开整个工作台配置文件。
- 添加或更换 JEV key：`pai init --api`（隐藏输入；key 从不打印，也不写进任何配置文件）。

在脚本里、没有终端可以交互时，全部用默认值，只写不同的那几项（这里是练习目录）：

```sh
pai init --yes --default-agent claude --check "test=test -f CONTRIBUTING.md"
```

已有远端仓库时，在空目录里运行 `pai init --clone URL` 会先 clone 它；在没有 `origin` 的仓库里，`pai init --remote-url URL` 会加上这个远端（pai 从不往里推送）。

## 6. 第一轮：一个 worker

**先装好并登录你在第 5 步选的 agent。** `pai doctor` 的 `REPAIR` 几行写了在这台机器上怎么装（Claude Code 用 Anthropic 的安装脚本：doctor 不下载也不运行任何东西，那一行由你自己运行）。然后登录：运行一次 `claude`，在里面用 `/login`；或者 `codex login`。再跑 `pai doctor`，直到最后一行指向 `section 6 "Your first round"`。没有 agent 时，`pai run --dry-run` 会显示 `REFUSED lane a: claude is not installed or not on PATH` 并停下。

**`(rc)` 是什么意思。** dry run 会显示 `lane a  claude (rc)`。Claude 的 lane 默认用 Remote Control 模式启动，这样你还能在 claude.ai 上看着它、往里打字。这需要用 claude.ai 订阅账号登录（doctor 的 `claude remote control` 那一行会告诉你是不是）。用别的方式登录的话，就让 lane 在本地跑：给 `pai run` 加上 `--mode local`。Codex 的 lane 总是在本地跑。

```sh
pai task new "Add a contributing note" --body "Create CONTRIBUTING.md with three lines on how to run the tests." --write
pai run --dry-run --workers 1
pai run --workers 1 --yes
pai status
```

每条命令会显示什么：

- `task new … --write`：先显示笔记内容，然后是 `saved. Next: pai run --dry-run --workers 1   (then pai run --workers 1)`（只有一条 todo 笔记时；有两条或更多 todo 笔记时建议的是不带 `--workers 1` 的 `pai run --dry-run`）。不加 `--write` 只是预览；已经存在的笔记永远不会被覆盖。
- `run --dry-run`：显示 `lane a  claude (rc)  worktree …/practice-pai-lanes/a (new directory: the agent will ask for folder trust)` 和 `DRY RUN: nothing was fetched, created, written or started`。它打印的 run ID 不会沿用，正式运行时会换一个新的。
- `run --workers 1 --yes`：`--yes` 表示直接接受 dry run 显示的那个计划，不再问你确认；它永远不会替你回答 agent 的文件夹信任提示。先显示 `started a …`，然后每条 lane 是下面两种情况之一：
  - `task: delivered`：worker 已经收到任务，去第 7 步。
  - `waiting for folder trust`：agent 在问要不要信任这个新的 lane 文件夹，这时 `pai run` 以 1 退出。往下看。
- `status`：每条 lane 一段，包括 `lifecycle`、`trust`、`input`、`dispatch`、`rc`。只要每条 lane 的 agent 都在运行、也都拿到了任务，它就以 0 退出，哪怕 agent 还在干活。有 lane 需要你看一眼时，它**以 1 退出**：在等你（信任提示、任务还没送达），或者 agent 已经退出（干完活的 worker 也是这个样子）。看 `lifecycle` 那一行。
  所以退出码 1 不是出错；两个退出码也都不说明活干完了没有，那要看结果（第 7 步）。脚本里请改读 `pai status --json`：每条 lane 的 `lifecycle.state`（`running`：还在干；`delivered`：拿到了任务、现在又空闲了；`exited` 或 `stopped`：agent 已经不在了）和 `lifecycle.attention`（需要人看一眼时为 true）。

**lane 在等信任提示时**，按顺序做：

1. 运行 `pai trust`。它会在当前终端里打开那个等着的提示。读完问题，移到 **"Yes, I trust this folder"**（光标一开始停在 "No, exit"），按回车。你会回到自己的 shell，`pai trust` 自己会把等着的任务发出去，并显示 `Delivering tasks to lanes that are ready now:`。
2. 运行 `pai status`。预期：`dispatch  delivered: task add-a-contributing-note delivered`。
3. 只有它仍然显示 `queued` 时（比如你是在别处回答的提示：`pai attach a`、`pai web` 或 claude.ai 上的会话，而且回答时 `pai run` 已经返回了），才把任务发出去：

   ```sh
   pai resume
   ```

以后的轮次想避开这个提示，就把 worktree 都放在同一个已经信任过一次的文件夹下（[trusted root](GLOSSARY.zh-CN.md#trusted-root已信任的根目录)）。设置命令是 `pai init --update --worktree-root DIR`。

## 7. 收尾

**怎么判断 worker 做完了。** `pai status` 显示 `input ready`，只说明 agent 在等输入，不代表任务做完了。要看它实际交出了什么：

```sh
git -C ~/code/practice-pai-lanes/a log --oneline -3     # 这条 lane 的提交
pai pr plan a                                           # 会发布什么，还缺什么
```

`pai pr plan a` 什么都不改。它列出提交、PR 标题、配置的检查，以及每一条 `BLOCKED` 和原因；只要还有被拦住的项，它就以 1 退出。接下来：

```sh
pai pr check a      # 跑检查；预期：check test PASSED … review checks passed at <sha>
pai pr open a       # 推送分支并开 PR（只支持 GitHub 远端；先做一次 `gh auth login`）；合并由你在 GitHub 上做
```

练习仓库的远端是本地目录，所以 `pr plan` 会说 `BLOCKED cannot ask GitHub about existing PRs: the remote is not a GitHub repository`。这是预期的，做到 `pai pr check a` 就可以停了。

最后停掉 worker、关掉它的窗口。worktree、分支和笔记都会保留：

```sh
pai cleanup                        # 预览：会停掉什么
pai cleanup --apply --stop-running
```

如果 `pai pr check a` 对某个检查显示 `FAILED`，说明 worker 的改动没通过。先看那一行上面的检查输出，然后二选一：

- 在 worker 的窗口里让它接着改（`pai attach a`，或者 `pai paste a fix.md --enter`）；
- 自己在 lane 文件夹里改好并提交。

改完再跑一次 `pai pr check a`。如果 `pai cleanup` 显示 `keep: the worker is live`，就要像上面那样加 `--apply --stop-running`。

第一轮到这里就跑完了。接下来：

- **之后的每一轮**：看 [REFRESH.zh-CN.md](REFRESH.zh-CN.md)，内容包括升级 pai、从合并后的 main 开始、新建 worktree、发 prompt、续跑。
- **术语**：[GLOSSARY.zh-CN.md](GLOSSARY.zh-CN.md)。**其他文档**：[docs/README.md](README.md)。
- **多个 worker**：写两份任务笔记，然后 `pai run --workers 2`；`pai web` 可以在浏览器里看所有 lane。完整的两条 lane 的例子（附终端记录）见 [examples/two-lane-round/](https://github.com/WorldVanquisher/personal-ai-workbench/blob/v0.5.0/examples/two-lane-round/README.md)。

## 8. 出错时怎么办

用法：

1. 在**现象**一列里找到你看到的那条信息的第一行；
2. 运行**解决办法**一列里的命令；
3. 重做刚才失败的那一步。

表里每一行都是测试这一页时实际遇到过的。如果你遇到的情况不在表里，先运行 `pai doctor`，大多数问题它都会连同修复办法一起列出来。还是不行的话，把完整输出和 `pai doctor` 的输出一起报告。

| 现象 | 原因 | 解决办法 |
| --- | --- | --- |
| 刚装完就 `pai: command not found` | 当前终端的 PATH 里没有 `~/.local/bin` | `export PATH="$HOME/.local/bin:$PATH"`，并写进 `~/.bashrc`（第 2 步） |
| `sha256sum: WARNING: 1 computed checksum did NOT match` | 下载不完整或损坏 | 两个文件都重新下载；校验不过的归档永远不要安装 |
| `pai round launch` 拒绝发送：`this tmux cannot tell whether … asked for bracketed paste` | tmux 低于 3.8，而且 pane 里运行的既不是 Claude Code 也不是 Codex | 先在这个 pane 里启动 agent；如果确实要往别的程序里粘贴，用 `pai round launch LANE --allow-unbracketed` |
| pip 报 `Cannot import 'setuptools.build_meta'` | 没联网，或者没有 setuptools 却用了 `--no-build-isolation` | 让 pip 用隔离方式构建（需要联网一次），或者先在 venv 里 `pip install setuptools` |
| `pai install` 说 "an installed Python package …, not an extracted release archive" | 你是用 uv 或 pip 装的（方式 B） | 用当初安装的方式升级（[REFRESH.zh-CN.md](REFRESH.zh-CN.md#a-升级-pai)） |
| `pai doctor` 显示 `-> pai init` | 这个仓库还没有 pai 的默认设置 | 做第 5 步 |
| `pai doctor PROJECT` 显示 `WARNING … instructions source MISSING: AGENTS.md (not found; optional …)` | 仓库里没有 AGENTS.md | 不用处理：它是可选的，doctor 仍然显示 `NO PROBLEMS FOUND`；有这个文件时 `pai context` 会用它 |
| `pai init --no-input` 报 `the base branch of origin is not recorded locally. Pass --base BRANCH.` | clone 时仓库是空的，`origin/HEAD` 未知 | 加上 `--base main` |
| `pai task new …` 报 `no pai project here … Run pai init` | 这个仓库还没保存过 `pai init`，或者你不在仓库目录里 | `cd` 进仓库，做第 5 步 |
| lane 显示 `waiting for folder trust` | agent 在问新 lane 文件夹要不要信任 | `pai trust`（第 6 步）；pai 永远不会替你回答 |
| lane 显示 `queued: … the next pai resume … sends it` | 信任提示是在 `pai run` 返回之后才回答的 | `pai resume` |
| `pai status` 以 1 退出 | 有 lane 在等你、任务还没送达，或者 agent 已经退出（干完了或被停了） | 看 `lifecycle` 那一行；worker 干完了是正常的，去第 7 步 |
| `pai pr plan` 报 `BLOCKED no approved check is configured` | 没有设检查，或者检查是这次 run 开始之后才加的 | `pai init --update --check "test=make test"`，下一次 `pai run` 就会用上 |
| `pai pr plan` 报 `BLOCKED … the remote is not a GitHub repository` | `origin` 是本地或非 GitHub 的远端 | 练习时是预期的；真实工作请从 GitHub clone |
| `pai next` 报 `error: the following arguments are required: lane` | `pai next` 是给某一条 lane 派下一份任务笔记 | `pai next a`（先加 `--dry-run` 看看会派哪一份） |
| `pai guide --cleanup …` 报 `unrecognized arguments` | 一次给了多个文件夹，比如用了 `*` 通配 | 每个文件夹单独运行一次 `pai guide --cleanup DIR` |
| 收尾时提到 `rc up MANIFEST --resume` | 这是内部命令名 | 用 `pai resume` |
| `pai doctor` 显示 `linux (arch ), …` | 发行版没有版本号（Arch 是滚动更新的） | 无害 |


## 9. 可选：用 Obsidian 当控制台

一轮里有好几条 lane 之后，PAI 可以把这一轮的状态存成 vault 里的笔记：`PAI/Home.md`、每轮一张看板、每条 lane 一篇笔记、每个决策一篇笔记。之后，Obsidian（或者任何编辑器）就是你看、批、选的地方。这是 pai 0.5.0 新增的功能，属于 `pai round`（REFRESH 的 (b) 部分）。完整说明见 [OBSIDIAN.zh-CN.md](OBSIDIAN.zh-CN.md)。

下面的 `PROJECT` 是一个 PAI 项目名，用 `pai init PROJECT --repo PATH --vault PATH --memory DIR --inbox "Agent Inbox" --write` 登记一次。安装后的 `pai` 把它写进 `~/.config/pai/config.toml`；从 checkout 运行（`python3 -B bin/pai.py`）时，同一条命令写的是这个 checkout 里的 `pai.local.toml`（已被 git 忽略），所以要去 checkout 里找，而不是 home 目录。`pai doctor PROJECT` 会检查它。`--vault` 是你的笔记文件夹；`--memory DIR` 和 `--inbox` 是它里面的文件夹（比如 `PAI/memory` 和 `Agent Inbox`），inbox 必须已经存在。下面命令里的 `ROUND.json`，是 `pai round new --write` 为一轮建的文件，在 `<vault>/Agent Inbox/<轮次>/` 里（[REFRESH.zh-CN.md](REFRESH.zh-CN.md#b-每一轮的刷新) 的 (b) 部分）。

1. 在跑这一轮的机器上写出这些笔记：

   ```sh
   pai round status ROUND.json --write-vault
   ```

   成功的话，vault 里会出现 `PAI/Home.md`，它的 `updated:` 字段就是这次运行的时间。
2. 打开 `PAI/Home.md`。里面有四个区块：进行中的轮次、需要你处理的 lane（附原因）、还没回答的决策、还没批准的交接。不装插件时看到的是纯文本表格；装了 Dataview 会看到实时表格。
3. **回答决策。** 在 `PAI/decisions/<轮次>-<ID>.md` 的 front matter 里，把 `choice:` 设成 `options` 中的一项，然后运行 `pai decide answer --from-note "PAI/decisions/<轮次>-<ID>.md" --write`。成功的话，笔记会显示 `status: answered`。
4. **批准交接。** 读 `Agent Inbox/<轮次>/<线名>/cp-X/HANDOFF.md`，在它的 front matter 里设好 `approved: true`，然后运行 `pai handoff approve PROJECT "Agent Inbox/<轮次>/<线名>/cp-X" --from-vault`。成功的话，会显示 `approval: approved`，旁边多出一个 `DECISION.json`。封存后正文被改过的交接会被拒绝，并标上 `approval: stale`。

命令拒绝执行时，什么都不会写。提示里会写明原因：笔记被改过、choice 不在选项里，或者决策的文字变了。每种情况怎么处理，见 [OBSIDIAN.zh-CN.md](OBSIDIAN.zh-CN.md) 第 5 节。

## 10. 看规则，批一条提议

规则写在 `AGENTS.md`（宪法）和 `docs/contracts/`（契约）里。worker 从不直接改它们：它**提议**一处修改，由你在一页上批准。这一节不需要任何 agent 和账号，大约 5 秒演练一遍，只要 git 和 Python（不需要 tmux）。

1. 做一个演示轮次：两条 lane，一条等你处理的提议。

   ```sh
   pai guide --round
   ```

   成功的话，最后几行是 `Done: two lanes, one sealed proposal waiting for you.` 和 `Remove this demo: pai guide --cleanup /tmp/pai-guided-demo-XXXX`。再往上，你会看到 `pai round new` 列出两条 lane（每条都有一行 `l2 claude -> CLAUDE.local.md`：只对这条 lane 的指令），以及 `pai agents inbox` 列出 `DEM-A-P001  sealed  alpha`。
2. 打开这一页。把输出里 `pai worktree web --repo … --round … --no-browser` 那一行复制下来运行。

   成功的话，它会打印 `open: http://127.0.0.1:PORT/open?t=…`。打开这个链接一次（它会让你登录），再打开 `http://127.0.0.1:PORT/rules`。在远程机器上，先转发端口：`ssh -N -L PORT:127.0.0.1:PORT you@host`。
3. 看这一页。最上面是一张表，每条 lane 一行：做完没有、你能不能验收、该你做什么。下面是「待决」：卡片 `DEM-A-P001` 用 diff 显示这次修改（"不许运行任何 git 命令"变成"只读 git"）、它影响的 lane，以及它的 sha256。右边的面板显示这个 worktree 里的 worker 实际会加载的规则。
4. 点「批准」，在对话框里确认。这个按钮批准的正是卡片上 sha256 对应的那份内容：提议中途变了，它会拒绝，你刷新后重看。成功的话，状态栏显示 `DEM-A-P001: approved`，卡片从列表里消失。批准本身不改任何规则文件；之后由 PR 计划（`pai agents prplan`）一个提议一个 commit，交给你审。
5. 可选：在一份封存的交接卡片上写一条批注（「批注」框）。批注是 round 目录里单独的一个 Markdown 文件，不会改交接本身。
6. 用打印出来的 `pai guide --cleanup …` 删掉演示，按 Ctrl-C 停掉网页。

如果页面上没有提议，说明你启动网页时没带 `--round`，请用输出里的那一行。如果 `pai guide --round` 中途停了，它会保留文件夹并指出失败的步骤，把那一行报告给我们。

真实的一轮里，`pai round new` 会替你写好每条 lane 的规则文件，同一页会列出本轮所有要你决定的事：提议、封存的交接和决策单里的问题（见 [RULES-PAGE.md](https://github.com/WorldVanquisher/personal-ai-workbench/blob/main/docs/RULES-PAGE.md)，英文）。
