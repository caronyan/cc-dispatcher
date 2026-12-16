import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdirSync, mkdtempSync, readFileSync, realpathSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import vm from "node:vm";
import * as model from "../cc-dispatch/mods/cc-dispatch/model.js";
import * as loader from "../cc-dispatch/mods/cc-dispatch/loader.js";
import * as bg from "../cc-dispatch/mods/cc-dispatch/bg.js";
import * as stats from "../cc-dispatch/mods/cc-dispatch/stats.js";

const plain = (value) => JSON.parse(JSON.stringify(value));
const colors = { foreground: "white", muted: "grey", ansi1: "red", ansi3: "yellow" };
const formatDump = (repo, format, latest, state = "") => `\n${model.FORMAT_SEP}${repo}/.cc-dispatch\n${format === null ? "" : JSON.stringify({ format })}\n${latest}\nSTATE=${state}\n`;
const source = readFileSync(new URL("../cc-dispatch/mods/cc-dispatch/main.js", import.meta.url), "utf8")
  .replace(/^import .*;\n/gm, "").replace("export default class Dispatch", "class Dispatch");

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
const hints = (root) => elements(root).filter((element) => element.attrs.id?.startsWith("ops-"));

function harness({ on = null, repo = "/one", dump = formatDump(repo, 0, 3), key = "claude-code", installed = true } = {}) {
  let currentDump = dump, settingsReply = async () => ({ code: 0, stdout: "SETTINGS=/machine/main settings.json\n" });
  const scripts = [], actions = [], queries = [], pending = new Set();
  const program = { key, installed, run: [key, "--profile", "main"] };
  const context = vm.createContext({
    ...model, ...loader, ...bg, ...stats, View: class {}, div: node, h_flex: node, v_flex: node,
    svg: node, image: node, TextView: { markdown: node }, Popover: { new: node },
    ScrollHandle: { new: () => ({ scroll_to_item() {} }) },
    settings: () => ({}), theme: () => colors, blockProps: () => ({ role: "panel" }),
    spaces: () => [{ id: "target-space", active: true, folder: repo, machine: on }],
    focused: () => null, terminals: () => [], agents: () => [], layout: () => null, checking: () => true,
    knownAgents: async (options) => { queries.push(plain(options)); return [program]; },
    run: async (name, args) => actions.push({ name, args: plain(args) }),
    exec: async (command, argv, options) => {
      const script = argv[1], args = Array.from(argv).slice(3);
      scripts.push({ command, script, args, on: options.on });
      if (script === model.LIST_SCRIPT) return { code: 0, stdout: currentDump };
      if (script === model.TOPIC_SCRIPT) {
        if (args[1] === "table") return { code: 0, stdout: JSON.stringify({ table: { topic: { owner: key }, tasks: {} } }) };
        if (args[1] === "main-settings") return settingsReply();
        throw new Error(`意外的命令：${args.join(" ")}`);
      }
      if (script.startsWith("git -C")) return { code: 0, stdout: `${repo}\n` };
      if (script.includes("clean-request.json")) return { code: 0, stdout: "" };
      if (script.includes("while IFS=")) return { code: 0, stdout: "/one/.cc-dispatch\n/two/.cc-dispatch\n" };
      throw new Error(`意外的脚本：${script}`);
    },
  });
  vm.runInContext(`${source}\nglobalThis.Dispatch = Dispatch;`, context);
  const cx = { notify() {}, sleep: async () => {}, timer: { every() {} },
    spawn(fn) {
      const promise = Promise.resolve().then(() => fn(cx));
      pending.add(promise);
      promise.then(() => pending.delete(promise), () => pending.delete(promise));
    } };
  const view = new context.Dispatch();
  view.init({}, cx);
  Object.assign(view, { ctx: { on, folder: repo }, ctxKey: `${on}|${repo}`, place: `${on}|${repo}`, repo,
    refreshStats() {}, refreshQuota() {}, refreshPrograms() {},
    renderTopic(_colors, topic, items) { items.push(node().child(topic.title)); } });
  const drain = async () => { while (pending.size) await Promise.all([...pending]); };
  return {
    view, cx, scripts, actions, queries, program, drain,
    tree: () => view.renderTopics(colors, cx),
    async refresh(next = currentDump) { currentDump = next; view.refresh(cx); await drain(); },
    click(element) { assert.equal(typeof element.attrs.on_click, "function"); element.attrs.on_click({}, cx); },
    settings(reply) { settingsReply = reply; },
  };
}

test("outdated repositories show an amber clickable row below errors even without Topics", async () => {
  const h = harness({ dump: formatDump("/one", 1, 3) });
  await h.refresh();
  h.view.error = "读取其他数据失败";
  const root = h.tree(), lines = texts(root), rows = hints(root);
  assert.equal(rows.length, 1);
  assert.equal(rows[0].attrs.text_color, colors.ansi3);
  assert.equal(rows[0].attrs.cursor_pointer, true);
  assert.ok(lines.indexOf("读取其他数据失败") < lines.indexOf("one 的数据需要升级（第 1 版 → 第 3 版）"));
  assert.ok(lines.indexOf("one 的数据需要升级（第 1 版 → 第 3 版）") < lines.indexOf("one 里还没有 Topic。"));
  assert.deepEqual(plain(h.view.formats), { "/one/.cc-dispatch": { format: 1, latest: 3, state: "OUTDATED" } });
});

for (const state of ["INTERRUPTED", "BAD"]) {
  test(`${state} repositories offer ops without requiring a Topic`, async () => {
    const h = harness({ dump: formatDump("/one", null, 7, state) });
    await h.refresh();
    const row = hints(h.tree())[0];
    assert.deepEqual(texts(row), ["one 的数据需要处理"]);
    assert.equal(typeof row.attrs.on_click, "function");
  });
}

test("ops waits for Claude mainArgv settings before opening a tab with the exact first message", async () => {
  const h = harness();
  let resolve;
  h.settings(() => new Promise((done) => { resolve = done; }));
  await h.refresh();
  h.click(hints(h.tree())[0]);
  h.click(hints(h.tree())[0]);
  for (let turn = 0; turn < 25; turn++) await Promise.resolve();
  assert.equal(h.actions.length, 0);
  assert.equal(typeof resolve, "function");
  resolve({ code: 0, stdout: "SETTINGS=/machine/main settings.json\n" });
  await h.drain();
  assert.deepEqual(h.actions, [{ name: "tab.new", args: {
    space: "target-space", folder: "/one", argv: ["claude-code", "--profile", "main", "--dangerously-skip-permissions", "--settings", "/machine/main settings.json"],
    task: "/cc-herdr-dispatch-ops --repo=/one",
  } }]);
});

test("remote io reads that machine's LATEST and launches ops in the same space", async () => {
  const h = harness({ on: "remote-machine", dump: formatDump("/two", 3, 7), key: "codex" });
  await h.refresh();
  const row = hints(h.tree())[0];
  assert.deepEqual(texts(row), ["two 的数据需要升级（第 3 版 → 第 7 版）"]);
  h.click(row); await h.drain();
  assert.ok(h.scripts.some((entry) => entry.script === model.LIST_SCRIPT));
  assert.ok(h.scripts.every((entry) => entry.on === "remote-machine"));
  assert.deepEqual(h.queries, [{ on: "remote-machine" }]);
  assert.deepEqual(h.actions, [{ name: "tab.new", args: {
    space: "target-space", folder: "/two", argv: ["codex", "--profile", "main", "--dangerously-bypass-approvals-and-sandbox"],
    task: "按 cc-herdr-dispatch-ops skill 执行，参数：--repo=/two",
  } }]);
  assert.equal(h.scripts.some((entry) => entry.args.includes("main-settings")), false);
});

test("NEWER is amber and cannot launch ops", async () => {
  const h = harness({ dump: formatDump("/one", 8, 7) });
  await h.refresh();
  const row = hints(h.tree())[0];
  assert.deepEqual(texts(row), ["这台机器的 cc-dispatcher 比数据旧，请更新"]);
  assert.equal(row.attrs.text_color, colors.ansi3);
  assert.equal(row.attrs.on_click, undefined);
  assert.equal(row.attrs.cursor_pointer, undefined);
  assert.equal(h.actions.length, 0);
});

test("current and empty repositories hide hints and refreshing clears resolved warnings", async () => {
  const h = harness();
  await h.refresh();
  assert.equal(hints(h.tree()).length, 1);
  await h.refresh(formatDump("/one", 7, 7) + formatDump("/two", null, 7, "NEW"));
  assert.equal(hints(h.tree()).length, 0);
});

test("an outdated repository remains visible alongside a current repository's Topics", async () => {
  const dump = formatDump("/one", 3, 3) + formatDump("/two", 0, 3)
    + `\n${model.TOPIC_SEP}/one/.cc-dispatch/topics/A/topic.json\n${JSON.stringify({
      id: "A", title: "现有 Topic", tasks: {}, owner: { space: "target-space" },
    })}\n`;
  const h = harness({ dump });
  await h.refresh();
  assert.equal(hints(h.tree()).length, 1);
  assert.ok(texts(h.tree()).includes("现有 Topic"));
});

test("ops launch failures appear on the panel without opening a tab", async () => {
  const h = harness();
  h.settings(async () => ({ code: 3, stdout: "FAILURE=SETTINGS_FAILED\n配置不可用" }));
  await h.refresh();
  h.click(hints(h.tree())[0]); await h.drain();
  assert.match(h.view.error, /配置不可用/);
  assert.equal(h.actions.length, 0);
});

test("loadRuns reads LATEST from its execution machine and finds interrupted registered repositories", async () => {
  const root = realpathSync(mkdtempSync(join(tmpdir(), "cc-ops-hint-")));
  const home = join(root, "home"), repo = join(root, "repo"), interrupted = join(root, "interrupted");
  const scripts = join(home, ".claude/skills/cc-herdr-dispatch-dev/shared/scripts"), registry = join(root, "repos");
  mkdirSync(join(scripts, "migrations"), { recursive: true });
  mkdirSync(join(repo, ".cc-dispatch/dev-one"), { recursive: true });
  mkdirSync(join(interrupted, ".cc-dispatch.old"), { recursive: true });
  writeFileSync(join(scripts, "hd_dispatch.py"), "raise RuntimeError('不能执行')\n");
  writeFileSync(join(scripts, "migrations/LATEST"), " 7\n");
  writeFileSync(join(repo, ".cc-dispatch/dev-one/state.json"), "{}\n");
  writeFileSync(registry, `${repo}\n${interrupted}\n`);
  const sh = async (script, args = []) => {
    const result = spawnSync("sh", ["-c", script, "_", ...args], { encoding: "utf8",
      env: { ...process.env, HOME: home, CC_DISPATCH_REPOS: registry, PYTHONDONTWRITEBYTECODE: "1" } });
    return { code: result.status, stdout: result.stdout, stderr: result.stderr };
  };
  try {
    const known = await loader.knownRoots({ sh });
    assert.deepEqual(known, [join(repo, ".cc-dispatch"), join(interrupted, ".cc-dispatch")]);
    const data = await loader.loadRuns({ sh }, repo, [], known);
    assert.equal(data.error, null);
    assert.deepEqual(data.formats[join(repo, ".cc-dispatch")], { format: 0, latest: 7, state: "OUTDATED" });
    assert.deepEqual(data.formats[join(interrupted, ".cc-dispatch")], { format: null, latest: 7, state: "INTERRUPTED" });
    assert.deepEqual(data.topics, []);
    assert.deepEqual(data.runs, []);
  } finally { rmSync(root, { recursive: true, force: true }); }
});
