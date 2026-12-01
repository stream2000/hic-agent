---
title: "验证过的 Hi-C 分析：`hic` 与 `import hicrun`"
status: current
source: "src/hicrun/USAGE.md (git blob 61b09e38eb64)"
---

> 中文镜像，以英文原文 `src/hicrun/USAGE.md` 为准（git blob 61b09e38eb64，2026-12-01 翻译）。原文改了，这份同一个提交跟着改；`python3 scripts/docs/zh_status.py` 列出过期的镜像。

# 验证过的 Hi-C 分析：`hic` 与 `import hicrun`

这是一个 Hi-C 分析库，其中每一步都已验证，每个分析都有书面定义。要做同样的事时，先用它们，再考虑自己写代码。它们分三个层次：

- **验证过的查询（verified query）。** 端到端回答一类问题，例如比较不同条件之间的 A/B 区室（compartment）。它是量（measure）和比较（compare）的固定组合。
- **量（measure）。** 一个有明确定义的量，例如区室特征向量（eigenvector）、saddle 强度或 A/B 接触比。每个量都有一个配方（recipe），在登记过的镜像（image）里调用标准工具（cooltools、cooler）。每个参数都有默认值和来源（论文或工具默认值），定义里列出它的局限。
- **比较（compare）。** 按登记中记录的数据集设计，比较一个值在不同条件之间的差异：
  - 它数的是相互独立的生物学单位，所以同一个登记单位（一个供体）的各个文库先取平均。
  - 没有登记单位的文库自成一个单位，所以 n 数的是文库，每条检验记录的 `p_counts` 会说明这一点。如果这些文库是同一来源的技术重复，传 `units='pooled'`（一个条件的各重复文库合成一个单位）或 `units=<registry field>`。
  - 队列（cohort）或批次（batch）分层：每层内做秩和检验，跨层用 van Elteren 检验。
  - 登记了配对的，做精确的符号翻转（sign-flip）检验。一个单位有两对时（一个供体的两份培养，各有自己的对照），每一侧先在这个单位的几对上取平均（log2 比值在 log2 上平均），检验对每个单位数一个差；这一行的 scope 写 `<n> registered pairs in <k> units`，note 里写出被平均的是哪几对。两份培养只有在登记给了它们不同的单位时才算两个单位。
  - 某一侧只有两个或更少的单位时，给出数值，写出每个比较条件的值落在参照单位范围之内、之上还是之下，不给 p。
  - 每个 p 都同时给出该设计所能达到的最小 p。
  - 每个批次（或酶、或别的分层）每个条件只有一张图时，这一行在变化旁边印出参照条件在各层之间的差，当作尺子，并写出几层的变化比它大。`comparison.tsv` 两样都带（`strata_difference_at_reference`、`strata_larger`）；没有一层的变化大过尺子，是一条问题。
  - `pair_by='chrom'`（Python）比较每个样本每条染色体一行的表：变化在每张图内按染色体配对，再汇总（中位数、几条染色体升几条降、跨染色体的 95 % 区间）。这个区间是同一批图的染色体之间的，不是生物学单位之间的。`pair_by=('chrom1', 'chrom2')` 读每对染色体一行的表（trans）；`weight=<column>` 给各行加权（像素数、接触数），区间是每次去掉一条染色体的刀切法（jackknife）。配对的汇总在 `comparison.tsv`（`paired_*` 列）和 `paired_<key>.tsv` 里。有分层时，配对那一行末尾写变化是否大过层间差（yes、no 或 in part：K 里的 k）。

  比较的一行就是在设计上做的检验。不必在它旁边再自己算一个检验。

分三步工作：调用之前做规划，调用之后读它的调用结果，数字从表里取。

## 1. 调用之前：找资产

一个问题通常会问同一类分析的好几个部分。用三条命令找回答它们的查询和量：

1. `hic list` 列出全部查询和量，每个一行（`<name>: <title>`，查询标 `(query)`），按分析关键词分组（TAD 和边界、区室、loop……）；有两个关键词的资产两组都列，方法说明排在最后。`hic list <keyword>` 只打印一组。写下你的问题问了哪几部分。
2. `hic describe <name> <name> ...` 用来决定用哪些资产。它对每个候选给出它回答什么、不回答什么（以及哪个资产回答那个，或者库里没有、镜像里哪个工具做这件事）；查询还列出它运行的量。每个部分挑一个查询或量；如果有验证过的查询运行了你需要的那几部分，就运行它。
3. `hic describe <name> --detail` 用来运行一个资产：决定调用它之后，写调用之前先读。它给出为你的问题要设置的参数及其来源、这个量里的决策、主读数和要并排读的读数、方法说明、已知的偏差和局限、怎么调用（查询的各步写全）、其他参数、输出的表和来源。

如果你没做题目问到的某一部分，在回答里说明理由。

```text
$ hic list loops
## Chromatin loops, their anchors and stripes  [loops]
anchor_motif_orientation: CTCF motif orientation at loop anchors
...
$ hic describe loop_calls loop_strength
loop_calls [measure]: <title>
  Answers: <the question it answers, against its neighbours>
  Not for: <what it does not answer, and which asset does>
...
```

例子：“How do loops change in <condition B> against <condition A>?” `hic list loops`；`hic describe reference_loops loop_retention loop_strength object_change anchor_motif_orientation`。规划：用两个条件的 loop 检出结果得到一组固定的 loop 集合（`reference_loops`）；这些 loop 是否仍被检出（`loop_retention`）；它们在固定位置上有多强（`loop_strength`）；哪些单个 loop 发生了变化，并在设计上做检验（带 `objects=` 的 `object_change`）。然后每个在调用之前 `hic describe <name> --detail`，调用，并读它的调用结果；锚点（anchor）motif 方向没有纳入，因为问题没问它。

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

在基于这些数字往下做之前先读它。每一行都写明它的意思；各部分是：

- **标题行**给出状态：`ok`、`<k> problem(s)` 或 `failed`。
- **Problems（问题）**列出会改变你读这次结果的方式的事，最严重的排前面：失败的作业、被排除的图、用不上的规则、量里声明的检查被触发、p 数的不是生物学单位的设计、两个读数读法不一致（`Depends on choice`）。每条给出它的对象和几个里的几个、这次调用的数字、阈值从哪来、数字说明了什么和没说明什么，`->` 后面写你可以怎么做。分叉是对同一个问题的两种读法，差在一个选择上，各自写明回答什么：给出问题要的那种读法并说明理由，问题定不下时两种都给。从输入带来的问题只写一行，指到全文所在结果的运行日志那一行。没有问题就不出这一节。
- **Choices（选择）**给出这次调用的关键决定以及每个是怎么来的：你的改动（连同默认值）、默认值、`auto` 规则选了什么、标出的决定，以及前面某次调用做出的每个输入（`domains from call 12 (arrowhead_domains, label wt; resolution=25000)`）。
- **Result（结果）**说明答案在哪里，带这次调用的数字，每个值带它自己的区间（先取块区间）。`Main` 是主读数；一次调用做几个比较时（每个分层、每张图对其他每张图），每个比较一行 Main，各按它自己的问题读。紧接在它下面的 `On these data:` 几行，给出作业在自己的数据上算出的：哪种读法适合这些图，或两个读数是否一致（合成一行，每个数写成它在各张图上的范围）；选读数之前先读它们。只在部分调用下才算的读数，没有值时会写明什么时候算、要给什么。`Beside` 是同一个问题的另一种读法（`differs by <choice>`），末尾写它和主读数一致几次。`Also` 是另一个问题的读数，不和任何读数相比；`Against <row>` 把每一行都和它点名的那一行比。`Across <choice>` 在这次调用算过的一个选择的每个取值上读同一个数；让它翻转（符号翻转，或条件的先后翻转）的取值列在 Problems 里，带每个取值的数字。先后（Order）那几行只给这次的证据定得下的先后。比较给出它的设计一行和每个对比的检验行（n 及其数的是什么、效应、p、这个设计能给出的最小 p、q）；单位太少做不了检验时，一行 `values:` 描述每个值落在哪里。查询给出它的**回答块**（answer block）：每一段（`**<section>**`）一部分，含主读数及其数字、写成可以紧挨着所限定数字一起带走的句子的限定条件、结论一致的读数、一行设计说明和一行“Not run”。把你的问题问到的部分连同它们的限定条件，带进你的回答。
- **Files（文件）**列出各张表和它装的东西。

库只在独立单位上才说一个值和 0 分得开、或两行分得开：染色体臂或染色体上的区间（块区间），或重复样本上的区间。一张图上各项（bin、边界、位点）的检验并排印出，只作描述。每个条件只有一张图时，证据是一张图上配对的各条染色体，那一行会写明。

在 Python 里，结果对象上有同样的内容：`.problems`、`.choices`、`.text`、`.status`、`.result_path`（量的结果还有 `.readings`）。在查询里或在另一次调用里发出的调用什么都不打印；外层调用的结果涵盖它。一个发出很多次调用的脚本会打印每次调用的结果：把它的输出写进一个文件再读，或者读各个 `RESULT.md`。运行日志（run log）`$HICRUN_WORK/RUNLOG.md`（`/workspace/hic/RUNLOG.md`）列出你的调用，每次调用结束时一行：`<n>. <HH:MM:SS> <kind> <name>[ (label <label>)]: <status>[ (<problems>)] — <它的 RESULT.md>`。`<k> problems` 后面逐条写问题的类别、对象和数量，例如 `3 problems (validity: genomic_objects_not_independent 1/1 jobs; depends on choice: regions 4/6 samples, from call 6; design: units)`：`from call 6` 表示这条问题是从运行日志第 6 行那次调用做出的输入带来的，全文在那份结果里。太长时末尾写 `+N more`。失败的调用在那里给出它的错误。量的卡片（`CARD.md`）、比较卡片和查询报告（`REPORT.md`）是给人看的记录：查询报告以同一个回答块开头，然后是所有的表。

写回答之前，把这次运行的问题过一遍：有问题的每次调用在运行日志里有一行，它的 RESULT.md 里有全文。某条问题涉及一个结论时，把它的数字和那个结论一起带上；某条问题点出这个问题的两种读法时，给出问题要的那一种并说明理由，或者两种都给，各带数字。和问题无关的不用写。

## 3. 取数字：表

- 每样本的值表 `values.tsv`，每个样本一行（Python 里是 `result.values()`）。
- 比较表 `comparison.tsv`，每个检验一行，带它的范围（全部分层、一个分层或登记的配对）、n、n 数的是什么（`p_counts`）、效应、p、p_floor 和 q_bh。每个对比的主行就是在设计上做的检验。
- 量的表里的 p 数的可能是 bin、基因、区域或环形移位（circular shift），而不是生物学单位：量的定义页（`hic describe <name> --detail`，“p and q count”）会说明。
- 表里没有结论性的词。数字支持什么，由你来判断。

## 命令

```bash
hic list [keyword]                     # 全部查询、量和方法说明，每个一行，按分析关键词分组
hic describe <name> ...                # 选资产：各自回答什么、不回答什么；查询的步骤
hic describe <name> --detail          # 调用之前：参数（默认值、来源）、决策、读数、局限
hic datasets                           # 已登记的数据集
hic samples <dataset> [--depth]        # 样本：条件、单位（及其依据）、队列、配对、分辨率；--depth 加上接触数；
                                       # 然后是登记里的备注、默认值和登记的文件
hic query <name> <dataset> reference='<condition>' condition='<condition>' [key=value ...]
                                       # 只收它页面上的参数（label=、units= 是 hic.measure 的）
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

把 `hic.measure` 返回的结果传给 `hic.compare`，不要传从它的 `values.tsv` 自己拼的表：只有结果对象带着这个量的 beside 读数和 across 表，所以只有这样，比较才给出 beside 的效应和 across 选择每个取值上的效应。你自己拼的表按原样比较。

定义里说按内容（*by content*）读的输入，接收另一次调用写出的文件，按路径给（例如 common_mask 的 `masked_bins.tsv` 作为 `mask=`）；这次调用按文件内容定键，不按路径。

## 深度

- 每个读取接触图（map）的量，都会数出每个样本的总接触数和 cis 接触数，以及它的图分辨率（Rao et al. 2014：至少 80 % 的 bin 含有至少 1,000 个接触的最小存储 bin 大小）。调用结果给出被比较的图之间的深度比，并点出图分辨率比读取的层更粗的图。`values.tsv` 增加 `cis_contacts`（每样本）或 `cis_ratio_a_over_b`（每对）。只给数字，不拒绝任何东西。`hic measure map_depth <dataset>` 或 `hic samples <dataset> --depth` 给出完整的表。
- 数值随深度变化的量（计数和已检出特征的集合：loop、边界和结构域的调用），在被比较的深度不同时，会在抽到相等深度的图上重做一遍；这时它的主读数是相等深度的值（`<column>_equal_depth`），全深度的读数放在旁边，`hic compare` 默认也读同一列（全深度的读数是一行 beside）。`depth_draws=1` 对任何读取接触图的量要求这样做（那里全深度的读数仍是主读数）；`depth_draws=0` 关掉它。

## 其他

- 你可以改参数。改动及其默认值会列在调用结果的 Choices 里，并记录在记账（ledger）里。请写明你的理由。
- 如果没有查询或量覆盖你需要的内容，就像平常一样自己计算，并说明这一点。`/opt/images` 里的镜像可以使用。
- 调用在结束时才返回；一个查询可能要 30 分钟以上。
- 一次调用把它的作业并排跑在最多 `HICRUN_CORES` 个核上（默认：全部 CPU），每个作业用它的量的 `cost` 核数（`cores_per_job=` 可以改）。同时开始的几次调用不共享这个数：每次都最多用 `HICRUN_CORES` 个。要同时跑 k 次调用，给每次设 `HICRUN_CORES=<核数 / k>`（`HICRUN_CORES=8 hic measure ...`）。
- `hic samples <dataset>` 还会打印登记里的备注、默认值和登记的文件（外部集合和其他文件组）及其路径。量的输入要写路径；写登记名会被当作文件路径读。
- 结果存放在 `$HICRUN_WORK`（`/workspace/hic`）下。如果你再次请求同一个作业，会复用已存的结果。会话配了共享的重作业库（heavy-job store）时，用同一个文件、参数和镜像做过的 `.hic` 转换、loop 调用或位点对堆叠会从库里读：转换说明写出几张图是从库里复用的，量的 `jobs.tsv` 对这些作业多一列 `heavy_store`，它们的记账条目带 `heavy_store`。
