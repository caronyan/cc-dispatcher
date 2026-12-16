import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";
import * as model from "../cc-dispatch/mods/cc-dispatch/model.js";
import * as loader from "../cc-dispatch/mods/cc-dispatch/loader.js";
import * as bg from "../cc-dispatch/mods/cc-dispatch/bg.js";
import * as stats from "../cc-dispatch/mods/cc-dispatch/stats.js";

const TABLE = JSON.parse(readFileSync(new URL("./fixtures/dispatch.json", import.meta.url), "utf8"));
const EFFORTS = ["low", "medium", "high", "xhigh", "max"];
const CHOICES = { magpie: true, agents: {
  codex: { label: "Codex", via: "own", groups: [{ source: "ChatGPT", models: [
    { id: TABLE.agents.codex.model, label: "GPT 6.1 Sol", efforts: EFFORTS },
    { id: "gpt-next", label: "GPT Next", efforts: ["medium", "high"] },
    { id: "gpt-short", label: "GPT Short", efforts: ["low", "high"] },
    { id: "gpt-max", label: "GPT Max", efforts: ["max"] },
  ] }] },
  claude: { label: "Claude Code", via: "own", groups: [{ source: "Claude Code", models: [
    { id: TABLE.agents.claude.model, label: "Claude Opus", efforts: ["low", "medium", "high"] },
  ] }] },
  agy: { label: "Antigravity", via: "own", groups: [{ source: "Antigravity", models: [
    { id: TABLE.agents.agy.model, label: "Gemini 4 Neon", efforts: EFFORTS },
    { id: "gemini-x", label: "Gemini X", efforts: ["high", "max"] },
  ] }] },
} };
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
const options = (root, id) => byId(root, `${id}-menu`).nodes.filter((entry) => typeof entry.attrs.on_click === "function");
const optionIds = (root, id) => options(root, id).map((entry) => entry.attrs.id.slice(id.length + 1));
const savedTable = (view) => {
  const args = view.calls.find((entry) => entry.args.includes("--save")).args;
  return JSON.parse(args[args.indexOf("--save") + 1]);
};
function modelDialog({ table = TABLE, choices = CHOICES, reply = () => ({ code: 0, stdout: "SAVED=/x/dispatch.json\nVERSION=v2" }) } = {}) {
  const view = harness(reply), props = { role: "models", hd: null, data: { version: "v1", table, choices } };
  const dialog = view.init(props), theme = { foreground: "white", muted: "grey", ansi1: "red" };
  return { ...view, dialog, props, root: () => dialog.renderModels(theme, props, () => { dialog.closed = true; }) };
}

test("the ⋯ menu opens the dispatch table's models, and saving writes the edits over the version read", async () => {
  const h = harness(({ args }) => args[1] === "table" && !args.includes("--save")
    ? { code: 0, stdout: JSON.stringify({ path: "/x/dispatch.json", version: "v1", table: TABLE, problems: [], choices: CHOICES }) }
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
  assert.deepEqual(p.data.choices, CHOICES);
  const dialog = h.init(p), t = { foreground: "white", muted: "grey", ansi1: "red" };
  const root = () => dialog.renderModels(t, p, () => { dialog.closed = true; });
  const shown = texts(root()).join("\n");
  for (const word of ["各 agent 默认", "Codex", "开发（dev）", "implementer", "implementer-alt", "planner-alt", "不可用时"]) assert.ok(shown.includes(word), word);
  pick(root(), "agent-codex-model", "gpt-next", h.cx);
  pick(root(), "agent-codex-effort", "high", h.cx);
  pick(root(), "role-dev-implementer-agent", "agy", h.cx);
  pick(root(), "role-dev-implementer-model", "gemini-x", h.cx);
  pick(root(), "role-dev-implementer-effort", "max", h.cx);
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
  const table = plain(TABLE);
  table.agents.agy.model = "  ";
  const p = { role: "models", hd: null, data: { version: "v1", table, choices: CHOICES } };
  const dialog = h.init(p), t = { foreground: "white", muted: "grey", ansi1: "red" };
  const root = () => dialog.renderModels(t, p, () => { dialog.closed = true; });
  byId(root(), "go").attrs.on_click({}, h.cx);
  await h.drain();
  assert.equal(h.calls.length, 0);
  assert.ok(texts(root()).join("\n").includes("Antigravity 的默认模型不能为空"));
  pick(root(), "agent-agy-model", TABLE.agents.agy.model, h.cx);
  byId(root(), "go").attrs.on_click({}, h.cx);
  await h.drain();
  assert.ok(texts(root()).join("\n").includes("被别处改过了"));
  assert.ok(!dialog.closed);
  assert.equal(dialog.models.agents.agy.model, TABLE.agents.agy.model, "a refused save leaves the dialog's copy");
});

test("without magpie the dialog only explains why editing and saving are unavailable", async () => {
  for (const choices of [{ magpie: false }, {}]) {
    const view = modelDialog({ choices }), root = view.root();
    assert.deepEqual(texts(root), ["子 agent 模型", "本机没有 magpie，装好 magpie 后才能修改子 agent 模型。", "取消", "保存"]);
    assert.equal(byId(root, "models-body"), undefined);
    assert.equal(byId(root, "go").attrs.cursor_pointer, undefined);
    assert.equal(byId(root, "go").attrs.on_click, undefined);
    byId(root, "go").attrs.on_click?.({}, view.cx);
    await view.drain();
    assert.equal(view.calls.length, 0);
    assert.deepEqual(plain(view.dialog.models), TABLE);
  }
});

test("agent defaults and role destinations only offer installed agents present in the table", async () => {
  const choices = plain(CHOICES), table = plain(TABLE);
  delete choices.agents.agy;
  choices.agents.other = { label: "Other", via: "own", groups: [] };
  table.tasks.dev.roles.implementer.fallback = "agy";
  const view = modelDialog({ table, choices }), root = view.root();
  assert.ok(byId(root, "agent-codex"));
  assert.ok(byId(root, "agent-claude"));
  assert.equal(byId(root, "agent-agy"), undefined);
  assert.equal(byId(root, "agent-other"), undefined);
  for (const [kind, spec] of Object.entries(table.tasks)) for (const [role, entry] of Object.entries(spec.roles)) {
    const id = `role-${kind}-${role}`;
    assert.deepEqual(optionIds(root, `${id}-agent`), ["codex", "claude"]);
    assert.deepEqual(optionIds(root, `${id}-fallback`), ["codex", "claude"].filter((agent) => agent !== entry.agent).concat("skip", "ask"));
  }
  assert.deepEqual(texts(byId(root, "role-report-reader-agent")), ["Antigravity"]);
  assert.deepEqual(texts(byId(root, "role-dev-implementer-fallback")), ["Antigravity"]);
  byId(root, "go").attrs.on_click({}, view.cx);
  await view.drain();
  assert.deepEqual(savedTable(view), table, "hidden agents and unavailable role destinations stay intact");
});

test("model menus group display names by source and save provider model ids", async () => {
  const choices = plain(CHOICES);
  choices.agents.codex = { label: "Codex", via: "magpie", groups: [
    { source: "ChatGPT", models: [{ id: "codex/gpt-next", label: "GPT Next", efforts: ["medium", "high"] }] },
    { source: "OpenAI", models: [{ id: "openai/gpt-shared", label: "GPT Shared", efforts: ["low", "high"] }] },
  ] };
  const view = modelDialog({ choices }), menu = byId(view.root(), "agent-codex-model-menu");
  assert.deepEqual(texts(menu), [`${TABLE.agents.codex.model}（当前账号不可用）`, "ChatGPT", "GPT Next", "OpenAI", "GPT Shared"]);
  const headers = menu.nodes.filter((entry) => entry.attrs.id.includes("-group-"));
  assert.deepEqual(headers.map((entry) => texts(entry).join("")), ["ChatGPT", "OpenAI"]);
  assert.ok(headers.every((entry) => entry.attrs.on_click === undefined));
  assert.equal(menu.attrs.overflow_y_scrollbar, true);
  assert.ok(menu.attrs.max_h > 0);
  assert.ok(menu.attrs.w > byId(view.root(), "agent-codex-effort-menu").attrs.w);
  assert.equal(view.dialog.modelBoxes, undefined);
  pick(view.root(), "agent-codex-model", "openai/gpt-shared", view.cx);
  pick(view.root(), "role-dev-implementer-model", "codex/gpt-next", view.cx);
  assert.deepEqual(texts(byId(view.root(), "agent-codex-model")), ["GPT Shared"]);
  assert.deepEqual(texts(byId(view.root(), "role-dev-implementer-model")), ["GPT Next"]);
  byId(view.root(), "go").attrs.on_click({}, view.cx);
  await view.drain();
  const saved = savedTable(view);
  assert.equal(saved.agents.codex.model, "openai/gpt-shared");
  assert.equal(saved.tasks.dev.roles.implementer.model, "codex/gpt-next");
});

test("unavailable models stay first in their menus and save unchanged with all effort options", async () => {
  const table = plain(TABLE), choices = plain(CHOICES);
  table.agents.codex.model = "retired-default";
  table.tasks.dev.roles.implementer.model = "old-provider/retired-role";
  table.tasks.dev.roles.implementer.effort = "max";
  choices.agents.agy.groups = [];
  const view = modelDialog({ table, choices }), root = view.root();
  for (const [id, value] of [["agent-codex-model", "retired-default"], ["role-dev-implementer-model", "old-provider/retired-role"],
    ["agent-agy-model", TABLE.agents.agy.model]]) {
    assert.deepEqual(texts(options(root, id)[0]), [`${value}（当前账号不可用）`]);
    assert.deepEqual(texts(byId(root, id)), [`${value}（当前账号不可用）`]);
  }
  assert.deepEqual(optionIds(root, "agent-codex-effort"), EFFORTS);
  assert.deepEqual(optionIds(root, "agent-agy-effort"), EFFORTS);
  assert.deepEqual(optionIds(root, "role-dev-implementer-effort"), ["default", ...EFFORTS]);
  assert.deepEqual(optionIds(root, "role-dev-checker-effort"), ["default", ...EFFORTS]);
  byId(root, "go").attrs.on_click({}, view.cx);
  await view.drain();
  assert.deepEqual(savedTable(view), table);
});

test("changing a default model adjusts its effort and roles inheriting that model", () => {
  const table = plain(TABLE);
  table.agents.codex.effort = "xhigh";
  table.tasks.dev.roles.implementer.effort = "xhigh";
  Object.assign(table.tasks.dev.roles.checker, { model: "gpt-max", effort: "max" });
  const view = modelDialog({ table }), edited = view.dialog.models;
  pick(view.root(), "agent-codex-model", "gpt-next", view.cx);
  assert.deepEqual(optionIds(view.root(), "agent-codex-effort"), ["medium", "high"]);
  assert.equal(edited.agents.codex.effort, "medium");
  assert.equal(Object.hasOwn(edited.tasks.dev.roles.implementer, "effort"), false);
  assert.deepEqual(optionIds(view.root(), "role-dev-implementer-effort"), ["default", "medium", "high"]);
  assert.equal(edited.tasks.dev.roles.checker.effort, "max", "a role with its own model keeps its effort");
  pick(view.root(), "agent-codex-effort", "high", view.cx);
  pick(view.root(), "agent-codex-model", "gpt-short", view.cx);
  assert.equal(edited.agents.codex.effort, "high", "a supported effort is kept");
  pick(view.root(), "agent-codex-effort", "low", view.cx);
  pick(view.root(), "agent-codex-model", "gpt-max", view.cx);
  assert.equal(edited.agents.codex.effort, "max");
  pick(view.root(), "agent-codex-model", "gpt-short", view.cx);
  assert.equal(edited.agents.codex.effort, "low", "without medium the first supported effort is used");
  assert.deepEqual(table.agents.codex, TABLE.agents.codex, "editing does not mutate the original table");
});

test("role model choices keep valid efforts and remove unsupported effort and default overrides", async () => {
  const table = plain(TABLE);
  table.agents.codex.model = "gpt-next";
  table.tasks.dev.roles.implementer.effort = "xhigh";
  const view = modelDialog({ table }), role = view.dialog.models.tasks.dev.roles.implementer;
  pick(view.root(), "role-dev-implementer-model", "gpt-next", view.cx);
  assert.equal(Object.hasOwn(role, "effort"), false);
  assert.deepEqual(optionIds(view.root(), "role-dev-implementer-effort"), ["default", "medium", "high"]);
  pick(view.root(), "role-dev-implementer-effort", "high", view.cx);
  pick(view.root(), "role-dev-implementer-model", "gpt-short", view.cx);
  assert.equal(role.effort, "high");
  pick(view.root(), "role-dev-implementer-model", "gpt-max", view.cx);
  assert.equal(Object.hasOwn(role, "effort"), false);
  pick(view.root(), "role-dev-implementer-effort", "max", view.cx);
  pick(view.root(), "role-dev-implementer-model", "", view.cx);
  assert.equal(Object.hasOwn(role, "model"), false);
  assert.equal(Object.hasOwn(role, "effort"), false);
  assert.deepEqual(optionIds(view.root(), "role-dev-implementer-effort"), ["default", "medium", "high"]);
  pick(view.root(), "role-dev-implementer-effort", "high", view.cx);
  pick(view.root(), "role-dev-implementer-effort", "", view.cx);
  byId(view.root(), "go").attrs.on_click({}, view.cx);
  await view.drain();
  assert.deepEqual(savedTable(view).tasks.dev.roles.implementer, { agent: "codex", fallback: "ask" });
});

test("changing a role agent refreshes its inherited efforts and excludes it from fallbacks", () => {
  const table = plain(TABLE);
  table.agents.agy.model = "gemini-x";
  Object.assign(table.tasks.dev.roles.implementer, { effort: "xhigh", fallback: "agy" });
  const view = modelDialog({ table });
  pick(view.root(), "role-dev-implementer-agent", "agy", view.cx);
  const role = view.dialog.models.tasks.dev.roles.implementer;
  assert.equal(role.agent, "agy");
  assert.equal(role.fallback, "ask");
  assert.equal(Object.hasOwn(role, "effort"), false);
  assert.deepEqual(optionIds(view.root(), "role-dev-implementer-effort"), ["default", "high", "max"]);
  assert.deepEqual(optionIds(view.root(), "role-dev-implementer-model"), ["default", TABLE.agents.agy.model, "gemini-x"]);
  assert.deepEqual(optionIds(view.root(), "role-dev-implementer-fallback"), ["codex", "claude", "skip", "ask"]);
});
