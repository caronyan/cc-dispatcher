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

function node() {
  const proxy = new Proxy({}, { get: (_target, key) => (...args) => {
    if (key === "when" && args[0]) args[1](proxy);
    return proxy;
  } });
  return proxy;
}

function deferred() {
  let resolve, reject;
  const promise = new Promise((done, fail) => { resolve = done; reject = fail; });
  return { promise, resolve, reject };
}

function harness(kind) {
  let folder = "/r";
  const requests = [], pending = new Set(), timers = [];
  const run = { dir: "/r/.cc-dispatch/dev-one", repo: "/r", calls: [], live: true, mainAgent: "claude" };
  const query = () => {
    const request = deferred();
    requests.push(request);
    return request.promise;
  };
  const context = vm.createContext({
    ...model, ...loader, ...bg, ...stats, View: class {},
    div: node, h_flex: node, v_flex: node, svg: node, image: node,
    Popover: { new: () => node() }, ScrollHandle: { new: () => ({ scroll_to_item() {} }) },
    settings: () => ({}), theme: () => ({}), blockProps: () => ({ role: "panel" }),
    spaces: () => [{ id: "space", active: true, folder: "/r" }],
    focused: () => ({ space: "space", cwd: folder }),
    agents: () => [], terminals: () => [], layout: () => null, checking: () => true,
    findRepo: async () => "/r", knownRoots: async () => [],
    loadRuns: async () => ({ runs: [run], topics: [], states: {}, formats: {}, error: null }),
    loadStats: async () => ({ calls: {}, runs: {}, finished: {}, pending: {} }),
    loadBg: async () => ({ runs: {}, sessions: {} }),
    loadQuota: async () => kind === "quota" ? query() : null,
    knownAgents: async () => kind === "programs" ? query() : [],
  });
  vm.runInContext(`${source}\nglobalThis.Dispatch = Dispatch;`, context);
  const cx = {
    notify() {}, sleep: async () => {}, timer: { every(_ms, fn) { timers.push(fn); } },
    spawn(fn) {
      const promise = Promise.resolve().then(() => fn(cx));
      pending.add(promise);
      promise.then(() => pending.delete(promise), () => pending.delete(promise));
    },
  };
  const view = new context.Dispatch();
  view.init({}, cx);
  Object.assign(view, { repo: "/r", place: "null|/r", runs: [run],
    ctx: { on: null, folder: "/r" }, ctxKey: "null|/r" });
  const flush = async () => { for (let i = 0; i < 30; i++) await Promise.resolve(); };
  return {
    view, requests, flush,
    refresh() {
      if (kind === "quota") view.refreshQuota(cx, {}, view.token);
      else view.refreshPrograms(cx, null, view.token);
    },
    async switchFolder(value) {
      folder = value;
      view.render(cx);
      await flush();
    },
    get busy() { return kind === "quota" ? view.quota.claude?.busy : view.programsBusy; },
    get result() { return kind === "quota" ? view.quota.claude?.q?.source : view.programs[0]?.key; },
    async drain() { while (pending.size) await Promise.all([...pending]); },
    async tick() { for (const timer of timers) timer(cx); await flush(); },
  };
}

const result = (kind, value) => kind === "quota"
  ? { source: value, windows: [{ name: "5h", used: 30 }] }
  : [{ key: value, installed: true }, { key: "uninstalled", installed: false }];

for (const kind of ["quota", "programs"]) {
  test(`${kind} polling restarts immediately after a subfolder change and retains the current request`, async () => {
    const h = harness(kind);
    h.view.open = "kept-open";
    h.view.fold.set("kept-fold", true);
    h.refresh();
    await h.flush();
    assert.equal(h.requests.length, 1);
    await h.switchFolder("/r/sub");
    assert.equal(h.view.token, 1);
    assert.equal(h.view.place, "null|/r");
    assert.equal(h.view.open, "kept-open", "the same repository keeps its open panel");
    assert.equal(h.view.fold.get("kept-fold"), true);
    assert.equal(h.requests.length, 2, "the current folder starts a query before the previous one completes");
    assert.equal(h.busy, true);
    h.refresh();
    await h.flush();
    assert.equal(h.requests.length, 2, "the current request suppresses duplicate queries");
    h.requests[0].resolve(result(kind, "previous"));
    await h.flush();
    assert.equal(h.busy, true, "a previous request cannot release the current request");
    assert.equal(h.result, undefined, "a previous request cannot populate current data");
    await h.tick();
    assert.equal(h.requests.length, 2);
    h.requests[1].resolve(result(kind, "current"));
    await h.drain();
    assert.equal(h.busy, false);
    assert.equal(h.result, "current");
    if (kind === "programs") assert.equal(h.view.programs.length, 1, "only installed agents are shown");
    h.refresh();
    await h.flush();
    assert.equal(h.requests.length, 2, "a completed current query retains its polling interval");
  });

  test(`${kind} results from a previous folder cannot replace a completed current query`, async () => {
    const h = harness(kind);
    h.refresh();
    await h.flush();
    await h.switchFolder("/r/sub");
    assert.equal(h.requests.length, 2);
    h.requests[1].resolve(result(kind, "current"));
    await h.flush();
    assert.equal(h.result, "current");
    assert.equal(h.busy, false);
    h.requests[0].resolve(result(kind, "previous"));
    await h.drain();
    assert.equal(h.result, "current");
    assert.equal(h.busy, false);
  });

  test(`${kind} failures from a previous folder leave the current query occupied`, async () => {
    const h = harness(kind);
    h.refresh();
    await h.flush();
    await h.switchFolder("/r/sub");
    assert.equal(h.requests.length, 2);
    h.requests[0].reject(new Error("previous request failed"));
    await h.flush();
    assert.equal(h.busy, true);
    assert.equal(h.result, undefined);
    if (kind === "programs") assert.equal(h.view.programsError, undefined);
    h.refresh();
    await h.flush();
    assert.equal(h.requests.length, 2);
    h.requests[1].resolve(result(kind, "current"));
    await h.drain();
    assert.equal(h.result, "current");
    assert.equal(h.busy, false);
  });

  test(`${kind} polling retains a replacement request after a reset in the same context`, async () => {
    const h = harness(kind);
    h.refresh();
    await h.flush();
    h.view.startOver();
    h.refresh();
    await h.flush();
    assert.equal(h.requests.length, 2);
    h.requests[0].resolve(result(kind, "previous"));
    await h.flush();
    assert.equal(h.busy, true);
    assert.equal(h.result, undefined);
    h.requests[1].resolve(result(kind, "current"));
    await h.drain();
    assert.equal(h.result, "current");
    assert.equal(h.busy, false);
  });
}
