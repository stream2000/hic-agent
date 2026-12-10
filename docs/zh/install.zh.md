---
title: "安装"
status: current
source: "docs/install.md (git blob dabfc9d35903)"
---

> 中文镜像，以英文原文 `docs/install.md` 为准（git blob dabfc9d35903，2026-12-10 翻译）。原文改了，这份同一个提交跟着改；`python3 scripts/docs/zh_status.py` 列出过期的镜像。

# 安装

```sh
curl -fsSL https://hicagent.japaneast.cloudapp.azure.com/install.sh | bash
```

不需要 root，所有东西都装进你的 home：代码和库在 `~/.hicagent/`，设置在 `~/.hicagent/config.yaml`，再加一个命令 `~/.local/bin/hic`。结果不放在那里：每个项目把自己的结果放在 `./hic`，也就是你运行 `hic` 或你的 agent 的那个文件夹里。安装只要几秒，会把 HiCAgent 技能链接进它找到的编码 agent（Claude Code、Codex、Gemini CLI、Antigravity），最后运行 `hic doctor`。脚本很短：运行之前先读一遍。选项写在 `bash -s --` 后面（`--help` 列出全部）：

```sh
curl -fsSL https://hicagent.japaneast.cloudapp.azure.com/install.sh | bash -s -- --edition full --yes
```

再运行同一行就是升级。

## 要求

一个普通用户账号和一个容器引擎：Apptainer、Docker 或 Podman。主机上不再装别的东西：分析软件都在容器镜像里，某个作业第一次用到某个镜像时才下载。

/// tab | Linux

Apptainer 和 Docker 跑通过每一个分析；Podman 还没有。没有引擎时，`hic doctor` 打印一条命令，把 Apptainer 装进你的 home。

///

/// tab | macOS

用带 Linux 虚拟机的引擎。HiCAgent 在一台 Apple 芯片的 Mac 上用 [Colima](https://github.com/abiosoft/colima) 跑过（发行版二进制，不需要管理员权限），启动方式：

```sh
colima start --vm-type vz --vz-rosetta
```

安装、`hic doctor` 和 `hic demo` 都在那里跑过，demo 约 4 分钟。Docker Desktop 是另一条常见路线，还没有试过。镜像是为 x86_64 构建的，所以在 Apple 芯片上 Rosetta 比单纯模拟快得多。

///

/// tab | Windows

没有测试过。

///

/// warning | Docker 虚拟机里的磁盘

镜像在虚拟机里解开后占的空间比下载大小多：第一个 TAD 边界问题会再拉两个镜像，用轻量镜像时三个镜像在虚拟机里约 20 GB。给它留够磁盘。

///

## 轻量版还是完整版

`--edition` 选分析在哪些镜像里运行。两版的分析定义相同。

| 版本 | 怎么运行 | demo 下载 |
|---|---|---|
| `light`（默认） | 78 个分析中的 71 个，以及比较这一步，在 `custardpy-slim-3.6.1`（1.4 GB）里运行；它登记为与 `custardpy-3.6.1` 输出相同（在参考数据上，表格逐字节相同，Cooler 文件内容相同）。其余的在各自指定的镜像里运行。 | 3.7 GB |
| `full` | 每个分析都在它指定的镜像里运行（单是 `custardpy-3.6.1` 就有 27.6 GB）。 | 约 30 GB |

结果页和 `hic methods` 会写明某个作业是否在替代镜像里运行。之后要切换：`hic settings set prefer_light_images false --reason "..."`（或 `true`）。

## 安装程序打印什么

在一台 Linux 服务器上全新安装的结尾（Apptainer，找到三个 agent，都还没登录）：

```text
==> Doctor
HiCAgent doctor: hicrun 0.9.0 (4b25c7c) at ~/.hicagent/hic-agent (10 items ok)
  warn  Images      ~/.hicagent/images: 0 of 7 present; the rest (25.9 GB) are pulled on first use; 487.7 GB free
                    -> hic setup images --all   (optional: pull them all now)
  warn  References  none at ~/.hicagent/references; made for an assembly when an analysis first needs it
                    -> hic setup references hg38   (optional: prepare one now)
  warn  claude      2.1.340 (Claude Code); not logged in; skill installed
                    -> claude, then /login
  warn  codex       codex-cli 0.172.0; not logged in; skill installed
                    -> codex login
  warn  agy         1.5.27; not logged in; skill installed
                    -> agy, then sign in

Ready: nothing blocks a run. Start with: hic register <name> <your maps>, or hic demo with no maps at hand
```

每一条没就绪的行都以修好它的命令结尾；`warn` 不会挡住运行。随时运行 `hic doctor` 都能看到同样的检查；`hic doctor --disk` 另外列出镜像、参考文件、工作文件夹和引擎存储占用的磁盘。

## 卸载

```sh
bash ~/.hicagent/hic-agent/install.sh --uninstall   # 只删安装程序记录过自己创建的东西
hic setup agents --remove                          # 只删你的 agent 里的技能链接
```

你的数据、配置和镜像都保留。

## 从克隆的仓库安装

```sh
git clone --recurse-submodules https://hicagent.japaneast.cloudapp.azure.com/git/hic-agent.git
cd hic-agent && bash install.sh --from .
```

这个克隆是只读的；库是 `assets/` 这个子模块。GitHub 上的两个仓库在论文发表时公开。`hic` 命令需要 Python 3.10 或更新版本，带 PyYAML。没有安装程序写的配置文件时，`prefer_light_images` 是关的（完整版）。[Dockerfile](../../Dockerfile) 的开头写了在 Docker 里构建和运行 HiCAgent 的命令，`.devcontainer/` 能打开一个可以直接 `hic demo` 的 Codespace。各个文件夹和每项设置见[配置](CONFIG.zh.md)；开发环境见[参与贡献](CONTRIBUTING.zh.md)。

**下一步：**[快速开始](../quickstart.md)：登记你的数据并问你的 agent，或者跑 demo。
