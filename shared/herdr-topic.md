# Topic 负责人规则

## Topic 记录

Topic 记录在 `$ROOT/.cc-dispatch/topics/<id>/`：

| 文件或字段 | 内容 |
|---|---|
| `topic.json` | 负责人、Task、请求和临时工作。 |
| `gigs` | 按 `g<n>` 记录对话发起的临时工作（非 Task），含标题、运行目录名、发起对话的主 agent 和终端、模式、起止时间及一句结果。面板「Gigs」分组只展示这些工作和子 agent 调用。 |
| `next_gig` | 下一个 gig 的编号，从 1 开始，每次创建后加 1。 |
| `backlog.json` | 待细化条目。 |
| `summary.md` | 各 Task 的结论。 |
| `decisions.md` | 只追加的决定记录。 |
| `owner_changes` | 前任、接手者、时间和原因，含 `summon`、`migration`。 |
| `owner_notes` | 交接整理稿。 |
| `release` | 同意交出的批次、原负责人、时间、来源和可选说明。 |
| `imported` | 导入来源。 |

`owner` 始终是字典；没有负责人时 `terminal`、`agent`、`session`、`space`、`cwd` 都为 `null`。负责人不在与空 `owner` 同等对待。

### 列出 Topic 的 JSON 接口

`python3 $HD topic list --json` 向标准输出写一个 JSON 对象 `{"topics": [...]}`。`topics` 与文本列表范围和顺序相同，只含未归档、未处于删除中的 Topic。没有 Topic 时返回 `{"topics": []}`。每个 Topic 的 `tasks` 只列 Task，没有时为 `[]`。下列字段始终输出，记录中缺少的值为 `null`。

| 对象 | 字段 | JSON 类型与含义 |
|---|---|---|
| Topic | `id`、`title`、`purpose`、`done_when` | 字符串，依次为编号、标题、目的、完成标准。 |
| Topic | `tasks` | Task 对象数组。 |
| Task | `id`、`kind`、`title` | 字符串，依次为编号、种类、标题。 |
| Task | `status` | 字符串，`draft`（未启动）、`running`（已启动未收尾）、`done`（已收尾）、`abandoned`（已放弃），与面板显示一致。是否达到目标看 `outcome`。 |
| Task | `run`、`parent_task` | 字符串，分别为运行目录名（不含路径）和父 Task 编号。 |
| Task | `summary_line`、`summary_done`、`summary_open` | 字符串，依次为一句结论、已完成、遗留待决，保留原有换行。 |
| Task | `outcome` | 字符串，`done` 表示达到本 Task 的目标，`partial` 表示完成一部分，`blocked` 表示受阻未完成。旧记录或收尾时未指定则为 `null`。 |
| Task | `artifacts` | 字符串数组，每项是产物的绝对路径。无产物时为 `[]`。 |
| Task | `finished_at` | 数字，收尾时的 Unix 时间戳，单位为秒，可含小数。 |

## 面板派发与负责人派发

Task 一律在新标签页执行。面板用 `topic dispatch --as-user --no-launch` 创建请求，读取 `MESSAGE=`，在本地调用 `run("tab.new", {space, folder, argv, task: MESSAGE})`；远程命令经 `io(on)`，标签页仍由本地面板打开。Claude Code 收到 `/cc-herdr-dispatch-<kind> --topic <id> --task <tid> --request <rid>`；其他 agent 收到 `按 cc-herdr-dispatch-<kind> skill 执行，参数：--topic <id> --task <tid> --request <rid>`。进入对应 SKILL 的准备步骤，保留范围核对和内部确认点。

面板派发即用户批准；负责人派发携带已取得的批准，派发前按 cc-herdr-dispatch-topic 将目标、范围、验收和相关决定写进 Task 说明：

```bash
python3 $HD topic dispatch --topic T --task K [--repo R] [--space S] [--approved TEXT] [--no-launch] [--as-user]
```

负责人不用 `--as-user`。输出 `REQUEST=<rid>`、`AGENT=<程序>`、`MESSAGE=<首条消息 JSON 字符串>`，再输出 `LAUNCH=opened` 与 `TERMINAL=<id>`，或 `LAUNCH=panel`、`LAUNCH=unknown`；`--no-launch` 时不输出 `LAUNCH`。已有未开工的 `new_tab` 派发请求时复用原 `REQUEST`，不改版本，重新输出请求、程序和消息；重复打开的终端开工时由 `TASK_TAKEN` 拒绝。

收到 `[cc-dispatch 面板] 用户整理了 Task「…」` 时，`python3 $HD card merged --run $RD --card T<n>` 的验收、合并和整理规则见 shared/herdr-tidy.md「面板整理提醒」。

## 决定记录

```bash
python3 $HD topic decide --topic T --text TEXT [--repo R] [--as-user]
```

按调用者权限写入，输出 `DECIDED=<条数>`；agent 不用 `--as-user`。只追加 `decisions.md`，每条格式为 `## <ISO 时间> · <来源>\n\n<正文>\n`，来源是 `负责人`、`用户` 或 `Task <tid>`。决定改变时追加新条目。

## 投递规则

面板只向在线、状态为 `idle` 或 `done` 且程序与记录一致的负责人投递细化请求和留言；`idle` 的文本发送带 `--if idle`，`done` 检查后直接发送。Topic 暂停、终止中、归档或删除中时不投递；Claude Code 提示行有未发送文字时也不投递。细化消息标题中的换行和控制字符替换为空格。

终止期间拒绝启动和激活运行，到期自动重试、`recover` 和移交也不启动或唤醒子 agent；终止进程中途退出时，再终止一次即可收尾。终止后清除暂停记录，继续只恢复仍为暂停的运行。暂停时仍可撤销请求。

派发请求为 `type=dispatch`、`target=new_tab`，`approved` 记录面板批准的 `{"by":"user"}` 或负责人批准的 `{"by":"owner","words":"<批准原话>"}`；细化请求为 `type=refine`、`target=owner`，不带 `approved`。Task 启动只核对并绑定请求，不改 Topic 负责人。一个终端只做一个独立 Task，同根 `--parent` 调用链可在同一终端执行；协调负责人的终端不做 Task。

送达时同时记录 `delivered_at` 和 `delivered_to`（接收终端）。负责人更换后，待细化请求和未确认留言按新负责人投递；Task 派发仍指向新标签页。历史发送者不变，发给原申请终端的审批回执仍送原终端。旧细化请求有 `delivered_at`、缺 `delivered_to` 时视为送给当前负责人；同一负责人已送达未确认的细化请求由用户在面板重发。

## 面板细化

收到 `[cc-dispatch 面板] 请细化 Topic …` 时，读取指定的 `backlog.json` 条目，结合已有 Task、`topic peers` 的结论与产物拆成草稿，主动核对依赖和阻挡。每个草稿包含 `title`、`kind`、`detail`；依赖写 `depends_on` 数组，等待此草稿的 Task 写 `blocks` 数组。整批草稿组成 JSON 数组，一次提交：

```bash
python3 $HD topic refined --topic <id> --ack <rid> --drafts '<JSON 数组或文件路径>'
```

`refined` 在锁内核对整批条目的请求仍有效，一次建好草稿、校验整批依赖与阻挡、标记条目已细化并记下 `task_ids`；同一 `rid` 重试返回原 `task_ids` 和修改申请引用。`REQUEST_STALE` 时停下告诉用户，不修改条目或自动改用新请求。提交后汇报 `TASKS=`，有跨 Topic 阻挡申请时另有 `APPROVAL=`；不自动派发，由用户在面板发起。

首次提交和重试 `target=owner` 的细化请求，都须由当前负责人终端或用户完成，否则返回 `NOT_OWNER`。细化回执保留原请求的 `target`；旧回执缺该字段时按 `owner` 校验，用户仍可重试。`target=new_tab` 的细化请求可由新标签页提交，成功后的重试保持原行为。

## 建草稿与下一步

`topic finish` 按 `config/dispatch.json` 的 `tasks.<kind>.next`，为每个建议输出 `NEXT=<kind>\t<理由>\t<auto|ask>`；面板在 Task 下显示同样按钮。Task 主 agent 只写建议，负责人按 cc-herdr-dispatch-topic 建草稿和派发：

```bash
python3 $HD topic task-add --topic <id> --title "<下一步>" --kind <kind> --detail "<目标、范围、验收和相关决定>"
```

要等谁追加 `--depends k1,k2`，谁要等它追加 `--blocks "k3,<topic>:k2"`，来自 backlog 追加 `--from-backlog b1`，在别的仓库干活追加 `--work-repo <路径>`。成功输出 `TASK=k<n>`，跨 Topic 阻挡申请另输出 `APPROVAL=`。`TOPIC_NOT_FOUND`、`TOPIC_ARCHIVED`、`TOPIC_DELETING` 时告诉用户，保留已完成的结论。

## Task 依赖与阻挡

本 Topic 内引用写 `k2`，跨 Topic 写 `<topic>:k2`。`task-add`、`task-edit` 的 `--depends` 列出本 Task 要等的 Task，`--blocks` 列出要等本 Task 的 Task，均接受逗号分隔引用，如 `--depends "k1,<topic>:k2"`。`refined --drafts` 的 `depends_on`、`blocks` 用相同引用组成 JSON 数组。阻挡直接写入等待方的 `depends_on`，Task 不另存 `blocks`。

建草稿、细化 backlog、编辑 Task 时，根据工作顺序、接口和产物主动核对两个方向并补齐关系：

```bash
python3 $HD topic task-edit --topic <id> --task <tid> --depends "<依赖全集>" --blocks "<阻挡全集>"
```

两项都是全集；省略保留，空串清空。同次调用在依赖锁内统一校验并提交直接修改；非法引用、等待方已绑定或成环时整次不写。未变化的既有阻挡边为无操作，等待方已绑定、所在 Topic 已归档或删除中也可原样保留；实际增删才要求等待方未绑定且 Topic 可写。

终端设置跨 Topic 阻挡时，每条变化的边独立申请，输出 `APPROVAL=<topic>:<id>`，多个引用逗号分隔。批准时，在等待方当时的依赖上用 `task-edit --add-depends <ref>` 或 `--remove-depends <ref>` 增删该边，重新校验环与引用；两个增量选项和 `--depends` 三选一。来源 Task 重设或清空 `--blocks` 时，保留仍需要的未决自动申请，撤回被取代的申请；决定和执行结果以 notice 送回。用户和面板不带 `HC_TERMINAL_ID` 时直接修改两个方向；`refined` 的 `blocks` 同样处理。

面板依赖弹窗只提交勾选有变化的方向。已申请新增的阻挡会勾选并标为「待批准」；保留勾选继续等待批准，取消勾选并保存才撤回。终端替换阻挡前先查询新申请所需的终端资料；查询失败可原样重试，旧申请仍有效。

| FAILURE | 处理 |
|---|---|
| `DEPENDS_INVALID` | 改为 `k2` 或 `<topic>:k2`。 |
| `DEPENDS_MISSING` | 用 `topic peers` 核对 Topic、Task，修正不存在的引用。 |
| `DEPENDS_SELF` | 移除对本 Task 自身的依赖。 |
| `DEPENDS_CYCLE` | 按 `CYCLE=` 的环路径调整依赖。 |
| `TASK_BOUND` | 本 Task 或实际增删边的等待方已绑定，保留原关系并向用户说明。 |
| `DEPENDS_PENDING` | 读取每行 `DEPENDS=<topic>:<task>\t<state>\t<标题>`，处理阻挡项后按原参数重试派发。 |

`topic request --kind dispatch`（含重发）和请求投递检查依赖；`pending`、`stopped`、`cycle` 阻挡，投递被挡的请求留在队列。`done` 放行；`abandoned`、`missing` 也放行，但继续前要核对已放弃、已删除的依赖是否仍有满足需求的结论与产物。Task 开工时的依赖检查见 shared/herdr.md「带上上游产出」。

`pending` 等结束通知或做无关工作；`stopped` 先询问对方是否恢复；`cycle` 按环路径编辑依赖。需用户决定是否继续或改变依赖时，见 shared/herdr.md「待决项」；不擅自删依赖或另建 Topic 绕过。用户决定改变后编辑草稿的 `--depends` 或 `--blocks`，再按原流程派发。依赖 Task 首次完成、放弃、终止，或依赖 Task、Topic 删除时会收到 notice；读后重新核对状态，通知本身不代表放行。

## 清理与放弃

用户要求清理已归档内容时，只发申请：

```bash
python3 $HD clean request --kind=archived --repo "$ROOT" --why "<清理理由>"
```

收到 `REQUEST=<id>` 后告诉用户去面板确认。删除已归档内容由面板以用户身份执行，agent 保留当前终端身份。

只有用户明确要求放弃已绑定 Task，主 agent 才运行：

```bash
python3 $HD topic abandon --repo "$ROOT" --topic <id> --task <tid> --reason "<用户给出的原因>"
```

运行目录丢失也可放弃；存在时按 `retire --keep` 收尾，保留目录与回报。Task 记录放弃时间、原因并算作结束，`summary.md` 追加“已放弃”，不再占用负责人或阻挡 Topic 终止、归档、删除；重复调用不重复记录。`HELPERS_AT_WORK`、`MAIN_LIVE` 时告诉用户，只有用户明确同意越过该拒绝后才加 `--force`。
