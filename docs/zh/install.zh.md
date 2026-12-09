---
title: "安装"
status: current
source: "docs/install.md (git blob 9d86c7e82aea)"
---

> 中文镜像，以英文原文 `docs/install.md` 为准（git blob 9d86c7e82aea，2026-12-09 翻译）。原文改了，这份同一个提交跟着改；`python3 scripts/docs/zh_status.py` 列出过期的镜像。

# 安装

简短版在 [README](README.zh.md#快速开始)，这一页写细节。

```sh
curl -fsSL https://hicagent.japaneast.cloudapp.azure.com/install.sh | bash
```

不要 root，全部装在你的家目录：代码和分析库在 `~/.hicagent/`，设置在 `~/.hicagent/config.yaml`（[配置](CONFIG.zh.md)），命令只有一个 `~/.local/bin/hic`。几秒钟装好（要另建一个带 PyYAML 的 Python 时约一分钟），它把 HiCAgent 技能链接进它找到的编码 agent（Claude Code、Codex、Gemini CLI、Antigravity），最后跑 `hic doctor`。再跑一次就是升级。脚本不长：跑之前先读一遍。选项写在 `bash -s --` 后面（`--help` 列出全部）：

```sh
curl -fsSL https://hicagent.japaneast.cloudapp.azure.com/install.sh | bash -s -- --edition full --yes
```

## 要求

普通用户账号，加一个容器引擎：Apptainer、Docker 或 Podman。在 Linux 上，Apptainer 和 Docker 都把每个分析从头到尾跑过；Podman 还没有。在 macOS 上，HiCAgent 在一台 Apple 芯片的 Mac 上用 Colima（下载发布的二进制，不需要管理员权限）跑过，用 `colima start --vm-type vz --vz-rosetta` 启动：安装器、`hic doctor`、`hic demo` 都在那里跑通，demo 约 4 分钟。Docker Desktop 是另一条常见的路，我们没试过。镜像是 linux/amd64，Apple 芯片上有 Rosetta 会快很多。镜像在 Docker 虚拟机里解开后比下载体积占地方：第一个 TAD 边界问题会再拉两个镜像（hmmlearn 和 TADCompare），用 `custardpy-slim` 时三个加起来在虚拟机里约 20 GB，要给够磁盘。Windows 没测过。Docker 的 containerd 镜像存储（Docker Desktop 和 Docker Engine 29 的默认）不用另外设置；`~/.docker/config.json` 里写了、但 PATH 上没有的凭证助手（比如残留的 `"credsStore": "desktop"`），`hic doctor` 会报出来。一个引擎都没有时，`hic doctor` 给出一条把 Apptainer 装进家目录的命令。主机上不另装别的：分析软件都在镜像里，某个作业第一次用到某个镜像时才下载。

## 轻量版或完整版

`--edition` 决定分析在哪些镜像里跑：

| 版本 | 怎么跑 | demo 要下载 |
|---|---|---|
| `light`（默认） | 78 个分析里的 71 个，加上比较这一步，在 `custardpy-slim-3.6.1`（1.4 GB）里跑；它登记为与 `custardpy-3.6.1` 给出相同输出（在参考数据上表格逐字节相同，Cooler 文件内容相同）。其余分析在各自指定的镜像里跑。 | 3.7 GB |
| `full` | 每个分析都在它指定的镜像里跑：也就是评测时的配置（光 `custardpy-3.6.1` 就有 27.6 GB）。 | 约 30 GB |

版本就是配置里的 `prefer_light_images` 这一项；两个版本的分析定义完全一样。某个作业在替身镜像里跑过时，结果页和 `hic methods` 会写明；`hic doctor` 显示现在是哪个版本。以后要换，用 `hic settings set prefer_light_images false --reason "..."`（或 `true`）。重跑安装器时不带 `--edition`，配置文件保持原样。

## demo

`hic demo` 下载两张小鼠 ES 细胞的 Micro-C 接触图（chr1 和 chr12，RAD21 降解前和加生长素后；Hsieh 等 2022，GEO GSE178982），登记后跑一个组合分析（composite analysis）：去掉黏连蛋白后 A/B 区室有没有变？第一次运行要下载接触图（0.4 GB）、轻量镜像（1.4 GB）、UCSC 的 mm10 基因组（0.9 GB，用来做给区室特征向量定向的 GC 表），以及计算这张表的镜像（1.0 GB），都从项目门户下（接触图和基因组下不到时自动改从 OSF 和 UCSC 下）；家目录要留出约 6 GB。在 Linux 服务器的全新家目录里实测：第一次 9.5 分钟（其中下载 3 分钟），之后约 20 秒。`hic demo --plan` 告诉你它还要下载什么。它打印结果页和一句话的答案。

命令因已知原因失败时（下载、容器引擎、被拒的调用），只打印一行原因和该怎么办；`--debug`（或 `HICRUN_DEBUG=1`）显示完整的 traceback。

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
