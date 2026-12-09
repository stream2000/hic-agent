---
title: "改库"
status: current
source: "docs/assets.md (git blob 7b22468de708)"
---

> 中文镜像，以英文原文 `docs/assets.md` 为准（git blob 7b22468de708，2026-12-09 翻译）。原文改了，这份同一个提交跟着改；`python3 scripts/docs/zh_status.py` 列出过期的

# 改库

库（检出里的 `assets/` 文件夹：定义、决策树、配方、图）是一个 git 仓库，对它的改动就是一次提交。你看结果页，发现某个定义不对、或缺一个分析：在分支上改库，用这个分支把同一个问题再跑一遍，对比两份结果页。不需要 HiCAgent 自己的任何命令。

**1. 在分支上改，不在作业用的文件夹里改。** 取默认版本的作业直接读检出，在那里改会让新作业立刻读到改动。另开一个工作文件夹：

```sh
git -C assets worktree add ~/fix-eigenvector -b fix-eigenvector
```

在 `~/fix-eigenvector` 里开你的编码 agent（服务器上：用 ssh 连到有数据的那台机器）。文件夹里有 `AGENTS.md`、`AUTHORING.md`（定义、决策和测试行怎么写）和 `MEASURE-DESIGN.md`（量为什么这样设计）；agent 读了它们和相近分析的定义，就能按库自己的写法写出改动。新分析也一样：`measures/` 下一个定义、`recipes/` 下它的脚本、`tests/cases.yaml` 里一行、再加用标准工具核对它的参考。

**2. 检查。** `scripts/test/integration.sh <镜像目录> <核心检出> -k '<你改的东西的名字>'` 跑这个名字的定义检查和测试行（AUTHORING.md，Tests）。提交时在说明里写原因和你看到问题的会话。

**3. 用它把同一个问题再跑一遍。** 把分支提供给服务器，再提交一次：

```sh
hic settings set serve_asset_refs main,fix-eigenvector --reason "trying the eigenvector fix"
```

提交页（Advanced: Asset version）和 `hic_submit`（`assets="fix-eigenvector"`）现在会列出它；会话页上的“Run again with other settings”会带着那次会话的问题和数据打开表单。作业跑在这个分支的只读快照上，所以你可以继续改。没有服务器时：`HICRUN_ASSETS=~/fix-eigenvector hic ask ...`。两次会话都在历史里，每份结果页都写着是库的哪个提交算出来的，所以比的是同一个问题、同一个运行时、两个库版本。

**4. 留下它。** 满意：让它成为所有地方默认用的版本（`git -C assets checkout fix-eigenvector`；检出自带的库是游离在发布版上的，在那里合并会丢），并把它从提供列表里去掉。不满意：删分支（`git -C assets worktree remove ~/fix-eigenvector`，再 `git -C assets branch -D fix-eigenvector`）。要交给维护者：发提交（`git -C assets format-patch main..fix-eigenvector`），提交说明里有原因和会话。

**参数取值**（实验室对约定参数的默认值）不算改库：仍用 `hic settings set <key> <value> --reason ...`。

**升级。** 安装器把检出放到新版本上。检出留在发布版上、改动都在分支上，就不受影响；要默认用某个分支，把它 rebase 到新版本上再检出。
