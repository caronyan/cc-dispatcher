---
name: cc-herdr-dispatch-gig
description: "herdr 内的临时任务。在当前对话里直接委派一个子 agent（codex/claude/agy）做一件事，由本对话审核结果，代码改动应用到用户工作区、不提交。只在 herdr 终端里（HC_TERMINAL_ID 有值），用户要临时派一个子 agent 做事或点名用 cc-herdr-dispatch-gig 时使用"
---

**开始前先读 [shared/herdr.md](../../shared/herdr.md)「herdr 派发通用约定」和 [shared/herdr-dispatch.md](../../shared/herdr-dispatch.md)「等待与回报」**。

你在发起对话中主持这次 gig，直接派一次、亲自审核。跳过 Task 的探测、绑定、拆卡和中途确认，不调用 test 或 review 流程。主、子 agent 都不运行 `magpie <agent> <词>` 这类会改写 agent 设置的命令。

`$SKILL_DIR` 是本文件所在目录，`$HD` 是 `"$SKILL_DIR/../../shared/scripts/hd_dispatch.py"`，命令里展开为绝对路径。以下变量只用于本次 gig。

## 输入

把用户当前工作区的仓库根目录记为 `$TARGET`，用中文短标题概括工作，记为 `$TITLE`。只读用 `read`，需要改代码用 `write`，记为 `$MODE`。

## 1. 确定归属并启动

用户指定了 Topic 就追加 `--topic <id>`，否则由脚本按当前终端匹配。

```bash
python3 $HD gig start --title "$TITLE" --mode "$MODE" --dir "$TARGET"
```

- `FAILURE=NO_TOPIC` 时运行 `python3 $HD topic list --repo "$TARGET"`，有 `CANDIDATES=` 时标出候选项。在对话里让用户选 Topic，选定后给原命令加 `--topic <id>` 重试。没有可选项时告诉用户需要先有 Topic。
- 其他失败停下，告诉用户失败码和原因。

收到 `FAILURE=none` 后把 `RUN` 记为 `$RD`，记下 `TOPIC`、`GIG`、`MODE`、`AGENT`、`WORKTREE` 和 `SNAP`。写代码时核对 `WORKTREE` 是独立目录且 `SNAP` 有快照值。

## 2. 写提示并派发

在 `$RD/prompt.md` 写清目标、范围、验收方法和安全限制。只读时要求只查证并回报，写代码时只改指定 worktree、保留改动不提交。

`$AGENT` 优先用用户点名的本机子 agent，否则用 `gig start` 返回的 `AGENT`。直接传 `--agent`，省略 `--role`。仅对用户点名的模型或档位分别追加 `--model <模型>` 或 `--effort <档位>`，其余沿用派发表 `agents` 的默认值。

只读用 `--mode read --dir "$TARGET"`，写代码用 `--mode write --dir "$WORKTREE"`。按此设置 `$DIR`，调用名固定为 `w`。

```bash
python3 $HD run --run "$RD" --call w --agent "$AGENT" --mode "$MODE" --dir "$DIR" \
  --prompt "$RD/prompt.md" --schema "$SKILL_DIR/report.schema.json" --title "$TITLE"
```

`FAILURE=QUEUED` 时按 shared/herdr-dispatch.md「全局上限」等待空位并重派原命令。其他失败按 shared/herdr-failures.md「调用失败」处理。以 `FIRST_MESSAGE=sent` 且 `FAILURE=none` 为派出成功。

## 3. 等待并审核

运行 `python3 $HD wait --run "$RD"`，按 shared/herdr-dispatch.md「等待与回报」处理返回状态。收到 `REPORT_OK` 后读 `REPORT=` 指向的 JSON，核对 `status`、`summary`、`evidence` 和 `open_questions`。

只读时查证关键结论，检查仓库有无越界改动。仅写代码时执行以下命令，核对相对快照的全部改动，含新增文件。

```bash
git -C "$WORKTREE" status --short
git -C "$WORKTREE" add -A
git -C "$WORKTREE" diff --cached --stat "$SNAP"
git -C "$WORKTREE" diff --cached "$SNAP"
```

在对应目录跑必要的验证命令。有遗漏或越界时按 shared/herdr-dispatch.md「返工与追问」给 `w` 发 `send`，重新等待和审核。逐项核实验收结果，记下未解决的问题，只有审核通过的改动才进入应用步骤。

## 4. 应用代码改动

只读或没有改动时直接收尾。写代码时将审核过的暂存差异应用到用户工作区。

```bash
git -C "$WORKTREE" diff --cached --binary "$SNAP" | git -C "$TARGET" apply
```

应用失败立即停下，告诉用户冲突文件和原因，保留 `$WORKTREE` 等待处理，不执行 `gig finish`。成功后核对 `$TARGET` 中的改动与审核结果一致，保留用户原有改动，不提交。

## 5. 收尾并汇报

审核结束且没有待处理的改动时，用一句话记录实际结果。`gig finish` 会关闭子终端、备份回报并删除本次 worktree，写代码时先核对所有改动均已应用或明确放弃。

```bash
python3 $HD gig finish --run "$RD" --line "<一句结果>"
```

核对 `GIG` 与本次一致、`FINISHED=1` 且 `FAILURE=none`。用几句话告诉用户查到了什么或改了什么、验证结果和遗留问题。涉及代码时写明目标工作区、是否已应用，以及「未提交」。
