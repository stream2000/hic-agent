---
title: "运行时配置"
status: current
source: "CONFIG.md (git blob 8d2d69189b00)"
---

> 中文镜像，以英文原文 `CONFIG.md` 为准（git blob 8d2d69189b00，2026-12-01 翻译）。原文改了，这份同一个提交跟着改；`python3 scripts/docs/zh_status.py` 列出过期的镜像。

# 运行时配置

hicrun（`src/hicrun/config.py`）的设置先取自环境变量，再取自一个可选的 YAML 文件（`HICRUN_CONFIG`，没有时取存在的 `/etc/hicrun/config.yaml`；从 `config.example.yaml` 开始），最后取默认值。环境变量优先于文件。

| YAML key | 环境变量 | 默认值或用途 |
| --- | --- | --- |
| assets | HICRUN_ASSETS | 资产集：`measures/`、`queries/`、`recipes/`、`images.yaml`。默认是本检出的 `assets/`（资产子模块）。 |
| references | HICRUN_REFERENCES | 参考根目录：`<assembly>/gc.<bin>.parquet`、`<assembly>/arms.tsv`。默认 `~/.local/share/hicagent/references`。 |
| images | HICRUN_IMAGES | 存放 `images.yaml` 指名的 SIF 文件的文件夹。默认 `~/.local/share/hicagent/images`。 |
| registry | HICRUN_REGISTRY | 一个存放数据集登记（`<name>.yaml`）的文件夹，或用 `:` 隔开的多个文件夹或文件（YAML 里写成列表）。怎么写一份：`data/registry/FIELDS.md`。 |
| work | HICRUN_WORK | 作业文件夹、结果卡、报告和记账（ledger）存放的位置。默认是当前文件夹下的 `./hic`。 |
| cores | HICRUN_CORES | 这个会话可以使用的核数。默认：CPU 数。 |
| gpu | HICRUN_GPU | 给 `cost` 要求 GPU 的量用的 CUDA 设备（下标如 `0`，或 GPU UUID）。默认：无。每次调用时读取。 |
| cache | （只在文件里） | 一个只读文件夹，放做完的重作业文件夹（`<measure>/<label>-<key>/`，例如从以前的运行里留下的）。重作业在工作文件夹里没命中时，若这里有它的文件夹，就拷进来，然后照常复用。默认：无。 |
| heavy_store | HICRUN_HEAVY_STORE | 一个跨工作文件夹共享的只读文件夹，放做完的重作业文件夹（`<measure>/<label>-<key>/`）。重作业（`.hic` 转换、loop 调用、位点对堆叠）在工作文件夹和 cache 里都没命中时，直接在原地从它的键对应的库文件夹回答，不管标签：只有输入文件、参数、参考表、镜像摘要和重步骤版本都相同才命中。不往里写任何东西；没命中就照常在工作文件夹里算。命中会记在记账（`heavy_store: {folder, key}`）和量的 `jobs.tsv` 里。默认：无。 |
| plan_only | HICRUN_PLAN_ONLY | `true`（或 `1`）不跑任何新作业：调用照常检查、定键，做完的作业照常复用；要跑作业的调用改为记下来（`<work>/PLAN-CALLS.jsonl` 和它的运行日志一行），打印一小页说明，然后结束进程（退出码 0）。任何一处设了就开（环境变量、正在用的配置文件、`/etc/hicrun/config.yaml`）。默认：关。 |

`bin/hic` 以 `src/` 加入 `PYTHONPATH` 运行 `python3 -m hicrun`。它使用 `/usr/bin/python3`，除非 `HICRUN_PYTHON` 指向另一个解释器；该解释器需要 PyYAML。每个作业用 Apptainer 在它的镜像里运行，Apptainer 必须在 `PATH` 上。

## 测试运行器的设置

`src/hicagent_config.py` 是一个独立的设置模块。hicrun 不读它。`scripts/test/tier.sh` 读它的 `runs` 设置（`HICAGENT_RUNS`，默认 `~/.local/share/hicagent/runs`）作为测试记录目录，hicagent-bench 仓库读它作为自己的设置。它取 `HICAGENT_CONFIG` 或 `$XDG_CONFIG_HOME/hicagent/config.yaml`。
