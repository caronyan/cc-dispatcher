## 接手 Topic

面板在新标签页唤起负责人，首条消息为 `/cc-herdr-dispatch-topic --topic <id> --repo <repo>`；非 Claude 程序收到 `按 cc-herdr-dispatch-topic skill 执行，参数：--topic <id> --repo <repo>`。标签页使用 Topic 所在空间、仓库、面板登记的负责人程序；按 cc-herdr-dispatch-topic 的 SKILL.md 进入，只做协调。

收到 Topic 批次提示时，加载 cc-herdr-dispatch-topic，在自己的 herdr 终端运行 `python3 $HD takeover --batch <批次目录>`。批次的用户同意与范围规则见 shared/herdr-takeover-run.md「批次接手」，原负责人处理及 `OLD_MAIN` 见 shared/herdr-takeover-run.md「原主 agent 的处理」。暂停中的 Topic 换负责人后仍暂停。

无批次提示时运行：

```bash
python3 $HD topic takeover --topic <id> [--repo "$ROOT"]
```

存在有效 `release`（`release.by` 与当前负责人一致）且未传 `--force` 时，等价于 `takeover --batch <release.batch>`，输出批次结果并保留 `TAKEOVER=adopted`。负责人不在时直接认领，`owner_changes.why=summon`；接手不涉及 Task。控制未完成运行的终端被 `TASK_AGENT` 拒绝。

负责人状态按记录中的确切终端和程序判断：终端不存在、退出、退回 shell、换成其他程序为 `absent`；`idle`、`done` 为 `idle`，`working`、`blocked`、`error` 为 `busy`，其余为 `online`。

单 Topic 成功输出 `TAKEOVER=adopted`，本终端已是负责人则为 `TAKEOVER=self`。`READ=` 依次列出存在的 `owner_notes.file`、`imported.file`、`summary.md`、`decisions.md`；`PENDING_REQUESTS=` 为待投递请求数，`UNACKED_MESSAGES=` 为未确认消息与答案数。整理稿缺失或仍为 `requested`（`NOTES_PENDING=`）时，用现有 Topic 记录、Task 结论和产物补齐。读完记录后见 shared/herdr-takeover-run.md「复述与确认」；Topic 的具体复述、确认点和离开按 cc-herdr-dispatch-topic。缺代码或制品向用户要，先用已有讨论和结论进入工作区。

| FAILURE | 处理 |
|---|---|
| `NOT_IN_HERDR` | 在新负责人 herdr 终端运行，确保 `HC_TERMINAL_ID` 有值。 |
| `TASK_AGENT` | 从面板唤起负责人，做 Task 的终端不能兼任。 |
| `OWNER_LIVE` | 没有同意交出记录时，告诉 caron 原负责人可能还在，请他用面板负责人菜单“交接给新负责人”；仅在用户明确同意直接接手后，才给原 `topic takeover` 命令加 `--force`。 |
| `TOPIC_ARCHIVED` | 请用户先取消归档。 |
| `TOPIC_STOPPING` | 等终止结束再接手。 |
| `TOPIC_DELETING` | 告知正在删除。 |
| `TOPIC_NOT_FOUND` | 用 `topic list` 核对仓库和 Topic id。 |

**被面板续上的 session**：误关负责人或 Task 对话后，面板“唤回原负责人”“唤回原 session”用 `topic reopen` 在新终端续原 session，首条消息说明终端已换。负责人按提示运行 `topic takeover`；Task 主 agent 按提示 `takeover --run $RD` 接回未完成运行，读说明后继续；已结束 Task 只等用户指示。

**交接前可选的讨论整理**：原负责人空闲时，面板可选“先请它把讨论整理成一份说明”或“不等了，直接交接”；整理稿不是生成批次或接手的前提。用户或面板可运行：

```bash
python3 $HD topic notes --topic <id> --request [--repo "$ROOT"]
```

用户身份为无 `HC_TERMINAL_ID` 或显式 `--as-user`；agent 自行 `--request` 返回 `FAILURE=NOT_OWNER`，把需求交给用户或面板。负责人空闲、输入框可投递且无未完成 Task 时，输出 `NOTES=<file>`、`STATE=requested`，记录 `owner_notes`，直接向原负责人送整理指令。整理稿放 Topic 的 `notes/` 下，包含背景约束、当前完整方案、每轮决定、否决做法、未定问题和各 Task 要点；不写终端、空间编号或密钥。

收到指令的负责人写入 `NOTES` 路径后，在当前负责人终端运行：

```bash
python3 $HD topic notes --topic <id> --ready [--repo "$ROOT"]
```

文件存在且非空时输出 `NOTES=<file>`、`STATE=ready`。失败处理：

| 输出 | 处理 |
|---|---|
| `FAILURE=NOTES_MISSING` | 补齐非空文件再确认。 |
| `FAILURE=NOTES_NOT_REQUESTED` | 核对 `requested` 整理请求。 |
| `FAILURE=NOT_OWNER` | 由当前负责人确认。 |
| `FAILURE=NOTES_UNAVAILABLE` | `--request` 条件不满足；`REASON=offline|busy|draft|agent|tasks` 分别表示负责人不在、忙、输入框有草稿、程序不符、有未完成 Task，用户仍可在面板直接交接。 |

Topic 不存在、归档、终止中、删除中按本节首张 `FAILURE` 表处理。换负责人后清除 `owner_notes`、`release`，仍按本次输出的 `READ` 读取说明。
