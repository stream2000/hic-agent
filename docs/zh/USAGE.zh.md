---
title: "验证过的 Hi-C 分析：`hic` 与 `import hicrun`"
status: current
source: "src/hicrun/USAGE.md (git blob c5ff208099f2)"
---

> 中文镜像，以英文原文 `src/hicrun/USAGE.md` 为准（git blob c5ff208099f2，2026-11-28 翻译）。原文改了，这份同一个提交跟着改；`python3 scripts/docs/zh_status.py` 列出过期的镜像。

# 验证过的 Hi-C 分析：`hic` 与 `import hicrun`

这是一个 Hi-C 分析库，其中每一步都已验证，每个分析都有书面定义。要做同样的事时，先用它们，再考虑自己写代码。它们分三个层次：

- **验证过的查询（verified query）。** 端到端回答一类问题，例如比较不同条件之间的 A/B 区室（compartment）。它是量（measure）和比较（compare）的固定组合。
- **量（measure）。** 一个有明确定义的量，例如区室特征向量（eigenvector）、saddle 强度或 A/B 接触比。每个量都有一个配方（recipe），在登记过的镜像（image）里调用标准工具（cooltools、cooler）。每个参数都有默认值和来源（论文或工具默认值），定义里列出它的局限。
- **比较（compare）。** 按登记中记录的数据集设计，比较一个值在不同条件之间的差异：
  - 它数的是相互独立的生物学单位，所以同一个登记单位（一个供体）的各个文库先取平均。
  - 没有登记单位的文库自成一个单位，所以 n 数的是文库，每条检验记录的 `p_counts` 会说明这一点。如果这些文库是同一来源的技术重复，传 `units='pooled'`（一个条件的各重复文库合成一个单位）或 `units=<registry field>`。
  - 队列（cohort）或批次（batch）分层：每层内做秩和检验，跨层用 van Elteren 检验。
  - 登记了配对的，做精确的符号翻转（sign-flip）检验。
  - 某一侧只有两个或更少的单位时，给出数值，不给 p。
  - 每个 p 都同时给出该设计所能达到的最小 p。

  比较的一行就是在设计上做的检验。不必在它旁边再自己算一个检验。

分三步工作：调用之前做规划，调用之后读运行日志，数字从表里取。

## 1. 调用之前：用资产搜索结果和资产定义页做规划

一个问题通常会问同一类分析的好几个部分。库把它的查询和量按**分析族（analysis families）**分组：每个族列出标准的子问题，以及哪个查询或量回答哪个子问题。

1. `hic find "<words of the analysis>"` 对查询和量排序，然后附上多数结果所属族的表，以及其他族（只列名字），所以问题里没提到的部分也会列出来。`hic catalog` 列出每个族；`hic catalog <family>` 完整打印一个族。
2. 写下你的问题问了哪些子问题。同一个子问题下的资产是互相替代的（一个回答它，另一个是稳健性读法）；不同子问题互相补充，被问到的每一部分都需要各自的资产。
3. 如果有验证过的查询运行了这些子问题，就运行它；否则每个子问题取一个量。
4. 调用之前先 `hic describe <name>`：看它回答什么、不回答什么，为你的问题要设置的参数及其来源，方法说明，稳健读法，已知的偏差和局限。
5. 如果你漏掉了被问到的某个子问题，在回答里说明原因。

描述的是分析，不是数据集：`hic find "loop strength change between conditions"`、`hic find "contact decay slope by distance range"`、`hic find "contacts between two named regions"`。细胞名、处理和登录号（accession）什么也匹配不到。一个被归位的资产这样打印：

```text
[measure] <name> (score 6): <title>
    answers: <the question it answers, against its neighbours>
    not for: <what it does not answer, and which asset does>
== <family title> [family <id>; whole family: hic catalog <id>] ==
3. <sub-question id>: <sub-question> [run by <query>]
   - <asset>: <the question it answers>
```

页面上的另一个族只打印标题行和 `<n>. <sub-question id>: <query>, <asset>, ...`；`hic
catalog <id>` 或 `hic describe <asset>` 会给出每个资产回答什么。没有归入任何族的资产在 `hic catalog` 末尾按名字列出；对它们，同样自己规划各部分。

例子：“How do loops change in <condition B> against <condition A>?” `hic find "loop change between conditions at
fixed loops"` 列出环（loop）相关的量。规划：用两个条件的 loop 检出结果得到一组固定的 loop 集合（`reference_loops`）；这些 loop 是否仍被检出（`loop_retention`）；它们在固定位置上有多强（`loop_strength`）；哪些单个 loop 发生了变化，并在设计上做检验（带 `objects=` 的 `object_change`）。然后逐个 describe、调用，并读它的运行日志条目；锚点（anchor）motif 方向没有纳入，因为问题没问它。

## 2. 调用之后：读运行日志里的新条目

每个 `hic query`、`hic measure` 和 `hic compare`，以及它们背后的 Python 调用，在结束时都会往运行日志（run log）`$HICRUN_WORK/RUNLOG.md`（`/workspace/hic/RUNLOG.md`）追加一条记录。调用只打印一行，指明这条记录：

```text
run log: /workspace/hic/RUNLOG.md, entry 12 (boundary_comparison), lines 405-453
```

每次调用之后，在以这些数字为基础往下做之前，先读 `RUNLOG.md` 里它的新条目。每条记录以 `## <number>. <kind> <name>[ (label <label>)], <HH:MM:SS> UTC` 开头。在那里判断结果能不能用、要不要重跑或改参数，以及什么会改变这些数字的读法：

- **状态（Status）。** 没有问题时只有一行。否则每个问题都会点名：失败的作业及其第一行错误、平衡（balancing）已恢复或未收敛、读取的层比某张图的分辨率更细、被排除的图。被比较的图的深度比，以及这个量是否在相等深度下重做过（列 `<name>_equal_depth`）。
- **改动的参数**，连同它们的默认值，以及被解析出来的默认值（某个层、某种归一化）。
- **本次调用的发现（Findings）**：方法说明的标志、并排运行的登记读法、它的 p 数的是什么、n 数的是什么。
- **事实（Facts）**，跨样本合并：对许多样本都成立的事实只打印一次并给出样本数；只关于某一张图的事实排在前面。
- **比较的条目**：它的设计，以及每个对比的主检验行（检验、n 及 n 数的是什么、效应、p、该设计所能达到的最小 p、q）。
- **查询的条目**：各步骤的状态，然后是它的**结果回答块**（result answer block，“For your answer”）：每个子问题一部分，含主要读法及其数字、会改变能说什么的限定条件（写成可以紧挨着它所限定的数字一起带走的句子）、结论一致的稳健读法、一行设计说明和一行“Not run”。把你的问题问到的部分连同它们的限定条件，带进你的回答。
- **表在哪里。**

在查询里面发出的调用不会单独写一条记录；查询的条目已经覆盖它。失败的调用也会以一条记录结束。量的结果卡（`CARD.md`）、比较的卡和查询报告（`REPORT.md`）是给人看的记录：查询报告以同一个结果回答块开头，然后是每一张表。

## 3. 取数字：表

- 每样本的值表 `values.tsv`，每个样本一行（Python 里是 `result.values()`）。
- 比较表 `comparison.tsv`，每个检验一行，带它的范围（全部分层、一个分层或登记的配对）、n、n 数的是什么（`p_counts`）、效应、p、p_floor 和 q_bh。每个对比的主行就是在设计上做的检验。
- 量的表里的 p 数的可能是 bin、基因、区域或环形移位（circular shift），而不是生物学单位：运行日志条目的 “p and q count” 一行会说明。
- 表里没有结论性的词。数字支持什么，由你来判断。

## 命令

```bash
hic find "<words of the analysis>"     # 先列验证过的查询，再列量；然后是族表
hic catalog [family]                   # 分析族：子问题，以及哪个查询或量回答哪个
hic describe <name>                    # 资产定义页：回答什么、参数（默认值、来源）、局限
hic datasets                           # 已登记的数据集
hic samples <dataset> [--depth]        # 样本：条件、单位（及其依据）、队列、配对、分辨率；--depth 加上接触数
hic query <name> <dataset> reference='<condition>' condition='<condition>' [key=value ...]
hic measure <name> <dataset> --samples a,b [key=value ...]
hic compare <table.tsv> <dataset> --value <column> --reference '<condition>' [--units registry|pooled|samples|<field>]
hic ledger                             # 这个工作文件夹里算过的一切
hic wait                               # 后台运行的调用：等它结束（它的运行日志条目）或有作业失败
```

## Python

自己组合各步骤时用 Python：

```python
import hicrun as hic
ds = hic.dataset('<dataset>')
out = hic.query('compartment_comparison', ds, reference='...', condition='...')   # 然后读它的运行日志条目
e1 = out.results['e1']                        # 每一步的结果：.values()、.tables()、.folder
s = hic.measure('compartment_strength', ds, samples=[...], track=e1, n_groups=38)   # 改动的参数：会被记录
hic.compare(s, ds, value='strength', reference='...')
hic.compare('/workspace/my_values.tsv', ds, value='my_score', reference='...')   # 你自己的每样本表
```

## 深度

- 每个读取接触图（map）的量，都会数出每个样本的总接触数和 cis 接触数，以及它的图分辨率（Rao et al. 2014：至少 80 % 的 bin 含有至少 1,000 个接触的最小存储 bin 大小）。它的运行日志条目给出被比较的图之间的深度比，并点出图分辨率比读取的层更粗的样本。`values.tsv` 增加 `cis_contacts`（每样本）或 `cis_ratio_a_over_b`（每对）。只给数字，不拒绝任何东西。`hic measure map_depth <dataset>` 或 `hic samples <dataset> --depth` 给出完整的表。
- 数值随深度变化的量（计数和已检出特征的集合），在被比较的深度不同时，会在抽到相等深度的图上重做一遍，并在全深度的各列旁边加上 `<column>_equal_depth`。`depth_draws=1` 对任何读取接触图的量要求这样做；`depth_draws=0` 关掉它。

## 其他

- 你可以改参数。改动及其默认值会记录在运行日志和记账（ledger）里。请写明你的理由。
- 如果没有查询或量覆盖你需要的内容，就像平常一样自己计算，并说明这一点。`/opt/images` 里的镜像可以使用。
- 长时间的调用每分钟向 stderr 打印一行进度。在后台启动一个调用之后，运行 `hic wait`：它在那个调用结束时返回并指出它的运行日志条目（或在有作业失败时返回），所以不需要设短的超时，也不需要去列作业文件夹、日志或进程。它显示每个在跑作业的最后一行日志和它的典型耗时；540 秒后它返回（退出码 0，“still running”），调用仍在运行，你再运行一次。
- 结果存放在 `$HICRUN_WORK`（`/workspace/hic`）下。如果你再次请求同一个作业，会复用已存的结果。
