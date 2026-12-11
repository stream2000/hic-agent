---
title: "从笔记本上用，或当服务运行"
status: current
source: "docs/serve.md (git blob 44ec1036b457)"
---

> 中文镜像，以英文原文 `docs/serve.md` 为准（git blob 44ec1036b457，2026-12-11 翻译）。原文改了，这里在同一个提交里跟着改。

# 从笔记本上用，或当服务运行

`hic serve` 在放数据和镜像的那台机器上跑一个进程：网页（提交页，以及每个 session 的页面）、给笔记本上 app 里的 agent 用的 MCP 端点，和一个无头 agent 的队列。网页和端点共用一个端口，所以一条 SSH 隧道两样都通。接触图放在共用服务器上时用它。

## 启动 {#start-it}

```console
$ hic serve
HiCAgent server at http://127.0.0.1:8765/  (pages /, submit /submit, agents /mcp)
From a laptop: https://hicagent.japaneast.cloudapp.azure.com/docs/serve.html#from-your-laptops-app; hic serve --print-mcp-config prints the lines for this machine
```

端口是 `ui_port` 这项设置（8765），或 `--port`；端口被占用时它用下一个空闲端口，并打印实际用的那个。它只绑 127.0.0.1，没有账号。回复里的链接用 agent 访问它时的地址，所以转发到本地另一个端口不用再设什么；只有用户访问它的地址和 agent 不同（经代理）时，才设置 `serve_public_url`。

/// details | 共用的机器、密码、对网络开放、保持运行

要改成对网络开放，给它一个监听地址和一对用户名、密码：

```sh
hic serve --bind 0.0.0.0 --auth USER:PASSWORD
```

这是 HTTP 基本认证，只能挡住误入的访客；没有账号系统，所以优先用 SSH 隧道。

绑在 127.0.0.1 上时，这台机器上登录的每个用户都能连到这个服务器，不只是你的隧道；交出去的问题会用你的 agent 和它的登录凭据运行（见「无头 agent 自己的代码」）。在和别人共用的机器上，启动时加一个密码（`hic serve --auth USER:PASSWORD`）；MCP 客户端再把它作为 header 发过来，比如 `claude mcp add --transport http --header "Authorization: Basic <USER:PASSWORD 的 base64>" ...`。

服务器把结果放在启动时所在文件夹的 `./hic` 里（`--work` 可以指定别的）。要在退出登录后继续运行，把它作为用户服务启动，比如 `systemd-run --user --unit=hic-serve hic serve --port 8765`。`--print-mcp-config` 打印你给的端口（`--port`，默认端口被占用时用 `hic serve` 打印的那个）对应的几行。

///

## 从笔记本上的 app 用 {#from-your-laptops-app}

HiCAgent 装在存放接触图的服务器上，`hic serve` 在那里运行。启动它的人在服务器上运行 `hic serve --print-mcp-config`：它用这台机器的用户名、主机名和端口打印三步，原样转给要用的人就行。

```console
$ hic serve --print-mcp-config
From your laptop: one tunnel serves both the pages, in your browser, and /mcp, for your agent.
  1. Open it and keep it open while you work (the name you ssh to, if it is another):
       ssh -N -L 8765:127.0.0.1:8765 ana@labserver
     The pages are then at http://127.0.0.1:8765/ (New question, and every session page your agent links to).
  2. Register the endpoint in your agent, once:
       Claude Code:  claude mcp add --transport http --scope user hicagent http://127.0.0.1:8765/mcp
       Codex:        codex mcp add hicagent --url http://127.0.0.1:8765/mcp
       Claude app:   claude_desktop_config.json (needs Node):  {"mcpServers": {"hicagent": {"command": "npx", "args": ["-y", "mcp-remote", "http://127.0.0.1:8765/mcp"]}}}
  3. Ask it: "What can I do with this?", or a question about your maps on the server, with their paths there.
```

1. **隧道。** 在笔记本上运行 `ssh -N -L <port>:127.0.0.1:<port> <you>@<server>`，工作期间一直开着。网页通过它在浏览器里打开，地址是 `http://127.0.0.1:<port>/`。
2. **端点，登记一次。** Claude Code 用 `claude mcp add --transport http --scope user hicagent http://127.0.0.1:<port>/mcp`，Codex 用 `codex mcp add hicagent --url ...`。Claude 桌面 app 的 `claude_desktop_config.json` 只认本地命令，所以经 `mcp-remote` 连到端点（笔记本上要有 Node）。
3. **问。** 比如："What can I do with this?"，或者问服务器上某几个图的问题，给出它们在服务器上的路径。

/// details | 连上以后可以问什么

- 两个条件之间 A/B 区室有没有变，分隔有多强？
- TAD 边界有没有丢失、新增或变弱？
- 环有没有变，变在哪里？
- 接触频率怎样随距离下降，P(s)？
- 重复之间可重复吗；某个差别会不会是建库批次造成的？
- 看一个区域：每个条件的图、它们的比值、下面的轨道。

///

直接在服务器上运行的 agent 比笔记本 app 里的能做得更多（[安装](install.zh.md)里比较了各条路）。笔记本上不用再装别的，也不在那里读任何东西。你的 agent 读不到服务器上的文件，也不能在那里跑代码。它用 `hic_run` 登记你的图（路径是服务器上的），然后要么自己用 `hic_run` 跑单个分析，要么用 `hic_submit` 把整个问题交给服务器上的 agent。每次跑完都给出结果页的链接，带图，经同一条隧道在你的浏览器里打开。一个 session 也可以打成 zip 下载，让你的 agent 用自己的代码处理那些表。

/// details | 交出去的问题由哪个 agent 和模型回答（profile）

问题交出去时，服务器上用哪个 agent、哪个模型，由档案（profile）决定，列在配置文件旁边的 `profiles.yaml` 里（没有这个文件时，每个已登录的 agent 是一个用它默认模型的档案）：

```yaml
profiles:
  - name: Claude Code · Opus
    harness: claude          # 或 codex
    model: claude-opus-5-5
  - name: Codex · Sol
    harness: codex
    env:                     # 交给 agent，从不记录；file: 从文件里读值
      CODEX_HOME: /home/lab/.codex-gateway
```

agent 在服务器上以运行 `hic serve` 的那个用户登录。`hic_profiles` 列出服务器管理员设好的档案（每个是一个 agent 和它的模型，以及它在这里能不能跑自己的代码），`hic_submit profile=<name>` 选一个。你自己的 agent 照旧用它自己的模型设置。

///

## 页面 {#the-pages}

顶部一条栏通向 Sessions（这里问过的每个问题，正在跑的排最前）、Datasets 和 Analyses；右边是 New question（打开提交页），然后是 Settings。一个 session 的页面有摘要卡、左边列出它的各节（Overview、Figures、Calls、Files、Log）和各次调用、答案靠什么成立，以及 agent 一步一步的记录：见[会话页](../results.md#the-session-page)。

## 两种用法 {#two-ways-to-use-it}

/// tab | 把问题交出去

点页面顶部的 New question 输入问题，或者让 agent 调用 `hic_submit`，问题照用户的原话给。服务器上的一个 agent（Claude Code 或 Codex，模型你选）用 HiCAgent 回答它。大图上第一次运行可能要一小时以上（重跑会复用每个已完成的作业）。用 `wait=50` 反复调用 `hic_job` 直到结束，或者之后再回来看：作业无论哪种都会继续跑，运行期间 `hic_job` 列出已经做过的调用。更快地轮询只会把对话塞满。
结束时你拿到答案和它所依据的东西：每个分析选择是怎么定的、要处理的问题、没定下的选择（open fork）和值得看的图。长答案分段读（`hic_job id=<id> from=<n>`）。

做完整的分析用这种方式：无头 agent 就是你在服务器上的那个 agent，用 hic，也跑自己的代码（画图、做表），它的对话也有记录。

**模型和自己的代码。** 提交页上 Agent 旁边有一个 Model 列表：所选 profile 的 agent 在这里能用的模型，profile 的默认模型排第一，另有 other… 可以填任何完整的模型 id（`hic_submit model=`；`hic_profiles` 列出同样的模型）。hic 不维护模型名单：这些名字从 agent 和它的配置里读（profile 自己的网关，它响应 `/v1/models` 时；Codex 的模型目录，`codex debug models`；Claude Code 的 `--help` 里写的别名）。agent 不认的模型名会让作业马上失败，agent 自己的报错显示在页面上和 `hic_job` 里。agent 在这里起不来的 profile（没有登录，或起不来）显示为不可用，并写出原因和解决办法，`hic_submit` 也同样拒绝；没能开始的作业显示 Needs action 和解决办法，做完后按 Run again。Advanced 里的 How it runs 二选一：**interactive**（默认：你会回来看，agent 拿不准时可以停下来问你，按你的回复接着做，并画帮人读懂结果的图）和 **headless**（跑到底、不提问：拿不准就取合理的默认，写进「What it depends on」；页面先给结论，再按步骤给分析过程，然后是依赖什么，图折叠）。库的行为两边一样；`hic_submit run=interactive|headless`，`hic ask --headless`。Cores 给这个问题一个核数（`hic_submit cores=`；留空就用服务器的默认值）：它的调用用这么多核，agent 也被告知让自己的脚本用同样的数。Own code 只列出这台机器上能运行的方式（`hic_submit own_code=`；留空就用 profile 的设置）；每种方式是什么意思、谁能选，见[无头 agent 自己的代码](#the-headless-agents-own-code)。作业实际用的 agent、模型和自己代码的运行方式都会记录下来，显示在它页面的摘要卡和卡下那一行里，Run again 从它们开始填。通过工具工作的 agent 除非你要求，不会填这两项。

**追问。** 作业结束后，在它的页面上按 Follow-up，或者用 `hic_submit session=<id>` 加上新问题，让同一个 agent 接着做。它接上那个作业的对话，数据和 profile 不变，所以记得它读过和跑过的东西。答案接在同一个 session 页面上第一个答案的后面，和对话式 session 一样。

**agent 问你的时候。** 交互式运行里，agent 碰到只有你能说清的事（重复是生物学重复还是技术重复、基因组版本、用哪些样本）时可能会停下来。作业这时显示 "asking"：页面上是它的问题和一个回复框，`hic_job` 也给出这个问题。你的回复（回复框，或用 `hic_submit session=<id>` 加上你的话）让同一个 agent 从那里接着做。无头运行从不提问。

///

//// tab | 自己跑分析

你自己的 agent（比如桌面应用里的 Claude）用 `hic_list` 和 `hic_describe` 找分析，用 `hic_run` 运行，再读结果。`hic_run` 只运行 `hic query`、`hic measure`、`hic compare`、`hic register` 和 `hic figure`，像一个有 shell 的 agent 那样运行，所以长调用不会被你的 agent 自己的时限打断。

/// details | 一次完整的来回，逐个调用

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

///

第一次调用开一个 session 并返回它的 id；把用户的问题原话给它，作为名字；之后的调用带上这个 session，让它们归在一起。还在运行的调用会说明：带上 `session`、`run` 和 `wait=50` 再问。你的 agent 回答完之后，用 `hic_run` 带 `session` 和 `answer` 把答案记在调用旁边。

核对一个数或一个值用这种方式。你的 agent 跑单个调用，拿回数据和检查（值、选择、问题）；它不能在服务器上跑自己的代码，服务器只运行上面这几个命令。想比结果页看得更远，就把结果带回去（下一节）；带图、带自己代码的完整分析用交出去的方式（[无头 agent 自己的代码](#the-headless-agents-own-code)）。

////

两种方式的后续都很快：同一个项目文件夹里已经跑过的作业会被复用。

## 把结果带回去

| 要做什么 | 用什么 |
|---|---|
| 列出一次调用写了什么 | `hic_result` 加 `page=files`：它的文件，以及它的作业和步骤的表和图（名字、大小、每个表的行数；路径相对于服务器的 `./hic`，每个回复都这样） |
| 读一个表或文本文件 | `hic_result` 加 `file=<name>`：一次一页，每页都带表头，用 `from_row` 往下翻 |
| 拿一张图 | `hic_result` 加 `file=<一个 .png>`（调用自己的图：`file=figures/<figure>.png`，结果页上写着），或对已完成的作业用 `hic_job` 加 `figure=N` |
| 看结果页和它的图 | `hic_job` 和跑完的 `hic_run` 给的结果页链接，经隧道在浏览器里打开 |
| 下载整次运行 | `hic_job`、跑完的 `hic_run` 和 session 页（Download）给的链接 `/export-<session>.zip`：即 `hic export --zip` 做的那个独立包（导出包）。解开后是 session 文件夹的布局，README 在最上面，旁边是结果页、记录的输入和重跑配方 |
| 在服务器上动手 | 每个回复最后那行给的文件夹（"Folder on the server"），和 session 页摘要卡里的 "On the server" 是同一个 |

接触图留在服务器上。

### 查看一个 session 的文件

session 页左边列表里的 Files 按 README 的样子列出它的文件夹（脚本、图、表、报告、日志），以及每次调用的文件（结果页、表和图、作业的表）。文件按种类只读地打开：图直接显示（`figures/` 显示成缩略图网格），代码和日志显示成带行号的文本，表显示前 200 行和总行数，Markdown 渲染出来；其他文件给出大小和下载链接。只打开这些列表里有的文件，和 `hic_result` 的读法一样。`hic ui` 也有这个视图。

![一个 session 的文件：文件夹的 README、agent 的脚本、图和表，以及各次调用的文件](../images/files-view.png)

## 记录了什么

`hic_run` 或无头 agent 发出的每次调用都是服务器 `./hic` 里某个 session 的一次调用，和别的调用一样出现在 `hic ui` 和 `hic export` 里。一个 session 的文件夹 `./hic/sessions/<id>/` 只有一种布局：

| 文件夹里 | 放什么 |
|---|---|
| `README.md` | 什么在哪里：问题、agent、模型、自己代码的运行方式和时间；答案，每次 hic 调用和它在 `./hic` 里的位置及结果，每个脚本和它读写的文件，每张图和每个表；重跑的两种办法。session 结束时由 hic 从记录生成，不是模型写的 |
| `answer.md` | 答案 |
| `scripts/`、`figures/`、`tables/` | 无头 agent 自己的代码和它做出的东西（提示词告诉它这个布局；留在最上层的文件在结束时被挪到位，README 会写明） |
| `report/` | session 的报告（`hic report`） |
| `log/` | `prompt.md`、`transcript.jsonl`、`hic-ask.log`、`agent.stderr`；`hic_run` 的调用在 `runs/` |
| `session.json` | 记录 |

hic 自己的结果留在 `./hic` 里，README 指向它们。这个布局之前的 session 按原样读。交出去的问题整体可复现：无头 agent 的对话记录是它的 session 的一部分。由你自己的 agent 发调用时，调用之间的串联留在它自己的对话里，调用可以一个一个重跑。远程 agent 能读结果页、定义页和代码、调用写出的文件和数据集文件；服务器上的其他文件读不到。

## 工具

| 工具 | 做什么 |
|---|---|
| `hic_list`、`hic_describe`、`hic_datasets`、`hic_samples` | 查找和阅读分析与数据集（只读） |
| `hic_history`、`hic_result`、`hic_problems`、`hic_methods` | 读调用和作业做了什么：session 和调用、结果页、调用写出的表和图、问题、方法段落草稿（`session=` 填 `hic_run` 或 `hic_submit` 给的 id，`hic_history` 和 `hic_problems` 就只读那一个 session） |
| `hic_run` | 在服务器上运行 `hic query`、`measure`、`compare`、`register` 或 `figure`，作为一个 session 的一次调用；`argv=["guide"]` 返回指南 |
| `hic_profiles`、`hic_submit`、`hic_job`、`hic_cancel` | 把问题交给无头 agent：档案、提交、状态和答案、取消（`hic_cancel` 给一个 `hic_run` 的 session 时停下它的调用） |

你的 agent 像本机技能那样读说明：用到什么读什么。每次对话开头它只拿到几行（HiCAgent 是什么、它不在服务器上、第一次分析前先读指南、结果页链接交给你）和每个工具一两句话。第一次分析前它读指南 `hic_run argv=["guide"]`：就是服务器上的 agent 读的那份（`hic guide`），前面加一小段，说每条命令对应哪个工具。每次回复在有下一步时写出下一步：数据集不在时怎么登记，文件没写基因组版本时怎么补，运行还没完时怎么等。

## 无头 agent 自己的代码 {#the-headless-agents-own-code}

回答交出去的问题的 agent 就是你自己的 agent，按 profile 是 Claude Code 或 Codex，由运行 `hic serve` 的那个账号在服务器上启动：你在那台机器的 shell 里用它能看到、能做的，它都能，文件、PATH、工具、Python 和网络都一样。Claude Code 跳过权限确认，Codex 以完全访问、不经批准运行。它的提示词要求它只在自己的会话目录和工作目录里写文件，不改输入文件。

/// details | 登录凭据和它需要的信任、按 profile 设定的方式

agent 用那个账号的登录和权限运行，profile 的 `env`（比如 API key）在它的环境变量里（从不放在命令行上），所以能提交问题的人可以让 agent 读或改那个账号能读能改的东西。在没有账号的实验室服务器上，这和给人一个 shell 是同样的信任；只有对你愿意给这个账号的人，才把 `hic serve` 绑到网络上，和别人共用的机器上要用 `--auth` 启动（[启动](#start-it)）。

运行结束时，不管怎么结束，agent 留下还在跑的 hic 调用都会被停掉（会话记下停了哪些），因为已经没人读它了；重跑会复用已完成的作业。

管理者可以在 `profiles.yaml`（配置文件旁边）里给某个 profile 设 `own_code: off`：这时无头 Claude Code 只能跑 hic 的分析命令和读文件的命令，Codex 在它自己的工作区沙箱里运行命令（网络开着，hic 的文件夹可写），hic 的分析命令则经 `hic setup agents` 写在 profile 的 Codex 目录里的放行规则在沙箱外运行，所以作业照常启动；在 Codex 的沙箱起不来的机器上（没有用户命名空间），hic 拒绝这种方式。`hic doctor`（Own code）和每次运行的 `access:` 那一行会写用的是哪种方式。没写 `own_code` 的 profile 采用提交时选的方式（[把问题交出去](#two-ways-to-use-it)）；写了 `own_code` 的 profile 固定用它，提交别的值会被拒绝。

///

## 设置

用 `hic settings set <key> <value> --reason "..."` 或在 Settings 页上设置：

| 设置 | 设什么 |
|---|---|
| `serve_max_jobs` | 同时运行的问题数（默认不限：提交即开始；每个问题用它自己给的核数，不给就用全部）；设了它，其余的排队，排队中的问题，回复和页面会说它前面还有几个问题 |
| `serve_asset_refs` | 提交页和 `hic_submit` 在当前运行的版本之外提供的库版本（[默认值和库](../customize.md#change-the-library)） |
| `serve_public_url` | 放进工具返回的链接里的地址（默认：agent 的请求所到的地址） |
| `serve_resume_on_wait` | 试行，默认关：无头 agent 把长时间的等待交给服务器（见下） |

**`serve_resume_on_wait`（试行）。** agent 先把所有互不依赖结果的调用都启动起来，再用一个 `hic wait` 等它们全部。一分钟后它们还在跑，`hic wait` 就把它们交给服务器：agent 的这一步就此完成，它结束这一轮，等这些调用都结束后服务器带着它们的结果接上它的对话（如果某个调用是 agent 启动的唯一一个，会先得到一行提示，请它把其他的也启动）。等待期间没有在跑的 agent，所以 shell 的时间限制和服务器重启都影响不到它。这时页面和 `hic_job` 显示 "Paused until call X ends"，Cancel 会停掉那个调用。答案和报告与一次没有暂停的运行相同。

**下一步：**[回头再看和重放](../reproduce.md)。
