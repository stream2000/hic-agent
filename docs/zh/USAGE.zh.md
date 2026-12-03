---
title: "验证过的 Hi-C 分析：`hic` 与 `import hicrun`"
status: current
source: "src/hicrun/USAGE.md (git blob 6abc8a8e0611)"
---

> 中文镜像，以英文原文 `src/hicrun/USAGE.md` 为准（git blob 6abc8a8e0611，2026-12-02 翻译）。原文改了，这份同一个提交跟着改；`python3 scripts/docs/zh_status.py` 列出过期的镜像。

# 验证过的 Hi-C 分析：`hic` 与 `import hicrun`

这个库提供经过验证的 Hi-C 分析，底层调用 `/opt/images` 中的标准工具。做同类分析前，优先用它们：

- **查询（Query）**：端到端回答一类问题的量与比较的固定组合（如比较 A/B 区室）。
- **量（Measure）**：一个明确定义的指标，在登记镜像中计算，附有默认值、来源与局限说明。
- **比较（Compare）**：按数据集登记的实验设计做条件间检验（同一生物学单位内的文库先取平均，按队列/批次分层，登记配对做精确符号翻转检验，附带 `p_floor`，单侧 ≤ 2 个单位时不报 `p`）。无需在它旁边自己重算检验。技术重复可用 `units='pooled'` 或 `units=<field>`；Python 中对按染色体分行的表可用 `pair_by='chrom'`（或 `('chrom1', 'chrom2')`，可选 `weight=<col>`）。

## 工作流

1. **调用前先找并查看资产**：
   - `hic list [keyword]` — 列出所有查询、量与方法说明。
   - `hic describe <name> ...` — 选资产（每个回答什么、不回答什么；查询包含哪些步骤）。已有验证查询覆盖所需部分时优先用查询。
   - `hic describe <name> --detail` — 调用前必读（参数、默认值/来源、决策点、读数、局限、输出表）。
2. **用数字前先读 `RESULT.md` 与 `RUNLOG.md`**：
   - 每次调用都会写出 `RESULT.md`（同步印在 stdout），并在 `$HICRUN_WORK/RUNLOG.md` 追加一行摘要。
   - **状态**：每次调用（量、`compare`、查询）的状态都是 `ok`、`<g> problem(s), <f> open fork(s)` 或 `failed`；运行日志那一行两个数都列出。
   - **Problems**：只放硬门槛（gate）：作业失败、被排除的图、轴失效、有效性、设计提示。量、`compare` 和查询都一样。
   - **Choices**：默认值、`auto` 选出的值以及你改过的参数（改参数可以，但要说明理由）。
   - **Result**：主读数与区间，然后是一个读数按两种以上读法读出的分岔（fork）。未决分岔 `F1..Fk`（挂在它所分开的读数下面）表示不同合理选择会改变结论；每一支都写出自己的结论——请给出问题所问的那一支并说明理由，或把每一支连同数字都报出。`settled` 行：结论会变，但这次调用的数据排除了一支（写出选中的那支和理由，另一支的数字保留）。`agree` 行：换法不改结论。
   - 沿某个选择、在这次调用没有离散度的地方翻转的符号或顺序，只在被比较的两个条件之间、并且不是打平（差不到 2 %）时才开分岔；否则只是一行事实，不是分岔。
   - **完整细节**：`REPORT.md` / `CARD.md` 与 `steps.tsv` 保存全部表格和步骤明细；`PROBLEMS.md` 汇总本次运行的问题与未决分岔。
   - 写最终回答前，通读一遍 `$HICRUN_WORK/RUNLOG.md`：凡是影响某条结论的问题或未决分岔，都要连同数字带进回答。
3. **从表格取数**：
   - `values.tsv`（`result.values()`）：每个样本一行。
   - `comparison.tsv`：按登记设计每个对比一行（`n`、`p_counts`、效应值、`p`、`p_floor`、`q_bh`）。
   - 量自带表格里的 `p` 数的可能是 bin、基因或区域，而非生物学单位（见 `hic describe <name> --detail`）。表格本身不含结论词。

## 命令

```bash
hic list [keyword]                      # 所有查询、量与方法说明
hic describe <name> ...                 # 选资产：回答什么 / 不回答什么
hic describe <name> --detail            # 参数（默认值、来源）、决策点、局限
hic datasets                            # 已登记的数据集
hic samples <dataset> [--depth]         # 条件、单位、队列、配对、分辨率、备注、登记文件
hic query <name> <dataset> reference='<cond>' condition='<cond>' [key=value ...]
hic measure <name> <dataset> --samples a,b [key=value ...]
hic compare <table.tsv> <dataset> --value <col> --reference '<cond>' [--units registry|pooled|samples|<field>]
hic ledger                              # 本工作目录已计算的全部记录
```

- `hic query` 只接受其定义页列出的参数（`label=`、`units=`、`cores_per_job=` 属于 `hic measure`；`depth_draws=` 只在查询页列出时才能用）。
- `hic samples <dataset>` 列出的登记文件需按路径传入。

## Python

```python
import hicrun as hic
ds = hic.dataset('<dataset>')
out = hic.query('compartment_comparison', ds, reference='...', condition='...')
e1 = out.results['e1']                  # 单步结果：.values()、.tables()、.folder
s = hic.measure('compartment_strength', ds, samples=[...], track=e1, n_groups=38)
hic.compare(s, ds, value='strength', reference='...')
```

- **查询步骤与单步表格**：`out.results` 将步骤名映射到对应结果（用 `list(out.results)` 或 `steps.tsv` 查看步骤名）。任意量结果上：`.values()` 读取 `values.tsv`（`<col>_equal_depth` 保存等深汇总列）；`.tables('<name>')` 返回各作业的 `{label: Path}`；`.table('<name>', label='<sample>')` 返回单个 `Path`（按样本运行的量必须传 `label=`）；`.equal_depth` 列出各次等深抽样的 `MeasureResult`（未抽样则为空列表）。
- 结果对象属性：`.status`、`.problems`、`.choices`、`.forks`、`.text`、`.result_path`（量、compare 和决策页查询另有 `.gates`；量和决策页查询另有 `.readings`；查询另有 `.results`）。分岔是一个 dict：`id`（F1..）、`status`（open / settled / agree）、`by`、`branches`（name、value、conclusion）、`chosen`、`why`。
- **把 `hic.measure` 返回的结果对象直接传给 `hic.compare`**，不要自己从 `values.tsv` 重新拼表：只有结果对象才带旁侧读数（beside）和跨选项表（across）。比较自己拼的表（含 `pair_by='chrom'`）时，传 TSV 文件路径，不要传 Python 列表。把结果对象作为输入传给量时，量读的是 `--detail` 里那个输入那一行点名的表（例如 `halves=` 读 `compartment_split_half` 结果的 halves 表）。
- 定义里标明*按内容读取*的输入（如 `mask=`）接收其他调用写出的文件路径，并按文件内容计算缓存键。

## 深度、缓存与运行

- **深度**：每个读图的量都会记录 `cis_contacts` 和 Rao 图谱分辨率。对深度敏感的特征检出（loop、boundary、domain）在深度不同时会自动拉齐深度重算（主读数为 `<col>_equal_depth`，全深度列在旁侧）；其他量可传 `depth_draws=1` 开启（全深度仍为主读数：这是深度匹配的零假设对照；作为结果对象传入的轨道会在抽样后的图上重算，作为文件传入的保持原样），或传 `depth_draws=0` 关闭。区室查询的 `depth_draws=auto` 在被比较的图深度相差 4 倍及以上时抽样。
- **核数与耗时**：单次调用默认并行用满 `HICRUN_CORES`（默认全部 CPU；`cores_per_job=` 覆盖单作业核数）。同时启动多个调用时不会共享该上限——并发跑 `k` 个调用时，请给每个设置 `HICRUN_CORES=<cores/k>`。查询可能耗时 30 分钟以上。
- **缓存**：结果存于 `$HICRUN_WORK`（`/workspace/hic`），相同调用会自动复用本地缓存及共享重型作业库（`jobs.tsv` 标有 `heavy_store`）。
- **缺口**：若库里没有覆盖所需步骤，用 `/opt/images` 自行计算并写明。
