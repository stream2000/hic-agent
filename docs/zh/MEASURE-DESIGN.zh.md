---
title: "资产集怎样设计量"
status: current
source: "assets/MEASURE-DESIGN.md (git blob fcd3842eb2de)"
---

> 中文镜像，以英文原文 `assets/MEASURE-DESIGN.md` 为准（git blob fcd3842eb2de，2026-12-12 翻译）。原文改了，这份同一个提交跟着改；`python3 scripts/docs/zh_status.py` 列出过期的镜像。

# 资产集怎样设计量

英文原文是资产库根目录的 `MEASURE-DESIGN.md`。文中的文件路径都相对于资产库的根目录。

这篇写给两类读者：准备给资产集写一个量的人，和审一个量的人。他们想知道一个量为什么长成现在这个样子。这里不讲字段手册，字段和配方协议在 [AUTHORING.md](AUTHORING.zh.md) 里。这里讲背后的道理。每条规则配一个资产集里的真实例子，说明它为哪个目标服务、靠什么保证（或者没有保证），以及实测换来了什么。证据薄的地方会直说。

## 1. 为什么要有量

一个强的 coding agent 自己就能写出任何 Hi-C 分析。它会用 cooler 和 cooltools，读过相关论文，很少算错。可是运行记录显示，问题照样出现。

**同一组跨分析的选择，它每次运行都重新决定。** 用哪个分辨率？要不要把测序深度对齐？insulation 用多大的窗口？基因层面的关联检验用什么零分布？每次运行都从头选一遍，每种选法看上去都说得过去。在一道开发题上，同一个 agent 跑了六遍。六遍都调用了库里「compartment 切换处的表达变化」这个量，然后每遍又写了 260–310 行代码，重建分类、另加一个空间检验。六遍做出六种不同的检验：符号翻转、按染色体 bootstrap、分块检验、置换检验、带聚类标准误的模型。效应大小是一致的，效应周围的不确定性却各不相同，所以较弱的结论也跟着各不相同。

**它自己写的代码很多，而且大部分是统计。** 在 53 次有库可用的运行记录里，agent 仍然自己写了大约 33,000 行脚本，平均每次约 620 行。最大的一类是建在库输出表格之上的重抽样和检验代码，约 10,300 行，53 次运行里有 40 次都写了。库已经给了效应值，也给了一个按基因或按 bin 算的 p。量自己的卡片写明这个 p 偏乐观。于是每次运行都自己补一个空间检验。

**没定下来的东西就不可复现。** 凡是库把整个读数（连同它的零分布）都包下来的地方，各次运行完全一致。在一道题上，每次运行里这个检验都是同一个缓存作业，哈希相同。另一道题上，判出的可复现性是 5 分（满分 5），独自做的 coding agent 是 1 分。凡是把读数留给 agent 自己做的地方，方法在各次运行之间变来变去，小效应也跟着变。

量的用处，就是把这些选择从 agent 手里拿过来，定一次。下面的设计规则为五个目标服务：

1. **按领域标准是对的。** 数字就是领域标准工具在领域默认设置下算出来的，并且和直接跑这个工具的结果比对过。
2. **多次运行可复现。** 同一个问题每次都给出相同的中间数，用的是相同的方法。
3. **定下来的东西少写自己的代码。** agent 的代码应该是胶水和解读，而不是把标准统计重写一遍。这不等于总代码量变少：在开发题上，有库的运行写的行数约为没库运行的 73%。库改变的主要是代码在做什么，而不是有多少。
4. **定一次，作为资产复用。** 一个带出处的决定写在一个地方，所有需要它的分析都复用它。
5. **通用。** 量里没有任何针对评测题的东西：没有数据集名，没有预期答案，没有按某个结果调出来的阈值。

## 2. 量处在哪一层

资产集有三层，旁边还有两类共用文字。

- **计算能力：配方和镜像。** 配方（`recipes/*.py`）是一段很短的程序，调用标准工具。它在一个登记过的镜像里运行（`images.yaml`，每个镜像带 sha256）。配方协议很简单：读作业，调工具，写表格、facts 和 notes。
- **量的定义：`measures/*.yaml`。** 一个定义好的量。它写明输入、输出和参数，写明注意事项、出处和参考运行。这个 YAML 是这个量的含义唯一所在的地方：配方实现它，`hic describe` 把它打印成资产定义页；量的结果卡只点出它的名字。
- **科学问题：verified query，`queries/*.yaml` + `.py`。** 一个查询针对一种请求，用普通 Python 把量组合起来，例如「两个条件之间 TAD 边界有什么不同」。它写出一份 `REPORT.md`，告诉读者该报告什么。
- **方法说明，`methods/*.yaml`。** 一个跨多个量的决定，带着理由定一次。见 3.13 节。
- **分析关键词，`keywords.yaml`。** 资产集里有的几类分析；`hic list` 按它们把每个查询和量分组。这样 agent 规划一道 TAD 题时能看到这类分析的每一个资产，而不只是碰巧和自己用词对上的那一个。见 3.14 节。

区分这几层的规矩是：**量保持通用，只把选择摆出来；查询是一个分析，可以拍板跑什么、以哪个读数为主。**

一个量要被很多问题复用，所以它不能偏向某一个问题。`boundary_consensus_retention` 算 insulation 的共识边界，旁边并排给出任何其他 caller 的一行、一个 circular shift 零分布和一个 held-out 检查。它不说哪一个是答案。查询 `boundary_comparison` 则要拍板：

- 它为每一步选同一个 bin 层（"nearest 40 kb among the layers every sample stores, the finer on a tie"）；
- 它默认跑 TADCompare，因为那是领域里读边界变化类型的标准做法；
- 它的页面对每一节给出主读数和旁边的读数，限定条件写在它们旁边，形式是记录（门、读数，以及它声明的分岔：结论不同时开着，或由数据 settled）。

查询可以拍板，是因为它只服务一种请求，它的选择也都带着出处，写在它自己的页面上。运行时什么都不判断：它印出配方算出的数，页面上的方向、先后或有无都是资产给的。

## 3. 设计规则

### 3.1 一个名字一个意思；一个字段一件事

**规则。** 一个参数名在所有量里意思相同。它共同的含义只写一次，写在 `parameters.yaml` 里。一个字段只做一件事。两个不能直接比较的结果是两个量，而不是一个量加一个开关。不能比较的原因可能是算法不同、锚点集合不同，或者深度规则不同。

**例子。** 大多数读接触图的量都用 `weight`。它的含义和每个取值的说明只写一次：

```yaml
weight:
  says: 'a bins column of the map; read every compared map with the same one (values balanced differently are not comparable)'
  alternatives:
    weight: 'the stored ICE weights (cooler balance; Imakaev et al. 2012)'
    NONE: 'the stored pixel values as they are: for a map whose stored values the authors already normalized ...'
```

只有在含义不同的量里，才另写自己的说明。字段名也按这条规矩定。查询已经有一个 `answers` 字段，是一串示例问题，印在它的完整页上。所以「这个资产回答哪个科学问题」这句话的字段叫 `question`，而不是再来一个 `answers`。几个 domain caller 是各自独立的量（`insulation_track`、`dihmm_domains`、`arrowhead_domains`），因为它们的调用结果不能互换。边界比较把另一个 caller 的结果当作输入，单独打印成一行。

**服务的目标。** 可复现和复用。一个词只有一个意思时，标着这个词的结果才能和另一个同样标签的结果比较。agent 学一次名字就够了。

**怎么保证。** `tests/definitions/check_param_guidance.py` 会在三种情况下报错：`parameters.yaml` 里有一个没有任何量用到的名字；某个参数条目里有未知字段；共用条目里有未知字段。「换算法就是另一个量」靠审查，没有检查脚本。

### 3.2 量自己掌握输入的设置

**规则。** 凡是会改变测量内容的设置都归量所有，即使它是某个输入的设置，比如分辨率、深度对齐、归一化、窗口。如果 agent 传进来的输入是用别的设置做的，运行时会按量自己的设置重做一遍。

**例子。** 边界比较类的量读的是 domain 尺度的边界，用 500 kb 窗口（Crane et al. 2015）；`boundary_insulation_change` 另在 `window_beside`（200 kb）上并排读亚 domain 尺度的绝缘。它们声明自己掌握所读 track 的窗口：

```yaml
inputs_at: {tracks: {window: {param: window, beside: window_beside}}}   # tracks given at another window are made again at this measure's window; tracks_beside: the same at window_beside
```

如果 agent 传进来的是 200 kb 的 track，hicrun 会在 500 kb 上重跑 `insulation_track`，作为这个量的普通作业（窗口由 track 的配方落到 bin 网格上）。这些作业会被缓存、共用，调用结果会说明重做了什么。分辨率也是同样的机制：用 `finest`、`coarsest` 或 `nearest: {target: ...}`，卡片写明默认值最后落到了哪一层。深度通过 `depth_sensitive` 掌握（见 3.8）。

**服务的目标。** 正确和可复现。有这条规则之前，边界数会悄悄跟着 agent 做 track 时用的窗口走，于是两次回答同一个问题的运行数的是不同的东西。

**怎么保证。** 由运行时强制（`hicrun.api._inputs_at`）。以路径形式传入的表格仍由配方自己检查。目前有 6 个量声明了 `inputs_at`。

### 3.3 每个参数都有级别和出处，定得下来的才有默认值，每个取值都说明何时用

**规则。** 每个参数都带着：

- 一个 `level`：
  - `locked`：属于测量本身，改了就是另一个量；
  - `convention`：有外部出处，有理由可以改；
  - `question`：调用方按问题来选；
- 一个 `source`：论文，带版本的工具默认值，或者写明的库自己的理由；
- 一个默认值；
- 每个其他可接受的取值，都配一句话：什么时候用它，选错了会对数字造成什么影响。

**例子。** 摘自 `expression_by_compartment`：

```yaml
  mode: {default: by_compartment, choices: [by_compartment], level: locked, source: this measure}
  classes:
    default: sign
    level: convention
    source: 'A = E1 > 0, B = E1 < 0 (Lieberman-Aiden et al. 2009)'
    alternatives: {labels: 'the labels of a class partition in track_column (for instance subcompartment_states), each against all other labelled genes: when the classes are more than A and B'}
  value_column: {default: value, type: str, level: question, source: "the column of the values table ... TPM, RPKM, log2FoldChange ..."}
  permutations: {default: 1000, type: int, level: convention, source: 'library: 1,000 circular shifts and 1,000 block resamples, ... (regioneR permTest ntimes default is 100); p_perm floor 2/1001'}
```

最后一行示范了没有论文时诚实的出处怎么写：标明 "library:"，给出理由，并点出它和最接近的工具默认值哪里不同。整个资产集里大约有 366 个 convention 级、213 个 question 级、63 个 locked 级的参数条目。

`hic describe` 先打印 question 级的参数，每个都附出处和每个取值的说明。agent 可以改任何 convention。改了之后卡片会写 "changed from default X"，账本也会记下这次改动。

**服务的目标。** 正确：每个默认值都能追到出处。可复现：改过的参数有记录，不会悄无声息。少疑惑：agent 不用去猜一个默认值是惯例还是偶然。

**怎么保证。** `tests/definitions/check_param_guidance.py` 会在三种情况下报错：参数没有级别；某个可接受的取值没有说明；出现未知字段（YAML 里一个没加引号的逗号就可能把出处截断）。出处本身是不是真出处，靠审查，检查脚本不管。

### 3.4 参考实现就是标准工具，并与直接运行的结果比对

**规则。** 配方在一个登记过的镜像里，调用标准工具或实验室发表过的脚本。每个新增或改动过的量，都要和直接用那个工具算出的参考结果比对。参考结果存下命令、镜像 digest、输入哈希、参数和输出哈希。它由维护者放在资产集之外，量在 `reference:` 下写明对照的工具和版本。

**例子。** 大多数量在 `custardpy-3.6.1` 里调用 cooltools 或 cooler，TADCompare 在它自己的 Bioconductor 镜像里跑。最有启发的是 3.13 节的「保持基因组位置的置换检验」。领域里做这件事的工具是 regioneR，但每次请求都调 regioneR 太慢：5 × 1,000 次抽样，每个用例要 650–1,820 秒，而整个配方只要 5–7 秒。所以置换用 Python 写，regioneR（`circularRandomizeRegions`，在它自己的镜像里跑）作参考：

- 观测效应一致到 1e-9；
- 每个蒙特卡洛数字都在抽样误差之内一致。

TADCompare 的并行配方和直接运行 TADCompare 1.20.0 的结果比对过：位置、类别、标签完全相同，分数差在 1.7e-4 以内。

**服务的目标。** 按领域标准是对的，也通用：任何人都能用标准工具把参考重跑一遍。

**怎么保证。** 只保证了一部分。81 个量里有 50 个在 `reference:` 里写明了对照过的工具。参考运行由维护者放在资产集之外。hicrun 不读 `reference:`，也没有任何东西在每次改动时自动重跑它们。资产集的测试（`scripts/test/integration.sh`）在登记镜像里把每个配方跑在小输入上，拿它的输出和存档的输出比；那些存档输出当初对照过标准工具或手算（`tests/references/`）。它们防止配方被改坏，不是在真实数据上和参考结果比对。

### 3.5 一种分析，几种工具

**规则。** 几个工具算同一个量、在容差内一致时，资产集只保留一个量，工具作为选项。不一致时，看领域怎么说。如果这些工具可以互换，就用常用的那个作默认，其他的作选项。如果它们可能给出不同结论、而数据定不了哪个对，就把两种读数并排给（`readings:`），或者登记成两个量、各自的 `not_for` 点名对方。

**例子。** 从 insulation track 上叫边界，有 cooltools 的规则和 Crane 原文的规则。两者是一个量，用 `threshold` 选项区分：

```yaml
  threshold:
    default: Li
    level: convention
    source: 'cooltools 0.7.0 insulation threshold="Li" ... Crane et al. 2015 Methods call boundaries differently (zero crossings of a delta vector 100 kb each side, boundary strength < 0.1 removed), which is threshold crane_delta. Li stays the default because the boundary strength here is the cooltools prominence of a minimum, on another scale than Crane''s delta difference, so the 0.1 cutoff does not carry over to it ...'
```

domain caller 是另一回事。insulation 和 DI-HMM 的分歧会改变结论：在真实数据上，两个 caller 对共有边界和特有边界各类别的排序不一样。所以 `boundary_consensus_retention` 接收另一个 caller 的结果（`calls=`），给出「每个 caller 一行，并排」。查询默认两个 caller 都跑（`callers: insulation+dihmm`），把每个 caller 的计数并排给出，并声明它们是读同一件事的几种方式：caller 之间结论不同时，页面开一个分岔。domain caller 的边界是一个区间（两个 domain 之间的空隙），Dixon et al. 2012 就是这样比的：两个这样的边界，区间之间的间隔不超过容差（只算一次）就算配上；insulation 的调用只占一个 bin，配对不变。

**服务的目标。** 工具一致时保证正确，不一致时保持诚实：一个跟着 caller 变的计数，要连同 caller 一起报告。

**怎么保证。** 只靠审查。

### 3.6 默认值跟文献；无出处的阈值只作信息；不用判定词

**规则。** 默认值来自论文或工具，而且只用在那个出处对所有数据都定得下来的地方；否则这个选择是决策点（3.15）。库自己定、没有外部出处的阈值，只作为信息展示，不用来下判断。表格和 notes 里不出现判定词（"significant"、"changed"、"stronger"）。条件之间的比较交给 `hicrun.compare`，它在独立单位上做检验。

**例子。** 边界比较的窗口，出处一直写到方法章节：

```yaml
  window:
    default: 500000
    level: convention
    source: 'Crane et al. 2015 Methods, "TAD Calling (Insulation Square Analysis)": a 500 kb x 500 kb square ... cworld matrix2insulation default --is 500000. ...'
```

重写量的结果卡开头几行的时候，那些出自库规则、没有领域出处的读数，被移出了汇总行，只留在表格里。例子有 `chromosome_pair_enrichment` 的分块读数，以及 `cis_trans_probability` 的平台数和交叉点数。有一条规则曾经是主判定：每一对跨条件样本都必须比每一对同条件样本差得更远。一次调查发现，79 个已发表的比较里没有一个用它，所以它现在只作为一个描述性的可复现性读数保留。查询的提醒只在符号或顺序上触发，例如「两个 caller 对类别的排序不同」「某个单一类型的 held-out 检查 ≤ 0」。没有一条用阈值。

**服务的目标。** 按领域标准是对的，也通用。一个按某个数据集调出来的阈值，就是一个藏起来的答案。

**怎么保证。** AUTHORING 写了这条，但没有检查脚本扫判定词或无出处的阈值，靠审查。

### 3.7 允许原论文的做法；更新的标准方法可以替代，但要有理由

**规则。** 只要一项已发表分析做过某个选择，量就不能把它锁死，除非那个选择确实是错的。锁死它会让很多真实分析做不了。允许不等于随便：换一种做法，要给出它适合这个问题的理由，以及结论不依赖于它的证据；结论依赖于它时，把两种读数一起给。更新的、本身有论文的标准方法，如果能得到相同或更科学的结论，可以作默认。老方法保留为选项，写明区别。

**例子。** 上面的 `threshold: crane_delta` 就是原论文的规则，作为选项保留，连同它锁定的常数（`crane_flank_bp: 100000`，`crane_min_strength: 0.1`，"only with threshold crane_delta"）。默认窗口是 bin 网格上的 500 kb，取自论文（Crane et al. 2015 Methods；cworld matrix2insulation --is 500000），200 kb 留作备选，带它的说明。

默认值要有出处。要改它，需要以下三者之一：一个出处；默认值自己的出处证明它错了；或者证据表明它会误导人。

**服务的目标。** 正确，但不搞虚假的严谨：真实分析仍然做得了，每一处偏离都看得见。

**怎么保证。** 靠审查和与标准工具的比对。

### 3.8 主读数旁边放等深度和 held-out 读数，以及 `robust` 这一行

**规则。** 有些数字会跟着数据本身的偶然因素走。叫出来的特征数会随测序深度上升。在同一张图上选出的位置上测的值，会偏向选出它们的那张图。对这样的量，定义要在同一次调用里，在主读数旁边算出不受这种偶然因素影响的读数，再用一行 `robust` 说明「哪个读数不随什么而变」。

**例子。** `boundary_consensus_retention` 对深度敏感，并带出处：

```yaml
depth_sensitive:
  draws: 1
  source: '... Yardimci et al. 2019 Genome Biol 20:57 (match depth before comparing maps); Forcato et al. 2017 Nat Methods 14:679 (TAD-call reproducibility grows with reads for every caller)'
```

被比较的图深度不同时，hicrun 会把所有图抽样到 cis 接触数最少的那张图的深度，重跑这个量，并在每个汇总列旁边加一列 `<column>_equal_depth`，主读数变成等深度的值。这个量的 held-out 检查以前写在它的 `robust` 一行里，现在是一张表（`heldout.tsv`：每个条件特有的调用在没有挑它的图上读），更严的计数并排在主读数旁边：

```yaml
- {column: only_lost_A_minus_only_lost_B, table: pairs, where: {caller: insulation}, answers: 'the same difference counting as specific only the boundaries where the other condition''s dip is under the low cut of split_at (1/3) of the own (lost there, not only uncalled)'}
```

区室查询也这样留出。固定参照类是从参照图合并出来、再在这些图上读的，所以每张参照图都参与挑了它被读的那些类。参照有两个或更多单位时，类再轮流去掉每个参照单位合并一次；那个单位的图，以及和它配对的其他条件的每张图，都在这一组类上读，所以一对配对的两张图用同一组类。留出后的变化放在固定类读数旁边，两者符号相反时出一条 validity 问题。

**服务的目标。** 正确和可复现。agent 不用记着去对齐深度或留出数据，每次运行拿到的都是同一个稳健性读数。

**全深度仍是默认时，由数据说什么时候该抽稀。** 深度按构造不改其期望值的读数，保持全深度并写 `why_off`。只在深度差超过某个倍数后才移动的读数，改写 `check: {ratio, source}`：被比较的图深度比到了或超过这个比值，Choices 一行把 `depth_draws=0` 标成由数据定的默认值，带上比值和该跑的调用（`depth_draws=1`）。第一个是在每张图自己的 E1 上读的鞍图强度（`compartment_strength` 带 `facts: {grouping: own}`，以及 `compartment_comparison`、`compartment_segregation` 的 `depth_draws`），从 2 倍起。比值来自库自己的运行：在 13 道区室题的等深调用里，等深变化离全深变化移动了多少，随这一对的深度比上升（1.5 倍以下中位 7%，1.5–2 倍 17%，2–3 倍 37%，3–4 倍 97%），而固定类别从 1.5 倍起每档都在两成上下（一次抽样的噪声），所以只查 own-E1 读数。默认仍是全深度，因为三方证据不一致：做深度匹配的论文无条件抽到最浅，工具和实验室流程（CustardPy）都不抽。

**怎么保证，以及要说实话的地方。** 15 个量声明了 `depth_sensitive`，抽样由运行时完成。`robust` 一行是旧写法：只有四个不做比较的量还带着它（`hic_to_cool`、`contact_map`、`contact_correlation_map`、`compartment_profiles`）；其余每个量都在 `readings:`（3.15）里说，运行时会带上这次调用的数值把它印出来。这类主张背后的证据强弱不一，也没有任何审计：

- **按构造成立。** held-out 读数不可能复用当初选出这些位置的噪声。这包括 held-out 的 `boundary_insulation_change` 和 `compartment_split_half`。这类选择偏差是教科书结论（Kriegeskorte et al. 2009，量里引用了）。loop 的读数没有 held-out 列：一组 loop 带着它是在哪些图上挑出来的（`selected_on`），读数同时读了挑过它的图和没挑过它的图时出一个门，整组和每一类各按自己的来源判；可用独立来源的集合，或者在每张图的一半上挑类、在另一半上读（`map_halves`）。
- **有数字支撑。** 例如，在每个条件只有一张图的稀疏数据上，运行记录发现，用这张图自己的特征向量读出的 saddle 强度明显高于 held-out 强度（在最稀疏的图上约为两倍）。`compartment_split_half` 正是因此而建。
- **说得通，但没测过。** `decay_slope` 的 "it barely moves with depth" 讲得通，但资产集里没有记录过这项测量。

请把这样一行当作作者的主张来读，有数字时把数字补上。

### 3.9 设计事实要打印出来，不靠假定

**规则。** 读者要信任一个数字所必须知道的东西，都上卡片：一个 p 数的是什么，每张图有多深，检验是在什么单位上做的，哪一行是主结果。量按样本给出数值，`compare` 按登记的设计做检验。

**例子。** `expression_by_compartment` 声明了它的 p 数的是什么：

```yaml
p_counts:
  p: 'genes, taken as independent (the field''s usual test)'
  p_perm: 'circular shifts of the class track along each chromosome (permutations), not biological units'
```

卡片打印这一行，并补一句："A p over bins, genes, regions or shifts is not a p over biological units"。每个读接触图的量都有一行 `Depth`，写明每个样本的总接触数和 cis 接触数、它的图分辨率，以及深度比。`compare` 会先把同一个登记单位（比如同一个供体）的各个文库取平均，再做检验。它会用分层和登记的配对，标出主结果行，并给每个 p 附上这个设计所允许的最小 p。登记里声明了时间序列时，卡片会说明怎样在序列内部比较各个时间点。哪一行是主行由分层决定，在合并重复之前按行读出：一对登记配对只有两个文库落在同一批次时才控制了批次（跨批次的配对仍是块，只和跨同样批次的相反配对互换）；两侧共有一个批次、另有单位在它之外时，这个批次内的检验是主行，全部单位的检验列在旁边，不控制批次；两侧没有共有批次时，每一行都只作描述，并有一个设计问题说明这个差别是条件和批次合在一起的。文库落在两个共有批次里的单位从分层检验中剔除并点名；只为部分样本登记的批次是设计行上的一条事实。调用含两个及以上条件、其中有条件只有一个单位时，根据登记的设计得到一个设计门：它们之间的差别是这几张图之间的差别。

对各对取平均的相似度，写明比较两侧各有几对跨了登记的分层（批次、酶、队列），并把同一分层内的对单独给出：两侧这个份额不同时，差可能来自分层。每个分层每个条件只有一张图时，`compare` 把参照条件在各层之间的差当作变化的尺子，写明几层的变化大过它；用 `pair_by=` 时它在每张图内按染色体配对变化，并写明这个区间只在一张图之内。比较的每个数（检验、尺子、用 `_stats.block_interval` 算的配对变化）都由资产集的 `recipes/compare.py` 算出；运行时只印。

**服务的目标。** 正确，具体说是避免伪重复。基因层面的证据和单位层面的证据，在页面上就分开了。

**怎么保证。** `Depth`、`p and q count` 和设计说明这几行由运行时打印，`p_counts` 由量提供。一个没有声明的 p 列，会打印成 "not declared (read the definition)"。这是一个看得见的缺口，但不算报错。

### 3.10 调用之前说什么，调用之后说什么

**规则。** 数字出现之前就能说的东西，放在资产定义页（`hic describe`）：一段 `says`，最多两条 `read_first` 注意事项，方法说明那一行和读数，然后是参数、局限和出处。这次调用发现了什么，写进它的调用结果（`RESULT.md`，并在 `<work>/RUNLOG.md` 里写一行）：状态、门、选择、读数和每个读数依据什么。查询的调用结果按节给出它的读数。量的结果卡是给人看的记录，只用一行点出定义。

**为什么。** agent 在调用之前读资产定义页，而调用打印出来的东西，大多数 agent 一点也不读：查询在后台运行，大多数量的调用发生在 agent 自己的脚本里。运行记录里，交付的量中只有约 15% 的卡片文件被打开过。凡是出现在 agent 已经在读的页面上的一行，都被用上了：一条新的逐染色体读数、一个逐距离段的数值、一个对照，一出现在那里，运行就引用了。只被 `find` 列出的量，常常没人去跑。所以资产集对新增内容的规矩是：把它放到 agent 已经在读的东西上，或者做成某个查询的一步。这套设计在核心仓库的 `docs/interaction-design.md` 里。

**服务的目标。** 可复现：每次运行读到的是同一条提醒。少写自己的代码：看到了稳健读数的 agent，就不会再自己造一个。

**怎么保证。** `hic describe` 打印这些字段；运行时写调用结果和运行日志那一行（`hicrun.page`、`hicrun.runlog`）。

### 3.11 按内容做键的作业缓存

**规则。** 一个作业的键，就是产生它的那些东西的内容，别的都不算：

- 配方及其辅助模块的哈希；
- 镜像 digest；
- 输入及其文件身份；
- 参数；
- 参考表格。

同一个作业再被请求时直接复用。凡是不改变结果的东西，都不要加进键里。

**例子。** `hicrun.run.job_key` 哈希的正是这些字段。只有当数据集声明了两项设置（核染色体、存储的归一化方式）时，它们才进键，"so every other key stays as it was"。边界查询在 14 张图上冷启动约用 49 分钟。重跑一次用了 0.5 分钟，换一个条件的调用也会复用所有已完成的步骤。一个量按自己的窗口重做输入时（见 3.2），重做的 track 是同一个量的作业，所以别的需要它们的量也能找到。

**服务的目标。** 可复现（同一个作业就是同一个结果，按哈希确认），以及后续追问和开发时的实际速度。

**怎么保证。** 由运行时的构造保证。

### 3.12 写明成本

**规则。** 量写明它的成本（`cost: {cores, minutes_per_sample_100kb, minutes_range_100kb}`）。有慢分支的查询，在页面上和 stderr 里写明每个分支实测的耗时。成本是量出来的，不是猜的：`minutes_per_sample_100kb` 是记录下来的作业换算到 100 kb 的中位数，`minutes_range_100kb` 是它们的第 10 到第 90 百分位（原先写的分钟数和 67 次记录运行里的作业比，最多差 20 倍）。定义页印出它；调用的开始行把它印成一个范围，预计结束时间只来自同一工作目录里计过时的作业。

**例子和教训。** 边界查询的第一版把 DI-HMM 叫作 "the slow step"，并建议图多时把它关掉。agent 在默认调用跑了四分钟后把它杀掉，然后把 DI-HMM 和 TADCompare 都关掉重跑，结果领域标准的变化类型读数也一起丢了。页面上没有任何地方说 TADCompare 的成本是分开算的。现在页面给出每个分支的实测耗时：insulation track 3 分钟，固定边界集上的读数 8 分钟，TADCompare 每个被比较条件 12 分钟，DI-HMM 11 分钟，带等深度抽样的共识 14 分钟（14 张图，50 kb，32 核，冷启动）。页面还写明 `callers=insulation` "drops DI-HMM only"。被跳过的分支会在 REPORT 里点名，并给出补上它的命令。

**服务的目标。** 通过完整来保证正确。看不到某一步成本的 agent 只能猜，往哪个方向猜错都可能把标准读数丢掉。

**怎么保证。** `cost` 是定义里的字段。`tests/scripts/check_boundary_comparison.py` 检查查询的步骤顺序，以及 `callers=insulation` 时 TADCompare 是否保留。

### 3.13 跨量的统计问题写成方法说明

**规则。** 同一个统计问题在好几个量里反复出现，而运行记录每次给出的答案都不同，就在 `methods/<name>.yaml` 里一次定下来。说明先给领域常用的读数，再给旁边要放什么、报告哪一个、什么情况下可以不照做。每个采用它的量声明 `methods: [<name>]`。它的资产定义页会打印一行，点出这份说明和它主打的读数，它的调用结果会写明这次调用对此发现了什么（一条有效性问题）。

**例子。** `genomic_objects_not_independent`：

```yaml
says: >-
  Genes, bins, domains and sites on one genome are not independent units. ... A test that counts the objects as
  exchangeable ... therefore has more apparent units than independent ones, and its p is too small when both sides
  follow the genome's layout. Its effect size (median difference, auc, rho) is not wrong; only its uncertainty is.
approach:
  - 'First reading: the test the field reports for the question (Mann-Whitney U over genes or bins, Spearman rho over objects, ...), unchanged, with its one assumption stated: the objects are independent.'
  - 'Beside it: a permutation test preserving genomic position, regioneR-style circular shift ...'
  - 'And: a block-bootstrap interval of the effect, the ENCODE Genome Structure Correction kind, with chromosome arms as the blocks ...'
report: >-
  give the usual p with its effect, and p_perm with the block interval beside it; when they disagree on significance
  report p_perm and say why ... Scope: both read association across positions within these maps, not a test over
  biological replicates; a difference between conditions needs a test over units (hic compare) ...
```

这份说明有几个特点：

- 它用领域自己的叫法："the usual test"、"regioneR-style circular shift"、"Genome Structure Correction"，不自造 "spatial null" 这类名字。
- 它把常用检验保留为第一读数，因为论文报告的就是它，审稿人期待看到的也是它。
- 保持位置的读数放在常用检验旁边，不取代它。
- 它写明了自己的适用范围，免得一个图内的 p 被当成在重复样本上做的检验。

五个量采用了它，都在一次调用里算出这三种读数。"There is nothing to write by hand."

作业还可以把自己发现的情况附到这一行上。当整条染色体在两边都不同（零分布偏离中心）时，卡片会追加 "In this call: off-centre permutation null ... check the compartment axis ... and report that shift before the association"。

**服务的目标。** 少写自己的代码，可复现，少疑惑。消除那种让每次运行都自己写检验的疑惑，本身就是目标。

**怎么保证。** `hic describe <note>` 列出哪些量采用了它。`hic list` 把说明列在最后一组，排在量的后面。说明里的数字和 regioneR 比对过（见 3.4）。

### 3.14 关键词、`question` 和 `not_for`：让 agent 找到分析的每个部分

**规则。** 一个分析问题通常有好几个部分。agent 分三步找资产，没有搜索也没有排名。`hic list` 打印每个查询和量，每个一行（`name: title`），按 `keywords.yaml` 的分析关键词分组；一个资产写一到两个关键词（`keywords: [main, second]`），两组都列。`hic describe a b c` 对每个候选打印一句 `question`（它回答什么，和相邻资产有什么区别）和一句 `not_for`（离它最近、但它不回答的问题，以及哪个资产回答；相邻的标准分析没有资产时，写明库里没有并给出登记镜像里的工具），查询还给出它的步骤。`hic describe <name> --detail` 给出选定资产的定义页其余部分，简表给过的不再印：参数、决策、读数、局限、调用。会改变「选哪个资产」的分叉写在 `not_for` 里；同一个作业里的分叉（并排读数、参数上的决策）留在完整页上。

**例子。**

```yaml
keywords: [domains_and_boundaries]
question: 'How many reproducible (replicate-consensus) boundaries are shared between conditions and how many are specific to one, in both directions.'
not_for: 'How a boundary changed (shift, merge, split, strength): tadcompare_boundary_classes; whether insulation weakened: boundary_insulation_change.'
```

**为什么。** 资产集以前用的是分析族：`hic find` 按词重合度给资产排序，再附上一个族的子问题表（第 5 节「找到需要的资产」）。一次召回试点发现两种漏召回：资产列出来了但区分它的那句话被截断；或者它排在第 8 名以后（54/140）。在 6 次真跑里，族表只让 4/52 个资产首次露面，一次 find 页面 9–11 KB，`forks:` 一行被截成半句。有一个 agent 在一次工具调用里看了 5 个候选（40.8 KB），客户端把输出截断了。全量清单没有排名也不截断，简表让 agent 一次读一批候选；各族的指引大多已经在资产的 `not_for` 里（其余的挪了进去）。

**服务的目标。** 通过完整来保证正确：agent 规划每个被问到的部分，漏掉哪一部分就说明为什么。

**怎么保证。** `tests/definitions/check_keywords.py` 要求每个查询和量有一到两个表里的关键词、一句 `question` 和一句 `not_for`，每个关键词至少有一个资产，查询的 `steps:` 写到了它的代码调用的每个量。

### 3.15 量里的决策：库定的、库定并给理由的、数据定的、两种都给的

**规则。** 量里每个可能改变结论的选择，用四种方式之一定下来，每种方式有一个 agent 读到它的位置。库定的：带出处的默认值，只在定义页上。库定并有 agent 该看到的理由的：默认值带一句 `decision:`，印在定义页上，并在每次调用的 Choices 一行里写成 `(default, a decision)`。数据定的：数据按已发表、核对过的规则定的选择是 `default: auto`，写规则、出处和它读的输入（配方执行规则、记下选了什么，规则用不上时退回一个点名的值，并作为一条有效性问题说出来）；调用自己数据上的一个条件、让读数不能照读或要 agent 去做什么的，是一个门（`problems:`，带上让 agent 自己判断的计数）；库已经按数据做了选择、页面上的读数就是该读的那个的，是页面上的一条事实（`on_these_data`，或查询的 settled 分岔）。两种都给的：没人定得下的选择不藏进默认值：量把两种读数并排给出（`readings:`），每个写它回答什么问题，由 agent 决定，并说明每条结论用的是哪个读数。同一件事只用一种形式说。

运行时对这些都不做判断。它印出读数和配方算出的数（一个区间、一个检验、一个份额和它的区间：读数的 `basis`），在两个带号的读数之间只写一条事实：符号相反的那些行。只有当查询声明几个读数是读同一件事的几种方式、并且它给它们的结论不同时，才开分岔。对一个量的 927 次调用重放，发现 711 对读数符号不同，其中只有 11 对两个区间都不含 0；读记录下来的运行找到的真分叉，是一种选择下有、另一种下没有，而不是符号。运行时里把读数互相比的规则开出的分岔大多是假的；资产从自己的列给出的结论只开真的那些。

**例子。** `compartment_eigenvector` 的 `axis`：默认仍是按 |特征值| 排第一的正特征向量（cooltools）。只有一种形状由数据定：常染色体上，拟合成两块的轴（整条臂的台阶、易位或大片拷贝数，Lieberman-Aiden 等 2009 描述过的那种）会被后面第一个不成两块、又更贴近 GC 的正特征向量取代（axes.tsv `two_block_action`）；没有这样的向量时保留原轴，调用报一个问题。其余都是事实，不是选择：axes.tsv 给出每个向量和 GC、有基因表时和每 bin 基因数的带号 rho（`gc_rho_E<k>`、`gene_rho_E<k>`、`best_*_vector`），不设门槛。`axis=genes` 逐区域取最贴近基因数的向量（cooltools 以基因数为 phasing track、`sort_metric=spearmanr`），是方法示范，不是领域规矩。试过一条规则又撤回了：取 rho 大的那个，让一个细胞系的大多数臂因为差百分之几就换了轴；为了不在打平时换而加的显著性检验，在这种用法上没有核对过的出处；「另一个向量更贴近基因数的区域」的计数也跟着删了。`site_track_profile` 给出一组位点相对自己两侧的变化（主读数），以及相对沿每条染色体平移后的同一批位点的变化（并排）：两种背景回答不同的问题（位点对周围、位点对全基因组上排布相似的位置），所以方向不同时开分叉、一致时合成一句；原样轨道上的变化和相对指定对照集的变化也并排，都出自同一个作业。`region_contact_counts` 给出一个区域在所有距离上合计的接触（主读数），以及从同一遍像素算出的、相对这张图自己在同样距离上的衰减、和按距离分段的读数（并排）：合计的计数跟着 P(s) 的变化走，区域附近和远处的接触可能朝相反方向变。

**为什么。** 在记录过的分析里，几次运行之间变了的结论来自少数几个这样的选择：哪个特征向量是区室轴、切换怎么数、区域变化对什么背景读、对角线算不算、用哪个分母。库把选择固定了的地方，引擎的运行可以复现；但库固定了一个论文没有做的选择时，每次运行都错在同一处，而从头写的分析有时会选对。藏起一个站得住的备选的默认值，拿走了这个机会；把它并排放着，就留下了这个机会，又不用 agent 自己重建。规则只能读数据的结构和登记，不能读它服务的那个比较，否则它就是在挑结果。

**服务的目标。** 同时保证正确和可复现：每次运行同一个选择，是领域会做的选择，站得住的备选看得见。

**怎么保证。** `tests/definitions/check_decision_fields.py` 检查字段的形状，以及它们指向的列、输入和值都已声明；规则的 `needs` 必须是输入或参照。改了的默认值和别的改动一样走 3.4：用标准工具算出参考，用到这个量的题改前改后比一次。agent 读不读、用不用这些部分，在真跑里量，不靠假定。

### 3.16 会让读数翻转的选择，在同一次调用里按它的每个取值都读一遍

**规则。** 量里某个选择（一个宽度、一个距离范围、一个分母、一种刻度）能让一个变化翻号，或让「哪个变化最大」换人时，调用就在这个选择的几个取值上都读这个量，而不是用一句话固定一个取值。同一件事的两种算法并排给出（`beside`，3.15）；沿一个选择的各个取值读的同一个读数是 `across` 读数：一张表，每个取值一行，主读数所用的取值标出来。默认值仍放在文献定的地方，其余取值和它一起印出，每个一行；读数带号时，某个取值的行符号相反，就在它那一行写明。

**例子。** `object_change` 把每个对象的变化在两种刻度上都写出来（`change_difference`、`change_log2_ratio`；`change_scale` 写明 `change` 用的是哪一种），`feature_association` 在主读数旁边读另一种刻度（`spearman_other_scale`）：比值会把起点低的对象排得比差值更靠前。它的分组对比（变化最大的一组对最小的一组）在比值比旁边，给出起始值五个分层内的同一比值比（Mantel-Haenszel）和另一种刻度上的比值比，并写明几层里两组都有：按差值切出的两组可能落在不同的起始分层，只有一组的分层不带比较。`site_track_profile` 在给定的侧翼、以及它的一半、四分之一和八分之一处，读相对自身侧翼的变化（`contrast_by_flank.tsv`，沿 `flank`），因为从位点向外扩散的变化也会挪动近处的侧翼。`site_stripe_profile` 按距离的每个十倍段读条纹的幅度（`bands.tsv`，沿 `band`），汇总里有最远段比最近段（`far_near_*`）。`compartment_strength` 和 `compartment_split_half` 在每个角落宽度（每边 0.1 到 0.5，加上调用的 `corner_fraction`）、以及每个十倍距离段的 cis 接触上读同一个鞍图，旁边是全部距离；默认值（0.2、全部距离）不变。`library_batches` 的主读数是 cis 比例，旁边并排着同一个问题的两个分母：`long_cis_share`（相距至少 `long_range_bp` 的接触占 cis 接触的份额）和 `long_cis_fraction`（同样的接触占全部接触的份额，即 Juicer 和 4DN 质控里的长程百分比）；`far_cis.tsv` 从每个下限起读这两个数。trans 接触减少时，占全部接触的份额会上升，而占 cis 接触的份额可能下降。`decay_slope` 在调用的第一个区间旁边，写出 10 kb 到 10 Mb 每个十倍段和半个十倍段上的合并斜率（`slope_by_range.tsv`）：一条直线平均掉的、区间内部的变化在那里看得到。

在 loop 和位点对上叠加的 pileup，对同一组中心像素给出两种读数：`center_oe`（除以每张图自己在这个距离上的期望值，所以接触衰减的变化被除掉）和 `scaled_contacts`（平衡后的接触，每张图都缩放到同一个平衡 cis 接触总数 `scaled_total`，所以衰减的变化留在里面）。衰减变了时两者可能异号；两个都印出来，哪个是主读数由各个量的 `readings:` 按它的问题写明。在一张图上 `scaled_contacts = center_oe x expected_scaled`（这张图在这些像素上的平均期望值，按同样的方式缩放）；条件之间两者不一定能这样拆。`loop_strength` 在旁边给出锚点中点相距至少 30 个 bin 的 loop 上的 `center_oe`（`center_oe_ge30bins`，Juicer APA 读的那些 loop），以及 APA 的峰对左下角比值。这些量声明了 `pools:`，所以分辨率问题会说明一个值平均了多少个窗口。检出数是零也是一个值：caller 输出为空时，`loop_calls` 的 `n_loops` 是 0，长度读数为空，并有一条有效性问题说明零个意味着什么。

**为什么。** 在记录过的分析里，有几个这样的选择让结论在各次运行之间变了：变化的刻度、侧翼宽度、距离段、角落宽度、分母。用一句话叫 agent 选一个，每次运行就各选各的，而调用里看不出另一个取值会说什么。在同一个作业里按每个取值读，代价很小（像素只读一遍），agent 看得到读数在哪里翻转，在每个取值上都成立的结论也会说出来。

**服务的目标。** 正确，而且不藏默认值；可复现：每次运行看到的是同一组取值。

**怎么保证。** 运行时拒收格式不对的 `across:`（它的表、它的 `by` 列、`param:` 和 `at:` 二选一）；`tests/definitions/check_decision_fields.py` 检查这些字段指向已声明的列。compare 在每个取值上跑它的设计（最多十二个），并写明一个对比的效应在哪些取值上和主取值符号相反。agent 用不用这几行，在真跑里量。

### 3.17 每类分析读什么、为什么

上面的规则用到每一类分析上，定下了几个值得一次说清的读数。每一个都写在量自己的定义里、带出处；这一节说资产集为什么这样读。

**各类共通。**

- 分支是输入的分叉（几个位点集、几个边界集、几类 loop），在一次调用里读、每个分支都有名字，Result 要求每个分支都给答案：这是 across 读数在输入这一侧的形式。`site_pair_contacts` 默认读每个集合都有的位点（`site_sets_combine: shared`；`any` 读它们的并集）；用 `each` 时把每个位点集单独读、放在共有位点旁边（`by_site_set` 表，Result 最前面几行并排列出各集），用 `main_set=<集合>` 时那个集合作主读数、共有位点并排；`genes_near_boundaries` 用 `boundary_sets` 以同样的基因和种子读几个检验集。一次调用里检验几个集合的量一起校正：`genes_near_boundaries` 在每个基因定位点和距离上把每个 p 跨集合校正（Holm），所以多读几个集合换不来更小的 p。
- 随设计变严的规则，在两个样本和十四个样本上回答的是不同的问题：只在每个样本都同意时才计的类，样本多时只剩很少的 bin，所以那里份额小不等于没有变化。这样的读数是它自己问题的 `also` 读数；主读数是不随样本数缩小的那个（每个条件均值的符号），旁边带一个和样本自身变异比的判据。
- 有自己本底的值（同一条件各图之间的同一读数、两个重复互相漏掉的部分），把本底声明为这个值要对着读的数（`against`），页面把它印在值的那句里：本底放在第三列末尾时，agent 的回答里没写它。
- 有序的系列（阶段、时间点：登记的 `series: {time: <field>}`）由 compare 的 `order` 读数来读，趋势和各步在同一刻度上、按分层给出，不另写查询；比较参照和其他条件的查询把它当作自己的主读数。
- 用同一条件两张图之间的差做的参照线（尺子），要和它评判的变化同一口径：一张图对一张图，在同样长度的游程或窗口上，而不是对全基因组扫一遍得到的最大值。
- 读数用的像素在被比较的图之间不同时（一张图遮掉、另一张图读的 bin），读数在每张图自己的像素上和每张图都有的像素上（`common_mask`，作为 `mask=` 传入）各给一次、并排：变化该在哪套像素上读，数据定不下来。`common_mask` 对已经归一化存储的图用 `weight=NONE`，这时一行没有接触的 bin 被遮掉。

**接触衰减和全基因组比值。**

- 三种计数口径，各答各的问题。曲线和斜率读每个有效像素的 balanced 接触。曲线后段的极大（有丝分裂的第二对角线）读每个可能配对的 raw 计数，带它相对局部散布的突出程度；散布为零时，页面写比值算不出。份额和分位在同一权重掩码下读 raw 计数。balanced 的 cis 对 trans 比值需要全基因组权重：只在 cis 上平衡的权重下留空并写明原因。
- 斜率区间是不同的尺度，不是同一斜率的几种估计（0.1-1 Mb 在环的范围内，1-10 Mb 在区室之间，10 Mb 以外）；一个变化可以让一个尺度变平、另一个变陡，所以问题涉及的每个尺度都要读。
- DLR 和 ICF 照 HOMER：固定 bin，在选定范围上按覆盖归一计数（`counting=raw` 即 HOMER 的 `-raw`）；两者都和 HOMER 逐 bin 对过。OCI 按读对的两端计数，平滑窗口两端都包含，和 SeqMonk 的探针平滑一样。

**边界和结构域。**

- 固定边界处的绝缘，对分数的染色体均值读（主深度），也对边界自己在一个窗口内的两侧读（局部谷，cooltools 读边界强度的方式）；深度等于局部谷减去侧翼水平，侧翼水平和普通 bin 上的局部谷（它的底）一起印出。结构域周围的接触增减时，两者会分开。
- 恢复按固定位置逐个边界读，不按调用：每个边界的谷从基线条件起的增益，占参照条件增益的份额（没有基线时用终点比值），在 1/3 和 2/3 切开、旁边加 1/2 这一刀，每个份额带染色体块区间，并和参照条件一张图对它其他图给出的数比。没有发表的阈值能定这一刀，所以三档切分本身就是读数。谷对两侧读（两侧都高过边界：它是否又把两个结构域隔开），旁边对一侧上升的侧翼读（ΔIS 形式：那里是否回来了一个绝缘台阶），各在轨道窗口和 `window_beside` 上读；两者可能把一个边界放进不同的档，Result 写明它们在哪里分开。条件是否还能调出这个边界是另一个问题（`boundary_consensus_retention`），它给 B 缺少的 A 的边界份额，带上界（附近没有 B 的共识边界）、下界（B 完全没有调出）和逐重复的份额。
- 全基因组平衡和逐染色体平衡让 cis 值稍有变化，并决定 trans 读数，所以 `map_weights` 的范围是一个决策：被比较的图用同一种平衡读，trans 读数要全基因组权重。读平衡后 trans 接触的量声明哪些调用这样读（`balanced_trans`）；只有这些调用在全基因组 ICE 没有收敛时得到平衡门。
- 读的染色体是常染色体和 X（`all_nuclear`，不含 Y、M 和未定位片段），和流程里的插入那一步、环类的量一样。X 在图里的份额随性别、细胞类型和失活 X 变，所以把几条染色体合成一个数的读数，常染色体和 X 各给一行（`parts.tsv`，`chromosome_parts`），每张图的 X 剂量（X 对常染色体的 cis 接触比）作为事实印出；剂量上不设阈值、不下判断，常染色体那一行就是不含 X 的读数。有这一读数的量都用同一个形式：主读数旁一条常染色体读数（`where: {part: autosomes}`），X（或 Z）是自己的读数，其余分部只在 `parts.tsv` 里。短到放不下拟合区间的分部保留它的行，格子留空，原因写在旁边。把两次调用的对象接在一起读的量，只读两次都读过的染色体（`joined_inputs`），并写出丢了哪些。

**区室。**

- 两个问题，两个薄查询：`compartment_switching`（哪些 bin 换号）和 `compartment_segregation`（A 和 B 分得多开）；`compartment_comparison` 在一次调用里两个都跑。每个都返回决策页（门槛、读数、分岔；核心库的 `docs/interaction-design.md`），在 `queries/_compartments.py` 里用它的量已经给出的门槛和读数搭起来，没有自己的回答文字，也没有一串重读（series）。
- 哪个向量是 A/B，对着三个锚点读。GC 和基因密度（`genes=`）是物种先验；另外两个不需要：全基因组 trans 本征向量（`trans_anchor`，`axis=trans`：A 是在其他染色体上和 A 接触的那一侧），和一条参照轨道（`reference_track=`，`axis=reference`：每张被比较的图取最像同一条合并基线的向量，所以换区比的是同一个模式）。`axes.tsv` 给出每个区域的向量对每个锚点的相关。查询读 `compartment_eigenvector` 的轴，不另跑别的轴：`e1_concordance` 点出被比较图的轴和参照图的轴是不同结构的区域（两者之间 r^2 不到 0.5，而其中一个和另一张图的另一个主向量的 r^2 过了 0.5），把它们排除在每个计数之外，页面上一行。
- 一个区域的轴上，有一侧的 bin 少于 `one_sided_share`（十分之一）时，那不是棋盘格，而是整条臂的趋势、拷贝数块，或那里没有模式的图：这是有效性问题（`regions_one_sided`），那里的 A/B 读数是拿一侧去比寥寥几个 bin。
- 一个样本的全基因组 E1 和参照样本的 E1 共有的方差不到 16 %（Pearson r 不超过 0.4，一个暂定的切点，它的 `when_source` 写明出处）时，它不再跟随参照的模式：它的符号变化不当作换区读，旁边印出它的标签的 Cohen's kappa。每个条件样本都是这样，或者每个都在对半拆分上以偶然水平换区时，查询的门说明不为它们读换区，改读参照固定类上的强度。
- 每边一张图时，`halves=`（compartment_split_half 结果，`input_tables`）把两半上同向换区的 bin 和参照类内的偶然数（每个方向 n·p1·p2）比；落在它单侧 5 % 二项散布之内的计数是噪声，在偶然水平上换区的样本在任何轴上都不给方向。
- 尺子是同一条件内同一单位的文库（`same_unit` 对）：它们的 r 和换区比例，是一对条件要对着读的。跨条件的单位（一个供体）是配对设计，不是尺子。
- 换区按条件均值 E1 读，每个 bin 都算，按起始类分开：参照上是 A（B）的 bin 里，保留的份额和换走的份额，两类分开给，因为它们大小不同。下面是判据：每个样本对参照样本（自己和自己的单位除外），在设计上检验。每个样本都显示的换区是上面那种变严的规则，是 `also` 读数。`regions=` 和 `min_delta=` 读给定区间内外、以及只算移动至少 `min_delta` 的 bin 时的条件均值换区和方向（`scoped_switching.tsv`）：符号变化集中在 E1 接近 0 的地方，所以所有换区的方向和大幅移动的方向可能不同。
- 鞍图强度在每张图自己的 E1 上读，也在两个条件合并的一张图的 E1 上读（没有哪个条件单独选定的类）；参照类偏向参照。`class_set=both` 时页面给出三行强度（自身类、合并、参照的固定类），方向和主读数相反的那一行在第三列写明。强度随深度上升：查询默认不抽样，被比较的图相差 4 倍及以上时页面会说；`depth_draws=1` 把自身类强度在抽到最低 cis 接触的图上重算，作为全深度旁边的一行（`differs by depth`）。在量上它是深度匹配的零假设对照：作为结果对象给的轨道或类输入在抽样后的图上重算，作为文件给的保持全深度的类。自身 E1 的角对另一半 reads 上选出的角，符号不同时是一个 settled 分岔：held-out 的方向在它自己的证据成立时采用，否则算没有差别。
- 变化落在区室的哪里，在段上读：同一类的游程、两头都碰到另一类（`compartment_segments`），每段切成等份，中间的是中心、外侧的是边缘。`compartment_segment_change` 在每个样本 reads 的一个随机半份上合并划段，用另一半在段上读每个样本（再反过来），所以没有哪段是在读它的数据上选出来的；别的切法和段长在同一次调用里 across 读，整类的变化排在最前。

**Loop 和位点对。**

- loop 用 cooltools dots 在 10 和 25 kb 叫环（缺层时取 4–28 kb 内最近的共用层），不同层照 HiCCUPS 合并各层的办法用种子规则合在一起（`loop_calls`）；Juicer HiCCUPS（实验室流程的叫环器）是另一种做法，代价（GPU、Juicer pre）写在页面上。叫出的 loop 数只在同一个叫环器、同一组层之间比。每个样本都在上面读的固定集合（`reference_loops`）默认是各条件叫环的并集，每个条件的重复先合成一张图再叫（每个条件、每层一个缓存的 `loop_calls` 作业）。各图贡献可能不等。即使所有图都参加了选择，也要看每张图的选择份额，并在各自叫出的环上比较同一变化（`by_set.tsv`）。每个对比都给出方向一致还是取决于集合的读数。参照条件的叫环和条件特有的叫环是另外两种集合。只做一次的集合在等深下照原样读（`equal_depth_branch: as_given`）。
- 变化在 loop 的哪个窗口（调出的像素，还是它周围的窗口）放在主读数旁边读：中心周围 `center_window` 个像素、有的量给的单个中心像素，以及中心对它自己的甜甜圈（`center_over_donut`，HiCCUPS 的核；loop 的放在 More 里，位点对的放在主读数旁边）。位点对的主读数是对同间距上自己的平移拷贝读的，旁边是对距离期望的读数，再按间距分类（对数尺度上等分、近的在前）、按结构域内和跨结构域分开读：近的和远的对可能变得不一样。这些是尺度和子集，不是同一个读数的不同选法。位点带 CTCF 基序方向时，读的是相向的对（`motif_class: auto`）；没有方向时读全部对。
- 条纹在两个窗口上读：长窗口（`flank`）上读它伸多远，短窗口（`near_flank`）上读锚点附近有多强，因为条纹可以在锚点附近变强、在远处变短。
- 「变弱的对象」有三种定义，数据定不下选哪个：任何下降、至少 `min_fold` 的下降、或计数检验在 FDR 下调出的下降（`object_change`）；三种一起印。单个 loop 的恢复（`loop_recovery`）同样按三种数（回来一点、至少一半、全回），只用一种分母：这一组里三个值都有的全部 loop，各带染色体块区间：最松的那种把单个 loop 读数的噪声也算进去了。loop 是在被读的图上挑出来的时，恢复比例挪到主读数旁边，主读数留空并写明原因。
- cooltools 0.7.0 不接受除法式的平衡权重（4DN 存的 KR、VC 和 VC_SQRT 列），所以基于它的期望值的量（pileup、观测/期望）读存的 ICE 权重或不用权重；平衡后接触的总数按除法读这样的列，和 cooler 一样。
- 从轨道做出的位点集（`track_peaks`，MACS3）在一组倍数阈值的每一个上都读，放在主阈值旁边；在位点上读的计数随集合变，每个阈值的集合都是别的量能读的文件。

**核内组织。**

- 拟独立将染色体 trans 表的对角固定为零，并拟合 trans 边际。设 `N` 为 trans 总量，
  `s_i = T_i/(2N)`。无序非对角染色体对的乘积期望合计为 `N × (1 − Σ s_i²)`。乘以括号内项的倒数
  将总量换算到 `N`。逐对 O/E 的差异取决于拟合后的边际。先读组，再读逐对区间。最大落差的区间在半、主、倍三档
  块长下都高于零才划出边界。支持状态随块长而变时，三档读数在排序旁显示。
- 区间类匹配按同一批类内机会数给类内均值和类外均值加权。某层缺类外支持时，两侧在该层都剔除。
  支持份额给出保留的比例。共用遮盖改变读数所用的像素，两套像素使用同一张图自身的期望。
  `weight=NONE` 时，整行没有有限非零存储信号的 bin 按缺失处理。
- 指定区域的每 Mb 端点数控制所选 bin 的跨度。trans 端点除以全部端点，回答在考虑当地端点覆盖后有多少份额来自 trans。
  同一量将区域覆盖与全图所有 bin 的覆盖并列。整图的 trans 与长程 cis 比及短程 cis 份额要求 bin 不粗于 20 kb。
  区域端点读数给出网格上实际采用的 bin 起点间距切点。
- 区域对各读数用相同的合格像素，给定遮盖时在共用像素上读。稀疏地标的核心像素被遮至少四分之一时，
  页面给出跨染色体核心和扩窗两行。生成的扩窗行一直可在类表中读取。地标按类自动生成跨染色体对，
  仅适用于输入区间数不超过所选染色体数两倍的类。超过上限时保留 cis 框，并可用 BEDPE 指定 trans 对。
- 区域对的份额在每个框内按无序的存储 bin 对计一次，再按窗口对相加。其分母用相同范围、遮盖和对角线排除规则。
  两列可读份额都限于 O/E 可读的对。O/E 使用整个矩形，因此窗口重叠时，两种口径的权重可能有别。
- 对分相图，跨样本比较同一登记拷贝，在样本内的相同参考位点读两份拷贝。保留 contig 名及活动标签。
  登记拷贝之间的存储接触数为零时查图的构建说明。
- 找加入一组锚点的区域的扫描（`anchor_set_partners`），把每段增益窗口的游程和两个参照比：窗口分块打乱给出的最好游程（块长取增益沿染色体的积分相关长度，挖掉最高的几段），以及同一条件两张图在同样长度的游程上相差多少的尺子（取游程本身上的差和这个长度所有放置位置上的第 95 百分位数中较大的一个；这些放置位置上的最大值放在旁边作严格线）。窗口宽度的一半和两倍在同一次调用里读，两套像素下都读，并写出游程在其中几种下过线。

## 4. 从头到尾拆一个量：`expression_by_compartment`

这个量篇幅不大，却用到了大部分规则。它问的是：A compartment 里的基因，表达量（或任何每基因的值）是否高于 B compartment 里的基因。

**身份和定位。**

```yaml
name: expression_by_compartment
keywords: [object_association, compartments]
question: 'Whether genes in A bins have higher expression (or any per-gene value) than genes in B bins, per sample, with a position-preserving null beside the usual test.'
not_for: 'Expression change where bins switch: expression_change_by_compartment_switch; signals that are not per gene: signal_by_class.'
```

`not_for` 把两个最容易混淆的问题指到各自的量。这就是「一个名字一个意思」：compartment 切换的问题是另一个量，不是按基因的信号也是另一个量。

**它算什么。** `says` 一段定义了这个量、它的单位和方向。基因按 TSS 所在的 bin 定位。量给出每类的 n、均值和中位数，A − B 的差，双侧 Mann-Whitney U，以及 auc = P(A > B) + P(tie)/2。旁边是置换 p 和分块区间。

**read-first 注意事项。** `read_first` 有两条。第一条先写常用检验和它唯一的假设，再写保持位置的读数，最后写两者不一致时报告哪个、为什么。第二条讲数据本身的性质："Many zero values (ties) raise auc; read the medians with it."。接着是方法说明那一行和读数：

```yaml
readings:
  change: true
  main: {column: median_difference, answers: 'per gene: median value of the class''s genes minus the other class''s (auc beside it, with md_block_low/high and p beside p_perm)'}
  beside:
    - {column: bin_median_difference, answers: 'per bin: ...', differs_by: 'the unit: one gene, or one bin ...'}
methods: [genomic_objects_not_independent]
```

主读数带着分块区间，它不随相邻基因之间的相关而变；假设独立的 p 会变，所以把它印在置换 p 旁边。

**输入和镜像。** `track` 是这个样本来自 `compartment_eigenvector` 的 E1 表，或任何分类表。`genes` 是 GTF/GFF 或基因表。`values` 可选。配方 `gene_classes.py` 在 `custardpy-3.6.1` 里运行。量要读染色体臂表（`references: [arms]`），因为分块用的就是染色体臂。

**输出。** 每一列都在定义处说明。帮助读懂数字的列也是输出的一部分：

```yaml
perm_z_sd: 'sd of z over the shifts: above 1 = neighbour dependence widens the exchangeable null by that factor'
n_blocks: 'arms (or chromosomes) holding genes of the two classes'
```

`summary.columns` 列出进入 `values.tsv` 的列（每个样本一行），这样 `compare` 就能跨样本检验。

**参数。** 每个参数都有级别和出处：

- `mode` 是 locked，因为换一种模式就是另一个量；
- `classes` 是 convention（E1 的正负号，Lieberman-Aiden et al. 2009），`labels` 用于亚 compartment 这类划分；
- `value_column` 由问题决定；
- `permutation` 和 `bootstrap_blocks` 是带出处的 convention（regioneR、GSC），`none` 和 `chrom` 是备选，各有一句说明；
- `permutations` 和 `seed` 写明 "library:" 和理由。

**局限、出处、历史、参考。** `limits` 写明这个数字不测什么：非空间性的相关（比如分布在多条染色体上的基因家族）仍留在 p_perm 里；分块少时区间粗糙；基因只按 TSS 定位。加上置换和分块区间，是因为在记录过的分析里，每次运行都在这张表上自己搭一个空间检验，各不相同。`reference:` 写明它对照过的 cooltools 和 regioneR 运行。

**成本。** `cost: {cores: 1, minutes_per_sample_100kb: 0.3}`。实际一次调用含 1,000 次抽样，用 5–7 秒。

按这个顺序读（`question`、`says`、`read_first` 和 `readings`、question 级参数、输出），这份定义能告诉作者：做了哪些决定，谁做的，为什么。它也告诉 agent 以哪个读数为主。

## 5. 换来了什么，以及证据的局限

下面的数字都来自开发题，大多数是每题一次运行。留出题还没有在这些改动上跑过。

**自己写的统计代码。** 把方法说明和三种读数加进关联类量之后，跑了四道开发题，每题一次。其中三道题，agent 用上了新读数，自己写的统计代码少了：

| 题 | 之前自己写的统计代码 | 之后 |
|---|---|---|
| 第一道 | 约 143 行 | 约 40 行 |
| 第二道 | 约 102 行 | 约 5 行 |
| 第三道 | 约 300 行 | 约 0 行 |

第四道题，agent 一开始没有调用关联类量，照样自己写检验，约 100 行。家族改动让 `feature_association` 出现在它面前之后，agent 用上了它，写了约 80 行。每个数字都只来自一次运行。

**这些读数会不会改变结论。** 我们按 agent 自己当时的参数，回放了对这五个量的全部 68 次记录调用：

- 常用 p 在全部 761 行里都复现了；
- 在 0.05 水平上，常用 p 和 p_perm 的显著性在 47 行里不一致，约 6%；
- 这些行除一行外，都是常用 p 显著而 p_perm 不显著，而且都是全基因组表格里小类别的弱关联；
- 唯一反方向的一行，正是卡片现在会提醒的「零分布偏离中心」的情况；
- agent 据以作答的那些大效应，一个都没变；
- 置换零分布比「可交换」假设下的零分布宽：切换检验的中位倍数是 1.15，全基因组 compartment 表格是 2.2–2.4（最高 4.7）。

所以这些读数很少改变主结论。它们守住的是弱的那几行，并取代了手写的检验。这些是回放，不是新的运行。

**试点题上的分数。** 边界题之前六次运行得分 75.8–76.6，每次都因为没跑变化类型工具而被封顶。独自做的 coding agent 在更早一批的三次运行里都得 75.8，这三次没有为这次改动重跑。用边界查询的第一次运行里，agent 因为 3.12 节说的成本措辞丢掉了 TADCompare 分支，分数仍是 76.6。补上分支成本和家族改动之后，那次运行跑完了整个默认流程，得 97.5。其他试点题的变化是 +0.3、−0.6、0、−0.9。这些都是单次运行，这么大的差异在判分噪声之内。97.5 来自一起合进去的两项改动（查询的修复和家族），没法拆开算各自的贡献。

**找到需要的资产。** 我们在四道题上回放了 agent 自己写过的 77 条 `find` 文本，对照 79 个「某次运行需要某个资产」的情形。这里的资产，是判分人点名的，或者同题其他运行用过的。资产那句有区分度的话，在家族改动之前有 37/79 次送到了 agent 面前，改动之后是 77/79。这是对记录文本的回放，不是新的运行。在随后的运行里，有一道题 agent 用了 87 条命令，上一次是 136 条。这只是一次运行。

**库包下读数时的可复现性。** 库把整个读数（连同零分布）都包下来的地方，各次运行完全一致：每次运行都是同一个作业哈希，或者判出的可复现性 5 分（满分 5），而 coding agent 是 1 分。更早有一批配对比较，用的是运行时的较早版本对 coding agent，三道题、每题三次。引擎在各次运行之间、各台机器之间完全一致。coding agent 在 9 次运行里有 3 次用了审稿人会拒绝的方法，或者下了超出证据的结论，而且一次都没有自己指出来。两边都把每个大效应答对了。资产集最新的这些改动，还没有配对比较。

## 6. 代价和未解决的问题

**运行时间。** 置换给大多数调用增加几秒钟。`signal_by_class` 每个检验行多约 2 秒（18 × 5 的表从 1 分钟变成 4 分钟）。`site_track_profile` 在 9 万个位点上多约 2.7 分钟。两者都写在各自的 `cost` 里。边界查询冷启动实测 36–49 分钟，取决于图的数量和机器，大部分时间花在 TADCompare、DI-HMM 和等深度抽样上。热启动重跑很快，但一个分析的第一次调用要付全部成本。

**页面变长。** 加上家族表格后，`find` 页面的中位长度从约 3,400 字符增加到约 8,400，最长约 11,500，阅读量是原来的三倍；后来由三步检索（3.14）取代。每把一个读数提到首屏，首屏就长一点。

**进首屏的读数有选择偏差。** 读数被提到首屏，是因为开发题需要它们。这有风险：资产集可能慢慢把页面拟合到评测题上。我们坚持的规矩是，一个读数只有同时满足下面四条，才能进首屏：

- 它是有出处的标准读数；
- 每次调用都会算，而不是只对某些输入才算；
- 措辞不是答案的样子；
- 它服务一种请求，而不是某一道题。

这条规矩靠审查执行，没有检查脚本。

**agent 只报告首屏的一部分。** agent 现在能找到并算出正确的读数，但报告的内容常常比「旁边一起报告」那几行要窄：

- 有一道题，它漏掉了一条印出来的提醒（排序取决于 caller），也漏掉了单一类型边界的 held-out 读数；
- 另一道题，held-out 那一列就在旁边，它报告的却是自己图内的强度；
- 第三道题，每个条件只有一个文库，它仍把一个基因层面的 q 当作发现放在开头，尽管适用范围那一行写明了不该这样读。

改进页面文字还没有解决这个问题。一个能把「旁边一起报告」的内容带进回答里的通用提示，还没有设计出来。

**经过验证的步骤太慢，会把 agent 推离验证路径。** 当某个经过验证的步骤很慢（比如在稀疏数据上，对抽样或拆半后的图做内存内的平衡），agent 会把配方抄进自己的脚本里提速。这时它的数字来自那份拷贝。科学上没变，但结果已经不是验证过的那一个了。在这个窄的意义上，速度也是正确性问题。

**「哪个读数不随什么而变」是强弱不一的主张**（见 3.8）。没有审计说明哪些主张带着数字。

**参考运行不会自动重跑。** 量改动时，由作者自己重跑。

## 7. 新增一个量：简短清单

这里的每一项在 [AUTHORING.md](AUTHORING.zh.md) 里都有详细规定。这份清单只是思考的顺序。

1. **先查。** 用 `hic list` 和 `hic describe`。扩展一个已经在做这种分析的量，好过新加一个邻居。
2. **它是一个量吗？** 换了算法或深度规则，就是另一个量。另一个在容差内一致的工具，是一个选项。
3. **在登记过的镜像里调用标准工具。** 直接用这个工具算出参考，交给维护者存下来，在 `reference:` 下写明工具和版本。
4. **每个参数都给级别、出处和默认值**，每个其他取值都配一句话。含义共通的地方用 `parameters.yaml` 的文字。没有外部出处时，写 "library:" 和理由。
5. **自己掌握输入的设置。** 用 `resolution` 默认值、`inputs_at`，以及带出处的 `depth_sensitive`。
6. **把设计事实打印出来。** 凡是不在单位上算的 p，都声明 `p_counts`。不用判定词。比较交给 `compare`。
7. **首屏最后写**：`says`，最多两条 `read_first`，你能为之辩护的 `readings:`（或老的 `robust` 一行），关键参数上的 `decision:`；适用某份方法说明时，加上 `methods:`。
8. **给它定位**：`keywords`、`question`、`not_for`。
9. **写明 `cost`**，改了哪个默认值都给出它的出处。
10. **加它的测试行**：在 `tests/cases.yaml` 里用一个小输入加一行，和标准工具比过，再跑改动碰到的测试（`scripts/test/integration.sh <images> <core> -k ...`）。资产集里不放数据集名、题号、实验室路径和已发表的结论（靠审查，没有检查）。
