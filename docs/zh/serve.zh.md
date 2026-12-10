---
title: "当服务运行"
status: current
source: "docs/serve.md (git blob 4c54e185366c)"
---

> 中文镜像，以英文原文 `docs/serve.md` 为准（git blob 4c54e185366c，2026-12-10 翻译）。原文改了，这里在同一个提交里跟着改。

# 把 HiCAgent 当服务运行

`hic serve` 在放数据和镜像的那台机器上跑一个进程：给人用的提交页、给其他机器上的 agent 用的 MCP 端点，和一个无头 agent 的队列。数据放在共用服务器上时用它。

## 启动

```console
$ hic serve --port 18765
HiCAgent server at http://127.0.0.1:18765/ (settings: /settings.html, submit: /submit, MCP: /mcp)
To register the MCP endpoint (http://127.0.0.1:18765/mcp): hic serve --print-mcp-config --port 18765
```

不带 `--port` 时用 `ui_port` 这项设置，默认 8765。

它只绑 127.0.0.1，没有账号。从别的机器访问，先转发端口：

```sh
ssh -L 8765:127.0.0.1:8765 <server>
```

端口被占用时它用下一个空闲端口，并说出来。`hic serve --print-mcp-config` 打印登记端点用的几行：

```text
Claude Code:
  claude mcp add --transport http --scope user hicagent http://127.0.0.1:8765/mcp

Codex (~/.codex/config.toml):
  [mcp_servers.hicagent]
  url = "http://127.0.0.1:8765/mcp"
```

如果转发到本地另一个端口，设置 `serve_public_url`，让回复里的链接对得上。

## 两种用法

/// tab | 把问题交出去

在提交页上输入问题，或者让 agent 调用 `hic_submit`，问题照用户的原话给。服务器上的一个无头 agent（Claude Code 或 Codex，模型你选）用 HiCAgent 回答它。大图上第一次运行可能要一小时以上（重跑会复用每个已完成的作业）。用 `wait=50` 反复调用 `hic_job` 直到结束，或者之后再回来看：作业无论哪种都会继续跑，运行期间 `hic_job` 列出已经做过的调用。更快地轮询只会把对话塞满。
结束时你拿到答案和它所依据的东西：做了哪些选择、要处理的问题、没定下的分叉和值得看的图。长答案分段读（`hic_job id=<id> from=<n>`）。

做完整的分析用这种方式：无头 agent 在服务器上有 shell，它的对话也有记录。

///

/// tab | 自己跑分析

你自己的 agent（比如桌面应用里的 Claude）用 `hic_list` 和 `hic_describe` 找分析，用 `hic_run` 运行，再读结果。`hic_run` 只运行 `hic query`、`hic measure` 和 `hic compare`，像一个有 shell 的 agent 那样运行，所以长调用不会被你的 agent 自己的时限打断。

```text
hic_run  argv=["measure", "decay_slope", "demo_rad21"]
         question="Does the slope of P(s) change after cohesin loss?"
-> Session 20261210-100710-1923, run 1: still running. Wait with hic_run(session="20261210-100710-1923", run=1, wait=50).

hic_run  session="20261210-100710-1923"  run=1  wait=50
-> Session 20261210-100710-1923, run 1: finished

   # measure decay_slope: 1 problem
   2 samples at 10 kb. Folder: ~/my-project/hic/decay_slope/69f2107252
   ## Problems
   1. Design (one unit a condition, 2 of 2 conditions: UT, IAA). …
   ## Choices
   chroms=all_nuclear (default, a decision); slope_ranges = auto: 100000-1000000, 1000000-10000000 (tail start 97735986 bp) in every one of 2 samples …
   ## Result
   | slope_1 (main: the combined slope over the first range (range_1), by default the loop scale (0.1-1 Mb)) | condition=UT -1.12 (cis_far_over_trans_1 570), condition=IAA -1.07 (cis_far_over_trans_1 390) |
   …

hic_run  session="20261210-100710-1923"  answer="The loop-scale slope of P(s) is -1.12 untreated and -1.07 …"
-> Session 20261210-100710-1923: answer recorded (1 call(s)); its report is made
```

第一次调用开一个 session 并返回它的 id；把用户的问题原话给它，作为名字；之后的调用带上这个 session，让它们归在一起。还在运行的调用会说明：带上 `session`、`run` 和 `wait=50` 再问。你的 agent 回答完之后，用 `hic_run` 带 `session` 和 `answer` 把答案记在调用旁边。

核对一个数或一个读数用这种方式；你的 agent 不能在服务器上跑自己的代码。

///

两种方式的后续都很快：同一个工作文件夹里已经跑过的作业会被复用。

## 把结果带回去

| 要做什么 | 用什么 |
|---|---|
| 列出一次调用写了什么 | `hic_result` 加 `page=files`（名字、大小、每个表的行数） |
| 读一个表或文本文件 | `hic_result` 加 `file=<name>`：一次一页，每页都带表头，用 `from_row` 往下翻 |
| 拿一张图 | `hic_result` 加 `file=<一个 .png>`，或对已完成的作业用 `hic_job` 加 `figure=N` |
| 下载整次运行 | `hic_job` 和 session 页给的链接 `/export-<session>.zip`：即 `hic export --zip` 做的那个包 |

接触矩阵留在服务器上。

## 记录了什么

`hic_run` 或无头 agent 发出的每次调用都是工作文件夹里某个 session 的一次调用，和别的调用一样出现在 `hic ui` 和 `hic export` 里。交出去的问题整体可复现：无头 agent 的对话记录是它的 session 的一部分。由你自己的 agent 发调用时，调用之间的串联留在它自己的对话里，调用可以一个一个重跑。远程 agent 能读结果页、定义页和代码、调用写出的文件和数据登记；服务器上的其他文件读不到。

## 工具

| 工具 | 做什么 |
|---|---|
| `hic_list`、`hic_describe`、`hic_datasets`、`hic_samples`、`hic_methods` | 查找和阅读分析与数据集（只读） |
| `hic_history`、`hic_result`、`hic_problems`、`hic_settings` | 读调用做了什么：结果页、调用写出的表和图、问题、实验室的设置 |
| `hic_run` | 在服务器上运行 `hic query`、`measure` 或 `compare`，作为一个 session 的一次调用 |
| `hic_profiles`、`hic_submit`、`hic_job`、`hic_jobs`、`hic_cancel` | 把问题交给无头 agent：配置和数据集、提交、状态和答案、最近的作业、取消 |

## 设置

用 `hic settings set <key> <value> --reason "..."` 或在 Settings 页上设置：

| 设置 | 设什么 |
|---|---|
| `serve_max_jobs` | 同时运行的问题数（默认 2） |
| `serve_asset_refs` | 提交页和 `hic_submit` 在当前运行的版本之外提供的库版本（[默认值和库](../customize.md#change-the-library)） |
| `serve_public_url` | 经别的端口转发访问服务器时，放进工具返回的链接里的地址 |

`hic serve --bind <address> --auth user:password` 把它开放到网络上，用 HTTP 基本认证；没有账号系统，所以优先用 SSH 转发。

**下一步：**[回头再看和重放](../reproduce.md)。
