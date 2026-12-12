---
title: "HiCAgent"
status: current
source: "README.md (git blob f2afd7b112ce)"
---

> 中文镜像，以英文原文 `README.md` 为准（git blob f2afd7b112ce，2026-12-12 翻译）。原文改了，这份同一个提交跟着改；`python3 scripts/docs/zh_status.py` 列出过期的镜像。

# HiCAgent

**供 AI 编码 agent 调用的 Hi-C 分析：分析选择由库定下来，并摆在结果页上。**

[项目主页](https://hicagent.japaneast.cloudapp.azure.com/) ·
[安装](install.zh.md) ·
[论文页和 benchmark](https://hicagent.japaneast.cloudapp.azure.com/paper/) ·
[文档](index.md)

AI agent 分析 Hi-C 数据时，要随手做很多小的分析选择：哪个特征向量是区室轨道、两种归一化用哪一种、什么才算重复。每个选择单看都合理，合在一起却可能把结论翻过来。HiCAgent 是一个命令行工具 `hic`，加上 78 个分析的库，让 agent 调它们，而不是自己随手写。每个分析在固定的容器镜像里调用一个标准工具（cooltools、cooler、CustardPy 等）。每个分析选择由存好的决策树来定，结果页在数字前面先打印每个选择是怎么定的、做了哪些检查。agent 仍然负责规划分析和解读结果。每次调用都有记录，不用 agent 也能重跑。

## 快速开始

装在存放接触图的那台机器上（不要 root，全部装在你的家目录）：

```sh
curl -fsSL https://hicagent.japaneast.cloudapp.azure.com/install.sh | bash
```

然后在项目文件夹里启动你的编码 agent，说你想要什么；`hic` 命令由 agent 来敲：

```sh
cd ~/my-project
claude                                 # 或：codex --sandbox danger-full-access
```

```text
My maps are in ~/data/hic (mm10): UT is untreated, IAA is after auxin, two independent replicates each.
What changes after auxin?
```

agent 就地登记这些图（不复制），告诉你它读到了什么（核对条件、重复和基因组版本），运行分析并回答。`hic ui` 在浏览器里给出问题、回答、调用和图。手头没有图：请它登记两张公开的[示例图](../your-data.md#example-data)，并告诉你去掉黏连蛋白后有什么变化；这个问题用 Claude Code 花了 15 分钟（第一次运行在轻量版下共 3.7 GB：0.4 GB 示例图加 3.3 GB 镜像和基因组文件）。

要一个普通用户账号和一个容器引擎（Apptainer、Docker 或 Podman）；分析软件都在镜像里，某个作业第一次用到某个镜像时才下载。HiCAgent 在 Linux 和一台 Apple 芯片的 Mac 上测试过（Colima 加 Rosetta）。[快速开始](quickstart.zh.md)：一个问题从头到尾，以及得到了什么；[例子](examples.zh.md)；[安装细节](install.zh.md)：要求、macOS、轻量版和完整版、卸载、从克隆的仓库用。

## 怎么用

**在你的编码 agent 里（推荐）。** 装在存放接触图的那台机器上，agent 也在那里运行：ssh 上去（或用 VS Code、Cursor 的 Remote-SSH），在项目文件夹里启动 Claude Code 或 Codex，像问同事一样提问。安装器把 HiCAgent 技能链接进它找到的 agent（Claude Code、Codex、Gemini CLI、Antigravity）；有了技能，agent 会登记你的图、找到分析（`hic list`、`hic describe`）并运行。这里的 agent 什么都能做：读所有结果文件，在库旁边写自己的代码。

**从笔记本上的 app 用，或在浏览器里用。** 在放数据的机器上运行 `hic serve`，就有浏览器里的提交页和 session 页，以及给笔记本上 app 里的 agent（Claude Code、Codex、Claude app）用的 MCP 端点，它在那里运行库里的分析，或把整个问题交给服务器上的 agent：[从笔记本上用，或当服务运行](serve.zh.md)。在终端里无界面地运行（`hic ask`）见[命令](../commands.md)。

## agent 调用的是什么

三种调用。每种结束时打印它的结果页（调用文件夹里的 `RESULT.md`），并在运行日志里加一行。

| 调用 | 命令 | 做什么 |
|---|---|---|
| 分析（analysis） | `hic measure` | 用一个标准工具算一个定义好的量；每个参数都有默认值和来源 |
| 组合分析（composite analysis） | `hic query` | 把几个分析组合起来，把一类问题从头答到尾，带上它声明的检查和分析选择 |
| 比较（comparison） | `hic compare` | 按数据集的设计（重复、分层、配对）在条件之间检验一个值 |

```sh
hic list compartments                            # 一个领域的分析，每个一行
hic describe compartment_comparison --detail     # 参数（默认值、来源）、选项、限制、怎么调用
hic query compartment_comparison my_dataset reference='Normal colon' condition='Primary colorectal tumour'
```

库里有 78 个分析和 6 个组合分析，分 8 个领域：区室、TAD 和边界、环、接触衰减、核组织、图质量、接触图，以及和基因、标记等特征的关联。每个都对着标准工具直接跑的结果检查过。agent 怎么用 `hic`：`src/hicrun/USAGE.md`；每一步给它看什么：[交互设计](interaction-design.zh.md)。同样的调用也能在 Python 里用：`import hicrun as hic`。

## 之后

`hic ui` 在浏览器里显示每个 session：问题、回答、它靠什么成立、调用、图和文件。其余的事请你的 agent 做（"起草这个 session 的方法部分"、"把它导出给同事"）；下面是它运行的命令，你也可以自己敲：

```sh
hic history                            # 每个 session 和调用，本地时间
hic methods                            # 按这次运行的账本起草一份方法部分，供核对
hic export <session> <folder> [--zip]  # 一个不用 agent 就能重跑并核对这次运行的包
hic clean --dry-run                    # hic 能腾出多少磁盘（只算它下载过、能再下载的）
```

每个作业都写进调用日志（`hic ledger`）：分析代码和镜像的摘要、输入、参数（默认或改过的）和输出的摘要。独立包（导出包）里有结果页、`reproduce.sh`（用同一个库提交、镜像摘要和参数重跑每个作业）、`verify.sh`（把输出和记录的摘要比对，Cooler 文件按内容比）以及带校验和和来源的输入。重放不需要 agent。`hic ui` 只在 127.0.0.1 上提供服务；在远程机器上要转发端口（`ssh -L 8765:localhost:8765 <host>`）。

## 改库

库是一个 git 仓库。结果页上显示某个分析选择定得不适合你的数据、或缺一个分析时，在分支上改它（在 `assets/` 文件夹里开编码 agent，有 `AUTHORING.md` 和现有分析可以照着写），用库的测试检查，再用这个分支把同一个问题跑一遍，对比两份结果页：[改库](../customize.md#change-the-library)。

## 文档

文档站在 <https://hicagent.japaneast.cloudapp.azure.com/docs/>；同样的页面在 [docs/](../index.md)（英文；带中文镜像的页面链到镜像）：

- 入门：[概览](../index.md)、[安装](install.zh.md)、[快速开始](../quickstart.md)、[例子](../examples.md)
- 使用：[你自己的数据](../your-data.md)、[读结果页](../results.md)、[找分析](../analyses.md)、[当服务运行](serve.zh.md)、[回头再看和重放](../reproduce.md)、[默认值和库](../customize.md)
- 参考：[命令](../commands.md)、[常见问题和排错](../faq.md)、[配置](CONFIG.zh.md)、数据集文件字段（`data/registry/FIELDS.md`）、改了什么（`CHANGELOG.md`）
- 开发：[参与贡献](CONTRIBUTING.zh.md)、[测试](TESTING.zh.md)、[agent 看到的内容的设计](interaction-design.zh.md)、[agent 怎么用 hic](USAGE.zh.md)；库的 `AUTHORING.md` 和 `MEASURE-DESIGN.md` 在 `assets/` 里

代码：`git clone --recurse-submodules https://hicagent.japaneast.cloudapp.azure.com/git/hic-agent.git`（只读；库是 `assets/` 这个子模块）。GitHub 上的两个仓库在论文发表时公开。

## 证据

HiCAgent 用取自已发表 Hi-C 研究的问题评测，同一个编码 agent 和模型分别带它和不带它跑。[论文页](https://hicagent.japaneast.cloudapp.azure.com/paper/)给出结果，[benchmark](https://hicagent.japaneast.cloudapp.azure.com/benchmark/) 有题目、评分办法和每次打过分的运行；评测怎么跑见 [docs/evaluation.md](../evaluation.md)。

## 引用

*HiCAgent: a Hi-C analysis library with deterministic decision trees for AI agents*（稿件准备中）。论文发表之前请引用软件：HiCAgent: Hi-C analyses for AI agents. <https://hicagent.japaneast.cloudapp.azure.com/> (2026)。[论文页](https://hicagent.japaneast.cloudapp.azure.com/paper/)有当前的引用格式。

## 许可

HiCAgent 的代码以 MIT 许可证授权。第三方的致谢和条款见 [LICENSE](../../LICENSE) 和 [NOTICE](../../NOTICE)。
