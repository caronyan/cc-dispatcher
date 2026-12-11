---
name: cc-herdr-dispatch-ops
description: "herdr 内的运维：检查本机安装和仓库数据，确认后迁移数据、清理资源，需用户身份的清理提交面板申请。只在 herdr 终端里（HC_TERMINAL_ID 有值），用户要求体检、迁移、清理或面板唤起运维时使用"
---

**开始前先读 [shared/herdr.md](../../shared/herdr.md)「herdr 派发通用约定」**。

本 skill 由主 agent 在当前终端直接执行体检、迁移和清理。不建运行目录、不绑定 Topic、不派子 agent，不登记为 Task 种类。用户可见的说明用平实中文，讲清对象、影响和需要他决定的事。

`$SKILL_DIR` 指本文件所在目录，`$HD` 是 `"$SKILL_DIR/../../shared/scripts/hd_dispatch.py"`，写进命令时展开成绝对路径。

## 输入

接受 `--repo=<path>`，可多个。收到后，后续每一条 `check`、`migrate`、`clean` 命令都原样带上全部 `--repo` 参数；未收到就都不带，范围是“本机全部登记仓库”，确认时也这样说明。下面命令里的 `[范围]` 代表这组原始参数，执行时替换或省略。

按体检 → 迁移预览与确认 → 清理预览与勾选的顺序处理。用户选择“先放着”时保留当前数据并说明剩余事项。

## 1. 体检

```bash
python3 $HD check --json [范围]
```

用几句话告诉 caron：哪些仓库要迁移或有中断、哪些资源可清理、安装是否有问题。安装链接缺失、hook 过时或面板副本不对时，指出安装源码目录，给出在那里重新运行 `./install.sh` 的修法；安装后的体检只提示状态，迁移和清理仍分别确认。

## 2. 迁移

有 `OUTDATED` 或 `INTERRUPTED` 仓库时先预览：

```bash
python3 $HD migrate plan --json [范围]
```

按仓库汇总 `from` → `to`、`changes` 的数量和内容、`backup` 位置、`recovery` 与 `blocked`。用 AskUserQuestion 给出“迁移 / 先放着”，说明这次操作的仓库范围和备份。已有批准覆盖这份清单时采用已有批准；否则收到确认后才执行：

```bash
python3 $HD migrate run --plan=<id> [范围]
python3 $HD check --json [范围]
```

`<id>` 用刚确认的迁移清单 `plan`。逐仓库汇报成功、失败、实际备份位置及核对结果；多仓库部分失败时也核对已经成功的仓库。迁移有阻断的仓库先保留，按下一节处理原因。

## 3. 清理

```bash
python3 $HD clean plan --json [范围]
```

按 `tidy`、`archived`、`orphans`、`backups` 汇总对象、可释放空间和阻断原因；清单未提供可释放字节时说明尚未统计，不把体检中的总占用当成可释放量。把 `safe=false` 的 ASK 项与最近的恢复备份逐项列明。用 AskUserQuestion（`multiSelect`）让 caron 勾选类别和对象，说明 `safe=true` 项会随所选范围自动清理。

按勾选结果用 `--kind`、`--run`、`--topic` 收窄操作范围，所有原始 `--repo` 仍原样带上。范围改变后用同一范围重新 `clean plan --json`，核对并确认新的清单再执行。`tidy`、`archived` 按范围执行；`--select=<项id>` 只用于 `orphans`、`backups` 的 ASK 项，多个项重复传入。只在批准的类别和范围内运行，清单里的 `keep` 和 `blocked` 保留。

需要用户身份的项目（`archived`、别人的 `tidy`）提交申请，告诉 caron 到面板确认：

```bash
python3 $HD clean request --why="<清理对象、原因和用户勾选结果>" [范围] [已勾选的类别和对象范围]
```

其余项目用相应范围重新预览并确认后执行，`<id>` 对应该范围的最新清单：

```bash
python3 $HD clean run --plan=<id> [范围] [已确认的类别和对象范围] [--select=<项id> ...]
python3 $HD check --json [范围]
```

汇报已清理的对象、失败原因、待面板确认的申请和仍保留的资源。

## 4. 失败与边界

- `PLAN_CHANGED`：重新生成相同范围的清单，说明变化，再确认后使用新 `plan`；旧批准不覆盖变化后的清单。
- `DATA_FORMAT_NEWER`：告诉 caron 数据版本高于本机，先更新这台机器的工具并重新安装，再体检。
- `REPO_BUSY`：列出输出里的仓库、被占用的锁或打开的文件，请稍后重试；重试先预览，清单有变化就重新确认。
- `MIGRATION_INTERRUPTED`：先用相同范围的 `migrate plan --json` 查看恢复动作和阻断原因；可恢复时展示清单并确认后再 `migrate run`，仍有阻断则保留目录和备份，向 caron 说明具体路径和原因。
- 数据格式交给迁移命令维护，禁止手改 `format.json`；资源删除交给 `clean`，禁止直接 `rm` 或 `git worktree remove`。
- 保留当前终端身份，禁止用 `env -u HC_TERMINAL_ID` 绕过用户身份；需用户身份的清理用 `clean request`。
- 迁移、恢复和清理都先预览并获得对应清单的确认，禁止未确认就 `run`。
