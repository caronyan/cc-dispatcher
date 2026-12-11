## 接手运行

收到交接提示，或用户在新会话要求接着之前运行、续上中断卡片时接手；前后主 agent 的程序不限，只需能加载这套 skill。面板读取运行目录和 Topic 记录，无需另行同步。

### 批次接手

加载提示中各运行所用 skill；只有 Topic 的批次加载 cc-herdr-dispatch-topic，Topic 专用步骤见 shared/herdr-takeover-topic.md「接手 Topic」。运行：

```bash
python3 $HD takeover --batch <批次目录>
```

批次已记录用户同意，原 agent 在线或状态无法确认都不阻挡，无需 `--force`。运行接手不改 Topic 负责人；Topic 批次只交接 Topic。按实际输出核对范围，职责拒绝 `OWNER_COORDINATES`、`TASK_AGENT`、`TASK_BUSY` 见 shared/herdr.md「Topic 与 Task」。

| 输出 | 处理 |
|---|---|
| `RUN_ADOPTED=<目录名>\t<task或->\t<来源>` | 来源为 `handoff`、`panel`、`self`，已接手或本来归本终端；`LIVE=` 为仍跑的子 agent，`RECOVERED=`/`FRESH=`/`FAILED=` 为中断调用恢复结果。 |
| `TOPIC_ADOPTED=<id>` | 已换负责人，纳入接手范围。 |
| `SKIPPED_RUN=<目录名>\t<控制者>` | 已由第三方控制，向用户说明，不视为已接手。 |
| `TOPIC_SKIPPED=<topic>\tstale` | 负责人或 `release` 已变，核对记录，不视为已接手。 |
| `TAKEOVER=self` | 批次已由本终端接手，仍读本次 `READ=` 清单，不重复派发或处理。 |
| `FAILURE=BATCH_CLOSED`、`STATE=` | 批次已取消或被其他终端接手，告知用户、核对最新提示，停止接手旧批次。 |

读每个 `READ=` 文件：批次 `notes.md`（如有）、各运行包 `handoff.md`、各 Topic 的 `owner_notes.file`（如有）、`imported.file`（如有）、`summary.md`、`decisions.md`。原 agent 入口有总说明；面板入口可能无原 agent 材料，有则读，无则从运行的 `state.json`、`log.md`、`agents/` 回报、worktree、git 现状，以及 Topic 摘要、决定、Task 结论、待决项、未确认消息自行整理，核实已接手与跳过的范围和进度。

对每个已接手 Topic 运行 `python3 $HD topic peers --topic <id> [--repo "$ROOT"]`，对每个已接手运行执行 `python3 $HD ask --list --run $RD`。`PENDING_REQUESTS=<n>`、`UNACKED_MESSAGES=<n>` 是各 Topic 合计的待投递请求、未确认消息与答案数，纳入接手说明。随后见 shared/herdr-takeover-run.md「复述与确认」。

### 原主 agent 的处理

有效 `release`、批次、`adopt`、接手 `handoff` 状态，以及用户明确同意后的 `--force` 都有同意记录：接手成功后，仅在原主 agent 已交出全部工作且不会连带结束活子 agent 时尝试 `hc kill`。仅因原负责人或主 agent 已不在而接手，不结束任何终端。

`OLD_MAIN=<终端>\t<状态>\t<说明>` 的状态：

| 状态 | 含义 |
|---|---|
| `stopped` | 程序已被 `hc kill` 结束，不再收子 agent 通知；保留终端供翻看，不 `rm`。 |
| `waiting` | 已提醒忽略交出工作的通知、不改代码、合并、清理，结束当前回答后停下；等 `die_with_parent=true` 的活子 agent 结束再停原主 agent。 |
| `kept` | 原终端在当前仓库仍控制未完成运行、负责未归档 Topic，或有带 `cc.dir` 且指向接手范围外的活子 agent（可能在别的仓库）；只提醒、保留程序。 |
| `notified` | 无法确认可安全结束或 `hc kill` 未成功，已尝试提醒，结果见说明。 |

原终端为 shell、已退出、或就是接手者自己时，不结束、不提醒、不输出 `stopped`。停止、提醒、消息唤醒在释放批次、Topic、运行锁后执行。旧版子 agent 的待停止记录在 `$ROOT/.cc-dispatch/handoffs/stops.json`；接手者每次 `wait`、`collect`、再次 `takeover` 都复查。子 agent 全结束或消失且原终端仍已交出全部时，结束原主 agent 并删记录；原终端程序 `argv` 已变或退出时只删记录。

### 接手单个运行

1. 用户给目录或单运行提示时直接采用；已有单运行交接包，可按包内命令 `python3 $HD adopt --run $RD --from <交接包>` 接手。未给目录时运行：

   ```bash
   python3 $HD runs
   ```

   当前仓库未完成、未归档的运行按新到旧列出：`RUN=`（目录）、`skill=`、`state=`、`main=live|gone|none(<程序>)`、子 agent 数 `live=`、`lost=`、`cards=`（已合并/目标）、`open=`（未完成原因）、`parent=`（上层运行）。`RUNS=0` 时告知无未完成运行，要看已结束加 `--all`，到此为止。一个运行先向用户确认，多个列给用户选（Claude Code 用 AskUserQuestion）。有 `parent=` 时先接手上层，由上层按其流程处理下层。
2. 运行：

   ```bash
   python3 $HD takeover --run $RD
   ```

   正在交接则 `adopt` 交接包；原主 agent 不在则按 `recover` 重开中断子 agent（运行随之暂停），整理交接包后 `adopt`。按输出处理：

   | 输出 | 处理 |
   |---|---|
   | `TAKEOVER=adopted` | 已成为主 agent，原主 agent 后续操作被拒；读 `READ=` 的 `handoff.md`，包括交接说明、各子 agent 状态、`state.json`、仓库状态，包内 adopt 已执行。`RECOVERED=`/`FRESH=`/`FAILED=` 同 `recover`。`RESUME_MAIN=` 是续原主 agent 会话的命令；用户想续原会话时交给用户，在 herdr 新终端运行，再由该会话运行一次 `takeover`。 |
   | `TAKEOVER=self` | 本终端原本控制运行，无需接手，继续即可。 |
   | `MAIN_LIVE`、`TAKEOVER=refused MAIN=live`、`MAIN_UNKNOWN` | 请用户向原 agent 说“准备交接”或用面板 Task 菜单“交接给新的 agent”取得批次，再 `takeover --batch`；无批次时，仅用户明确同意直接接手才给原单运行命令加 `--force`。 |
   | `RUN_STOPPING` | 等终止结束。 |
   | `OWNER_COORDINATES`、`TASK_BUSY` | 见 shared/herdr.md「Topic 与 Task」，把独立工作派到新标签页。 |

   原主 agent 的停止与提醒见 shared/herdr-takeover-run.md「原主 agent 的处理」。
3. 读 `state.json`、`log.md`（如有）、`handoff.md`，运行一次 `python3 $HD collect --run $RD`，用 `ask --list --run $RD` 查待决项，然后见 shared/herdr-takeover-run.md「复述与确认」。

### 复述与确认

接手材料核对完后，向用户复述需求、实际接手与跳过的 Topic/Task/运行、各自进度、卡片和仍跑或已重开的子 agent、已定决定、待用户决定事项、拟定下一步。用户确认之前不派发、不 `send`、不合并、不清理。确认后按下节继续运行；已完成 Task 先读结论，由用户决定后续。Topic 协调的具体确认点与离开按 cc-herdr-dispatch-topic。

### 继续

用户确认后，每个运行先 `python3 $HD collect --run $RD`；`RUN_CONTROL=paused` 时 `python3 $HD resume --run $RD`；`stopped` 按用户决定继续或收尾，继续也先 `resume`。随后正常 `wait`，按所加载 skill 的续跑流程工作；如 dev 依 `state.json` 跳过已合并卡、验收 `accepting`、派 `pending`。

新启动子 agent（含 handover、重试、恢复重开）均带 `hc run --outlive-parent`，原主 agent 结束仍可工作。herdr 父级启动时已定，接手者靠 `wait`/`collect` 获知状态；原主 agent 结束后不再收通知，因 `waiting`、`kept` 暂留时已收到不处理这些通知的提醒。
