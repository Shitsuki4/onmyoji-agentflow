# 使用指南

先完成 [README 快速开始](../README.md)。以下命令从已激活项目虚拟环境的终端运行。

## 连接 MuMu 12

推荐使用横屏 1280×720、DPI 240 和默认画面样式。游戏运行时用 `oaf devices` 确认实例，再运行 `oaf screenshot shot.png` 检查截图。识别不稳定时，优先核对截图尺寸、游戏页面和游戏内特效。其他分辨率即使能缩放，也可能影响取色和模板匹配。

自动查找失败时，在 `config.yaml` 中将 `mumu_root` 设为本机的 `MuMu` 或 `MuMuPlayer-12.0` 安装目录。多开可以按实例编号配置。通过 ADB 直连时，使用 `IP:端口` 形式的序列号。

```yaml
instances:
  - {name: main, mumu_id: 0, method: auto}
  - {name: alt, mumu_id: 1, method: auto}
```

通过 `-i alt` 选择第二个实例，例如 `oaf run orochi -i alt --observe --seconds 30`。需要将 MuMu 的触摸输入切换到 ADB 时，在对应实例配置中设置 `nemu_touch: adb`。

Windows 默认数据目录为 `%LOCALAPPDATA%\onmyoji-agentflow`。可用 `oaf --home <目录> ...` 或环境变量 `OAF_HOME` 指定目录。

| 路径 | 内容 |
| --- | --- |
| `config.yaml` | 本机配置 |
| `workspace/` | 工作流和识别资源，使用 Git 管理变更 |
| `runs/` | 运行记录、诊断和截图 |
| `sync-reports/` | 上游同步报告 |
| `upstream-src/` | 上游源码缓存 |

## 运行与排查

```powershell
oaf validate orochi
oaf diagnose orochi
oaf run orochi --observe --seconds 30
oaf run orochi --trial 5
oaf run orochi -p max_runs=5
oaf status
```

`--observe` 只识别画面，`--trial` 限制输入操作次数，`max_runs` 限制正式运行的场次。出现未知画面时，查看运行截图并核对账号前置条件。游戏或模拟器崩溃、画面长时间无响应时，先确认设备恢复和当前页面，再从观察模式重新开始。

| 工作流 | 常用参数 |
| --- | --- |
| `orochi` | `max_runs`、`layer`（1 到 10，0 表示沿用当前层） |
| `realm_raid` | `max_runs`、`weak_first`、`wins_per_page`、`auto_refresh`、`max_refresh`、`min_win_pct` |
| `exploration` | `max_rounds`、`max_swipes` |

工作流定义和可用参数见 [内置 YAML](../src/onmyoji_agentflow/data/workflows/)。

`oaf marathon --plan all --preview` 会先列出计划内的任务、冷却与阻塞原因。使用自定义计划或恢复运行时，按对应计划说明操作。[日常周常编排](日常周常编排.md)

## 确认与回退

`oaf web` 启动本机面板，默认地址为 `http://127.0.0.1:8765`。也可通过命令行处理待确认事项。

| 命令 | 用途 |
| --- | --- |
| `oaf confirm <编号> yes` 或 `oaf confirm <编号> no` | 回答某次敏感操作确认 |
| `oaf approve <编号>` | 批准待审的修复、同步或转换 |
| `oaf reject <编号>` | 拒绝待审变更 |
| `oaf revert <编号>` | 撤销已合并的变更 |

## 配置诊断模型

模型配置可选。需要截图诊断时，给支持图片输入的 OpenAI 兼容模型设置 `vision: true`。

```yaml
llm:
  providers:
    - name: openai
      base_url: "https://api.openai.com/v1"
      model: gpt-4o-mini
      vision: true
      enabled: true
  budget:
    daily_tokens: 1000000
```

在终端用 `oaf key set openai` 保存密钥，也可用环境变量 `OAF_KEY_OPENAI` 临时提供。列表中的供应商按配置顺序尝试。用量上限默认不限，可用 `oaf config get llm.budget` 查看。没有可用模型时，工作流仍可运行，异常由运行记录供人工排查。

## 接入 MCP

确保客户端能找到 `oaf`。从虚拟环境安装时，可用 `Get-Command oaf` 查出路径，并在客户端配置中使用该绝对路径。

```bash
codex mcp add onmyoji -- oaf mcp
claude mcp add -s user onmyoji -- oaf mcp
```

本机共享服务可用 `oaf mcp --http` 启动，默认端点为 `http://127.0.0.1:8766/mcp`。设置 `OAF_MCP_TOKEN` 后，客户端需提供对应的 Bearer 令牌。客户端可列实例、截图、观察工作流、查看日志和待审变更。支持交互确认的 stdio 客户端可在对话中提示用户。HTTP 连接的敏感操作和修复确认由用户在本机面板或终端处理。[Agent 操作说明](../skills/onmyoji-agentflow/SKILL.md)

## 同步上游

```powershell
oaf sync check
oaf sync
oaf sync status
```

同步前先处理工作区中未提交的改动。同步会转换资源并验证候选。涉及工作流或正在使用的识别资源时，按待审事项处理。可通过 `oaf sync show` 查看报告，并用 `oaf sync rollback` 回退已合并的同步。[转换、同步和接管说明](上游统一转换与接管.md)

## 本地开发

```powershell
python -m pip install -e ".[test]"
python -m pytest -q
```

工作流字段示例见 [内置 YAML](../src/onmyoji_agentflow/data/workflows/)，跨平台检查见 [GitHub Actions](https://github.com/Shitsuki4/onmyoji-agentflow/actions)。
