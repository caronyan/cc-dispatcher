import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";
import * as model from "../cc-dispatch/mods/cc-dispatch/model.js";
import * as loader from "../cc-dispatch/mods/cc-dispatch/loader.js";
import * as bg from "../cc-dispatch/mods/cc-dispatch/bg.js";
import * as stats from "../cc-dispatch/mods/cc-dispatch/stats.js";

const record = (tasks) => ({ topic: { id: "A", tasks }, backlog: { items: [] } });
const topicSnapshot = (tasks, runs = [], states = {}) => model.buildTopics(runs, model.parseTopics(
  `\n${model.TOPIC_SEP}/r/.cc-dispatch/topics/A/topic.json\n${JSON.stringify(record(tasks).topic)}`), states);
const source = readFileSync(new URL("../cc-dispatch/mods/cc-dispatch/main.js", import.meta.url), "utf8")
  .replace(/^import .*;\n/gm, "").replace("export default class Dispatch", "class Dispatch");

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
const texts = (root) => typeof root === "string" ? [root] : root?.nodes?.flatMap(texts) ?? [];

function harness(snapshot) {
  let rendering = false, current = snapshot;
  const calls = { assignTasks: 0, splitBySpace: 0 }, pending = [], timers = [];
  const context = vm.createContext({
    ...model, ...loader, ...bg, ...stats,
    View: class {}, div: node, h_flex: node, v_flex: node, svg: node, image: node,
    Popover: { new: () => node() }, ScrollHandle: { new: () => ({ scroll_to_item() {} }) },
    settings: () => ({}), theme: () => ({}), blockProps: () => ({ role: "panel" }),
    spaces: () => [{ id: "space", active: true, folder: "/r" }],
    agents: () => [], terminals: () => [], focused: () => null, layout: () => null, checking: () => true,
    findRepo: async () => "/r", knownRoots: async () => [], loadRuns: async () => current,
    loadPurgeRequest: async () => ({ request: null, error: null }),
    loadStats: async () => ({ calls: {}, runs: {}, finished: {}, pending: {} }),
    loadBg: async () => ({ runs: {}, sessions: {} }),
    assignTasks: (...args) => {
      calls.assignTasks++;
      assert.equal(rendering, false, "background task assignment belongs to the data update");
      return bg.assignTasks(...args);
    },
    splitBySpace: (...args) => {
      calls.splitBySpace++;
      assert.equal(rendering, false, "space partitioning belongs to the data update");
      return model.splitBySpace(...args);
    },
    ...Object.fromEntries(["dependsState", "dependencyText", "nextSteps", "pendingItems"].map((name) => [name, (...args) => {
      assert.equal(rendering, false, `${name} belongs to the data update`);
      return model[name](...args);
    }])),
  });
  vm.runInContext(`${source}\nglobalThis.Dispatch = Dispatch;`, context);
  const cx = {
    notify() {}, sleep: async () => {}, timer: { every(_ms, fn) { timers.push(fn); } },
    spawn(fn) { pending.push(Promise.resolve().then(() => fn(cx))); },
  };
  const view = new context.Dispatch();
  view.init({}, cx);
  Object.assign(view, { ctx: { on: null, folder: "/r" }, ctxKey: "null|/r",
    refreshQuota() {}, refreshPrograms() {} });
  const drain = async () => { while (pending.length) await Promise.all(pending.splice(0)); };
  return {
    view, calls, context, cx, drain,
    setSnapshot(value) { current = value; },
    render() {
      rendering = true;
      try { return view.render(cx); } finally { rendering = false; }
    },
    async tick() { for (const fn of timers) fn(cx); await drain(); },
  };
}

test("resolving every edge of a dependency chain expands each task once per snapshot", () => {
  const count = 800, tasks = [];
  let expansions = 0;
  for (let i = 1; i <= count; i++) tasks.push({
    id: `k${i}`,
    get dependsOn() { expansions++; return i > 1 ? [`k${i - 1}`] : []; },
  });
  const topics = [{ id: "A", repo: "/r", tasks }];
  for (const task of tasks) assert.equal(model.dependsState(topics, topics[0], task.id).state, "pending");
  assert.ok(expansions <= count, `each of ${count} tasks should expand once, got ${expansions}`);
  const before = expansions;
  for (const task of tasks) model.dependsState(topics, topics[0], task.id);
  assert.equal(expansions, before, "an unchanged snapshot reuses the graph results");
  const changed = [{ ...topics[0], tasks: [{ id: "k1", finishedAt: 1 }] }];
  assert.equal(model.dependsState(changed, changed[0], "k1").state, "done");
});

test("cached cycle paths begin where each task's dependency walk enters the cycle", () => {
  const topics = [{ id: "A", repo: "/r", tasks: [
    { id: "k1", dependsOn: ["k2"] }, { id: "k2", dependsOn: ["k1"] }, { id: "k3", dependsOn: ["k2"] },
  ] }];
  assert.deepEqual(model.dependsState(topics, topics[0], "k1").path, ["A:k1", "A:k2", "A:k1"]);
  assert.deepEqual(model.dependsState(topics, topics[0], "k3").path, ["A:k2", "A:k1", "A:k2"]);
});

test("task groups reuse the data loaded for their snapshot and change with the next load", () => {
  const dir = "/r/.cc-dispatch/dev-one";
  const run = { dir, calls: [], live: true };
  const first = model.buildTopics([run], recordTopics(), { [dir]: { tasks: { card: { status: "running" } } } });
  const topic = first.find((item) => item.id === "A"), task = topic.tasks[0];
  let reads = 0;
  Object.defineProperty(run, "calls", { configurable: true, get() { reads++; return []; } });
  for (let i = 0; i < 10; i++) assert.equal(model.taskGroup(task, topic), task.group);
  assert.equal(reads, 0, "rendering a loaded group must not walk the run again");
  const next = model.buildTopics([run], recordTopics(), { [dir]: { finished: 1 } });
  assert.equal(next.find((item) => item.id === "A").tasks[0].group, "done");
  function recordTopics() { return { A: record({ k1: { run: "dev-one" } }) }; }
});

test("panel data updates prepare background ownership and space partitions before rendering", async () => {
  const snapshot = { runs: [], topics: topicSnapshot({ k1: {}, k2: { depends_on: ["k1"] } }),
    states: {}, error: null };
  const h = harness(snapshot);
  h.view.refresh(h.cx);
  await h.drain();
  assert.ok(h.calls.assignTasks > 0, "loading data prepares background task ownership");
  assert.ok(h.calls.splitBySpace > 0, "loading data prepares the space partition");
  const prepared = { ...h.calls };
  assert.ok(texts(h.render()).some((text) => text.includes("等 A·k1")), "folded tasks retain their prepared dependency warnings");
  h.render();
  assert.deepEqual(h.calls, prepared, "repainting unchanged data only reads the prepared results");
  await h.drain();
  const next = { ...snapshot, topics: topicSnapshot({ k1: { finished_at: 1 } }) };
  h.setSnapshot(next);
  h.view.refresh(h.cx);
  await h.drain();
  assert.equal(h.view.topics, next.topics);
  assert.ok(h.calls.splitBySpace > prepared.splitBySpace);
  h.render();
});

test("background data updates prepare assignment before notifying the next frame", async () => {
  const dir = "/r/.cc-dispatch/dev-one";
  const states = { [dir]: {} };
  const runs = model.buildRuns([], [], {}, {}, {}, states);
  const h = harness({ runs, states, topics: topicSnapshot({ k1: { run: "dev-one" } }, runs, states), error: null });
  h.view.refresh(h.cx);
  await h.drain();
  const before = h.calls.assignTasks;
  h.view.statsFor.clear();
  h.view.refreshStats(h.cx, {}, h.view.token);
  await h.drain();
  assert.ok(h.calls.assignTasks > before, "new background sessions invalidate assignment during the update");
  const prepared = h.calls.assignTasks;
  h.render();
  assert.equal(h.calls.assignTasks, prepared);
});

test("a delivery reread replaces the prepared task warnings before rendering", async () => {
  const before = { runs: [], states: {}, topics: topicSnapshot({ k1: {}, k2: { depends_on: ["k1"] } }), error: null };
  const after = { ...before, topics: topicSnapshot({ k1: { finished_at: 1 }, k2: { depends_on: ["k1"] } }) };
  const h = harness(before);
  let reads = 0;
  h.context.checking = () => false;
  h.context.loadRuns = async () => reads++ ? after : before;
  h.context.topicCmd = async () => ({ ok: true, out: "UPDATED=1" });
  h.view.refresh(h.cx);
  await h.drain();
  assert.equal(reads, 2);
  assert.equal(h.view.topics, after.topics);
  assert.equal(texts(h.render()).some((text) => text.includes("等 A·k1")), false);
});

test("space changes with the same folder refresh the prepared partition after the frame", async () => {
  const topics = topicSnapshot({ k1: {} });
  topics[0].owner = { space: "space" };
  const h = harness({ runs: [], states: {}, topics, error: null });
  h.view.refresh(h.cx);
  await h.drain();
  assert.deepEqual(Array.from(h.view.spaceSplit.mine, (topic) => topic.id), ["A"]);
  h.context.spaces = () => [
    { id: "space", active: false, folder: "/r" }, { id: "other", active: true, folder: "/r" },
  ];
  h.render();
  await h.drain();
  assert.equal(h.view.spaceSplit.mine.length, 0);
  h.render();
});

test("a read that never came back is replaced after two minutes instead of holding the panel on old content", async () => {
  const snapshot = { runs: [], topics: topicSnapshot({ k1: {} }), states: {}, error: null };
  const h = harness(snapshot);
  h.view.loading = true; h.view.loadingAt = Date.now() - 10_000;
  h.view.refresh(h.cx); await h.drain();
  assert.notEqual(h.view.topics, snapshot.topics, "a recent read still in flight is not doubled");
  h.view.loadingAt = Date.now() - 121_000;
  const token = h.view.token;
  h.view.refresh(h.cx); await h.drain();
  assert.equal(h.view.topics, snapshot.topics);
  assert.equal(h.view.loading, false);
  assert.ok(h.view.token > token, "the stuck read's results are dropped");
});
