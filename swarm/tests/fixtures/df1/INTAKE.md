---
type: pai-intake
round: DF1-20261123
id_prefix: DF1
template: pai-intake/3
source: "Requests/DF1-两个小功能.md"
created: 2026-11-23
---
# INTAKE：practice DF1-20261123

需求来源：`Requests/DF1-两个小功能.md`（只读，未改动）。本文由 mastermind 按 intake.md v3 拆分，交 owner 审，不直接派单。

## JEV

| 题 | 分数 | 说明 |
|---|---|---|
| actionable | 未打分 | 尚未调用 JEV：`pai round` 未能建轮（见"没读到"和 COORDINATOR-LOG），JEV 用量日志的默认位置在演练目录之外，待 owner 定 |
| tier | 未打分 | 同上 |
| multi_lane | 未打分 | 同上 |

mastermind 自评（self-report，不是 JEV）：可执行；常规开发档（Sonnet medium）；两条 lane 文件不相交，可并行。

## Lanes

| lane | 缩写 | 文件归属 | 条目数 |
|---|---|---|---|
| spread | SPR | 新建 `spread.py`、`test_spread.py`；只读参考 `stats.py`、`test_stats.py`、`README.md` | 4 |
| dispersion | DSP | 新建 `dispersion.py`、`test_dispersion.py`；只读参考同上 | 4 |

- 两条 lane 不改同一个文件，也不改任何已有文件；没有"单行追加"文件。
- 需求小，按 PRM-D13=B 不凑数：每条 lane 4 个条目，一个 Block（A）。

## spread

    DF1-SPR-001  新建 spread.py，实现 spread(xs) 返回 max(xs) - min(xs)，空输入抛 ValueError("spread of empty input")
                完成标准：spread.py 存在；python3 -B -c "from spread import spread; print(spread([3,1,4]))" 输出 3
                owner-only：否
                依赖：无
    DF1-SPR-002  新建 test_spread.py，覆盖多元素、单元素（结果 0）、负数、空输入异常及其消息
                完成标准：python3 -B -m unittest -q test_spread 通过，测试数 ≥ 4
                owner-only：否
                依赖：SPR-001
    DF1-SPR-003  在 worktree 根目录跑全量测试并留证据
                完成标准：python3 -B -m unittest -q 输出 OK；输出存成文件并在 HANDOFF Evidence 里给 sha256（标签 real run）
                owner-only：否
                依赖：SPR-002
    DF1-SPR-004  封存 cp-A（final）：写 HANDOFF.md、NEXT-PR.md、RESTART.md、SHA256SUMS
                完成标准：Agent Inbox/DF1-20261123/spread/cp-A/ 下文件齐全；pai queue check 和 Totals 一致
                owner-only：否（commit 由 owner 按 NEXT-PR.md 做）
                依赖：SPR-003

## dispersion

    DF1-DSP-001  新建 dispersion.py，实现 variance(xs)（样本方差，除以 n−1）和 stdev(xs) = sqrt(variance(xs))；空输入和单元素输入抛 ValueError
                完成标准：python3 -B -c "from dispersion import variance, stdev; print(variance([2,4,4,4,5,5,7,9]))" 输出约 4.571428571428571（与 statistics.variance 一致）
                owner-only：否
                依赖：D1（已答 B）、D2（已答 A）
    DF1-DSP-002  新建 test_dispersion.py，覆盖已知数据、与 statistics.variance/stdev 对照、空输入和单元素异常
                完成标准：python3 -B -m unittest -q test_dispersion 通过，测试数 ≥ 5
                owner-only：否
                依赖：DSP-001
    DF1-DSP-003  在 worktree 根目录跑全量测试并留证据
                完成标准：python3 -B -m unittest -q 输出 OK；输出文件的 sha256 写进 HANDOFF Evidence（标签 real run）
                owner-only：否
                依赖：DSP-002
    DF1-DSP-004  封存 cp-A（final）：写 HANDOFF.md、NEXT-PR.md、RESTART.md、SHA256SUMS
                完成标准：Agent Inbox/DF1-20261123/dispersion/cp-A/ 下文件齐全；pai queue check 和 Totals 一致
                owner-only：否（commit 由 owner 按 NEXT-PR.md 做）
                依赖：DSP-003

## 决策单

owner 回答（2026-11-23）："全部按推荐"。

| 编号 | 问题 | 推荐 | 默认做法 | 回答 |
|---|---|---|---|---|
| D1 | 方差口径 | B 样本方差 | 不做，保持 blocked | B |
| D2 | 样本方差下单元素输入 | A 抛 ValueError | 按推荐执行 | A |
| D3 | 新建 round.toml 及路径 | A 同意 | 不做，保持 blocked | A |
| D4 | 本轮付费额度 | A $5 | 不做，保持 blocked | A |

- [x] **D1 方差用总体方差还是样本方差**
  - 问题：variance(xs) 除以 n 还是 n−1？
  - 选项：A 总体方差（除以 n）；B 样本方差（除以 n−1）；C 两个都做（pvariance + variance）；D 维持现状（dispersion 线不开工）
  - 取舍：A 简单但与 Python statistics.variance 同名不同义；B 与 stdlib 同名同义，需处理 n=1；C 条目和测试多一倍；D 本轮只交 spread
  - 推荐：B，与 statistics.variance / statistics.stdev 语义一致，最不意外
  - 默认做法：不做，保持 blocked（需求里点名由 owner 拍板）；从派单时起
  - 阻塞：DF1-DSP-001, DF1-DSP-002, DF1-DSP-003, DF1-DSP-004
  - 回答：B 样本方差（by pai decide, 2026-11-24T00:12:58Z；owner 原话"全部按推荐"，mastermind 代为勾选）

- [x] **D2 样本方差下只有一个元素时怎么办**（D1 选 B 时才生效）
  - 问题：variance([x]) 抛 ValueError 还是返回 0.0？
  - 选项：A 抛 ValueError；B 返回 0.0；C 维持现状（不规定，由 worker 定）
  - 取舍：A 与 statistics.variance 一致；B 不抛异常但数学上无定义；C 结果不可预期
  - 推荐：A，与 stdlib 一致
  - 默认做法：按推荐执行；从派单时起
  - 阻塞：DF1-DSP-001, DF1-DSP-002
  - 回答：A 抛 ValueError（by pai decide, 2026-11-24T00:12:59Z；owner 原话"全部按推荐"，mastermind 代为勾选）

- [x] **D3 新建 ~/pai-dogfood-20261123/round.toml**
  - 问题：是否允许 mastermind 新建 round.toml，把 worktree 放 $D/workers/{round}、work 放 $D/cache/{project}-{round}？
  - 选项：A 同意；B 不建文件，全部用命令行参数；C 维持现状（不开轮）
  - 取舍：A 后续命令不必每次带路径；B 每条命令都要带，容易漏掉而落到演练目录外的默认路径；C 本轮停止
  - 推荐：A
  - 默认做法：不做，保持 blocked
  - 阻塞：所有 pai round 命令
  - 回答：A 同意（by pai decide, 2026-11-24T00:12:59Z；owner 原话"全部按推荐"，mastermind 代为勾选）

- [x] **D4 本轮付费额度**
  - 问题：worker 会话的美元上限是多少？
  - 选项：A $5；B 其他金额；C 维持现状（不派 worker）
  - 取舍：A 两条各 4 条目的 Sonnet 会话足够（估计，无实测来源）；C 本轮不交付
  - 推荐：A；worker 会话 2 个；JEV 不设上限只记账
  - 默认做法：不做，保持 blocked（涉及花钱）
  - 阻塞：所有 launch
  - 回答：A $5；worker 2 个；JEV 只记账（by pai decide, 2026-11-24T00:12:59Z；owner 原话"全部按推荐"，mastermind 代为勾选）

## 没读到

- `docs/ROUND.md`：帮助和 REFRESH.md 都引用它，0.5.0 包里没有这个文件。
- `~/pai-dogfood-20261123/round.toml`：env.sh 指向它，文件不存在。
