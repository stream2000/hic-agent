---
title: "运行时配置"
status: current
source: "CONFIG.md (git blob 85f13132a25d)"
---

> 中文镜像，以英文原文 `CONFIG.md` 为准（git blob 85f13132a25d，2026-12-12 同步）。原文改了，这份同一个提交跟着改；`python3 scripts/docs/zh_status.py` 列出过期的镜像。

# 运行时配置

hicrun（`src/hicrun/config.py`、`src/hicrun/settings.py`）按以下优先级解析设置：对于由 `hic settings` 管理的运行时设置，顺序为**环境变量 > 设置数据库（`settings.db`） > YAML 配置文件 > 默认值**；路径、`engine`、`conversion_cache` 和 `plan_only` 键遵循**环境变量 > YAML 配置文件 > 默认值**。配置文件取 `HICRUN_CONFIG`、`~/.hicagent/config.yaml`、`/etc/hicrun/config.yaml` 中第一个存在的（见 `config.example.yaml`）。

安装器通过 `hic setup config` 写入 `~/.hicagent/config.yaml`（升级时保留），默认写入 `images`、`references`、`registry`、`assets` 以及 `prefer_light_images: true`，不写 `work`，使结果、运行日志和 `hic ask` 会话默认落在当前项目目录的 `./hic`。用 `hic setup config --set images=/data/sif` 修改单个键（`--force` 重写整份文件），用 `hic doctor` 查看当前生效的路径和设置。

## 配置文件键

| YAML 键 | 环境变量 | 默认值与用途 |
| --- | --- | --- |
| `assets` | `HICRUN_ASSETS` | 资产集目录（`measures/`、`queries/`、`recipes/`、`images.yaml`）。默认：本检出的 `assets/`。 |
| `references` | `HICRUN_REFERENCES` | 参考根目录（`<assembly>/gc.<bin>.parquet`、`<assembly>/arms.tsv`）。默认：`~/.hicagent/references`。首次需要 `hg38`、`hg19`、`mm10`、`mm39` 时从 UCSC 自动生成（可提前执行 `hic setup references <assembly>`）。 |
| `images` | `HICRUN_IMAGES` | `images.yaml` 对应的 Apptainer SIF 目录。默认：`~/.hicagent/images`。镜像按需拉取（可提前执行 `hic setup images [names\|--all]`）；Docker/Podman 将仓库镜像拉入自身存储，并从此处载入项目自建压缩包。 |
| `data` | `HICRUN_DATA` | `hic register` 下载公开 URL 接触图的目录（`<data>/<dataset>/<file>`）。默认：`~/.hicagent/data`。 |
| `engine` | `HICRUN_ENGINE` | 容器引擎：`apptainer`、`docker` 或 `podman`。默认按此顺序取第一个可用引擎。 |
| `registry` | `HICRUN_REGISTRY` | 数据集登记目录（`<name>.yaml`），或以 `:` 分隔的多个目录/文件（YAML 中写为列表）。`hic register` 写入第一个目录。格式见 `data/registry/FIELDS.md`。 |
| `work` | `HICRUN_WORK` | 作业目录、结果卡、报告、运行日志、记账（ledger）与 `hic ask` 会话目录。默认当前目录下的 `./hic`（12-10 之前的安装器写入 `~/.hicagent/work`）。 |
| `cores` | `HICRUN_CORES` | 会话内各作业共享的 CPU 核数。默认取进程 CPU 亲和性（`taskset`/调度器分配），否则取总核数；单次调用可用 `cores=<n>` 覆盖。 |
| `gpu` | `HICRUN_GPU` | 供需 GPU 的分析使用的 CUDA 设备编号或 UUID。默认：无。每次调用时读取。 |
| `cache` | *（配置文件 / `settings.db`）* | 只读的已完成重作业目录（`<measure>/<label>-<key>/`）。`work` 未命中时拷入并复用。默认：无。 |
| `heavy_store` | `HICRUN_HEAVY_STORE` | 跨工作目录共享的只读已完成重作业目录（`<measure>/<label>-<key>/`，如 `.hic` 转换、loop 调用、堆叠）。`work` 与 `cache` 均未命中时，按作业键匹配（输入、参数、参考表、镜像内容与重步骤版本一致，不限标签）并原地复用、不复制；命中记入 ledger（`heavy_store: {folder, key}`）与 `jobs.tsv`。默认：无。 |
| `conversion_cache` | `HICRUN_CONVERSION_CACHE` | 跨工作目录共享的可写 `.hic` 转换（`hic_to_cool`）缓存，按内容定键。默认：`$XDG_CACHE_HOME/hicagent/conversions`（或 `~/.cache/hicagent/conversions`）。设为 `off` 关闭。 |
| `prefer_light_images` | `HICRUN_PREFER_LIGHT_IMAGES` | 设为 `true` 时，在 `images.yaml` 中由另一镜像 `same_results_as` 列出的分析改用该轻量镜像（71 个分析与 `compare` 使用 1.4 GB 的 `custardpy-slim-3.6.1`，而非 27.6 GB 的 `custardpy-3.6.1`）。作业按实际运行镜像定键（切换后会重算一次）；`job.json`、ledger（`substitute_for`）、结果卡与 `hic methods` 均记录替代关系。环境变量双向覆盖文件（`1`/`0`）。默认：`false`（`hic setup config` 在新文件中写 `true`）。 |
| `agent` | *（配置文件 / `settings.db`）* | `hic ask` 启动的编码 agent：`claude` 或 `codex`。默认取第一个已登录者（`claude` 优先于 `codex`）。 |
| `plan_only` | `HICRUN_PLAN_ONLY` | 设为 `true`（`1`）时照常校验并复用已完成作业，但需新算的调用仅记录至 `<work>/PLAN-CALLS.jsonl` 后以 0 退出、不执行新作业。任一来源（环境变量、当前配置文件或 `/etc/hicrun/config.yaml`）启用即生效。默认：`false`。 |

`bin/hic` 将 `src/` 加入 `PYTHONPATH` 并运行 `python3 -m hicrun`，默认使用 `/usr/bin/python3`，除非 `HICRUN_PYTHON` 指定了另一个带 PyYAML 的解释器（安装器自动设置）。作业在 `PATH` 上所配容器引擎中运行；作业键记录 `images.yaml` 中的镜像 `sha256`，因此 Apptainer 与 Docker 的结果可互通（仅本地 Dockerfile 构建的镜像单独定键）；`job.json` 和 ledger 记录 `image_digest`。

`HICRUN_DEBUG=1` 或 `hic` 命令行任意位置的 `--debug` 会输出已知失败（下载、容器引擎、被拒调用）的完整 traceback，而非单行提示。

按组装版本依次查 `HICRUN_REFERENCES`、配置的根目录和 `~/.hicagent/references`。`genome.fa` 和索引要放在一起。准备和清理用排在首位的根目录。后备目录由 hicrun 管理、可写且有 FASTA 时，可以就地补算缺失的 GC 表。否则，缺表可能触发在首选目录从 UCSC 完整准备该组装。此后所有 bin 大小都优先读这份，调用会说明。手工管理的目录只读。

首次使用登记的 SIF 时读镜像核对 SHA-256，文件没变时复用检查结果。缺本地图时，`hic doctor` 列出数据集和第一个缺失的路径，包括缺少某一层的文件。

## 运行时设置（`hic settings`）

通过 `hic settings set <key> <value> --reason "..."` 或 `hic ui` / `hic serve` 的 **Settings** 页可在不改动 `config.yaml` 的前提下调整运行时设置。修改记录在当前配置文件旁的 `settings.db` 中（可用 `hic settings history` 查看修改人、时间与原因），优先级高于 `config.yaml`、低于环境变量。`hic settings` 同时管理 `convention` 级分析参数的实验室默认值（`<measure or query>.<parameter>`，见 `hic settings parameters`）。

| 键 | 环境变量 | 默认值 | 用途 |
| --- | --- | --- | --- |
| `cores` | `HICRUN_CORES` | `0`（CPU 亲和性 / 总核数） | 会话可用核数。 |
| `gpu` | `HICRUN_GPU` | *（空）* | GPU 分析使用的 CUDA 设备编号或 UUID。 |
| `prefer_light_images` | `HICRUN_PREFER_LIGHT_IMAGES` | `false`（安装器默认写 `true`） | 对列出的分析使用更轻量的 `same_results_as` 镜像。 |
| `heavy_store` | `HICRUN_HEAVY_STORE` | *（空）* | 跨工作目录共享的只读重作业目录。 |
| `cache` | — | *（空）* | 只读重作业缓存目录，未命中时拷入。 |
| `agent` | — | *（空：自动）* | `hic ask` 启动的编码 agent（`claude`、`codex` 或自动）。 |
| `ui_port` | `HICRUN_UI_PORT` | `8765` | `hic ui` / `hic serve` 的本地端口（`127.0.0.1`）；被占时顺延尝试后 19 个端口。 |
| `serve_max_jobs` | `HICRUN_SERVE_MAX_JOBS` | `0`（不限） | `hic serve` 最大并发问题数；超出的进入队列等待。 |
| `serve_resume_on_wait` | `HICRUN_SERVE_RESUME_ON_WAIT` | `true` | `hic wait` 超过 1 分钟时交由 `hic serve` 托管并在调用结束后恢复 agent；`false` 则原地等待。 |
| `serve_asset_refs` | — | *（空）* | 提交页额外提供的 `assets` git ref（逗号分隔，如 `main,bench`）。 |
| `serve_public_url` | — | *（空）* | `hic serve` MCP 工具返回链接的基准 URL（留空则沿用请求来源地址）。 |
| `history_lines` | — | `20` | `hic history` 默认显示的会话/调用条数（`0` 为全部）。 |
| `wait_max` | `HICRUN_WAIT_MAX` | `9m` | `hic wait` 默认最长等待时间（超时返回但调用继续运行）。 |
| `wait_every` | — | `1m` | `hic wait` 打印进度行的时间间隔。 |
| `download_timeout` | `HICRUN_DOWNLOAD_TIMEOUT` | `120` | 镜像或参考文件下载等待服务器响应的超时秒数。 |

## 磁盘

大文件下载（镜像或基因组）前，hic 会检查剩余空间，空间不足时中止并提示应改哪个设置（Apptainer 转换约需下载量的 5 倍，Docker/Podman 载入约需引擎存储中 4 倍空间）。中断的下载会在下次使用时续传。`hic doctor` 显示剩余空间；`hic doctor --disk` 列出镜像、参考文件、工作目录和引擎存储的占用。`hic clean --dry-run` 预览 `hic clean` 将清理的内容——仅限 hic 自己拉取的产物（未完下载、已不再登记的镜像、参考表建成后的基因组 FASTA），保留用户文件、登记数据、工作目录结果、正在下载的目录和在用镜像。

## 测试运行器的设置

`src/hicagent_config.py` 是独立模块，hicrun 不读取它。`scripts/test/tier.sh` 读取其 `runs` 设置（`HICAGENT_RUNS`，默认 `~/.local/share/hicagent/runs`）存放测试记录，`hicagent-bench` 也从 `HICAGENT_CONFIG` 或 `$XDG_CONFIG_HOME/hicagent/config.yaml` 读取自身配置。
