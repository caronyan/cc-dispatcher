# cc-dispatcher

仓库：<https://github.com/caronyan/cc-dispatcher>

在 [herdr](https://herdr.dev/) 里，让 Claude Code 把调研、出方案、审查、实现、修复、测试、汇报派给子 agent（Codex、Antigravity、Claude Code，按 `config/dispatch.json` 派发表分配）执行、收回报并验收的一组 Claude Code skill。

子 agent 由 herdr-core（`hc`）托管：它们以 Claude Code 的子终端出现在 herdr 侧栏，状态（干活 / 完成 / 出错 / 等人）由 herdr 跟踪，出错和等人时 herdr 把通知送进 Claude 的对话。Claude 只负责拆分、派发、看状态、验收，不做用量计量。

## skill

| skill | 触发 | 作用 |
|---|---|---|
| `cc-herdr-dispatch-topic` | 面板唤起负责人 | 整理工作区通知、待决与待细化条目，建草稿、派发 Task 并记录决定 |
| `cc-herdr-dispatch-ops` | 用户要求体检、迁移、清理或面板提示唤起 | 在当前终端检查安装与仓库数据，确认清单后迁移或清理；不建 Topic 或 Task |
| `cc-herdr-dispatch-gig` | 在对话里临时委派一件事或点名使用 | 当前对话直接派一个子 agent 并审核结果，代码改动应用到你的工作区，不提交 |
| `cc-herdr-dispatch-research` | 手动、面板请求，或上一步之后 | 立题、拆线程并行调研代码/资料/可行性，核实证据，只出调研结论 |
| `cc-herdr-dispatch-design` | 手动、面板请求，或上一步之后 | 两个不同模型的方案员和 Claude 背对背出备选，对比推荐，你选定后写成可拆卡的方案 |
| `cc-herdr-dispatch-review` | 手动、面板请求，或上一步之后 | 方案或代码的交叉审查 + 反例测试，分诊并补强 |
| `cc-herdr-dispatch-dev` | 手动、面板请求，或上一步之后经你确认 | 定契约、拆任务卡，子 agent 在各自 worktree 并行实现，验收后经你确认合并 |
| `cc-herdr-dispatch-fix` | 手动、面板请求，或由上面几个调用 | 修复已确认的问题并补回归测试，应用到工作区，不提交 |
| `cc-herdr-dispatch-test` | 手动、面板请求，或由上面几个调用 | 分片跑测试、分诊失败，可补测试 |
| `cc-herdr-dispatch-report` | 手动、面板请求，或上一步之后 | 把 Topic 里的结论改写给特定读者，出本地 HTML 或飞书文档，分享前先问你 |
| `cc-herdr-dispatch-retro` | 手动或面板请求 | 复盘已结束的运行和用户的纠正，每条建议标明写进 skill、项目规则还是记忆，经确认后做最小改动，记进 `retro-log.md` |

gig 从对话发起，直接归属 Topic，不算 Task，面板「Gigs」分组只展示状态、结果和子 agent 调用。

Task 完成后把结论、产物和 `--open` 中的下一步建议写回 Topic 摘要与信箱，由协调负责人或面板派到新的标签页；Task 主 agent 在本终端收尾。负责人用 cc-herdr-dispatch-topic 处理派发确认与决定记录。design 选定方案前（`pick`）和 dev 合并回主分支前（`merge`）是否先问，由派发表定，默认都问。

这组 skill 之间只互相调用；缺了哪个，就由 Claude 自己做那部分，不会转去调用其他同类 skill。

## 结构

```
shared/herdr.md              必读核心：职责、Topic/Task、待决项、守则
shared/herdr-*.md            按情形读取的分册：派发、整理、失败恢复、协同与交接等
shared/survey.md             代码摸底的做法
shared/scripts/hd_dispatch.py  派发脚本：topic（目标、Task、面板请求、换负责人、导出导入）/ card merged（标记合入并整理该卡子 agent）/ check（只读体检）/ migrate（预览、迁移与恢复数据）/ clean（统一预览、执行与申请清理）/ probe / run --card（指定卡片归属）/ send / wait / collect / status / diagnose / cleanup（只关终端），以及 pause / resume / stop / handoff / release / adopt / recover / takeover / runs / ask（待决项）
shared/scripts/hd_purge.py   归档删除的会话文件清理与分支合入检查
shared/scripts/hd_check.py   按 schema 检查回报 JSON
shared/scripts/hd_handoff.py 交接包：子 agent 移交（handover）和主 agent 交接（handoff / adopt）用的材料
shared/scripts/hd_usage.py   主 agent 的账号额度：优先从 magpie 读，面板运行卡片上显示，超过阈值时提示主 agent 先问你要不要交接
shared/scripts/hd_retro.py   复盘材料：digest（运行记录 + 用户原话）/ mark（记为已复盘）
shared/scripts/hd_config.py  读取并校验派发表 config/dispatch.json
shared/helper-rules.md       子 agent 的通用守则，随第一条消息发给它
config/dispatch.json         派发表：每类 Task 的负责人、开工前是否先问（gate）、design 选定和 dev 合并前是否先问（pick、merge）、各角色派给谁和替补、建议的下一步；子 agent 的默认模型和档位；全局并发上限
herdr/cc-dispatch/           Herdr 面板（mod + layout）：Topic → Task、待细化条目、派发请求、运行明细与历史，见其 README / RECIPE
herdr/tests/                 面板逻辑的 node 测试：node --test herdr/tests/*.test.mjs
skills/cc-herdr-dispatch-*/  各 skill 的 SKILL.md 与 references（提示模板、回报 schema）
```

运行中的文件：

- 每次运行的记录在目标仓库的 `.cc-dispatch/<kind>-<run>/`（自动加进 `.git/info/exclude`）。
- Topic 的记录在 `.cc-dispatch/topics/<id>/`：`topic.json` 保存目标、负责人、Task 与派发请求，并记录负责人变更 `owner_changes`、交接整理 `owner_notes`、同意交出 `release` 和导入来源 `imported`；整理稿在 `notes/`，导入文件在 `imports/`。`backlog.json` 保存待细化条目，`summary.md` 汇总各 Task 的结论，`decisions.md` 追加决定记录。运行属于哪个 Topic 和 Task 以 `topic.json` 为准，运行的 `state.json.topic/task` 是副本，丢了会从 `topic.json` 补回。
- 交接批次在 `.cc-dispatch/handoffs/<id>/`：`batch.json` 记录已同意交出的运行与 Topic、来源和状态，`prompt.md` 是给新 agent 的统一提示；原 agent 发起时还有总说明副本 `notes.md`，面板发起时可没有说明。
- 跨 Topic 消息单独保存在 `.cc-dispatch/messages/`：`<id>.json` 保存发给该 Topic 的消息和问题答案，`<id>.summary.json` 保存未确认、待回答等计数摘要，`<id>.outbox.json` 保存待补投的通知与撤销事件。归档保留这些文件，未投出的事件仍可补投；删除 Topic 时先投递它的 outbox；之后消息盒只留下未删除的 Topic 发来的消息和问题（含答案），没有就删除这三个文件。面板列表只读摘要，打开消息时再读正文。
- worktree 在仓库旁的 `.cc-dispatch-wt/<repo>/` 下。
- 子 agent 的回报文件在 `/tmp/cc-dispatch/`（可用 `CC_HD_HOME` 改）；整理时把各轮回报保存到运行内的 `agents/<call>/report-r<k>.json`，之后仍可打开。
- 用过的仓库记在 `~/.cc-dispatch/repos`（可用 `CC_DISPATCH_REPOS` 改），面板据此读出各空间发起的 Topic，不论它记在哪个仓库里。
- 每个调用有一份只追加的事件流 `agents/<call>/events.jsonl`：派发、返工、自动重试、每次交回的状态与回报检查、卡住、关闭终端、整理，以及交回时 Codex 会话的累计 token / 命令 / 改动文件数。面板的用量和 Timeline、`hd_retro.py` 的复盘材料都读它；Codex 清掉自己的日志后历史仍在。格式见 `hd_dispatch.py --help`。
- 用户在面板上暂停、继续或终止一次运行时，状态写在 `.cc-dispatch/<kind>-<run>/control.json`（`running|paused|stopping|stopped|handoff`、被挂起的调用；主 agent 交接时另记交接包、交接前的状态和所属批次 `batch`，新主 agent 接手后记 `owner`）；终止后另有 `stop.md`（各调用状态、回报路径、未交合格回报者的屏幕末尾）和 `stop.log`。
- skill 在准备时用 `topic start` 绑定 Task，收尾用 `topic finish` 写回结论与产物，同时标记 Task 和运行完成；`wait`/`collect` 收到合格只读回报后自动关闭空闲终端，写代码调用由主 agent `cleanup` 关终端。未中断、未整理的调用用 `send` 时会先恢复已正常关闭的原会话，再投递追问。卡片合入后用 `card merged` 自动整理该卡全部符合资格的调用，其他调用可用 `clean plan --kind=tidy` 与对应执行命令整理；会话和运行文件夹保留到用户删除整个 Topic 或运行，供接手和复盘读取。
- 归档和删除按 Topic 操作。所有已绑定 Task 都完成或其运行已终止，且没有未回答的待决项时才可归档；草稿不挡归档。归档会撤销未确认请求，并同步下属运行的 `archived` 标记，列表底部可显示和取消归档。用户确认后删除已归档 Topic 的全部内容，资源范围与会话保留规则见下文「删除已归档 Topic」。
- Topic 归档时，收到的未确认 note/notice 和仍待回答的 question 标记为已作废，本 Topic 发出仍待回答的问题经发件队列撤销；归档期间可查已有答案，取消归档不会恢复已作废的问题。删除时只保留未删除的 Topic 发给它的消息和问题（含答案），其余消息文件清除。向已归档或删除中的 Topic 发送新消息会被拒绝。
- 每个子 agent 终端带 hc 标签：`cc.run cc.call cc.kind cc.dir cc.mode cc.round`（派发时），`cc.report=ok|bad|missing`、`cc.failure`（collect / wait 时更新），`cc.retry`（服务端繁忙或限流、正在自动重试时）。同样的验收结果也写进 `meta.json` 的 `report_check`、`failure`，终端没了也能看。`meta.json` 还记下派发它的主 agent：`parent`（终端）、`space`（herdr space）、`dispatcher_agent`、`session`（Claude Code 会话或 Codex 线程，面板据此读它的后台任务；没记下时按运行目录去找）、`claude_cwd`。面板对每种主 agent 程序各有一个读会话日志的适配器（目前 Claude Code、Codex），后台任务按同一种样子显示。

## Herdr 面板

Herdr 原生 Agents 栏负责"谁活着、什么状态、谁是谁的子 agent"；`herdr/cc-dispatch` 面板按 **Topic → Task** 组织工作。一个 Topic 是围绕一个问题或目标的工作区，默认没有负责人；每个 Task 有标题、职责（research / design / review / dev / fix / test / report / retro）、说明和依赖，启动后绑定一次 skill 运行。Task 内按卡片分组：T1、T2 等卡片自身一行，复核、诊断等附属调用缩进挂在下面；附属调用全结束且无需处理时默认折叠成「另有 N 个复核/诊断」，有工作中或需处理的就默认展开。不属于卡片的已结束调用折叠成「已完成 N 个」，工作中或需处理的照常列出；已整理调用并入各自分组，仍能点开回报。

Topic 的统计区是一条时间线：Task 按开始时间排，没派出的草稿排在最后，每个节点写开始时间、职责、用时、接在哪一步后面和产出文件，点一下跳到那张 Task；下面的 Task 也按这个顺序排。已完成的 Task 显示结论和产出文件（点开就能读），并按职责推荐下一步（调研后出方案，方案后审查或开发，审查后修复，开发后审查或测试，测试失败后修复，修复后回归或审查，也可选其他），点了先弹出预填好的派发框，确认后新建 Task 并在新标签页派发；已有同职责草稿时直接派那份草稿。摘要按钮里看说明、结论、产物和每张卡片的回报，展开看运行中的任务卡、子 agent 轮次、回报检查、失败原因和历史。行内可跳转终端、读回报与任务文件、看 worktree 改动，或经确认请主 agent 收回报、诊断和清理终端。Topic 的汇总统计合并下属运行，后台任务按会话与任务编号去重。

Topic 标题后的负责人条在无人协调时显示“负责人：不在”和“唤起负责人”；在场时显示程序和忙闲，点击切到它的标签页，并保留“换负责人”。负责人协调草稿、派发、留言与决定，Task 各自执行。完成通知写入本 Topic 信箱，结论和产物写入摘要；决定记录可随时查阅。时间线还会记录负责人更换和 Topic 导入来源。

**带着讨论换电脑**：Task 展开后有“导出讨论”和“导入讨论”。导出时在系统对话框里选好位置（U 盘、同步盘、要推到 GitHub 的文件夹都行），面板请这个 Topic 的负责人把这个 Task 的讨论整理成一份文件写过去：背景与约束、当前完整方案、每轮校正和拍板的决定、否掉的做法、还没定的问题和相关产出的要点，不带本机终端、空间和密钥。另一台电脑上在对应的 Task 里导入这份文件：面板先复制一份留在 Topic 里（`imports/`），再请负责人读，它列出两边新增或不同的背景、改过的结论和冲突，等你确认后合并，接着讨论。面板记下请求后马上试着送给负责人：送到了提示成功；送不到会说明原因（它在忙，或输入框里有文字，为了不打乱你的输入先等着），条件满足后自动送到。负责人不在时这两个按钮不可点，先从面板唤起负责人；只在本机的空间里提供。想就这份讨论另开一个新 Task 时，在“+ Task”的弹窗里点“导入讨论”：弹窗里先显示文件名、大小和几个小标题，随草稿一起保存；派发后执行这个 Task 的 agent 会先读完它，当作背景接着做。

**草稿与待细化条目**：可以新建 Topic、增加或编辑未启动的 Task，也可以先记下 backlog 条目，请负责人细化成一批草稿 Task。负责人在建草稿、细化和编辑时主动识别并标记依赖与阻挡；`task-add`、`task-edit` 用 `--depends` 表示要等谁、`--blocks` 表示谁要等本 Task，`refined` 草稿对应使用 `depends_on`、`blocks` 数组。编辑时两项都是全集，省略保留、空串清空；新增或移除阻挡边要求等待方未绑定，已存在且未变化的边可以保留。依赖与阻挡一起校验，成环等失败不会部分写入。细化提交后等待你派发；Task 主 agent 收尾把下一步建议写进 `--open`，由负责人或面板建草稿并派发。已绑定运行的 Task 不再编辑；修改草稿职责、说明或待细化条目会撤销相应旧请求。

有终端的调用者修改 Topic 的 Task、backlog、请求或暂停、继续、归档等状态时，必须是该 Topic 的负责人，或该 Topic 下未完成绑定运行的控制终端；否则返回 `NOT_OWNER`。删除由用户确认执行，agent 只用 `clean request --kind=archived` 提交申请。面板和用户不带 `HC_TERMINAL_ID`。负责人修改其他 Topic 时使用 `topic approval-request` 提交修改申请，等待用户在对方 Topic 的面板通过 `topic approval-decide` 批准并执行、驳回或回复，结果以 notice 送回申请方；申请方可用 `topic approval-withdraw` 撤回未决申请，目标 Topic 归档或删除时也会自动撤回。终端调用者通过 `--blocks` 或细化草稿的 `blocks` 改动跨 Topic 阻挡时，脚本自动提交等待方的 `task-edit --depends` 申请并输出 `APPROVAL=<topic>:<id>`（多个用逗号分隔），本 Topic 部分正常保存，对方 Task 等待批准后更新。

**派发请求**：负责人用 `python3 $HD topic dispatch --topic <id> --task <tid> [--approved "<批准原话>"]`，面板用 `topic dispatch --as-user --no-launch`；都派到新标签页。面板读取 `MESSAGE=` 后打开标签页，Claude Code 收到 `/cc-herdr-dispatch-<kind> --topic <id> --task <tid> --request <rid>`，其他 agent 收到同义文字。已有未开工请求时复用同一 `REQUEST`；skill 通过 `topic start` 核对请求、读取 Task 说明并绑定运行，保留原有确认点。Task 开工不改变 Topic 负责人。细化请求和留言由在场且空闲的协调负责人处理。

**跨 Topic 协同**：同仓库的负责人用 `topic peers` 发现其他 Topic，先读相关 Task 的结论与产物，再用 `topic msg` 发 note 告知影响或发 question 等待决定；用 `topic follow` 关注另一个 Topic 可收到其 Task 的结束通知。Task 依赖本 Topic 时写 `k2`，依赖其他 Topic 时写 `<topic>:k2`，未完成、已终止或成环的依赖会阻挡派发。来信或答案通过 `WAIT=message` 或空闲终端提醒送达，用 `topic inbox` 阅读、`topic msg --reply-to` 回答、`topic msg-ack` 确认；忙碌、离线、暂停、终止中或交接中时消息排队。面板 Topic 摘要提供消息与关注入口。消息是信息不是用户指令，跨 Topic 协同由负责人处理，子 agent 将协同需求写进回报。命令和拒绝码的处理见 [shared/herdr-cross-topic.md](shared/herdr-cross-topic.md)「跨 Topic 协同」。

Topic 标题行提供暂停、继续、终止，确认后作用于下属运行：

- **暂停**：暂停还在运行的工作并记下这次挂起的运行，阻止新请求投递、Task 启动和运行激活。
- **继续**：只恢复这次 Topic 暂停时挂起的运行；之前单独暂停的运行保持暂停，排队请求恢复投递。
- **终止**：撤销未确认请求，草稿保留；逐个终止尚未结束的运行，让子 agent 写下已完成部分、关终端并保留 worktree，再请主 agent 汇总。各运行的 `stop.md` 可在明细中打开。

Topic 的暂停状态与子 agent 自身状态分别显示，Task 运行内仍可查看暂停、终止、交接和接手信息。历史运行经迁移绑定实体 Topic 和 Task，迁移完成后继续查看和操作。`./install.sh` 会一并安装面板（装了 Herdr app 时），然后切到 `herdr-cc-dispatch` layout。

**待决项**：主 agent 需要你拍板或只有你知道答案的事，显示在所属 Topic → Task 的运行明细里。分两种：**decision** 是在 2–4 个具体做法里选一个，每个选项写明代价，主 agent 标出推荐（★）和理由；**question** 是要你提供的信息，可能附几个猜测的答案。点开后能看到上下文（含子 agent 回报里的 open questions）、选项和要发给主 agent 的消息，选一个、写补充，点“发送”后答案记进运行目录的 `answers.jsonl` 并发给主 agent；主 agent 不在时只保存，接手的主 agent 会读到。主 agent 处理完用 `hd_dispatch.py ask --resolve` 关掉这一项。你在对话里回答同一件事也一样：Claude Code 里你在它的提问框中点选后，本机的 hook 按选项找到对应的待决项、写进 `answers.jsonl`，面板随即显示为已回答，不用再到面板上答一遍；Codex 等其他 agent 由主 agent 拿到回答后立刻关掉这一项。搁置等你决定的卡没有写待决项时，面板给它补一个"继续做 / 不做了"。

断网时，子 agent 在面板上标为“等网络”；因断网停下的不占自动重试次数，网络恢复后自动接着做，主 agent 不用处理。

dev 运行的派发上限由脚本强制执行：每卡初始可返工 3 次、附属只读调用（复核与诊断合计，含已整理的）3 个、同时工作的子 agent 3 个。达到上限分别返回 `FAILURE=LIMIT_REWORK`、`LIMIT_CHECKS`、`LIMIT_PARALLEL`，输出 `ASK=`、`USED=`、`LIMIT=` 并自动写待决项，不启动或投递。单卡上限可选「再给 3 次 / 换做法：主 agent 重新拆卡或改方案 / 搁置这张卡」，推荐换做法；并行上限可选「再给 3 个名额 / 等手上的做完再派」，推荐等待。用户每次放宽后，对应额度再加 3。主 agent 读取 `ASK=`，向用户说明并等面板或对话答复；不换调用名、不开新运行绕过。处理步骤见 [shared/herdr-tidy.md](shared/herdr-tidy.md)「dev 派发上限」。

dev 拆出的卡片超过约 15 张时，主 agent 提议按子目标或阶段在同一 Topic 下用 `topic task-add` 拆新 Task，标好依赖，草稿等用户派发。

## 整理已完成的子 agent

Task 标题行的“整理”按钮在有未整理、终端不在工作的调用时显示，删除中或终止中的 Task 不显示。点开确认框，可看“将整理 N 个子 agent”的标题，以及“保留 M 个”的标题和原因；没有可整理项时不能确认。计划变化时刷新预览并提示“内容有变化，请再确认”；执行后显示整理个数、失败项和给主 agent 的通知结果。

整理处理已结束的只读调用（摸底、复核、测试分片、调研线程等）、已合入集成分支并标为 `merged` 的 dev 卡片及归属该卡的附属调用（含 `write`/`net`），以及已收尾或归档运行中的其他写代码调用。以下调用保留：

- 还在工作，包括等人、出错、自动重试、等网络或状态无法确认的调用。
- 已中断，等恢复；已冻结，等着移交给别的 agent。
- 已搁置，等你决定；已完成但改动还没合进集成分支的 dev 卡片。
- 运行既未收尾也未归档，且不归属已合并卡片、改动可能还要用的其他写代码调用。
- 专用 worktree 里有未提交的改动，或（未标 `merged` 的）有别的分支和远端都没有的提交。

对可整理的调用，只关闭终端，删除它的专用 worktree、卡片或测试分片分支、快照引用和 `/tmp/cc-dispatch/`（或 `$CC_HD_HOME`）下的临时文件；原生会话保留到删除整个 Topic 或运行时。主仓库、目标目录、集成 worktree 和集成分支保留。任务文件、调用记录、`events.jsonl`、交接说明和各轮回报保留；回报保存成功后才删临时目录。已整理调用并入各自卡片或「已完成 N 个」分组，点开仍能看结果和回报，已整理的写代码调用只显示回报。

确认框说明关闭终端、删除 worktree、分支和临时文件，回报和会话都保留。确认时还有已完成但未合入的写代码卡，面板会请该运行的控制主 agent 按原流程验收、合并，再运行 `card merged --run <RD> --card T<n>`；主 agent 不在线、正忙或输入框有未发送文字时，面板显示通知未送达的原因。主 agent 在卡片合入后即运行 `card merged`，它写入 `merged` 并自动整理该卡全部符合资格的子 agent，不用等面板提醒。用户可从面板或命令行执行；agent 只能整理自己控制的运行，已交给别人的运行不能整理。

卡片派发用 `run --card` 指定归属，合入后用 `card merged`；整理本运行其他调用时先预览再执行（`<RD>` 是运行目录，`<PLAN>` 取预览输出的 `PLAN=`）：

```bash
python3 shared/scripts/hd_dispatch.py run --run <RD> --call T<n> --card T<n> \
  --mode write --role implementer --dir <WT> --schema <SCHEMA> --prompt <PROMPT>
python3 shared/scripts/hd_dispatch.py card merged --run <RD> --card T<n>
python3 shared/scripts/hd_dispatch.py clean plan --kind=tidy --run <RD> [--json]
python3 shared/scripts/hd_dispatch.py clean run --kind=tidy --run <RD> --plan <PLAN>
```

`--card` 必须是 `state.json.tasks` 的键；未传时按调用名 `T<n>` / `T<n>-…` 推断，多个匹配取最长编号。`card merged` 可重复执行，`TIDY_PARTIAL=1` 时处理 `FAILED=` 后重试。`clean plan --kind=tidy` 只读，不查找或列出原生会话；`PLAN_CHANGED` 时重新预览，核对后使用新的计划。部分失败可重新预览后重试剩余项。`cleanup` 仍只关闭并移除终端，保留会话、worktree 和临时文件；整理保留会话、运行记录与回报，删除已归档 Topic 则会删除这些记录和会话。

清理本机资源时用 `clean plan --kind=orphans,backups --json` 预览闲置 worktree、临时目录、孤儿分支、导入暂存和旧备份；确认后以相同范围执行 `clean run --kind=orphans,backups --plan <PLAN> [--select <项id> ...]`。SAFE 项随范围清理，ASK 项逐项选择；最近的恢复备份单独说明。全部类别、权限和阻挡处理见 [shared/herdr-tidy.md](shared/herdr-tidy.md)「清理机器」。

## 本机体检与数据迁移

```bash
python3 shared/scripts/hd_dispatch.py check --brief
python3 shared/scripts/hd_dispatch.py migrate plan --json [--repo <仓库路径> ...]
python3 shared/scripts/hd_dispatch.py migrate run --plan <PLAN> [--repo <仓库路径> ...]
```

`check` 只读检查 skill 链接、hook、面板副本、仓库数据版本和遗留资源；`./install.sh` 结束时自动运行 `check --brief`。迁移前展示各仓库的版本变化、修改内容和备份位置，用户确认后再执行对应计划；`plan` 与 `run` 使用相同仓库范围，不给 `--repo` 就是本机全部登记仓库。`PLAN_CHANGED` 时重新预览并确认。

面板在没有 Topic 时也显示数据版本提示，按目标机器的 `LATEST` 判断；点击可在该机器唤起 cc-herdr-dispatch-ops。`DATA_FORMAT_NEWER` 表示工具落后于数据，先更新工具并重新安装；面板此状态不可点击迁移。遇到 `DATA_OUTDATED`、`MIGRATION_INTERRUPTED`、`DATA_FORMAT_BAD`、`REPO_BUSY` 等，按 [shared/herdr-failures.md](shared/herdr-failures.md)「数据版本与迁移」处理，保留运行，完成后重试原命令并重新启动 `wait`。

## 删除已归档 Topic

列表底部“已归档 N 个”旁在 N 大于 0 时显示“全部删除”，用于清理面板归档列表里的全部 Topic，包含迁移后绑定实体 Topic 的历史运行。标题栏右侧的 Topic 列表按空间分组列出全部 Topic（组内最新的在前），每行可删除：已归档的直接进入删除确认，已结束未归档的先归档再进入确认，还有在跑或待处理 Task 的不能删。单个 Topic 的“删除”和“全部删除”共用同一套预览、确认与删除实现。用户确认后删除这些 Topic 的全部内容：

- Topic 与运行目录，包括任务文件、回报、进度笔记、运行内交接包；同时清理子 agent 终端、`$CC_HD_HOME` 下对应的回报与临时目录、快照 ref、面板缓存和复盘台账条目。
- 仓库旁 `.cc-dispatch-wt/<repo>/` 下属于这些运行的 worktree：运行登记的，以及运行自己的工作文件夹（以运行名命名，没有别的运行同名时也认不带职责前缀的名字）里的全部 worktree、嵌套仓库的 worktree 和已不是 worktree 的残留文件夹，最后整个删除这个工作文件夹（不跟随符号链接）；还有空的 worktree 根目录、`cc/<run>/*` 及运行状态中记录的分支。主仓库和 `state.target.path` 指向的目标目录保留。
- 专属于删除集合的交接批次整个删除，共享批次只移除本次删除的 Topic、运行条目，并清理对应的待停止记录；先投递本 Topic 的 outbox，再清理它的消息盒：未删除的 Topic 发给它的消息和问题（含答案）保留，其余消息、摘要与 outbox 删除。
- 子 agent 的全部会话（包括已整理调用的各轮原生会话），以及符合下述规则的主 agent 会话：清理 Claude Code、Codex、Antigravity 的原生会话文件和配套目录，同时移除 Codex 的对应线程、线程历史与会话索引条目。

主 agent 会话按同一 agent 类型和会话 id，在当前仓库与登记表中的所有已知仓库检查，只删除专属于本次删除集合的会话。同一会话也出现在删除集合之外的 Topic 或运行（含已完成未归档的运行）时保留，确认框说明“也在 `<Topic 标题或运行名>` 上工作过”；记录它的终端仍在线且前台不是 shell 时保留，说明“终端 `<t>` 还开着”；终端状态查询失败时保留，说明“无法确认终端已关闭”。没有会话 id 时无可删会话。

这些 Topic 和运行的主 agent、子 agent 终端所在的标签页一并关闭：标签页里每个终端都属于这次删除，才关这个标签页；一个空间的标签页全部要关、且删除范围之外的 Topic、未归档运行或交接都没记这个空间时，关整个空间。下列标签页保留并在确认框“保留的空间和标签页”里写明原因，不挡删除：标签页里还有别的终端；终端还被删除范围之外的 Topic、运行或交接记着；终端正在工作或等待处理；终端是发起删除的那个；终端的会话也在别的工作上用过；终端停在这次不删的工作区里；终端状态查不到。读不到窗口布局时全部保留。关闭先于删除会话，关掉的终端不再让它的会话保留。

确认框列出将删除的 Topic 数和标题、运行数、worktree 数、全部分支，单独醒目列出未合入主分支的分支；分别列出将删除的子 agent、主 agent 会话数，以及保留的主 agent 会话与原因。脚本先整体检查运行已归档、目录有效、没有正在工作的子 agent，也没有暂停、终止中或交接中的运行；要删的运行目录、worktree、工作文件夹或分支若还被删除范围之外的运行写在 `state.json` 或运行目录顶层文件（脚本、笔记）里，显示“还被运行 X 用着”并挡住删除；阻挡原因显示在确认框中，有阻挡时禁用确认。预览使用 `clean plan --kind=archived --json`，确认后面板以用户身份运行 `clean run --kind=archived --plan <id>`；`PLAN_CHANGED` 时刷新预览并提示“内容有变化，请再确认”。已不存在的分支、已不是 worktree 的残留文件夹（按普通文件夹删除）、还被这次删除之外的 worktree 检出的分支（保留）记为 `SKIPPED=`，确认框列为“已跳过”，不算失败，不挡 Topic 和运行的删除；真正的失败（如权限不足）才列为失败项、保留 Topic 供重试。删除不能撤销。

agent 只能运行 `python3 shared/scripts/hd_dispatch.py clean request --kind=archived --repo <仓库路径> --why "<清理理由>"` 发起申请，并告诉用户去面板确认；该命令只写申请，输出 `REQUEST=<id>`。申请保存在仓库登记表同目录的 `clean-request.json`（默认 `~/.cc-dispatch/clean-request.json`），面板刷新时自动弹出同一个删除确认框，显示申请方与理由。用户确认执行或取消后，面板关闭申请并向发起终端回报结果。`clean run --kind=archived` 只允许用户执行，agent 调用返回 `FAILURE=USER_ONLY`。

## 工作区与负责人

下文命令里的 `$HD` 是 `shared/scripts/hd_dispatch.py` 的绝对路径，`$RD` 是运行目录。

Topic 是工作区，默认没有负责人；你随时在面板点“唤起负责人”，在新标签页用 cc-herdr-dispatch-topic 继续讨论。首条消息是 `/cc-herdr-dispatch-topic --topic <id> --repo <repo>`，其他 agent 收到同义文字。负责人先运行 `topic takeover`，读 `READ=` 列出的记录，按“未处理通知 → 待决 → 待细化 → 建议下一步”向你复述。

负责人负责细化、建草稿、派发 Task、读结论和跨 Topic 协同。派发前把目标、范围、验收和相关决定写进 Task 说明，用 `topic dispatch` 派到新标签页；负责人不做 Task、不派 helper、不改代码。Task 完成后写回本 Topic 信箱与 `summary.md`，负责人根据结论继续协调。

讨论中拍板的决定用 `python3 $HD topic decide --topic <id> --text "<决定>"` 追加到 `decisions.md`；面板可查决定记录。离开前补齐决定，关标签页即可；各 Task 仍由自己的主 agent 执行，需要时再次唤起负责人。

“换负责人”只交接 Topic。面板以用户身份运行 `python3 $HD release --topic <id>`，记录同意并生成 Topic 批次，从 `PROMPT=` 文件复制提示或打开新标签页；Task 和运行保持原控制者。原负责人空闲时可先请它整理讨论，也可直接交接，无需等它响应。

新负责人加载 cc-herdr-dispatch-topic，按提示运行 `python3 $HD takeover --batch <批次目录>`，读取说明、摘要和决定记录；暂停的 Topic 保持暂停。没有批次时运行 `topic takeover --topic <id>`；遇到 `OWNER_LIVE`，先在面板“换负责人”，或在你明确确认后加 `--force`。命令输出和职责拒绝码见 [shared/herdr-takeover-topic.md](shared/herdr-takeover-topic.md)「接手 Topic」及 [shared/herdr.md](shared/herdr.md)「Topic 与 Task」。

## 导出导入 Topic

在本机空间里，打开 Topic 摘要，点顶部“导出 Topic”，选位置保存为 `<标题>-topic.md`。文件包含讨论、Task 结论、遗留问题、未答待决项、backlog 和最新整理稿；不含项目代码、制品本身、终端、空间和密钥。本机绝对路径会收成文件名，已知格式的疑似密钥会移除；面板提示移除处数，发出前可以再看一眼。

另一台电脑上，在标题栏“⋯”菜单里点“导入 Topic”，选择 `-topic.md` 文件。面板新建同名 Topic，导入未开工的草稿和 backlog；已完成、已放弃和进行中的 Task 留在导入文件里作为只读历史。时间线显示“导入自 <原标题>”，点开可读原记录；Topic 默认没有负责人，可随时从面板唤起协调负责人；执行 Task 的 agent 先读完记录，需要代码或制品时向你要。

命令行也可由用户运行 `hd_dispatch.py topic export --topic <id> --out <file> [--repo <ROOT>]`（输出 `EXPORTED=`、`REDACTED=`）和 `hd_dispatch.py topic import --file <file> [--repo <ROOT>]`（输出新 `TOPIC=`）。版本、JSON 或引用无效时返回 `FAILURE=IMPORT_INVALID`，不留下新 Topic 目录。文件格式见 [shared/herdr-portable.md](shared/herdr-portable.md)「导出导入 Topic」。

## 主 agent 交接

主 agent 可以一次交出它在当前仓库控制的全部未完成运行和负责的 Topic，由另一个能加载这套 skill 的 agent（Claude Code、Codex 等）接着做，正在跑的子 agent 不受影响。对原 agent 说“准备交接”、面板“换负责人”、面板 Task“交接”都会生成批次，新 agent 都用 `takeover --batch` 接手：

- **触发**：你在对话里说"准备交接"；或主 agent 所用账号的某个额度窗口（5 小时、7 天等）超过 90%（`CC_HD_HANDOFF_AT` 可改）时，它会先问你要不要交接，你同意才开始。不论主 agent 是 Claude Code 还是 Codex 都会提示：`hd_dispatch.py wait`/`collect` 每次都检查，Claude Code 另有 hook 在工具调用后检查。每个窗口重置前只问一次。
- **额度从哪来**：先问本机 magpie（网关 `127.0.0.1:3425`，不通时后台跑 `magpie quota --json`），按该服务最近一次实际使用的账号算；没有 magpie 时，Codex 用它会话日志里的 `rate_limits`；都没有就不显示、不检查。面板上每个运行中或暂停的运行卡片头下面有一行「main agent · Claude Code · pro　5h 50%　7d 20%」，按主 agent 终端当前实际跑的程序选订阅（Codex 就显示 Codex 的），≥70% 黄、≥90% 红，悬停看重置时间和来源，约 30 秒刷新一次。`python3 shared/scripts/hd_usage.py quota codex` 可以看当前读到的值。
- 主 agent 停止开始新工作，写一份覆盖各 Topic、Task 和运行的非空总说明，运行一次 `python3 $HD handoff --all --notes <总说明文件> [--why manual|usage]`。本终端控制的子运行、跨 Topic 的运行、暂停和停止的未完成运行一并交出，已完成与归档运行除外；只有 Topic、没有运行时也能交接。各运行留交接包，Topic 记 `release`，总说明保存在批次的 `notes.md`。
- 主 agent 把输出里的提示词原样贴给你后停下。你在 herdr 里新开终端启动接手的 agent，发这段提示词。新 agent 运行 `python3 $HD takeover --batch <批次目录>`，读 `READ=` 清单，向你复述实际接手范围、进度、待决项和下一步，经你确认后继续。运行处于交接状态时，面板“复制提示”优先复制其批次提示。
- 输出用 `RUN_ADOPTED=`、`TOPIC_ADOPTED=` 确认成功项；`SKIPPED_RUN=`、`TOPIC_SKIPPED=` 说明范围已由别人接手或发生变化；运行交接不更换 Topic 负责人，换负责人只交接 Topic。`BATCH_CLOSED` 时核对最新批次提示。原 agent 对已交出的运行和 Topic 再操作会被拒绝。
- 有用户同意的接手成功后，原 agent 已交出全部时自动用 `hc kill` 结束其程序，终端保留可翻看，不再收到子 agent 通知。新子 agent（含 handover、重试或恢复后重开）带 `--outlive-parent`，不会随原主 agent 结束。`OLD_MAIN=<终端>\t<状态>\t<说明>` 的 `stopped` 表示已结束；`waiting` 表示已提醒，等旧版 `die_with_parent=true` 子 agent 结束后再停；`kept` 表示仍有其他运行、Topic 或接手范围外的活子 agent，只提醒；`notified` 表示暂不能确认可安全结束，已尝试提醒。待停止记录在 `.cc-dispatch/handoffs/stops.json`，接手者之后的 `wait`、`collect` 和 `takeover` 会复查；原终端已退出或 `argv` 改变时只删记录。shell、已退出或接手者自己的终端不处理；无同意记录的接手不结束终端。单运行 `adopt`/接手 `handoff`、有效 release 的 Topic 接手和用户同意的 `--force` 同样适用。
- 不交接了：让原主 agent 运行 `python3 $HD handoff --cancel --batch <批次目录>`，撤销尚可恢复的运行和 Topic 同意记录；已被接手的工作保持归接手者。

细节见 [shared/herdr-handoff.md](shared/herdr-handoff.md)「主 agent 交接」及 [shared/herdr-takeover-run.md](shared/herdr-takeover-run.md)「接手运行」。

## 意外中断后恢复

herdr 或机器重启、终端被误关时，没正常结束的子 agent 在面板上标为"已中断"（`lost`），面板只提示，不自动处理。经你同意后主 agent 运行 `hd_dispatch.py recover`：子 agent 能续上原会话就续上，续不上就开新会话读原任务卡接着做；恢复后运行先处于暂停，主 agent 收一遍现状、你确认后再 `resume`。主 agent 自己也没了时，`recover` 会给出续上原主 agent 会话的命令，以及交给新主 agent 的交接包和提示词。

## 新会话接手没做完的运行

主 agent 的会话不在了（终端被关、程序退出、herdr 重启），运行还没做完时，开一个新会话接着做，不用记命令：

- **面板**：这样的运行卡片头下有一行「主 agent（…） 已经不在了」和 **复制接手提示** 按钮。在 herdr 里新开终端，启动 Claude Code、Codex 或 Antigravity（Codex 用 `codex --sandbox danger-full-access`，Antigravity 用 `agy --dangerously-skip-permissions`），粘贴复制的提示词。
- **Task 交接**：Task 标题行、摘要图标旁有 **交接** 按钮，交接中的运行和已完成的 Task 也能使用；已完成的 Task 先读结论、等你决定下一步，再开始做时重新打开。选一个 agent 新开标签页或复制提示，确认后面板以用户身份运行 `python3 $HD release --run $RD`，从 `PROMPT=` 文件取统一提示，新 agent 运行 `python3 $HD takeover --batch <批次目录>`。这次只交出该运行及其 Task，Topic 负责人保持不变。原主 agent 可能仍在线，也可能已经没额度或无响应，都不需要它先做任何动作。接手者自己读 `state.json`、`log.md`、`agents/` 回报、worktree、git 现状和 Topic 记录，整理进度与接手范围，复述后等你确认；接手后原 agent 再操作会被拒绝。Task 行的执行者图标显示「原来的 → 现在的」，悬停可看交接次数。
- **直接说**：在新会话里说"用 cc-herdr-dispatch-dev 接着之前的运行"（research、review 同理）。skill 运行 `hd_dispatch.py runs` 列出本仓库没做完的运行，问你接哪个。
- 没有批次提示时，新主 agent 运行 `python3 $HD takeover --run $RD`：一步恢复中断的子 agent 并接手，恢复过的运行先处于暂停，再向你复述现状，你确认后才继续。遇到 `MAIN_LIVE` 或 Topic 的 `OWNER_LIVE` 时，它会告诉你可以对原 agent 说“准备交接”，或在面板交接取得批次提示；只有你明确同意直接接手时，才给原单运行或单 Topic 命令加 `--force`。
- 新旧主 agent 是什么程序都可以（Claude Code、Codex、Antigravity 等）。主 agent 程序登记在 `hd_dispatch.py` 的 `MAIN_AGENTS` 里（会话变量、续上原会话的命令）；没登记的程序照样能接手，只是不给续上原会话的命令。
- 主 agent 给出最终结论时用 `topic finish` 同步 Task 结论、产物与 `state.json.finished`，追加 Topic 摘要并向本 Topic 信箱发完成通知；这样的运行不再出现在 `runs` 和面板的接手提示里。接手运行只改变 Task 的控制者，Topic 负责人保持不变。

## 子 agent 派给谁

由派发表 `config/dispatch.json` 决定，每次派发都重新读它，改完即生效：

- `agents`：每个子 agent 的默认模型和推理档位（Codex 用 `-m` 和 `model_reasoning_effort` 启动，Claude Code 用 `--model`、`--effort`，Antigravity 用 `--model <模型>-<档位>`）。
- `tasks.<类型>.roles`：每类运行里各角色派给哪个 agent，可单独写 `model`、`effort`；`fallback` 是不可用时的替补：另一个 agent、`skip`（跳过这个角色）或 `ask`（问用户）。
- skill 里派发只写 `run --role <角色>`；用户点名时才加 `--agent`/`--model`/`--effort` 覆盖这一次。
- 派 agy 前检查 agy 是否装了、`agy models` 里有没有该模型（缓存 1 小时）、magpie 读到的 Gemini 额度窗口是否用完；不行就按替补处理，输出 `FALLBACK=<原>→<替补> why=…`、`ROLE_SKIPPED` 或 `AGENT_UNAVAILABLE`。运行中途因额度、登录、模型不可用停下或退出、又没交合格回报的子 agent，替补是另一个 agent 时 `wait`/`collect` 自动移交给它接着做（同一任务和回报，下一轮）。
- `limits.workers`：所有仓库、所有 Topic 合计同时工作的子 agent 上限（8）。满了时 `run` 排队并输出 `QUEUED=`、`POSITION=`，轮到时 `wait` 输出 `WAIT=slot`、`SLOT=<调用名>`；队列在 `~/.cc-dispatch/queue.json`，面板在该 Task 下显示“排队第 N 位”。
- `owner`（每类 Task 的主 agent）目前只能是 `claude`；`gate`、`next` 由后续的 Topic 流程使用。
- 面板标题栏“⋯”菜单里的“子 agent 模型”可直接改各 agent 的默认模型和档位，以及每个角色派给谁、替补、单独的模型和档位；保存时按派发表规则校验，编辑期间文件被别处改过就不覆盖（`hd_dispatch.py table` 读出、`table --save JSON --base 版本` 写回）。

agy 子 agent 没有 Codex 的沙箱（弱隔离），只读调用只靠任务文件的规则约束。

## 子 agent 的权限

Codex 子 agent 的三种模式都用它的 `workspace-write` 沙箱，靠工作目录区分能写哪里（agy、Claude Code 子 agent 只靠任务文件的规则）：

- **read**：在 `/tmp/cc-dispatch/<run>/<call>/` 里运行，仓库或 worktree 只能读不能写。
- **write**：在指定 worktree 里运行，改动只落在那里；终端不联网。
- **net**：同 write，但终端能联网，只给确实要装依赖或访问外部接口的任务用。

所有模式都能用网页搜索。回报统一写到 `/tmp/cc-dispatch/` 下，这是沙箱在工作目录之外唯一能写的地方。子 agent 不能运行 `hc`，所以完成与否由 Claude 一侧的 `hd_dispatch.py wait` 根据 herdr 的状态判断。

`/tmp/cc-dispatch` 是一个 git 仓库，Codex 的"信任此目录"只需在这里确认一次；仓库首次派发时的信任确认由脚本自动完成。

## 安装

前提：

- [herdr](https://herdr.dev/)，带 herdr-core（`hc` 在 PATH 上）；要面板的话还需要 Herdr app
- Codex CLI，已 `codex login`
- 可选：Antigravity CLI（`agy`，已登录），research 默认派它、review 用它做旁路审查；没有时这两处自动用 Codex / 跳过旁路
- Python 3、git
- 可选：[magpie](https://usemagpie.ai)，面板上的主 agent 额度和额度交接提醒靠它（没有时 Codex 退回读会话日志，Claude Code 不显示）

步骤：

```sh
# 1. 克隆。skill 链接指向这个目录，装好后别移动或删除它
git clone git@github.com:caronyan/cc-dispatcher.git ~/cc-dispatcher   # 或 https://github.com/caronyan/cc-dispatcher.git
cd ~/cc-dispatcher

# 2. 安装（可重复运行）
./install.sh

# 3. 在 ~/.zshrc 里加一行（见下文），然后开新终端
echo 'source ~/cc-dispatcher/shared/herdr-shell.zsh' >> ~/.zshrc
```

4. 新开一个 Claude Code 会话，检查：装了 Herdr app 时打开 `herdr-cc-dispatch` layout，右侧有 cc-dispatch 面板。

更新：`git pull && ./install.sh`。skill 是软链接，pull 后即生效；面板 mod 是复制的，要重跑 `install.sh` 才会刷新。

`install.sh` 做的事：

它建这些软链接：

- `~/.claude/skills/cc-herdr-dispatch-*` → `skills/` 下对应目录
- `~/.codex/skills/cc-herdr-dispatch-*`（以及 `~/.codex-api/skills/`，存在时）→ 同上，让 Codex 也能作主 agent 加载这组 skill。Codex 作主 agent 要能运行 `hc`、建 worktree、写 `/tmp/cc-dispatch`，需用 `codex --sandbox danger-full-access` 启动；工具上的差异见 [shared/herdr-other-agents.md](shared/herdr-other-agents.md)「不是 Claude Code 时」
- `~/.gemini/config/skills/cc-herdr-dispatch-*`（存在 `~/.gemini` 或装了 `agy` 时；`AGY_SKILLS_DIR` 可改）→ 同上，让 Antigravity（`agy`）作主 agent。子 agent 也可移交给 agy（`handover --to agy`，弱隔离，任务和规则从命令行 `-i` 传入；模型见派发表）

早先版本在 `~/.config/herdr-core/templates/` 下建的 `cc-hd-*.md` 模板链接会被移除。

装了 Herdr app（`~/.config/herdr-app`）时，还会复制 `herdr/cc-dispatch/mods/cc-dispatch` 到 `mods/`（Herdr 不跟随软链接加载 mod 图标；复制品带 `.cc-dispatcher` 标记，重跑会刷新），并链接 `herdr-cc-dispatch` layout。

还会在 `~/.claude/settings.json` 里加上用量检查（先备份为 `settings.json.bak-cc-dispatch-<时间>`）：一个 PostToolUse hook，Claude Code 作主 agent 时额度过阈值就让它先问你要不要交接（只针对某个模型的窗口，如 `7d Fable`，只在用那个模型时算）。不再加状态栏；早先版本加过的会被拿掉，原来的状态栏命令（及 `refreshInterval`）原样恢复。上下文占用不显示，也不触发交接。不想要时安装前设 `CC_HD_NO_USAGE_HOOK=1`，或之后运行 `python3 shared/scripts/hd_usage.py settings --remove`。

已存在的同名普通文件不覆盖。新开一个 Claude Code 会话后生效。

子 agent 状态由 herdr 管理，herdr 里不需要 Claude Code 的进度类 mod。在 `~/.zshrc` 里加一行：

```sh
source ~/cc-dispatcher/shared/herdr-shell.zsh   # 换成你克隆的路径
```

之后在 herdr 终端里（`HC_TERMINAL_ID` 有值）启动 `claude` 时，会清空 `CLAUDE_CODE_PLUGIN_DIRS`，不加载其中的 mod；herdr 之外不受影响。

面板和脚本新开的 Claude Code 带 `--settings`，只保留派发 skill 的说明，其余 skill 只列名字，文件在 `~/.cc-dispatch/claude-main-settings.json`。

在 herdr 终端里启动 Claude Code，然后：

```
/cc-herdr-dispatch-research <问题>
/cc-herdr-dispatch-review <方案文件 | diff>
/cc-herdr-dispatch-dev <方案文件>
/cc-herdr-dispatch-fix <问题描述>
/cc-herdr-dispatch-test <范围 | full>
/cc-herdr-dispatch-retro [仓库路径]
```

改了这个仓库之后跑测试（面板测试要 Node.js）：

```sh
node --test herdr/tests/*.test.mjs
cd shared/tests && env -u HC_TERMINAL_ID CLAUDE_CODE_SESSION_ID=fixture-session python3 -B -m unittest discover -p 'test_*.py'
```

`shared/scripts/hd_usage.py` 是装进 `~/.claude/settings.json` 的全局 hook，本机每个 Claude Code 会话的每次工具调用都会运行它，改它之后务必先跑 `shared/tests/test_hd_usage.py`。改了面板要重跑 `./install.sh`。

卸载：`python3 shared/scripts/hd_usage.py settings --remove`，删除上面这些软链接，以及 `~/.config/herdr-app/mods/cc-dispatch`、`layouts/herdr-cc-dispatch.*`。
