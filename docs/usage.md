# 使用指南

先完成 [README 快速开始](../README.md)。以下命令从已激活项目虚拟环境的终端运行。

## 连接 MuMu 12

推荐使用横屏 1280×720、DPI 240 和默认画面样式。游戏运行时用 `oaf devices` 确认实例，再运行 `oaf screenshot shot.png` 检查截图。通过 `oaf --home <目录> ...` 或环境变量 `OAF_HOME` 可指定数据目录。

Windows 默认数据目录为 `%LOCALAPPDATA%\onmyoji-agentflow`。常用数据包括本机配置、版本化工作区、运行截图与日志、同步报告和上游源码缓存。

## 增量同步两个上游

来源是 [zzliux/assttyys_autojs](https://github.com/zzliux/assttyys_autojs) 与 [nearaura/OnmyojiAutoScript](https://github.com/nearaura/OnmyojiAutoScript)。首次默认配置启用两个仓库，跟随 `master` 分支，并设置成功转换自动发布和每 24 小时同步。上游仓库仍需由某个项目进程运行同步循环。

```powershell
oaf sync check
oaf sync
oaf sync status
oaf sync show
```

`oaf sync check` 查看远端分支提交，`oaf sync` 拉取并转换两个上游。可用 `--only oas` 或 `--only assttyys` 单独指定来源，用 `--offline` 检查现有缓存。程序目录记录每项入口、传递源码依赖、配置、识别数据和图片的指纹。无关任务和已处理的同指纹任务不会仅因上游产生新提交就重新翻译。

自动同步主线在工作流格式、资源引用、安全保护和合并检查通过后发布。失败不会激活不完整的新版本。工作流所引用的资源按内容指纹保存，使此前发布版本的 workflow 和 recognition resources 保持配套。少数需要模型转换的脚本在模型未配置时进入 `waiting_agent`，这表示任务尚未转换完成。

持续运行可以选择以下入口之一

```powershell
oaf web
```

或

```powershell
oaf sync --loop
```

打开网页、stdio MCP 或 HTTP MCP 宿主时，项目会在宿主进程内部启动后台线程，按照配置执行定时同步。同步失败时会在 5 分钟后重试，连续失败逐次加倍，最长间隔 6 小时。成功同步后恢复配置的检查周期。无需安装或依赖 Windows 服务、计划任务。宿主停止时检查暂停，重新启动后根据数据库中的上次同步记录判断是否到期。

手动运行 `oaf programs compile` 和 `oaf programs propose` 默认仍创建候选审核项。这一兼容行为适用于单独请求的提案，不能据此推断 `oaf sync` 的发布方式。默认 `max_per_sync: null`。可用 `oaf config get upstream` 查询配置。

设置或恢复同步间隔可运行，

```powershell
oaf config set upstream.schedule.enabled true
oaf config set upstream.schedule.interval_hours 24
```

关闭定时检查时，后续启动也会保留该选择。手动执行 `oaf sync` 和面板里的立即同步仍然可用。

网页面板只接受 loopback 地址。默认地址是 `127.0.0.1`。使用其他地址启动会报错，避免把状态和控制入口暴露给局域网。

## 查看和处理转换队列

```powershell
oaf programs list
oaf programs list --source oas
oaf programs list --status waiting_agent
oaf programs compile --limit 2
oaf programs compile --id 24 --retry
```

`compile --id` 只处理指定编号。`--retry` 对明确失败、阻断或拒绝的任务发起重试。完整源代码可以使用 `oaf programs source --id 24` 查看任务清单，或通过 `--path <清单路径> --offset <偏移> --chars <长度>` 分段读取。转换记录按指纹保存，可对相同输入继续处理。

没有模型时，固定内置转换器及固定指纹转换配方仍可工作。没有专用转换器或仍需语义转换的任务会留在 `waiting_agent`，预算耗尽时会标为 `budget`。转换失败保留上一个已发布工作流和它的不可变资源。手动转换候选仍可通过 `oaf approve <编号>` 批准，或用 `oaf reject <编号>` 拒绝。自动同步发布不等待用户逐候选确认。

自动发布只确认离线结构与安全条件。它不证明全部上游分支已转换，也不代替游戏运行结果。真实运行中包含购买、召唤等敏感操作时，仍须遵循相应用户确认和游戏资源预算规则。

## 查看版本与回退

```powershell
oaf sync status
oaf sync show
oaf sync rollback
oaf sync rollback 12
```

同步回退通过保留 Git 历史的新提交，将指定同步登记的变更恢复。后续要再次应用同一上游提交时，可显式运行 `oaf sync --force`。单次同步涉及多个发布提交时，回退一并处理该次同步登记的已发布提交。

## 运行与排查

```powershell
oaf validate orochi
oaf diagnose orochi
oaf run orochi --observe --seconds 30
oaf run orochi --trial 5
oaf run orochi -p max_runs=5
oaf status
```

`--observe` 只识别画面，`--trial` 限制输入操作次数，`max_runs` 限制正式运行的场次。计划预览不会点击设备。单项上游任务尚未转换时会在预览中显示阻塞，已发布的其他工作流仍可继续使用。查看 [日常周常编排](日常周常编排.md)。

`oaf marathon --plan ...` 在运行前可按需要同步上游。同步故障或新版本转换未完成时，自动发布路径可以继续使用已有版本。以已配置的大模型与预算为前提，卡住、循环、无进度、识别失败和异常可进入有限故障诊断与修复。

```powershell
oaf handoffs list
oaf handoffs show --id 7
oaf handoffs diagnose --id 7
```

交接包包含当前工作流、来源版本、截图和状态及结构化事件。来源指纹可用于到程序目录定位源码快照。目前运行时模型请求还未自动携带完整的关联源码、资源和完整运行日志，诊断能力也受模型可用性、预算与既有修复审批规则限制。对账未知的消费操作不会盲目重跑。

## 配置模型与 MCP

模型配置是可选项。需要截图诊断时，应选择支持图片输入并启用 `vision: true` 的模型。API key 使用 `oaf key set <供应商名>` 保存。模型未启用时，游戏运行和固定转换器仍可用，待翻译程序由已有源码队列保存。

```bash
codex mcp add onmyoji -- oaf mcp
claude mcp add -s user onmyoji -- oaf mcp
```

HTTP MCP 可用 `oaf mcp --http` 启动，默认端点为 `http://127.0.0.1:8766/mcp`。更多同步策略和状态说明见 [上游统一转换与接管](上游统一转换与接管.md)。

## 本地开发

```powershell
python -m pip install -e ".[test]"
python -m pytest -q
```
