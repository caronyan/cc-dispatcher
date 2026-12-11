## 主 agent 交接

用户要求“准备交接”“交接给别的 agent”，或同意额度交接时，一次交出本终端在当前仓库控制的全部未完成运行及负责的 Topic。接手者可为任何能加载这套 skill 的 agent，由用户在新终端启动；正在跑的子 agent 继续工作。

三个入口均在 `$ROOT/.cc-dispatch/handoffs/<id>/` 生成批次，统一由 `python3 $HD takeover --batch <批次目录>` 接手：

| 入口 | 范围与材料 |
|---|---|
| 对原 agent 说“准备交接” | 写总说明，一次 `handoff --all --notes <总说明文件>` 交出本终端全部；只有 Topic 也可交接。 |
| 面板负责人菜单“交接给新负责人” | 面板以用户身份运行 `release --topic <id>`，只交出 Topic，各 Task 仍由各自主 agent 控制。 |
| 面板 Task 菜单“交接给新的 agent” | 面板以用户身份运行 `release --run $RD`，交出该运行及 Task，不更换 Topic 负责人。 |

面板记录用户同意即可生成批次，无需联系、等待原 agent 或要求它先写材料。接手材料整理及确认见 shared/herdr-takeover-run.md「批次接手」「复述与确认」；只有 Topic 的批次见 shared/herdr-takeover-topic.md「接手 Topic」。

**额度提醒**：账号额度由 magpie 读取 5 小时、7 天等窗口，读不到则用 agent 自报额度。窗口超过阈值时，`wait`/`collect` 输出 `CC_HANDOFF=usage USAGE=<agent>:<窗口>:<百分比>`，Claude Code 也会在工具调用后提示。先问用户是否交接（Claude Code 用 AskUserQuestion，其他 agent 在对话中问），停下等回答；询问前不开始交接、不开始新派发。同意才按下列步骤并带 `--why usage`，不同意则继续；同一窗口重置前不再提示。

**交接步骤**：

1. 停止新的主 agent 工作：不派发、不 `send`、不合并、不清理，不打断子 agent；手上正在写的内容（如 `state.json`）先写完。
2. 写非空总说明，覆盖本终端各 Topic、Task、运行；有当前运行可放 `$RD/handoff-notes.md`，只有 Topic 也要写。包含用户原始及补充要求、完成事项与决定及理由、进行中的调用及返回后处理、下一步、用户偏好、踩坑和不再尝试的做法。按接手者不知对话背景来写，只写事实与决定，不复制大段日志。
3. 一次运行：

   ```bash
   python3 $HD handoff --all --notes <总说明文件> [--why manual|usage] [--repo "$ROOT"]
   ```

   枚举本终端控制的未完成运行，含跨 Topic、子运行、暂停、停止、已在交接中的运行，排除完成与归档运行；并记录本终端负责的未归档、未删除 Topic。各运行进入 `handoff`，在自己的 `handoff/<序号>/` 留包，优先用已有运行专属 `handoff-notes.md`，否则用总说明。Topic 写 `release`；批次保留总说明副本 `notes.md` 和统一 `prompt.md`。

   输出 `BATCH=<目录>`、每个成功项的 `RUN=`/`TOPIC=`、`PROMPT=<prompt.md>`。`NOTES_MISSING` 补说明；`RUN_STOPPING`、`TOPIC_STOPPING`、`TOPIC_DELETING` 先处理状态，整体预检失败不改动。`NOTHING_TO_HAND_OFF` 表示无可交出范围。中途 `FAILED_RUN=<目录名>\t<原因>` 时批次保留成功项，向用户说明失败项，以实际批次范围为准。
4. 将 `----- prompt for the next main agent -----` 与 `----- end -----` 之间提示词原样贴给用户，说明在 herdr 新开终端、启动接手 agent 并发送提示。面板“复制提示”在 `control.batch` 存在时复制批次提示，否则复制该运行原提示。
5. 停下并停止操作已交出的运行和 Topic；后台 `wait` 的 `RUN_CONTROL=handoff` 可忽略。

用户取消交接时，由原 agent 运行：

```bash
python3 $HD handoff --cancel --batch <批次目录>
```

可撤销的运行回交接前状态，Topic 清除本批次 `release`，输出 `HANDOFF=cancelled`、`RUNS=<n>`、`TOPICS=<n>`。`ADOPTED_ALREADY=` 所列运行已归别人，不改动；`NOT_OWNER` 核对发起终端，`BATCH_CLOSED` 按 `STATE=` 说明批次关闭。

接手后原 agent 操作运行被 `RUN_CONTROL=adopted` 拒绝，写已换负责人的 Topic 被 `NOT_OWNER` 拒绝；面板交接后原 agent 恢复响应也一样。接手流程见 shared/herdr-takeover-run.md「接手运行」。
