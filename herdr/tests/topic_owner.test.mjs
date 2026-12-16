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
const dispatchConfig = {
  agents: { claude: { model: "claude-opus-5-5", effort: "medium" }, codex: { model: "gpt-6.1-sol", effort: "high" } },
  topic: { owner: "claude" },
  tasks: Object.fromEntries(["research", "design", "review", "dev", "fix", "test", "report", "retro"].map((kind) => [kind, { owner: "claude" }])),
};
const batch = "/r/.cc-dispatch/handoffs/panel 'batch", promptFile = `${batch}/prompt.md`;
const batchPrompt = "  脚本生成的交接提示：用 cc-herdr-dispatch-dev skill 接手。\n运行 takeover --batch <批次目录>，读 READ 文件。\n先复述 Topic 和 Task 进度及下一步，我确认之前不要继续。\n";
const mainSettings = "/remote settings/main's.json";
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
    if (["child", "trigger", "content"].includes(key)) target.nodes.push(args[0]);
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

let spaceList = [{ id: "space-a", active: true }];
function harness(initial = {}) {
  let props = initial, terms = [], chosen = "/tmp/讨论-topic.md", reply = () => ({ ok: true, out: "" });
  let table = dispatchConfig, programList = programs, paneList = [], runReply = () => {}, front = null;
  let releaseReply = () => ({ ok: true, out: `BATCH=${batch}\nPROMPT=${promptFile}\nRUNS=2\nTOPICS=1` });
  let settingsReply = () => ({ ok: true, out: `SETTINGS=${mainSettings}` });
  let screenReply = () => ({ code: 0, stdout: "DRAFT=false\n", stderr: "" });
  let pickReply = () => ({ code: chosen ? 0 : 1, stdout: chosen ? `${chosen}\n` : "", stderr: "" });
  const afters = [], calls = [], scripts = [], screens = [], reads = [], actions = [], overlays = [], notifications = [], clipboard = [], pending = [], timers = [], programQueries = [], files = new Map([[promptFile, batchPrompt]]);
  let closed = 0;
  const cx = {
    notify() {}, stop_propagation() {}, sleep: async () => {},
    spawn(fn) { pending.push(Promise.resolve().then(() => fn(cx))); },
    write_to_clipboard(text) { clipboard.push(text); },
    timer: { every(_ms, fn) { timers.push(fn); }, after(ms, fn) { afters.push({ ms, fn }); } },
  };
  const context = vm.createContext({
    ...model, ...loader, ...bg, ...stats,
    View: class {}, div: node, h_flex: node, v_flex: node,
    svg: (path) => node().asset(path), image: (path) => node().asset(path),
    Textarea: { new: node }, TextView: { markdown: node },
    TextareaState: { new: (p) => ({ text: p.value ?? "", value() { return this.text; }, on() {} }) },
    Popover: { new: () => node() }, ScrollHandle: { new: () => ({}) }, settings: () => ({}), theme: () => colors,
    blockProps: () => props, agents: () => terms, terminals: () => terms, spaces: () => spaceList,
    knownAgents: async (options) => { programQueries.push(options); return programList; }, panes: () => paneList,
    checking: () => false, layout: () => null, focused: () => front,
    exec: async (_program, args, options) => {
      if (args.includes("owner-input")) {
        screens.push({ args: Array.from(args), options });
        return screenReply();
      }
      scripts.push({ args: Array.from(args), options });
      return pickReply();
    },
    readTextFile: async (path, options) => { reads.push({ path, options }); return files.get(path) ?? null; },
    topicCmd: async (files, hd, args) => {
      calls.push({ hd, args: Array.from(args) });
      if (args[0] === "table") {
        await files.sh("true");
        return { ok: true, out: JSON.stringify({ table }) };
      }
      if (args[0] === "main-settings") {
        await files.sh("true");
        return settingsReply();
      }
      return (args[0] === "release" ? releaseReply : reply)(Array.from(args));
    },
    run: (name, args) => { actions.push({ name, args: plain(args) }); return runReply(name, args); },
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
    cx, context, afters, calls, scripts, screens, reads, actions, overlays, notifications, clipboard, files, drain, click, startDialog, dialog, panel, programQueries,
    get closed() { return closed; },
    setTerms(value) { terms = value; }, setChosen(value) { chosen = value; }, setReply(value) { reply = value; },
    setReleaseReply(value) { releaseReply = value; },
    setSettingsReply(value) { settingsReply = value; },
    setTable(value) { table = value; }, setPrograms(value) { programList = value; }, setPanes(value) { paneList = value; },
    setRunReply(value) { runReply = value; }, setFocused(value) { front = value; },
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

test("Topic release metadata reaches the owner badge and dialog, and updates topic ordering", () => {
  const h = harness(), panel = h.panel();
  for (const [via, word] of [["agent", "原 agent"], ["panel", "面板"]]) {
    const release = { batch, by: "t1", at: 10, via, notes: null }, topic = topicOf({}, { release });
    assert.deepEqual(topic.release, release);
    assert.equal(topic.updatedAt, 10000);
    assert.deepEqual(plain(panel.topicProps(topic).release), release);
    const root = panel.renderOwner(colors, topic), badge = byId(root, `owner-release-${model.topicKey(topic)}`);
    assert.equal(texts(badge).join(""), "已同意交出");
    assert.equal(badge.attrs.text_color, colors.accent);
    assert.equal(badge.attrs.tooltip, `来源：${word} · ${new Date(10000).toLocaleString()}`);
  }
  for (const topic of [topicOf(), topicOf({}, { release: "broken" })]) {
    assert.equal(topic.release, null);
    assert.doesNotMatch(texts(panel.renderOwner(colors, topic)).join(""), /已同意交出/);
  }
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

test("absent owner badge and waiting row expose summon and keep the change-owner dialog", async () => {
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
  assert.match(badge.attrs.tooltip, /负责人：不在/);
  const menu = byId(root, `owner-menu-${model.topicKey(topic)}-list`);
  assert.deepEqual(texts(menu), ["跳到负责人对话", "唤起新负责人", "唤回原负责人", "交接给新负责人"]);
  const k = model.topicKey(topic);
  // Without an owner: summon is offered; jump and handover are greyed with the reason.
  assert.equal(typeof byId(menu, `summon-owner-${k}`).attrs.on_click, "function");
  for (const id of [`jump-owner-${k}`, `change-owner-${k}`, `reopen-owner-${k}`]) assert.equal(byId(menu, id).attrs.on_click, undefined);
  assert.equal(byId(menu, `reopen-owner-${k}`).attrs.tooltip, "没有记下原负责人的 session");
  assert.equal(byId(menu, `change-owner-${k}`).attrs.tooltip, "现在没有负责人，直接唤起新负责人");
  h.setTerms([term()]);
  assert.equal(panel.renderOwnerWaiting(colors, topic), null);
  h.setTerms([]);
  assert.equal(panel.renderOwnerWaiting(colors, topicOf()), null);
  assert.equal(panel.renderOwnerWaiting(colors, { ...topic, archived: 1 }), null);
});

test("owner badges use theme colors for each state and hollow dots only for absent owners", () => {
  const h = harness(), panel = h.panel(), topic = topicOf();
  for (const palette of [colors, { ...colors, done: "#117733", working: "#886600", muted: "#666666", background: "#ffffff" }]) {
    for (const [terms, word, color] of [
      [[term("done")], "空闲", palette.done], [[term({ state: "working" })], "忙", palette.working],
      [[term("unknown")], "在线", palette.muted], [[], "不在", palette.muted],
    ]) {
      h.setTerms(terms);
      const badge = byId(panel.renderOwner(palette, topic), `owner-${model.topicKey(topic)}`), dot = elements(badge).find((element) => element.attrs.size === 6);
      assert.match(badge.attrs.tooltip, new RegExp(`${word}。`));
      assert.equal(word === "不在" ? dot.attrs.border_color : dot.attrs.bg, color);
      assert.equal(Boolean(dot.attrs.border), word === "不在");
      assert.equal(elements(badge).some((element) => element.attrs.opacity === 0.5), word === "不在");
    }
  }
});

test("owner dialog uses Topic release without claiming the owner's Tasks", async () => {
  for (const terms of [[term("working")], [term()], []]) {
    const h = harness(), panel = h.panel();
    h.setTerms(terms);
    h.setReply(() => ({ ok: false, out: "FAILURE=NOTES_UNAVAILABLE\nREASON=tasks" }));
    const runs = [
      { dir: "/r/.cc-dispatch/dev-one", kind: "dev", calls: [], control: { state: "paused", owner: "t1" } },
      { dir: "/r/.cc-dispatch/fix-two", kind: "fix", calls: [], parent: "t1", control: null },
    ];
    const topic = topicOf({ k1: { run: "dev-one", title: "实现" }, k2: { run: "fix-two", title: "修复" } }, {}, runs);
    panel.runs = runs;
    const p = { role: "owner-takeover", topic: panel.topicProps(topic), programs, repo: "/r",
      hd: "/hd.py", on: "remote", space: "space-a" };
    const view = await h.dialog(p), root = view.renderDialog();
    assert.equal(byId(root, "owner-tasks"), undefined);
    assert.equal(byId(root, "owner-task-k2"), undefined);
    await h.click(byId(root, "copy"));
    assert.equal(h.clipboard[0], batchPrompt);
    assert.doesNotMatch(h.clipboard[0], /--force/);
    assert.deepEqual(h.calls.find((call) => call.args[0] === "release"), { hd: "/hd.py",
      args: ["release", "--topic", "A", "--repo", "/r", "--as-user"] });
    assert.deepEqual(plain(h.reads.at(-1)), { path: promptFile, options: { on: "remote" } });
    await h.click(byId(view.renderDialog(), "go"));
    assert.deepEqual(h.actions[0], { name: "tab.new",
      args: { space: "space-a", folder: "/r", argv: ["codex", "--dangerously-bypass-approvals-and-sandbox"], task: batchPrompt } });
    assert.equal(h.closed, 1);
    assert.equal(h.calls.filter((call) => call.args[0] === "release").length, 2);
    assert.equal(h.calls.length, terms[0]?.status === "idle" ? 3 : 2);
  }
});

test("idle owner can request notes with unfinished Tasks, wait for ready, then release the whole Topic", async () => {
  const h = harness();
  h.setTerms([term({ state: "done" })]);
  const p = { role: "owner-takeover", topic: { ...topicOf(), dir: "/r/.cc-dispatch/topics/A", unfinished: [{ id: "k1", title: "实现", run: "/r/.cc-dispatch/dev-one" }] },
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
  assert.equal(h.calls.length, 1, "整理说明是可选的，等待结束后才 release");
  assert.match(texts(view.renderDialog()).join(""), /正在整理…/);
  h.files.set(`${p.topic.dir}/topic.json`, JSON.stringify({ owner, owner_notes: { ...notes, state: "ready" } }));
  await h.tick();
  assert.equal(h.actions.length, 1); assert.equal(h.closed, 1);
  assert.equal(h.actions[0].name, "tab.new");
  assert.deepEqual(h.actions[0].args.argv, ["codex", "--dangerously-bypass-approvals-and-sandbox"]);
  assert.equal(h.actions[0].args.task, batchPrompt);
  assert.doesNotMatch(h.actions[0].args.task, /--force/);
  assert.deepEqual(h.calls[1], { hd: "/hd.py", args: ["release", "--topic", "A", "--repo", "/r", "--as-user"] });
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
  assert.equal(h.calls.length, 1);
  assert.equal(h.calls[0].args[0], "release");
  assert.equal(h.clipboard[0], batchPrompt);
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
    assert.equal(h.calls.length, 1);
    assert.equal(h.calls[0].args[0], "release");
    assert.equal(h.clipboard[0], batchPrompt);
  }
});

test("absent owners and unchecked preparation release without waiting for an older pending-notes request", async () => {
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
    assert.deepEqual(h.calls[0].args, ["release", "--topic", "A", "--repo", "/r", "--as-user"]);
    assert.equal(h.calls.length, 1);
    assert.equal(h.clipboard[0], batchPrompt);
    assert.doesNotMatch(h.clipboard[0], /--force/);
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
  assert.equal(h.clipboard[0], batchPrompt);
  assert.deepEqual(h.calls.at(-1).args, ["release", "--topic", "A", "--repo", "/r", "--as-user"]);
  h.files.set("/topics/A/topic.json", JSON.stringify({ owner, owner_notes: { file: "/notes/one", state: "ready" } }));
  await h.tick();
  assert.equal(h.clipboard.length, 1);
});

test("busy or absent owner skips preparation, and unavailable notes fall through to release with the selected agent", async () => {
  for (const [terms, expected] of [[[term("working")], /正在忙/], [[], /已经不在/]]) {
    const h = harness(); h.setTerms(terms);
    const p = { role: "owner-takeover", topic: { ...topicOf(), unfinished: [] }, programs, repo: "/r" };
    const view = await h.dialog(p), root = view.renderDialog();
    assert.equal(view.prepare, false);
    assert.equal(Boolean(byId(root, "owner-prepare")), terms.length > 0);
    assert.equal(byId(root, "owner-prepare")?.attrs.on_click, undefined);
    assert.match(texts(root).join(""), expected);
    await h.click(byId(root, "copy"));
    assert.equal(h.calls.length, 1);
    assert.equal(h.calls[0].args[0], "release");
    assert.equal(h.clipboard[0], batchPrompt);
    assert.doesNotMatch(h.clipboard[0], /--force/);
  }
  const h = harness(); h.setTerms([term()]);
  h.setReply(() => ({ ok: false, out: "FAILURE=NOTES_UNAVAILABLE\nREASON=draft" }));
  const p = { role: "owner-takeover", topic: { ...topicOf(), unfinished: [] }, programs, repo: "/r" };
  const view = await h.dialog(p);
  await h.click(byId(view.renderDialog(), "takeover-to-codex"));
  await h.click(byId(view.renderDialog(), "go"));
  assert.equal(view.pick, "codex"); assert.equal(view.prepare, false); assert.equal(h.closed, 1);
  assert.match(texts(view.renderDialog()).join(""), /输入框里有草稿/);
  assert.equal(h.calls.length, 2, "整理请求未能送达时，直接 release");
  assert.equal(h.calls[1].args[0], "release");
  assert.equal(h.actions[0].args.task, batchPrompt);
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

test("unfinished Tasks may prevent optional notes but do not block a direct release", async () => {
  const h = harness(); h.setTerms([term()]);
  h.setReply(() => ({ ok: false, out: "FAILURE=NOTES_UNAVAILABLE\nREASON=tasks" }));
  const p = { role: "owner-takeover", topic: { ...topicOf(), unfinished: [] }, programs, repo: "/r" };
  const view = await h.dialog(p);
  await h.click(byId(view.renderDialog(), "go"));
  assert.equal(view.ownerStale, false);
  assert.equal(view.prepare, false);
  assert.match(texts(view.renderDialog()).join(""), /未完成的 Task.*与 Topic 一起直接交接/);
  assert.equal(h.calls.length, 2);
  assert.equal(h.calls[1].args[0], "release");
  assert.equal(h.actions[0].args.task, batchPrompt);
  assert.equal(h.closed, 1);
});

test("Task takeover continues the Task and dispatch only offers new tabs", async () => {
  const h = harness(), panel = h.panel();
  const runs = [
    { dir: "/r/.cc-dispatch/dev-one", kind: "dev", calls: [], parent: "t1", control: null },
    { dir: "/r/.cc-dispatch/dev-two", kind: "dev", calls: [], parent: "t1", control: null },
  ];
  for (const tasks of [
    { k1: { run: "dev-one" } },
    { k1: { run: "dev-one" }, k2: { run: "dev-two" } },
  ]) {
    const topic = topicOf(tasks, {}, runs);
    panel.runs = runs;
    const p = panel.taskTakeoverProps(topic, topic.tasks[0]);
    const view = await h.dialog(p);
    assert.match(texts(view.renderDialog()).join(""), /接手后继续处理这个 Task/);
    assert.doesNotMatch(texts(view.renderDialog()).join(""), /也会成为|原负责人还有/);
  }
  for (const terms of [[], [term()]]) {
    h.setTerms(terms);
    const p = { role: "dispatch", topic: topicOf(), task: { id: "k2", title: "草稿", kind: "dev" }, programs };
    const view = await h.dialog(p);
    assert.match(texts(view.renderDialog()).join(""), /Claude Code · 新标签页/);
    assert.doesNotMatch(texts(view.renderDialog()).join(""), /接任负责人|原负责人还有|加入队列/);
    assert.equal(byId(view.renderDialog(), "executor-owner"), undefined);
  }
});

test("Task takeover releases running, completed and handed-off runs and uses the exact file for copy or a new tab", async () => {
  for (const state of ["running", "handoff"]) for (const live of [false, true]) for (const done of [false, true]) {
    const h = harness(), panel = h.panel();
    h.setTerms(live ? [term("working")] : []);
    const run = { dir: "/r/.cc-dispatch/dev-one", kind: "dev", calls: [], parent: "t1", hd: "/hd.py", control: { state, owner: "t1" } };
    const topic = topicOf({ k1: { run: "dev-one", title: "实现", ...(done ? { finished_at: 3 } : {}) } }, {}, [run]);
    const p = panel.taskTakeoverProps(topic, topic.tasks[0], done);
    p.on = "remote";
    const view = await h.dialog(p);
    assert.equal(model.canTakeOverTask(topic.tasks[0], topic), true);
    await h.click(byId(view.renderDialog(), "copy"));
    assert.deepEqual(h.calls[0], { hd: "/hd.py", args: ["release", "--run", run.dir, "--repo", "/r", "--as-user"] });
    assert.deepEqual(plain(h.reads.at(-1)), { path: promptFile, options: { on: "remote" } });
    assert.equal(h.clipboard[0], batchPrompt);
    assert.doesNotMatch(h.clipboard[0], /--force/);
    await h.click(byId(view.renderDialog(), "go"));
    assert.deepEqual(h.actions[0], { name: "tab.new",
      args: { space: "space-a", folder: "/r", argv: ["codex", "--dangerously-bypass-approvals-and-sandbox"], task: batchPrompt } });
    assert.equal(h.closed, 1);
    assert.equal(h.calls.length, 2);
  }
});

test("release failures and missing prompt files keep either dialog open without copying or launching", async () => {
  const failures = [
    { reply: { ok: false, out: "FAILURE=RUN_STOPPING\n运行正在终止" }, error: /RUN_STOPPING.*运行正在终止/, reads: 0 },
    { reply: { ok: true, out: "FAILURE=TOPIC_DELETING" }, error: /TOPIC_DELETING/, reads: 0 },
    { reply: { ok: true, out: `BATCH=${batch}` }, error: /BATCH 和 PROMPT/, reads: 0 },
    { reply: { ok: true, out: `PROMPT=${promptFile}` }, error: /BATCH 和 PROMPT/, reads: 0 },
    { reply: { ok: true, out: `BATCH=${batch}\nPROMPT=/missing/prompt.md` }, error: /无法读取交接提示/, reads: 1 },
    { reply: { ok: true, out: `BATCH=${batch}\nPROMPT=/empty/prompt.md` }, error: /无法读取交接提示/, reads: 1 },
  ];
  for (const role of ["owner-takeover", "takeover"]) for (const way of ["copy", "go"]) for (const failure of failures) {
    const h = harness();
    h.setTerms([term("working")]);
    h.files.set("/empty/prompt.md", " \n ");
    h.setReleaseReply(() => failure.reply);
    const p = { role, topic: { ...topicOf(), unfinished: [] }, programs, repo: "/r", hd: "/hd.py",
      run: { dir: "/r/.cc-dispatch/dev-one" }, task: { id: "k1", title: "实现" }, mainKey: "claude" };
    const view = await h.dialog(p);
    await h.click(byId(view.renderDialog(), "takeover-to-codex"));
    await h.click(byId(view.renderDialog(), way));
    assert.match(texts(view.renderDialog()).join(""), failure.error);
    assert.equal(view.sending, false);
    assert.equal(view.pick, "codex");
    assert.equal(h.closed, 0);
    assert.equal(h.actions.length, 0);
    assert.equal(h.clipboard.length, 0);
    assert.equal(h.reads.length, failure.reads);
    h.setReleaseReply(() => ({ ok: true, out: `BATCH=${batch}\nPROMPT=${promptFile}\nRUNS=1\nTOPICS=1` }));
    await h.click(byId(view.renderDialog(), way));
    assert.equal(way === "copy" ? h.clipboard[0] : h.actions[0].args.task, batchPrompt);
  }
});

test("in-flight releases reject duplicate callbacks and closing either dialog cancels later copy or launch", async () => {
  for (const role of ["owner-takeover", "takeover"]) for (const way of ["copy", "go"]) {
    const h = harness();
    h.setTerms([term("working")]);
    let resolve;
    h.setReleaseReply(() => new Promise((done) => { resolve = done; }));
    const p = { role, topic: { ...topicOf(), unfinished: [] }, programs, repo: "/r", hd: "/hd.py",
      run: { dir: "/r/.cc-dispatch/dev-one" }, task: { id: "k1", title: "实现" } };
    const view = await h.dialog(p), button = byId(view.renderDialog(), way);
    button.attrs.on_click({}, h.cx);
    button.attrs.on_click({}, h.cx);
    await Promise.resolve();
    assert.equal(h.calls.length, 1);
    assert.equal(byId(view.renderDialog(), "go").attrs.on_click, undefined);
    assert.equal(byId(view.renderDialog(), "copy").attrs.on_click, undefined);
    byId(view.renderDialog(), "cancel").attrs.on_click({}, h.cx);
    resolve({ ok: true, out: `BATCH=${batch}\nPROMPT=${promptFile}` });
    await h.drain();
    assert.equal(h.closed, 1);
    assert.equal(h.actions.length, 0);
    assert.equal(h.clipboard.length, 0);
  }
});

test("run prompt actions read batch prompts verbatim and release orphaned runs through the same command", async () => {
  const h = harness(), panel = h.panel(), dir = "/r/.cc-dispatch/dev-one";
  panel.ctx.on = "remote";
  const run = { dir, id: "dev-one", hd: "/hd.py", parent: "t1", calls: [{ call: "T1", state: "live", status: "working" }],
    control: { state: "handoff", batch, prompt: "/legacy/prompt.md" } };
  h.files.set("/legacy/prompt.md", "旧的提示");
  await h.click(byId(panel.renderControl(colors, run), `copyprompt-${dir}`));
  assert.equal(h.clipboard[0], batchPrompt);
  assert.equal(h.reads[0].path, promptFile);
  assert.equal(h.calls.length, 0);
  run.control = { state: "running" };
  await h.click(byId(panel.renderTakeover(colors, run), `takeover-${dir}`));
  assert.equal(h.clipboard[1], batchPrompt);
  assert.deepEqual(h.calls[0], { hd: "/hd.py", args: ["release", "--run", dir, "--repo", "/r", "--as-user"] });
  h.setReleaseReply(() => ({ ok: false, out: "FAILURE=RUN_STOPPING" }));
  await h.click(byId(panel.renderTakeover(colors, run), `takeover-${dir}`));
  assert.equal(h.clipboard.length, 2);
  assert.match(h.notifications[0].body, /RUN_STOPPING/);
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
      assert.equal(byId(root, id).attrs.tooltip, "负责人不在，先唤起负责人");
      assert.equal(byId(root, id).attrs.on_click, undefined);
    }
  }
});

test("queued dispatches offer opening their tab even while folded, without waiting for the owner", () => {
  const h = harness(), panel = h.panel();
  panel.controlButtons = () => [];
  const runs = [
    { dir: "/r/.cc-dispatch/dev-other", kind: "dev", control: { owner: "t2" }, calls: [] },
    { dir: "/r/.cc-dispatch/dev-mine", kind: "dev", parent: "t1", control: null, calls: [] },
  ];
  const topic = topicOf({
    k1: { title: "草稿", request: { type: "dispatch", target: "new_tab", delivered_at: null } }, k2: { title: "已经交给别人", run: "dev-other" },
  }, {}, runs);
  const peer = topicOf({ k1: { title: "还在负责", run: "dev-mine" } }, { id: "B", owner: { terminal: "t2" } }, runs);
  panel.topics = [topic, peer]; panel.runs = runs;
  panel.fold.set(`${model.topicKey(topic)}|k1`, true);
  const root = panel.renderTask(colors, topic, topic.tasks[0]);
  assert.ok(byId(root, `open-tab-${model.topicKey(topic)}|k1`));
  assert.doesNotMatch(texts(root).join(""), /负责人正在做/);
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

test("the title bar menu holds new Topic then import, and import only in a local space", async () => {
  const h = harness(), panel = h.panel();
  panel.context = () => panel.ctx;
  panel.renderTopics = node; panel.renderFooter = node;
  panel.spaceSplit = { mine: [], others: [] }; panel.topicOrder = model.orderTopics([]);
  const root = panel.render(h.cx), menu = byId(root, "more-menu"), all = elements(menu);
  assert.ok(all.indexOf(byId(menu, "new-topic")) < all.indexOf(byId(menu, "import-topic")));
  await h.click(byId(menu, "import-topic"));
  assert.equal(h.overlays.at(-1).props.role, "topicimport");
  assert.equal(h.overlays.at(-1).props.repo, "/r");
  panel.ctx = { on: "remote", folder: "/r" }; panel.ctxKey = "remote|/r";
  assert.equal(byId(panel.render(h.cx), "import-topic"), undefined);
});

test("the title bar Topic list opens a Topic and deletes archived, ended and only those", async () => {
  const h = harness(), panel = h.panel();
  panel.context = () => panel.ctx;
  panel.renderTopics = node; panel.renderFooter = node;
  const ended = { ...topicOf({}, { title: "已结束" }), dir: "/r/.cc-dispatch/topics/A" };
  const archived = { ...topicOf({}, { title: "已归档" }), id: "B", archived: true };
  const busy = { ...topicOf({}, { title: "暂停中" }), id: "C", pausedAt: 5 };
  panel.topics = [ended, archived, busy];
  panel.spaceSplit = { mine: panel.topics, others: [] }; panel.topicOrder = model.orderTopics(panel.topics);
  const list = byId(panel.render(h.cx), "topic-list");
  assert.deepEqual(["已结束", "已归档", "暂停中"].map((title) => texts(list).includes(title)), [true, true, true]);
  assert.equal(byId(list, `list-delete-${model.topicKey(busy)}`).attrs.on_click, undefined);
  await h.click(byId(list, `list-delete-${model.topicKey(archived)}`));
  assert.equal(h.overlays.at(-1).props.role, "purge");
  assert.equal(h.calls.length, 0);
  await h.click(byId(list, `list-delete-${model.topicKey(ended)}`));
  assert.equal(panel.error, undefined);
  assert.equal(h.overlays.at(-1).props.role, "purge");
  assert.equal(h.overlays.at(-1).props.groups[0].includeEnded, true);
  assert.equal(h.overlays.at(-1).props.groups[0].items[0].id, ended.id);
  // Quick archive button in Topic list archives directly without opening a dialog
  await h.click(byId(list, `list-archive-${model.topicKey(ended)}`));
  assert.deepEqual(h.calls.at(-1).args.slice(0, 2), ["topic", "archive"]);
  await h.click(byId(list, `list-${model.topicKey(ended)}`));
  assert.equal(panel.fold.get(model.topicKey(ended)), false);
  assert.equal(panel.jump.key, `topic:${model.topicKey(ended)}`);
});

test("the title bar Topic list groups by space, this space first, newest activity first in each group", () => {
  const h = harness(), panel = h.panel();
  panel.context = () => panel.ctx;
  panel.renderTopics = node; panel.renderFooter = node;
  const at = (title, id, updatedAt, dir) => ({ ...topicOf({}, { title }), id, updatedAt, dir, owner: dir.startsWith("/r/") ? owner : null });
  const old = at("旧的", "A", 100, "/r/.cc-dispatch/topics/A"), fresh = at("新的", "B", 300, "/r/.cc-dispatch/topics/B");
  const far = at("别处旧", "C", 50, "/x/.cc-dispatch/topics/C"), near = at("别处新", "D", 500, "/x/.cc-dispatch/topics/D");
  const other = at("另一处", "E", 200, "/y/.cc-dispatch/topics/E");
  panel.topics = [old, fresh, far, near, other];
  panel.spaceSplit = { mine: [old, fresh], others: [] }; panel.topicOrder = model.orderTopics([old, fresh]);
  const words = texts(byId(panel.render(h.cx), "topic-list")).filter((w) => !/前$|^刚刚$/.test(w));
  assert.deepEqual(words.filter((w) => !w.includes("当前空间")),
    ["新的", "旧的", "x", "别处新", "别处旧", "y", "另一处"]);
});

test("a Topic without an owner groups under the space its runs came from, not a space opened on its folder", () => {
  spaceList = [{ id: "space-a", active: true, name: "here" }, { id: "space-run", name: "flushing", folder: "/elsewhere" },
    { id: "space-folder", name: "archive", folder: "/x" }];
  try {
    const h = harness(), panel = h.panel();
    panel.context = () => panel.ctx;
    panel.renderTopics = node; panel.renderFooter = node;
    const run = { dir: "/x/.cc-dispatch/test-one", repo: "/x", space: "space-run", calls: [] };
    const lone = { ...topicOf({}, { title: "历史运行" }), id: "htest-one", updatedAt: 10, owner: null,
      dir: "/x/.cc-dispatch/topics/htest-one", runs: [run] };
    panel.topics = [lone]; panel.runs = [run];
    panel.spaceSplit = { mine: [], others: [] }; panel.topicOrder = [];
    const words = texts(byId(panel.render(h.cx), "topic-list"));
    assert.ok(words.includes("flushing") && !words.includes("archive"), words.join(" "));
  } finally { spaceList = [{ id: "space-a", active: true }]; }
});

test("Topic wording uses 负责人 and retains 主 agent for run-level handover", async () => {
  for (const [start, end] of [
    ["  renderForm(", "  renderTakeoverAgents("], ["  moveDiscussion(", "  stepsFor("],
    ["  renderBacklog(", "  addingRows("], ["  renderOwner(", "  renderHandoffExecutor("],
  ]) assert.doesNotMatch(source.slice(source.indexOf(start), source.indexOf(end)), /主 agent/);
  assert.doesNotMatch(model.exportNote({ id: "k1", title: "Task" }, "/x"), /主 agent/);
  assert.doesNotMatch(model.discussionNotice("export", "/x", "A", "").title, /主 agent/);
  const h = harness(), view = await h.dialog({ role: "takeover", programs,
    run: { dir: "/r/.cc-dispatch/dev-one" }, task: { id: "k1", title: "Task" }, mainName: "主 agent" });
  assert.match(texts(view.renderDialog()).join(""), /主 agent/);
});

test("summoning absent or empty owners opens the agent picker dialog and launches the chosen default agent", async () => {
  for (const recorded of [null, {}, { agent: null, terminal: null }, owner]) {
    for (const agent of ["claude", "codex"]) {
      const h = harness(), panel = h.panel();
      panel.ctx.on = "remote";
      h.setTable({ ...dispatchConfig, topic: { owner: agent } });
      const topic = { ...topicOf(), owner: recorded, repo: "/r", dir: "/r/.cc-dispatch/topics/A" };
      const button = byId(panel.renderOwner(colors, topic), `summon-owner-${model.topicKey(topic)}`);
      await h.click(button);
      assert.equal(panel.error, undefined);
      assert.equal(h.overlays.length, 1);
      assert.equal(h.overlays[0].props.role, "owner-summon");
      assert.equal(h.overlays[0].props.space, "space-a");
      assert.equal(h.overlays[0].props.on, "remote");
      const view = await h.dialog(h.overlays[0].props);
      assert.deepEqual(h.calls[0].args, ["table"]);
      assert.equal(h.scripts[0].options.on, "remote");
      assert.equal(h.programQueries[0].on, "remote");
      // Default selection follows table.topic.owner
      await h.click(byId(view.renderDialog(), "go"));
      assert.equal(view.failed, null);
      assert.equal(h.closed, 1);
      assert.deepEqual(h.actions, [{ name: "tab.new", args: { space: "space-a", folder: "/r",
        argv: agent === "claude" ? [agent, "--dangerously-skip-permissions", "--settings", mainSettings]
          : [agent, "--dangerously-bypass-approvals-and-sandbox"],
        task: agent === "claude" ? "/cc-herdr-dispatch-topic --topic A --repo /r"
          : "按 cc-herdr-dispatch-topic skill 执行，参数：--topic A --repo /r" } }]);
    }
  }
  // Explicitly picking another configured default agent (codex) when table.topic.owner is claude
  const h = harness(), panel = h.panel();
  h.setTable({ ...dispatchConfig, topic: { owner: "claude" } });
  const topic = { ...topicOf(), owner: null, repo: "/r", dir: "/r/.cc-dispatch/topics/A" };
  await h.click(byId(panel.renderOwner(colors, topic), `summon-owner-${model.topicKey(topic)}`));
  const view = await h.dialog(h.overlays[0].props);
  const dialogRoot = view.renderDialog();
  assert.ok(byId(dialogRoot, "summon-agent-claude-code"));
  assert.ok(byId(dialogRoot, "summon-agent-codex"));
  await h.click(byId(dialogRoot, "summon-agent-codex"));
  await h.click(byId(view.renderDialog(), "go"));
  assert.equal(h.closed, 1);
  assert.deepEqual(h.actions, [{ name: "tab.new", args: { space: "space-a", folder: "/r",
    argv: ["codex", "--dangerously-bypass-approvals-and-sandbox"],
    task: "按 cc-herdr-dispatch-topic skill 执行，参数：--topic A --repo /r" } }]);
});

test("Claude launch arguments refresh settings on the source machine and preserve program arguments", async () => {
  const h = harness(), program = { key: "claude-code", run: ["claude", "--settings", "/earlier.json"] };
  for (const path of [mainSettings, "/remote/updated.json"]) {
    h.setSettingsReply(() => ({ ok: true, out: `SETTINGS=${path}` }));
    const argv = await h.context.mainArgv(program, "remote");
    assert.deepEqual(plain(argv), [...program.run, "--dangerously-skip-permissions", "--settings", path]);
    assert.deepEqual(h.calls.at(-1), { hd: null, args: ["main-settings"] });
    assert.equal(h.scripts.at(-1).options.on, "remote");
  }
  assert.deepEqual(program.run, ["claude", "--settings", "/earlier.json"]);
  const count = h.calls.length;
  const codex = { key: "codex", run: ["codex", "--existing"] };
  assert.deepEqual(plain(await h.context.mainArgv(codex, "remote")), ["codex", "--existing", "--dangerously-bypass-approvals-and-sandbox"]);
  const codexWithSandbox = { key: "codex", run: ["codex", "--sandbox", "danger-full-access"] };
  assert.deepEqual(plain(await h.context.mainArgv(codexWithSandbox, "remote")), ["codex", "--sandbox", "danger-full-access"]);
  const agy = { key: "agy", run: ["agy", "--existing"] };
  assert.deepEqual(plain(await h.context.mainArgv(agy, "remote")), ["agy", "--dangerously-skip-permissions", "--existing", "-i"]);
  const agyWithFlag = { key: "antigravity", run: ["agy", "--dangerously-skip-permissions", "-i"] };
  assert.deepEqual(plain(await h.context.mainArgv(agyWithFlag, "remote")), ["agy", "--dangerously-skip-permissions", "-i"]);
  assert.equal(h.calls.length, count);
});

test("Claude launches require a successful SETTINGS response", async () => {
  for (const response of [{ ok: true, out: "" }, { ok: true, out: "SETTINGS=" },
    { ok: true, out: "SETTINGS=   " }, { ok: false, out: `SETTINGS=${mainSettings}\n生成失败` }]) {
    const h = harness();
    h.setSettingsReply(() => response);
    await assert.rejects(h.context.mainArgv(programs[0], "remote"), /读不到 Claude Code 启动配置/);
    assert.deepEqual(h.actions, []);
  }
});

test("Task and owner takeover tabs generate Claude settings on their source and show failures", async () => {
  for (const role of ["task-takeover", "owner-takeover"]) for (const fail of [false, true]) {
    const h = harness(), panel = h.panel();
    const run = { dir: "/r/.cc-dispatch/dev-one", kind: "dev", calls: [], parent: "t1", hd: "/hd.py" };
    const topic = { ...topicOf({ k1: { run: "dev-one", title: "实现" } }, {}, [run]), repo: "/r" };
    const props = role === "task-takeover" ? panel.taskTakeoverProps(topic, topic.tasks[0])
      : { role, topic: panel.topicProps(topic), programs, repo: "/r", space: "space-a", hd: "/hd.py" };
    props.on = "remote";
    if (fail) h.setSettingsReply(() => ({ ok: true, out: "" }));
    const view = await h.dialog(props);
    view.pick = "claude-code";
    await h.click(byId(view.renderDialog(), "go"));
    assert.deepEqual(h.calls.at(-1).args, ["main-settings"]);
    assert.equal(h.scripts.at(-1).options.on, "remote");
    if (fail) {
      assert.match(view.failed, /读不到 Claude Code 启动配置/);
      assert.deepEqual(h.actions, []);
      assert.equal(h.closed, 0);
    } else {
      assert.equal(view.failed, null);
      assert.deepEqual(h.actions, [{ name: "tab.new", args: { space: "space-a", folder: "/r",
        argv: ["claude", "--dangerously-skip-permissions", "--settings", mainSettings], task: batchPrompt } }]);
      assert.equal(h.closed, 1);
    }
  }
});

test("summoning an owner and dispatching a Task show settings errors without opening a tab", async () => {
  const summoned = harness(), panel = summoned.panel(), topic = { ...topicOf(), repo: "/r" };
  summoned.setSettingsReply(() => ({ ok: true, out: "" }));
  await summoned.click(byId(panel.renderOwner(colors, topic), `summon-owner-${model.topicKey(topic)}`));
  const summonView = await summoned.dialog(summoned.overlays[0].props);
  await summoned.click(byId(summonView.renderDialog(), "go"));
  assert.match(summonView.failed, /读不到 Claude Code 启动配置/);
  assert.deepEqual(summoned.actions, []);
  assert.equal(summoned.closed, 0);
  const dispatched = harness();
  dispatched.setSettingsReply(() => ({ ok: false, out: "生成失败" }));
  dispatched.setReply(() => ({ ok: true, out: 'REQUEST=r1\nAGENT=claude\nMESSAGE="执行"' }));
  const view = await dispatched.dialog({ role: "dispatch", repo: "/r", space: "space-a", programs,
    topic, task: { id: "k1", kind: "dev", title: "实现", detail: "" } });
  await dispatched.click(byId(view.renderDialog(), "go"));
  assert.match(view.failed, /读不到 Claude Code 启动配置/);
  assert.deepEqual(dispatched.actions, []);
  assert.equal(dispatched.closed, 0);
});

test("a takeover cancelled while settings are generated does not open a tab", async () => {
  for (const role of ["task-takeover", "owner-takeover"]) {
    const h = harness(), panel = h.panel();
    const run = { dir: "/r/.cc-dispatch/dev-one", kind: "dev", calls: [], parent: "t1", hd: "/hd.py" };
    const topic = { ...topicOf({ k1: { run: "dev-one", title: "实现" } }, {}, [run]), repo: "/r" };
    const props = role === "task-takeover" ? panel.taskTakeoverProps(topic, topic.tasks[0])
      : { role, topic: panel.topicProps(topic), programs, repo: "/r", space: "space-a", hd: "/hd.py" };
    const view = await h.dialog(props);
    view.pick = "claude-code";
    h.setSettingsReply(() => {
      view[role === "task-takeover" ? "takeoverGeneration" : "notesGeneration"]++;
      return { ok: true, out: `SETTINGS=${mainSettings}` };
    });
    await h.click(byId(view.renderDialog(), "go"));
    assert.deepEqual(h.calls.at(-1).args, ["main-settings"]);
    assert.deepEqual(h.actions, []);
    assert.equal(h.closed, 0);
  }
});

test("a live owner shows its program and activity and focuses its pane", async () => {
  const h = harness(), panel = h.panel(), topic = topicOf();
  h.setTerms([term("working")]); h.setPanes([{ terminal: "t1", pane: "owner-pane" }]);
  const root = panel.renderOwner(colors, topic);
  assert.match(texts(root).join(""), /Claude Code · 忙/);
  const k = model.topicKey(topic);
  assert.equal(byId(root, `summon-owner-${k}`).attrs.on_click, undefined);
  assert.equal(byId(root, `summon-owner-${k}`).attrs.tooltip, "负责人还在");
  assert.equal(byId(root, `reopen-owner-${k}`).attrs.on_click, undefined);
  await h.click(byId(root, `jump-owner-${k}`));
  assert.deepEqual(h.actions[0], { name: "pane.focus", args: { pane: "owner-pane" } });
  await h.click(byId(root, `change-owner-${k}`));
  assert.equal(h.overlays[0].props.role, "owner-takeover");
});

test("summon errors remain visible and do not launch an unavailable program", async () => {
  const h = harness(), panel = h.panel(), topic = { ...topicOf(), repo: "/r" };
  h.setPrograms(programs.map((program) => ({ ...program, installed: false })));
  await h.click(byId(panel.renderOwner(colors, topic), `summon-owner-${model.topicKey(topic)}`));
  const view = await h.dialog(h.overlays[0].props);
  const dialogRoot = view.renderDialog();
  assert.match(texts(dialogRoot).join("\n"), /找不到模型配置中可用的默认 agent 程序/);
  assert.equal(byId(dialogRoot, "go").attrs.on_click, undefined);
  assert.equal(h.actions.length, 0);
});

test("new Topic only sends the literal title and never binds the focused agent", async () => {
  const h = harness(), view = await h.dialog({ role: "newtopic", repo: "/r", owner: "t1", ownerName: "Claude" });
  view.titleBox.text = "--中文 $(literal)\n下一行";
  assert.doesNotMatch(texts(view.renderDialog()).join(""), /负责人/);
  await h.click(byId(view.renderDialog(), "go"));
  assert.deepEqual(h.calls[0].args, ["topic", "init", "--repo", "/r", "--title=--中文 $(literal)\n下一行"]);
  assert.equal(h.closed, 1);
});

test("dispatch and NEXT use dispatch as user without launch and pass MESSAGE verbatim to a local tab", async () => {
  const message = '执行 Task\n中文 "quotes" $(literal) `literal`';
  for (const next of [false, true]) {
    const h = harness();
    const task = { id: "k1", title: "实现", kind: "dev", detail: "" };
    const p = { role: "dispatch", repo: "/r", on: "remote", hd: "/hd.py", space: "space-a", programs,
      topic: { ...topicOf(), repo: "/r" }, ...(next ? { next: { from: "k0", title: "下一步", kind: "dev", detail: "输入" } } : { task }) };
    h.setReply((args) => ({ ok: true, out: args[1] === "task-add" ? "TASK=k2"
      : `REQUEST=r1\nAGENT=claude\nMESSAGE=${JSON.stringify(message)}` }));
    const view = await h.dialog(p), root = view.renderDialog();
    assert.equal(byId(root, "executor-owner"), undefined);
    assert.equal(byId(root, "executor-claude-code").attrs.border_color, colors.accent);
    await h.click(byId(root, "go"));
    assert.equal(view.failed, null);
    assert.deepEqual(h.calls.findLast((call) => call.args[1] === "dispatch").args, ["topic", "dispatch", "--repo", "/r", "--topic", "A",
      "--task", next ? "k2" : "k1", "--as-user", "--no-launch", "--agent", "claude-code"]);
    if (next) assert.ok(h.calls.some((call) => call.args[1] === "task-add" && call.args.includes("k0")));
    assert.deepEqual(h.actions[0], { name: "tab.new", args: { space: "space-a", folder: "/r",
      argv: ["claude", "--dangerously-skip-permissions", "--settings", mainSettings], task: message } });
    assert.deepEqual(h.calls.at(-1).args, ["main-settings"]);
    assert.equal(h.scripts.at(-1).options.on, "remote");
    assert.equal(h.closed, 1);
  }
});

test("dispatch defaults to the Task kind's configured program rather than the Topic owner", async () => {
  const h = harness();
  h.setTerms([term()]);
  h.setTable({ ...dispatchConfig, tasks: { ...dispatchConfig.tasks, dev: { owner: "codex" } } });
  h.setReply(() => ({ ok: true, out: 'REQUEST=r1\nAGENT=codex\nMESSAGE="执行"' }));
  const view = await h.dialog({ role: "dispatch", repo: "/r", space: "space-a", programs,
    topic: topicOf(), task: { id: "k1", kind: "dev", title: "实现", detail: "" } });
  assert.equal(byId(view.renderDialog(), "executor-codex").attrs.border_color, colors.accent);
  await h.click(byId(view.renderDialog(), "go"));
  assert.deepEqual(h.actions[0].args.argv, ["codex", "--dangerously-bypass-approvals-and-sandbox"]);
});

test("dispatch dialog only lists configured agents and waits for the dispatch table without flashing defaults", async () => {
  const h = harness();
  const extraPrograms = [
    ...programs,
    { key: "antigravity", name: "Antigravity", installed: true, run: ["agy"] },
    { key: "cursor", name: "Cursor", installed: true, run: ["cursor"] },
  ];
  h.setPrograms(extraPrograms);
  h.setTable({
    ...dispatchConfig,
    agents: { claude: { model: "claude-opus-5-5", effort: "medium" }, agy: { model: "gemini-4-neon", effort: "medium" } },
    tasks: { ...dispatchConfig.tasks, dev: { owner: "agy" } },
  });
  h.setReply(() => ({ ok: true, out: 'REQUEST=r1\nAGENT=agy\nMESSAGE="按 cc-herdr-dispatch-dev skill 执行，参数：--topic A --task k1 --request r1"' }));
  const view = await h.dialog({ role: "dispatch", repo: "/r", space: "space-a", programs: extraPrograms,
    topic: topicOf(), task: { id: "k1", kind: "dev", title: "实现", detail: "" } });
  // Before table arrives, configuredAgentChoices must not fall back to herdr's full installed list.
  assert.deepEqual(plain(view.configuredAgentChoices(extraPrograms, null)), []);
  const root = view.renderDialog();
  assert.ok(byId(root, "executor-claude-code"));
  assert.ok(byId(root, "executor-antigravity"));
  assert.equal(byId(root, "executor-codex"), undefined);
  assert.equal(byId(root, "executor-cursor"), undefined);
  assert.equal(byId(root, "executor-antigravity").attrs.border_color, colors.accent);
  await h.click(byId(root, "go"));
  assert.deepEqual(h.actions[0], {
    name: "tab.new",
    args: {
      space: "space-a",
      folder: "/r",
      argv: ["agy", "--dangerously-skip-permissions", "-i"],
      task: "按 cc-herdr-dispatch-dev skill 执行，参数：--topic A --task k1 --request r1",
    },
  });
});

test("invalid MESSAGE and failed launches keep dispatch open with the saved request recoverable", async () => {
  for (const message of ["not-json", "null", '""', '{"wrong":true}', '"已保存"']) {
    const h = harness();
    h.setReply(() => ({ ok: true, out: `REQUEST=r1\nAGENT=claude\nMESSAGE=${message}` }));
    if (message === '"已保存"') h.setRunReply(() => { throw new Error("打开标签页失败"); });
    const view = await h.dialog({ role: "dispatch", repo: "/r", programs, topic: topicOf(),
      task: { id: "k1", kind: "dev", title: "实现", detail: "" } });
    await h.click(byId(view.renderDialog(), "go"));
    assert.match(view.failed, /MESSAGE|没有返回首条消息|打开标签页失败/);
    assert.equal(h.closed, 0);
    assert.equal(view.sending, false);
    assert.equal(h.actions.length, message === '"已保存"' ? 1 : 0);
  }
});

test("opening a queued Task opens the dispatch agent picker dialog and launches the chosen agent", async () => {
  const h = harness(), panel = h.panel();
  const topic = { ...topicOf({ k1: { request: { id: "same", type: "dispatch", target: "new_tab", agent: "codex", delivered_at: null } } }), repo: "/r" };
  const task = topic.tasks[0];
  h.setReply(() => ({ ok: true, out: 'REQUEST=same\nAGENT=codex\nMESSAGE="重开原请求"' }));
  panel.fold.set(`${model.topicKey(topic)}|k1`, true);
  await h.click(byId(panel.renderTask(colors, topic, task), `open-tab-${model.topicKey(topic)}|k1`));
  assert.equal(h.overlays.length, 1);
  assert.equal(h.overlays[0].props.role, "dispatch");
  assert.equal(h.actions.length, 0);
  const view = await h.dialog(h.overlays[0].props);
  await h.click(byId(view.renderDialog(), "go"));
  assert.equal(h.closed, 1);
  assert.deepEqual(h.calls.at(-1).args, ["topic", "dispatch", "--repo", "/r", "--topic", "A", "--task", "k1", "--as-user", "--no-launch", "--agent", "codex"]);
  assert.deepEqual(h.actions[0], { name: "tab.new", args: { space: "space-a", folder: "/r", argv: ["codex", "--dangerously-bypass-approvals-and-sandbox"], task: "重开原请求" } });
  for (const extra of [{ runDir: "/r/.cc-dispatch/dev-one" }, { run: { calls: [] } }]) {
    assert.equal(byId(panel.renderTask(colors, topic, { ...task, ...extra }), `open-tab-${model.topicKey(topic)}|k1`), undefined);
  }
});

test("queued new_tab Task dispatch from an agent auto-opens the dispatch agent picker dialog once", async () => {
  const h = harness(), panel = h.panel();
  const topic = { ...topicOf({ k1: { kind: "test", request: { id: "r-skill", type: "dispatch", target: "new_tab", agent: "claude",
    delivered_at: null, approved: { by: "owner", words: "去跑测试" } } } }), repo: "/r" };
  panel.topics = [topic];
  panel.rebuildDerived();
  panel.promptQueuedDispatches({ on: null });
  assert.equal(h.overlays.length, 1);
  assert.equal(h.overlays[0].props.role, "dispatch");
  assert.equal(h.overlays[0].props.task.id, "k1");
  // Polling again with the same request id does not re-open the dialog
  panel.promptQueuedDispatches({ on: null });
  assert.equal(h.overlays.length, 1);
});

test("finishing Tasks expose a body wrap-up bar and menu action without crowding the title bar", async () => {
  const h = harness(), panel = h.panel();
  const run = { dir: "/r/.cc-dispatch/dev-one", kind: "dev",
    calls: [{ call: "t1", state: "finished", status: "merged", title: "T1" }] };
  const topic = { ...topicOf({ k1: { kind: "dev", title: "模型弹窗", run: "dev-one" } }, {}, [run]), repo: "/r" };
  const task = topic.tasks[0], k = `${model.topicKey(topic)}|k1`;
  panel.fold.set(k, false);
  const card = panel.renderTask(colors, topic, task);
  // Title bar stays clean; finishing bar sits inside the expanded body
  assert.equal(byId(byId(card, `task-${k}`), `finishing-done-${k}`), undefined);
  assert.ok(byId(card, `finishing-${k}`), "finishing bar should appear in expanded body");
  assert.ok(byId(byId(card, `task-menu-${k}-list`), `finish-task-${k}`), "agent menu should also offer 标记完成");
  await h.click(byId(card, `finishing-done-${k}`));
  assert.equal(h.overlays.length, 1);
  assert.equal(h.overlays[0].props.role, "task-finish");
  const view = await h.dialog(h.overlays[0].props);
  view.lineBox.text = "完成模型弹窗改造";
  view.openBox.text = "后续观察缓存命中率";
  await h.click(byId(view.renderDialog(), "go"));
  assert.equal(h.closed, 1);
  assert.deepEqual(h.calls.at(-1).args, ["topic", "finish", "--run", "/r/.cc-dispatch/dev-one",
    "--line=完成模型弹窗改造", "--open=后续观察缓存命中率"]);
});

test("cleanup dialog supports one-click global migration backup removal, batch archive, and guarded direct batch delete", async () => {
  const h = harness(), panel = h.panel();
  const ended1 = { ...topicOf({ k1: { kind: "dev", title: "已完成1", finished_at: 10 } }, { title: "已结束 1" }), id: "A", repo: "/r" };
  const ended2 = { ...topicOf({ k1: { kind: "fix", title: "已完成2", finished_at: 10 } }, { title: "已结束 2" }), id: "B", repo: "/r" };
  const activeRun = { dir: "/r/.cc-dispatch/dev-live", kind: "dev",
    calls: [{ call: "t1", state: "live", status: "working", title: "T1" }] };
  const active = { ...topicOf({ k1: { kind: "dev", title: "进行中", run: "dev-live" } }, { title: "进行中 Topic" }, [activeRun]), id: "C", repo: "/r" };
  panel.topics = [ended1, ended2, active];
  panel.spaceSplit = { mine: panel.topics, others: [] };
  panel.topicOrder = model.orderTopics(panel.topics);

  // Open cleanup dialog from more menu
  const more = panel.renderMore(colors);
  await h.click(byId(more, "cleanup"));
  assert.equal(h.overlays.at(-1).props.role, "cleanup");

  // 1. Global migration backups tab: two-step one-click clear all migration backups
  const backupPlan = { plan: "p-bak", kinds: { backups: { items: [
    { id: "b1", kind: "migrate", target: "/home/.cc-dispatch/backups/migrate-1", why: "迁移备份", safe: false },
    { id: "b2", kind: "migrate", target: "/home/.cc-dispatch/backups/migrate-2", why: "迁移备份", safe: false },
  ] } } };
  h.setReply((args) => args[0] === "clean" && args[1] === "plan"
    ? { ok: true, out: JSON.stringify(backupPlan) }
    : { ok: true, out: "REMOVED=2\nFAILED=0" });
  const view = await h.dialog(h.overlays.at(-1).props);
  let root = view.renderDialog();
  assert.ok(byId(root, "cleanup-run-all-migrate"));
  await h.click(byId(root, "cleanup-run-all-migrate")); // first click arms confirmation
  await h.click(byId(view.renderDialog(), "cleanup-run-all-migrate")); // second click runs clean run
  const runCall = h.calls.find((c) => c.args[0] === "clean" && c.args[1] === "run");
  assert.deepEqual(runCall.args, ["clean", "run", "--kind=backups", "--plan", "p-bak", "--select", "b1", "--select", "b2"]);

  // 2. Batch archive tab: active Topic is blocked, ended Topics can be selected & archived together
  await h.click(byId(view.renderDialog(), "cleanup-tab-archive"));
  root = view.renderDialog();
  assert.ok(byId(root, `archive-blocked-${model.topicKey(active)}`));
  assert.equal(byId(root, `archive-blocked-${model.topicKey(active)}`).attrs.on_click, undefined);
  await h.click(byId(root, "cleanup-select-archivable"));
  h.setReply(() => ({ ok: true, out: "ARCHIVED=1" }));
  await h.click(byId(view.renderDialog(), "go"));
  const archiveCalls = h.calls.filter((c) => c.args[0] === "topic" && c.args[1] === "archive");
  assert.equal(archiveCalls.length, 2);
  // Dialog refreshes its own state immediately even when blockProps returns fresh props
  const afterArchive = view.renderDialog();
  assert.equal(byId(afterArchive, `archive-pick-${model.topicKey(ended1)}`), undefined);
  assert.equal(byId(afterArchive, `archive-pick-${model.topicKey(ended2)}`), undefined);

  // 3. Batch delete tab: ended/archived selectable, active blocked; opens purge overlay with includeEnded
  const h2 = harness(), panel2 = h2.panel();
  const d1 = { ...topicOf({ k1: { kind: "dev", title: "已完成1", finished_at: 10 } }, { title: "已结束 1" }), id: "A", repo: "/r" };
  const d2 = { ...topicOf({ k1: { kind: "fix", title: "已完成2", finished_at: 10 } }, { title: "已结束 2" }), id: "B", repo: "/r" };
  const dActive = { ...topicOf({ k1: { kind: "dev", title: "进行中", run: "dev-live" } }, { title: "进行中 Topic" }, [activeRun]), id: "C", repo: "/r" };
  panel2.topics = [d1, d2, dActive];
  panel2.spaceSplit = { mine: panel2.topics, others: [] };
  panel2.topicOrder = model.orderTopics(panel2.topics);
  panel2.openCleanup("delete");
  const delView = await h2.dialog(h2.overlays.at(-1).props);
  root = delView.renderDialog();
  assert.ok(byId(root, `delete-blocked-${model.topicKey(dActive)}`));
  assert.equal(byId(root, `delete-blocked-${model.topicKey(dActive)}`).attrs.on_click, undefined);
  await h2.click(byId(root, "cleanup-select-ended"));
  await h2.click(byId(delView.renderDialog(), "go"));
  const purgeProps = h2.overlays.at(-1).props;
  assert.equal(purgeProps.role, "purge");
  assert.equal(purgeProps.groups[0].includeEnded, true);
  assert.deepEqual(purgeProps.groups[0].items.map((t) => t.id), ["A", "B"]);
});

test("Topic summaries read decisions on their source machine and display them above the timeline", async () => {
  const h = harness(), panel = h.panel();
  panel.ctx.on = "remote";
  const topic = { ...topicOf(), dir: "/r/.cc-dispatch/topics/A", repo: "/r" };
  const decisions = "## 2026-12-10T16:00:00+08:00 · 用户\n\n按方案实施。\n\n## 2026-12-10T16:01:00+08:00 · Task k1\n\n保留接口。\n";
  h.files.set(`${topic.dir}/decisions.md`, decisions);
  await h.click(byId(node().children(panel.renderTopic(colors, topic)), `summary-${model.topicKey(topic)}`));
  const props = h.overlays[0].props;
  assert.equal(props.decisions, decisions);
  assert.ok(h.reads.some((read) => read.path === `${topic.dir}/decisions.md` && read.options.on === "remote"));
  const view = await h.dialog(props), root = view.renderDialog();
  assert.match(texts(root).join(""), /决定记录 · 2 条/);
  assert.equal(byId(root, "decisions-content"), undefined);
  await h.click(byId(root, "decisions-toggle"));
  const expanded = view.renderDialog(), all = elements(expanded);
  assert.ok(byId(expanded, "decisions-content"));
  const timeline = all.filter((element) => element.attrs.id === "timeline").at(-1);
  assert.ok(timeline);
  assert.ok(all.indexOf(byId(expanded, "topic-decisions")) < all.indexOf(timeline));
});

test("an absent owner with a recorded session reopens it in a new tab; an open one is not reopened", async () => {
  const h = harness(), panel = h.panel();
  const gone = { agent: "claude", terminal: "t9", session: "s-old", space: "space-a" };
  const topic = { ...topicOf({}, { owner: gone }), repo: "/r", dir: "/r/.cc-dispatch/topics/A" };
  h.setReply((args) => ({ ok: true, out: `WHO=owner\nAGENT=claude\nCWD=/r/sub\nARGV=${JSON.stringify(["claude", "--settings", mainSettings, "--resume", "s-old"])}\nMESSAGE="接回 Topic"` }));
  await h.click(byId(panel.renderOwner(colors, topic), `reopen-owner-${model.topicKey(topic)}`));
  await h.drain();
  assert.equal(panel.error, null);
  assert.deepEqual(h.calls.at(-1).args, ["topic", "reopen", "--repo", "/r", "--topic", "A"]);
  assert.deepEqual(h.actions, [{ name: "tab.new", args: { space: "space-a", folder: "/r/sub",
    argv: ["claude", "--settings", mainSettings, "--resume", "s-old"], task: "接回 Topic" } }]);
  assert.equal(h.calls.length, 1);
  // The earlier owner's session still open in another terminal: not reopened.
  const moved = { ...topicOf({}, { owner: { agent: null, terminal: null, session: null },
    owner_changes: [{ from: { agent: "claude", terminal: "t1", session: "s-old" }, to: {}, at: 1 }] }), repo: "/r" };
  h.setTerms([term()]);
  const item = byId(panel.renderOwner(colors, moved), `reopen-owner-${model.topicKey(moved)}`);
  assert.equal(item.attrs.on_click, undefined);
  assert.equal(item.attrs.tooltip, "原负责人的 session 还开在别的终端里");
  h.setTerms([]);
  assert.equal(typeof byId(panel.renderOwner(colors, moved), `reopen-owner-${model.topicKey(moved)}`).attrs.on_click, "function");
});

test("a Task's title locate button switches to its live terminal and its agent menu reopens its recorded session", async () => {
  const h = harness(), panel = h.panel(), topic = { ...topicOf(), repo: "/r" };
  const task = { id: "k1", title: "K1", kind: "dev", runDir: "/r/.cc-dispatch/dev-x", run: { dir: "/r/.cc-dispatch/dev-x", parent: "t1", calls: [] }, session: "s-task", dependsOn: [], artifacts: [] };
  const key = `${model.topicKey(topic)}|k1`;
  h.setTerms([term()]); h.setPanes([{ terminal: "t1", pane: "task-pane" }]);
  let menu = panel.renderTaskAgentMenu(colors, topic, task, "A:k1", "active");
  assert.equal(byId(menu, "jump-task-A:k1"), undefined);
  assert.equal(byId(menu, "reopen-task-A:k1").attrs.tooltip, "主 agent 还在");
  const liveRow = panel.renderTask(colors, topic, task);
  await h.click(byId(liveRow, `locate-task-${key}`));
  assert.deepEqual(h.actions[0], { name: "pane.focus", args: { pane: "task-pane" } });
  h.setTerms([]); h.setPanes([]);
  const closedRow = panel.renderTask(colors, topic, task);
  assert.equal(byId(closedRow, `locate-task-${key}`).attrs.on_click, undefined);
  menu = panel.renderTaskAgentMenu(colors, topic, task, "A:k1", "active");
  h.setReply(() => ({ ok: true, out: `ARGV=["codex", "resume", "s-task"]\nCWD=/r\nMESSAGE="接回运行"` }));
  await h.click(byId(menu, "reopen-task-A:k1"));
  await h.drain();
  assert.deepEqual(h.calls.at(-1).args, ["topic", "reopen", "--repo", "/r", "--topic", "A", "--task", "k1"]);
  assert.deepEqual(h.actions.at(-1), { name: "tab.new", args: { space: "space-a", folder: "/r", argv: ["codex", "resume", "s-task"], task: "接回运行" } });
  const unknown = panel.renderTaskAgentMenu(colors, topic, { ...task, session: null }, "A:k1", "active");
  assert.equal(byId(unknown, "reopen-task-A:k1").attrs.tooltip, "没有记下这个 Task 的 session");
});

test("the locate button scrolls to the Topic or Task the window in front belongs to, else says none", async () => {
  const h = harness(), panel = h.panel();
  const run = { dir: "/r/.cc-dispatch/dev-x", parent: "t-main", calls: [{ call: "T1", address: "t-helper" }] };
  const topic = { ...topicOf({}, { owner: { agent: "claude", terminal: "t-owner", session: "s1" } }), repo: "/r" };
  const task = { id: "k1", runDir: run.dir, run };
  Object.assign(topic, { tasks: [task], runs: [run] });
  Object.assign(panel, { topics: [topic], spaceSplit: { mine: [topic], others: [] }, topicOrder: { running: [topic], paused: [], ended: [], archived: [] } });
  panel.fold.set(model.topicKey(topic), true);
  h.setFocused({ terminal: "t-owner" });
  panel.locate(h.cx);
  assert.equal(panel.fold.get(model.topicKey(topic)), false);
  assert.deepEqual(plain(panel.jump), { key: `topic:${model.topicKey(topic)}`, steps: 1 });
  for (const where of [{ terminal: "t-main" }, { terminal: "t-main", shown: "t-helper" }]) {
    panel.jump = null; h.setFocused(where);
    panel.locate(h.cx);
    assert.deepEqual(plain(panel.jump), { key: `${model.topicKey(topic)}|k1`, steps: 2 });
  }
  // The title stays lit for five seconds, then goes back.
  assert.equal(panel.flash.key, `${model.topicKey(topic)}|k1`);
  panel.fold.set(`${model.topicKey(topic)}|k1`, false);
  const taskCard = panel.renderTask(colors, topic, task);
  const taskHeader = byId(taskCard, `task-${model.topicKey(topic)}|k1`);
  assert.equal(taskCard.attrs.border_color, colors.accent);
  assert.equal(taskHeader.attrs.bg, colors.selected);
  assert.equal(taskHeader.attrs.border_l, undefined);
  assert.equal(taskHeader.attrs.border_color, colors.border);
  const lit = h.afters.at(-1);
  assert.equal(lit.ms, 5000);
  lit.fn(h.cx);
  assert.equal(panel.flash, null);
  // A session reopened from the panel is found by the session in its command, before it takes the run back.
  task.session = "s-task";
  h.setTerms([{ address: "t-new", argv: ["/bin/zsh", "-l"], foreground: { argv: ["codex", "resume", "s-task"] } }]);
  panel.jump = null; h.setFocused({ terminal: "t-new" });
  panel.locate(h.cx);
  assert.deepEqual(plain(panel.jump), { key: `${model.topicKey(topic)}|k1`, steps: 2 });
  h.setTerms([{ address: "t-new", argv: ["/bin/zsh", "-lic", "\"$@\"; exec \"$0\" -li", "/bin/zsh", "claude", "--resume", "s1"] }]);
  topic.owner = { agent: null, terminal: null, session: null };
  topic.ownerChanges = [{ from: { agent: "claude", terminal: "t-owner", session: "s1" } }];
  panel.locate(h.cx);
  assert.deepEqual(plain(panel.jump), { key: `topic:${model.topicKey(topic)}`, steps: 1 });
  h.setTerms([]);
  panel.jump = null; h.setFocused({ terminal: "t-other" });
  panel.locate(h.cx);
  assert.equal(panel.jump, null);
  assert.equal(h.notifications.at(-1).title, "没找到对应的 Topic 或 Task");
});
