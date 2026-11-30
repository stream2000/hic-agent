---
title: "为 HiCAgent 做贡献"
status: current
source: "CONTRIBUTING.md (git blob 076fb5d15243)"
---

> 中文镜像，以英文原文 `CONTRIBUTING.md` 为准（git blob 076fb5d15243，2026-11-30 翻译）。原文改了，这份同一个提交跟着改；`python3 scripts/docs/zh_status.py` 列出过期的镜像。

# 为 HiCAgent 做贡献

按 README（`README.md`） 搭好环境。告诉读者哪些用户可见的行为变了、怎么复现、你验证了什么。字段和接口的文档放在定义它们的代码旁边（`src/hicrun/USAGE.md` 是 agent 读的那份）。

功能改动里不改文档。在改动说明里写清每份受影响的文档现在该怎么写：改了 agent 看到的东西（命令、参数、输出、调用结果、报告或卡片的某个部分），写给 `src/hicrun/USAGE.md`；改了定义字段，写给资产集的 `AUTHORING.md`；改了配置，写给 `CONFIG.md`；改了测试档，写给 `docs/TESTING.md`。维护者在下一次把使用说明交给 agent 之前、以及发布之前，把文档和它们的中文镜像（`docs/zh/MIRRORS.tsv`）放在一个审过的改动里一起改；`python3 scripts/docs/zh_status.py` 列出原文已经改过的镜像。docstring、命令帮助、报错文字和测试跟着代码改。

运行时给 agent 看什么，只按一条规矩：库定了的选择不显示；依赖数据的选择连同判断用的事实一起显示在调用结果最前面；数据定不下来的分叉，两种读数一起显示，正负号不一致时报出来（`AGENTS.md`）。作业缓存按内容做键（配方和它的辅助模块、镜像 digest、输入、参数、参考表）；不影响结果的东西不放进键里。

测试用合成的夹具（fixture），工作文件夹和输出文件放在临时目录里。发现反复出现的失败时，如果可以，加一个本来能抓住它的检查。

每次改动都运行 `scripts/test/tier.sh core`；它是唯一的一档，并且会拦住提交。资产集的全套检查（资产仓库里的 `checks/run.sh`）是集成测试：维护者在下一次把使用说明交给 agent 之前、以及发布之前，针对这个检出（checkout）运行它。当改动涉及作业怎么运行（`src/hicrun/run.py`、`api.py`、`data.py`）时，按名字运行它可能弄坏的那几项资产检查（`run.sh <镜像目录> <检出> <临时目录> <检查名> ...`）。发布之前，通过离线测试环境（offline harness）运行这一档，并扫描拟提交的内容。代码是对的、测试却失败时，在同一个提交里删除或放宽这个测试，并写明理由（[docs/TESTING.md](../TESTING.md)）。

```sh
scripts/test/tier.sh core
HICAGENT_CLEAN_IMAGE=/path/to/test-base.sif scripts/test/clean_env.sh
python scripts/release/check.py --rev HEAD
```

`docs/` 下的页面以前置元数据（front matter：`title`、`status: current`、`source`）开头，只描述当前的做法，并且不放私有内容（主机名、绝对路径、人名、凭证）。`scripts/release/docs_lint.py` 检查前置元数据、相对链接和页面里提到的仓库路径。

资产和评测的约定见 `AGENTS.md`。
