# Codex Pulse

[![Tests](https://github.com/championsudo/codex-pulse/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/championsudo/codex-pulse/actions/workflows/tests.yml) · [中文](README.md) · [English](README.en.md) · [使用指南](docs/guide.zh-CN.md)

在 Ubuntu 上查看 **今天用了多少 token、哪个模型用得最多、每个对话跑得多快**。Codex Pulse 只读本机日志，无需 API Key，运行时不联网。

支持 Codex、Claude Code、Gemini CLI、Antigravity、OpenCode 和 Z Code。可按模型（含 Gemini、GLM）或来源筛选，区分 Codex CLI、桌面端、VS Code、`codex exec`、Paseo 和 Orca IDE。

![用量总览显示本机今日总量、筛选结果、每日趋势和模型排行](docs/images/overview.jpg)

**本机今日总量**始终包含所有记录。**今日筛选用量**跟随模型、工具、来源和统计对象。两者都固定看今天，日期范围只改变历史统计。

<details>
<summary>查看实时监测、速度分析和对话详情（全部截图均为合成数据）</summary>

**实时监测**每 10 秒读取一次日志，分别显示各对话的本轮平均速度和近期记录速率。

![深色模式下两个活跃对话的输出与耗时](docs/images/live-speed.jpg)

**速度分析**区分单轮体验与多对话合计吞吐。计算合计吞吐时，并行轮次的重叠时间只算一次。

![平均轮次速度、合计吞吐和每日趋势](docs/images/usage-trends.jpg)

**对话记录**可搜索、展开明细，按对话、日期或轮次导出 CSV。

![展开对话查看模型、来源、输出和速度](docs/images/conversation-details.jpg)

</details>

## 在 Ubuntu 上启动

需要 Python 3.10+ 和现代浏览器。已安装 Git 和对应版本的 venv 包时，可跳过第一行。

```bash
sudo apt install git python3-venv
mkdir -p "$HOME/Apps"
git clone https://github.com/championsudo/codex-pulse.git "$HOME/Apps/codex-pulse"
cd "$HOME/Apps/codex-pulse"
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
bash start.sh
```

打开 [本机面板](http://127.0.0.1:8765/)。**保持终端开启**，按 `Ctrl+C` 停止。下次运行 `bash "$HOME/Apps/codex-pulse/start.sh"` 即可。

[登录自启动](docs/guide.zh-CN.md#ubuntu-登录自启动) · [更新版本](docs/guide.zh-CN.md#在-ubuntu-上更新) · [故障排查](docs/guide.zh-CN.md#故障排查) · [Windows](docs/guide.zh-CN.md#windows)

## 统计范围

- 历史统计每 15 秒刷新。速度估算包含思考、工具执行和等待，日志批量写入时会有延迟。OpenCode 只看历史，Z Code 依据近期日志判断活跃状态。[查看各工具的统计方式](docs/guide.zh-CN.md#会话来源与代理工具)
- 通过支持的工具调用 API，只有本地留存的用量才会计入。面板不拦截脚本直接发出的请求，也不查询账单或剩余额度。
- 服务仅监听 `127.0.0.1`。分享截图和 CSV 前请检查对话标题、路径和 ID。[隐私说明](PRIVACY.md) · [MIT 许可](LICENSE)
