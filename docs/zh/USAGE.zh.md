---
title: "验证过的 Hi-C 分析：`hic` 与 `import hicrun`"
status: current
source: "src/hicrun/USAGE.md (git blob b544c875205d)"
---

> 中文镜像，以英文原文 `src/hicrun/USAGE.md` 为准（git blob b544c875205d，2026-12-12 翻译）。原文改了，这份同一个提交跟着改；`python3 scripts/docs/zh_status.py` 列出过期的镜像。

# 验证过的 Hi-C 分析：`hic` 与 `import hicrun`

这个库提供经过验证的 Hi-C 分析，底层调用登记的容器镜像中的标准工具。做同类分析前，优先用它们：

- **查询（Query）**：端到端回答一类问题的量与比较的固定组合（如比较 A/B 区室）。
- **量（Measure）**：一个明确定义的指标，在登记镜像中计算，附有默认值、来源与局限说明。
- **比较（Compare）**：按数据集登记的实验设计做条件间检验（同一生物学单位内的文库先取平均，按队列/批次分层，登记配对按块置换，附带 `p_floor`）。每侧两个单位起给出精确 p（2 对 2：双侧最小 p 为 1/3）；某一侧只有一个单位（或一对登记配对）时不给 p，改为给出每个单位的值相对参照范围的位置。分层决定哪一行是主行：一对配对只有两个文库落在同一批次时才算控制了批次；两侧共有一个批次、另有单位在它之外时，批次内的检验是主行，全部单位的检验列在旁边（`batch not controlled`，和主行一样给出它的各单位相对参照范围的位置；各单位在那一行上的位置不同时，主行会写出来（`against the reference units of the row below (…): … inside it`）：说某个条件落在参照之外前，两行都要读）；两侧没有共有批次时，没有主行，并有一个设计问题说明。p 只从主行读。一个对比在两组单位上读时，它的 beside 和 across 行以所读的单位开头（`stratum B2, n 3/2 units: …`）。无需在它旁边自己重算检验。技术重复可用 `units='pooled'` 或 `units=<field>`；Python 中对按染色体分行的表可用 `pair_by='chrom'`（或 `('chrom1', 'chrom2')`，可选 `weight=<col>`）。

## 工作流

1. **调用前先找并查看资产**：
   - `hic list [keyword]` — 列出所有查询、量与方法说明。
   - `hic describe <name> ...` — 选资产（每个回答什么、不回答什么；查询包含哪些步骤）。已有验证查询覆盖所需部分时优先用查询。
   - 写调用前，一次运行 `hic describe --detail a b c`，最重要的名字放在最前面。各定义页共用约 6,000 token 的额度。若还有剩余页，输出会给出页数。把它打印的那一条续读命令放到下一次单独的 shell 调用里执行。并行运行多条详情命令可能超出客户端单次回复的上限。读参数、来源、决策、局限和输出表。`as on <page> above` 指向前面已印过的文字。
   - `hic describe --api` — `import hicrun` 的调用约定：函数签名、各参数能取的值、数据集、样本和结果的字段与方法，从代码生成。每个输入的 Python 形式在 `--detail` 的 Inputs 下；参数错误会给出这些形式和一个能用的调用。
2. **用数字前先读这次调用的页面（`RESULT.md`）**。每次调用（量、`compare`、查询）都在自己的文件夹里写 `RESULT.md`，结束时印在 stdout，并在 `$HICRUN_WORK/RUNLOG.md` 追加一行。整页读完，不要用 `head`、`tail` 或 `grep` 截着读：问题、选择和读数分散在整页里。页面依次有四节：
   - **标题和状态**：`ok`、`<g> problem(s)`（调用有未决分岔时加 `, <f> open fork(s)`，数据选定了一种读法时加 `, <s> settled`）或 `failed`。运行日志那一行给出同样的状态，并点名每个问题和每个未决分岔。
   - **Problems**：只放门（gate），每个属于一种硬类别（作业失败、被排除、平衡、分辨率、深度、有效性、设计）。门表示某个读数不能照原样读，或者需要你采取行动：每个门写出这次调用发现了什么（带数字）、意味着什么（整句），以及 `->` 可以做什么（一个登记过的参数值、列或调用）。照它去做，或者把它连同数字带进回答。有两种设计门只由登记的设计产生：`one unit a condition`（调用含两个及以上条件、其中有的条件只有一个单位：它们之间的差别是这几张图之间的差别，还不是条件之间的差别；每页一个门）；以及比较的两侧没有共有批次时的 `<batch> and condition`（各行只作描述；在同时含两个条件的批次内比较，或者说明这个差别是条件和批次合在一起的）。
   - **Choices**：一行。你改过的参数（`(yours)`），标为决策点、停在默认值的参数（`(default, a decision)`：`hic describe <name> --detail` 写了为什么取这个值、另一个值会怎样、什么时候该改），`auto` 选出的值和运行时的选择。依据这次调用的某个事实定下的决策，把这个事实写在方括号里（`depth_draws=0 [maps differ in depth: depth ratio 12.7, …] (default, a decision)`）。这次调用的数据让某个默认值成了问题时，它排在你改过的参数之后，标 `(default, the data decide)`，方括号里写事实和该补跑的调用：`depth_draws=0 [maps differ in depth: 3.8× (median cis contacts of UT and IAA); rerun with depth_draws=1 to read at equal depth] (default, the data decide)`。在把结论建立在这个读数上之前，先跑那个调用。任何参数都可以改，但要说明理由。
   - **Result**：先是一行可选的设计行（比较时：每个条件的单位数、分层、配对，以及每个对比中两侧各落在哪里、主检验剔除了哪些单位、主检验读的是什么），然后每节一张表：`reading | value | basis or range`。第三列写这个值依据什么（一个区间以及它跨的是什么，例如 `within one map`；一个检验和它的 p；一个份额背后的计数），或者指向下面的分岔。区间的一端落在中性值上（0；比值为 1；二选一的份额为 0.5），或离中性值不到区间宽度的几个百分点，就当作压在中性值上：照实说压线，不要说它排除了或包含了中性值（块的另一次抽样可能让那一端越过去）。库不判断方向，只印出配方算出的数。资产声明了一个值要对着哪个数读（同一条件各图之间的同一读数、什么都没变时的本底）时，这个数印在值自己的那句里：`0.41 vs WT among themselves 0.38`。每一行的名字用资产作者的话说明它读的是什么：`<reading> (main: <它回答什么>)`、`<reading> (<它回答什么>)` 或 `<reading> (differs by <choice>)`。比较页的 `not compared` 一节列出量的哪些读数 compare 没有跑，以及它们各回答什么。读数以四种方式出现：
     - **并排**：同一节里的两行，就同一件事回答不同的问题；每行的名字说明是哪个问题（`<reading> (differs by <choice>)`）。两行都要读；报问题所问的那一行，或两行都报。比较中，主检验旁边的行（不控制批次的全部单位、全部配对）也属于这一种。
     - 第三列里的 **`opposite sign to <reading>`**：一条事实，不是判定，也不是分岔。这一行与它作为另一种读法所对应的那个读数符号相反（多行时：`in k of N rows: <rows> (sign_differs.tsv)`）。这个差别要不要紧，由你根据两行的值和它们的依据来判断。
     - 某节下面的 **`settled: <by>: <chosen>. <why>`**：它点名的读数（第三列写 `settled below`）是读同一件事的几种方式，这次调用的数据选定了其中一种，理由连同数字写在后面。它在标题里和门一样醒目地计数：读选中的那一种；如果读另一种，要说明理由。
     - **`F<k> open: <by>: "<reading>" <conclusion>, ...`** 和 `choose by: ...` 标出声明为同一问题的几种读法得出了不同结论。沿分岔引用找到选择依据，给出问题所问的读数及理由，或并列报告两种读数的数值。查询、量的结果页和 `compare` 都会开分叉；量和比较在两种读数共有的某一行上方向不同（区间跨过中性值是一种状态，落在任一侧的变化是另一种）或给各行排序不同时开分叉。两者一致时合成一句，各带各的数。
   - **More**：一行列出各文件：`REPORT.md`（每一行的全文：每个门的完整含义和来源步骤，每一行的注释；查询的步骤和表），`values.tsv`、`sign_differs.tsv`、`steps.tsv`、`CARD.md`。表的列见 `hic describe <name> --detail`（或表头）。
   - 写最终回答前，通读一遍 `$HICRUN_WORK/RUNLOG.md`（旁边的 `PROBLEMS.md` 汇总了本次运行的问题、你的结论所依赖的决策和未决分岔，跨调用各列一次）：凡是触及某条结论的问题或未决分岔，都要连同数字带进回答。几次调用报同一个问题、各有各的数字时，每次调用各留一行（数字和结果文件），它们共有的含义只在后面写一次，放在缩进的 `For each:` 行里。
3. **从表格取数**：
   - `values.tsv`（`result.values()`）：每个样本一行。
   - `comparison.tsv` 每行是按登记设计做的一项检验，记录 `n`、`p_counts`、效应、`p` 和 `p_floor`。`primary` 标记每个键和对比的主检验。BH 将所比读数在所有选中键和对比上的有限主 p 值合为一族。筛选会改变这一族。
   - 登记给条件排了序时（数据集记录里的 `series: {time: <field>}`，比较三个或更多条件，每个条件在该字段上只有一个数值），还多一节 `order`：沿这个顺序的趋势（按单位的 Jonckheere-Terpstra：每个单位都在两个以上水平上读过时在单位内，否则每个单位都只在一个分层里时在分层内，否则在全部单位上；tau、双侧 p、单侧上升和下降 p 及其下限），以及相邻水平之间的每一步，在全部单位上和按分层给出，并指出最大的一步。趋势不是对比，不进 BH 族；每一步的检验就是以前一水平为参照的那个对比。两者都在 `order.tsv`（`result.order`）里。
   - 量自带表格里的 `p` 数的可能是 bin、基因或区域，而非生物学单位（见 `hic describe <name> --detail`）。表格本身不含结论词。

## 命令

```bash
hic list [keyword]                      # 所有查询、量与方法说明（关键词：compartment、TAD、loop 等）
hic describe <name> ...                 # 选资产：回答什么 / 不回答什么
hic describe --detail a b c             # 一次调用，最重要的名字放最前。单独执行打印出的续读命令。
hic datasets                            # 已登记的数据集
hic samples <dataset> [--depth] [--detail]   # 条件、单位、队列、配对、分辨率、特征文件（--detail：每个文件的路径）、备注
hic query <name> <dataset> reference='<cond>' condition='<cond>' [key=value ...]
hic measure <name> <dataset> --samples a,b [key=value ...]   # 读另一次调用的表的输入（loops=、objects= 等）接受一个文件或那次调用：它的文件夹、运行日志编号或调用 id
hic compare <table.tsv|measure call> <dataset> --value <col> --reference '<cond>' [--units registry|pooled|samples|<field>]   # 给一次量的调用（文件夹、运行日志编号或调用编号），也会给出旁边的读数，和结果对象一样
hic register <name> <file|folder|URL> ... [--condition <sample>=<label>] [--replicate <sample>=<N>] [--assembly <build>]   # 把用户自己的接触图登记成数据集
hic wait [<call id>|<number> ...] [--max 9m]   # 在后台跑的调用：有调用往前走时印一行，最后给出它的 RESULT.md
hic history [--all]                     # 你的会话及其调用（不在会话里，或加 --all：所有会话和调用），本地时间；hic problems 也接受 --all
hic session start "<question>" | ask "<follow-up>" | answer [--file F]   # 在你自己的对话里：把问题、调用和你的答案记成一个会话
hic ledger [kind] [--json]              # 本工作目录已计算的全部记录（接管道时输出 JSON 行）
hic methods [<session>|<number>] [--bib]   # 从那次运行的记账起草方法段落
hic python <script> [args]              # 运行你自己的、`import hicrun` 的脚本（hic 自己的 Python：不一定有 numpy 或 pandas）
hic doctor                              # 哪些已就绪；缺的每一项给出修好它的命令
                                        # 安装或 hic 出错、它自己的消息没说清时：hic doctor 指出的文件夹里 docs/faq.md#troubleshooting
hic clean [--dry-run]                   # 腾盘：只删 hic 自己取来、能再取的东西
```

- **深度**。Rao 图谱分辨率问题只针对逐 bin 的特征。汇总量（P(s)、区室、鞍形图、叠加图）在 `depth.tsv` 和卡片里保留 `cis_contacts` 和 `map_resolution_bp`。未抽样的 `loop_strength`、`site_pair_contacts`、`loop_anchor_pair_contacts` 和 `site_stripe_profile` 把最浅和最深的图、cis 数及其比值作为读数印出，不设倍数阈值。叫环后的强度页在 Choices 里解释为何固定位置默认用全深度（深度本身未必改变平均 O/E，浅图噪声更大）。加 `depth_draws=1` 检查敏感性。
- **环集合**。dots 默认的 10、25 kb 缺层时，`loop_calls` 和 `reference_loops` 在 4–28 kb 内选最近的共用层。Choices 给出替换后的叫环集合。用 `dots_resolutions=[10000]` 时省去 `resolution` 或给 `10000`。把 `loop_strength` 结果交给 `compare` 或 `loop_recovery(values=...)`，可在并集旁读各自叫出的环（`by_set.tsv`）。即使所有图都参与了选择，也要看各自的选择份额。处理方向反转时，恢复比例留空并列出两个差值。分别读相对参照的原始水平和是否恢复过头（比例大于 1）。
- **比较**。Depth 在核内 trans 份额旁给全图总数和 cis 数。每个效应看各自的区间。变化区间含零时方向未定。要说在区间内一致，单位须可比，且每个估计值都落在对方区间内。所有量（包括 `decay_ratio`）在每层变化的绝对值都不超过参照极差时报 Validity 问题。`PROBLEMS.md` 统计所有层、部分层、无一层超过极差的对比数。`pair_by` 要求每个样本和配对键组合只有一行。
- **区室**。要指定布局，在参照样本上做 `compartment_baseline`，再以其结果为 `track=` 跨条件做 `compartment_strength`。全深度下并排看固定 E1 和自身 E1（`strength_own`）。登记过的时间序列用自身 E1 时可加出 `strength_pooled`。跑了配套作业时，卡片给出生成和读取的合计耗时。保留率分别以起始平均符号和起始所有样本同号的各类 bin 为分母，后者把混合结果计入未保留。看每条染色体的 r 范围和最低的一对。合并图的 TADCompare 份额描述合并图，用单位间比较看同条件范围。
- **共用工作目录**。不带参数的 `hic wait` 等本会话的调用，在会话外等独立调用。`hic methods` 取本会话已完成的调用，在会话外取最近完成的工作。`hic report` 和 `hic report last` 在范围内选已完成的会话。也可直接给调用或会话 ID。`(reused)` 表示另一条调用复用了结果路径。

- 用户点名、但还没登记的文件或文件夹（`.mcool`、`.cool`、`.hic`，每个一个样本，在本机或在公开网址上；文件夹给出它下面的接触图，每个样本一个：先 .mcool，再 .cool，再 .hic，并打印取了哪些）：`hic register` 把它们登记成一个数据集（组装版本从文件里读；网址会下载一次并记下，和 `--url` 记下本机文件的下载地址一样，导出时可以重新取），然后用它的名字。文件就在原处给：同名的文件（一个样本一个文件夹）按这些文件夹命名，形如 `<条件>_rep<N>` 的名字读出条件和重复号；`--replicates biological`（或 `technical`）只在用户或数据的记录说明了时才给，登记这些重复是什么，比较就按它数单位；用户说明的配对和批次（比如样本表）用 `--paired-control <sample>=<control>` 和 `--batch <sample>=<batch>` 登记。用户没说重复是生物学重复还是技术重复，或者文件里没写基因组版本时，先问用户，再比较条件。从流程的样本文件夹（CustardPy）登记时，它还记下图旁边已有的东西：流程质控（pairtools 统计，或 `.hic` 旁边 Juicer 的统计；`library_batches` 把它和从图里读到的组成并排打印），以及作为特征文件登记的已经做过的环调用（HiCCUPS、Mustache）、Fit-Hi-C 的显著接触（bin 对，不是环调用）和 Arrowhead 的接触结构域；还有流程自己的结果所在的文件夹（`Eigen/`、`InsulationScore/`、`TAD/`），没有量会读它们：要把实验室的结果和库的结果并排时，把它们当文件读。读到了什么它会打印出来；样本名看起来是更少几个条件的重复时（`Hap1-A`、`Hap1-B`；`Control_1`、`Control_3`），它把每个样本登记成各自的条件，并打印一行建议的 `hic register <name> --condition … --replicate …`：先和用户核对这样分组对不对，再运行；文件没记下基因组版本时，最后一行说明这一点，并给出补上它的命令（`hic register <name> --assembly <build>`），和接触图染色体长度矛盾的版本会被拒绝。用同一个名字再登记（同样的文件，或不给文件）只改给出的东西，并打印改了什么。
- 之后再回来：只打 `hic` 会说出上一次会话，`hic history` 列出所有会话，`hic ui` 在浏览器里显示每次调用和结果，`hic export <session> <folder>` 写出一个导出包，不用 agent 就能从记账重跑这次运行的作业并核对输出。`hic methods` 是草稿：要对着结果页核对。
- 分析有库内图的调用，结束时就画好这张图；它的结果页在 Figures 下写出文件名，`hic figure render <figure> <call>...` 用几次调用画一张图（几个位点并排）。把这些给用户看，只有它们表达不了的才自己画。这次会话的报告就是你的回答按问题排好、连着运行记录：每个回答按 `hic session answer --help` 说的写（结论在前，它依据的图，每个数标出来自哪次调用）；`hic ui` 里这次会话的页面显示它，`hic report <session> --public` 写出一份不带路径、可以发出去的副本，所以不用自己另做页面。

- 用 `hic figure render region_map 12 --param shape=triangle --file map.svg` 重画已有的图（默认 PNG，也支持 PDF）。要逐像素查看已保存的比值，用 `ratio_map`。`region_tracks` 图注会写明显示时的变换。带编号的各次等深度抽样都来自同一批数据。
- 区域图能用同一会话里同一数据集和所画样本已有的轨道。轨道后算时，重新运行 `hic figure render region_tracks 12`。显式给出的轨道调用对相应的量优先。报告保留已保存的图。鞍形图的 `max_samples` 限制所有分类方案合在一起的图数，同一张图只算一次。
- `hic query` 只接受其定义页列出的参数（`label=`、`units=`、`cores_per_job=` 属于 `hic measure`；`depth_draws=` 只在查询页列出时才能用）。
- `hic samples <dataset> --detail` 列出的登记文件需按路径传入。它的 `features` 列给出每个样本登记的特征文件个数（发表的环列表、结构域调用、峰），表下面的清单每类一行；`--detail` 给出每个样本的文件和路径，以及流程自己的结果的路径。这是别的运行的结果，没有量会自己去读它们；要用时把它交给接收这类文件的输入（`reference_loops calls={name: path}` 或 `domains=`、`loop_strength loops=`）。
- 登记里没有的条件名会被拒绝，报错列出每个条件和它的样本。
- 在宿主机上运行 `hic` 和 `import hicrun`，不要在 `apptainer exec` 里面：每个作业在它自己的镜像里启动，在容器内发起的调用会被拒绝并说明原因。`hic` 因为你自己的沙箱或权限失败时（只读文件系统、你的工具拒绝的命令），停下来告诉用户要给什么权限（`hic` 要在它运行的文件夹里写 `./hic`，并启动容器）；不要用别的办法重做这个分析。

## Python

```python
import hicrun as hic
ds = hic.dataset('<dataset>')
out = hic.query('compartment_comparison', ds, reference='...', condition='...')
e1 = out.results['e1']                  # 单步结果：.values()、.tables()、.folder
s = hic.measure('compartment_strength', ds, samples=[...], track=e1, n_groups=38)
hic.compare(s, ds, value='strength', reference='...')
```

- `out.results.items()` 遍历（步骤，结果），`s.jobs.items()` 遍历（标签，JobResult）。成功的比较读 `out.results['comparisons.<metric>']`，失败文字在 `out.step_errors` 的同名键下。可选文件可省略或传 `None`。
- **查询步骤与单步表格**：`out.results` 将步骤名映射到对应结果（用 `list(out.results)` 或 `steps.tsv` 查看步骤名）。任意量结果上：`.values()` 读取 `values.tsv`（`<col>_equal_depth` 保存等深汇总列）；`.tables('<name>')` 返回各作业的 `{label: Path}`；`.table('<name>', label='<sample>')` 返回单个 `Path`（按样本运行的量必须传 `label=`）；`.equal_depth` 列出各次等深抽样的 `MeasureResult`（每次抽样一个，未抽样则为空）。
- 结果对象属性：每种结果都有 `.status`、`.problems`（它的门，也叫 `.gates`）、`.choices`、`.text`（页面）、`.result_path` 和 `.folder`。量另有 `.readings`（声明的读数和这次调用的值）；查询另有 `.results`、`.readings`（页面上的行：`key`、`section`、`label`、`value`、`basis`、`conclusion`）和 `.forks`（页面上的分岔：`id` 为 `F1..` 或 `settled`，`by`，`readings`（它那些行的键），`choose_by`，`status`（`open` / `settled`），`chosen`，`why`）。
- **把 `hic.measure` 返回的结果对象直接传给 `hic.compare`**，不要自己从 `values.tsv` 重新拼表：只有结果对象才带旁侧读数和跨选项表，compare 会在同一设计上把它们一起比。比较自己拼的表（含 `pair_by='chrom'`）时，传 TSV 文件路径，不要传 Python 列表。把结果对象作为输入传给量时，量读的是 `--detail` 里那个输入那一行点名的表（例如 `halves=` 读 `compartment_split_half` 结果的 halves 表）。
- **按键比较**，例如 `hic.compare(result, ds, value='oe', reference='...', where={'class': '*:across_flanks', 'contact': 'cis'})`。筛选字段可用精确值、含 `*` 的区分大小写的通配模式，或由两者组成的列表。声明的键条件用于选行。对于声明在非键字段上的显示条件，任一参加比较的样本满足条件即可显示该键，并使用所有符合比较范围的样本。用精确的键值明确选到一个键时，即使显示条件不满足，也可读取。页面最多容纳 12 个行键 × 对比组合。超限时可执行错误中给出的缩小范围的调用，沿用原分析设计。多键结果的 `result.by_key` 以 `(列名, 值)` 对组成的元组为键，值是各键的 `CompareResult`。
- **配对变化**。`comparison.tsv` 的 JSON 字段 `stratum_effects` 和 `stratum_weights` 给各层变化和未归一化的权重。受限置换用 `r*c/(r+c)`，r、c 分别为参照和比较条件的单位数。完整配对每对算一次。`log2_ratio` 的分量是 log2 差的均值，另有秩的移动量。对应的有序相邻步用配对主估计，必要时反号。
- **染色体敏感性**逐一删去每条染色体及涉及它的染色体对，给出重算效应的范围。每侧仅一个单位、量声明的可加分块能复原完整读数和效应、且每次删减都有值时才显示。等深读数须只有一次能对齐的抽样。可把这项图内范围和效应并读。
- **登记的输入**：`--detail` 写明某个输入接受本组装版本的登记名（基因注释）时，不给就绑定到唯一的登记匹配，需要它的那个问题会写出用了哪一份；有多份时，那个问题列出它们并给出指定其中一份的调用（`genes=<name>`）。
- 定义里标明*按内容读取*的输入（如 `mask=`）接收其他调用写出的文件路径，并按文件内容计算缓存键。
- 字典只能用在 `--detail` 的 Python 形式给出了 `{name: table}`（命名文件）或 `{sample: path}`（按样本的量的输入）的地方；字典的每一项是一张表（一个样本的结果、一个组结果或一个路径）。

## 集合、对象与染色体

- **量自己做出来的输入**：`--detail` 写着某个输入由另一个量做出来时，不给这个输入，就用这次调用的参数把它做成那个量自己的缓存作业（Choices 和量卡片会点名）；做出来的输入的问题在这一页上整句印出。给了这个输入就照原样读，做它用的那几个参数就不再读。
- **把逐样本结果交给下一个量**：读全部图的组量（`loop_strength loops=`）在所有图上读同一个集合。多个样本的 `loop_calls` 结果传到那里会被拒绝：先把各样本的叫环合起来（`reference_loops calls=<那个结果>`），或者只给一个样本的。
- **环**：`loop_calls` 用 cooltools dots 在 10 和 25 kb 两层叫环，两层的结果照 HiCCUPS 合并自己各层的办法合在一起；在 CPU 上每层每张图约 3–4 分钟。Juicer HiCCUPS（`caller=hiccups`，cooler 上要配 `resolution=5000`）是实验室流程的叫环器，每张图约要一小时 GPU；如果图上的环比 dots 能叫的最短距离还短（几 kb 的环），dots 几乎叫不出环，页上的问题会让你给 `caller=hiccups` 并把 `hiccups_resolutions` 设到这张图的细层。环数只在同一个叫环器、同一组层之间比。`reference_loops` 做出所有样本都在上面读的那个集合：不给 `calls=` 时，它把每个条件的图合并后用 `loop_calls` 叫环（`pool=full_depth`，每个条件、每层一个缓存作业，所以换一个 `set=` 读的是同一批叫环）；`set=union`（默认，所有条件的叫环）、`reference` 或 `specific`（点名的条件里参照没有的叫环）。给了 `calls=`（一个 `loop_calls` 结果，或环列表组成的 `{name: BEDPE}`），就照原样读。集合只做一次，在两种深度上都照原样读。
- **选层**。按对数距离匹配默认 dots 层，同距取更细的，去重。1–2–5–10–20–50 kb 得 10 和 20 kb，1–32 kb 逐次翻倍得 8 和 16 kb，1–5–10–30 kb 只得 10 kb。没有合适的层时，报错列出共用层。
- **区间输入**。轨道和命名背景的染色体名要一致。可按原名或唯一别名（`1`/`chr1`、`MT`/`chrM`）匹配。名称有歧义或位点染色体只在部分轨道上有时会报错。基因表只覆盖部分染色体时，保留未匹配的边界行，按无命中计，并给各集合的数量。与基因表没有共用染色体时停止比较。
- **染色体**：环、边界和域的量默认读常染色体和 X（`chroms=all_nuclear`）。登记字段 `contig_base` 可把已分相的 contig 映射到组装染色体。范围按组装染色体确定，分部读数按 contig 名分开呈现登记的 X 拷贝。`chroms=autosomes` 选常染色体。对 `insulation_profile` 等分相剖面量，给一份参考坐标 BED。位点会在轨道中的匹配拷贝上读取。若 BED 已使用轨道里存在的 contig 名，就直接在该 contig 上读。
- **分半**：`map_halves` 把两半标成 `<sample>_half1@<split>` 和 `<sample>_half2@<split>`（split 标明是哪一次抽样），下游直接把这两个标签当样本名用。在一半上做的选择，对同一次分半的另一半算作另一张图。
- **把两次调用的对象接在一起**（域角上的环、环锚点上的位点）：只在每个输入的调用都读过的染色体上读，第三列写出丢掉了什么（`chroms_left_out: ...`，点名哪次调用没读那些染色体）。按路径给的表算作覆盖所有染色体：要取交集，就把调用的结果对象传进来。
- **固定域**。`boundary_comparison` 在重新叫出的域数和大小旁给 domains 一节。看报告里各距离带的权重和图数。带的方向对照逐图描述性差值，设计效应比较单位。
- **分组对比**（`feature_association`：变化最大的对象对变化最小的对象）：在比值比旁边给出按对象起始值分层后的同一个比值，以及有几层两组都有对象：两者不同时，说明两组的起始值不一样。

## 接触衰减和沿基因组的位置

- **染色体分部**：`decay_slope` 和 `decay_ratio` 在主读数旁给常染色体（`rows part=autosomes`），X 或 Z 是各自的读数；`insulation_profile` 在 `center` 旁给常染色体一行。其余分部和计数在 `parts.tsv`。短到放不下拟合区间的分部，格子留空，原因写在 `parts.tsv`。
- **P(s)**：`decay_curve` 的曲线和斜率读每个有效像素的 balanced 接触；曲线后段的极大（`ps_max_bp`，有丝分裂的第二对角线）读每个可能配对的 raw 计数，带它相对局部散布的突出程度（散布为零时页面写比值算不出）。`decay_slope` 给每个尺度（`slope_1` 0.1-1 Mb、`slope_2` 1-10 Mb、`slope_long`），旁边是 `cis_far_over_trans_*`；`slope_by_range.tsv` 按每个十倍和半个十倍区间读。`decay_ratio` 给两个距离带的 raw cis 份额，以及从 `quantiles_from_bp` 起算的距离分位。
- `decay_ratio` 的 `chroms_bins.tsv` 除以全部可能像素数，合并的 `bins.tsv` 除以有效像素数。`values.tsv` 里 `ps_max_bp` 和 `ps_max_counts` 一起看（请求 raw 时取 raw，否则取 balanced），各 `summary.tsv` 保留明确标为 raw 的列。`cis_far_over_trans_*` 接近 1 时，拟合的最后一个 cis bin 接近合并的 trans 均值。显式给出的合并拟合范围可超过尾部，分部拟合会截到上限。比较 X/Z 与常染色体的覆盖时，斜率看 `cis_per_mb_after_diag_filter_vs_autosomes`，比值看 `cis_per_mb_all_diags_vs_autosomes`。
- **DLR 和 ICF**：`distal_local_ratio` 照 HOMER 计数，默认覆盖归一（`counting=raw` 或 `weight=NONE` 即 HOMER 的 `-raw`），旁边是去掉近对角带的读数（`*_without_near`）。默认不居中（`center=genome_median` 减去每张图的全基因组中位数）。
- **OCI**：`open_chromatin_index` 按读对的两端计数，沿探针按 SeqMonk 的闭区间窗口平滑；主读数是合并的 `distal_percent`，逐 bin 中位数在旁。
- **条纹窗口**。改变 `near_flank` 后，`site_stripe_profile` 的 `bands.tsv` 也会给 `default_near_100kb`（从一个 bin 到含 100 kb）的两个方向振幅和这行自己的完整窗口数 `n_windows`。
- **位点处的剖面**：`site_track_profile` 给了 `reference_condition=` 时，每个位点集的变化既对着位点自己的侧翼读（`vs_flanks`，主读数），也对着沿每条染色体平移后的同一批位点读（`vs_permuted`，带 `p_perm`）；两者回答不同的问题，方向不同时开分叉，一致时合成一句。原样轨道上位点处的变化（`center`）在旁；平移的均值和零分布范围（`perm_mean`、`perm_low`、`perm_high`）在 `contrast.tsv`。`contrast_by_flank.tsv` 在侧翼宽度及其一半、四分之一、八分之一处读侧翼比较，主读数那一行写明每行的方向是否在每个宽度上都成立。每个侧翼比较都要带上侧翼宽度。

## 核内组织

- **cis 与 trans**。 `cis_trans_probability` 用存储信号计算 `T/(C+T)`，cis 包含原样存储的主对角。 `T/C_long` 和短程 cis 份额以 bin 起点间距 20 kb 为界，只在 bin 不粗于 20 kb 时给出，并报告网格上的实际切点。cis 曲线以同一网格的非对角 bin 对面积为分母，计入末端不足一格的 bin。跨图比较末个可测 cis 距离带与合并 trans 概率时，应选相同距离带。`chromosomes.tsv` 给出各染色体所涉及接触的份额、端点覆盖 `ends_share`、极值 trans 伙伴、首次穿越、末带比及缺值原因。读性染色体行时，一并看页面对平衡如何改变低覆盖染色体 cis/trans 比的说明。
- `length_rho` 是同一张图内常染色体长度与 T/(C+T) 的 Spearman 相关，`length_rho_n` 是可用常染色体数。
- **整条染色体对**。 `chromosome_pair_enrichment` 默认用拟独立模型拟合染色体 trans 边际。先读组和排序，再读逐对的图内区间。若组边界的支持随块长而变，页面给半、主、倍三档事实。最大落差在检查的块长下均获支持时，才划出相应边界。整对 O/E 可筛出值得检查断点的候选对。
- **区间类**。 `interval_class_contacts` 并列给出相对类外接触的富集及相对图期望的类内 O/E。可按离染色体端点的距离、离指定着丝粒的距离，或调用者固定的 `strata={name: BED}`（如区室类别）匹配。每个匹配读数连同有支持的类内像素份额一起读。跨图比较时，用同层 `common_mask` 的 `masked_bins.tsv` 作 `mask=`。主读数及其诊断使用共用像素，`enrichment_own_pixels` 和 `within_oe_own_pixels` 给出各图像素的读数。`by_chromosome.tsv` 按块给出类内、类外各自的 O/E 和与像素数。各染色体对的类对读数在总会写出的 `class_pairs_by_chromosome.tsv`。稀疏且被遮盖的地标可用 `region_pair_contacts(flanked=...)` 读核心及扩窗。
- **区域端点**。 `region_contact_counts(classes={name: BED})` 合并每一类选中的 bin。`trans_by_region.tsv` 给出 trans 端点占所有端点的份额、相对网格长程切点以上 cis 端点的比值，以及每 Mb 的 trans 端点数。区域每 Mb 的总端点覆盖与全图所有 bin 的覆盖并读。
- **指定窗口对**。跨图比较 `region_pair_contacts` 时传入同层的共用遮盖。用相同窗口、归一化和像素支持比较 `classes.tsv` 中相同的 `class, contact` 键。O/E 以 cis 距离或 trans 染色体对为期望。按几何机会计算，cis 框占其对角线机会至少一半时，改读其他染色体的同距背景，并检查缺值原因。四项读数分别回答不同问题，依次是 O/E、相对同尺度四角的 O/E、该范围内的每百万接触份额，以及可用时相对侧翼方块的跨侧强度。`observed_per_million_readable` 与 `expected_per_million` 给 O/E 可读对的份额，`oe_own_pixels` 给各图自身像素的 O/E。
- **锚点伙伴**。 `anchor_set_partners` 比较锚点外窗口时默认 `mask='common'`，也报告各图自身像素上的区段。

## 深度、缓存与运行

- **抽样**。深度不同，深度敏感的特征调用自动抽样（主读数 `<col>_equal_depth`，全深度在旁）。`depth_draws=0` 关闭抽样。其他量按需抽样，放在全深度旁。有校准的检查在 Choices 写出抽样理由。文件保持固定。`CARD.md` 列出每次抽样重算的结果输入。重新检出时对象可能变，各读各次表里的计数。三个及以上条件等深时，`depth_targets.tsv` 给出 `condition_a`、`condition_b`、`group_target_cis`、`pair_target_cis`、`pair_chromosomes` 和 `samples`。只比一对时，把该行样本传给 `--samples`（Python 用 `samples=` 列表），按需在子集重算从图生成的输入。
- **区室查询**。`compartment_comparison` 和 `compartment_segregation` 设 `depth_draws=1` 时，按参照和主比较条件逐条染色体的最低 cis 数，为自身 E1 和留出强度加等深行。`strength_heldout_equal_depth` 与 `strength_heldout` 并排读。页面也给全部图的目标。其他条件仍各以全深度对照参照。`class_set` 排列适用的布局并选择距离带。
- **区段变化**。`compartment_segment_change` 每种加权先给原始 E1（保留 cooltools 振幅），再给单位均方根（只看形状）。效应和图间差值支持相反方向时第二行标出。每侧一张图时只有一个差值。`e1_scale=raw` 或 `unit_rms` 选择用哪种尺度与接触偏好、其他切法和加权相比较。两行位置不动。
- 比较的 **Depth** 节给全图总数和 cis 数，在可用时给各图的 `T/(C+T)`，读全部核内染色体的存储信号，计入短程 cis。有分相同源接触计数时，该份额只用普通 trans 与 cis。需要长程 cis 分母时读 `cis_trans_probability`。分相图的深度记录用 `homolog_contacts` 给出登记拷贝之间存储的接触数。为零时查图的构建说明。
- **核数与耗时**：单次调用默认并行用满它的核数（默认：本进程能用的核；`cores_per_job=` 覆盖单作业核数）。同时启动多个调用时不会共享该上限：并发跑几个调用时，按各自的工作量分核，而不是平分（`cores=<n>` 是调用里的一个词，和参数一样；在 Python 里是 `hic.query` 或 `hic.measure` 的 `cores=`）。几秒就跑完的调用（在表上跑一个作业，比如 `pseudobulk_expression` 或 `hic compare`）给 `cores=1`；剩下的核给旁边的查询或长时间的量，它在短调用结束后仍守着这个上限；只有每个都要跑很多分钟的调用之间才平分（`cores=<cores/k>`）。一次调用的作业开始时，会在 stderr 上印一行：调用编号、要跑的作业数和已算好的作业数、核数、轮数、一个作业实测的耗时，以及这个工作目录以前给这个量计过时时的预计结束时间。调用结束时才返回；查询可能耗时 30 分钟以上，查询里每个要跑作业的步骤各印自己的一行。查询、量和比较都在自己的进程里跑：你的 shell 命令被停掉（时限到了、会话被停）时，调用照样跑，`hic wait <调用编号>` 能接上它。你的 shell 命令有比调用更短的时限时，用 shell 工具自己的后台模式启动调用（不要用末尾的 `&`）；问题需要几个互不依赖结果的调用时，先把它们全部这样启动（各带自己的 `cores=`），再用一个 `hic wait` 等全部（这样以 `hic query`、`hic measure` 或 `hic compare` 启动的长任务在自己的进程里跑；放在你自己的脚本里，它会随你的会话或这一轮一起停）：哪一步或完成的作业数变了才印一行（一分钟里什么都没动时印一行短的），最后给出每个调用的运行日志行和要读的 `RESULT.md`；它说某个调用还在跑，就再运行一次。`hic wait` 若说这次等待由 hic serve 接管，这一步就完成了：照它说的结束这一轮；只要其中一个调用结束，对话就带着它的结果接着往下，先启动由它引出的下一步，再用一个 `hic wait` 等其余的。不要轮询作业目录，也不要循环 `sleep`。
- **第一次用到**：本机还没有的镜像、或某个组装版本还没有的参考文件，在作业第一次需要时取来或做好（stderr 上印出下载大小和剩余空间）；`hic setup images` 和 `hic setup references <assembly>` 可以提前做。
- **缓存**：结果存于工作目录（`$HICRUN_WORK`；`hic doctor` 会说出它在哪），相同调用会自动复用本地缓存及共享重型作业库（`jobs.tsv` 标有 `heavy_store`）。
- **缺口**：若库里没有覆盖所需步骤，自行计算（用你自己的 Python 环境跑你自己的脚本，或用某个登记镜像里的标准工具）并写明。`hic python <script>` 用来跑 `import hicrun` 的脚本：它是 hic 自己的 Python，不一定有 numpy 或 pandas。
