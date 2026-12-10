---
title: "中文镜像"
status: current
source: "docs/zh/MIRRORS.tsv"
---

# 中文镜像

这里是项目英文文档的中文对照版，方便中文读者快速阅读。**以英文原文为准**：每份镜像开头写着它依据的原文和原文的 git blob。
原文改了，镜像在同一个提交里跟着改（见 `CONTRIBUTING.md`）。`python3 scripts/docs/zh_status.py` 列出过期的镜像。

| 中文 | 英文原文 | 内容 |
|---|---|---|
| [README.zh.md](README.zh.md) | `README.md` | 安装和使用 |
| [install.zh.md](install.zh.md) | `docs/install.md` | 安装：要求、轻量版和完整版、安装程序打印什么、卸载、从克隆的仓库用 |
| [quickstart.zh.md](quickstart.zh.md) | `docs/quickstart.md` | 快速开始：对 agent 说一句话，从头到尾走一遍 demo |
| [examples.zh.md](examples.zh.md) | `docs/examples.md` | 例子：每种用法说什么、得到什么图、库指出了什么 |
| [assets.zh.md](assets.zh.md) | `docs/assets.md` | 改库：已并入英文的「默认值和库」页，这里只留转向 |
| [serve.zh.md](serve.zh.md) | `docs/serve.md` | 把 HiCAgent 当服务运行：MCP 端点和工具、交出问题或自己跑分析、记录了什么 |
| [USAGE.zh.md](USAGE.zh.md) | `src/hicrun/USAGE.md` | agent 读的使用说明 |
| [CONFIG.zh.md](CONFIG.zh.md) | `CONFIG.md` | 配置 |
| [CONTRIBUTING.zh.md](CONTRIBUTING.zh.md) | `CONTRIBUTING.md` | 怎么贡献 |
| [TESTING.zh.md](TESTING.zh.md) | [docs/TESTING.md](../TESTING.md) | 测试档 |
| [interaction-design.zh.md](interaction-design.zh.md) | [docs/interaction-design.md](../interaction-design.md) | 交互设计：运行日志、回答块、检查点 |
| [AUTHORING.zh.md](AUTHORING.zh.md) | 资产集 `assets/AUTHORING.md` | 量、查询、配方怎么写 |
| [MEASURE-DESIGN.zh.md](MEASURE-DESIGN.zh.md) | 资产集 `assets/MEASURE-DESIGN.md` | 量为什么这样设计 |

资产集的两份读的是 `assets` 子模块里核心库钉住的那个版本。
