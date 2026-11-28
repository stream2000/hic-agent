---
title: "运行时配置"
status: current
source: "CONFIG.md (git blob a968c06bd3f2)"
---

> 中文镜像，以英文原文 `CONFIG.md` 为准（git blob a968c06bd3f2，2026-11-28 翻译）。原文改了，这份同一个提交跟着改；`python3 scripts/docs/zh_status.py` 列出过期的镜像。

# 运行时配置

hicrun（`src/hicrun/config.py`）的设置先取自环境变量，再取自一个可选的 YAML 文件（`HICRUN_CONFIG`；从 `config.example.yaml` 开始），最后取默认值。环境变量优先于文件。

| YAML key | 环境变量 | 默认值或用途 |
| --- | --- | --- |
| assets | HICRUN_ASSETS | 轻量资产集：`measures/`、`queries/`、`recipes/`、`images.yaml`。默认是本检出的 `assets/sets/light`。 |
| references | HICRUN_REFERENCES | 参考根目录：`<assembly>/gc.<bin>.parquet`、`<assembly>/arms.tsv`。默认 `~/.local/share/hicagent/references`。 |
| images | HICRUN_IMAGES | 存放 `images.yaml` 指名的 SIF 文件的文件夹。默认 `~/.local/share/hicagent/images`。 |
| registry | HICRUN_REGISTRY | 一个存放数据集登记（`<name>.yaml`）的文件夹，或用 `:` 隔开的多个文件夹或文件（YAML 里写成列表）。怎么写一份：`data/registry/FIELDS.md`。 |
| work | HICRUN_WORK | 作业文件夹、结果卡、报告和记账（ledger）存放的位置。默认是当前文件夹下的 `./hic`。 |
| cores | HICRUN_CORES | 这个会话可以使用的核数。默认：CPU 数。 |
| gpu | HICRUN_GPU | 给 `cost` 要求 GPU 的量用的 CUDA 设备（下标如 `0`，或 GPU UUID）。默认：无。每次调用时读取。 |

`bin/hic` 以 `src/` 加入 `PYTHONPATH` 运行 `python3 -m hicrun`。它使用 `/usr/bin/python3`，除非 `HICRUN_PYTHON` 指向另一个解释器；该解释器需要 PyYAML。每个作业用 Apptainer 在它的镜像里运行，Apptainer 必须在 `PATH` 上。

## 测试运行器的设置

`src/hicagent_config.py` 是一个独立的设置模块。hicrun 不读它。`scripts/test/tier.sh` 读它的 `runs` 设置（`HICAGENT_RUNS`，默认 `~/.local/share/hicagent/runs`）作为测试记录目录，hicagent-bench 仓库读它作为自己的设置。它取 `HICAGENT_CONFIG` 或 `$XDG_CONFIG_HOME/hicagent/config.yaml`。
