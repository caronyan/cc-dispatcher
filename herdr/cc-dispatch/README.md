# cc-dispatch for Herdr

A Herdr panel for the cc-herdr-dispatch skills. Herdr's Agents list already shows which helpers are
live and their state; this panel shows the dispatch layer on top: runs, each helper's round, report
verdict and failure, history after the terminals are gone, and a hand-off to the dispatching Claude.

面板按 Topic → Task 组织目标、草稿、请求、结论和运行明细。Topic 是工作区，默认没有负责人；面板可随时唤起协调负责人处理细化、留言、派发和决定。
Task 各自在新标签页执行，运行由自己的主 agent 控制，完成后写回 Topic 信箱与摘要。
Task 内按卡片分组：卡片自身一行，复核、诊断等附属调用缩进挂在下面；附属调用全结束且
无需处理时默认折叠成「另有 N 个复核/诊断」，有工作中或需处理的就默认展开。
不属于卡片的已结束调用折叠成「已完成 N 个」，其余照常列出；已整理调用并入各自分组，
仍能点开回报，已整理的写代码调用只显示回报。

在对话中直接委派给子 agent 的临时工作（gig）归入当前 Topic。展开 Topic 后，backlog 上方的
「Gigs」分组显示数量。点击分组可查看每个 gig 的标题、状态（进行中或已完成）、一句结果和下方的
子 agent 调用。没有 gig 时隐藏该分组。gig 从对话发起，面板和新建 Task 表单都不提供创建入口。

## Install

`./install.sh` at the repository root copies `mods/cc-dispatch/` to `~/.config/herdr-app/mods/` and
links `layouts/herdr-cc-dispatch.json`. Then switch to it: `ctrl-shift-l`, or
`herdr-app do layout.switch '{"name":"herdr-cc-dispatch"}'`.

To put it in your own layout instead, add:

- to the tab bar row: `{ "id": "cc-dispatch-toggle", "type": "block", "content": { "mod": "cc-dispatch", "props": { "role": "toggle" } }, "size": { "px": 112 } }`
- beside the work area: `{ "id": "cc-dispatch-panel", "type": "column", "children": [{ "id": "cc-dispatch", "type": "block", "content": { "mod": "cc-dispatch" } }], "size": { "px": 411 }, "min": 300, "max": 720 }`

After editing the mod, rerun `./install.sh` (the installed copy is not a link: Herdr does not load a
mod's icons through one).

安装会记录源码、commit、dirty 和面板哈希到副本内的 `.cc-dispatcher`，结尾运行
`python3 shared/scripts/hd_dispatch.py check --brief` 检查安装与数据状态。

## 数据版本与运维

面板按目标机器的 `migrations/LATEST` 检查 `.cc-dispatch/format.json`，数据不是最新时显示提示行，
没有 Topic 时也显示。点击提示通过 `mainArgv` 在对应机器打开 cc-herdr-dispatch-ops，远程 `on` 原样传递；
`NEWER` 提示先更新工具，不提供迁移入口。落后数据迁移后再读取，历史运行由迁移绑定实体 Topic 和 Task。

体检用 `python3 $HD check --json`，迁移先 `python3 $HD migrate plan --json`，
展示并确认清单后用 `python3 $HD migrate run --plan <PLAN>`，再体检确认。
指定仓库时，每条命令都带相同的 `--repo` 范围；未指定就是本机全部登记仓库。
失败恢复与重新启动 `wait` 见 [shared/herdr-failures.md](../../shared/herdr-failures.md)「数据版本与迁移」。

## Data

- `<repo>/.cc-dispatch/<kind>-<run>/agents/<call>/meta.json`, written by `shared/scripts/hd_dispatch.py`,
  including `report_check` and `failure` after `collect`.
- `<repo>/.cc-dispatch/format.json` 保存数据版本；迁移先备份，再切换数据目录。
- hc labels on each helper terminal: `cc.run cc.call cc.kind cc.dir cc.mode cc.round cc.report cc.failure`.
- `.cc-dispatch/topics/*/topic.json` 提供负责人、Task 绑定、`depends_on`、`follows`、
  `owner_changes`、`owner_notes`、`release` 和 `imported`；`buildTopics` 映射为
  `ownerChanges`、`ownerNotes`、`release`、`imported`，`topicProps` 继续透传 `release`。
- `topic.json` 的 `gigs` 保存临时工作记录。面板按 `gigs[<id>].run` 找到同仓库的
  `.cc-dispatch/gig-<YYYYMMDD-HHMMSS>-<4位hex>/`，从 `agents/<call>/meta.json`
  和实时终端读取调用名、agent 与状态。缺少运行目录时仍显示 gig 本身。
- `.cc-dispatch/topics/<id>/summary.md` 汇总 Task 结论，`decisions.md` 只追加决定记录；
  本 Topic 的完成通知在信箱中用 `reason=finished|abandoned|stopped` 区分。
- `.cc-dispatch/handoffs/<id>/` 保存交接批次 `batch.json` 和统一提示 `prompt.md`；
  原 agent 发起时还有总说明副本 `notes.md`。运行的完整 `control` 保留 `batch`。
- `.cc-dispatch/messages/*.summary.json` 提供消息计数。列表脚本在运行状态之后只读摘要，
  打开消息时再读正文，缺失摘要按零计数；各 Topic 的未确认答案和外发待答问题从现存摘要的
  `by_sender[topic]` 汇总，排除 `by_sender.user`。
- 仓库登记表同目录的 `clean-request.json`（默认 `~/.cc-dispatch/clean-request.json`）
  保存 agent 的归档删除申请，面板刷新时读取。

## 卡片归属与派发上限

派发卡片及其复核、诊断时用 `run --card T<n>` 指定归属，编号必须是 `state.json.tasks` 的键。
未传时按调用名 `T<n>` / `T<n>-…` 推断，多个匹配取最长编号；其余调用不属于卡片。
`wait`/`collect` 收到合格只读回报后自动关闭空闲终端；对未中断、未整理的调用 `send` 时，
脚本先恢复已正常关闭的原会话，再投递追问，保留上下文。

dev 运行由脚本强制限制：每卡初始可返工 3 次，
附属只读调用（复核与诊断合计，含已整理的）3 个，同时工作的子 agent 3 个。
满额分别返回 `FAILURE=LIMIT_REWORK`、`LIMIT_ESCALATE`、`LIMIT_CHECKS`、`LIMIT_PARALLEL`，
输出 `ASK=`、`USED=`、`LIMIT=` 并自动写待决项，不启动或投递。
单卡上限提供「再给 3 次 / 换做法：主 agent 重新拆卡或改方案 / 搁置这张卡」，
推荐换做法；并行上限提供「再给 3 个名额 / 等手上的做完再派」，推荐等待。
用户每次放宽再给对应的 3 次额度或 3 个名额。主 agent 读取 `ASK=`，
向用户说明并等面板或对话答复，不换调用名、不开新运行绕过；决定步骤见
[shared/herdr-tidy.md](../../shared/herdr-tidy.md)「dev 派发上限」。

## 工作区、负责人和交接

下文命令里的 `$HD` 是 `shared/scripts/hd_dispatch.py` 的绝对路径，`$RD` 是运行目录。

Topic 默认没有负责人。负责人徽章在无人协调时显示空心小点和“负责人”，在场时显示程序名与忙闲。
点开徽章是负责人菜单：“跳到负责人对话”“唤起新负责人”“唤回原负责人”“交接给新负责人”，
按有没有负责人启用——有负责人时可跳转、交接；没有时可唤起新负责人，或在原负责人的 session
有记录、那个终端已经关掉时唤回原负责人。不可用的项置灰并说明原因。状态核对记录的确切终端
和程序，退回 shell 或换了程序也算不在。

“唤回原负责人”和 Task 菜单的“唤回原 session”运行 `topic reopen`，按返回的 `ARGV`（取自各程序的
resume 命令）、`CWD`、`MESSAGE` 在新标签页续上原来的 session；续上的负责人先 `topic takeover`
接回 Topic，续上的 Task 主 agent 先 `takeover --run` 接回未完成的运行。误关了对话时用它。

“唤起新负责人”在 Topic 所在空间、仓库里打开新标签页，加载 cc-herdr-dispatch-topic，
首条消息为 `/cc-herdr-dispatch-topic --topic <id> --repo <repo>`；其他程序收到同义文字。
负责人先运行 `topic takeover`，读取 `READ=` 文件，按“未处理通知 → 待决 → 待细化 → 建议下一步”
复述工作区状态。负责人协调草稿、派发、跨 Topic 留言与决定，不做 Task、不派 helper、不改代码。

派发只去新标签页。负责人用 `topic dispatch`，面板用 `topic dispatch --as-user --no-launch`，
读取 `MESSAGE=` 后本地 `run("tab.new", {space, folder, argv, task: MESSAGE})`；远端命令经 `io(on)`。
已有未开工请求时复用同一 `REQUEST`，打开的终端在开工时核对请求、agent、依赖和职责。
Task 开工不接手 Topic。Task 主 agent 收尾把结论和产物写回摘要，建议下一步写进 `--open`；
本 Topic 信箱收到完成通知，面板用 `topic msg-ack --as-user` 确认。

决定记录从 Topic 的 `decisions.md` 读取；`topic decide` 只追加，来源为负责人、用户或 Task。
负责人离开前补齐决定，关标签页即可；各 Task 继续执行，需要讨论时可再次唤起负责人。

“交接给新负责人”只交接 Topic。确认后面板以用户身份运行 `python3 $HD release --topic <id>`，
从 `PROMPT=` 文件复制提示或打开新标签页；各 Task 和运行保持原控制者。原负责人空闲时可先请它
整理讨论，也可直接交接，不依赖它响应。新负责人加载 cc-herdr-dispatch-topic，用
`python3 $HD takeover --batch <批次目录>` 接手，读取说明、摘要和决定记录；暂停的 Topic 保持暂停。

Task 行的终端图标“定位到 Task 终端”在主 agent 终端还在时跳过去。机器人图标是 Task 菜单：对话关了且记有
session 时“唤回原 session”，以及“交接给新的 agent”。交接只交出该运行及其 Task，不换 Topic 负责人。确认后面板用
`python3 $HD release --run $RD`，从 `PROMPT=` 取批次提示，新主 agent 用 `takeover --batch` 接手。
运行 handoff 行的“复制提示”优先读 `control.batch` 的 `prompt.md`，否则读 `control.prompt`。
接手者读运行状态、回报、worktree 和 git 现状，复述进度、待决与实际范围，经用户确认后继续。
`RUN_ADOPTED=`、`TOPIC_ADOPTED=` 是成功项，`SKIPPED_RUN=`、`TOPIC_SKIPPED=` 是跳过项；
`BATCH_CLOSED` 时核对最新批次提示。原 agent 之后不能操作已交出的范围；旧程序的停止与保留，
以及 `OWNER_COORDINATES`、`TASK_AGENT`、`TASK_BUSY` 的处理见
[shared/herdr-takeover-topic.md](../../shared/herdr-takeover-topic.md)「接手 Topic」、
[shared/herdr-takeover-run.md](../../shared/herdr-takeover-run.md)「接手运行」及
[shared/herdr.md](../../shared/herdr.md)「Topic 与 Task」。

## 整理已完成的子 agent

Task 标题行在有未整理、终端不在工作的调用时显示“整理”，删除中或终止中不显示。
确认框列出“将整理 N 个子 agent”的标题和“保留 M 个”的标题及原因，无可整理项时不能确认。
计划变化时刷新预览并提示“内容有变化，请再确认”；完成后显示整理个数、失败项和主 agent 通知结果。

已结束的只读调用（摸底、复核、测试分片、调研线程等）、已合入集成分支且状态为 `merged`
的 dev 卡片及归属该卡的附属调用（含 `write`/`net`）可整理；其余写代码调用要等运行收尾或归档。
还在工作（包括等人、出错、重试、等网络或状态无法确认）、已中断等恢复、已冻结等移交的调用保留。
dev 卡片已搁置时保留并说明“已搁置，等你决定”；未合入时说明“已完成，改动还没合进集成分支”；
其余写代码调用所在运行既未收尾也未归档时说明“运行还没收尾，改动可能还要用”。
专用 worktree 有未提交的改动，或未标 `merged` 的调用的 worktree 有别的分支和远端都没有的提交时，保留并说明“工作区里有未提交的改动或没进任何分支的提交”。

整理只关闭终端，删除专用 worktree、卡片或测试分片分支、快照引用和
`/tmp/cc-dispatch/`（或 `$CC_HD_HOME`）下对应的临时文件。原生会话保留到删除整个 Topic
或运行时；主仓库、目标目录、集成 worktree 和集成分支保留。各轮回报先保存到
`agents/<call>/report-r<k>.json`，保存失败保留临时目录并报失败；任务文件、调用记录、
`events.jsonl` 和交接说明保留。确认框说明关闭终端、删除 worktree、分支和临时文件，
回报和会话都保留；已整理调用并入各自卡片或「已完成 N 个」分组，展开仍可打开结果和回报。

确认时仍有已完成但未合入的卡片，面板保留它们，只通知该运行的控制主 agent：
`[cc-dispatch 面板] 用户整理了 Task「…」`。主 agent 按原流程验收、合并后，
运行 `card merged --run $RD --card T<n>` 写入 `merged` 并自动整理该卡全部符合资格的子 agent，
无需计划编号；每张卡合入后就运行，不用等面板提醒。
主 agent 不在线、正忙或输入框有未发送文字时，面板显示未送达原因。

用户可从面板或命令行执行；agent 只能整理自己控制的运行，已交给别人的运行不能整理。
卡片派发、合入后的命令及本运行其他调用的整理命令如下：

```bash
python3 $HD run --run $RD --call T<n> --card T<n> \
  --mode write --role implementer --dir <WT> --schema <SCHEMA> --prompt <PROMPT>
python3 $HD card merged --run $RD --card T<n>
python3 $HD clean plan --kind=tidy --run $RD [--json]
python3 $HD clean run --kind=tidy --run $RD --plan <PLAN>
```

`card merged` 可重复执行，`TIDY_PARTIAL=1` 时按 `FAILED=` 处理后重试；
`<PLAN>` 取只读预览输出的 `PLAN=`，预览不查找或列出原生会话；`PLAN_CHANGED` 时重新查看再执行，
部分失败可重新预览后重试剩余项。行内“清理”和 `cleanup` 仍只关闭并移除终端，保留会话、worktree、临时文件和回报。
整理保留会话、记录与回报；删除已归档 Topic 则会删除这些记录和会话。
主 agent 命令和拒绝码见 [shared/herdr-tidy.md](../../shared/herdr-tidy.md)「整理已完成的子 agent」。

## 归档与删除

归档要求所有已绑定 Task 完成或其运行已终止，且没有未回答待决项，草稿不挡归档。
归档撤销未确认请求并同步运行的 `archived` 标记，归档列表可查看和取消归档。
“已归档 N 个”旁在 N 大于 0 时显示“全部删除”，包含迁移后绑定实体 Topic 的历史运行；
标题栏的定位按钮跳到当前窗口所属的 Topic（它是负责人）或 Task（它是主 agent 或子 agent；用“唤回”续上的窗口按它的 session 认），标题高亮 5 秒；都不是时弹出提示。
标题栏右侧的 Topic 列表按空间分组列出全部 Topic（组内最新的在前），点一行打开它，每行可删除：已归档的直接进入删除确认，
已结束未归档的先归档再确认，还有在跑或待处理 Task 的不能删。
单个“删除”和“全部删除”共用同一套预览、确认与删除实现。

删除清理 Topic 与运行目录、子 agent 终端、`$CC_HD_HOME` 下对应的回报和临时文件、
快照 ref、面板缓存、复盘台账、各运行登记的 worktree 和 `cc/<run>/*` 等运行分支，
以及子 agent 会话和符合删除条件的主 agent 会话。worktree 限于仓库旁 `.cc-dispatch-wt/<repo>/`
下属于这些运行的目录：运行登记的，以及以运行名命名的工作文件夹（里面没登记的 worktree 和残留文件夹一起，
最后整个删除，不跟随符号链接），主仓库与 `state.target.path` 目标目录保留。专属交接批次整个删除，
共享批次只移除本次删除的条目，并清理对应的待停止记录；先投递本 Topic 的 outbox，再清理它的消息盒：
未删除的 Topic 发给它的消息和问题（含答案）保留，其余消息、摘要与 outbox 删除。会话清理覆盖 Claude Code、Codex、
Antigravity 的原生文件与配套目录，以及 Codex 的线程、线程历史和会话索引，包含已整理调用保留的会话。

主 agent 会话按 agent 类型和会话 id 跨当前仓库与所有登记仓库检查：同一会话也出现在
删除集合之外的 Topic 或运行（含已完成未归档）时保留；记录它的终端仍在线且前台不是 shell，
或无法确认终端状态时也保留。确认框列出将删的 Topic 数和标题、运行数、worktree 数、
分支（未合入主分支的单独醒目列出）、分别将删的子 agent 和主 agent 会话数，
以及保留的主 agent 会话与原因。运行未归档、目录无效、子 agent 正在工作，
或运行暂停、终止中、交接中，或者要删的目录、worktree、分支还被删除范围之外的运行
（`state.json` 或运行目录顶层文件）用着时，显示阻挡原因并禁用确认。
确认框还列出将关闭的空间和标签页，以及保留的空间和标签页与原因；结果里计入关闭的空间和标签页数。

面板先用 `clean plan --kind=archived --json` 预览，用户确认后以用户身份运行 `clean run --kind=archived --plan <id>`。
`PLAN_CHANGED` 时刷新预览并提示“内容有变化，请再确认”。已不存在的分支、已不是 worktree 的残留文件夹、
还被别的 worktree 检出的分支列为“已跳过”，不算失败；真正的失败才列出原因并保留 Topic 供重试。
agent 只能运行 `python3 $HD clean request --kind=archived --repo <仓库路径> --why "<清理理由>"` 发起申请，
告诉用户去面板确认；申请本身只写记录。`clean run --kind=archived`
只允许用户执行，agent 调用返回 `FAILURE=USER_ONLY`。新申请自动打开同一个确认框，
标题注明申请方并显示理由；用户执行或取消后，面板关闭申请并向发起终端回报结果。
完整资源范围与主会话保留原因见 [README.md](../../README.md)「删除已归档 Topic」。

## 导出导入 Topic

标题栏“⋯”菜单里有“新建 Topic”，本机空间还有“导入 Topic”，Topic 摘要顶部有“导出 Topic”。

本机空间的“⋯”菜单里还有“子 agent 模型”：编辑派发表 `config/dispatch.json` 里各 agent 的默认模型和档位、各角色派给谁和替补，保存后下一次派发生效。
导出时选位置，默认文件名为 `<标题>-topic.md`，面板调用
`topic export --topic <id> --out <file>`，从 `EXPORTED=` 读文件路径、从 `REDACTED=` 读移除数。
文件包含讨论、结论、未答待决项、backlog 与整理稿，不含项目代码、制品、终端、空间和密钥；
本机路径收成文件名，已知格式的疑似密钥会移除，面板提醒发出前再看一眼。

导入选择 `-topic.md` 文件，面板调用 `topic import --file <file>`，从 `TOPIC=` 读新编号。
未开工的 Task 草稿与 backlog 成为本机工作，其他 Task 留在导入文件中作为只读历史。
新 Topic 沿用原标题，负责人为空，首个开工的 agent 认领并先读导入记录；缺代码或制品时
向用户要，不因此停下。时间线的“导入自 <原标题>”可打开保存在 `imports/` 的文件。
版本、JSON 或引用无效时显示 `IMPORT_INVALID`，失败不留下新 Topic 目录。

Task 内的“导出讨论”“导入讨论”将请求送给当前负责人，负责人不在时不可点，先换负责人。
新建或编辑 Task 草稿时仍可附带导入讨论，派发后由执行该 Task 的 agent 读取。
Topic 导出导入及 Task 展开后的讨论操作只在本机空间提供，文件格式见
[shared/herdr-portable.md](../../shared/herdr-portable.md)「导出导入 Topic」。

## Messages And Dependencies

Topic 标题的信封显示未确认来信与答案的总数；只有外发问题待回答时，信封不带数字。
有未确认来信的已结束 Topic 始终留在可见列表，不收进“更早的”。
Topic 摘要常驻“消息”入口，显示最近 5 条往来，以及可添加、解除的“关注 Topic”列表；
已删除的关注项仍可解除。

点击信封或“消息”后，面板通过 `topic inbox --topic T --as-user --all` 按需读取
`MESSAGE_DATA`，按对方 Topic 分组，显示排队、已送达、已读、已处理（负责人已处理）、
已确认、已拒绝、待回答、已回答、已撤销、已作废。用户可给本 Topic 负责人留言或提问、
撤销自己或本 Topic 发出的 open 问题、确认来信和答案；用户自己发出的留言（含导出、导入）
不需要确认。其他 Topic 发来的留言或 open 问题可以拒绝并附拒绝意见：留言的拒绝意见作为
通知发回对方 Topic，问题的拒绝作为答案回给提问方，本 Topic 的负责人不再处理它。
确认来信只记为已读，处理仍由负责人完成。操作分别使用 `topic msg`、`topic msg-withdraw`、
`topic msg-ack`、`topic msg-reject --reason=…`，
关注使用 `topic follow`；均带 `--as-user` 和仓库路径，自由文本以 `--text=…` 传入。
操作后在对话框内重读消息，失败时保留输入并显示原因；归档 Topic 仍可查阅和确认历史消息。

Task 依赖可写 `k2` 或 `<topic>:k2`，面板按同仓库快照计算结果：完成即放行，等待、
已终止、成环时禁用派发和重发，已放弃或已删除时显示提示并放行。成环会显示完整路径，
折叠 Task 也保留依赖提示。每轮 refresh 都调用一次 `topic deliver`，收到非空
`DELIVERED` 或 `MESSAGE_DELIVERED` 后重载列表；远端空间的读取和操作沿用同一个 `on`。

## Tests

`node --test herdr/tests/*.test.mjs` covers `model.js` and `loader.js` (on a real shell and git).
Check `main.js` with `herdr-app check ~/.config/herdr-app/mods/cc-dispatch`. `RECIPE.md` describes the build in full.
