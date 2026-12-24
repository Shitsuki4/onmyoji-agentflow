# onmyoji-agentflow

在 MuMu 12 上运行《阴阳师》YAML 工作流。`0.2.2` 延续 `0.2.1` 的源码索引警告与 MCP 停止竞态修复，并更新 Python 包许可证元数据，消除 Setuptools 弃用警告。系统按任务、功能和识别资源的指纹处理变化，发布前执行结构与安全检查，模拟器运行时再针对真实卡点保留日志、截图和运行交接证据。

项目同步两个上游来源。

- [assttyys_autojs](https://github.com/zzliux/assttyys_autojs)
- [OnmyojiAutoScript](https://github.com/nearaura/OnmyojiAutoScript)

上游脚本已经在各自项目中完成可用性验证。本项目把重点放在可靠转换、版本管理和运行时故障接管上，因此上游更新不会触发逐界面重复回放。

## 0.2.2 版本重点

- 修复旧版 OAS 源码中的无效转义序列在索引阶段触发的 `SyntaxWarning`
- 只抑制该类已知上游警告，不隐藏其他警告或实际语法错误，也不改写上游源码
- 修复 MCP 启动后立即停止工作流时的停止请求竞态
- 将许可证元数据改为 SPDX 表达式，移除弃用的许可证分类器

## 0.2.0 功能基础

- 按上游任务和功能增量转换，记录输入指纹和不可变源码快照
- 对转换结果执行结构、安全和资源引用检查，通过后自动发布
- 转换失败时保留上一版可运行资源，支持运行时版本回退
- 通过截图诊断工作流状态、识别坐标和静态点击预览，诊断过程不会发送输入
- 修复 `all`、`any`、`not` 组合条件造成的识别坐标污染
- 增加正常庭院、探索章节入口和御魂目标层的模拟器兼容与安全阻断逻辑
- 在 `oaf web`、MCP 宿主或 `oaf sync --loop` 进程内部运行定时同步，不依赖 Windows 服务或计划任务
- 提供本机网页面板、MCP 服务、故障交接包和有限的模型诊断入口

当前版本已通过 Windows 和 Ubuntu 的 Python 3.10、3.12 CI，以及两平台真实上游同步检查。MuMu 实测覆盖正常庭院识别与御魂指定层滚动、选层安全阻断。探索章节入口已完成截图识别和点击目标预览。

## 快速开始

需要 Windows 10/11、Python 3.10+、Git 和 MuMu 12。建议使用横屏 1280×720、DPI 240，并启用本机 ADB 调试。

```powershell
git clone https://github.com/Shitsuki4/onmyoji-agentflow.git
cd onmyoji-agentflow
python -m venv .venv
& .venv/Scripts/Activate.ps1
python -m pip install -e ".[ocr]"

oaf init
oaf sync
oaf list
oaf devices
oaf run orochi --observe --seconds 30
```

初始化完成后，启动本机网页面板并打开 `http://127.0.0.1:8765/`。

```powershell
oaf web
```

面板只监听本机地址。它提供工作流运行与观察、计划预览和恢复、截图与故障证据、上游同步与回滚。运行命令会实际操作已选模拟器，请先用观察模式确认当前画面和实例。

`--observe` 只识别画面，不发送输入。查看并确认当前画面后，再按需启动正式工作流或计划。

## 上游同步与故障接管

系统索引每项脚本及其传递源码依赖、配置和识别资源，只在对应指纹变化时重新转换。OAS 已有专用转换器，固定指纹配方复用经过审查的转换。其他完整转换可进入已配置的大模型队列。新版本通过结构和安全检查后自动发布。

已转换版本与按内容寻址的识别资源一起管理。新转换失败时，继续使用上一个可运行版本。普通的 `oaf programs compile` 与 `oaf programs propose` 命令仍保留手动候选审核流程。变更带来购买、抽卡等敏感操作时，运行时仍遵守逐项确认和资源预算。

首次启动时定时同步默认为启用，每 24 小时检查一次。同步失败会以 5 分钟起步、逐次加倍的间隔重试，最长间隔 6 小时。定时检查由 `oaf web`、MCP 宿主或 `oaf sync --loop` 进程内部的后台线程承载，无需 Windows 服务或计划任务。宿主进程关闭时检查暂停，下次启动后会按持久化的上次同步记录继续判断是否到期。

遇到同步问题可查看 `oaf sync status` 与 `oaf sync show`。模拟器运行异常可使用 `oaf handoffs list` 和 `oaf handoffs show --id <编号>` 查看故障交接包。交接包包含截图、工作流版本、运行摘要和近期事件。存在可用模型时，可运行 `oaf handoffs diagnose --id <编号>` 请求有限修复。模型可按来源指纹定位不可变源码对象。修复仍受结构验证、敏感操作限制和预算控制，不能保证所有故障都能自动恢复。

## 常用入口

| 用途 | 命令 |
| --- | --- |
| 查看内置工作流 | `oaf list` |
| 预览日常与周常计划 | `oaf marathon --plan all --preview` |
| 查看最近运行和待确认事项 | `oaf status` |
| 查看上游同步记录 | `oaf sync status` |
| 打开本机网页面板 | `oaf web` |
| 为 Codex 或 Claude Code 提供 MCP 服务 | `oaf mcp` |
| 诊断截图而不发送输入 | `oaf diagnose home --image <截图路径> --json` |

更多细节见 [使用指南](docs/usage.md)、[日常周常编排](docs/日常周常编排.md)、[上游统一转换与接管](docs/上游统一转换与接管.md) 和 [重构计划](docs/重构计划.md)。

## 项目状态和边界

自动转换、增量同步、结构检查、运行时回退和本机面板已经集成。离线测试与有限的 MuMu 实测不能代表所有活动、账号状态和游戏版本都完成真实闭环验证。旧的逐项验收数字保留在[验收归档](docs/upstream-acceptance-archive.md)供历史追溯，不作为当前同步发布条件。

本版本的网页面板和 MCP 服务默认只允许本机访问。Android 外出控制所需的安全配对、远程身份和 HTTPS 通道尚未作为本版本功能发布。

许可为 GPL-3.0-or-later。上游代码和资源的版权说明见 [LICENSE](LICENSE) 与 [NOTICE.md](NOTICE.md)。
