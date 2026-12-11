---
title: "安装"
status: current
source: "docs/install.md (git blob 46d003918925)"
---

> 中文镜像，以英文原文 `docs/install.md` 为准（git blob 46d003918925，2026-12-11 翻译）。原文改了，这份同一个提交跟着改；`python3 scripts/docs/zh_status.py` 列出过期的镜像。

# 安装

把 HiCAgent 装在存放接触图的服务器上，然后在那里和你的编码 agent 说话。一行命令，不要 root，几秒钟。

## 安装

```sh
curl -fsSL https://hicagent.japaneast.cloudapp.azure.com/install.sh | bash
```

要一个普通用户账号和一个容器引擎（Apptainer、Docker 或 Podman）；没有引擎时，安装程序打印把 Apptainer 装进你 home 的那条命令。所有东西都装进你的 home（`~/.hicagent/` 和命令 `~/.local/bin/hic`）；分析软件在容器镜像里，某个作业第一次用到时才下载。安装程序把 HiCAgent 技能链接进它找到的编码 agent，检查这台机器，最后给出下一步：

```text
Ready: nothing blocks a run.
Next:
    cd to your project folder, run claude (or codex, agy) and say what you want, e.g. "Register the two example maps at https://hicagent.japaneast.cloudapp.azure.com/data/demo/dRAD21_UT.mm10.mapq_30.mcool and https://hicagent.japaneast.cloudapp.azure.com/data/demo/dRAD21_IAA.mm10.mapq_30.mcool (RAD21 degron mouse ES cells, untreated UT and auxin IAA, mm10) as demo_rad21, then tell me what changes when cohesin is removed."
```

没就绪的行以修好它的命令结尾；`hic doctor` 随时重做同样的检查。哪里不对：[排查问题](../faq.md#troubleshooting)。

## 然后问你的 agent

```sh
cd ~/my-project
claude
```

```text
My maps are in ~/data/hic (mm10): UT is untreated, IAA is after auxin, two independent replicates each.
What changes after auxin?
```

agent 就地登记这些图，告诉你它读到了什么，然后运行分析；`hic ui` 在浏览器里给出结果。[快速开始](quickstart.zh.md)把一个问题从头走到尾；[你自己的数据](../your-data.md)说明关于你的图要告诉 agent 什么。项目网站的[安装页](https://hicagent.japaneast.cloudapp.azure.com/install/)是这一页的短版。

## 参考

/// details | 装在哪台机器，以及别的路线

装在存放接触图、有计算资源的那台机器上，agent 也在那里运行。你人在哪里，只决定怎么连过去：

| 你的情况 | 装在哪里 | 怎么用 | 你的 agent 能做什么 |
|---|---|---|---|
| 接触图在一台你能连上的服务器上（常见情况；推荐） | 那台服务器 | 任何让 agent 在那台机器上运行的方式：ssh 进去的终端、VS Code 或 Cursor 的 Remote-SSH，或者工作区放在服务器上的 agent app。`cd` 到项目里运行 `claude` 或 `codex`：安装程序已经把技能链接进去。不需要 `hic serve`；`hic ui` 显示结果页（转发它的端口） | 什么都能做。它用你的权限在自己的 shell 里调用 hic，读每一个结果文件，在库旁边写自己的代码并运行，也用你的其他工具。这就是评测测的那个 agent |
| 想留在笔记本上的 app 里用（Claude Code、Codex、Claude 桌面 app） | 那台服务器，再在上面运行 `hic serve` | 照 `hic serve --print-mcp-config` 打印的几行建 SSH 隧道、登记端点，然后在你的 app 里问（[从笔记本上的 app 用](serve.zh.md#from-your-laptops-app)） | 通过 MCP 工具用库里的分析。整个问题可以交给服务器上的 agent，它在那里作为管理者自己的 agent 运行，也跑自己的代码。笔记本上的 agent 读不到服务器上的文件；它把一个 session 下载下来在本地处理 |
| 不用终端 | 不用装：实验室的服务器运行 `hic serve` | 在浏览器里用它的 Submit 页和 session 页 | 提一个问题；读答案、答案靠什么成立、图 |
| 想在 Mac 上试一试 | Mac 本机，用 Colima（镜像在它的虚拟机里约 20 GB） | 用来在[示例图](../your-data.md#example-data)上试用；真实数据装在存放数据的服务器上 | 和第一行一样，用在小数据上 |

///

/// details | 选项、升级、PATH、之后才装的 agent

选项写在 `bash -s --` 后面：

```sh
curl -fsSL https://hicagent.japaneast.cloudapp.azure.com/install.sh \
  | bash -s -- --edition full --yes
```

| 选项 | 作用 |
|---|---|
| `--edition light` 或 `full` | 分析在哪些镜像里运行（见下） |
| `--images <dir>`、`--references <dir>` | 镜像和基因组文件放在哪里（见下） |
| `--prefix <dir>` | 装到 `<dir>` 而不是 `~/.hicagent` |
| `--no-agents` | 不把技能链接进任何 agent |
| `--yes` | 所有问题都答是 |
| `--dry-run` | 只打印要做什么，不改任何东西 |
| `--version <ref>` | 从 git 来源（`--from`）安装时，指定分支、标签或提交 |
| `--uninstall` | 删掉安装程序创建的东西 |

脚本开头列出全部选项。再运行同一行就是升级；它保留你的配置，版本也一样。安装程序自己找到或做出一个带 PyYAML 的 Python，并会提出把 `~/.local/bin` 加进 shell 的 PATH；不同意的话，自己把 `export PATH="$HOME/.local/bin:$PATH"` 加进 shell 的启动文件。之后才装的 agent 用 `hic setup agents` 拿到技能。脚本很短：运行之前先读一遍。设置在 `~/.hicagent/config.yaml`；结果不放在 `~/.hicagent`，每个项目放在自己的 `./hic` 里。

///

/// details | 镜像和基因组文件放在另一块盘上

镜像（最多约 30 GB）和基因组参考（每个组装几 GB）在第一次用到时取到 `~/.hicagent/images` 和 `~/.hicagent/references`，用网址登记的接触图下载到 `~/.hicagent/data`。home 有配额时，把它们放到更大的盘上：安装时用 `--images <dir> --references <dir>`，或者配置文件里的 `images:`、`references:`、`data:`（[CONFIG](CONFIG.zh.md)）。`hic doctor --disk` 列出各部分占的磁盘。hg38、hg19、mm10 和 mm39 在第一次用到时自动准备。

///

/// details | 轻量版还是完整版

`--edition` 选分析在哪些镜像里运行。两版的分析定义相同。

| 版本 | 怎么运行 | 示例图区室比较的下载量 |
|---|---|---|
| `light`（默认） | 78 个分析中的 71 个，以及比较这一步，在 `custardpy-slim-3.6.1`（1.4 GB）里运行；它声明与 `custardpy-3.6.1` 输出相同（在核对数据上，表格逐字节相同，Cooler 文件内容相同）。其余的在各自指定的镜像里运行。 | 3.7 GB |
| `full` | 每个分析都在它指定的镜像里运行（单是 `custardpy-3.6.1` 就有 27.6 GB）。 | 约 30 GB |

结果页和 `hic methods` 会写明某个作业是否在替代镜像里运行。之后要切换：`hic settings set prefer_light_images false --reason "..."`（或 `true`）。

///

//// details | 容器引擎、macOS、Windows

/// tab | Linux

Apptainer 和 Docker 跑通过每一个分析；Podman 还没有。Docker 需要你的账号在 `docker` 组里。没有引擎时，`hic doctor` 打印一条命令，把 Apptainer 装进你的 home。

///

/// tab | macOS

用带 Linux 虚拟机的引擎。HiCAgent 在一台 Apple 芯片的 Mac 上用 [Colima](https://github.com/abiosoft/colima) 跑过（发行版二进制，不需要管理员权限），启动方式：

```sh
colima start --vm-type vz --vz-rosetta
```

虚拟机是 6 核、12 GB 内存。

安装和 `hic doctor` 都在那里跑过，一个分析也在示例图上跑过：两张图的区室比较，约 4 分钟。Docker Desktop 是另一条常见路线，还没有试过。镜像是为 x86_64 构建的，所以在 Apple 芯片上 Rosetta 比单纯模拟快得多。

///

/// tab | Windows

没有测试过。

///

/// warning | Docker 虚拟机里的磁盘

镜像在虚拟机里解开后占的空间比下载大小多：第一个 TAD 边界问题会再拉两个镜像，用轻量镜像时三个镜像在虚拟机里约 20 GB。给它留够磁盘。

///

////

/// details | Codex 在它的沙箱里

第一条路上，Claude Code 和 Codex 都不经询问就运行 hic 的分析命令（`hic list`、`describe`、`samples`、`query`、`measure`、`compare`、`register`、`wait` 等读和跑的命令），别的什么都不限制。Claude Code 由技能说明这一点；对 Codex，`hic setup agents`（安装程序会运行它）写一个 Codex 自己的规则文件 `~/.codex/rules/hicagent.rules`，列的是同一组命令：Codex 在沙箱外运行这些命令，因为它们要在项目文件夹里写工作文件夹 `./hic`、要启动容器，沙箱不允许。你的 Codex 沙箱模式和批准设置不变：`hic python`、`hic ask`、`hic clean`、`hic setup`、`hic export` 以及其他所有命令照旧经过它们。`hic setup agents --remove` 会删掉这个文件。

不在终端里用 Codex（`codex exec`，写在脚本里）时，在不是 git 仓库的文件夹里要多加一个选项：

```sh
codex exec --skip-git-repo-check "Register my maps in /data/project/maps as project and check their quality"
```

在 Codex 的沙箱根本起不来的机器上（不允许用户命名空间，比如 Ubuntu 24.04），hic 的命令照样能跑，但其他所有命令都会失败（`bwrap: Creating new namespace failed`），包括读结果文件：在那里用 `--sandbox danger-full-access` 启动 Codex（安装程序的最后一行和 `hic doctor` 会在那种机器上这么说）。这只关系到你自己的 Codex：`hic ask` 和 `hic serve` 让 Codex 以完全访问运行。

///

/// details | 安装程序完整的最后一屏

在一台经 ssh 登录的 Linux 服务器上全新安装的结尾（Apptainer，找到三个 agent，都还没登录）：

```text
==> Doctor
HiCAgent doctor: hicrun 0.9.0 (a62cff4) at ~/.hicagent/hic-agent (12 items ok)
  warn  claude  2.1.340 (Claude Code); not logged in (its login has expired, or was never made); skill installed
                -> On the server, as the account that runs hic, run claude auth login (for a service that runs unattended: claude setup-token, and set CLAUDE_CODE_OAUTH_TOKEN in the profile's environment); then run hic doctor again
  warn  codex   codex-cli 0.172.0; not logged in (its login has expired, or was never made); skill installed
                -> On the server, as the account that runs hic, run codex login (or set OPENAI_API_KEY in the profile's environment); then run hic doctor again
  warn  agy     1.5.27; not logged in; skill installed
                -> agy, then sign in

Ready for analyses. Before an agent runs here (hic ask, hic serve), act on: claude, codex, agy (above).

HiCAgent is installed in ~/.hicagent (~/.local/bin/hic; config ~/.hicagent/config.yaml).
  Agents:   claude (not logged in), codex (not logged in), agy (not logged in)
  Engine:   apptainer
  Next:
    cd to your project folder, run claude (or codex, agy) and say what you want, e.g. "Register the two example maps at https://hicagent.japaneast.cloudapp.azure.com/data/demo/dRAD21_UT.mm10.mapq_30.mcool and https://hicagent.japaneast.cloudapp.azure.com/data/demo/dRAD21_IAA.mm10.mapq_30.mcool (RAD21 degron mouse ES cells, untreated UT and auxin IAA, mm10) as demo_rad21, then tell me what changes when cohesin is removed."
```


`warn` 不会挡住运行。`Next` 这一行是从机器上读出来的，不问你：还没登记数据集时，它给出[示例图](../your-data.md#example-data)那句话；登记过之后，给出说你自己的图的那句。在经 ssh 登录、没有编码 agent 的服务器上，它给出把 Claude Code 装进你的 home 的那一行（不需要 root），说明从笔记本上用 VS Code 或 Cursor 的 Remote-SSH 就能在那里运行它，另外给出 `hic serve` 这条路，供笔记本上的 app 使用。

///

## 卸载

安装程序的 `--uninstall` 只删它记录过自己创建的东西；`hic setup agents --remove` 只删你的 agent 里的技能链接：

```sh
bash ~/.hicagent/hic-agent/install.sh --uninstall
hic setup agents --remove
```

你的数据、配置和镜像都保留；要腾出空间，自己删掉镜像文件夹（`~/.hicagent/images`，或用 `--images` 指定的文件夹）。

## 从克隆的仓库安装

```sh
git clone --recurse-submodules \
  https://hicagent.japaneast.cloudapp.azure.com/git/hic-agent.git
cd hic-agent && bash install.sh --from .
```

安装那一行用的是同一份代码的 tarball；安装前要核对它，见 [能信任 curl | bash 吗？](../faq.md#installing-and-running-on-a-server)。这个克隆是只读的；库是 `assets/` 这个子模块。GitHub 上的两个仓库在论文发表时公开。`hic` 命令需要 Python 3.10 或更新版本，带 PyYAML。没有安装程序写的配置文件时，`prefer_light_images` 是关的（完整版）。[Dockerfile](../../Dockerfile) 的开头写了在 Docker 里构建和运行 HiCAgent 的命令，`.devcontainer/` 能打开一个可以直接用的 Codespace。各个文件夹和每项设置见[配置](CONFIG.zh.md)；开发环境见[参与贡献](CONTRIBUTING.zh.md)。

**下一步：**[快速开始](quickstart.zh.md)。
