# herdr 的其他主 agent

## 不是 Claude Code 时

文中工具按下表替换，流程与规则不变：

| 文中写法 | 替换做法 |
|---|---|
| Bash `run_in_background: true` 启动 `wait` | 前台 `python3 $HD wait --run $RD --timeout 600`，工具超时给 11 分钟以上；支持持续读输出时按工具方式等结束。`WAIT=timeout` 就再跑，其余照常处理；前台收不到 `<hc>…</hc>` 通知时，`wait` 会报同样状态。 |
| AskUserQuestion | **先按 shared/herdr.md「待决项」执行 `python3 $HD ask --run $RD --add <文件>` 写入面板**，再在对话里列编号选项、每项一句后果，说明“回复编号即可”后停下等回复；`multiSelect` 请用户回复多个编号。收到回复后立即 `ask --resolve` 同步面板。 |
| Skill 工具 | 读取同套安装目录的 `cc-herdr-dispatch-<名>/SKILL.md`（如 `~/.codex/skills/`、`~/.claude/skills/`、`~/.gemini/config/skills/`），按原参数执行，做完回调用方流程。 |
| “Claude 子 agent 代替 Codex”（降级） | 无同类子 agent 可用时自行做该部分，回报写“由主 agent 代做”。 |
| `! <命令>` | 请用户在 herdr 的另一个终端执行。 |
| `$CLAUDE_CODE_SESSION_ID`、后台任务、用量 hook | 缺少则跳过。面板自动读 Codex 日志中 `exec_command` 返回 session ID 后仍在后台运行的进程，无需额外操作。脚本记录本程序会话 id（Codex 为 `$CODEX_THREAD_ID`，Antigravity 为 `$ANTIGRAVITY_CONVERSATION_ID`）供接手时续会话；额度提醒仍由 `wait`/`collect` 输出。 |

**权限前提**：主 agent 要能运行 `hc` 连接本地 socket、在仓库旁建 `.cc-dispatch-wt/` worktree、写 `/tmp/cc-dispatch/`。Codex 的沙箱会阻挡这些，启动用 `codex --sandbox danger-full-access`，或 `/permissions` 选 Full Access；Antigravity（`agy`）用 `agy --dangerously-skip-permissions` 并信任仓库。做不到时告知用户，到此为止。
