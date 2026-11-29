---
title: "测试"
status: current
source: "docs/TESTING.md (git blob 54d6f6ea4e99)"
---

> 中文镜像，以英文原文 `docs/TESTING.md` 为准（git blob 54d6f6ea4e99，2026-11-28 翻译）。原文改了，这份同一个提交跟着改；`python3 scripts/docs/zh_status.py` 列出过期的镜像。

# 测试

这些测试证明轻量运行时（`src/hicrun`、`bin/hic`）仍然兑现它对调用者的承诺。它们特意写得很小：代码是对的、测试却失败，代价比它省下的还大。

## 一档

| 档 | 位置 | 守什么 | 何时运行 | 是否拦 |
|---|---|---|---|---|
| **core**（别名 `all`） | `tests_light/` | hicrun 的调用者所依赖的行为：作业键（job key）和复用、重步骤的复用（转换、平衡）、GPU 作业、输入和登记的特征文件、调用结果和运行日志、定义字段（`readings:`、`problems:`、`auto:`） | 每次提交、每次交回 | **是** |

轻量资产集自己的检查（配方在登记的镜像里对很小的合成输入运行）不在这个仓库里。它们从资产仓库针对一个 core 检出运行：

```bash
sets/light/checks/run.sh <images directory> <this checkout> <scratch parent>
```

需要真实实验室数据的测试（登记、参考、真实镜像跑真实接触图）也不在这个仓库里。

## 运行

```bash
scripts/test/tier.sh core                                  # 每次提交；几秒钟
scripts/test/tier.sh core tests_light/test_gpu_jobs.py -k device   # 只跑给定的路径；pytest 选项会透传
scripts/test/clean_env.sh                                  # 在没有实验室路径的离线容器里跑这一档（HICAGENT_CLEAN_IMAGE）
```

`tier.sh` 使用当前激活的 Conda 环境（`environment.yml`）。它依次：

1. 编译检出里的每个 `.py` 文件（`scripts/test/syntax_check.py`），遇到解析不了的文件就以退出码 4 停下并指名该文件；检查环境（Python 3.12、PyYAML、pytest、pytest-timeout、pytest-xdist），缺什么就以退出码 3 停下并说明原因；
2. 把检出复制到一个私有的临时目录（`HICAGENT_TEST_SCRATCH`，默认 `~/.cache/hicagent/tests`）并在那里运行，所以测试从不写进启动它的目录。它使用 `PYTEST_WORKERS`（若设置；`0` 表示串行），其次 `HICAGENT_MAX_PROCS`，再其次取 `nproc` 和 32 中较小的；
3. 在 `<runs>/tests/<date-time-host-tier-pid>/` 下写出 `SUMMARY.md`、`junit.xml` 和 `pytest.log`（`runs` 来自 `hicagent_config`，默认 `~/.local/share/hicagent/runs`），并打印摘要。超过 20 秒的测试会在摘要里点名。

路径不存在时，运行在任何东西开始之前就以退出码 2 停下。直接用 `pytest` 也行（它收集 `tests_light`，即 `pyproject.toml` 里的 `testpaths`），但要汇报的结果请用 `tier.sh`。

## 隔离

根目录的 `conftest.py` 在收集（collection）之前运行。它清除已导出的 `HICRUN_*` 设置、`hicagent_config` 的设置和模型端点变量，并把 `XDG_CONFIG_HOME`、`XDG_DATA_HOME`、`XDG_CACHE_HOME` 和 `XDG_STATE_HOME` 指到一个私有的临时目录。所以没有测试会读实验室的资产集、登记、镜像文件夹或工作文件夹，全新克隆下来不需要任何配置就能通过。需要这些的测试在自己的 `tmp_path` 下构建。`HICAGENT_TEST_KEEP_ENV=1` 保留调用者的设置。

## 写一个测试

当一个测试守的是调用者所依赖、坏了会被察觉的行为时，它才属于这里。这样写：

- 断言**结果**：状态、数值、文件及其列、作业键、复用、记账（ledger）；
- 绝不断言措辞、页面文字、字段顺序、行数或耗时；
- 等待一定会发生的事（一个事件、一个子进程）时，自己不设超时：pytest-timeout（`pyproject.toml` 里的 `timeout`）是唯一的死锁保险；
- 只用合成数据（在 `tmp_path` 里写的小文件和假镜像），不碰实验室数据根目录下的任何东西，不联网，不用模型端点；
- 要快：远低于 10 秒；
- 在函数名或 docstring 里用一句话说出它守的行为。

## 测试失败时

读 `SUMMARY.md` 里每个失败的第一行，然后判断属于哪种情况：

- **代码错了。** 修代码。测试是对的。
- **代码是对的，测试钉死了某个细节或旧输出。** 在同一个提交里删掉测试，或把它放宽到它该守的结果，并在提交说明里写明原因。不要重新钉死期望值。
- **行为是有意改的。** 把测试改成新行为，并说明改了什么、为什么。
- **它依赖机器或时序**（在一台主机上通过、在另一台失败，重跑又通过）。改写成看结果或事件的先后顺序，或者删掉。已知的失败绝不留在这一档里。
