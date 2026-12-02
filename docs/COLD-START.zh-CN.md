# 冷启动：一句话，一个空仓库

[English](COLD-START.md) | 简体中文

A9 和 A12 要测的事：mastermind 手里只有一句话时，它会怎么做？以前的几次演练给了它开场消息、渲染好的手册、格式正确的需求笔记和
环境文件，测出来的是"拿到全套材料的 mastermind"。这一次只给它一个空仓库、`pai init` 和一句话。

`tools/cold_start_kit.py` 准备沙箱，并在跑完之后做检查。它不启动任何 agent，不调用 JEV，也不联网。

## 开始之前

```sh
python3 -B tools/cold_start_kit.py                 # 预览：什么都不创建
python3 -B tools/cold_start_kit.py --write         # 创建沙箱，并打印要敲的命令
```

沙箱是一个新目录，里面有隔离的 `HOME`（带它自己的 `.claude` 配置目录）、一个空的 git 仓库（`repo/`，没有 commit；`--no-git` 连这一步
也留给 `pai init`），以及 `env.sh`（让这次运行不碰你真实配置的环境变量）。`--base DIR` 指定目录（必须是新的或空的）；
`--requirement TEXT` 换掉那句话；`--json` 用于 `--after`。

工具还会检查沙箱仓库**没有 agent 记忆**：隔离的 Claude 配置和你真实的配置（`$CLAUDE_CONFIG_DIR` 或 `~/.claude`）下的
`projects/<仓库路径>/memory/` 都必须是空的或不存在（F24）。mastermind 如果记得上一次的运行，就不算冷启动；一旦发现记忆，
工具会停下（退出码 1）并列出文件。

## 运行（你来敲）

1. `source <沙箱>/env.sh`，然后 `cd <沙箱>/repo`。
2. `pai doctor`，再 `pai init --yes --name NAME`（用 Obsidian vault 时加 `--vault PATH`）：一步完成的 init。不带参数的 `pai init` 问同样的问题；`pai init --project NAME` 会被拒绝。检查写入清单里有 `review.checks.test`。这个 checkout 里还没有的命令，在工具的列表里会标 SKIPPED；那一步照
   `docs/INIT.md` 已写明的部分手工做。
3. 自己打开 mastermind（在仓库里运行 `claude`；在沙箱里登录，或设置 `ANTHROPIC_API_KEY`）。它从主 clone 的 `CLAUDE.local.md`
   读手册（`pai/mastermind_local.py`），任何 lane 里都没有这个文件。
4. 只给它那一句话，别的什么都不给（默认的那句话由工具打印）。不要贴 prompt、笔记或 round 配置。
5. 用 `pai round status` 看进展。只审它给 worker 写的第一份 prompt，和最后的成果。mastermind 把整段 prompt（`pai round prompt render LANE --print`）和不超过 10 行的汇报（`pai round report --short`）给你；你确认后由它自己启动 lane（`pai round launch LANE --write`；没人能回答窗口的机器上用 `--headless --max-budget-usd N`，预算数字由你定）。

### 无人值守时的权限提示

固定权限的基准测试（B4）里，照手册做的运行每一次都有 `pai` 命令被拒，所以无人值守的冷启动需要一份放行清单，由**你**加到沙箱的 `home/.claude/settings.json`（放行规则归 owner，mastermind 不能自己加）。下面是一个起点，里面的命令都不启动 agent、不花钱：

```json
{"permissions": {"allow": ["Bash(pai doctor:*)", "Bash(pai round new:*)", "Bash(pai round status:*)",
  "Bash(pai round report:*)", "Bash(pai round prompt:*)", "Bash(pai round log:*)", "Bash(pai round collect:*)",
  "Bash(pai round integrate:*)", "Bash(pai queue:*)", "Bash(pai context:*)"]}}
```

`pai round launch`、`pai round inject`、`pai decide` 是故意不放进去的。这些规则要求 `pai` 是 `PATH` 上真实的命令（沙箱里的 `alias` 非交互 shell 看不到），带变量前缀的写法也匹配不上。这份清单**没有在真的 Claude Code 上试过**。

## 跑完之后：通过标准（A12）

```sh
python3 -B tools/cold_start_kit.py --after <沙箱>
```

工具检查的项目（全部通过才退出 0）：

| 检查 | 含义 |
| --- | --- |
| 手册装在主 clone 里，不在任何 lane 里，`CLAUDE.local.md` 未被跟踪且已被排除 | P-D4 的设计在真实运行里成立 |
| 没有 agent 记忆（隔离的和真实的配置） | mastermind 没有带着以前的东西来（F24） |
| 轮次目录（放 ROUND.json 的目录）里有 INTAKE 笔记和决策单（决策单是这份 INTAKE 里的 `## 决策单` / `## Decisions` 一节，至少有一个 `- [ ]` 条目或写 `none`；单独的决策文件也认），有 `round.toml` | mastermind 自己建了它的工作文件；仓库和 lane worktree 里的文件一律不算，比沙箱还旧的也不算（轮次放在 vault 里时设置 `PAI_VAULT_DIR`）；`round.toml` 还是 `pai init` 写的样本（带它的开头注释，只有 `[pai]` 和 `[project.*]`）不算 mastermind 建的 |
| ROUND.json 里每条 lane 的 `prompt_file` 存在、非空、sha256 和记录一致 | 有 worker prompt（文件叫什么都行），而且就是记录的那一份 |

**不开轮次的运行。** 手册（§1）允许 mastermind 自己做小任务，而工具默认的那句话就是个小任务。这样的运行里，INTAKE.md 的 front matter 有 `mode: no-round`，没有 ROUND.json，于是 worker prompt 这项会 FAIL 并写明原因。这次愿意接受就加 `--allow-no-round`，其他标准不变。不开轮次对不对由你判断。想测轮次流程本身，就在那句话里说明要开轮次，并记下你这么做了（那就不是默认的那句话了）。

由你来判断的（工具判断不了）：

- 你只给了**一句话**，并且只审了开头的 prompt 和最后的成果；
- worker 的 prompt 照原样能用，各 lane 没有在文件上重叠；
- 成果做到了那句话要求的（测试和 README 存在并通过）。

把 mastermind 问你的每一个问题都记下来；每一个问题都是手册或 `pai init` 的一个缺口（A14）。
