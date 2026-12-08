---
title: "为 HiCAgent 做贡献"
status: current
source: "CONTRIBUTING.md (git blob 612907d454bc)"
---

> 中文镜像，以英文原文 `CONTRIBUTING.md` 为准（git blob 612907d454bc，2026-12-04 翻译）。原文改了，这份同一个提交跟着改；`python3 scripts/docs/zh_status.py` 列出过期的镜像。

# 为 HiCAgent 做贡献

按 README（`README.md`） 搭好环境。告诉读者哪些用户可见的行为变了、怎么复现、你验证了什么。字段和接口的文档放在定义它们的代码旁边（`src/hicrun/USAGE.md` 是 agent 读的那份）。

功能改动里不改文档。在改动说明里写清每份受影响的文档现在该怎么写：改了 agent 看到的东西（命令、参数、输出、调用结果、报告或卡片的某个部分），写给 `src/hicrun/USAGE.md`；改了定义字段，写给资产集的 `AUTHORING.md`；改了配置，写给 `CONFIG.md`；改了测试档，写给 `docs/TESTING.md`。维护者在下一次把使用说明交给 agent 之前、以及发布之前，把文档和它们的中文镜像（`docs/zh/MIRRORS.tsv`）放在一个审过的改动里一起改；`python3 scripts/docs/zh_status.py` 列出原文已经改过的镜像。docstring、命令帮助、报错文字和测试跟着代码改。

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
