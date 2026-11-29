# onmyoji-agentflow

在 MuMu 12 上运行《阴阳师》YAML 工作流。通过截图识别页面、按计划执行任务，遇到异常时保留运行证据供诊断。可以通过命令行、本机网页面板或 MCP 使用。

> 《阴阳师》服务协议禁止使用第三方自动化工具，使用本项目可能导致账号封停。花勾玉、抽卡、购买、出售和分解需要由用户确认。

## 快速开始

需要 Windows 10/11、Python 3.10+、Git 和 MuMu 12。建议将 MuMu 设为横屏 1280×720、DPI 240，并启用本机 ADB 调试。进入游戏后停在庭院。

在 PowerShell 中运行：

```powershell
git clone https://github.com/Shitsuki4/onmyoji-agentflow.git
cd onmyoji-agentflow
python -m venv .venv
. .\.venv\Scripts\Activate.ps1
python -m pip install -e ".[ocr]"

oaf init
oaf devices
oaf list
oaf run orochi --observe --seconds 30
```

观察模式只识别，不点击。确认画面识别正确后，可以用 `oaf run orochi --trial 5` 限制试跑操作次数。结界突破等玩法需先满足账号条件，例如加入阴阳寮。[玩法说明](docs/玩法说明.md)

## 常用入口

| 用途 | 命令 |
| --- | --- |
| 查看内置工作流和适用条件 | `oaf list` |
| 查看当前画面匹配的状态 | `oaf diagnose orochi` |
| 预览日常与周常计划 | `oaf marathon --plan all --preview` |
| 查看最近运行和待确认事项 | `oaf status` |
| 打开本机网页面板 | `oaf web` |
| 为 Codex 或 Claude Code 提供 MCP 服务 | `oaf mcp` |

## 使用文档

- 模拟器、多开、工作流参数和 MCP 接入见 [使用指南](docs/usage.md)。
- 计划窗口、冷却、寄养和跨重启恢复见 [日常周常编排](docs/日常周常编排.md)。
- assttyys 与 OAS 的脚本转换、同步和故障接管见 [上游统一转换与接管](docs/上游统一转换与接管.md)。

## 项目状态

项目开发已暂停。固定上游的 120 项原版程序中，120 项有可编译候选，119 项有保存帧回放记录，完整业务验收为 0 项。[验收归档](docs/upstream-acceptance-archive.md)

各版本的更新说明见 [GitHub Releases](https://github.com/Shitsuki4/onmyoji-agentflow/releases)。

## 许可

项目使用 GPL-3.0-or-later。上游代码和资源的许可证与版权说明见 [LICENSE](LICENSE) 和 [NOTICE.md](NOTICE.md)。
