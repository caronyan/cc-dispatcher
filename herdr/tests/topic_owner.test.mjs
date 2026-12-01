import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";
import * as model from "../cc-dispatch/mods/cc-dispatch/model.js";
import * as loader from "../cc-dispatch/mods/cc-dispatch/loader.js";
import * as bg from "../cc-dispatch/mods/cc-dispatch/bg.js";
import * as stats from "../cc-dispatch/mods/cc-dispatch/stats.js";

const owner = { agent: "claude", terminal: "t1", space: "space-a" };
const term = (status = "idle", extra = {}) => ({
  address: "t1", state: "live", program: { key: "claude-code", name: "Claude Code" }, status, ...extra,
});
const programs = [
  { key: "claude-code", name: "Claude Code", icon: "/icons/claude.svg", tint: true, installed: true, run: ["claude"] },
  { key: "codex", name: "Codex", icon: "/icons/codex.png", installed: true, run: ["codex"] },
];
const record = (tasks = {}, extra = {}) => ({
  topic: { id: "A", title: "讨论: A/B", owner, tasks, created_at: 1, ...extra }, backlog: { items: [] },
});
const topicOf = (tasks = {}, extra = {}, runs = [], states = {}) =>
  model.buildTopics(runs, { A: record(tasks, extra) }, states)[0];
const source = readFileSync(new URL("../cc-dispatch/mods/cc-dispatch/main.js", import.meta.url), "utf8")
  .replace(/^import .*;\n/gm, "").replace("export default class Dispatch", "class Dispatch");
const colors = {
  done: "#228844", working: "#cc9900", muted: "#888888", accent: "#3366cc", ansi1: "#dd4422",
  ansi3: "#bb9900", foreground: "#eeeeee", background: "#111111", border: "#444444",
};

function node() {
  const value = { attrs: {}, nodes: [] };
  const proxy = new Proxy(value, { get: (target, key) => key in target ? target[key] : (...args) => {
    if (key === "child") target.nodes.push(args[0]);
    else if (key === "children") target.nodes.push(...args[0]);
    else if (key === "when") { if (args[0]) args[1](proxy); }
    else target.attrs[key] = args.length ? args[0] : true;
    return proxy;
  } });
  return proxy;
}
const elements = (root) => root && typeof root === "object" ? [root, ...root.nodes.flatMap(elements)] : [];
const byId = (root, id) => elements(root).find((element) => element.attrs.id === id);
const texts = (root) => typeof root === "string" ? [root] : root?.nodes.flatMap(texts) ?? [];
const plain = (value) => JSON.parse(JSON.stringify(value));

function harness(initial = {}) {
  let props = initial, terms = [], chosen = "/tmp/讨论-topic.md", reply = () => ({ ok: true, out: "" });
  let screenReply = () => ({ code: 0, stdout: "DRAFT=false\n", stderr: "" });
  let pickReply = () => ({ code: chosen ? 0 : 1, stdout: chosen ? `${chosen}\n` : "", stderr: "" });
  const calls = [], scripts = [], screens = [], reads = [], actions = [], overlays = [], notifications = [], clipboard = [], pending = [], timers = [], files = new Map();
  let closed = 0;
  const cx = {
    notify() {}, stop_propagation() {}, sleep: async () => {},
    spawn(fn) { pending.push(Promise.resolve().then(() => fn(cx))); },
    write_to_clipboard(text) { clipboard.push(text); },
    timer: { every(_ms, fn) { timers.push(fn); }, after() {} },
  };
  const context = vm.createContext({
    ...model, ...loader, ...bg, ...stats,
    View: class {}, div: node, h_flex: node, v_flex: node,
    svg: (path) => node().asset(path), image: (path) => node().asset(path),
    Textarea: { new: node }, TextView: { markdown: node },
    TextareaState: { new: (p) => ({ text: p.value ?? "", value() { return this.text; }, on() {} }) },
    ScrollHandle: { new: () => ({}) }, settings: () => ({}), theme: () => colors,
    blockProps: () => props, agents: () => terms, terminals: () => terms, spaces: () => [{ id: "space-a", active: true }],
    knownAgents: async () => programs, checking: () => false, layout: () => null,
    exec: async (_program, args, options) => {
      if (args.includes("owner-input")) {
        screens.push({ args: Array.from(args), options });
        return screenReply();
      }
      scripts.push({ args: Array.from(args), options });
      return pickReply();
    },
    readTextFile: async (path, options) => { reads.push({ path, options }); return files.get(path) ?? null; },
    topicCmd: async (_files, hd, args) => {
      calls.push({ hd, args: Array.from(args) });
      return reply(Array.from(args));
    },
    run: (name, args) => actions.push({ name, args: plain(args) }),
    openOverlay: (overlay) => overlays.push(plain(overlay)),
    closeOverlay: () => { closed++; },
    notify: (message) => notifications.push(plain(message)),
  });
  vm.runInContext(`${source}\nglobalThis.Dispatch = Dispatch;`, context);
  const drain = async () => { while (pending.length) await Promise.all(pending.splice(0)); };
  const click = async (button) => {
    assert.equal(typeof button?.attrs.on_click, "function", "按钮应可点击");
    button.attrs.on_click({}, cx);
    await drain();
  };
  const startDialog = (p) => {
    props = p;
    const view = new context.Dispatch();
    view.init({}, cx);
    return view;
  };
  const dialog = async (p) => {
    const view = startDialog(p);
    await drain();
    return view;
  };
  const panel = () => Object.assign(new context.Dispatch(), {
    role: "panel", repo: "/r", runs: [], topics: [], states: {}, programs,
    ctx: { on: null, folder: "/r" }, ctxKey: "null|/r", liveKey: "", fold: new Map(), groupFold: new Map(),
    bgMore: new Map(), anchors: new Map(), stats: { runs: {} }, topicControlButtons: () => [], archiveButton: () => [],
    bg: { runs: {}, sessions: {} },
    renderQuota: () => null, shown: () => true, dependencyVersion: 0, pendingVersion: 0, approvalVersion: 0,
  });
  return {
    cx, context, calls, scripts, screens, reads, actions, overlays, notifications, clipboard, files, drain, click, startDialog, dialog, panel,
    get closed() { return closed; },
    setTerms(value) { terms = value; }, setChosen(value) { chosen = value; }, setReply(value) { reply = value; },
    setScreenReply(value) { screenReply = value; }, setPickReply(value) { pickReply = value; },
    async tick() { for (const fn of timers) fn(cx); await drain(); },
  };
}

test("ownerPresence requires the exact live terminal and program, and accepts both status shapes", () => {
  for (const input of [null, {}, { terminal: "t1" }, { agent: "claude" }]) assert.equal(model.ownerPresence(input, [term()]), "absent");
  for (const terms of [
    [], [term("idle", { address: "t2" })], [term("idle", { state: "finished" })],
    [term("idle", { program: { key: "codex" } })], [term("idle", { program: { key: "zsh" } })],
    [term("idle", { foreground: { argv: ["/bin/zsh"] } })], [term("idle", { foreground: { argv: ["vim"] } })],
  ]) assert.equal(model.ownerPresence(owner, terms), "absent", JSON.stringify(terms));
  for (const [state, expected] of [
    ["idle", "idle"], ["done", "idle"], ["working", "busy"], ["blocked", "busy"], ["error", "busy"],
    ["something-new", "online"], [null, "online"],
  ]) for (const status of [state, { state }]) assert.equal(model.ownerPresence(owner, [term(status)]), expected);
  assert.equal(model.ownerPresence({ agent: "codex", terminal: "t1" },
    [term("done", { program: null, foreground: { argv: ["/opt/bin/codex"] } })]), "idle");
});

test("ownerUnfinished follows actual controllers and stored completion, keeping pauses, handoffs and missing runs", () => {
  const path = (id) => `/r/.cc-dispatch/dev-${id}`;
  const controls = {
    [path("owner")]: { state: "paused", owner: "t1" }, [path("other")]: { state: "running", owner: "t2" },
    [path("handoff")]: { state: "handoff", owner: "t1" }, [path("stopped")]: { state: "stopped", owner: "t1" },
    [path("retired")]: { state: "running", owner: "t1", retired: true },
  };
  const states = { ...Object.fromEntries(Object.keys(controls).map((dir) => [dir, {}])), [path("state")]: { finished: 0 } };
  const runs = model.buildRuns([], [], controls, {}, {}, states);
  const topic = topicOf({
    k1: { run: "dev-owner" }, k2: { run: "dev-other" }, k3: { run: "dev-handoff" },
    k4: { run: "dev-stopped" }, k5: { run: "dev-retired" }, k6: { run: "dev-state" },
    k7: { run: "dev-missing" }, k8: { run: "dev-abandoned", abandoned_at: 0 },
    k9: { run: "dev-finished", finished_at: 0 }, k10: {},
  }, {}, runs, states);
  assert.deepEqual(model.ownerUnfinished(topic, runs).map((item) => item.id), ["k1", "k3", "k7"]);
  const fallback = { ...topic, tasks: [{ id: "k1", title: "Fallback", runDir: "/fallback" }] };
  assert.deepEqual(model.ownerUnfinished(fallback, [{ dir: "/fallback", parent: "t2", control: { owner: "t1" } }]),
    [{ id: "k1", title: "Fallback", run: "/fallback" }]);
  assert.deepEqual(model.ownerUnfinished(fallback, [{ dir: "/fallback", parent: "t1", owner: "t2" }]), []);
});

test("Topic metadata and timeline preserve owner changes, notes and imports in time order", () => {
  const ownerChanges = [{ from: owner, to: { agent: "codex", terminal: "t2" }, at: 4, why: "takeover" }];
  const ownerNotes = { file: "/notes/handoff.md", at: 5, state: "ready" };
  const imported = { file: "/imports/old-topic.md", from_title: "原标题", at: 2 };
  const topic = topicOf({ k1: { run: "dev-gone", started_at: 3 }, k2: { created_at: 1 } },
    { owner_changes: ownerChanges, owner_notes: ownerNotes, imported });
  assert.deepEqual([topic.ownerChanges, topic.ownerNotes, topic.imported], [ownerChanges, ownerNotes, imported]);
  assert.equal(topic.updatedAt, 5000);
  assert.deepEqual(model.topicTimeline(topic).map((item) => item.id), ["import", "k1", "owner:0", "k2"]);
  assert.equal(model.topicTimeline(topic)[2].title, "负责人 Claude Code → Codex");
  assert.equal(model.topicTimeline(topic)[0].title, "导入自 原标题");
  const empty = topicOf();
  assert.deepEqual([empty.ownerChanges, empty.ownerNotes, empty.imported], [[], null, null]);
});

test("requests delivered to an earlier owner queue again, while legacy and new-tab deliveries stay delivered", () => {
  for (const [request, expected] of [
    [{ delivered_at: null }, "queued"], [{ delivered_at: 3 }, "delivered"],
    [{ delivered_at: 3, delivered_to: "t2" }, "queued"], [{ delivered_at: 3, delivered_to: "t1" }, "delivered"],
    [{ delivered_at: 3, delivered_to: "t2", target: "new_tab" }, "delivered"],
  ]) {
    const topic = topicOf({ k1: { request: { target: "owner", ...request } } });
    assert.equal(model.requestState(topic.tasks[0], topic), expected);
  }
});

test("owner badge and waiting row remain visible when folded and open the owner dialog", async () => {
  const h = harness(), panel = h.panel();
  const topic = topicOf({ k1: { request: { target: "owner", delivered_at: null } } });
  topic.messages.unacked = 1; topic.pausedAt = 2000;
  panel.fold.set(model.topicKey(topic), true);
  panel.renderAsks = () => node().id("test-asks");
  const root = node().children(panel.renderTopic(colors, topic));
  const text = texts(root).join("\n");
  assert.match(text, /负责人已经不在了，有 1 个请求、1 条留言在等它/);
  const all = elements(root);
  assert.ok(all.indexOf(byId(root, `owner-waiting-${model.topicKey(topic)}`)) < all.indexOf(byId(root, "test-asks")));
  const badge = byId(root, `owner-${model.topicKey(topic)}`);
  assert.equal(badge.attrs.flex_none, true);
  assert.ok(elements(badge).some((element) => element.attrs.asset === programs[0].icon), "程序别名仍能找到图标");
  assert.match(badge.attrs.tooltip, /负责人：Claude Code · 不在.*面板请求、留言和导出讨论/);
  await h.click(badge);
  assert.equal(h.overlays.at(-1).props.role, "owner-takeover");
  assert.equal(h.overlays.at(-1).props.topic.presence, "absent");
  h.setTerms([term()]);
  assert.equal(panel.renderOwnerWaiting(colors, topic), null);
  h.setTerms([]);
  assert.equal(panel.renderOwnerWaiting(colors, topicOf()), null);
  assert.equal(panel.renderOwnerWaiting(colors, { ...topic, implicit: true }), null);
  assert.equal(panel.renderOwnerWaiting(colors, { ...topic, archived: 1 }), null);
  assert.equal(byId(node().children(panel.renderTopic(colors, { ...topic, implicit: true })), `owner-${model.topicKey(topic)}`), undefined);
});

test("owner badges use theme colors for each state and hollow dots only for absent owners", () => {
  const h = harness(), panel = h.panel(), topic = topicOf();
  for (const palette of [colors, { ...colors, done: "#117733", working: "#886600", muted: "#666666", background: "#ffffff" }]) {
    for (const [terms, word, color] of [
      [[term("done")], "空闲", palette.done], [[term({ state: "working" })], "忙", palette.working],
      [[term("unknown")], "在线", palette.muted], [[], "不在", palette.muted],
    ]) {
      h.setTerms(terms);
      const badge = panel.renderOwner(palette, topic), dot = elements(badge).find((element) => element.attrs.size === 6);
      assert.match(badge.attrs.tooltip, new RegExp(`· ${word}。`));
      assert.equal(word === "不在" ? dot.attrs.border_color : dot.attrs.bg, color);
      assert.equal(Boolean(dot.attrs.border), word === "不在");
      assert.equal(elements(badge).some((element) => element.attrs.opacity === 0.5), word === "不在");
    }
  }
});

test("owner dialog refuses active Tasks and each 去交接 opens the corresponding Task takeover", async () => {
  const h = harness(), panel = h.panel();
  const runs = [
    { dir: "/r/.cc-dispatch/dev-one", kind: "dev", calls: [], control: { state: "paused", owner: "t1" } },
    { dir: "/r/.cc-dispatch/fix-two", kind: "fix", calls: [], parent: "t1", control: null },
  ];
  const topic = topicOf({ k1: { run: "dev-one", title: "实现" }, k2: { run: "fix-two", title: "修复" } }, {}, runs);
  panel.runs = runs;
  const p = { role: "owner-takeover", topic: panel.topicProps(topic), programs, repo: "/r" };
  const view = await h.dialog(p), root = view.renderDialog();
  assert.match(texts(root).join(""), /换负责人前先交接这些 Task/);
  assert.equal(byId(root, "copy"), undefined);
  assert.equal(byId(root, "go"), undefined);
  assert.equal(byId(root, "owner-prepare"), undefined);
  await h.click(byId(root, "owner-task-k2"));
  const props = h.overlays.at(-1).props;
  assert.equal(props.role, "takeover"); assert.equal(props.task.id, "k2");
  assert.equal(props.willSwitchOwner, false);
  assert.deepEqual(props.remaining.map((item) => item.id), ["k1"]);
  assert.equal(h.calls.length, 0);
});

test("idle owner requests notes before launching, waits for ready, then passes a force takeover prompt", async () => {
  const h = harness();
  h.setTerms([term({ state: "done" })]);
  const p = { role: "owner-takeover", topic: { ...topicOf(), dir: "/r/.cc-dispatch/topics/A", unfinished: [] },
    programs, repo: "/r", hd: "/hd.py", space: "space-a" };
  const notes = { file: "/r/.cc-dispatch/topics/A/notes/one.md", state: "requested" };
  h.files.set(`${p.topic.dir}/topic.json`, JSON.stringify({ owner, owner_notes: notes }));
  h.setReply(() => ({ ok: true, out: `NOTES=${notes.file}\nSTATE=requested` }));
  const view = await h.dialog(p);
  assert.equal(view.prepare, true);
  await h.click(byId(view.renderDialog(), "go"));
  assert.deepEqual(h.calls[0], { hd: "/hd.py",
    args: ["topic", "notes", "--topic", "A", "--request", "--repo", "/r", "--as-user"] });
  assert.equal(h.actions.length, 0);
  assert.match(texts(view.renderDialog()).join(""), /正在整理…/);
  h.files.set(`${p.topic.dir}/topic.json`, JSON.stringify({ owner, owner_notes: { ...notes, state: "ready" } }));
  await h.tick();
  assert.equal(h.actions.length, 1); assert.equal(h.closed, 1);
  assert.equal(h.actions[0].name, "tab.new");
  assert.deepEqual(h.actions[0].args.argv, ["codex"]);
  const prompt = h.actions[0].args.task;
  assert.match(prompt, /topic takeover --topic A.*--force/);
  assert.match(prompt, /READ/); assert.match(prompt, /topic peers --topic A/); assert.match(prompt, /ask --list --run/);
  assert.match(prompt, /复述.*下一步/);
  await h.tick();
  assert.equal(h.actions.length, 1, "ready 只执行一次");
});

test("the owner dialog confirms empty input once before initially checking preparation", async () => {
  const h = harness(); h.setTerms([term()]);
  h.setScreenReply(() => ({ code: 0, stdout: "DRAFT=false\n", stderr: "" }));
  const p = { role: "owner-takeover", topic: { ...topicOf(), unfinished: [] }, programs, repo: "/r", on: "remote" };
  const view = h.startDialog(p), initial = view.renderDialog();
  assert.equal(view.prepare, false);
  assert.match(texts(initial).join(""), /无法确认负责人输入框是否为空/);
  assert.equal(byId(initial, "owner-prepare").attrs.on_click, undefined);
  assert.equal(byId(initial, "go").attrs.on_click, undefined);
  assert.equal(byId(initial, "copy").attrs.on_click, undefined);
  assert.equal(h.calls.length, 0);
  await h.drain();
  assert.equal(view.prepare, true);
  assert.equal(typeof byId(view.renderDialog(), "owner-prepare").attrs.on_click, "function");
  assert.doesNotMatch(texts(view.renderDialog()).join(""), /无法确认/);
  assert.equal(h.screens.length, 1);
  assert.equal(h.screens[0].args.at(-1), "t1");
  assert.equal(h.screens[0].options.on, "remote");
  await h.tick();
  assert.equal(h.screens.length, 1, "打开时只查一次，渲染和定时器不重复读取输入");
  assert.equal(h.calls.length, 0, "只读查询不发送整理请求");
});

test("a draft leaves preparation unchecked with its reason on the first completed render", async () => {
  const h = harness(); h.setTerms([term()]);
  h.setScreenReply(() => ({ code: 0, stdout: "DRAFT=true\n", stderr: "" }));
  const p = { role: "owner-takeover", topic: { ...topicOf(), unfinished: [] }, programs, repo: "/r" };
  const view = await h.dialog(p), root = view.renderDialog();
  assert.equal(view.prepare, false);
  assert.match(texts(root).join(""), /负责人的输入框里有草稿/);
  assert.equal(byId(root, "owner-prepare").attrs.on_click, undefined);
  assert.equal(h.calls.length, 0, "首次显示草稿原因不必先发送整理请求");
  assert.equal(h.screens.length, 1);
  await h.click(byId(root, "copy"));
  assert.equal(h.calls.length, 0);
  assert.match(h.clipboard[0], /NOTES_PENDING 不阻止这次接手/);
});

test("unreadable or unsupported owner input remains unchecked with the unknown-input reason", async () => {
  for (const [agent, response] of [
    ["claude", () => ({ code: 1, stdout: "DRAFT=false\n" })],
    ["claude", () => ({ code: 0, stdout: "" })],
    ["claude", () => ({ code: 0, stdout: "DRAFT=unknown\n" })],
    ["claude", () => { throw new Error("读取失败"); }],
    ["codex", () => ({ code: 0, stdout: "DRAFT=false\n" })],
  ]) {
    const h = harness(); h.setTerms([term("idle", { program: { key: agent } })]);
    h.setScreenReply(response);
    const p = { role: "owner-takeover", topic: { ...topicOf({}, { owner: { ...owner, agent } }), unfinished: [] },
      programs, repo: "/r" };
    const view = await h.dialog(p), root = view.renderDialog();
    assert.equal(view.prepare, false);
    assert.match(texts(root).join(""), /无法确认负责人输入框是否为空/);
    assert.equal(byId(root, "owner-prepare").attrs.on_click, undefined);
    assert.equal(h.calls.length, 0);
    await h.click(byId(root, "copy"));
    assert.equal(h.calls.length, 0);
    assert.match(h.clipboard[0], /NOTES_PENDING 不阻止这次接手/);
  }
});

test("absent owners and unchecked preparation skip an older pending-notes request in the prompt", async () => {
  for (const present of [false, true]) {
    const h = harness(); h.setTerms(present ? [term()] : []);
    const p = { role: "owner-takeover", programs, repo: "/r", topic: {
      ...topicOf({}, { owner_notes: { file: "/notes/old.md", at: 1, state: "requested" } }), unfinished: [],
    } };
    const view = await h.dialog(p);
    if (present) {
      assert.equal(view.prepare, true);
      await h.click(byId(view.renderDialog(), "owner-prepare"));
    }
    assert.equal(view.prepare, false);
    await h.click(byId(view.renderDialog(), "copy"));
    assert.equal(h.calls.length, 0);
    assert.match(h.clipboard[0], /用户已选择直接交接/);
    assert.match(h.clipboard[0], /已存在的 READ 文件/);
    assert.match(h.clipboard[0], /NOTES_PENDING 不阻止这次接手/);
    assert.doesNotMatch(h.clipboard[0], /先等整理完成|问我是否直接接手/);
    assert.equal(h.clipboard[0].includes("--force"), present);
  }
});

test("waiting can copy immediately with 不等了 and late ready cannot launch again", async () => {
  const h = harness(); h.setTerms([term()]);
  const p = { role: "owner-takeover", topic: { ...topicOf(), dir: "/topics/A", unfinished: [] }, programs, repo: "/r" };
  h.files.set("/topics/A/topic.json", JSON.stringify({ owner, owner_notes: { file: "/notes/one", state: "requested" } }));
  h.setReply(() => ({ ok: true, out: "NOTES=/notes/one\nSTATE=requested" }));
  const view = await h.dialog(p);
  await h.click(byId(view.renderDialog(), "copy"));
  assert.equal(h.clipboard.length, 0);
  await h.click(byId(view.renderDialog(), "owner-skip"));
  assert.equal(h.clipboard.length, 1); assert.equal(h.actions.length, 0);
  assert.match(h.clipboard[0], /用户已选择直接交接/);
  h.files.set("/topics/A/topic.json", JSON.stringify({ owner, owner_notes: { file: "/notes/one", state: "ready" } }));
  await h.tick();
  assert.equal(h.clipboard.length, 1);
});

test("busy or absent owner skips preparation, and draft refusal preserves the modal and agent selection", async () => {
  for (const [terms, expected] of [[[term("working")], /正在忙/], [[], /已经不在/]]) {
    const h = harness(); h.setTerms(terms);
    const p = { role: "owner-takeover", topic: { ...topicOf(), unfinished: [] }, programs, repo: "/r" };
    const view = await h.dialog(p), root = view.renderDialog();
    assert.equal(view.prepare, false);
    assert.equal(Boolean(byId(root, "owner-prepare")), terms.length > 0);
    assert.equal(byId(root, "owner-prepare")?.attrs.on_click, undefined);
    assert.match(texts(root).join(""), expected);
    await h.click(byId(root, "copy"));
    assert.equal(h.calls.length, 0);
    assert.equal(h.clipboard[0].includes("--force"), terms.length > 0);
  }
  const h = harness(); h.setTerms([term()]);
  h.setReply(() => ({ ok: false, out: "FAILURE=NOTES_UNAVAILABLE\nREASON=draft" }));
  const p = { role: "owner-takeover", topic: { ...topicOf(), unfinished: [] }, programs, repo: "/r" };
  const view = await h.dialog(p);
  await h.click(byId(view.renderDialog(), "takeover-to-codex"));
  await h.click(byId(view.renderDialog(), "go"));
  assert.equal(view.pick, "codex"); assert.equal(view.prepare, false); assert.equal(h.closed, 0);
  assert.match(texts(view.renderDialog()).join(""), /输入框里有草稿/);
  assert.equal(h.actions.length, 0);
  await h.click(byId(view.renderDialog(), "go"));
  assert.equal(h.calls.length, 1, "明确选择直接交接后不再请求整理");
  assert.equal(h.actions[0].name, "tab.new");
});

test("closing the notes wait cancels its follow-up even when ready appears later", async () => {
  const h = harness(); h.setTerms([term()]);
  const p = { role: "owner-takeover", topic: { ...topicOf(), dir: "/topics/A", unfinished: [] }, programs, repo: "/r" };
  h.setReply(() => ({ ok: true, out: "NOTES=/notes/one\nSTATE=requested" }));
  h.files.set("/topics/A/topic.json", JSON.stringify({ owner, owner_notes: { file: "/notes/one", state: "requested" } }));
  const view = await h.dialog(p);
  await h.click(byId(view.renderDialog(), "go"));
  await h.click(byId(view.renderDialog(), "cancel"));
  h.files.set("/topics/A/topic.json", JSON.stringify({ owner, owner_notes: { file: "/notes/one", state: "ready" } }));
  await h.tick();
  assert.equal(h.actions.length, 0); assert.equal(h.closed, 1);
});

test("a changed owner during notes preparation keeps the modal and requires a fresh Topic snapshot", async () => {
  const h = harness(); h.setTerms([term()]);
  const p = { role: "owner-takeover", topic: { ...topicOf(), dir: "/topics/A", unfinished: [] }, programs, repo: "/r" };
  h.setReply(() => ({ ok: true, out: "NOTES=/notes/one\nSTATE=requested" }));
  h.files.set("/topics/A/topic.json", JSON.stringify({ owner: { ...owner, terminal: "t2" } }));
  const view = await h.dialog(p);
  await h.click(byId(view.renderDialog(), "go"));
  assert.match(view.failed, /负责人或整理请求已变化/);
  assert.equal(h.actions.length, 0); assert.equal(h.closed, 0);
  assert.equal(byId(view.renderDialog(), "go").attrs.on_click, undefined);
  assert.equal(byId(view.renderDialog(), "copy").attrs.on_click, undefined);
});

test("new unfinished Tasks invalidate the owner snapshot and block further copies or launches", async () => {
  const h = harness(); h.setTerms([term()]);
  h.setReply(() => ({ ok: false, out: "FAILURE=NOTES_UNAVAILABLE\nREASON=tasks" }));
  const p = { role: "owner-takeover", topic: { ...topicOf(), unfinished: [] }, programs, repo: "/r" };
  const view = await h.dialog(p), root = view.renderDialog();
  const go = byId(root, "go"), copy = byId(root, "copy");
  await h.click(go);
  assert.equal(view.ownerStale, true);
  assert.match(texts(view.renderDialog()).join(""), /请关闭弹窗并刷新 Topic.*先交接这些 Task/);
  assert.equal(byId(view.renderDialog(), "go").attrs.on_click, undefined);
  assert.equal(byId(view.renderDialog(), "copy").attrs.on_click, undefined);
  go.attrs.on_click({}, h.cx); copy.attrs.on_click({}, h.cx);
  await h.drain();
  assert.equal(h.calls.length, 1, "旧按钮回调也不能绕过快照失效状态");
  assert.equal(h.actions.length, 0); assert.equal(h.clipboard.length, 0); assert.equal(h.closed, 0);
});

test("Task takeover states whether it also switches owner, and dispatch explains absent-owner behavior", async () => {
  const h = harness(), panel = h.panel();
  const runs = [
    { dir: "/r/.cc-dispatch/dev-one", kind: "dev", calls: [], parent: "t1", control: null },
    { dir: "/r/.cc-dispatch/dev-two", kind: "dev", calls: [], parent: "t1", control: null },
  ];
  for (const [tasks, expected] of [
    [{ k1: { run: "dev-one" } }, /也会成为这个 Topic 的负责人/],
    [{ k1: { run: "dev-one" }, k2: { run: "dev-two" } }, /原负责人还有.*k2.*负责人不变/],
  ]) {
    const topic = topicOf(tasks, {}, runs);
    panel.runs = runs;
    const p = panel.taskTakeoverProps(topic, topic.tasks[0]);
    const view = await h.dialog(p);
    assert.match(texts(view.renderDialog()).join(""), expected);
  }
  for (const [unfinished, expected] of [
    [[], /新标签页启动的 agent 会接任负责人/],
    [[{ id: "k1", title: "遗留" }], /新 agent 只做这个 Task，负责人不变；先交接这些 Task/],
  ]) {
    const p = { role: "dispatch", topic: { ...topicOf(), unfinished }, task: { id: "k2", title: "草稿", kind: "dev" }, programs };
    const view = await h.dialog(p);
    assert.match(texts(view.renderDialog()).join(""), expected);
    assert.equal(byId(view.renderDialog(), "executor-owner"), undefined);
  }
});

test("absent owners disable discussion actions with a useful tooltip, even if their terminal now runs another program", () => {
  const h = harness(), panel = h.panel();
  panel.controlButtons = () => [];
  const topic = topicOf({ k1: { title: "草稿" } });
  panel.fold.set(`${model.topicKey(topic)}|k1`, false);
  for (const terms of [[], [term("idle", { program: { key: "codex" } })]]) {
    h.setTerms(terms);
    const root = panel.renderTask(colors, topic, topic.tasks[0]);
    for (const id of [`export-${model.topicKey(topic)}|k1`, `import-${model.topicKey(topic)}|k1`]) {
      assert.equal(byId(root, id).attrs.tooltip, "负责人不在，先换负责人");
      assert.equal(byId(root, id).attrs.on_click, undefined);
    }
  }
});

test("queued requests name only unfinished Tasks actually controlled by their owner", () => {
  const h = harness(), panel = h.panel();
  panel.controlButtons = () => [];
  const runs = [
    { dir: "/r/.cc-dispatch/dev-other", kind: "dev", control: { owner: "t2" }, calls: [] },
    { dir: "/r/.cc-dispatch/dev-mine", kind: "dev", parent: "t1", control: null, calls: [] },
  ];
  const topic = topicOf({
    k1: { title: "草稿", request: { target: "owner" } }, k2: { title: "已经交给别人", run: "dev-other" },
  }, {}, runs);
  const peer = topicOf({ k1: { title: "还在负责", run: "dev-mine" } }, { id: "B", owner: { terminal: "t2" } }, runs);
  panel.topics = [topic, peer]; panel.runs = runs;
  const text = texts(panel.renderTask(colors, topic, topic.tasks[0])).join("");
  assert.match(text, /已排队 · 负责人正在做 还在负责/);
  assert.doesNotMatch(text, /负责人正在做 已经交给别人/);
});

test("Topic export chooses the correct file name, invokes literal argv, reports redactions and retains failed paths", async () => {
  const h = harness();
  const p = { role: "timeline", topic: topicOf(), repo: "/r", hd: "/hd.py", on: null };
  h.setReply(() => ({ ok: true, out: 'MESSAGE_DATA={"incoming":[],"answers":[],"outgoing":[]}' }));
  const view = await h.dialog(p);
  h.calls.length = 0;
  h.setReply(() => ({ ok: false, out: "FAILURE=EXPORT_FAILED\n磁盘已满" }));
  await h.click(byId(view.renderDialog(), "topic-export"));
  assert.equal(h.scripts[0].args[1], model.SAVE_SCRIPT);
  assert.equal(h.scripts[0].args.at(-1), "讨论 A B-topic.md");
  assert.equal(h.scripts[0].options.timeout, 600_000);
  assert.deepEqual(h.calls[0], { hd: "/hd.py",
    args: ["topic", "export", "--topic", "A", "--out", "/tmp/讨论-topic.md", "--repo", "/r"] });
  assert.match(view.failed, /磁盘已满/); assert.equal(h.closed, 0); assert.equal(view.exportPath, "/tmp/讨论-topic.md");
  assert.match(texts(view.renderDialog()).join(""), /磁盘已满/);
  h.setReply(() => ({ ok: true, out: "EXPORTED=/tmp/讨论-topic.md\nREDACTED=3" }));
  await h.click(byId(view.renderDialog(), "topic-export"));
  assert.equal(h.scripts.length, 1, "重试保留选过的路径");
  assert.equal(h.notifications.at(-1).body, "已移除 3 处疑似密钥或本机路径，发出前可再看一眼");
  assert.equal(view.exportPath, null);
  view.exportTopic(h.cx, { ...p, on: "remote" }); await h.drain();
  assert.equal(h.calls.length, 2, "远程空间不调用本机导出");
  const remote = await h.dialog({ ...p, on: "remote" });
  assert.equal(byId(remote.renderDialog(), "topic-export"), undefined);
});

test("closing the summary discards a late save selection without starting Topic export", async () => {
  const h = harness();
  const p = { role: "timeline", topic: topicOf(), repo: "/r", hd: "/hd.py", on: null };
  h.setReply(() => ({ ok: true, out: 'MESSAGE_DATA={"incoming":[],"answers":[],"outgoing":[]}' }));
  const view = await h.dialog(p);
  h.calls.length = 0;
  let returnSelection, pickerOpened;
  const selection = new Promise((resolve) => { returnSelection = resolve; });
  const opened = new Promise((resolve) => { pickerOpened = resolve; });
  h.setPickReply(() => { pickerOpened(); return selection; });
  byId(view.renderDialog(), "topic-export").attrs.on_click({}, h.cx);
  await opened;
  assert.equal(view.exporting, true);
  byId(view.renderDialog(), "close").attrs.on_click({}, h.cx);
  assert.equal(h.closed, 1); assert.equal(h.calls.length, 0);
  returnSelection({ code: 0, stdout: "/tmp/late-topic.md\n", stderr: "" });
  await h.drain();
  assert.equal(h.calls.length, 0, "父弹窗关闭后不再发送导出命令");
  assert.equal(h.notifications.length, 0); assert.equal(view.exportPath, undefined);
  view.exportTopic(h.cx, p); await h.drain();
  assert.equal(h.scripts.length, 1, "旧导出按钮回调也不能重新打开文件选择");
});

test("Topic import selects only -topic.md, preserves failed input and closes only after a valid success", async () => {
  const h = harness();
  const p = { role: "topicimport", repo: "/r", hd: "/hd.py", on: null };
  const view = await h.dialog(p);
  h.setChosen("/tmp/ordinary.md");
  await h.click(byId(view.renderDialog(), "topic-import-file"));
  assert.match(view.failed, /-topic.md/); assert.equal(view.topicFile, "");
  h.setChosen("/tmp/A 'quoted'-topic.md");
  await h.click(byId(view.renderDialog(), "topic-import-file"));
  assert.equal(h.scripts.at(-1).args[1], model.OPEN_SCRIPT);
  assert.equal(h.scripts.at(-1).options.timeout, 600_000);
  h.setReply(() => ({ ok: false, out: "FAILURE=IMPORT_INVALID\n版本不支持" }));
  await h.click(byId(view.renderDialog(), "go"));
  assert.deepEqual(h.calls[0].args, ["topic", "import", "--file", "/tmp/A 'quoted'-topic.md", "--repo", "/r"]);
  assert.match(texts(view.renderDialog()).join(""), /版本不支持/);
  assert.equal(h.closed, 0); assert.equal(view.topicFile, "/tmp/A 'quoted'-topic.md");
  h.setReply(() => ({ ok: true, out: "TOPIC=B" }));
  await h.click(byId(view.renderDialog(), "go"));
  assert.equal(h.closed, 1);
});

test("timeline renders owner and import nodes and reads the kept import on the correct machine", async () => {
  const h = harness(), view = h.panel();
  const topic = topicOf({}, {
    owner_changes: [{ from: owner, to: { agent: "codex", terminal: "t2" }, at: 3 }],
    imported: { file: "/kept/A-topic.md", from_title: "原讨论", at: 2 },
  });
  h.files.set("/kept/A-topic.md", "导入的完整讨论");
  const root = view.renderTimeline(colors, model.topicTimeline(topic), "remote");
  assert.match(texts(root).join(""), /负责人 Claude Code → Codex/);
  assert.match(texts(root).join(""), /导入自 原讨论/);
  await h.click(byId(root, "timeline-import-import"));
  assert.equal(h.overlays.at(-1).props.text, "导入的完整讨论");
  assert.equal(h.reads.at(-1).options.on, "remote");
});

test("the toolbar places Topic import beside new Topic only in a local space", async () => {
  const h = harness(), panel = h.panel();
  panel.context = () => panel.ctx;
  panel.renderTopics = node; panel.renderFooter = node;
  const root = panel.render(h.cx), all = elements(root);
  assert.ok(all.indexOf(byId(root, "new-topic")) < all.indexOf(byId(root, "import-topic")));
  await h.click(byId(root, "import-topic"));
  assert.equal(h.overlays.at(-1).props.role, "topicimport");
  assert.equal(h.overlays.at(-1).props.repo, "/r");
  panel.ctx = { on: "remote", folder: "/r" }; panel.ctxKey = "remote|/r";
  assert.equal(byId(panel.render(h.cx), "import-topic"), undefined);
});

test("Topic wording uses 负责人 and retains 主 agent for run-level handover", () => {
  for (const [start, end] of [
    ["  renderForm(", "  renderTakeoverAgents("], ["  moveDiscussion(", "  stepsFor("],
    ["  renderBacklog(", "  addingRows("], ["  renderOwner(", "  renderHandoffExecutor("],
  ]) assert.doesNotMatch(source.slice(source.indexOf(start), source.indexOf(end)), /主 agent/);
  assert.doesNotMatch(model.exportNote({ id: "k1", title: "Task" }, "/x"), /主 agent/);
  assert.doesNotMatch(model.discussionNotice("export", "/x", "A", "").title, /主 agent/);
  assert.match(model.taskTakeoverPrompt({ dir: "/r", kind: "dev" }, { id: "k1", title: "Task" }, false), /主 agent/);
});
