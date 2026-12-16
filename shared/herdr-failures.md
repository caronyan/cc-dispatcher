# herdr 调用失败与恢复

## 调用失败

| FAILURE / 状态 | 动作 |
|---|---|
| `QUEUED` | 按 shared/herdr-dispatch.md「全局上限」等 `WAIT=slot` 重派，不改调用名、不开新运行绕过。 |
| `LIMIT_REWORK`、`LIMIT_ESCALATE`、`LIMIT_CHECKS`、`LIMIT_PARALLEL` | 按 shared/herdr-tidy.md「dev 派发上限」读取 `ASK=`、说明并等答复。 |
| `DATA_OUTDATED`、`MIGRATION_INTERRUPTED`、`DATA_FORMAT_NEWER`、`DATA_FORMAT_BAD`、`REPO_BUSY` | 暂停被拒绝的操作，告诉用户“数据需要升级”及具体原因，按「数据版本与迁移」处理；保留运行，完成后重试原命令并重新启动 `wait`。 |
| `capacity`、`rate_limit` | 服务繁忙、断连或限流。`wait`/`collect` 已按 30、60、120、300 秒自动续做，每轮最多 4 次；`RETRYING=` 中调用计入 `WORKING`。报给主 agent 时已耗尽重试（附 `RETRIED=`），按 `quota` 询问，但说明是繁忙/限流而非额度耗尽。`probe` 报此类时等 60 秒再探测一次。 |
| 断网，`NET=down` | `wait`/`collect` 将停止的调用（除 auth、quota、refused、context_limit）标为 `RETRYING=<调用>(network)`、面板显示 waiting for network，不报失败、不计重试；恢复网络自动续做。照常 `wait`，不 `send`、不重派；告知用户断网和自动恢复，主 agent 也暂停联网工作。 |
| `auth` | 停下，请用户 `! codex login`；登录后 `probe` 确认，再 `send` 续原调用。正常关闭的终端会恢复原会话，失败按 `NOT_LIVE` 提示，见 shared/herdr-dispatch.md「返工与追问」。 |
| `context_limit` | 子会话上下文满，账号仍有额度；原会话不能续、不自动重试。用 `python3 $HD handover --run $RD --call <调用名> --to codex` 开新会话接进度，再 `wait`；不向原会话 `send`。移交细节见 shared/herdr-dispatch.md「子 agent 移交」。 |
| `quota` | 账号额度耗尽。未自动移交时，用 AskUserQuestion 让用户选“等额度恢复 / 移交给 Claude Code（`handover --to claude --why quota`）/ 按降级规则处理”。降级则写 `state.json.codex=unavailable`，不再派新调用，按 SKILL.md 兜底；能用 magpie-quota 查到 Codex 重置时间则告知用户。自动替补见 shared/herdr-dispatch.md「派发」。 |
| `model_unavailable` | 账号不能用指定模型；角色有另一 agent 替补时脚本已自动移交（`FALLBACK=`），见 shared/herdr-dispatch.md「派发」。其余情况告知不可用的模型，问换模型还是 `handover --to <agent>`。 |
| `agent_unavailable` | 仅替补为 `ask` 的 `run`，未派出；从 `AGENT_UNAVAILABLE:` 读原因（agy 未安装、`agy models` 无指定模型或 Gemini 额度用完），告诉用户并问换哪个 agent，带 `--agent` 重派。 |
| `role_skipped` | 仅替补为 `skip` 的旁路角色，未派出；原因同上，按 SKILL.md 跳过并告知用户。 |
| `refused` | 内容策略拒绝。改写易被当作攻击的提示，`cleanup` 原调用、`run` 新调用；同处再拒绝按 `other` 连续失败处理。 |
| `blocked` | 屏幕末尾有确认提示；属子 agent 自行决定的，用 `hc keys <NAME> enter` 或 `send` 答复；需用户决定则问用户。 |
| `exited` | 程序退出。有合格回报照常采信，否则看屏幕末尾按原因分类，不明则 `other`。 |
| `lost` | 终端丢失且无合格回报、非主 agent 的 `cleanup`/`stop`，常见于重启或误关。面板标“已中断”，不自动处理；告诉用户哪些调用中断，获准后 `python3 $HD recover --run $RD`，按「中断后恢复」继续。新会话接手别人运行则按 shared/herdr-takeover-run.md「接手运行」用 `takeover` 一并恢复。 |
| `other` | 先看屏幕末尾；环境问题（依赖、路径、权限）修好再 `send`。同处连续两次按 SKILL.md 处理。 |

## 数据版本与迁移

遇到数据版本或迁移失败，保留运行、调用、目录与备份，读输出中的 `REPO=`、`FORMAT=`、`LATEST=` 和阻断原因。告诉用户“数据需要升级”，从面板提示唤起运维，或在当前终端使用 cc-herdr-dispatch-ops；按原仓库范围运行 `check --json`、`migrate plan --json`，展示迁移或恢复清单，确认后执行。不手改 `format.json`，不另建运行绕过版本检查。

| FAILURE | 处理 |
|---|---|
| `DATA_OUTDATED` | 数据版本落后；预览并确认迁移，执行对应的 `migrate run --plan <PLAN>`。 |
| `MIGRATION_INTERRUPTED` | 迁移未收尾；通过 `migrate plan` 查看恢复动作，确认后用 `migrate run` 恢复；有阻断时保留 `.cc-dispatch.migrating`、`.cc-dispatch.old` 与备份并说明原因。 |
| `DATA_FORMAT_NEWER` | 数据版本高于本机工具；先更新工具并重新安装，再体检；保留高版本数据。面板此状态不可点击迁移。 |
| `DATA_FORMAT_BAD` | 版本文件无法解析；保留损坏文件和备份，报告路径，交 ops 检查恢复方案，解决阻断后再迁移。 |
| `REPO_BUSY` | 仓库锁或文件正在使用，或无法检查打开文件；说明输出的占用对象或缺失工具，待释放或修复后重新预览。 |

处理后用 `check --json` 确认仓库为 `CURRENT`，按原参数重试失败命令，并重新启动该运行的 `python3 $HD wait --run $RD`。版本失败不代表运行放弃，原 Task 继续推进。

## 中断后恢复

```bash
python3 $HD recover --run $RD [--call <调用名>] [--fresh]
```

- 对 `lost` 调用，找到原 Codex 线程/Claude Code 会话则在新终端续上；找不到或传 `--fresh` 则新会话读原任务卡和现有工作目录、回报进度。输出 `RECOVERED=`（原会话）、`FRESH=`（新会话）、`FAILED=`。
- Topic 暂停、终止中、删除中时以对应 `FAILURE=` 拒绝；`takeover` 将中断调用记为 `FAILED=`，先由用户继续 Topic。
- 恢复后运行暂停，调用均挂起，不自行开工。先 `collect` 看状态、向用户说明，获准后 `python3 $HD resume --run $RD`，再照常 `wait`。
- 派发方终端也丢失时，新会话直接按 shared/herdr-takeover-run.md「接手运行」用 `takeover`，无需先 `recover`。直接 `recover` 会输出 `MAIN=gone`，脚本按 shared/herdr-handoff.md「主 agent 交接」以 `--why recover` 写交接包，给 `RESUME_MAIN=` 和下一任提示；交给用户。接手者 `adopt` 后仍暂停，按上一项先 `collect`、确认、`resume`。

续跑先读 `state.json` 和 `python3 $HD status --run $RD`；`codex` 为 `unavailable` 时先 `probe`，返回 `none` 改回 `available`。
