# herdr Task 派发与回报

Task 类 skill 开始时读本分册；共用职责、绑定和确认点见 shared/herdr.md「Task 主 agent 的职责」「Topic 与 Task」「下一步与确认点」。

## 派发

子 agent 都经 `$HD` 启动管理，子命令见 `--help`。每次调用有调用名（如 `survey`、`T1`、`code`、`stress-r1`），任务和状态放在 `$RD/agents/<调用名>/`；回报在 `/tmp/cc-dispatch/`，路径由 `REPORT=` 给出。herdr 列表显示 `<skill>-<调用名>-<标题>`（如 `dev-t2-token-refresh`、`review-stress-r1`），由 `NAME=` 给出。

**开始前探测**：前台运行 `python3 $HD probe`（约 1–2 分钟，`timeout` 给 300000）。`HC_NOT_FOUND`、`CODEX_NOT_FOUND`、`NOT_IN_HERDR` 时停下告诉用户缺什么；`FAILURE` 不是 `none` 时，开工前告知用户，并按 shared/herdr-failures.md「调用失败」处理。

先把提示写到 `$RD/` 下的文件，再派发：

```bash
python3 $HD run --run $RD --call <调用名> --mode read|write|net --role <角色> \
  --dir <工作目录> --prompt <提示文件> --schema <回报 schema> --title "<任务的中文短标题>" [--card T<n>]
```

- `--card`：实现、复核、诊断等归属卡片的调用都传卡号，必须是 `state.json.tasks` 的键，否则 `FAILURE=UNKNOWN_CARD`，不建调用。省略时，调用名等于卡号或以 `<卡号>-` 开头则自动归属，多项匹配取最长卡号；其余无归属。写入 `meta.json.card`，`status` 显示 `card=<卡片|->`，面板按卡分组。
- `--mode`：`read` 在 `/tmp/cc-dispatch` 的专用目录运行，对 `--dir` 仓库或 worktree 只读；`write` 可改 `--dir`，终端不联网；`net` 同 `write` 且可联网，仅确需装新依赖或访问外部接口时用，记录理由。三种模式均可网页搜索。
- `--title`：中文短标题概括工作，如“刷新令牌”“折扣取整”；面板显示“调用名 标题”。调用名已清楚（如 `unit`、`stress-r1`）可省略。面板和用户可见文字，包括卡片 title/note/result、待决项标题/上下文/选项，都用中文；调用名、卡号、命令、路径原样。脚本也要求子 agent 用中文写回报。
- `--role`：取 SKILL.md 指定角色；agent、模型、档位、替补由 `config/dispatch.json` 的该运行种类与角色决定，SKILL.md 和提示不写模型或档位。仅用户点名时加 `--agent`/`--model`/`--effort` 覆盖本次。缺角色返回 `MISSING_ROLE` 并列出可用角色。
- **提示要窄**：范围写到文件、行号；回报格式和路径由脚本写入任务文件头，提示不重复。
- 脚本自动确认 Codex 首次运行的目录信任，worktree 继承仓库信任；也会关闭 agy 启动时需 Esc 关闭的 “esc to dismiss” 提示。
- `AGENT=`、`MODEL=`、`EFFORT=` 是实际配置，`AGENT` 与 `CALL`/`NAME` 一起记入 `state.json`。agy 没有 Codex 沙箱，只靠任务规则约束只读范围，验收时检查越界改动。末行 `FAILURE=none` 且 `FIRST_MESSAGE=sent` 才算派出。

**不可用时的替补**：派 agy 前检查安装、`agy models` 中是否有指定模型、magpie 读到的 Gemini 额度。不可用时按角色替补：另一个 agent 用其默认模型与档位派出，输出 `FALLBACK=<原 agent>→<替补> why=<原因>`，照常记下、`wait`，向用户提一句；`skip` 不派，输出 `ROLE_SKIPPED`、`FAILURE=role_skipped`；`ask` 不派，输出 `AGENT_UNAVAILABLE`、`FAILURE=agent_unavailable`，两者退出码 3，后续见 shared/herdr-failures.md「调用失败」。

运行中的调用因额度、登录或模型不可用停止/退出且无合格回报时，若角色替补是另一 agent，`wait`/`collect` 自动将同任务、同回报路径移交给替补的第 k+1 轮，输出 `FALLBACK=<调用名> <原 agent>→<替补> why=… round=… name=…`。照常重启 `wait`；`FALLBACK_FAILED=` 才按其前面的 `FAILURE=` 处理。

### 全局上限

所有仓库、Topic 同时工作的子 agent（未整理、终端存活、状态非 `done`/`idle`）合计不超过 `limits.workers`（8 个）。满额时 `run` 不派，输出 `QUEUED=<调用名>`、`POSITION=<排第几位>`、`WORKING=`、`LIMIT=`、`FAILURE=QUEUED`，退出码 3；面板显示“排队第 N 位”。

排队照常 `wait`，本运行无工作调用也会等；轮到时输出 `WAIT=slot`、`SLOT=<调用名>`，用同一条 `run` 命令重派，再排队就再等。先排先派，轮到后 15 分钟不重派则让位。验收完尽快 `cleanup`。dev 另受 shared/herdr-tidy.md「dev 派发上限」约束，两项都满足才可派。

## 等待与回报

一批派完，用 Bash 的 `run_in_background: true` 启动（`timeout` 给 1800000）：

```bash
python3 $HD wait --run $RD
```

有新回报、出错、等人、退出、卡住或本 Topic 待送达消息时结束，Bash 通知；期间不轮询、不自行读子 agent 屏幕。非 Claude Code 的等待方式见 shared/herdr-other-agents.md「不是 Claude Code 时」。每个新状态调用输出一段：

```
== CALL=T1 NAME=h3f9a2c-T1 STATE=live STATUS=done TURN=1 ROUND=1
REPORT=/tmp/cc-dispatch/h3f9a2c/T1/report.json
REPORT_OK | REPORT_MISSING | REPORT_BAD + 问题列表
FAILURE=…
NESTED=…
WORKING=T2,T3 | none
```

`FAILURE=` 仅出错、等人、退出时附屏幕末尾；`NESTED=` 表示已清理自行启动的终端，见 shared/herdr.md「通用守则」。

| 输出 | 处理 |
|---|---|
| `REPORT_OK` | 读 JSON 回报并验收。合格且终端在、空闲（`done`/`idle`）的 `read` 调用由 `wait`/`collect` 自动关闭，输出 `AUTO_CLOSED=<调用名>`、记 `auto_close` 事件；会话、回报保留，写代码调用不自动关。 |
| `REPORT_MISSING` / `REPORT_BAD` | `send` 要求“回报文件缺失/不符合 schema：<问题列表>，请按任务文件要求重写回报”；同一调用连续两次不合格按 `other` 处理。 |
| `FAILURE=` | 按 shared/herdr-failures.md「调用失败」处理；同段紧跟 `FALLBACK=` 时已自动接着做，按「派发」继续等待。 |
| `WORKING` 非 `none` | 处理完这批再开 `wait`；`RETRYING=` 中的自动重试调用也算工作中。 |
| `WAIT=timeout` | 直接再开 `wait`。 |
| `WAIT=slot`，附 `SLOT=<调用名>` | 按「全局上限」用原 `run` 命令重派。 |
| `WAIT=message`，附 `MESSAGES=<mid,...>` | 无工作调用也可能返回；按 shared/herdr-cross-topic.md「收到消息时」读 `topic inbox`、回答问题、处理后 `topic msg-ack`，还有工作调用就继续 `wait`。 |
| `MESSAGES_UNACKED=<mid,...>`，附 `MESSAGE_HINT=` | `wait`/`collect` 持续提醒至 `msg-ack`；按 shared/herdr-cross-topic.md「收到消息时」处理。中断、压缩、交接后也检查；已处理的只补确认，不重复执行。 |
| `RUN_CONTROL=paused` | 用户暂停，工作调用已打断挂起。继续 `wait`（暂停时不报调用，至超时或用户继续），可做不依赖子 agent 的活；不 `send`、不派发、不自行打断或清理。`run`/`send` 此时以同输出和退出码 3 拒绝，按暂停处理。 |
| `RUN_CONTROL=stopped`，附 `STOP_REPORT=` | 终端已关，worktree 保留。读 stop.md 及所列回报（“部分回报”只含已完成部分），汇总已做/未做/下一步，用 AskUserQuestion 请用户决定；此前不派发、重跑、合并、清理。用户要原目录继续时先 `python3 $HD resume --run $RD`。面板同消息只处理一次。 |
| `RUN_CONTROL=handoff`，附 `HANDOFF=`、`PROMPT=` | `wait` 立即结束，按 shared/herdr-handoff.md「主 agent 交接」交出提示并停止控制，不再开 `wait`、派发、`send`、合并或清理。 |
| `RUN_CONTROL=adopted`，附 `RUN_ADOPTED:` | 已由新主 agent 接手；停止派发、`send`、`wait`、`collect`、清理，告知用户后停下，见 shared/herdr-takeover-run.md「接手运行」。 |
| `STALL` | 同轮过久（默认 45 分钟），附屏幕末尾。耗时测试/构建/实验就告诉用户在等什么后再 `wait`；原地打转则 `hc interrupt <NAME>`，再 `send` 要它停下写已有结果；仍无进展按 `other`。 |

herdr 将 Codex、Claude 子 agent 的出错/等人/退出通知以 `<hc>…</hc>` 送入对话；agy 只靠 `wait`/`collect`（启动短暂“等人（auth）”持续 30 秒以上才算）。收到通知运行 `python3 $HD collect --run $RD` 并处理；后台 `wait` 之后不会重复报同状态。

## 返工与追问

写提示文件后运行：

```bash
python3 $HD send --run $RD --call <调用名> --prompt <提示文件>
```

随后照常 `wait`，上一轮回报改名 `report.r<k>.json` 保留。正常结束或自动关闭（`STATE=finished`/`gone`）、未中断且未整理时，脚本先恢复原会话，输出 `REOPENED=<调用名>`、记 `reopen` 事件，再投递提示，保留上下文。

恢复失败返回 `FAILURE=NOT_LIVE`，按提示用新 `run`、带原卡 `--card` 并补上下文；`lost` 见 shared/herdr-failures.md「中断后恢复」，已整理返回 `FAILURE=TIDIED`。运行暂停、终止的拒绝见「等待与回报」的 `RUN_CONTROL=`，Topic 删除中的拒绝见 shared/herdr.md「准备时绑定」；`FAILURE=LIMIT_*` 见 shared/herdr-tidy.md「dev 派发上限」。

## 子 agent 移交

调用做不下去时，将进度交给新会话，保留调用名、目录、回报路径：

```bash
python3 $HD handover --run $RD --call <调用名> [--to codex|claude|agy] [--why context_limit|quota|manual] [--note "<给接手者的一句话>"]
```

1. 脚本先 `freeze`：可回应时等进度说明最多 180 秒，再打断、保存屏幕，将 worktree 快照到 `refs/cc-dispatch/<运行目录名>/<调用名>/r<k>`（不动 HEAD 和工作区），关终端，写 `$RD/agents/<调用名>/handoff/r<k>/`（`handoff.md` 给 agent，`handoff.json` 给脚本）。
2. 同目录以 `--to`（默认 `codex`）开新会话为第 k+1 轮，先读交接包；旧回报改名 `report.r<k>.json`。输出 `AGENT=`、`ROUND=`、`HANDOFF=`、`FIRST_MESSAGE=`，`FAILURE=none` 才算接上，再照常 `wait`。

`--to claude` 为 `ISOLATION=weak`，没有 Codex 沙箱，只靠任务规则约束，验收检查越界。只保存暂不转交，用 `freeze --run $RD --call <调用名>`，之后 `handover` 复用交接包。用户从面板移交时脚本会通知，照常 `wait`，不再对同调用 `send` 或 `handover`。

## 其他子命令

- `pause`/`resume`/`stop --run $RD` 由用户在面板确认执行，主 agent 不自行运行；「等待与回报」的终止后恢复除外。
- `status --run $RD` 列状态和卡片归属；`diagnose --run $RD --call <调用名>` 重判失败类别并显示屏幕。
- `cleanup --run $RD [--call <调用名>]` 仅关闭移除子终端，会话、worktree、分支、临时文件、回报保留。验收通过或结论采信且未自动关终端就清理该调用，收尾对整次运行 `cleanup`；删除专用资源见 shared/herdr-tidy.md「整理已完成的子 agent」。
- 历史（派发、返工、重试、交回、卡住）由脚本写 `$RD/agents/<调用名>/events.jsonl`，供面板、复盘用，主 agent 无需读写。
