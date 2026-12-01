# 一步到位的 `pai init`：从空目录到"会当 mastermind 的仓库"

[English](INIT.md) | 简体中文

<!-- doc_check: pending pai init --yes, pai init --api, pai init --new, pai init --clone, pai init --where, pai init --edit, pai init --remote-url, pai init --no-manual -->

状态：已在 R7-20261123 **做完**（R7-INIT-001 到 R7-INIT-015），基线 384605a；当时要等别的线改文件的几处（第 6 节）已在 NIGHT-20261201 合入，D-INIT-1 按 A（**按推荐，待 owner 确认**）。配置字段和报错见 [CONFIG.zh-CN.md](CONFIG.zh-CN.md)。代码：`pai/initcfg.py`（流程、写入函数、预览）、`pai/config.py`（校验、查找）、`pai/doctor.py`、`pai/cli.py`；测试：`tests/test_init_flow.py`、`tests/test_doctor_strict.py`。

目标体验（owner 批注 A12）：用户在空目录里运行 `pai init`，回答几个问题（或者每题都直接回车用默认值），然后在这个目录里打开 Claude Code，用一句话说要干什么。别的都不用手工准备：没有开场 prompt，没有笔记格式，没有 `round.toml`，也没有 `source env.sh`。

在这之前，走到这一步要三个工具加一个手写文件（DF1-20261123 演练）：手工 `git init` 并建本地远端（A1、A13），工作台的 `pai init`（项目默认值），core 的 `pai init PROJECT --repo … --vault … --memory … --inbox …`（交接），手写的 `round.toml`（F13、F4），以及每个 shell 都要 source 的 `env.sh`（F19）。即便这样，worker 还是卡在了 `pai handoff seal`，因为没人建过 core 配置（F21）。

## 1. `pai init` 按顺序做什么

每一步都写明它回应的批注。每一步先算出要做什么；在第 9 步的预览被确认之前，什么都不写。退出码和 pai 其他命令一样：0 完成，1 拒绝或需要你处理，2 用法错误（什么都没改）。

| 步骤 | 问什么（方括号里是默认值） | 写什么 | 批注 |
|---|---|---|---|
| 1 仓库 | 只在目录不在 Git 仓库里时问：`new here` / `clone URL` / `cancel` [new here] | 还不写 | A1、A13 |
| 2 远端 | 只在没有 `origin` 时问：`local bare` / `URL` / `none` [local bare] | 还不写 | A1、A13、F4 |
| 3 项目 | 项目名 [目录名]，基准分支 [main 或远端的默认分支] | 还不写 | F21 |
| 4 agent | 默认 agent [已安装的那个，否则 none]；模型和强度只能用参数指定 [agent 自己的默认值] | 还不写 | A2 |
| 5 检查 | 审查检查 `test=COMMAND` [无] | 还不写 | A2、F27 |
| 6 笔记 | vault：`pai 自己的目录` / `PATH 处我的 Obsidian vault` [pai 自己的] | 还不写 | A6、F23 |
| 7 key | JEV key 放在哪里：`凭据库` / `key 文件` / `环境变量` / `none` [none] | 还不写 | A2 |
| 8 手册 | 把 mastermind 手册写进这个 clone 的 CLAUDE.local.md [是] | 还不写 | A10、A11 |
| 9 预览 | 完整的文件清单，分三组（仓库、配置、vault），每个标明 new / exists / update；确认一次，用 Obsidian vault 时再单独确认一次 | 不写 | F23 |
| 10 写入 | | 预览里的全部内容，按第 2 节的顺序 | A1、A2、A8、A10、A11、F13、F19、F21 |
| 11 报告 | | 不写；打印配置文件的位置、怎么改、下一条命令 | A2、A12 |

`pai init --yes` 每个问题都用默认值，并确认预览；它给 CI、新手线和脚本用。它从不问 key（第 7 步默认是 `none`），除非命令行上给了 `--vault PATH`，否则也从不往 Obsidian vault 里写。

### 第 1 步：仓库（A1、A13）

- **已经在 Git 仓库里**：用它的主 clone（`git rev-parse --git-common-dir`）。linked worktree 会被拒绝，并给出主 clone 的路径：mastermind 手册只属于主 clone（agents 线的约定；`pai.mastermind_local.install` 也拒绝 linked worktree）。已有的文件从不覆盖（第 10 步）。
- **不在仓库里（目录空不空都行）**：`new here` 在预览被确认之后，才在这个目录里运行 `git init -b main`（预览里列为 `.git/`）。`clone URL`（或 `pai init --clone URL`）在目录为空时直接 clone 进来，否则 clone 到 `./NAME`，并在那里继续；它会先问 `Clone URL into DEST? (y/n) [y]`，在预览之前就 clone，这样预览才能显示 clone 下来的文件里哪些已经存在。clone 的基准分支用它自己的默认分支，除非用 `--base` 指定。`pai init --new` 不问，直接选 `new here`。在 `.git` 目录或 bare 仓库里，init 拒绝运行（退出码 2）。
- **撤回**：新建的仓库就是目录里的 `.git`：删掉它（`rm -rf .git`），或者删掉 clone 出来的目录。新建或 clone 之后，init 自己会打印这一行。

### 第 2 步：远端（A1、A13、F4）

pai 的每次运行都从拉取下来的 `origin/<base>` 开始，所以没有 `origin` 的仓库还跑不起来。init 从不改写已有的 `origin`。

- **local bare**（默认；在预览之后才建，预览里列为 `origin`；那个目录已经存在时，init 在写任何东西之前停下）：`git init --bare -b main DATA/remotes/NAME.git`（DATA 是 `$PAI_HOME`，否则是 `~/.local/share/pai`；见第 4 节），再把这个路径 `git remote add origin`。这就是 FIRST-USE 2a 的练习做法，现在由 init 来做。round.toml 里写 `origin_url` = 这个路径（F4）。
- **URL**（`--remote-url URL`）：`git remote add origin URL`。init 不往里推送；它把 `git push -u origin main` 打印给你（推送是对外的动作）。
- **none**：什么都不做；报告里会说 `pai run` 和 `pai round` 需要远端，以及怎么加。
- **第一次提交**（只限新建的仓库，这样 `origin/main` 才存在）：第 10 步写好仓库文件后，init 会问 `Make the first commit with AGENTS.md, …, .gitignore and push it to the local remote? (y/n) [y]`。它需要 Git 身份；没有时，它在提交之前停下，并打印两行 `git config`（它从不替你设置身份）。在已有的仓库里，init 从不提交，而是打印 `git add … && git commit` 那一行。
- **撤回**：`git remote remove origin`；删掉 `DATA/remotes/NAME.git`。

### 第 3 步：项目（F21）

一个名字，处处通用：core 配置里的 `[projects.NAME]`、round.toml 里的 `[project.NAME]`、工作台的 `projects/NAME.toml`。`pai round integrate --test` 读的是和轮次项目同名的工作台项目（rules 线，F27），所以三者必须一致；doctor 会检查（CONFIG.md）。规则：1–32 个 `a-z 0-9 -` 字符，以字母或数字开头（取 core 和工作台两套规则里更严的那个）。默认值：目录名，转成小写。

### 第 4、5 步：agent 和检查（A2）

工作台自己的设置，含义不变：默认 agent（claude、codex、none），只对这个 agent 生效的模型和强度（`--model`、`--effort`），remote，基准分支，审查检查。init 在它的问题列表里问 agent 和一个检查，然后用这些值运行工作台自己的 `pai init`（在同一进程里，`--no-input`），所以工作台文件只有一个写入者，格式不会分叉。已经有工作台文件的项目保持不动（用 `pai init --update` 改）。

**没给 `--check` 时，从仓库里读测试入口**（NIGHT-20261130，PFX-005）：依次取第一个：Makefile 的 `verify` 或 `test` 目标、`tools/verify.py`、`package.json` 的 `test` 脚本（npm 的占位脚本不算）、`go.mod`（`go test ./...`）、pytest 配置（`python3 -B -m pytest`）、`tests/test*.py`（`python3 -B -m unittest discover -s tests`）。它是检查问题的默认答案；`--yes` 直接写成 `review.checks.test`（和任何 `--check` 一样，也是必需的审查检查），写入清单写明从哪里找到的。init 不运行任何东西。`pai round integrate --test` 用的就是它。没找到、没有 remote（没有工作台文件）或工作台文件已存在时，init 说明情况并打印 `pai init --update --check` 命令。

**跑的是哪个 `pai init`**（D-INIT-1 = A，见第 7 节）。每个 `pai init` 都是这个一步到位的流程（带项目参数或 `--memory`/`--inbox` 时是只写 core 配置的旧形式）；例外是：带了只有工作台 init 认识的选项（`--no-input`、`--update`、`--tasks`、`--worktree-root`、`--workers`、`--remote`、`--jev ask|skip`）而且没带一步到位的选项（`--yes`、`--new`、`--clone`、`--where`、`--api`、`--edit`、`--remote-url`、`--no-manual`、`--vault`、`--jev none|store|file|env`），这时仍是工作台自己的 init（只设项目默认值），脚本原来怎么用就怎么用。和一步到位的选项混用时，`--tasks`、`--worktree-root`、`--workers`、`--remote` 会被拒绝，而不是悄悄丢掉。`--project` 不是 init 的参数：pai 拒绝并打印应该敲的命令（`pai init --yes --name NAME`）。

### 第 6 步：笔记和 vault（A6、F23）

pai 把交接、prompt 库和轮次状态放在一个 Markdown 目录里。不需要 Obsidian（A6）。

- **pai 自己的目录**（默认）：`DATA/vault`。它归 pai 所有；init 在里面建 `Agent Inbox/`、`PAI/memory/`、`PAI/prompts/`（prompt 库）和 `PAI/templates/`。
- **PATH 处我的 Obsidian vault**：owner 自己的目录。init **只写在 `PATH/PAI/` 下面**（memory、prompts、templates），再加一个缺了才建的空目录 `PATH/Agent Inbox/`（`pai round` 和交接的文件放在那里，rules 线的 `round.INBOX`）。每一项都列在预览里，vault 单独问一次（`Write N item(s) into your vault under PATH (...)? (y/n) [n]`）。同名的是个文件时，在写任何东西之前拒绝。`99 Templates/` 从不写（F23；见第 6 节，把 Obsidian 模板挪到 `PAI/templates/` 的提议）。
- **撤回**：`DATA/vault` 是 pai 自己的，删掉即可。在 Obsidian vault 里：删掉 `PATH/PAI/`；`PATH/Agent Inbox/` 如果是 init 建的、而且还是空的，也删掉。

### 第 7 步：API key（A2）

只记"放在哪里"，从不记 key 本身。JEV key（`TYPESAFE_API_KEY`，可选）是 pai 自己用的那个；agent 的登录仍由 `claude` / `codex` 自己管（pai 只检查）。

| 回答 | key 放到 | 配置里记 |
|---|---|---|
| 凭据库 | secret-tool / macOS 钥匙串（`jev.store_put`） | `[secrets] jev = "store"` |
| key 文件 | 配置目录（`$PAI_HOME`，否则 `~/.config/pai`）里的 `jev.env`，权限 0600，不在任何仓库里 | `[secrets] jev = "file"` |
| 环境变量 | 哪里都不放；你自己 export | `[secrets] jev = "env"` |
| none | 哪里都不放；JEV 保持关闭 | `[secrets] jev = "none"` |

选了"凭据库"或"key 文件"时，init 在最后问 key（加了 `--yes` 或没有终端时，它会提示改用 `pai init --api`）。key 用隐藏输入（`getpass`）读入，从不打印、不写日志、不出现在预览里，也从不写进仓库的 `.env`（那个文件属于项目，init 只写它的模板，第 10 步）。`pai init --api` 只重做这一步：换位置或换 key，隐藏输入，直接回车保留现在的 key。`pai init --edit` 打印 core 配置的路径，以及用 `$EDITOR`（没设时用 `nano`）打开它的那一行：pai 的 core 不启动任何程序（它的测试强制这一点），所以它不自己打开编辑器。

- **撤回**：`pai init --api` 选 `none`（它会把 key 从 pai 放的地方删掉：凭据库里的条目，或者 `jev.env`），或者你自己删。

### 第 8 步：mastermind 手册（A10、A11；P-D4 = A）

COORDINATOR 手册由 agents 线的 `pai.mastermind_local.install(repo_root, coordinator_text, write=...)` 写进主 clone 的 `CLAUDE.local.md`，放在一个托管段里：

- `CLAUDE.local.md` 不进 git，并且列在 `.git/info/exclude` 里（install 先做这一步），所以 lane 的 worktree（单独的 checkout）里从来没有它：worker 读不到"你是 mastermind"。lane 放在 clone 旁边，从不放在里面（`trusted_root`，第 3 节），因为 Claude Code 也会读上级目录里的 CLAUDE.local.md（agents 线的 NOTES-FOR-init）。
- `MastermindError`（linked worktree、被跟踪或是符号链接的 CLAUDE.local.md、损坏的托管段）原样打印：它写明了怎么修。init 的其余部分照常进行；报告里把手册列为没有安装。
- 用真 agent 证明 mastermind 读到、worker 读不到：agents 线的 `docs/research/tools/verify_mastermind_local.py`（由 mastermind 运行）。init 不重复做。
- `--no-manual` 跳过这一步。**撤回**：删掉 `pai-mastermind/1` 两个标记之间的那段（如果文件是 init 建的，就删掉整个文件）。

手册文字由 `initcfg.coordinator_text(project, vault)` 给出：这个 pai 里有 man 线的 `promptlib.render_coordinator` 时，用它渲染，填入 PROJECT、VAULT，以及一个说明"还没有轮次"的 RUN_ID；没有时，用包里原样的 COORDINATOR.md。doctor 把同一份文字传给 `status()`，所以两边对"是否过期"的判断一致。

### 第 9 步：预览（F23）

一个普通函数 `initcfg.plan_files(...)` 算出清单，什么都不写（R7-INIT-004）。分三组，每行是 `new` / `exists`（不动）/ `update`（只加写明的那段或那几行）：

```
repository  ~/code/practice
  new      AGENTS.md                 constitution skeleton (L0)
  new      CLAUDE.md                 @AGENTS.md
  new      .env.example              template values only
  update   .gitignore                + .env, .env.*, !.env.example
  new      CLAUDE.local.md           mastermind manual (untracked; .git/info/exclude)
  update   .git/config               [pai] config, roundconfig, workbenchhome
configuration  ~/.config/pai
  new      config.toml               core: [projects.practice]
  new      round.toml                round: [project.practice]
  new      ~/.config/pai-workbench/projects/practice.toml
vault  ~/.local/share/pai/vault   (pai's own folder)
  new      Agent Inbox/              folder
  new      PAI/memory/               folder
  new      PAI/prompts/              folder
  new      PAI/templates/            folder
```

在 owner 自己的 vault 里，`PAI/` 以外的路径算编程错误：`plan_files` 直接报错，不会把它列出来。

### 第 10 步：写什么，每一部分怎么撤回

仓库文件（A8）。模板在 `pai/templates/init/`（R7-INIT-002）。**已有的文件从不覆盖**：显示为 `exists`，缺了 pai 需要的东西时再加一行提示。

| 文件 | 内容 | 已存在时 | 撤回 |
|---|---|---|---|
| `AGENTS.md` | L0 宪法骨架：目标、怎么测试、git 规则、只有人能做的事、提议交到哪里（≤ 60 行） | 不动 | 删掉 |
| `CLAUDE.md` | 一行：`@AGENTS.md`（有 CLAUDE.md 时，Claude Code 不读 AGENTS.md） | 不动；没有 `@AGENTS.md` 那一行时给提示 | 删掉 |
| `.env.example` | 只有变量名，值为空；从不放真实的值 | 不动 | 删掉 |
| `.gitignore` | `.env`、`.env.*`、`!.env.example` | 只追加缺的那几行，放在 `# pai init` 注释下面 | 删掉那几行 |
| `CLAUDE.local.md` | 第 8 步 | 只改托管段 | 第 8 步 |
| `.git/config` | `pai.config`、`pai.roundconfig`、`pai.workbenchhome`（第 4 节） | 只改这三个 key | `git config --remove-section pai` |

配置（F21、F13、F4）：core 配置和 round.toml 按各自的模板生成（`example.config`、`round.example.config`），工作台项目文件由工作台自己的写入者生成。每个文件开头都写明另外两个（第 3 节）。已有的 core 配置或 round.toml 只追加新的 `[projects.NAME]` / `[project.NAME]` 表；同名的表保持原样（显示为 `exists`；要改就手工改）。

init 还会在配置目录里写 `init/NAME.json`：它新建或改过的每个文件和目录，每个文件带 sha256，每次运行一组条目。一个删除"没被改过的那些"的撤回命令已经设计好，但 R7 **没有做**；在那之前，上面那些撤回命令（init 也会打印）就是退回的办法。init 的任何部分都不改写 Git 历史。

### 第 11 步：报告（A2、A12）

```
config      core      ~/.config/pai/config.toml
config      round     ~/.config/pai/round.toml
config      workbench ~/.config/pai-workbench/projects/practice.toml
Edit any of them with nano; `pai doctor practice` checks every field (docs/CONFIG.md).
JEV key: none (change it with `pai init --api`).
Next: pai doctor practice; then open Claude Code here (`claude`) and say what you want in one sentence.
```

没做成的步骤会在 `Next` 上面显示一行 `PROBLEM`，init 以 1 退出；再运行一次会接着做（已经写好的显示为 `exists`）。

## 2. 写入顺序

1. 新建仓库（第 1 步；clone 在预览之前已经做了）；2. 远端和 bare 仓库（第 2 步）；3. vault 里的目录（core 配置要求 inbox 已存在）；4. core 配置、round.toml，然后是工作台项目文件（通过工作台自己的 init）；5. `.git/config` 里的指针，只写有变化的；6. prompt 库和模板（只在 pai 自己的 vault 目录里）；7. 仓库文件（AGENTS.md、CLAUDE.md、.env.example、.gitignore）；8. mastermind 手册（在 AGENTS.md 之后：只有没有 CLAUDE.md 时，install 才把 `@AGENTS.md` 写进 CLAUDE.local.md）；9. 第一次提交（只限新建的仓库，会先问；已有的仓库里从不提交）；10. `NAME.json` 记录。

每条 git 命令都经过工作台的 `swarm/gitprep.py`（不交互；clone 和 push 走它的网络封装）：pai 的 core 包不导入任何启动进程的模块。失败的步骤在报告里是一行 `PROBLEM`，init 以 1 退出；后面的步骤能做的照做，再运行一次 `pai init` 会接着做：已经写好的文件这时是 `exists`。

## 3. 互相知道对方的三个配置文件（F21；新手 3 号的发现）

| 文件 | 默认位置 | 谁读 | 存什么 |
|---|---|---|---|
| core | `$PAI_CONFIG`，否则 pai home 里的 `config.toml` | `pai context`、`pai handoff`、`pai handoff seal`、`pai doctor PROJECT` | repo、vault、memory、inbox、来源、字数上限、`[secrets]` |
| round | `$PAI_ROUND_CONFIG`，否则 round home 里的 `round.toml` | `pai round …` | vault、找 clone 的位置、origin（`github` 或 `origin_url`）、基准分支、lane 和工作目录的根、路由 |
| workbench | `$PAI_WORKBENCH_HOME/projects/NAME.toml` | `pai run`、`status`、`pr`、`next`、`round integrate --test` | agent、模型、remote、基准分支、任务目录、审查检查 |

1.0 里仍是三个文件：每个文件有自己的一组读者，合并就要改所有读者（决定 D-INIT-3）。init 带来的变化：一份问题列表写出全部三个文件，项目名和 vault 相同；每个文件开头写明另外两个；`pai doctor` 检查三者一致（round.toml 和 core 文件里的 vault 相同，工作台文件里的 repo 相同）；`pai init --where` 打印三个路径和各自是怎么找到的。init 之后，用户要动手改的只有 core 配置（路径、vault、key 放在哪里）；agent 和检查的默认值用 `pai config edit` 改；跑第一轮不用改 round.toml。参考见 [CONFIG.zh-CN.md](CONFIG.zh-CN.md)。

## 4. 不靠 `source env.sh` 找到配置（F19、F13）

每个文件单独决定，第一条成立的规则说了算：

1. 命令自己的参数（`--config`），和以前一样；
2. 已经设好的变量：`PAI_CONFIG`、`PAI_ROUND_CONFIG`、`PAI_ROUND_HOME`、`PAI_WORKBENCH_HOME`；
3. `PAI_HOME`（一个隔离区，给演练和测试用）：`PAI_CONFIG=$PAI_HOME/config.toml`，`PAI_ROUND_HOME=$PAI_HOME`（rules 线：round.toml、`workers/{round}`、`cache/{project}-{round}` 都在它下面），`PAI_WORKBENCH_HOME=$PAI_HOME/workbench`；
4. 当前目录所在的仓库：它的 Git 配置里的 `pai.config`、`pai.roundconfig`、`pai.workbenchhome`（由 init 写入）。Git 把它们存在主 clone 的 `.git/config` 里，每个 lane 的 worktree 都共用这个文件：lane 里的 worker 不用设任何变量，就能找到 `pai handoff seal` 需要的 core 配置（F21）。pai 自己读这个文件（`config.git_pointers`），不为此运行 git；
5. 内置默认值：core 是 checkout 旁边的 `pai.local.toml`（checkout 里没有它时，用 `~/.config/pai/config.toml`），安装成包时是 `~/.config/pai/config.toml`；round 是 `~/.config/pai/round.toml`；工作台是 `~/.config/pai-workbench`。

实现在 `pai/config.py`：`discover_env()`（第 3、4 条）、`config_path()`（core 文件，每个 core 命令都用它）、`round_config_path()` 和 `workbench_home()`。core 命令直接用它们。对 `pai round` 和工作台命令，由启动器在命令运行前导出 `discover_env()`，这样 pai 启动的 worker 会继承同样的文件。`pai init --where` 打印三个文件和决定每个文件的那条规则。不需要也不增加单独的 shell 命令（"pai shell"）（决定 D-INIT-2）。

`pai: command not found`（F19 的另一半）是 PATH 的问题，不是配置的问题：启动器所在的目录不在 PATH 上时，`pai install` 已经会打印设置 PATH 的那一行。

init 写到哪里：配置目录是 `$PAI_HOME`，否则 `~/.config/pai`（core 文件、round.toml、`jev.env`、`init/`）；数据目录是 `$PAI_HOME`，否则 `~/.local/share/pai`（`remotes/`、`vault/`）。core 文件是 `$PAI_CONFIG`，否则 `$PAI_HOME/config.toml`，否则内置位置上已有的文件，否则 `~/.config/pai/config.toml`。确切的路径记在仓库的指针里，所以不依赖默认值一直不变。

lane 和工作目录（F13）：round.toml 总是写明 `trusted_root` 和 `work_root`：设了 home 时是 `$PAI_ROUND_HOME/workers/{round}` 和 `$PAI_ROUND_HOME/cache/{project}-{round}`，否则是 `<clone 的上一级目录>/NAME-workers/{round}`（在 clone 外面，见第 8 步）和 `~/.cache/pai/{project}-{round}`。

## 5. 严格的配置校验（A3）

三个文件的每个字段都有类型、默认值和报错文字：[CONFIG.zh-CN.md](CONFIG.zh-CN.md)。`pai/config.py` 给每个文件一个函数（`check_core`、`check_round`、`check_workbench`），返回每个问题的行号、字段、错在哪里、怎么改。它们只读文本，从不去看文本里写的磁盘路径。用到它们的有三处：

- **每个加载项目的 core 命令**（`config.load`：context、handoff、seal、check）：这个项目的表里有字段写错、顶层表或 `[pai]` / `[secrets]` 写错、或者有语法错误时，命令停下（退出码 2）并打印这些行。别的项目的错误不会挡住这个项目；由 doctor 报告；
- **`pai doctor PROJECT`**：三个文件全部检查，另外检查路径存在、文件之间一致（round.toml 和 core 文件的 vault 相同，工作台文件的 repo 相同），以及手册已安装、是最新的、没被 git 跟踪、不在任何 lane 里。有任何问题就以 1 退出；
- **工作台的 `pai doctor`**：两行，`config core` 和 `config round`，写着第一个问题，修复行是 `nano PATH`。

`pai round` 和工作台自己读自己的文件（rules 和 fix 的代码）；要它们像 core 一样在每条命令上遇到错字段就停，由它们决定是否采用（`config.check_round`、`config.check_workbench` 已经备好）。写入函数（`initcfg.core_project`、`round_project`）拒绝写一个过不了校验的表。

## 6. 和别的线的接口

| 线 | 内容 | cp-C 时的状态 |
|---|---|---|
| agents | `pai.mastermind_local.install(repo_root, text, *, write=False)`，拒绝时抛 `MastermindError`；`status(repo_root, text)` | init 和 doctor 在用；384605a 上没有这个文件（init 显示跳过） |
| man | `promptlib.render_coordinator(values, level=None)`（F12） | 有就用（`initcfg.coordinator_text`） |
| rules | init 写出的 round.toml：`[project.NAME] origin_url` 或 `github`（F4）、`trusted_root` / `work_root`（F13）、`[pai]`（round 忽略它）；`PAI_ROUND_HOME`；和工作台文件相同的项目名（F27）；`[routing]`（F17）；`core_project` | init 写，rules 读；`pai/config.py` 的 `ROUND_FIELDS` 列出每个字段 |
| rules | `pai round new` 往 core 文件里加 `[projects.KEY]`（R7-RUL-033） | 已合入（R7 集成） |
| fix | `pai/launch.py`：`pai init` 交给 `pai/cli.py`；导出 `discover_env()`；`--help` 里的几行 | 已合入（NIGHT-20261201）：D-INIT-1 = A；带工作台专用选项的写法仍归工作台；导出只在工作台命令前做 |
| fix | `swarm/workbench.py` 的 `cmd_doctor`：配置那两行 | 已合入（R7 集成） |
| inbox | FIRST-USE 第 10 节 | 已合进 FIRST-USE（中英文） |
| man / promptlib | 旧的 core init 把 Obsidian 模板写到 `<vault>/PAI/templates/`，不再写 `99 Templates/PAI/`（F23）；一步到位的 init 已经用 `PAI/templates` | 已合入（NIGHT-20261201，按推荐，待确认） |
| mastermind | `pyproject.toml` 的打包清单加上 `templates/init/*` | 已合入（NIGHT-20261201） |

## 7. 交给 owner 的决定

目前每一条都按推荐做（标"按推荐，待确认"）；除非 owner 另有说法，Block B 按推荐执行。

**D-INIT-1 哪个 `pai init` 是一步到位的那个。** 之前不带 `--vault` 的 `pai init` 是工作台的（`swarm/workbench.py`，不是这条线的文件），`pai init PROJECT --vault …` 是 core 的。
- A（推荐）：所有 `pai init` 都交给 core 的命令行（`pai/cli.py`），由它运行一步到位的流程，并把工作台的写入者当作库来调用；旧的 core 写法（`--memory/--inbox`）和 `pai init --update …` 照旧可用。代价：`launch.py` 里一行路由，超出了"只改配置查找"的范围。
- B：工作台的 `cmd_init` 先调用一步到位的流程。代价：要改 `workbench.py`，而 agents 和 fix 已经在共用它。
- C：起一个新命令名（比如 "pai new"）。代价：FIRST-USE 和新手线要再学第三个 init。
- 默认：A。 **已在 NIGHT-20261201 实现（待 owner 确认）：** 除了带工作台专用选项（`--no-input`、`--update`、`--tasks`、`--worktree-root`、`--workers`、`--remote`、`--jev ask|skip`）且没带一步到位选项的写法仍运行工作台的 init 之外，每个 `pai init` 都归 core。

**D-INIT-2 启动器怎么找配置（F19）。** A（推荐）：第 4 节的查找顺序，路径存在仓库的 Git 配置里；不需要设置 shell。B：一个 "pai shell" 命令，打开设好变量的子 shell。C：两样都做。取舍：B 看得见、好解释，但又多了一件会忘的事；A 让 lane 里的 worker 不用任何人设变量就能用。默认：A。

**D-INIT-3 一个文件还是三个。** A（1.0 推荐）：三个文件，一起写，互相写明对方，由 doctor 检查是否一致；用户只改 core 文件。B：一个文件分三张表，所有读者都要改（以后的轮次做）。取舍：B 是新手 3 号想要的，但会同时动到每条线的读取代码。默认：A。

**D-INIT-4 别的线文件的 patch 由谁打。** A（推荐）：各自的负责人打自己的（fix：启动器和工作台 doctor；rules：共用写入函数），pyproject 那个由 mastermind 打；每个都在临时副本上验证过。B：mastermind 在集成时全部打上。默认：A，集成时还没打的按 B。

**D-INIT-5 `pai round new` 建的表里，指令文件用哪个。** A（推荐）：总是 `AGENTS.md`（init 会写一份；缺了只是 doctor 的一个警告）。B：保留 rules 的"有 AGENTS.md 用它，否则用 README.md"（给 `core_project` 再加一个参数）。默认：A。
