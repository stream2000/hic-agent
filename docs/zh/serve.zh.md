---
title: "把 HiCAgent 当服务运行"
status: current
source: "docs/serve.md (git blob 3e8b247e60d3)"
---

> 中文镜像，以英文原文 `docs/serve.md` 为准（git blob 3e8b247e60d3，2026-12-09 翻译）。原文改了，这里在同一个提交里跟着改。

# 把 HiCAgent 当服务运行

`hic serve` 在放数据（和镜像）的那台机器上跑一个进程：给人用的提交页、给其他机器上的 agent 用的 MCP 端点，和一个无头 agent 的队列。它只绑 127.0.0.1，没有账号；从别的机器访问要转发端口（`ssh -L 8765:127.0.0.1:8765 <server>`）。端口被占用时用下一个空闲端口，并打印它选的地址。

```sh
hic serve                          # 打印页面和 MCP 端点的地址
hic serve --print-mcp-config       # 怎么在 Claude Code 和 Codex 里注册端点（端口变了要加 --port）
```

## 两种用法

**把问题交出去。** 在提交页输入，或者在 agent 里调用 `hic_submit`。服务器上的无头 agent（Claude Code 或 Codex，模型自选）用 HiCAgent 回答。你得到一个 session 页，结束时还有答案和它靠什么成立：做过的选择、要处理的问题、没定的分叉、值得看的图。`hic_job` 加 `wait=50` 可以等它结束。

**自己跑分析。** 你自己的 agent（比如笔记本上 Claude app 里的 Claude）用 `hic_list` 和 `hic_describe` 找到分析，用 `hic_run` 运行，再读结果。服务器像有 shell 的 agent 一样运行命令，所以长调用不会被你的 agent 自己的 shell 超时打断。

```text
hic_run  argv=["query", "boundary_comparison", "demo_rad21"]
         -> Session 20261209-160201-9a73, run 1: finished   （调用的第一屏：选择、读数、结果文件）
hic_run  session="20261209-160201-9a73"  argv=["measure", "insulation_profile", "demo_rad21"]
hic_result  call="last"      最后一次调用的完整结果页
hic_problems                 所有调用的问题，每个只列一次
```

`hic_run` 只运行 `hic query`、`hic measure` 和 `hic compare`。一次调用就开一个 session 并返回它的 id；给出用户的问题（原话）来给 session 命名（不给就用命令行当名字），后面的调用带上这个 session，就归在一起。还在跑的调用会这样说；用 `session`、`run` 和 `wait=50` 再问一次。
你的 agent 回答完用户后，用 `hic_run` 加 `session` 和 `answer` 记下答案：session 页就把答案和调用放在一起，并带上报告；答案一直没记的 session 只有调用，没有报告。

## 工具

| 工具 | 作用 |
|---|---|
| `hic_list`、`hic_describe`、`hic_datasets`、`hic_samples`、`hic_methods` | 找到并读分析（定义页，加 `code` 还能读背后的代码）和数据集（只读；本机上也有 `hic mcp`）。 |
| `hic_history`、`hic_result`、`hic_problems`、`hic_settings` | 读调用做了什么：结果页、问题、实验室的设置（只读）。 |
| `hic_run` | 在服务器上运行 `hic query`、`measure` 或 `compare`，记成一个聊天 session 的调用。 |
| `hic_profiles`、`hic_submit`、`hic_job`、`hic_jobs`、`hic_cancel` | 把问题交给无头 agent：它的档案和数据集、提交、状态和答案、最近的任务、取消。 |

## 远程 agent 能看到什么，记录了什么

远程 agent 看到结果页显示的东西（读数、选择、问题、答案在哪里）、定义页（`hic_describe` 加 `detail`，带来源）、分析背后的代码（`hic_describe` 加 `code` 并给一个名字：量的配方或查询的脚本，带行号，长文件分段给）和数据集的登记。服务器上的其他文件它读不到。agent 需要读代码才能用某个分析，说明那个分析的定义页不完整，该去改那一页。

`hic_run` 或无头 agent 做的每次调用，都是工作文件夹里某个 session 的调用，记着它的参数、资产版本和结果，在 `hic ui` 和 `hic export` 里和别的调用一样出现。没有记录的是你自己的 agent 跑分析时调用之间的串联：做哪些调用、什么顺序、怎么解读。这些留在它自己的对话里，所以这样的分析可以逐个调用重跑，但整体不可复现。交出去的问题则可以：无头 agent 的对话记录是它 session 的一部分。

## 设置

`hic settings`（或 `hic ui` 的 Settings 页）：`serve_max_jobs`（同时运行的问题数，默认 2）、`serve_public_url`（经别的端口转发访问服务器时，放进工具返回的链接里的地址）和 `serve_asset_refs`（提交页和 `hic_submit` 在当前运行的版本之外提供的库版本，见[改库](assets.zh.md)）。
