import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import vm from "node:vm";
import * as model from "../cc-dispatch/mods/cc-dispatch/model.js";
import * as loader from "../cc-dispatch/mods/cc-dispatch/loader.js";
import * as bg from "../cc-dispatch/mods/cc-dispatch/bg.js";
import * as stats from "../cc-dispatch/mods/cc-dispatch/stats.js";

const plain = (value) => JSON.parse(JSON.stringify(value));
const values = (args, flag) => args.flatMap((arg, index) => arg === flag ? [args[index + 1]] : []);
const plan = (extra = {}) => ({
  plan: "1111111111111111", repos: ["/one"], topics: [{ repo: "/one", id: "A", title: "归档 A" }],
  runs: [], worktrees: [], branches: [], sessions: { delete: [], keep: [] },
  temp: [], batches: { delete: [], trim: [] }, blocked: [], ...extra,
});
const cleanJSON = (value, run = [], topic = []) => JSON.stringify({ plan: value?.plan,
  scope: { kind: ["archived"], repo: value?.repos, run, topic },
  kinds: { archived: value && { ...value, plan: "aaaaaaaaaaaaaaaa" } } });
const tidyRun = (run) => ({
  plan: "bbbbbbbbbbbbbbbb", run, title: "已完成任务", main: { address: null }, unmerged: [],
  tidy: [{ call: "T1", name: "dev-T1", title: "已合并", kind: "merged", terminal: false,
    worktree: "/wt/one", branch: "cc/task", refs: [], temp: null }],
  keep: [{ call: "T2", name: "dev-T2", title: "待提交", reason: "unsaved", text: "有未保存改动" }],
});
const request = (id = "req-1") => ({
  id, terminal: "t2", scope: { kind: ["archived"], repo: ["/one", "/two"], run: [], topic: [] },
  why: "请清理\n全部归档记录 $(literal)", state: "open", result: null,
});
function topic(repo = "/one", id = "A", extra = {}) {
  return model.buildTopics([], model.parseTopics(`\n${model.TOPIC_SEP}${repo}/.cc-dispatch/topics/${id}/topic.json\n${JSON.stringify({
    id, title: `归档 ${id}`, archived: 1, tasks: {}, owner: { space: "space" }, ...extra,
  })}`))[0];
}
const snapshot = (topics = [topic()]) => ({ runs: topics.flatMap((t) => t.runs), topics, states: {}, error: null });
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
const source = readFileSync(new URL("../cc-dispatch/mods/cc-dispatch/main.js", import.meta.url), "utf8")
  .replace(/^import .*;\n/gm, "").replace("export default class Dispatch", "class Dispatch");

function harness(initial = snapshot()) {
  let props = { role: "panel" }, data = initial, req = null, respond = null, reads = 0;
  const calls = [], overlays = [], closed = [], notifications = [], pending = new Set();
  const colors = { ansi1: "#ff0000", ansi2: "green", ansi3: "yellow", foreground: "white", muted: "grey" };
  const defaultReply = ({ args }) => {
    if (args[2] === "plan") {
      const repos = values(args, "--repo"), ids = values(args, "--topic"), runs = values(args, "--run");
      const topics = data.topics.filter((t) => repos.includes(model.topicRepo(t))
        && (ids.length ? ids.includes(t.id) : !runs.length));
      return { code: 0, stdout: cleanJSON(plan({
        repos, topics: topics.map((t) => ({ repo: model.topicRepo(t), id: t.id, title: t.title })),
        runs: runs.map((run) => ({ repo: model.topicRepo({ runs: [{ dir: run }] }), run, topic: null })),
      }), runs, ids) };
    }
    if (args[2] === "request") return { code: 0, stdout: "STATE=done" };
    return { code: 0, stdout: "DELETED_TOPICS=1\nDELETED_RUNS=0\nWORKTREES=0\nBRANCHES=0\nSESSIONS=0\nKEPT_SESSIONS=0" };
  };
  const context = vm.createContext({
    ...model, ...loader, ...bg, ...stats, View: class {},
    div: node, h_flex: node, v_flex: node, svg: node, image: node, TextView: { markdown: node },
    Popover: { new: () => node() }, ScrollHandle: { new: () => ({ scroll_to_item() {} }) },
    settings: () => ({}), theme: () => colors, blockProps: () => props,
    spaces: () => [{ id: "space", active: true, folder: "/one" }], focused: () => null,
    agents: () => [], terminals: () => [{ address: "t2", program: { key: "codex" } }], layout: () => null, checking: () => true,
    findRepo: async (_files, folder) => folder, knownRoots: async () => ["/one/.cc-dispatch", "/two/.cc-dispatch"],
    loadRuns: async () => data, knownAgents: async () => [],
    openOverlay: (p) => overlays.push(plain(p)), closeOverlay: (id) => closed.push(id),
    notify: (n) => notifications.push(n),
    exec: async (program, argv, options) => {
      const entry = { program, args: Array.from(argv).slice(3), on: options.on, script: argv[1] };
      if (entry.script.includes("clean-request.json")) {
        reads++;
        return { code: 0, stdout: req ? JSON.stringify(req) : "" };
      }
      calls.push(entry);
      return (respond && await respond(entry)) || defaultReply(entry);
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
    context, cx, calls, overlays, closed, notifications, panel, dialog: init,
    render(view, p) { props = p; return view.renderDialog(); },
    respond(fn) { respond = fn; }, request(value) { req = value; }, setData(value) { data = value; },
    reads: () => reads,
    async drain() { while (pending.size) await Promise.all([...pending]); },
  };
}
const argsOf = (h, verb) => h.calls.filter((call) => call.args[1] === "clean" && call.args[2] === verb);
async function openSingle(h, panel, target) {
  panel.openTopicControl(target, "delete");
  const p = h.overlays.at(-1).props, view = h.dialog(p);
  await h.drain();
  return { p, view, root: () => h.render(view, p) };
}

test("purge previews reject incomplete or malformed destructive plans", () => {
  assert.deepEqual(model.parsePurgePlan(cleanJSON(plan())), plan());
  assert.ok(model.parsePurgePlan(cleanJSON(plan({ topics: [{ repo: "/one", id: "A", title: "" }] }))));
  for (const value of [null, [], {}, plan({ plan: "" }), plan({ branches: [{ merged: "false" }] }),
    plan({ blocked: 1 }), plan({ sessions: { delete: [{ role: "main" }], keep: [] } })]) {
    assert.equal(model.parsePurgePlan(cleanJSON(value)), null);
  }
  assert.equal(model.parsePurgePlan(JSON.stringify(plan())), null);
  const blocked = JSON.parse(cleanJSON(plan()));
  delete blocked.kinds.archived.plan;
  blocked.kinds.archived.blocked = "先迁移 /two";
  assert.deepEqual(model.parsePurgePlan(JSON.stringify(blocked)).blocked, ["先迁移 /two"]);
});

test("clean archived migration blocks keep deletion disabled", async () => {
  const h = harness(), panel = h.panel();
  h.respond(({ args }) => args[2] === "plan" ? { code: 0, stdout: cleanJSON(plan({ blocked: "先迁移 /two" })) } : null);
  const d = await openSingle(h, panel, panel.topics[0]);
  assert.ok(texts(d.root()).includes("先迁移 /two"));
  assert.equal(byId(d.root(), "go").attrs.on_click, undefined);
  d.view.runPurge(h.cx, d.p); await h.drain();
  assert.equal(argsOf(h, "run").length, 0);
});

test("request loader reads beside the configured registry and rejects damaged requests", async () => {
  const root = mkdtempSync(join(tmpdir(), "cc-purge-request-"));
  const sh = async (script, args = []) => {
    const r = spawnSync("sh", ["-c", script, "_", ...args], { encoding: "utf8",
      env: { ...process.env, CC_DISPATCH_REPOS: join(root, "repos") } });
    return { code: r.status, stdout: r.stdout, stderr: r.stderr };
  };
  try {
    assert.deepEqual(await loader.loadPurgeRequest({ sh }), { request: null, error: null });
    writeFileSync(join(root, "clean-request.json"), JSON.stringify(request()));
    assert.deepEqual((await loader.loadPurgeRequest({ sh })).request, request());
    writeFileSync(join(root, "clean-request.json"), JSON.stringify({ ...request(), terminal: "gone-terminal" }));
    assert.equal((await loader.loadPurgeRequest({ sh })).error, null);
    writeFileSync(join(root, "clean-request.json"), JSON.stringify({ ...request(), state: "done" }));
    assert.equal((await loader.loadPurgeRequest({ sh })).request, null);
    for (const kind of [[], ["unknown"], ["archived", "archived"], ["tidy", "backups"], ["orphans"]]) {
      writeFileSync(join(root, "clean-request.json"), JSON.stringify({ ...request(), scope: { ...request().scope, kind } }));
      const result = await loader.loadPurgeRequest({ sh });
      assert.equal(result.request, null);
      assert.match(result.error, /格式|不支持/);
    }
    for (const text of ["{bad", "null", JSON.stringify({ ...request(), scope: { ...request().scope, repo: ["relative"] } })]) {
      writeFileSync(join(root, "clean-request.json"), text);
      assert.match((await loader.loadPurgeRequest({ sh })).error, /格式/);
    }
  } finally { rmSync(root, { recursive: true, force: true }); }
});

test("panel scripts remove an inherited agent identity for direct and background commands", async () => {
  const root = mkdtempSync(join(tmpdir(), "cc-purge-identity-")), bin = join(root, "bin");
  const hd = join(root, "hd.py"), probe = join(root, "probe.json"), run = join(root, "dev-one");
  mkdirSync(join(run, "agents", "a"), { recursive: true }); mkdirSync(bin);
  writeFileSync(join(bin, "hc"), "#!/bin/sh\nexit 0\n", { mode: 0o755 });
  writeFileSync(hd, "import os,json,sys\nfrom pathlib import Path\ns=json.dumps({'identity':os.environ.get('HC_TERMINAL_ID'),'argv':sys.argv[1:]})\np=Path(os.environ['CC_TEST_PROBE'])\nt=p.with_suffix('.tmp')\nt.write_text(s)\nt.replace(p)\nprint(s)\n");
  const sh = async (script, args = []) => {
    const r = spawnSync("sh", ["-c", script.replace("export PATH", 'PATH="$CC_TEST_BIN:$PATH"; export PATH'), "_", ...args], {
      encoding: "utf8", env: { ...process.env, HC_TERMINAL_ID: "inherited-agent", CC_TEST_BIN: bin, CC_TEST_PROBE: probe },
    });
    return { code: r.status, stdout: r.stdout, stderr: r.stderr };
  };
  try {
    for (const invoke of [
      () => loader.topicCmd({ sh }, hd, ["clean", "plan", "--kind", "archived", "--repo", root, "--json"]),
      () => loader.topicCmd({ sh }, hd, ["clean", "run", "--kind", "archived", "--plan", "literal"]),
      () => loader.topicCmd({ sh }, hd, ["topic", "stop", "--repo", root, "--topic", "A"]),
      () => loader.controlRun({ sh }, { hd, dir: run }, "pause"),
      () => loader.controlRun({ sh }, { hd, dir: run }, "stop"),
      () => loader.handOver({ sh }, { hd, dir: run }, { call: "a" }, "codex"),
    ]) {
      rmSync(probe, { force: true });
      const r = await invoke();
      assert.equal(r.ok, true, r.out ?? r.text);
      for (let i = 0; i < 60 && !existsSync(probe); i++) await new Promise((done) => setTimeout(done, 25));
      assert.equal(JSON.parse(readFileSync(probe, "utf8")).identity, null);
    }
  } finally { rmSync(root, { recursive: true, force: true }); }
});

test("archived list exposes delete all only for its own archived items, grouped by machine and repository", async () => {
  const one = topic(), two = topic("/two", "B"), remote = topic("/one", "C");
  remote.on = "remote";
  const other = topic("/three", "D", { owner: { space: "other" } });
  const h = harness(snapshot([one, two, remote, other])), panel = h.panel();
  h.context.spaces = () => [{ id: "space", active: true }, { id: "other" }];
  panel.rebuildDerived();
  const root = panel.renderTopics({}, h.cx);
  assert.ok(texts(root).includes("全部删除"));
  click(root, "purge-archived", h.cx);
  const p = h.overlays.at(-1).props;
  assert.equal(p.role, "purge");
  assert.deepEqual(p.groups.map((g) => [g.on, g.repos]), [[null, ["/one", "/two"]], ["remote", ["/one"]]]);
  const dialog = h.dialog(p);
  await h.drain();
  assert.deepEqual(argsOf(h, "plan").map((call) => [call.on, call.args.slice(1)]), [
    [null, ["clean", "plan", "--kind", "archived", "--repo", "/one", "--repo", "/two", "--topic", "A", "--topic", "B", "--json"]],
    ["remote", ["clean", "plan", "--kind", "archived", "--repo", "/one", "--topic", "C", "--json"]],
  ]);
  assert.equal(typeof byId(h.render(dialog, p), "go").attrs.on_click, "function");
  panel.topics = [topic("/one", "active", { archived: null })]; panel.rebuildDerived();
  assert.equal(byId(panel.renderTopics({}, h.cx), "purge-archived"), undefined);
});

test("preview shows resources, unmerged branches, retained main sessions and blocked reasons", async () => {
  const h = harness(), panel = h.panel();
  h.respond(({ args }) => args[2] === "plan" ? { code: 0, stdout: cleanJSON(plan({
    runs: [{ repo: "/one", run: "dev-one", topic: "A" }], worktrees: ["/wt/task"], folders: ["/wt/one"],
    spaces: [{ id: "s1", name: "old-space", tabs: ["old-space / 1", "old-space / 2"], terminals: ["t1", "t2"] }],
    tabs: [{ id: "tab1", space: "s2", where: "main / 3", terminals: ["t3"] }],
    kept_windows: [{ where: "main / 4", reason: "终端 t4 还在工作" }],
    branches: [{ repo: "/one", branch: "cc/unmerged", merged: false }, { repo: "/one", branch: "cc/merged", merged: true }],
    sessions: { delete: [{ agent: "codex", id: "helper-id", role: "helper", files: ["/sessions/h"] },
      { agent: "claude", id: "main-id", role: "main", files: [] }],
    keep: [{ agent: "codex", id: "shared-main", reason: "也在未归档 Topic 上工作过" }] },
    blocked: ["HELPERS_AT_WORK：a 还在工作"],
  })) } : null);
  const d = await openSingle(h, panel, panel.topics[0]), root = d.root(), text = texts(root).join("\n");
  for (const word of ["归档 A", "1 个 Topic、1 个运行、1 个 worktree", "/wt/task", "工作文件夹（整个删除）：/wt/one",
    "关闭空间：old-space（2 个标签页）", "关闭标签页：main / 3", "保留的空间和标签页（1 个）", "main / 4：终端 t4 还在工作", "cc/unmerged", "cc/merged",
    "子 agent 1 个、主 agent 1 个", "shared-main", "也在未归档 Topic", "HELPERS_AT_WORK"]) assert.ok(text.includes(word), word);
  assert.equal(byId(root, "purge-unmerged-0").attrs.border_color, "#ff0000");
  assert.equal(byId(root, "go").attrs.on_click, undefined);
  d.view.runPurge(h.cx, d.p);
  await h.drain();
  assert.equal(argsOf(h, "run").length, 0);
  assert.doesNotMatch(text, /代码保留|不动 worktree|不动 Codex/);
});

test("repeated IDs across spaces split the machine plan by repository without expanding the archived list", async () => {
  const one = topic(), two = topic("/two", "B");
  const outside = [topic("/one", "B"), topic("/two", "A")];
  const h = harness(snapshot([one, two, ...outside])), panel = h.panel("remote");
  panel.openPurge([one, two]);
  const p = h.overlays[0].props, d = h.dialog(p);
  await h.drain();
  assert.deepEqual(argsOf(h, "plan").map((call) => call.args.slice(1)), [
    ["clean", "plan", "--kind", "archived", "--repo", "/one", "--repo", "/two", "--topic", "A", "--topic", "B", "--json"],
    ["clean", "plan", "--kind", "archived", "--repo", "/one", "--topic", "A", "--json"],
    ["clean", "plan", "--kind", "archived", "--repo", "/two", "--topic", "B", "--json"],
  ]);
  assert.equal(typeof byId(h.render(d, p), "go").attrs.on_click, "function");
  click(h.render(d, p), "go", h.cx); await h.drain();
  assert.deepEqual(argsOf(h, "run").map((call) => [call.on, values(call.args, "--repo"), values(call.args, "--topic")]),
    [["remote", ["/one"], ["A"]], ["remote", ["/two"], ["B"]]]);
  for (const other of outside) assert.equal(panel.pendingOf(other), null);
  assert.match(texts(h.render(d, p)).join("\n"), /成功 2 项/);
});

test("confirmation uses its preview ID and shares pending locks with panel, other dialogs and readback", async () => {
  const target = topic(), h = harness(snapshot([target])), panel = h.panel(), remote = h.panel("remote");
  const d = await openSingle(h, panel, target), duplicate = await openSingle(h, panel, target);
  let finish;
  const waiting = new Promise((resolve) => { finish = resolve; });
  h.respond(({ args }) => args[2] === "run" ? waiting : null);
  click(d.root(), "go", h.cx);
  d.view.refreshPurge(h.cx, d.p);
  assert.ok(panel.pendingOf(target));
  assert.equal(remote.pendingOf(target), null);
  click(duplicate.root(), "go", h.cx);
  click(panel.renderTopics({}, h.cx), "archived", h.cx);
  assert.equal(byId(panel.renderTopics({}, h.cx), "purge-archived").attrs.on_click, undefined);
  for (let i = 0; i < 10; i++) await Promise.resolve();
  assert.equal(argsOf(h, "run").length, 1);
  assert.equal(argsOf(h, "plan").length, 2, "a stale refresh callback cannot replace a plan while deleting");
  assert.deepEqual(argsOf(h, "run")[0].args.slice(1),
    ["clean", "run", "--plan", "1111111111111111", "--kind", "archived", "--repo", "/one", "--topic", "A"]);
  finish({ code: 0, stdout: "DELETED_TOPICS=1\nDELETED_RUNS=2\nWORKTREES=1\nBRANCHES=1\nSESSIONS=2\nSPACES=1\nTABS=2" });
  await h.drain();
  assert.match(texts(d.root()).join("\n"), /成功 10 项.*空间 1、标签页 2/);
  assert.ok(panel.pendingOf(target).doneAt != null);
  h.setData(snapshot([]));
  remote.refresh(h.cx); await h.drain();
  assert.ok(panel.pendingOf(target));
  panel.refresh(h.cx); await h.drain();
  assert.equal(panel.pendingOf(target), null);
});

test("PLAN_CHANGED refreshes the preview and waits for a second confirmation", async () => {
  const h = harness(), panel = h.panel();
  let generation = 1;
  h.respond(({ args }) => {
    if (args[2] === "plan") return { code: 0, stdout: cleanJSON(plan({ plan: String(generation).repeat(16) })) };
    if (args[2] === "run" && generation === 1) {
      generation = 2;
      return { code: 3, stdout: "FAILURE=PLAN_CHANGED\nPLAN=2222222222222222" };
    }
    return null;
  });
  const d = await openSingle(h, panel, panel.topics[0]);
  click(d.root(), "go", h.cx); await h.drain();
  assert.equal(argsOf(h, "run").length, 1);
  assert.equal(argsOf(h, "plan").length, 2);
  assert.match(texts(d.root()).join("\n"), /内容有变化，请再确认/);
  assert.equal(panel.pendingOf(panel.topics[0]), null);
  click(d.root(), "go", h.cx); await h.drain();
  assert.equal(argsOf(h, "run")[1].args[4], "2222222222222222");
  assert.ok(byId(d.root(), "purge-result"));
});

test("a changed remote plan refreshes only unfinished groups and does not delete a completed group twice", async () => {
  const local = topic(), remote = topic("/two", "B");
  remote.on = "remote";
  const h = harness(snapshot([local, remote])), panel = h.panel();
  panel.openPurge([local, remote]);
  const p = h.overlays[0].props, d = h.dialog(p);
  await h.drain();
  let changed = false;
  h.respond(({ args, on }) => {
    if (args[2] === "run" && on === "remote" && !changed) {
      changed = true;
      return { code: 3, stdout: "FAILURE=PLAN_CHANGED\nPLAN=2222222222222222" };
    }
    if (args[2] === "plan" && on === "remote" && changed) return { code: 0, stdout: cleanJSON(plan({
      plan: "2222222222222222", repos: ["/two"], topics: [{ repo: "/two", id: "B", title: "归档 B" }],
    })) };
    return null;
  });
  click(h.render(d, p), "go", h.cx); await h.drain();
  assert.equal(argsOf(h, "run").length, 2);
  assert.equal(argsOf(h, "plan").length, 3);
  assert.equal(argsOf(h, "plan").at(-1).on, "remote");
  assert.ok(panel.pendingOf(local).doneAt != null);
  assert.equal(panel.pendingOf(remote), null);
  click(h.render(d, p), "go", h.cx); await h.drain();
  assert.deepEqual(argsOf(h, "run").map((call) => [call.on, values(call.args, "--plan")[0]]),
    [[null, "1111111111111111"], ["remote", "1111111111111111"], ["remote", "2222222222222222"]]);
  assert.match(texts(h.render(d, p)).join("\n"), /成功 2 项/);
});

for (const [name, stdout, expected] of [
  ["user identity", "FAILURE=USER_ONLY", /USER_ONLY.*执行身份/],
  ["partial deletion", "DELETED_TOPICS=1\nSESSIONS=2\nFAILED=session\tcodex-id\tlocked\nFAILURE=PURGE_PARTIAL", /locked/],
  ["other failure", "FAILURE=DELETE_BLOCKED\n终端无法确认", /DELETE_BLOCKED.*终端无法确认/],
]) {
  test(`${name} displays the reason and successful counts without a second execution`, async () => {
    const h = harness(), panel = h.panel();
    const d = await openSingle(h, panel, panel.topics[0]);
    h.respond(({ args }) => args[2] === "run" ? { code: 3, stdout } : null);
    click(d.root(), "go", h.cx); await h.drain();
    const text = texts(d.root()).join("\n");
    assert.match(text, expected);
    assert.match(text, /失败 1 项/);
    if (name === "partial deletion") assert.match(text, /成功 3 项/);
    assert.equal(byId(d.root(), "go"), undefined);
    assert.equal(argsOf(h, "run").length, 1);
  });
}

test("skipped leftovers are listed apart from failures and do not count as a failure", async () => {
  const h = harness(), panel = h.panel();
  const d = await openSingle(h, panel, panel.topics[0]);
  h.respond(({ args }) => args[2] === "run" ? { code: 0, stdout:
    "DELETED_TOPICS=1\nDELETED_RUNS=1\nWORKTREES=2\nBRANCHES=1\nSESSIONS=0\nSKIPPED=BRANCH\tcc/x/held\t还被这次删除之外的工作区 /wt/other 用着，已保留" } : null);
  click(d.root(), "go", h.cx); await h.drain();
  const text = texts(d.root()).join("\n");
  assert.match(text, /成功 5 项/);
  assert.match(text, /已跳过 1 项/);
  assert.match(text, /BRANCH · cc\/x\/held · 还被/);
  assert.match(text, /失败 0 项/);
});

test("migrated runs use the Topic selector in the deletion dialog", async () => {
  const run = { id: "old", dir: "/two/.cc-dispatch/review-old", calls: [], archived: 1000 };
  const migrated = model.buildTopics([run], model.parseTopics(`
${model.TOPIC_SEP}/two/.cc-dispatch/topics/hreview-old/topic.json
${JSON.stringify({
    id: "hreview-old", title: "review-old", archived: 1, tasks: { k1: { run: "review-old", kind: "review" } },
  })}`))[0], h = harness(snapshot([migrated])), panel = h.panel("remote");
  const d = await openSingle(h, panel, migrated);
  assert.equal(d.p.role, "purge");
  assert.deepEqual(argsOf(h, "plan")[0].args.slice(1),
    ["clean", "plan", "--kind", "archived", "--repo", "/two", "--topic", "hreview-old", "--json"]);
  click(d.root(), "go", h.cx); await h.drain();
  assert.deepEqual(argsOf(h, "run")[0].args.slice(1),
    ["clean", "run", "--plan", "1111111111111111", "--kind", "archived", "--repo", "/two", "--topic", "hreview-old"]);
  assert.equal(argsOf(h, "run")[0].on, "remote");
});

test("each refresh reads requests, auto opens once per machine and ID, and cancel closes it as the user", async () => {
  const h = harness(), panel = h.panel("remote");
  h.request(request());
  panel.refresh(h.cx); await h.drain();
  panel.refresh(h.cx); await h.drain();
  assert.equal(h.reads(), 2);
  assert.equal(h.overlays.length, 1);
  const p = h.overlays[0].props, dialog = h.dialog(p);
  await h.drain();
  assert.equal(p.title, "Codex 申请删除全部已归档 Topic");
  assert.ok(texts(h.render(dialog, p)).includes(`申请理由：${request().why}`));
  assert.deepEqual(p.groups[0].repos, ["/one", "/two"]);
  assert.deepEqual(values(argsOf(h, "plan")[0].args, "--topic"), []);
  click(h.render(dialog, p), "cancel", h.cx); await h.drain();
  assert.deepEqual(argsOf(h, "request")[0].args.slice(1), ["clean", "request", "--close", "req-1", "--state", "cancelled"]);
  assert.equal(argsOf(h, "request")[0].on, "remote");
  assert.equal(argsOf(h, "run").length, 0);
  panel.startOver(); panel.refresh(h.cx); await h.drain();
  assert.equal(h.overlays.length, 1, "changing context does not forget an already shown request");
  h.request(request("req-2")); panel.refresh(h.cx); await h.drain();
  assert.equal(h.overlays.length, 2);
  h.request({ ...request("req-3"), state: "done" }); panel.refresh(h.cx); await h.drain();
  assert.equal(h.overlays.length, 2);
});

test("a request completes with a literal result after execution, and close failures retry only the receipt", async () => {
  const h = harness(), panel = h.panel("remote");
  h.request(request());
  panel.refresh(h.cx); await h.drain();
  const p = h.overlays[0].props, d = h.dialog(p); await h.drain();
  let rejectClose = true;
  h.respond(({ args }) => args[2] === "request" && rejectClose ? { code: 3, stdout: "FAILURE=REQUEST_CLOSED\nwrite failed" } : null);
  click(h.render(d, p), "go", h.cx); await h.drain();
  assert.match(d.failed, /关闭删除申请失败/);
  const receipt = argsOf(h, "request")[0];
  assert.deepEqual(receipt.args.slice(1, 7), ["clean", "request", "--close", "req-1", "--state", "done"]);
  assert.match(values(receipt.args, "--result")[0], /成功 1 项/);
  assert.equal(receipt.on, "remote");
  rejectClose = false;
  click(h.render(d, p), "cancel", h.cx); await h.drain();
  assert.equal(argsOf(h, "request").length, 2);
  assert.equal(argsOf(h, "run").length, 1);
  assert.equal(h.closed.length, 1);
});

test("clean requests preserve their selected runs and Topics without expanding to other repositories", async () => {
  const target = topic("/two", "B"), h = harness(snapshot([target])), panel = h.panel("remote");
  const scope = { kind: ["archived"], repo: [], run: ["/two/.cc-dispatch/dev-selected"], topic: ["B"] };
  h.request({ ...request(), scope });
  panel.refresh(h.cx); await h.drain();
  const p = h.overlays[0].props, dialog = h.dialog(p);
  await h.drain();
  assert.deepEqual(p.groups[0].repos, ["/two"]);
  assert.deepEqual(argsOf(h, "plan")[0].args.slice(1), ["clean", "plan", "--kind", "archived",
    "--repo", "/two", "--topic", "B", "--run", "/two/.cc-dispatch/dev-selected", "--json"]);
  click(h.render(dialog, p), "go", h.cx); await h.drain();
  assert.deepEqual(argsOf(h, "run")[0].args.slice(1), ["clean", "run", "--plan", "1111111111111111",
    "--kind", "archived", "--repo", "/two", "--topic", "B", "--run", "/two/.cc-dispatch/dev-selected"]);
  assert.ok(h.calls.every((call) => call.on === "remote"));
});

test("mixed requests preview all runs and confirm once with the combined plan and counts", async () => {
  const h = harness(), panel = h.panel("remote");
  const scope = { kind: ["archived", "tidy"], repo: ["/one"], run: [], topic: [] };
  const runs = ["dev-one", "review-two"].map((name) => tidyRun(`/one/.cc-dispatch/${name}`));
  const preview = { plan: "1234567890abcdef", scope: { ...scope, include_ended: false },
    kinds: { archived: plan(), tidy: { runs, blocked: null } } };
  h.request({ ...request(), scope });
  h.respond(({ args }) => {
    if (args[2] === "plan") return { code: 0, stdout: JSON.stringify(preview) };
    if (args[2] === "run") return { code: 0, stdout: "TIDIED=1\nTIDIED=1\nDELETED_TOPICS=1" };
  });
  panel.refresh(h.cx); await h.drain();
  assert.equal(panel.error, null);
  const p = h.overlays[0].props, d = h.dialog(p); await h.drain();
  const root = h.render(d, p), text = texts(root).join("\n");
  assert.match(p.title, /整理.*删除/);
  for (const label of ["将整理 2 个子 agent，保留 2 个", "有未保存改动", "归档 A", "确认清理", ...runs.map((r) => r.run)]) {
    assert.ok(text.includes(label), label);
  }
  const selection = ["--kind", "archived,tidy", "--repo", "/one"];
  assert.deepEqual(argsOf(h, "plan")[0].args.slice(1), ["clean", "plan", ...selection, "--json"]);
  assert.equal(argsOf(h, "run").length, 0);
  click(root, "go", h.cx); await h.drain();
  assert.deepEqual(argsOf(h, "run").map((call) => call.args.slice(1)), [["clean", "run", "--plan", preview.plan, ...selection]]);
  assert.match(values(argsOf(h, "request")[0].args, "--result")[0], /成功 3 项.*整理子 agent 2.*失败 0 项/);
});

test("tidy-only requests never add archived deletion", async () => {
  const h = harness(), panel = h.panel(), run = "/one/.cc-dispatch/dev-one";
  const scope = { kind: ["tidy"], repo: ["/one"], run: [run], topic: [] };
  h.request({ ...request(), scope });
  h.respond(({ args }) => {
    if (args[2] === "plan") return { code: 0, stdout: JSON.stringify({ plan: "1234567890abcdef", scope,
      kinds: { tidy: { ...tidyRun(run), blocked: null } } }) };
    if (args[2] === "run") return { code: 0, stdout: "TIDIED=1" };
  });
  panel.refresh(h.cx); await h.drain();
  const p = h.overlays[0].props, d = h.dialog(p); await h.drain();
  const root = h.render(d, p);
  assert.doesNotMatch(texts(root).join("\n"), /将删除运行记录|确认删除/);
  click(root, "go", h.cx); await h.drain();
  assert.deepEqual(argsOf(h, "run")[0].args.slice(1), ["clean", "run", "--plan", "1234567890abcdef",
    "--kind", "tidy", "--repo", "/one", "--run", run]);
  assert.match(d.purgeResult.text, /成功 1 项.*失败 0 项/);
});

test("partial, blocked or widened previews never enable mixed cleanup", async () => {
  const h = harness(), panel = h.panel();
  const scope = { kind: ["tidy", "archived"], repo: ["/one"], run: [], topic: ["A"] };
  const tidy = { ...tidyRun("/one/.cc-dispatch/dev-one"), blocked: null };
  const preview = { plan: "1234567890abcdef", scope, kinds: { archived: plan(), tidy } };
  h.request({ ...request(), scope });
  panel.refresh(h.cx); await h.drain();
  for (const value of [
    { ...preview, kinds: { archived: plan() } },
    { ...preview, scope: { ...scope, topic: [] } },
    { ...preview, scope: { ...scope, include_ended: true } },
    { ...preview, kinds: { archived: plan(), tidy: { ...tidy, run: "/two/.cc-dispatch/dev" } } },
    { ...preview, kinds: { archived: plan(), tidy: { runs: [{ ...tidy, keep: null }], blocked: null } } },
    { ...preview, kinds: { archived: plan(), tidy: { ...tidy, blocked: "先迁移" } } },
  ]) {
    h.respond(() => ({ code: 0, stdout: JSON.stringify(value) }));
    const p = h.overlays[0].props, d = h.dialog(p); await h.drain();
    assert.equal(byId(h.render(d, p), "go").attrs.on_click, undefined);
    d.runPurge(h.cx, p); await h.drain();
  }
  assert.equal(argsOf(h, "run").length, 0);
});

test("a request remains open after PLAN_CHANGED and records partial failures when finally executed", async () => {
  const h = harness(), panel = h.panel();
  h.request(request()); panel.refresh(h.cx); await h.drain();
  const p = h.overlays[0].props, d = h.dialog(p); await h.drain();
  let changed = false;
  h.respond(({ args }) => {
    if (args[2] === "run" && !changed) {
      changed = true;
      return { code: 3, stdout: "FAILURE=PLAN_CHANGED\nPLAN=2222222222222222" };
    }
    if (args[2] === "run") return { code: 3, stdout: "DELETED_TOPICS=1\nFAILED=session\tid\tbusy\nFAILURE=PURGE_PARTIAL" };
    return null;
  });
  click(h.render(d, p), "go", h.cx); await h.drain();
  assert.equal(argsOf(h, "request").length, 0);
  click(h.render(d, p), "go", h.cx); await h.drain();
  assert.equal(values(argsOf(h, "request")[0].args, "--state")[0], "done");
  assert.match(values(argsOf(h, "request")[0].args, "--result")[0], /成功 1 项.*失败 1 项.*busy/);
});

test("invalid previews, source errors and scopes expanded by repeated IDs never enable deletion", async () => {
  const h = harness(), panel = h.panel();
  h.respond(({ args }) => args[2] === "plan" ? { code: 0, stdout: cleanJSON(plan({
    topics: [...plan().topics, { repo: "/one", id: "outside", title: "其他空间" }],
  })) } : null);
  const d = await openSingle(h, panel, panel.topics[0]);
  assert.match(texts(d.root()).join("\n"), /当前列表之外/);
  assert.equal(byId(d.root(), "go").attrs.on_click, undefined);
  h.respond(() => ({ code: 0, stdout: "{}" }));
  click(d.root(), "purge-refresh", h.cx); await h.drain();
  assert.match(d.view.failed, /预览格式或来源/);
  assert.equal(byId(d.root(), "go").attrs.on_click, undefined);
  const bad = h.dialog({ role: "purge", topic: { id: "A" }, repo: null });
  assert.match(bad.failed, /来源仓库/);
  assert.equal(argsOf(h, "run").length, 0);
});

test("include_ended plans are accepted only for includeEnded purge groups and background purge closes immediately with notifications", async () => {
  const endedScope = { kind: ["archived"], repo: ["/one"], run: [], topic: ["A"], include_ended: true };
  const endedJson = JSON.stringify({ plan: "0123456789abcdef", scope: endedScope, kinds: { archived: plan() } });
  assert.equal(model.parsePurgePlan(endedJson), null);
  assert.ok(model.parsePurgePlan(endedJson, { includeEnded: true }));
  assert.equal(model.validCleanScope(endedScope), false);

  const h = harness();
  h.respond(({ args }) => {
    if (args[2] === "plan") return { code: 0, stdout: endedJson };
    if (args[2] === "run") return { code: 0, stdout: "DELETED_TOPICS=1\nDELETED_RUNS=1\nWORKTREES=0\nBRANCHES=0\nSESSIONS=0\nSPACES=0\nTABS=0" };
    return null;
  });
  const p = {
    role: "purge", background: true, on: null, hd: null, title: "批量删除",
    groups: [{ on: null, hd: null, repos: ["/one"], items: [{ id: "A", title: "A", repo: "/one" }], includeEnded: true }],
  };
  const d = h.dialog(p);
  await h.drain();
  const root = h.render(d, p);
  assert.equal(d.failed, null);
  click(root, "go", h.cx);
  await h.drain();
  assert.equal(h.closed.length, 1);
  assert.ok(h.notifications.some((n) => n.title === "已转入后台删除"));
  assert.ok(h.notifications.some((n) => n.title === "后台删除完成" && n.level === "success"));
});
