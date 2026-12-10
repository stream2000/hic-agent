---
title: "安装"
status: current
source: "docs/install.md (git blob 4b1e80856f79)"
---

> 中文镜像，以英文原文 `docs/install.md` 为准（git blob 4b1e80856f79，2026-12-10 翻译）。原文改了，这份同一个提交跟着改；`python3 scripts/docs/zh_status.py` 列出过期的镜像。

# 安装

把 HiCAgent 装在存放接触图、有计算资源的那台机器上，你的 agent 也在那里运行。你人在哪里，只决定怎么连过去：

| 你的情况 | 装在哪里 | 怎么用 | 你的 agent 能做什么 |
|---|---|---|---|
| 接触图在一台你能连上的服务器上（常见情况；推荐） | 那台服务器 | 任何让 agent 在那台机器上运行的方式：ssh 进去的终端、VS Code 或 Cursor 的 Remote-SSH，或者工作区放在服务器上的 agent app。`cd` 到项目里运行 `claude` 或 `codex`：安装程序已经把技能链接进去。不需要 `hic serve`；`hic ui` 显示结果页（转发它的端口） | 什么都能做。它用你的权限在自己的 shell 里调用 hic，读每一个结果文件，在库旁边写自己的代码并运行，也用你的其他工具。这就是评测测的那个 agent |
| 想留在笔记本上的 app 里用（Claude Code、Codex、Claude 桌面 app） | 那台服务器，再在上面运行 `hic serve` | 照 `hic serve --print-mcp-config` 打印的几行建 SSH 隧道、登记端点，然后在你的 app 里问（[从笔记本上的 app 用](serve.zh.md#from-your-laptops-app)） | 通过 MCP 工具用库里的分析。整个问题可以交给服务器上的 agent，它在沙箱里跑自己的代码。笔记本上的 agent 读不到服务器上的文件；它把一个 session 下载下来在本地处理 |
| 不用终端 | 不用装：实验室的服务器运行 `hic serve` | 在浏览器里用它的 Submit 页和 session 页 | 提一个问题；读答案、答案靠什么成立、图 |
| 想在 Mac 上试一试 | Mac 本机，用 Colima（镜像在它的虚拟机里约 20 GB） | 用来试用和跑 demo；真实数据装在存放数据的服务器上 | 和第一行一样，用在小数据上 |

第一条路上，技能让 Claude Code 不经询问就能运行 hic 的分析命令，别的什么都不限制。如果你自己在 Codex 的默认沙箱里运行它，它要求时批准在沙箱外运行 `hic`（分析要启动容器，沙箱不允许），或者用 `--sandbox danger-full-access` 启动 Codex。这只关系到你自己交互使用的 Codex：`hic ask`、`hic serve` 和评测都让 Codex 在 Apptainer 沙箱里以完全访问运行。

短版（一行命令加第一个结果）在项目网站的[安装页](https://hicagent.japaneast.cloudapp.azure.com/install/)。这一页讲细节。

```sh
curl -fsSL https://hicagent.japaneast.cloudapp.azure.com/install.sh | bash
```

不需要 root，所有东西都装进你的 home：代码和库在 `~/.hicagent/`，设置在 `~/.hicagent/config.yaml`，再加一个命令 `~/.local/bin/hic`。结果不放在那里：每个项目把自己的结果放在 `./hic`，也就是你运行 `hic` 或你的 agent 的那个文件夹里。安装只要几秒，会把 HiCAgent 技能链接进它找到的编码 agent（Claude Code、Codex、Gemini CLI、Antigravity），运行 `hic doctor`，最后给出这台机器上的下一步：从机器上读出来，不问你。脚本很短：运行之前先读一遍。选项写在 `bash -s --` 后面（`--help` 列出全部）：

```sh
curl -fsSL https://hicagent.japaneast.cloudapp.azure.com/install.sh \
  | bash -s -- --edition full --yes
```

再运行同一行就是升级；它保留你的配置，版本（edition）也一样。安装程序自己找到或做出一个带 PyYAML 的 Python，并会提出把 `~/.local/bin` 加进 shell 的 PATH。之后才装的 agent 用 `hic setup agents` 拿到技能。

镜像（最多约 30 GB）和基因组参考（每个组装几 GB）在第一次用到时取到 `~/.hicagent/images` 和 `~/.hicagent/references`，用网址登记的接触图下载到 `~/.hicagent/data`。home 有配额时，把它们放到更大的盘上：这里用 `--images <dir> --references <dir>`，或者配置文件里的 `images:`、`references:`、`data:`（[CONFIG](CONFIG.zh.md)）。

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
| `light`（默认） | 78 个分析中的 71 个，以及比较这一步，在 `custardpy-slim-3.6.1`（1.4 GB）里运行；它声明与 `custardpy-3.6.1` 输出相同（在核对数据上，表格逐字节相同，Cooler 文件内容相同）。其余的在各自指定的镜像里运行。 | 3.7 GB |
| `full` | 每个分析都在它指定的镜像里运行（单是 `custardpy-3.6.1` 就有 27.6 GB）。 | 约 30 GB |

结果页和 `hic methods` 会写明某个作业是否在替代镜像里运行。之后要切换：`hic settings set prefer_light_images false --reason "..."`（或 `true`）。

## 安装程序打印什么

在一台经 ssh 登录的 Linux 服务器上全新安装的结尾（Apptainer，找到三个 agent，都还没登录）：

```text
==> Doctor
HiCAgent doctor: hicrun 0.9.0 (a62cff4) at ~/.hicagent/hic-agent (12 items ok)
  warn  claude  2.1.340 (Claude Code); not logged in; skill installed
                -> claude, then /login
  warn  codex   codex-cli 0.172.0; not logged in; skill installed
                -> codex login
  warn  agy     1.5.27; not logged in; skill installed
                -> agy, then sign in

Ready: nothing blocks a run.

HiCAgent is installed in ~/.hicagent (~/.local/bin/hic; config ~/.hicagent/config.yaml).
  Agents:   claude (not logged in), codex (not logged in), agy (not logged in)
  Engine:   apptainer
  Next:
    The HiCAgent skill is linked into claude, codex, agy; cd to your project folder and run claude (or codex, agy), then ask about your Hi-C data in your own words
    Codex in its default sandbox: approve running hic outside the sandbox when it asks (the analyses start containers), or start it with --sandbox danger-full-access
    Your maps: the agent registers them where they are (hic register <name> <folder or files>); no maps at hand: hic demo (about 10 min the first time; downloads 0.4 GB of maps; under a minute after)
```

从这里起可以交给你的 agent：在项目文件夹里启动它（`cd <project>`，然后 `claude` 或 `codex`），告诉它接触图在哪里、你想知道什么。下面的命令就是它运行的；你也可以自己敲。

每一条没就绪的行都以修好它的命令结尾；`warn` 不会挡住运行。`Next` 这几行是从机器上读出来的，不问你。在经 ssh 登录、没有编码 agent 的服务器上，它给出把 Claude Code 装进你的 home 的那一行（`curl -fsSL https://claude.ai/install.sh | bash`，不需要 root），说明从笔记本上用 VS Code 或 Cursor 的 Remote-SSH 就能在那里运行它，另外给出 `hic serve` 这条路，供笔记本上的 app 使用。在 Mac 上它说明这只适合试用和 demo。随时运行 `hic doctor` 都能看到同样的检查和同样的下一步；`hic doctor --disk` 另外列出镜像、基因组文件、`./hic` 里的结果和引擎存储占用的磁盘。

## 卸载

安装程序的 `--uninstall` 只删它记录过自己创建的东西；`hic setup agents --remove` 只删你的 agent 里的技能链接：

```sh
bash ~/.hicagent/hic-agent/install.sh --uninstall
hic setup agents --remove
```

你的数据、配置和镜像都保留；要腾出空间，自己删掉镜像文件夹。

## 从克隆的仓库安装

```sh
git clone --recurse-submodules \
  https://hicagent.japaneast.cloudapp.azure.com/git/hic-agent.git
cd hic-agent && bash install.sh --from .
```

这个克隆是只读的；库是 `assets/` 这个子模块。GitHub 上的两个仓库在论文发表时公开。`hic` 命令需要 Python 3.10 或更新版本，带 PyYAML。没有安装程序写的配置文件时，`prefer_light_images` 是关的（完整版）。[Dockerfile](../../Dockerfile) 的开头写了在 Docker 里构建和运行 HiCAgent 的命令，`.devcontainer/` 能打开一个可以直接 `hic demo` 的 Codespace。各个文件夹和每项设置见[配置](CONFIG.zh.md)；开发环境见[参与贡献](CONTRIBUTING.zh.md)。

**下一步：**[快速开始](../quickstart.md)：描述你的接触图并问你的 agent，或者跑 demo。
