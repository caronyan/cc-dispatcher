---
name: cc-herdr-dispatch-design
description: "herdr 内的出方案：以调研结论为输入，两个不同模型的方案员和 Claude 背对背各出备选，对比后推荐，由用户在面板或对话里选定，再写成 dev 能直接拆卡的方案（模块边界、接口、改哪些文件、验收标准）。只在 herdr 终端里（HC_TERMINAL_ID 有值），且用户点名用 cc-herdr-dispatch-design、负责人或面板派发请求，或父运行按 shared/herdr.md「skill 之间的调用」用 --parent 调用时执行"
user-invocable: true
argument-hint: "[要出方案的需求 | 调研结论路径] [--topic <id> --task <tid> [--request <rid>]] [--parent .cc-dispatch/<run>] [--approved <用户的批准>]"
---

## 角色

你是**架构师**：定目标和评估标准、出自己的备选、对比、推荐、写方案。两个子 agent 是**方案员**（派发表里 design 的 `planner` 和 `planner-alt`，默认是不同的模型）：背对背各出 2–3 个备选，让方案的好坏不取决于某一个模型当时的发挥。选哪个方案由用户定，你给出推荐和理由。

`$SKILL_DIR` 指本文件所在目录。**开始前先读 [shared/herdr.md](shared/herdr.md)「herdr 派发通用约定」，再读 [shared/herdr-dispatch.md](shared/herdr-dispatch.md)「herdr Task 派发与回报」**。本 skill 只读用户的代码，不改、不提交。

## 运行状态

`$ROOT` 取 git 仓库根目录，不在仓库内时取当前目录。运行目录 `$RD=$ROOT/.cc-dispatch/design-$RUN/`（在仓库内时把 `.cc-dispatch/` 加进 `.git/info/exclude`）：

```
state.json         需求、输入（inputs）、两个方案员的调用（planners：调用名 → agent/status）、选定的方案（picked）、children
brief.md           目标、约束、非目标、相关模块、上游结论
criteria.md        评估维度，在看到任何备选之前写好
plan.md            选定的方案
agents/            hd_dispatch.py 的调用记录（options-a、options-b，需要摸底时 survey）
```

## 流程

### 0. 准备

主 agent 不是 Claude Code 时，读 shared/herdr-other-agents.md「不是 Claude Code 时」。遇到 `FAILURE=`、`lost` 或需要 `recover` 时，读 shared/herdr-failures.md「调用失败」「中断后恢复」。

按 shared/herdr-dispatch.md「派发」运行 `probe`。续跑（$ARGUMENTS 指向已有的 `.cc-dispatch/design-*`，或用户要你接着之前的运行）按 shared/herdr-takeover-run.md「接手运行」找到运行并 `takeover`，复述现状、等确认后从断点继续。

建好 `$RD` 后运行 `python3 $HD topic start --run "$RD"`，把收到的 `--topic`、`--task`、`--request`、`--parent`、`--approved` 及其值原样追加；`--topic`、`--task`、`--parent` 都没收到时，先按 shared/herdr.md「归到哪个 Topic」用 `topic list` 选 Topic；没有 `--task` 时加 `--title "<本次需求>"`。拒绝码按 shared/herdr.md「准备时绑定」处理。输出 `WORK_REPO=` 时，方案针对的是那个仓库。Task 有依赖时运行 `topic inputs`，上游调研的结论和产物就是主要输入。带 `--task` 时把 `DETAIL` 按 JSON 解码作为需求。

Task 说明带导入讨论，或需要导出导入 Topic 时，读 shared/herdr-portable.md「导出导入 Topic」。遇到面板细化、建草稿、依赖阻挡、放弃或清理申请时，读 shared/herdr-topic.md「面板细化」「建草稿与下一步」「Task 依赖与阻挡」「清理与放弃」。

### 1. 立题

写 `brief.md`：目标（可观察的结果）、约束（必须兼容的、不能动的、时间和成本）、非目标、相关模块（写到路径）、上游结论。上游调研已经回答的不再查；它列为"未解决"的，判断会不会左右方案：会的话按 shared/herdr.md「待决项」问用户，或写成方案的前提。

没有上游调研、需求小而清楚时，按 [shared/survey.md](shared/survey.md) 派一次摸底（`<用途>` 写"出实施方案"），摸底结论就是输入。要查清的事实多、超出一次摸底时，写清事实缺口和 research 建议，记进 `--open` 或给负责人留言，由负责人或面板派到新标签页；本次方案列明尚缺的前提。

### 2. 评估标准

写 `criteria.md`：评估维度（正确性底线、改动范围、可维护性、性能、运维成本、上线风险等，按这次的目标挑）及权重或底线，每条都能追溯到 `brief.md`。在看到任何备选之前定下来，避免被先看到的方案锚定。

### 3. 背对背出备选

按 [references/planner.md](references/planner.md) 写 `$RD/options-prompt.md`，同一份提示同时派给两个方案员：

```bash
python3 $HD run --run $RD --call options-a --mode read --role planner \
  --dir "$ROOT" --schema "$SKILL_DIR/references/options.schema.json" --prompt $RD/options-prompt.md --title "备选方案 A"
python3 $HD run --run $RD --call options-b --mode read --role planner-alt \
  --dir "$ROOT" --schema "$SKILL_DIR/references/options.schema.json" --prompt $RD/options-prompt.md --title "备选方案 B"
```

`planner-alt` 不可用时脚本按派发表跳过（`FAILURE=role_skipped`），只用一个方案员，结论里注明。全部派出后按 shared/herdr-dispatch.md「等待与回报」启动 `wait`。**等待期间你独立列出自己的 2–3 个方案**，写进 `plan.md` 草稿的"方案对比"；写完之前不读方案员的回报。

收到 `WAIT=message`、`MESSAGES_UNACKED=`、`[cc-dispatch 跨 Topic]`，或工作会影响别的 Topic 时，读 shared/herdr-cross-topic.md「跨 Topic 协同」。用户说交接、收到额度交接提醒或 `RUN_CONTROL=handoff` 时，读 shared/herdr-handoff.md「主 agent 交接」。

### 4. 对比与选定

1. 三方方案去重合并成一张对比表，按 `criteria.md` 逐项打分。别人提出而你没想到的方案，先核实可行性：要看的在小活范围内就自己看，否则 `send` 给提出它的方案员，让它给出能证明可行的 `文件:行` 或来源，你只核对证据。
2. 选出推荐方案，理由逐条对应评估维度；再写出"什么情况下该改选另一个"。
3. **选定确认点**：运行 `python3 $HD gate --kind design --point pick`。
   - `GATE=ask`，且方案之间有实质取舍：按 shared/herdr.md「待决项」写一条 `decision`（id `pick`）：每个方案一个选项（`key` 用 `a`、`b`、`c`，`label` 是方案名，`detail` 写要点、代价和风险），`recommend` 是推荐的那个，`why` 写理由；同时用 AskUserQuestion 问，等用户选定。用户选的不是你推荐的，照用户的选择写方案。
   - 只有一个方案满足全部底线、其余都不满足时，直接采用，在结论里写明其余为什么不行。
   - `GATE=auto`：采用推荐方案，在结论里写明备选和改选条件。
4. 选定后 `python3 $HD ask --run $RD --resolve pick --decision "<选定的方案>"`，把选定的方案记进 `state.json.picked`，`cleanup` 两个方案员。

### 5. 写方案

把选定的方案写成 `plan.md`：

```
# <方案名>
## 背景与目标
## 非目标
## 方案对比
| 方案 | 要点 | 优点 | 缺点 | 工作量 | 评分 |
（选定的是哪个、谁定的、为什么；被放弃的为什么）
## 设计
模块边界、接口签名、数据结构、关键流程，落到具体文件路径
## 实施步骤
按依赖排序，每步写改哪些文件、怎么验证
## 验收标准
可运行的命令或可观察的行为
## 风险与回滚
## 未决问题
```

**过度设计检查**：回看设计里有没有为推测性风险加的重型机制、只用一次的抽象、"以后可能用到"的配置项，精简到与已核实的需求相称。

完成标准：每个目标都有对应的设计和验收标准；推荐理由对得上 `criteria.md`；实施步骤细到 cc-herdr-dispatch-dev 能据此拆卡。

### 6. 收尾

`--outcome` 已交付约定的方案和验收标准填 `done`，只完成部分设计填 `partial`，因信息或依赖不足无法形成方案填 `blocked`。

1. `python3 $HD cleanup --run $RD` 结束剩余的子 agent。
2. 运行 `python3 $HD topic finish --run "$RD" --done "<已完成的内容，几行>" --open "<遗留、待决和建议下一步，没有就不传>" --outcome "<结果>" --line "<方案选择或受阻原因的一句结论>" --artifact "$RD/plan.md" --artifact "$RD/brief.md" --artifact "$RD/criteria.md"`。下游的 review、dev、report 经 `topic inputs` 直接读这几份文件。
3. 输出最终报告：

```
## cc-herdr-dispatch-design：<需求>
采用 <方案名>（<用户选定 | 唯一满足底线 | 按派发表自动采用推荐>）：<一句话要点>

### 备选
- <方案名>：<为什么没选；什么情况下改选它>

### 未决
- <问题>：需要 <什么>

方案文件：<plan.md 路径>
记录目录：.cc-dispatch/design-$RUN/
```

4. **下一步**：改动面大或有风险时建议 review 审方案，要和团队分享时建议 report，方案清楚时建议 dev。收尾前把对象、范围、验收和相关方案路径写进 `--open`，由负责人或面板派到新标签页，本终端不开新 Task。带 `--parent` 被调用时，把建议同时写进报告，控制回到调用方。

## 守则

通用守则见 shared/herdr.md「通用守则」。另外：

- 方案员的方案是候选不是结论：进对比表的每个方案，关键可行性都经你核对过证据。
- 用户要求把方案放进仓库（例如 `docs/` 下）时，按仓库已有的文档约定放，正文不出现 skill 名、调用名、子 agent 分工这类流程信息。
