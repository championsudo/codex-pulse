# Codex Pulse

[![Tests](https://github.com/championsudo/codex-pulse/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/championsudo/codex-pulse/actions/workflows/tests.yml) · [中文](README.md) · [English](README.en.md) · [User guide](docs/guide.en.md)

See **how many tokens you used today, which models used the most, and how fast each conversation ran**. Codex Pulse runs locally on Ubuntu, reads logs in read-only mode and works offline without an API key.

Track Codex, Claude Code, Gemini CLI, Antigravity, OpenCode and Z Code. Filter by model (including Gemini and GLM) or source, including Codex CLI, Codex Desktop, VS Code, `codex exec`, Paseo and Orca IDE.

![Today's totals, daily usage and model rankings in the Chinese dashboard](docs/images/overview.jpg)

**Device total today** includes all records. **Filtered usage today** follows your model, tool, source and scope selections. Both cards stay on today when you change the historical date range.

<details>
<summary>Explore live monitoring, speed analysis and conversations. All screenshots use synthetic data.</summary>

**Live monitoring** reads logs every 10 seconds and shows each conversation’s turn average and recent output rate.

![Two active conversations in dark mode](docs/images/live-speed.jpg)

**Speed analysis** compares average turn speed with combined throughput. Combined throughput counts overlapping time just once.

![Average turn speed, combined throughput and daily trend](docs/images/usage-trends.jpg)

**Conversations** lets you search, expand details and export CSV by conversation, day or turn.

![Expanded conversation showing its model, source, output and speed](docs/images/conversation-details.jpg)

</details>

## Start on Ubuntu

Use Python 3.10+ and a modern browser. Skip the first command if you already have Git and the matching venv package.

```bash
sudo apt install git python3-venv
mkdir -p "$HOME/Apps"
git clone https://github.com/championsudo/codex-pulse.git "$HOME/Apps/codex-pulse"
cd "$HOME/Apps/codex-pulse"
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
bash start.sh
```

Open the [local dashboard](http://127.0.0.1:8765/). **Keep the terminal open** and press `Ctrl+C` to stop. Next time, run `bash "$HOME/Apps/codex-pulse/start.sh"`.

[Start at login](docs/guide.en.md#start-at-login-on-ubuntu) · [Update](docs/guide.en.md#update-on-ubuntu) · [Troubleshooting](docs/guide.en.md#troubleshooting) · [Windows](docs/guide.en.md#windows)

## Coverage

- History refreshes every 15 seconds. Speed estimates include reasoning, tools and waiting. Batched log writes can delay updates. OpenCode provides history only. Z Code activity comes from recent logs. [Coverage by tool](docs/guide.en.md#session-sources-and-agents)
- API usage counts when a supported tool records it locally. The dashboard does not intercept direct API calls from scripts or query your bill or remaining quota.
- The server listens only on `127.0.0.1`. Review titles, paths and IDs before sharing screenshots or CSV files. [Privacy](PRIVACY.md) · [MIT license](LICENSE)
