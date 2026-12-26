# User guide

[Project home](../README.en.md) · [中文指南](guide.zh-CN.md) · [Data sources](#options-and-data-sources) · [Metrics](#usage-and-metrics) · [Troubleshooting](#troubleshooting)

## Install on Ubuntu

Ubuntu is the primary platform. Use a modern browser and check for Python 3.10+ with `python3 --version`. Skip the first command if Git and the matching venv package are installed. If you already cloned the project or extracted a ZIP, enter the project root and start at the virtual environment step.

```bash
sudo apt install git python3-venv
mkdir -p "$HOME/Apps"
git clone https://github.com/championsudo/codex-pulse.git "$HOME/Apps/codex-pulse"
cd "$HOME/Apps/codex-pulse"
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
bash start.sh
```

If Python reports missing `ensurepip`, see [troubleshooting](#troubleshooting). Create a new virtual environment on each computer. The launcher tries the project’s `.venv` before system Python and never installs dependencies. Installing dependencies usually requires internet access. The dashboard runs offline and opens with an empty view if there are no supported local logs.

### Everyday use

Run `bash "$HOME/Apps/codex-pulse/start.sh"` from any directory. It opens the [local dashboard](http://127.0.0.1:8765/). For a server without browser launch, run `.venv/bin/python server.py` in the project directory. If the port is busy, check for an existing dashboard or run `bash start.sh --port 8766`.

**Keep the terminal open for foreground use.** Press `Ctrl+C` to stop. Closing the terminal, rebooting or ending a temporary Codex session, IDE or automation job may stop the service. Exit code 143 indicates SIGTERM. It cannot identify the sender. Restarting reloads retained local logs.

### Start at login on Ubuntu

Stop any foreground instance with `Ctrl+C`. The [user service template](systemd/codex-pulse.service) expects the project at `~/Apps/codex-pulse` with its own `.venv`. For a different path, enter the actual project directory and adjust `WorkingDirectory` and `ExecStart` in the copied unit before reloading. Follow systemd quoting rules for paths with spaces. Preserve any existing custom unit.

```bash
cd "$HOME/Apps/codex-pulse"
mkdir -p "$HOME/.config/systemd/user"
cp docs/systemd/codex-pulse.service "$HOME/.config/systemd/user/"
systemctl --user daemon-reload
systemctl --user enable --now codex-pulse.service
systemctl --user status codex-pulse.service --no-pager
```

The service starts now and normally at user login. It listens only on `127.0.0.1`. Open the [dashboard](http://127.0.0.1:8765/) manually. A user service may be unavailable before login or after logout. `Restart=on-failure` leaves a manual stop in effect and does not guarantee a restart after every SIGTERM.

| Action | Command |
| --- | --- |
| Check health | `curl -fsS http://127.0.0.1:8765/api/health` |
| Read recent logs | `journalctl --user -u codex-pulse.service -n 50 --no-pager` |
| Stop temporarily | `systemctl --user stop codex-pulse.service` |
| Start again | `systemctl --user start codex-pulse.service` |
| Stop and disable | `systemctl --user disable --now codex-pulse.service` |

### Update on Ubuntu

For a Git installation, save any local changes first. Stop a foreground instance with `Ctrl+C`. Run these commands in order and resolve any errors before continuing.

```bash
cd "$HOME/Apps/codex-pulse"
git pull --ff-only
.venv/bin/python -m pip install -r requirements.txt
```

Run `systemctl --user restart codex-pulse.service` for the user service or `bash start.sh` for foreground use. Reload the page. For ZIP installations, extract the update into a new directory and repeat setup there. If you edit the service path, run `systemctl --user daemon-reload` before restarting.

## Windows

Replace the project path and run the commands in PowerShell. Windows typically needs the `tzdata` package included in the requirements.

```powershell
cd "C:\path\to\codex-pulse"
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\start.cmd
```

For subsequent starts, run `.\start.cmd` from the project directory. Keep the terminal open and press `Ctrl+C` to stop.

## Options and data sources

The dashboard discovers local agent data directories and Paseo / Orca IDE association metadata on the same computer. It does not require a web login, call an official account usage API, or connect to or take over an agent. On another computer it reads that computer's records.

All launch scripts forward options. For example:

```sh
bash start.sh --port 8766 --timezone Asia/Shanghai --codex-home "/path/to/.codex"
```

```powershell
.\start.cmd --port 8766 --timezone Asia/Shanghai --codex-home "C:\path\to\.codex"
```

- `--port`: default `8765`, allowed range `1024–65535`. Use another port such as `8766` if occupied, and adjust the browser address accordingly.
- `--codex-home`: Codex data root containing `sessions` / `archived_sessions`, not an individual log file. Takes precedence over `CODEX_HOME`.
- `--paseo-home`: Paseo data root; takes precedence over `PASEO_HOME`, otherwise `~/.paseo`. Only `agents/**/*.json` session association metadata and `projects/workspaces.json` workspace metadata are read.
- `--claude-home`: Claude Code data root; takes precedence over `CLAUDE_CONFIG_DIR`, otherwise `~/.claude`. Reads `projects/**/*.jsonl`, including subagents. Specify the `.claude` root, not `projects` or a JSONL file.
- `--opencode-home`: OpenCode data root, defaulting to `$XDG_DATA_HOME/opencode` or `~/.local/share/opencode` when `XDG_DATA_HOME` is unset. Reads `opencode.db` there.
- `--gemini-home` sets the shared Gemini CLI and Antigravity root (default `~/.gemini`).
- `--orca-home` sets the Orca IDE directory (default `$XDG_CONFIG_HOME/orca` or `~/.config/orca`). When overriding the default Codex root, explicitly specify any of these two roots you want included.
- `--zcode-home`: Z Code root, default `~/.zcode`; reads `cli/db/db.sqlite`.
- `--zcode-db`: explicitly specify a Z Code SQLite database, overriding the home default.
- `--opencode-db`: explicitly specify an OpenCode SQLite database, taking precedence over the default file under `--opencode-home`. The other `--*-home` options take directories.
- `--timezone`: IANA time zone, default `Asia/Shanghai`; for example, use `UTC` or `Europe/London`. It determines the boundaries of “today” and daily totals.
- `--open`: open the default browser when running `server.py` directly.

## Session sources and agents

The agent identifies the usage ledger. The session source identifies the client or integration. For example, Codex in VS Code has agent Codex and source VS Code. Local Paseo and Orca IDE links take priority. Other Codex sessions use the client recorded in the session log, with the local thread database filling in missing information. Subagents inherit their parent’s client. Each thread keeps one source across resumed history.

The API and CSV use `cli` for interactive Codex CLI, `exec` for non-interactive `codex exec`, `desktop` for Codex Desktop and `vscode` for explicit VS Code clients such as `codex_vscode`. Paseo and Orca IDE use `paseo` and `orca`. An explicit Orca desktop client can also identify Orca. Several clients share `source=vscode`, so this field alone cannot identify VS Code.

原生 / 其他 (`other`) covers ambiguous or unlisted clients. To see every Codex session, select Codex as the agent and 全部来源 (all sources).

### Paseo and agent support

The dashboard reads each agent's local logs and associates sessions using `provider` and `persistence.sessionId` in Paseo `agents` metadata; The allowlisted fields are agent `provider`, `persistence.provider`, `persistence.sessionId`, `workspaceId`, and `title`, plus workspace `workspaceId` and `title`. A nonblank workspace title and agent title appear as “workspace · session” (once if identical); if only one is present it is shown alone. With neither title or a removed association, the original name is used. Paseo does not provide a second token ledger, so association does not add usage again. The dashboard does not read Paseo configuration, credentials or conversation text. It covers only this computer, not remote SSH logs or other agent tools.

Use the agent filter for Gemini CLI or Antigravity. Choose Orca IDE under session source to see its tools, or select a specific Gemini model across all tools. Gemini 4 Neon effort levels share the `gemini-4-neon` group. Average speed divides total output by total duration across complete turns. Orca titles update on refresh. Orca links local Codex, Claude Code and Antigravity IDs and includes its dedicated Antigravity and Claude logs. Association adds no second usage ledger. Whole sessions include resumed history. Direct associations precede inherited ones, with Paseo winning ties. Groups spanning sources show `mixed` in CSV. History and CSV use the same filters. Live data and today’s filtered usage ignore the selected dates. Today’s local total includes all records.

| Agent | Usage source and accounting | Historical speed and live status |
| --- | --- | --- |
| Codex | `sessions` and `archived_sessions` JSONL; supports existing newer and older usage formats | Calculated when complete turn boundaries exist; recent unfinished log activity permits a live estimate |
| Claude Code | `projects` JSONL; duplicate snapshots are merged by assistant message ID, retaining the last valid usage | Speed requires a complete record from the user turn start to `end_turn`; tool calls are not treated as new human turns |
| OpenCode 1.x | SQLite `session` / `message` / `part`; supports the confirmed mutually exclusive token buckets from 1.14.46 onward | Usage only: a completed step is not a completed user turn, so no turn speed or running status is invented |
| Gemini CLI | JSON or JSONL in `tmp/*/chats`, preferring JSONL for the same name. Tool prompts count as input and thoughts as output | User message to final text reply for complete turns only. Live estimates use logged output from open turns. Completed speeds remain visible for 60 seconds |
| Antigravity | Local or Orca transcript, preferring the full version. Cache reads count as input | Completed turns require matching step metadata. System-led tasks and Orca continuations are timed from the first verified planning step in each segment. Partial segments stay visible for 60 seconds after completion and are excluded from historical speeds. Select all models while the model name is pending. Without step metadata, usage uses step creation time and copied history may be indistinguishable. Live estimates use logged output from open turns. Completed speeds remain visible for 60 seconds |
| Z Code | SQLite canonical `model_usage` request ledger; GLM is a model name and can be used by different agents | Historical speed requires a complete successful turn with matching request count and output; live status uses recent log activity |
| OpenCode 2.x | SQLite `session_v2` / `session_message` (ordinary assistant responses; compaction requests are not covered) | Historical speed requires a user start and an `idle` boundary with `outcome=succeeded`; unfinished turns are not claimed to be running |

For Claude Code, total input = non-cached input + cache creation input + cache read input. The cached input column contains cache read only; cache creation is included in non-cached input. Output uses the log's `output_tokens`; thinking is shown separately only if `output_tokens_details.thinking_tokens` is recorded. Otherwise it is “not separately recorded,” not zero; mixed aggregates indicate the recorded portion.

Z Code counts only `model_usage`; `turn_usage` supplies boundaries and is never added again. Input includes cache; older records use the upstream heuristic comparing reported totals to decide whether to add cache, which can be uncertain. Reasoning is part of output. Usage is attributed to request completion (upstream buckets by request start), speed to turn completion. Upstream prunes usage older than 30 days when writing, so older history cannot be recovered. Unknown or damaged databases are skipped with a warning while other sources continue. The live list reads event type, time, session and turn IDs, and model ID from recent logs. An explicit database uses the adjacent `cli/log` only for the standard `cli/db` layout; a nonstandard path has no log source. The model can be unknown and speed unavailable without ledger usage. Recent activity is not a process heartbeat; titles, bodies, configuration and credentials are not read. See the pinned upstream [schema](https://github.com/zai-org/ZCode/blob/3c5b227649371507ddc4eb46ac5133afe6db1cab/apps/zcode-cli/packages/adapters/src/storage/session-store/schema.baseline.sql) and [usage implementation](https://github.com/zai-org/ZCode/blob/3c5b227649371507ddc4eb46ac5133afe6db1cab/apps/zcode-cli/packages/adapters/src/storage/session-store/repositories/usage.ts).

For the current OpenCode buckets, input, cache read and cache write count toward total input; output + reasoning count toward total output, and the cached input column includes cache read only. Potentially overlapping `tokens.total` values are not directly added. For 1.x, `step-finish` usage is preferred for a response; assistant message usage is a fallback to avoid double counting. Older or unknown versions and unrecognized structures are skipped with a reading warning; other sources can still be counted. `session.version` identifies only the session's creation version and cannot establish the accounting format of all history before or after upgrades or downgrades. History with an uncertain version or token format should not be treated as complete coverage.

For 1.x assistant-message fallback, usage is attributed by `data.time.completed`. For 2.x only ordinary assistant responses are currently counted. Completed or failed compaction requests may contain usage, but lack a trustworthy response completion time in this structure, so they are excluded and the dashboard warns of incomplete coverage. A turn with known but uncounted nonzero usage is excluded from speed, avoiding division of partial output by the full duration. For 2.x response usage, `data.time.streamed` is preferred, followed by `completed`; records without a trustworthy completion time are skipped with a warning instead of using the database row creation time. User start and idle boundaries use their respective message creation times. The 1.x and 2.x time boundaries are not mixed. Log capabilities differ among tools, so cross-tool speed compares only complete samples that actually qualify. Regression tests use synthetic data; no comparison against real OpenCode sessions has been performed.

## Usage and metrics

At startup, the server prepares the default seven-day view in the background. When you reopen the dashboard, it can show a timestamped preview for the same filters while it fetches fresh data. After a restart, eviction, or a switch to new filters, you may need to wait for the calculation. CSV exports always request a fresh calculation.

For append-only Codex logs, parsing resumes after the last complete line. An unfinished line is read again on the next scan. If you manually edit the middle of a log, restart the server to force a full read.

These metrics come from local logs and cannot establish remaining official plan quota. “Usage records” (`request_count` in the API) means the number of deduplicated nonzero token usage events, not all API requests. Zero-token events are excluded, consistent with existing Codex accounting. CSV exports use the same usage-event filter.

### Dashboard views

- **用量总览 (Overview)** shows today’s device total alongside today’s filtered usage, the selected range total and its output. Select a model to see its top five conversations, then click a conversation to open its details. Select one day for an hourly trend.
- **实时监测 (Live)** shows estimated average speed for each active turn and recent logged output rates. The navigation badge counts recently active threads.
- **速度分析 (Speed)** compares average turn speed with combined throughput. Expand the worked example to see how overlapping turns count.
- **对话记录 (Conversations)** lets you search by title, model or ID and expand any row. CSV exports use the top filters and cover all pages regardless of list search or sort order.

Views share filters. On narrow screens, use 筛选 to show additional filters. 重置 restores the last seven days and main conversations plus subagents across all models, tools and sources. Use the top controls to switch number formats or themes. The question mark opens accounting notes and source diagnostics.

### Features

- Today, the last 3 / 7 / 30 / 90 days, all history, or a custom date range.
- Scope: task usage, all records, main conversations only, subagents only, or automatic approvals only. The default task scope includes main conversations and ordinary subagents, excluding automatic approvals.
- Filter by agent tool, session source and model to inspect input, cached input, output, recorded reasoning output and daily trends. The cache input ratio is based on token counts, not request hit counts.
- Main conversation summaries, search and sorting, source contributions, and recent completed-turn details.
- Separate average turn speed and combined throughput during active periods, with their calculation basis.
- Speed factors compare complete single-model turns within the same agent and model. Concurrency is the average overlap with observed completed turns, including the turn itself; its pool is independent of filters. Context is approximated by the largest per-request input including cache, not a window percentage; missing, legacy cumulative, or ambiguous cached inputs are excluded. Comparisons require at least five samples in both buckets and a positive baseline. Association is not causation.
- Speed trends use the completed turn's local date; days without samples remain empty. The trend model selector affects only this chart; a single model includes only complete turns using that model alone. The hourly distribution buckets selected-range usage events by the configured local time zone, combining repeated daylight-saving hours.
- Week-over-week compares local Monday midnight through now with the same period last week. Date-range selection does not affect this comparison; other filters apply. A zero previous value or missing speed sample has no percentage change. Results use retained logs and cannot guarantee complete history.
- Live estimates for main conversations and subagents read logs every 10 seconds. Historical statistics refresh every 15 seconds. Both can be paused together; pausing only affects dashboard reads, and automatic reads pause when the page is hidden.
- Export conversations, daily totals or all qualifying completed turns as CSV under the same filters.

### Live speed

- **Current turn average** = recorded output tokens in this turn / seconds since the turn started. Time includes thinking, tool execution and waiting. Before the first usage record it displays “waiting for usage.”
- **Last 60-second recorded rate** = newly recorded output tokens in the recent window / window seconds. If a turn is less than 60 seconds old, its actual elapsed time is used. A dash appears when Antigravity lacks completion timestamps and an output batch could fall on either side of the cutoff. Zero means no new usage was recorded in the window; it does not mean the model stopped. A batch of output may be recorded only after the next response completes.
- The 10-second refresh reads local logs, not a token-by-token model stream. Usage is written in batches at response completion, so estimates can jump and cannot measure pure model decoding speed.
- The live view ignores the historical date range but uses the scope, model, agent tool and Paseo filters. When a specific model is selected, only its output is counted; the current turn average is not displayed for mixed-model turns.
- A turn with no completion, interruption or other terminal event and log activity within five minutes is shown as recently active. Logs are not a heartbeat and cannot confirm that the model is generating at this moment. After five minutes of inactivity the status is unconfirmed and current speed is hidden; residual turns without updates for over 24 hours are omitted.
- Completed or interrupted turns leave the live list; completed turns can be inspected in historical details. OpenCode running status is not inferred; Z Code uses recent log activity.

### Historical speed

**Average turn speed** = total output tokens of completed qualifying turns / sum of their durations. It is weighted by duration; durations of parallel turns are added separately.

**Combined throughput during active periods** = output tokens of the same completed samples / the union of their time intervals. Overlap is counted once and gaps with no selected turn running are excluded. This is a historical average for the selected samples, not current speed or an all-day average.

For example, two turns run simultaneously for 100 seconds and each produce 3,000 tokens: average turn speed = 6,000 / (100 + 100) = 30 token/s; combined throughput = 6,000 / 100 = 60 token/s. If they run sequentially, both are 30 token/s.

Pure model generation speed requires reliable per-response generation time, which the historical logs do not provide. Both measures include thinking, tool execution and waiting. Output tokens include reasoning output and are not the same as the length of the final visible answer.

### Accounting details

The newer/older token format and automatic-approval details below primarily concern Codex; see the support table above for Claude Code, OpenCode and Z Code differences.

- New Codex logs use per-response `token_usage_record.usage`, deduplicated by `response_id`. Cached tokens are part of input; reasoning tokens are part of output; total = input + output. Reused context is counted as input again in later requests, so cumulative tokens can greatly exceed the visible answer length.
- When a file has newer records, old `token_count` is not added, avoiding duplicate counts and inherited baselines. Legacy-only logs use cumulative differences; missing beginnings, migration or format changes can affect historical attribution. Cumulative totals are not current context size.
- By default usage is grouped in `Asia/Shanghai` (UTC+8), configurable with `--timezone`, and attributed to response completion dates. Conversations are grouped under the root session ID, with subagent and automatic-approval contributions separated.
- Speed includes output samples with a valid completion time and positive duration only. Excluded turns may still be running, interrupted, or missing logs; their count does not establish live status.
- Speed belongs to the turn completion date and retains the entire turn's output and duration, even across midnight. Usage belongs to each response's date, so the speed sample's output numerator may differ from total output in the selected date range; the dashboard shows the sample numerator separately.
- With a specific model selected, turns that also used other models are excluded from that model's speed to avoid dividing partial model output by the entire turn duration. Usage is still filtered per response. Usage recorded inside the date range for a turn completed outside it remains in the totals; speed belongs to its completion date, while missing completion times are counted separately.
- Combined throughput intervals are reconstructed from completion time and log `duration_ms`; they are not continuous model decoding intervals. Parallelism = sum of turn durations / union of intervals. Median time to first token comes from turn-level `time_to_first_token_ms`; it is not pure generation time and should not simply be subtracted from total duration to estimate decoding speed.
- Conversation details display up to the latest 100 completed turns; the turns CSV exports all qualifying samples. Conversation and daily CSVs include the usage and speed calculation basis for that dimension.
- Today's local total includes all models, tools, session sources and automated reviews, regardless of filters. The adjacent card always shows today’s usage for the selected model, tool, source and scope. Both ignore the date range. When the filter returns zero despite local activity today, choose “查看今日全部” to select today and clear the usage filters.
- Overview percentages divide cache reads by total usage. The composition panel divides cache reads by total input. Excluding cache reads leaves uncached input plus output, which does not indicate billed cost. Codex counts only local retained `sessions` and `archived_sessions`; other tools use the sources above. Cloud or other-computer conversations, deleted logs and unsaved logs are outside coverage. Local token records are not plan quota, billing cost or official account totals.

## Privacy and sharing

The service listens only on `127.0.0.1` and checks Host and Origin. The page has no CDN, remote fonts, analytics scripts or external API. JSON / JSONL records are briefly read to extract metadata, but conversation text, thinking text and tool output are not saved or returned to the browser; SQLite connections are read-only. Credentials, API keys, `auth.json` and agent configuration are not read. See [PRIVACY.md](../PRIVACY.md) for the full privacy notes (currently in Chinese).

Titles, thread IDs, data paths and exported CSVs can still contain personal information. Do not commit logs, credentials, exports or screenshots. Before sharing source, inspect the Git staging area or archive and exclude `.codex`, `.paseo`, `.claude`, `.zcode`, OpenCode data, databases, virtual environments and runtime data. `.gitignore` helps avoid accidents but cannot remove already tracked files or history.

GitHub stores source code; each computer still needs its own local Python backend. GitHub Pages can host static files but cannot run this backend or read local agent logs. Logs are not automatically synchronized between computers.

This project is licensed under the [MIT License](../LICENSE).

## Troubleshooting

- **The page does not open or loses connection:** check whether the launch terminal has exited or been closed, look for errors, and verify the browser address and port. Run the launch script again and check the service with `curl http://127.0.0.1:8765/api/health` (adjust the address if you changed the port). If the connection is refused, check whether the service started and whether the environment restricts it. The first read of many logs may take several seconds or longer. Restart after closing the terminal or rebooting unless you configured a user service yourself.
- **Port occupied:** use `--port 8766` and visit the corresponding address.
- **No usage or conversations:** verify `--codex-home`, `--claude-home`, `--opencode-home`, `--opencode-db`, `--zcode-home`, `--zcode-db` or `--gemini-home` points to readable local data. For missing Paseo or Orca IDE associations, check `--paseo-home` or `--orca-home`. Cloud, other-computer, deleted or unsaved records are outside coverage. Remove restrictive date, scope, model, agent or session source filters.
- **Live list empty or not updating:** enable automatic refresh and select the appropriate scope, all models, all agents and all session sources. OpenCode live status is not inferred; Z Code uses recent log activity. Automatic reads pause when the page is hidden; completed turns leave the list, and recent log activity does not prove current generation.
- **Time zone unavailable / `ZoneInfoNotFoundError`:** use the same Python interpreter that runs the dashboard to run `python -m pip install tzdata` or `python -m pip install -r requirements.txt`. For a virtual environment use `.venv/bin/python` (Windows: `.venv\Scripts\python.exe`). Check that the IANA zone name is valid. The program does not silently switch to UTC.
- **Python missing or too old:** install Python 3.10+, reopen the terminal, or recreate the project `.venv` using that version.
- **Ubuntu / Debian virtual environment creation reports missing `ensurepip`:** install the venv system package matching the selected Python, such as `python3-venv` for system `python3`. For a specific version such as Python 3.12, check whether your distribution repository provides `python3.12-venv`. Alternatively, select a Python with venv support, for example `python3.12 -m venv .venv`. If creation already failed, first verify that `.venv` is this project's failed environment and can be deleted, then remove it and recreate it. Install dependencies using that environment's Python.
- **Browser did not open:** manually visit the local address printed in the terminal.
- **New agent log format not recognized:** the format may have changed. Describe the issue without sharing private logs; redact titles, IDs, paths and text when reporting it.

## Development and verification

Run from the project root on Ubuntu. Tests use synthetic data. The last command is an optional JavaScript syntax check. Use Node.js 22 or a newer supported version for it. The dashboard itself runs without Node.js.

```bash
.venv/bin/python -m unittest discover -s tests -v
bash -n start.sh
node --check static/app.js
```

[GitHub Actions](../.github/workflows/tests.yml) runs regression tests on Ubuntu and Windows with Python 3.10 and 3.13 and checks JavaScript with Node.js 22. On Ubuntu it also launches the server with a temporary home directory and checks the service identifier returned by `/api/health`.

`server.py` serves local HTTP requests. `usage.py` aggregates logs. `providers.py`, `gemini.py` and `agy_parser.py` read records from different tools. The frontend in `static/` needs no build step. Regression tests live in `tests/`.
