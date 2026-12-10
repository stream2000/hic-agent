---
title: "运行时配置"
status: current
source: "CONFIG.md (git blob af0a39457c82)"
---

> 中文镜像，以英文原文 `CONFIG.md` 为准（git blob af0a39457c82，2026-12-10 翻译）。原文改了，这份同一个提交跟着改；`python3 scripts/docs/zh_status.py` 列出过期的镜像。

# 运行时配置

hicrun（`src/hicrun/config.py`）的设置先取自环境变量，再取自一个 YAML 文件，最后取默认值。环境变量优先于文件。文件取 `HICRUN_CONFIG`、`~/.hicagent/config.yaml`、`/etc/hicrun/config.yaml` 中第一个存在的（`config.example.yaml` 列出各个键）。

安装器用 `hic setup config` 写 `~/.hicagent/config.yaml`，重跑安装器时保留它。它在 `~/.hicagent/` 下指定三处：`images`、`references`、`registry`（`hic register` 和 `hic demo` 写到这里），以及所装检出里的资产集。它不写 `work`：结果、运行日志和 `hic ask` 的会话（`hic ui` 显示的就是它）放在命令所在文件夹的 `./hic`，每个项目各有一份。`hic setup config --set images=/data/sif` 只改一个键、其余保留；`--force` 重写整个文件。`hic doctor` 印出正在用的文件和每个文件夹。

| YAML key | 环境变量 | 默认值或用途 |
| --- | --- | --- |
| assets | HICRUN_ASSETS | 资产集：`measures/`、`queries/`、`recipes/`、`images.yaml`。默认是本检出的 `assets/`（资产子模块）。 |
| references | HICRUN_REFERENCES | 参考根目录：`<assembly>/gc.<bin>.parquet`、`<assembly>/arms.tsv`。默认 `~/.hicagent/references`。hg38、hg19、mm10 和 mm39 在作业第一次需要、且这个组装版本还没有文件夹时，从 UCSC 取来在这里做好（`hic setup references <assembly>` 可以提前做）；不是 hic 做的文件夹照原样用，从不改动。 |
| images | HICRUN_IMAGES | 存放 `images.yaml` 指名的 SIF 文件的文件夹（Apptainer）。默认 `~/.hicagent/images`。作业第一次需要某个镜像时，从 `images.yaml` 登记的来源取到这里（`hic setup images [names\|--all]` 可以提前取）；Docker 和 Podman 把仓库镜像拉进它们自己的存储，本项目自建的镜像以压缩包下载到这里再载入。 |
| data | HICRUN_DATA | `hic register` 把用公开网址给出的接触图下载到哪里（`<data>/<dataset>/<file>`）。默认 `~/.hicagent/data`。 |
| engine | HICRUN_ENGINE | 容器引擎：`apptainer`、`docker` 或 `podman`。默认：按这个顺序第一个能用的。 |
| registry | HICRUN_REGISTRY | 一个存放数据集登记（`<name>.yaml`）的文件夹，或用 `:` 隔开的多个文件夹或文件（YAML 里写成列表）。`hic register` 写到第一个文件夹。手写一份怎么写：`data/registry/FIELDS.md`。 |
| work | HICRUN_WORK | 作业文件夹、结果卡、报告、运行日志、记账（ledger）和 `hic ask` 的会话存放的位置。默认是当前文件夹下的 `./hic`，每个项目各有自己的结果和历史（安装器不写 `work`；12-10 之前的安装器写的文件设为 `~/.hicagent/work`，所有项目共用一处）。 |
| cores | HICRUN_CORES | 这个会话可以使用的核数；一次调用的作业、一次重跑的作业共用这些核。默认：本进程能在上面跑的核（它的 CPU 亲和性，由 `taskset` 或批处理调度器设定），取不到时用 CPU 数。`hic query` 或 `hic measure` 上的 `cores=<n>` 只给这一次调用设它。 |
| gpu | HICRUN_GPU | 给 `cost` 要求 GPU 的量用的 CUDA 设备（下标如 `0`，或 GPU UUID）。默认：无。每次调用时读取。 |
| cache | （只在文件里） | 一个只读文件夹，放做完的重作业文件夹（`<measure>/<label>-<key>/`，例如从以前的运行里留下的）。重作业在工作文件夹里没命中时，若这里有它的文件夹，就拷进来，然后照常复用。默认：无。 |
| heavy_store | HICRUN_HEAVY_STORE | 一个跨工作文件夹共享的只读文件夹，放做完的重作业文件夹（`<measure>/<label>-<key>/`）。重作业（`.hic` 转换、loop 调用、位点对堆叠）在工作文件夹和 cache 里都没命中时，直接在原地从它的键对应的库文件夹回答，不管标签：只有输入文件、参数、参考表、镜像（它登记的内容）和重步骤版本都相同才命中。不往里写任何东西；没命中就照常在工作文件夹里算。命中会记在记账（`heavy_store: {folder, key}`）和量的 `jobs.tsv` 里。默认：无。 |
| prefer_light_images | HICRUN_PREFER_LIGHT_IMAGES | `true` 让某个量的作业在 `images.yaml` 里用 `same_results_as` 列出这个量的镜像里运行，而不是量指名的那个：71 个量和比较步骤在 `custardpy-slim-3.6.1`（1.4 GB）里运行，而不是评测所用的配置 `custardpy-3.6.1`（下载 27.6 GB）；两者登记为给出相同输出。这样的作业按它实际运行的镜像定键，所以改这个设置会让这些作业重算一次。job.json 和记账记下 `substitute_for`，结果卡和 `hic methods` 说明作业在哪个镜像里运行。环境变量在两个方向上都优先于文件（`1` 或 `0`）。默认：关；`hic setup config` 在新文件（安装器写的）里写 `true`，已有的文件保留它原来的值。`hic doctor` 显示这个设置。 |
| agent | （只在文件里） | `hic ask` 起动的编码 agent：`claude` 或 `codex`。默认：第一个已登录的，Claude Code 在 Codex 前。 |
| plan_only | HICRUN_PLAN_ONLY | `true`（或 `1`）不跑任何新作业：调用照常检查、定键，做完的作业照常复用；要跑作业的调用改为记下来（`<work>/PLAN-CALLS.jsonl` 和它的运行日志一行），打印一小页说明，然后结束进程（退出码 0）。任何一处设了就开（环境变量、正在用的配置文件、`/etc/hicrun/config.yaml`）。默认：关。 |

`bin/hic` 以 `src/` 加入 `PYTHONPATH` 运行 `python3 -m hicrun`。它使用 `/usr/bin/python3`，除非 `HICRUN_PYTHON` 指向另一个解释器（安装器把它设成找到或做出来的那个 Python）；该解释器需要 PyYAML。每个作业用配置的引擎在它的镜像里运行，引擎必须在 `PATH` 上。作业键里放的是镜像登记的内容（`images.yaml` 里的 `sha256`），不管哪个引擎运行它，所以在 Apptainer 下算完的作业在 Docker 下照样复用；只有 Docker 或 Podman 从镜像的 Dockerfile 构建的镜像单独定键。job.json 和记账记下实际运行的摘要（`image_digest`）。

用 `hic settings` 或 `hic ui` 的 Settings 页改的设置（存在配置文件旁边的 `settings.db` 里）中有 `ui_port`，即 `hic ui` 的端口（8765；`HICRUN_UI_PORT`）。端口被占时，`hic ui` 在它之后的 19 个端口里取第一个空的，并说明这一点。

`HICRUN_DEBUG=1`，或 `hic` 命令行里任意位置的 `--debug`，会显示已知失败（下载、容器引擎、被拒的调用）的完整 traceback；否则这类失败只打印一行，写明怎么办。

## 磁盘

大的下载（一个镜像、一个组装版本的基因组）之前，hic 印出它的大小和目标位置的剩余空间，不够时停下并说出该改哪个设置：Apptainer 转换仓库镜像约要下载量的五倍，Docker 或 Podman 载入约要四倍（在引擎自己的存储里）。中断的下载保留已下的部分，下次用到时接着下。`hic doctor` 显示剩余空间；`hic doctor --disk` 再列出镜像、参考文件、工作文件夹和引擎存储各占的盘。`hic clean --dry-run` 列出 `hic clean` 会删的东西，只在 hic 自己取来的东西里挑：没下完的下载、它取来但不再登记的镜像、表已做好后它下载的基因组 FASTA。不是它取来的文件列为「不是我们的，保留」，登记的数据、工作文件夹里的结果和在用的镜像也都保留；正在下载的文件夹跳过。

## 测试运行器的设置

`src/hicagent_config.py` 是一个独立的设置模块。hicrun 不读它。`scripts/test/tier.sh` 读它的 `runs` 设置（`HICAGENT_RUNS`，默认 `~/.local/share/hicagent/runs`）作为测试记录目录，hicagent-bench 仓库读它作为自己的设置。它取 `HICAGENT_CONFIG` 或 `$XDG_CONFIG_HOME/hicagent/config.yaml`。
