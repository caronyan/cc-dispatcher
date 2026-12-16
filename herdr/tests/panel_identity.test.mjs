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
const plain = (value) => JSON.parse(JSON.stringify(value));
const taskKey = (topic, id = "k1") => `${model.topicKey(topic)}|${id}`;
const section = (sep, path, data) => `\n${sep}${path}\n${JSON.stringify(data)}`;
const approval = (state = "open") => ({
  id: state === "open" ? "a1" : "a2", state, from: { topic: "B", agent: "codex" },
  op: "task-edit", args: { task: "k1", detail: "Change" }, summary: "Change Task", reason: "Dependency", createdAt: 1000,
});
function snapshot(repos = ["/one", "/two"]) {
  const dump = repos.flatMap((repo) => ["A", "B"].map((id) => section(model.TOPIC_SEP,
    `${repo}/.cc-dispatch/topics/${id}/topic.json`, {
      id, title: `${repo} ${id}`, owner: { space: "space", terminal: "t1", agent: "claude" },
      follows: id === "A" ? ["B"] : [],
      tasks: { k1: { title: `${repo} ${id} Task`, depends_on: id === "A" ? ["B:k1"] : [] },
        k2: { title: `${repo} finished`, kind: "dev", finished_at: 1, summary_line: "Done" } },
    }) + section(model.BACKLOG_SEP, `${repo}/.cc-dispatch/topics/${id}/backlog.json`,
    { items: [{ id: "b1", text: `${repo} idea` }] }))).join("");
  const topics = model.buildTopics([], model.parseTopics(dump));
  for (const topic of topics) {
    topic.approvals = { open: [approval()], history: [approval("answered")], readFailed: false };
    topic.messages.unacked = 1;
  }
  return { runs: [], topics, states: {}, error: null };
}
const topicAt = (data, repo, id = "A") => model.findTopic(data.topics, id, repo);
const mainSettings = "/tmp/claude-main-settings.json";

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
const click = (root, id, cx) => {
  const button = byId(root, id);
  assert.equal(typeof button?.attrs.on_click, "function", id);
  button.attrs.on_click({}, cx);
};
const deferred = () => {
  let resolve;
  const promise = new Promise((done) => { resolve = done; });
  return { promise, resolve };
};

// The production loader builds the argv; exec only records it and never invokes a process.
function harness(initial = snapshot()) {
  let props = { role: "panel" }, data = initial, response = () => ({ code: 0, stdout: "TASK=k3\nABANDONED=k1\nDELETED=A" });
  const calls = [], scripts = [], overlays = [], actions = [], notifications = [], pending = new Set(), scrolls = [], timers = [];
  const context = vm.createContext({
    ...model, ...loader, ...bg, ...stats, View: class {},
    div: node, h_flex: node, v_flex: node, svg: node, image: node,
    Textarea: { new: node }, TextView: { markdown: node },
    TextareaState: { new: ({ value = "" } = {}) => ({ text: value, value() { return this.text; }, on() {} }) },
    Popover: { new: () => node() }, ScrollHandle: { new: () => ({ scroll_to_item(index) { scrolls.push(index); } }) },
    blockProps: () => props, settings: () => ({}), theme: () => ({}),
    spaces: () => [{ id: "space", active: true, folder: "/one" }], focused: () => null,
    agents: () => [], terminals: () => [], layout: () => null, checking: () => true,
    knownRoots: async () => [], findRepo: async (_files, folder) => folder, loadRuns: async () => data,
    loadPurgeRequest: async () => ({ request: null, error: null }),
    knownAgents: async () => [{ key: "claude", name: "Claude", installed: true, run: ["claude"] }], readTextFile: async () => null,
    openOverlay: (p) => overlays.push(plain(p)), closeOverlay() {},
    run: (name, args) => actions.push({ name, args: plain(args) }), notify: (p) => notifications.push(p),
    exec: async (program, args, options) => {
      const argv = Array.from(args).slice(3), entry = { program, args: argv, on: options.on, script: args[1] };
      scripts.push(entry);
      if (argv[1] === "table") return { code: 0, stdout: JSON.stringify({ table: { topic: { owner: "claude" },
        tasks: Object.fromEntries(["dev", "fix"].map((kind) => [kind, { owner: "claude" }])) } }) };
      if (argv[1] === "main-settings") return { code: 0, stdout: `SETTINGS=${mainSettings}` };
      if (argv[1] === "topic") calls.push(entry);
      return response(entry);
    },
  });
  vm.runInContext(`${source}\nglobalThis.Dispatch = Dispatch;`, context);
  const cx = {
    notify() {}, stop_propagation() {}, sleep: async () => {}, write_to_clipboard() {},
    timer: { every(_ms, fn) { timers.push(fn); }, after() {} },
    spawn(fn) {
      const promise = Promise.resolve().then(() => fn(cx));
      pending.add(promise);
      promise.then(() => pending.delete(promise), () => {});
    },
  };
  const panel = (repo = "/one", on = null) => {
    props = { role: "panel" };
    const view = new context.Dispatch();
    view.init({}, cx);
    Object.assign(view, { repo, ctx: { folder: repo, on }, ctxKey: `${on}|${repo}`, place: `${on}|${repo}`,
      runs: data.runs, topics: data.topics, states: data.states,
      refreshStats() {}, refreshQuota() {}, refreshPrograms() {} });
    view.rebuildDerived();
    return view;
  };
  return {
    context, cx, panel, calls, scripts, overlays, actions, notifications, scrolls,
    dialog(p) {
      props = p;
      const view = new context.Dispatch();
      view.init({}, cx);
      return view;
    },
    render(view, p = { role: "panel" }) { props = p; return view.render(cx); },
    renderDialog(view, p) { props = p; return view.renderDialog(); },
    setData(value) { data = value; },
    respond(fn) { response = fn; },
    async flush() { for (let i = 0; i < 60; i++) await Promise.resolve(); },
    async drain() { while (pending.size) await Promise.all([...pending]); },
  };
}
const dialogProps = (panel, topic, role, extra = {}) => ({
  role, topic: panel.topicProps(topic), repo: model.topicRepo(topic), on: panel.ctx.on, hd: "/hd.py", ...extra,
});

test("mixed snapshots keep Topic, Task, backlog, approval, asks and history node identities unique", () => {
  const data = snapshot(), h = harness(data), panel = h.panel();
  for (const topic of data.topics) {
    panel.fold.set(model.topicKey(topic), false);
    panel.groupFold.set(`backlog|${model.topicKey(topic)}`, false);
    panel.groupFold.set(`approval-history|${model.topicKey(topic)}`, false);
    for (const task of topic.tasks) panel.fold.set(taskKey(topic, task.id), false);
  }
  const root = panel.renderTopics({}, h.cx), ids = elements(root).map((el) => el.attrs.id).filter(Boolean);
  assert.equal(new Set(ids).size, ids.length, "all visible node IDs must be unique");
  for (const topic of data.topics) {
    for (const id of [`topic-${model.topicKey(topic)}`, `task-${taskKey(topic)}`, `backlog|${model.topicKey(topic)}|b1`,
      `approval-${model.topicKey(topic)}|a1`, `approval-${model.topicKey(topic)}|a2`, `asks-${model.topicKey(topic)}`,
      `approval-history-${model.topicKey(topic)}`, `owner-${model.topicKey(topic)}`]) assert.ok(byId(root, id), id);
  }
  assert.equal(panel.anchors.size, 12); // 8 Tasks and 4 Topic heads
});

test("folds, group folds, background history and jumps affect only their source Topic", () => {
  const data = snapshot(), h = harness(data), panel = h.panel();
  const one = topicAt(data, "/one"), two = topicAt(data, "/two");
  click(node().children(panel.renderTopic({}, one)), `topic-${model.topicKey(one)}`, h.cx);
  assert.equal(panel.fold.get(model.topicKey(one)), true);
  assert.equal(panel.fold.has(model.topicKey(two)), false);
  click(panel.renderBacklog({}, one), `backlog|${model.topicKey(one)}`, h.cx);
  assert.equal(panel.groupFold.get(`backlog|${model.topicKey(one)}`), false);
  assert.equal(panel.groupFold.has(`backlog|${model.topicKey(two)}`), false);
  panel.fold.set(taskKey(two), true);
  panel.jumpTo(one, one.tasks[0], h.cx);
  assert.equal(panel.fold.get(taskKey(one)), false);
  assert.equal(panel.fold.get(taskKey(two)), true);
  panel.anchors.set(taskKey(one), 3); panel.anchors.set(taskKey(two), 7);
  panel.scrollToJump(h.cx);
  assert.deepEqual(h.scrolls, [3]);
  const history = panel.renderBg({}, taskKey(one), { running: [], ended: [], hidden: 20, more: 0 }, 42);
  click(history, `bg-more-${taskKey(one)}`, h.cx);
  assert.equal(panel.bgMore.get(taskKey(one)), bg.BG_MORE);
  assert.equal(panel.bgMore.has(taskKey(two)), false);
  const doneTasks = Array.from({ length: 6 }, (_, i) => ({
    id: `k${i + 1}`, kind: "dev", title: `Task ${i + 1}`, startedAt: (i + 1) * 1000, finishedAt: (i + 1) * 1000 + 500,
    runDir: `/one/.cc-dispatch/dev-${i + 1}`, artifacts: [], dependsOn: [],
  }));
  const many = { ...one, tasks: doneTasks };
  const statsBox = panel.renderStats({}, many, { elapsed: 60000, commands: 12, files: 3, known: true, tokens: null, cards: null });
  const visibleGoto = elements(statsBox).map((el) => el.attrs.id).filter((id) => id?.startsWith("goto-"));
  assert.deepEqual(visibleGoto, [`goto-${taskKey(many, "k6")}`, `goto-${taskKey(many, "k5")}`, `goto-${taskKey(many, "k4")}`]);
  click(statsBox, `timeline-more-${model.topicKey(many)}`, h.cx);
  assert.equal(panel.timelineMore.get(model.topicKey(many)), model.TIMELINE_MORE);
  assert.equal(panel.timelineMore.has(model.topicKey(two)), false);
  const expandedBox = panel.renderStats({}, many, { elapsed: 60000, commands: 12, files: 3, known: true, tokens: null, cards: null });
  assert.equal(elements(expandedBox).filter((el) => el.attrs.id?.startsWith("goto-")).length, 6);
  click(expandedBox, `timeline-less-${model.topicKey(many)}`, h.cx);
  assert.equal(panel.timelineMore.has(model.topicKey(many)), false);
});

test("Task summaries and approval applicants resolve titles within the source repository", () => {
  const data = snapshot(), h = harness(data), panel = h.panel();
  for (const repo of ["/two", "/one"]) {
    const topic = topicAt(data, repo);
    panel.openTaskSummary(topic, topic.tasks[0]);
    const p = h.overlays.at(-1).props;
    assert.ok(p.deps[0].startsWith(`${repo} B·${repo} B Task`));
    assert.equal(p.topic.repo, repo);
    assert.equal(panel.approvalApplicant(topic, approval()), `${repo} B · Codex`);
  }
  data.topics = data.topics.filter((topic) => !(model.topicRepo(topic) === "/two" && topic.id === "B"));
  panel.topics = data.topics;
  const topic = topicAt(data, "/two");
  panel.openTaskSummary(topic, topic.tasks[0]);
  assert.doesNotMatch(h.overlays.at(-1).props.deps.join(""), /\/one/);
  assert.match(panel.approvalApplicant(topic, approval()), /B（已删除）/);
});

test("serialized communication props and inbox data retain trusted repository context and real argv", async () => {
  const data = snapshot(), h = harness(data), panel = h.panel("/one", "remote");
  h.respond(() => ({ code: 0, stdout: `MESSAGE_DATA=${JSON.stringify({
    topic: "A", repo: "/untrusted", incoming: [{ id: "m1", from: { topic: "B", title: "Old title" }, text: "Hello", at: 1 }],
    answers: [], outgoing: [],
  })}` }));
  for (const repo of ["/one", "/two"]) {
    const p = plain(panel.communicationProps(topicAt(data, repo)));
    p.peers.unshift(...plain(panel.communicationProps(topicAt(data, repo === "/one" ? "/two" : "/one")).peers));
    assert.equal(p.topic.repo, repo);
    assert.equal(p.topic.dir, `${repo}/.cc-dispatch/topics/A`);
    assert.equal(p.topic.on, "remote");
    assert.ok(p.peers.every((peer) => peer.repo && peer.dir && peer.on === "remote"));
    const props = { ...p, role: "messages" }, view = h.dialog(props);
    await h.drain();
    assert.equal(plain(view.messageData).repo, repo);
    assert.deepEqual(h.calls.at(-1).args, ["", "topic", "inbox",
      "--repo", repo, "--topic", "A", "--as-user", "--all"]);
    assert.equal(h.calls.at(-1).on, "remote");
    const root = h.renderDialog(view, props);
    assert.ok(texts(root).includes(`${repo} B`));
    assert.ok(byId(root, `message-peer-${JSON.stringify([repo, "topic", "B"])}`));
    const summary = view.renderCommunicationSummary({}, p);
    assert.ok(texts(summary).some((text) => text.startsWith(`${repo} B ·`)));
    assert.equal(texts(summary).includes(`${repo === "/one" ? "/two" : "/one"} B`), false);
    p.peers = p.peers.filter((peer) => peer.repo !== repo);
    assert.doesNotMatch(texts(view.renderCommunicationSummary({}, p)).join(""), /\/one B|\/two B/);
    assert.ok(texts(view.renderMessages({}, p, () => {})).includes("Old title"));
  }
});

test("message UI keys distinguish a user and a Topic named user even with identical message IDs", async () => {
  const h = harness(), panel = h.panel(), topic = topicAt(snapshot(), "/one");
  const p = { ...panel.communicationProps(topic), role: "messages" };
  h.respond(() => ({ code: 0, stdout: `MESSAGE_DATA=${JSON.stringify({ topic: "A", incoming: [
    { id: "same", from: { user: true }, kind: "question", text: "Person" },
    { id: "same", from: { topic: "user" }, kind: "question", text: "Topic" },
  ], answers: [], outgoing: [] })}` }));
  const view = h.dialog(p);
  await h.drain();
  const ids = elements(h.renderDialog(view, p)).map((el) => el.attrs.id).filter(Boolean);
  assert.equal(new Set(ids).size, ids.length);
  assert.equal(ids.filter((id) => id.startsWith("message-peer-")).length, 2);
});

test("commands keep real repository, Topic, Task and on while pending state stays isolated", async () => {
  const data = snapshot(), h = harness(data), wait = deferred(), one = topicAt(data, "/one"), two = topicAt(data, "/two");
  const local = h.panel(), remote = h.panel("/one", "remote");
  h.respond(() => wait.promise);
  local.command(h.cx, one, "task-rm", ["--task", "k1"]);
  local.command(h.cx, one, "task-rm", ["--task", "k1"]);
  assert.equal(local.pendingOf(two, two.tasks[0]), null);
  assert.equal(remote.pendingOf(one, one.tasks[0]), null);
  local.command(h.cx, two, "task-rm", ["--task", "k1"]);
  remote.command(h.cx, one, "task-rm", ["--task", "k1"]);
  await h.flush();
  assert.equal(h.calls.length, 3);
  assert.deepEqual(h.calls.map((call) => [call.args.slice(1), call.on]), [
    [["topic", "task-rm", "--repo", "/one", "--topic", "A", "--task", "k1"], null],
    [["topic", "task-rm", "--repo", "/two", "--topic", "A", "--task", "k1"], null],
    [["topic", "task-rm", "--repo", "/one", "--topic", "A", "--task", "k1"], "remote"],
  ]);
  wait.resolve({ code: 0, stdout: "" });
  await h.drain();
  h.setData(snapshot(["/one"]));
  local.refresh(h.cx);
  await h.drain();
  assert.equal(local.pendingOf(one, one.tasks[0]), null);
  assert.ok(local.pendingOf(two, two.tasks[0]), "another repository's successful operation awaits its own read");
  assert.ok(remote.pendingOf(one, one.tasks[0]), "another on context's pending state survives a local read");
});

for (const role of ["task", "dispatch", "backlog", "abandon", "control"]) {
  test(`${role} dialogs share operation identity with the panel and isolate repositories and on`, async () => {
    const data = snapshot(), h = harness(data), panel = h.panel(), remote = h.panel("/one", "remote"), wait = deferred();
    h.context.agents = () => [{ address: "t1", state: "live", program: { key: "claude" }, status: "idle" }];
    const one = topicAt(data, "/one"), two = topicAt(data, "/two");
    const p = dialogProps(panel, one, role, { task: one.tasks[0], item: one.backlog[0], op: "pause" });
    const view = h.dialog(p);
    if (role === "dispatch") await h.flush();
    if (role === "abandon") view.reasonBox.text = "Stop this";
    h.respond(() => wait.promise);
    click(h.renderDialog(view, p), "go", h.cx);
    const pending = (v, topic) => v.pendingOf(topic, ["task", "dispatch", "abandon"].includes(role) ? topic.tasks[0] : null,
      role === "backlog" ? topic.backlog[0] : null);
    assert.ok(pending(panel, one));
    assert.equal(pending(panel, two), null);
    assert.equal(pending(remote, one), null);
    panel.command(h.cx, one, "stop", ["task", "dispatch", "abandon"].includes(role) ? ["--task", "k1"] : role === "backlog" ? ["--item", "b1"] : []);
    await h.flush();
    assert.equal(h.calls.length, 1, "the panel cannot start a duplicate dialog operation");
    assert.equal(h.calls[0].on, null);
    assert.ok(h.calls[0].args.includes("/one"));
    assert.equal(h.calls[0].args[h.calls[0].args.indexOf("--topic") + 1], "A");
    for (const [target, owner] of [[two, panel], [one, remote]]) {
      const otherProps = dialogProps(owner, target, role, { task: target.tasks[0], item: target.backlog[0], op: "pause" });
      const other = h.dialog(otherProps);
      if (role === "dispatch") await h.flush();
      if (role === "abandon") other.reasonBox.text = "Stop this";
      click(h.renderDialog(other, otherProps), "go", h.cx);
      assert.ok(pending(owner, target));
    }
    await h.flush();
    assert.equal(h.calls.length, 3);
    const command = { task: "task-edit", dispatch: "dispatch", backlog: "backlog-edit", abandon: "abandon", control: "pause" }[role];
    const idArg = role === "backlog" ? "--item" : ["task", "dispatch", "abandon"].includes(role) ? "--task" : null;
    assert.deepEqual(h.calls.map((call) => [call.args[2], call.args[call.args.indexOf("--repo") + 1],
      call.args[call.args.indexOf("--topic") + 1], idArg ? call.args[call.args.indexOf(idArg) + 1] : null, call.on]), [
      [command, "/one", "A", idArg ? role === "backlog" ? "b1" : "k1" : null, null],
      [command, "/two", "A", idArg ? role === "backlog" ? "b1" : "k1" : null, null],
      [command, "/one", "A", idArg ? role === "backlog" ? "b1" : "k1" : null, "remote"],
    ]);
    wait.resolve({ code: 0, stdout: 'ABANDONED=k1\nDELETED=A\nREQUEST=r1\nAGENT=claude\nMESSAGE="执行 Task"' });
    await h.drain();
    if (role === "dispatch") {
      const settingsCalls = h.scripts.filter((entry) => entry.args[1] === "main-settings");
      assert.deepEqual(settingsCalls.map((entry) => entry.on), [null, null, "remote"]);
      assert.deepEqual(h.actions.map((action) => action.args.argv),
        Array.from({ length: 3 }, () => ["claude", "--dangerously-skip-permissions", "--settings", mainSettings]));
    }
    panel.refresh(h.cx);
    await h.drain();
    assert.equal(pending(panel, one), null);
    assert.ok(pending(remote, one), "a local refresh cannot clear a remote dialog operation");
  });
}

test("force abandonment keeps its reason and pending identity until its own readback, and missing markers stay errors", async () => {
  const data = snapshot(), h = harness(data), panel = h.panel(), remote = h.panel("/one", "remote");
  const topic = topicAt(data, "/one"), task = topic.tasks[0], p = dialogProps(panel, topic, "abandon", { task });
  const view = h.dialog(p), reason = "Stop this Task\nContinue elsewhere";
  let closed = 0;
  const close = () => { closed++; };
  view.reasonBox.text = `  ${reason}  `;
  h.respond(() => ({ code: 1, stdout: "FAILURE=HELPERS_AT_WORK" }));
  click(view.renderAbandon({}, p, close), "go", h.cx);
  await h.drain();
  assert.equal(view.failureCode, "HELPERS_AT_WORK");
  assert.match(view.failed, /子 agent/);
  assert.equal(view.reasonBox.value(), `  ${reason}  `);
  assert.equal(panel.pendingOf(topic, task), null);
  assert.equal(closed, 0);
  const argv = ["topic", "abandon", "--repo", "/one", "--topic", "A", "--task", "k1", "--reason", reason];
  assert.deepEqual(h.calls[0].args.slice(1), argv);
  h.respond(() => ({ code: 0, stdout: "ABANDONED=k1" }));
  click(view.renderAbandon({}, p, close), "force", h.cx);
  await h.drain();
  assert.deepEqual(h.calls[1].args.slice(1), [...argv, "--force"]);
  assert.equal(h.calls[1].on, null);
  assert.equal(closed, 1);
  assert.ok(panel.pendingOf(topic, task)?.doneAt != null);
  assert.equal(panel.pendingOf(topicAt(data, "/two"), task), null);
  assert.equal(remote.pendingOf(topic, task), null);
  const retry = h.dialog(p);
  retry.reasonBox.text = reason;
  click(retry.renderAbandon({}, p, close), "go", h.cx);
  await h.drain();
  assert.equal(h.calls.length, 2, "a successful Task operation remains protected from duplicates until readback");
  assert.equal(closed, 1);
  remote.refresh(h.cx);
  await h.drain();
  assert.ok(panel.pendingOf(topic, task), "reading another machine cannot clear the local operation");
  panel.refresh(h.cx);
  await h.drain();
  assert.equal(panel.pendingOf(topic, task), null);
  const missingMarker = h.dialog(p);
  missingMarker.reasonBox.text = reason;
  h.respond(() => ({ code: 0, stdout: "No success marker" }));
  click(missingMarker.renderAbandon({}, p, close), "go", h.cx);
  await h.drain();
  assert.equal(h.calls.length, 3);
  assert.deepEqual(h.calls[2].args.slice(1), argv);
  assert.equal(missingMarker.failed, "No success marker");
  assert.equal(missingMarker.sending, false);
  assert.equal(panel.pendingOf(topic, task), null);
  assert.equal(closed, 1, "a zero exit code without ABANDONED must keep the dialog open");
});

for (const role of ["task", "backlog", "newtopic"]) {
  test(`adding ${role} rows retain repository, Topic and on until their own refresh`, async () => {
    const data = snapshot(), h = harness(data), panel = h.panel(), remote = h.panel("/one", "remote"), wait = deferred();
    const one = topicAt(data, "/one"), two = topicAt(data, "/two");
    const p = role === "newtopic" ? { role, repo: "/one", on: null } : dialogProps(panel, one, role);
    const view = h.dialog(p);
    view.titleBox.text = "New row"; view.backlogBox.text = "New row";
    h.respond(() => wait.promise);
    click(h.renderDialog(view, p), "go", h.cx);
    const what = role === "newtopic" ? "topic" : role, target = role === "newtopic" ? null : one;
    assert.equal(panel.addingRows({}, what, target).length, 1);
    assert.ok(elements(panel.addingRows({}, what, target)[0]).some((el) => el.attrs.spin === 900));
    assert.ok(texts(panel.addingRows({}, what, target)[0]).includes("New row"));
    assert.equal(panel.addingRows({}, what, two).length, 0);
    assert.equal(remote.addingRows({}, what, target).length, 0);
    assert.equal(h.panel("/two").addingRows({}, what, role === "newtopic" ? null : one).length, role === "newtopic" ? 0 : 1);
    await h.flush();
    wait.resolve({ code: 0, stdout: "TASK=k3\nTOPIC=new" });
    await h.drain();
    remote.refresh(h.cx);
    await h.drain();
    assert.equal(panel.addingRows({}, what, target).length, 1);
    assert.ok(elements(panel.addingRows({}, what, target)[0]).some((el) => el.attrs.spin === 900),
      "the spinner remains after command success and another machine's read, until its own readback");
    panel.refresh(h.cx);
    await h.drain();
    assert.equal(panel.addingRows({}, what, target).length, 0);
  });
}

test("migrated Topics with matching IDs and run basenames keep operations scoped to their repository", async () => {
  const states = { "/one/.cc-dispatch/dev-shared": {}, "/two/.cc-dispatch/dev-shared": {} };
  const runs = model.buildRuns([], [], {}, {}, {}, states);
  const records = model.parseTopics(["/one", "/two"].map((repo) => section(model.TOPIC_SEP,
    `${repo}/.cc-dispatch/topics/hdev-shared/topic.json`, { id: "hdev-shared", tasks: { k1: { run: "dev-shared" } } })).join(""));
  const data = { runs, states, topics: model.buildTopics(runs, records, states), error: null };
  const h = harness(data), panel = h.panel(), wait = deferred(), [one, two] = data.topics;
  assert.equal(one.id, two.id);
  for (const topic of data.topics) {
    assert.ok(byId(node().children(panel.renderTopic({}, topic)), `topic-${model.topicKey(topic)}`));
  }
  h.respond(() => wait.promise);
  const p = dialogProps(panel, one, "control", { op: "pause", run: panel.topicProps(one).runs[0] }), view = h.dialog(p);
  click(h.renderDialog(view, p), "go", h.cx);
  assert.ok(panel.pendingOf(one));
  assert.equal(panel.pendingOf(two), null);
  panel.command(h.cx, two, "pause");
  await h.flush();
  assert.deepEqual(h.scripts.map((entry) => [entry.args.slice(1), entry.on]), ["/one", "/two"].map((repo) => [["topic", "pause", "--repo", repo, "--topic", "hdev-shared"], null]));
  wait.resolve({ code: 0, stdout: "PAUSED=1" });
  await h.drain();
});

test("unknown or conflicting sources refuse panel and dialog writes with readable reasons", async () => {
  const data = snapshot(), h = harness(data), panel = h.panel();
  const unknown = model.buildTopics([], { A: { topic: { id: "A", tasks: { k1: { title: "Old" } } }, backlog: { items: [] } } })[0];
  assert.equal(panel.topicRepo(unknown), null);
  panel.command(h.cx, unknown, "stop");
  assert.match(panel.error, /来源仓库/);
  panel.moveDiscussion(h.cx, unknown, unknown.tasks[0], "export");
  assert.equal(panel.artifactPath(unknown, "relative.md"), null);
  for (const role of ["task", "abandon", "delete", "control", "dependencies", "approval", "messages"]) {
    const p = { role, topic: unknown, task: unknown.tasks[0], item: approval(), op: "pause", repo: null, groups: [] };
    const view = h.dialog(p);
    await h.drain();
    if (role === "messages") view.messageCommand(h.cx, p, "msg", ["--text=No"]);
    else if (role === "approval") view.decideApproval(h.cx, p, "approved", () => {});
    else if (role !== "delete") {
      if (role === "abandon") view.reasonBox.text = "No";
      if (role === "dependencies") view.depends.add("B:k1");
      click(h.renderDialog(view, p), role === "dependencies" ? "save-dependencies" : "go", h.cx);
    }
    assert.match(view.failed, /来源仓库/, role);
  }
  const p = dialogProps(panel, topicAt(data, "/one"), "task", { repo: "/two", task: topicAt(data, "/one").tasks[0] });
  const view = h.dialog(p);
  click(h.renderDialog(view, p), "go", h.cx);
  assert.match(view.failed, /不一致/);
  assert.equal(h.scripts.length, 0);
});

test("unknown legacy Topics do not recover dependency or applicant titles from a mixed snapshot", () => {
  const data = snapshot(), h = harness(data), panel = h.panel();
  const legacy = model.buildTopics([], {
    A: { topic: { id: "A", title: "Legacy A", tasks: { k1: { title: "Legacy Task", depends_on: ["B:k1"] } } }, backlog: {} },
    B: { topic: { id: "B", title: "Legacy B", tasks: { k1: {} } }, backlog: {} },
  });
  panel.topics = [...data.topics, ...legacy];
  const topic = legacy[0], task = topic.tasks[0];
  panel.openTaskSummary(topic, task);
  assert.doesNotMatch(h.overlays.at(-1).props.deps.join(""), /Legacy B|\/one B|\/two B/);
  assert.equal(h.overlays.at(-1).props.blocks.length, 0);
  panel.openDependencies(topic, task);
  assert.equal(h.overlays.at(-1).props.groups.flatMap((group) => group.tasks).every((row) => row.missing), true);
  assert.match(panel.approvalApplicant(topic, approval()), /B（已删除）/);
  assert.equal(panel.communicationProps(topic).peers.length, 0);
});

test("discussion exports run independently per repository and preserve the user discussion format", async () => {
  const data = snapshot(), h = harness(data), panel = h.panel(), picker = deferred();
  h.context.agents = () => [{ address: "t1", state: "live", program: { key: "claude" }, status: "idle" }];
  h.respond((entry) => entry.args[1] === "topic" ? { code: 0, stdout: "MESSAGE=m1" } : picker.promise);
  for (const repo of ["/one", "/two"]) {
    const topic = topicAt(data, repo), task = topic.tasks[0];
    panel.fold.set(taskKey(topic), false);
    panel.moveDiscussion(h.cx, topic, task, "export");
    panel.moveDiscussion(h.cx, topic, task, "export");
    const root = panel.renderTask({}, topic, task);
    assert.equal(byId(root, `export-${taskKey(topic)}`).attrs.on_click, undefined);
  }
  await h.flush();
  assert.equal(h.scripts.length, 2, "each repository opens one picker");
  picker.resolve({ code: 0, stdout: "/tmp/discussion.md\n" });
  await h.drain();
  assert.deepEqual(h.calls.filter((call) => call.args[2] === "msg").map((call) => call.args.slice(1)), ["/one", "/two"].map((repo) => [
    "topic", "msg", "--repo", repo, "--as-user", "--topic", "A",
    `--text=${model.exportNote(topicAt(data, repo).tasks[0], "/tmp/discussion.md")}`, "--ref", "/tmp/discussion.md",
  ]));
  assert.ok(h.calls.every((call) => call.on === null));
});

test("refreshes and deliver UPDATED rebuild snapshot-derived titles without work during render", async () => {
  const before = snapshot(), after = snapshot(), h = harness(before), panel = h.panel();
  topicAt(after, "/two", "B").tasks[0].finishedAt = 1000;
  topicAt(after, "/two", "B").title = "New two title";
  h.context.checking = () => false;
  h.respond(() => { h.setData(after); return { code: 0, stdout: "UPDATED=1" }; });
  panel.refresh(h.cx);
  await h.drain();
  assert.equal(panel.topics, after.topics);
  assert.equal(panel.taskViews.get(topicAt(after, "/two").tasks[0]).dependencies[0].state, "done");
  panel.openTaskSummary(topicAt(after, "/two"), topicAt(after, "/two").tasks[0]);
  assert.ok(h.overlays.at(-1).props.deps[0].startsWith("New two title"));
  h.render(panel);
  await h.drain();
  let rendering = false;
  for (const name of ["assignTasks", "splitBySpace", "dependsState", "dependencyText", "nextSteps", "pendingItems"]) {
    h.context[name] = (...args) => {
      assert.equal(rendering, false, `${name} called during render`);
      return (model[name] ?? bg[name])(...args);
    };
  }
  rendering = true;
  h.render(panel);
  h.render(panel);
  rendering = false;
  await h.drain();
});

test("an old summary read cannot open an overlay after switching execution context", async () => {
  const h = harness(), panel = h.panel(), topic = topicAt(snapshot(), "/one"), wait = deferred();
  h.context.loadSummary = () => wait.promise;
  click(node().children(panel.renderTopic({}, topic)), `summary-${model.topicKey(topic)}`, h.cx);
  await h.flush();
  panel.token++; panel.ctx = { on: "remote", folder: "/two" };
  wait.resolve("Previous summary");
  await h.drain();
  assert.equal(h.overlays.length, 0);
});

for (const role of ["dependencies", "approval"]) {
  test(`${role} saving retains raw references and refreshes the source snapshot through its version token`, async () => {
    const before = snapshot(), after = snapshot(), h = harness(before), panel = h.panel();
    const topic = topicAt(before, "/two"), task = topic.tasks[0];
    topicAt(after, "/two", "B").title = "Saved title";
    const p = dialogProps(panel, topic, role, {
      task, item: approval(), groups: model.dependencyChoices(before.topics, topic, task), blockRefs: [],
    });
    h.respond((entry) => {
      if (entry.args[2] === "approval-decide") return { code: 0, stdout: "STATE=approved" };
      return { code: 0, stdout: "TASK=k1" };
    });
    const view = h.dialog(p);
    if (role === "dependencies") view.depends.add("k2");
    click(h.renderDialog(view, p), role === "dependencies" ? "save-dependencies" : "approval-approve", h.cx);
    await h.drain();
    const argv = h.calls.at(-1).args;
    assert.deepEqual(argv.slice(1, 7), ["topic", role === "dependencies" ? "task-edit" : "approval-decide",
      "--repo", "/two", "--topic", "A"]);
    if (role === "dependencies") {
      assert.equal(argv[argv.indexOf("--depends") + 1], "B:k1,k2");
      assert.equal(argv[argv.indexOf("--task") + 1], "k1");
    } else assert.equal(argv[argv.indexOf("--id") + 1], "a1");
    h.setData(after);
    h.render(panel);
    await h.drain();
    assert.equal(panel.topics, after.topics);
    panel.openTaskSummary(topicAt(after, "/two"), topicAt(after, "/two").tasks[0]);
    assert.ok(h.overlays.at(-1).props.deps[0].startsWith("Saved title"));
    assert.equal(topicAt(panel, "/one", "B").title, "/one B");
  });
}

test("switching machines discards an older load and rebuilds only the current snapshot", async () => {
  const before = snapshot(), after = snapshot(["/two"]), h = harness(before), panel = h.panel(), wait = deferred();
  let loads = 0;
  h.context.loadRuns = () => ++loads === 1 ? wait.promise : Promise.resolve(after);
  panel.refresh(h.cx);
  await h.flush();
  h.context.spaces = () => [{ id: "remote-space", active: true, folder: "/two", machine: "remote" }];
  h.render(panel);
  await h.flush();
  assert.equal(panel.ctx.on, "remote");
  assert.equal(panel.topics, after.topics);
  wait.resolve(before);
  await h.drain();
  assert.equal(panel.topics, after.topics);
  assert.equal(panel.loading, false);
  assert.equal(panel.taskViews.get(topicAt(after, "/two").tasks[0]).dependencies[0].title, "/two B Task");
});

test("next-step forms use source-specific adding rows and raw Task references when dispatching", async () => {
  const data = snapshot(), h = harness(data), panel = h.panel("/one", "remote"), wait = deferred();
  h.context.agents = () => [{ address: "t1", state: "live", program: { key: "claude" }, status: "idle" }];
  h.respond((entry) => entry.args[2] === "task-add" ? wait.promise : { code: 0, stdout: 'REQUEST=r1\nAGENT=claude\nMESSAGE="执行下一步"' });
  for (const repo of ["/one", "/two"]) {
    const topic = topicAt(data, repo), p = dialogProps(panel, topic, "dispatch", {
      next: { from: "k2", title: "Next Task", detail: "Continue", kind: "fix" },
    });
    const view = h.dialog(p);
    await h.flush();
    click(h.renderDialog(view, p), "go", h.cx);
    assert.equal(panel.addingRows({}, "task", topic).length, 1);
  }
  await h.flush();
  wait.resolve({ code: 0, stdout: "TASK=k3" });
  await h.drain();
  for (const repo of ["/one", "/two"]) {
    const calls = h.calls.filter((call) => call.args.includes(repo));
    assert.equal(calls.length, 2);
    const [add, request] = calls;
    assert.equal(add.args[add.args.indexOf("--depends") + 1], "k2");
    assert.equal(request.args[request.args.indexOf("--task") + 1], "k3");
    assert.equal(request.args[request.args.indexOf("--topic") + 1], "A");
    assert.ok(calls.every((call) => call.on === "remote"));
  }
});

test("Topic import rows and argv use the selected repository without a Topic ID", async () => {
  const h = harness(), panel = h.panel(), remote = h.panel("/one", "remote"), wait = deferred();
  h.respond(() => wait.promise);
  for (const repo of ["/one", "/two"]) {
    const p = { role: "topicimport", repo, on: null }, view = h.dialog(p);
    view.topicFile = "/tmp/shared-topic.md";
    click(h.renderDialog(view, p), "go", h.cx);
    assert.equal(h.panel(repo).addingRows({}, "topic").length, 1);
  }
  assert.equal(remote.addingRows({}, "topic").length, 0);
  await h.flush();
  assert.deepEqual(h.calls.map((call) => call.args.slice(1)), ["/one", "/two"].map((repo) => [
    "topic", "import", "--file", "/tmp/shared-topic.md", "--repo", repo,
  ]));
  wait.resolve({ code: 0, stdout: "TOPIC=imported" });
  await h.drain();
  panel.refresh(h.cx);
  await h.drain();
  assert.equal(panel.addingRows({}, "topic").length, 0);
});

test("a repository with trailing slashes uses the same identity for new rows, commands and an empty reread", async () => {
  const h = harness(), panel = h.panel("/one///"), p = { role: "newtopic", repo: panel.repo, on: null };
  const view = h.dialog(p);
  view.titleBox.text = "New Topic";
  click(h.renderDialog(view, p), "go", h.cx);
  assert.equal(panel.addingRows({}, "topic").length, 1);
  await h.drain();
  assert.deepEqual(h.calls.at(-1).args.slice(1), ["topic", "init", "--repo", "/one", "--title=New Topic"]);
  h.setData(snapshot([]));
  panel.refresh(h.cx);
  await h.drain();
  assert.equal(panel.addingRows({}, "topic").length, 0);
});

test("only a successful reread of a known repository clears completed operations after its Topic disappears", async () => {
  const data = snapshot(), h = harness(data), panel = h.panel(), remote = h.panel("/one", "remote");
  const topic = topicAt(data, "/two");
  panel.command(h.cx, topic, "pause");
  remote.command(h.cx, topic, "pause");
  await h.drain();
  h.context.knownRoots = async () => ["/two/.cc-dispatch"];
  h.setData({ ...snapshot([]), error: "Cannot read snapshot" });
  panel.refresh(h.cx);
  await h.drain();
  assert.ok(panel.pendingOf(topic), "an unsuccessful read retains the completed operation");
  h.setData(snapshot([]));
  panel.refresh(h.cx);
  await h.drain();
  assert.equal(panel.pendingOf(topic), null);
  assert.ok(remote.pendingOf(topic), "the same known root on another machine retains its operation");
});
