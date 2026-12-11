import assert from "node:assert/strict";
import test from "node:test";
import { buildCall, callCard, groupCalls } from "../cc-dispatch/mods/cc-dispatch/model.js";

const cards = { T1: { status: "running" }, T2: { status: "merged" }, "T1-review": { status: "pending" } };
const metaDefaults = {
  card: null, mode: "", effort: "", round: 1, address: null, parent: null, session: null,
  space: null, claude_cwd: null, dispatcher_agent: null, mains: [], title: "", dir: "",
  workdir: "", report: "", schema: "", started_at: 0, hd: null, agent: "codex",
  claude_sessions: [], tidied: null, acked: null, role: null, model: null, fallback: null,
  open: true, failure: null, tidy_failed: null,
};

const call = (id, extra = {}) => buildCall({ ...metaDefaults, call: id, name: id, open: false, report_check: "ok", ...extra },
  "/r/.cc-dispatch/dev-one", []);

test("card ownership uses explicit metadata before exact and longest legacy names", () => {
  for (const [id, card, expected] of [
    ["T1", null, "T1"], ["T1-check", null, "T1"], ["T1-review", null, "T1-review"],
    ["T1-review-second", null, "T1-review"], ["T1-reviewer", null, "T1"],
    ["T10", null, null], ["prefix-T1", null, null], ["T2", "T1", "T1"],
    ["T1-check", "missing", "T1"], ["diagnostic", "T2", "T2"], ["loose", "missing", null],
  ]) {
    const c = call(id, { card });
    assert.equal(c.card, card);
    assert.equal(callCard(cards, c), expected, JSON.stringify([id, card]));
  }
  assert.equal(call("T1").card, null);
  assert.equal(callCard(null, call("T1")), null);
  assert.equal(callCard({}, call("T1", { card: "T1" })), null);
  assert.equal(callCard(cards, {}), null);
  assert.equal(callCard(cards, null), null);
  assert.equal(callCard({ toString: {} }, call("other", { card: "constructor" })), null);
});

test("card groups keep self rows and dispatch order while unowned calls partition by completion", () => {
  const calls = [
    call("T2-check"), call("loose-done"), call("T1-review-check"), call("T1"),
    call("diagnostic", { card: "T1" }), call("T2", { tidied: { kind: "merged" } }),
    call("loose-bad", { report_check: "bad" }), call("T1-check"), call("loose-tidied", { tidied: {} }),
  ];
  const input = JSON.stringify({ cards, calls });
  const result = groupCalls(cards, calls);
  assert.deepEqual(result.groups.map((group) => ({
    card: group.card, self: group.self?.call ?? null, extras: group.extras.map((c) => c.call), done: group.extrasDone,
  })), [
    { card: "T1", self: "T1", extras: ["diagnostic", "T1-check"], done: true },
    { card: "T2", self: "T2", extras: ["T2-check"], done: true },
    { card: "T1-review", self: null, extras: ["T1-review-check"], done: true },
  ]);
  assert.equal(result.groups[0].self, calls[3]);
  assert.deepEqual(result.loose.map((c) => c.call), ["loose-bad"]);
  assert.deepEqual(result.looseDone.map((c) => c.call), ["loose-done", "loose-tidied"]);
  assert.equal(JSON.stringify({ cards, calls }), input, "grouping leaves its inputs intact");
  assert.deepEqual(groupCalls(cards, []), { groups: [], loose: [], looseDone: [] });
  assert.deepEqual(groupCalls(null, null), { groups: [], loose: [], looseDone: [] });
});

test("working and actionable helpers keep extras and loose calls expanded", () => {
  const base = call("T1-check", { mode: "read" });
  for (const extra of [
    { state: "live", status: "working" }, { state: "live", status: "blocked" },
    { state: "live", status: "error" }, { state: "live", status: "idle", report: null },
    { state: "live", status: null, report: null }, { lost: true }, { report: "bad" },
    { failure: "timeout" }, { retry: "capacity 1/4" }, { offline: true },
    { state: "live", status: "idle", held: true }, { handingTo: "claude" },
    { tidied: {}, tidyFailed: ["worktree: locked"] }, { tidyFailed: ["branch: locked"] },
  ]) {
    const c = { ...base, ...extra }, grouped = groupCalls(cards, [c]);
    assert.equal(grouped.groups[0].extrasDone, false, JSON.stringify(extra));
    const loose = groupCalls({}, [c]);
    assert.deepEqual(loose.loose, [c], JSON.stringify(extra));
    assert.deepEqual(loose.looseDone, []);
  }
});

test("completed extras fold independently of their parent card's acceptance status", () => {
  for (const status of ["pending", "running", "accepting", "merged", "done", "parked"]) {
    const own = { T1: { status } };
    for (const extra of [
      {}, { state: "finished" }, { state: "live", status: "done" },
      { state: "live", status: "idle" }, { report: null }, { tidied: { kind: "read" } },
    ]) {
      const c = { ...call("T1-check", { mode: "read" }), ...extra };
      assert.equal(groupCalls(own, [c]).groups[0].extrasDone, true, JSON.stringify([status, extra]));
      assert.deepEqual(groupCalls({}, [c]).looseDone, [c]);
    }
  }
});
