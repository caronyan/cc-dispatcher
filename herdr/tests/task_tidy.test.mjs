import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import vm from "node:vm";
import * as model from "../cc-dispatch/mods/cc-dispatch/model.js";
import * as loader from "../cc-dispatch/mods/cc-dispatch/loader.js";
import * as bg from "../cc-dispatch/mods/cc-dispatch/bg.js";
import * as stats from "../cc-dispatch/mods/cc-dispatch/stats.js";

const metaDefaults = {
  card: null, mode: "", effort: "", round: 1, address: null, parent: null, session: null,
  space: null, claude_cwd: null, dispatcher_agent: null, mains: [], title: "", dir: "",
  workdir: "", report: "", schema: "", started_at: 0, hd: null, agent: "codex",
  claude_sessions: [], tidied: null, acked: null, role: null, model: null, fallback: null,
  open: true, failure: null, tidy_failed: null,
};

const plain = (value) => JSON.parse(JSON.stringify(value));
const colors = { foreground: "white", muted: "grey", ansi1: "red", ansi2: "green", ansi3: "yellow" };
const valueOf = (args, flag) => args[args.indexOf(flag) + 1];
const taskKey = (topic) => `${model.topicKey(topic)}|${topic.tasks[0].id}`;
const tidied = { at: 100, kind: "merged", worktree: "/wt/T1", branch: "cc/dev-one/T1" };
const tidyCall = (call = "T1", extra = {}) => ({
  call, name: `dev-${call}`, title: `卡片 ${call}`, kind: "merged", terminal: true,
  worktree: `/wt/${call}`, branch: `cc/dev-one/${call}`, refs: [], temp: `/tmp/cc-dispatch/tag/${call}`, ...extra,
});
const plan = (extra = {}) => ({
  plan: "1111111111111111", run: "/one/.cc-dispatch/dev-one", title: "Task 标题",
  tidy: [tidyCall(), tidyCall("check", { title: "只读复核", kind: "read", worktree: null, branch: null })],
  keep: [
    { call: "T3", name: "dev-T3", title: "尚未合入", reason: "unmerged", text: "已完成，改动还没合进集成分支" },
    { call: "working", name: "dev-working", title: "正在实现", reason: "working", text: "还在工作" },
  ],
  unmerged: ["T3"], main: { address: "t-main" }, blocked: [], ...extra,
});
const cleanJSON = (value) => JSON.stringify({ plan: value?.plan,
  scope: { kind: ["tidy"], repo: [], run: [value?.run], topic: [] },
  kinds: { tidy: value && { ...value, plan: "aaaaaaaaaaaaaaaa" } } });

function snapshot({ repo = "/one", topicId = "A", taskId = "k1", runId = "dev-one", metas = [{}], cards = {} } = {}) {
  const dir = `${repo}/.cc-dispatch/${runId}`, states = { [dir]: { topic: topicId, task: taskId, title: "Task 标题", tasks: cards } };
  const entries = metas.map((extra, index) => {
    const call = extra.call ?? `T${index + 1}`;
    return { path: `${dir}/agents/${call}/meta.json`, meta: {
      ...metaDefaults, call, name: `dev-${call}`, title: `卡片 ${call}`, mode: "write", round: 1,
      open: false, report_check: "ok", report: `/tmp/cc-dispatch/tag/${call}/report.json`,
      dir: `/wt/${call}`, agent_dir: `${dir}/agents/${call}`, parent: "t-main", space: "space", ...extra,
    } };
  });
  const runs = model.buildRuns(entries, [], {}, {}, {}, states);
  const topics = model.buildTopics(runs, model.parseTopics(`\n${model.TOPIC_SEP}${repo}/.cc-dispatch/topics/${topicId}/topic.json\n${JSON.stringify({
    id: topicId, title: "Topic 标题", owner: { space: "space" },
    tasks: { [taskId]: { title: "Task 标题", kind: "dev", run: runId } },
  })}`), states);
  return { runs, topics, states, error: null };
}

function node() {
  const target = { attrs: {}, nodes: [] };
  const proxy = new Proxy(target, { get: (value, key) => key in value ? value[key] : (...args) => {
    if (["child", "trigger", "content"].includes(key)) value.nodes.push(args[0]);
    else if (key === "children") value.nodes.push(...args[0]);
    else if (key === "when") { if (args[0]) args[1](proxy); }
    else value.attrs[key] = args.length ? args[0] : true;
    return proxy;
  } });
  return proxy;
}
const elements = (root) => root && typeof root === "object" ? [root, ...root.nodes.flatMap(elements)] : [];
const texts = (root) => typeof root === "string" ? [root] : root?.nodes?.flatMap(texts) ?? [];
const byId = (root, id) => elements(root).find((el) => el.attrs.id === id);
const click = (root, id, cx) => {
  const el = byId(root, id);
  assert.equal(typeof el?.attrs.on_click, "function", id);
  el.attrs.on_click({}, cx);
};
const deferred = () => {
  let resolve;
  const promise = new Promise((done) => { resolve = done; });
  return { promise, resolve };
};
const source = readFileSync(new URL("../cc-dispatch/mods/cc-dispatch/main.js", import.meta.url), "utf8")
  .replace(/^import .*;\n/gm, "").replace("export default class Dispatch", "class Dispatch");

function harness(initial = snapshot()) {
  let props = { role: "panel" }, data = initial, respond = null;
  const calls = [], scripts = [], overlays = [], closed = [], pending = new Set(), files = new Map(), reads = [], diffs = [];
  const context = vm.createContext({
    ...model, ...loader, ...bg, ...stats, View: class {},
    div: node, h_flex: node, v_flex: node, svg: node, image: node, TextView: { markdown: node },
    Popover: { new: () => node() }, ScrollHandle: { new: () => ({ scroll_to_item() {} }) },
    settings: () => ({}), theme: () => colors, blockProps: () => props,
    spaces: () => [{ id: "space", active: true, folder: "/one" }], focused: () => null,
    agents: () => [], terminals: () => [], layout: () => null, checking: () => true,
    findRepo: async (_files, folder) => folder, knownRoots: async () => ["/one/.cc-dispatch", "/two/.cc-dispatch"],
    loadRuns: async () => data, loadPurgeRequest: async () => ({ request: null, error: null }), knownAgents: async () => [],
    loadDiff: async (_files, c) => { diffs.push(c.key); return "worktree changes"; },
    readTextFile: async (path) => { reads.push(path); return files.get(path) ?? null; },
    openOverlay: (p) => overlays.push(plain(p)), closeOverlay: (id) => closed.push(id),
    exec: async (program, argv, options) => {
      const entry = { program, args: Array.from(argv).slice(3), on: options.on, script: argv[1] };
      scripts.push(entry);
      if (entry.args[1] !== "clean") return { code: 0, stdout: entry.args.filter((path) => files.has(path)).join("\n") };
      calls.push(entry);
      const reply = respond && await respond(entry);
      if (reply) return reply;
      return entry.args[2] === "plan"
        ? { code: 0, stdout: cleanJSON(plan({ run: valueOf(entry.args, "--run") })) }
        : { code: 0, stdout: "TIDIED=2\nTIDIED_CALLS=T1,check\nKEPT=2\nUNMERGED=T3\nNOTIFIED=t-main" };
    },
  });
  vm.runInContext(`${source}\nglobalThis.Dispatch = Dispatch;`, context);
  const cx = { notify() {}, stop_propagation() {}, sleep: async () => {}, timer: { every() {} },
    spawn(fn) {
      const promise = Promise.resolve().then(() => fn(cx));
      pending.add(promise);
      promise.then(() => pending.delete(promise), () => {});
    } };
  const init = (p) => {
    props = p;
    const view = new context.Dispatch();
    view.init({}, cx);
    return view;
  };
  const panel = (on = null) => {
    const view = init({ role: "panel" });
    Object.assign(view, { ctx: { on, folder: "/one" }, ctxKey: `${on}|/one`, place: `${on}|/one`,
      repo: "/one", runs: data.runs, topics: data.topics, states: data.states,
      refreshStats() {}, refreshQuota() {}, refreshPrograms() {} });
    view.rebuildDerived();
    return view;
  };
  return {
    context, cx, calls, scripts, overlays, closed, files, reads, diffs, panel, dialog: init,
    render(view, p) { props = p; return view.renderDialog(); },
    respond(fn) { respond = fn; }, setData(value) { data = value; },
    async flush() { for (let i = 0; i < 40; i++) await Promise.resolve(); },
    async drain() { while (pending.size) await Promise.all([...pending]); },
  };
}
const argsOf = (h, verb) => h.calls.filter((call) => call.args[2] === verb);
async function openTidy(h, panel, target = panel.topics[0]) {
  panel.openTidy(target, target.tasks[0]);
  const p = h.overlays.at(-1).props, view = h.dialog(p);
  await h.drain();
  return { p, view, root: () => h.render(view, p) };
}
const taskRoot = (panel, topic = panel.topics[0]) => {
  panel.fold.set(taskKey(topic), false);
  return panel.renderTask(colors, topic, topic.tasks[0]);
};

test("tidy previews validate the full contract before confirmation", () => {
  assert.deepEqual(model.parseTidyPlan(cleanJSON(plan())), plan());
  assert.ok(model.parseTidyPlan(cleanJSON(plan({ main: { address: null } }))));
  for (const sessions of [[], [{ agent: "codex", id: "legacy", files: 3 }], null, "ignored legacy field"]) {
    const legacy = plan({ tidy: [tidyCall("T1", { sessions })] });
    assert.deepEqual(model.parseTidyPlan(cleanJSON(legacy)), legacy);
  }
  for (const value of [null, [], {}, plan({ plan: "old" }), plan({ run: "relative" }),
    plan({ tidy: [{ ...tidyCall(), terminal: "true" }] }), plan({ tidy: [tidyCall(), tidyCall()] }),
    plan({ tidy: [tidyCall("T1", { worktree: false })] }), plan({ tidy: [tidyCall("T1", { refs: null })] }),
    plan({ keep: [{ call: "T3", reason: "unmerged" }] }), plan({ unmerged: [] }),
    plan({ unmerged: ["missing"] }), plan({ main: {} })]) {
    assert.equal(model.parseTidyPlan(cleanJSON(value)), null, JSON.stringify(value));
  }
});

test("call models expose tidy metadata without changing run counts or historical totals", () => {
  const before = snapshot({ metas: [{}, { call: "check", mode: "read" }] }).runs[0];
  const after = snapshot({ metas: [{ tidied }, { call: "check", mode: "read", tidy_failed: ["session: locked"] }] }).runs[0];
  assert.deepEqual(Object.fromEntries(after.calls.map((c) => [c.call, [c.tidied, c.tidyFailed]])),
    { T1: [tidied, null], check: [null, ["session: locked"]] });
  assert.deepEqual([after.calls.length, after.counts, after.helpersLive], [before.calls.length, before.counts, before.helpersLive]);
  assert.equal(model.buildCall({ ...metaDefaults, call: "a", name: "a", tidy_failed: "damaged" }, after.dir, []).tidyFailed, null);
  const usage = Object.fromEntries(after.calls.map((c) => [c.key, { tokens: { input: 10, output: 5 } }]));
  assert.equal(stats.runTotals(after, usage).tokens.total, 30);
  assert.deepEqual(stats.runTotals(after, usage), stats.runTotals(before, usage));
});

test("Task title offers tidy only for an untidied helper whose terminal is settled", () => {
  const h = harness(), panel = h.panel(), topic = panel.topics[0], run = topic.tasks[0].run, c = run.calls[0];
  const cases = [
    [{}, true], [{ state: "finished" }, true], [{ state: "live", status: "done" }, true],
    [{ state: "live", status: "idle" }, true], [{ tidied }, false],
    [{ tidied, tidyFailed: ["worktree: locked"] }, true],
    [{ state: "live", status: "working" }, false], [{ state: "live", status: "blocked" }, false],
    [{ state: "live", status: "error" }, false], [{ state: "live", status: null }, false],
    [{ state: "unknown" }, false], [{ state: "live", status: "done", retry: "capacity 1/4" }, false],
    [{ state: "live", status: "done", offline: true }, false], [{ handingTo: "claude" }, false],
  ];
  for (const [extra, visible] of cases) {
    run.calls = [{ ...c, ...extra }];
    assert.equal(Boolean(byId(taskRoot(panel), `tidy-${taskKey(topic)}`)), visible, JSON.stringify(extra));
  }
  run.calls = [c];
  for (const state of ["deleting", "stopping"]) {
    run.control = { state };
    assert.equal(byId(taskRoot(panel), `tidy-${taskKey(topic)}`), undefined);
  }
  run.control = null; topic.deleting = true;
  assert.equal(byId(taskRoot(panel), `tidy-${taskKey(topic)}`), undefined);
  topic.deleting = false;
  click(taskRoot(panel), `tidy-${taskKey(topic)}`, h.cx);
  assert.equal(h.overlays.at(-1).props.role, "tidy");
});

test("tidy preview shows titles, retained reasons and the main agent follow-up", async () => {
  const h = harness(), panel = h.panel("remote"), d = await openTidy(h, panel);
  const text = texts(d.root()).join("\n");
  for (const word of ["将整理 2 个子 agent", "卡片 T1", "只读复核", "保留 2 个",
    "尚未合入：已完成，改动还没合进集成分支", "正在实现：还在工作", "确认后会请主 agent 验收合并后自己整理",
    "会关闭终端，删除专用 worktree、分支、快照引用和临时文件", "回报和 session 都保留", "session 在删除 Topic 时一并删除"]) {
    assert.ok(text.includes(word), word);
  }
  assert.doesNotMatch(text, /删除会话|删除 session/i);
  assert.deepEqual(argsOf(h, "plan").map((c) => [c.on, c.args.slice(1)]),
    [["remote", ["clean", "plan", "--kind", "tidy", "--run", d.p.run.dir, "--json"]]]);
  assert.equal(typeof byId(d.root(), "go").attrs.on_click, "function");
});

test("zero tidy calls keep confirmation disabled even when unmerged cards remain", async () => {
  const h = harness(), panel = h.panel();
  h.respond(() => ({ code: 0, stdout: cleanJSON(plan({ tidy: [] })) }));
  const d = await openTidy(h, panel);
  assert.match(texts(d.root()).join("\n"), /将整理 0 个子 agent/);
  assert.equal(byId(d.root(), "go").attrs.on_click, undefined);
  d.view.runTidy(h.cx, d.p); await h.drain();
  assert.equal(argsOf(h, "run").length, 0);
});

test("clean tidy blocks confirmation with the migration reason even without a per-run plan", async () => {
  const h = harness(), panel = h.panel();
  const envelope = JSON.parse(cleanJSON(plan()));
  envelope.kinds.tidy = { runs: [], tidy: [], keep: [], unmerged: [], blocked: "先迁移 /two" };
  h.respond(() => ({ code: 0, stdout: JSON.stringify(envelope) }));
  const d = await openTidy(h, panel);
  assert.ok(texts(d.root()).includes("先迁移 /two"));
  assert.equal(byId(d.root(), "go").attrs.on_click, undefined);
  d.view.runTidy(h.cx, d.p); await h.drain();
  assert.equal(argsOf(h, "run").length, 0);
});

test("unreadable, incomplete or wrong-run previews cannot execute", async () => {
  for (const stdout of ["{broken", "{}", cleanJSON(plan({ run: "/two/.cc-dispatch/dev-one" }))]) {
    const h = harness(), panel = h.panel();
    h.respond(() => ({ code: 0, stdout }));
    const d = await openTidy(h, panel);
    assert.match(texts(d.root()).join("\n"), /预览格式或来源不正确/);
    assert.equal(byId(d.root(), "go").attrs.on_click, undefined);
    d.view.runTidy(h.cx, d.p); await h.drain();
    assert.equal(argsOf(h, "run").length, 0);
  }
  const h = harness(), panel = h.panel();
  panel.openTidy(panel.topics[0], panel.topics[0].tasks[0]);
  const p = { ...h.overlays.at(-1).props, repo: "/wrong" }, d = h.dialog(p);
  await h.drain();
  assert.match(texts(h.render(d, p)).join("\n"), /来源与操作仓库不一致/);
  assert.equal(h.calls.length, 0);
});

test("confirmation uses the preview id and locks duplicate dialogs, controls and readback by machine", async () => {
  const h = harness(), panel = h.panel(), remote = h.panel("remote"), topic = panel.topics[0];
  const d = await openTidy(h, panel), duplicate = await openTidy(h, panel);
  const waiting = deferred();
  h.respond(({ args }) => args[2] === "run" ? waiting.promise : null);
  click(d.root(), "go", h.cx);
  d.view.runTidy(h.cx, d.p); d.view.refreshTidy(h.cx, d.p);
  assert.equal(panel.pendingOf(topic, topic.tasks[0]).label, "正在整理…");
  assert.ok(panel.pendingOf({ id: topic.tasks[0].run.dir, runs: [topic.tasks[0].run] }));
  assert.equal(remote.pendingOf(topic, topic.tasks[0]), null);
  assert.equal(byId(taskRoot(panel), `tidy-${taskKey(topic)}`), undefined);
  assert.equal(byId(duplicate.root(), "go").attrs.on_click, undefined);
  duplicate.view.runTidy(h.cx, duplicate.p);
  click(d.root(), "x", h.cx);
  assert.equal(h.closed.length, 0, "the running operation stays visible");
  await h.flush();
  assert.equal(argsOf(h, "run").length, 1);
  assert.equal(argsOf(h, "plan").length, 2);
  assert.deepEqual(argsOf(h, "run")[0].args.slice(1),
    ["clean", "run", "--kind", "tidy", "--run", d.p.run.dir, "--plan", "1111111111111111"]);
  waiting.resolve({ code: 0, stdout: "TIDIED=2\nNOTIFIED=t-main" }); await h.drain();
  assert.match(texts(d.root()).join("\n"), /已整理 2 个子 agent/);
  assert.match(texts(d.root()).join("\n"), /已请主 agent 验收合并/);
  assert.ok(panel.pendingOf(topic, topic.tasks[0]).doneAt != null);
  remote.refresh(h.cx); await h.drain();
  assert.ok(panel.pendingOf(topic, topic.tasks[0]));
  h.setData(snapshot({ metas: [{ tidied }] }));
  panel.refresh(h.cx); await h.drain();
  assert.equal(panel.pendingOf(topic, topic.tasks[0]), null);
  assert.equal(byId(taskRoot(panel), `tidy-${taskKey(topic)}`), undefined);
});

test("PLAN_CHANGED refreshes the preview and requires another confirmation", async () => {
  const h = harness(), panel = h.panel();
  let generation = 1;
  h.respond(({ args }) => {
    if (args[2] === "plan") return { code: 0, stdout: cleanJSON(plan({ plan: String(generation).repeat(16) })) };
    if (args[2] === "run" && generation === 1) {
      generation++;
      return { code: 3, stdout: "PLAN=2222222222222222\nFAILURE=PLAN_CHANGED" };
    }
    return null;
  });
  const d = await openTidy(h, panel);
  click(d.root(), "go", h.cx); await h.drain();
  assert.equal(argsOf(h, "run").length, 1);
  assert.equal(argsOf(h, "plan").length, 2);
  assert.match(texts(d.root()).join("\n"), /内容有变化，请再确认/);
  assert.equal(panel.pendingOf(panel.topics[0], panel.topics[0].tasks[0]), null);
  click(d.root(), "go", h.cx); await h.drain();
  assert.equal(valueOf(argsOf(h, "run")[1].args, "--plan"), "2222222222222222");
  assert.ok(byId(d.root(), "tidy-result"));
});

for (const [name, code, stdout, expected] of [
  ["partial cleanup", 3, "TIDIED=1\nFAILED=T3\tworktree: locked\nTIDY_PARTIAL=1\nNOTIFY=skipped\t主 agent 正忙", ["已整理 1 个", "失败 1 项", "T3 · worktree: locked", "主 agent 正忙"]],
  ["notification skipped", 0, "TIDIED=2\nNOTIFY=skipped\t输入框有未发送文字", ["已整理 2 个", "失败 0 项", "输入框有未发送文字"]],
  ["identity refusal", 3, "FAILURE=NOT_MINE\n请交给当前控制主整理", ["已整理 0 个", "失败 1 项", "NOT_MINE", "请交给当前控制主整理"]],
  ["other failure", 3, "FAILURE=TOPIC_STOPPING\nTopic 正在终止", ["失败 1 项", "TOPIC_STOPPING", "Topic 正在终止"]],
  ["missing count", 0, "", ["失败 1 项", "缺少成功计数"]],
]) {
  test(`${name} shows counts and reasons without executing again`, async () => {
    const h = harness(), panel = h.panel(), d = await openTidy(h, panel);
    h.respond(({ args }) => args[2] === "run" ? { code, stdout } : null);
    click(d.root(), "go", h.cx); await h.drain();
    const text = texts(d.root()).join("\n");
    for (const word of expected) assert.ok(text.includes(word), word);
    assert.match(text, /回报和 session 都保留/);
    assert.match(text, /session 在删除 Topic 时一并删除/);
    assert.doesNotMatch(text, /删除会话|删除 session/i);
    assert.equal(byId(d.root(), "go"), undefined);
    d.view.runTidy(h.cx, d.p); await h.drain();
    assert.equal(argsOf(h, "run").length, 1);
  });
}

test("completed loose calls share a fold scoped by machine, repository, Topic, Task and run", () => {
  const metas = [{ tidied }, { call: "check", mode: "read", tidied: { ...tidied, kind: "read" } },
    { call: "done", mode: "read" }, { call: "T3", tidy_failed: ["worktree: locked"] }];
  const h = harness(snapshot({ metas })), panel = h.panel(), topic = panel.topics[0];
  const root = taskRoot(panel), fold = elements(root).find((el) => el.attrs.id?.startsWith("call-fold-"));
  assert.ok(texts(root).includes("已完成 3 个"));
  assert.ok(!texts(root).some((text) => text.startsWith("已整理 ")));
  assert.ok(byId(root, `call-${topic.runs[0].dir}#T3`));
  assert.equal(byId(root, `call-${topic.runs[0].dir}#T1`), undefined);
  click(root, fold.attrs.id, h.cx);
  assert.ok(byId(taskRoot(panel), `call-${topic.runs[0].dir}#T1`));
  for (const other of [
    snapshot({ repo: "/two", metas }).topics[0], snapshot({ topicId: "B", metas }).topics[0],
    snapshot({ taskId: "k2", metas }).topics[0], snapshot({ runId: "dev-two", metas }).topics[0], { ...topic, on: "remote" },
  ]) {
    const otherRoot = taskRoot(panel, other), otherFold = elements(otherRoot).find((el) => el.attrs.id?.startsWith("call-fold-"));
    assert.notEqual(otherFold.attrs.id, fold.attrs.id);
    assert.equal(byId(otherRoot, `call-${other.runs[0].dir}#T1`), undefined);
  }
  assert.ok(byId(taskRoot(panel, snapshot({ metas }).topics[0]), `call-${topic.runs[0].dir}#T1`));
  click(taskRoot(panel), fold.attrs.id, h.cx);
  assert.equal(byId(taskRoot(panel), `call-${topic.runs[0].dir}#T1`), undefined);
});

test("card calls stay visible while their completed extras fold beneath them", () => {
  const cards = { T1: { status: "merged" }, T2: { status: "accepting" } };
  const metas = [{ tidied }, { call: "T1-check", mode: "read" },
    { call: "diagnostic", card: "T1", mode: "read", tidied },
    { call: "T2" }, { call: "T2-check", mode: "read" }];
  const h = harness(snapshot({ cards, metas })), panel = h.panel(), topic = panel.topics[0];
  const root = taskRoot(panel), dir = topic.runs[0].dir;
  const groups = elements(root).filter((el) => el.attrs.id?.startsWith("call-group-"));
  assert.equal(groups.length, 2);
  assert.ok(byId(groups[0], `call-${dir}#T1`), "the tidied card call remains the group row");
  assert.ok(byId(groups[1], `call-${dir}#T2`));
  assert.ok(texts(groups[0]).includes("另有 2 个复核/诊断"));
  assert.ok(texts(groups[1]).includes("另有 1 个复核/诊断"));
  const folds = groups.map((group) => elements(group).find((el) => el.attrs.id?.startsWith("call-fold-")));
  assert.notEqual(folds[0].attrs.id, folds[1].attrs.id);
  assert.equal(byId(root, `call-${dir}#T1-check`), undefined);
  assert.equal(byId(root, `call-${dir}#diagnostic`), undefined);
  assert.equal(byId(root, `call-${dir}#T2-check`), undefined);
  click(root, folds[0].attrs.id, h.cx);
  const expanded = taskRoot(panel);
  assert.ok(byId(expanded, `call-${dir}#T1-check`));
  assert.ok(byId(expanded, `call-${dir}#diagnostic`));
  assert.equal(byId(expanded, `call-${dir}#T2-check`), undefined);
  assert.equal(byId(expanded, `call-${dir}#diagnostic`).attrs.pl,
    byId(expanded, `call-${dir}#T1`).attrs.pl + 14);
  for (const other of [
    snapshot({ repo: "/two", cards, metas }).topics[0], snapshot({ topicId: "B", cards, metas }).topics[0],
    snapshot({ taskId: "k2", cards, metas }).topics[0], snapshot({ runId: "dev-two", cards, metas }).topics[0],
    { ...topic, on: "remote" },
  ]) {
    panel.states[other.runs[0].dir] ??= { tasks: cards };
    const otherRoot = taskRoot(panel, other);
    assert.equal(byId(otherRoot, `call-${other.runs[0].dir}#T1-check`), undefined);
    const otherFold = elements(otherRoot).find((el) => el.attrs.id?.startsWith("call-fold-"));
    assert.notEqual(otherFold.attrs.id, folds[0].attrs.id);
    assert.ok(texts(otherRoot).includes("另有 2 个复核/诊断"));
  }
  assert.ok(byId(taskRoot(panel, snapshot({ cards, metas }).topics[0]), `call-${dir}#diagnostic`));
});

test("extras reopen by default when work or actionable states appear and refold after completion", () => {
  const cards = { T1: { status: "merged" } };
  const h = harness(snapshot({ cards, metas: [{}, { call: "T1-check", mode: "read" }] }));
  const panel = h.panel(), c = panel.runs[0].calls.find((c) => c.call === "T1-check");
  assert.equal(byId(taskRoot(panel), `call-${c.key}`), undefined);
  for (const extra of [{ state: "live", status: "working" }, { state: "live", status: "blocked" },
    { state: "gone", status: null, tidyFailed: ["worktree: locked"] }]) {
    Object.assign(c, extra);
    assert.ok(byId(taskRoot(panel), `call-${c.key}`), JSON.stringify(extra));
  }
  Object.assign(c, { state: "gone", status: null, tidyFailed: null });
  assert.equal(byId(taskRoot(panel), `call-${c.key}`), undefined);
});

test("a card with only attached calls has one header and absent cards remain undispatched", () => {
  const cards = { T1: { title: "卡片归属", status: "running" }, T2: { title: "待派发", status: "pending" } };
  const h = harness(snapshot({ cards, metas: [{ call: "diagnostic", card: "T1", mode: "read" }] }));
  const panel = h.panel(), root = taskRoot(panel), text = texts(root);
  assert.equal(elements(root).filter((el) => el.attrs.id?.startsWith("call-card-")).length, 1);
  assert.equal(text.filter((word) => word === "T1").length, 1);
  assert.ok(text.includes("卡片归属"));
  assert.ok(text.includes("未派出的卡片"));
  assert.ok(text.includes("T2"));
  assert.equal(byId(root, `call-${panel.runs[0].calls[0].key}`), undefined);
});

for (const mode of ["write", "net"]) {
  test(`tidied ${mode} results read durable reports and earlier rounds without a diff`, async () => {
    const h = harness(snapshot({ cards: { T1: { status: "merged" } },
      metas: [{ call: "T1-diagnostic", mode, round: 2, tidied }] }));
    const panel = h.panel(), c = panel.runs[0].calls[0];
    const kept = `${c.agentDir}/report-r2.json`, earlier = `${c.agentDir}/report-r1.json`;
    h.files.set(kept, '{"summary":"持久回报"}'); h.files.set(earlier, "{}");
    h.files.set(c.reportPath, '{"summary":"临时旧文件"}');
    h.files.set(c.reportPath.replace(/report\.json$/, "report.r1.json"), "{}");
    const root = taskRoot(panel), fold = elements(root).find((el) => el.attrs.id?.startsWith("call-fold-"));
    click(root, fold.attrs.id, h.cx);
    click(taskRoot(panel), `call-${c.key}`, h.cx);
    click(taskRoot(panel), `result-${c.key}`, h.cx); await h.drain();
    const p = h.overlays.at(-1).props;
    assert.match(p.text, /持久回报/);
    assert.ok(p.text.includes(kept) && p.text.includes(earlier));
    assert.doesNotMatch(p.text, /临时旧文件|worktree/);
    assert.deepEqual(h.reads, [kept]);
    assert.deepEqual(h.diffs, []);
    assert.deepEqual(h.scripts[0].args, [earlier]);
    click(panel.renderActions(colors, { ...c, tidied: null }), `result-${c.key}`, h.cx); await h.drain();
    assert.deepEqual(h.diffs, [c.key], "untidied write/net results still read the worktree");
  });
}

test("closing a loading preview discards its late result", async () => {
  const h = harness(), panel = h.panel(), waiting = deferred();
  h.respond(() => waiting.promise);
  panel.openTidy(panel.topics[0], panel.topics[0].tasks[0]);
  const p = h.overlays.at(-1).props, d = h.dialog(p);
  click(h.render(d, p), "cancel", h.cx);
  waiting.resolve({ code: 0, stdout: cleanJSON(plan()) }); await h.drain();
  assert.equal(d.tidyPlan, null);
  assert.equal(h.closed.length, 1);
});

test("tidy plan and run shell calls remove inherited HC_TERMINAL_ID and preserve literal argv", async () => {
  const root = mkdtempSync(join(tmpdir(), "cc-tidy-identity-")), hd = join(root, "hd.py");
  writeFileSync(hd, "import json,os,sys\nprint(json.dumps({'identity':os.environ.get('HC_TERMINAL_ID'),'argv':sys.argv[1:]}))\n");
  const sh = async (script, args) => {
    const r = spawnSync("sh", ["-c", script, "_", ...args], { encoding: "utf8",
      env: { ...process.env, HC_TERMINAL_ID: "inherited-agent" } });
    return { code: r.status, stdout: r.stdout, stderr: r.stderr };
  };
  try {
    for (const args of [
      ["clean", "plan", "--kind", "tidy", "--run", `${root}/Task '$()' \`literal\`\n中文`, "--json"],
      ["clean", "run", "--kind", "tidy", "--run", `${root}/Task '$()' \`literal\`\n中文`, "--plan", "1111111111111111"],
    ]) {
      const r = await loader.topicCmd({ sh }, hd, args);
      assert.equal(r.ok, true, r.out);
      assert.deepEqual(JSON.parse(r.out), { identity: null, argv: args });
    }
  } finally { rmSync(root, { recursive: true, force: true }); }
});

test("clean commands from the panel get the long timeout; other commands keep the default", async () => {
  const seen = [];
  const sh = async (_script, args, timeout) => { seen.push([args[1], timeout]); return { code: 0, stdout: "", stderr: "" }; };
  for (const cmd of ["clean", "topic", "cleanup"]) await loader.topicCmd({ sh }, "/hd.py", [cmd, "plan"]);
  assert.deepEqual(seen, [["clean", loader.LONG_COMMAND_TIMEOUT],
    ["topic", undefined], ["cleanup", undefined]]);
  assert.ok(loader.LONG_COMMAND_TIMEOUT > 30000);
});
