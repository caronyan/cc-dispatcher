import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";
import * as model from "../cc-dispatch/mods/cc-dispatch/model.js";
import * as loader from "../cc-dispatch/mods/cc-dispatch/loader.js";

const source = readFileSync(
  new URL("../cc-dispatch/mods/cc-dispatch/main.js", import.meta.url), "utf8",
).replace(/^import .*;\n/gm, "").replace("export default class Dispatch", "class Dispatch");

function cleanupDialog(result) {
  const nodes = [], pending = [], calls = [];
  let closed = 0;
  function node() {
    const value = {};
    const proxy = new Proxy(value, { get: (target, key) => key in target ? target[key] : (...args) => {
      if (key === "id") target.nodeId = args[0];
      else if (key === "on_click") target.click = args[0];
      else if (key === "when" && args[0]) args[1](proxy);
      return proxy;
    } });
    nodes.push(value);
    return proxy;
  }
  const context = vm.createContext({
    ...model, ...loader, View: class {},
    div: node, h_flex: node, v_flex: node, svg: node,
    settings: () => ({}), theme: () => ({}),
    blockProps: () => ({ role: "call-cleanup", name: "dev-a", call: "a",
      address: "t101", dir: "/r/.cc-dispatch/dev-x", hd: "/hd.py", overlay: "dialog" }),
    closeOverlay() { closed++; },
    exec: async (...args) => { calls.push(args); return result; },
  });
  vm.runInContext(`${source}\nglobalThis.Dispatch = Dispatch;`, context);
  const view = new context.Dispatch();
  const cx = { notify() {}, spawn(fn) { pending.push(Promise.resolve().then(() => fn(cx))); } };
  return {
    view, calls, closed: () => closed,
    async submit() {
      view.renderDialog();
      nodes.findLast((item) => item.nodeId === "go").click(null, cx);
      await Promise.all(pending.splice(0));
    },
  };
}

for (const code of [0, 3]) {
  test(`cleanup failure with exit ${code} stays visible and can be retried`, async () => {
    const dialog = cleanupDialog({ code, stdout: "CLEANUP_FAILED=a\nFAILURE=other\n", stderr: "" });
    await dialog.submit();
    assert.equal(dialog.closed(), 0);
    assert.match(dialog.view.failed, /CLEANUP_FAILED=a/);
    assert.equal(dialog.view.sending, false);
    await dialog.submit();
    assert.equal(dialog.calls.length, 2);
    assert.equal(dialog.closed(), 0);
  });
}

test("confirmed cleanup closes its dialog", async () => {
  const dialog = cleanupDialog({ code: 0, stdout: "REMOVED=a\n", stderr: "" });
  await dialog.submit();
  assert.equal(dialog.calls.length, 1);
  assert.equal(dialog.closed(), 1);
});
