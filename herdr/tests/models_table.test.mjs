import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";
import * as model from "../cc-dispatch/mods/cc-dispatch/model.js";
import * as loader from "../cc-dispatch/mods/cc-dispatch/loader.js";
import * as bg from "../cc-dispatch/mods/cc-dispatch/bg.js";
import * as stats from "../cc-dispatch/mods/cc-dispatch/stats.js";

const TABLE = JSON.parse(readFileSync(new URL("../../config/dispatch.json", import.meta.url), "utf8"));
const plain = (value) => JSON.parse(JSON.stringify(value));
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
const source = readFileSync(new URL("../cc-dispatch/mods/cc-dispatch/main.js", import.meta.url), "utf8")
  .replace(/^import .*;\n/gm, "").replace("export default class Dispatch", "class Dispatch");

function harness(reply) {
  let props = { role: "panel" };
  const calls = [], overlays = [], notes = [], pending = new Set();
  const context = vm.createContext({
    ...model, ...loader, ...bg, ...stats, View: class {},
    div: node, h_flex: node, v_flex: node, svg: node, image: node, TextView: { markdown: node },
    Popover: { new: () => node() }, ScrollHandle: { new: () => ({ scroll_to_item() {} }) },
    InputState: { new: ({ value = "" } = {}) => ({ text: value, value() { return this.text; }, on() {} }) },
    Input: { new: () => node() },
    settings: () => ({}), theme: () => ({ ansi1: "red", foreground: "white", muted: "grey" }), blockProps: () => props,
    spaces: () => [], focused: () => null, agents: () => [], terminals: () => [], layout: () => null, checking: () => true,
    findRepo: async (_files, folder) => folder, knownRoots: async () => [], knownAgents: async () => [],
    loadRuns: async () => ({ runs: [], topics: [], states: {}, error: null }),
    openOverlay: (p) => overlays.push(plain(p)), closeOverlay() {}, notify: (n) => notes.push(n),
    exec: async (_program, argv) => {
      const entry = { args: Array.from(argv).slice(3) };
      calls.push(entry);
      return reply(entry);
    },
  });
  vm.runInContext(`${source}\nglobalThis.Dispatch = Dispatch;`, context);
  const cx = { notify() {}, stop_propagation() {}, sleep: async () => {}, timer: { every() {} },
    spawn(fn) { const promise = Promise.resolve().then(() => fn(cx)); pending.add(promise); promise.finally(() => pending.delete(promise)); } };
  const init = (p) => { props = p; const view = new context.Dispatch(); view.init({}, cx); return view; };
  const drain = async () => { while (pending.size) await Promise.all([...pending]); };
  return { calls, overlays, notes, cx, init, drain };
}

const pick = (root, id, value, cx) => {
  const option = byId(root, `${id}-${value || "default"}`);
  assert.equal(typeof option?.attrs.on_click, "function", `${id}-${value}`);
  option.attrs.on_click({}, cx);
};

test("the ⋯ menu opens the dispatch table's models, and saving writes the edits over the version read", async () => {
  const h = harness(({ args }) => args[1] === "table" && !args.includes("--save")
    ? { code: 0, stdout: JSON.stringify({ path: "/x/dispatch.json", version: "v1", table: TABLE, problems: [] }) }
    : { code: 0, stdout: "SAVED=/x/dispatch.json\nVERSION=v2" });
  const panel = h.init({ role: "panel" });
  Object.assign(panel, { ctx: { on: null, folder: "/one" }, repo: "/one", runs: [], headerMenu: "more" });
  const menu = panel.renderMore(panel.theme ?? { foreground: "white", muted: "grey" });
  const entry = byId(menu, "models");
  assert.ok(texts(entry).includes("子 agent 模型"));
  entry.attrs.on_click({}, h.cx);
  await h.drain();
  assert.equal(h.overlays.length, 1);
  const p = h.overlays[0].props;
  assert.equal(p.role, "models");
  const dialog = h.init(p), t = { foreground: "white", muted: "grey", ansi1: "red" };
  const root = () => dialog.renderModels(t, p, () => { dialog.closed = true; });
  const shown = texts(root()).join("\n");
  for (const word of ["各 agent 默认", "Codex", "开发（dev）", "implementer", "planner-alt", "不可用时"]) assert.ok(shown.includes(word), word);
  dialog.modelBoxes.get("agent:codex").text = " gpt-next ";
  pick(root(), "agent-codex-effort", "high", h.cx);
  pick(root(), "role-dev-implementer-agent", "agy", h.cx);
  pick(root(), "role-dev-implementer-effort", "max", h.cx);
  dialog.modelBoxes.get("role:dev:implementer").text = "gemini-x";
  pick(root(), "role-report-reader-agent", "codex", h.cx);
  assert.equal(dialog.models.tasks.report.roles.reader.fallback, "ask", "a fallback cannot be the agent itself");
  byId(root(), "go").attrs.on_click({}, h.cx);
  await h.drain();
  const save = h.calls.find((c) => c.args.includes("--save")).args;
  assert.equal(save[save.indexOf("--base") + 1], "v1");
  const saved = JSON.parse(save[save.indexOf("--save") + 1]);
  assert.deepEqual(saved.agents.codex, { model: "gpt-next", effort: "high" });
  assert.deepEqual(saved.tasks.dev.roles.implementer, { agent: "agy", fallback: "ask", effort: "max", model: "gemini-x" });
  assert.deepEqual(saved.tasks.report.roles.reader, { agent: "codex", fallback: "ask" });
  assert.equal(saved.tasks.dev.gate, TABLE.tasks.dev.gate, "what the dialog does not show is kept");
  assert.ok(dialog.closed);
  assert.equal(h.notes.at(-1).title, "子 agent 模型已保存");
});

test("an empty default model is refused, and a table changed elsewhere asks to reopen", async () => {
  const h = harness(() => ({ code: 3, stdout: "the dispatch table changed since it was read\nFAILURE=TABLE_CHANGED" }));
  const p = { role: "models", hd: null, data: { version: "v1", table: TABLE } };
  const dialog = h.init(p), t = { foreground: "white", muted: "grey", ansi1: "red" };
  const root = () => dialog.renderModels(t, p, () => { dialog.closed = true; });
  dialog.modelBoxes.get("agent:agy").text = "  ";
  byId(root(), "go").attrs.on_click({}, h.cx);
  await h.drain();
  assert.equal(h.calls.length, 0);
  assert.ok(texts(root()).join("\n").includes("Antigravity 的默认模型不能为空"));
  dialog.modelBoxes.get("agent:agy").text = "gemini-4-neon";
  byId(root(), "go").attrs.on_click({}, h.cx);
  await h.drain();
  assert.ok(texts(root()).join("\n").includes("被别处改过了"));
  assert.ok(!dialog.closed);
  assert.equal(dialog.models.agents.agy.model, TABLE.agents.agy.model, "a refused save leaves the dialog's copy");
});
