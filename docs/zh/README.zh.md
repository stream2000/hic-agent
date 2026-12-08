---
title: "HiCAgent"
status: current
source: "README.md (git blob d697305d6979)"
---

> 中文镜像，以英文原文 `README.md` 为准（git blob d697305d6979，2026-12-08 翻译）。原文改了，这份同一个提交跟着改；`python3 scripts/docs/zh_status.py` 列出过期的镜像。

# HiCAgent

HiCAgent 是一个命令行工具 `hic`，加上一套供 AI 编码 agent 调用的 Hi-C 分析库。每个分析（analysis）在固定的容器镜像里调用一个标准工具（cooltools、cooler、CustardPy 等）。取决于数据的选择（data-dependent choice），比如区室用哪个特征向量、正负号怎么定，由存好的决策树来定；结果页在数字前面先打印用了哪些选择、做了哪些检查。agent 负责规划分析和解读结果；每次调用都有记录，不用 agent 也能重跑。

- 项目主页、安装页和一次运行的示例：<https://hicagent.japaneast.cloudapp.azure.com/>
- 基准和运行档案（题目、判分点、判分说明、运行轨迹）：
  <https://hicagent.japaneast.cloudapp.azure.com/benchmark/>
- 代码：`git clone --recurse-submodules https://hicagent.japaneast.cloudapp.azure.com/git/hic-agent.git`（只读；分析库是
  `assets/` 子模块，在同目录的 `hic-agent-assets.git`）。GitHub 仓库在论文发表时公开。

HiCAgent 在 Linux 上测试过。macOS 上安装器用 Docker Desktop；之前让 `hic demo` 在那里跑不通的问题（Docker 的 containerd 镜像存储下找不到镜像）已经修好，还要在 Mac 上实测。

## 安装

```sh
curl -fsSL https://hicagent.japaneast.cloudapp.azure.com/install.sh | bash
```

不要 root，全部装在你的家目录：代码和分析库在 `~/.hicagent/`，设置在 `~/.hicagent/config.yaml`（[配置](CONFIG.zh.md)），命令只有一个 `~/.local/bin/hic`。几秒钟装好（要另建一个带 PyYAML 的 Python 时约一分钟），它把 HiCAgent 技能链接进它找到的编码 agent（Claude Code、Codex、Gemini CLI、Antigravity），最后跑 `hic doctor`。再跑一次就是升级。脚本不长：跑之前先读一遍。选项写在 `bash -s --` 后面（`--help` 列出全部）：

```sh
curl -fsSL https://hicagent.japaneast.cloudapp.azure.com/install.sh | bash -s -- --edition full --yes
```

**要求。** 普通用户账号，加一个容器引擎：Apptainer、Docker 或 Podman。在 Linux 上，Apptainer 和 Docker 都把每个分析从头到尾跑过；Podman 还没有。macOS 上用 Docker Desktop。Docker 的 containerd 镜像存储（Docker Desktop 和 Docker Engine 29 的默认）不用另外设置；`~/.docker/config.json` 里写了、但 PATH 上没有的凭证助手（比如残留的 `"credsStore": "desktop"`），`hic doctor` 会报出来。一个引擎都没有时，`hic doctor` 给出一条把 Apptainer 装进家目录的命令。主机上不另装别的：分析软件都在镜像里，某个作业第一次用到某个镜像时才下载。

**轻量版或完整版。** `--edition` 决定分析在哪些镜像里跑：

| 版本 | 怎么跑 | demo 要下载 |
|---|---|---|
| `light`（默认） | 78 个分析里的 71 个，加上比较这一步，在 `custardpy-slim-3.6.1`（1.4 GB）里跑；它登记为与 `custardpy-3.6.1` 给出相同输出（在参考数据上表格逐字节相同，Cooler 文件内容相同）。其余分析在各自指定的镜像里跑。 | 3.7 GB |
| `full` | 每个分析都在它指定的镜像里跑：也就是评测时的配置（光 `custardpy-3.6.1` 就有 27.6 GB）。 | 约 30 GB |

版本就是配置里的 `prefer_light_images` 这一项；两个版本的分析定义完全一样。某个作业在替身镜像里跑过时，结果页和 `hic methods` 会写明；`hic doctor` 显示现在是哪个版本。以后要换，用 `hic settings set prefer_light_images false --reason "..."`（或 `true`）。重跑安装器时不带 `--edition`，配置文件保持原样。

## 第一个结果

```sh
hic doctor        # hic 需要的每一样各一行；没准备好的那行末尾给出修好它的命令
hic demo          # 一个公开的小鼠 Micro-C 例子，从头到尾
```

`hic demo` 下载两张小鼠 ES 细胞的 Micro-C 接触图（chr1 和 chr12，RAD21 降解前和加生长素后；Hsieh 等 2022，GEO GSE178982），登记后跑一个组合分析（composite analysis）：去掉黏连蛋白后 A/B 区室有没有变？第一次运行要下载接触图（0.4 GB）、轻量镜像（1.4 GB）、UCSC 的 mm10 基因组（0.9 GB，用来做给区室特征向量定向的 GC 表），以及计算这张表的镜像（1.0 GB），都从项目门户下（接触图和基因组下不到时自动改从 OSF 和 UCSC 下）；家目录要留出约 6 GB。在 Linux 服务器的全新家目录里实测：第一次 9.5 分钟（其中下载 3 分钟），之后约 20 秒。`hic demo --plan` 告诉你它还要下载什么。它打印结果页和一句话的答案。

命令因已知原因失败时（下载、容器引擎、被拒的调用），只打印一行原因和该怎么办；`--debug`（或 `HICRUN_DEBUG=1`）显示完整的 traceback。

## 问你自己的数据

在存放接触图的文件夹里打开 Claude Code 或 Codex，像问同事一样提问；agent 会找到对应的分析，用 `hic` 去跑。Claude Code 第一次会问一次要不要加载技能；之后分析类命令不再弹提示，而 `hic python`、`clean`、`setup`、`export` 和 `ask` 跟别的命令一样会问。也可以在终端里让 agent 无界面地答：

```sh
hic ask "Do TAD boundaries weaken after auxin?" --data untreated=untreated.mcool auxin=auxin.mcool
```

`hic ask` 登记这些文件，启动 agent（`--agent auto|claude|codex`），并把这次会话（问题、答案、对话记录、调用）记下来。接触图可以是 .mcool、.cool 或 Juicer .hic。Codex 的沙箱起不了 Apptainer，所以在用 Apptainer 的机器上用 Codex 时，`hic ask` 会请你同意一次完全访问（`--full-access`，或配置里写 `ask_full_access: true`），或者改用 `--agent claude`。

在你自己的对话里，技能让 agent 用 `hic session start`（追问用 `hic session ask`）和 `hic session answer` 把每个问题框起来，于是问题、它的调用和答案像 `hic ask` 那样记成一个会话：`hic ui`、`hic history` 和 `hic export` 两种都能看到。

## agent 调用的是什么

分析库有三种调用。每种调用结束时都打印它的结果页（调用文件夹里的 `RESULT.md`），并在运行日志（`<work>/RUNLOG.md`）里加一行：

- **分析**（analysis，用 `hic measure` 跑）用标准工具算一个有明确定义的量；每个参数都有默认值和来源，它的 `CARD.md` 是这次调用的完整记录；
- **组合分析**（composite analysis，用 `hic query` 跑）组合几个分析，端到端回答一类问题；结果页给出每一部分的读数，连同它声明的检查和取决于数据的选择；
- **比较**（comparison，用 `hic compare` 跑）按数据集登记的设计（生物学重复、分层、配对）检验一个值在不同条件之间的差异。

```sh
hic list compartments                            # 一个分析方向的所有分析，一行一个
hic describe compartment_comparison --detail     # 参数（默认值、来源）、选择、局限、调用写法
hic query compartment_comparison my_dataset reference='Normal colon' condition='Primary colorectal tumour'
```

每个作业都记在记账（`<work>/ledger.jsonl`）里：分析代码和镜像的摘要、输入、参数（默认的或改过的）和输出的摘要。在同一个工作文件夹里再次请求同一个作业，直接从它的文件夹里回答。agent 怎么用 `hic`：`src/hicrun/USAGE.md`；它打印的内容是怎么设计的：[交互设计](interaction-design.zh.md)。在 Python 里调用同样的东西：`import hicrun as hic`。

## 之后

```sh
hic                                    # 上一次会话，以及它的答案在哪里
hic history                            # 每次会话和调用，本地时间
hic ui                                 # 在浏览器里看全部：问题、调用、结果、图、问题清单
hic register <name> a.mcool b.mcool --condition a.mcool=WT --condition b.mcool=KO   # 把你自己的接触图登记成数据集
hic methods                            # 按这次运行的记账起草一段方法，需要核对
hic export <session> <folder> [--zip]  # 一个不用 agent 就能重跑并核验这次运行的包
hic clean --dry-run                    # hic 能腾出多少磁盘（只算它下载的、能再下载的）
```

`hic ui` 里一次调用的页面先给问题、结果和图；完整报告、调用卡片和每张表（各带下载链接）折叠在下面。一个会话的页面先给答案，再给 agent 对话记录里的命令和发言，然后是各次调用；它的地址是 `session-<id>.html`，会话增加时不变。

`hic ui` 只在 127.0.0.1 上服务，端口 8765（设置 `ui_port`），被占时取下一个空端口，并打印实际地址；在远程机器上要转发端口（`ssh -L 8765:localhost:8765 <host>`），在共用服务器上要记得同一台机器的其他用户也能打开这个端口。`hic ui --build <folder>` 把这些页面写成静态网站，方便分享。

导出的包里有结果页、`reproduce.sh`（用 `hic` 重跑这次运行记账里的每个作业：同一个分析库提交、镜像摘要和参数）、`verify.sh`（把输出和记录的摘要比对，Cooler 文件按内容比，有任何缺口就失败）、`environment.json` 和 `inputs.json`。接触图和参考文件列出它们的校验和与来源：有公开网址的会下载并核对，其余的由同事自己放好。重跑不需要 agent。

## 卸载

```sh
bash ~/.hicagent/hic-agent/install.sh --uninstall   # 先列出安装器记录下来的它建的东西，再只删这些；数据、配置和镜像都留着
hic setup agents --remove                          # 只删各 agent 里的技能链接
```

## 从克隆的仓库用

```sh
git clone --recurse-submodules https://hicagent.japaneast.cloudapp.azure.com/git/hic-agent.git
cd hic-agent && bash install.sh --from .
```

`hic` 命令需要 Python 3.10 或更高版本加 PyYAML（`bin/hic` 用 `/usr/bin/python3`，或 `HICRUN_PYTHON`）。没有安装器写的配置文件时，`prefer_light_images` 是关的（完整版）。镜像连同摘要列在 `assets/images.yaml` 里。在 Docker 里，[Dockerfile](../../Dockerfile) 开头给出构建和运行的命令（作业作为兄弟容器运行）；`.devcontainer/` 打开一个能直接 `hic demo` 的 Codespace。

开发时，建 Conda 环境（`conda env create -f environment.yml`）并跑测试：

```sh
scripts/test/tier.sh core          # tests/：命令行工具，只用合成数据；每次提交都要过
```

分析库自己的测试在库仓库里、在各自的镜像里跑：`scripts/test/integration.sh <images> <this checkout>`（发布前加 `--references`）。见 [测试](TESTING.zh.md)。

## 文档

- agent 怎么用 hic（`src/hicrun/USAGE.md`，[中文](USAGE.zh.md)）和[它打印的内容怎么设计](interaction-design.zh.md)
- [配置](CONFIG.zh.md)和数据集登记（`data/registry/FIELDS.md`）
- [测试](TESTING.zh.md)和 HiCAgent 怎么评测（`docs/evaluation.md`）
- 改了什么（`CHANGELOG.md`）

## 引用和许可

论文：*HiCAgent: settling the data-dependent analysis choices that decide AI agents' conclusions in genomics*（稿件准备中）。论文出来之前请引用本仓库；项目主页上有最新的引用方式。

HiCAgent 的代码以 Apache-2.0 许可发布。第三方的署名和条款见 `LICENSE` 和 `NOTICE`。
