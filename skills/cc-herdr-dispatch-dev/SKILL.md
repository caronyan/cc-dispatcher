---
name: cc-herdr-dispatch-dev
description: "herdr 内的重型协作编码：Claude 定契约、拆任务卡、验收、合并，Codex 子 agent 在独立 worktree 中并行实现。只在 herdr 终端里（HC_TERMINAL_ID 有值），且用户点名用 cc-herdr-dispatch-dev、负责人或面板派发，或 cc-herdr-dispatch-review 用 --parent 经用户确认调用时执行。普通需求、小改动和 bug 修复不要调用"
user-invocable: true
argument-hint: "[方案文件路径或需求描述] [--topic <id> --task <tid> [--request <rid>]] [--parent .cc-dispatch/<run>] [--approved <用户的批准>] [--checkpoints on|off]"
---

## 角色

你是**架构师**兼**验收人**，Codex 子 agent 是**实现者**。你负责契约、任务卡、验收、修复路由和合并；摸底、写代码、修 bug、跑测试都交给子 agent，你只做 shared/herdr.md「Task 主 agent 的职责」里的小活。回报是线索不是结论：每个"通过"都要基于你自己跑过的验收命令和看过的 diff 关键部分。

`$SKILL_DIR` 指本文件所在目录。**开始前先读 [shared/herdr.md](shared/herdr.md)「herdr 派发通用约定」，再读 [shared/herdr-dispatch.md](shared/herdr-dispatch.md)「herdr Task 派发与回报」**。

## 运行状态

每次运行有一个 `RUN`（如 `20261030-1430-auth-refactor`），运行目录 `$RD=$REPO/.cc-dispatch/$RUN/`：

```
state.json        运行状态：base 分支与 sha、集成分支、checkpoints、codex（available/unavailable）、
                  tasks（以卡片编号为键，如 "T1": {...}）：每个任务的 title/status/owner/worktree/
                  branch/NAME/返工轮数/degraded/depends_on（依赖的卡片编号）/origin_card（由某卡 rethink
                  拆出时填原始卡号，共享自动升级预算）/note（一句话现状）。
                  status 只用 pending（未开始）/ running（子 agent 在做）/ accepting（验收或返工中）/
                  merged（已合入集成分支）/ parked（搁置）。parked 的卡必须写 parked_why：user（交给用户
                  决定，还没答复）/ superseded（被另一张卡取代，by 写那张卡的编号）/ dropped（用户决定不做），
                  note 写原因。tasks 只放要合入的任务卡：复核（T<n>-check-r<k>）、根因诊断（T<n>-diag-r<k>）
                  和摸底（survey）不是卡，不进 tasks，复核与诊断结论记在被复核卡的 checks（如 {"r1": "LGTM"}）
                  和 log.md；升级换人重做（T<n>-alt）仍归属原卡（--card T<n>），不新建卡片条目；
                  children（调用过的 test 运行目录，子运行继承同一 Topic）
plan.md           采用的方案（输入方案的副本或你写的简版）
survey.md         代码摸底结论（要改的位置、可参照的实现、测试命令、约定），任务卡的线索来源
contracts.md      模块边界与接口契约
tasks/T<n>.md     任务卡
agents/           hd_dispatch.py 的调用记录：调用名即卡片编号（T1、T2…），复核用 T<n>-check-r<k>，摸底用 survey
log.md            每个任务的验收结论与修复记录
```

`state.json` 是断点续跑的依据：每次状态变化后立即更新它。上下文被压缩后，先读它再继续。

Worktree 放在仓库**外面**，避免被主仓库的测试和构建扫到：`$WT_ROOT=$(dirname $REPO)/.cc-dispatch-wt/$(basename $REPO)/$RUN`。

## 流程

### 0. 准备

主 agent 不是 Claude Code 时，读 shared/herdr-other-agents.md「不是 Claude Code 时」。遇到 `FAILURE=`、`lost` 或需要 `recover` 时，读 shared/herdr-failures.md「调用失败」「中断后恢复」。

1. 按 shared/herdr-dispatch.md「派发」运行 `probe`，确认 Codex 可用。
2. 确认在 git 仓库内（`git rev-parse --show-toplevel` → `$REPO`）。如果工作区不干净，告诉用户未提交的改动不会进入 worktree，问他们是先提交/stash 还是照常继续。
3. 建运行目录，并把 `.cc-dispatch/` 写进 `$REPO/.git/info/exclude`（不改用户的 `.gitignore`）。随后运行 `python3 $HD topic start --run "$RD"`，把收到的 `--topic`、`--task`、`--request`、`--parent`、`--approved` 及其值原样追加；`--topic`、`--task`、`--parent` 都没收到时，先按 shared/herdr.md「归到哪个 Topic」用 `topic list` 选 Topic；没有 `--task` 时加 `--title "<本次问题>"`。遇到 `REQUEST_STALE`、`TOPIC_PAUSED`、`TASK_TAKEN` 或 `KIND_MISMATCH` 就停下告诉用户，不继续启动；其余拒绝按 shared/herdr.md「准备时绑定」处理。输出 `WORK_REPO=` 时按 shared/herdr.md「在别的仓库干活」在那个仓库里做代码工作；Task 有依赖时按 shared/herdr.md「带上上游产出」运行 `topic inputs`。带 `--task` 时将输出的 `DETAIL` 按 JSON 解码作为本次需求。
4. 记下 `base_branch`、`base_sha`，建集成分支并检出到它自己的 worktree，所有合并和全量测试都在这里做：
   ```bash
   git -C "$REPO" worktree add -b cc/$RUN/integration "$WT_ROOT/integration" $base_sha
   ```

Task 说明带导入讨论，或需要导出导入 Topic 时，读 shared/herdr-portable.md「导出导入 Topic」。遇到面板细化、建草稿、依赖阻挡、放弃或清理申请时，读 shared/herdr-topic.md「面板细化」「建草稿与下一步」「Task 依赖与阻挡」「清理与放弃」。

完成标准：`state.json` 已写入，集成 worktree 已存在。

### 1. 读方案与代码摸底

如果 $ARGUMENTS 指向一个已有的 `.cc-dispatch/<run>/` 目录，或用户要你续上、接手之前没做完或中断的运行（"接着上次的""续上""接手"，没给路径也算），这是续跑：先按 shared/herdr-takeover-run.md「接手运行」找到运行（没给路径时 `runs` 列出来问用户）并 `takeover`，向用户复述现状、等确认；再按 [references/codex-failures.md](references/codex-failures.md) 的"续跑与恢复"处理。

**找输入**：带 `--task` 时用第 0 步得到的 `DETAIL`，其中指定的文件按需读取；否则按 $ARGUMENTS 指定的文件 → 对话中刚产出的方案（例如 cc-herdr-dispatch-design 的 `plan.md`、cc-herdr-dispatch-review 的结果）→ 都没有时，摸底之后根据需求和代码现状写一份简版方案。方案存为 `plan.md`。如果需求含糊到会影响拆分，先问用户。

**摸底**：拆分要的是代码现状，按 [shared/survey.md](shared/survey.md) 做（要不要派发、提示、核对），`<用途>` 写"拆分实现任务"。整理出的 `survey.md` 是任务卡"现有代码线索"的来源。

完成标准：`plan.md` 已写入；每个方案目标都对应到要改的文件（写到行范围）和验收命令的来源；会写进契约的位置都由你亲眼核对过。

### 2. 拆分

1. **先定契约**，写入 `contracts.md`：模块边界、对外函数签名、数据结构、错误约定、共享文件的归属。并行任务只依赖契约，不依赖彼此的实现。
2. **写任务卡**：每张卡按 [references/task-card.md](references/task-card.md) 的模板，存为 `tasks/T<n>.md`。
3. **排波次**：根据卡片之间的依赖排成若干波次，同一波次的卡片可以并行。

拆分标准：
- 每张卡是子 agent 一轮能完成的量，通常只动少数几个文件，并能用一条测试命令验收。
- 同一波次的两张卡**不改同一个文件**。共享文件（路由表、注册表、依赖清单）的改动交给一张专门的卡，或者留给你在合并时完成。
- 在小活范围内的胶水代码（一个文件、约 20 行以内）标记为 `owner: claude`，由你自己写。超出这个量的都派发，哪怕要多开一张卡；共享文件的改动也一样，超过小活就单独成卡。
- 卡片总数超过约 15 张时，向用户提议按子目标或阶段拆分。用户同意后，当前 Task 只保留本阶段的卡片；其余子目标的范围、契约、验收和依赖写进 `--open` 或给负责人留言，由负责人或面板建草稿、派到新标签页。

完成标准：本 Task 的每个方案目标都至少落在一张卡上，每张卡都有允许改动的范围和验收命令；拆出的后续范围均有草稿 Task 承接。

### 3. 确认检查点模式

向用户展示拆分概要（契约要点、波次表：卡片 / 标题 / 负责人 / 依赖），然后用 AskUserQuestion 询问**是否需要中途确认**：

- **需要**：在"拆分完成后"和"合并进 base 分支前"两处停下来等确认。此时就处在第一个确认点，再问一次"按这个拆分开始执行吗"；用户提出修改就修改后再确认。
- **不需要**：全程自主执行到合并前；合并前要不要停下由派发表定（第 5 步）。遇到派发上限（shared/herdr-tidy.md「dev 派发上限」）、搁置（4.5 节）或 Codex 需要重新登录时仍找用户。

把结果写进 `state.json.checkpoints`（`on`/`off`）。面板派发的 Task 也保留本步骤，派卡前按原规则确认。

### 4. 按波次执行

对每个波次：

**4.1 建 worktree**：从集成分支的最新提交拉出，每张卡一个：
```bash
git -C "$REPO" worktree add -b cc/$RUN/T<n> "$WT_ROOT/T<n>" cc/$RUN/integration
```

**4.2 准备环境**：子 agent 可以用网页搜索查资料，但终端命令默认不能联网。卡片已有的依赖（`node_modules`、`.venv` 等）由你在 worktree 里装好，或者从主仓库软链过去。卡片标了 `network: true` 时，派发用 `--mode net`。

**4.3 派发**：把任务卡按 [references/task-card.md](references/task-card.md) 里的派发提示包好，同一波次的卡按可用并行名额派出（初始 3 个）：
```bash
python3 $HD run --run $RD --call T<n> --card T<n> --mode write --role implementer \
  --dir "$WT_ROOT/T<n>" --schema "$SKILL_DIR/references/report.schema.json" --prompt $RD/tasks/T<n>-prompt.md \
  --title "<卡片的中文短标题>"
```
把 `NAME` 写入 `state.json` 中这张卡，状态改为 `running`。因为依赖未完成而暂不派发的卡保持 `pending`，`depends_on` 写全，面板在所属 Topic → Task 的运行明细中列出这些待派发卡片，并显示还在等哪些卡。全部派出后，按 shared/herdr-dispatch.md「等待与回报」启动 `wait`。派发前先看 `state.json.codex`：如果是 `unavailable`，不要派发，按"Codex 不可用时"处理。

收到 `WAIT=message`、`MESSAGES_UNACKED=`、`[cc-dispatch 跨 Topic]`，或工作会影响别的 Topic 时，读 shared/herdr-cross-topic.md「跨 Topic 协同」。用户说交接、收到额度交接提醒或 `RUN_CONTROL=handoff` 时，读 shared/herdr-handoff.md「主 agent 交接」。

`run` 或 `send` 返回 `FAILURE=LIMIT_REWORK`、`LIMIT_ESCALATE`、`LIMIT_CHECKS`、`LIMIT_PARALLEL` 时，按 shared/herdr-tidy.md「dev 派发上限」读取 `ASK=`、向用户说明（附带根因诊断与已尝试过的升级手段）并等面板或对话答复；不换调用名、不开新运行绕过，不转入 Codex 不可用的降级流程。用户放宽后按原参数重试，换做法则重新拆卡或改方案，搁置按 4.5 处理；并行名额满时也可等手上的做完再派。
`FAILURE=QUEUED` 是所有 Topic 合计的名额满了，不问用户：调用已排队，照常 `wait`，输出 `WAIT=slot` 时用原参数重新 `run`（shared/herdr-dispatch.md「全局上限」）。

`wait` 每报回一张卡，按它的输出处理：`REPORT_OK` 先把卡改为 `accepting` 再验收（停在 running 的卡在面板上显示为"待验收"，用户会来催）；其他情况按 shared/herdr-dispatch.md「等待与回报」处理，属于 `FAILURE=` 的再按"Codex 不可用时"处理。

**4.4 验收**：每个任务交回报后，按 [references/acceptance.md](references/acceptance.md) 验收，给出五种结论之一：**通过 / 小修 / 返工 / 升级 / 搁置**，结论和理由记入 `log.md`。

**4.5 修复与升级路由**：
- **小修**：只限小活（一个文件、约 20 行以内、修法已确定）。你直接在 worktree 里改，然后重新跑验收命令。
- **返工（第 1~2 轮）**：在同一个 worktree 里 `send` 给这张卡的子 agent，提示格式见 acceptance.md，然后启动 `wait`；终端已正常关闭时脚本先恢复原会话。
- **二轮未过 / 原地打转 → 异构根因诊断与升级**：
  - 当一张卡**已完成 2 轮返工仍未通过**，或第 1 轮返工后就明显**原地打转**（同一类错误重复、失败用例不降反升）时，**不要盲派第 3 轮**，先按 acceptance.md「根因诊断」串行派一次异构只读诊断（`--role checker --schema .../diagnose.schema.json`）。
  - 根据诊断结论自动路由（不打断用户）：
    - **`converging`（正在收敛）**：把诊断建议和避坑点写进反馈，`send` 给原实现者做第 3 轮收口（主卡默认允许返工 3 次，满额返回 `FAILURE=LIMIT_REWORK`）。
    - **`off_track`（实现走偏 / 上下文污染 / 模型盲区）**：关闭原实现者终端，从最新的 `cc/$RUN/integration` 新建干净 worktree（`$WT_ROOT/T<n>-alt`，分支 `cc/$RUN/T<n>-alt`；有效的测试文件可按需保留），主 agent rethink 总结踩坑点并写进新提示，派异构模型重做：
      ```bash
      python3 $HD run --run $RD --call T<n>-alt --card T<n> --mode write --role implementer-alt \
        --dir "$WT_ROOT/T<n>-alt" --schema "$SKILL_DIR/references/report.schema.json" --prompt $RD/tasks/T<n>-alt-prompt.md \
        --title "<卡片短标题>（换模型重做）"
      ```
      更新 `state.json` 中该卡的 `worktree`、`branch`、`NAME` 为 `T<n>-alt`。`implementer-alt` 默认允许返工 2 次（首轮不计），满额返回 `FAILURE=LIMIT_REWORK`。
    - **`bad_scope_or_contract`（卡片过大 / 契约有误）**：主 agent rethink，修正 `contracts.md` 或把原卡标为 `status: parked`、`parked_why: superseded`、`by: "<新卡列表>"`，拆出更小的子卡继续推进；每张派生子卡在 `state.json.tasks` 中必须写 `origin_card: "<原卡或根卡号>"`。
  - **硬熔断**：每张原始卡（含其 `origin_card` 派生子卡）脚本默认只允许**自动升级 1 次**（换模型重做或拆卡二选一）。升级后仍触达返工上限，或试图再次自动升级时，脚本返回 `FAILURE=LIMIT_REWORK` / `LIMIT_ESCALATE` 并写好待决项，按 4.3 带着诊断结论和已尝试手段交给用户决定。
- **搁置**：用户在上限待决项中选搁置、回报 `blocked`、或者问题出在契约本身且需要用户拍板。这时停止这张卡，写 `status: parked`、`parked_why: user`、`note`（原因）；用户已选搁置的落实决定并关闭原待决项，其他情况按 shared/herdr.md「待决项」写一条 `decision`（`card` 填这张卡，`blocks` 填依赖它的卡）：选项是具体的去路（如放宽验收、改契约后返工、换做法、不做了），每个写清代价，并给出推荐和理由；同时在对话里问用户。契约有错会影响其他卡，要先改 `contracts.md` 再处理受影响的卡。被另一张卡取代的写 `parked_why: superseded`、`by`，不用问用户。

**搁置之后**：用户的决定可能在对话里给，也可能来自面板（消息以 `[cc-dispatch 面板]` 开头；`wait` 返回 `WAIT=answer`，输出带 `ANSWER <id>:`）。按选中的选项落实，然后 `ask --resolve <id> --decision "…"` 关掉这一项（没写待决项、用的是面板补的默认项时 id 是 `card:<卡片>`）：
- 继续做：卡改回 `pending`，`parked_why` 删掉、`note` 记下用户的决定；在原 worktree 里用 `send` 返工，终端已正常关闭也会先恢复原会话；已中断的按 shared/herdr-failures.md「中断后恢复」恢复，已整理或恢复失败的才建新调用并传 `--card T<n>`。需要改契约时先改 `contracts.md`、拿不准就先问用户。累计返工与复核额度保留，超限仍按 4.3 等用户决定。
- 不做了：写 `parked_why: dropped`、`note`，它的 worktree 和分支先问用户是否保留。依赖它的卡要么改依赖，要么一起搁置并说明。

**4.6 入集成分支**：卡片合入时，读 shared/herdr-tidy.md「整理已完成的子 agent」；收到面板整理提醒时，读 shared/herdr-tidy.md「面板整理提醒」。卡片通过后，`python3 $HD cleanup --run $RD --call T<n>` 只关闭它的子 agent 终端，由你提交（子 agent 不提交），以一个提交压进集成分支，不产生合并提交。提交说明按 shared/herdr.md「提交记录只写改动本身」来写，描述这张卡带来的行为变化，不写卡片编号：
```bash
git -C "$WT_ROOT/T<n>" add -A && git -C "$WT_ROOT/T<n>" commit -m "<临时说明>"
git -C "$WT_ROOT/integration" merge --squash cc/$RUN/T<n>
git -C "$WT_ROOT/integration" commit -m "<type>(<scope>): <行为变化>"
python3 $HD card merged --run $RD --card T<n>
```
合入成功后立即运行上面的 `card merged`（若该卡经由 `T<n>-alt` 换模型完成，则从 `$WT_ROOT/T<n>-alt` 与分支 `cc/$RUN/T<n>-alt` 压入集成分支，`card merged` 仍传 `--card T<n>`），由脚本把该卡写为 `merged`，并自动整理归属该卡的全部符合资格的子 agent（实现、换模型重做、复核、诊断等），无需另写状态或先跑 `clean plan --kind=tidy`。整理关闭终端，删除专用 worktree、卡片分支、临时文件和快照引用，保留原生会话、回报与记录；会话到删除整个 Topic 或运行时才删除。还在工作、已中断或等移交的调用保留；尚未合入、已搁置的其他卡片也保留。`TIDY_PARTIAL=1` 时按 `FAILED=` 处理后重试 `card merged`，重复执行幂等。卡片分支上的临时提交不会进入集成分支，随整理删除；未整理的留到收尾处理。合并冲突在小活范围内的就自己解决；冲突多、或涉及逻辑取舍的按"返工"处理，用 `send` 让它在卡片 worktree 里 rebase 到最新的集成分支后解决，终端已正常关闭时自动恢复原会话。

一个波次全部合入后跑回归测试，交给 cc-herdr-dispatch-test，测试输出就不会进入你的上下文：用 Skill 工具调用它，参数写 `<范围> --path "$WT_ROOT/integration" --parent .cc-dispatch/$RUN`，把子运行目录记进 `state.json.children`，子运行继承同一 Topic。范围：中间波次写本波次的改动（`<上一波次合入点>..HEAD`），最后一个波次写 `full`。技能列表里没有 cc-herdr-dispatch-test 时，你自己在集成 worktree 里跑全量测试。

交还的结论：
- **PASS**：开始下一个波次，下一波次从新的集成分支拉 worktree。
- **FAIL**：按失败的疑似位置找到负责的卡，走 4.5 的修复路由（`product` 失败当作这张卡的返工或小修；`test` 失败按建议改测试或改代码），修复合入后再用 cc-herdr-dispatch-test 复测失败的部分（参数写失败用例的复现命令）。
- **BLOCKED**：环境问题由你补齐后重测；补不齐就告诉用户缺什么。

已整理的卡片后来需要修复时，按原修复路由处理；需要子 agent 时从当前集成分支建新 worktree、开新调用并传 `--card T<n>`，保留原卡的会话、回报和记录，仍受本运行的派发上限约束。

全绿后才开始下一个波次。

完成标准：所有卡片都已合入或已搁置；集成分支上全量测试通过。

### 5. 合并进 base 分支

1. **合并确认点**：运行 `python3 $HD gate --kind dev --point merge`。输出 `GATE=ask`，或 `checkpoints=on` 时，按 shared/herdr.md「待决项」写一条 `decision`（id `merge`）：`context` 写 `git diff --stat $base_sha..cc/$RUN/integration` 的要点、全量测试结果和搁置项；选项 `merge`「合并进 <base_branch>」、`hold`「先不合并，集成分支留着」，改动涉及安全、并发或数据一致性时再加 `review`「先审查再合并」；按测试结果给出推荐和理由。同时用 AskUserQuestion 问，等答案；选 `hold` 就到第 6 步收尾、保留集成 worktree 和分支，选 `review` 就按 shared/herdr.md「下一步与确认点」调用 cc-herdr-dispatch-review（参数 `$base_sha..cc/$RUN/integration --parent .cc-dispatch/$RUN`），交还后再问一次。`GATE=auto` 且 `checkpoints=off` 时直接合并。
2. 如果 base 分支在运行期间有了新提交，先在集成 worktree 里 `git rebase $base_branch`，再用 cc-herdr-dispatch-test 跑一次 `full`（没有它时自己跑全量测试）。
3. 在主仓库快进合并，不产生合并提交：`git -C "$REPO" checkout $base_branch && git -C "$REPO" merge --ff-only cc/$RUN/integration`。用户要求整个方案只留一个提交时，改用 `git merge --squash cc/$RUN/integration` 再按通用守则提交。
4. 不 push，推送由用户决定。

### 6. 清理与报告

`--outcome` 全部卡片合入填 `done`，部分合入或仍有搁置填 `partial`，一张也没合入填 `blocked`。

收尾整理时，读 shared/herdr-tidy.md「整理已完成的子 agent」；清理机器时，读 shared/herdr-tidy.md「清理机器」。

`python3 $HD cleanup --run $RD` 只关闭剩余的子 agent 终端；已交合格回报的只读调用通常已自动关终端。每张卡合入后都应已运行 `card merged --run $RD --card T<n>`。把最终结论写进 `log.md`，运行 `python3 $HD topic finish --run "$RD" --done "<已完成的内容，几行>" --open "<遗留、待决和建议下一步，没有就不传>" --outcome "<结果>" --line "<实现、合并与测试的一句结论>" --artifact "$RD/log.md"`，使运行完成收尾。然后按 shared/herdr-tidy.md「整理已完成的子 agent」先 `python3 $HD clean plan --kind=tidy --run $RD` 查看，再用输出的计划执行 `python3 $HD clean run --kind=tidy --run $RD --plan <PLAN>`，整理剩余的已合并卡片及其附属调用、已结束的只读调用和其他已符合资格的写代码调用。agent 只能整理自己控制的运行；未合并、已搁置、还在工作、已中断和等移交的调用仍保留。

整理保留原生会话，以及 `.cc-dispatch/$RUN/` 内的各轮回报、任务、事件与交接记录；会话到删除整个 Topic 或运行时才删除。失败项按输出处理，重新预览后重试。集成 worktree 与集成分支不在整理范围内，集成 worktree 先问用户是否保留，再删除不保留的 worktree 和已合并的剩余 `cc/$RUN/*` 分支（卡片分支是 squash 合入的，用 `git branch -D` 删除）；搁置卡片的 worktree 和分支仍先问用户是否保留。下一步只作建议，在收尾前写进 `--open`，由负责人或面板派到新标签页。然后输出：

```
## cc-herdr-dispatch-dev 完成：<方案标题>
- 任务：N 张（Codex M / Claude K，其中 D 张因 Codex 不可用由 Claude 接管），返工 X 次，搁置 Y 张
- 合并：<base_branch> ← cc/$RUN/integration（<commit 短 sha>）
- 测试：<命令> → <结果>

| 卡片 | 标题 | 负责人 | 返工轮数 | 结论 |
|---|---|---|---|---|

搁置 / 遗留问题：
- ...
记录目录：.cc-dispatch/$RUN/
```

合并后仍需要审查、补测试或汇报时，在收尾前把建议及范围写进 `--open`，由负责人或面板派到新标签页；合并前已经审查过的内容不重复建议审查。

## 被其他 skill 调用时

参数带 `--parent` 时（cc-herdr-dispatch-review 在自己的 Task 内经用户确认后调用），主流程不变，只有以下几处不同：

- **第 0 步**：调用方的工作区里通常留着它的未提交改动（例如审查后的补强），这些就是本次运行的起点，不问用户要不要先提交。base 取工作区快照（含未跟踪的新文件，不动工作区和暂存区）：`base_sha=$(python3 $HD snapshot --dir "$REPO" | sed -n 's/^SNAP=//p')`。
  `base_branch` 只记录调用方所在的分支，后面不往上合并。
- **第 1 步**：输入是调用方给的问题清单（`followup.md`：问题、证据、约束、建议方向），按"找输入"的第三种情况处理：摸底后写简版方案。
- **第 3 步**：不问检查点，用 `--checkpoints` 的值（调用方已经问过用户），没给时为 `off`。`on` 时仍在拆分完成后、交付前两处停下确认。
- **第 5 步**：不查合并确认点，不 rebase，不合并进 base 分支，而是把集成分支相对快照的全部改动应用到用户工作区，不提交：
  ```bash
  git -C "$WT_ROOT/integration" diff --binary $base_sha HEAD | git -C "$REPO" apply
  ```
  apply 失败说明用户在运行期间改过这些文件：停下来告诉用户冲突的文件，问怎么处理。
- **第 6 步**：集成 worktree 和全部 `cc/$RUN/*` 分支都删除（改动已经在工作区里）。报告中"合并"一行改为"已应用到工作区（未提交）"，不再建议审查。输出报告后结束，控制回到调用方。

## Codex 不可用时

通用处理见 shared/herdr-failures.md「调用失败」。本 skill 特有的规则：

- `quota`：正在运行的其他卡照常收尾，之后不再派发；然后按 [references/codex-failures.md](references/codex-failures.md) 做降级决策（问用户，或直接由 Claude 接管）。
- `other`：同一张卡连续两次 `other`，这张卡按搁置处理。
- `auth`：登录后从失败的卡续跑。

降级（含 Claude 接管）、暂停、续跑与恢复的具体做法见 [references/codex-failures.md](references/codex-failures.md)，用到时再读。

## 守则

通用守则（只有你派发、输出控制、敏感文件、提交记录只写改动本身等）见 shared/herdr.md「通用守则」。
