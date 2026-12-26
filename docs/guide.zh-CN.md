# 使用指南

[项目首页](../README.md) · [English guide](guide.en.md) · [数据源](#参数与数据源) · [统计口径](#使用与统计口径) · [故障排查](#故障排查)

## Ubuntu 安装与启动

优先支持 Ubuntu，需要 Python 3.10+ 和现代浏览器。先用 `python3 --version` 确认版本。已有 Git 和配套的 venv 包时，可跳过第一行。如果从 ZIP 解压或已有仓库，直接进入项目根目录，从创建虚拟环境开始。

```bash
sudo apt install git python3-venv
mkdir -p "$HOME/Apps"
git clone https://github.com/championsudo/codex-pulse.git "$HOME/Apps/codex-pulse"
cd "$HOME/Apps/codex-pulse"
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
bash start.sh
```

如果提示缺少 `ensurepip`，请参阅[故障排查](#故障排查)。每台电脑单独创建虚拟环境。启动脚本优先使用项目内的 `.venv`，再查找系统 Python，不会自动安装依赖。安装依赖时通常需要联网，日常运行和读日志可离线。没有支持的本机日志时会显示空面板。

### 日常运行

在任意目录执行 `bash "$HOME/Apps/codex-pulse/start.sh"`。默认打开 [本机面板](http://127.0.0.1:8765/)。仅启动后端可在项目目录运行 `.venv/bin/python server.py`。如果已有服务占用端口，先尝试打开面板，也可使用 `bash start.sh --port 8766`。

**前台运行时请保持终端开启。** 按 `Ctrl+C` 停止。关闭终端、重启电脑，或结束 IDE、自动化工具、Codex 临时执行会话后，服务可能随之停止。退出码 143 表示进程收到 SIGTERM，仅凭退出码无法确认原因。再次启动会重新读取仍保留的日志。

### Ubuntu 登录自启动

先按 `Ctrl+C` 停止前台实例。以下命令使用[用户服务模板](systemd/codex-pulse.service)，假定项目安装在 `~/Apps/codex-pulse` 且已经创建 `.venv`。如果路径不同，进入实际目录，在复制后、加载前修改服务文件中的 `WorkingDirectory` 和 `ExecStart`。按 systemd 语法引用含空格的路径。已有自定义服务时请保留原配置。

```bash
cd "$HOME/Apps/codex-pulse"
mkdir -p "$HOME/.config/systemd/user"
cp docs/systemd/codex-pulse.service "$HOME/.config/systemd/user/"
systemctl --user daemon-reload
systemctl --user enable --now codex-pulse.service
systemctl --user status codex-pulse.service --no-pager
```

服务立即启动，之后通常随用户登录启动。它仅监听 `127.0.0.1`，不会打开浏览器。手动访问[本机面板](http://127.0.0.1:8765/)。用户服务不保证在登录前或注销后运行。`Restart=on-failure` 不会撤销手动停止，也不保证在所有 SIGTERM 后重启。

| 操作 | 命令 |
| --- | --- |
| 检查健康状态 | `curl -fsS http://127.0.0.1:8765/api/health` |
| 查看最近日志 | `journalctl --user -u codex-pulse.service -n 50 --no-pager` |
| 临时停止 | `systemctl --user stop codex-pulse.service` |
| 再次启动 | `systemctl --user start codex-pulse.service` |
| 停止并取消自启动 | `systemctl --user disable --now codex-pulse.service` |

### 在 Ubuntu 上更新

如果是用 Git 安装的，先保存本地改动。前台实例先按 `Ctrl+C` 停止。依次执行，遇到错误时先解决再继续。

```bash
cd "$HOME/Apps/codex-pulse"
git pull --ff-only
.venv/bin/python -m pip install -r requirements.txt
```

使用用户服务时运行 `systemctl --user restart codex-pulse.service`。前台运行时执行 `bash start.sh`。刷新浏览器即可加载新版本。ZIP 用户可将新版本解压到新目录并重新安装，按需修改用户服务路径并执行 `systemctl --user daemon-reload`。

## Windows

在 PowerShell 中替换项目路径并执行以下命令。Windows 通常需要依赖文件中的 `tzdata`。

```powershell
cd "C:\path\to\codex-pulse"
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\start.cmd
```

以后在项目目录运行 `.\start.cmd`。保持终端开启，按 `Ctrl+C` 停止。

## 参数与数据源

默认发现同一台电脑上的代理数据目录及 Paseo、Orca IDE 关联元数据。不需要网页登录，不调用官方账号用量 API，也不连接或接管代理。其他电脑使用时，读取的是那台电脑自己的记录。

所有启动脚本均转发参数；例如：

```sh
bash start.sh --port 8766 --timezone Asia/Shanghai --codex-home "/path/to/.codex"
```

```powershell
.\start.cmd --port 8766 --timezone Asia/Shanghai --codex-home "C:\path\to\.codex"
```

- `--port`：默认 `8765`，允许 `1024–65535`。遇到端口占用可改为 `8766`，浏览器地址也相应变化。
- `--codex-home`：指定 `.codex` 数据根目录，其内应有 `sessions` / `archived_sessions` 等文件；不是某个单独日志文件。优先于环境变量 `CODEX_HOME`。
- `--paseo-home`：Paseo 数据根目录，优先于 `PASEO_HOME`，否则为 `~/.paseo`；只读取其中 `agents/**/*.json` 的会话关联元数据及 `projects/workspaces.json` 的工作区元数据。
- `--claude-home`：Claude Code 数据根目录，优先于 `CLAUDE_CONFIG_DIR`，否则为 `~/.claude`；从其 `projects/**/*.jsonl` 读取记录（包括子代理文件）。这里应传 `.claude` 根目录，而不是 `projects` 或某个 JSONL 文件。
- `--opencode-home`：OpenCode 数据根目录，默认 `$XDG_DATA_HOME/opencode`，未设置 `XDG_DATA_HOME` 时为 `~/.local/share/opencode`；读取其中 `opencode.db`。
- `--gemini-home` 指定 Gemini CLI 和 Antigravity 共用的根目录，默认 `~/.gemini`。
- `--orca-home` 指定 Orca IDE 数据目录，默认 `$XDG_CONFIG_HOME/orca` 或 `~/.config/orca`。自定义 Codex 目录与默认目录不同时，请显式指定要一起导入的这两个目录。
- `--zcode-home`：Z Code 根目录，默认 `~/.zcode`，读取 `cli/db/db.sqlite`。
- `--zcode-db`：显式指定 Z Code SQLite 数据库，优先于根目录下的默认文件。
- `--opencode-db`：可显式指定 OpenCode SQLite 数据库文件；优先于 `--opencode-home` 下的默认文件。其他 `--*-home` 参数都传目录。
- `--timezone`：IANA 时区名，默认 `Asia/Shanghai`。例如 `UTC`、`Europe/London`，决定“今天”和每日统计日界线；使用者可按当地时区修改。
- `--open`：直接运行 `server.py` 时添加可打开默认浏览器。

## 会话来源与代理工具

「代理工具」表示用量来自哪个工具的日志。「会话来源」表示从哪里发起或管理会话。比如在 VS Code 使用 Codex，代理工具为 Codex，会话来源为 VS Code。

优先采用 Paseo、Orca IDE 的关联。其余 Codex 记录按会话日志的客户端标识识别，缺少时使用同一线程的本机状态库补充。子代理沿用所属主对话的客户端。来源按线程识别，恢复会话后不会逐轮拆分历史用量。

| 会话来源 | CSV / API | 识别依据 |
| --- | --- | --- |
| Codex CLI | `cli` | 交互式命令行，例如 `codex-tui` |
| Codex 桌面端 | `desktop` | 桌面客户端标识，例如 `Codex Desktop` |
| VS Code | `vscode` | 明确的编辑器标识，例如 `codex_vscode` |
| codex exec | `exec` | 非交互式命令或脚本运行 |
| Paseo / Orca IDE | `paseo` / `orca` | 本机关联，或明确的 Orca 桌面客户端标识 |
| 原生 / 其他 | `other` | 缺少明确标识，或客户端尚未单独列出 |

多个客户端共用 `source=vscode`，仅凭这一字段无法确认 VS Code。选择「原生 / 其他」只会看到剩余记录。要查看所有 Codex 用量，请选择「代理工具 → Codex」和「会话来源 → 全部来源」。

### Paseo 与多代理支持

面板读取代理工具自己的本机日志，再用 Paseo 的 `agents` 元数据中的 `provider` 与 `persistence.sessionId` 关联会话；读取字段限于 agent 的 `provider`、`persistence.provider`、`persistence.sessionId`、`workspaceId`、`title` 及工作区的 `workspaceId`、`title`。工作区和会话标题均有效时显示“工作区名 · 会话名”（相同时只显示一次），仅一个有效时单独显示；均无标题或关联移除时回退到原有名称。Paseo 自身不提供额外一份 token 用量，关联不会重复累加。面板不读取 Paseo 配置、凭据或对话正文。只覆盖同一台电脑，不支持远程 SSH 上的日志。

「代理工具」选 Gemini CLI 或 Antigravity，「会话来源」选 Orca IDE 可查看 Orca 调用的工具。要统计跨工具的 Gemini 用量，保留全部工具并选择具体模型。Gemini 4 Neon 的不同思考强度合并为 `gemini-4-neon`，平均速度按完整轮次的总输出除以总耗时计算。Orca 用本机会话 ID 关联 Codex、Claude Code 和 Antigravity，优先显示 Orca 当前对话名，改名后下次刷新生效，也读取专用的 Antigravity 与 Claude 日志。同一请求只按工具账本统计。关联覆盖整段会话，包括恢复前的历史。直接关联优先于继承，同时匹配时 Paseo 优先。汇总跨来源时标为多种来源（CSV 为 `mixed`）。历史统计与 CSV 使用相同的筛选条件。实时数据与今日筛选用量忽略日期范围。本机今日总量包含所有记录。

| 代理工具 | 用量来源与口径 | 历史速度与实时状态 |
| --- | --- | --- |
| Codex | `sessions`、`archived_sessions` JSONL，兼容既有新旧用量格式 | 具备完整轮次起止时间时可计算；最近未结束日志活动可做实时估算 |
| Claude Code | `projects` JSONL；按 assistant message ID 合并重复快照，保留最后有效用量 | 用户轮次起点到 `end_turn` 的完整记录才测速；工具调用不当作新的人类轮次 |
| OpenCode 1.x | SQLite `session` / `message` / `part`；支持 1.14.46 起已确认的互斥 token 分桶格式 | 只统计用量；step 完成不等于完整用户轮次完成，不生成假轮次速度或运行状态 |
| Gemini CLI | `tmp/*/chats` 的 JSON 或 JSONL，同名优先 JSONL。工具提示计入输入，思考计入输出 | 用户消息至最终文本回复，完整轮次统计历史速度，未结束时按已记录输出估算实时速度 |
| Antigravity | 本机或 Orca 的 transcript，优先完整版本，缓存读取计入输入 | 与对应 steps 元数据匹配后统计完成轮次。缺失时按步骤创建时间统计用量，无法保证识别所有分支副本。实时估算包含 Orca IDE 会话 |
| Z Code | SQLite `model_usage` 请求账本；GLM 是模型名称，可以属于不同代理工具 | 完整成功轮次且请求数与输出一致时计速度；实时状态使用近期日志活动 |
| OpenCode 2.x | SQLite `session_v2` / `session_message`（常规 assistant 响应；压缩请求未覆盖） | 只有用户起点与 `idle` 且 `outcome=succeeded` 闭合的轮次才计历史速度；未闭合不宣称正在运行 |

Claude Code 的总输入 = 非缓存输入 + cache creation input + cache read input，缓存输入列只列 cache read；cache creation 已归入非缓存输入。输出使用日志的 `output_tokens`，其中 thinking 仅在 `output_tokens_details.thinking_tokens` 明确记录时单列。没有该字段时显示“未单列”，不把未知值当成 0；混合聚合会注明“已记录部分”。

Z Code 的 `model_usage` 是唯一用量账本；`turn_usage` 仅用于轮次边界，不再次累加 token。输入包含缓存；旧记录使用上游基于总量接近程度的启发式判断是否补入缓存，存在不确定性。推理是输出的细分。用量按请求完成时间归属（上游按请求开始时间分桶），轮次速度按完成时间归属。上游写入时清理超过 30 天的用量，无法恢复更早历史；未知结构或损坏数据库会跳过并提示，不影响其他来源。实时列表从近期日志读取事件类型、时间、会话和轮次 ID 与模型 ID；显式数据库仅在标准 `cli/db` 布局下读取相邻 `cli/log`，非标准路径不读取日志；缺少模型时显示未知，缺少账本用量时速度不可计算。近期活动不是进程心跳；不读取 Z Code 标题、正文、配置或凭据。口径依据固定版本 [schema](https://github.com/zai-org/ZCode/blob/3c5b227649371507ddc4eb46ac5133afe6db1cab/apps/zcode-cli/packages/adapters/src/storage/session-store/schema.baseline.sql) 和 [usage 实现](https://github.com/zai-org/ZCode/blob/3c5b227649371507ddc4eb46ac5133afe6db1cab/apps/zcode-cli/packages/adapters/src/storage/session-store/repositories/usage.ts)。

OpenCode 当前分桶中，input、cache read、cache write 计入总输入；output + reasoning 计入总输出，缓存输入列只列 cache read。不直接累加可能重叠的 `tokens.total`。1.x 同一响应优先使用 `step-finish` 用量，缺少时才回退至 assistant message，避免双计。更老或未知版本、无法识别的结构会给出读取提示并跳过，其他来源可继续统计。`session.version` 只代表会话创建版本，不能证明升级或降级前后的全部历史口径相同；版本或 token 口径无法确认的历史记录不应当作完整覆盖。OpenCode 1.x assistant message 回退记录按 `data.time.completed` 归属；2.x 当前只统计常规 assistant 响应；completed / failed 压缩请求虽可能带有自身用量，但该结构没有可信响应完成时间，因此不计入，并明确提示统计不完整。轮次中若存在已知但未计量的非零用量，该轮次也不参与速度统计，避免以部分输出除以完整耗时。2.x 响应用量优先按 `data.time.streamed`，其次 `completed` 归属，缺少可信响应完成时间时跳过并提示，不用表行创建时间冒充完成时间。2.x 的用户起点和 idle 轮次边界使用相应消息的创建时间。2.x 的时间边界与 1.x 不混用；各工具日志能力不同，跨工具速度只比较实际入选的完整样本。实现使用合成数据回归验证；未进行真实 OpenCode 会话对照，不能将合成测试描述为该平台的实际运行验证。

## 使用与统计口径

服务启动后会在后台预先计算最近 7 天的默认统计。重新打开面板时，若内存里有相同筛选条件的结果，网页会先显示上次统计及其时间，再用最新结果替换。服务刚重启、缓存已淘汰或首次使用某组筛选条件时，仍需等待计算。CSV 导出会重新查询。

Codex 日志正常追加时，面板从上次读完的行继续解析。末尾未写完的行会留到下次读取。如果手动改写过日志中间的内容，重启服务可强制完整重读。

以下指标来自本机日志记录，不能用于推断官方套餐剩余额度。

界面的“条用量记录”（接口 `request_count`）表示去重后的非零 token 用量事件数，不是所有发起的 API 请求数；零 token 事件不计，与既有 Codex 统计口径一致。CSV 导出沿用相同的用量事件筛选口径。


### 四个视图

- **用量总览** 并排展示本机今日总量、今日筛选用量、所选范围总量和输出。点模型名称可查看该模型用量最高的五个主对话，再点对话可展开详情。选择单日会按小时显示趋势。
- **实时监测** 显示最近活跃对话的本轮平均速度和短时记录速率。导航上的数字为最近活跃的线程数。
- **速度分析** 对比平均轮次速度和合计吞吐，可展开查看计算示例。
- **对话记录** 支持按标题、模型或 ID 搜索。点击一行可展开明细。搜索、排序和分页只影响列表，CSV 导出沿用顶部筛选。

切换视图会保留筛选条件。小屏可点「筛选」展开更多选项。「重置」回到最近 7 天的主对话和子代理，清除模型、工具、来源筛选。顶部可切换精确数字和深浅主题，点问号可查看数据来源与统计说明。

### 功能

· 今天、近 3 / 7 / 30 / 90 天、全部历史或自定义日期范围。\
· 统计对象：任务用量、全部记录、仅主对话、仅子代理、仅自动审批。\
默认“任务用量”包含主对话和普通子代理，排除自动审批。\
· 按代理工具、会话来源、模型筛选，查看输入、缓存输入、输出、已记录推理输出和每日趋势。\
概览卡片的缓存占比为缓存读取 ÷ 总用量。用量构成的缓存占比为缓存读取 ÷ 全部输入。扣除缓存读取后的用量包含非缓存输入与输出，不能直接用作账单。\
· 主对话汇总、搜索排序、贡献来源和最近完成轮次详情。\
· 平均轮次速度与活跃期间合计吞吐分别展示，可查看真实计算依据。\
· 速度因素仅比较同一代理工具和模型的完整单模型轮次；并发为轮次期间可观测已完成轮次的平均重叠数（含自身），对照池不受筛选限制。上下文使用每轮最大单次请求输入（含缓存）作为近似，不是窗口占比；缺失、旧累计记录或缓存输入口径无法确定时不分组。每组至少 5 个样本且基准速度大于 0 才显示变化，相关性不代表因果。\
· 速度趋势按轮次完成日展示；没有样本的日期显示为空。趋势模型可独立选择，仅影响该图；单模型仅计算完整的单模型轮次。小时分布按所选日期的事件时间和配置时区累计，夏令时重复小时合并。\
· 周环比比较本周一当地零点至当前时刻与上周同期；不受日期范围选择影响，但沿用其他筛选。上期为零或速度无样本时不计算相应百分比；基于已读取日志，历史完整性无法保证。\
· 正在运行的对话：每 10 秒读取日志，分别显示主对话、子代理的速度。\
· 实时区域每 10 秒、历史统计每 15 秒自动刷新，可以统一暂停。\
暂停只影响面板读取，不影响代理工作；隐藏页面时暂停自动读取。\
· 按同一筛选条件导出对话、每日或完整已完成轮次 CSV。\


### 运行中速度怎样理解

Gemini CLI 和 Antigravity（含 Orca IDE）依据最近的用户输入、工具活动与已写入用量估算本轮速度。短轮次可能在两次刷新间完成，具有完整时间的结果在「刚完成」保留 60 秒，不计入活跃数。系统发起或由 Orca 自动续跑的 Antigravity 任务，从本段首次可验证的规划步骤开始估算，标为「部分时段」。结束后在「刚完成」保留 60 秒，不计入历史轮次速度。等待首次用量时若模型尚未写入，选择「全部模型」可查看。没有首 token 时间时显示无记录。

· “本轮平均” = 本轮已记录的输出 token / 从本轮开始到现在的秒数。\
思考、工具执行和等待都算在耗时中；尚未有用量记录时显示等待用量。\
· “近 60 秒记录速率” = 最近窗口新记录的输出 token / 窗口秒数。\
本轮不足 60 秒时用实际已运行时长。Antigravity 只有请求创建时间且无法确认输出是否落在窗口内时，速率显示为“—”。窗口内无新增用量时为 0，\
不代表模型已经停止；完整一批输出可能在下一次响应结束时才记录。\
· 每 10 秒刷新的是本机日志，不是模型逐 token 流。用量在每次模型\
响应结束时批量写入，因此速度会跳变，不能据此测纯模型解码速度。\
· 实时区域不受历史日期范围影响，沿用统计对象、模型、代理工具和会话来源筛选。\
指定模型时仅计该模型的输出；混合模型轮次不显示本轮平均速度。\
· 未出现完成、中断等终态且 5 分钟内有日志活动的轮次显示为\
“最近活跃”。日志不是运行心跳，不能据此确认模型此刻正在生成。\
超过 5 分钟无活动的轮次显示“状态待确认”，不显示当前速度；\
超过 24 小时未更新的残留轮次不列入实时列表。\
· 完成或中断的轮次会从实时列表移除；已完成轮次可在历史详情查看。\


### 怎样理解速度

“平均轮次速度”回答：一次轮次平均处理得多快？\
= 已完成轮次的输出 token 总和 / 各轮次耗时总和。\
按耗时加权；同时运行的两个轮次，其耗时分别相加。\

“活跃期间合计吞吐”回答：在有这些轮次运行的时间里，合计产出多快？\
= 同一批已完成轮次输出 token / 这些轮次时间区间的并集时长。\
重叠时间只计一次，没有任何入选轮次运行的空闲间隙不计入。\
它是所选样本的历史平均，并非此刻的实时速度，也不是全天平均。\

例：两个轮次同时开始，同时结束，各运行100秒、输出3000 token。\
平均轮次速度 = 6000 / (100 + 100) = 30 token/s。\
活跃期间合计吞吐 = 6000 / 100 = 60 token/s。\
若两个轮次先后执行，两个指标都会是30 token/s。\

“纯模型生成速度”需要可靠的逐响应生成时间，当前历史日志不足，\
因此不提供猜测值。以上两个速度都含思考、工具执行与等待。\
输出 token 包含推理输出，不等于用户最终看到的回答文字长度。\


### 统计口径

以下新旧 token 记录兼容与自动审批细节主要针对 Codex；Claude Code、OpenCode 和 Z Code 的差异见上方支持表。

· 新日志使用 token_usage_record.usage 逐响应记录，按 response_id 去重。\
· 缓存 token 属于输入；推理 token 属于输出；total = input + output。\
同一段上下文在后续请求中再次作为输入时，会再次产生输入用量，\
所以累计 token 可以远大于最终可见回答的文字数量。\
· 同文件存在新版记录时不叠加旧 token_count，避免重复与继承基线污染。\
· 仅旧格式日志使用累计差分。旧日志开头缺失、迁移或格式变化可能\
影响历史归属；不把累计总数当作当前上下文大小。\
· 默认以 Asia/Shanghai（UTC+8）归桶，可用 --timezone 修改，按响应记录的完成时间记账。\
· 对话按 session_id 归入根主对话；子代理和自动审批分开列出贡献。\
· 速度只纳入具有有效完成时间和正耗时的输出样本。未计入的轮次\
可能仍在运行、已中断或缺少日志，不能凭这一计数判断实时状态。\
· 速度按轮次完成日归属，保留整个轮次的输出和耗时；跨日轮次\
不在午夜截断。用量按每条响应记录日期归属，所以速度公式中的\
样本输出总和可能不同于所选日期的总输出。面板单独展示样本分子。\
· 切换具体模型时，混合了其他模型的轮次不纳入该模型的速度，\
避免把部分模型输出除以整个轮次时长；用量仍按每次响应筛选。\
· 有些轮次在所选日期内产生用量，但在范围外完成。这部分用量仍\
计入总量，速度归属其完成日期；“缺少完成时间”另行计数。\
· 合计吞吐的运行区间由完成时间和日志 duration_ms 还原，不代表\
模型持续解码的区间。并行系数 = 累计轮次耗时 / 区间并集时长。\
· 首 token 等待中位数来自日志的轮次级 time_to_first_token_ms，\
不是纯生成耗时，也不应从整个轮次时长直接相减来估算解码速度。\
· 每个对话详情最多显示最近100个已完成轮次；轮次CSV导出完整入选\
样本。对话和每日CSV包含该维度的用量与速度计算依据。\
· 本机今日总量包含全部模型、工具、会话来源和自动审批，不受筛选影响。今日筛选用量始终单独显示，跟随模型、代理工具、会话来源和统计对象，两张今日卡均不受日期范围影响。本机今天有记录但筛选结果为零时，可点「查看今日全部」切换到今天并清除统计筛选。\
· Codex 仅统计本机保留的 sessions 和 archived_sessions 日志；其他工具按上方来源读取。\
云端或其他电脑的对话，及已删除/未保存的日志不在覆盖范围内。\
本机记录用量不是套餐额度、计费金额或官方账号总用量。\


## 隐私与 GitHub

本项目只监听 `127.0.0.1`，保留 Host / Origin 校验；页面没有 CDN、远程字体、分析脚本或外部 API。请先阅读 [PRIVACY.md](../PRIVACY.md)。标题、线程 ID、数据路径和导出 CSV 仍可能包含本机隐私；不要把日志、凭据、导出文件或截图提交到仓库。

**GitHub 用于存放源码。每台电脑仍需运行本地 Python 后端。GitHub Pages 只能托管静态页面，无法运行本项目后端或读取你电脑上的代理日志。** 请上传这个干净的项目文件夹，不要上传 `.codex`、`.paseo`、`.claude`、`.zcode`、OpenCode 数据目录、虚拟环境或运行产生的数据。`.gitignore` 是防误传辅助，提交前仍应检查 `git status` / 暂存内容。

本项目采用 [MIT 许可](../LICENSE)。

## 故障排查

- **网页打不开或断连**：检查启动终端是否退出或被关闭、是否有报错，以及浏览器地址和端口。重新运行启动脚本后，可用 `curl http://127.0.0.1:8765/api/health` 检查服务（改过端口时请同步修改地址）；如果连接被拒绝，检查服务是否启动及环境限制。首次读取大量日志可能需要数秒甚至更久。关闭终端或重启电脑后需要重新启动，除非自行配置了用户服务。
- **端口被占用**：用 `--port 8766` 启动并访问对应地址，不必关闭现有服务。
- **没有用量或对话**：确认对应 `--codex-home` / `--claude-home` / `--opencode-home`（或 `--opencode-db`）/ `--zcode-home`（或 `--zcode-db`）/ `--gemini-home` 指向当前电脑实际数据位置且可读取。Paseo 或 Orca IDE 关联为空时，检查 `--paseo-home` 或 `--orca-home`。云端、其他电脑、已删除或尚未保存的记录不在统计范围内。关闭不需要的日期、统计对象、模型、代理工具或会话来源筛选。
- **实时列表为空 / 不更新**：确认启用了「自动刷新」，选择适当统计对象、“全部模型”“全部代理工具”和全部来源；OpenCode 暂不推断实时状态，Z Code 依据近期日志活动。页面隐藏时会暂停自动读取。已完成轮次会退出实时列表，最近日志活动也不等于正在生成。
- **时区不可用 / `ZoneInfoNotFoundError`**：用实际运行面板的同一 Python 执行 `python -m pip install tzdata` 或 `python -m pip install -r requirements.txt`；虚拟环境对应 `.venv/bin/python`（Windows 为 `.venv\Scripts\python.exe`）。同时确认时区名称有效。程序不会静默改成 UTC。
- **Python 版本不足 / 找不到 Python**：安装 Python 3.10+，重新打开终端，或使用该版本重新建立项目内的 `.venv`。
- **Ubuntu / Debian 创建虚拟环境提示缺少 `ensurepip`**：安装与所选 Python 版本匹配的 venv 系统包，例如系统 `python3` 对应 `python3-venv`；特定版本如 Python 3.12 可查发行版仓库是否提供 `python3.12-venv`。也可以选择已具备 venv 支持的 Python，例如 `python3.12 -m venv .venv`。如果 `.venv` 已创建失败，先确认它确实是本项目中可删除的失败环境，再清理并重新创建；随后使用该环境的 Python 安装依赖。
- **浏览器没有自动打开**：手动访问终端显示的本机地址。
- **新版本代理日志无法识别**：日志格式可能变化，先在不分享私人日志的情况下描述问题；反馈时脱敏标题、ID、路径及正文。

## 开发与验证

从 Ubuntu 项目根目录运行。测试使用合成数据。最后一项是可选的 JavaScript 语法检查，建议使用 Node.js 22 或更新的受支持版本。运行面板无需 Node.js。

```bash
.venv/bin/python -m unittest discover -s tests -v
bash -n start.sh
node --check static/app.js
```

[自动测试](../.github/workflows/tests.yml)在 Ubuntu 和 Windows 上分别运行 Python 3.10、3.13 回归测试以及 Node.js 22 语法检查。Ubuntu 还会在临时用户目录里运行启动脚本，检查 `/api/health` 是否返回 Codex Pulse 的服务标识。

`server.py` 提供本机 HTTP 服务，`usage.py` 汇总日志，`providers.py`、`gemini.py` 与 `agy_parser.py` 处理不同工具的记录。`static/` 包含无需构建的前端，`tests/` 包含回归测试。
