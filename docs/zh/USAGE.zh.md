---
title: "验证过的 Hi-C 分析：`hic` 与 `import hicrun`"
status: current
source: "src/hicrun/USAGE.md (git blob df8b7f52c894)"
---

> 中文镜像，以英文原文 `src/hicrun/USAGE.md` 为准（git blob f3279a2c8509，2026-11-29 翻译）。原文改了，这份同一个提交跟着改；`python3 scripts/docs/zh_status.py` 列出过期的镜像。

# 验证过的 Hi-C 分析：`hic` 与 `import hicrun`

这是一个 Hi-C 分析库，其中每一步都已验证，每个分析都有书面定义。要做同样的事时，先用它们，再考虑自己写代码。它们分三个层次：

- **验证过的查询（verified query）。** 端到端回答一类问题，例如比较不同条件之间的 A/B 区室（compartment）。它是量（measure）和比较（compare）的固定组合。
- **量（measure）。** 一个有明确定义的量，例如区室特征向量（eigenvector）、saddle 强度或 A/B 接触比。每个量都有一个配方（recipe），在登记过的镜像（image）里调用标准工具（cooltools、cooler）。每个参数都有默认值和来源（论文或工具默认值），定义里列出它的局限。
- **比较（compare）。** 按登记中记录的数据集设计，比较一个值在不同条件之间的差异：
  - 它数的是相互独立的生物学单位，所以同一个登记单位（一个供体）的各个文库先取平均。
  - 没有登记单位的文库自成一个单位，所以 n 数的是文库，每条检验记录的 `p_counts` 会说明这一点。如果这些文库是同一来源的技术重复，传 `units='pooled'`（一个条件的各重复文库合成一个单位）或 `units=<registry field>`。
  - 队列（cohort）或批次（batch）分层：每层内做秩和检验，跨层用 van Elteren 检验。
  - 登记了配对的，做精确的符号翻转（sign-flip）检验。
  - 某一侧只有两个或更少的单位时，给出数值，写出每个比较条件的值落在参照单位范围之内、之上还是之下，不给 p。
  - 每个 p 都同时给出该设计所能达到的最小 p。

  比较的一行就是在设计上做的检验。不必在它旁边再自己算一个检验。

分三步工作：调用之前做规划，调用之后读它的调用结果，数字从表里取。

## 1. 调用之前：用资产搜索结果和资产定义页做规划

一个问题通常会问同一类分析的好几个部分。库把它的查询和量按**分析族（analysis families）**分组：每个族列出标准的子问题，以及哪个查询或量回答哪个子问题。

1. `hic find "<words of the analysis>"` 对查询和量排序，然后附上多数结果所属族的表，以及其他族（只列名字），所以问题里没提到的部分也会列出来。`hic catalog` 列出每个族；`hic catalog <family>` 完整打印一个族。
2. 写下你的问题问了哪些子问题。同一个子问题下的资产是互相替代的（一个回答它，另一个是稳健性读法）；不同子问题互相补充，被问到的每一部分都需要各自的资产。
   读每个命中的 `forks:` 一行：这个分析里可能改变结论的选择，每个只写一次：一个参数和它的其他取值（由问题来定的参数写它决定什么），或者并排读数因什么不同、那种读法回答什么。为你的问题定下每一个，或者两种读数都报，并说明每条结论用的是哪一种；`hic describe` 给出每个读数和它在哪里。
3. 如果有验证过的查询运行了这些子问题，就运行它；否则每个子问题取一个量。
4. 调用之前先 `hic describe <name>`：看它回答什么、不回答什么，为你的问题要设置的参数及其来源，这个量里的关键决定，方法说明，主读数和要并排读的读数，已知的偏差和局限。
5. 如果你漏掉了被问到的某个子问题，在回答里说明原因。

描述的是分析，不是数据集：`hic find "loop strength change between conditions"`、`hic find "contact decay slope by distance range"`、`hic find "contacts between two named regions"`。细胞名、处理和登录号（accession）什么也匹配不到。一个被归位的资产这样打印：

```text
[measure] <name> (score 6): <title>
    answers: <the question it answers, against its neighbours>
    not for: <what it does not answer, and which asset does>
    forks: <parameter> = <default> (or <other values>); <parameter you set> (you set it): <what it decides>; <what a beside reading differs by>: <what it answers> / +N more — hic describe <name> gives each reading
== <family title> [family <id>; whole family: hic catalog <id>] ==
3. <sub-question id>: <sub-question> [run by <query>]
   - <asset>: <the question it answers>
```

只有声明了分叉的资产才打印 `forks:` 一行；`hic describe <name>` 解释每一项。页面上的另一个族只打印标题行和 `<n>. <sub-question id>: <query>, <asset>, ...`；`hic
catalog <id>` 或 `hic describe <asset>` 会给出每个资产回答什么。没有归入任何族的资产在 `hic catalog` 末尾按名字列出；对它们，同样自己规划各部分。

例子：“How do loops change in <condition B> against <condition A>?” `hic find "loop change between conditions at
fixed loops"` 列出环（loop）相关的量。规划：用两个条件的 loop 检出结果得到一组固定的 loop 集合（`reference_loops`）；这些 loop 是否仍被检出（`loop_retention`）；它们在固定位置上有多强（`loop_strength`）；哪些单个 loop 发生了变化，并在设计上做检验（带 `objects=` 的 `object_change`）。然后逐个 describe、调用，并读它的调用结果；锚点（anchor）motif 方向没有纳入，因为问题没问它。

## 2. 调用之后：读它的调用结果

每个 `hic query`、`hic measure` 和 `hic compare`，以及它们背后的 Python 调用，都会写下它的**调用结果**（call result，调用文件夹里的 `RESULT.md`），并在调用结束时整份打印到 stdout。它很短（一般 15–40 行；查询的多出它的回答块那么长），格式固定：

```text
# measure compartment_eigenvector (label fetal_vs_adult): 1 problem
6 samples at 100 kb. Folder: /workspace/hic/compartment_eigenvector/fetal_vs_adult-ab12cd34ef

## Problems
1. Validity (axis, 3 of 6 samples). The axis rule had no gene table, so E1 was used. E1 may not follow the A/B pattern.
   -> genes=<gene table> lets the rule run; axis=gc picks by GC

## Choices
- axis = auto: no gene table -> E1 in every one of 6 samples
- chroms = 'autosomes+X' (your change; default 'autosomes')

## Result
Main: A_fraction (values.tsv): 0.31 to 0.39 over 6 rows
Beside: <column> (<table>): ... Answers: <what it answers>. Same sign as the main reading in 6 of 6

## Files
values.tsv  one row per sample: sample, A_fraction, regions_off_axis, ...
e1.tsv      one per sample (jobs.tsv; result.tables('e1')): E1, E1_raw/E2_raw/E3_raw, GC
CARD.md     every fact of this call, for people
```

在基于这些数字往下做之前先读它：

- **标题行**给出状态：`ok`、`<k> problem(s)` 或 `failed`。
- **Problems（问题）**只列你必须处理、或必须在回答里说明的事，最严重的排前面：失败的作业、被排除的图、平衡没有收敛、读取的层比某张图的分辨率更细、深度不同的图没有在等深度下重做、规则用不上、量里声明的检查被触发、并排读数的正负号取决于选择、p 数的不是生物学单位的设计。每条写明发生在几个对象里的几个上、意味着什么，`->` 后面写你可以怎么做（一个参数值、一列要报的数或一次调用）。问题只在会改变你读结果的方式时才报：没有 p 的比较不报单位问题，传了 `units=` 之后也不报；量写明了深度为什么不改它的期望值时，深度写成一行选择；量把某个 p 列为读数时，它在 Result 那一行写明比的是什么，不再报成问题。“Depends on choice” 只在这次调用自己的散布把正负号和 0 分开时才把它算作方向（它的区间，先取块区间；或比较两边每个单位的值；每边只有两个值的范围，例如两个文库对，不算散布）：两个读数的散布都含 0 时不报；一个和 0 分得开、另一个分不开时，写成一种选择下有变化、另一种下没有；翻号时印出两边各自的区间，这次调用没有任何散布时照报，并写明分不出正负号是不是噪声。查询里同一件事在两种选择下的计数（各个轴下 A->B 对 B->A 的换区数）只在它写明的检验把两者和「一样多」分开时才有方向（compartment_comparison：两侧二项检验，p < 0.05），所以 1 对 0 没有方向。从输入结果带来的问题只写一行，`From input <name>: the same problem, written in full there (run log line <n>, <它的 RESULT.md>)`，带类别、对象和数量；只有这次调用自己也发现了、或者这里的数量变了，才在这里写全文。查询把各步的问题写全文，写明是哪几步。没有问题就不出这一节。
- **Choices（选择）**给出这次调用的关键决定以及每个是怎么来的：你的改动（连同默认值）、hicrun 解析出的默认值、`auto` 规则选了什么（几个里有几个）、量或查询里标出的决定。
- **Result（结果）**说明答案在哪里：主读数和要并排报告的读数，以及这次的数字（这次没有值的并排读数不印；主读数没有值时写明原因，例如作业失败）。主读数的每个值后面跟它自己那一行的区间，先取块区间；键分不开的几行编上号（`#1`、`#2`）。只读表中某些行的读数写明是哪几行（`rows reading=vs activity_matched`）。比较给出它的设计一行和每个对比的主检验行（n 及其数的是什么、效应、p、这个设计能给出的最小 p、q）；没有检验时（某一侧两个或更少的单位），这一行后面跟一行 `values: reference <condition> <values> (range <low> to <high>); <condition> <value> inside it, <value> above it`，只作描述，不设阈值。每行下面跟着同一件事的其他读法，用同一设计比较（`beside <reading> (differs by <choice>): effect, p; same sign | opposite sign`）；异号是一条问题，“depends on choice”，判法同上。这个量里测别的东西的读数不比较，`hic describe` 列出它们。查询给出它的**结果回答块**（result answer block）：每个子问题一部分，含主读数及其数字、写成可以紧挨着所限定数字一起带走的句子的限定条件、结论一致的读数、一行设计说明和一行“Not run”。把你的问题问到的部分连同它们的限定条件，带进你的回答。
- **Files（文件）**列出各张表和它装的东西。

在 Python 里，结果对象上有同样的内容：`.problems`、`.choices`、`.text`、`.status`、`.result_path`（量的结果还有 `.readings`）。在查询里或在另一次调用里发出的调用什么都不打印；外层调用的结果涵盖它。一个发出很多次调用的脚本会打印每次调用的结果：把它的输出写进一个文件再读，或者读各个 `RESULT.md`。运行日志（run log）`$HICRUN_WORK/RUNLOG.md`（`/workspace/hic/RUNLOG.md`）列出你的调用，每次调用结束时一行：`<n>. <HH:MM:SS> <kind> <name>[ (label <label>)]: <status>[ (<problems>)] — <它的 RESULT.md>`。`<k> problems` 后面逐条写问题的类别、对象和数量，例如 `3 problems (validity: genomic_objects_not_independent 1/1 jobs; depends on choice: regions 4/6 samples, from call 6; design: units)`：`from call 6` 表示这条问题是从运行日志第 6 行那次调用做出的输入带来的，全文在那份结果里。太长时末尾写 `+N more`。失败的调用在那里给出它的错误。量的卡片（`CARD.md`）、比较卡片和查询报告（`REPORT.md`）是给人看的记录：查询报告以同一个回答块开头，然后是所有的表。

## 3. 取数字：表

- 每样本的值表 `values.tsv`，每个样本一行（Python 里是 `result.values()`）。
- 比较表 `comparison.tsv`，每个检验一行，带它的范围（全部分层、一个分层或登记的配对）、n、n 数的是什么（`p_counts`）、效应、p、p_floor 和 q_bh。每个对比的主行就是在设计上做的检验。
- 量的表里的 p 数的可能是 bin、基因、区域或环形移位（circular shift），而不是生物学单位：量的定义页（`hic describe`，“p and q count”）会说明。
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
```

## Python

自己组合各步骤时用 Python：

```python
import hicrun as hic
ds = hic.dataset('<dataset>')
out = hic.query('compartment_comparison', ds, reference='...', condition='...')   # 打印它的调用结果
e1 = out.results['e1']                        # 每一步的结果：.values()、.tables()、.folder
s = hic.measure('compartment_strength', ds, samples=[...], track=e1, n_groups=38)   # 改动的参数：会被记录
hic.compare(s, ds, value='strength', reference='...')
hic.compare('/workspace/my_values.tsv', ds, value='my_score', reference='...')   # 你自己的每样本表
```

## 深度

- 每个读取接触图（map）的量，都会数出每个样本的总接触数和 cis 接触数，以及它的图分辨率（Rao et al. 2014：至少 80 % 的 bin 含有至少 1,000 个接触的最小存储 bin 大小）。调用结果给出被比较的图之间的深度比，并点出图分辨率比读取的层更粗的图。`values.tsv` 增加 `cis_contacts`（每样本）或 `cis_ratio_a_over_b`（每对）。只给数字，不拒绝任何东西。`hic measure map_depth <dataset>` 或 `hic samples <dataset> --depth` 给出完整的表。
- 数值随深度变化的量（计数和已检出特征的集合），在被比较的深度不同时，会在抽到相等深度的图上重做一遍，并在全深度的各列旁边加上 `<column>_equal_depth`。`depth_draws=1` 对任何读取接触图的量要求这样做；`depth_draws=0` 关掉它。

## 其他

- 你可以改参数。改动及其默认值会列在调用结果的 Choices 里，并记录在记账（ledger）里。请写明你的理由。
- 如果没有查询或量覆盖你需要的内容，就像平常一样自己计算，并说明这一点。`/opt/images` 里的镜像可以使用。
- 调用在结束时才返回；一个查询可能要 30 分钟以上。
- 结果存放在 `$HICRUN_WORK`（`/workspace/hic`）下。如果你再次请求同一个作业，会复用已存的结果。
