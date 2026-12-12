---
title: "为 HiCAgent 做贡献"
status: current
source: "CONTRIBUTING.md (git blob 0855d79d47ca)"
---

> 中文镜像，以英文原文 `CONTRIBUTING.md` 为准（git blob 0855d79d47ca，2026-12-12 同步）。原文改了，这份同一个提交跟着改；`python3 scripts/docs/zh_status.py` 列出过期的镜像。

# 为 HiCAgent 做贡献

按 README（`README.md`） 搭好环境。告诉读者哪些用户可见的行为变了、怎么复现、你验证了什么。字段和接口的文档放在定义它们的代码旁边（`src/hicrun/USAGE.md` 是 agent 读的那份）。

功能改动里不改文档。在改动说明里写清每份受影响的文档现在该怎么写；维护者在下一次把使用说明交给 agent 之前、以及发布之前，把文档和它们的中文镜像放在一个审过的改动里一起改。docstring、命令帮助、报错文字和测试跟着代码改。哪些说明要跟着一个改动改，只在下面这张表里写，按要改的顺序；由别处生成或只是指过去的文字不列：

| 改了什么 | 在哪里写 |
|---|---|
| 一条命令的写法或输出（`register`、`query`、`measure`、`compare`、`wait` 等）、一个参数、调用结果、报告或卡片的某个部分 | `src/hicrun/USAGE.md`（正本；技能和 `hic guide` 打印它，MCP 的指南就是它前面加一段说明）→ `plugins/hicagent/skills/hicagent/SKILL.md`（生成：`python -m hicrun.setup.agents --write-plugin`）→ `cli.py` 的 `START` 和这条命令的帮助 → `docs/commands.md` 和用到它的页面（`quickstart.md`、`examples.md`、`your-data.md`、`results.md`、`faq.md`）→ 改了 agent 看到什么或怎么等时，`docs/interaction-design.md` → 项目网站上展示这条命令的页面（`root/index.html`、`root/install/index.html`） |
| MCP 端点：连接说明、一个工具或指南前面那段说明；`hic serve` 打印什么 | `src/hicrun/serve/mcp_http.py`（说明、`GUIDE`、服务的工具）、`src/hicrun/mcp.py`（只读工具）、`src/hicrun/serve/remote.py`（`links`：跑完的回复最后那几行：页面、zip 和文件夹）、`src/hicrun/serve/__init__.py`（`start_text`、`laptop_text`，以及指向「From your laptop's app」那一节的 `DOCS`）→ `docs/serve.md`（工具表、「Start it」、「From your laptop's app」，`hic_submit` 的选项在「Hand the question over」，「Take the results home」） |
| `hic ui` 和 `hic serve` 的页面：每页的外框、一页的内容、Live 对话流、地址、提交页、Files 视图 | `src/hicrun/ui/shell.py` 及 `console.css`、`console.js`（外框：顶栏、标题和状态、摘要卡、左边本页的列表、标签页）、`src/hicrun/ui/__init__.py`（每页放什么和按请求现算）、`src/hicrun/ui/live.py`（Live 和 Log 对话流）、`src/hicrun/ui/reading.py`（Overview）、`src/hicrun/ui/links.py`（地址和离线相对链接）、`src/hicrun/serve/web.py`（提交页）、`src/hicrun/ui/files.py`（Files 视图）→ `docs/serve.md`（「The pages」）、`docs/results.md`（「The session page」和它的截图 `docs/images/session-page.png`；「Looking at the files of a session」和 `docs/images/files-view.png`）、`docs/reproduce.md` 和 `docs/interaction-design.md` |
| session 文件夹的布局或它的 README | `src/hicrun/session_folder.py`（模块说明就是布局）→ `src/hicrun/setup/ask.py` 的 `prompt_text`（把布局告诉 agent 的那两行）→ `docs/serve.md`（「What is recorded」） |
| `hic ask` 和 `hic serve` 的无头 agent（它的提示词、它自己的代码） | `src/hicrun/setup/ask.py`（`prompt_text`、`decide`、`agent_command`，以及 `hic ask --help` 打印的模块说明）→ `docs/serve.md`（「The headless agent's own code」） |
| 装完之后的下一步、从哪里用、每条路上 agent 能做什么 | `src/hicrun/setup/doctor.py` 的 `start_lines`（安装器最后一屏和 `hic doctor --next`）→ `docs/install.md`（开头的表，含 agent 能做什么，以及示例输出；quickstart 和 serve.md 指向它）→ `README.md` 的 “Use it” → 项目网站的 `root/index.html` 和 `root/install/index.html`（`docs/install.md` 的短版） |
| 一项设置 | `src/hicrun/settings.py` 或 `config.py` → `CONFIG.md` |
| 一个登记字段，或 `hic register` 写什么 | `src/hicrun/register.py` → `data/registry/FIELDS.md` |
| 量、查询或图的一个定义字段 | 资产集的 YAML（目录、`hic describe` 和各页面都由它生成）→ 它的 `AUTHORING.md` → 数目或领域变了时 `docs/analyses.md` |
| 测试档 | `scripts/test/tier.sh` → `docs/TESTING.md` |
| 用户能感到的任何改动 | `CHANGELOG.md` 的 Unreleased |

项目网站的页面（`root/...`）在网站仓库（`hicagent-site`）里，不在这里；它们和文档在同一轮发布里一起更新。上面有中文镜像的文档（`docs/zh/MIRRORS.tsv`）都跟着一起改：`python3 scripts/docs/zh_status.py --stale` 列出原文改过的镜像，`scripts/release/docs_lint.py` 检查每页的 `source:` 和链接。

运行时给 agent 看什么，只按一条规矩：库定了的选择不显示；依赖数据的选择连同判断用的事实一起显示，作为调用结果里的一个门或一行 settled；数据定不下来的两种读数并排显示，正负号不同的那些行作为一条事实写出。运行时不判断方向：只有当某个查询声明几个读数是读同一件事的几种方式、并且它们声明的结论不同时，才开分岔（`AGENTS.md`）。作业缓存按内容做键（配方和它的辅助模块、镜像 digest、输入、参数、参考表）；不影响结果的东西不放进键里。

测试用合成的夹具（fixture），工作文件夹和输出文件放在临时目录里。发现反复出现的失败时，如果可以，加一个本来能抓住它的检查。

每次改动都运行 `scripts/test/tier.sh core`；它是唯一的一档，并且会拦住提交。资产集的测试（资产仓库里的 `scripts/test/integration.sh`）是集成测试：维护者在下一次把使用说明交给 agent 之前针对这个检出（checkout）运行它，发布之前加 `--references`（参考脚本也重跑一遍）再运行。当改动涉及作业怎么运行或页面由什么组成（`src/hicrun/run.py`、`api.py`、`maps.py`、`design.py`、`data.py`、`page.py`、`result.py`）时，按名字运行它可能弄坏的那几项资产测试（`integration.sh <镜像目录> <检出> -k '<组或脚本>'`）。发布之前，通过离线测试环境（offline harness）运行这一档，并扫描拟提交的内容。代码是对的、测试却失败时，在同一个提交里删除或放宽这个测试，并写明理由（[docs/TESTING.md](../TESTING.md)）。

```sh
scripts/test/tier.sh core
HICAGENT_CLEAN_IMAGE=/path/to/test-base.sif scripts/test/clean_env.sh
python scripts/release/check.py --rev HEAD
```

运行时的几项主要工作各在哪里：`api.py` 绑定一次调用（量、比较、查询）并写出它的记录；`maps.py` 把一个量要读的登记图谱准备好（层、标准化、`.hic` 转换、等深抽样、权重检查、深度作业）；`design.py` 从登记里读出一次调用的设计（比较谁、单位、分层和配对，以及单位相关的门）；`run.py` 给作业算键、运行和复用作业；`data.py` 读登记；`result.py` 放结果对象和记录；`page.py` 渲染页面。比较的数（检验、分层的参照尺、配对后的变化）由资产集的 `compare.py` 算，不在这里。

`docs/` 下的页面以前置元数据（front matter：`title`、`status: current`、`source`）开头，只描述当前的做法，并且不放私有内容（主机名、绝对路径、人名、凭证）。`scripts/release/docs_lint.py` 检查前置元数据、相对链接和页面里提到的仓库路径。

资产和评测的约定见 `AGENTS.md`。
