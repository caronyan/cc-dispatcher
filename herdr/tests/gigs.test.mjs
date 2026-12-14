import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";
import * as model from "../cc-dispatch/mods/cc-dispatch/model.js";
import { loadRuns } from "../cc-dispatch/mods/cc-dispatch/loader.js";
import * as stats from "../cc-dispatch/mods/cc-dispatch/stats.js";
import * as bg from "../cc-dispatch/mods/cc-dispatch/bg.js";

const run = "gig-20261214-153000-a1b2", dir = `/r/.cc-dispatch/${run}`;
const section = (sep, path, value) => `\n${sep}${path}\n${JSON.stringify(value)}`;
const gigs = {
  g1: { title: "核对清单", run, agent: "claude", terminal: "t1", mode: "read",
    created_at: 10, finished_at: 30.5, summary_line: "清单一致" },
  g2: { title: "补充样例", run: "gig-20261214-153010-b123", agent: "codex", terminal: "t2", mode: "write",
    created_at: 20.25, finished_at: null, summary_line: null },
};

function snapshot() {
  const stdout = section(model.SEP, `${dir}/agents/check/meta.json`, {
    call: "check", name: "gig-check", title: "检查差异", agent: "codex", mode: "read", round: 1,
    started_at: 11, mains: [], open: false, report_check: "ok",
  }) + section(model.TOPIC_SEP, "/r/.cc-dispatch/topics/a/topic.json", { id: "a", gigs })
    + section(model.TOPIC_SEP, "/r/.cc-dispatch/topics/old/topic.json", { id: "old", created_at: 25 })
    + section(model.STATE_SEP, `${dir}/state.json`, { topic: "a", gig: "g1", finished: 30.5 })
    + section(model.STATE_SEP, `/other/.cc-dispatch/${run}/state.json`, { topic: "a", gig: "g1" })
    + section(model.STATE_SEP, `/other/.cc-dispatch/${gigs.g2.run}/state.json`, { topic: "a", gig: "g2" });
  return loadRuns({ sh: async () => ({ code: 0, stdout }) }, "/r", [], ["/other/.cc-dispatch"]);
}

test("gigs bind only to local runs and update the Topic at creation and completion", async () => {
  const { topics: [topic, old], runs } = await snapshot();
  const local = runs.find((r) => r.dir === dir);
  assert.equal(model.kindOf(run), "gig");
  assert.equal(local.kind, "gig");
  assert.ok(!model.KINDS.includes("gig"));
  assert.deepEqual(topic.tasks, []);
  assert.deepEqual(topic.runs, [local]);
  assert.deepEqual(topic.gigs, [
    { id: "g2", title: "补充样例", agent: "codex", mode: "write", createdAt: 20250,
      finishedAt: null, summaryLine: null, status: "running", run: null },
    { id: "g1", title: "核对清单", agent: "claude", mode: "read", createdAt: 10000,
      finishedAt: 30500, summaryLine: "清单一致", status: "done", run: local },
  ]);
  assert.equal(topic.updatedAt, 30500);
  assert.deepEqual(old.gigs, []);
  const [started] = model.buildTopics([], { a: { topic: { id: "a", gigs: { g2: gigs.g2 } } } });
  assert.equal(started.updatedAt, 20250);
});

function node() {
  const proxy = new Proxy({ attrs: {}, nodes: [] }, { get: (target, key) => key in target ? target[key] : (...args) => {
    if (key === "child") target.nodes.push(args[0]);
    else if (key === "children") target.nodes.push(...args[0]);
    else if (key === "when") { if (args[0]) args[1](proxy); }
    else target.attrs[key] = args[0];
    return proxy;
  } });
  return proxy;
}
const texts = (root) => typeof root === "string" ? [root] : root?.nodes.flatMap(texts) ?? [];
const elements = (root) => root && typeof root === "object" ? [root, ...root.nodes.flatMap(elements)] : [];
const byId = (root, id) => elements(root).find((el) => el.attrs.id === id);

test("Gigs precedes backlog and folds independently, with call details and no creation controls", async () => {
  const source = readFileSync(new URL("../cc-dispatch/mods/cc-dispatch/main.js", import.meta.url), "utf8")
    .replace(/^import .*;\n/gm, "").replace("export default class Dispatch", "class Dispatch");
  const { Dispatch, TASK_KINDS, KIND_GUIDE } = vm.runInNewContext(`${source}\n({ Dispatch, TASK_KINDS, KIND_GUIDE })`, {
    ...model, ...stats, ...bg, View: class {}, div: node, h_flex: node, v_flex: node, svg: node, image: node,
    Popover: { new: node }, ScrollHandle: { new: node }, settings: () => ({}), blockProps: () => ({ role: "panel" }),
    terminals: () => [], agents: () => [], focused: () => null, spaces: () => [],
  });
  assert.ok(!TASK_KINDS.includes("gig") && !("gig" in KIND_GUIDE));
  const panel = new Dispatch(), cx = { timer: { every() {} }, notify() {} };
  panel.init({}, cx);
  Object.assign(panel, await snapshot());
  const [topic, old] = panel.topics, key = `gigs|${model.topicKey(topic)}`;
  const render = (item) => node().children(panel.renderTopic({}, item));
  assert.ok(!byId(render(topic), key));
  for (const item of panel.topics) panel.fold.set(model.topicKey(item), false);
  assert.ok(!texts(render(old)).some((text) => text.startsWith("Gigs")));
  const closed = render(topic);
  assert.match(texts(closed).join(" "), /Gigs 2 条 Backlog 0 条/);
  assert.ok(!texts(closed).includes("核对清单"));
  byId(closed, key).attrs.on_click({}, cx);
  const open = render(topic), row = byId(open, `${key}|g1`);
  assert.deepEqual(texts(byId(open, `${key}|g2`)), ["补充样例", "进行中"]);
  assert.deepEqual(texts(row).slice(0, 3), ["核对清单", "已完成", "清单一致"]);
  assert.ok(texts(row).includes("check 检查差异") && texts(row).includes("codex"));
  assert.equal(byId(row, `mark-${dir}#check`).attrs.tooltip, "已完成");
  assert.equal(texts(open).filter((text) => text === "+ 添加").length, 1);
  assert.ok(!panel.groupFold.has(`backlog|${model.topicKey(topic)}`));
  byId(open, key).attrs.on_click({}, cx);
  assert.ok(!byId(render(topic), `${key}|g1`));
});
