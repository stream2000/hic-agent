---
title: "为轻量集写一个量（measure）"
status: current
source: "assets/sets/light/AUTHORING.md (git blob ecb127e6ef02)"
---

> 中文镜像，以英文原文 `assets/sets/light/AUTHORING.md` 为准（git blob 4c9119ba3673，2026-11-29 翻译）。原文改了，这份同一个提交跟着改；`python3 scripts/docs/zh_status.py` 列出过期的镜像。

# 为轻量集写一个量（measure）

一个量由一份 YAML 定义（`measures/<name>.yaml`）和一个配方（recipe，`recipes/<file>.py`）组成。配方在一个登记的镜像（`images.yaml`）里运行，由 hicrun 调用（`hic measure` / `hicrun.measure`）。没有计划或编译步骤。验证过的查询（verified query，`queries/<name>.yaml` + `.py`）用普通 Python 把量组合起来。

量为什么长成现在这样（设计规则、每条规则服务的目标、它们换来了多少可测的收益、还有什么没解决），在 `assets/sets/light/MEASURE-DESIGN.md` 里说明。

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
  - 描述以 `named files` 开头的输入（例如每个样本都用的信号轨道或 BED 注释），在每个作业里都得到按原样给出的字典 `{name: path}`；给每样本的量的任何其他字典，是每个样本标签一个文件。描述里写了 `optional` 的输入可以省略。
- `facts`：读者要信任这些数字必须知道的事，例如被丢弃的区域、权重、坐标轴的选择或工具版本。`notes`：同样这些事实的短句。它们出现在这次调用的运行日志条目的 “Facts” 下（只有数字和样本名不同时，跨样本合并），也出现在量的结果卡（card）的 “Facts to read” 下。
- 表写成带表头的 TSV。每样本的汇总表只有一行，它的列列在 `summary.columns` 下。hicrun 把这些列合并进 `values.tsv`（每个样本一行），供 `compare` 使用。
- 表和说明里不放结论性的词（不写 “significant”“changed”“stronger”）。比较属于 `hicrun.compare`：它在独立单位上做检验，使用登记里的分层和配对，并给出每个 p 及其下限（floor）。量给出每个样本的值；当定义是一个分组量时，给出每组的值。
- 出错时要明确报错。如果某一步给不出正确的数字，就带着原因和怎么才能修好抛出错误。绝不悄悄返回不完整的结果。工具用不了的区域（例如没有 GC 的臂）要跳过，并列在 facts 里。
- 共用的辅助函数：`_hic.py` 和 `_stats.py` 归协调者（coordinator）所有。一个族（family）的辅助函数放进 `_<family>.py`。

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
problems: [{kind: validity, when: <汇总列的条件>, object: <regions、samples……>, count: <col>, facts: [<汇总列>], means: <文字>, action: <登记过的参数值、列或调用>}]
user_says: [<用户会用的说法>]
per: sample | group
recipe: <file>.py
image: custardpy-3.6.1            # images.yaml 的一个键
inputs: {map: ..., <other>: ...}
references: [gc, arms]            # 配方读取的基因组装配（assembly）表（可选）
outputs: {<table>: {file: ..., columns: {...}}}
summary: {table: <table>, columns: [...]}   # 合并进 values.tsv 的每样本数值（或 null）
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
limits: [<这个数字不测什么、已知的偏差>]
depth_sensitive:                  # 可选：数字随测序深度变化（计数或已检出特征的集合）
  draws: 1                        # 被比较的深度不同时，默认做等深度抽样（0 = 仅在被要求时）
  source: <为什么：工具文档、方法论文，或旧库的默认值>
  why_off: <draws 为 0 时：为什么默认用全深度>
p_counts: {<p or q column>: <它数的是什么：单位、bin、基因、区域、环形移位>}   # 当数的不是单位时
depth_line: false                 # 可选：不加 Depth 行（map_depth、map_draw 本身）
inputs_at: {<input>: {<input param>: <own param>}}   # 可选：这个量自己持有某个给定结果的那项设置；{param: <own>, grid: resolution} 取整到输入的 bin 网格
sources: [<papers and tools>]
migrated_from: {file: sets/core/measures/<old>.yaml, tag: compile-final-20261126, changes: [<相对旧默认值或旧逻辑的每一处改动，附理由>]}
golden: [<reference directory>]   # 这个量所对照检查的、直接用标准工具的运行
methods: [<method note>]          # 可选：这个量所采用的跨量决定（methods/）
```

参数在调用者读到它们的地方解释：`hic describe` 先打印问题层级（question-level）的参数，每个都带它的来源和它接受的每个值的文字。在每个量里含义都相同的名字（`chroms`、`weight`、`resolution`、`view` 等）在 `parameters.yaml` 里解释一次；量自己没有文字的地方，describe 就用那段文字，所以只在含义不同的地方才写自己的。声明参数接受的值（`choices`，或 `alternatives` 的键；`{NONE: }` 采用共用文字），并为每个值写一句话，说明何时使用它，以及选错了会对数字造成什么影响。从一个错误默认值里学到的教训，写进这句话；对一份数据对、对另一份数据错的默认值是决策点（见下面 Decisions），不是一句话；`migrated_from` 保留它的历史。`checks/check_param_guidance.py` 会让没有 level 的参数、以及没有文字的已声明值检查失败。

`golden` 的条目是相对于实验室金标准参考（golden-reference）根目录的路径（例如 `graduation/core-set/C/references/<name>` 或 `post-release/decompile-plan/migration/golden/<measure>`）。这个根目录在实验室一侧：实验室的运行仓库（runs repository）记录它在哪里，实验室 shell 里 `HICAGENT_GOLDEN` 指向它。hicrun 不读 `golden`；它是告诉维护者参考运行在哪里。不要在量里写任何实验室的绝对路径。

运行时的约定（属于 hicrun，不属于配方）：
- `resolution` 的默认值可以是 `finest`（共有的最细层，`finest.min`）、`coarsest`，或带 `nearest: {target: <bp>}` 的 `nearest`（最接近目标的共有层）；运行日志条目会说明它解析成了什么。
- 每个读取接触图的量，都会在它的运行日志条目的状态里得到深度比，在量的结果卡上得到一行 `Depth`（map_depth：总接触数和 cis 接触数、图分辨率、深度比），并在 values.tsv 里得到 `cis_contacts`；不要为此在配方里数接触。
- 带 `draws: 1` 的 `depth_sensitive` 会让 hicrun 在被比较的深度不同时，在抽到最低 cis 接触数的图（map_draw）上重做这个量，并在汇总列旁边加上 `<column>_equal_depth`。想在一个作业里用同样抽样的配方，可以调用 `_maps.equal_depth_maps`。
- `inputs_at` 让 hicrun 重做某个设置与量自己的设置不同的给定结果（例如另一个窗口的绝缘（insulation）轨道），作为同一个量的同样的作业，所以它们会被缓存和共享；运行日志条目会说明重做了什么、怎么在给定的设置下比较。配方仍然检查以路径给出的表。
- 单位（Units）：分组输入为每个样本带 `unit` 和 `unit_basis`；没有登记单位时，每个文库是一个单位，`unit_basis` 会这样说明。在单位上做检验的配方，把 `p_counts`（n 数的是什么）写在它的 p 旁边。
- 数 bin、基因、区域或移位的 p 或 q，要在 `p_counts` 里声明；运行日志条目会把它打印出来。一次调用只给得出这种 p 时（两个条件之间只有一次比较，比如按基因的变化），把它列成一个并排读数，它的 `answers` 写明比的是什么、它不是条件之间的检验；调用结果就在那里印出它，不再每次调用都报一条设计问题。
- 区间：读数的区间写成 `<column>_low/_high`、`<column>_block_low/_high` 或 `<column>_ci_low/_high`（或用列名首字母：`median_difference` 写 `md_block_low`）；每行一个值的表，写 `block_low/high`、`ci_low/high` 或 `pair_min/max`（带 `n_pairs`）。运行时把主读数和它的区间一起印出，先取块区间，只在区间不含 0 时才把一个分叉的正负号算作方向（`perm_low/high` 这种零分布范围不是区间；不足三个文库对的范围、或某一边不足三个值，都不算散布）。查询在两种选择下互相比的计数要有同类的写明的检验（compartment_comparison：A->B 对 B->A 换区数的两侧二项检验）。

## 决策

量里的有些选择会改变结论。按它们怎么定下来写（[MEASURE-DESIGN.md](MEASURE-DESIGN.zh.md) 3.15 说明为什么）：

- **文献定得下的**：和每个参数一样，写默认值和它的 `source`。只有当这个参数取错值在记录过的分析里改变过结论时，才加 `decision:`（一两句：为什么是这个值，另一个值对数字有什么影响，什么时候换）。`hic describe` 把这些一起印成这个量的关键决定；调用结果列出用了什么值。
- **数据按已发表的规则定的**：`default: auto` 加一个 `auto:` 块：规则 `rule`、出处 `source`、它读的输入（`needs`：这个量的数据输入或参照，不能是比较结果或条件）、缺了某个输入时退回的值 `fallback` 和这意味着什么（`fallback_means`），以及范围 `scope`（逐区域、逐样本）。配方执行规则，把选了什么写成事实：`facts.choices.<parameter> = {value: auto, rule, chosen: {<value>: <count>}, of: <对象个数>, unit: <对象是什么>, fallback: true|false, reason: <为什么退回，每张图同一句>, table: <列出每个对象的文件>}`。运行时把它印出来，并把退回变成一条有效性问题。
- **定不下的**：两种都站得住、正负号可能不同的读数并排给出，配方能写两种时出自同一个作业。`readings:` 点出主读数（领域通常的读法，带出处）和其余的读数，每个写它回答什么问题。是同一件事另一种读法的并排读数叫分叉：写出它差在哪个选择（`differs_by`）；它是某个并排读数而不是主读数的分叉时，再写那个读数的列（`of: <column>`，例如合并的外部计数的近端和远端分段）。没有 `differs_by` 的并排读数测的是别的东西，从不比正负号。读数可以是一张表里部分行的一列（`where: {reading: vs_flanks}`，`'vs *'` 匹配前缀）；分叉和它的基准是同一张表同一列、只是 `where` 不同，或 `change: true` 时，运行时比较正负号；`compare` 对被比较读数的分叉用同一设计各比一次。它取代 `robust` 一行。查询按子问题声明（`readings_by_aspect: {<aspect>: {main, beside}}`，每个读数用 `step:` 点出存这张表的结果，`values` 是它的逐样本表，成对的列用 `also:`）；它的结果回答块先写主读数、后写并排的。`readings:` 本身是量的形状，运行时打印并校验它。
- **这次调用自己的计数上的条件**：`problems:`，`when` 写在汇总列上，加上对象 `object`、意味着什么 `means` 和可以怎么办 `action`；`action` 只能指向登记过的参数值、列或调用。`when` 里的阈值要有出处；没有出处就给计数（`> 0`）或不设条件，并在读数的 `answers` 里说明。种类 `kind` 是 `validity`、`left out`、`design` 或 `depends on choice`；最后一种点出数据让一个没有定论的选择变得要紧的地方（量保留文献的默认值），带上让 agent 自己判断的计数，`action` 指向其他取值。判断一个问题要看的事实（领先多少、漏掉多少）写进它的 `facts: [<汇总列>]`，和问题一起、带这次调用在问题成立的行上的值打印出来；它们不是读数，不放进 `readings:`，放进去会被当成答案、当成分叉。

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
user_says: [<应该在 hic find 里找到它的说法>]
sources: [<papers and tools>]
flag_report: {columns: [<summary columns>], says: <what they say>}   # 可选：作业的标记要求汇报的数
```

每个采用这份说明的量或查询声明 `methods: [<name>]`；它的资产定义页随后会打印一行，指出这份说明和该汇报的读法（一个作业对它发现了什么，即 `facts.method_flags`，成为一条 validity 问题；有 `flag_report` 时它的 `->` 让 agent 汇报这次调用的值里的那几列，所以要把它们留在量的 `summary` 里），`hic describe <name>` 会列出谁采用了它。`hic find` 通过名字、标题和用户说法（不含正文）找到一份说明，所以它不会在分析问题上挤掉量。一份说明要远不到一页；不放数据集名、问题编号或结论。

## 族（Families）

一个分析族（analysis family，`families.yaml`）是这个集合里的一类分析：它的标准子问题（`aspects`），按分析者规划它们的顺序排列，带有这种拆分的来源，以及两三行的 `guide`。`hic find` 会附上它多数结果所属的族的表（其他的只列名字），所以即使问题里没有一个词匹配，回答同一分析另一部分的资产也会被列出；`hic catalog [family]` 全部打印出来。这张表由资产自己的字段构建，所以一个新的量通过写下它们来加入一个族：

```yaml
family: <family>                    # families.yaml 的一个键
aspect: <aspect>                    # 它回答的子问题（查询：它运行的各个 aspect 的列表）
also_in: <family>/<aspect>          # 可选，最多一个：也列在第二个族的表里
question: <one sentence>            # 它回答的科学问题，以及它与邻近资产有何不同
not_for: <one sentence>             # 它不回答什么，以及哪个资产回答
```

- `question` 用这个领域的说法指出问题，并与同一个或相邻子问题下的资产作对比；不写软件包名、输入格式或实现（它们留在 `says` 里）。`answers` 是查询的示例问题列表，不是这个字段。
- `not_for` 指出读者可能从它那里期待的最接近的东西，以及做那件事的资产。
- 同一个 aspect 下的资产是该子问题的替代项；不同的 aspect 互相补充。只有当有资产回答某个 aspect 时，才把它加进 `families.yaml`。
- 每一行最多 220 个字符，find 给一个族的子问题文字的页面最多 12,000 个字符（`checks/check_families.py`）：find 在每次命中时都完整打印这两行，整页必须能放进 agent 的客户端对一次调用所显示的内容里。
- 这个集合的每个查询和量都要归位。新加一个时给它这些字段；先扩展一个族（新增一个 aspect）再考虑新增族，只有在没有任何族涵盖这类分析、并且有不止一个资产时才新增族。没有这些字段的资产保留它旧的 find 行，并列在 `hic catalog` 末尾。

## 迁移一个旧的量

遵循 `decompile-plan/migration/MIGRATION.md`：
1. 读旧逻辑：标签 `compile-final-20261126` 处的旧量、它的片段（fragment）和它的算子（operator）。
2. 读历史：金标准回放（golden-replay）那一行、参考目录、`eval-archive/measures/<name>.md`，以及改过这个量的那些决定。
3. 定下能定的。旧默认值是起点。只有数据或出处能定的地方才留默认值；改了会动别的查询结论的地方，改为暴露（`decision:`、`problems:`、`readings:`）。要改，需要一个出处、该默认值自己的来源所指出的错误，或它会误导的证据。
4. 实现这个量。
5. 对照金标准参考检查它。要在金标准输入上运行它，写一份 `migration/golden/<measure>/registry.yaml` 登记，布局与覆盖波（coverage-wave）的登记相同。把结果记录在 `migration/MIGRATION-<family>.tsv` 里。
