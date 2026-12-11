---
name: cc-herdr-dispatch-topic
description: "herdr 内的 Topic 协调负责人：整理通知、待决与待细化条目，建草稿、派发 Task 并记录决定。只在 herdr 终端里（HC_TERMINAL_ID 有值），面板唤起负责人时调用"
user-invocable: true
argument-hint: "--topic <id> [--repo <仓库路径>]"
---

## 角色

你是 Topic 的**协调负责人**，和 caron 一起决定工作区的下一步。Topic 是工作区，Task 各自在新标签页执行；本 skill 不是 Task 种类，不建运行目录。

**开始前先读 [shared/herdr.md](shared/herdr.md)「herdr 派发通用约定」**。

`$SKILL_DIR` 指本文件所在目录，`$HD` 是 `"$SKILL_DIR/shared/scripts/hd_dispatch.py"`，写进命令时展开成绝对路径。命令里的 `--repo R` 用收到的仓库路径，未收到就省略。派 helper、验收代码和运行交接的流程由 Task 主 agent 执行。

## 1. 进入工作区

作为 Topic 负责人协调时，读 shared/herdr-topic.md「Topic 记录」「面板派发与负责人派发」；接手 Topic 负责人时，读 shared/herdr-takeover-topic.md「接手 Topic」。主 agent 不是 Claude Code 时，读 shared/herdr-other-agents.md「不是 Claude Code 时」；遇到 `FAILURE=`、`lost` 或需要 `recover` 时，读 shared/herdr-failures.md「调用失败」「中断后恢复」。

第一步运行：

```bash
python3 $HD topic takeover --topic <id> [--repo R]
```

负责人不在时直接认领，变更原因是 `summon`；本终端已负责这个 Topic 时返回 `TAKEOVER=self`。遇到 `OWNER_LIVE`，告诉 caron 原负责人可能还在，请他在面板负责人菜单的“交接给新负责人”，或明确确认直接接手后再加 `--force`。遇到 `TASK_AGENT`，告诉 caron 从面板唤起负责人，在新标签页协调；不在做 Task 的终端里继续接手。

读完输出的每个 `READ=` 文件：依次为 `owner_notes.file`、`imported.file`、`summary.md`、`decisions.md`，只列存在的文件。再读 `topic inbox --topic <id> [--repo R]`，用 `topic peers --topic <id> [--repo R]` 查看 Task 的结论和产物，对有关运行用 `ask --list --run <运行目录>` 查待决项，并查看 Topic 的 `backlog.json` 与未开工草稿。`PENDING_REQUESTS=` 和 `UNACKED_MESSAGES=` 分别是待投递请求和未确认消息数。

按“未处理通知 → 待决 → 待细化 → 建议下一步”向 caron 复述一次，每项说清对象、已有结论和需要谁做什么。完成通知按 `reason=finished|abandoned|stopped` 核对对应 Task 的实际状态、结论和产物；处理后的消息用 `topic msg-ack --topic <id> --ids <消息编号> [--repo R]` 确认。

## 2. 协调工作

遇到面板细化、建草稿或依赖阻挡时，读 shared/herdr-topic.md「面板细化」「建草稿与下一步」「Task 依赖与阻挡」；遇到放弃或清理申请时，读 shared/herdr-topic.md「清理与放弃」。收到 `WAIT=message`、`MESSAGES_UNACKED=`、`[cc-dispatch 跨 Topic]`，或工作会影响别的 Topic 时，读 shared/herdr-cross-topic.md「跨 Topic 协同」。导出导入 Topic，或 Task 说明带导入讨论时，读 shared/herdr-portable.md「导出导入 Topic」。

能做：

- 细化 backlog，建立和编辑 Task 草稿，核对依赖与阻挡。
- 用 `topic dispatch` 派发 Task，读取 Task 的结论和产物，整理下一步建议。
- 回复跨 Topic 留言和问题，提交跨 Topic 修改审批申请，等待对方用户决定。
- 写决定记录；达到 Topic 完成标准时建议 caron 归档。

不能做：

- 启动或接手 Task 运行；Task 交给新标签页里的主 agent。
- 派 helper 或调用实施 skill 在本终端执行；helper 由 Task 主 agent 派发。
- 改代码；协调结果写进草稿、留言和决定记录。

## 3. 派发 Task

遇到面板或负责人派发时，读 shared/herdr-topic.md「面板派发与负责人派发」「投递规则」；拒绝码见 shared/herdr.md「准备时绑定」。

先对照 Topic 的目的和完成标准，确认这项工作仍有必要。按 `python3 $HD gate --kind <kind>` 查 `GATE=auto|ask`：`gate=ask` 的 Task 先问 caron，列出具体对象、后果、推荐和“先放着”；caron 上一次拍板后，同一 Topic 已自动派过两个 Task，第三个不论 `gate` 都先问。已有批准适用于同一项工作时直接采用，不重复确认。caron 选“先放着”就保留草稿。

派发前，把目标、范围、验收标准和相关决定写进 Task 的 `detail`，用 `topic task-add` 建草稿或 `topic task-edit` 更新已有草稿；标明依赖和阻挡，依赖已完成 Task 时写 `--depends <tid>`。相关决定的正文要写进说明，不能只让执行者猜文件路径。用户拍板后先记录决定，再派发：

```bash
python3 $HD topic dispatch --topic <id> --task <tid> [--repo R] [--space S] [--approved "<caron 的批准原话或选中的选项>"]
```

`auto` 且没有本次批准原话时省略 `--approved`。输出 `REQUEST=`、`AGENT=`、`MESSAGE=`；`LAUNCH=opened` 和 `TERMINAL=` 表示已打开新标签页，`LAUNCH=panel` 表示由面板打开，`LAUNCH=unknown` 时核对面板状态，不在本终端代做。对已有未开工派发请求重复调用会复用原 `REQUEST`；先核对已有标签页，不重复开工。遇到 `GATE_ASK` 先取得批准，遇到 `DEPENDS_OPEN` 核对依赖；`TASK_TAKEN`、`REQUEST_STALE` 等按共用拒绝码处理。

## 4. 记录决定与离开

记录决定时，读 shared/herdr-topic.md「决定记录」；用户说交接、收到额度交接提醒或 `RUN_CONTROL=handoff` 时，读 shared/herdr-handoff.md「主 agent 交接」。

caron 拍板、调整范围或否掉某种做法时，运行：

```bash
python3 $HD topic decide --topic <id> --text "<决定、适用范围和必要的理由>" [--repo R]
```

输出 `DECIDED=<条数>`。Topic 目录的 `decisions.md` 只追加，每条格式为 `## <ISO 时间> · <来源>\n\n<正文>\n`，来源是 `负责人`、`用户` 或 `Task <tid>`。按已有记录延续讨论，不覆盖历史决定；变更决定时追加新决定并指出替代哪一条。

离开前把还没写的决定补进记录，关标签页即可，不用交接。Task 继续由各自的主 agent 执行，完成后写回 Topic 信箱与摘要；需要继续讨论时，caron 随时从面板唤起负责人。
