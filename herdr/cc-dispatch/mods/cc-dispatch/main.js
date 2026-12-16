// Topics contain Tasks, and each bound Task shows its run's helpers.
// Only this file imports Herdr: model.js and loader.js are tested under node.
import { View, div, svg, image } from "gpui-kit";
import { v_flex, h_flex, TextView, TextareaState, Textarea, InputState, Input, ScrollHandle, Popover } from "gpui-base";
import { exec, hc, run, spaces, agents, terminals, panes, focused, theme, settings, layout, openOverlay, closeOverlay, readTextFile, knownAgents, checking, notify, props as blockProps } from "herdr";
import { statsKey, callTags, callStage, groupCalls, runStage, FINISHING_STAGES, cardCounts, runCards, cardView, CARD_WORDS, parkedWhy, STAGE_WORDS, splitBySpace, runSpace, repoSpaces, ago, handoffAsks, handoffText, baseName, agentTag, agentLabel, weakIsolation, canHandOver, AGENTS, resultMarkdown, roundsMarkdown, resultDoc, taskDoc, MARKDOWN_LIMIT, controlOps, controlBanner, needsTakeover, mainLive, taskHandoff, canTakeOverTask, takeoverBanner, runQuotaAgent, quotaView, pendingItems, itemLine, answerRecord, answerText, answerWords, failureWord, callLabel, taskGroup, timelineTasks, statsTimelineView, TIMELINE_MORE, taskSource, taskFollowers, nextSteps, nextDraft, requestState, topicDir, topicRepo, topicKey, findTopic, topicTimeline, taskCards, reportGist, orderTopics, parseJSON, parsePurgePlan, parseTidyPlan, dependsState, dependencyText, dependencyChoices, taskRefs, taskBlockRefs, messageGroups, completionNotice, decisionCount, APPROVAL_WORDS, approvalOperation, SAVE_SCRIPT, OPEN_SCRIPT, IMPORT_SCRIPT, discussionName, importPath, discussionPreview, exportNote, importNote, discussionNotice, mainKey, ownerPresence, previousOwner, topicExportName, STICKY_TOPIC_H, STICKY_TASK_H, stickyHeaders, stickySignature } from "./model.js";
import { findRepo, knownRoots, loadPurgeRequest, loadRuns, loadReport, loadTasks, loadDiff, loadEvents, loadStopReport, loadHandoff, loadHandoffPrompt, controlRun, handOver, earlierReports, loadStats, loadBg, loadOutput, loadLive, loadQuota, saveAnswer, topicCmd, loadSummary, loadDecisions, loadOwnerDraft } from "./loader.js";
import { assignTasks, bgView, bgSummary, liveMarkdown, BG_MORE } from "./bg.js";
import { topicTotals, callSpend, fmtTok, fmtDur } from "./stats.js";

const PANEL = "cc-dispatch-panel"; // the layout node the toggle shows and hides
const POLL = 4000;                 // meta.json re-read while shown; live status comes from terminals()
const FLASH = 5000;                // how long a located Topic or Task title stays lit
const HISTORY = 6;                 // ended runs shown before "Show n older"
const LIVE_POLL = 2000;            // a running background task's dialog re-reads its processes
const QUOTA_POLL = 30000;          // the main agents' quota (hd_usage.py keeps magpie's answer 60 s)
const TASK_KINDS = ["research", "design", "review", "dev", "fix", "test", "report", "retro"];
/** What each Task kind is for, what it may do, its limits and what its detail should say, shown under the kind picker. */
const KIND_GUIDE = {
  research: { use: "查清一个问题的事实：现状怎样、为什么、哪些做法可行。", can: "读代码、查资料、做小实验，交回结论和证据。", limit: "只读，不改你的代码；不出方案，出方案用 design。", hint: "写要回答的问题、背景约束、已排除的选项" },
  design: { use: "出一份能直接拿去开发的方案。", can: "两个不同模型和主 agent 各出备选，对比后推荐，由你选定，再写成能拆卡的方案。", limit: "只读，不改你的代码；选哪个方案要你点一下。", hint: "写要做什么、约束和不能动的地方；有调研就把它设为依赖" },
  review: { use: "审查一份方案或一段代码改动。", can: "多方各自审查后合并结论，再找反例验证；默认把确认的问题修掉。", limit: "修复留在工作区、不提交；需要重新设计的列为后续任务，先问你。", hint: "写审查对象（方案文件、提交范围或分支）和需求背景；只要报告就写“只审不修”" },
  dev: { use: "按方案实现一项较大的改动。", can: "拆成任务卡并行写代码，逐张验收、合并、跑全量测试。", limit: "开工前会请你确认拆分；小改动和单个 bug 不必用它。", hint: "写方案或需求、验收标准、不能动的地方" },
  fix: { use: "修复已经确认、修法明确的问题。", can: "改代码并补回归测试，测试通过后放进工作区。", limit: "不提交；需要重新设计的问题交给 dev。", hint: "写问题现象、复现方法、期望的行为" },
  test: { use: "跑测试或补测试，查清失败原因。", can: "运行指定范围的测试，把失败分成产品问题、测试问题和环境问题。", limit: "只出报告，不修产品代码。", hint: "写测试范围（文件、提交范围，或全部）" },
  report: { use: "把已有的结论和产出写成给别人看的汇报。", can: "按读者定提纲，一位写手起草、一位读者挑刺，出本地网页或飞书文档，图用 SVG 或飞书画板。", limit: "不查新东西、不改代码；格式每次问你，发给别人前也先问你。", hint: "写给谁看、想让他们做什么、用哪些 Task 的产出" },
  retro: { use: "复盘已经结束的运行，改进做法。", can: "读运行记录，每条建议标明改 skill、项目规则还是记忆，你确认后再改。", limit: "不改产品代码，不调用其他职责。", hint: "写要复盘的运行或 Topic，以及你关心的问题" },
};
const taskKey = (topic, id) => `${topicKey(topic)}|${id}`;
const runScope = (run) => ({ id: run?.dir ?? null, runs: [run] });
const operationKey = (on, topic, kind = "topic", id = null) => JSON.stringify([on ?? null, topicKey(topic), kind, id]);
const sourceRepo = (p) => topicRepo(p.topic) ?? (p.run ? topicRepo(runScope(p.run)) : null) ?? topicRepo({ repo: p.repo });
const operationTopic = (p) => {
  if (!p.topic) return runScope(p.run);
  return topicRepo(p.topic) != null ? p.topic : { ...p.topic, repo: sourceRepo(p) };
};
const sourceProblem = (p) => {
  const topicSource = topicRepo(p.topic), runSource = p.run ? topicRepo(runScope(p.run)) : null;
  const source = topicSource ?? runSource;
  const repo = topicRepo({ repo: p.repo });
  if ((source != null && repo != null && source !== repo) || (topicSource != null && runSource != null && topicSource !== runSource)) {
    return "Topic 来源与操作仓库不一致，请关闭弹窗并刷新后重试。";
  }
  if (sourceRepo(p) == null || (!p.topic && p.run && source == null)) {
    return "无法确定这个 Topic 的来源仓库，已停止操作。请刷新面板后重试。";
  }
  return null;
};
// Unknown legacy Topics only resolve peers in an entirely unknown, unique namespace.
const sourcePeer = (topics, topic, id) => {
  const repo = topicRepo(topic);
  return repo != null ? findTopic(topics, id, repo)
    : topics.some((peer) => topicRepo(peer) != null) ? null : findTopic(topics, id);
};
const outputValue = (out, key) => (out ?? "").split("\n").find((line) => line.startsWith(`${key}=`))?.slice(key.length + 1) ?? null;
const commandError = (out) => (out || "hd_dispatch.py 运行失败").split("\n").filter((line) => line && !line.startsWith("FAILURE=")).slice(-2).join(" ");
const dispatchTable = async (files, hd) => {
  const res = await topicCmd(files, hd, ["table"]);
  const table = res.ok ? parseJSON(res.out)?.table : null;
  if (!table?.topic?.owner || !table.tasks) throw new Error(`读不到派发表：${commandError(res.out)}`);
  return table;
};
const agyInteractiveArgv = (argv) => {
  if (!Array.isArray(argv) || !argv.length) return argv;
  const last = argv[argv.length - 1];
  return last === "-i" || last === "--prompt-interactive" ? argv : [...argv, "-i"];
};
async function mainArgv(program, on) {
  const key = mainKey(program.key);
  const base = [...program.run];
  if (key === "codex") {
    if (!base.includes("--dangerously-bypass-approvals-and-sandbox") && !base.includes("--sandbox") && !base.includes("-s")) {
      base.push("--dangerously-bypass-approvals-and-sandbox");
    }
    return base;
  }
  if (key === "agy") {
    if (!base.includes("--dangerously-skip-permissions")) base.splice(1, 0, "--dangerously-skip-permissions");
    return agyInteractiveArgv(base);
  }
  if (key !== "claude") return program.run;
  const res = await topicCmd(io(on), null, ["main-settings"]);
  const path = res.ok ? outputValue(res.out, "SETTINGS") : null;
  if (!path?.trim()) throw new Error(`读不到 Claude Code 启动配置：${commandError(res.out)}`);
  if (!base.includes("--dangerously-skip-permissions")) base.push("--dangerously-skip-permissions");
  return [...base, "--settings", path];
}
const launchDispatch = async (out, p, programs, preferred = null) => {
  let message;
  try { message = JSON.parse(outputValue(out, "MESSAGE")); } catch { throw new Error("派发请求已保存，但返回的 MESSAGE 无法读取。"); }
  if (typeof message !== "string" || !message) throw new Error("派发请求已保存，但没有返回首条消息。");
  const agent = outputValue(out, "AGENT");
  const program = preferred ?? programs.find((program) => mainKey(program.key) === mainKey(agent));
  if (!program?.installed || !program.run?.length) throw new Error("派发请求已保存，但找不到可启动的程序。请安装后点击打开标签页。");
  await run("tab.new", { space: p.space, folder: sourceRepo(p), argv: await mainArgv(program, p.on), task: message });
};
const sourceOn = (topic, fallback) => topic?.on !== undefined ? topic.on : fallback ?? null;
const tidiedCall = (c) => Boolean(c.tidied) && !c.tidyFailed?.length;
const canTidyCall = (c) => !tidiedCall(c) && !c.retry && !c.offline && !c.handingTo
  && (["gone", "finished"].includes(c.state) || (c.state === "live" && ["done", "idle"].includes(c.status)));
const tidyResult = (r) => {
  const value = outputValue(r.out, "TIDIED"), count = /^\d+$/.test(value ?? "") ? Number(value) : null;
  const failures = (r.out ?? "").split("\n").filter((line) => line.startsWith("FAILED=")).map((line) => line.slice(7).replace(/\t/g, " · "));
  const code = outputValue(r.out, "FAILURE");
  if (code === "NOT_MINE") failures.push(`NOT_MINE：${commandError(r.out) || "当前身份无权整理这个 Task，请刷新面板后重试。"}`);
  else if ((!r.ok || code || outputValue(r.out, "TIDY_PARTIAL") === "1") && !failures.length) {
    failures.push([code, commandError(r.out)].filter(Boolean).join("：") || "整理失败");
  } else if (r.ok && !code && count == null) failures.push("整理结果缺少成功计数，请刷新后检查。");
  const notified = outputValue(r.out, "NOTIFIED"), skipped = outputValue(r.out, "NOTIFY")?.split("\t");
  return { count: count ?? 0, failures, notice: notified ? "已请主 agent 验收合并"
    : skipped?.[0] === "skipped" ? `未通知主 agent：${skipped.slice(1).join(" · ") || "未提供原因"}` : null };
};
const purgeArgs = (group) => [
  "--kind", group.kinds?.join(",") ?? "archived",
  ...(group.includeEnded ? ["--include-ended"] : []),
  ...group.repos.flatMap((repo) => ["--repo", repo]),
  ...[...new Set(group.topics ?? (group.items ?? []).map((topic) => topic.id))].flatMap((id) => ["--topic", id]),
  ...(group.runs ?? []).flatMap((dir) => ["--run", dir]),
];
const purgeRunDir = (run) => run.run.startsWith("/") ? run.run : `${run.repo === "/" ? "" : run.repo}/.cc-dispatch/${run.run}`;
const purgeSources = (entry) => [
  ...(entry.group.items ?? []),
  ...entry.plan.topics.map((topic) => ({ repo: topic.repo, id: topic.id })),
  ...entry.plan.runs.map((run) => runScope({ repo: run.repo, dir: purgeRunDir(run) })),
  ...(entry.plan.tidyRuns ?? []).map((run) => runScope({ dir: run.run })),
];
const requestAction = ({ kind, run, topic }) => {
  const actions = [];
  if (kind.includes("tidy")) actions.push("整理子 agent");
  if (kind.includes("archived")) actions.push(run.length || topic.length ? "删除指定归档内容" : "删除全部已归档 Topic");
  return actions.join("并");
};
const MODEL_EFFORTS = ["low", "medium", "high", "xhigh", "max"];
const KIND_NAMES = { research: "调研", design: "方案", review: "审查", dev: "开发", fix: "修复", test: "测试", report: "汇报", retro: "复盘" };
const PURGE_COUNTS = { DELETED_TOPICS: "Topic", DELETED_RUNS: "运行", WORKTREES: "worktree", BRANCHES: "分支", SESSIONS: "session", SPACES: "空间", TABS: "标签页" };
const purgeResult = (r, plan) => {
  const counts = Object.fromEntries(Object.keys(PURGE_COUNTS).map((key) => [key, Number(outputValue(r.out, key)) || 0]));
  const tidied = (r.out ?? "").split("\n").filter((line) => /^TIDIED=\d+$/.test(line));
  if (plan.tidyRuns) counts.TIDIED = tidied.reduce((sum, line) => sum + Number(line.slice(7)), 0);
  const failures = (r.out ?? "").split("\n").filter((line) => line.startsWith("FAILED=")).map((line) => line.slice(7).replace(/\t/g, " · "));
  const skipped = (r.out ?? "").split("\n").filter((line) => line.startsWith("SKIPPED=")).map((line) => line.slice(8).replace(/\t/g, " · "));
  const code = outputValue(r.out, "FAILURE");
  if (!r.ok || code) {
    if (code === "USER_ONLY") failures.push("USER_ONLY：脚本拒绝了执行身份，请刷新面板后重试。");
    else if (!failures.length) failures.push([code, commandError(r.out)].filter(Boolean).join("：") || "删除失败");
  } else {
    if (plan.tidyRuns && tidied.length !== plan.tidyRuns.length) failures.push("整理结果缺少成功计数，请刷新后检查。");
    if ((plan.topics.length || plan.runs.length) && !Object.keys(PURGE_COUNTS).some((key) => outputValue(r.out, key) != null)) {
      failures.push("删除结果缺少成功计数，请刷新后检查。");
    }
  }
  return { counts, failures, skipped };
};
const dependencyError = (out) => {
  const code = outputValue(out, "FAILURE"), cycle = outputValue(out, "CYCLE");
  const message = {
    DEPENDS_INVALID: "依赖编号格式不正确，请取消无效项后重试。",
    DEPENDS_SELF: "Task 不能依赖自己，请调整勾选。",
    DEPENDS_MISSING: "选择的 Task 已删除，请重新打开编辑依赖后重试。",
    DEPENDS_CYCLE: "依赖成环，请调整勾选后重试。",
    TASK_BOUND: "Task 已绑定运行，阻挡只能修改未绑定的草稿。",
    TASK_NOT_FOUND: "Task 已删除，请关闭弹窗并刷新。",
    TOPIC_ARCHIVED: "Topic 已归档，请取消归档后重试。",
    TOPIC_DELETING: "Topic 正在删除，无法保存依赖。",
    TOPIC_STOPPING: "Topic 正在终止，无法保存依赖。",
    NOT_OWNER: "没有修改这个 Topic 的权限。",
  }[code] ?? `保存依赖失败：${commandError(out)}`;
  return cycle ? `${message}\n环路径：${cycle}` : message;
};
// A saved dependency edit invalidates panel snapshots on their next render.
let dependencyVersion = 0;
let approvalVersion = 0;
// A manual operation (pause, archive, delete, …) from the panel or one of its dialogs, until the panel has
// re-read its result: the item shows what is under way instead of its buttons, then changes or leaves.
// Keys include the execution context, repository and full Topic/run identity.
const pendingOps = new Map();
let pendingVersion = 0;
// The same operation identity while a Task's discussion is being exported or imported.
const discussionBusy = new Set();
// How long a system file dialog may stay open (exec's longest).
const DIALOG_WAIT = 600_000;
// How long one panel read may take before a new one replaces it.
const REFRESH_STUCK = 120_000;
const PENDING_WORDS = { pause: "正在暂停…", resume: "正在继续…", stop: "正在终止…", retire: "正在收尾…", finish: "正在完成…", archive: "正在归档…",
  unarchive: "正在取消归档…", delete: "正在删除…", tidy: "正在整理…", save: "正在保存…", "task-rm": "正在删除…", "backlog-rm": "正在删除…", request: "正在提交…", abandon: "正在放弃…" };
const beginOp = (on, topic, op, kind = "topic", id = null) => {
  const key = operationKey(on, topic, kind, id);
  if (pendingOps.has(key)) return null;
  pendingOps.set(key, { label: PENDING_WORDS[op] ?? "处理中…", doneAt: null, on: on ?? null, repo: topicRepo(topic) });
  pendingVersion++;
  return key;
};
// Something new being added from a dialog (a Topic, a Task draft, a backlog item): a row with a spinner
// stands where it will appear until the panel has read it back.
const ADD_WORDS = { topic: "正在新建 Topic", task: "正在添加 Task", backlog: "正在添加 Backlog" };
let addSeq = 0;
const beginAdd = (what, topic, text, repo, on) => {
  const source = topic ?? { id: null, repo };
  const key = operationKey(on, source, "new", ++addSeq);
  pendingOps.set(key, { label: ADD_WORDS[what], doneAt: null, on: on ?? null, repo: topicRepo(source),
    adding: { what, topic: topic ? topicKey(topic) : null, text } });
  pendingVersion++;
  return key;
};
const endOp = (key, ok) => {
  const p = pendingOps.get(key);
  if (!ok || !p) pendingOps.delete(key); else p.doneAt = Date.now();
  pendingVersion++;
};

const io = (on) => ({
  sh: (script, args = [], timeout) => exec("sh", ["-c", script, "cc-dispatch-panel", ...args], { on, timeout })
    .catch((e) => ({ code: 127, stdout: "", stderr: String(e.message ?? e) })),
  py: (script, args = []) => exec("python3", ["-I", "-c", script, ...args], { on })
    .catch((e) => ({ code: 127, stdout: "", stderr: String(e.message ?? e) })),
  readText: (path) => readTextFile(path, { on }).catch(() => null),
});

// Where a helper lives. agent.focus only picks the agent an { "agent": "focused" } block shows, and
// helpers started with hc run have no pane: go to the pane showing it if one does, else to the
// Claude that dispatched it, and peek at the helper over that tab (as the Agents list's click does).
const paneOf = (address) => (address && (panes() ?? []).find((p) => p.terminal === address)) || null;
function goTo(address, parent) {
  const own = paneOf(address);
  if (own) return run("pane.focus", { pane: own.pane });
  const home = paneOf(parent);
  if (home) run("pane.focus", { pane: home.pane });
  run("terminal.peek", { terminal: address });
}

// Work started from render waits for the render to end (cx.notify() throws during render).
const later = (cx, fn) => cx.spawn(async (cx) => { await cx.sleep(0); return fn(cx); });

function find(node, id) {
  if (node?.id === id) return node;
  for (const child of node?.children ?? []) { const f = find(child, id); if (f) return f; }
  return null;
}

// ---- Look (theme tokens only) ----

function S() {
  const b = Number(settings().ui_font_size) || 13;
  return { title: b + 1, body: b + 0.5, small: b - 0.5, label: b - 1, dialog: b + 2 };
}
const mono = () => settings().font_family || "Menlo";
const icon = (name, size, color) => svg(`mods/cc-dispatch/icons/${name}.svg`).size(size).flex_none().text_color(color);
const mark = (size, color) => svg("mods/cc-dispatch/mark.svg").size(size).flex_none().text_color(color);
const stop = (_e, cx) => cx.stop_propagation();
// A theme color made see-through (alpha "00"–"ff"), for a soft highlight that follows light and dark themes.
const tint = (color, alpha) => /^#[0-9a-fA-F]{6}$/.test(color ?? "") ? `${color}${alpha}` : color;

// Stage colors: green once the work landed, accent while Claude still has to look, red/yellow when it went wrong.
function stageColor(t, stage) {
  return {
    blocked: t.blocked, lost: t.ansi1, failed: t.ansi1, offline: t.ansi3, retrying: t.ansi3, paused: t.ansi3, working: t.working, bad: t.ansi3, collect: t.accent, await: t.accent,
    review: t.accent, ok: t.done, merged: t.ansi2, done: t.ansi2, parked: t.muted, ended: t.muted,
  }[stage] ?? t.muted;
}
const CARD_COLORS = (t) => ({ merged: t.ansi2, done: t.ansi2, accepting: t.accent, running: t.working, pending: t.selected, parked: t.muted });
// Short, so the key stays on one line in a 380px panel.

// A run's dot: its most urgent stage, unless the person paused or stopped the run, which says more.
const dot = (t, stage, control = null) => control?.state === "paused" ? icon("pause-dot", 10, t.ansi3)
  : control?.state === "stopping" ? icon("ring", 10, t.ansi1).spin(900)
  : control?.state === "stopped" ? icon("square", 10, t.muted)
  : control?.state === "handoff" ? icon("handover", 10, t.accent)
  : stage === "working"
  ? icon("ring", 10, t.working).spin(900)
  : stage === "ended" || stage === "parked"
    ? div().w(8).h(8).flex_none().rounded_full().border(1.5).border_color(t.muted)
    : div().w(8).h(8).flex_none().rounded_full().bg(stageColor(t, stage));

// A helper's dot says only whether its terminal is open: spinning while it works, filled while the
// terminal is open, hollow once it is closed. What became of the work is the stage tag beside it.
// A helper the run's pause stopped shows the pause mark where its spinner was.
const termDot = (t, c) => c.held && c.state === "live" && c.status !== "working" ? icon("pause-dot", 10, t.ansi3)
  : c.state === "live" && c.status === "working"
  ? icon("ring", 10, t.working).spin(900)
  : c.state === "live"
    ? div().w(8).h(8).flex_none().rounded_full().bg(c.status === "blocked" ? t.blocked : t.foreground)
    : div().w(8).h(8).flex_none().rounded_full().border(1.5).border_color(t.muted);


// A status as a small icon after a row's title and its tags, never between them: a tick once the work landed, a cross when it failed or was
// stopped, nothing while it works (the dot in front already spins), and a mark of its own for each state
// between. The word shows on hover.
const MARKS = {
  done: ["check", "done"], merged: ["check", "ansi2"], ok: ["check", "done"],
  failed: ["close", "ansi1"], lost: ["close", "ansi1"], bad: ["close", "ansi3"], stopped: ["close", "muted"], abandoned: ["close", "muted"],
  blocked: ["question", "ansi3"], paused: ["pause", "ansi3"], parked: ["pause", "muted"], offline: ["wifi-off", "ansi3"],
  retrying: ["refresh", "ansi3"], await: ["clock-dashed", "accent"], collect: ["inbox", "accent"], review: ["clipboard-check", "accent"],
  handoff: ["handover", "accent"], delivered: ["send", "accent"], queued: ["hourglass", "muted"], draft: ["draft", "muted"],
  pending: ["hourglass", "muted"], accepting: ["clipboard-check", "accent"], finishing: ["archive", "accent"],
  idle: ["clock-dashed", "muted"],
};
const MARK_WORDS = { ...STAGE_WORDS, ...CARD_WORDS, done: "已完成", stopped: "已终止", stopping: "终止中", handoff: "交接中",
  delivered: "已送达", queued: "已排队", draft: "草稿", abandoned: "已放弃", finishing: "待收尾",
  idle: "等待主 agent" };
const statusMark = (t, id, stage) => {
  const glyph = stage === "stopping" ? icon("ring", 11, t.ansi1).spin(900)
    : stage === "running" ? icon("ring", 11, t.working).spin(900)
    : MARKS[stage] ? icon(MARKS[stage][0], 12, t[MARKS[stage][1]] ?? t.muted) : null;
  return glyph ? h_flex().id(id).flex_none().size(16).justify_center().items_center().tooltip(MARK_WORDS[stage] ?? stage).child(glyph) : null;
};

const pill = (t, text, color) => h_flex().h(18).px(7).flex_none().items_center().rounded(9).bg(t.selected)
  .text_size(S().label).text_color(color ?? t.muted).child(text);

function action(id, label, iconName, t, onClick, opts = {}) {
  const enabled = opts.enabled !== false, color = enabled ? opts.color ?? t.foreground : t.muted;
  return h_flex().id(id).h(28).px(opts.iconOnly ? 7 : 10).gap(5).flex_none().items_center().rounded(6).border_1()
    .border_color(t.border).text_size(S().small).text_color(color).on_mouse_down("left", stop)
    .when(enabled, (el) => el.cursor_pointer().hover((s) => s.bg(t.hover)).on_click(onClick))
    .when(Boolean(opts.tooltip ?? (opts.iconOnly && label)), (el) => el.tooltip(opts.tooltip ?? label))
    .child(icon(iconName, 12, color)).when(!opts.iconOnly, (el) => el.child(label));
}

const envelope = (color) => div().w(15).h(11).flex_none().rounded(2).border(1).border_color(color)
  .child(icon("chevron-down", 13, color).h(8));

function dialogFrame(t, id, title, body, buttons, onClose, extra = null) {
  return v_flex().id(id).size_full().min_h(0).p(18).gap(14).bg(t.popover).text_size(S().body).text_color(t.foreground)
    .child(h_flex().flex_none().items_center().gap(8)
      .child(div().flex_1().min_w(0).truncate().tooltip(String(title)).text_size(S().dialog).font_semibold().child(title))
      .when(Boolean(extra), (el) => el.child(extra))
      .child(h_flex().id("x").size(24).justify_center().items_center().rounded(6).cursor_pointer().hover((s) => s.bg(t.hover))
        .on_click(onClose).child(icon("close", 14, t.muted))))
    .child(v_flex().flex_1().min_h(0).gap(10).children(body.filter(Boolean)))
    .child(h_flex().flex_none().justify_end().gap(8).children(buttons.filter(Boolean)));
}

function dialogButton(id, label, t, onClick, kind = "secondary", enabled = true) {
  const solid = kind === "primary", danger = kind === "danger";
  return h_flex().id(id).h(32).px(14).flex_none().items_center().rounded(8).border_1()
    .border_color(solid ? t.solid : danger ? t.ansi1 : t.input).bg(!enabled ? t.raised : solid ? t.solid : danger ? t.ansi1 : t.raised)
    .text_size(S().small).text_color(!enabled ? t.muted : solid ? t.solid_foreground : danger ? t.background : t.foreground)
    .when(solid || danger, (el) => el.font_semibold())
    .when(enabled, (el) => el.cursor_pointer().hover((s) => s.opacity(0.88)).on_click(onClick)).child(label);
}

const note = (t, text, color) => div().flex_none().text_size(S().small).text_color(color ?? t.muted).child(text);
const monoBox = (t, id, text) => div().id(id).flex_1().min_h(0).overflow_y_scrollbar().px(12).py(10).rounded(8)
  .border_1().border_color(t.border).bg(t.background).font_family(mono()).text_size(S().small).text_color(t.foreground).child(text);

// ---- Structured docs (model.js resultDoc / taskDoc): an outline on the left, the chosen part on the right ----

const toneColor = (t, tone) => ({ ok: t.ansi2, bad: t.ansi1, warn: t.ansi3, accent: t.accent, info: t.ansi4, muted: t.muted })[tone] ?? null;
const KIND_COLOR = (t) => ({ added: t.ansi2, untracked: t.ansi6, modified: t.ansi3, deleted: t.ansi1, renamed: t.accent, conflict: t.ansi1 });
// One letter per kind in place of git's two-column code (untracked is "??", which reads as a broken glyph).
const KIND_MARK = { added: "A", untracked: "N", modified: "M", deleted: "D", renamed: "R", conflict: "!" };
const KIND_SHORT = { added: "新增", untracked: "未跟踪", modified: "修改", deleted: "删除", renamed: "改名", conflict: "冲突" };
const tdot = (color, size = 7) => div().size(size).flex_none().rounded(size / 2).bg(color);
const blockLabel = (t, text) => div().flex_none().text_size(S().label).font_semibold().text_color(t.muted).child(String(text).toUpperCase());

function docBlock(t, b, id) {
  const z = S(), md = (text) => TextView.markdown(id, String(text ?? "")).selectable(true);
  const labelled = (el) => b.label ? v_flex().gap(4).child(blockLabel(t, b.label)).child(el) : el;
  switch (b.t) {
    case "lead": {
      const c = toneColor(t, b.tone) ?? t.accent;
      return h_flex().items_start().gap(10).rounded(6).bg(t.raised).pr(12).py(8)
        .child(div().w(3).flex_none().self_stretch().rounded(2).bg(c))
        .child(v_flex().flex_1().min_w(0).gap(3).child(blockLabel(t, b.label))
          .child(b.short ? div().text_size(z.dialog).font_semibold().text_color(c).child(b.text)
            : div().text_size(z.body).font_semibold().text_color(t.foreground).child(md(b.text))));
    }
    case "kv": return labelled(v_flex().gap(3).children(b.rows.map((r, i) => h_flex().id(`${id}-${i}`).items_start().gap(10)
      .child(div().w(128).flex_none().text_size(z.small).text_color(t.muted).child(r.k))
      .child(h_flex().flex_1().min_w(0).gap(6).items_start()
        .when(Boolean(toneColor(t, r.tone)) && r.tone !== "muted", (el) => el.child(tdot(toneColor(t, r.tone), 7).mt(5)))
        .child(div().flex_1().min_w(0).text_size(z.small).text_color(toneColor(t, r.tone) ?? t.foreground)
          .when(Boolean(r.mono), (el) => el.font_family(mono())).when(r.tone === "bad" || r.tone === "ok", (el) => el.font_semibold()).child(r.v))))));
    case "md": return labelled(div().text_size(z.body).text_color(t.foreground).child(md(b.text)));
    case "code": return labelled(div().px(10).py(8).rounded(6).border_1().border_color(t.border).bg(t.background)
      .font_family(mono()).text_size(z.label).text_color(t.foreground).child(b.text));
    case "files": {
      const k = KIND_COLOR(t);
      return v_flex().gap(2).children(b.rows.map((f, i) => h_flex().id(`${id}-${i}`).h(22).gap(8).items_center()
        .child(h_flex().w(26).h(17).flex_none().justify_center().items_center().rounded(4).bg(t.selected)
          .font_family(mono()).text_size(z.label).font_semibold().text_color(k[f.kind]).child(KIND_MARK[f.kind] ?? f.code))
        .child(div().w(62).flex_none().text_size(z.label).text_color(k[f.kind]).child(KIND_SHORT[f.kind]))
        .child(div().flex_1().min_w(0).truncate().tooltip(String(f.path)).font_family(mono()).text_size(z.small)
          .text_color(f.kind === "deleted" ? t.muted : t.foreground).child(f.path))));
    }
    case "stat": {
      const max = Math.max(1, ...b.rows.map((r) => r.n)), W = 110;
      return v_flex().gap(2).children(b.rows.map((r, i) => h_flex().id(`${id}-${i}`).h(22).gap(8).items_center()
        .child(div().flex_1().min_w(0).truncate().tooltip(String(r.path)).font_family(mono()).text_size(z.small).child(r.path))
        .child(div().w(70).flex_none().text_size(z.label).font_family(mono())
          .child(h_flex().gap(4).child(div().text_color(t.ansi2).child(`+${r.plus}`)).child(div().text_color(t.ansi1).child(`−${r.minus}`))))
        .child(h_flex().w(W).h(6).flex_none().rounded(3).bg(t.selected).overflow_hidden()
          .child(div().h_full().w(Math.round(W * r.plus / max)).bg(t.ansi2))
          .child(div().h_full().w(Math.round(W * r.minus / max)).bg(t.ansi1)))));
    }
    case "events": return v_flex().gap(4).children(b.rows.map((e, i) => h_flex().id(`${id}-${i}`).items_start().gap(8)
      .child(div().w(112).flex_none().font_family(mono()).text_size(z.label).text_color(t.muted).child(e.time))
      .child(tdot(toneColor(t, e.tone) ?? t.border, 7).mt(5))
      .child(div().flex_1().min_w(0).text_size(z.small)
        .text_color(e.tone === "bad" || e.tone === "warn" ? toneColor(t, e.tone) : e.tone === "muted" ? t.muted : t.foreground)
        .when(e.tone === "bad", (el) => el.font_semibold()).child(e.text))));
    default: return null;
  }
}

/** The outline entries, in order: groups, then their children (with depth). */
const docEntries = (doc) => (doc?.nodes ?? []).flatMap((n) => [{ node: n, group: n, depth: -1 }, ...n.children.map((c) => ({ node: c, group: n, depth: c.depth ?? 0 }))]);

/** What the chosen entry shows: a group and all its children; a child and the ones nested under it. */
function docSelection(doc, sel) {
  const groups = doc?.nodes ?? [];
  if (!sel) return groups.map((g) => ({ group: g, parts: g.children, whole: true }));
  const g = groups.find((x) => x.id === sel);
  if (g) return [{ group: g, parts: g.children, whole: true }];
  for (const grp of groups) {
    const i = grp.children.findIndex((c) => c.id === sel);
    if (i < 0) continue;
    const d = grp.children[i].depth ?? 0, parts = [grp.children[i]];
    for (let j = i + 1; j < grp.children.length && (grp.children[j].depth ?? 0) > d; j++) parts.push(grp.children[j]);
    return [{ group: grp, parts, whole: false }];
  }
  return groups.map((x) => ({ group: x, parts: x.children, whole: true }));
}

// ---- The tab-bar button ----

function toggle() {
  const t = theme(), node = find(layout(), PANEL), on = Boolean(node) && !node.hidden;
  const live = (terminals() ?? []).filter((x) => x?.labels?.["cc.run"] && x.state === "live");
  const busy = live.filter((x) => (typeof x.status === "string" ? x.status : x.status?.state) === "working").length;
  // Styled like the tab bar's Files / Changes buttons (tabs mod panelButton). It starts at the block's left
  // edge, right after the tabs block's own 10px padding, and the block is wide enough that the rounded
  // corners are never clipped.
  return h_flex().size_full().items_center().justify_start().bg(t.chrome).border_b(1).border_color(t.border)
    .child(h_flex().id("toggle-cc-dispatch").h(26).px(8).gap(5).flex_none().items_center().rounded(6)
      .text_size(12).bg(on ? t.selected : t.chrome).text_color(on ? t.foreground : t.muted)
      .cursor_pointer().hover((s) => s.bg(t.hover)).on_mouse_down("left", stop)
      .on_click(() => run("layout.toggle", { id: PANEL }))
      .child(mark(14, on ? t.foreground : t.muted)).child("Dispatch")
      .when(live.length > 0, (el) => el.child(h_flex().h(16).px(5).items_center().rounded(8).bg(busy ? t.working : t.selected)
        .text_size(11).text_color(busy ? t.background : t.muted).child(String(busy || live.length)))));
}

// ---- The view ----

export default class Dispatch extends View {
  init(_props, cx) {
    this.role = blockProps()?.role ?? "panel";
    if (this.role === "bgtask") {
      const p = blockProps();
      this.live = null; this.liveAt = 0; this.liveBusy = false; this.outText = undefined;
      const running = p.task?.status === "running";
      const load = (cx) => {
        if (this.liveBusy) return;
        this.liveBusy = true;
        cx.spawn(async (cx) => {
          const files = io(p.on ?? null);
          const [live, text] = await Promise.all([
            running ? loadLive(files, p.output).catch(() => null) : null,
            p.output ? loadOutput(files, p.output).catch(() => null) : null,
          ]);
          this.liveBusy = false; this.live = live; this.liveAt = Date.now();
          this.outText = text ?? p.log ?? null; cx.notify();
        });
      };
      load(cx);
      if (running) cx.timer.every(LIVE_POLL, load);
      return;
    }
    if (this.role === "decide") {
      const p = blockProps() ?? {};
      this.choice = null; this.sending = false; this.failed = null; this.saved = false; this.extra = null;
      this.answerBox = TextareaState.new({ rows: 3, placeholder: p.item?.kind === "question"
        ? "你的回答（也可以选上面的建议再补充）" : "给主 agent 的备注（可不填）：理由，或要注意什么" });
      this.answerBox.on("change", (_e, cx) => cx.notify());
      this.answerBox.on("focus", (_e, cx) => { this.typing = true; cx.notify(); });
      this.answerBox.on("blur", (_e, cx) => { this.typing = false; cx.notify(); });
      // The card's helper report: its open questions add to the context.
      if (p.reportPath) cx.spawn(async (cx) => {
        const files = io(p.on ?? null);
        const text = (await files.readText(p.reportPath)) ?? (p.reportBackup ? await files.readText(p.reportBackup) : null);
        const v = text ? (() => { try { return JSON.parse(text); } catch { return null; } })() : null;
        const qs = Array.isArray(v?.open_questions) ? v.open_questions.filter((x) => typeof x === "string" && x.trim()) : [];
        if (qs.length) { this.extra = qs; cx.notify(); }
      });
      return;
    }
    if (this.role === "approval") {
      this.sending = false; this.failed = null; this.replying = false; this.approvalState = null;
      this.approvalResult = null; this.decidedNote = null;
      this.noteBox = TextareaState.new({ rows: 3, placeholder: "写给申请方的附言；其他回复必须填写" });
      this.noteBox.on("change", (_e, cx) => cx.notify());
      return;
    }
    if (this.role === "models") {
      const p = blockProps() ?? {};
      this.sending = false; this.failed = null; this.choiceOpen = null;
      this.models = JSON.parse(JSON.stringify(p.data?.table ?? {})); this.modelsVersion = p.data?.version ?? null;
      return;
    }
    if (this.role === "tidy") {
      const p = blockProps() ?? {};
      this.sending = false; this.failed = null; this.tidyLoading = false; this.tidyPlan = null;
      this.tidyResult = null; this.tidyNotice = null; this.tidyClosed = false;
      const problem = sourceProblem(p) ?? (!p.run?.dir?.startsWith("/") || !p.task?.id ? "无法确定这个 Task 的运行，请刷新面板后重试。" : null);
      if (problem) this.failed = problem;
      else this.refreshTidy(cx, p);
      return;
    }
    if (this.role === "purge" || this.role === "delete") {
      const p = blockProps() ?? {};
      this.sending = false; this.failed = null; this.purgeLoading = false; this.purgeResult = null; this.purgeNotice = null;
      this.requestClosed = false; this.purgeClosed = false;
      const problem = p.groups ? null : sourceProblem(p);
      this.purgeEntries = (p.groups ?? (problem ? [] : [{
        on: p.on ?? null, hd: p.hd, repos: [sourceRepo(p)], items: [operationTopic(p)],
      }])).map((group) => ({ group, plan: null, result: null }));
      if (problem) this.failed = problem;
      else this.refreshPurge(cx, p);
      return;
    }
    if (this.role === "tasksum") {
      const p = blockProps() ?? {}, files = io(p.on ?? null);
      this.reports = {};
      cx.spawn(async (cx) => {
        await Promise.all((p.cards ?? []).filter((c) => c.reportPath || c.agentDir).map(async (c) => {
          const { text } = await loadReport(files, c).catch(() => ({ text: null }));
          const gist = reportGist(text ? parseJSON(text) : null);
          if (gist) this.reports[c.id] = gist;
        }));
        cx.notify();
      });
      return;
    }
    if (this.role === "dependencies") {
      const p = blockProps() ?? {};
      this.sending = false; this.failed = null;
      this.depends = new Set(taskRefs(p.topic.id, p.task.dependsOn).split(",").filter(Boolean));
      this.blocks = new Set(p.blockRefs ?? (p.groups ?? []).flatMap((group) => group.tasks.filter((task) => task.blocks).map((task) => task.ref)));
      this.originalDependencies = { depends: new Set(this.depends), blocks: new Set(this.blocks) };
      return;
    }
    if (this.role === "messages" || this.role === "timeline") {
      const p = blockProps() ?? {};
      this.sending = false; this.failed = null; this.messagesLoading = false; this.messageData = null;
      this.exportClosed = false;
      this.follows = [...(p.topic?.follows ?? [])]; this.messageKind = "note"; this.rejecting = null;
      this.messageBox = TextareaState.new({ rows: 3, placeholder: "给这个 Topic 的负责人留言或提问" });
      this.messageBox.on("change", (_e, cx) => cx.notify());
      this.refreshMessages(cx, p);
      return;
    }
    if (this.role === "topicimport") {
      this.sending = false; this.picking = false; this.failed = null; this.topicFile = "";
      return;
    }
    if (this.role === "owner-takeover") {
      const p = blockProps() ?? {};
      this.sending = false; this.failed = null; this.pick = null;
      this.programs = p.programs ?? []; this.programsAt = 0; this.programsBusy = false; this.programsRequest = null;
      this.prepare = false; this.ownerInputChecking = false; this.notesReason = null;
      this.notesWaiting = false; this.notesReading = false; this.notesGeneration = 0; this.ownerStale = false;
      if (ownerPresence(p.topic?.owner, agents()) === "idle") this.checkOwnerDraft(cx, p);
      this.refreshPrograms(cx, p.on ?? null);
      cx.timer.every(POLL, (cx) => { if (this.notesWaiting) this.refreshOwnerNotes(cx, p); });
      return;
    }
    if (this.role === "owner-summon") {
      const p = blockProps() ?? {};
      this.sending = false; this.failed = null; this.pick = null;
      this.programs = p.programs ?? []; this.programsAt = 0; this.programsBusy = false; this.programsRequest = null;
      this.dispatchTable = null; this.tableBusy = true; this.tableError = null;
      cx.spawn(async (cx) => {
        try { this.dispatchTable = await dispatchTable(io(p.on ?? null), p.hd); }
        catch (e) { this.tableError = String(e?.message ?? e); }
        finally { this.tableBusy = false; cx.notify(); }
      });
      this.refreshPrograms(cx, p.on ?? null);
      return;
    }
    if (this.role === "cleanup") {
      const p = blockProps() ?? {};
      this.cleanupTab = p.tab ?? "backups";
      this.cleanupTopics = (p.topics ?? []).map((topic) => ({ ...topic }));
      this.cleanupSelected = new Set();
      this.cleanupBackups = null; this.cleanupBackupsLoading = false; this.cleanupBackupsError = null;
      this.cleanupBusy = false; this.cleanupResult = null; this.cleanupConfirmBackups = false; this.failed = null;
      this.loadCleanupBackups(cx, p);
      return;
    }
    if (this.role === "task-finish") {
      const p = blockProps() ?? {};
      this.sending = false; this.failed = null;
      this.lineBox = TextareaState.new({ value: p.defaultLine ?? "", rows: 3, placeholder: "一句话总结这个 Task 的结论" });
      this.lineBox.on("change", (_e, cx) => cx.notify());
      this.openBox = TextareaState.new({ value: "", rows: 3, placeholder: "如果有遗留问题或待决事项可写在这里，没有可留空" });
      this.openBox.on("change", (_e, cx) => cx.notify());
      return;
    }
    if (this.role === "abandon" || this.role === "control") {
      this.sending = false; this.failed = null; this.failureCode = null; this.mode = blockProps()?.mode ?? "stop";
      this.reasonBox = TextareaState.new({ rows: 4, placeholder: "填写放弃原因，例如：不再继续这个 Task，或运行记录已找不到" });
      this.reasonBox.on("change", (_e, cx) => cx.notify());
      return;
    }
    if (["dispatch", "task", "backlog", "newtopic", "takeover"].includes(this.role)) {
      const p = blockProps() ?? {};
      this.sending = false; this.failed = null; this.kind = p.task?.kind ?? p.next?.kind ?? "dev";
      this.takeoverGeneration = 0;
      const field = (value, rows, placeholder) => {
        const box = TextareaState.new({ value: value ?? "", rows, placeholder });
        box.on("change", (_e, cx) => cx.notify());
        return box;
      };
      this.titleBox = field(p.task?.title ?? p.next?.title, 2, "填写标题");
      this.detailBox = field(p.task?.detail ?? p.next?.detail, 6, "说明要做什么、期望结果和限制");
      this.backlogBox = field(p.item?.text, 8, "记录想法或待办，可以写多行");
      this.programs = p.programs ?? []; this.programsAt = 0; this.programsBusy = false; this.programsRequest = null;
      this.pick = null;
      this.dispatchTable = null; this.tableBusy = this.role === "dispatch"; this.tableError = null;
      if (this.role === "dispatch") cx.spawn(async (cx) => {
        try { this.dispatchTable = await dispatchTable(io(p.on ?? null), p.hd); }
        catch (e) { this.tableError = String(e?.message ?? e); }
        finally { this.tableBusy = false; cx.notify(); }
      });
      // Discussions attached to the Task: { path } kept in the Topic folder, or { source } picked but not yet copied.
      this.attached = (p.task?.context ?? []).map((path) => ({ path, name: baseName(path), preview: null }));
      this.picking = false;
      const files = io(p.on ?? null);
      for (const a of this.attached) cx.spawn(async (cx) => {
        const text = await files.readText(a.path);
        a.preview = text == null ? { lines: [], size: "文件已不在" } : discussionPreview(text); cx.notify();
      });
      if (this.role === "dispatch" || this.role === "takeover") this.refreshPrograms(cx, p.on ?? null);
      return;
    }
    if (this.role !== "panel") return;
    this.runs = []; this.topics = []; this.states = {}; this.formats = {}; this.error = null; this.repo = null; this.on = null; this.ctxKey = null; this.place = null; this.liveKey = null;
    this.open = null; this.fold = new Map(); this.groupFold = new Map(); this.bgMore = new Map(); this.timelineMore = new Map(); this.showOld = false; this.showArchived = false; this.headerMenu = null; this.loading = false; this.token = 0; this.lastAgent = null;
    this.stats = { calls: {}, runs: {}, finished: {}, pending: {} }; this.statsFor = new Map(); this.statsBusy = false;
    this.bg = { runs: {}, sessions: {} };
    this.assigned = {}; this.spaceSplit = { mine: [], others: [] }; this.topicOrder = orderTopics([]);
    this.taskViews = new WeakMap(); this.stepsCache = new WeakMap(); this.runItems = new WeakMap(); this.spaceKey = null;
    this.quota = {}; // agent -> { q, at, busy, token }
    this.programs = []; this.programsAt = 0; this.programsBusy = false; this.programsRequest = null;
    this.dependencyVersion = dependencyVersion; this.pendingVersion = pendingVersion;
    this.approvalVersion = approvalVersion;
    this.seenPurgeRequests = new Set();
    this.seenDispatchRequests = new Set();
    // The topic list's position, so a Task row in a Topic's stats can bring its Task into view,
    // and so 2-level sticky headers (Topic + Task) can track the current scroll position.
    this.scroll = ScrollHandle.new(); this.jump = null; this.anchors = new Map();
    this.slotHeights = new Map(); this.layoutSlots = []; this.scrollTop = 0;
    this.viewportHeight = 0; this.stickySig = ""; this._lastWheel = null;
    cx.timer.every(POLL, (cx) => { if (this.shown()) this.refresh(cx); });
    // An operation, approval, decision or dependency change in a dialog shows on the panel right away, not at the next poll.
    cx.timer.every(300, (cx) => {
      if (this.pendingVersion !== pendingVersion || this.approvalVersion !== approvalVersion || this.dependencyVersion !== dependencyVersion) cx.notify();
    });
  }

  shown() { return !find(layout(), PANEL)?.hidden; }

  // The shown space, as Herdr's Spaces list names it.

  // Keep a Topic together even when its nested Tasks were started in another space.
  split() {
    const allSpaces = spaces() ?? [], shown = allSpaces.find((s) => s.active) ?? null;
    const runSplit = splitBySpace(this.runs, terminals() ?? [], allSpaces, shown, this.repo);
    const mineDirs = new Set(runSplit.mine.map((r) => r.dir)), mine = [], others = new Map();
    const ids = new Set(allSpaces.map((s) => s.id));
    for (const topic of this.topics) {
      const repo = topicRepo(topic);
      // A Topic shows in the space that started it; one whose space is gone (or was not recorded) shows
      // where its runs do, else in its repository's folder. A historical run's own space decides it.
      const owner = ids.has(topic.owner?.space) ? topic.owner.space : null;
      if (owner ? owner === shown?.id
        : topic.runs.some((r) => mineDirs.has(r.dir)) || (this.repo && repo === this.repo)) { mine.push(topic); continue; }
      if (!this.topicActive(topic)) continue;
      const g = runSplit.others.find((g) => g.runs.some((r) => topic.runs.includes(r)));
      const id = g?.id ?? topic.owner?.space ?? null;
      const name = g?.name ?? allSpaces.find((s) => s.id === id)?.name ?? baseName(repo);
      // A Topic whose space is unknown joins the row of the same name, so one space never shows twice.
      const key = id ?? [...others.keys()].find((k) => others.get(k).name === name) ?? `repo:${repo}`;
      if (!others.has(key)) others.set(key, { id, name, topics: [] });
      if (id && others.has(`repo:${repo}`) && others.get(`repo:${repo}`).name === name) {
        others.get(key).topics.push(...others.get(`repo:${repo}`).topics);
        others.delete(`repo:${repo}`);
      }
      others.get(key).topics.push(topic);
    }
    return { mine, others: [...others.values()] };
  }

  // Snapshot-only work runs when reads complete, before the next frame starts.
  rebuildDerived() {
    const from = [this.runs, this.states, this.bg, this.bgGen];
    if (!this.assignedFrom?.every((x, i) => x === from[i])) {
      this.assigned = assignTasks(this.runs, this.bg.runs, this.bg.sessions,
        Object.fromEntries(Object.entries(this.states).map(([dir, s]) => [dir, s?.finished ?? null])));
      this.assignedFrom = from;
    }
    this.runItems = new WeakMap(this.runs.map((r) => [r,
      pendingItems(r, this.stats.runs[r.dir]?.cards ?? {}, this.stats.pending?.[r.dir] ?? {})]));
    this.taskViews = new WeakMap(); this.stepsCache = new WeakMap();
    for (const topic of this.topics) {
      const editable = !topic.archived && !topic.deleting;
      const last = editable ? timelineTasks(topic).filter((task) => taskGroup(task, topic) === "done" && task.abandonedAt == null).at(-1) : null;
      for (const task of topic.tasks) {
        const list = editable && taskGroup(task, topic) === "done" && task.abandonedAt == null ? nextSteps(task) : [];
        this.stepsCache.set(task, { list, open: list.length > 0 && last === task && !taskFollowers(task, topic).length });
        const dependencies = (task.dependsOn ?? []).map((ref) => dependsState(this.topics, topic, ref));
        const warnings = dependencies.filter((dep) => dep.state !== "done")
          .map((dep) => ({ dep, text: dependencyText(this.topics, topic, dep) }));
        const blockers = dependencies.filter((dep) => ["pending", "stopped", "cycle"].includes(dep.state));
        this.taskViews.set(task, { dependencies, warnings, blockers,
          dependencyHint: blockers.map((dep) => dependencyText(this.topics, topic, dep)).join("；") });
      }
    }
    this.spaceSplit = this.split();
    this.topicOrder = orderTopics(this.spaceSplit.mine);
  }

  context() {
    const space = spaces().find((s) => s.active);
    if (!space) return null;
    const f = focused();
    const cwd = f?.space === space.id && f?.cwd ? f.cwd : null;
    return { on: space.machine ?? null, folder: cwd || space.folder || "" };
  }

  // A new repo: forget what was read and opened for the last one.
  startOver() {
    this.open = null; this.error = null; this.statsError = null;
    this.stats = { calls: {}, runs: {}, finished: {}, pending: {} }; this.statsFor = new Map(); this.bg = { runs: {}, sessions: {} }; this.quota = {};
    this.programs = []; this.programsAt = 0; this.programsBusy = false; this.programsRequest = null;
    this.fold.clear(); this.groupFold.clear(); this.bgMore.clear(); this.timelineMore.clear(); this.showOld = false; this.showArchived = false; this.lastAgent = null;
  }

  refresh(cx) {
    // A read that has not come back in two minutes is dropped, so it cannot hold the panel on old content.
    if (this.loading && Date.now() - this.loadingAt < REFRESH_STUCK) return;
    if (this.loading) { this.token++; this.statsBusy = false; }
    this.loading = true; this.loadingAt = Date.now();
    const token = this.token, ctx = this.ctx, startedAt = Date.now();
    cx.notify();
    cx.spawn(async (cx) => {
      try {
        const files = io(ctx?.on ?? null);
        const repo = ctx ? await findRepo(files, ctx.folder) : null;
        const known = await knownRoots(files);
        if (token !== this.token) return;
        const { runs, topics, states, formats, error } = await loadRuns(files, repo, terminals() ?? [], known);
        if (token !== this.token) return;
        const place = `${ctx?.on ?? null}|${repo}`;
        if (place !== this.place) { this.place = place; this.startOver(); }
        this.repo = repo; this.runs = runs; this.topics = topics; this.states = states; this.formats = formats ?? {}; this.error = error;
        this.rebuildDerived();
        // Operations that finished before this read began are now shown as they are; later ones read again.
        let again = false;
        const readRepos = new Set([topicRepo({ repo }), ...topics.map(topicRepo), ...runs.map((r) => topicRepo(runScope(r))),
          ...known.map((root) => topicRepo(runScope({ dir: `${root}/_` })))].filter(Boolean));
        for (const [k, op] of pendingOps) if (!error && op.on === (ctx?.on ?? null) && readRepos.has(op.repo) && op.doneAt != null) {
          if (op.doneAt <= startedAt) pendingOps.delete(k); else again = true;
        }
        if (again) later(cx, (cx) => { if (token === this.token) this.refresh(cx); });
        later(cx, (cx) => { if (token === this.token) this.refreshStats(cx, files, token); });
        later(cx, (cx) => { if (token === this.token) this.refreshQuota(cx, files, token); });
        later(cx, (cx) => { if (token === this.token) this.refreshPrograms(cx, ctx?.on ?? null, token); });
        // Deleted Topics can still have terminal results queued in their outboxes. The folder's repository
        // and the repositories of the Topics this space shows each deliver their own.
        let reread = false;
        const places = new Set([repo, ...this.split().mine.map(topicRepo)].filter(Boolean));
        for (const place of places) {
          const state = this.formats[`${place === "/" ? "" : place}/.cc-dispatch`]?.state;
          if (state && !["CURRENT", "NEW"].includes(state)) continue;
          const canDeliver = !checking() && (topics.some((topic) => topicRepo(topic) === place)
            || (await files.sh('test -d "$1/.cc-dispatch/topics"', [place])).code === 0);
          if (token !== this.token) return;
          if (!canDeliver) continue;
          const delivered = await topicCmd(files, runs.find((r) => r.hd)?.hd, ["topic", "deliver", "--repo", place]);
          if (token !== this.token) return;
          if (!delivered.ok) this.error = `自动送达失败：${commandError(delivered.out)}`;
          else if (["DELIVERED", "MESSAGE_DELIVERED", "UPDATED"].some((key) => outputValue(delivered.out, key))) reread = true;
        }
        if (reread) {
          const next = await loadRuns(files, repo, terminals() ?? [], known);
          if (token !== this.token) return;
          this.runs = next.runs; this.topics = next.topics; this.states = next.states; this.formats = next.formats ?? {}; this.error = next.error;
          this.rebuildDerived();
        }
        const purge = await loadPurgeRequest(files);
        if (token !== this.token) return;
        if (purge.error) this.error = `读取清理申请失败：${purge.error}`;
        if (purge.request) {
          const key = JSON.stringify([ctx?.on ?? null, purge.request.id]);
          this.seenPurgeRequests ??= new Set();
          if (!this.seenPurgeRequests.has(key)) {
            this.seenPurgeRequests.add(key);
            this.openPurge([], purge.request, known);
          }
        } else {
          this.promptQueuedDispatches(ctx);
        }
      } catch (e) {
        if (token === this.token) this.error = String(e?.message ?? e);
      } finally {
        if (token === this.token) { this.loading = false; cx.notify(); }
      }
    });
  }

  refreshPrograms(cx, on, token = null) {
    if (this.programsBusy ? this.programsRequest?.token === token : Date.now() - this.programsAt < 60000) return;
    this.programsBusy = true;
    const request = this.programsRequest = { token };
    cx.spawn(async (cx) => {
      try {
        const programs = await knownAgents({ on });
        if (this.programsRequest !== request || (token != null && token !== this.token)) return;
        this.programs = programs.filter((p) => p.installed); this.programsAt = Date.now(); this.programsError = null;
      } catch (e) {
        if (this.programsRequest !== request || (token != null && token !== this.token)) return;
        this.programsError = `读不到可用 agent：${e?.message ?? e}`;
      } finally {
        if (this.programsRequest === request) { this.programsRequest = null; this.programsBusy = false; cx.notify(); }
      }
    });
  }

  // Spend and the main agent's background tasks, a slower read than meta.json: live runs (model.js
  // activeRuns: helpers or main agent still going) every poll, other runs when their state.json or calls change.
  refreshStats(cx, files, token) {
    if (this.statsBusy) return;
    const keys = new Map(this.runs.map((r) => [r.dir, statsKey(r, this.states[r.dir])]));
    const want = this.runs.filter((r) => r.live || this.statsFor.get(r.dir) !== keys.get(r.dir));
    if (!want.length) return;
    this.statsBusy = true;
    cx.spawn(async (cx) => {
      try {
        const s = await loadStats(files, want);
        if (token !== this.token) return;
        // The main agents' background tasks, from their transcripts (bg.js).
        const b = await loadBg(files, want);
        if (token !== this.token) return;
        this.statsError = s.error ? `stats: ${s.error}` : b.error ? `tasks: ${b.error}` : null;
        if (!b.error) { Object.assign(this.bg.runs, b.runs); Object.assign(this.bg.sessions, b.sessions); this.bgGen = (this.bgGen ?? 0) + 1; }
        if (s.error) return;
        Object.assign(this.stats.calls, s.calls); Object.assign(this.stats.runs, s.runs); Object.assign(this.stats.finished, s.finished ?? {});
        for (const r of want) this.stats.pending[r.dir] = s.pending?.[r.dir] ?? {};
        for (const r of want) this.statsFor.set(r.dir, keys.get(r.dir));
      } finally {
        if (token === this.token) { this.rebuildDerived(); this.statsBusy = false; cx.notify(); }
      }
    });
  }

  // Each live run's main agent's quota, per subscription (claude, codex), at most every QUOTA_POLL.
  refreshQuota(cx, files, token) {
    const now = Date.now(), want = new Map();
    for (const r of this.runs) {
      if (!r.live) continue;
      const agent = runQuotaAgent(r, terminals() ?? []);
      if (agent && !want.has(agent)) want.set(agent, r.hd);
    }
    for (const [agent, hd] of want) {
      const cur = this.quota[agent];
      if (cur?.busy ? cur.token === token : (cur && now - cur.at < QUOTA_POLL)) continue;
      const request = this.quota[agent] = { ...(cur ?? { q: null }), at: now, busy: true, token };
      cx.spawn(async (cx) => {
        const q = await loadQuota(files, hd, agent).catch(() => null);
        if (token !== this.token || this.quota[agent] !== request) return;
        this.quota[agent] = { q, at: Date.now(), busy: false };
        cx.notify();
      });
    }
  }

  // Under a live run's head: the subscription its main agent runs on and how much of each window is used.
  renderQuota(t, r) {
    if (!r.live) return null;
    const agent = runQuotaAgent(r, terminals() ?? []);
    const v = agent ? quotaView(agent, this.quota[agent]?.q) : null;
    if (!v) return null;
    const color = { high: t.ansi1, warn: t.ansi3, ok: t.muted };
    const clock = (ms) => { const d = new Date(ms); return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`; };
    const tip = v.windows.map((w) => `${w.text}${w.resets ? ` · 重置于 ${new Date(w.resets).toDateString() === new Date().toDateString() ? clock(w.resets) : `${new Date(w.resets).getMonth() + 1}/${new Date(w.resets).getDate()} ${clock(w.resets)}`}` : ""}`).join("\n")
      + `\n来源：${v.source === "magpie" ? "magpie" : "agent 自己的日志"}`;
    return h_flex().id(`quota-${r.dir}`).flex_none().pl(30).pr(10).pb(6).gap(6).items_center().flex_wrap()
      .text_size(S().label).tooltip(tip)
      .child(icon("gauge", 11, t.muted))
      .child(div().flex_none().text_color(t.muted).child(`主 agent · ${v.label}`))
      .children(v.windows.map((w) => div().flex_none().text_color(color[w.level]).when(w.level !== "ok", (el) => el.font_semibold()).child(w.text)));
  }

  // The Claude a hand-off goes to: the one that dispatched the call, else the focused agent.
  receiver(c) {
    const every = agents() ?? [];
    const parent = c.parent && every.find((a) => a.address === c.parent);
    if (parent) return parent;
    const space = (spaces() ?? []).find((s) => s.active)?.id;
    const all = every.filter((a) => a.space === space);
    const f = all.find((a) => a.focused);
    if (f && !(f.address === c.address)) { this.lastAgent = f.address; return f; }
    return all.find((a) => a.address === this.lastAgent) ?? null;
  }

  render(cx) {
    if (this.role === "toggle") return toggle();
    if (this.role !== "panel") return this.renderDialog();
    const t = theme();

    // Follow the shown space and its focused folder. Focus moving (a dialog or peek opening and closing,
    // another folder of the same repo) only re-reads; what is shown starts over only when the repo changes.
    const ctx = this.context(), key = ctx ? `${ctx.on}|${ctx.folder}` : "";
    if (key !== this.ctxKey) {
      if ((ctx?.on ?? null) !== (this.ctx?.on ?? null)) this.formats = {};
      this.ctxKey = key; this.ctx = ctx; this.token++; this.loading = false; this.statsBusy = false;
      this.scrollTop = 0; this.slotHeights.clear(); this.stickySig = "";
      later(cx, (cx) => this.refresh(cx));
    }
    if (this.dependencyVersion !== dependencyVersion) {
      this.dependencyVersion = dependencyVersion;
      later(cx, (cx) => this.refresh(cx));
    }
    if (this.pendingVersion !== pendingVersion) {
      this.pendingVersion = pendingVersion;
      if (this.ctxKey) later(cx, (cx) => this.refresh(cx));
    }
    if (this.approvalVersion !== approvalVersion) {
      this.approvalVersion = approvalVersion;
      later(cx, (cx) => this.refresh(cx));
    }
    // Helpers came, went or relabelled themselves: re-read meta.json now, not at the next poll.
    const live = (terminals() ?? []).filter((x) => x?.labels?.["cc.run"]);
    const liveKey = live.map((x) => `${x.address}:${x.state}:${JSON.stringify(x.labels)}`).sort().join("|");
    if (liveKey !== this.liveKey) { this.liveKey = liveKey; if (this.ctxKey) later(cx, (cx) => this.refresh(cx)); }
    const spaceKey = JSON.stringify([(spaces() ?? []).map((space) => [space.id, space.active, space.name, space.folder, space.machine]),
      (terminals() ?? []).map((terminal) => [terminal.address, terminal.space, terminal.labels?.["herdr.space"]])]);
    if (spaceKey !== this.spaceKey) {
      this.spaceKey = spaceKey;
      later(cx, (cx) => { this.rebuildDerived(); cx.notify(); });
    }
    const shown = this.shown();
    if (shown && this.wasHidden) later(cx, (cx) => this.refresh(cx));
    this.wasHidden = !shown;

    const node = find(layout(), PANEL);
    return v_flex().id("cc-dispatch").size_full().min_h(0).rounded(10).overflow_hidden()
      .bg(t.background).border_1().border_color(t.border).text_color(t.foreground).text_size(S().body)
      .child(h_flex().h(42).flex_none().pl(14).pr(8).gap(8).items_center().bg(t.chrome).border_b(1).border_color(t.border)
        .child(mark(17, t.accent))
        .child(div().text_size(S().title).font_semibold().child("Dispatch"))
        .child(div().flex_1())
        .child(this.renderTopicList(t))
        .child(this.renderMore(t))
        .child(h_flex().id("locate").size(24).justify_center().items_center().rounded(6).cursor_pointer().hover((s) => s.bg(t.hover))
          .tooltip("定位当前窗口的 Topic 或 Task").on_mouse_down("left", stop).on_click((_e, cx) => this.locate(cx))
          .child(icon("locate", 13, t.muted)))
        .child(h_flex().id("refresh").size(24).justify_center().items_center().rounded(6).cursor_pointer().hover((s) => s.bg(t.hover))
          .on_mouse_down("left", stop).on_click((_e, cx) => this.refresh(cx))
          .child(this.loading ? icon("ring", 13, t.muted).spin(900) : icon("refresh", 13, t.muted)))
        .when(Boolean(node), (el) => el.child(h_flex().id("close").size(24).justify_center().items_center().rounded(6).cursor_pointer().hover((s) => s.bg(t.hover))
          .on_mouse_down("left", stop).on_click(() => run("layout.hide", { id: PANEL })).child(icon("close", 14, t.muted)))))
      .child(this.renderTopics(t, cx))
      .child(this.renderFooter(t));
  }

  topicActive(topic) {
    return !topic.archived && (topic.pausedAt || topic.approvals?.open.length > 0 || topic.approvals?.readFailed
      || topic.tasks.some((task) => ["active", "you"].includes(taskGroup(task, topic))));
  }

  topicRunning(topic) {
    return topic.tasks.some((task) => taskGroup(task, topic) === "active" && this.taskStage(topic, task) === "working");
  }

  topicHD(topic) { return topic?.runs.find((r) => r.hd)?.hd ?? this.runs.find((r) => r.hd)?.hd ?? null; }

  topicRepo(topic) {
    return topic ? topicRepo(topic) : topicRepo({ repo: this.repo });
  }

  requireSource(cx, p) {
    const problem = sourceProblem(p);
    if (!problem) return true;
    this.failed = problem; cx.notify();
    return false;
  }

  // Forms only need serializable metadata; render/group/summary keep the original model objects.
  topicProps(topic) {
    return topic ? { id: topic.id, title: topic.title, archived: topic.archived, pausedAt: topic.pausedAt,
      deleting: topic.deleting, follows: topic.follows ?? [], messages: topic.messages, repo: topicRepo(topic), dir: topicDir(topic), on: this.ctx?.on ?? null,
      owner: topic.owner, presence: ownerPresence(topic.owner, agents()), ownerNotes: topic.ownerNotes, release: topic.release,
      tasks: topic.tasks.map((task) => ({ id: task.id, title: task.title, kind: task.kind, detail: task.detail,
        run: task.runDir, request: task.request, createdAt: task.createdAt, finishedAt: task.finishedAt, abandonedAt: task.abandonedAt,
        summaryLine: task.summaryLine, next: task.next, artifacts: task.artifacts, dependsOn: [...(task.dependsOn ?? [])] })),
      runs: topic.runs.map((r) => ({ id: r.id, dir: r.dir, repo: topicRepo(runScope(r)), hd: r.hd })) } : null;
  }

  communicationProps(topic) {
    const repo = this.topicRepo(topic), legacy = repo == null && !this.topics.some((peer) => topicRepo(peer) != null);
    return { topic: this.topicProps(topic), repo, hd: this.topicHD(topic), on: this.ctx?.on ?? null,
      space: this.topicSpace(topic)?.id ?? (spaces() ?? []).find((space) => space.active)?.id, programs: this.programs,
      peers: this.topics.filter((p) => this.topicRepo(p) === repo && (repo != null || legacy))
        .map((p) => ({ id: p.id, title: p.title, archived: p.archived, deleting: p.deleting,
          repo: topicRepo(p), dir: topicDir(p), on: this.ctx?.on ?? null })) };
  }

  openMessages(p) {
    openOverlay({ mod: "cc-dispatch", kind: "dialog", width: 760, height: 720,
      props: { ...p, role: "messages", title: `${p.topic.title} · 消息` } });
  }

  openForm(role, topic, extra = {}) {
    const ownerLive = ownerPresence(topic?.owner, agents()) !== "absent";
    openOverlay({ mod: "cc-dispatch", kind: "dialog", width: 560, height: role === "dispatch" ? 760 : role === "task" ? 720 : role === "owner-takeover" ? 620 : role === "abandon" ? 500 : role === "owner-summon" ? 380 : 430,
      props: { role, topic: this.topicProps(topic), repo: this.topicRepo(topic), hd: this.topicHD(topic),
        on: this.ctx?.on ?? null, space: topic ? this.topicSpace(topic)?.id ?? (spaces() ?? []).find((s) => s.active)?.id : (spaces() ?? []).find((s) => s.active)?.id,
        ownerLive, programs: this.programs, ...extra } });
  }

  // Auto-opens the dispatch agent picker when an agent/skill queues a new_tab Task dispatch.
  promptQueuedDispatches(ctx) {
    this.seenDispatchRequests ??= new Set();
    for (const topic of this.spaceSplit?.mine ?? []) {
      if (topic.archived || topic.deleting || topic.pausedAt) continue;
      for (const task of topic.tasks ?? []) {
        const req = task.request;
        if (!req || req.type !== "dispatch" || req.target !== "new_tab" || req.approved?.by === "user") continue;
        if (task.runDir || task.run || requestState(task, topic) !== "queued") continue;
        const key = JSON.stringify([ctx?.on ?? null, topicKey(topic), task.id, req.id]);
        if (this.seenDispatchRequests.has(key)) continue;
        const view = this.taskViews?.get(task);
        const blockers = view?.blockers ?? (task.dependsOn ?? []).map((ref) => dependsState(this.topics, topic, ref))
          .filter((dep) => ["pending", "stopped", "cycle"].includes(dep.state));
        if (blockers.length) continue;
        this.seenDispatchRequests.add(key);
        this.openForm("dispatch", topic, { task, dependencyHint: "" });
        return;
      }
    }
  }

  openOwnerSummon(topic) {
    if (ownerPresence(topic.owner, agents()) !== "absent" || topic.archived || topic.deleting
      || topic.runs.some((r) => r.control?.state === "stopping")) return;
    this.openForm("owner-summon", topic);
  }

  openTaskFinish(topic, task) {
    const runDir = task?.run?.dir ?? task?.runDir;
    if (!runDir || topic.archived || topic.deleting) return;
    openOverlay({ mod: "cc-dispatch", kind: "dialog", width: 520, height: 390,
      props: { role: "task-finish", topic: this.topicProps(topic),
        task: { id: task.id, title: task.title, kind: task.kind, runDir },
        defaultLine: `已完成「${task.title}」`,
        repo: this.topicRepo(topic), hd: this.topicHD(topic), on: this.ctx?.on ?? null } });
  }

  openOwnerTakeover(topic) {
    if (topic.archived || topic.deleting || topic.runs.some((r) => r.control?.state === "stopping")) return;
    this.openForm("owner-takeover", topic);
  }

  openDependencies(topic, task) {
    if (topic.archived || topic.deleting || task.runDir || task.run || taskGroup(task, topic) !== "queued") return;
    const repo = this.topicRepo(topic);
    openOverlay({ mod: "cc-dispatch", kind: "dialog", width: 560, height: 700,
      props: { role: "dependencies", topic: this.topicProps(topic),
        task: { id: task.id, title: task.title, dependsOn: [...(task.dependsOn ?? [])] },
        groups: dependencyChoices(this.topics, topic, task), blockRefs: taskBlockRefs(this.topics, topic, task),
        repo, hd: this.topicHD(topic), on: this.ctx?.on ?? null } });
  }

  command(cx, topic, op, args = [], then = null) {
    if (op === "delete") { this.openTopicControl(topic, op); return; }
    const arg = (name) => { const i = args.indexOf(name); return i >= 0 ? args[i + 1] : null; };
    const problem = sourceProblem({ topic });
    if (problem) { this.error = problem; cx.notify(); return; }
    const on = this.ctx?.on ?? null, task = arg("--task"), item = arg("--items") ?? arg("--item");
    const key = beginOp(on, topic, op, task ? "task" : item ? "item" : "topic", task ?? item);
    if (!key) return;
    const token = this.token, files = io(on), hd = this.topicHD(topic), repo = this.topicRepo(topic);
    this.error = null; cx.notify();
    let ok = false;
    cx.spawn(async (cx) => {
      try {
        const res = await topicCmd(files, hd, ["topic", op, "--repo", repo, "--topic", topic.id, ...args]);
        ok = res.ok;
        if (token !== this.token) return;
        if (!res.ok) this.error = commandError(res.out);
      } catch (e) {
        if (token === this.token) this.error = String(e?.message ?? e);
      } finally {
        endOp(key, ok); cx.notify();
        if (ok && then && token === this.token) then(cx);
      }
    });
  }

  // The space a Topic belongs to: the one that started it, else the one opened on its repository.
  // The owner's space, else the space its runs were dispatched from (the same rule as the run list), else
  // the space opened on its repository.
  topicSpace(topic) {
    const all = spaces() ?? [], live = terminals() ?? [], byRepo = repoSpaces(this.runs, live, all);
    const id = topic.owner?.space ?? topic.runs.map((r) => runSpace(r, live, all, byRepo)).find(Boolean);
    return all.find((s) => s.id === id) ?? all.find((s) => s.folder === topicRepo(topic)) ?? null;
  }

  // The title bar's Topic list: every Topic this panel knows, grouped by space (this space first, then the
  // space with the latest activity), newest activity first in each group. A row opens its Topic (or its
  // space); delete goes through the purge confirmation, archiving an ended Topic first.
  topicDeleteBlockers(topic) {
    const reasons = [];
    if (this.pendingOf(topic) || topic.deleting) reasons.push("正在处理中");
    if (topic.pausedAt) reasons.push("Topic 已暂停");
    if (topic.approvals?.open?.length > 0) reasons.push(`有 ${topic.approvals.open.length} 条待审批`);
    if (ownerPresence(topic.owner, agents()) === "busy") reasons.push("负责人正在忙");
    if (topic.ownerNotes?.state === "requested") reasons.push("负责人正在整理讨论");
    const activeTasks = (topic.tasks ?? []).filter((task) => ["active", "you"].includes(taskGroup(task, topic)));
    if (activeTasks.length) reasons.push(`有 ${activeTasks.length} 个进行中或待处理 Task`);
    const queuedReq = (topic.tasks ?? []).filter((task) => taskGroup(task, topic) === "queued" && Boolean(requestState(task, topic)));
    if (queuedReq.length) reasons.push(`有 ${queuedReq.length} 个待派发请求`);
    const activeGigs = (topic.gigs ?? []).filter((g) => g.finishedAt == null);
    if (activeGigs.length) reasons.push(`有 ${activeGigs.length} 个进行中临时任务`);
    const liveHelpers = (topic.runs ?? []).flatMap((r) => r.calls ?? []).filter((c) => c.state === "live" && c.status === "working");
    if (liveHelpers.length) reasons.push(`有 ${liveHelpers.length} 个运行中子 agent`);
    return reasons;
  }

  openCleanup(tab = "backups") {
    const { mine } = this.spaceSplit;
    const topics = [...mine, ...this.topics.filter((x) => !mine.includes(x))].map((topic) => {
      const blockers = this.topicDeleteBlockers(topic);
      return {
        ...this.topicProps(topic),
        key: topicKey(topic),
        repo: topicRepo(topic),
        on: sourceOn(topic, this.ctx?.on),
        hd: this.topicHD(topic),
        here: mine.includes(topic),
        updatedAt: topic.updatedAt ?? 0,
        taskCount: topic.tasks?.length ?? 0,
        blockers,
        canArchive: !topic.archived && !blockers.length,
        canDelete: !this.pendingOf(topic) && !topic.deleting && (Boolean(topic.archived) || !blockers.length),
      };
    });
    openOverlay({ mod: "cc-dispatch", kind: "dialog", width: 680, height: 620,
      props: { role: "cleanup", tab, topics, hd: this.topicHD(null), repo: this.repo, on: this.ctx?.on ?? null } });
  }

  renderTopicList(t) {
    const { mine } = this.spaceSplit, shown = (spaces() ?? []).find((s) => s.active) ?? null;
    const newest = (list) => [...list].sort((a, b) => (b.updatedAt ?? 0) - (a.updatedAt ?? 0) || String(b.id).localeCompare(String(a.id)));
    const groups = new Map();
    for (const topic of this.topics.filter((x) => !mine.includes(x))) {
      const space = this.topicSpace(topic), key = space?.id ?? `repo:${topicRepo(topic)}`;
      if (!groups.has(key)) groups.set(key, { name: space?.name || baseName(topicRepo(topic)), topics: [] });
      groups.get(key).topics.push(topic);
    }
    const others = [...groups.values()].map((g) => ({ ...g, topics: newest(g.topics) }))
      .sort((a, b) => (b.topics[0].updatedAt ?? 0) - (a.topics[0].updatedAt ?? 0));
    const all = [...(mine.length ? [{ name: shown?.name || baseName(this.repo ?? "") || "当前空间", topics: newest(mine), here: true }] : []), ...others];
    const close = (cx) => { this.headerMenu = null; cx.notify(); };
    const row = (topic, here) => {
      const key = topicKey(topic), pending = this.pendingOf(topic) || topic.deleting;
      const waiting = topic.approvals?.open.length > 0 || topic.tasks.some((task) => taskGroup(task, topic) === "you");
      const state = waiting ? "blocked" : this.topicRunning(topic) ? "working" : this.topicActive(topic) ? "review" : "done";
      const blockers = this.topicDeleteBlockers(topic);
      const canArchive = !pending && !topic.archived && !blockers.length;
      const canDelete = !pending && (topic.archived || !blockers.length);
      const tip = pending ? "正在处理…" : canDelete ? "直接删除 Topic、运行、代码与相关 session"
        : `禁止删除：${blockers.join("、")}`;
      return h_flex().id(`list-${key}`).h(32).flex_none().pl(8).pr(4).gap(6).items_center().rounded(6).cursor_pointer()
        .hover((s) => s.bg(t.hover))
        .on_click((_e, cx) => { close(cx); this.openListed(topic, here, cx); })
        .child(dot(t, state, topic.pausedAt ? { state: "paused" } : null))
        .child(div().flex_1().min_w(0).truncate().tooltip(String(topic.title)).text_size(S().body)
          .text_color(topic.archived ? t.muted : t.foreground).child(topic.title))
        .when(Boolean(topic.archived), (el) => el.child(div().flex_none().text_size(S().label).text_color(t.muted).child("已归档")))
        .when(Boolean(topic.updatedAt), (el) => el.child(div().flex_none().text_size(S().label).text_color(t.muted).child(ago(topic.updatedAt))))
        .when(canArchive, (el) => el.child(h_flex().id(`list-archive-${key}`).size(24).flex_none().justify_center().items_center().rounded(6)
          .tooltip("快速归档").cursor_pointer().hover((s) => s.bg(t.hover)).on_mouse_down("left", stop)
          .on_click((_e, cx) => { cx.stop_propagation(); close(cx); this.command(cx, topic, "archive"); })
          .child(icon("archive", 12, t.muted))))
        .child(h_flex().id(`list-delete-${key}`).size(24).flex_none().justify_center().items_center().rounded(6).tooltip(tip)
          .on_mouse_down("left", stop)
          .when(canDelete, (el) => el.cursor_pointer().hover((s) => s.bg(t.hover)).on_click((_e, cx) => {
            cx.stop_propagation(); close(cx); this.deleteListed(topic, cx);
          }))
          .child(pending ? icon("ring", 12, t.muted).spin(900) : icon("trash", 12, canDelete ? t.ansi1 : t.muted)));
    };
    const list = v_flex().id("topic-list").flex_1().min_h(0).overflow_y_scroll().p(4).gap(1);
    if (!all.length) list.child(div().px(8).py(8).text_size(S().small).text_color(t.muted).child("还没有 Topic"));
    all.forEach((g, i) => {
      list.child(div().flex_none().px(8).pt(i ? 8 : 4).pb(2).truncate().tooltip(String(g.name)).text_size(S().label).text_color(t.muted)
        .child(g.here ? `${g.name} · 当前空间` : g.name));
      list.children(g.topics.map((topic) => row(topic, Boolean(g.here))));
    });
    const popoverContent = v_flex().id("topic-list-wrap").w(370).max_h(480)
      .bg(t.background).border_1().border_color(t.border).rounded(8).shadow_lg().overflow_hidden()
      .child(list)
      .when(this.ctx?.on == null, (el) => el.child(
        h_flex().id("list-cleanup").h(32).flex_none().px(10).gap(6).items_center()
          .border_t(1).border_color(t.border).bg(t.chrome).cursor_pointer().hover((s) => s.bg(t.hover))
          .on_click((_e, cx) => { close(cx); this.openCleanup("delete"); })
          .child(icon("trash", 12, t.muted))
          .child(div().text_size(S().small).text_color(t.muted).child("批量归档 / 删除 / 清理备份…"))));
    const count = mine.filter((topic) => !topic.archived).length;
    return Popover.new("topics-popover").anchor("top_right")
      .open(this.headerMenu === "topics").on_open_change((open, cx) => { this.headerMenu = open ? "topics" : null; cx.notify(); })
      .trigger(h_flex().id("topics-button").h(26).px(8).gap(5).flex_none().items_center().rounded(6).cursor_pointer()
        .border_1().border_color(t.border).hover((s) => s.bg(t.hover)).tooltip("全部 Topic")
        .text_size(S().small).text_color(t.foreground)
        .child(icon("inbox", 12, t.muted)).child(`Topic ${count}`).child(icon("chevron-down", 11, t.muted)))
      .content(popoverContent);
  }

  openListed(topic, here, cx) {
    if (!here) {
      const space = this.topicSpace(topic);
      if (space) run("space.select", { id: space.id });
      return;
    }
    if (topic.archived) this.showArchived = true;
    else this.showOld = true;
    this.fold.set(topicKey(topic), false);
    this.jump = { key: `topic:${topicKey(topic)}`, steps: 1 }; cx.notify();
  }

  deleteListed(topic) {
    this.openPurge([topic], null, [], false, !topic.archived);
  }

  // The title bar's "⋯" menu: actions on the whole panel, one row each.
  renderMore(t) {
    const close = (cx) => { this.headerMenu = null; cx.notify(); };
    const entries = [
      this.repo && ["new-topic", "新建 Topic", "task", () => this.openForm("newtopic", null)],
      this.repo && this.ctx?.on == null && ["import-topic", "导入 Topic", "download", () => {
        openOverlay({ mod: "cc-dispatch", kind: "dialog", width: 560, height: 390,
          props: { role: "topicimport", repo: this.repo, hd: this.topicHD(null), on: null } });
      }],
      this.ctx?.on == null && ["models", "子 agent 模型", "bot", (cx) => this.openModels(cx)],
      this.ctx?.on == null && ["cleanup", "清理数据…", "trash", () => this.openCleanup("backups")],
    ].filter(Boolean);
    const menu = v_flex().id("more-menu").w(180).p(4).gap(1).bg(t.background).border_1().border_color(t.border).rounded(8).shadow_lg();
    if (!entries.length) menu.child(div().px(8).py(8).text_size(S().small).text_color(t.muted).child("先打开一个仓库的空间"));
    menu.children(entries.map(([id, text, name, fn]) => h_flex().id(id).h(30).px(8).gap(8).flex_none().items_center().rounded(6)
      .cursor_pointer().hover((s) => s.bg(t.hover)).text_size(S().body)
      .on_click((_e, cx) => { close(cx); fn(cx); })
      .child(icon(name, 13, t.muted)).child(text)));
    return Popover.new("more-popover").anchor("top_right")
      .open(this.headerMenu === "more").on_open_change((open, cx) => { this.headerMenu = open ? "more" : null; cx.notify(); })
      .trigger(h_flex().id("more").size(24).justify_center().items_center().rounded(6).cursor_pointer().hover((s) => s.bg(t.hover))
        .tooltip("更多操作").child(icon("more", 14, t.muted)))
      .content(menu);
  }

  // The dispatch table's models: read through `hd_dispatch.py table`, edited in a dialog, saved over the version read.
  openModels(cx) {
    const hd = this.topicHD(null);
    cx.spawn(async () => {
      const res = await topicCmd(io(null), hd, ["table"]).catch((e) => ({ ok: false, out: String(e?.message ?? e) }));
      const data = res.ok ? parseJSON(res.out) : null;
      if (!data?.table) {
        notify({ title: "读不到派发表", level: "error", body: commandError(res.out) });
        return;
      }
      openOverlay({ mod: "cc-dispatch", kind: "dialog", width: 760, height: 680, props: { role: "models", hd, data } });
    });
  }

  renderModels(t, p, close) {
    const z = S(), table = this.models, choices = p.data?.choices ?? {};
    if (!choices.magpie) return dialogFrame(t, "models", "子 agent 模型", [
      note(t, "本机没有 magpie，装好 magpie 后才能修改子 agent 模型。"),
    ], [
      dialogButton("cancel", "取消", t, close),
      dialogButton("go", "保存", t, () => {}, "primary", false),
    ], close);
    const agents = Object.keys(table.agents ?? {}).filter((name) => Object.hasOwn(choices.agents ?? {}, name));
    const agentOptions = agents.map((a) => [a, agentLabel(a)]);
    const groups = (agent) => choices.agents?.[agent]?.groups ?? [];
    const efforts = (agent, model) => groups(agent).flatMap((group) => group.models).find((entry) => entry.id === model)?.efforts ?? MODEL_EFFORTS;
    const roleEfforts = (role) => efforts(role.agent, role.model || table.agents?.[role.agent]?.model);
    const adjustRole = (role) => { if (role.effort && !roleEfforts(role).includes(role.effort)) delete role.effort; };
    const modelOptions = (agent, value, defaults = false) => {
      const options = groups(agent).flatMap((group) => [[null, group.source], ...group.models.map((entry) => [entry.id, entry.label])]);
      if (defaults) options.unshift(["", "默认"]);
      if (value && !options.some(([id]) => id === value)) options.unshift([value, `${value}（当前账号不可用）`]);
      return options;
    };
    const pick = (id, value, options, onPick, wide = false) => Popover.new(`${id}-pop`).anchor("top_left")
      .open(this.choiceOpen === id).on_open_change((open, cx) => { this.choiceOpen = open ? id : null; cx.notify(); })
      .trigger(h_flex().id(id).h(28).px(8).gap(4).items_center().rounded(6).border_1().border_color(t.input)
        .when(wide, (el) => el.flex_1().min_w(0)).when(!wide, (el) => el.w(112).flex_none())
        .bg(t.raised).cursor_pointer().hover((s) => s.bg(t.hover))
        .child((() => { const shown = options.find(([option]) => option === value)?.[1] ?? agentLabel(value) ?? "";
          return div().flex_1().min_w(0).truncate().tooltip(shown).text_size(z.small).child(shown); })())
        .child(icon("chevron-down", 11, t.muted)))
      .content(v_flex().id(`${id}-menu`).w(wide ? 320 : 130).max_h(280).overflow_y_scrollbar()
        .p(4).gap(1).bg(t.background).border_1().border_color(t.border).rounded(8).shadow_lg()
        .children(options.map(([option, label], index) => option === null
          ? div().id(`${id}-group-${index}`).flex_none().px(8).pt(6).pb(3).text_size(z.small).text_color(t.muted).font_semibold().child(label)
          : h_flex().id(`${id}-${option || "default"}`).h(26).flex_none().px(8).items_center().rounded(5)
          .cursor_pointer().hover((style) => style.bg(t.hover)).text_size(z.small).text_color(option === value ? t.foreground : t.muted)
          .when(option === value, (el) => el.font_semibold())
          .on_click((_event, cx) => { onPick(option); this.choiceOpen = null; this.failed = null; cx.notify(); }).child(label))));
    const head = (...labels) => h_flex().flex_none().gap(8).text_size(z.small).text_color(t.muted)
      .children(labels.map(([text, width]) => width ? div().w(width).flex_none().child(text) : div().flex_1().child(text)));
    const body = v_flex().id("models-body").flex_1().min_h(0).gap(8).pr(6).overflow_y_scrollbar()
      .child(div().flex_none().font_semibold().child("各 agent 默认"))
      .child(head(["agent", 112], ["模型"], ["档位", 112]))
      .children(agents.map((name) => h_flex().id(`agent-${name}`).flex_none().gap(8).items_center()
        .child(div().w(112).flex_none().child(agentLabel(name)))
        .child(pick(`agent-${name}-model`, table.agents[name].model, modelOptions(name, table.agents[name].model), (value) => {
          const agent = table.agents[name], supported = efforts(name, value);
          agent.model = value;
          if (!supported.includes(agent.effort)) agent.effort = supported.includes("medium") ? "medium" : supported[0];
          for (const spec of Object.values(table.tasks ?? {}))
            for (const role of Object.values(spec.roles ?? {})) if (role.agent === name && !role.model) adjustRole(role);
        }, true))
        .child(pick(`agent-${name}-effort`, table.agents[name].effort, efforts(name, table.agents[name].model).map((effort) => [effort, effort]),
          (value) => { table.agents[name].effort = value; }))));
    for (const [kind, spec] of Object.entries(table.tasks ?? {})) {
      body.child(div().flex_none().pt(8).font_semibold().child(`${KIND_NAMES[kind] ?? kind}（${kind}）`))
        .child(head(["角色", 112], ["派给", 112], ["不可用时", 112], ["模型"], ["档位", 112]));
      for (const [role, r] of Object.entries(spec.roles ?? {})) {
        const id = `role-${kind}-${role}`;
        const fallbacks = [...agentOptions.filter(([a]) => a !== r.agent), ["skip", "跳过"], ["ask", "问我"]];
        body.child(h_flex().id(id).flex_none().gap(8).items_center()
          .child(div().w(112).flex_none().truncate().tooltip(role).child(role))
          .child(pick(`${id}-agent`, r.agent, agentOptions, (value) => { r.agent = value; if (r.fallback === value) r.fallback = "ask";
            if (r.model && !groups(value).some((group) => group.models.some((entry) => entry.id === r.model))) delete r.model;
            adjustRole(r); }))
          .child(pick(`${id}-fallback`, r.fallback, fallbacks, (v) => { r.fallback = v; }))
          .child(pick(`${id}-model`, r.model ?? "", modelOptions(r.agent, r.model, true), (value) => {
            if (value) r.model = value; else delete r.model;
            adjustRole(r);
          }, true))
          .child(pick(`${id}-effort`, r.effort ?? "", [["", "默认"], ...roleEfforts(r).map((effort) => [effort, effort])],
            (value) => { if (value) r.effort = value; else delete r.effort; })));
      }
    }
    const save = (_e, cx) => {
      if (!choices.magpie || this.sending) return;
      const edited = JSON.parse(JSON.stringify(table));
      const empty = agents.find((name) => !edited.agents[name].model?.trim());
      if (empty) { this.failed = `${agentLabel(empty)} 的默认模型不能为空。`; cx.notify(); return; }
      this.sending = true; this.failed = null; cx.notify();
      cx.spawn(async (cx) => {
        const res = await topicCmd(io(null), p.hd, ["table", "--save", JSON.stringify(edited), "--base", this.modelsVersion])
          .catch((e) => ({ ok: false, out: String(e?.message ?? e) }));
        this.sending = false;
        if (res.ok) {
          notify({ title: "子 agent 模型已保存", level: "success", body: "下一次派发起生效。" });
          close();
          return;
        }
        this.failed = outputValue(res.out, "FAILURE") === "TABLE_CHANGED"
          ? "派发表在你编辑时被别处改过了，关掉后重新打开再改。" : `保存失败：${commandError(res.out)}`;
        cx.notify();
      });
    };
    return dialogFrame(t, "models", "子 agent 模型", [
      body,
      this.failed && note(t, this.failed, t.ansi1),
    ], [
      dialogButton("cancel", "取消", t, close),
      dialogButton("go", this.sending ? "正在保存…" : "保存", t, save, "primary", !this.sending),
    ], close);
  }

  attachSlot(el, slot, setId = false) {
    if (setId) el.id(slot.key);
    el.on_size_change(({ height }, cx) => {
      this.slotHeights ??= new Map();
      if (this.slotHeights.get(slot.key) === height) return;
      this.slotHeights.set(slot.key, height);
      this.syncSticky(cx);
    })
      .on_scroll_wheel((event, cx) => this.applyScrollWheel(event, cx, true));
    return el;
  }

  applyScrollWheel(event, cx, fromSlot) {
    const dy = event?.delta?.y ?? 0;
    if (!dy) return;
    const sig = `${dy}|${event?.position?.x ?? ""}|${event?.position?.y ?? ""}|${event?.touch_phase ?? ""}`;
    const now = Date.now();
    // Deduplicate when a wheel event bubbles from a child slot up to the scroll body in the same frame.
    if (!fromSlot && this._lastWheel && this._lastWheel.sig === sig && now - this._lastWheel.at < 8) return;
    if (fromSlot) this._lastWheel = { sig, at: now };
    const info = stickyHeaders(this.layoutSlots, this.slotHeights, this.scrollTop, this.viewportHeight);
    this.scrollTop = Math.max(0, Math.min((this.scrollTop || 0) - dy, info.maxScroll));
    this.syncSticky(cx);
  }

  syncSticky(cx) {
    const sticky = stickyHeaders(this.layoutSlots, this.slotHeights, this.scrollTop, this.viewportHeight);
    this.scrollTop = sticky.scrollTop;
    const sig = stickySignature(sticky);
    if (sig === this.stickySig) return;
    this.stickySig = sig;
    cx?.notify?.();
  }

  renderStickyHeaders(t, sticky) {
    const topic = sticky?.topic;
    if (!topic) return null;
    const tKey = topicKey(topic);
    const active = this.topicActive(topic);
    const waiting = topic.approvals?.open.length > 0 || topic.tasks.some((task) => taskGroup(task, topic) === "you");
    const paused = Boolean(topic.pausedAt);
    const running = this.topicRunning(topic);
    const pending = this.pendingOf(topic);
    const accentEdge = paused ? t.ansi3 : waiting ? t.blocked : running ? t.working : active ? t.accent : null;
    const frame = paused ? t.ansi3 : waiting ? t.blocked : active ? tint(t.accent, "99") : tint(t.muted, "77");
    const topicRow = h_flex().id("sticky-topic").h(STICKY_TOPIC_H).flex_none().pl(8).pr(8).gap(7).items_center()
      .bg(t.raised).cursor_pointer().hover((s) => s.bg(t.hover))
      .tooltip(`${topic.title} · 点击回到 Topic 顶部`)
      .on_click((_e, cx) => { this.jump = { key: `topic:${tKey}`, steps: 1 }; cx.notify(); })
      .when(Boolean(accentEdge), (el) => el.child(div().w(3).h(16).flex_none().rounded_full().bg(accentEdge)))
      .child(dot(t, waiting ? "blocked" : running ? "working" : active ? "review" : "done", paused ? { state: "paused" } : topic.deleting ? { state: "stopping" } : null))
      .child(div().flex_1().min_w(0).truncate().tooltip(`${topic.title} · 点击回到 Topic 顶部`).text_size(S().body).font_semibold()
        .text_color(topic.archived || pending ? t.muted : t.foreground).child(topic.title))
      .child(div().flex_none().text_size(S().label).text_color(t.muted).child("Topic"));

    let taskSlot = null;
    if (sticky.task) {
      const task = sticky.task, kKey = taskKey(topic, task.id);
      const r = task.run, group = taskGroup(task, topic), stage = this.taskStage(topic, task);
      const taskRunning = Boolean(r) && group === "active" && stage === "working";
      const handoff = taskHandoff(task);
      const executor = handoff ? this.renderHandoffExecutor(t, `sticky-${kKey}`, handoff)
        : this.renderExecutor(t, task.agent ?? task.request?.agent);
      const taskBorder = group === "you" ? tint(t.ansi3, "88") : taskRunning ? tint(t.working, "66") : t.border;
      const taskRow = h_flex().id("sticky-task").h(STICKY_TASK_H).w_full().pl(18).pr(8).gap(6).items_center()
        .bg(t.surface).border_t(1).border_color(t.border).cursor_pointer().hover((s) => s.bg(t.hover))
        .tooltip(`${task.title} · 点击回到 Task 顶部`)
        .on_click((_e, cx) => { this.jump = { key: kKey, steps: 1 }; cx.notify(); })
        .child(div().w(2).h(14).flex_none().rounded(1).bg(taskBorder))
        .when(taskRunning, (el) => el.child(icon("ring", 10, t.working).spin(900)))
        .when(Boolean(executor), (el) => el.child(executor))
        .child(pill(t, task.kind))
        .child(div().flex_1().min_w(0).truncate().tooltip(`${task.title} · 点击回到 Task 顶部`).text_size(S().small).font_semibold().child(task.title))
        .children([statusMark(t, `sticky-mark-${kKey}`, stage)].filter(Boolean));
      const taskVisH = Math.max(0, STICKY_TASK_H + sticky.taskOffset);
      taskSlot = div().id("sticky-task-clip").h(taskVisH).w_full().flex_none().relative().overflow_hidden()
        .child(taskRow.absolute().top(sticky.taskOffset).left(0).right(0));
    }

    return v_flex().id("sticky-headers").absolute().top(sticky.topicOffset).left(10).right(10)
      .rounded_b(8).border_x(1.5).border_b(1).border_color(frame).bg(t.raised).shadow_md().overflow_hidden()
      .child(topicRow)
      .when(Boolean(taskSlot), (el) => el.child(taskSlot));
  }

  renderTopics(t, cx) {
    // Each Topic is several direct children (its head, then each Task, …) drawn as one card, so the list
    // can scroll to one Task; every top-level item brings its own gap above it.
    const body = v_flex().id("topics").size_full().min_h(0).overflow_y_scrollbar().track_scroll(this.scroll).px(10).pt(0).pb(14)
      .on_scroll_wheel((event, cx) => this.applyScrollWheel(event, cx, false));
    const items = [], slots = [];
    const pushSlot = (el, slot, setId = false) => { items.push(this.attachSlot(el, slot, setId)); slots.push(slot); };
    this.anchors = new Map();
    const done = () => {
      body.children(items);
      this.renderOthers(t, body, others, slots);
      this.layoutSlots = slots;
      this.scrollToJump(cx);
      const sticky = stickyHeaders(this.layoutSlots, this.slotHeights, this.scrollTop, this.viewportHeight);
      this.scrollTop = sticky.scrollTop;
      this.stickySig = stickySignature(sticky);
      const overlay = this.renderStickyHeaders(t, sticky);
      return v_flex().id("topics-wrap").relative().flex_1().min_h(0).overflow_hidden()
        .on_size_change(({ height }, cx) => {
          if (this.viewportHeight === height) return;
          this.viewportHeight = height;
          this.syncSticky(cx);
        })
        .child(body)
        .when(Boolean(overlay), (el) => el.child(overlay));
    };
    const { mine, others } = this.spaceSplit;
    if (this.error) pushSlot(note(t, this.error, t.ansi1).mt(8), { key: "slot-error", mt: 8 }, true);
    const space = (spaces() ?? []).find((space) => space.active), on = this.ctx?.on ?? null;
    for (const [root, format] of Object.entries(this.formats ?? {})) {
      if (!["OUTDATED", "BAD", "INTERRUPTED", "NEWER"].includes(format.state)) continue;
      const repo = root.replace(/\/\.cc-dispatch\/?$/, "") || "/", newer = format.state === "NEWER";
      const text = newer ? "这台机器的 cc-dispatcher 比数据旧，请更新"
        : format.state === "OUTDATED" ? `${baseName(repo)} 的数据需要升级（第 ${format.format} 版 → 第 ${format.latest} 版）`
          : `${baseName(repo)} 的数据需要处理`;
      pushSlot(div().id(`ops-${root}`).mt(8).text_color(t.ansi3).child(text)
        .when(!newer, (el) => el.cursor_pointer().hover((style) => style.opacity(0.82))
          .on_click((_event, cx) => this.summonOps(cx, { on, space: space?.id, folder: repo, repo }))),
        { key: `slot-ops:${root}`, mt: 8 });
    }
    this.addingRows(t, "topic").forEach((row, idx) => pushSlot(
      row.mt(14).rounded(10).border_1().border_color(t.border).bg(t.surface),
      { key: `slot-add-topic:${idx}`, mt: 14 },
    ));
    if (!mine.length && !this.addingRows(t, "topic").length) {
      pushSlot(v_flex().mt(8).p(8).gap(6)
        .child(note(t, this.repo ? `${baseName(this.repo)} 里还没有 Topic。` : "打开一个空间，就能看到它的 Topic。", t.foreground))
        .child(note(t, "新建 Topic 后添加 Task 草稿，或用 cc-herdr-dispatch 系列 skill 开始工作。历史运行也会显示在这里。")),
        { key: "slot-empty", mt: 8 }, true);
      return done();
    }
    const { running, paused, ended, archived } = this.topicOrder;
    const unacked = (topic) => (topic.messages?.unacked ?? 0) + (topic.messages?.answersUnacked ?? 0) > 0;
    const unread = ended.filter(unacked);
    const history = ended.filter((topic) => !unacked(topic));
    const old = this.showOld ? history : history.slice(0, HISTORY);
    for (const topic of [...running, ...paused, ...unread, ...old]) this.renderTopic(t, topic, items, slots);
    const link = (id, text, onClick) => div().id(id).flex_none().mt(8).py(4).text_size(S().small).text_color(t.muted).cursor_pointer()
      .hover((s) => s.text_color(t.foreground)).on_click(onClick).child(text);
    if (history.length > HISTORY) {
      pushSlot(link("older", this.showOld ? "收起" : `再显示 ${history.length - HISTORY} 个更早的`,
        (_e, cx) => { this.showOld = !this.showOld; cx.notify(); }), { key: "slot-older", mt: 8 });
    }
    if (archived.length) {
      const busy = archived.some((topic) => this.pendingOf(topic));
      pushSlot(h_flex().gap(12).items_center()
        .child(link("archived", this.showArchived ? "隐藏已归档" : `已归档 ${archived.length} 个 · 显示`,
          (_e, cx) => { this.showArchived = !this.showArchived; cx.notify(); }))
        .child(div().id("purge-archived").flex_none().mt(8).py(4).text_size(S().small).text_color(busy ? t.muted : t.ansi1)
          .when(!busy, (el) => el.cursor_pointer().hover((s) => s.opacity(0.82)).on_click(() => this.openPurge(archived, null, [], true)))
          .child(busy ? "正在删除…" : "全部删除")),
        { key: "slot-archived", mt: 0 }, true);
      if (this.showArchived) for (const topic of archived) this.renderTopic(t, topic, items, slots);
    }
    return done();
  }

  // Brings the Task a stats row asked for into view: once to show its end, then once more to show its
  // head (the list scrolls the least it can, so a Task taller than the list ends up with its head on top).
  scrollToJump(cx) {
    const j = this.jump, index = j ? this.anchors.get(j.key) : null;
    if (index == null) { this.jump = null; return; }
    this.scroll.scroll_to_item(index);
    const rect = stickyHeaders(this.layoutSlots, this.slotHeights, this.scrollTop, this.viewportHeight).rects[index];
    if (rect) {
      if (rect.top < this.scrollTop) this.scrollTop = rect.top;
      else if (this.viewportHeight > 0 && rect.bottom > this.scrollTop + this.viewportHeight) {
        this.scrollTop = Math.max(0, rect.bottom - this.viewportHeight);
      }
    }
    if (--j.steps <= 0) this.jump = null;
    else later(cx, (cx) => cx.notify());
  }

  // The Topic or Task the window in front belongs to: the Topic whose owner it is, else the Task whose
  // run it drives or helps (a child run, such as a test run, counts for the Task that started it).
  placeOf(address) {
    const taskOf = (topic, dir) => topic.tasks.find((task) => (task.run?.dir ?? task.runDir) === dir)
      ?? topic.tasks.find((task) => {
        const own = task.run?.dir ?? task.runDir, kids = own ? this.states[own]?.children : null;
        return Array.isArray(kids) && kids.some((child) => child === dir || child === baseName(dir));
      }) ?? null;
    for (const topic of this.topics) if (topic.owner?.terminal === address) return { topic, task: null };
    const hits = [];
    for (const topic of this.topics) for (const r of topic.runs ?? []) {
      const helper = (r.calls ?? []).some((c) => c.address === address);
      if (helper || (r.control?.owner || r.owner || r.parent) === address) hits.push({ topic, r, rank: (helper ? 0 : 2) + (this.states[r.dir]?.finished ? 1 : 0) });
    }
    hits.sort((a, b) => a.rank - b.rank);
    if (hits.length) return { topic: hits[0].topic, task: taskOf(hits[0].topic, hits[0].r.dir) };
    // A session reopened from the panel ("唤回") carries its session in the command it was started with,
    // before it has taken its Topic or run back.
    const term = (terminals() ?? []).find((x) => x.address === address);
    const words = new Set([term?.argv, term?.foreground?.argv].flatMap((argv) => Array.isArray(argv) ? argv.map(String) : []));
    if (!words.size) return null;
    for (const topic of this.topics) {
      const task = topic.tasks.find((x) => x.session && words.has(x.session));
      if (task) return { topic, task };
      const owners = [topic.owner, ...(topic.ownerChanges ?? []).map((change) => change?.from)];
      if (owners.some((o) => o?.session && words.has(o.session))) return { topic, task: null };
    }
    return null;
  }

  locate(cx) {
    const f = focused();
    const place = [f?.shown, f?.terminal, f?.agent].filter(Boolean).map((a) => this.placeOf(a)).find(Boolean);
    if (!place) {
      notify({ title: "没找到对应的 Topic 或 Task", level: "info", body: "当前窗口不是哪个 Topic 的负责人，也不在做哪个 Task。" });
      return;
    }
    const { topic, task } = place;
    if (!this.spaceSplit.mine.includes(topic)) return this.openListed(topic, false, cx);
    if (topic.archived) this.showArchived = true;
    else if (!this.topicActive(topic) && !(topic.messages?.unacked || topic.messages?.answersUnacked)) {
      const history = this.topicOrder.ended.filter((x) => !((x.messages?.unacked ?? 0) + (x.messages?.answersUnacked ?? 0) > 0));
      if (history.indexOf(topic) >= HISTORY) this.showOld = true;
    }
    this.fold.set(topicKey(topic), false);
    const flash = this.flash = { key: task ? taskKey(topic, task.id) : `topic:${topicKey(topic)}` };
    cx.timer.after(FLASH, (cx) => { if (this.flash === flash) { this.flash = null; cx.notify(); } });
    if (task) return this.jumpTo(topic, task, cx);
    this.jump = { key: flash.key, steps: 1 }; cx.notify();
  }

  jumpTo(topic, task, cx) {
    const key = taskKey(topic, task.id);
    if (this.fold.get(key) ?? true) this.fold.set(key, false);
    this.jump = { key, steps: 2 }; cx.notify();
  }

  // Other spaces with Topics going: one row each.
  renderOthers(t, body, others, slots = null) {
    if (!others.length) return body;
    const head = div().flex_none().mt(14).pt(8).px(2).border_t(1).border_color(t.border).text_size(S().label).font_semibold().text_color(t.muted).child("其他空间");
    if (slots) { const s = { key: "slot-others-head", mt: 14 }; this.attachSlot(head, s, true); slots.push(s); }
    body.child(head);
    for (const g of others) {
      const waiting = g.topics.some((topic) => topic.approvals?.open.length > 0 || topic.tasks.some((task) => taskGroup(task, topic) === "you"));
      const row = h_flex().id(`space-${g.id ?? g.name}`).min_h(36).flex_none().mt(8).px(10).py(6).gap(8).items_center().rounded(8)
        .border_1().border_dashed().border_color(t.border).cursor_pointer().hover((s) => s.bg(t.hover))
        .when(Boolean(g.id), (el) => el.on_click(() => run("space.select", { id: g.id })))
        .child(dot(t, waiting ? "blocked" : g.topics.some((topic) => this.topicRunning(topic)) ? "working" : "review"))
        .child(v_flex().flex_1().min_w(0)
          .child(div().truncate().tooltip(String(g.name)).text_size(S().body).font_semibold().child(g.name))
          .child(div().text_size(S().label).text_color(t.muted)
            .child(`${g.topics.length} 个 Topic · ${g.topics.reduce((n, topic) => n + topic.tasks.length, 0)} 个 Task`)))
        .when(Boolean(g.id), (el) => el.child(icon("chevron-right", 12, t.muted)));
      if (slots) { const s = { key: `slot-other:${g.id ?? g.name}`, mt: 8 }; this.attachSlot(row, s); slots.push(s); }
      body.child(row);
    }
    return body;
  }

  renderTopic(t, topic, items = [], slots = null) {
    const active = this.topicActive(topic);
    // Open by default while something is running, waiting on you, or drafted and not yet dispatched.
    const folded = this.fold.get(topicKey(topic)) ?? !(active || (!topic.archived && topic.tasks.some((task) => taskGroup(task, topic) === "queued")));
    const waiting = topic.approvals?.open.length > 0 || topic.tasks.some((task) => taskGroup(task, topic) === "you");
    const paused = Boolean(topic.pausedAt);
    // Spins only while one of its Tasks runs; open work that waits on the main agent shows a still accent dot.
    const running = this.topicRunning(topic);
    const messageCount = (topic.messages?.unacked ?? 0) + (topic.messages?.answersUnacked ?? 0);
    const pending = this.pendingOf(topic);
    const lit = this.flash?.key === `topic:${topicKey(topic)}`;
    const accentEdge = paused ? t.ansi3 : waiting ? t.blocked : running ? t.working : active ? t.accent : null;
    const head = h_flex().id(`topic-${topicKey(topic)}`).min_h(40).flex_none().pl(8).pr(8).py(6).gap(7).items_center().bg(t.raised)
      .cursor_pointer().hover((s) => s.bg(t.hover))
      .when(lit, (el) => el.bg(t.selected))
      .on_click((_e, cx) => { this.fold.set(topicKey(topic), !folded); cx.notify(); })
      .when(lit || Boolean(accentEdge), (el) => el.child(div().w(3).h(18).flex_none().rounded_full().bg(lit ? t.accent : accentEdge)))
      .child(icon(folded ? "chevron-right" : "chevron-down", 12, t.muted))
      .child(dot(t, waiting ? "blocked" : running ? "working" : active ? "review" : "done", paused ? { state: "paused" } : topic.deleting ? { state: "stopping" } : null))
      .child(div().flex_1().min_w(0).truncate().tooltip(String(topic.title)).text_size(S().body).font_semibold().text_color(lit ? t.accent : topic.archived || pending ? t.muted : t.foreground).child(topic.title))
      .when(folded && topic.backlog.length > 0, (el) => el.child(
        h_flex().h(18).px(6).gap(4).flex_none().items_center().rounded(9)
          .bg(tint(t.accent, "22")).border_1().border_color(tint(t.accent, "55"))
          .tooltip(`Backlog · ${topic.backlog.length} 条`)
          .child(icon("list-todo", 11, t.accent))
          .child(div().text_size(S().label).font_semibold().text_color(t.accent).child(String(topic.backlog.length)))))
      .child(this.renderOwner(t, topic))
      .when((messageCount > 0 || topic.messages?.openOut > 0), (el) => el.child(
        h_flex().id(`messages-${topicKey(topic)}`).min_w(24).h(22).px(4).gap(4).flex_none().justify_center().items_center().rounded(6)
          .tooltip(messageCount ? `${messageCount} 条未处理通知或消息` : "有问题待回答").cursor_pointer().hover((s) => s.bg(t.hover))
          .on_mouse_down("left", stop).on_click((_e, cx) => {
            cx.stop_propagation(); this.openMessages(this.communicationProps(topic));
          }).child(envelope(messageCount ? t.accent : t.muted))
          .when(messageCount > 0, (node) => node.child(div().text_size(S().label).text_color(t.accent).child(String(messageCount))))))
      .child(h_flex().id(`summary-${topicKey(topic)}`).size(22).flex_none().justify_center().items_center().rounded(6)
        .tooltip("查看摘要").cursor_pointer().hover((s) => s.bg(t.hover)).on_mouse_down("left", stop)
        .on_click((_e, cx) => {
          cx.stop_propagation();
          const files = io(this.ctx?.on ?? null);
          const nodes = topicTimeline(topic), props = this.communicationProps(topic), token = this.token;
          cx.spawn(async () => {
            const [text, decisions] = await Promise.all([loadSummary(files, topic).catch(() => null), loadDecisions(files, topic)]);
            if (token !== this.token) return;
            openOverlay({ mod: "cc-dispatch", kind: "dialog", width: 820, height: 680,
              props: { ...props, role: "timeline", title: `${topic.title} · 摘要`,
                nodes, text: text ?? "", decisions, programs: this.programs } });
          });
        }).child(icon("file", 13, t.muted)))
      .children(pending ? [this.pendingChip(t, `pending-${topicKey(topic)}`, pending)] : [...this.topicControlButtons(t, topic), ...this.archiveButton(t, topic)]);
    const card = v_flex().flex_none().child(head), parts = [card];
    const partMeta = [{ key: `slot-topic-head:${topicKey(topic)}`, mt: 14, topic, task: null, isTopicHead: true, topicFolded: folded }];
    this.anchors.set(`topic:${topicKey(topic)}`, items.length);
    const quotaAgents = new Set();
    for (const r of topic.runs) {
      const agent = runQuotaAgent(r, terminals() ?? []);
      if (quotaAgents.has(agent)) continue;
      const quota = this.renderQuota(t, r);
      if (quota) { quotaAgents.add(agent); card.child(quota); }
    }
    const stopping = topic.runs.some((r) => r.control?.state === "stopping");
    const stopped = topic.runs.length && topic.runs.every((r) => r.control?.state === "stopped" || r.control?.retired);
    if (paused || stopping || stopped || topic.deleting) card.child(h_flex().px(12).py(6).gap(7).items_center().border_t(1).border_color(t.border)
      .child(icon(paused ? "pause" : "square", 11, paused ? t.ansi3 : t.muted))
      .child(note(t, topic.deleting ? "Topic 删除中" : paused ? "Topic 已暂停 · 继续后才能派发 Task" : stopping ? "Topic 终止中 · 子 agent 正在记录进度" : "Topic 已终止", paused ? t.ansi3 : t.muted)));
    const ownerWaiting = this.renderOwnerWaiting(t, topic);
    if (ownerWaiting) card.child(ownerWaiting);
    const asks = this.renderAsks(t, topic);
    if (asks) card.child(asks);
    if (!folded) {
      const aims = [["目的", topic.purpose], ["完成标准", topic.doneWhen]].filter(([, text]) => text);
      if (aims.length) card.child(v_flex().px(12).py(6).gap(2).border_t(1).border_color(t.border)
        .children(aims.map(([label, text]) => div().text_size(S().label).text_color(t.muted).child(`${label}：${text}`))));
      // Runs without task cards (review, research…) count their helper calls as cards.
      const totals = topicTotals({ ...this.stats, runs: Object.fromEntries(topic.runs.map((r) => [r.dir, runCards(r, this.stats.runs[r.dir])])) }, topic);
      if (totals.known || totals.cards || topic.tasks.length) card.child(this.renderStats(t, topic, totals));
      if (topic.tasks.length || (!topic.archived && !topic.deleting)) {
        card.child(h_flex().px(12).pt(8).pb(2).gap(6).items_center().border_t(1).border_color(t.border)
          .child(div().text_size(S().label).font_semibold().text_color(t.muted).child("Tasks"))
          .child(pill(t, String(topic.tasks.length), t.muted)));
      }
      // The main agents' background tasks, each under the Task whose run it belongs to.
      // In the order the work went, as the timeline in the stats; each Task's status is the mark after its title.
      for (const task of timelineTasks(topic)) {
        const kKey = taskKey(topic, task.id), group = taskGroup(task, topic), steps = this.stepsFor(topic, task);
        const taskFolded = this.fold.get(kKey) ?? !(group === "active" || group === "you" || steps.open);
        this.anchors.set(kKey, items.length + parts.length);
        parts.push(this.renderTask(t, topic, task, this.assigned));
        partMeta.push({ key: `slot-task:${kKey}`, mt: 0, topic, task, isTask: true, taskFolded });
      }
      for (const row of this.addingRows(t, "task", topic)) {
        parts.push(row);
        partMeta.push({ key: `slot-topic-part:${topicKey(topic)}:${parts.length - 1}`, mt: 0, topic, task: null });
      }
      if (!topic.archived && !topic.deleting) {
        parts.push(h_flex().px(8).pt(6).pb(2)
          .child(action(`add-task-${topicKey(topic)}`, "+ Task", "task", t, () => this.openForm("task", topic), { color: t.accent })));
        partMeta.push({ key: `slot-topic-part:${topicKey(topic)}:${parts.length - 1}`, mt: 0, topic, task: null });
      }
      if (topic.gigs?.length) {
        parts.push(this.renderGigs(t, topic));
        partMeta.push({ key: `slot-topic-part:${topicKey(topic)}:${parts.length - 1}`, mt: 0, topic, task: null });
      }
      parts.push(this.renderBacklog(t, topic));
      partMeta.push({ key: `slot-topic-part:${topicKey(topic)}:${parts.length - 1}`, mt: 0, topic, task: null });
    }
    // One card: the first part takes the top edge and the gap above, the last the bottom edge.
    const frame = paused ? t.ansi3 : waiting ? t.blocked : active ? tint(t.accent, "99") : tint(t.muted, "77"), fill = t.surface;
    items.push(...parts.map((el, i) => {
      const wrapper = v_flex().flex_none().border_x(1.5).border_color(frame).bg(fill).overflow_hidden()
        .when(i === 0, (w) => w.mt(14).border_t(1.5).rounded_t(10))
        .when(i === parts.length - 1, (w) => w.border_b(1.5).rounded_b(10))
        .child(el);
      if (slots) {
        const meta = partMeta[i];
        this.attachSlot(wrapper, meta, true);
        slots.push(meta);
      }
      return wrapper;
    }));
    return items;
  }

  /** A Task's status, as a statusMark key. */
  taskStage(topic, task) {
    if (task.abandonedAt != null) return "abandoned";
    const r = task.run, group = taskGroup(task, topic), state = r?.control?.state, request = requestState(task, topic);
    if (state === "paused" || state === "stopping" || state === "handoff") return state;
    if (state === "stopped" || r?.control?.retired) return "stopped";
    if (group === "done") return "done";
    if (group === "queued") return request === "delivered" ? "delivered" : request ? "queued" : "draft";
    if (group === "you") return "blocked";
    // A background command the main agent started for this Task keeps it running.
    if (this.bgRunning(r)) return "working";
    const stages = r?.calls.map((c) => callStage(c, this.stats.runs[r.dir]?.status?.[c.call])) ?? [];
    if (!stages.length) return this.mainWorksOn(r) ? "working" : "idle";
    const top = runStage(stages);
    // Every helper has settled but the Task is not finished: the main agent still owes its wrap-up.
    return FINISHING_STAGES.has(top) ? "finishing" : top;
  }

  renderExecutor(t, key) {
    if (!key) return null;
    key = key === "agy" ? "antigravity" : key;
    const program = (this.programs ?? blockProps()?.programs ?? []).find((p) => mainKey(p.key) === mainKey(key))
      ?? (agents() ?? []).find((a) => a.program?.key && mainKey(a.program.key) === mainKey(key))?.program;
    const glyph = !program?.icon ? div().text_size(S().label).text_color(t.muted).child(key)
      : program.tint ? svg(program.icon).size(13).flex_none().text_color(t.muted) : image(program.icon).size(13).flex_none();
    return h_flex().flex_none().gap(4).items_center().tooltip(program?.name ?? key).child(glyph);
  }

  renderOwner(t, topic) {
    const presence = ownerPresence(topic.owner, agents()), words = { idle: "空闲", busy: "忙", online: "在线", absent: "不在" };
    const owner = (agents() ?? []).find((agent) => agent.address === topic.owner?.terminal);
    const name = owner?.program?.name ?? (topic.owner?.agent ? agentLabel(mainKey(topic.owner.agent)) : "未设置");
    const present = presence !== "absent", key = topicKey(topic);
    const label = present ? `${name} · ${words[presence]}` : "负责人";
    const tooltip = `${present ? `负责人：${label}` : "负责人：不在"}。负责人接收留言和待细化请求`;
    const enabled = !topic.archived && !topic.deleting && !topic.runs.some((r) => r.control?.state === "stopping");
    const color = presence === "idle" ? t.done : presence === "busy" ? t.working : t.muted;
    const previous = previousOwner(topic);
    const previousOpen = Boolean(previous && previous !== topic.owner && previous.terminal
      && (agents() ?? []).some((agent) => agent.address === previous.terminal));
    const why = !enabled ? "Topic 已归档、删除中或正在终止" : null;
    const trigger = h_flex().id(`owner-${key}`).h(22).px(4).gap(4).flex_none().items_center().rounded(6).tooltip(tooltip)
      .cursor_pointer().hover((s) => s.bg(t.hover)).on_click((_e, cx) => cx?.stop_propagation())
      .child(div().flex_none().opacity(present ? 1 : 0.5)
        .child(topic.owner?.agent ? this.renderExecutor(t, mainKey(topic.owner.agent)) : icon("handover", 13, t.muted)))
      .child(div().size(6).flex_none().rounded_full()
        .when(!present, (el) => el.border(1).border_color(color))
        .when(present, (el) => el.bg(color)))
      .child(div().text_size(S().label).text_color(color).child(label))
      .child(icon("chevron-down", 10, t.muted));
    const menu = this.agentMenu(t, `owner-menu-${key}`, trigger, [
      { id: `jump-owner-${key}`, text: "跳到负责人对话", icon: "terminal", enabled: present,
        why: "现在没有负责人", run: () => goTo(topic.owner.terminal) },
      { id: `summon-owner-${key}`, text: "唤起新负责人", icon: "send", enabled: !present && enabled,
        why: why ?? "负责人还在", run: () => this.openOwnerSummon(topic) },
      { id: `reopen-owner-${key}`, text: "唤回原负责人", icon: "history", enabled: !present && enabled && Boolean(previous) && !previousOpen,
        why: why ?? (present ? "负责人还在" : !previous ? "没有记下原负责人的 session" : "原负责人的 session 还开在别的终端里"),
        run: (cx) => this.reopenSession(cx, topic) },
      { id: `change-owner-${key}`, text: "交接给新负责人", icon: "handover", enabled: present && enabled,
        why: why ?? "现在没有负责人，直接唤起新负责人", run: () => this.openOwnerTakeover(topic) },
    ]);
    return h_flex().flex_none().gap(4).items_center().child(menu)
      .when(Boolean(topic.release), (el) => el
        .child(div().id(`owner-release-${key}`).flex_none().text_size(S().label).text_color(t.accent)
          .tooltip(`来源：${topic.release.via === "agent" ? "原 agent" : "面板"} · ${topic.release.at != null ? new Date(Number(topic.release.at) * 1000).toLocaleString() : "时间未知"}`)
          .child("已同意交出")));
  }

  // A dropdown of agent actions; entries that do not apply right now stay listed, greyed, with the reason.
  agentMenu(t, id, trigger, entries) {
    const close = (cx) => { this.agentMenuOpen = null; cx?.notify(); };
    const menu = v_flex().id(`${id}-list`).w(190).p(4).gap(1).bg(t.background).border_1().border_color(t.border).rounded(8).shadow_lg()
      .children(entries.map((e) => h_flex().id(e.id).h(30).px(8).gap(8).flex_none().items_center().rounded(6)
        .text_size(S().body).text_color(e.enabled ? t.foreground : t.muted).opacity(e.enabled ? 1 : 0.55)
        .when(e.enabled, (el) => el.cursor_pointer().hover((s) => s.bg(t.hover))
          .on_click((_e, cx) => { cx?.stop_propagation(); close(cx); e.run(cx); }))
        .when(!e.enabled && Boolean(e.why), (el) => el.tooltip(e.why))
        .child(icon(e.icon, 13, t.muted)).child(e.text)));
    return Popover.new(`${id}-popover`).anchor("top_right")
      .open(this.agentMenuOpen === id).on_open_change((open, cx) => { this.agentMenuOpen = open ? id : null; cx.notify(); })
      .trigger(trigger).content(menu);
  }

  // Reopens the Topic owner's (or a Task main agent's) own session in a new tab; it takes its work back itself.
  reopenSession(cx, topic, task = null) {
    const key = `${topicKey(topic)}:${task?.id ?? "owner"}`, busy = this.reopening ??= new Set();
    if (busy.has(key)) return;
    const p = this.communicationProps(topic);
    if (!this.requireSource(cx, p)) return;
    busy.add(key); this.error = null; cx.notify();
    cx.spawn(async (cx) => {
      try {
        const res = await topicCmd(io(p.on), p.hd, ["topic", "reopen", "--repo", sourceRepo(p), "--topic", topic.id,
          ...(task ? ["--task", task.id] : [])]);
        if (!res.ok) throw new Error(commandError(res.out));
        const argv = parseJSON(outputValue(res.out, "ARGV")), message = parseJSON(outputValue(res.out, "MESSAGE"));
        if (!Array.isArray(argv) || !argv.length || typeof message !== "string") throw new Error("读不到续上 session 的命令。");
        const launchArgv = mainKey(outputValue(res.out, "AGENT") ?? argv[0]) === "agy" ? agyInteractiveArgv(argv) : argv;
        await run("tab.new", { space: p.space, folder: outputValue(res.out, "CWD") || sourceRepo(p), argv: launchArgv, task: message });
      } catch (e) { this.error = String(e?.message ?? e); }
      finally { busy.delete(key); cx.notify(); }
    });
  }

  summonOps(cx, p) {
    const key = JSON.stringify([p.on ?? null, p.repo]), busy = this.summoningOps ??= new Set();
    if (busy.has(key)) return;
    busy.add(key); cx.notify();
    cx.spawn(async (cx) => {
      try {
        const [table, programs] = await Promise.all([dispatchTable(io(p.on), null), knownAgents({ on: p.on })]);
        const program = programs.find((program) => program.installed && program.run?.length && mainKey(program.key) === mainKey(table.topic.owner));
        if (!program) throw new Error("找不到派发表指定的负责人程序，请先安装后重试。");
        const args = `--repo=${p.repo}`;
        const task = mainKey(program.key) === "claude" ? `/cc-herdr-dispatch-ops ${args}`
          : `按 cc-herdr-dispatch-ops skill 执行，参数：${args}`;
        await run("tab.new", { space: p.space, folder: p.folder, argv: await mainArgv(program, p.on), task });
      } catch (e) { this.error = String(e?.message ?? e); }
      finally { busy.delete(key); cx.notify(); }
    });
  }

  summonOwner(cx, topic) {
    const key = topicKey(topic), busy = this.summoning ??= new Set();
    if (busy.has(key) || ownerPresence(topic.owner, agents()) !== "absent" || topic.archived || topic.deleting) return;
    const p = this.communicationProps(topic);
    if (!this.requireSource(cx, p)) return;
    busy.add(key); cx.notify();
    cx.spawn(async (cx) => {
      try {
        const [table, programs] = await Promise.all([dispatchTable(io(p.on), p.hd), knownAgents({ on: p.on })]);
        const program = programs.find((program) => program.installed && program.run?.length && mainKey(program.key) === mainKey(table.topic.owner));
        if (!program) throw new Error("找不到派发表指定的负责人程序，请先安装后重试。");
        const args = `--topic ${topic.id} --repo ${sourceRepo(p)}`;
        const task = mainKey(program.key) === "claude" ? `/cc-herdr-dispatch-topic ${args}`
          : `按 cc-herdr-dispatch-topic skill 执行，参数：${args}`;
        await run("tab.new", { space: p.space, folder: sourceRepo(p), argv: await mainArgv(program, p.on), task });
      } catch (e) { this.error = String(e?.message ?? e); }
      finally { busy.delete(key); cx.notify(); }
    });
  }

  reopenDispatch(cx, topic, task) {
    if (topic.archived || topic.deleting || topic.pausedAt || task.run || task.runDir
      || requestState(task, topic) !== "queued" || task.request?.type !== "dispatch" || task.request?.target !== "new_tab") return;
    const p = this.communicationProps(topic);
    if (!this.requireSource(cx, p)) return;
    const key = beginOp(p.on, topic, "request", "task", task.id);
    if (!key) return;
    this.error = null; cx.notify();
    cx.spawn(async (cx) => {
      let ok = false;
      try {
        const res = await topicCmd(io(p.on), p.hd, ["topic", "dispatch", "--repo", sourceRepo(p), "--topic", topic.id,
          "--task", task.id, "--as-user", "--no-launch"]);
        if (!res.ok) throw new Error(commandError(res.out));
        const programs = await knownAgents({ on: p.on });
        await launchDispatch(res.out, p, programs);
        ok = true;
      } catch (e) { this.error = String(e?.message ?? e); }
      finally { endOp(key, ok); cx.notify(); }
    });
  }

  renderOwnerWaiting(t, topic) {
    if (topic.archived || topic.deleting || ownerPresence(topic.owner, agents()) !== "absent") return null;
    const requests = [...topic.tasks.filter((task) => !task.runDir && !task.run), ...topic.backlog]
      .filter((item) => item.request?.target === "owner" && requestState(item, topic) === "queued").length;
    const messages = (topic.messages?.unacked ?? 0) + (topic.messages?.answersUnacked ?? 0);
    if (!requests && !messages) return null;
    const text = `负责人已经不在了，有 ${[requests && `${requests} 个请求`, messages && `${messages} 条留言`].filter(Boolean).join("、")}在等它`;
    return h_flex().id(`owner-waiting-${topicKey(topic)}`).flex_none().min_h(34).px(12).py(5).gap(8).items_center()
      .border_t(1).border_color(t.border).bg(t.surface)
      .child(icon("handover", 11, t.accent))
      .child(div().flex_1().min_w(0).truncate().tooltip(text).text_size(S().label).text_color(t.accent).child(text))
      .child(action(`summon-waiting-${topicKey(topic)}`, "唤起新负责人", "send", t,
        () => this.openOwnerSummon(topic), { color: t.accent }));
  }

  // A Task handed over: its first executor, an arrow, then the current one; the tooltip says who to whom.
  renderHandoffExecutor(t, key, h) {
    const name = (k) => (k ? agentLabel(k) ?? k : "未识别的 agent");
    const glyph = (k) => this.renderExecutor(t, k) ?? div().text_size(S().label).text_color(t.muted).child("?");
    return h_flex().id(`handoff-${key}`).flex_none().gap(3).items_center()
      .tooltip(`由 ${name(h.from)} 交接给 ${name(h.to)}${h.times > 1 ? `（共交接 ${h.times} 次）` : ""}`)
      .child(div().opacity(0.5).child(glyph(h.from)))
      .child(div().text_size(S().label).text_color(t.muted).child("→"))
      .child(glyph(h.to));
  }

  taskTerminal(task) {
    const r = task.run ?? (task.runDir ? { dir: task.runDir } : null);
    const address = r?.control?.owner || r?.owner || r?.parent;
    const terms = typeof terminals === "function" ? terminals() ?? [] : [];
    if (address && (this.mainAgentOf(r) || (typeof panes === "function" && paneOf(address)) || terms.some((x) => x.address === address && x.state === "live"))) {
      return address;
    }
    if (task.session) {
      const hit = terms.find((x) => x.state === "live"
        && [x.argv, x.foreground?.argv].flatMap((argv) => Array.isArray(argv) ? argv.map(String) : []).includes(task.session));
      if (hit?.address) return hit.address;
    }
    return null;
  }

  renderTaskAgentMenu(t, topic, task, key, group) {
    const r = task.run ?? { dir: task.runDir };
    const live = Boolean(this.mainAgentOf(r));
    const closed = topic.archived || topic.deleting;
    const trigger = h_flex().id(`task-agent-${key}`).size(22).flex_none().justify_center().items_center().rounded(6)
      .tooltip("Task 的主 agent").cursor_pointer().hover((s) => s.bg(t.hover)).on_click((_e, cx) => cx?.stop_propagation())
      .child(icon("bot", 13, t.muted));
    const entries = [
      { id: `reopen-task-${key}`, text: "唤回原 session", icon: "history", enabled: !live && !closed && Boolean(task.session),
        why: live ? "主 agent 还在" : closed ? "Topic 已归档或删除中" : "没有记下这个 Task 的 session",
        run: (cx) => this.reopenSession(cx, topic, task) },
      { id: `takeover-${key}`, text: "交接给新的 agent", icon: "handover", enabled: canTakeOverTask(task, topic),
        why: "这个 Task 现在不能交接", run: () => this.openTaskTakeover(topic, task, group === "done") },
    ];
    if (!closed && this.taskStage(topic, task) === "finishing") {
      entries.push({ id: `finish-task-${key}`, text: "标记完成", icon: "check", enabled: Boolean(r?.dir),
        why: "找不到运行目录", run: () => this.openTaskFinish(topic, task) });
    }
    return this.agentMenu(t, `task-menu-${key}`, trigger, entries);
  }

  renderTask(t, topic, task, assigned = {}) {
    const r = task.run, group = taskGroup(task, topic), key = taskKey(topic, task.id);
    const steps = this.stepsFor(topic, task);
    const folded = this.fold.get(key) ?? !(group === "active" || group === "you" || steps.open), inset = 34;
    const queued = group === "queued", request = requestState(task, topic);
    const canEditDependencies = queued && !task.runDir && !r && !topic.archived && !topic.deleting;
    const view = this.taskViews?.get(task);
    const dependencies = view?.dependencies ?? (task.dependsOn ?? []).map((ref) => dependsState(this.topics, topic, ref));
    const warnings = view?.warnings ?? dependencies.filter((dep) => dep.state !== "done")
      .map((dep) => ({ dep, text: dependencyText(this.topics, topic, dep) }));
    const stage = this.taskStage(topic, task);
    const handoff = taskHandoff(task);
    const executor = handoff ? this.renderHandoffExecutor(t, key, handoff)
      : this.renderExecutor(t, task.agent ?? task.request?.agent);
    // The main agent's terminal dot, as on a card: it spins while that agent works.
    const main = r && group !== "done" ? this.mainAgentOf(r) : null;
    const running = Boolean(r) && group === "active" && stage === "working";
    const pending = this.pendingOf(topic, task);
    const canTidy = r && !pending && !this.pendingOf(topic) && !topic.deleting
      && !["deleting", "stopping"].includes(r.control?.state) && r.calls.some(canTidyCall);
    const taskTerm = Boolean(task.runDir || r) ? this.taskTerminal(task) : null;
    const lit = this.flash?.key === key;
    const taskBorder = lit ? t.accent : group === "you" ? tint(t.ansi3, "88") : running ? tint(t.working, "66") : t.border;
    const box = v_flex().flex_none().mx(8).mt(6).rounded(7).border_1().border_color(taskBorder).bg(t.background).overflow_hidden();
    box.child(h_flex().id(`task-${key}`).min_h(34).pl(10).pr(8).py(5).gap(7).items_center().cursor_pointer()
      .when(!folded, (el) => el.bg(t.raised).border_b(1).border_color(t.border))
      .hover((s) => s.bg(t.hover))
      .when(lit, (el) => el.bg(t.selected))
      .on_click((_e, cx) => { this.fold.set(key, !folded); cx.notify(); })
      .child(icon(folded ? "chevron-right" : "chevron-down", 10, t.muted))
      // Only running work gets a lead mark; every other state is the status icon after the title.
      .when(running, (el) => el.child(icon("ring", 10, t.working).spin(900)))
      .when(Boolean(executor), (el) => el.child(executor))
      .child(pill(t, task.kind))
      .child(div().min_w(0).flex_shrink(1).truncate().tooltip(String(task.title)).text_size(S().small).font_semibold().when(lit, (el) => el.text_color(t.accent)).child(task.title))
      .children([statusMark(t, `mark-${key}`, stage)].filter(Boolean))
      .child(div().flex_1())
      .when(!pending && Boolean(task.runDir || r), (el) => el.child(
        h_flex().id(`locate-task-${key}`).size(22).flex_none().justify_center().items_center().rounded(6)
          .tooltip(taskTerm ? "定位到 Task 终端" : "Task 终端已关闭")
          .opacity(taskTerm ? 1 : 0.4)
          .when(Boolean(taskTerm), (btn) => btn.cursor_pointer().hover((s) => s.bg(t.hover))
            .on_mouse_down("left", stop)
            .on_click((_e, cx) => { cx?.stop_propagation(); goTo(taskTerm); }))
          .child(icon("locate", 13, t.muted))))
      .child(h_flex().id(`tasksum-${key}`).size(22).flex_none().justify_center().items_center().rounded(6)
        .tooltip("Task 摘要").cursor_pointer().hover((s) => s.bg(t.hover)).on_mouse_down("left", stop)
        .on_click((_e, cx) => { cx?.stop_propagation(); this.openTaskSummary(topic, task); }).child(icon("file", 13, t.muted)))
      .when(canTidy, (el) => el.child(
        h_flex().id(`tidy-${key}`).size(22).flex_none().justify_center().items_center().rounded(6)
          .tooltip("整理已完成的子 agent").cursor_pointer().hover((s) => s.bg(t.hover)).on_mouse_down("left", stop)
          .on_click((_e, cx) => { cx?.stop_propagation(); this.openTidy(topic, task); })
          .child(icon("archive", 13, t.muted))))
      .when(!pending && Boolean(task.runDir || r), (el) => el.child(this.renderTaskAgentMenu(t, topic, task, key, group)))
      .children(pending ? [this.pendingChip(t, `pending-${key}`, pending)] : task.abandonedAt == null ? this.controlButtons(t, r, topic, task) : []));
    for (const { dep, text } of warnings) {
      box.child(note(t, text, ["abandoned", "missing"].includes(dep.state) ? t.ansi3 : t.muted)
        .pl(inset).pr(10).pb(5)
        .when(canEditDependencies, (el) => el.id(`edit-dependency-${key}-${dep.topic}:${dep.task}`).cursor_pointer()
          .tooltip("编辑依赖与阻挡").hover((s) => s.text_color(t.accent)).on_mouse_down("left", stop)
          .on_click((_e, cx) => { cx.stop_propagation(); this.openDependencies(topic, task); })));
    }
    const blockers = view?.blockers ?? dependencies.filter((dep) => ["pending", "stopped", "cycle"].includes(dep.state));
    const dependencyHint = view?.dependencyHint ?? blockers.map((dep) => dependencyText(this.topics, topic, dep)).join("；");
    if (queued && request === "queued" && task.request?.type === "dispatch" && task.request?.target === "new_tab"
      && !task.runDir && !r && !topic.archived && !topic.deleting && !pending) {
      box.child(h_flex().pl(inset).pr(10).pb(5).child(action(`open-tab-${key}`, "打开标签页", "send", t,
        () => this.openForm("dispatch", topic, { task, dependencyHint }), { enabled: !topic.pausedAt && !blockers.length,
          color: t.accent })));
    }
    if (folded) return box;
    if (stage === "finishing" && Boolean(r?.dir || task.runDir) && !topic.archived && !topic.deleting && !pending) {
      box.child(h_flex().id(`finishing-${key}`).flex_none().min_h(34).pl(inset).pr(10).py(5).gap(8).items_center()
        .bg(tint(t.accent, "10")).border_b(1).border_color(tint(t.accent, "33"))
        .child(icon("archive", 12, t.accent))
        .child(div().flex_1().min_w(0).truncate().tooltip("所有子任务已结束，尚未标记完成").text_size(S().label).text_color(t.accent).child("子任务已全部结束，待收尾"))
        .when(Boolean(taskTerm), (el) => el.child(action(`finishing-term-${key}`, "去终端", "terminal", t, () => goTo(taskTerm))))
        .child(action(`finishing-done-${key}`, "标记完成", "check", t, () => this.openTaskFinish(topic, task), { color: t.accent })));
    }
    if (group === "done" && task.abandonedAt == null) box.child(this.renderHandoff(t, topic, task, steps, inset));
    if (queued && !topic.archived && !topic.deleting && !pending) {
      box.child(h_flex().pl(inset).pr(10).py(6).gap(6).flex_wrap()
        .child(action(`edit-${key}`, "编辑", "task", t, () => this.openForm("task", topic, { task })))
        .when(canEditDependencies, (el) => el.child(action(`dependencies-${key}`, "编辑依赖", "task", t, () => this.openDependencies(topic, task))))
        .child(action(`remove-${key}`, "删除", "trash", t, (_e, cx) => this.command(cx, topic, "task-rm", ["--task", task.id]), { color: t.ansi1 }))
        .when(!topic.pausedAt, (el) => el.child(action(`dispatch-${key}`, request ? "改派…" : "派发…", "send", t,
          () => this.openForm("dispatch", topic, { task, dependencyHint }), { color: t.accent, enabled: !blockers.length, tooltip: dependencyHint })))
        .when(Boolean(request), (el) => el.child(action(`cancel-${key}`, "撤销", "close", t,
          (_e, cx) => this.command(cx, topic, "request", ["--task", task.id, "--cancel"]))))
        .when(request === "delivered" && !topic.pausedAt, (el) => el.child(action(`resend-${key}`, "重发", "refresh", t,
          (_e, cx) => this.command(cx, topic, "request", ["--task", task.id, "--resend"]),
          { enabled: !blockers.length, tooltip: dependencyHint }))));
    }
    // A Task's discussion goes to and comes from another computer as a file; the system dialogs are this
    // computer's, so only a space on this computer offers it.
    if (!topic.archived && !topic.deleting && this.ctx?.on == null) {
      const busy = discussionBusy.has(operationKey(this.ctx?.on, topic, "task", task.id)), owner = ownerPresence(topic.owner, agents()) !== "absent";
      const why = !owner ? "负责人不在，先唤起负责人" : busy ? "正在处理…" : null;
      box.child(h_flex().pl(inset).pr(10).py(6).gap(6).flex_wrap()
        .child(action(`export-${key}`, "导出讨论", "upload", t, (_e, cx) => this.moveDiscussion(cx, topic, task, "export"),
          { enabled: owner && !busy, tooltip: why ?? "选好位置后，负责人把这个 Task 的讨论整理成一份文件写到那里" }))
        .child(action(`import-${key}`, "导入讨论", "download", t, (_e, cx) => this.moveDiscussion(cx, topic, task, "import"),
          { enabled: owner && !busy, tooltip: why ?? "选一份在另一台电脑上导出的讨论，请负责人读入并对照" })));
    }
    if (r) {
      const control = task.abandonedAt == null ? this.renderControl(t, r) : null, take = group !== "done" ? this.renderTakeover(t, r) : null;
      if (control) box.child(control);
      if (take) box.child(take);
      const bg = bgView(assigned[r.dir] ?? [], Boolean(this.mainAgentOf(r)), this.bgMore.get(key) ?? 0);
      if (bg.running.length || bg.ended.length) box.child(this.renderBg(t, key, bg, inset));
      const stats = this.stats.runs[r.dir];
      const cards = this.states[r.dir]?.tasks ?? stats?.cards
        ?? Object.fromEntries(Object.entries(stats?.status ?? {}).map(([id, status]) => [id, { status }]));
      const { groups, loose, looseDone } = groupCalls(cards, r.calls);
      const groupKey = (card) => operationKey(sourceOn(topic, this.ctx?.on), topic, "calls", [task.id, r.dir, card]);
      for (const group of groups) {
        const key = groupKey(group.card), card = cards[group.card];
        const rows = v_flex().id(`call-group-${key}`).flex_none();
        if (group.self) rows.child(this.renderCall(t, group.self, true, inset));
        else rows.child(h_flex().id(`call-card-${key}`).min_h(30).pl(inset).pr(10).gap(7).items_center()
          .child(div().flex_none().text_size(S().body).child(group.card))
          .child(div().flex_1().min_w(0).truncate().tooltip(String(card?.title ?? "")).text_size(S().small).text_color(t.muted).child(card?.title ?? ""))
          .children([statusMark(t, `mark-${key}`, card?.status)].filter(Boolean)));
        if (group.extras.length) rows.child(this.renderCallFold(t, key, `另有 ${group.extras.length} 个复核/诊断`,
          group.extras, group.extrasDone, inset + 14));
        box.child(rows);
      }
      box.children(loose.map((c) => this.renderCall(t, c, true, inset)));
      box.children((r.queued ?? []).map((q) => h_flex().id(`queued-${r.dir}|${q.call}`).min_h(30).pl(inset).pr(10).gap(7).items_center()
        .child(div().flex_none().text_size(S().body).child(q.call))
        .child(div().flex_1().min_w(0).truncate().tooltip(q.title).text_size(S().small).text_color(t.muted).child(q.title))
        .child(div().flex_none().text_size(S().label).text_color(t.ansi3).child(`排队第 ${q.position} 位`))));
      if (looseDone.length) box.child(this.renderCallFold(t, groupKey(null), `已完成 ${looseDone.length} 个`, looseDone, true, inset));
      const away = cardView({ ...stats, cards }, groups.map((group) => group.card)).undispatched;
      if (away.length) box.child(v_flex().pl(inset).pr(10).py(6).gap(4)
        .child(note(t, "未派出的卡片"))
        .children(away.map((k) => h_flex().id(`card-${r.dir}|${k.id}`).gap(7).items_center()
          .child(div().flex_none().text_size(S().label).child(k.id))
          .child(div().flex_1().min_w(0).truncate().tooltip(String(k.title ?? "")).text_size(S().small).text_color(t.muted).child(k.title ?? ""))
          .children([statusMark(t, `mark-${r.dir}|${k.id}`, k.status)].filter(Boolean))
          .tooltip(k.waits.length ? `等 ${k.waits.join("、")}` : k.note ?? ""))));
    }
    return box;
  }

  renderCallFold(t, key, label, calls, defaultFolded, inset) {
    const folded = this.groupFold.get(key) ?? defaultFolded;
    return v_flex().flex_none()
      .child(h_flex().id(`call-fold-${key}`).min_h(30).pl(inset).pr(10).gap(7).items_center().cursor_pointer().hover((s) => s.bg(t.hover))
        .on_mouse_down("left", stop).on_click((_e, cx) => { cx.stop_propagation(); this.groupFold.set(key, !folded); cx.notify(); })
        .child(icon(folded ? "chevron-right" : "chevron-down", 10, t.muted))
        .child(note(t, label)))
      .when(!folded, (el) => el.children(calls.map((c) => this.renderCall(t, c, true, inset))));
  }

  /**
   * Export: the person picks where, and the Topic's main agent writes the Task's discussion there. Import: the
   * person picks a file, a copy is kept in the Topic folder, and the main agent is asked to read and compare it.
   */
  moveDiscussion(cx, topic, task, way) {
    const problem = sourceProblem({ topic });
    if (problem) { this.error = problem; cx.notify(); return; }
    const on = this.ctx?.on ?? null, token = this.token, key = operationKey(on, topic, "task", task.id);
    if (on != null) return;
    if (discussionBusy.has(key) || ownerPresence(topic.owner, agents()) === "absent") return;
    discussionBusy.add(key); this.error = null; cx.notify();
    const files = io(null), hd = this.topicHD(topic), repo = this.topicRepo(topic), dir = topicDir(topic);
    cx.spawn(async (cx) => {
      try {
        const picked = way === "export"
          ? await files.sh(SAVE_SCRIPT, ["导出这个 Task 的讨论", discussionName(task)], DIALOG_WAIT)
          : await files.sh(OPEN_SCRIPT, ["选择要导入的讨论文件"], DIALOG_WAIT);
        const path = picked.code === 0 ? (picked.stdout ?? "").trim() : "";
        if (!path) return;
        let ref = path;
        if (way === "import") {
          ref = importPath(dir, task, path);
          const copy = await files.sh(IMPORT_SCRIPT, [`${dir}/imports`, path, ref]);
          if (copy.code !== 0) throw new Error(`导入失败：${(copy.stderr ?? "").trim() || "无法复制文件"}`);
        }
        const text = way === "export" ? exportNote(task, path) : importNote(task, ref);
        const res = await topicCmd(files, hd, ["topic", "msg", "--repo", repo, "--as-user", "--topic", topic.id, `--text=${text}`, "--ref", ref]);
        if (!res.ok) throw new Error(commandError(res.out));
        // Hand it over now rather than at the next refresh, so the person learns whether it arrived.
        const sent = await topicCmd(files, hd, ["topic", "deliver", "--repo", repo]);
        notify(discussionNotice(way, path, topic.id, sent.ok ? sent.out : ""));
        later(cx, (cx) => { if (token === this.token) this.refresh(cx); });
      } catch (e) {
        if (token === this.token) this.error = String(e?.message ?? e);
      } finally {
        discussionBusy.delete(key); cx.notify();
      }
    });
  }

  /**
   * A finished Task's next steps: { list: [{ kind, label }], open } — open when it is the latest finished Task
   * and nothing follows on from it yet, so its card starts unfolded with the choices in view.
   */
  stepsFor(topic, task) {
    const cached = this.stepsCache?.get(task);
    if (cached) return cached;
    const editable = !topic.archived && !topic.deleting;
    if (!editable || taskGroup(task, topic) !== "done" || task.abandonedAt != null) return { list: [], open: false };
    const list = nextSteps(task);
    const finished = timelineTasks(topic).filter((x) => taskGroup(x, topic) === "done" && x.abandonedAt == null);
    return { list, open: list.length > 0 && finished.at(-1) === task && !taskFollowers(task, topic).length };
  }

  artifactPath(topic, path) {
    return !path || path.startsWith("/") ? path : topicRepo(topic) != null ? `${topicRepo(topic)}/${path}` : null;
  }

  // What a finished Task handed on: its conclusion, its output file to read, and the next steps to dispatch from it.
  renderHandoff(t, topic, task, steps, inset) {
    const key = taskKey(topic, task.id), artifacts = task.artifacts.map((path) => this.artifactPath(topic, path)).filter(Boolean);
    const box = v_flex().pl(inset).pr(10).py(6).gap(6);
    if (task.summaryLine) box.child(note(t, `结论：${task.summaryLine}`, t.foreground));
    if (artifacts.length) box.child(h_flex().gap(8).items_center()
      .child(div().w(48).flex_none().whitespace_nowrap().text_size(S().label).text_color(t.muted).child("产出"))
      .child(h_flex().flex_1().min_w(0).gap(6).flex_wrap().children(artifacts.map((artifact, i) =>
        action(`artifact-${key}-${i}`, baseName(artifact), "file", t, (_e, cx) => this.showText(cx, `${task.title} · ${baseName(artifact)}`,
          () => io(this.ctx?.on ?? null).readText(artifact), "这个文件已经不在了。"), { tooltip: artifact })))));
    if (steps.list.length || (!topic.archived && !topic.deleting)) {
      const paused = Boolean(topic.pausedAt);
      const go = (kind) => (_e, cx) => this.openNext(topic, task, kind, artifacts);
      box.child(h_flex().gap(8).items_center()
        .child(div().w(48).flex_none().whitespace_nowrap().text_size(S().label).text_color(t.muted).child("下一步"))
        .child(h_flex().flex_1().min_w(0).gap(6).flex_wrap()
          .children(steps.list.map((s, i) => action(`next-${key}-${s.kind}`, `${s.label} · ${s.kind}`, "send", t, go(s.kind),
            { color: i === 0 ? t.accent : undefined, enabled: !paused, tooltip: paused ? "Topic 已暂停，继续后才能派发" : undefined })))
          .child(action(`next-${key}-other`, "其他…", "task", t, go(null), { enabled: !paused }))));
    }
    return box;
  }

  // Dispatch the next step from a finished Task: a draft already written for it (by the skill when it finished,
  // or by hand), or a new one carrying its output; either way the dispatch dialog confirms it first.
  openNext(topic, task, kind, artifacts) {
    const drafts = topic.tasks.filter((x) => taskGroup(x, topic) === "queued" && !x.request && (!kind || x.kind === kind)
      && (taskSource(x, topic) === task || (x.createdAt || 0) >= (task.finishedAt || Infinity) - 60000));
    const draft = kind ? drafts[0] : null;
    if (draft) {
      const hint = (draft.dependsOn ?? []).map((ref) => dependsState(this.topics, topic, ref))
        .filter((dep) => ["pending", "stopped", "cycle"].includes(dep.state)).map((dep) => dependencyText(this.topics, topic, dep)).join("；");
      return this.openForm("dispatch", topic, { task: draft, dependencyHint: hint });
    }
    this.openForm("dispatch", topic, { next: { from: task.id, ...nextDraft(task, kind ?? "dev", artifacts) } });
  }

  /** The Task summary dialog: what the Task is, where it ended up, and each card with its status and report. */
  // 交接: release the Task's run as a batch and pass its prompt to a new main agent.
  openTaskTakeover(topic, task, done) {
    this.showTaskTakeover(this.taskTakeoverProps(topic, task, done));
  }

  taskTakeoverProps(topic, task, done = taskGroup(task, topic) === "done") {
    const r = task.run ?? { dir: task.runDir, kind: task.kind }, main = this.mainAgentOf(r);
    const previous = r.control?.owner || r.owner || r.parent;
    const live = mainLive({ ...r, parent: previous }, terminals());
    return { role: "takeover", on: this.ctx?.on ?? null, space: (spaces() ?? []).find((s) => s.active)?.id, repo: this.topicRepo(topic),
      topic: { id: topic.id, repo: topicRepo(topic), dir: topicDir(topic) },
      task: { id: task.id, title: task.title }, run: { dir: r.dir, repo: topicRepo(runScope(r)), hd: r.hd, kind: r.kind, id: r.id },
      live, done, mainName: main?.program?.name ?? agentLabel(r.mainAgent) ?? "主 agent", mainKey: main?.program?.key ?? r.mainAgent ?? null,
      programs: this.programs };
  }

  showTaskTakeover(props) {
    openOverlay({ mod: "cc-dispatch", kind: "dialog", width: 560, height: 560,
      props });
  }

  openTaskSummary(topic, task) {
    const node = topicTimeline(topic).find((n) => n.id === task.id) ?? null;
    openOverlay({ mod: "cc-dispatch", kind: "dialog", width: 760, height: 680,
      props: { role: "tasksum", title: `${task.title} · 摘要`, topic: this.topicProps(topic), repo: topicRepo(topic),
        node, detail: task.detail || "", on: this.ctx?.on ?? null,
        deps: task.dependsOn.map((ref) => {
          const dep = dependsState(this.topics, topic, ref);
          const title = `${sourcePeer(this.topics, topic, dep.topic)?.title ?? dep.topic}·${dep.title || dep.task}`;
          return dep.state === "done" ? title : `${title} · ${dependencyText(this.topics, topic, dep)}`;
        }), blocks: dependencyChoices(this.topics, topic, task)
          .flatMap((group) => group.tasks.filter((item) => item.blocks)
            .map((item) => `${group.title}·${item.id} · ${item.title} · ${MARK_WORDS[item.status] ?? item.status}${item.pendingBlock ? " · 待批准" : ""}`)), programs: this.programs,
        cards: taskCards(task) } });
  }

  // The Topic's gigs: work a conversation handed straight to a helper, shown above the backlog in the same frame.
  renderGigs(t, topic) {
    const key = `gigs|${topicKey(topic)}`, folded = this.groupFold.get(key) ?? true;
    const box = v_flex().flex_none().mx(8).mt(8).rounded(7).border_1().border_color(t.border).bg(t.background).overflow_hidden()
      .child(h_flex().id(key).min_h(34).pl(10).pr(8).py(5).gap(7).items_center()
        .cursor_pointer().hover((s) => s.bg(t.hover))
        .on_click((_e, cx) => { this.groupFold.set(key, !folded); cx.notify(); })
        .child(icon(folded ? "chevron-right" : "chevron-down", 11, t.muted))
        .child(icon("bot", 13, t.muted))
        .child(div().text_size(S().small).font_semibold().text_color(t.muted).child("Gigs"))
        .child(pill(t, `${topic.gigs.length} 条`, t.muted))
        .child(div().flex_1()));
    if (folded) return box;
    for (const gig of topic.gigs) {
      const done = gig.status === "done";
      box.child(v_flex().id(`${key}|${gig.id}`).flex_none().border_t(1).border_color(t.border)
        .child(h_flex().px(12).py(7).gap(7).items_center()
          .child(div().flex_1().min_w(0).truncate().tooltip(gig.title).text_size(S().small).child(gig.title))
          .child(pill(t, done ? "已完成" : "进行中", done ? t.done : t.accent))
          .when(Boolean(gig.summaryLine), (el) => el.child(div().flex_1().min_w(0).truncate().tooltip(gig.summaryLine)
            .text_size(S().small).text_color(t.muted).child(gig.summaryLine))))
        .children((gig.run?.calls ?? []).map((c) => this.renderCall(t, c))));
    }
    return box;
  }

  renderBacklog(t, topic) {
    const key = `backlog|${topicKey(topic)}`, folded = this.groupFold.get(key) ?? true;
    const editable = !topic.archived && !topic.deleting;
    const count = topic.backlog.length, hasItems = count > 0;
    const frameColor = hasItems ? tint(t.accent, "66") : t.border;
    const box = v_flex().flex_none().mx(8).mt(8).mb(8).rounded(7).border_1().border_color(frameColor)
      .bg(hasItems ? tint(t.accent, "12") : t.background).overflow_hidden()
      .child(h_flex().id(key).min_h(34).pl(10).pr(8).py(5).gap(7).items_center()
        .when(hasItems, (el) => el.bg(tint(t.accent, "1c")).border_l(3).border_color(t.accent))
        .cursor_pointer().hover((s) => s.bg(hasItems ? tint(t.accent, "28") : t.hover))
        .on_click((_e, cx) => { this.groupFold.set(key, !folded); cx.notify(); })
        .child(icon(folded ? "chevron-right" : "chevron-down", 11, hasItems ? t.accent : t.muted))
        .child(icon("list-todo", 13, hasItems ? t.accent : t.muted))
        .child(div().text_size(S().small).font_semibold().text_color(hasItems ? t.accent : t.muted).child("Backlog"))
        .child(hasItems
          ? h_flex().h(18).px(7).flex_none().items_center().rounded(9).bg(t.accent)
            .text_size(S().label).font_semibold().text_color(t.background).child(`${count} 条`)
          : pill(t, "0 条", t.muted))
        .child(div().flex_1())
        .when(editable, (el) => el.child(action(`add-${key}`, "+ 添加", "task", t,
          (_e, cx) => { cx.stop_propagation(); this.openForm("backlog", topic); },
          hasItems ? { color: t.accent } : {}))));
    box.children(this.addingRows(t, "backlog", topic));
    if (folded) return box;
    box.children(topic.backlog.map((item) => {
      const state = item.status === "refining" ? "细化中" : item.status === "refined" ? "已细化" : "待细化";
      const req = requestState(item, topic), pending = this.pendingOf(topic, null, item);
      const todoGlyph = item.status === "refined" ? icon("task", 13, t.done)
        : item.status === "refining" ? icon("ring", 12, t.accent).spin(900)
          : icon("square", 12, t.accent);
      const pillColor = item.status === "refining" ? t.accent : item.status === "refined" ? t.done : t.ansi3;
      return v_flex().id(`${key}|${item.id}`).px(10).py(8).gap(6)
        .border_t(1).border_color(hasItems ? tint(t.accent, "33") : t.border).bg(t.surface)
        .child(h_flex().gap(7).items_center()
          .child(todoGlyph)
          .child(div().flex_1().min_w(0).truncate().tooltip(item.text).text_size(S().small).text_color(item.status === "refined" ? t.muted : t.foreground).child(item.text.split("\n")[0])
            .when(editable, (el) => el.cursor_pointer().hover((s) => s.text_color(t.accent))
              .on_click(() => this.openForm("backlog", topic, { item }))))
          .child(pill(t, state, pillColor)))
        .when(Boolean(req), (el) => el.child(note(t, req === "delivered" ? "已送达"
          : ownerPresence(topic.owner, agents()) === "absent" ? "已排队 · 负责人不在，先唤起负责人" : "已排队").pl(19)))
        .when(Boolean(item.taskIds.length), (el) => el.child(note(t, `已生成 Task：${item.taskIds.join("、")}`).pl(19)))
        .when(Boolean(pending), (el) => el.child(div().pl(19).child(this.pendingChip(t, `pending-${key}-${item.id}`, pending))))
        .when(editable && !pending, (el) => el.child(h_flex().pl(19).gap(6).flex_wrap()
          .child(action(`edit-${key}-${item.id}`, "编辑", "task", t, () => this.openForm("backlog", topic, { item })))
          .child(action(`remove-${key}-${item.id}`, "删除", "trash", t,
            (_e, cx) => this.command(cx, topic, "backlog-rm", ["--item", item.id]), { color: t.ansi1 }))
          .when(!topic.pausedAt && item.status !== "refined", (el) => el.child(action(`refine-${key}-${item.id}`, req ? "重新细化" : "细化", "send", t,
            (_e, cx) => this.command(cx, topic, "request", ["--items", item.id, "--type", "refine", "--target", "owner"]), { color: t.accent })))
          .when(Boolean(req), (el) => el.child(action(`cancel-${key}-${item.id}`, "撤销", "close", t,
            (_e, cx) => this.command(cx, topic, "request", ["--items", item.id, "--type", "refine", "--cancel"]))))));
    }));
    if (!topic.backlog.length) box.child(note(t, "先记下想法，再请负责人细化成 Task 草稿。").px(10).py(8).border_t(1).border_color(t.border));
    return box;
  }

  // Rows for what is being added (beginAdd): a spinner and the new item's text.
  addingRows(t, what, topic = null) {
    const repo = this.topicRepo(topic), on = this.ctx?.on ?? null, key = topic ? topicKey(topic) : null;
    return [...pendingOps.entries()].filter(([, op]) => op.on === on && op.repo === repo && op.adding?.what === what && op.adding.topic === key)
      .map(([key, op]) => h_flex().id(`adding-${key}`).px(12).py(7).gap(7).items_center()
        .child(icon("ring", 11, t.muted).spin(900))
        .child(div().flex_1().min_w(0).truncate().tooltip(op.adding.text).text_size(S().small).text_color(t.muted).child(op.adding.text.split("\n")[0]))
        .child(div().flex_none().text_size(S().label).text_color(t.muted).child(`${op.label}…`)));
  }

  // What is under way on a Topic, a Task or a backlog item, from a manual operation: its { label }, or null.
  pendingOf(topic, task = null, item = null) {
    const on = sourceOn(topic, this.ctx?.on);
    if (item) return pendingOps.get(operationKey(on, topic, "item", item.id)) ?? null;
    if (task) return pendingOps.get(operationKey(on, topic, "task", task.id))
      ?? (task.run ? pendingOps.get(operationKey(on, runScope(task.run))) : null) ?? null;
    return pendingOps.get(operationKey(on, topic)) ?? null;
  }

  // In place of an item's buttons while its operation runs: a spinner and what it is doing.
  pendingChip(t, id, op) {
    return h_flex().id(id).h(22).px(6).gap(5).flex_none().items_center()
      .child(icon("ring", 11, t.muted).spin(900))
      .child(div().text_size(S().label).text_color(t.muted).child(op.label));
  }

  topicControlButtons(t, topic) {
    if (topic.archived || topic.deleting) return [];
    const unfinished = topic.tasks.some((task) => task.runDir && taskGroup(task, topic) !== "done"
      && !["stopped", "stopping"].includes(task.run?.control?.state) && !task.run?.control?.retired);
    // Queued requests count too: pausing holds their delivery, stopping withdraws them.
    const queued = topic.tasks.some((task) => !task.runDir && task.request) || topic.backlog.some((item) => item.request);
    const ops = topic.pausedAt ? ["resume", "stop"] : unfinished || queued ? ["pause", "stop"] : [];
    return ops.map((op) => {
      const color = op === "stop" ? t.ansi1 : op === "resume" ? t.accent : t.foreground;
      return h_flex().id(`${op}-${topicKey(topic)}`).size(22).flex_none().justify_center().items_center().rounded(6).bg(color)
        .tooltip(`${{ pause: "暂停", resume: "继续", stop: "终止" }[op]}整个 Topic`).cursor_pointer().hover((s) => s.opacity(0.82))
        .on_mouse_down("left", stop).on_click((_e, cx) => {
          cx.stop_propagation();
          this.openTopicControl(topic, op);
        }).child(icon(op === "stop" ? "square" : op === "resume" ? "play-fill" : "pause-dot", 12, t.background));
    });
  }

  openTopicControl(topic, op) {
    if (op === "delete") { this.openPurge([topic]); return; }
    const tasks = topic.tasks.filter((task) => task.runDir).map((task) => ({ id: task.id, title: task.title, run: task.runDir }));
    const calls = topic.runs.flatMap((r) => r.calls);
    openOverlay({ mod: "cc-dispatch", kind: "dialog", width: 520, height: 430,
      props: { role: "control", op, topic: this.topicProps(topic), tasks,
        repo: this.topicRepo(topic), hd: this.topicHD(topic), on: this.ctx?.on ?? null,
        helpers: calls.length, open: calls.filter((c) => c.state === "live").map((c) => c.name),
        working: calls.filter((c) => c.state === "live" && c.status === "working").map((c) => c.name),
        held: calls.filter((c) => c.held && c.state === "live").map((c) => c.name) } });
  }

  openTidy(topic, task) {
    const r = task.run;
    if (!r || this.pendingOf(topic, task) || this.pendingOf(topic) || topic.deleting
      || ["deleting", "stopping"].includes(r.control?.state) || !r.calls.some(canTidyCall)) return;
    const on = sourceOn(topic, this.ctx?.on);
    openOverlay({ mod: "cc-dispatch", kind: "dialog", width: 600, height: 560,
      props: { role: "tidy", title: task.title, topic: { ...this.topicProps(topic), on },
        task: { id: task.id }, run: { dir: r.dir, repo: topicRepo(runScope(r)), hd: r.hd, id: r.id },
        repo: this.topicRepo(topic), hd: r.hd ?? this.topicHD(topic), on } });
  }

  tidyPending(p) {
    return pendingOps.has(operationKey(p.on, operationTopic(p)))
      || pendingOps.has(operationKey(p.on, operationTopic(p), "task", p.task?.id))
      || pendingOps.has(operationKey(p.on, runScope(p.run)));
  }

  refreshTidy(cx, p) {
    if (this.sending || this.tidyLoading || this.tidyClosed || this.tidyResult || this.tidyPending(p)) return;
    const problem = sourceProblem(p);
    if (problem) { this.failed = problem; cx.notify(); return; }
    this.tidyLoading = true; this.tidyPlan = null; this.failed = null; cx.notify();
    cx.spawn(async (cx) => {
      try {
        const res = await topicCmd(io(p.on ?? null), p.hd, ["clean", "plan", "--kind", "tidy", "--run", p.run.dir, "--json"]);
        if (this.tidyClosed) return;
        const plan = res.ok ? parseTidyPlan(res.out) : null;
        const blocked = parseJSON(res.out)?.kinds?.tidy?.blocked;
        if (!res.ok) this.failed = `读取整理预览失败：${outputValue(res.out, "FAILURE") ?? ""} ${commandError(res.out)}`.trim();
        else if (typeof blocked === "string" && blocked) this.failed = blocked;
        else if (!plan || plan.run !== p.run.dir) this.failed = "整理预览格式或来源不正确，请刷新后重试。";
        else if (plan.blocked.length) this.failed = plan.blocked.join("；");
        else this.tidyPlan = plan;
      } catch (e) {
        if (!this.tidyClosed) this.failed = `读取整理预览失败：${e?.message ?? e}`;
      } finally {
        this.tidyLoading = false;
        if (!this.tidyClosed) cx.notify();
      }
    });
  }

  runTidy(cx, p) {
    if (this.sending || this.tidyLoading || this.tidyClosed || this.failed || this.tidyResult || !this.tidyPlan?.tidy.length) return;
    const problem = sourceProblem(p);
    if (problem) { this.failed = problem; cx.notify(); return; }
    if (this.tidyPending(p)) {
      this.failed = "这个 Task 正在处理，请等待面板刷新后重新预览。"; cx.notify(); return;
    }
    // Share both the Task lock and the run lock with control dialogs and duplicate tidy dialogs.
    const locks = [
      beginOp(p.on, operationTopic(p), "tidy", "task", p.task.id),
      beginOp(p.on, runScope(p.run), "tidy"),
    ];
    const plan = this.tidyPlan;
    this.sending = true; this.failed = null; this.tidyNotice = null; cx.notify();
    cx.spawn(async (cx) => {
      let changed = false;
      try {
        const res = await topicCmd(io(p.on ?? null), p.hd, ["clean", "run", "--kind", "tidy", "--run", p.run.dir, "--plan", plan.plan])
          .catch((e) => ({ ok: false, out: String(e?.message ?? e) }));
        if (outputValue(res.out, "FAILURE") === "PLAN_CHANGED") {
          changed = true; this.tidyNotice = "内容有变化，请再确认";
        } else this.tidyResult = tidyResult(res);
      } finally {
        for (const key of locks) endOp(key, this.tidyResult != null && (this.tidyResult.count > 0 || !this.tidyResult.failures.length));
        this.sending = false;
        if (changed && !this.tidyClosed) this.refreshTidy(cx, p);
        if (!this.tidyClosed) cx.notify();
      }
    });
  }

  renderTidy(t, p, close) {
    const plan = this.tidyPlan, result = this.tidyResult;
    const cancel = () => { if (!this.sending) { this.tidyClosed = true; close(); } };
    const busy = this.tidyPending(p);
    const canRun = !this.sending && !this.tidyLoading && !this.failed && !result && !busy && Boolean(plan?.tidy.length);
    return dialogFrame(t, "tidy", `整理 ${p.title ?? p.run?.id ?? "Task"}？`, [
      this.tidyNotice && note(t, this.tidyNotice, t.ansi3).font_semibold(),
      this.tidyLoading && note(t, "正在读取整理预览…"),
      result ? v_flex().id("tidy-result").flex_1().min_h(0).gap(6).overflow_y_scrollbar()
        .child(note(t, `已整理 ${result.count} 个子 agent`, t.foreground))
        .child(note(t, `失败 ${result.failures.length} 项`, result.failures.length ? t.ansi1 : t.foreground))
        .children(result.failures.map((failure) => note(t, failure, t.ansi1)))
        .when(Boolean(result.notice), (el) => el.child(note(t, result.notice, t.foreground)))
        : plan && v_flex().id("tidy-preview").flex_1().min_h(0).gap(6).overflow_y_scrollbar()
          .child(note(t, `将整理 ${plan.tidy.length} 个子 agent`, t.foreground))
          .children(plan.tidy.map((c) => note(t, c.title || c.call, t.foreground)))
          .child(note(t, `保留 ${plan.keep.length} 个`, t.foreground).pt(6))
          .children(plan.keep.map((c) => note(t, `${c.title || c.call}：${c.text}`)))
          .when(plan.unmerged.length > 0, (el) => el.child(note(t, "确认后会请主 agent 验收合并后自己整理", t.ansi3).pt(6))),
      !result && note(t, "会关闭终端，删除专用 worktree、分支、快照引用和临时文件。"),
      note(t, "回报和 session 都保留；session 在删除 Topic 时一并删除。"),
      !result && busy && !this.sending && note(t, "这个 Task 正在处理，请等待面板刷新后重新预览。", t.ansi3),
      this.failed && note(t, this.failed, t.ansi1),
    ], [
      dialogButton("cancel", result ? "关闭" : "取消", t, cancel, "secondary", !this.sending),
      !result && !this.sending && !this.tidyLoading && dialogButton("tidy-refresh", "重新预览", t, (_e, cx) => this.refreshTidy(cx, p), "secondary", !busy),
      !result && dialogButton("go", this.sending ? "正在整理…" : "确认整理", t, (_e, cx) => this.runTidy(cx, p), "primary", canRun),
    ], cancel);
  }

  openPurge(topics, request = null, known = [], all = false, includeEnded = false) {
    const groups = new Map();
    for (const topic of topics) {
      const on = sourceOn(topic, this.ctx?.on), repo = topicRepo(topic);
      if (!groups.has(on)) groups.set(on, { on, hd: this.topicHD(topic), repos: [], items: [], includeEnded: Boolean(includeEnded) });
      const group = groups.get(on);
      if (!group.repos.includes(repo)) group.repos.push(repo);
      group.items.push({ ...this.topicProps(topic), on });
    }
    if (request) {
      const scope = request.scope;
      const repos = scope.repo.length ? scope.repo : scope.run.length ? scope.run.map((dir) => topicRepo(runScope({ dir })))
        : [this.repo, ...known.map((root) => topicRepo(runScope({ dir: `${root}/_` })))].filter(Boolean);
      const on = this.ctx?.on ?? null;
      groups.set(on, { on, hd: this.topicHD(null), repos: [...new Set(repos)], items: null, kinds: scope.kind, topics: scope.topic, runs: scope.run });
    }
    openOverlay({ mod: "cc-dispatch", kind: "dialog", width: 660, height: 640,
      props: { role: "purge", groups: [...groups.values()], request, on: this.ctx?.on ?? null, hd: this.topicHD(null),
        title: request ? `${agentLabel((terminals() ?? []).find((terminal) => terminal.address === request.terminal)?.program?.key) || "agent"} 申请${requestAction(request.scope)}`
          : all ? "删除全部已归档 Topic？" : topics.length !== 1 ? `批量删除 ${topics.length} 个 Topic？` : `删除 ${topics[0].title}？` } });
  }

  loadCleanupBackups(cx, p) {
    if (this.cleanupBackupsLoading) return;
    this.cleanupBackupsLoading = true; this.cleanupBackupsError = null; cx.notify();
    cx.spawn(async (cx) => {
      try {
        const res = await topicCmd(io(null), p.hd ?? null, ["clean", "plan", "--kind=backups", "--json"]);
        if (!res.ok) throw new Error(commandError(res.out));
        const parsed = parseJSON(res.out);
        if (!parsed?.plan || !parsed?.kinds?.backups) throw new Error("读取备份清理清单失败。");
        this.cleanupBackups = { plan: parsed.plan, items: parsed.kinds.backups.items ?? [] };
      } catch (e) { this.cleanupBackupsError = String(e?.message ?? e); }
      finally { this.cleanupBackupsLoading = false; cx.notify(); }
    });
  }

  runCleanupBackups(cx, p, ids) {
    if (this.cleanupBusy || !this.cleanupBackups?.plan || !ids.length) return;
    this.cleanupBusy = true; this.failed = null; this.cleanupResult = null; cx.notify();
    cx.spawn(async (cx) => {
      try {
        const args = ["clean", "run", "--kind=backups", "--plan", this.cleanupBackups.plan, ...ids.flatMap((id) => ["--select", id])];
        const res = await topicCmd(io(null), p.hd ?? null, args);
        if (!res.ok) throw new Error(commandError(res.out));
        const removed = Number(outputValue(res.out, "REMOVED")) || ids.length;
        const removedSet = new Set(ids);
        if (this.cleanupBackups?.items) {
          this.cleanupBackups = { ...this.cleanupBackups, items: this.cleanupBackups.items.filter((item) => !removedSet.has(item.id)) };
        }
        this.cleanupResult = `已清除 ${removed} 份备份。`;
        this.cleanupConfirmBackups = false;
        this.cleanupSelected.clear();
        cx.notify();
        this.loadCleanupBackups(cx, p);
      } catch (e) { this.failed = String(e?.message ?? e); }
      finally { this.cleanupBusy = false; cx.notify(); }
    });
  }

  runBatchArchive(cx, p, topics) {
    if (this.cleanupBusy || !topics.length) return;
    this.cleanupBusy = true; this.failed = null; this.cleanupResult = null; cx.notify();
    cx.spawn(async (cx) => {
      const done = [], failures = [];
      for (const topic of topics) {
        const op = beginOp(topic.on ?? null, topic, "archive");
        let ok = false;
        try {
          const res = await topicCmd(io(topic.on ?? null), topic.hd ?? p.hd, ["topic", "archive", "--repo", topic.repo, "--topic", topic.id]);
          if (!res.ok) throw new Error(commandError(res.out));
          ok = true;
          topic.archived = true;
          topic.canArchive = false;
          this.cleanupSelected.delete(topic.key);
          done.push(topic.title);
        } catch (e) {
          failures.push(`${topic.title}：${String(e?.message ?? e)}`);
        } finally {
          if (op) endOp(op, ok);
        }
      }
      this.cleanupBusy = false;
      if (done.length) this.cleanupResult = `已归档 ${done.length} 个 Topic。`;
      if (failures.length) this.failed = failures.join("\n");
      cx.notify();
    });
  }

  renderCleanup(t, p, close) {
    const z = S(), tab = this.cleanupTab, topics = this.cleanupTopics ?? (p.topics ?? []);
    const tabBtn = (id, label, count) => h_flex().id(`cleanup-tab-${id}`).h(28).px(10).gap(5).items_center().rounded(6)
      .border_1().border_color(tab === id ? t.accent : t.border)
      .bg(tab === id ? t.selected : t.background).cursor_pointer().hover((s) => s.bg(t.hover))
      .on_click((_e, cx) => { this.cleanupTab = id; this.cleanupSelected.clear(); this.failed = null; this.cleanupResult = null; this.cleanupConfirmBackups = false; cx.notify(); })
      .child(div().text_size(z.small).font_semibold().text_color(tab === id ? t.accent : t.foreground).child(label))
      .when(count != null, (el) => el.child(pill(t, String(count), tab === id ? t.accent : t.muted)));

    const backupItems = this.cleanupBackups?.items ?? [];
    const migrateItems = backupItems.filter((item) => item.kind === "migrate");
    const archivable = topics.filter((topic) => topic.canArchive);
    const blockedArchive = topics.filter((topic) => !topic.archived && !topic.canArchive);
    const deletable = topics.filter((topic) => topic.canDelete);
    const blockedDelete = topics.filter((topic) => !topic.canDelete);

    const tabs = h_flex().flex_none().gap(8)
      .child(tabBtn("backups", "迁移备份", migrateItems.length))
      .child(tabBtn("archive", "批量归档", archivable.length))
      .child(tabBtn("delete", "批量删除", deletable.length));

    const checkRow = (id, checked, enabled, title, subtitle, badge, onToggle) => h_flex().id(id).flex_none()
      .px(10).py(7).gap(8).items_center().rounded(6).border_1()
      .border_color(checked ? t.accent : t.border).bg(checked ? t.selected : t.background).opacity(enabled ? 1 : 0.55)
      .when(enabled, (el) => el.cursor_pointer().hover((s) => s.bg(t.hover)).on_click(onToggle))
      .child(div().size(14).flex_none().rounded(3).border_1().border_color(checked ? t.accent : t.border)
        .when(checked, (box) => box.bg(t.accent).child(icon("check", 12, t.background))))
      .child(v_flex().flex_1().min_w(0).gap(2)
        .child(div().truncate().tooltip(String(title)).text_size(z.small).font_semibold().text_color(enabled ? t.foreground : t.muted).child(title))
        .when(Boolean(subtitle), (el) => el.child(div().truncate().tooltip(String(subtitle)).text_size(z.label).text_color(t.muted).child(subtitle))))
      .when(Boolean(badge), (el) => el.child(pill(t, badge, enabled ? t.muted : t.ansi3)));

    const body = v_flex().id("cleanup-body").flex_1().min_h(0).overflow_y_scrollbar().gap(8).pr(4);
    let footerButtons = [dialogButton("cancel", "关闭", t, close, "secondary", !this.cleanupBusy)];

    if (tab === "backups") {
      body.child(note(t, "全局清理本机 ~/.cc-dispatch/backups/ 下的迁移恢复备份（不限单个 Topic）。迁移验证无误后可一键清除释放磁盘空间。", t.foreground));
      if (this.cleanupBackupsLoading) body.child(note(t, "正在扫描本机备份…"));
      else if (this.cleanupBackupsError) body.child(note(t, this.cleanupBackupsError, t.ansi1));
      else if (!backupItems.length) body.child(note(t, "当前没有待清理的备份文件。"));
      else {
        body.child(h_flex().flex_none().gap(8).items_center()
          .child(note(t, `共 ${migrateItems.length} 份迁移备份（全部备份 ${backupItems.length} 份）`, t.muted))
          .child(div().flex_1())
          .child(action("cleanup-select-migrate", "全选迁移备份", "check", t, (_e, cx) => {
            for (const item of migrateItems) this.cleanupSelected.add(item.id);
            cx.notify();
          }))
          .child(action("cleanup-clear-backups", "清空选择", "close", t, (_e, cx) => { this.cleanupSelected.clear(); cx.notify(); })));
        body.children(backupItems.map((item) => checkRow(
          `backup-${item.id}`, this.cleanupSelected.has(item.id), !this.cleanupBusy,
          baseName(item.target), `${item.target} · ${item.why ?? ""}`, item.kind === "migrate" ? "迁移备份" : item.kind,
          (_e, cx) => { if (this.cleanupSelected.has(item.id)) this.cleanupSelected.delete(item.id); else this.cleanupSelected.add(item.id); cx.notify(); },
        )));
      }
      const pickedIds = [...this.cleanupSelected];
      footerButtons.push(
        dialogButton("cleanup-refresh", "重新扫描", t, (_e, cx) => this.loadCleanupBackups(cx, p), "secondary", !this.cleanupBusy && !this.cleanupBackupsLoading),
      );
      if (pickedIds.length) {
        footerButtons.push(dialogButton("cleanup-run-selected", this.cleanupBusy ? "正在清除…" : `清除已选（${pickedIds.length}）`, t,
          (_e, cx) => this.runCleanupBackups(cx, p, pickedIds), "danger", !this.cleanupBusy));
      } else if (migrateItems.length) {
        footerButtons.push(dialogButton("cleanup-run-all-migrate",
          this.cleanupBusy ? "正在清除…" : this.cleanupConfirmBackups ? `再次点击确认清除 ${migrateItems.length} 份` : `一键清除全部迁移备份（${migrateItems.length}）`,
          t, (_e, cx) => {
            if (!this.cleanupConfirmBackups) { this.cleanupConfirmBackups = true; cx.notify(); return; }
            this.runCleanupBackups(cx, p, migrateItems.map((i) => i.id));
          }, "danger", !this.cleanupBusy));
      }
    } else if (tab === "archive") {
      body.child(h_flex().flex_none().gap(8).items_center()
        .child(note(t, `可归档 ${archivable.length} 个 · 进行中 ${blockedArchive.length} 个`, t.muted))
        .child(div().flex_1())
        .when(archivable.length > 0, (el) => el
          .child(action("cleanup-select-archivable", "全选已结束", "check", t, (_e, cx) => {
            for (const topic of archivable) this.cleanupSelected.add(topic.key);
            cx.notify();
          }))
          .child(action("cleanup-clear-archive", "清空", "close", t, (_e, cx) => { this.cleanupSelected.clear(); cx.notify(); }))));
      if (!archivable.length && !blockedArchive.length) body.child(note(t, "没有未归档的 Topic。"));
      body.children(archivable.map((topic) => checkRow(
        `archive-pick-${topic.key}`, this.cleanupSelected.has(topic.key), !this.cleanupBusy,
        topic.title, `${baseName(topic.repo)} · ${topic.taskCount} 个 Task${topic.here ? " · 当前空间" : ""}`, "已结束",
        (_e, cx) => { if (this.cleanupSelected.has(topic.key)) this.cleanupSelected.delete(topic.key); else this.cleanupSelected.add(topic.key); cx.notify(); },
      )));
      if (blockedArchive.length) {
        body.child(note(t, "进行中或待处理（不可归档）").pt(4));
        body.children(blockedArchive.map((topic) => checkRow(
          `archive-blocked-${topic.key}`, false, false,
          topic.title, topic.blockers.join("；"), "进行中", () => {},
        )));
      }
      const selected = archivable.filter((topic) => this.cleanupSelected.has(topic.key));
      footerButtons.push(dialogButton("go", this.cleanupBusy ? "正在归档…" : `批量归档（${selected.length}）`, t,
        (_e, cx) => this.runBatchArchive(cx, p, selected), "primary", selected.length > 0 && !this.cleanupBusy));
    } else {
      const endedDeletable = deletable.filter((topic) => !topic.archived);
      const archivedDeletable = deletable.filter((topic) => topic.archived);
      body.child(h_flex().flex_none().gap(8).items_center().flex_wrap()
        .child(note(t, `可直删 ${deletable.length} 个（未归档 ${endedDeletable.length} · 已归档 ${archivedDeletable.length}）`, t.muted))
        .child(div().flex_1())
        .when(endedDeletable.length > 0, (el) => el.child(action("cleanup-select-ended", "全选已结束", "check", t, (_e, cx) => {
          for (const topic of endedDeletable) this.cleanupSelected.add(topic.key);
          cx.notify();
        })))
        .when(archivedDeletable.length > 0, (el) => el.child(action("cleanup-select-archived", "全选已归档", "archive", t, (_e, cx) => {
          for (const topic of archivedDeletable) this.cleanupSelected.add(topic.key);
          cx.notify();
        })))
        .when(this.cleanupSelected.size > 0, (el) => el.child(action("cleanup-clear-delete", "清空", "close", t, (_e, cx) => {
          this.cleanupSelected.clear(); cx.notify();
        }))));
      if (!deletable.length && !blockedDelete.length) body.child(note(t, "没有 Topic。"));
      body.children(deletable.map((topic) => checkRow(
        `delete-pick-${topic.key}`, this.cleanupSelected.has(topic.key), !this.cleanupBusy,
        topic.title, `${baseName(topic.repo)} · ${topic.taskCount} 个 Task${topic.here ? " · 当前空间" : ""}`,
        topic.archived ? "已归档" : "可直删",
        (_e, cx) => { if (this.cleanupSelected.has(topic.key)) this.cleanupSelected.delete(topic.key); else this.cleanupSelected.add(topic.key); cx.notify(); },
      )));
      if (blockedDelete.length) {
        body.child(note(t, "进行中，禁止删除（后端也会再次做三级校验）").pt(4));
        body.children(blockedDelete.map((topic) => checkRow(
          `delete-blocked-${topic.key}`, false, false,
          topic.title, topic.blockers.join("；"), "禁止删除", () => {},
        )));
      }
      const selected = deletable.filter((topic) => this.cleanupSelected.has(topic.key));
      footerButtons.push(dialogButton("go", `预览并删除（${selected.length}）`, t, () => {
        const includeEnded = selected.some((topic) => !topic.archived);
        const groups = new Map();
        for (const topic of selected) {
          const on = topic.on ?? p.on ?? null, repo = topic.repo;
          if (!groups.has(on)) groups.set(on, { on, hd: topic.hd ?? p.hd ?? null, repos: [], items: [], includeEnded });
          const group = groups.get(on);
          if (!group.repos.includes(repo)) group.repos.push(repo);
          group.items.push(topic);
        }
        close();
        openOverlay({ mod: "cc-dispatch", kind: "dialog", width: 660, height: 640,
          props: { role: "purge", groups: [...groups.values()], request: null, on: p.on ?? null, hd: p.hd ?? null, background: true,
            title: selected.length === 1 ? `删除 ${selected[0].title}？` : `批量删除 ${selected.length} 个 Topic？` } });
      }, "danger", selected.length > 0 && !this.cleanupBusy));
    }

    return dialogFrame(t, "cleanup", "清理数据", [
      tabs,
      body,
      this.cleanupResult && note(t, this.cleanupResult, t.done),
      this.failed && note(t, this.failed, t.ansi1),
    ], footerButtons, close);
  }

  refreshPurge(cx, p) {
    if (this.sending || this.purgeLoading || this.purgeClosed) return;
    const entries = this.purgeEntries.filter((entry) => !entry.result);
    this.purgeLoading = true; this.failed = null;
    for (const entry of entries) entry.plan = null;
    cx.notify();
    cx.spawn(async (cx) => {
      const errors = await Promise.all(entries.map(async (entry) => {
        const group = entry.group;
        if (!group.repos.length || group.repos.some((repo) => typeof repo !== "string" || !repo.startsWith("/"))
          || (group.items ?? []).some((topic) => sourceProblem({ topic }) || !group.repos.includes(topicRepo(topic)))) {
          return "无法确定删除内容的来源仓库，已停止操作。请刷新面板后重试。";
        }
        try {
          const res = await topicCmd(io(group.on), group.hd, ["clean", "plan", ...purgeArgs(group), "--json"]);
          if (!res.ok) return `读取删除预览失败：${outputValue(res.out, "FAILURE") ?? ""} ${commandError(res.out)}`.trim();
          const plan = parsePurgePlan(res.out, group);
          if (!plan || plan.repos.some((repo) => !group.repos.includes(repo))) return "删除预览格式或来源不正确，请刷新后重试。";
          // Repeated Topic IDs across repositories must not expand the selected space's list.
          const extra = group.items && (plan.topics.some((topic) => !group.items.some((item) =>
            topicRepo(item) === topic.repo && item.id === topic.id))
            || plan.runs.some((run) => !group.items.some((item) => topicRepo(item) === run.repo
              && ((item.id === run.topic) || (item.runs ?? []).some((r) => r.dir === purgeRunDir(run))))));
          if (extra && group.repos.length > 1) {
            entry.split = group.repos.map((repo) => ({ group: { ...group, repos: [repo],
              items: group.items.filter((topic) => topicRepo(topic) === repo) }, plan: null, result: null }));
            return null;
          }
          entry.plan = extra ? { ...plan, blocked: [...plan.blocked, "预览包含当前列表之外的 Topic 或运行，请按单项删除。"] } : plan;
          return null;
        } catch (e) { return `读取删除预览失败：${e?.message ?? e}`; }
      }));
      if (this.purgeClosed) return;
      if (entries.some((entry) => entry.split)) {
        this.purgeEntries = this.purgeEntries.flatMap((entry) => entry.split ?? [entry]);
        this.purgeLoading = false; this.refreshPurge(cx, p);
        return;
      }
      this.failed = errors.filter(Boolean).join("\n") || (this.purgeEntries.length ? null : "没有可删除的来源仓库。");
      this.purgeLoading = false; cx.notify();
    });
  }

  purgeSummary() {
    const results = this.purgeEntries.map((entry) => entry.result).filter(Boolean);
    const labels = { ...PURGE_COUNTS };
    if (results.some((r) => r.counts.TIDIED != null)) labels.TIDIED = "整理子 agent";
    const counts = Object.fromEntries(Object.keys(labels).map((key) => [key, results.reduce((n, r) => n + (r.counts[key] ?? 0), 0)]));
    const failures = results.flatMap((r) => r.failures), skipped = results.flatMap((r) => r.skipped ?? []);
    const total = Object.values(counts).reduce((n, value) => n + value, 0);
    return { counts, failures, skipped, text: `成功 ${total} 项（${Object.entries(labels).map(([key, word]) => `${word} ${counts[key]}`).join("、")}）${skipped.length ? `；跳过 ${skipped.length} 项` : ""}；失败 ${failures.length} 项${failures.length ? `：${failures.join("；")}` : ""}` };
  }

  async closePurgeRequest(p, state, result = null) {
    if (!p.request || this.requestClosed) return true;
    const res = await topicCmd(io(p.on ?? null), p.hd, ["clean", "request", "--close", p.request.id, "--state", state,
      ...(result == null ? [] : ["--result", result])]).catch((e) => ({ ok: false, out: String(e?.message ?? e) }));
    if (!res.ok) {
      this.failed = `关闭删除申请失败：${outputValue(res.out, "FAILURE") ?? ""} ${commandError(res.out)}`.trim();
      return false;
    }
    this.requestClosed = true;
    return true;
  }

  cancelPurge(cx, p, close) {
    if (this.sending) return;
    this.sending = true; this.failed = null; cx.notify();
    cx.spawn(async (cx) => {
      const done = await this.closePurgeRequest(p, this.purgeResult ? "done" : "cancelled", this.purgeResult?.text);
      this.sending = false;
      if (done) { this.purgeClosed = true; close(); }
      else cx.notify();
    });
  }

  runPurge(cx, p, { background = false, close = null } = {}) {
    const entries = this.purgeEntries.filter((entry) => !entry.result);
    if (this.sending || this.purgeLoading || this.failed || this.purgeResult || !entries.length
      || entries.some((entry) => !entry.plan || entry.plan.blocked.length)) return;
    const sources = new Map(entries.flatMap((entry) => purgeSources(entry).map((topic) =>
      [operationKey(entry.group.on, topic), { on: entry.group.on, topic, entry }])));
    if ([...sources.keys()].some((key) => pendingOps.has(key))) {
      this.failed = "这些内容正在处理，请等待面板刷新后重新预览。"; cx.notify(); return;
    }
    const locks = [...sources.values()].map(({ on, topic, entry }) => ({ key: beginOp(on, topic, "delete"), entry }));
    if (background && !p.request) {
      const topicCount = entries.reduce((n, entry) => n + (entry.plan?.topics?.length ?? 0), 0);
      notify({ title: "已转入后台删除", level: "info", body: `正在后台删除 ${topicCount || entries.length} 项内容，完成后会通知你。` });
      this.purgeClosed = true;
      close?.();
      cx.spawn(async () => {
        let changed = false;
        try {
          for (const entry of entries) {
            const group = entry.group;
            const res = await topicCmd(io(group.on), group.hd, ["clean", "run", "--plan", entry.plan.plan, ...purgeArgs(group)])
              .catch((e) => ({ ok: false, out: String(e?.message ?? e) }));
            if (outputValue(res.out, "FAILURE") === "PLAN_CHANGED") {
              changed = true;
              break;
            }
            entry.result = purgeResult(res, entry.plan);
          }
          if (changed) {
            notify({ title: "后台删除已中止", level: "warning", body: "待删内容在执行前发生了变化，请重新打开预览并确认。" });
          } else {
            const summary = this.purgeSummary();
            notify({
              title: summary.failures.length ? "后台删除部分失败" : "后台删除完成",
              level: summary.failures.length ? "warning" : "success",
              body: summary.text,
            });
          }
        } finally {
          for (const { key, entry } of locks) endOp(key, entry.result != null && !entry.result.failures.length);
        }
      }, { owner: null });
      return;
    }
    this.sending = true; this.failed = null; this.purgeNotice = null; cx.notify();
    cx.spawn(async (cx) => {
      let changed = false;
      try {
        for (const entry of entries) {
          const group = entry.group;
          const res = await topicCmd(io(group.on), group.hd, ["clean", "run", "--plan", entry.plan.plan, ...purgeArgs(group)])
            .catch((e) => ({ ok: false, out: String(e?.message ?? e) }));
          if (outputValue(res.out, "FAILURE") === "PLAN_CHANGED") {
            changed = true; this.purgeNotice = "内容有变化，请再确认";
            break;
          }
          entry.result = purgeResult(res, entry.plan);
        }
        if (!changed) {
          this.purgeResult = this.purgeSummary();
          await this.closePurgeRequest(p, "done", this.purgeResult.text);
        }
      } finally {
        for (const { key, entry } of locks) endOp(key, entry.result != null && !entry.result.failures.length);
        this.sending = false;
        if (changed) this.refreshPurge(cx, p);
        cx.notify();
      }
    });
  }

  renderArchivedPreview(t, plan, index) {
    const unmerged = plan.branches.filter((branch) => !branch.merged);
    return v_flex().flex_none().gap(6)
      .child(note(t, `将删除 ${plan.topics.length} 个 Topic、${plan.runs.length} 个运行、${plan.worktrees.length} 个 worktree`, t.foreground))
      .children(plan.topics.map((topic) => note(t, `${topic.title || topic.id}（${topic.id} · ${topic.repo}）`, t.foreground)))
      .children(plan.runs.map((run) => note(t, `运行：${purgeRunDir(run)}`)))
      .children(plan.worktrees.map((path) => note(t, `worktree：${path}`)))
      .children((plan.folders ?? []).map((path) => note(t, `运行的工作文件夹（整个删除）：${path}`)))
      .children((plan.spaces ?? []).map((space) => note(t, `关闭空间：${space.name}（${space.tabs.length} 个标签页）`)))
      .children((plan.tabs ?? []).map((tab) => note(t, `关闭标签页：${tab.where}`)))
      .when((plan.kept_windows ?? []).length > 0, (el) => el
        .child(note(t, `保留的空间和标签页（${plan.kept_windows.length} 个）`, t.foreground))
        .children(plan.kept_windows.map((item) => note(t, `${item.where}：${item.reason}`, t.ansi3))))
      .child(note(t, `分支 ${plan.branches.length} 个`, t.foreground))
      .when(unmerged.length > 0, (el) => el.child(v_flex().id(`purge-unmerged-${index}`).flex_none().p(8).gap(5).rounded(6)
        .border_1().border_color(t.ansi1).bg(tint(t.ansi1, "14"))
        .child(note(t, `未合入主分支（${unmerged.length} 个）`, t.ansi1).font_semibold())
        .children(unmerged.map((branch) => note(t, `${branch.branch} · ${branch.repo}`, t.ansi1)))))
      .children(plan.branches.filter((branch) => branch.merged).map((branch) => note(t, `已合入：${branch.branch} · ${branch.repo}`)))
      .child(note(t, `将删除 session：子 agent ${plan.sessions.delete.filter((s) => s.role === "helper").length} 个、主 agent ${plan.sessions.delete.filter((s) => s.role === "main").length} 个`, t.foreground))
      .children(plan.sessions.delete.map((s) => note(t, `${s.role === "helper" ? "子" : "主"} agent · ${agentLabel(s.agent)} · ${s.id}`)))
      .child(note(t, `保留的主 agent session（${plan.sessions.keep.length} 个）`, t.foreground))
      .children(plan.sessions.keep.map((s) => note(t, `${agentLabel(s.agent)} · ${s.id}：${s.reason}`, t.ansi3)));
  }

  renderTidyRuns(t, runs) {
    const count = runs.reduce((n, run) => n + run.tidy.length, 0);
    const kept = runs.reduce((n, run) => n + run.keep.length, 0);
    return v_flex().flex_none().gap(6)
      .child(note(t, `将整理 ${count} 个子 agent，保留 ${kept} 个`, t.foreground))
      .children(runs.filter((run) => run.tidy.length || run.keep.length).map((run) => v_flex().flex_none().gap(4)
        .child(note(t, run.run, t.foreground))
        .children(run.tidy.map((c) => note(t, `整理 ${c.call} · ${c.title || c.name}`
          + [c.worktree, c.branch].filter(Boolean).map((value) => ` · ${value}`).join(""))))
        .children(run.keep.map((c) => note(t, `保留 ${c.call} · ${c.title || c.name}（${c.text}）`, t.ansi3)))))
      .when(runs.some((run) => run.unmerged.length), (el) => el.child(note(t, "确认后会请主 agent 验收未合并的改动。", t.ansi3)));
  }

  renderPurge(t, p, close) {
    const kinds = p.request?.scope.kind ?? ["archived"];
    const archived = kinds.includes("archived"), tidy = kinds.includes("tidy");
    const action = tidy ? (archived ? "清理" : "整理") : "删除";
    const cancel = (_e, cx) => this.cancelPurge(cx, p, close);
    const previews = this.purgeEntries.map((entry, index) => {
      const plan = entry.plan, group = entry.group;
      if (entry.result) return note(t, `${group.on ?? "本机"}：${entry.result.failures.length ? "部分删除失败" : "已删除"}`, entry.result.failures.length ? t.ansi1 : t.ansi2);
      if (!plan) return null;
      return v_flex().id(`purge-preview-${index}`).flex_none().gap(6)
        .child(note(t, `${group.on ?? "本机"} · ${plan.repos.join("、")}`, t.foreground))
        .when(Boolean(plan.tidyRuns), (el) => el.child(this.renderTidyRuns(t, plan.tidyRuns)))
        .when(archived, (el) => el.child(this.renderArchivedPreview(t, plan, index)))
        .when(plan.blocked.length > 0, (el) => el.child(v_flex().flex_none().gap(4)
          .child(note(t, `无法${action}`, t.ansi1).font_semibold()).children(plan.blocked.map((reason) => note(t, reason, t.ansi1)))));
    });
    const canRun = !this.sending && !this.purgeLoading && !this.failed && !this.purgeResult && this.purgeEntries.length > 0
      && this.purgeEntries.every((entry) => entry.result || (entry.plan && !entry.plan.blocked.length));
    return dialogFrame(t, "purge", p.title ?? `删除 ${p.topic?.title ?? p.run?.id ?? "已归档内容"}？`, [
      p.request && note(t, `申请理由：${p.request.why || "未填写理由"}`, t.foreground),
      this.purgeNotice && note(t, this.purgeNotice, t.ansi3).font_semibold(),
      this.purgeLoading && note(t, `正在读取${action}预览…`),
      this.purgeResult
        ? v_flex().id("purge-result").flex_1().min_h(0).gap(6).overflow_y_scrollbar()
          .child(note(t, this.purgeResult.text.split("；")[0], t.foreground))
          .when(this.purgeResult.skipped.length > 0, (el) => el.child(note(t, `已跳过 ${this.purgeResult.skipped.length} 项（已不存在或不归这次删除，不影响结果）`, t.ansi3))
            .children(this.purgeResult.skipped.map((line) => note(t, line))))
          .child(note(t, `失败 ${this.purgeResult.failures.length} 项`, this.purgeResult.failures.length ? t.ansi1 : t.foreground))
          .children(this.purgeResult.failures.map((failure) => note(t, failure, t.ansi1)))
        : v_flex().id("purge-previews").flex_1().min_h(0).overflow_y_scrollbar().gap(14).children(previews.filter(Boolean)),
      !this.purgeResult && tidy && note(t, "整理会关闭子 agent 终端，删除专用 worktree、分支、快照引用和临时文件，保留回报和 session。"),
      !this.purgeResult && archived && note(t, "将删除运行记录、临时文件、缓存、快照、worktree、分支及列出的 session，删除后无法恢复。", t.ansi1),
      this.failed && note(t, this.failed, t.ansi1),
    ], [
      dialogButton("cancel", this.purgeResult ? "关闭" : "取消", t, cancel, "secondary", !this.sending),
      !this.purgeResult && !this.sending && !this.purgeLoading && dialogButton("purge-refresh", "重新预览", t, (_e, cx) => this.refreshPurge(cx, p)),
      !this.purgeResult && !p.request && !p.background && dialogButton("go-bg", `后台${action}`, t,
        (_e, cx) => this.runPurge(cx, p, { background: true, close }), "secondary", canRun),
      !this.purgeResult && dialogButton("go", this.sending ? `正在${action}…` : p.background ? `后台${action}` : `确认${action}`, t,
        (_e, cx) => this.runPurge(cx, p, { background: Boolean(p.background), close }), "danger", canRun),
    ], cancel);
  }

  // The run's Pause / Resume / Stop, icons only, at the end of its head. Each opens a "control"
  // dialog to confirm; hd_dispatch.py does the work.
  controlButtons(t, r, topic = null, task = null) {
    // A bound, unfinished Task of an editable Topic can also be abandoned: the stop dialog offers it as its
    // second choice, and when its run can no longer be stopped (gone, stopped, handed off) the square opens
    // the abandon dialog on its own.
    const abandonable = Boolean(task) && Boolean(task.runDir) && taskGroup(task, topic) !== "done"
      && !topic?.archived && !topic?.deleting;
    const abandon = abandonable ? () => ({ topic: this.topicProps(topic), repo: this.topicRepo(topic), hd: this.topicHD(topic),
      task: { id: task.id, title: task.title } }) : null;
    const square = (id, tip, fn) => h_flex().id(id).size(22).flex_none().justify_center().items_center().rounded(6).bg(t.ansi1)
      .cursor_pointer().hover((s) => s.opacity(0.82)).tooltip(tip)
      .on_mouse_down("left", stop).on_click(fn).child(icon("square", 13, t.background));
    if (!r) return abandon ? [square(`abandon-${taskKey(topic, task.id)}`, "放弃 Task", (_e, cx) => { cx?.stop_propagation(); this.openForm("abandon", topic, { task: { id: task.id, title: task.title } }); })] : [];
    const confirm = (op) => (_e, cx) => {
      cx.stop_propagation();
      const working = r.calls.filter((c) => c.state === "live" && c.status === "working").map((c) => c.name);
      const held = r.calls.filter((c) => c.held && c.state === "live").map((c) => c.name);
      const settled = r.calls.filter((c) => c.state === "live" && c.status !== "working" && !c.held).map((c) => c.name);
      const parentLive = Boolean(r.parent) && (terminals() ?? []).some((x) => x.address === r.parent && x.state === "live");
      openOverlay({ mod: "cc-dispatch", kind: "dialog", width: op === "stop" && abandon ? 560 : 480, height: op === "stop" ? (abandon ? 500 : 330) : 280,
        props: { role: "control", op, on: this.ctx?.on ?? null, repo: topicRepo(runScope(r)),
          run: { dir: r.dir, repo: topicRepo(runScope(r)), hd: r.hd, id: r.id }, working, held, settled, parentLive,
          abandon: op === "stop" && abandon ? abandon() : null } });
    };
    // Solid chips, the icon in the panel's background color: a filled pause on `foreground`, a filled
    // play on `accent`, a hollow square on `ansi1`.
    const look = { pause: ["pause-dot", "暂停运行", t.foreground], resume: ["play-fill", "继续运行", t.accent], stop: ["square", abandon ? "终止或放弃" : "终止运行", t.ansi1] };
    const ops = controlOps(r, Boolean(this.states[r.dir]?.finished)).filter((op) => !(topic?.pausedAt && op === "resume") && !topic?.archived && !topic?.deleting);
    if (abandon && !ops.includes("stop")) return [h_flex().flex_none().gap(6).items_center()
      .children(ops.map((op) => this.controlChip(t, r, op, look, confirm)))
      .child(square(`abandon-${taskKey(topic, task.id)}`, "放弃 Task", (_e, cx) => { cx?.stop_propagation(); this.openForm("abandon", topic, { task: { id: task.id, title: task.title } }); }))];
    if (!ops.length) return [];
    return [h_flex().flex_none().gap(6).items_center().children(ops.map((op) => this.controlChip(t, r, op, look, confirm)))];
  }

  controlChip(t, r, op, look, confirm) {
    const [name, tip, color] = look[op];
    return h_flex().id(`${op}-${r.dir}`).size(22).flex_none().justify_center().items_center().rounded(6).bg(color)
      .cursor_pointer().hover((s) => s.opacity(0.82)).tooltip(tip)
      .on_mouse_down("left", stop).on_click(confirm(op)).child(icon(name, op === "stop" ? 13 : 11, t.background));
  }

  // Nothing runs, waits or is unanswered: the Topic can be archived, and so deleted.
  topicStable(topic) {
    return !topic.pausedAt && !topic.deleting && topic.tasks.every((task) => !task.runDir || taskGroup(task, topic) === "done")
      && topic.tasks.every((task) => task.abandonedAt != null || !task.run || !this.itemsOf(task.run).some((x) => !x.answer));
  }

  archiveButton(t, topic) {
    const op = topic.archived ? "unarchive" : this.topicStable(topic) ? "archive" : null;
    if (!op) return [];
    const tip = op === "archive" ? "归档：从面板上隐藏（文件保留）" : "取消归档：放回列表";
    return [h_flex().id(`${op}-${topicKey(topic)}`).size(22).flex_none().justify_center().items_center().rounded(6)
      .cursor_pointer().hover((s) => s.bg(t.hover)).tooltip(tip).on_mouse_down("left", stop)
      .on_click((_e, cx) => {
        cx.stop_propagation();
        this.command(cx, topic, op);
      })
      .child(icon(op, 13, t.muted)),
    ...(op === "unarchive" ? [this.deleteButton(t, topic)] : [])];
  }

  // Archived Topics and historical runs share the purge preview and confirmation.
  deleteButton(t, topic) {
    return h_flex().id(`delete-${topicKey(topic)}`).size(22).flex_none().justify_center().items_center().rounded(6)
      .cursor_pointer().hover((s) => s.bg(t.hover)).tooltip("删除 Topic、运行、代码与相关 session").on_mouse_down("left", stop)
      .on_click((_e, cx) => {
        cx.stop_propagation();
        this.openTopicControl(topic, "delete");
      })
      .child(icon("trash", 13, t.ansi1));
  }

  // Retire a run left handing off that no main agent will adopt: a "control" dialog with op retire.
  confirmRetire(r) {
    return (_e, cx) => {
      cx.stop_propagation();
      const open = r.calls.filter((c) => c.state === "live").map((c) => c.name);
      const working = r.calls.filter((c) => c.state === "live" && c.status === "working").map((c) => c.name);
      openOverlay({ mod: "cc-dispatch", kind: "dialog", width: 500, height: 330,
        props: { role: "control", op: "retire", on: this.ctx?.on ?? null, repo: topicRepo(runScope(r)),
          run: { dir: r.dir, repo: topicRepo(runScope(r)), hd: r.hd, id: r.id }, open, working } });
    };
  }

  // Under the head (folded or not): the run's paused / stopping / stopped / handing-off line.
  renderControl(t, r) {
    const banner = controlBanner(r);
    if (!banner) return null;
    const on = this.ctx?.on ?? null, state = r.control?.state;
    const color = state === "paused" ? t.ansi3 : state === "stopping" ? t.ansi1 : state === "handoff" ? t.accent : t.muted;
    const mark = state === "stopping" ? icon("ring", 11, color).spin(900)
      : icon(state === "paused" ? "pause" : state === "handoff" ? "handover" : "square", 11, color);
    return h_flex().flex_none().min_h(34).px(12).py(5).gap(8).items_center().border_t(1).border_color(t.border)
      .bg(state === "paused" ? t.background : t.surface)
      .child(mark)
      .child(div().flex_1().min_w(0).truncate().tooltip(String(banner)).text_size(S().label).text_color(color).child(banner))
      .when(state === "stopped", (el) => el.child(action(`stopmd-${r.dir}`, "总结", "file", t,
        (_e, cx) => this.showText(cx, `${r.id} · 终止总结`, () => loadStopReport(io(on), r), "还没有 stop.md。"))))
      .when(state === "handoff", (el) => el
        .child(action(`handoffmd-${r.dir}`, "交接包", "file", t,
          (_e, cx) => this.showText(cx, `${r.id} · 交接包`, () => loadHandoff(io(on), r), "还没有 handoff.md。")))
        .child(action(`copyprompt-${r.dir}`, this.copied === r.dir ? "已复制" : "复制提示", "task", t, (_e, cx) => {
          cx.spawn(async (cx) => {
            const text = await loadHandoffPrompt(io(on), r);
            if (!text) return;
            cx.write_to_clipboard(text);
            this.copied = r.dir; cx.notify();
            cx.timer.after(2000, (cx) => { if (this.copied === r.dir) { this.copied = null; cx.notify(); } });
          });
        }, { color: t.accent }))
        .child(action(`retire-${r.dir}`, "收尾", "archive", t, this.confirmRetire(r), { color: t.muted })));
  }

  // A run whose main agent is gone uses the same release batch as a Task's takeover dialog.
  renderTakeover(t, r) {
    const stats = this.stats.runs[r.dir];
    if (!needsTakeover(r, terminals(), stats?.status, Boolean(this.stats.finished?.[r.dir]))) return null;
    const key = `takeover|${r.dir}`;
    return h_flex().flex_none().min_h(34).px(12).py(5).gap(8).items_center().border_t(1).border_color(t.border).bg(t.surface)
      .child(icon("handover", 11, t.accent))
      .child(div().flex_1().min_w(0).truncate().tooltip(String(takeoverBanner(r))).text_size(S().label).text_color(t.accent).child(takeoverBanner(r)))
      .child(action(`takeover-${r.dir}`, this.takeoverPending?.has(r.dir) ? "正在准备…" : this.copied === key ? "已复制" : "复制接手提示", "task", t, (_e, cx) => {
        this.takeoverPending ??= new Set();
        if (this.takeoverPending.has(r.dir)) return;
        this.takeoverPending.add(r.dir); cx.notify();
        const p = { run: r, on: this.ctx?.on ?? null, repo: topicRepo(runScope(r)) };
        cx.spawn(async (cx) => {
          try {
            const prompt = await this.releasePrompt(p, ["--run", r.dir]);
            cx.write_to_clipboard(prompt);
            this.copied = key;
            cx.timer.after(2000, (cx) => { if (this.copied === key) { this.copied = null; cx.notify(); } });
          } catch (e) { notify({ title: "交接失败", body: String(e?.message ?? e), level: "error" }); }
          finally { this.takeoverPending.delete(r.dir); cx.notify(); }
        });
      }, { color: t.accent }));
  }

  // The run's open items (model.js pendingItems), under its head whether folded or not: what the main agent
  // waits on you for. One row each (decision or question, its options with the recommended one starred, the
  // card it is about); a row opens the "decide" dialog. Answered ones stay, muted, until the main agent closes them.
  itemsOf(r) {
    return this.runItems?.get(r) ?? pendingItems(r, this.stats.runs[r.dir]?.cards ?? {}, this.stats.pending?.[r.dir] ?? {});
  }

  // The run's main agent, if its terminal runs an agent now: who an answer is sent to.
  /** A run without helpers is worked on only while its main agent is busy and holds no other unfinished run. */
  bgRunning(r) {
    return Boolean(r) && (this.assigned?.[r.dir] ?? []).some((x) => x.status === "running" && x.kind !== "wait") && Boolean(this.mainAgentOf(r));
  }

  mainWorksOn(r) {
    const main = r ? this.mainAgentOf(r) : null;
    const state = typeof main?.status === "string" ? main.status : main?.status?.state;
    if (state !== "working") return false;
    const held = this.runs.filter((x) => (x.control?.owner || x.owner || x.parent) === main.address
      && !x.control?.retired && x.control?.state !== "stopped" && !this.states[x.dir]?.finished && !x.archived);
    return held.length === 1 && held[0].dir === r.dir;
  }

  mainAgentOf(r) {
    const term = r.control?.owner || r.owner || r.parent;
    return term ? (agents() ?? []).find((a) => a.address === term) ?? null : null;
  }

  openDecide(r, x) {
    const to = this.mainAgentOf(r), call = x.card ? r.calls.find((c) => c.call === x.card) : null;
    openOverlay({ mod: "cc-dispatch", kind: "dialog", width: 640, height: 600,
      props: { role: "decide", on: this.ctx?.on ?? null, run: { dir: r.dir, id: r.id }, item: x,
        to: to ? { address: to.address, name: to.program?.name ?? to.address } : null,
        reportPath: call?.reportPath ?? null, reportBackup: call?.agentDir ? `${call.agentDir}/report-r${call.round}.json` : null } });
  }

  approvalApplicant(topic, item) {
    const from = item.from;
    if (from.topic == null) return `来自终端 ${from.terminal}（${agentLabel(from.agent) || "agent"}）`;
    const peer = sourcePeer(this.topics, topic, from.topic);
    return `${peer?.title ?? `${from.topic}（已删除）`} · ${agentLabel(from.agent) || (from.terminal ? "agent" : "用户")}`;
  }

  openApproval(topic, item) {
    openOverlay({ mod: "cc-dispatch", kind: "dialog", width: 680, height: 680,
      props: { role: "approval", topic: this.topicProps(topic), item, applicant: this.approvalApplicant(topic, item),
        repo: this.topicRepo(topic), hd: this.topicHD(topic), on: this.ctx?.on ?? null } });
  }

  renderApprovalRow(t, topic, item) {
    const done = item.state !== "open", failed = item.state === "failed", z = S();
    const applicant = this.approvalApplicant(topic, item);
    return v_flex().id(`approval-${topicKey(topic)}|${item.id}`).flex_none().pl(28).pr(10).py(5).gap(2)
      .cursor_pointer().hover((s) => s.bg(t.hover)).on_mouse_down("left", stop).on_click(() => this.openApproval(topic, item))
      .child(h_flex().gap(7).items_center()
        .child(icon(failed ? "close" : done ? "check" : "decide", 11, failed ? t.ansi1 : done ? t.muted : t.ansi3))
        .child(div().flex_1().min_w(0).truncate().tooltip(item.summary).text_size(z.small).text_color(done ? t.muted : t.foreground).child(item.summary))
        .child(div().flex_none().text_size(z.label).text_color(t.muted).child(ago(item.createdAt))))
      .child(div().pl(18).truncate().tooltip(applicant).text_size(z.label).text_color(t.accent).child(`申请方：${applicant}`))
      .child(div().pl(18).truncate().tooltip(item.reason).text_size(z.label).text_color(t.muted).child(`理由：${item.reason}`))
      .when(done, (el) => el.child(div().pl(18).text_size(z.label).text_color(failed ? t.ansi1 : t.muted)
        .child(`${APPROVAL_WORDS[item.state]}${item.result?.failure ? ` · ${item.result.failure}` : ""}${item.note ? ` · ${item.note}` : ""}`)));
  }

  renderAsks(t, topic) {
    const items = topic.tasks.flatMap((task) => task.run ? this.itemsOf(task.run).map((x) => ({ task, r: task.run, x })) : []);
    const approvals = topic.approvals ?? { open: [], history: [], readFailed: false };
    if (!items.length && !approvals.open.length && !approvals.history.length && !approvals.readFailed) return null;
    const open = items.filter(({ x }) => !x.answer).length + approvals.open.length, z = S();
    const title = open || approvals.readFailed ? "需要你处理" : items.length ? "已回答 · 等主 agent 处理" : "修改申请";
    const key = `asks|${topicKey(topic)}`, folded = this.groupFold.get(key) ?? false;
    const box = v_flex().flex_none().border_t(1).border_color(t.border).bg(t.background)
      .child(h_flex().id(`asks-${topicKey(topic)}`).h(28).flex_none().pl(12).pr(10).gap(7).items_center().cursor_pointer().hover((s) => s.bg(t.hover))
        .on_click((_e, cx) => { this.groupFold.set(key, !folded); cx.notify(); })
        .child(icon(folded ? "chevron-right" : "chevron-down", 10, t.muted))
        .child(icon("decide", 11, open ? t.ansi3 : t.muted))
        .child(div().flex_1().min_w(0).truncate().tooltip(title).text_size(z.label).font_semibold().text_color(open || approvals.readFailed ? t.ansi3 : t.muted)
          .child(title))
        .child(h_flex().h(16).px(6).flex_none().items_center().rounded(8).bg(open ? t.ansi3 : t.selected)
          .text_size(z.label).text_color(open ? t.background : t.foreground)
          .child(approvals.readFailed ? "!" : String(open || items.length || approvals.history.length))));
    if (folded) return box;
    if (approvals.readFailed) box.child(note(t, "修改申请读取失败，请检查 approvals.json 后刷新；待处理数量暂不可用。", t.ansi1).pl(28).pr(10).py(6));
    box.children(approvals.open.map((item) => this.renderApprovalRow(t, topic, item)));
    box.children(items.map(({ task, r, x }) => {
      const done = Boolean(x.answer), color = done ? t.muted : t.foreground;
      return v_flex().id(`item-${r.dir}|${x.id}`).flex_none().pl(28).pr(10).py(5).gap(2).cursor_pointer().hover((s) => s.bg(t.hover))
        .on_mouse_down("left", stop).on_click(() => this.openDecide(r, x))
        .child(h_flex().gap(7).items_center()
          .child(done ? icon("check", 11, t.done) : icon(x.kind === "decision" ? "decide" : "question", 11, x.kind === "decision" ? t.ansi3 : t.accent))
          .child(div().flex_1().min_w(0).truncate().tooltip(String(x.title)).text_size(z.small).text_color(color).child(x.title))
          .when(Boolean(x.card), (el) => el.child(h_flex().h(15).px(4).flex_none().items_center().rounded(3).bg(t.selected)
            .font_family(mono()).text_size(z.label - 1.5).text_color(t.muted).child(x.card)))
          .when(Boolean(x.asked), (el) => el.child(div().flex_none().text_size(z.label).text_color(t.muted).child(ago(x.asked)))))
        .child(div().pl(18).truncate().tooltip(String(`Task ${task.id} · ${task.title}`)).text_size(z.label).text_color(t.accent).child(`Task ${task.id} · ${task.title}`))
        .child(div().pl(18).truncate().tooltip(String(itemLine(x))).text_size(z.label).text_color(t.muted).child(itemLine(x)));
    }));
    if (approvals.history.length) {
      const key = `approval-history|${topicKey(topic)}`, folded = this.groupFold.get(key) ?? true;
      box.child(h_flex().id(`approval-history-${topicKey(topic)}`).h(28).flex_none().pl(28).pr(10).gap(7).items_center()
        .cursor_pointer().hover((s) => s.bg(t.hover))
        .on_mouse_down("left", stop).on_click((_e, cx) => { this.groupFold.set(key, !folded); cx.notify(); })
        .child(icon(folded ? "chevron-right" : "chevron-down", 10, t.muted))
        .child(note(t, `已处理的修改申请 · 最近 ${Math.min(5, approvals.history.length)} 条`)));
      if (!folded) box.children(approvals.history.slice(0, 5).map((item) => this.renderApprovalRow(t, topic, item)));
    }
    return box;
  }

  /** A Task's background tasks (its main agent's shell commands, monitors and agents), beside its helpers. */
  renderBg(t, key, bg, inset) {
    const z = S(), on = this.ctx?.on ?? null;
    const kindIcon = { shell: "terminal", monitor: "eye", agent: "bot" };
    const kindTag = { shell: "shell cmd", monitor: "monitor", agent: "agent" };
    // Ended rows read like finished cards: a mark after the title and the time on the right, one line each.
    const marks = { completed: "done", failed: "failed", killed: "stopped", stopped: "stopped", lost: "lost" };
    const row = (task) => {
      const running = task.status === "running", age = fmtDur((task.ended || Date.now()) - (task.started || Date.now()));
      const id = `bg-${key}|${task.session}|${task.id}`;
      // A running task stands out from the ended ones with a light wash of the working color.
      return h_flex().id(id).flex_none().h(30).pl(inset).pr(10).gap(7).items_center().bg(running ? tint(t.working, "2e") : t.surface)
        .cursor_pointer().hover((s) => s.bg(t.hover))
        .on_click(() => openOverlay({ mod: "cc-dispatch", kind: "dialog", width: 860, height: 640,
          props: { role: "bgtask", title: task.title, output: task.output ?? null, log: task.output ? null : task.log ?? null, on,
            task: { started: task.started, ended: task.ended, command: task.command, status: task.status, kind: task.kind, summary: bgSummary(task) } } }))
        .when(running, (el) => el.child(h_flex().w(10).flex_none().justify_center().child(icon("ring", 10, t.working).spin(1400))))
        .child(icon(kindIcon[task.kind] ?? "terminal", 12, t.muted))
        .child(div().min_w(0).flex_shrink(1).truncate().tooltip(String(task.title)).text_size(z.body).text_color(running ? t.foreground : t.muted).child(task.title))
        .child(h_flex().h(15).px(4).flex_none().items_center().rounded(3).bg(t.selected).text_size(z.label - 1.5).text_color(t.muted)
          .child(kindTag[task.kind] ?? task.kind ?? "shell cmd"))
        .when(!running, (el) => el.child(statusMark(t, `${id}-mark`, marks[task.status] ?? "lost")))
        .child(div().flex_1())
        .child(div().flex_none().text_size(z.label).text_color(running ? t.working : t.muted).child(running ? `运行 ${age}` : age));
    };
    // Its own framed area under the Task's title, apart from the helper rows.
    const box = v_flex().id(`bg-${key}`).flex_none().ml(inset - 8).mr(10).my(4).rounded(6).border_1().border_color(t.border).overflow_hidden();
    inset = 8;
    box.children(bg.running.map(row));
    box.children(bg.ended.map(row));
    // Newest ended first; "n earlier" shows BG_MORE more each click, "show fewer" folds back to the first few.
    const link = (id, text, fn) => div().id(id).flex_none().text_size(z.label).text_color(t.muted).cursor_pointer()
      .hover((s) => s.text_color(t.foreground)).on_click((_e, cx) => { fn(); cx.notify(); }).child(text);
    if (bg.hidden || bg.more) box.child(h_flex().pl(inset).pr(10).py(4).gap(12).items_center()
      .when(bg.hidden > 0, (el) => el.child(link(`bg-more-${key}`, `更早的后台任务 ${bg.hidden} 个 · 再显示 ${Math.min(BG_MORE, bg.hidden)} 个`,
        () => this.bgMore.set(key, bg.more + BG_MORE))))
      .when(bg.more > 0, (el) => el.child(link(`bg-less-${key}`, "收起", () => this.bgMore.delete(key)))));
    return box;
  }

  // What a run has spent so far, under its head: time, commands, patched files, tokens split into
  // cached / new input / output, and for dev runs how many cards are merged.
  renderStats(t, topic, s) {
    const z = S();
    const cell = (value, label) => h_flex().flex_1().min_w(0).px(6).py(3).gap(4).items_center().justify_between().rounded(5)
      .bg(t.background).border_1().border_color(tint(t.border, "99"))
      .tooltip(`${label} ${value}`)
      .child(div().min_w(0).truncate().text_size(z.label).text_color(t.muted).child(label))
      .child(div().flex_none().font_family(mono()).text_size(z.small).font_semibold().text_color(t.foreground).child(value));
    const bar = (parts, total) => h_flex().h(4).w_full().rounded_full().overflow_hidden().bg(t.selected)
      .children(parts.filter(([n]) => n > 0).map(([n, color]) => div().h_full().w(`${Math.min(100, (n / Math.max(1, total)) * 100).toFixed(2)}%`).bg(color)));
    const key = (color, label) => h_flex().gap(4).items_center().child(div().size(6).rounded_full().bg(color)).child(label);
    const line = (label, value) => h_flex().items_center().gap(6)
      .child(div().text_size(z.label).text_color(t.muted).child(label)).child(div().flex_1())
      .child(div().font_family(mono()).text_size(z.small).font_semibold().text_color(t.foreground).child(value));

    const cells = [
      s.elapsed != null && cell(fmtDur(s.elapsed), this.topicActive(topic) ? "已用时" : "用时"),
      s.known && cell(String(s.commands), "命令"),
      s.known && cell(String(s.files), "改动文件"),
    ].filter(Boolean);
    const doneCount = topic.tasks.filter((task) => taskGroup(task, topic) === "done").length;
    const header = h_flex().h(22).px(8).gap(5).flex_none().items_center()
      .bg(tint(t.accent, "10")).border_b(1).border_color(t.border)
      .child(icon("gauge", 11, t.accent))
      .child(div().text_size(z.label).font_semibold().text_color(t.muted).child("统计概览"))
      .child(div().flex_1())
      .when(topic.tasks.length > 0, (el) => el.child(pill(t, `${doneCount}/${topic.tasks.length} Tasks`, t.muted)));
    const inner = v_flex().flex_none().px(8).pt(6).pb(7).gap(6);
    if (cells.length) inner.child(h_flex().gap(5).children(cells));
    if (topic.tasks.length) {
      // One row per Task, newest first (active/queued on top, earlier finished Tasks folded like background tasks):
      // its status, title, then one progress bar per Task. Merged counts leave parked cards out (they show in the key).
      const colors = CARD_COLORS(t), done = doneCount, tKey = topicKey(topic);
      const v = s.cards ? cardView(s.cards, topic.runs.flatMap((r) => r.calls.map((c) => `${r.dir}#${c.call}`))) : null;
      const tl = statsTimelineView(topic, this.timelineMore?.get(tKey) ?? 0);
      const order = tl.tasks;
      const when = (ms) => { const d = new Date(ms), p2 = (n) => String(n).padStart(2, "0"); return `${p2(d.getMonth() + 1)}-${p2(d.getDate())} ${p2(d.getHours())}:${p2(d.getMinutes())}`; };
      const rows = order.map((task, i) => {
        const run = task.runDir ? runCards(topic.runs.find((r) => r.dir === task.runDir), this.stats.runs[task.runDir]) : null, status = run?.status ?? {};
        const ids = Object.keys(status).sort((a, b) => a.localeCompare(b, undefined, { numeric: true }));
        const own = ids.length ? cardView(run) : null, stage = this.taskStage(topic, task);
        // A timeline node: the status mark on a line that runs down to the earlier Task (faint from/towards drafts), then
        // the title and its cards, and under it when it started, its kind, how long it took and what it follows on from.
        const draft = taskGroup(task, topic) === "queued", next = order[i + 1], source = taskSource(task, topic);
        const took = task.startedAt ? fmtDur((task.abandonedAt ?? task.finishedAt ?? Date.now()) - task.startedAt) : null;
        const meta = [draft ? (task.request ? "已排队" : "草稿") : task.startedAt ? when(task.startedAt) : null, task.kind,
          draft ? null : took, source ? `接 ${source.kind}` : null, task.workRepo ? `仓库 ${baseName(task.workRepo)}` : null, task.artifacts.length ? `产出 ${task.artifacts.map(baseName).join("、")}` : null].filter(Boolean).join(" · ");
        return h_flex().id(`goto-${taskKey(topic, task.id)}`).px(3).pt(1).gap(5).items_stretch().rounded(4).cursor_pointer().hover((s) => s.bg(t.hover))
          .tooltip("跳到这个 Task").on_click((_e, cx) => this.jumpTo(topic, task, cx))
          .child(v_flex().w(14).flex_none().items_center()
            .child(h_flex().h(16).items_center().child(statusMark(t, `stat-${taskKey(topic, task.id)}`, stage === "working" ? "running" : stage) ?? div().size(8).rounded_full().border_1().border_color(t.muted)))
            .when(Boolean(next), (el) => el.child(div().w(1).flex_1().min_h(4).bg(t.border)
              .when(draft || taskGroup(next, topic) === "queued", (line) => line.opacity(0.5)))))
          .child(v_flex().flex_1().min_w(0).pb(3)
            .child(h_flex().h(16).gap(6).items_center()
              .child(div().min_w(0).flex_1().truncate().tooltip(String(task.title)).text_size(z.small).text_color(draft ? t.muted : t.foreground).child(task.title))
              .when(taskGroup(task, topic) === "you", (el) => el.child(pill(t, "等你", t.ansi3)))
              .when(ids.length > 0, (el) => el
                .child(div().w(76).flex_none().child(bar(cardCounts({ status }).map(([st, n]) => [n, colors[st] ?? t.muted]), ids.length)))
                .child(div().min_w(30).flex_none().whitespace_nowrap().font_family(mono()).text_size(z.label).text_color(t.muted).text_right().child(`${own.merged}/${own.goal}`))))
            .child(div().truncate().tooltip(meta).text_size(z.label).text_color(t.muted).child(meta)));
      });
      const moreLink = (id, text, fn) => div().id(id).flex_none().text_size(z.label).text_color(t.muted).cursor_pointer()
        .hover((s) => s.text_color(t.foreground)).on_click((_e, cx) => { fn(); cx.notify(); }).child(text);
      const counts = s.cards ? cardCounts(s.cards) : [];
      inner.child(v_flex().gap(0)
        .when(cells.length > 0, (el) => el.pt(5).border_t(1).border_color(tint(t.border, "99")))
        .child(h_flex().pb(3).gap(6).items_center().text_size(z.label).text_color(t.muted)
          .child("时间线").child(div().font_family(mono()).font_semibold().text_color(t.foreground).child(`${done}/${topic.tasks.length}`)))
        .children(rows)
        .when(tl.hidden > 0 || tl.more > 0, (el) => el.child(h_flex().pl(22).pt(2).pb(1).gap(12).items_center()
          .when(tl.hidden > 0, (el) => el.child(moreLink(`timeline-more-${tKey}`, `更早的 Task ${tl.hidden} 个 · 再显示 ${Math.min(TIMELINE_MORE, tl.hidden)} 个`,
            () => { (this.timelineMore ??= new Map()).set(tKey, tl.more + TIMELINE_MORE); })))
          .when(tl.more > 0, (el) => el.child(moreLink(`timeline-less-${tKey}`, "收起",
            () => this.timelineMore?.delete(tKey))))))
        // All cards of the Topic: one bar by status, then the key with counts.
        .when(counts.length > 0, (el) => el.child(h_flex().pt(3).gap(6).items_center()
          .child(div().flex_1().min_w(0).child(bar(counts.map(([st, n]) => [n, colors[st] ?? t.muted]), v.total)))
          .child(div().min_w(30).flex_none().whitespace_nowrap().font_family(mono()).text_size(z.label).text_color(t.muted).text_right().child(`${v.merged}/${v.goal}`))))
        .when(counts.length > 0, (el) => el.child(h_flex().pt(2).gap(8).overflow_hidden().text_size(z.label).text_color(t.muted)
          .children(counts.map(([st, n]) => key(colors[st] ?? t.muted, `${CARD_WORDS[st] ?? st} ${n}`).flex_none())))));
    }
    if (s.tokens) {
      const k = s.tokens;
      inner.child(v_flex().gap(3)
        .when(cells.length > 0 || topic.tasks.length > 0, (el) => el.pt(5).border_t(1).border_color(tint(t.border, "99")))
        .child(line("token", fmtTok(k.total)))
        .child(bar([[k.cached, t.ansi4], [k.fresh, t.ansi6], [k.output, t.ansi3]], k.total))
        .child(h_flex().flex_wrap().gap(8).text_size(z.label).text_color(t.muted)
          .child(key(t.ansi4, `缓存 ${fmtTok(k.cached)}`))
          .child(key(t.ansi6, `新输入 ${fmtTok(k.fresh)}`))
          .child(key(t.ansi3, `输出 ${fmtTok(k.output)}`))));
    }
    return v_flex().flex_none().mx(8).mt(6).mb(4).rounded(7).border_1().border_color(t.border)
      .bg(t.chrome).overflow_hidden().child(header).child(inner);
  }

  // `tagged`: show the status mark (rows inside a stage group leave it to the group's header).
  renderCall(t, c, tagged = true, inset = 28) {
    const open = this.open === c.key, spent = this.stats.calls[c.key];
    const raw = callStage(c, this.stats.runs[c.runDir]?.status?.[c.call]);
    // Once the run is finished, a helper that reported fine (e.g. the survey, which has no card) is simply done.
    const stage = this.states[c.runDir]?.finished && (raw === "ok" || raw === "ended") ? "done" : raw;
    // The helper herdr has in front now (focused, or peeked/shown in a pane), as the Agents list marks it.
    const f = focused(), here = Boolean(c.address) && c.state === "live" && (f?.terminal === c.address || f?.shown === c.address || f?.agent === c.address);
    const live = c.state === "live";
    const tag = (text, color) => h_flex().h(15).px(4).flex_none().items_center().rounded(3).bg(t.selected)
      .font_family(mono()).text_size(S().label - 1.5).text_color(color ?? t.muted).child(text);
    // One line: the terminal dot, the name (white while its terminal is open, grey once closed), small
    // tags for mode·effort ("wh") and round ("r2"), a failure or retry word, the status mark after all of them, and its tokens at the right.
    const row = h_flex().id(`call-${c.key}`).h(30).flex_none().pl(inset).pr(10).gap(7).items_center().cursor_pointer()
      .bg(open || here ? t.raised : t.background).hover((s) => s.bg(open || here ? t.raised : t.hover))
      .when(here, (el) => el.border_l(2).border_color(t.accent))
      .on_click((_e, cx) => { this.open = open ? null : c.key; cx.notify(); })
      .child(termDot(t, c))
      .children([this.renderExecutor(t, c.agent ?? "codex")].filter(Boolean))
      .child(div().min_w(0).flex_shrink(1).truncate().tooltip(String(callLabel(c))).text_size(S().body).text_color(live ? t.foreground : t.muted).child(callLabel(c)))
      .children(callTags(c).map((x) => tag(x)))
      .when(Boolean(agentTag(c)?.weak), (el) => el.child(tag("弱隔离", t.ansi3)))
      .when(Boolean(c.handingTo), (el) => el.child(tag(`→ ${c.handingTo}`, t.accent)))
      .when(Boolean(c.failure && c.failure !== "exited" && c.failure !== "blocked"), (el) => el.child(tag(failureWord(c.failure), t.ansi1)))
      .when(Boolean(c.retry), (el) => el.child(tag(c.retry.split(" ").pop(), t.ansi3)))
      .when(tagged, (el) => el.children([statusMark(t, `mark-${c.key}`, stage)].filter(Boolean)))
      .child(div().flex_1())
      .when(Boolean(spent?.tokens), (el) => el.child(div().flex_none().text_size(S().label).text_color(t.muted).child(fmtTok(spent.tokens.input + spent.tokens.output))));
    if (!open) return row;
    return v_flex().flex_none().bg(t.raised).child(row).child(this.renderActions(t, c, inset));
  }

  renderActions(t, c, inset = 28) {
    const on = this.ctx?.on ?? null, live = c.state === "live";
    const card = this.stats.runs[c.runDir]?.cards?.[c.call] ?? null;
    const asks = handoffAsks(c, card), to = asks.length && !asks.includes("decide") ? this.receiver(c) : null;
    // Two rows of separate outlined buttons, both ending in a 28px square column so their edges line up.
    // Row one: Result (its report and, for write and net helpers, the worktree's changes), Task (its
    // rounds: events and task files), View (live only; jumps to its terminal), then Clean up as an icon in the square. Row two,
    // when there is one: Ask (a message to its main agent) and Hand over…, on the same three columns as row one. Empty
    // cells keep the columns.
    const cell = (id, label, iconName, onClick, color = t.foreground) => h_flex().id(id).flex_1().min_w(0).h(28).px(6).gap(5)
      .justify_center().items_center().rounded(6).border_1().border_color(t.border)
      .text_size(S().small).text_color(color).cursor_pointer().hover((s) => s.bg(t.hover))
      .on_mouse_down("left", stop).on_click(onClick).child(icon(iconName, 12, color)).child(div().truncate().child(label));
    const gap = () => div().flex_1().min_w(0);
    const square = (id, tip, iconName, onClick, color) => h_flex().id(id).flex_none().size(28).justify_center().items_center()
      .rounded(6).border_1().border_color(t.border).cursor_pointer().hover((s) => s.bg(t.hover)).tooltip(tip)
      .on_mouse_down("left", stop).on_click(onClick).child(icon(iconName, 13, color));
    const grid = (cells, end) => h_flex().gap(6).children(cells.map((x) => x || gap())).child(end || div().flex_none().w(28));
    const writes = (c.mode === "write" || c.mode === "net") && c.dir;
    const view = grid([
      cell(`result-${c.key}`, "结果", "file", (_e, cx) => this.showResult(cx, c, on, writes)),
      cell(`task-${c.key}`, "任务", "task", (_e, cx) => this.showText(cx, `${c.call} · 任务和各轮`, async () => {
        const files = io(on);
        const [events, tasks] = [await loadEvents(files, c), await loadTasks(files, c)];
        const text = Object.entries(tasks).reverse().map(([k, x]) => `==> task-${k}.md <==\n${x ?? "（缺失）"}`).join("\n\n")
          + `\n\n==> events.jsonl <==\n${events ?? ""}`;
        return { text, markdown: roundsMarkdown(c, events, tasks), doc: taskDoc(c, events, tasks) };
      }, "没有任务文件。")),
      live && cell(`peek-${c.key}`, "查看", "eye", () => goTo(c.address, c.parent)),
    ], live && square(`kill-${c.key}`, "清理", "trash", () => openOverlay({
      mod: "cc-dispatch", kind: "dialog", width: 440, height: 220,
      props: { role: "call-cleanup", address: c.address, call: c.call, name: c.name, on, dir: c.runDir, hd: this.runs.find((r) => r.dir === c.runDir)?.hd ?? c.hd } }), t.ansi1));
    // Ask: a message to its main agent. A card parked for you offers your two answers instead.
    // Hand over: freeze it and start another agent (or a fresh session of the same one) on its task.
    const run = this.runs.find((r) => r.dir === c.runDir) ?? null;
    const ASK_LABEL = { accept: "请求验收" };
    const item = asks.includes("decide") && run ? this.itemsOf(run).find((x) => x.card === c.call) ?? null : null;
    const askCells = asks.includes("decide")
      ? (item ? [cell(`decide-${c.key}`, item.answer ? "已回答 · 修改…" : "决定…", "decide", () => this.openDecide(run, item), t.ansi3)] : [])
      : to ? asks.map((ask) => cell(`ask-${ask}-${c.key}`, ASK_LABEL[ask] ?? "询问", "send", () => openOverlay({
        mod: "cc-dispatch", kind: "dialog", width: 480, height: 300,
        props: { role: "handoff", address: to.address, name: to.program?.name ?? to.address, text: handoffText(c, ask) } }), t.accent)) : [];
    const parentLive = Boolean(c.parent && (terminals() ?? []).find((x) => x.address === c.parent && x.state === "live"));
    const handIt = canHandOver(c, run) && cell(`handover-${c.key}`, "移交…", "handover", () => openOverlay({
      mod: "cc-dispatch", kind: "dialog", width: 500, height: 360,
      props: { role: "handover", on, run: { dir: c.runDir, hd: run?.hd ?? c.hd, id: run?.id ?? baseName(c.runDir) },
        call: c.call, name: c.name, agent: c.agent, live, round: c.round, mode: c.mode, parentLive,
        log: `${c.agentDir}/handover.log` } }));
    const second = [...askCells, handIt].filter(Boolean).slice(0, 2);
    const terminal = second.length ? grid([...second, null, null].slice(0, 3)) : null;
    const spend = callSpend(this.stats.calls[c.key]);
    const who = c.lost ? "已中断：交出合格回报之前终端消失了。要等主 agent（或你）决定怎么处理。"
      : c.offline ? "等网络：网络恢复后会自己接着做，不占重试次数。"
      : c.handingTo ? `正在移交给 ${agentLabel(c.handingTo)}：它在写交接说明`
      : weakIsolation(c) ? `${agentLabel(c.agent)} · 弱隔离：没有沙箱，只靠任务文件里的规定让它待在自己的目录里` : null;
    // Its dev card, when it has one: what the main agent made of it, and why it is parked.
    const why = parkedWhy(card);
    const cardLine = card && (why || card.note || card.result || ["pending", "running"].includes(card.status))
      ? [`卡片${CARD_WORDS[card.status] ?? card.status}`,
         why === "user" ? "等你决定" : why === "superseded" ? `已被${card.by ? ` ${card.by} ` : ""}取代` : why === "dropped" ? "已放弃" : null,
         card.note || card.result].filter(Boolean).join(" · ") : null;
    return v_flex().pl(inset).pr(10).pt(2).pb(10).gap(6)
      .when(Boolean(spend), (el) => el.child(div().pb(2).text_size(S().label).text_color(t.muted).child(spend)))
      .when(Boolean(who), (el) => el.child(div().pb(2).text_size(S().label).text_color(c.lost ? t.ansi1 : c.handingTo ? t.accent : t.ansi3).child(who)))
      .when(Boolean(cardLine), (el) => el.child(div().pb(2).text_size(S().label).text_color(why === "user" ? t.ansi3 : t.muted).child(cardLine)))
      .child(view)
      .when(Boolean(terminal), (el) => el.child(terminal));
  }

  // load() gives the source text (or { text, markdown }), render() its markdown; the dialog shows
  // the markdown and can switch to the source.
  showText(cx, title, load, empty, render = (text) => text) {
    cx.spawn(async () => {
      let text, markdown, doc = null;
      try {
        const got = await load();
        text = (typeof got === "string" ? got : got?.text) || empty;
        markdown = got?.markdown ?? render(text);
        doc = got?.doc ?? null;
      } catch (e) {
        text = markdown = String(e?.message ?? e);
      }
      openOverlay({ mod: "cc-dispatch", kind: "dialog", width: doc ? 980 : 760, height: doc ? 680 : 600, props: { role: "text", title, text, markdown, doc } });
    });
  }

  showResult(cx, c, on, writes) {
    this.showText(cx, `${c.call} · 结果（第 ${c.round} 轮）`, async () => {
      const files = io(on);
      const { text, exists, path } = await loadReport(files, c);
      const older = await earlierReports(files, c);
      const diff = writes && !c.tidied ? await loadDiff(files, c) : null;
      const head = [
        `结论：${{ ok: "合格", bad: "不合格", missing: "缺失" }[c.report] ?? "还没检查（hd_dispatch.py collect 时检查）"}`,
        `文件：${c.reportPath}`,
        path && path !== c.reportPath ? `读的是运行目录里的副本：${path}` : null,
        `schema：${c.schema}`,
        older.length ? `之前各轮：${older.join(", ")}` : null,
      ].filter(Boolean).join("\n");
      return { text: `${head}\n\n${exists ? text : "（还没写回报）"}${diff != null ? `\n\n==> worktree <==\n${diff}` : ""}`,
        markdown: resultMarkdown(c, exists ? text : null, older, diff), doc: resultDoc(c, exists ? text : null, older, diff) };
    }, "");
  }

  renderFooter(t) {
    const topics = this.spaceSplit.mine.filter((topic) => !topic.archived);
    const live = topics.filter((topic) => this.topicActive(topic) && !topic.pausedAt).length;
    const calls = new Map(topics.flatMap((topic) => topic.runs.flatMap((r) => r.calls.map((c) => [c.key, c]))));
    const helpers = [...calls.values()].filter((c) => c.state === "live" && c.status === "working").length;
    const queued = topics.reduce((n, topic) => n + topic.runs.reduce((n, r) => n + (r.queued?.length ?? 0), 0), 0);
    const waiting = topics.reduce((n, topic) => n + (topic.approvals?.open.length ?? 0)
      + topic.runs.reduce((n, r) => n + this.itemsOf(r).filter((x) => !x.answer).length, 0), 0);
    const text = `${topics.length} 个 Topic · ${live} 个进行中 · ${helpers} 个 agent 在干活${queued ? ` · ${queued} 个排队` : ""} · ${waiting} 项等你${topics.some((topic) => topic.approvals?.readFailed) ? " · 修改申请读取失败，计数不完整" : ""}`;
    return h_flex().h(34).flex_none().px(14).items_center().bg(t.chrome).border_t(1).border_color(t.border)
      .text_size(S().label).text_color(t.muted)
      .child(div().flex_1().min_w(0).truncate().tooltip(text).child(text))
      .when(Boolean(this.statsError), (el) => el.child(div().flex_none().max_w(160).truncate().tooltip(String(this.statsError)).text_color(t.ansi3).child(this.statsError)));
  }

  // ---- Dialogs ----

  decideApproval(cx, p, decision, close) {
    const note = this.replying ? (this.noteBox?.value() ?? "").trim() : "";
    if (this.sending || this.approvalState || p.item.state !== "open" || (decision === "answer" && !note)) return;
    if (!this.requireSource(cx, p)) return;
    this.sending = true; this.failed = null; cx.notify();
    cx.spawn(async (cx) => {
      try {
        const res = await topicCmd(io(p.on ?? null), p.hd, ["topic", "approval-decide", "--repo", sourceRepo(p),
          "--topic", p.topic.id, "--id", p.item.id, `--decision=${decision}`, ...(note ? [`--note=${note}`] : [])]);
        const finalLinesFirst = res.out.split("\n").reverse().join("\n");
        const state = outputValue(finalLinesFirst, "STATE"), failure = outputValue(finalLinesFirst, "FAILURE");
        if (res.ok && state === "failed") {
          this.approvalState = state; this.decidedNote = note; approvalVersion++;
          const output = res.out.split("\n").filter((line) => !line.startsWith("STATE=")).join("\n").trim();
          this.approvalResult = { ok: false, failure, output };
          this.failed = `申请已批准，但执行失败${failure ? `（${failure}）` : ""}：${commandError(output)}`;
          return;
        }
        if (!res.ok) {
          if (failure === "APPROVAL_CLOSED") {
            this.approvalState = "closed"; approvalVersion++;
            throw new Error("这条修改申请已被处理，正在刷新 Topic。请关闭弹窗查看最新结果。");
          }
          const reason = {
            APPROVAL_INTERRUPTED: "上次处理被中断，请刷新查看记录。本次决定未执行。",
            TOPIC_ARCHIVED: "Topic 已归档，无法处理这条申请。",
            TOPIC_DELETING: "Topic 正在删除，无法处理这条申请。",
            TOPIC_STOPPING: "Topic 正在终止，请稍后重试。",
            TOPIC_MESSAGES_PENDING: "Topic 仍有待发送的关闭通知，请稍后重试。",
          }[failure];
          if (reason) {
            if (failure === "APPROVAL_INTERRUPTED") this.approvalState = "closed";
            approvalVersion++;
            throw new Error(reason);
          }
          throw new Error(`处理修改申请失败${failure ? `（${failure}）` : ""}：${commandError(res.out)}`);
        }
        approvalVersion++;
        if (!["approved", "rejected", "answered"].includes(state)) {
          throw new Error("未能确认修改申请的处理结果，正在刷新 Topic。请查看最新状态后重试。");
        }
        this.approvalState = state;
        close();
      } catch (e) { this.failed = String(e?.message ?? e); }
      finally { this.sending = false; cx.notify(); }
    });
  }

  renderApproval(t, p, close) {
    const item = p.item, z = S(), state = this.approvalState ?? item.state;
    const editable = state === "open", result = this.approvalResult ?? item.result, op = approvalOperation(item);
    const decidedNote = item.note ?? this.decidedNote;
    const section = (label, text) => v_flex().flex_none().min_w(0).gap(4)
      .child(note(t, label)).child(div().text_size(z.body).text_color(t.foreground).child(text));
    const body = v_flex().id("approval-body").flex_1().min_h(0).overflow_y_scrollbar().p(14).gap(14).rounded(8)
      .border_1().border_color(t.border).bg(t.background)
      .child(section("申请方", p.applicant))
      .when(item.from.topic != null, (el) => el.child(note(t, `Topic ${item.from.topic}${item.from.task ? ` · Task ${item.from.task}` : ""}${item.from.terminal ? ` · terminal ${item.from.terminal}` : ""}${item.from.run ? `\n运行：${item.from.run}` : ""}`)))
      .child(section("要做什么", item.summary)).child(section("申请理由", item.reason))
      .child(note(t, `${ago(item.createdAt)}提交 · ${APPROVAL_WORDS[state] ?? "已被处理"}`, state === "failed" ? t.ansi1 : t.muted))
      .child(v_flex().id("approval-operation").flex_none().min_w(0).p(12).gap(8).rounded(8).bg(t.raised)
        .child(section(`批准后将在「${p.topic.title}」执行`, op.title))
        .children(op.args.map((arg) => section(arg.label, arg.text)))
        .when(!op.args.length, (el) => el.child(note(t, "无额外参数。"))))
      .when(Boolean(decidedNote), (el) => el.child(section("处理附言", decidedNote)))
      .when(state === "closed" && Boolean(this.noteBox.value().trim()), (el) => el.child(section("未发送的附言", this.noteBox.value())))
      .when(Boolean(result), (el) => el.child(v_flex().id("approval-result").flex_none().min_w(0).gap(6)
        .child(note(t, result?.ok ? "执行成功" : `执行失败${result?.failure ? ` · ${result.failure}` : ""}`, result?.ok ? t.done : t.ansi1))
        .when(Boolean(result?.output), (node) => node.child(div().text_size(z.small).font_family(mono()).child(result.output)))))
      .when(editable && this.replying, (el) => el.child(v_flex().id("approval-reply").flex_none().min_w(0).gap(6)
        .child(note(t, "附言（其他回复必填，也会随批准或驳回发送）"))
        .child(Textarea.new(this.noteBox).h(90).w_full().px(10).py(8).rounded(8).border_1()
          .border_color(t.input).bg(t.background).text_size(z.body).text_color(t.foreground))));
    const ready = editable && !this.sending;
    return dialogFrame(t, "approval", "跨 Topic 修改申请", [
      body, this.failed && div().id("approval-error").flex_none().max_h(120).overflow_y_scrollbar()
        .text_size(z.small).text_color(t.ansi1).child(this.failed),
    ], [
      dialogButton("cancel", editable ? "取消" : "关闭", t, close),
      editable && dialogButton("approval-other", this.replying ? "收起附言" : "其他回复", t,
        (_e, cx) => { if (!this.sending) { this.replying = !this.replying; cx.notify(); } }, "secondary", ready),
      editable && this.replying && dialogButton("approval-answer", "发送回复", t,
        (_e, cx) => this.decideApproval(cx, p, "answer", close), "secondary", ready && Boolean(this.noteBox.value().trim())),
      editable && dialogButton("approval-reject", "驳回", t,
        (_e, cx) => this.decideApproval(cx, p, "reject", close), "secondary", ready),
      editable && dialogButton("approval-approve", this.sending ? "处理中…" : "批准并执行（推荐）", t,
        (_e, cx) => this.decideApproval(cx, p, "approve", close), "primary", ready),
    ], close);
  }

  // A structured doc: the outline (all, then each group and its parts), and what the chosen entry shows.
  renderDoc(t, p) {
    const z = S(), doc = p.doc;
    if (this.docFor !== p.title) { this.docFor = p.title; this.docSel = null; }
    const sel = this.docSel ?? null;
    const entry = (id, title, opts = {}) => {
      const on = (sel ?? null) === id, c = toneColor(t, opts.tone);
      return h_flex().id(`nav-${id ?? "all"}`).h(opts.group ? 26 : 22).flex_none().gap(6).items_center().rounded(5)
        .pl(opts.group ? 8 : 18 + 12 * Math.max(0, opts.depth ?? 0)).pr(6).cursor_pointer()
        .bg(on ? t.selected : t.background).hover((s) => s.bg(on ? t.selected : t.hover))
        .on_click((_e, cx) => { this.docSel = id; cx.notify(); })
        .when(Boolean(opts.group), (el) => el.child(tdot(c ?? t.border, 7)))
        .when(!opts.group && Boolean(c) && opts.tone !== "muted", (el) => el.child(tdot(c, 5)))
        .child(div().flex_1().min_w(0).truncate().tooltip(String(title)).text_size(opts.group ? z.small : z.label)
          .when(Boolean(opts.group), (el) => el.font_semibold())
          .text_color(on || opts.group ? t.foreground : t.muted).child(title))
        .when(Boolean(opts.badge), (el) => el.child(div().flex_none().max_w(90).truncate().tooltip(String(opts.badge)).text_size(z.label - 1).text_color(opts.tone === "accent" ? t.accent : t.muted).child(opts.badge)));
    };
    const nav = v_flex().id("doc-nav").w(230).flex_none().min_h(0).overflow_y_scrollbar().p(6).gap(1).rounded(8)
      .border_1().border_color(t.border).bg(t.background)
      .child(entry(null, "全部", { group: true, tone: "accent" }))
      .children(docEntries(doc).map((x) => x.depth < 0
        ? div().pt(6).child(entry(x.node.id, x.node.title, { group: true, tone: x.node.tone, badge: x.node.badge }))
        : entry(x.node.id, x.node.title, { depth: x.depth, tone: x.node.tone, badge: x.node.badge })));
    const head = (n, level, depth = 0) => {
      const c = toneColor(t, n.tone);
      return level === 0
        ? h_flex().gap(8).items_center().pb(6).border_b(1).border_color(t.border)
          .child(div().w(4).h(16).flex_none().rounded(2).bg(c ?? t.accent))
          .child(div().flex_1().min_w(0).truncate().tooltip(String(n.title)).text_size(z.title + 1).font_semibold().child(n.title))
          .when(Boolean(n.badge), (el) => el.child(pill(t, n.badge, n.tone === "accent" ? t.accent : t.muted)))
        : h_flex().gap(7).items_center().pt(depth > 0 ? 2 : 4)
          .when(Boolean(c) && n.tone !== "muted", (el) => el.child(tdot(c, 7)))
          .child(div().flex_1().min_w(0).text_size(depth > 0 ? z.body : z.title).font_semibold()
            .text_color(depth > 1 ? t.muted : t.foreground).child(n.title))
          .when(Boolean(n.badge), (el) => el.child(pill(t, n.badge)));
    };
    const blocks = (n) => n.blocks.map((b, i) => docBlock(t, b, `doc-${n.id}-${i}`));
    const content = v_flex().gap(22).children(docSelection(doc, sel).map(({ group, parts, whole }) => v_flex().gap(12)
      .child(whole ? head(group, 0) : h_flex().gap(6).items_center().text_size(z.small).text_color(t.muted)
        .child(group.title).child(icon("chevron-right", 11, t.muted)))
      .children(whole ? blocks(group) : [])
      .children(parts.map((n) => v_flex().gap(8).pl(Math.min(2, n.depth ?? 0) * 10)
        .child(head(n, 1, n.depth ?? 0)).children(blocks(n))))));
    return h_flex().flex_1().min_h(0).gap(10).items_start()
      .child(nav.h_full())
      .child(div().id(`doc-${p.title ?? ""}-${sel ?? "all"}`).flex_1().min_w(0).h_full().overflow_y_scrollbar().px(18).py(14)
        .rounded(8).border_1().border_color(t.border).bg(t.background).text_color(t.foreground).child(content));
  }

  // Answer one open item: pick an option (a decision's, or a question's suggested answer) and/or write. Send
  // appends the answer to <run>/answers.jsonl (hd_dispatch.py wait returns on it) and, when the run's main
  // agent runs and is not waiting on a question, sends it the message shown; else the next one reads it.
  renderDecide(t, p, close) {
    const x = p.item ?? {}, z = S(), run = p.run ?? {}, text = this.answerBox?.value() ?? "";
    const decision = x.kind === "decision", opts = x.options ?? [];
    const agent = p.to ? (agents() ?? []).find((a) => a.address === p.to.address) ?? null : null;
    const reach = !agent ? "gone" : agent.status === "blocked" ? "blocked" : "ok";
    const ready = decision ? Boolean(this.choice) : Boolean(this.choice || text.trim());
    const ans = { choice: this.choice, text };
    const msg = ready ? answerText({ dir: run.dir }, x, ans) : "";
    const badge = (label, color) => h_flex().h(18).px(7).flex_none().items_center().rounded(9).border_1().border_color(color)
      .text_size(z.label).text_color(color).child(label);
    const option = (o) => {
      const on = this.choice === o.key, rec = o.key === x.recommend;
      return h_flex().id(`opt-${o.key}`).flex_none().px(12).py(8).gap(10).items_start().rounded(8).border_1()
        .border_color(on ? t.accent : t.border).bg(on ? t.selected : t.background).cursor_pointer().hover((s) => s.bg(on ? t.selected : t.hover))
        .on_click((_e, cx) => { this.choice = on ? null : o.key; cx.notify(); })
        .child(div().mt(3).size(12).flex_none().rounded_full().border(on ? 4 : 1.5).border_color(on ? t.accent : t.muted))
        .child(v_flex().flex_1().min_w(0).gap(2)
          .child(h_flex().gap(8).items_center()
            .child(div().flex_none().font_family(mono()).text_size(z.label).text_color(t.muted).child(o.key))
            .child(div().flex_1().min_w(0).text_size(z.body).font_semibold().text_color(t.foreground).child(o.label))
            .when(rec, (el) => el.child(badge("推荐", t.accent))))
          .when(Boolean(o.detail), (el) => el.child(div().text_size(z.small).text_color(t.muted).child(o.detail)))
          .when(rec && Boolean(x.why), (el) => el.child(div().text_size(z.small).text_color(t.accent).child(`理由：${x.why}`))));
    };
    const context = [x.context, this.extra?.length ? `**子 agent 还没解决的问题**\n\n${this.extra.map((q) => `- ${q}`).join("\n")}` : null,
      x.blocks?.length ? `在等这件事的：${x.blocks.join("、")}` : null].filter(Boolean).join("\n\n");
    const go = (_e, cx) => {
      if (!ready || this.sending) return;
      this.sending = true; this.failed = null; cx.notify();
      cx.spawn(async (cx) => {
        const saved = await saveAnswer(io(p.on ?? null), run.dir, answerRecord(x, ans));
        if (!saved.ok) { this.sending = false; this.failed = `回答没保存成功：${saved.error}`; cx.notify(); return; }
        approvalVersion++;
        if (reach === "ok") {
          const r = await hc(["send", p.to.address, msg]).catch((e) => ({ code: 1, stderr: String(e?.message ?? e) }));
          if (r.code === 0) { close(); return; }
          this.failed = `已保存，但没发出去：${(r.stderr || r.stdout || "hc send 失败").trim().split("\n").pop()}。主 agent 下次等待时会看到。`;
        }
        this.sending = false; this.saved = true; cx.notify();
      });
    };
    const where = reach === "ok" ? `已保存到运行里（answers.jsonl），并发给了主 agent ${p.to.name}（${p.to.address}）。`
      : reach === "blocked" ? `已保存到运行里。${p.to?.name} 正在等一个确认，所以没往它那里输入；它下次等待或收回报时会看到你的回答。`
      : "已保存到运行里。主 agent 不在运行：之后谁接手这个运行，都能看到你的回答（hd_dispatch.py ask --list、wait、collect）。";
    const body = [
      h_flex().flex_none().gap(8).items_center()
        .child(badge(decision ? "决定" : "问题", decision ? t.ansi3 : t.accent))
        .when(Boolean(x.card), (el) => el.child(badge(`card ${x.card}`, t.muted)))
        .child(div().flex_1().min_w(0).truncate().text_size(z.label).text_color(t.muted).child(`${run.id ?? ""}${x.asked ? ` · ${ago(x.asked)}提问` : ""}`)),
      x.answer && note(t, `${ago(x.answer.at * 1000)}已回答：${answerWords(x.answer)}。再发一次会替换它。`, t.done),
      v_flex().id("decide-body").flex_1().min_h(0).overflow_y_scrollbar().gap(10)
        .when(Boolean(context), (el) => el.child(div().flex_none().px(14).py(10).rounded(8).border_1().border_color(t.border).bg(t.background)
          .text_size(z.body).child(TextView.markdown("decide-context", context).selectable(true))))
        .when(opts.length > 0, (el) => el
          .child(div().flex_none().text_size(z.label).text_color(t.muted).child(decision ? "选一个" : "建议的回答（可不选）"))
          .children(opts.map(option)))
        .child(div().flex_none().text_size(z.label).text_color(t.muted).child(decision ? "备注（可不填）" : "你的回答"))
        .child(div().id("answer").flex_none().on_mouse_down("left", stop)
          .child(Textarea.new(this.answerBox).h(78).w_full().px(10).py(8).rounded(8).border_1()
            .border_color(this.typing ? t.accent : t.input).bg(t.background).text_size(z.body).text_color(t.foreground)))
        .when(Boolean(msg), (el) => el.child(div().flex_none().text_size(z.label).text_color(t.muted).child(`主 agent 会收到：${msg}`))),
      note(t, this.saved ? (this.failed ?? where) : where, this.saved ? t.done : t.muted),
      this.failed && !this.saved && note(t, this.failed, t.ansi1),
    ];
    return dialogFrame(t, "decide", x.title ?? "", body, [
      dialogButton("cancel", this.saved ? "关闭" : "取消", t, close, this.saved ? "primary" : "secondary"),
      !this.saved && dialogButton("go", this.sending ? "发送中…" : reach === "ok" ? "发送" : "保存回答", t, go, "primary", ready && !this.sending),
    ], close);
  }

  async readMessages(p) {
    const problem = sourceProblem(p);
    if (problem) throw new Error(problem);
    const res = await topicCmd(io(p.on ?? null), p.hd,
      ["topic", "inbox", "--repo", sourceRepo(p), "--topic", p.topic.id, "--as-user", "--all"]);
    if (!res.ok) throw new Error(commandError(res.out));
    const data = parseJSON(outputValue(res.out, "MESSAGE_DATA"));
    if (!data || !Array.isArray(data.incoming) || !Array.isArray(data.answers) || !Array.isArray(data.outgoing)) {
      throw new Error("消息数据无法读取，请刷新重试。");
    }
    this.messageData = { ...data, repo: sourceRepo(p) };
  }

  refreshMessages(cx, p) {
    if (this.messagesLoading || this.sending) return;
    this.messagesLoading = true; this.failed = null;
    cx.spawn(async (cx) => {
      try { await this.readMessages(p); }
      catch (e) { this.failed = String(e?.message ?? e); }
      finally { this.messagesLoading = false; cx.notify(); }
    });
  }

  messageCommand(cx, p, op, args, clear = false) {
    if (this.sending || this.messagesLoading) return;
    if (!this.requireSource(cx, p)) return;
    this.sending = true; this.failed = null; cx.notify();
    cx.spawn(async (cx) => {
      try {
        const res = await topicCmd(io(p.on ?? null), p.hd,
          ["topic", op, "--repo", sourceRepo(p), "--as-user", "--topic", p.topic.id, ...args]);
        if (!res.ok) this.failed = commandError(res.out);
        else if (op === "follow") {
          const follows = outputValue(res.out, "FOLLOWS");
          if (follows == null) throw new Error("关注列表无法读取，请关闭摘要后重试。");
          this.follows = follows.split(",").filter(Boolean);
        } else if (clear) {
          // A new state clears the editor without relying on an app-specific setter.
          this.messageBox = TextareaState.new({ rows: 3, placeholder: "给这个 Topic 的负责人留言或提问" });
          this.messageBox.on("change", (_e, cx) => cx.notify());
        }
        await this.readMessages(p);
      } catch (e) { this.failed = [this.failed, String(e?.message ?? e)].filter(Boolean).join(" "); }
      finally { this.sending = false; cx.notify(); }
    });
  }

  renderMessages(t, p, close) {
    const groups = messageGroups(this.messageData, p.peers ?? [], sourceRepo(p));
    const list = v_flex().id("message-list").flex_1().min_h(0).overflow_y_scrollbar().gap(14).p(12).rounded(8)
      .border_1().border_color(t.border).bg(t.background);
    if (!this.messageData) list.child(note(t, this.messagesLoading ? "正在读取消息…" : "还没有读取到消息。"));
    else if (!groups.length) list.child(note(t, "还没有消息。"));
    for (const group of groups) {
      list.child(v_flex().id(`message-peer-${group.key}`).flex_none().gap(8)
        .child(div().text_size(S().small).font_semibold().child(group.title))
        .children(group.items.map(({ item, direction, status, canWithdraw, canAck, canReject }) => {
          const key = `${group.key}|${direction}|${item.id}`;
          const completion = direction === "incoming" ? completionNotice(item, p.topic) : null;
          const box = v_flex().id(`message-${key}`).gap(5).px(10).py(8).rounded(6).bg(t.surface).border_1().border_color(t.border)
            .child(h_flex().gap(7).items_center().flex_wrap()
              .child(pill(t, item.kind === "question" ? "提问" : item.kind === "notice" ? "通知" : "留言"))
              .child(note(t, `${direction === "incoming" ? "收到" : "发出"} · ${status}`))
              .child(note(t, ago((Number(item.at) || 0) * 1000))))
            .child(div().text_size(S().body).text_color(t.foreground).child(completion?.text ?? item.text ?? ""))
            .children((item.refs ?? []).map((ref) => div().font_family(mono()).text_size(S().label).text_color(t.muted).child(ref)));
          if (item.answer) box.child(v_flex().gap(4).pl(10).border_l(2).border_color(t.accent)
            .child(note(t, `${item.answer.rejected ? "拒绝" : "回答"} · ${item.answer.acked_at != null ? "已确认" : item.answer.delivered ? "已送达" : "排队"}`, t.accent))
            .child(div().text_size(S().body).child(item.answer.text ?? ""))
            .children((item.answer.refs ?? []).map((ref) => div().font_family(mono()).text_size(S().label).text_color(t.muted).child(ref))));
          if (item.rejected?.reason && !item.answer) box.child(v_flex().gap(4).pl(10).border_l(2).border_color(t.accent)
            .child(note(t, "拒绝意见", t.accent)).child(div().text_size(S().body).child(item.rejected.reason)));
          const idle = !this.sending && !this.messagesLoading;
          if (this.rejecting?.key === key) {
            box.child(v_flex().gap(6)
              .child(div().id(`reject-text-${key}`).on_mouse_down("left", stop).child(Textarea.new(this.rejecting.box).w_full().h(64).px(10).py(8).rounded(8)
                .border_1().border_color(t.border).bg(t.background)))
              .child(h_flex().gap(6)
                .child(action(`reject-send-${key}`, "拒绝并告知对方", "close", t, (_e, cx) => {
                  const reason = this.rejecting.box.value().trim();
                  this.rejecting = null;
                  this.messageCommand(cx, p, "msg-reject", ["--ids", item.id, `--reason=${reason}`]);
                }, { enabled: idle && Array.from(this.rejecting.box.value()).length <= 4000 }))
                .child(action(`reject-cancel-${key}`, "取消", "chevron-down", t, (_e, cx) => { this.rejecting = null; cx.notify(); }))));
            return box;
          }
          if (canWithdraw || canAck || canReject) box.child(h_flex().gap(6)
            .when(canWithdraw, (el) => el.child(action(`withdraw-${key}`, "撤销", "close", t,
              (_e, cx) => this.messageCommand(cx, p, "msg-withdraw", ["--ids", item.id]), { enabled: !this.sending && !this.messagesLoading })))
            .when(canAck, (el) => el.child(action(`ack-${key}`, completion ? "知道了" : "确认", "check", t,
              (_e, cx) => this.messageCommand(cx, p, "msg-ack", ["--ids", item.id]), { enabled: idle })))
            .when(canReject, (el) => el.child(action(`reject-${key}`, "拒绝", "close", t, (_e, cx) => {
              const box = TextareaState.new({ rows: 2, placeholder: "拒绝意见（可不填），会转告发来的 Topic" });
              box.on("change", (_e, cx) => cx.notify());
              this.rejecting = { key, box };
              cx.notify();
            }, { enabled: idle }))));
          if (completion?.steps.length && !p.topic.archived && !p.topic.deleting) box.child(h_flex().gap(6).flex_wrap()
            .children(completion.steps.map((step) => action(`message-next-${key}-${step.kind}`, `派发 ${step.label} · ${step.kind}`, "send", t,
              () => this.openMessageNext(p, completion.task, step.kind), { enabled: idle && !p.topic.pausedAt, color: t.accent }))));
          return box;
        })));
    }
    const text = this.messageBox.value(), textLength = Array.from(text).length, editable = !p.topic.archived && !p.topic.deleting;
    const ready = editable && text.trim() && textLength <= 4000 && !this.sending && !this.messagesLoading;
    const composer = v_flex().flex_none().gap(7)
      .child(h_flex().gap(5).items_center()
        .children([["note", "留言"], ["question", "提问"]].map(([kind, word]) => h_flex().id(`message-kind-${kind}`).h(26).px(10).items_center().rounded(5)
          .bg(this.messageKind === kind ? t.selected : t.background).text_color(this.messageKind === kind ? t.accent : t.muted)
          .cursor_pointer().on_click((_e, cx) => { this.messageKind = kind; cx.notify(); }).child(word)))
        .child(note(t, "以用户身份发给本 Topic 的负责人")))
      .child(div().id("message-text").on_mouse_down("left", stop).child(Textarea.new(this.messageBox).w_full().h(90).px(10).py(8).rounded(8)
        .border_1().border_color(t.input).bg(t.background).text_size(S().body).text_color(t.foreground)))
      .when(!editable, (el) => el.child(note(t, "Topic 已归档或正在删除，无法发送新消息。", t.ansi3)))
      .when(textLength > 4000, (el) => el.child(note(t, "消息最多 4000 字；较长内容请改用产物路径。", t.ansi3)));
    return dialogFrame(t, "messages", p.title ?? `${p.topic.title} · 消息`, [
      list, composer, this.failed && note(t, this.failed, t.ansi1),
    ], [
      dialogButton("message-refresh", "刷新", t, (_e, cx) => this.refreshMessages(cx, p), "secondary", !this.sending && !this.messagesLoading),
      dialogButton("close", "关闭", t, close),
      dialogButton("message-send", this.sending ? "处理中…" : "发送", t,
        (_e, cx) => { if (ready) this.messageCommand(cx, p, "msg", ["--kind", this.messageKind, `--text=${text}`], true); }, "primary", Boolean(ready)),
    ], close);
  }

  openMessageNext(p, task, kind) {
    const topic = p.topic;
    const draft = (topic.tasks ?? []).find((candidate) => !candidate.run && !candidate.runDir && !candidate.request
      && candidate.abandonedAt == null && candidate.finishedAt == null && candidate.kind === kind
      && candidate.dependsOn?.some((ref) => ref === task.id || ref === `${topic.id}:${task.id}`));
    const artifacts = (task.artifacts ?? []).map((path) => !path || path.startsWith("/") ? path : `${sourceRepo(p)}/${path}`).filter(Boolean);
    openOverlay({ mod: "cc-dispatch", kind: "dialog", width: 560, height: 760,
      props: { role: "dispatch", topic, repo: sourceRepo(p), hd: p.hd, on: p.on ?? null,
        space: p.space ?? (spaces() ?? []).find((space) => space.active)?.id, programs: p.programs ?? this.programs ?? [],
        ...(draft ? { task: draft } : { next: { from: task.id, ...nextDraft(task, kind, artifacts) } }) } });
  }

  renderCommunicationSummary(t, p) {
    const follows = this.follows ?? p.topic?.follows ?? [], peers = p.peers ?? [];
    const editable = !p.topic?.archived && !p.topic?.deleting;
    const box = v_flex().id("topic-communication").flex_none().max_h(240).overflow_y_scrollbar().gap(8);
    box.child(h_flex().gap(7).items_center()
      .child(action("summary-messages", "消息", "inbox", t, () => this.openMessages({ ...p, topic: { ...p.topic, follows } }), { color: t.accent }))
      .when(this.messagesLoading, (el) => el.child(note(t, "正在读取消息…"))));
    const recent = messageGroups(this.messageData, peers, sourceRepo(p)).flatMap((g) => g.items.map((x) => ({ ...x, peer: g.title })))
      .sort((a, b) => Math.max(b.item.at, b.item.answer?.at ?? 0) - Math.max(a.item.at, a.item.answer?.at ?? 0)).slice(0, 5);
    if (recent.length) box.child(v_flex().gap(4)
      .children(recent.map(({ item, peer, status }) => div().text_size(S().label).text_color(t.muted)
        .truncate().tooltip([peer, status, item.text, item.answer?.text].filter(Boolean).join("\n"))
        .child(completionNotice(item, p.topic)?.text ?? `${peer} · ${status} · ${String(item.answer?.text ?? item.text ?? "").split("\n")[0]}`))));
    box.child(div().text_size(S().small).font_semibold().child("关注 Topic"));
    if (!follows.length) box.child(note(t, "还没有关注其他 Topic。"));
    for (const id of follows) {
      const peer = sourcePeer(peers, operationTopic(p), id);
      box.child(h_flex().gap(8).items_center()
        .child(div().flex_1().min_w(0).truncate().tooltip(peer?.title ?? `${id}（已删除）`).text_size(S().small).child(peer?.title ?? `${id}（已删除）`))
        .child(action(`unfollow-${topicKey({ id, repo: sourceRepo(p) })}`, "解除", "close", t,
          (_e, cx) => this.messageCommand(cx, p, "follow", ["--target", id, "--remove"]), { enabled: !this.sending && !this.messagesLoading })));
    }
    const choices = peers.filter((peer) => peer.id !== p.topic?.id && !peer.archived && !peer.deleting && !follows.includes(peer.id)
      && sourcePeer(peers, operationTopic(p), peer.id) === peer);
    if (editable && choices.length) box.child(v_flex().gap(5).child(note(t, "添加关注"))
      .children(choices.map((peer) => action(`follow-${topicKey(peer)}`, `+ ${peer.title}`, "task", t,
        (_e, cx) => this.messageCommand(cx, p, "follow", ["--target", peer.id]), { enabled: !this.sending && !this.messagesLoading }))));
    if (this.failed) box.child(note(t, this.failed, t.ansi1));
    return box;
  }

  renderDecisions(t, p) {
    const text = p.decisions ?? "", count = decisionCount(text), open = Boolean(this.decisionsOpen);
    const box = v_flex().id("topic-decisions").flex_none().gap(7);
    box.child(h_flex().id("decisions-toggle").min_h(28).px(8).gap(6).items_center().rounded(6)
      .cursor_pointer().hover((state) => state.bg(t.hover))
      .on_click((_e, cx) => { this.decisionsOpen = !open; cx.notify(); })
      .child(icon(open ? "chevron-down" : "chevron-right", 11, t.muted))
      .child(div().text_size(S().small).font_semibold().child(`决定记录 · ${count} 条`)));
    if (open) box.child(div().id("decisions-content").max_h(220).overflow_y_scrollbar().px(10).py(8).rounded(6)
      .border_1().border_color(t.border).bg(t.background).text_size(S().body).text_color(t.foreground)
      .child(text ? text.length > MARKDOWN_LIMIT ? monoBox(t, "decisions-raw", text)
        : TextView.markdown("decisions-markdown", text).selectable(true) : "还没有决定记录。"));
    return box;
  }

  renderDependencies(t, p, close) {
    const editable = !p.topic.archived && !p.topic.deleting;
    const list = v_flex().id("dependency-list").flex_1().min_h(0).overflow_y_scrollbar().gap(18).p(12).rounded(8)
      .border_1().border_color(t.border).bg(t.background);
    for (const [direction, title, hint] of [
      ["depends", "要等的 Task", "勾选这个 Task 开始前要等的 Task。"],
      ["blocks", "在等它的 Task", "只能修改未绑定运行的草稿。"],
    ]) {
      const section = v_flex().id(`dependency-${direction}`).flex_none().min_w(0).gap(8)
        .child(div().text_size(S().body).font_semibold().child(title)).child(note(t, hint));
      const groups = (p.groups ?? []).map((group) => ({ ...group, tasks: group.tasks.filter((task) => direction === "depends" || !task.unavailableReason) }))
        .filter((group) => group.tasks.length);
      if (!groups.length) section.child(note(t, "没有可选择的 Task。"));
      for (const group of groups) {
        section.child(v_flex().flex_none().min_w(0).gap(4)
          .child(div().text_size(S().small).font_semibold().text_color(t.muted)
            .child(`${group.title} · ${group.id}${group.archived ? " · 已归档" : ""}${group.id === p.topic.id ? " · 本 Topic" : ""}`))
          .children(group.tasks.map((task) => {
            const selected = this[direction].has(task.ref);
            const enabled = editable && !this.sending && (direction === "depends" ? !task.unavailableReason || selected : task.canBlock);
            const status = (task.unavailableReason ?? MARK_WORDS[task.status] ?? task.status)
              + (direction === "blocks" && task.pendingBlock ? " · 待批准" : "");
            return h_flex().id(`${direction}-${task.ref}`).min_h(40).px(8).py(6).gap(8).items_start().rounded(6)
              .bg(selected ? t.selected : t.background).text_color(enabled ? t.foreground : t.muted)
              .tooltip(`${task.ref} · ${task.title || "已删除"} · ${status}${!enabled && direction === "blocks" ? " · 仅未绑定的草稿可修改" : ""}`)
              .when(enabled, (el) => el.cursor_pointer().hover((s) => s.bg(t.hover)).on_click((_e, cx) => {
                if (this.sending) return;
                if (this[direction].has(task.ref)) this[direction].delete(task.ref); else this[direction].add(task.ref);
                cx.notify();
              }))
              .child(div().size(16).mt(2).flex_none().rounded(3).border_1().border_color(selected ? t.accent : t.input)
                .when(selected, (el) => el.child(icon("check", 14, t.accent))))
              .child(v_flex().flex_1().min_w(0).gap(3)
                .child(div().text_size(S().small).child(`${task.id} · ${task.title || "已删除"}`))
                .child(note(t, `${status}${direction === "blocks" && !task.canBlock ? " · 不可修改" : ""}`, task.missing ? t.ansi3 : t.muted)));
          })));
      }
      list.child(section);
    }
    const submit = (_e, cx) => {
      if (this.sending || !editable) return;
      if (!this.requireSource(cx, p)) return;
      const args = [];
      for (const direction of ["depends", "blocks"]) {
        const value = taskRefs(p.topic.id, [...this[direction]]);
        const current = value.split(",").filter(Boolean), original = this.originalDependencies[direction];
        if (current.length !== original.size || current.some((ref) => !original.has(ref))) {
          args.push(`--${direction}`, value);
        }
      }
      if (!args.length) { close(); return; }
      this.sending = true; this.failed = null; cx.notify();
      cx.spawn(async (cx) => {
        try {
          const res = await topicCmd(io(p.on ?? null), p.hd, ["topic", "task-edit", "--repo", sourceRepo(p), "--topic", p.topic.id,
            "--task", p.task.id, ...args]);
          if (!res.ok) throw new Error(dependencyError(res.out));
          dependencyVersion++;
          close();
        } catch (e) {
          this.failed = String(e?.message ?? e); this.sending = false; cx.notify();
        }
      });
    };
    return dialogFrame(t, "dependencies", "编辑依赖", [
      note(t, `${p.task.id} · ${p.task.title}`, t.foreground), list,
      this.failed && div().id("dependency-error").flex_none().max_h(120).overflow_y_scrollbar()
        .text_size(S().small).text_color(t.ansi1).child(this.failed),
    ], [
      dialogButton("cancel", "取消", t, close),
      dialogButton("save-dependencies", this.sending ? "保存中…" : "保存", t, submit, "primary", editable && !this.sending),
    ], close);
  }

  configuredAgentChoices(installed, table) {
    if (!table) return [];
    const configuredEntries = table.agents && typeof table.agents === "object"
      ? Object.entries(table.agents)
      : [...new Set([table.topic?.owner, ...Object.values(table.tasks ?? {}).map((task) => task?.owner)].filter(Boolean))]
        .map((agentName) => [agentName, null]);
    if (!configuredEntries.length) return [];
    const seen = new Set();
    const candidates = [];
    for (const [agentName, cfg] of configuredEntries) {
      const program = installed.find((item) => mainKey(item.key) === mainKey(agentName));
      if (!program || seen.has(program.key)) continue;
      seen.add(program.key);
      candidates.push({ agentName, cfg, program });
    }
    return candidates;
  }

  renderForm(t, p, close) {
    const role = p.role, topic = p.topic, task = p.task;
    const title = this.titleBox.value(), detail = this.detailBox.value(), text = this.backlogBox.value();
    const installed = this.programs.filter((program) => program.installed && program.run?.length);
    const candidates = this.configuredAgentChoices(installed, this.dispatchTable);
    const defaultOwner = this.dispatchTable?.tasks?.[this.kind]?.owner;
    const fallback = (task?.request?.agent ? candidates.find((c) => mainKey(c.program.key) === mainKey(task.request.agent)) : null)
      ?? (defaultOwner ? candidates.find((c) => mainKey(c.program.key) === mainKey(defaultOwner)) : null)
      ?? candidates[0] ?? null;
    const picked = candidates.some((c) => c.program.key === this.pick) ? this.pick : fallback?.program.key ?? null;
    const program = candidates.find((c) => c.program.key === picked)?.program ?? null;
    const editor = (label, id, box, height) => v_flex().flex_none().gap(5)
      .child(note(t, label, t.foreground))
      .child(div().id(id).on_mouse_down("left", stop).child(Textarea.new(box).w_full().h(height).px(10).py(8).rounded(8)
        .border_1().border_color(t.input).bg(t.background).text_size(S().body).text_color(t.foreground)));
    const kinds = v_flex().flex_none().gap(5).child(note(t, "职责", t.foreground))
      .child(h_flex().gap(5).flex_wrap().children(TASK_KINDS.map((kind) => h_flex().id(`kind-${kind}`).h(26).px(9).items_center().rounded(5)
        .border_1().border_color(this.kind === kind ? t.accent : t.border).bg(this.kind === kind ? t.selected : t.background)
        .text_size(S().small).text_color(this.kind === kind ? t.accent : t.muted).cursor_pointer()
        .on_click((_e, cx) => { this.kind = kind; cx.notify(); }).child(kind))))
      .when(Boolean(KIND_GUIDE[this.kind]), (el) => {
        const g = KIND_GUIDE[this.kind], line = (label, text) => h_flex().gap(8).items_start()
          .child(div().w(28).flex_none().text_size(S().small).text_color(t.muted).child(label))
          .child(div().flex_1().min_w(0).text_size(S().small).text_color(t.foreground).child(text));
        return el.child(v_flex().gap(4).px(10).py(8).rounded(6).bg(t.hover)
          .child(line("作用", g.use)).child(line("能做", g.can)).child(line("限制", g.limit)).child(line("要写", g.hint)));
      });
    const choice = (key, label, subtitle) => h_flex().id(`executor-${key}`).flex_none().px(10).py(7).gap(8).items_center().rounded(6).border_1()
      .border_color(picked === key ? t.accent : t.border).bg(picked === key ? t.selected : t.background).cursor_pointer().hover((s) => s.bg(t.hover))
      .on_click((_e, cx) => { this.pick = key; cx.notify(); })
      .child(div().size(10).flex_none().rounded_full().border(picked === key ? 3 : 1).border_color(picked === key ? t.accent : t.muted))
      .child(v_flex().flex_1().min_w(0).gap(2)
        .child(div().text_size(S().small).child(label))
        .child(div().text_size(S().label).text_color(t.muted).child(subtitle)));
    const body = v_flex().id(`${role}-fields`).flex_1().min_h(0).overflow_y_scrollbar().gap(12);
    if (role === "newtopic") {
      body.child(editor("Topic 标题", "topic-title", this.titleBox, 54));
    } else if (role === "backlog") {
      body.child(editor("Backlog 内容", "backlog-text", this.backlogBox, 160));
      if (p.item?.request) body.child(note(t, "修改内容会撤销当前细化请求，条目回到待细化。", t.ansi3));
    } else {
      if (role === "task" || p.next) body.child(editor("Task 标题", "task-title", this.titleBox, 48));
      else body.child(note(t, `${task.id} · ${task.title}`, t.foreground));
      if (p.next) body.child(note(t, `接 ${p.next.from}：派发时新建这个 Task，并记为接在 ${p.next.from} 之后。`));
      body.child(kinds).child(editor("说明", "task-detail", this.detailBox, role === "dispatch" ? 100 : 130));
      if (role === "task") body.child(this.renderAttached(t, p));
      else if (task?.context?.length) body.child(note(t, `附带讨论：${task.context.map(baseName).join("、")} · 派发后执行的 agent 先读它`));
      if (role === "task" && task?.request) body.child(note(t, "修改职责、说明或附带的讨论会撤销当前派发请求。", t.ansi3));
      if (role === "dispatch") {
        if (p.dependencyHint) body.child(note(t, p.dependencyHint, t.ansi3));
        body.child(note(t, "主控 agent（模型配置中的默认 agent）", t.foreground));
        body.children(candidates.map(({ cfg, program: item }) => {
          const isDefault = Boolean(defaultOwner && mainKey(item.key) === mainKey(defaultOwner));
          const modelInfo = cfg?.model ? [cfg.model, cfg.effort].filter(Boolean).join(" · ") : null;
          const subtitle = modelInfo ? `${modelInfo} · 在 Topic 所在空间新开标签页` : "在 Topic 所在空间启动，并带上这个 Task 的派发消息";
          return choice(item.key, `${item.name} · 新标签页${isDefault ? "（默认）" : ""}`, subtitle);
        }));
        if (this.tableBusy) body.child(note(t, "正在读取派发表…"));
        if (this.tableError) body.child(note(t, this.tableError, t.ansi3));
        if (this.programsBusy) body.child(note(t, "正在查找已安装的 agent…"));
        if (!this.tableBusy && !this.tableError && !this.programsBusy && !candidates.length) {
          body.child(note(t, "没有找到模型配置中可在新标签页启动的 agent。"));
        }
        if (this.programsError) body.child(note(t, this.programsError, t.ansi3));
      }
    }
    const ready = role === "backlog" ? Boolean(text.trim()) : role === "dispatch" ? Boolean(picked) && !this.tableBusy && !this.tableError && !topic?.pausedAt && !p.dependencyHint
      && (!p.next || Boolean(title.trim()))
      : Boolean(title.trim());
    const submit = (_e, cx) => {
      if (this.sending || !ready) return;
      if (!this.requireSource(cx, p)) return;
      this.sending = true; this.failed = null; cx.notify();
      const files = io(p.on ?? null);
      // The panel shows the addition (or the saving) at once, not when its next read finds it.
      const source = operationTopic(p), repo = sourceRepo(p), on = p.on ?? null;
      const op = role === "newtopic" ? beginAdd("topic", null, title, repo, on)
        : role === "backlog" ? p.item ? beginOp(on, source, "save", "item", p.item.id) : beginAdd("backlog", source, text, repo, on)
        : (role === "task" && !task) || p.next ? beginAdd("task", source, title, repo, on)
        : beginOp(on, source, role === "dispatch" ? "request" : "save", "task", task.id);
      if (!op) { this.sending = false; cx.notify(); return; }
      cx.spawn(async (cx) => {
        try {
          const invoke = async (op, args = []) => {
            const res = await topicCmd(files, p.hd, ["topic", op, "--repo", sourceRepo(p), ...(topic ? ["--topic", topic.id] : []), ...args]);
            if (!res.ok) throw new Error(commandError(res.out));
            return res.out;
          };
          if (role === "newtopic") {
            await invoke("init", [`--title=${title}`]);
          } else if (role === "backlog") {
            await invoke(p.item ? "backlog-edit" : "backlog-add", [...(p.item ? ["--item", p.item.id] : []), `--text=${text}`]);
          } else if (role === "task") {
            // Picked discussions are copied into the Topic folder first, where a removed drive cannot take them.
            const dir = topicDir(source), paths = [];
            for (const a of this.attached) {
              if (a.path) { paths.push(a.path); continue; }
              const ref = importPath(dir, task ?? { id: "new" }, a.source);
              const copy = await files.sh(IMPORT_SCRIPT, [`${dir}/imports`, a.source, ref]);
              if (copy.code !== 0) throw new Error(`导入讨论失败：${(copy.stderr ?? "").trim() || "无法复制文件"}`);
              Object.assign(a, { path: ref, source: null });
              paths.push(ref);
            }
            const changed = JSON.stringify(paths) !== JSON.stringify(task?.context ?? []);
            const context = changed ? paths.length ? paths.map((path) => `--context=${path}`) : task ? ["--clear-context"] : [] : [];
            await invoke(task ? "task-edit" : "task-add", [...(task ? ["--task", task.id] : []), `--title=${title}`, "--kind", this.kind, `--detail=${detail}`, ...context]);
          } else {
            // A next step is written as a new Task following the finished one, then dispatched like any draft.
            const id = p.next ? outputValue(await invoke("task-add", [`--title=${title}`, "--kind", this.kind, `--detail=${detail}`, "--depends", p.next.from]), "TASK")
              : task.id;
            if (!id) throw new Error("新建 Task 没有返回编号。");
            if (!p.next && (this.kind !== task.kind || detail !== task.detail)) await invoke("task-edit", ["--task", task.id, "--kind", this.kind, `--detail=${detail}`]);
            const out = await invoke("dispatch", ["--task", id, "--as-user", "--no-launch", ...(program?.key ? ["--agent", program.key] : [])]);
            await launchDispatch(out, p, installed, program);
          }
          endOp(op, true);
          close();
        } catch (e) {
          endOp(op, false);
          this.failed = String(e?.message ?? e); this.sending = false; cx.notify();
        }
      });
    };
    const label = role === "newtopic" ? "新建 Topic" : role === "dispatch" ? "新开标签页并派发"
      : role === "backlog" ? p.item ? "保存" : "添加" : task ? "保存草稿" : "添加草稿";
    return dialogFrame(t, role, role === "dispatch" ? "派发 Task" : role === "task" ? task ? "编辑 Task 草稿" : "新建 Task 草稿"
      : role === "backlog" ? p.item ? "编辑 Backlog" : "添加 Backlog" : "新建 Topic",
    [body, this.failed && note(t, this.failed, t.ansi1)], [
      dialogButton("cancel", "取消", t, close),
      dialogButton("go", this.sending ? "处理中…" : label, t, submit, "primary", ready && !this.sending),
    ], close);
  }

  renderTakeoverAgents(t, installed, picked, enabled = true) {
    const choice = (program) => h_flex().id(`takeover-to-${program.key}`).flex_none().px(10).py(7).gap(8).items_center().rounded(6).border_1()
      .border_color(picked === program ? t.accent : t.border).bg(picked === program ? t.selected : t.background).cursor_pointer().hover((s) => s.bg(t.hover))
      .when(enabled, (el) => el.on_click((_e, cx) => { this.pick = program.key; cx.notify(); }))
      .child(div().size(10).flex_none().rounded_full().border(picked === program ? 3 : 1).border_color(picked === program ? t.accent : t.muted))
      .child(div().flex_1().text_size(S().small).child(`${program.name} · 新标签页`));
    return v_flex().flex_none().gap(10)
      .child(note(t, "接手的 agent", t.foreground)).children(installed.map(choice))
      .when(this.programsBusy, (el) => el.child(note(t, "正在查找已安装的 agent…")))
      .when(!this.programsBusy && !installed.length, (el) => el.child(note(t, "没有找到可在新标签页启动的 agent，可以复制提示交给别的 agent。")))
      .when(Boolean(this.programsError), (el) => el.child(note(t, this.programsError, t.ansi3)));
  }

  async releasePrompt(p, args) {
    const problem = sourceProblem(p);
    if (problem) throw new Error(problem);
    const files = io(p.on ?? null);
    const res = await topicCmd(files, p.hd ?? p.run?.hd, ["release", ...args, "--repo", sourceRepo(p), "--as-user"]);
    const failure = outputValue(res.out, "FAILURE");
    if (!res.ok || failure) throw new Error(`创建交接批次失败：${[failure, commandError(res.out)].filter(Boolean).join(" · ")}`);
    const batch = outputValue(res.out, "BATCH"), path = outputValue(res.out, "PROMPT");
    if (!batch || !path) throw new Error("交接没有返回有效的 BATCH 和 PROMPT，请重试。");
    const prompt = await files.readText(path);
    if (!prompt?.trim()) throw new Error(`无法读取交接提示：${path}`);
    return prompt;
  }

  requestTaskTakeover(cx, p, way, program, close) {
    if (this.sending || (way === "tab" && !program)) return;
    if (!this.requireSource(cx, p)) return;
    this.sending = true; this.failed = null; cx.notify();
    const generation = ++this.takeoverGeneration;
    cx.spawn(async (cx) => {
      try {
        const prompt = await this.releasePrompt(p, ["--run", p.run.dir]);
        if (generation !== this.takeoverGeneration) return;
        if (way === "tab") {
          const argv = await mainArgv(program, p.on);
          if (generation !== this.takeoverGeneration) return;
          run("tab.new", { space: p.space, folder: sourceRepo(p), argv, task: prompt });
          close();
        } else {
          cx.write_to_clipboard(prompt); this.copied = "takeover";
          cx.timer.after(2000, (cx) => { if (this.copied === "takeover") { this.copied = null; cx.notify(); } });
        }
      } catch (e) {
        if (generation === this.takeoverGeneration) this.failed = String(e?.message ?? e);
      } finally {
        if (generation === this.takeoverGeneration) { this.sending = false; cx.notify(); }
      }
    });
  }

  renderTaskTakeover(t, p, close) {
    const installed = this.programs.filter((program) => program.installed && program.run?.length);
    const picked = installed.find((program) => program.key === this.pick)
      ?? installed.find((program) => mainKey(program.key) !== mainKey(p.mainKey)) ?? installed[0] ?? null;
    return dialogFrame(t, "takeover", `交接 ${p.task.title}`, [
      v_flex().id("takeover-fields").flex_1().min_h(0).overflow_y_scrollbar().gap(10)
        .child(note(t, p.done ? "这个 Task 已经完成。新的 agent 会读它的结论、产物和运行记录，问你接下来要继续做什么；再开始做时 Task 会重新打开。"
          : "新的 agent 会自己查这个 Task 的运行记录、卡片、回报和代码现状，向你复述进度和下一步，确认后再继续；不需要原来的 agent 先写交接材料。", t.foreground))
        .child(note(t, p.live ? `${p.mainName} 还在线：交接后它对这个运行的操作会被拒绝，可以关掉它的标签页。`
          : `${p.mainName} 已经不在了。`, p.live ? t.ansi3 : t.muted))
        .child(note(t, "接手后继续处理这个 Task。"))
        .child(this.renderTakeoverAgents(t, installed, picked, !this.sending)),
      this.failed && note(t, this.failed, t.ansi1),
    ], [
      dialogButton("cancel", "取消", t, close),
      dialogButton("copy", this.copied === "takeover" ? "已复制" : "复制提示", t,
        (_e, cx) => this.requestTaskTakeover(cx, p, "copy", null, close), "secondary", !this.sending),
      dialogButton("go", this.sending ? "正在准备交接…" : "新开标签页并交接", t,
        (_e, cx) => this.requestTaskTakeover(cx, p, "tab", picked, close), "primary", Boolean(picked) && !this.sending),
    ], close);
  }

  checkOwnerDraft(cx, p) {
    this.ownerInputChecking = true; this.notesReason = "无法确认负责人输入框是否为空";
    const generation = this.notesGeneration;
    cx.spawn(async (cx) => {
      const draft = await loadOwnerDraft(io(p.on ?? null), p.topic.owner).catch(() => null);
      if (generation !== this.notesGeneration) return;
      this.ownerInputChecking = false; this.prepare = draft === false;
      this.notesReason = draft === true ? "负责人的输入框里有草稿，无法先整理讨论。"
        : draft === null ? "无法确认负责人输入框是否为空" : null;
      cx.notify();
    });
  }

  finishOwnerTakeover(cx, p) {
    const next = this.ownerNext;
    if (!next || this.sending) return;
    if (!this.requireSource(cx, p)) return;
    this.ownerNext = null; this.notesWaiting = false; this.sending = true; this.failed = null;
    const generation = ++this.notesGeneration;
    cx.notify();
    cx.spawn(async (cx) => {
      try {
        const prompt = await this.releasePrompt(p, ["--topic", p.topic.id]);
        if (generation !== this.notesGeneration) return;
        if (next.way === "tab") {
          const argv = await mainArgv(next.program, p.on);
          if (generation !== this.notesGeneration) return;
          run("tab.new", { space: p.space, folder: sourceRepo(p), argv, task: prompt });
          this.ownerClose();
        } else {
          cx.write_to_clipboard(prompt); this.copied = "owner";
          cx.timer.after(2000, (cx) => { if (this.copied === "owner") { this.copied = null; cx.notify(); } });
        }
      } catch (e) {
        if (generation === this.notesGeneration) this.failed = String(e?.message ?? e);
      } finally {
        if (generation === this.notesGeneration) { this.sending = false; cx.notify(); }
      }
    });
  }

  requestOwnerTakeover(cx, p, way, program, close) {
    if (this.sending || this.notesWaiting || this.ownerInputChecking || this.ownerStale || (way === "tab" && !program)) return;
    if (!this.requireSource(cx, p)) return;
    this.ownerNext = { way, program }; this.ownerClose = close; this.failed = null;
    if (!this.prepare || ownerPresence(p.topic.owner, agents()) !== "idle") {
      this.finishOwnerTakeover(cx, p); return;
    }
    this.sending = true; cx.notify();
    const generation = ++this.notesGeneration;
    cx.spawn(async (cx) => {
      let unavailable = false;
      try {
        const res = await topicCmd(io(p.on ?? null), p.hd,
          ["topic", "notes", "--topic", p.topic.id, "--request", "--repo", sourceRepo(p), "--as-user"]);
        if (generation !== this.notesGeneration) return;
        if (!res.ok) {
          const reason = outputValue(res.out, "REASON");
          this.notesReason = {
            offline: "负责人已不在，无法先整理讨论。", busy: "负责人正在忙，无法先整理讨论。",
            draft: "负责人的输入框里有草稿，无法先整理讨论。", agent: "终端里的程序已变，无法先整理讨论。",
            tasks: "负责人还有未完成的 Task，无法先整理讨论，将与 Topic 一起直接交接。",
          }[reason];
          if (outputValue(res.out, "FAILURE") === "NOTES_UNAVAILABLE") {
            this.notesReason ??= "负责人无法接收整理请求，将直接交接。";
            this.prepare = false; unavailable = true; return;
          }
          throw new Error(this.notesReason ?? `请求整理失败：${commandError(res.out)}`);
        }
        this.notesFile = outputValue(res.out, "NOTES");
        if (!this.notesFile || outputValue(res.out, "STATE") !== "requested") throw new Error("整理请求没有返回有效的 NOTES 和 STATE，请刷新后重试。");
        this.notesWaiting = true;
      } catch (e) {
        if (generation === this.notesGeneration) { this.failed = String(e?.message ?? e); this.ownerNext = null; }
      } finally {
        if (generation === this.notesGeneration) {
          this.sending = false;
          if (unavailable) this.finishOwnerTakeover(cx, p);
          else {
            cx.notify();
            if (this.notesWaiting) this.refreshOwnerNotes(cx, p);
          }
        }
      }
    });
  }

  refreshOwnerNotes(cx, p) {
    if (!this.notesWaiting || this.notesReading) return;
    this.notesReading = true;
    const generation = this.notesGeneration;
    cx.spawn(async (cx) => {
      try {
        const data = parseJSON(await io(p.on ?? null).readText(`${p.topic.dir}/topic.json`));
        if (generation !== this.notesGeneration || !this.notesWaiting) return;
        if (!data || data.owner?.terminal !== p.topic.owner?.terminal || data.owner_notes?.file !== this.notesFile) {
          throw new Error("负责人或整理请求已变化，请关闭弹窗并刷新 Topic。");
        }
        if (data.owner_notes.state === "ready") this.finishOwnerTakeover(cx, p);
      } catch (e) {
        if (generation === this.notesGeneration) {
          this.failed = String(e?.message ?? e); this.notesWaiting = false; this.ownerNext = null; this.ownerStale = true;
        }
      } finally { this.notesReading = false; cx.notify(); }
    });
  }

  launchOwnerSummon(cx, p, program, close) {
    if (this.sending || !program) return;
    if (!this.requireSource(cx, p)) return;
    this.sending = true; this.failed = null; cx.notify();
    cx.spawn(async (cx) => {
      try {
        const args = `--topic ${p.topic.id} --repo ${sourceRepo(p)}`;
        const task = mainKey(program.key) === "claude" ? `/cc-herdr-dispatch-topic ${args}`
          : `按 cc-herdr-dispatch-topic skill 执行，参数：${args}`;
        await run("tab.new", { space: p.space, folder: sourceRepo(p), argv: await mainArgv(program, p.on), task });
        close();
      } catch (e) { this.failed = String(e?.message ?? e); }
      finally { this.sending = false; cx.notify(); }
    });
  }

  renderTaskFinish(t, p, close) {
    const line = this.lineBox.value().trim(), openText = this.openBox.value().trim();
    const editor = (label, id, box, height) => v_flex().flex_none().gap(5)
      .child(note(t, label, t.foreground))
      .child(div().id(id).on_mouse_down("left", stop).child(Textarea.new(box).w_full().h(height).px(10).py(8).rounded(8)
        .border_1().border_color(t.input).bg(t.background).text_size(S().body).text_color(t.foreground)));
    const submit = (_e, cx) => {
      if (this.sending || !line) return;
      if (!this.requireSource(cx, p)) return;
      const source = operationTopic(p), op = beginOp(p.on ?? null, source, "finish", "task", p.task.id);
      if (!op) return;
      this.sending = true; this.failed = null; cx.notify();
      cx.spawn(async (cx) => {
        let ok = false;
        try {
          const args = ["topic", "finish", "--run", p.task.runDir, `--line=${line}`,
            ...(openText ? [`--open=${openText}`] : [])];
          const res = await topicCmd(io(p.on ?? null), p.hd, args);
          if (!res.ok) throw new Error(commandError(res.out));
          ok = true;
          close();
        } catch (e) {
          this.failed = String(e?.message ?? e); this.sending = false;
        } finally {
          endOp(op, ok); cx.notify();
        }
      });
    };
    return dialogFrame(t, "task-finish", `完成 Task · ${p.task?.title ?? ""}`, [
      v_flex().id("task-finish-fields").flex_1().min_h(0).overflow_y_scrollbar().gap(10)
        .child(note(t, "所有子任务已结束，但主控 agent 尚未执行收尾。确认后会将这个 Task 记为完成并写入 Topic 摘要。", t.foreground))
        .child(editor("一句话结论", "finish-line", this.lineBox, 64))
        .child(editor("遗留待决（可选）", "finish-open", this.openBox, 64)),
      this.failed && note(t, this.failed, t.ansi1),
    ], [
      dialogButton("cancel", "取消", t, close),
      dialogButton("go", this.sending ? "正在完成…" : "确认完成", t, submit, "primary", Boolean(line) && !this.sending),
    ], close);
  }

  renderOwnerSummon(t, p, close) {
    const installed = this.programs.filter((program) => program.installed && program.run?.length);
    const candidates = this.configuredAgentChoices(installed, this.dispatchTable);
    const defaultOwner = this.dispatchTable?.topic?.owner;
    const picked = candidates.find((c) => c.program.key === this.pick)
      ?? (defaultOwner ? candidates.find((c) => mainKey(c.program.key) === mainKey(defaultOwner)) : null)
      ?? candidates[0] ?? null;
    const choice = ({ cfg, program }) => {
      const selected = picked?.program === program;
      const isDefault = Boolean(defaultOwner && mainKey(program.key) === mainKey(defaultOwner));
      const detail = cfg?.model ? [cfg.model, cfg.effort].filter(Boolean).join(" · ") : null;
      return h_flex().id(`summon-agent-${program.key}`).flex_none().px(10).py(7).gap(8).items_center().rounded(6).border_1()
        .border_color(selected ? t.accent : t.border).bg(selected ? t.selected : t.background).cursor_pointer().hover((s) => s.bg(t.hover))
        .when(!this.sending, (el) => el.on_click((_e, cx) => { this.pick = program.key; this.failed = null; cx.notify(); }))
        .child(div().size(10).flex_none().rounded_full().border(selected ? 3 : 1).border_color(selected ? t.accent : t.muted))
        .child(this.renderExecutor(t, mainKey(program.key)))
        .child(div().flex_none().text_size(S().small).font_semibold().child(program.name))
        .when(isDefault, (el) => el.child(pill(t, "默认", t.accent)))
        .child(div().flex_1())
        .when(Boolean(detail), (el) => el.child(div().min_w(0).flex_shrink(1).truncate().tooltip(detail).text_size(S().label).text_color(t.muted).child(detail)));
    };
    return dialogFrame(t, "owner-summon", "唤起新负责人", [
      v_flex().id("summon-fields").flex_1().min_h(0).overflow_y_scrollbar().gap(10)
        .child(note(t, `选择模型配置中的默认 agent，在新标签页唤起「${p.topic?.title ?? ""}」的新负责人。`, t.foreground))
        .children(candidates.map(choice))
        .when((this.tableBusy || this.programsBusy) && !candidates.length, (el) => el.child(note(t, "正在读取模型配置与已安装的 agent…")))
        .when(!this.tableBusy && !this.programsBusy && !candidates.length, (el) => el.child(note(t, "找不到模型配置中可用的默认 agent 程序，请先安装后重试。", t.ansi3)))
        .when(Boolean(this.tableError), (el) => el.child(note(t, this.tableError, t.ansi3)))
        .when(Boolean(this.programsError), (el) => el.child(note(t, this.programsError, t.ansi3))),
      this.failed && note(t, this.failed, t.ansi1),
    ], [
      dialogButton("cancel", "取消", t, close),
      dialogButton("go", this.sending ? "正在唤起…" : "唤起新负责人", t,
        (_e, cx) => this.launchOwnerSummon(cx, p, picked?.program ?? null, close), "primary", Boolean(picked) && !this.sending && !this.tableBusy),
    ], close);
  }

  renderOwnerTakeover(t, p, close) {
    const topic = p.topic;
    const name = topic.owner?.agent ? `负责人（${agentLabel(mainKey(topic.owner.agent))}）` : "原负责人";
    const presence = ownerPresence(topic.owner, agents());
    const installed = this.programs.filter((program) => program.installed && program.run?.length);
    const picked = installed.find((program) => program.key === this.pick)
      ?? installed.find((program) => mainKey(program.key) !== mainKey(topic.owner?.agent)) ?? installed[0] ?? null;
    const canPrepare = presence === "idle" && !this.notesReason;
    const waiting = this.notesWaiting, busy = this.sending || waiting || this.ownerInputChecking || this.ownerStale;
    return dialogFrame(t, "owner-takeover", "交接给新负责人", [
      v_flex().id("owner-fields").flex_1().min_h(0).overflow_y_scrollbar().gap(12)
        .child(note(t, `${name}${presence === "absent" ? "已经不在了" : presence === "busy" ? "正在忙" : presence === "idle" ? "当前空闲" : "当前在线"}。新的负责人会先读 Topic 和运行记录，复述进度、接手范围和下一步，确认后再继续。`, t.foreground))
        .when(presence !== "absent", (el) => el
          .child(h_flex().id("owner-prepare").gap(8).items_center().flex_none()
            .when(canPrepare && !busy, (box) => box.cursor_pointer().on_click((_e, cx) => { this.prepare = !this.prepare; cx.notify(); }))
            .child(div().size(14).flex_none().rounded(3).border_1().border_color(canPrepare && this.prepare ? t.accent : t.border)
              .when(canPrepare && this.prepare, (box) => box.bg(t.accent).child(icon("check", 12, t.background))))
            .child(note(t, "先请它把讨论整理成一份说明", canPrepare ? t.foreground : t.muted)))
          .when(!canPrepare, (node) => node.child(note(t, this.notesReason ?? (presence === "busy"
            ? "负责人正在忙，无法先整理讨论，将直接交接。" : "负责人当前还不能接收整理请求，将直接交接。"), t.ansi3))))
        .when(waiting, (el) => el.child(h_flex().id("owner-notes-waiting").gap(8).items_center()
          .child(icon("ring", 12, t.working).spin(900)).child(note(t, "正在整理…", t.working))))
        .child(this.renderTakeoverAgents(t, installed, picked, !busy)),
      this.failed && note(t, this.failed, t.ansi1),
    ], [
      dialogButton("cancel", "取消", t, close),
      waiting ? dialogButton("owner-skip", "不等了，直接交接", t, (_e, cx) => this.finishOwnerTakeover(cx, p), "primary")
        : dialogButton("copy", this.copied === "owner" ? "已复制" : "复制提示", t,
          (_e, cx) => this.requestOwnerTakeover(cx, p, "copy", null, close), "secondary", !busy),
      !waiting && dialogButton("go", this.ownerInputChecking ? "正在检查输入框…" : this.sending ? "正在准备交接…" : "新开标签页并交接", t,
        (_e, cx) => this.requestOwnerTakeover(cx, p, "tab", picked, close), "primary", Boolean(picked) && !busy),
    ], close);
  }

  exportTopic(cx, p) {
    if (p.on != null || !p.topic || this.exporting || this.exportClosed) return;
    if (!this.requireSource(cx, p)) return;
    this.exporting = true; this.failed = null; cx.notify();
    const files = io(null);
    cx.spawn(async (cx) => {
      try {
        if (this.exportClosed) return;
        if (!this.exportPath) {
          const picked = await files.sh(SAVE_SCRIPT, ["导出 Topic", topicExportName(p.topic)], DIALOG_WAIT);
          if (this.exportClosed) return;
          if (picked.code !== 0) {
            const error = (picked.stderr ?? "").trim();
            if (error && !/\(-128\)/.test(error)) throw new Error(`选择导出位置失败：${error}`);
            return;
          }
          this.exportPath = (picked.stdout ?? "").trim();
        }
        if (!this.exportPath || this.exportClosed) return;
        const res = await topicCmd(files, p.hd,
          ["topic", "export", "--topic", p.topic.id, "--out", this.exportPath, "--repo", sourceRepo(p)]);
        if (this.exportClosed) return;
        if (!res.ok) throw new Error(`导出 Topic 失败：${commandError(res.out)}`);
        const path = outputValue(res.out, "EXPORTED");
        if (!path) throw new Error("导出 Topic 没有返回 EXPORTED，请重试。");
        const redacted = Number(outputValue(res.out, "REDACTED")) || 0;
        this.exportPath = null;
        notify({ title: "Topic 已导出", level: redacted > 0 ? "warning" : "success",
          body: redacted > 0 ? `已移除 ${redacted} 处疑似密钥或本机路径，发出前可再看一眼` : `已写到 ${path}`,
          ...(redacted > 0 ? { timeout: 15000 } : {}) });
      } catch (e) { if (!this.exportClosed) this.failed = String(e?.message ?? e); }
      finally { this.exporting = false; if (!this.exportClosed) cx.notify(); }
    });
  }

  renderTopicImport(t, p, close) {
    const pick = (_e, cx) => {
      if (this.picking || this.sending) return;
      this.picking = true; this.failed = null; cx.notify();
      cx.spawn(async (cx) => {
        try {
          const picked = await io(null).sh(OPEN_SCRIPT, ["选择要导入的 Topic 文件（-topic.md）"], DIALOG_WAIT);
          if (picked.code !== 0) {
            const error = (picked.stderr ?? "").trim();
            if (error && !/\(-128\)/.test(error)) throw new Error(`选择文件失败：${error}`);
            return;
          }
          const path = (picked.stdout ?? "").trim();
          if (!path) return;
          if (!path.toLowerCase().endsWith("-topic.md")) throw new Error("请选择文件名以 -topic.md 结尾的 Topic 导出文件。");
          this.topicFile = path;
        } catch (e) { this.failed = String(e?.message ?? e); }
        finally { this.picking = false; cx.notify(); }
      });
    };
    const submit = (_e, cx) => {
      if (p.on != null || this.sending || this.picking || !this.topicFile) return;
      if (!this.requireSource(cx, p)) return;
      this.sending = true; this.failed = null; cx.notify();
      const op = beginAdd("topic", null, baseName(this.topicFile), sourceRepo(p), p.on);
      cx.spawn(async (cx) => {
        try {
          const res = await topicCmd(io(null), p.hd, ["topic", "import", "--file", this.topicFile, "--repo", sourceRepo(p)]);
          if (!res.ok) throw new Error(outputValue(res.out, "FAILURE") === "IMPORT_INVALID"
            ? `Topic 文件格式无效，未导入：${commandError(res.out) || "请检查文件版本和内容。"}` : `导入 Topic 失败：${commandError(res.out)}`);
          const id = outputValue(res.out, "TOPIC");
          if (!id) throw new Error("导入 Topic 没有返回新编号，请刷新后检查。");
          endOp(op, true); notify({ title: "Topic 已导入", level: "success", body: "派发第一个 Task 时，新标签页里的 agent 会接任负责人。" });
          close();
        } catch (e) { endOp(op, false); this.failed = String(e?.message ?? e); }
        finally { this.sending = false; cx.notify(); }
      });
    };
    return dialogFrame(t, "topicimport", "导入 Topic", [
      note(t, "导入讨论、结论和未开工的 Task 草稿。接手的负责人需要代码或制品时会向你要。", t.foreground),
      v_flex().flex_1().min_h(0).gap(10)
        .child(action("topic-import-file", this.picking ? "正在选择…" : this.topicFile ? "重新选文件" : "选择 -topic.md 文件", "file", t, pick,
          { enabled: p.on == null && !this.picking && !this.sending }))
        .when(Boolean(this.topicFile), (el) => el.child(note(t, this.topicFile, t.foreground))),
      this.failed && note(t, this.failed, t.ansi1),
    ], [
      dialogButton("cancel", "取消", t, close),
      dialogButton("go", this.sending ? "正在导入…" : "导入 Topic", t, submit, "primary", p.on == null && Boolean(this.topicFile) && !this.picking && !this.sending),
    ], close);
  }

  // The new-Task (or draft) dialog's discussions: each with its size and headings, and 导入讨论 to add one.
  renderAttached(t, p) {
    const pick = (_e, cx) => {
      if (this.picking || this.sending) return;
      this.picking = true; this.failed = null; cx.notify();
      const files = io(p.on ?? null);
      cx.spawn(async (cx) => {
        try {
          const picked = await files.sh(OPEN_SCRIPT, ["选择要导入的讨论文件"], DIALOG_WAIT);
          const source = picked.code === 0 ? (picked.stdout ?? "").trim() : "";
          if (!source || this.attached.some((a) => a.source === source)) return;
          const text = await files.readText(source);
          if (text == null) { this.failed = `读不到 ${baseName(source)}，请选一份文本文件（如 .md）。`; return; }
          this.attached.push({ source, name: baseName(source), preview: discussionPreview(text) });
        } finally {
          this.picking = false; cx.notify();
        }
      });
    };
    const box = v_flex().flex_none().gap(6)
      .child(h_flex().gap(8).items_center()
        .child(div().flex_1().text_size(S().small).text_color(t.foreground).child("附带的讨论"))
        .child(action("attach-discussion", this.picking ? "正在选择…" : "导入讨论", "download", t, pick,
          { enabled: !this.picking && !this.sending })));
    if (!this.attached.length) return box.child(note(t, "可导入在别处整理的讨论文件，派发时执行这个 Task 的 agent 会先读它。"));
    return box.children(this.attached.map((a, i) => v_flex().id(`attached-${i}`).flex_none().px(10).py(8).gap(4).rounded(6).border_1().border_color(t.border)
      .child(h_flex().gap(8).items_center()
        .child(icon("file", 12, t.muted))
        .child(div().flex_1().min_w(0).truncate().tooltip(a.path ?? a.source).text_size(S().small).child(a.name))
        .when(Boolean(a.preview), (el) => el.child(div().flex_none().text_size(S().label).text_color(t.muted).child(a.preview.size)))
        .child(h_flex().id(`detach-${i}`).size(20).flex_none().justify_center().items_center().rounded(4).cursor_pointer()
          .hover((s) => s.bg(t.hover)).tooltip("不附带这份讨论")
          .on_click((_e, cx) => { this.attached.splice(i, 1); cx.notify(); }).child(icon("close", 11, t.muted))))
      .children((a.preview?.lines ?? []).map((line) => div().truncate().tooltip(line).text_size(S().label).text_color(t.muted).child(line)))
      .when(Boolean(a.preview?.more), (el) => el.child(div().text_size(S().label).text_color(t.muted).child("…")))));
  }

  renderAbandon(t, p, close, extra = null) {
    const ready = Boolean(this.reasonBox.value().trim());
    const canForce = ["HELPERS_AT_WORK", "MAIN_LIVE"].includes(this.failureCode);
    const submit = (force) => (_e, cx) => {
      const reason = this.reasonBox.value().trim();
      if (this.sending || !reason || (force && !canForce)) return;
      if (!this.requireSource(cx, p)) return;
      const key = beginOp(p.on, operationTopic(p), "abandon", "task", p.task.id);
      if (!key) return;
      this.sending = true; this.failed = null; cx.notify();
      cx.spawn(async (cx) => {
        let done = false;
        try {
          const res = await topicCmd(io(p.on ?? null), p.hd, ["topic", "abandon", "--repo", sourceRepo(p),
            "--topic", p.topic.id, "--task", p.task.id, "--reason", reason, ...(force ? ["--force"] : [])]);
          done = res.ok && outputValue(res.out, "ABANDONED") != null;
          endOp(key, done);
          if (done) { close(); return; }
          this.failureCode = outputValue(res.out, "FAILURE");
          const explanation = {
            REASON_REQUIRED: "请填写放弃原因。",
            TASK_NOT_BOUND: "这个 Task 还没有绑定运行，无法放弃。",
            TASK_DONE: "这个 Task 已经结束，无需放弃。",
            TOPIC_DELETING: "这个 Topic 正在删除，请等待删除结束。",
            HELPERS_AT_WORK: "还有子 agent 在干活。仍然放弃会关掉它们的终端，让未完成的工作停下。",
            MAIN_LIVE: "别的主 agent 还在使用这个运行。仍然放弃可能会中断它正在做的工作。",
          }[this.failureCode];
          this.failed = [explanation, commandError(res.out)].filter(Boolean).join(" ") || "放弃失败，请重试。";
        } catch (e) {
          endOp(key, false);
          this.failureCode = null; this.failed = String(e?.message ?? e);
        }
        this.sending = false; cx.notify();
      });
    };
    return dialogFrame(t, "abandon", extra ? `结束 ${p.task.title}？` : `放弃 ${p.task.title}？`, [
      v_flex().id("abandon-fields").flex_1().min_h(0).overflow_y_scrollbar().gap(10)
        .child(note(t, "不再做这个 Task：它就此结束并记下原因，不再挡住 Topic 的终止和归档。", t.foreground))
        .child(note(t, "会关掉它还开着的子 agent 终端，回报、运行记录和 worktree 都保留。"))
        .child(note(t, "放弃后不能撤销。", t.ansi1))
        .child(v_flex().flex_none().gap(5)
          .child(note(t, "放弃原因（必填）", t.foreground))
          .child(div().id("abandon-reason").on_mouse_down("left", stop)
            .child(Textarea.new(this.reasonBox).w_full().h(100).px(10).py(8).rounded(8)
              .border_1().border_color(t.input).bg(t.background).text_size(S().body).text_color(t.foreground))))
        .when(Boolean(this.failed), (el) => el.child(note(t, this.failed, t.ansi1))),
    ], [
      dialogButton("cancel", "取消", t, close),
      dialogButton("go", this.sending ? "正在放弃…" : "放弃 Task", t, submit(false), "danger", ready && !this.sending),
      canForce && dialogButton("force", "仍然放弃", t, submit(true), "danger", ready && !this.sending),
    ], close, extra);
  }

  renderTaskSummary(t, p) {
    const z = S(), n = p.node ?? { done: [], open: [] };
    const looks = { done: [t.done, "已完成"], active: [t.working, "进行中"], you: [t.ansi3, "等你处理"], abandoned: [t.muted, "已放弃"], queued: [t.muted, "未开始"] };
    const [color, word] = looks[n.status] ?? looks.active;
    const pad = (x) => String(x).padStart(2, "0");
    const when = (ms) => { const d = new Date(ms); return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`; };
    const head = (label, c = t.muted) => div().text_size(z.label).text_color(c).font_semibold().child(label);
    const bullets = (items, c) => items.map((x) => h_flex().gap(6).items_start()
      .child(div().flex_none().mt(7).size(4).rounded(2).bg(c))
      .child(div().flex_1().min_w(0).text_size(z.small).text_color(t.foreground).child(x)));
    const box = v_flex().id("tasksum-body").flex_1().min_h(0).overflow_y_scrollbar().gap(14).px(18).py(14).rounded(8)
      .border_1().border_color(t.border).bg(t.background);
    box.child(h_flex().gap(7).items_center().flex_wrap()
      .when(Boolean(n.kind), (el) => el.child(pill(t, n.kind)))
      .children([n.handoff ? this.renderHandoffExecutor(t, `n-${n.id}`, n.handoff) : this.renderExecutor(t, n.agent)].filter(Boolean))
      .child(div().text_size(z.label).text_color(color).child(word))
      .when(Boolean(n.at), (el) => el.child(div().font_family(mono()).text_size(z.label).text_color(t.muted)
        .child(`${when(n.at)}${n.end ? ` → ${when(n.end)}` : ""}`))));
    if (p.detail) box.child(v_flex().gap(4).child(head("说明")).child(div().text_size(z.small).text_color(t.foreground).child(p.detail)));
    if (p.deps?.length) box.child(v_flex().gap(4).child(head("依赖")).child(div().text_size(z.small).child(p.deps.join("、"))));
    box.child(v_flex().gap(4).child(head("在等它的 Task"))
      .child(div().text_size(z.small).child(p.blocks?.length ? p.blocks.join("、") : "没有 Task 在等它。")));
    if (n.line) box.child(v_flex().gap(4).child(head("结论")).child(div().text_size(z.small).text_color(n.status === "abandoned" ? t.muted : t.foreground).child(n.line)));
    if (n.done.length) box.child(v_flex().gap(3).child(head("已完成", t.done)).children(bullets(n.done, t.done)));
    if (n.open.length) box.child(v_flex().gap(3).child(head("遗留待决", t.ansi3)).children(bullets(n.open, t.ansi3)));
    if (n.workRepo) box.child(v_flex().gap(4).child(head("仓库")).child(div().font_family(mono()).text_size(z.label).text_color(t.foreground).child(n.workRepo)));
    if (n.artifacts.length) box.child(v_flex().gap(4).child(head("产物")).children(n.artifacts.map((path) => div().font_family(mono()).text_size(z.label).text_color(t.foreground).child(path))));
    const cards = p.cards ?? [];
    box.child(v_flex().gap(8).child(head(`卡片 · ${cards.length}`))
      .when(!cards.length, (el) => el.child(note(t, "还没有派发卡片。")))
      .children(cards.map((c) => {
        const rep = this.reports?.[c.id], text = rep?.summary || (rep ? "" : c.note || "");
        return v_flex().gap(3).pl(10).border_l(2).border_color(t.border)
          .child(h_flex().gap(7).items_center()
            .child(div().flex_none().font_family(mono()).text_size(z.label).text_color(t.muted).child(c.id))
            .children([c.agent && this.renderExecutor(t, c.agent)].filter(Boolean))
            .child(div().min_w(0).flex_shrink(1).truncate().tooltip(String(c.title || c.id)).text_size(z.small).font_semibold().child(c.title || c.id))
            .children([statusMark(t, `tasksum-mark-${c.id}`, c.stage)].filter(Boolean))
            .child(div().flex_none().text_size(z.label).text_color(t.muted).child(MARK_WORDS[c.stage] ?? c.stage))
            .when(c.rounds > 1, (el) => el.child(div().flex_none().text_size(z.label).text_color(t.muted).child(`${c.rounds} 轮`))))
          .when(Boolean(rep?.verdict), (el) => el.child(div().text_size(z.label).text_color(t.muted)
            .child(`回报：${rep.verdict}${rep.total ? ` · ${rep.total} 条` : ""}`)))
          .when(Boolean(text), (el) => el.child(div().text_size(z.small).text_color(t.foreground).child(text)))
          .children((rep?.items ?? []).map((x) => h_flex().gap(6).items_start()
            .child(div().flex_none().mt(7).size(4).rounded(2).bg(t.muted))
            .child(div().flex_1().min_w(0).text_size(z.small).text_color(t.foreground).child(x))))
          .when(Boolean(rep?.more), (el) => el.child(note(t, `还有 ${rep.more} 条`)))
          .when(Boolean(rep && c.note), (el) => el.child(note(t, `主 agent 记录：${c.note}`)));
      })));
    return box;
  }

  /** The Topic summary's timeline: one node per Task, oldest first; drafts not started yet come last. */
  renderTimeline(t, nodes, on = null) {
    const z = S(), pad = (n) => String(n).padStart(2, "0");
    const when = (ms) => { if (!ms) return ""; const d = new Date(ms); return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`; };
    const look = {
      done: [t.done, "已完成"], active: [t.working, "进行中"], you: [t.ansi3, "等你处理"],
      abandoned: [t.muted, "已放弃"], queued: [t.muted, "未开始"],
    };
    const list = (label, items, color) => v_flex().gap(3)
      .child(div().text_size(z.label).text_color(color).font_semibold().child(label))
      .children(items.map((x) => h_flex().gap(6).items_start()
        .child(div().flex_none().mt(7).size(4).rounded(2).bg(color))
        .child(div().flex_1().min_w(0).text_size(z.small).text_color(t.foreground).child(x))));
    const box = v_flex().id("timeline").flex_1().min_h(0).overflow_y_scrollbar().px(18).py(14).rounded(8)
      .border_1().border_color(t.border).bg(t.background);
    if (!nodes.length) return box.child(note(t, "这个 Topic 还没有 Task。"));
    nodes.forEach((n, i) => {
      if (n.type === "owner" || n.type === "import") {
        const last = i === nodes.length - 1;
        const content = v_flex().flex_1().min_w(0).gap(6).pb(last ? 2 : 18)
          .child(note(t, when(n.at)))
          .child(div().text_size(z.body).font_semibold().text_color(t.foreground).child(n.title))
          .when(n.type === "import" && Boolean(n.file), (el) => el.child(action(`timeline-import-${n.id}`, "读导入文件", "file", t,
            (_e, cx) => this.showText(cx, n.title, () => io(on).readText(n.file), "导入文件已不在了。"), { tooltip: n.file })));
        box.child(h_flex().gap(12).items_stretch()
          .child(v_flex().w(14).flex_none().items_center().child(icon(n.type === "owner" ? "handover" : "download", 12, t.accent).mt(4))
            .when(!last, (el) => el.child(div().w(2).flex_1().mt(4).bg(t.border))))
          .child(content));
        return;
      }
      const [color, word] = look[n.status] ?? look.active, last = i === nodes.length - 1;
      const span = n.end && n.at ? ` → ${when(n.end)}` : "";
      const rail = v_flex().w(14).flex_none().items_center()
        .child(div().mt(4).size(10).rounded(5).flex_none().when(n.status === "queued", (el) => el.border_2().border_color(color))
          .when(n.status !== "queued", (el) => el.bg(color)))
        .when(!last, (el) => el.child(div().w(2).flex_1().mt(4).bg(t.border)));
      const content = v_flex().flex_1().min_w(0).gap(6).pb(last ? 2 : 18)
        .child(h_flex().gap(7).items_center().flex_wrap()
          .child(div().flex_none().font_family(mono()).text_size(z.label).text_color(t.muted).child(n.at ? `${when(n.at)}${span}` : "未开始"))
          .child(pill(t, n.kind))
          .children([n.handoff ? this.renderHandoffExecutor(t, `n-${n.id}`, n.handoff) : this.renderExecutor(t, n.agent)].filter(Boolean))
          .child(div().flex_none().text_size(z.label).text_color(color).child(word)))
        .child(div().text_size(z.body).font_semibold().text_color(n.status === "abandoned" ? t.muted : t.foreground).child(`${n.id} · ${n.title}`))
        .when(Boolean(n.line), (el) => el.child(div().text_size(z.small).text_color(n.status === "abandoned" ? t.muted : t.foreground).child(n.line)))
        .when(n.done.length > 0, (el) => el.child(list("已完成", n.done, t.done)))
        .when(n.open.length > 0, (el) => el.child(list("遗留待决", n.open, t.ansi3)))
        .when(n.artifacts.length > 0, (el) => el.child(div().font_family(mono()).text_size(z.label).text_color(t.muted).child(`产物：${n.artifacts.join("、")}`)));
      box.child(h_flex().gap(12).items_stretch().child(rail).child(content));
    });
    return box;
  }

  affectedTasks(t, p) {
    if (!p.topic) return null;
    return v_flex().id("affected-tasks").flex_1().min_h(40).overflow_y_scrollbar().gap(4)
      .child(note(t, `受影响的 Task（${p.tasks?.length ?? 0} 个）`, t.foreground))
      .children((p.tasks ?? []).map((task) => note(t, `${task.id} · ${task.title}`).tooltip(task.run ?? "草稿")))
      .when(!p.tasks?.length, (el) => el.child(note(t, p.op === "delete" ? "没有 Task。" : "没有已绑定运行的 Task。")));
  }

  renderDialog() {
    const t = theme(), p = blockProps() ?? {}, close = () => {
      if (p.role === "owner-takeover") { this.notesGeneration++; this.notesWaiting = false; this.ownerNext = null; }
      if (p.role === "takeover") this.takeoverGeneration++;
      if (p.role === "timeline") this.exportClosed = true;
      closeOverlay(p.overlay);
    };
    if (["dispatch", "task", "backlog", "newtopic"].includes(p.role)) return this.renderForm(t, p, close);
    if (p.role === "takeover") return this.renderTaskTakeover(t, p, close);
    if (p.role === "cleanup") return this.renderCleanup(t, p, close);
    if (p.role === "task-finish") return this.renderTaskFinish(t, p, close);
    if (p.role === "owner-summon") return this.renderOwnerSummon(t, p, close);
    if (p.role === "owner-takeover") return this.renderOwnerTakeover(t, p, close);
    if (p.role === "topicimport") return this.renderTopicImport(t, p, close);
    if (p.role === "dependencies") return this.renderDependencies(t, p, close);
    if (p.role === "approval") return this.renderApproval(t, p, close);
    if (p.role === "abandon") return this.renderAbandon(t, p, close);
    if (p.role === "messages") return this.renderMessages(t, p, close);
    if (p.role === "text") {
      const md = p.markdown ?? null, raw = !md || this.raw || md.length > MARKDOWN_LIMIT;
      const seg = (id, label, on, value) => h_flex().id(id).h(24).px(10).items_center().rounded(5).text_size(S().small)
        .bg(on ? t.raised : t.popover).text_color(on ? t.foreground : t.muted).cursor_pointer()
        .on_click((_e, cx) => { this.raw = value; cx.notify(); }).child(label);
      const modes = md && md.length <= MARKDOWN_LIMIT ? h_flex().flex_none().p(2).gap(2).rounded(7).border_1().border_color(t.border)
        .child(seg("rendered", "排版", !raw, false)).child(seg("source", "原文", raw, true)) : null;
      const body = raw ? monoBox(t, "out", p.text ?? "")
        : p.doc ? this.renderDoc(t, p)
        : div().id(`md-${p.title ?? ""}`).flex_1().min_h(0).overflow_y_scrollbar().px(16).py(12).rounded(8).border_1().border_color(t.border).bg(t.background)
          .text_size(S().body).text_color(t.foreground).child(TextView.markdown("md-view", md).selectable(true));
      return dialogFrame(t, "text", p.title ?? "", [body], [dialogButton("close", "关闭", t, close, "primary")], close, modes);
    }
    if (p.role === "tasksum") return dialogFrame(t, "tasksum", p.title ?? "", [this.renderTaskSummary(t, p)],
      [dialogButton("close", "关闭", t, close, "primary")], close);
    if (p.role === "timeline") {
      const seg = (id, label, on, value) => h_flex().id(id).h(24).px(10).items_center().rounded(5).text_size(S().small)
        .bg(on ? t.raised : t.popover).text_color(on ? t.foreground : t.muted).cursor_pointer()
        .on_click((_e, cx) => { this.raw = value; cx.notify(); }).child(label);
      const modes = h_flex().flex_none().p(2).gap(2).rounded(7).border_1().border_color(t.border)
        .child(seg("timeline", "时间线", !this.raw, false)).child(seg("source", "原文", Boolean(this.raw), true));
      const body = this.raw ? monoBox(t, "out", p.text || "还没有 Task 完成摘要。") : this.renderTimeline(t, p.nodes ?? [], p.on ?? null);
      const transfer = p.topic && p.on == null
        ? h_flex().flex_none().gap(8).items_center()
          .child(action("topic-export", this.exporting ? "正在导出…" : this.exportPath ? "重试导出 Topic" : "导出 Topic", "upload", t,
            (_e, cx) => this.exportTopic(cx, p), { enabled: !this.exporting }))
          .when(Boolean(this.exportPath), (el) => el.child(note(t, this.exportPath))) : null;
      return dialogFrame(t, "timeline", p.title ?? "", [transfer, p.topic && this.renderCommunicationSummary(t, p), this.renderDecisions(t, p), body,
        this.failed && note(t, this.failed, t.ansi1)],
        [dialogButton("close", "关闭", t, close, "primary")], close, modes);
    }
    if (p.role === "bgtask") {
      const z = S(), task = p.task ?? {}, running = task.status === "running", pad = (n) => String(n).padStart(2, "0");
      const when = (ms) => { const d = new Date(ms); return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`; };
      const words = { running: "运行中", completed: "已完成", failed: "失败", killed: "已停止", stopped: "已停止", lost: "失联" };
      const colors = { running: t.working, completed: t.done, failed: t.ansi1, killed: t.ansi3, stopped: t.ansi3, lost: t.muted };
      const kinds = { shell: "后台命令", monitor: "后台监视", agent: "后台子任务" };
      const facts = [kinds[task.kind] ?? "后台任务", task.started && `开始 ${when(task.started)}`,
        task.started && `${running ? "已运行" : "用时"} ${fmtDur((task.ended || Date.now()) - task.started)}`].filter(Boolean);
      const head = v_flex().flex_none().gap(8)
        .child(h_flex().gap(8).items_center()
          .child(h_flex().h(20).px(8).flex_none().items_center().gap(5).rounded(10).bg(t.selected)
            .child(running ? icon("ring", 10, t.working).spin(1400) : div().size(6).rounded(3).bg(colors[task.status] ?? t.muted))
            .child(div().text_size(z.label).text_color(colors[task.status] ?? t.muted).child(words[task.status] ?? task.status ?? "")))
          .child(div().text_size(z.small).text_color(t.muted).child(facts.join(" · "))))
        .when(Boolean(task.summary) && !running, (el) => el.child(div().text_size(z.small).text_color(t.foreground).child(task.summary)));
      // Command, processes and output as one document, so the dialog scrolls once instead of splitting its height.
      const fence = (text) => `~~~~\n${String(text).replace(/~{4,}/g, "~~~")}\n~~~~`;
      const out = this.outText === undefined ? "正在读取…" : this.outText ? fence(this.outText.split("\n").slice(running ? -80 : -400).join("\n")) : "没有输出。";
      const doc = [task.command && `### 命令\n\n${fence(task.command)}`,
        running && `### 进程\n\n${this.live ? liveMarkdown(task, this.live).replace(/\n\*\*输出\*\*[\s\S]*$/, "") : "正在读取它的进程…"}`,
        `### ${running ? "最近输出" : "输出"}\n\n${out}`].filter(Boolean).join("\n\n");
      const body = [head, div().id("bg-doc").flex_1().min_h(0).overflow_y_scrollbar().px(16).py(12).rounded(8).border_1().border_color(t.border).bg(t.background)
        .text_size(z.body).text_color(t.foreground).child(TextView.markdown("bg-doc-view", doc).selectable(true))];
      const stamp = running ? h_flex().flex_none().gap(6).items_center().text_size(z.small).text_color(t.muted)
        .child(icon("ring", 11, t.working).spin(1400)).child(`实时 · 每 ${LIVE_POLL / 1000} 秒刷新`) : null;
      return dialogFrame(t, "bgtask", p.title ?? "后台任务", body, [dialogButton("close", "关闭", t, close, "primary")], close, stamp);
    }
    if (p.role === "handoff") {
      const agent = (agents() ?? []).find((a) => a.address === p.address) ?? null;
      const problem = !agent ? `${p.name} 已经不在运行了，什么都没发。` : agent.status === "blocked" ? `${p.name} 正在等一个确认，先处理它。` : this.failed;
      const go = (_e, cx) => {
        if (problem || this.sending) return;
        this.sending = true; cx.notify();
        cx.spawn(async (cx) => {
          const r = await hc(["send", p.address, p.text]).catch((e) => ({ code: 1, stderr: String(e?.message ?? e) }));
          if (r.code === 0) { close(); goTo(p.address, null); return; }
          this.sending = false; this.failed = (r.stderr || r.stdout || "发送失败").trim().split("\n").pop(); cx.notify();
        });
      };
      return dialogFrame(t, "handoff", "问主 agent？", [
        note(t, `把这条消息发给主 agent ${p.name}（${p.address}），由它决定怎么做；其他什么都不变。`),
        monoBox(t, "msg", p.text ?? ""),
        problem && note(t, problem, t.ansi1),
      ], [dialogButton("cancel", "取消", t, close), dialogButton("go", this.sending ? "发送中…" : "发送", t, go, "primary", !problem && !this.sending)], close);
    }
    if (p.role === "call-cleanup") {
      const go = (_e, cx) => {
        if (this.sending) return;
        this.sending = true; cx.notify();
        cx.spawn(async (cx) => {
          const r = await topicCmd(io(p.on ?? null), p.hd, ["cleanup", "--run", p.dir, "--call", p.call])
            .catch((e) => ({ ok: false, out: String(e?.message ?? e) }));
          if (r.ok) { close(); return; }
          this.sending = false; this.failed = commandError(r.out); cx.notify();
        });
      };
      return dialogFrame(t, "cleanup", `清理 ${p.name}？`, [
        note(t, `停下 ${p.name}（${p.address}）并关掉它的终端。它的 meta.json、任务文件和回报都保留，运行的记录不会丢。`, t.foreground),
        note(t, "不会通知主 agent，它会看到这个子 agent 已经不在了。"),
        this.failed && note(t, this.failed, t.ansi1),
      ], [dialogButton("cancel", "取消", t, close), dialogButton("go", this.sending ? "正在停止…" : "清理", t, go, "danger", !this.sending)], close);
    }
    if (p.role === "handover") {
      const pick = this.pick ?? "codex", label = agentLabel(pick), weak = AGENTS[pick]?.isolation === "weak";
      const choice = (a) => h_flex().id(`to-${a}`).h(26).px(12).items_center().rounded(5).text_size(S().small)
        .bg(pick === a ? t.raised : t.popover).text_color(pick === a ? t.foreground : t.muted).cursor_pointer()
        .on_click((_e, cx) => { this.pick = a; cx.notify(); })
        .child(agentLabel(a) + (a === p.agent ? "（新 session）" : ""));
      const picker = h_flex().flex_none().p(2).gap(2).rounded(7).border_1().border_color(t.border).children(Object.keys(AGENTS).map(choice));
      const go = (_e, cx) => {
        if (this.sending) return;
        this.sending = true; this.failed = null; cx.notify();
        cx.spawn(async (cx) => {
          const r = await handOver(io(p.on ?? null), p.run ?? {}, { call: p.call, hd: p.run?.hd }, pick)
            .catch((e) => ({ ok: false, text: String(e?.message ?? e) }));
          if (r.ok) { close(); return; }
          this.sending = false; this.failed = (r.text || "hd_dispatch.py 运行失败").split("\n").slice(-2).join(" "); cx.notify();
        });
      };
      return dialogFrame(t, "handover", `移交 ${p.name}？`, [
        h_flex().gap(10).items_center().text_size(S().body).text_color(t.foreground).child("交给").child(picker),
        note(t, p.live
          ? `停下 ${p.name}：给它最多 3 分钟写交接说明，然后关掉它的终端。${p.mode !== "read" ? "先给它的 worktree 存一个快照，里面的改动不会撤销。" : ""}`
          : `${p.name} 的终端已关闭；把它留下的东西（session 日志、屏幕、回报${p.mode !== "read" ? "、worktree 快照" : ""}）打包。`, t.foreground),
        note(t, `然后 ${label} 在同一个目录里接着做同一个任务、写同一份回报，算第 ${(p.round ?? 1) + 1} 轮，开始前先读交接包。`, t.foreground),
        weak && note(t, `${label} 在这里没有沙箱：只靠任务文件里的规定让它待在自己的目录里。`, t.ansi3),
        note(t, p.parentLive ? "会通知主 agent，它照常收回报。"
          : "主 agent 不在运行，不会通知任何人。"),
        note(t, `日志：${p.log}`),
        this.failed && note(t, this.failed, t.ansi1),
      ], [dialogButton("cancel", "取消", t, close), dialogButton("go", this.sending ? "正在启动…" : `移交给 ${label}`, t, go, "primary", !this.sending)], close);
    }
    if (p.role === "decide") return this.renderDecide(t, p, close);
    if (p.role === "tidy") return this.renderTidy(t, p, close);
    if (p.role === "models") return this.renderModels(t, p, close);
    if (p.role === "purge" || p.role === "delete") return this.renderPurge(t, p, close);
    if (p.role === "control") {
      const run = p.run ?? {}, op = p.op;
      const choice = p.abandon && op === "stop" ? (() => {
        const seg = (id, label, value) => h_flex().id(id).h(24).px(10).items_center().rounded(5).text_size(S().small)
          .bg(this.mode === value ? t.raised : t.popover).text_color(this.mode === value ? t.foreground : t.muted).cursor_pointer()
          .on_click((_e, cx) => { this.mode = value; this.failed = null; this.failureCode = null; cx.notify(); }).child(label);
        return h_flex().flex_none().p(2).gap(2).rounded(7).border_1().border_color(t.border)
          .child(seg("mode-stop", "终止", "stop")).child(seg("mode-abandon", "放弃", "abandon"));
      })() : null;
      if (choice && this.mode === "abandon") return this.renderAbandon(t, { ...p.abandon, on: p.on }, close, choice);
      const list = (names) => names?.length ? names.join("、") : "无";
      const text = p.topic ? {
        pause: [
          "暂停整个 Topic，并挂起下列 Task 中正在工作的子 agent；已有回报和 session 保留。",
          "Topic 暂停期间不能继续单个 Task，也不能派发新的 Task。继续 Topic 后，仅恢复这次暂停的运行。",
        ],
        resume: [
          "继续整个 Topic，恢复因 Topic 暂停而挂起的 Task；原先单独暂停的 Task 保持暂停。",
          "队列中的请求会在负责人空闲时自动送达。",
        ],
        stop: [
          "终止整个 Topic：撤销尚未确认的 Task 和 Backlog 请求，并终止下列尚未结束的 Task。",
          "子 agent 最多有 3 分钟记录进度，然后关闭终端；worktree 和运行记录保留。各 Task 的总结写入 stop.md。",
        ],
      }[op] ?? [] : {
        pause: [
          `给正在干活的子 agent（${list(p.working)}）按下停止键。它们的 Codex session 会保留，继续时从停下的地方接着做。`,
          "已经做完这一轮的子 agent 保持原样。继续之前，主 agent 不能派发或发消息，它的等待也不会报回任何东西。",
        ],
        resume: [
          `让挂起的子 agent（${list(p.held)}）接着做任务，不重做已经做完的部分。之后运行照常进行，主 agent 照常收回报。`,
        ],
        retire: [
          `彻底结束 ${run.id}：不再有人接手它的交接包。${p.open?.length ? `关掉还开着的子 agent 终端（${list(p.open)}），回报保留。` : "没有开着的子 agent 终端。"}`,
          "在 state.json 里标记为已结束并归档。交接包、回报和 worktree 都保留；取消归档就能再看到它，再往里派发就会接着做。",
          p.working?.length ? `${list(p.working)} 还在干活：等它们停下才能收尾。` : "不会通知主 agent。",
        ],
        stop: [
          `让所有还没交出合格回报的子 agent（${list([...(p.working ?? []), ...(p.held ?? []), ...(p.settled ?? [])])}）停下，把已经做完的写进回报，最多给 3 分钟，然后关掉它们的终端。worktree 和运行目录都保留。`,
          p.parentLive ? "然后主 agent 拿到 stop.md，总结哪些做完了、哪些没做完，再问你下一步怎么办。你决定之前它不会派发任何东西。"
            : "主 agent 不在运行，不会通知任何人；总结在 stop.md 里。",
          ...(p.abandon ? ["Task 仍然保留，之后可以接着做。确定不再做了，切到“放弃”。"] : []),
        ],
      }[op] ?? [];
      const name = p.topic?.title ?? run.id;
      const title = { pause: `暂停 ${name}？`, resume: `继续 ${name}？`, stop: `终止 ${name}？`, retire: `收尾 ${name}？` }[op] ?? "";
      const label = { pause: "暂停", resume: "继续", stop: p.topic ? "终止 Topic" : "终止运行", retire: "收尾" }[op];
      const go = (_e, cx) => {
        if (this.sending) return;
        if (!this.requireSource(cx, p)) return;
        const key = beginOp(p.on, operationTopic(p), op);
        if (!key) return;
        this.sending = true; this.failed = null; cx.notify();
        cx.spawn(async (cx) => {
          const r = await (p.topic
            ? topicCmd(io(p.on ?? null), p.hd, ["topic", op, "--repo", sourceRepo(p), "--topic", p.topic.id]).then((res) => ({ ok: res.ok, text: res.out }))
            : controlRun(io(p.on ?? null), run, op)).catch((e) => ({ ok: false, text: String(e?.message ?? e) }));
          const done = r.ok && !/RUN_CONTROL=|RUN_STOPPING/.test(r.text);
          endOp(key, done);
          if (done) { close(); return; }
          this.sending = false;
          this.failed = r.ok ? `什么都没做：${r.text.split("\n").pop()}` : (r.text || "hd_dispatch.py 运行失败").split("\n").slice(-2).join(" ");
          cx.notify();
        });
      };
      return dialogFrame(t, "control", choice ? `结束 ${p.abandon.task.title}？` : title, [
        ...text.map((x, i) => note(t, x, i === 0 ? t.foreground : t.muted)),
        this.affectedTasks(t, p),
        this.failed && note(t, this.failed, t.ansi1),
      ], [dialogButton("cancel", "取消", t, close),
        dialogButton("go", this.sending ? "处理中…" : label, t, go, op === "stop" ? "danger" : "primary", !this.sending)], close, choice);
    }
    return div();
  }
}
