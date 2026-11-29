---
title: "HiCAgent"
status: current
source: "README.md (git blob dd1167a7fa2c)"
---

> 中文镜像，以英文原文 `README.md` 为准（git blob dd1167a7fa2c，2026-11-28 翻译）。原文改了，这份同一个提交跟着改；`python3 scripts/docs/zh_status.py` 列出过期的镜像。

# HiCAgent

HiCAgent 给 AI agent 提供每一步都已验证的 Hi-C 分析。运行时 `hicrun` 是纯 Python，带一个命令行 `hic`。它读取一个扁平的资产集（asset set），并在各自登记的镜像（image）里运行每个登记的配方（recipe）：

- **验证过的查询（verified query）**端到端回答一类问题；它的结果回答块（result answer block）给出每个子问题的读法，它的 `REPORT.md` 含这个回答块和全部的表；
- **量（measure）**是一个有明确定义的量，由一个调用标准工具（cooltools、cooler、CustardPy 等）的配方在登记的镜像里计算；每个参数都有默认值和来源，它的 `CARD.md` 是这次调用的完整记录；
- **比较（compare）**按数据集登记的设计（生物学单位、分层、配对）检验一个值在不同条件之间的差异。

agent 发出的每次调用在结束时，都会写下它的调用结果（call result，调用文件夹里的 `RESULT.md`）并整份打印出来：它的状态、要处理的问题、关键的选择、答案在哪里、每个文件装什么；运行日志（run log，`<work>/RUNLOG.md`）每次调用一行，列出这些调用（[交互设计](../interaction-design.md)）。每个作业都记录在记账（ledger，`<work>/ledger.jsonl`）里：配方和镜像的摘要（digest）、输入、参数（默认的或改过的）和输出的摘要。在同一个工作文件夹里再次请求同一个作业，会直接从它的文件夹里回答。输入的接触图可以是 cooler/mcool 或 Juicer `.hic`。

agent 怎么用它：`src/hicrun/USAGE.md`。改了什么：`CHANGELOG.md`。

旧引擎（MCP 服务、编译器、计划和绑定、编译出的页面）在 git 历史里的标签 `legacy-engine-final-20261127`。

## 安装

`hic` 命令需要主机上有带 PyYAML 的 Python 3.12，以及用于镜像的 Apptainer；分析用的软件包在登记的镜像里运行，不在主机上。

```sh
bin/hic --help                                  # 使用 /usr/bin/python3，或 HICRUN_PYTHON
```

开发（测试和发布检查）时，在仓库根目录创建 Conda 环境：

```sh
conda env create -f environment.yml             # 或者，要精确的已测试版本集：conda create -n hicagent --file environment.lock.txt
conda activate hicagent
```

资产库是 `assets/` 处的一个 git 子模块（`git clone --recurse-submodules …`，或 `git submodule update
--init`）。轻量资产集是该仓库的 `sets/light`。它的镜像列在它的 `images.yaml` 里；`scripts/runtime/build-assets-image.sh <images>/hicagent-assets.sif` 在满足 `sets/light/images/hicagent-assets.environment.yml` 的已激活环境里（需要 Apptainer 和 conda-pack）构建 `hicagent-assets` 镜像。

## 配置

hicrun 从环境变量或一个 YAML 文件（`HICRUN_CONFIG`）读取各项位置；见 `CONFIG.md`：

```sh
export HICRUN_ASSETS=/path/to/hicagent-assets/sets/light
export HICRUN_REGISTRY=/path/to/registry          # 数据集登记，每个 <name>.yaml 一个
export HICRUN_REFERENCES=/path/to/references      # <assembly>/gc.<bin>.parquet, <assembly>/arms.tsv
export HICRUN_IMAGES=/path/to/images              # images.yaml 指名的 SIF 文件
export HICRUN_WORK=$PWD/hic                       # 结果和记账
```

怎么登记一个数据集：`data/registry/FIELDS.md`。

## 运行

```sh
hic find "compartments tumour vs normal"         # 先列验证过的查询，再列量
hic describe compartment_comparison              # 定义、参数（默认值、来源）、局限
hic query compartment_comparison my_dataset reference='Normal colon' condition='Primary colorectal tumour'
hic measure compartment_eigenvector my_dataset --samples a,b
```

在 Python 里同样的做法：

```python
import hicrun as hic

ds = hic.dataset('my_dataset')
out = hic.query('compartment_comparison', ds, reference='Normal colon', condition='Primary colorectal tumour')
print(out.report())
```

## 测试

```sh
scripts/test/tier.sh core          # tests_light：轻量运行时，只用合成数据；每次提交都拦
```

轻量资产集自己的检查，从资产仓库在它们的镜像里运行：
`sets/light/checks/run.sh <images> <this checkout> <scratch>`。见 [docs/TESTING.md](../TESTING.md)。

## 文档

- agent 怎么用 hicrun（`src/hicrun/USAGE.md`）
- 配置（`CONFIG.md`）和数据集登记（`data/registry/FIELDS.md`）
- [测试](../TESTING.md)
- [评测](../evaluation/index.md)，从[我们怎么打分](../evaluation/scoring.md)开始
- 评测题和本机起跑器：取自已发表分析的 21 道题，带数据、判分说明和判分点，以及在沙箱里把一道题交给你自己的 agent 的
  `eval/run.py`。它们只在实验室的仓库副本里（`eval/`），不在这里发布，免得答案进公开的仓库。

HiCAgent 的代码以 Apache-2.0 授权。第三方的署名和条款见 `LICENSE` 和 `NOTICE`。
