---
name: cc-herdr-dispatch-report
description: "herdr 内的汇报：把 Topic 里已有的结论和产出（调研、方案、测试、开发结果）改写给特定读者看，输出本地单页 HTML 或飞书文档，图用手写 SVG 或飞书原生画板；一个写手起草，一个读者挑刺，Claude 定稿。只在 herdr 终端里（HC_TERMINAL_ID 有值），且用户点名用 cc-herdr-dispatch-report、负责人或面板派发请求，或父运行按 shared/herdr.md「skill 之间的调用」用 --parent 调用时执行"
user-invocable: true
argument-hint: "[汇报给谁、为什么 | 素材路径] [--topic <id> --task <tid> [--request <rid>]] [--parent .cc-dispatch/<run>] [--approved <用户的批准>]"
---

## 角色

你是**主编**：定读者、目的和提纲，派一位**写手**（角色 `writer`）起草，再派一位**读者**（角色 `reader`，默认与写手是不同的模型）从受众角度挑刺，最后由你定稿。汇报不查新东西、不改代码：内容全部来自 Topic 里已有的结论和产出；缺的事实写成"待补"，不编。

`$SKILL_DIR` 指本文件所在目录。**开始前先读 [shared/herdr.md](shared/herdr.md)「herdr 派发通用约定」，再读 [shared/herdr-dispatch.md](shared/herdr-dispatch.md)「herdr Task 派发与回报」**。

## 运行状态

`$ROOT` 取 git 仓库根目录，不在仓库内时取当前目录。运行目录 `$RD=$ROOT/.cc-dispatch/report-$RUN/`（在仓库内时把 `.cc-dispatch/` 加进 `.git/info/exclude`）：

```
state.json         读者、目的、格式（format：html | feishu）、素材清单、发布去向（shared_with）
outline.md         提纲和图表清单
report.html        定稿（html 格式）
report.md          定稿正文（飞书格式），report-link.md 记文档链接
agents/            hd_dispatch.py 的调用记录（writer、reader）
```

## 流程

### 0. 准备

主 agent 不是 Claude Code 时，读 shared/herdr-other-agents.md「不是 Claude Code 时」。遇到 `FAILURE=`、`lost` 或需要 `recover` 时，读 shared/herdr-failures.md「调用失败」「中断后恢复」。续跑、接手运行或需要 `takeover` 时，读 shared/herdr-takeover-run.md「接手运行」。

按 shared/herdr-dispatch.md「派发」运行 `probe`。建好 `$RD` 后运行 `python3 $HD topic start --run "$RD"`，把收到的 `--topic`、`--task`、`--request`、`--parent`、`--approved` 及其值原样追加；`--topic`、`--task`、`--parent` 都没收到时，先按 shared/herdr.md「归到哪个 Topic」用 `topic list` 选 Topic；没有 `--task` 时加 `--title "<汇报标题>"`。拒绝码按 shared/herdr.md「准备时绑定」处理。带 `--task` 时把 `DETAIL` 按 JSON 解码作为要求。

Task 说明带导入讨论，或需要导出导入 Topic 时，读 shared/herdr-portable.md「导出导入 Topic」。遇到面板细化、建草稿、依赖阻挡、放弃或清理申请时，读 shared/herdr-topic.md「面板细化」「建草稿与下一步」「Task 依赖与阻挡」「清理与放弃」。

**素材**：`python3 $HD topic inputs` 列出的上游结论和产出；要求里点名的其他 Task，用 `topic peers` 找到它们的产物。

### 1. 定读者、目的和格式

从要求和素材里整理出：

- **读者**：团队、领导、客户……他们已经知道什么、最关心什么；
- **目的**：分享方案收集意见 / 汇报测试方案 / 结项交付 / 同步调研结论……读完希望他们做什么。

**每次都问输出格式**（读者或目的说不清时一起问）。按 shared/herdr.md「待决项」写一条 `decision`（id `format`），`context` 写读者、目的和素材的简述；选项 `html`「本地单页 HTML：一个文件，浏览器直接打开」、`feishu`「飞书文档：建在你的飞书云空间，图用原生画板」；同时用 AskUserQuestion 问。推荐：要发给团队在飞书里看、评论的推荐飞书；自己看或临时演示的推荐 HTML。`command -v lark-cli` 找不到时推荐 HTML，并在飞书选项里写明"需要先装好并登录 lark-cli"。答复后 `ask --resolve format`，把格式记进 `state.json.format`。

### 2. 提纲

写 `outline.md`：

- 开头一段**结论**：读者只看这一段，也知道要点和要他们做什么；
- 按读者关心的顺序排 3 到 6 节，每节一句话写要让读者明白什么、用哪份素材；
- **图表清单**：哪些内容画成图（架构、流程、时序、实体关系、时间线、对比），每张写清画什么、节点和关系从哪份素材来；
- 不放什么：实现细节和过程信息（skill 名、Task 编号、子 agent 分工）一律不进汇报。

### 3. 起草

按 [references/writer.md](references/writer.md) 写 `$RD/writer-prompt.md`，派写手：

```bash
python3 $HD run --run $RD --call writer --mode read --role writer \
  --dir "$ROOT" --schema "$SKILL_DIR/references/draft.schema.json" --prompt $RD/writer-prompt.md --title "汇报起草"
```

写手把草稿写进自己的回报目录（`REPORT=` 所在目录）：html 写单个 `report.html`；飞书写 `report.md` 加每张图一份 `diagram-<n>.svg`（画板的蓝本）。按 shared/herdr-dispatch.md「等待与回报」启动 `wait`。

收到 `WAIT=message`、`MESSAGES_UNACKED=`、`[cc-dispatch 跨 Topic]`，或工作会影响别的 Topic 时，读 shared/herdr-cross-topic.md「跨 Topic 协同」。用户说交接、收到额度交接提醒或 `RUN_CONTROL=handoff` 时，读 shared/herdr-handoff.md「主 agent 交接」。

### 4. 读者挑刺

写手交稿后，按 writer.md 的"读者提示"写 `$RD/reader-prompt.md`，派读者：

```bash
python3 $HD run --run $RD --call reader --mode read --role reader \
  --dir "<写手的回报目录>" --schema "$SKILL_DIR/references/critique.schema.json" --prompt $RD/reader-prompt.md --title "读者视角审稿"
```

逐条处理它的意见：看不懂的改写，缺数据的从素材里补（素材里也没有就标"待补"），结论不清的重写开头。改动小就自己改；改动多就 `send` 给写手返工一轮。之后 `cleanup` 两个子 agent。

### 5. 定稿

**本地单页 HTML**：

- 一个自包含文件：样式写在页内，不依赖外部脚本；浅色、深色都可读；手机宽度不出现横向滚动。
- 图一律用内联 SVG 手画，文字可选中，颜色用页面的颜色变量。不用 mermaid 等要脚本渲染的格式，不放截图代替图。
- 放到 `$RD/report.html`，用 ego-browser 打开 `file://` 地址检查一遍，宽屏、手机宽度、深浅色各看一次：图不重叠、不溢出，中文不乱码。

**飞书文档**（先读 lark-shared，再按 lark-doc 和 lark-whiteboard 两个 skill 操作，身份用 `--as user`）：

- 用 lark-doc 在用户的云空间建文档，正文来自 `report.md`。
- 每张图在文档里建一个画板，按 lark-whiteboard 的做法用原生节点画，`diagram-<n>.svg` 只作布局蓝本；不用 mermaid 或 plantuml 写入画板。
- 建好后导出每张画板的预览图看一遍，确认没有重叠、文字完整。
- 文档链接写进 `$RD/report-link.md`。

**两种格式都一样**：开头就是结论；能用一张图说清的不用三段字；每节只讲一件事；数字和日期都来自素材，能对上出处。

### 6. 分享前确认

文档只建在用户自己的空间里。分享给别人（改权限、发链接到群、发邮件）是对外发消息：写一条 `decision`（id `share`），选项写具体的人或群和方式，以及「先不发，我自己看」，推荐「先不发」；同时用 AskUserQuestion 问。没有用户的确认不分享，分享的去向记进 `state.json.shared_with`。

### 7. 收尾

`--outcome` 已按约定交付汇报填 `done`，只交付部分内容填 `partial`，受阻无法产出汇报填 `blocked`。用户选择暂不分享不影响取值。

运行 `python3 $HD topic finish --run "$RD" --done "<已完成的内容>" --open "<待补的事和建议下一步，没有就不传>" --outcome "<结果>" --line "<格式>汇报《<标题>》：<一句话要点>"`，`--artifact` 带上 `report.html`（或 `report.md` 和 `report-link.md`）与 `outline.md`。最终报告写标题、格式、打开的路径或链接、待补的内容和分享去向。汇报是一条链的终点，不再开下一步。

## 守则

通用守则见 shared/herdr.md「通用守则」。另外：

- 只用素材里的事实；素材里没有的写"待补：<缺什么>"。
- 汇报里不出现过程信息：skill 名、Task 编号、子 agent 分工、"验收""返工"这类词。
