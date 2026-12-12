---
title: "例子"
status: current
source: "docs/examples.md (git blob 67fedbdf3ada)"
---

> 中文镜像，以英文原文 `docs/examples.md` 为准（git blob 67fedbdf3ada，2026-12-12 翻译）。原文改了，这份同一个提交跟着改；`python3 scripts/docs/zh_status.py` 列出过期的镜像。图在英文页上。

# 例子

每一节是你可能会问的一件事，照一次真实的 Claude Code session 记下：说了什么、agent 做了什么、图、怎么读、HiCAgent 指出了什么。第一节用[示例图](../your-data.md#example-data)；其余几节用十张已发表的人 RPE-1 细胞 Hi-C 图（三个对照，RAD21、NIPBL 和 CTCF 的敲低；Nakato et al. 2023, Nat Commun 14:5647）。每张图的说明写了它是在什么上算的：这些都是每次调用几分钟的第一眼。

/// details | 关于这些 session 和图

RPE 图由实验室的 CustardPy 流程生成：三个对照，RAD21（三个）、NIPBL（两个）和 CTCF（两个）的敲低，每个敲低和同一批的一个对照一起做。图就是这两个 session 自己的图：同样的绘图代码、同样的表格，按这一页调整了大小。括号里的名字是 agent 运行的分析；提问时用不着。全基因组的版本是去掉限制的同一个调用，十张整图要几十分钟到一小时。

///

## 处理和对照之间什么变了

```text
Register the two example maps at https://hicagent.japaneast.cloudapp.azure.com/data/demo/dRAD21_UT.mm10.mapq_30.mcool and https://hicagent.japaneast.cloudapp.azure.com/data/demo/dRAD21_IAA.mm10.mapq_30.mcool (RAD21 degron mouse ES cells, untreated UT and auxin IAA, mm10) as demo_rad21, then tell me what changes when cohesin is removed.
```

agent 登记了两张图，运行了区室和 TAD 边界的复合分析，在两张图上各叫环并在两张图上都读，测了接触衰减；因为两张图深度相差 3.8 倍，区室分析在等深度下做。session 页面画出的图里有环的 pileup：两张示例图任一张上叫出的 858 个环（chr1 和 chr12，10 kb），在每张图上按各自的期望值堆叠，再加 log2 比值。没有黏连蛋白时中心的富集减半（2.93 → 1.46），比值图里的蓝色十字是环的条纹随之变淡。

**HiCAgent 指出了什么：** 每个条件一张图，所以这些数是两张图之间的差别，没有检验；边界在未处理的图上叫出又在它上面读，偏向那张图。**下一步：** "How does contact frequency fall with distance in the two? Show me the curves."（图在[快速开始](quickstart.zh.md)）。

要指定参照布局，只在参照样本上做 `compartment_baseline`，把结果作为 `track=` 传给跨条件的 `compartment_strength`。表里把该布局上的强度和 `strength_own` 按全深度并排给出。登记的时间序列传自身 E1 时还可给出 `strength_pooled`。区室查询设 `depth_draws=1` 时，自身和留出强度都按染色体匹配参照和主比较条件。把 `strength_heldout_equal_depth` 与 `strength_heldout` 对照。两条件的目标旁还给全部图的目标。其他条件仍用全深度。

有重复时，分别以起始平均 E1 符号和起始全部样本一致的 A 或 B 类 bin 为分母看保留率。混合结果会拉低一致保留率。一致转换计数要求两边分别同号。看各染色体的 r 范围和最低的一对。

## 文库和重复

```text
I have Hi-C of RPE cells (hg38) with cohesin-related knockdowns, processed with CustardPy. The output folders
are in <CustardPyResults>/Cooler_hg38/. I want to work with ten of them: Control_1, Control_3, Control_4,
Rad21KD_1, Rad21KD_2, Rad21KD_3, NIPBLKD_1, NIPBLKD_2, CTCFKD_1, CTCFKD_2. Each replicate is an independent
siRNA experiment, made alongside a control of the same batch: Rad21KD_1/2/3 with Control_1/3/4, NIPBLKD_1/2
and CTCFKD_1/2 with Control_1 and Control_4. Please don't copy or change anything in those folders.
Does any library look off (depth, duplicates, cis/trans), and do the replicates agree? I'd like a clustered
similarity heatmap of all ten maps.
```

agent 就地把十张图登记为生物学重复；登记在每张图旁边找到了流程的质控和环的调用结果。它打印出样本、条件和重复供你核对，并把每个样本的批次和配对对照写进登记。然后读流程的质控（`library_batches`）、每张图的深度（`map_depth`）和每一对图的相似度（`replicate_scc`）。质控表见英文页：有效 pair 262–344 M；批次 3 的重复率 11–13%，其他 2–5%；批次 1 的 cis 比例在每个条件里都更高。

相似度热图：500 kb、常染色体上每一对图的 HiCRep SCC，每张图先抽到最浅那张的深度（十张图 6 分钟）；按 1 − SCC 聚类。每个条件的重复先聚在一起；树的两边分别是对照加 CTCF 敲低，和 RAD21 加 NIPBL 敲低。

怎么读：一张图并进别的条件的分支，或在所有图之后才并入树，就是要查的那张；这里没有。有两对到 0.99（Control_3 和 Control_4，Rad21KD_2 和 Rad21KD_3），所以批次 3 和 4 表现得像一批。500 kb 下相似度反映的是区室和大尺度结构，看不到结构域和环，而 CTCF 敲低恰恰作用在那里。

**HiCAgent 指出了什么：** 批次 3 的重复率 11–13%、其他 2–5%，批次 1 的 cis 比例在每个条件里都更高：这是文库批次，所以每个样本的批次写进了登记，比较时敲低和它自己的对照配对。**下一步：** 十张图 100 kb 的相似度（约 45 分钟）。

## 一个区域和它的曲线

```text
Show me chr21:24-32 Mb in all four conditions, with the insulation and compartment tracks under the maps
and the ratio to control. Use one replicate per condition, the batch-1 set.
```

agent 用批次 1 的四张图画出这个区域（`contact_map`、`contact_map_ratio`），每张图用自己的深度，并算出 chr21 的绝缘和区室（E1）曲线（`insulation_track`、`compartment_eigenvector`）。图：chr21:24–32 Mb，25 kb，每个条件一张批次 1 的图（平衡后的接触，各自深度），下面是同样四张图的绝缘和 E1 曲线。没有 RAD21 或 NIPBL 时，对角线上的结构域变淡，26.8 和 29 Mb 处的绝缘低谷（结构域边界）变浅；没有 CTCF 时结构域大多还在，26.8 Mb 的边界变弱；E1 曲线（区室）几乎不动。每个条件一张图：这些是这四张图之间的差别。

怎么读：结构域边界是三角形一角下方绝缘曲线的低谷；区室变化是某个条件里 E1 变号的一段。session 页面还画出每个敲低对对照的比值，观察值和观察值/期望值各一张。

**HiCAgent 指出了什么：** 每个条件一张图，所以这是这四张图之间的差别。把十张图按条件合并来画，要先合并并重新平衡每个条件的整张图（四个条件约一小时）；每个条件一张图就都不用。**下一步：** "Which boundaries depend on cohesin and which on CTCF, genome-wide?"（`boundary_comparison`）。

这四张接触图来自调用 12，25 kb 绝缘轨道来自调用 5，100 kb E1 来自调用 4。同一会话里后算轨道时，运行 `hic figure render region_tracks 12`。显式指定的轨道调用对相应的量优先。报告保留保存时的图。

## 边界、域和区间

`boundary_comparison` 默认绝缘窗口为 500,000 bp。单重复漏检与同条件内的漏检比较，所有重复形成的共识之间的共享率另有分母。合并的 TADCompare 份额描述合并图。设计允许时，用 `tadcompare=pooled+units` 看同条件范围。

例如四张 50 kb 小鼠胚胎干细胞图上，2,042 个固定域的域内与域间 O/E 之比按单位比较变化 −0.0357（p = 0.333）。各图等权时变化 −2.14%。六个距离带与这个描述性变化同向，反向的 8–16 Mb 带（+0.543）占权重的 0.021%。各带可用图数可能较少。逐图行会指出与设计效应反向的情况。`domain_rescaled_pileup` 的 `domain_over_flank` 是每张图上两个算术均值的比。

要在同一个完成的 `reference_boundaries` 结果里查两个位置，把 `ref` 设为结果目录。

```bash
hic measure reference_boundaries chandra_wi38 mode=lookup locus=18:58700000 reference="$ref"
hic measure reference_boundaries chandra_wi38 mode=lookup locus=chr18:58700000-67700000 reference="$ref"
```

坐标以 bp 计，从 0 起，区间左闭右开。每次查找有自己的 `containing.tsv`，共用全表。不传 `reference=` 时，在 lookup 模式下重复给同样的样本和设置，首次查找可以生成参照。

- 绝缘 `center` 为负或正，表示跨过这个 bin 的接触少于或多于染色体基准。`center_minus_flank` 对照两侧。边界强度看局部最低点的突出程度（Li、Otsu 或数值阈值）或过零处的 delta 强度（`crane_delta`）。边界位点表带有筛选规则时剖面才写调用方法。
- `site_track_profile` 看区间主体均值用 `mode=scale_regions grid=site`，`grid=track_bins` 配 `mode=reference_point`。它的 `compare_to` 和 `anchor_overlap` 的 `against` 分别数坐标完全相同和至少重叠 1 bp（含完全相同）的行。环的两端要命中同一条背景环。
- `interval_class_contacts` 默认 `end_background_above=0.5`，有一类在最近末端带内的有效 bin 比例严格大于一半才显示背景。设 0 时有正份额就显示，设 1 隐藏。
- `oci_feature_association` 的变化看 `paired.tsv` 和 `figures/oci_change.png`。`by_sample` 看单个样本的 OCI 水平与特征的相关。

## 用盘上已有的环

```text
Are the control loops weaker after each knockdown? Use the loops CustardPy already called on the controls
(they are in the loops/ folders), don't call new ones. Show me the pile-up, control against each knockdown.
If the whole genome is slow, a couple of chromosomes is fine; tell me what it was computed on.
```

agent 把 CustardPy 在三个对照上叫出的 HiCCUPS 环合成一组 12,600 个（`reference_loops`），在 chr1–chr3 上（其中 3,004 个落在这里）读了全部十张图（`loop_strength`）。图：10 kb，每张图按自己的期望值堆叠，每个条件一格（上方是各重复的值），再加每个敲低对对照的比值。中心从对照的 2.5–2.8 降到没有 RAD21 或 NIPBL 时的 1.3–1.6，没有 CTCF 时的 1.8–1.9。

怎么读：中心对周围是环的富集；比值图里中心的蓝色是环本身的损失，蓝色十字是环的条纹。每一格都除以自己那张图的期望值，所以接触随距离的衰减变化已经除掉了。

**HiCAgent 指出了什么：** 这些环是在对照图上叫出的，偏向看到下降；agent 在批次 1 的图上读了 Control_3 和 Control_4 叫出的环（它们不是在这些图上选出的），下降依然在（在 Control_3 的环上，这组更强：Control_1 3.27，Rad21KD_1 1.52）。RAD21 三对、NIPBL 和 CTCF 两对，配对检验能给出的最小 p 是 0.25 或 0.5，所以页面报告效应并给出这个下限，而不是低于 0.05 的 p。**下一步：** 同样的调用跑全基因组，并按环的长度分开。

## 带走

```text
Write the methods for what we ran today, and make a page I can send to a colleague.
```

agent 对这个 session 运行了 `hic methods`，据它和结果页写出方法。草稿不列这个 session 没用到的东西：叫环的设置（环来自 CustardPy 的列表），以及失败或被停掉的调用。该发的页面是 `hic report <session> --public` 用 session 记录生成的那个，不含你的路径和 agent 的步骤；agent 会把你指向它。[这个 session 的页面](https://hicagent.japaneast.cloudapp.azure.com/example/rpe-knockdowns/report.html)就是这样生成的。
