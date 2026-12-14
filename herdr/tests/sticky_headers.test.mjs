import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";
import * as model from "../cc-dispatch/mods/cc-dispatch/model.js";
import * as loader from "../cc-dispatch/mods/cc-dispatch/loader.js";
import * as bg from "../cc-dispatch/mods/cc-dispatch/bg.js";
import * as stats from "../cc-dispatch/mods/cc-dispatch/stats.js";

const source = readFileSync(new URL("../cc-dispatch/mods/cc-dispatch/main.js", import.meta.url), "utf8")
  .replace(/^import .*;\n/gm, "").replace("export default class Dispatch", "class Dispatch");
const section = (sep, path, data) => `\n${sep}${path}\n${JSON.stringify(data)}`;
const taskKey = (topic, id) => `${model.topicKey(topic)}|${id}`;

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
const texts = (root) => typeof root === "string" ? [root] : root?.nodes?.flatMap(texts) ?? [];
const byId = (root, id) => elements(root).find((el) => el.attrs.id === id);

test("stickyHeaders computes 2-level Topic + Task sticky state and push-out offsets", () => {
  const topicA = { id: "A", repo: "/r", title: "Topic A" };
  const topicB = { id: "B", repo: "/r", title: "Topic B" };
  const task1 = { id: "k1", title: "Task 1", kind: "dev" };
  const task2 = { id: "k2", title: "Task 2", kind: "fix" };

  const slots = [
    { key: "tA-head", mt: 14, topic: topicA, task: null, isTopicHead: true, topicFolded: false },
    { key: "tA-k1", mt: 0, topic: topicA, task: task1, isTask: true, taskFolded: false },
    { key: "tA-k2", mt: 0, topic: topicA, task: task2, isTask: true, taskFolded: true },
    { key: "tA-foot", mt: 0, topic: topicA, task: null },
    { key: "tB-head", mt: 14, topic: topicB, task: null, isTopicHead: true, topicFolded: false },
    { key: "tB-k1", mt: 0, topic: topicB, task: { id: "b1", title: "Task B1", kind: "test" }, isTask: true, taskFolded: false },
  ];
  // Topic A: [14..454] (head 14..114, k1 114..374, k2 374..414, foot 414..454)
  // Topic B: [468..868] (head 468..568, b1 568..868)
  const heights = new Map([
    ["tA-head", 100],
    ["tA-k1", 260],
    ["tA-k2", 40],
    ["tA-foot", 40],
    ["tB-head", 100],
    ["tB-k1", 300],
  ]);

  // At top of list: nothing sticky
  let s = model.stickyHeaders(slots, heights, 0, 300);
  assert.equal(s.topic, null);
  assert.equal(s.task, null);

  // Scrolled slightly past Topic A top (14 + 4 = 18): Level 1 Topic A sticks, Task 1 not yet reached
  s = model.stickyHeaders(slots, heights, 40, 300);
  assert.equal(s.topic, topicA);
  assert.equal(s.task, null);
  assert.equal(s.topicOffset, 0);

  // Scrolled past Task 1 box top (114 + 6 = 120; taskLine = scrollTop + 32 > 124 => scrollTop > 92)
  s = model.stickyHeaders(slots, heights, 130, 300);
  assert.equal(s.topic, topicA);
  assert.equal(s.task, task1);
  assert.equal(s.topicOffset, 0);
  assert.equal(s.taskOffset, 0);

  // Near bottom of Task 1 (bottom = 374; taskLine = scrollTop + 32; when scrollTop = 330, taskLine = 362, rem = 12 < 28)
  s = model.stickyHeaders(slots, heights, 330, 300);
  assert.equal(s.topic, topicA);
  assert.equal(s.task, task1);
  assert.equal(s.topicOffset, 0);
  assert.equal(s.taskOffset, 12 - model.STICKY_TASK_H);

  // Inside folded Task 2 (374..414): Level 1 Topic A stays, folded Task 2 never sticks
  s = model.stickyHeaders(slots, heights, 360, 300);
  assert.equal(s.topic, topicA);
  assert.equal(s.task, null);

  // Near bottom of Topic A (bottom = 454; when scrollTop = 440, rem = 14 < 32): Topic A slides up
  s = model.stickyHeaders(slots, heights, 440, 300);
  assert.equal(s.topic, topicA);
  assert.equal(s.task, null);
  assert.equal(s.topicOffset, 14 - model.STICKY_TOPIC_H);

  // Scrolled past Topic B head (468 + 4 = 472): switches to Topic B
  s = model.stickyHeaders(slots, heights, 490, 300);
  assert.equal(s.topic, topicB);
  assert.equal(s.task, null);
  assert.equal(s.topicOffset, 0);

  // Scrolled into Topic B's Task B1
  s = model.stickyHeaders(slots, heights, 560, 300);
  assert.equal(s.topic, topicB);
  assert.equal(s.task?.id, "b1");
});

test("panel renders 2-level sticky Topic + Task overlay with unique IDs and click-to-jump", () => {
  const dump = section(model.TOPIC_SEP, "/one/.cc-dispatch/topics/A/topic.json", {
    id: "A", title: "Long Topic Alpha", owner: { space: "space", terminal: "t1", agent: "claude" },
    tasks: {
      k1: { title: "Long Task One", kind: "dev" },
      k2: { title: "Task Two", kind: "fix" },
    },
  });
  const topics = model.buildTopics([], model.parseTopics(dump));
  const data = { runs: [], topics, states: {}, error: null };
  const scrolls = [];
  let notified = 0;
  const cx = {
    notify() { notified++; }, stop_propagation() {}, sleep: async () => {}, write_to_clipboard() {},
    timer: { every() {}, after() {} },
    spawn() {},
  };
  const context = vm.createContext({
    ...model, ...loader, ...bg, ...stats, View: class {},
    div: node, h_flex: node, v_flex: node, svg: node, image: node,
    Textarea: { new: node }, TextView: { markdown: node },
    TextareaState: { new: () => ({ value: () => "", on() {} }) },
    Popover: { new: () => node() },
    ScrollHandle: { new: () => ({ scroll_to_item(index) { scrolls.push(index); } }) },
    blockProps: () => ({ role: "panel" }), settings: () => ({}), theme: () => ({}),
    spaces: () => [{ id: "space", active: true, folder: "/one" }], focused: () => null,
    agents: () => [], terminals: () => [], layout: () => null, checking: () => true,
    knownRoots: async () => [], findRepo: async (_files, folder) => folder, loadRuns: async () => data,
    loadPurgeRequest: async () => ({ request: null, error: null }),
    knownAgents: async () => [], readTextFile: async () => null,
    openOverlay() {}, closeOverlay() {}, run() {}, notify() {}, exec: async () => ({ code: 0, stdout: "" }),
  });
  vm.runInContext(`${source}\nglobalThis.Dispatch = Dispatch;`, context);

  const panel = new context.Dispatch();
  panel.init({}, cx);
  Object.assign(panel, {
    repo: "/one", ctx: { folder: "/one", on: null }, ctxKey: "null|/one", place: "null|/one",
    runs: data.runs, topics: data.topics, states: data.states,
    refreshStats() {}, refreshQuota() {}, refreshPrograms() {},
  });
  panel.rebuildDerived();

  const topic = topics[0];
  panel.fold.set(model.topicKey(topic), false);
  panel.fold.set(taskKey(topic, "k1"), false);
  panel.fold.set(taskKey(topic, "k2"), false);

  // Initial render: no sticky headers before layout measurements
  let root = panel.renderTopics({}, cx);
  assert.equal(byId(root, "sticky-headers"), undefined);

  // Simulate GPUI on_size_change measurements for viewport and slots
  const wrap = byId(root, "topics-wrap");
  const body = byId(root, "topics");
  wrap.attrs.on_size_change({ width: 420, height: 320 }, cx);

  const headSlot = byId(root, `slot-topic-head:${model.topicKey(topic)}`);
  const k1Slot = byId(root, `slot-task:${taskKey(topic, "k1")}`);
  const k2Slot = byId(root, `slot-task:${taskKey(topic, "k2")}`);
  headSlot.attrs.on_size_change({ width: 400, height: 120 }, cx);
  k1Slot.attrs.on_size_change({ width: 400, height: 340 }, cx);
  k2Slot.attrs.on_size_change({ width: 400, height: 240 }, cx);

  // Slow incremental scroll down (-4px per tick, 10 ticks = 40px):
  // Also simulate the same wheel event bubbling from slot to body (must not double-count).
  notified = 0;
  for (let i = 0; i < 10; i++) {
    const ev = { delta: { x: 0, y: -4 }, position: { x: 50, y: 120 }, touch_phase: "moved" };
    headSlot.attrs.on_scroll_wheel(ev, cx);
    body.attrs.on_scroll_wheel(ev, cx);
  }
  assert.equal(panel.scrollTop, 40);
  assert.equal(notified, 1, "should notify once when crossing Topic sticky threshold");

  // Level 1 Topic sticks and stays stuck after stopping (zero-delta ended event)
  headSlot.attrs.on_scroll_wheel({ delta: { x: 0, y: 0 }, position: { x: 50, y: 120 }, touch_phase: "ended" }, cx);
  root = panel.renderTopics({}, cx);
  assert.ok(byId(root, "sticky-topic"), "sticky-topic should stay visible after slow scroll stops");
  assert.equal(byId(root, "sticky-task"), undefined, "sticky-task should not appear before Task k1");

  // Continue scrolling down into Task k1 (+160px -> scrollTop = 200)
  notified = 0;
  k1Slot.attrs.on_scroll_wheel({ delta: { x: 0, y: -160 }, position: { x: 50, y: 180 }, touch_phase: "moved" }, cx);
  assert.equal(panel.scrollTop, 200);
  assert.equal(notified, 1);

  // Re-render: both Level 1 (Topic) and Level 2 (Task) sticky bars should appear
  root = panel.renderTopics({}, cx);
  const stickyTopic = byId(root, "sticky-topic");
  const stickyTask = byId(root, "sticky-task");
  assert.ok(stickyTopic, "sticky-topic should be rendered");
  assert.ok(stickyTask, "sticky-task should be rendered");
  assert.ok(texts(stickyTopic).includes("Long Topic Alpha"));
  assert.ok(texts(stickyTask).includes("Long Task One"));

  // All visible node IDs must stay unique with sticky headers active
  const ids = elements(root).map((el) => el.attrs.id).filter(Boolean);
  assert.equal(new Set(ids).size, ids.length, "all visible node IDs must be unique with sticky headers");

  // Scrolling further inside Task k1 without changing sticky state should NOT trigger extra notify()
  notified = 0;
  k1Slot.attrs.on_scroll_wheel({ delta: { x: 0, y: -20 }, position: { x: 50, y: 180 }, touch_phase: "moved" }, cx);
  assert.equal(panel.scrollTop, 220);
  assert.equal(notified, 0);

  // Clicking sticky-task jumps to Task k1; clicking sticky-topic jumps to Topic A head
  stickyTask.attrs.on_click({}, cx);
  panel.renderTopics({}, cx);
  assert.equal(scrolls.at(-1), panel.anchors.get(taskKey(topic, "k1")));

  stickyTopic.attrs.on_click({}, cx);
  root = panel.renderTopics({}, cx);
  assert.equal(scrolls.at(-1), panel.anchors.get(`topic:${model.topicKey(topic)}`));
  assert.equal(byId(root, "sticky-headers"), undefined, "jumping back to Topic head clears sticky headers");
});
