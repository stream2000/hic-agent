---
title: "快速开始"
status: current
source: "docs/quickstart.md (git blob 1778281e317d)"
---

> 中文镜像，以英文原文 `docs/quickstart.md` 为准（git blob 1778281e317d，2026-12-12 翻译）。原文改了，这份同一个提交跟着改；`python3 scripts/docs/zh_status.py` 列出过期的镜像。图在英文页上。

# 快速开始

就两张公开的 Hi-C 图问你的 agent 一个问题，约 15 分钟得到它的回答，以及回答依据的东西。HiCAgent 装在存放这些图的机器上（[安装](install.zh.md)）。

## 1. 启动你的 agent

在那台机器的终端里，给这个项目新建一个文件夹：

```sh
mkdir -p ~/my-project && cd ~/my-project
hic doctor
claude
```

`hic doctor` 说明什么已经就绪、哪些 agent 装了 HiCAgent 技能（缺的话 `hic setup agents` 把它链接进去）；`codex --sandbox danger-full-access` 和 `claude` 用法一样。

/// details | 结果放在哪、长时间运行、模型看到什么

结果和历史留在这个文件夹的 `./hic` 里，一个文件夹一份历史（[读结果页](../results.md)）。在经 ssh 登录的服务器上跑长分析，在 `tmux` 或 `screen` 里启动 agent。你的图留在服务器上；agent 的模型看到的是 agent 读的东西（[FAQ](../faq.md)）。

///

## 2. 说你想要什么

```text
Register the two example maps at https://hicagent.japaneast.cloudapp.azure.com/data/demo/dRAD21_UT.mm10.mapq_30.mcool and https://hicagent.japaneast.cloudapp.azure.com/data/demo/dRAD21_IAA.mm10.mapq_30.mcool (RAD21 degron mouse ES cells, untreated UT and auxin IAA, mm10) as demo_rad21, then tell me what changes when cohesin is removed.
```

agent 把两张图登记为数据集 `demo_rad21`（`hic register` 下载了它们，0.4 GB：[示例数据](../your-data.md#example-data)），找到接触衰减、环、区室和边界的分析（`hic list`、`hic describe`）并运行；用了 15 分钟。它的回答先说它处理的是什么，供你核对，再说限制每个数的东西：

```text
I registered both maps as demo_rad21, with conditions UT and IAA on mm10. [...]
- One map per condition. There are no replicates, so nothing can be tested statistically. Every number below is
  a difference between these two maps, not a tested difference between the conditions.
```

接着按主题：环的强度约减半（中心富集 2.93 → 1.46），强的 TAD 边界变少（315 → 175），区室分隔更强、位置几乎不变，接触衰减在几百 kb 处的肩变平了。

/// details | agent 运行了什么，第一次运行下载什么

两张图深度相差 3.8 倍，所以区室比较在等深度下做（边界分析本身就在等深度下读）。环的强度是两张图任一张上叫出的 858 个环；边界数是等深度下超过同一强度阈值的，边界在未处理的图上叫出（第 5 步）；不同的区室划分下 saddle 强度升高 +0.8 到 +1.1 log2（等深度 +1.09），4.4% 的 bin 换区室。技能让 Claude Code 运行 `hic` 命令时不弹出权限确认；别的命令照样会问。第一次运行时服务器还要下载分析所需的容器镜像和基因组文件（3.3 GB，放进 `~/.hicagent`）。

///

## 3. 看回答

在同一文件夹的另一个终端里：

```sh
hic ui
```

打开 `http://127.0.0.1:8765`（从笔记本上要先 `ssh -L 8765:127.0.0.1:8765 <host>`）。进行中的 session 会实时更新，回答和图随到随显，结束后切到 **Overview**。英文页上的截图标出三块：**1** agent 的回答，内联调用链接（来自 `(call N)` 引用）指向下方的调用列表；**2** **To keep in mind**，库找出的每个独立问题各列一次；**3** **Choices**，各次调用依赖的分析选择以及每个由谁定。回答是 agent 写的；它下面的各节来自运行记录。

## 4. 追问

```text
How does contact frequency fall with distance in the two? Show me the curves.
```

英文页上的图：P(s) 对距离及其局部斜率：未处理的斜率在 100 kb 附近有峰、在 1 Mb 附近下凹，这是环造成的肩；IAA 的图上斜率停在 −1.1 附近。

## 5. HiCAgent 指出了什么

Overview 把每个独立问题汇在 **To keep in mind**（**2**）下，agent 也把它们带进回答：

- **每个条件一张图**：每个数都是这两张图之间的差别，还不是去掉黏连蛋白的效应。每个条件有两个或更多生物学重复时，同样的调用会在条件之间检验。
- **边界在叫出它们的图上读**：在未处理的图上叫出、又在它上面读，偏向那张图。

/// details | 重复少时检验能给出多小的 p

检验是精确检验：每边两张图时最小的 p 是 1/3（每张图和自己的对照配对时是 0.5）；每边三张 0.1、四张 0.03（配对：0.25、0.125）。页面把这个下限印在效应旁边。对边界，页面说明怎么去掉偏差：更多未处理的图，或用别的数据叫出的边界。

///

## 6. 带走

```text
Write the methods for what we ran today, and make a page I can send to a colleague.
```

agent 用运行记录起草方法（`hic methods`），并生成不含你的路径的 session 页面（`hic report last --public`）。重跑 session 见[回来和重放](../reproduce.md)。

## 还能问什么

每一种都在 [例子](examples.zh.md) 里完整展示，来自十张已发表 Hi-C 图上的一个 session（RPE-1 细胞，黏连蛋白和 CTCF 敲低）。

- **查文库和重复**："Here are my CustardPy folders. Does any library look off, and do the replicates agree?"
- **看一个区域**："Show me chr21:24-32 Mb in all conditions, with the insulation and compartment tracks under the maps."
- **问环是不是变弱了**："Are the control loops weaker after each knockdown? Use the loops already called on the controls."

## 换成你自己的数据

说图在哪里（`.mcool`、`.cool` 或 `.hic` 文件，或流程的文件夹）、每个条件是什么、基因组版本，以及你对重复知道些什么：

```text
My maps are in ~/data/hic (mm10): UT is untreated, IAA is after auxin, two independent replicates each.
What changes after auxin?
```

agent 就地登记这些图并告诉你它读到了什么；要核对什么见[你自己的数据](../your-data.md)。要改从笔记本上的 app 用，见[从笔记本上的 app 用](serve.zh.md#from-your-laptops-app)。

哪里不对：[排查问题](../faq.md#troubleshooting)。
