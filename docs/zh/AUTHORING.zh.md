---
title: "写一个量（measure）"
status: current
source: "assets/AUTHORING.md (git blob 8933e8340e42)"
---

> 中文镜像，以英文原文 `assets/AUTHORING.md` 为准（git blob 8933e8340e42，2026-12-02 翻译）。原文改了，这份同一个提交跟着改；`python3 scripts/docs/zh_status.py` 列出过期的镜像。

# 写一个量（measure）

一个量由一份 YAML 定义（`measures/<name>.yaml`）和一个配方（recipe，`recipes/<file>.py`）组成。配方在一个登记的镜像（`images.yaml`）里运行，由 hicrun 调用（`hic measure` / `hicrun.measure`）。没有计划或编译步骤。验证过的查询（verified query，`queries/<name>.yaml` + `.py`）用普通 Python 把量组合起来。

量为什么长成现在这样（设计规则、每条规则服务的目标、它们换来了多少可测的收益、还有什么没解决），在 [MEASURE-DESIGN.md](MEASURE-DESIGN.zh.md) 里说明。

## 配方协议

```python
from _hic import read_job, write_result, select_chroms, arms_view, gc_track, regions_with_values, name_map, Timer
job, out = read_job()          # job['inputs']、job['params']、job['references']、job['nproc']、job['tmp']，out = 输出目录
...                            # 对输入调用标准工具（cooltools、cooler、hicexplorer 等）
write_result(job, tables={'<output name>': out / 'x.tsv'}, files={'plot': out / 'x.png'}, facts={...}, notes=[...])
```

- `inputs`：
  - 每样本（per-sample）的量得到 `map`（一个 cooler URI `file.mcool::/resolutions/N`）和其他声明的输入（以文件路径给出）；
  - 分组（group）的量得到 `maps` 或 `tracks`，形式为 `[{label, path, group}]`（group = 该样本的条件），以及按原样给出的字典 `{name: path}`。
  - 描述以 `named files` 开头的输入（例如每个样本都用的信号轨道或 BED 注释），在每个作业里都得到按原样给出的字典 `{name: path}`；在描述里写明这些文件怎么合（各读各的、合并、取共有）。给每样本的量的任何其他字典，是每个样本标签一个文件。描述里写了 `optional` 的输入可以省略。
  - 描述里写了 `by content` 的输入，按内容命名的一份拷贝绑定（`<work>/content/<sha256>`），所以读别的作业写出的文件的作业（一次调用里各图的共用遮盖，交给每张图自己的作业），只要文件内容相同，键就不变，不管是哪次调用写的。
  - 分组量的结果交给另一个量当输入时，是它第一个声明的输出表；每样本量的结果是每个样本一张表。读给定结果另一张输出表的量，用 `input_tables: {<输入>: <输出表>}` 点名它（e1_concordance 把 compartment_split_half 结果的 `halves` 表当 `halves=` 读）；只有那个文件绑进作业，给定的结果没有这张表时，调用直接拒绝。要把几个同形的输出交给别的量（每个阈值一个位点集）的量，把它们写成这次调用的文件（`write_result(files=...)`，例如 `sites_at/fold<c>.tsv`），并在参数说明里写明该传哪个。
  - 基因组输入可以是 UCSC `.2bit`，或带 `.fai` 的 FASTA；作业原地读这个文件。
- `facts`：读者要信任这些数字必须知道的事，例如被丢弃的区域、权重、坐标轴的选择或工具版本。`notes`：同样这些事实的短句。它们出现在这次调用的运行日志条目的 “Facts” 下（只有数字和样本名不同时，跨样本合并），也出现在量的结果卡（card）的 “Facts to read” 下。
- `facts.on_these_data`（一句话或一个列表）：作业在自己的数据上算出的判据，说明哪种读法适合这份数据、或两个读数是否一致（在这里定下一个决策点的事实：一个诊断量、一个份额、一个大小）。调用结果把它印成主读数那一行正下方的 `On these data: ...`。每个作业写成同一种形式，这样各张图只差数字的句子会合成一行，每个数写成它的范围。
- 表写成带表头的 TSV。每样本的汇总表只有一行，它的列列在 `summary.columns` 下。hicrun 把这些列合并进 `values.tsv`（每个样本一行），供 `compare` 使用。
- 表和说明里不放结论性的词（不写 “significant”“changed”“stronger”）。比较属于 `hicrun.compare`：它在独立单位上做检验，使用登记里的分层和配对，并给出每个 p 及其下限（floor）。量给出每个样本的值；当定义是一个分组量时，给出每组的值。
- 出错时要明确报错。如果某一步给不出正确的数字，就带着原因和怎么才能修好抛出错误。绝不悄悄返回不完整的结果。工具用不了的区域（例如没有 GC 的臂）要跳过，并列在 facts 里。
- 共用的辅助函数：`_hic.py` 和 `_stats.py` 给每个族用；要改先和维护者商量。一个族（family）的辅助函数放进 `_<family>.py`。`_stats.block_interval` 给出每行一个值的染色体块区间（1000 次抽样、种子 0、95 %；不足三条染色体不给）。
- 镜像：配方在定义指名的镜像里运行。不是每个登记的镜像都有 cooler（`macs3-3.0.4` 里是 MACS3 和 pyBigWig）；在那里运行的配方只导入不需要 cooler 也能加载的辅助模块（`_hic`、`_tracks`）。

## 定义字段

```yaml
name: <measure>
title: <plain title>
says: <它算什么，一段话：量、单位、刻度的方向>
read_first: [<使用这些数字之前分析者必须知道的注意事项，最多两条>]
robust: <哪种读法不随什么而变>   # 老的量用；readings 取代它（见下面「决策」）
readings:                         # 可选：主读数和并排的读数（见下面「决策」）
  change: true                    # 可选：读数是带符号的变化量；每个分叉都和它的基准读数比正负号
  main: {column: <col>, table: <output>, where: {<col>: <value>}, answers: <它回答什么>}
  beside: [{column: <col>, table: <output>, answers: <它回答什么>, differs_by: <它差在哪个选择>}]
  across: [{table: <output>, column: <col>, by: <存选择取值的列>, param: <参数> | at: <取值>, answers: <它回答什么>}]
  # 任何读数都可选（见下文「读数之间互相比」）：sense: opposite（分叉）、least_difference: <数或列>、
  # test: {binomial: [<a>, <b>]} | {p: <列>} | {rows: {count: <列>, total: <列>}}（都可再加 blocks: {...}）、
  # ranks: <列>（across 读数上也可写 false）、against: <参数>、neutral: <值>、found_when: {column: <列>,
  # at_least: <数或参数>}、absent: <文字>、of: <列> | {column: <列>, where: {...}}、
  # why_empty: <列>、defined_where: {<列>: <值或 [值]>}、lower_bound: <列>（见下文「按定义为空的格」）
problems: [{kind: validity, when: <汇总列的条件>, object: <regions、samples……>, count: <col>, facts: [<汇总列>], means: <文字>, action: <登记过的参数值、列或调用>}]
refuse: [{when: <参数条件>, say: <为什么、该传什么>}]   # 可选：在调用时拒绝的参数组合
keywords: [<main>, <second>]   # keywords.yaml 的一到两个键（见下文「关键词和简表」）
question: <一句话>              # 它回答什么，和相邻资产相比（见下文「关键词和简表」）
not_for: <一句话>               # 它不回答什么，以及哪个资产回答
per: sample | group
recipe: <file>.py
image: custardpy-3.6.1            # images.yaml 的一个键
inputs: {map: ..., <other>: ...}
references: [gc, arms]            # 配方读取的基因组装配（assembly）表（可选）
outputs: {<table>: {file: ..., columns: {...}, id_columns: [...]}}   # id_columns 可选：给一行起名的列（其他文本列是这一行的事实）
input_tables: {<input>: <output table>}   # 可选：一个输入读给定结果的哪张表（默认第一张）
summary: {table: <table>, columns: [...]}   # 合并进 values.tsv 的每样本数值（或 null）
pools: <summary column>           # 可选：每个值平均了多少个窗口（loop、位点）的那一列（见下文「读数」）
cost: {cores: N, minutes_per_sample_100kb: M}
parameters:
  <name>:
    default: <value>
    type: int | float | str | list | bool
    choices: [...]                # 可选
    level: locked | convention | question    # locked = 属于所测量的东西的一部分；convention = 有外部来源，
                                              # 给出理由可以改；question = 由调用者根据问题选择
    source: <论文（作者 年份，哪里）或工具（名字 版本，哪里）或库的理由>
    alternatives: {<value>: <来源，以及何时使用>}   # 没有文字的值采用共用文字
    says: <可选：关于这个参数在这个量里的注意事项>
    decision: <可选：关键决定：为什么是这个默认值，另一个值会怎样，什么时候换>
    auto: {rule: ..., source: ..., needs: [<输入或参照>], fallback: <值>, fallback_means: ..., scope: ...}  # 只用于 default auto
limits: [<这个数字不测什么、已知的偏差；不重复 read_first：这一页把两者印成一份清单>]
depth_sensitive:                  # 可选：数字随测序深度变化（计数或已检出特征的集合）
  draws: 1                        # 被比较的深度不同时，默认做等深度抽样（0 = 仅在被要求时）
  source: <为什么：工具文档或方法论文>
  why_off: <draws 为 0 时：为什么默认用全深度>
p_counts: {<p or q column>: <它数的是什么：单位、bin、基因、区域、环形移位>}   # 当数的不是单位时
depth_line: false                 # 可选：不加 Depth 行（map_depth、map_draw 本身）
inputs_at: {<input>: {<input param>: <own param>}}   # 可选：这个量自己持有某个给定结果的那项设置；{param: <own>, grid: resolution} 取整到输入的 bin 网格；beside: <own param> 再在那个取值上做一份
sources: [<papers and tools>]
reference: <可选：这个量对照过的标准工具和版本，例如 `compared with a direct run of cooltools 0.7.0 (image custardpy-3.6.1)`>
methods: [<method note>]          # 可选：这个量所采用的跨量决定（methods/）
```

参数在调用者读到它们的地方解释：`hic describe` 先打印问题层级（question-level）的参数，每个都带它的来源和它接受的每个值的文字。在每个量里含义都相同的名字（`chroms`、`weight`、`resolution`、`view` 等）在 `parameters.yaml` 里解释一次；量自己没有文字的地方，describe 就用那段文字，所以只在含义不同的地方才写自己的。声明参数接受的值（`choices`，或 `alternatives` 的键；`{NONE: }` 采用共用文字），并为每个值写一句话，说明何时使用它，以及选错了会对数字造成什么影响。从一个错误默认值里学到的教训，写进这句话；对一份数据对、对另一份数据错的默认值是决策点（见下面 Decisions），不是一句话。`checks/check_param_guidance.py` 会让没有 level 的参数、以及没有文字的已声明值检查失败。

新的或改过的量，要和在同样输入上直接用标准工具算出的参考值比。每次参考运行放在哪里由维护者在资产集之外记录；`reference:` 写明对照的是哪个工具、哪个版本。hicrun 不读 `reference:`。不要在量里写参考运行的路径。

运行时的约定（属于 hicrun，不属于配方）：
- `resolution` 的默认值可以是 `finest`（共有的最细层，`finest.min`）、`coarsest`，或带 `nearest: {target: <bp>}` 的 `nearest`（最接近目标的共有层）；运行日志条目会说明它解析成了什么。
- 每个读取接触图的量，都会在它的运行日志条目的状态里得到深度比，在量的结果卡上得到一行 `Depth`（map_depth：总接触数和 cis 接触数、图分辨率、深度比），并在 values.tsv 里得到 `cis_contacts`；不要为此在配方里数接触。
- 带 `draws: 1` 的 `depth_sensitive` 会让 hicrun 在被比较的深度不同时，在抽到最低 cis 接触数的图（map_draw）上重做这个量，并在汇总列旁边加上 `<column>_equal_depth`。想在一个作业里用同样抽样的配方，可以调用 `_maps.equal_depth_maps`。
- `inputs_at` 让 hicrun 重做某个设置与量自己的设置不同的给定结果（例如另一个窗口的绝缘（insulation）轨道），作为同一个量的同样的作业，所以它们会被缓存和共享；运行日志条目会说明重做了什么、怎么在给定的设置下比较。配方仍然检查以路径给出的表。条目写了 `beside: <param>` 时，还在那个参数的取值上把这个输入再做一份（0 或等于主取值时不做），在等深抽样上也重做，以 `<input>_beside` 交给配方；配方写一张 `by_<param>` 表，并沿主参数声明一个 across 读数。
- `refuse: [{when, say}]` 在调用时、转换任何图或跑任何作业之前，拒绝一种参数取值的组合：`when` 只比较参数（和问题的 `when` 一样），`say` 写为什么、该传什么。用在每个作业遇到这种组合都会失败的地方；配方仍保留自己的拒绝，给直接运行用。
- `stratum_field`（一个参数，默认 `auto`）：在样本之间互相比的量，在分组输入里得到每个样本的分层。hicrun 像 compare 那样解析 `auto`（cohort、batch 或 series，第一个能把样本分开的；`none` = 不分层），并记下它选的字段。
- 单位（Units）：分组输入为每个样本带 `unit` 和 `unit_basis`；没有登记单位时，每个文库是一个单位，`unit_basis` 会这样说明。在单位上做检验的配方，把 `p_counts`（n 数的是什么）写在它的 p 旁边。
- 数 bin、基因、区域或移位的 p 或 q，要在 `p_counts` 里声明；运行日志条目会把它打印出来。一次调用只给得出这种 p 时（两个条件之间只有一次比较，比如按基因的变化），把它列成一个并排读数，它的 `answers` 写明比的是什么、它不是条件之间的检验；调用结果就在那里印出它，不再每次调用都报一条设计问题。
- 区间：读数的区间写成 `<column>_low/_high`、`<column>_block_low/_high` 或 `<column>_ci_low/_high`（或用列名首字母：`median_difference` 写 `md_block_low`）；每行一个值的表，写 `block_low/high`、`ci_low/high` 或 `pair_min/max`（带 `n_pairs`）。运行时把主读数和它的区间一起印出，先取块区间，只在区间不含 0 时才把一个分叉的正负号算作方向（`perm_low/high` 这种零分布范围不是区间；不足三个文库对的范围、或某一边不足三个值，都不算散布）。查询在两种选择下互相比的计数要有同类的写明的检验（compartment_comparison：A->B 对 B->A 换区数的两侧二项检验）。
- 读数之间互相比：运行时把每个分叉和它的基读数在共有的行上比，各自按这次调用自己的证据判（上面的区间、声明的 `test`），读法不同时报「depends on choice」：方向相反；一种下有变化、另一种下没有；一种下找到值、另一种下没有（同一行、格子为空：什么都没找到时把格子写空或 NaN，行要保留；一个读数在哪一行都没有值，是这次没算，不拿来比）；或几行的先后相反。主读数在等深图上的值（`depth_sensitive`）也照这样和主读数比，算按深度的分叉，不用另写并排读数。读数可以声明的字段：
  - `sense: opposite`（分叉）：它的变化和基读数的变化衡量同一件事，正负号含义相反（近程斜率变平和远近比下降）。比号前先对齐，量里和 compare 里都一样；几行的先后也倒过来。
  - `least_difference: <数或列>`：不比它大的差（一个 bin：`bin_size`）不算方向，和区间含 0 一样（bin 网格上的值相差整数个 bin，一个 bin 是最小的一步）；两行之间的差、以及 compare 里效应是差的时候也照这样（读所比读数自己的这个字段）。
  - `test`：这次调用自己的计数怎样把一个值分开，取常规的两侧 5 % 水平：`{binomial: [<计数 a>, <计数 b>]}`（值是同一行上两个计数之差或其中一个，例如上调对下调的调用数：等概率的精确二项检验；读数的方向就是哪个计数更大）、`{p: <列>}`（这一行自己对 0 的 p）、`{rows: {count: <列>}}` 或 `{rows: {count: <列>, total: <列>}}`（两行互相比：计数的等概率精确二项检验，或份额 count/total 的 Fisher 精确检验）。计数要是可比的机会（同一张图上的两类、同一组环上的两个位点集），在 `answers` 里写明。
  - `ranks: <键列>`：被问的是哪几行更大（两类、两个位点集、各期）。只在这一列（以及只随它变的列，如每个条件的那一个样本）不同的几行互相比：区间不重叠，或 `test` 的按行检验分得开，才算分得开。主读数的 Result 一行写出这次定得下的先后和定不下的几对；分叉的先后相反、两种都分得开时报「depends on choice」，只有一种分得开时写成一种选择下有先后、另一种下没有。组里一个值出现两次（重复）的不在这里排，交给 compare。声明了 `ranks` 的分叉印出自己的先后一行，前三对之外的按分得开、分不开计数。分叉那一行写明它所对的读数（主读数，或它 `of:` 的读数），定义页列出按方向互相比的读数。
  - `test: {..., blocks: {table, block, ...}}`：在一张对象表上按染色体抽样得出的证据，用在同一条染色体上的对象不独立的地方（相邻位点共用锚点）。`block` 指表里分块的列（`chrom`），再加 `a:`/`b:`（各计数的对象，配 `binomial`）、`count:`（配 `rows: {count, total}`；`total:` 是总数的对象，不写就是这一行的全部对象）或 `value:`（每块一个值，配 `ranks`）之一。这样两行只在它们之差在抽样上的区间不含 0 时才算分得开；声明的精确检验作为描述印出。`nested: rest` 让嵌在另一个集合里的集合和那个集合的其余部分比。
  - `against: <参数>`（配 `ranks`）：每一行先和这个参数指名的那一行比（阴性对照、问题指名的背景），各带证据，分得开的分不开的都列，然后才是其他对。
  - `neutral: <值>`：读数的区间要和哪个值分开。观测/期望比声明 `neutral: 1`：它的 Result 一行按 `apart from 1` 计数，两个这样的读数之间的分叉按各自落在 1 的哪一侧来读。什么都不声明的读数和 0 比。没有区间的读数上它不起作用。
  - `found_when: {column, at_least}`：只有证据列达到阈值（一个数，或这次调用里某个参数的值）时，值才算找到，所以低于阈值的值不算「只有一种读法找到的值」。
  - `absent: <文字>`：只在部分调用下才算的读数（给了某个参数、某个条件有两个样本），写明什么时候算、要给什么。没有值时，Result 印这段文字，不印它的 answers。
  - `of: {column, where}` 把一个带 `where:` 的读数指为分叉的基准（`of: <列>` 指不带 `where:` 的）。
  - 同一个量、换成一种数据能判定的估计（已知在这里有偏的那种）的并排读数，不写 `differs_by`：它只供参考、不和主读数比，作业的 `on_these_data` 写明为什么该读主读数那一行。给同一个量定上下界的两个估计也不是分叉：印其中一个当读数，把上下界和把值放在两者之间的依据写进 `on_these_data`。
  - 数据定不下的两种读法（每张图自己的像素，或每张图都有的像素）都作 beside，各自在 `answers` 里写「两种下都报告变化」；它们不是 across 读数。
- 沿一个选择的各个取值读（`readings.across`）：同一个读数能在一个选择的几个取值上读时（尾部宽度、侧翼宽度、距离段、阈值），配方写一张表，每个取值一行（再乘上平常的行），量在 `across` 下声明它：`{table, column, by, param | at, answers}`，`of`、`where`、`differs_by`、`ranks`、`why_empty`、`defined_where` 和 `lower_bound` 和并排读数一样。`by` 是存取值的列，用参数自己的单位。表里要有主读数所用取值的那一行：`param:` 写这个取值是调用里哪个参数的值，选择不是参数值时用 `at:` 写出这个取值（`by` 里的一个词）。这一行要和主读数完全一样（同样的行、同样的重抽样种子，所以区间也一样）。只写值得读的取值，默认值在内：调用的取值和它附近的几个（一个宽度和它的几次减半，取整到 bin），或距离的十倍段。compare 对每个取值跑一次它的设计，取值超过十二个的 across 读数不跑（会说明）。两种方法（一个统计量、一个背景、一种加权）仍用 `beside`；另一个问题用 `also`。

  两个取值上的行，按除 `by` 和读数的 `where` 列以外的每个文字列配对：在取值之间会变的标记（True/False、每个取值一个的标签）要写成数（0/1），否则同一个样本在两个取值上的行配不上。行是要比正负号的计数或变化（`change: true`）时，每行写一个 `<column>_block_low/_high` 区间；没有它，运行时只比光秃秃的正负号，接近 0 的差会被读成翻转。每样本、没有方向的水平读数（每类一个 O/E），沿选择按每组行内条件的先后来比。取值是别的尺度或子集（距离段、频带、结构域内和跨结构域的对）、不是同一读数的不同选法时，声明 `ranks: false`：沿它们翻转的先后正是读数要显示的，所以不比先后，compare 拿每个取值上的效应和主取值上的比。

  主读数的取值是调用自己的选择、但这个选择是一个列表时（几个拟合区间），用一个词给它那一行命名（`fit: range_1`）并用 `at:`；和它重复的固定行不要写。
- 按定义为空的格：只在部分行上有定义的读数用 `defined_where: {<列>: <值或 [值]>}` 写明；配方知道某格为什么空时，把原因用文字写进这个读数的 `why_empty` 列（或这一行的 `not_evaluable` 列），有值的格留空；值落在读取窗口之外时用 `lower_bound` 列写明。这几种都不当成「只有一种读法找到了值」来报。从汇总表读的读数，它的 `why_empty` 列也要列进 `summary.columns`：读数是从 values.tsv 读的，而 values.tsv 只有汇总列。
- `pools: <汇总列>`：每行平均很多窗口的量（在 loop 或位点上叠加的 pileup）写出数这些窗口的那一列。分辨率问题就会说明每个值合并了多少个窗口，免得把很多稀疏窗口的平均值当成一个噪声大的窗口来读。
- 自己判分叉的查询（把各步的结果互相比）调用 `hicrun.result.admit(rule, ...)`，也就是运行时判量的读数和 compare 的分叉用的同一套规则：`sign`（同一行的值在两种或更多选择下）、`empty`（一个空格是不是没找到值）、`order`（两行排不排先后：跨登记批次的不排）和 `declared`（一条声明的问题算不算分叉）。

## 决策

量里的有些选择会改变结论。按它们怎么定下来写（[MEASURE-DESIGN.md](MEASURE-DESIGN.zh.md) 3.15 说明为什么）：

- **文献定得下的**：和每个参数一样，写默认值和它的 `source`。只有当这个参数取错值在记录过的分析里改变过结论时，才加 `decision:`（一两句：为什么是这个值，另一个值对数字有什么影响，什么时候换）。`hic describe` 把这些一起印成这个量的关键决定；调用结果列出用了什么值。
- **数据按已发表的规则定的**：`default: auto` 加一个 `auto:` 块：规则 `rule`、出处 `source`、它读的输入（`needs`：这个量的数据输入或参照，不能是比较结果或条件）、缺了某个输入时退回的值 `fallback` 和这意味着什么（`fallback_means`），以及范围 `scope`（逐区域、逐样本）。配方执行规则，把选了什么写成事实：`facts.choices.<parameter> = {value: auto, rule, chosen: {<value>: <count>}, of: <对象个数>, unit: <对象是什么>, fallback: true|false, reason: <为什么退回，每张图同一句>, table: <列出每个对象的文件>}`。运行时把它印出来，并把退回变成一条有效性问题。
- **定不下的**：两种都站得住、正负号可能不同的读数并排给出，配方能写两种时出自同一个作业。`readings:` 点出主读数（领域通常的读法，带出处）和其余的读数，每个写它回答什么问题。是同一件事另一种读法的并排读数叫分叉：写出它差在哪个选择（`differs_by`）；它是某个并排读数而不是主读数的分叉时，再写那个读数的列（`of: <column>`，例如合并的外部计数的近端和远端分段）。没有 `differs_by` 的并排读数测的是别的东西，从不比正负号。读数可以是一张表里部分行的一列（`where: {reading: vs_flanks}`，`'vs *'` 匹配前缀）；分叉和它的基准是同一张表同一列、只是 `where` 不同，或 `change: true` 时，运行时比较正负号；`compare` 对被比较读数的分叉用同一设计各比一次。它取代 `robust` 一行。查询按它结果回答块的段声明（`readings_by_section: {<section>: {main, beside}}`，段名就是回答块里的 `**<section>**` 标签；每个读数用 `step:` 点出存这张表的结果，`values` 是它的逐样本表，成对的列用 `also:`）；它的结果回答块先写主读数、后写并排的。`readings:` 本身是量的形状，运行时打印并校验它。
- **这次调用自己的计数上的条件**：`problems:`，`when` 写在汇总列上，加上对象 `object`、意味着什么 `means` 和可以怎么办 `action`；`action` 只能指向登记过的参数值、列或调用。除了汇总列，`when` 还能取 `units_per_condition`（这次调用里该行所属条件的单位数），以及拿某个参数和它接受的一个值比（`grouping == own and units_per_condition <= 1`）。`when` 里的阈值要有出处；没有出处就给计数（`> 0`）或不设条件，并在读数的 `answers` 里说明。种类 `kind` 是 `validity`、`left out`、`design` 或 `depends on choice`；最后一种点出数据让一个没有定论的选择变得要紧的地方（量保留文献的默认值），带上让 agent 自己判断的计数，`action` 指向其他取值。声明的 `depends on choice` 要拿两个读数的数字来比：`when` 只取决于某个参数的值（`band == None`）的，是没设的决策，运行时把它写在那个参数的 Choices 一行，不放在 Problems 下；分叉要声明成 `beside` 或 `across` 读数。判断一个问题要看的事实（领先多少、漏掉多少）写进它的 `facts: [<汇总列>]`，和问题一起、带这次调用在问题成立的行上的值打印出来；它们不是读数，不放进 `readings:`，放进去会被当成答案、当成分叉。
- **查询自己的问题**：只有查询看得到的（把各步的结果互相比，例如一张图的两半），写成 `hic.problem(kind, object, text, means, action, n=, of=, unit=, items=, measure=)`，放进 `hic.QueryResult(..., problems=[...])`，不写成回答里的一句话；它和各步的问题一起印在 Problems 下，在回答之前。
- **以记录给出的查询**（决策页）：查询不写回答块，而是返回 `hic.QueryResult(..., gates=[...], readings=[...], forks=[...], design=, subject=, columns=, more=, detail=, compared=(reference, condition))`，运行时据此写出 RESULT.md、REPORT.md 和 steps.tsv（核心库的 `docs/interaction-design.md`）。`hic.gate(kind, object, text, means, action, facts=, table=, reads=)` 是硬类别的问题；`reads=[(kind, object, measure)]` 点名它让之变得无关的步骤 `depends on choice` 问题（每个条件样本都失去模式时的轴选择），这些问题不再自开分岔。`hic.reading(label, value, against=, section=, key=, note=, table=)` 是一段表格里的一行。`hic.fork(by, changes, branches, facts=, choose_by=, status=, section=, key=, reads=, chosen=, why=)` 是一个读数按两种以上读法读出：每一支 `(name, value, conclusion)`，结论是方向、符号或先后；各支结论不同时 `status='open'`；结论不同但这次调用的数据选定一支时 `'settled'`（`chosen` 是支名，`why` 是理由和数字）；各支结论相同时 `'agree'`（各支写了不同结论的 agree 分岔被拒绝）。分岔的 `reads` 把它两边都读了的步骤问题从 Problems 里拿走。`compared` 点名问题比较的两个条件：步骤里沿某个选择、没有离散度的先后翻转，只在这两个条件之间、并且不是打平（差不到值的 2 %）时才开分岔；其余翻转是报告里的事实。文字里用 `{F:<key>}` 点名另一个分岔。决策页的段名是 `SECTIONS = (...)`，查询比较的逐样本列是 `METRICS = (...)`，写在查询代码或它加载的共用文件 `queries/_<family>.py` 里（`check_decision_fields.py` 检查 `readings_by_section` 时两处都读）。

`checks/check_decision_fields.py` 检查这些字段指向的列、输入和值都已声明。字段里不写数据集名、题号或已发表的结论。

## 方法说明

一份方法说明（method note，`methods/<name>.yaml`）一次性地、附理由地定下一个适用于多个量的决定，这个决定是各个分析一直在各自重新做决定的：读哪个检验、通常的检验假设了什么、对此怎么办。它消除了让每个分析各写一个版本的疑惑。当同一个问题出现在多个量里、而记录下来的运行每次回答得都不同时，写一份；单个量的注意事项（那是 `read_first`）或单个参数（那是 `parameters.yaml`）不写。

```yaml
name: <plain_name>                  # 用平白的话说这个决定：genomic_objects_not_independent
title: <一行说明这个决定>
says: <一段话说明问题，用这个领域的说法>
approach: [<定下的做法：先写这个领域通常的读法，再写与它并列的，再写默认值>]
report: <汇报哪种读法以及为什么，一句话；资产定义页会把它打印出来>
deviate: [<分析者什么时候可以另做，以及那时要说什么>]
sources: [<papers and tools>]
flag_report: {columns: [<summary columns>], says: <what they say>}   # 可选：作业的标记要求汇报的数
```

每个采用这份说明的量或查询声明 `methods: [<name>]`；它的资产定义页随后会打印一行，指出这份说明和该汇报的读法（一个作业对它发现了什么，即 `facts.method_flags`，成为一条 validity 问题；有 `flag_report` 时它的 `->` 让 agent 汇报这次调用的值里的那几列，所以要把它们留在量的 `summary` 里），`hic describe <name> --detail` 会列出谁采用了它。`hic list` 在最后一组列出每份说明，`hic describe <note>` 给出它的 `report`。一份说明要远不到一页；不放数据集名、问题编号或结论。

## 关键词和简表（Keywords and the brief page）

agent 分三步找资产：`hic list`（全部查询和量，每个一行，按分析关键词分组）、`hic describe <names>`（简表：区分几个候选用的信息）和 `hic describe <name> --detail`（定义页的其余部分，调用之前读）。没有搜索也没有排名，所以资产靠清单里的 `title` 被找到，靠简表里的那几行被选中：

```yaml
keywords: [<main>, <second>]        # keywords.yaml 的一到两个键；两组都列
question: <一句话>                  # 它回答的科学问题，以及和相邻资产的区别
not_for: <一句话>                   # 它不回答什么，以及哪个资产回答
```

- `keywords.yaml` 存关键词表（`<id>: <title>`），这个集合的每类分析一条；`hic list` 按它的顺序打印各组。只有没有任何关键词涵盖的分析才新加关键词。
- `title` 是 `hic list` 打印的那一行：用领域的说法写这个量，工具名是通常叫法时写上工具。
- `question` 用这个领域的说法指出问题，并与相邻的资产作对比；不写软件包名、输入格式或实现（它们留在 `says` 里）。`answers` 是查询的示例问题列表（在完整页上），不是这个字段。
- `not_for` 指出读者最可能期待它做、它却不做的事，以及做这件事的资产，还有会改变「选哪个资产」的分叉（两个资产可能把样本排成不同的顺序、一个读数回答的是另一个问题）。同一个作业里的分叉（主读数旁边的并排读数、参数上的决策）放在完整页上，不放这里。
- 相邻的标准分析没有资产回答时，`not_for` 写明库里没有，并给出登记镜像里的标准工具（`other loop callers (Mustache, Chromosight) are not in the library: custardpy.3.6.1.sif`）。只写你确知镜像里有的。
- 查询的简表还列出它运行的量，取自它 `steps:` 列表里写出的量名；每一步都用量名来写（`checks/check_keywords.py` 检查查询代码调用的每个量都写到了）。
- 每个查询和量都有 `keywords`、`question` 和 `not_for`（`checks/check_keywords.py`）。
