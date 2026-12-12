---
title: "写一个量（measure）"
status: current
source: "assets/AUTHORING.md (git blob c8ca5d378e26)"
---

> 中文镜像，以英文原文 `assets/AUTHORING.md` 为准（git blob c8ca5d378e26，2026-12-12 翻译）。原文改了，这份同一个提交跟着改；`python3 scripts/docs/zh_status.py` 列出过期的镜像。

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
  - 分组（group）的量得到 `maps` 或 `tracks`，形式为 `[{label, path, group}]`（group = 该样本的条件），以及按原样给出的字典 `{name: path}`。hicrun 只对描述里写了 `{name: ...}` 形式（或以 `named files` 开头）的输入收字典；别的输入给了字典，调用时就拒绝，并说明这个输入要什么。字典里的一项是每样本结果时，只能是一个样本的表（几个样本的结果放在那里会被拒绝）。
  - 描述以 `named files` 开头的输入（例如每个样本都用的信号轨道或 BED 注释），在每个作业里都得到按原样给出的字典 `{name: path}`；在描述里写明这些文件怎么合（各读各的、合并、取共有）。给每样本的量的任何其他字典，是每个样本标签一个文件。描述里写了 `optional` 的输入可以省略。
  - 描述里写了 `by content` 的输入，按内容命名的一份拷贝绑定（`<work>/content/<sha256>`），所以读别的作业写出的文件的作业（一次调用里各图的共用遮盖，交给每张图自己的作业），只要文件内容相同，键就不变，不管是哪次调用写的。
  - 分组量的结果交给另一个量当输入时，是它第一个声明的输出表；每样本量的结果是每个样本一张表。读给定结果另一张输出表的量，用 `input_tables: {<输入>: <输出表>}` 点名它（e1_concordance 把 compartment_split_half 结果的 `halves` 表当 `halves=` 读）；或者，当这个输入接收几个量的结果、只有其中一些把它放在另一张表里时，按产出结果的量点名：`{<输入>: {<产出它的量>: <输出表>}}`（site_track_profile 把 dihmm_domains 结果的 `track` 表当 `tracks=` 读，其他量的结果读第一张表）。只有那个文件绑进作业，给定的结果没有这张表时，调用直接拒绝。要把几个同形的输出交给别的量（每个阈值一个位点集）的量，把它们写成这次调用的文件（`write_result(files=...)`，例如 `sites_at/fold<c>.tsv`），并在参数说明里写明该传哪个。
  - 声明了 `label_column: <列>` 的输出（loop_calls：`selected_on`）往下传时带上样本的标签：hicrun 写一份按内容命名、加了这一列的拷贝；表里已经有这一列时照原样（合并图的叫环写的是它的成员）。读 `maps` 的分组量拿到这样的每样本结果时，在每张图上读一个样本的表；给了几个样本的，调用会被拒绝，并说明怎么把它们合起来（输出的 `united_by`：`reference_loops (calls= this result)`）。
  - 基因组输入可以是 UCSC `.2bit`，或带 `.fai` 的 FASTA；作业原地读这个文件。
- `facts`：读者要信任这些数字必须知道的事，例如被丢弃的区域、权重、坐标轴的选择或工具版本。`notes`：同样这些事实的短句。它们出现在量的结果卡（card）的 “Facts to read” 下（只有数字和样本名不同时，跨样本合并）；调用结果只显示 `on_these_data` 和变成问题的那些。
- `facts.on_these_data`（一句话或一个列表）：作业在自己的数据上算出的判据，说明哪种读法适合这份数据、或两个读数是否一致（在这里定下一个决策点的事实：一个诊断量、一个份额、一个大小）。调用结果把它印成主读数正下方的一行 `on these data`。每个作业写成同一种形式，这样各张图只差数字的句子会合成一行，每个数写成它的范围。
- `facts.chroms`：产出对象（环、域、边界、位点）的量，把它的作业读过的染色体记成一个名字列表。把自己的对象和另一次调用的对象接在一起的量会读它（`joined_inputs`，见下）；没有它，这些对象算作覆盖所有染色体。（`chroms` 缺时读 `facts.chromosomes`，给以前写的结果用；两者都没有检查来保证。）
- 以后可能在挑出它的那些图上被读的对象表，写一列 `selected_on`：每个对象是在哪些图上挑出来的（叫出、分类、按变化排序），用 `;` 连接；在低的一侧挑出的写 `<标签>:low`，一张图的一半写 `<标签>_half1@<split>` / `_half2@<split>`（`map_halves`；split 标明是哪一次抽样），挑之前先抽稀过的图写 `<标签>~<份额>`；独立来源留空；来源没说明的写 `unknown`（没有这一列的表算 unknown）。`recipes/_selection.py` 负责解析、合并、拿它对照读数读的那些图，并写出读数的门（`attach`）。
- 表写成带表头的 TSV。每样本的汇总表只有一行，它的列列在 `summary.columns` 下。hicrun 把这些列合并进 `values.tsv`（每个样本一行），供 `compare` 使用。
- 表和说明里不放结论性的词（不写 “significant”“changed”“stronger”）。比较属于 `hicrun.compare`：它在独立单位上做检验，使用登记里的分层和配对，并给出每个 p 及其下限（floor）。量给出每个样本的值；当定义是一个分组量时，给出每组的值。
- 出错时要明确报错。如果某一步给不出正确的数字，就带着原因和怎么才能修好抛出错误。绝不悄悄返回不完整的结果。工具用不了的区域（例如没有 GC 的臂）要跳过，并列在 facts 里。
- 共用的辅助函数：`_hic.py` 和 `_stats.py` 给每个族用；要改先和维护者商量。一个族（family）的辅助函数放进 `_<family>.py`。`_stats.block_interval` 是这个集合唯一的块抽样器：按块（染色体）重抽样，给出由每块的可加量算出的统计量的百分位区间（1000 次抽样、种子 0、95 %；`strata=` 在每层内抽；有对象的块不足三个时不给区间）。`share_columns` 和 `difference_columns` 把一个份额、两个份额之差写成这种形式。不要另写抽样器。`_hic.read_job` 让一个作业的每张图都用第一张图的染色体名（`1` 和 `chr1` 是同一条；一条都对不上的图会被拒绝），所以配方按名字取图，不必自己对名字。跨几条染色体合成一个数的读数，读了 X 时给常染色体和 X 各一行（`_hic.chromosome_parts`，一张 `parts.tsv`），每张图的 X 剂量作为事实。
- 镜像：配方在定义指名的镜像里运行（见下文「镜像」）。不是每个登记的镜像都有 cooler（`macs3-3.0.4` 里是 MACS3 和 pyBigWig）；在那里运行的配方只导入不需要 cooler 也能加载的辅助模块（`_hic`、`_tracks`）。

## 定义字段

```yaml
name: <measure>
title: <plain title>
says: <它算什么，一段话：量、单位、刻度的方向>
read_first: [<使用这些数字之前分析者必须知道的注意事项，最多两条>]
robust: <哪种读法不随什么而变>   # 老的量用；readings 取代它（见下面「决策」）
readings:                         # 可选：主读数和并排的读数（见下面「决策」）
  change: true                    # 可选：读数是带符号的变化量（和 0 比）
  main: {column: <col>, table: <output>, where: {<col>: <value>}, answers: <它回答什么>}
  also: [{column: <col>, answers: <它回答的另一个比较>}]    # 这次调用做的另一个比较的主读数
  beside: [{column: <col>, table: <output>, answers: <它回答什么>, differs_by: <它差在哪个选择>}]
  across: [{table: <output>, column: <col>, by: <存选择取值的列>, param: <参数> | at: <取值>, answers: <它回答什么>}]
  # 任何读数都可选（见下文「并排的读数」）：of: <列> | {column: <列>, where: {...}}、
  # neutral: <值>、basis: [<这一行印在值旁边的列>]、absent: <文字>、why_empty: <列>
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
outputs: {<table>: {file: ..., columns: {...}, id_columns: [...], side_by_side: {key: <id>, sample_labels: <field>}, label_column: <col>, united_by: <text>}}   # id_columns 可选：给一行起名的列（其他文本列是这一行的事实）；label_column、united_by：见「配方协议」
input_tables: {<input>: <output table> | {<producing measure>: <output table>}}   # 可选：一个输入读给定结果的哪张表（默认第一张）
companion_tables: {<可选输入>: {from: <输入>, table: <输出表>}}
beside_input:                    # 可选，用另一份输入并排读
  input: <输入>
  params: [<本量的参数>]
  inherit: [<来源量的参数>]
  inputs: [<共用文件输入>]         # 可选
  when: {<参数>: <值>}            # 可选
  sources:
    <来源量>: {measure: <另一个量>, column: <新列>, given_answers: <回答的问题>, answers: <另一个问题>}
compare: {reference_spread: <说明>, row_keys: <说明>}  # 可选
resolution_scope: per_bin        # per_bin（默认）或 aggregate
summary: {table: <table>, columns: [...]}   # 合并进 values.tsv 的每样本数值（或 null）
pools: <summary column>           # 可选：每个值平均了多少个窗口（loop、位点）的那一列（见下文「读数」）
pooled_by: <parameter>            # 可选：把每个条件的图合成一个作业的那个参数（不是 pools:）
made_by: {<input>: {measure: <measure>, params: [<parameters>] | all, when: {<param>: <value>}, each: {<param>: <list param>}}}   # 可选：没给时由 hicrun 做出来的输入
inputs_when: {<input>: {<param>: <value>}}   # 可选：只在这些参数取值下才绑定的输入
equal_depth_branch: as_given      # 可选：这个量的结果在另一个量的等深分支里照原样读
joined_inputs: [<input>, <input>]   # 可选：在每个都覆盖的染色体上接合其对象的那几个输入
cost: {cores: N, minutes_per_sample_100kb: M, minutes_range_100kb: [P10, P90]}   # M：记录下来的一个作业在 100 kb 上的中位分钟数（别的分辨率按 sqrt(100 kb / res) 换算）；范围：它们的第 10 到第 90 百分位
parameters:
  <name>:
    default: <value>
    type: int | float | str | list | bool
    layers: {min: <bp>, max: <bp>}  # 可选，供 made_by.*.each 使用的列表参数的共用层范围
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
  reading: <深度怎样影响读数>       # 可选，用于未抽样的叠加图
  why_off: <draws 为 0 时：为什么默认用全深度>
  check: {ratio: <x>, facts: {<fact>: <value>}, source: <校准>}   # draws 为 0 时：被比较的图深度比到多少起，全深度读数会随深度移动；到了或超过它，Choices 一行说由数据定
p_counts: {<p or q column>: <它数的是什么：单位、bin、基因、区域、环形移位>}   # 当数的不是单位时
depth_line: false                 # 可选：不加 Depth 行，也不报分辨率问题：深度和单个 bin 的接触数都不改变的值（map_depth、map_draw 本身；library_batches：占全部接触的比例）
balanced_trans: [<参数条件>, ...]   # 可选：true，或用图的平衡权重读 trans 接触的那些调用（一个条件成立即可）
inputs_at: {<input>: {<input param>: <own param>}}   # 可选：这个量自己持有某个给定结果的那项设置；beside: <own param> 再在那个取值上做一份
sources: [<papers and tools>]
reference: <可选：这个量对照过的标准工具和版本，例如 `compared with a direct run of cooltools 0.7.0 (image custardpy-3.6.1)`>
methods: [<method note>]          # 可选：这个量所采用的跨量决定（methods/）
```

参数在调用者读到它们的地方解释：`hic describe` 先打印问题层级（question-level）的参数，每个都带它的来源和它接受的每个值的文字。在每个量里含义都相同的名字（`chroms`、`weight`、`resolution`、`view` 等）在 `parameters.yaml` 里解释一次；量自己没有文字的地方，describe 就用那段文字，所以只在含义不同的地方才写自己的。声明参数接受的值（`choices`，或 `alternatives` 的键；`{NONE: }` 采用共用文字），并为每个值写一句话，说明何时使用它，以及选错了会对数字造成什么影响。从一个错误默认值里学到的教训，写进这句话；对一份数据对、对另一份数据错的默认值是决策点（见下面「决策」），不是一句话。`tests/definitions/check_param_guidance.py` 会让没有 level 的参数、以及没有文字的已声明值检查失败。

### 行键与比较

输出表的 `id_columns` 在样本内标识每一行。每个键字段都要有值，在不同样本和深度抽样间保持稳定。
compare 按所选读数声明的表读取量的结果，用共有的行键对齐主读数及旁读数，并将调用者的筛选条件应用到读数可用的列。
`also` 读数可由 `value=` 选中，也可作为旁读数的 `of:` 目标。其声明的表和行键与主读数一样决定比较的数据。

结果页按这些标识列分别给出条件内的范围，包括数字标识（如取值不同的 `set` 或 `site_set`）。没声明时用能区分同一样本各行的文本列。`readings.across[].value_notes` 把选项值映射到简短说明。每个 `sample` 和选项组合一行的组表（如各叫环集合上的环强度）也能做 across 比较，主行说明方向是否随选择而变。`compare.row_keys` 解释多键页面，`compare.reference_spread` 解释参照水平的极差。两者只加说明。所有量都在每一层变化的绝对值均不超过该极差时报有效性问题。`chromosomes.tsv` 的 `in_block` 用 1、0 表示块内、块外，没有块时留空。`block_members.tsv` 仍用布尔值。

`outputs.<table>.side_by_side` 可把该表的一个 `id_columns` 字段转成多列。用 `key` 指定它。
它的各个值作列标题，其余键标识行。可选的 `sample_labels` 指定已有的逐样本登记映射，
将键值对应的标签附在单元格内。例如 `{key: homolog, sample_labels: x_haplotype_activity}`
以 contig 名为列名，在单元格中显示样本的 Xi 或 Xa 标签。

比值主读数可声明可加的染色体分块，用于 compare 逐条删除染色体的敏感性分析。
声明分块输出表、`keys` 的一个或两个染色体字段，以及分子、分母各自的可加总和，或两列 `[sum, count]`。
均值之比需提供两侧的总和及个数。在每块保留主表的行键字段，并采用与主比值相同的像素支持。
有两个染色体字段时，cis 块可在两列使用同一染色体。例如

```yaml
readings:
  main:
    column: enrichment
    table: enrichment
    by_chromosome:
      table: by_chromosome
      keys: [chrom1, chrom2]
      numerator: [within_sum_oe, within_n_pixels]
      denominator: [outside_sum_oe, outside_n_pixels]
```

新的或改过的量，要和在同样输入上直接用标准工具算出的参考值比。每次参考运行放在哪里由维护者在资产集之外记录；`reference:` 写明对照的是哪个工具、哪个版本。hicrun 不读 `reference:`。不要在量里写参考运行的路径。

运行时的约定（属于 hicrun，不属于配方）：
- `resolution` 的默认值可以是 `finest`（共有的最细层，`finest.min`）、`coarsest`，或带 `nearest: {target: <bp>}` 的 `nearest`（最接近目标的共有层）；调用结果的 Choices 说明它解析成了什么。
- 每个读取接触图的量，都会在量的结果卡上得到一行 `Depth`（map_depth：总接触数和 cis 接触数、图分辨率、深度比），并在 values.tsv 里得到 `cis_contacts`；不要为此在配方里数接触。
- 带 `draws: 1` 的 `depth_sensitive` 会让 hicrun 在被比较的深度不同时，在抽到最低 cis 接触数的图（map_draw）上重做这个量，并在汇总列旁边加上 `<column>_equal_depth`。一行按它的登记字段和设置、以及抽样后各行共有的文字列，和抽样后的对应行配对：随深度变的文字汇总列（句子里的一个计数）不用来区分行。想在一个作业里用同样抽样的配方，可以调用 `_maps.equal_depth_maps`。
  未抽样时，`depth_sensitive.reading` 解释页面上 cis 数的范围和比值，旁边给出 `depth_draws=1`。这项读数不需要阈值。只有做过校准才写 `check`。
- `companion_tables` 在组量省略可选输入、给定的组量结果有对应表时自动补上。例如 `loop_recovery` 从 `values` 取 `by_set`。直接给路径只读该文件。
- `beside_input` 用于直接跨条件调用逐样本量，在主汇总列旁加上另一份输入的全深度读数。把结果对象传给指定的 `input`。`sources` 不能为空，每项给来源量、另一份输入由哪个量生成、新列名和两种输入各回答的问题。外层 `when` 看本次参数，来源下的 `when` 看来源参数。来源写了 `series: true` 时要求至少两个登记时间点，取代两个条件的要求。从来源继承 `inherit` 的设置和 `inputs` 的共用文件，从本次调用取 `params`。目录检查量之间的引用和参数名。例如 `compartment_strength` 在时间序列自身 E1 旁加 `strength_pooled`，在指定基准旁加 `strength_own`。查询自己编排步骤。定义页给历史耗时，确实跑了配套作业时卡片才给生成和读取另一份输入的合计耗时。
- `inputs_at` 让 hicrun 重做某个设置与量自己的设置不同的给定结果（例如另一个窗口的绝缘（insulation）轨道），作为同一个量的同样的作业，所以它们会被缓存和共享；调用结果会说明重做了什么、怎么在给定的设置下比较。配方仍然检查以路径给出的表。条目写了 `beside: <param>` 时，还在那个参数的取值上把这个输入再做一份（0 或等于主取值时不做），在等深抽样上也重做，以 `<input>_beside` 交给配方；配方写一张 `by_<param>` 表，并沿它声明一个 across 读数。
- `made_by` 点名调用没给时由 hicrun 做出来的输入：在调用的样本上跑 `measure`，用 `params` 列出的、取自这次调用的参数（`all`：调用给过的每个参数），作为那个量的普通作业，所以做同一个输入的每次调用都复用它们（reference_loops：`calls` 由 loop_calls 用 `pool`、`caller`、`resolution`、`dots_resolutions` 和 `chroms` 做出来）。`when: {<参数>: <值>}` 只在这些取值下做。`each: {<参数>: <列表参数>}`（只能一个键）对列表的每个值各做一次，做成具名字典 `{<值>: <表>}`，由同一个样本或条件的作业读（loop_calls 用 dots 时：`dots_resolutions` 每层一次调用，输入是 `layers`）；只有一个值时什么都不做。用 `each` 做的输入在调用自己的图上做，抽稀过的图也算；其他的在全深做一次，在抽稀的图上也读它。给了这个输入就照原样读：本来用来做它的参数不读（没有 Choices 行），改了其中一个会被拒绝。量的结果卡点名做出了什么；做出来的输入的问题在这次调用的页面上整句印出，因为 agent 没看过那次调用自己的页面。
- `pooled_by: <参数>`（每样本的量；loop_calls 的 `pool`）：这个参数不是 `none` 时，hicrun 每个条件跑一个作业，用条件作标签，把这个条件的图当 `maps`（`[{label, path, group}]`）读；`equal_depth` 时，比最浅条件深的条件在参数里得到 `draw_cis`（最浅条件的 cis 接触数）。只有一张图、又不抽稀的条件，跑那个样本自己的作业（逐样本调用的缓存，用样本作标签）。不跑等深分支。不要和 `pools:` 混淆（见下文「读数」）。
- `inputs_when: {<输入>: {<参数>: <值>}}`：这个输入只在这些取值下才绑定、才进作业键（loop_calls 只在 `caller: hiccups` 时绑定样本的 `.hic`）；在其他取值下给了它会被拒绝。`cost.gpu.when` 也这样读条件。
- `equal_depth_branch: as_given`：这个量的结果交给另一个量时，在那个量的等深分支里照原样用（一个固定集合，只做一次，在做它的深度上读），不在抽稀的图上重做。不读图、又没有要重做的输入的量不跑等深分支：它的 Choices 行说明这个集合在叫出它的深度上读。
- `joined_inputs: [<输入>]`（两个及以上）：把两次调用的对象接在一起的量（域角上的环、环锚点上的位点）在 `job['input_chroms']` 里得到这几个输入的调用各读了哪些染色体（`{<输入>: {<作业>: {chroms, read}}}`，按作业给；来自 `facts.chroms`）。配方只在每个输入都覆盖的染色体上读对象（`_hic.joined_scope`、`joined_chroms`：名字去掉 `chr` 再比），在各输入的范围不同时写 `facts.joined_chroms`，并把丢掉的写进汇总列 `chroms_left_out`（`_hic.joined_left_out`），由主读数在 `basis` 里点名。按路径给的表算作覆盖所有染色体。
- `balanced_trans` 点名用图的平衡权重读 trans 接触的那些调用（`true`，或者像问题的 `when` 那样写在参数上的条件：`'weight != NONE'`、`'axis == trans and weight != NONE'`）。某张图的全基因组 ICE 没有收敛时，这样的调用得到平衡门；其他调用得到 Choices 里的一行（只用 cis 的权重；cis 读数不受影响）。hicrun 不从定义的字面去猜：读平衡后 trans 接触的量声明它，读原始 trans 计数或读一张表的量不声明。
- `registered_inputs: {<输入>: {type, role, missing}}`：接受数据集为它的组装版本登记的集合的输入（基因注释：`type: gene_set`、`role: gene_annotation`）。不给时绑定到唯一的登记匹配；给了登记名就用那一份。这个输入能解释的问题点名它（`registered_input: <输入>`）：问题的 `means` 会写明用了哪一份，有多份登记时它的行动列出它们并给出指定一份的调用；一份都没登记时，行动用 `missing`。
- `refuse: [{when, say}]` 在调用时、转换任何图或跑任何作业之前，拒绝一种参数取值的组合：`when` 只比较参数（和问题的 `when` 一样），`say` 写为什么、该传什么。用在每个作业遇到这种组合都会失败的地方；配方仍保留自己的拒绝，给直接运行用。
- `stratum_field`（一个参数，默认 `auto`）：在样本之间互相比的量，在分组输入里得到每个样本的分层。hicrun 像 compare 那样解析 `auto`（cohort、batch 或 series，第一个能把样本分开的；`none` = 不分层），并记下它选的字段。
- `alignment_stats: true`：每个样本的分组条目带上它登记的流程 QC 的路径（登记里的 `alignment_stats`，`hic register` 从 CustardPy 样本文件夹的 `qc_report/` 记下），就像 `stratum_field` 带上分层一样。只有声明了它的量才拿到，所以别的作业键都不动；没有 QC 的样本什么也拿不到，由配方说明哪些样本没有 QC（`library_batches` 读 pairtools 统计和 CustardPy 的 `mapping_stats.txt`）。
- 单位（Units）：分组输入为每个样本带 `unit` 和 `unit_basis`；没有登记单位时，每个文库是一个单位，`unit_basis` 会这样说明。在单位上做检验的配方，把 `p_counts`（n 数的是什么）写在它的 p 旁边。
- 数 bin、基因、区域或移位的 p 或 q，要在 `p_counts` 里声明；量的结果卡会把它打印出来。一次调用只给得出这种 p 时（两个条件之间只有一次比较，比如按基因的变化），把它列成一个并排读数，它的 `answers` 写明比的是什么、它不是条件之间的检验；调用结果就在那里印出它，不再每次调用都报一条设计问题。
- 区间和一个值的依据：由配方算，运行时只印；运行时什么都不判断。读数的区间写成 `<column>_low/_high`、`<column>_block_low/_high` 或 `<column>_ci_low/_high`（或用列名首字母：`median_difference` 写 `md_block_low`）；每行一个值的表，写 `block_low/high`、`ci_low/high` 或 `pair_min/max`（带 `n_pairs`；不足三个文库对的范围不印）。运行时把一行给出的第一个区间印在这一行的第三列，先取块区间。一个值所依据的其他每个数，都是读数在 `basis: [<列>]` 里点名的那一行的一列（一个份额和它的块区间、一个置换 p 和它的 BH q、份额背后的计数），每个连同自己的区间印出。一个检验、一个份额、一个族上的 q、一个按染色体的块区间：都在配方里算（`_stats.block_interval`、`share_columns`、`difference_columns`），写成一列，并在 `basis` 里点名。`basis` 里的文字列（`chroms_left_out`）不为空时照原文印，写成 `<列名>: <文字>`。区间跨的不是显而易见的那个东西时，在读数的 `answers` 里写明（`within one map`：一张图的各条染色体，不是重复）。
- 并排的读数：带 `differs_by` 的并排读数是它的基读数（主读数，或它 `of:` 点名的那个）的另一种读法；没有 `differs_by` 的回答另一个问题。页面上前者叫 `<column> (differs by <choice>)`；其余每一行用它 `answers` 的第一个分句命名（主读数写成 `<column> (main: <分句>)`），compare 给没有 `differs_by` 的并排读数写的 `not compared` 一行也用同一个分句。所以把 `answers` 的第一个分句（到第一个冒号、分号或句号为止）写成这个读数读的是什么。一个读数和它的基读数都带号时，运行时在这一行的第三列写一条事实：`opposite sign to <base>`（一行），或 `opposite sign to <base> in k of N rows: <rows> (sign_differs.tsv)`。两边都要带号：整块读数写 `change: true`，或者在这个读数和它的基读数上各写一个 `neutral`。只有一边写了 `neutral` 时不写这条事实，所以要比号的并排读数和它的基读数两边都要声明。任一边缺的行、没有值的行或恰好等于中性值的行，没有符号。若两种读法回答同一个问题，可在旁读数的 `fork:` 写选择依据。量和比较可在共有读数的方向状态不同时打开声明的分岔。在等深图上的主读数（`depth_sensitive`）照同样的方式并排在主读数旁边，`differs by depth`；它不需要另写并排读数。读数可以声明的字段：
  - `neutral: <值>`：它的符号相对哪个值来读：观测/期望比写 `1`，二选一的份额写 `0.5`。有 `change: true` 时，每个读数都和 0 比，除非它声明了自己的中性值。两者都没有的读数，是它自己刻度上的一个水平，没有符号事实。
  - `basis: [<列>]`：这一行印在值旁边的列（见上）。
  - `against: {column, label}`：这个值要对着读的那个数，印在值自己的那句里（`0.52 vs WT among themselves 0.47`）：同一条件各图之间的同一读数，或什么都没变时的本底。它是同一条规则在什么都没变时算出的数，是读数那一行的一列；label 里的 `{column}` 取这一行的值（`'{set_condition} among themselves'`），格子为空时印 `<column>_why_empty`。
  - `fork: <文字>`：只用在带 `differs_by` 的 beside 读数上，两者是读同一件事、可能不一致的既定读法时（同一强度的两个分母、同一变化的两个背景）；文字写明在两者之间怎么选。回答另一个问题的读数不用它。
  - `absent: <文字>`：只在部分调用下才算的读数（给了某个参数、某个条件有两个样本），写明什么时候算、要给什么。没有值时，Result 印这段文字。
  - `why_empty: <列>`：配方用文字写的某格为空的原因（有值的格留空）。从汇总表读的读数，它的 `why_empty` 列也要列进 `summary.columns`：读数是从 values.tsv 读的，而 values.tsv 只有汇总列。什么都没找到时，行要保留，格子写空或 NaN。`<column>_why_empty` 列只给声明了它的读数用；More 里某列为什么空，写进 facts。
  - `of: {column, where}` 把一个带 `where:` 的读数指为并排读数的基读数（`of: <列>` 指不带 `where:` 的）。
  - 同一个量、换成一种数据能判定的估计（已知在这里有偏的那种）的并排读数，不写 `differs_by`：它只供参考，作业的 `on_these_data` 写明为什么该读主读数那一行。给同一个量定上下界的两个估计不是两个读数：印其中一个当读数，把上下界和把值放在两者之间的依据写进 `on_these_data`。
  - 数据定不下的两种读法（每张图自己的像素，或每张图都有的像素）都作 beside，各自在 `answers` 里写它回答的问题；它们不是 across 读数。
- 沿一个选择的各个取值读（`readings.across`）：同一个读数能在一个选择的几个取值上读时（尾部宽度、侧翼宽度、距离段、阈值），配方写一张表，每个取值一行（再乘上平常的行），量在 `across` 下声明它：`{table, column, by, param | at, answers}`，`of`、`where`、`differs_by`、`neutral`、`basis` 和 `why_empty` 和并排读数一样。`by` 是存取值的列，用参数自己的单位。表里要有主读数所用取值的那一行：`param:` 写这个取值是调用里哪个参数的值，选择不是参数值时用 `at:` 写出这个取值（`by` 里的一个词）。这一行要和主读数完全一样（同样的行、同样的重抽样种子，所以区间也一样）。只写值得读的取值，默认值在内：调用的取值和它附近的几个（一个宽度和它的几次减半，取整到 bin），或距离的十倍段。页面给这个读数单独一节，每个取值一行；compare 对每个取值跑一次它的设计，取值超过十二个的 across 读数不跑（会说明）。两种方法（一个统计量、一个背景、一种加权）仍用 `beside`；另一个问题用 `also`。带号的 across 读数（`change: true`，或它自己的 `neutral`）上写 `direction: true`：它所沿着读的那个读数的行写明，每一行的方向是否在这个选择的每个取值上都成立（多个侧翼宽度上的侧翼比较）。

  两个取值上的行，按除 `by` 和读数的 `where` 列以外的每个文字列配对：在取值之间会变的标记（True/False、每个取值一个的标签）要写成数（0/1），否则同一个样本在两个取值上的行配不上。读数带号时，某个取值上和主取值符号相反的行得到符号事实；每行写一个 `<column>_block_low/_high` 区间，第三列就显示每个取值离中性值多远（事实本身只比光秃秃的符号）。

  主读数的取值是调用自己的选择、但这个选择是一个列表时（几个拟合区间），用一个词给它那一行命名（`fit: range_1`）并用 `at:`；和它重复的固定行不要写。
- `resolution_scope: per_bin`（默认）对局部特征检查 Rao 等（2014）的图谱分辨率，bin 更细时报分辨率问题。P(s)、区室、分类求和或叠加用 `aggregate`。两者都保留 `depth.tsv` 和卡片的 Depth 行。`pools` 点名数窗口的汇总列，汇总量页面给列名和计数，逐 bin 的分辨率问题里也给计数。
- `made_by.*.each` 用的列表参数可声明 `layers: {min: 4000, max: 28000}`。默认层缺失时，在范围内按对数距离选最近的共用层，平局取更细的，重复合并。Choices 写出替换结果。单层固定子调用的分辨率。
- 区室查询的 `class_set` 决定适用的强度行的顺序和距离带读数。

## 决策

量里的有些选择会改变结论。每个选择按下面四种方式之一定下来，每种方式在调用页面上有一个位置（[MEASURE-DESIGN.md](MEASURE-DESIGN.zh.md) 3.15 说明为什么）：

- **库定的**：和每个参数一样，写默认值和它的 `source`。不上页面；定义页（`hic describe <name> --detail`）给出来源。
- **库定的、并有 agent 该看到的理由**：只有当这个参数取错值在记录过的分析里改变过结论时，才加 `decision:`（一两句：为什么是这个值，另一个值对数字有什么影响，什么时候换）。页面在 Choices 里列成 `<param>=<value> (default, a decision)`；理由只在定义页上，不在每次调用里印。
- **数据定的**：在定义里写出区分各种情况的规则，同一件事只用一种形式：
  - 有已发表的规则时：`default: auto` 加一个 `auto:` 块：规则 `rule`、出处 `source`、它读的输入（`needs`：这个量的数据输入或参照，不能是比较结果或条件）、缺了某个输入时退回的值 `fallback` 和这意味着什么（`fallback_means`），以及范围 `scope`（逐区域、逐样本）。`needs` 只写输入和参照；规则同时读的参数（site_pair_contacts 的 `motif_class` 除了 `genome` 还读 `strand_column`）写在 `rule` 里。配方执行规则，把选了什么写成事实：`facts.choices.<parameter> = {value: auto, rule, chosen: {<value>: <count>}, of: <对象个数>, unit: <对象是什么>, fallback: true|false, reason: <为什么退回，每张图同一句>, table: <列出每个对象的文件>}`。运行时把它印在 Choices 里，并把退回变成一条有效性问题；
  - 全深度读数从被比较的图的某个深度比起随深度移动：在 `depth_sensitive` 下写 `check: {ratio, facts, source}`（量；`facts` 把它限在 facts 相符的作业上，比如 `{grouping: own}`），或在查询的深度参数上写 `check: {ratio, rerun, source}`（查询传 `QueryResult(depth={'ratio': <比值>, 'what': <比的是什么>})`）。到了或超过这个比值，运行时印 `depth_draws=0 [maps differ in depth: R×; rerun with depth_draws=1 to read at equal depth] (default, the data decide)`，PROBLEMS.md 列出它；不到就什么都不印。`source` 写定出这个比值的校准；
  - 页面上某个读数不能照原样读、或 agent 要去做某件事时：一个门，`problems:`（见下）；
  - 库已经按数据选好、页面上的读数就是该读的那个时：一条 `on these data` 事实（`facts.on_these_data`），或者在查询里，一个 settled 分岔。
- **两种都给**：两种都站得住的读数并排给出，配方能写两种时出自同一个作业。`readings:` 点出主读数（领域通常的读法，带出处）和其余的读数，每个写它回答什么问题；是同一件事另一种读法的并排读数写出它差在哪个选择（`differs_by`），它读的是某个并排读数而不是主读数时，再写那个读数的列（`of: <column>`；例如合并的外部计数的近端和远端分段）。读数可以是一张表里部分行的一列（`where: {reading: vs_flanks}`，`'vs *'` 匹配前缀）。`compare` 对被比较读数的其他读法用同一设计各比一次。`readings:` 取代 `robust` 一行。
- **这次调用自己的计数上的条件**（一个门）：`problems:`，`when` 写在汇总列上，加上对象 `object`、意味着什么 `means` 和可以怎么办 `action`；`action` 只能指向登记过的参数值、列或调用。除了汇总列，`when` 还能取 `units_per_condition`（这次调用里该行所属条件的单位数），以及拿某个参数和它接受的一个值比（`grouping == own and units_per_condition <= 1`）。`when` 里的阈值要有出处（`when_source:` 写它的数从哪来，或者说没有出处）；没有出处就给计数（`> 0`）或不设条件，并在读数的 `answers` 里说明。种类 `kind` 是 `validity`、`left out` 或 `design`。页面把门的 `means` 整句印出：只写它的论断和它漏掉了什么（理由放在配方的注释里，列放在 action 和 `facts` 里）。「一个条件只有一个单位」不用自己声明门：运行时根据登记的设计，在每个含两个及以上条件的调用上提出它。判断一个问题要看的事实（领先多少、漏掉多少）写进它的 `facts: [<汇总列>]`，和问题一起、带这次调用在问题成立的行上的值打印出来；它们不是读数。
- **查询给出记录。** 查询的运行返回 `hic.QueryResult(name, folder, results, gates=[...], readings=[...], forks=[...], design=, subject=, columns=, more=, detail=)`，运行时据此写出页面（RESULT.md）、REPORT.md 和 steps.tsv（核心库的 `docs/interaction-design.md`）。它在这些记录之外不写自己的文字。在设计的一部分（一对图）上跑某一步的查询，声明它自己的设计取代了的步骤门，`replaces=[{'kind', 'object', 'items'}]`：运行时不把这些门带到查询页上，那一步自己的页上照留。只声明查询自己的检验回答了的门（查询在每侧两个单位以上做检验时的 `one unit a condition`）。查询用 `ds.check_conditions('<query>', reference=..., condition=...)` 检查条件名（拒绝时列出每个条件和它的样本），用 `hicrun.result.compared_row(comparison, condition)` 读一个比较里某个条件的那一行（主行；没有主行时，第一行的效应、去掉它的 p 列，所以 p 和方向只来自主行），并从 `result.weights_line` 和 `result.depth_line` 读某一步的权重行和深度行。三种记录：
  - `hic.gate(kind, object, text, means, action, n=, of=, unit=, items=, facts=, table=)`：只有查询看得到的硬类别问题（把各步的结果互相比，例如一张图的两半）；各步自己的门由运行时加上；
  - `hic.reading(label, value, basis, section=, key=, note=, table=, conclusion=)`：一节表格里的一行；它的 `conclusion` 是这一行说的东西（一个方向、有无、一个先后），取自配方的列（一个不含中性值的区间、配方做的一个检验），证据定不下时留空；
  - `hic.fork(by, readings=[<keys>], choose_by=, status=, chosen=, why=)`：声明为读同一件事的几种方式的读数。开着的（默认）分岔，只有当它点名的每个读数都有结论、并且结论不同时，页面才写成 F<k>；否则这些读数并排站着。settled（`status='settled'`、`chosen`、带数字的 `why`）用在这次调用的数据选定了一种方式的地方。键留默认值（`fork:<by>`），一次调用里每个分岔用不同的 `by`。

  量在 YAML 里声明同样的东西（readings、`problems:`），查询用记录声明；两者落在同一种页面上。这种形式有一条边界：来自两个量的、读同一件事的两个读数，只能在查询的页面上并排，因为一个量的页面只放它自己的读数。查询按它页面的节声明读数（`readings_by_section: {<section>: {main, beside, also}}`，每个读数用 `step:` 点出存这张表的结果，`values` 是它的逐样本表，成对的列用 `also:`）；`hic describe` 把它们印出来。页面的节名是 `SECTIONS = (...)`，查询比较的逐样本列是 `METRICS = (...)`，写在查询代码或它加载的共用文件 `queries/_<family>.py` 里（`tests/definitions/check_decision_fields.py` 检查 `readings_by_section` 时两处都读）。

`tests/definitions/check_decision_fields.py` 检查这些字段指向的列、输入和值都已声明，并检查转进查询页面的问题的 action，对查询不收的 `name=`，点名的是那个量的调用。字段里不写数据集名、题号或已发表的结论。

## 镜像

配方在它的定义指名的镜像里运行（`image:`，`images.yaml` 的一个键）。镜像里有所需工具时就用登记过的镜像；只有哪个镜像都没有的工具才登记新镜像。`images.yaml` 的一个条目包括：

- `local`、`sha256`、`size`：镜像根目录下的 SIF 文件（Apptainer）及其校验和与大小；
- `python`：配方用的解释器；`contains`：它装的工具和版本（只写核对过的）；
- `source`，镜像从哪来，二者取一：
  - 公开镜像：`docker: <registry>/<repo>@sha256:<manifest digest>`，带 `tag`（解析出它的标签）和 `size`（下载字节数）。Docker 和 Podman 拉取它；Apptainer 把它转换成 `local`；
  - 本项目自建的镜像：`url`（SIF，供下载，按 `sha256` 核对）、`build`（`images/` 下的 Dockerfile），以及给 Docker 和 Podman 的 `oci_url`、`oci_sha256`（压缩包的 SHA-256，用来核对下载）、`oci_image`（引擎载入后存下的配置 ID，用来标识镜像）和 `oci_size`（下载字节数）。压缩包按 linux/amd64 构建。

**键。**对登记镜像的每一种运行方式——SIF、按钉住的 `docker` 摘要拉取（从它转换出的 SIF 算作这个镜像）、载入的压缩包——作业键里放的都是镜像登记的 `sha256`，与引擎无关，所以在 Apptainer 下算完的作业在 Docker 下照样复用。Docker 或 Podman 从 `build:` 构建的镜像单独定键（`build:<Dockerfile 及其拷入文件的 sha256>`），因为它不是同样的字节。job.json 和记账记下实际运行的摘要（`image_digest`，以及 `image_source` 和 `engine`）。登记的内容变了，键就变，这些作业会重算（第一次碰到它们的调用会说有多少个）；换引擎不会。

**给出相同结果的更轻镜像。**`custardpy-slim-3.6.1`（SIF 1.42 GB；`custardpy-3.6.1` 下载 27.6 GB，SIF 20.7 GB）由它的 Dockerfile 从按摘要钉住的那个镜像 `docker.io/rnakato/custardpy@sha256:67ad649d…` 构建：它拷出配方用到的已装包及其依赖，所以版本和编译产物都相同。量仍然指名 `custardpy-3.6.1`，也就是评测所用的配置。瘦镜像的条目声明一张清单 `same_results_as: {image: custardpy-3.6.1, measures: [...]}`（`compare` 指运行时的比较步骤），两处读它：运行时设置 `prefer_light_images` 打开时（CONFIG.md），列出的量的作业在瘦镜像里运行，用瘦镜像自己的 `sha256` 定键；同样在设置打开时，重跑（`hic export` 的 `reproduce.sh`）可以把记录为 `custardpy-3.6.1` 的、列出的量的作业放到瘦镜像里跑。关着时，每个作业都在它的量指名的镜像里运行。

一个量只有在两个镜像里输出内容相同才进清单。在每个镜像里用 `tests/replay.py <tests dir> <work dir> <row id> ...` 跑它的行（输出留在 work dir 里），比两次写出的东西：表逐字节，Cooler 文件按内容摘要（HDF5 元数据可以不同），事实和 JSON 去掉计时字段后比。`scripts/test/integration.sh <images> <core> --references` 的两臂都要过：照常跑（每个量自己的镜像）和加 `HICRUN_PREFER_LIGHT_IMAGES=1`（替身）。在条目的注释里写明证据在哪。没证明相同的量不列，留在它自己的镜像（`loop_calls`：它的 CUDA HiCCUPS 要 nvcc，瘦镜像里没有）。

## 测试

量由 `tests/cases.yaml` 的行来测：每次配方调用在 `tests/data/<group>/` 下的一个小输入上算一行，输出存档在 `tests/expected/<id>/` 下。量的那一行还存档 `records.json`：它的定义在这些输出上交出的门和读数（种类、对象、条目；每个读数的角色、列、`differs_by`、基读数、`basis` 和符号事实）。新加或改一个量：

1. 把它的小输入放在 `tests/data/<group>/` 下，加一行（`measure`、和默认不同的参数、输入；拒绝的用 `raises: <Exception>`）；
2. 拿配方的输出和标准工具（或手算）比，脚本放在 `tests/references/` 下；
3. 参考通过后，用 `scripts/test/integration.sh <images> <core> --record --row '<id>'` 写出输出；
4. 最后在 `tests/references/RECORD.tsv` 里写这一组的那一行：它记着存档输出的哈希，所以不重跑参考就重录输出，`test_expected_as_referenced` 会变红。

改定义、让一个门或读数变了，就改了 `records.json`：用 `--record --row <id>` 重写那一行，并在提交说明里写为什么。按名字跑改动碰到的东西：`-k '<组或脚本>'` 选几组行和 `tests/scripts/` 里的脚本（不能写成行的检查：在桩出来的步骤上跑查询、辅助函数），`--row <id>` 选单行。定义检查（`tests/definitions/`）在宿主机上跑。全套（`scripts/test/integration.sh <images> <core>`）是集成测试，在起跑评测真跑之前跑，并在发布之前加 `--references`（`tests/references/` 的每个参考脚本都重跑一遍）再跑。

## 图

图用调用中各作业写出的表画出来。`figures/<name>.yaml` 给出 `title`、`measure`（一个名字；或者一个列表，其中任何一个都能给出那些表，这时用 `reads: {measure: [files]}` 按量写读哪些文件）、`look_for`（图里看什么）、`parameters`（每个带 `level` 和 `source`，和量的一样），以及在自己的图下面画别的量的表时的 `tracks: {measure: {file, column, label}}`。`figures/<name>.py` 定义 `draw(jobs, params, plt, read)`（定义里有 tracks 时还接收 `tracks=`）。默认 `track_scope: call` 只用本次调用的轨道。`track_scope: session` 还查同一会话里其他调用的轨道。数据集和图中的样本要匹配。`track_match: [resolution, window]` 要求双方都有的各项设置相同（边界剖面）。区域图允许 E1 用不同的网格。显式给出的轨道调用对相应的量优先。带编号的图注标出来源，曲线取自不同调用时列出样本。单独给作业目录时只能用作业元数据和路径。按登记的条件上色（`job.conditions`）。图加载时，它的文件夹、`recipes/` 和 `rules/` 在路径上：`figures/_figure.py` 给出各图共用的东西（`number`、`condition_colours`、`DASHES`），`figures/_mapplot.py` 提供共用的矩阵绘图函数。`reports/default.yaml` 排定 session 报告画哪些图、按什么顺序；报告先每种图各取一张，再取第二张。`tests/definitions/check_figures.py` 拿每个定义对照它的量的输出，并用一套合成的表画出来：新图要在那里加一份夹具。

只在参数完全不影响计算值时标记 `render_only: true`。绘图参数用 `from_job: shape` 继承这一设置。`when` 和 `unless` 控制自动出图。`per_job: true` 表示每个作业单独画图，`job_file: figure` 让调用者通过返回作业的 `files` 读取该图。重画需要的坐标和标签应随表保存。一个量同时有全深度和等深度读数时，`primary_depth: equal_depth` 让主读数和图都选等深度表，默认值是 `full_depth`。每次抽样分别作图，图和结果页使用相同的规则。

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
- 查询的简表还列出它运行的量，取自它 `steps:` 列表里写出的量名；每一步都用量名来写（`tests/definitions/check_keywords.py` 检查查询代码调用的每个量都写到了）。
- 每个查询和量都有 `keywords`、`question` 和 `not_for`（`tests/definitions/check_keywords.py`）。
