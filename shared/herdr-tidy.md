# herdr 派发限额与整理

## dev 派发上限

dev 运行启动或投递前由脚本检查四项限额：`rework`（主卡初始 3，`implementer-alt` 初始 2）、`checks`（初始 3）、`parallel`（初始 3）每次 `choice: allow` 增加 3；`escalate`（原始卡自动升级上限，初始 1）每次 `choice: allow` 增加 1，答案保存在 `$RD/answers.jsonl`。

| FAILURE | 条件与待决项 |
|---|---|
| `LIMIT_REWORK` | `send` 给卡片本身（调用名等于卡号，初始 3）或 `implementer-alt` 调用（初始 2）且返工额度已用完；首轮实现不计。`ASK=limit:<卡片>:rework`。 |
| `LIMIT_ESCALATE` | `run` 升级调用（`--role implementer-alt`）或 `origin_card` 派生拆卡时，该原始卡的自动升级次数（换模型重做 + 拆卡代数）已达上限（初始 1）。`ASK=limit:<原始卡>:escalate`。 |
| `LIMIT_CHECKS` | `run` 新附属只读调用时，卡片的复核、诊断等只读调用数已达上限；不含卡片本身，已整理的仍计。`ASK=limit:<卡片>:checks`。 |
| `LIMIT_PARALLEL` | `run` 新调用时，本运行未整理、终端存活且状态非 `done`/`idle` 的调用数已达上限。`ASK=limit:run:parallel`。 |

拒绝退出码 3，输出 `FAILURE=LIMIT_*`、`LIMIT=<上限>`、`USED=<已用>`、`ASK=<id>`；不建调用、不投递提示，`asks.json` 已有同 id 待决项。单卡选项为 `allow`“再给 3 次”（`LIMIT_ESCALATE` 为“再给 1 次自动升级”）、`rethink`“换做法：主 agent 重新拆卡或改方案”（推荐）、`park`“搁置这张卡”；并行项为 `allow`“再给 3 个名额”、`wait`“等手上的做完再派”（推荐）。

读 `ASK=` 对应项，向用户说明 `USED`、`LIMIT` 与选项，等面板或对话答复；不改调用名、不开新运行绕过，也不按 Codex 不可用降级。按答案执行：

- **放宽**：确认同 id 的 `choice: allow` 已进 `answers.jsonl` 后按原参数重试，每次增加 3 次、3 个并行名额或 1 次自动升级。对话批准未同步时，按 `id`、`at`、`choice`、`label`、`text`、`by` 结构追加；`at` 为当前 Unix 秒，`by` 为 `conversation`，同答案只记一次。
- **换做法**：重新拆卡或改方案，更新契约、任务卡、依赖后推进。
- **搁置**：按 dev SKILL.md 4.5 写 `status: parked`、`parked_why: user` 和原因，保留结果。
- **等手上的做完**：收回报、验收，释放名额后再派。

落实后按 shared/herdr.md「待决项」用 `ask --resolve <id> --decision "…"` 关闭原项；仅关闭待决项不增加额度。全局名额另见 shared/herdr-dispatch.md「全局上限」。

## 整理已完成的子 agent

gig（非 Task）由发起对话在审核完成、代码改动已应用或明确放弃后用 `python3 $HD gig finish --run "$RD" --line "<一句结果>"` 收尾，面板「Gigs」分组只展示记录。

用户可在面板 Task 行点“整理”或用命令行；主 agent 在卡片合入后执行：

```bash
python3 $HD card merged --run $RD --card T<n>
```

保留其他卡片字段，将 `state.json.tasks` 中该卡状态写为 `merged`，自动整理归属该卡、符合资格的全部调用（实现、复核、诊断），无需计划编号。输出 `CARD=`、`STATUS=merged`、`TIDIED_CALLS=<调用名列表|none>`；保留项逐个 `KEPT_CALL=<调用名><TAB><原因>`，失败项 `FAILED=`；部分失败为 `TIDY_PARTIAL=1`、退出码 3。重复执行幂等，可重试余项。仅用户或运行控制主可执行，其他 agent 为 `FAILURE=NOT_MINE`，卡片不存在为 `FAILURE=UNKNOWN_CARD`。

收尾或整理本运行其他调用时，先看只读计划，再用输出的 `PLAN=` 执行；agent 只整理自己当前控制的运行，接手后以新控制主为准：

```bash
python3 $HD clean plan --kind=tidy --run $RD [--json]
python3 $HD clean run --kind=tidy --run $RD --plan <PLAN>
```

`clean plan --kind=tidy` 列待整理、保留调用及原因，不查找或列原生会话；`UNMERGED=` 是已完成未合入的 dev 卡片。先排除工作中、已中断、等移交调用，再判资格：dev 卡片须合入集成分支且为 `merged`；其附属调用（含 `write`/`net`）可整理；其他已结束 `read` 可整理；其他非卡片 `write`/`net` 须等运行 `finished` 或归档。保留原因：

| 原因 | 保留对象 |
|---|---|
| 还在工作 | 工作、等人、出错、自动重试、等网络或状态不明。 |
| 已中断，等恢复 | 终端丢失、未正常结束。 |
| 等着移交给别的 agent | 已冻结、下一轮未接手。 |
| 已搁置，等你决定 | `parked` 的 dev 卡片。 |
| 已完成，改动还没合进集成分支 | 其他未标 `merged` 的 dev 卡片。 |
| 运行还没收尾，改动可能还要用 | 未收尾未归档、不归属已合并卡的非卡片写代码调用。 |
| 工作区里有未提交的改动或没进任何分支的提交 | 专用 worktree 有未提交改动；未标 `merged` 的调用还检查其他分支、远端均无的提交。 |

整理关闭终端，删除专用 worktree、卡片或测试分片分支、`refs/cc-dispatch/<run>/<call>/` 快照引用、`/tmp/cc-dispatch/`（或 `$CC_HD_HOME`）对应临时文件。保留主仓库、目标目录、只读调用工作目录、集成 worktree、base/集成/当前检出分支，以及任务文件、`meta.json`、`events.jsonl`、交接说明、回报。删临时目录前，将各轮回报存为 `$RD/agents/<调用名>/report-r<k>.json`；保存失败则保留临时目录并报失败。

原生会话保留至删除整个 Topic 或运行；届时用户通过 `clean run --kind=archived` 删除已整理调用全部会话（含 Codex 线程、历史、索引）。删除已归档 Topic 按 shared/herdr-topic.md「清理与放弃」用 `clean request --kind=archived` 交用户确认。

面板确认框列待整理标题、保留标题及原因，说明终端/worktree/分支/临时文件的删除和回报/会话的保留；无可整理项不能确认。用户确认整理时若有未合入的已完成卡，面板只向该运行的控制主 agent 发验收合并提醒，未送达显示原因，处理见「面板整理提醒」。Task 按卡片分组，附属调用缩进；附属全结束且无需处理默认折叠为“另有 N 个复核/诊断”，否则展开。无归属的已结束调用折叠为“已完成 N 个”，工作中或需处理的照常列出。已整理调用仍在原组，可打开结果、回报，写代码调用仅看回报。

`wait`/`collect` 跳过已整理调用，`status` 仍列为 `tidied`；要继续则开新调用并带原卡 `--card`。

`clean run --kind=tidy` 输出 `TIDIED=`、`KEPT=`、`UNMERGED=`；`FAILED=`、`TIDY_PARTIAL=1` 表示部分失败，重预览后重试余项。`FAILURE=PLAN_CHANGED` 表示清单已变，重看计划、用新 `PLAN=`，面板须再确认；`FAILURE=NOT_MINE` 交当前控制主，已被接手则停止操作。

## 面板整理提醒

收到 `[cc-dispatch 面板] 用户整理了 Task「…」` 时，对列出的未合入卡按原流程验收、合并，再按「整理已完成的子 agent」运行 `card merged`；未通过或已搁置的卡片保留。

## 清理机器

用户要求体检、迁移或清理机器时，用 cc-herdr-dispatch-ops 在当前终端处理；不建运行目录、不绑定 Topic。先体检，再迁移落后仓库，最后预览清理清单：

```bash
python3 $HD check --json
python3 $HD migrate plan --json
python3 $HD migrate run --plan <PLAN>
python3 $HD clean plan --kind=orphans,backups --json
python3 $HD clean run --kind=orphans,backups --plan <PLAN> [--select <项id> ...]
```

迁移与清理分别展示清单并取得用户确认，`PLAN` 分别取对应预览。用 `--kind` 选择 `tidy`（已完成调用）、`archived`（已归档 Topic 和运行）、`orphans`（无运行使用的 worktree、临时目录、孤儿分支和导入暂存）、`backups`（旧备份），可逗号组合；`--repo`、`--run`、`--topic` 可重复限定范围。不带范围时处理本机全部登记仓库；预览、执行和申请使用相同范围。

`clean plan --json` 返回总 `plan`、`scope` 与 `kinds` 子计划。向用户列出 SAFE 项、ASK 项和原因；非 JSON 输出为 `SAFE=<项id>\t<路径>\t<原因>`、`ASK=…`。SAFE 项随所选范围执行，ASK 项只执行用户批准并用 `--select <项id>` 点名的对象；备份全部为 ASK，最近的恢复备份单独说明。进行中运行的资源和清单中的 `keep`、`blocked` 项保留。

`archived` 和其他主 agent 的 `tidy` 用相同范围的 `clean request --why "<理由>"` 交面板确认；本运行的 `tidy` 按「整理已完成的子 agent」执行。任一登记仓库数据不是最新时，`tidy`、`archived`、`orphans` 整体阻挡，先按 shared/herdr-failures.md「数据版本与迁移」处理；`backups` 不受影响。`PLAN_CHANGED` 时重新预览、说明变化并取得确认，再用新计划重试。
