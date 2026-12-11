import { test } from "node:test";
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { mkdtempSync, mkdirSync, writeFileSync, appendFileSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { STATS_PY, statsRequest, runTotals, topicTotals, fmtTok, fmtDur, callSpend } from "../cc-dispatch/mods/cc-dispatch/stats.js";

const line = (ts, type, payload) => JSON.stringify({ timestamp: ts, type, payload }) + "\n";
const tokens = (input, cached, output) => ({ type: "token_count", info: { total_token_usage: { input_tokens: input, cached_input_tokens: cached, cache_write_input_tokens: 0, output_tokens: output } } });

// A home with a Codex home (~/.codex-api) holding one helper thread, and a run with state.json.
function fixture() {
  const home = mkdtempSync(join(tmpdir(), "cc-stats-"));
  const codex = join(home, ".codex-api"), run = join(home, "repo/.cc-dispatch/dev-20261108-x");
  mkdirSync(join(codex, "sessions"), { recursive: true });
  mkdirSync(join(run, "agents/T1"), { recursive: true });
  const scripts = join(home, ".claude/skills/cc-herdr-dispatch-dev/shared/scripts");
  mkdirSync(join(scripts, "migrations"), { recursive: true });
  writeFileSync(join(scripts, "hd_dispatch.py"), "raise RuntimeError('must not execute hd_dispatch.py')\n");
  writeFileSync(join(scripts, "migrations/LATEST"), "3\n");
  writeFileSync(join(home, "repo/.cc-dispatch/format.json"), '{"format":3}\n');
  const log = join(codex, "sessions/rollout-a.jsonl");
  writeFileSync(log,
    line("2026-11-08T03:00:00Z", "session_meta", { cwd: "/wt/T1" }) +
    line("2026-11-08T03:00:01Z", "turn_context", { model: "gpt-6.1-sol" }) +
    line("2026-11-08T03:00:02Z", "response_item", { type: "function_call", name: "exec_command", arguments: "{}" }) +
    line("2026-11-08T03:00:03Z", "response_item", { type: "custom_tool_call", name: "apply_patch", input: "*** Begin Patch\n*** Update File: /wt/T1/a.js\n*** Add File: /wt/T1/b.js\n*** End Patch" }) +
    line("2026-11-08T03:00:04Z", "event_msg", tokens(1_000_000, 800_000, 10_000)));
  const db = join(codex, "state_5.sqlite");
  execFileSync("sqlite3", [db, `create table threads (id text, rollout_path text, created_at integer, first_user_message text);
    insert into threads values ('a', '${log}', 1, '<hc>…</hc>\n\n读取任务文件 ${run}/agents/T1/task-1.md，按其中要求完成。');
    insert into threads values ('b', '/nowhere.jsonl', 2, 'something else');`]);
  writeFileSync(join(run, "state.json"), JSON.stringify({ tasks: { T1: { status: "merged" }, T2: { status: "running" }, T3: { status: "parked", parked_why: "superseded", by: "T2", note: "n" }, "T2-check-r1": { status: "accepting" }, T4: { status: "pending", depends_on: ["T2"] } }, finished: 1790000000, pending_decisions: { db: "which PG", obj: { a: 1 } } }));
  const r = { dir: run, live: false, startedAt: Date.parse("2026-11-08T02:59:00Z"), calls: [{ key: `${run}#T1`, agentDir: `${run}/agents/T1` }] };
  return { home, log, run, r };
}

const stats = (home, req) => JSON.parse(execFileSync("python3", ["-I", "-c", STATS_PY, JSON.stringify(req)], {
  encoding: "utf8", env: { ...process.env, HOME: home, CODEX_HOME: "", CC_HD_HOME: join(home, "hd") },
}));

test("stats script: skips every incompatible repository before reading calls or state", () => {
  const { home, run, r } = fixture();
  try {
    const runs = [r];
    for (const [name, format] of [
      ["outdated", '{"format":2}'], ["legacy", undefined], ["newer", '{"format":4}'],
      ["broken", "{broken"], ["boolean", '{"format":true}'], ["negative", '{"format":-1}'],
      ["fraction", '{"format":1.5}'], ["float", '{"format":3.0}'], ["array", "[]"],
      ["migrating", '{"format":3}'], ["old-tree", '{"format":3}'],
    ]) {
      const root = join(home, name, ".cc-dispatch"), dir = join(root, "dev-one"), agentDir = join(dir, "agents/T1");
      mkdirSync(agentDir, { recursive: true });
      if (format !== undefined) writeFileSync(join(root, "format.json"), format);
      if (name === "migrating") mkdirSync(root + ".migrating");
      if (name === "old-tree") mkdirSync(root + ".old");
      writeFileSync(join(dir, "state.json"), JSON.stringify({ tasks: { T1: { status: "merged" } }, finished: 1, pending_decisions: { bad: "skip" } }));
      writeFileSync(join(agentDir, "events.jsonl"), JSON.stringify({ ev: "codex", commands: 99, files: 99 }) + "\n");
      runs.push({ dir, calls: [{ key: `${dir}#T1`, agentDir }] });
    }
    const output = stats(home, statsRequest(runs));
    assert.deepEqual(Object.keys(output.calls), [`${run}#T1`]);
    assert.deepEqual(Object.keys(output.runs), [run]);
    assert.deepEqual(Object.keys(output.finished), [run]);
    assert.deepEqual(Object.keys(output.pending), [run]);
  } finally { rmSync(home, { recursive: true, force: true }); }
});

test("stats script: compares whitespace JSON against the target installation's LATEST", () => {
  const { home, run, r } = fixture();
  try {
    writeFileSync(join(home, ".claude/skills/cc-herdr-dispatch-dev/shared/scripts/migrations/LATEST"), " 7\t\r\n");
    assert.deepEqual(stats(home, statsRequest([r])), { calls: {}, runs: {}, finished: {}, pending: {} });
    writeFileSync(join(home, "repo/.cc-dispatch/format.json"), '{\n\t"format" : 7\r\n}\n');
    const output = stats(home, statsRequest([r]));
    assert.deepEqual(Object.keys(output.calls), [`${run}#T1`]);
    assert.equal(output.runs[run].status.T1, "merged");
  } finally { rmSync(home, { recursive: true, force: true }); }
});

test("stats script: skips business data when installed LATEST is missing or malformed", () => {
  const { home, r } = fixture();
  try {
    const path = join(home, ".claude/skills/cc-herdr-dispatch-dev/shared/scripts/migrations/LATEST");
    for (const latest of ["bad", null]) {
      if (latest === null) rmSync(path);
      else writeFileSync(path, latest);
      assert.deepEqual(stats(home, statsRequest([r])), { calls: {}, runs: {}, finished: {}, pending: {} });
    }
  } finally { rmSync(home, { recursive: true, force: true }); }
});

test("stats script: finds the helper's thread by its task file and totals its log", () => {
  const { home, run, r } = fixture();
  const out = stats(home, statsRequest([r]));
  const s = out.calls[`${run}#T1`];
  assert.deepEqual(s.tokens, { input: 1_000_000, cached: 800_000, cache_write: 0, output: 10_000 });
  assert.equal(s.model, "gpt-6.1-sol");
  assert.equal(s.commands, 1);
  assert.equal(s.files, 2);
  assert.equal(s.sessions, 1);
  assert.deepEqual(out.runs[run].status, { T1: "merged", T2: "running", T3: "parked", T4: "pending" });
  assert.equal(out.runs[run].checks, 1);
  assert.deepEqual(out.runs[run].cards.T3, { status: "parked", parked_why: "superseded", by: "T2", note: "n" });
  assert.deepEqual(out.runs[run].cards.T4.depends_on, ["T2"]);
  assert.deepEqual(out.finished, { [run]: 1790000000 });
  assert.deepEqual(out.pending, { [run]: { db: "which PG", obj: "{\"a\": 1}" } });
});

test("stats script: reads only what was appended, and a half-written line waits", () => {
  const { home, log, run, r } = fixture();
  stats(home, statsRequest([r]));
  appendFileSync(log, line("2026-11-08T03:05:00Z", "response_item", { type: "function_call", name: "exec_command", arguments: "{}" }) + '{"timestamp":"2026-11-08T03:06');
  let s = stats(home, statsRequest([r])).calls[`${run}#T1`];
  assert.equal(s.commands, 2);
  appendFileSync(log, `:00Z","type":"event_msg","payload":${JSON.stringify(tokens(3_000_000, 2_500_000, 30_000))}}\n`);
  s = stats(home, statsRequest([r])).calls[`${run}#T1`];
  assert.equal(s.commands, 2);
  assert.equal(s.tokens.input, 3_000_000);
  assert.equal(s.last, Date.parse("2026-11-08T03:06:00Z"));
  const cache = JSON.parse(readFileSync(join(home, "hd/.panel-stats.json"), "utf8"));
  assert.ok(cache.logs[log].off > 0);
});

test("stats script: a closed helper's codex event stands in for its logs; a live one's names its rollouts", () => {
  const { home, log, run, r } = fixture();
  const snap = { t: 1, ev: "codex", round: 1, model: "m", tokens: { input: 5, cached: 4, cache_write: 0, output: 1 },
    commands: 7, files: 3, first: 1, last: 2, sessions: 1, rollouts: [log] };
  writeFileSync(join(run, "agents/T1/events.jsonl"), JSON.stringify({ t: 0, ev: "dispatch", round: 1 }) + "\n" + JSON.stringify(snap) + "\n");
  let s = stats(home, statsRequest([r])).calls[`${run}#T1`];
  assert.deepEqual(s, { tokens: snap.tokens, model: "m", commands: 7, files: 3, first: 1, last: 2, sessions: 1 });
  execFileSync("sqlite3", [join(home, ".codex-api/state_5.sqlite"), "delete from threads"]);
  const live = { ...r, live: true, calls: [{ ...r.calls[0], state: "live" }] };
  s = stats(home, statsRequest([live])).calls[`${run}#T1`];
  assert.equal(s.commands, 1);
  assert.equal(s.tokens.input, 1_000_000);
});

// A Claude Code transcript: one message logged twice (two content blocks, same usage), one more after.
function claudeTranscript(home, session, cwd) {
  const dir = join(home, ".claude/projects", cwd.replace(/[^A-Za-z0-9]/g, "-"));
  mkdirSync(dir, { recursive: true });
  const usage = (i, r, w, o) => ({ input_tokens: i, cache_read_input_tokens: r, cache_creation_input_tokens: w, output_tokens: o });
  const msg = (ts, id, content, u) => JSON.stringify({ type: "assistant", timestamp: ts, message: { id, model: "claude-opus-5-5", content, usage: u } }) + "\n";
  const path = join(dir, `${session}.jsonl`);
  writeFileSync(path,
    JSON.stringify({ type: "user", message: { role: "user", content: "读取任务文件" } }) + "\n" +
    msg("2026-11-08T04:00:00Z", "m1", [{ type: "text", text: "ok" }], usage(10, 100, 50, 5)) +
    msg("2026-11-08T04:00:01Z", "m1", [{ type: "tool_use", name: "Bash", input: { command: "ls" } }], usage(10, 100, 50, 5)) +
    msg("2026-11-08T04:00:05Z", "m2", [{ type: "tool_use", name: "Edit", input: { file_path: "/wt/T1/a.js" } }], usage(2, 200, 0, 7)));
  return { path, msg, usage };
}

test("stats script: a handover voids the codex event; Claude Code transcripts count once per message", () => {
  const { home, log, run, r } = fixture();
  const snap = { t: 1, ev: "codex", round: 1, model: "m", tokens: { input: 5, cached: 4, cache_write: 0, output: 1 },
    commands: 7, files: 3, first: 1, last: 2, sessions: 1, rollouts: [log] };
  writeFileSync(join(run, "agents/T1/events.jsonl"), [snap, { t: 3, ev: "handover", round: 2, frm: "codex", to: "claude" }]
    .map((e) => JSON.stringify(e)).join("\n") + "\n");
  const { path, msg, usage } = claudeTranscript(home, "s-1", "/wt/T1");
  const call = { ...r.calls[0], state: "live", claudeSessions: ["s-1"], workdir: "/wt/T1" };
  let s = stats(home, statsRequest([{ ...r, live: true, calls: [call] }])).calls[`${run}#T1`];
  // Codex's log (found again by its task file) plus the transcript: 160+5 and 202+7.
  assert.deepEqual(s.tokens, { input: 1_000_000 + 160 + 202, cached: 800_000 + 300, cache_write: 50, output: 10_000 + 12 });
  assert.equal(s.commands, 2);
  assert.equal(s.files, 2); // a.js in both, b.js from Codex
  assert.equal(s.sessions, 2);
  assert.equal(s.model, "claude-opus-5-5");
  // The same message again in the next read counts once; a new one adds.
  appendFileSync(path, msg("2026-11-08T04:00:06Z", "m2", [{ type: "text", text: "done" }], usage(2, 200, 0, 9))
    + msg("2026-11-08T04:00:09Z", "m3", [], usage(1, 0, 0, 1)));
  s = stats(home, statsRequest([{ ...r, live: true, calls: [call] }])).calls[`${run}#T1`];
  assert.equal(s.tokens.output, 10_000 + 5 + 9 + 1);
  assert.equal(s.tokens.input, 1_000_000 + 160 + 202 + 1);
});

test("stats script: no thread, no tokens", () => {
  const { home, run, r } = fixture();
  const other = { ...r, calls: [{ key: `${run}#T9`, agentDir: `${run}/agents/T9` }] };
  const s = stats(home, statsRequest([other])).calls[`${run}#T9`];
  assert.equal(s.tokens, null);
  assert.equal(s.commands, 0);
});

test("runTotals: split tokens, totals, elapsed", () => {
  const run = { live: false, startedAt: 1000, calls: [{ key: "a" }, { key: "b" }, { key: "c" }] };
  const calls = {
    a: { tokens: { input: 100, cached: 60, cache_write: 0, output: 5 }, commands: 3, files: 2, last: 61_000 },
    b: { tokens: { input: 50, cached: 10, cache_write: 0, output: 5 }, commands: 1, files: 0, last: 5000 },
  };
  const t = runTotals(run, calls, { total: 3, merged: 1, parked: 0 });
  assert.deepEqual(t.tokens, { cached: 70, fresh: 80, output: 10, total: 160 });
  assert.equal(t.commands, 4);
  assert.equal(t.files, 2);
  assert.equal(t.elapsed, 60_000);
  assert.deepEqual(t.cards, { total: 3, merged: 1, parked: 0 });
  assert.equal(runTotals({ ...run, live: true }, calls, null, 31_000).elapsed, 30_000);
  assert.equal(runTotals(run, {}, null).known, false);
});

test("topicTotals deduplicates calls and runs, merges card identities and unions overlapping intervals", () => {
  const a = { dir: "/a", live: false, startedAt: 1000, calls: [{ key: "shared" }, { key: "a" }] };
  const b = { dir: "/b", live: false, startedAt: 4000, calls: [{ key: "shared" }, { key: "b" }] };
  const c = { dir: "/c", live: false, startedAt: 12000, calls: [{ key: "c" }] };
  const stats = {
    calls: {
      shared: { tokens: { input: 100, cached: 50, cache_write: 0, output: 5 }, commands: 2, files: 1, last: 5000 },
      a: { commands: 3, files: 2, last: 6000 },
      b: { tokens: { input: 20, cached: 5, cache_write: 0, output: 2 }, commands: 1, files: 1, last: 9000 },
      c: { commands: 4, files: 1, last: 15000 },
    },
    runs: {
      "/a": { status: { T1: "merged" }, cards: { T1: { status: "merged" } }, checks: 1 },
      "/b": { status: { T1: "pending" }, cards: { T1: { status: "pending" } }, checks: 2 },
    },
  };
  const totals = topicTotals(stats, { runs: [a, b, a, c] });
  assert.deepEqual(totals.tokens, { cached: 55, fresh: 65, output: 7, total: 127 });
  assert.deepEqual([totals.commands, totals.files, totals.known, totals.elapsed], [10, 5, true, 11000]);
  assert.deepEqual(totals.cards.status, { "/a#T1": "merged", "/b#T1": "pending" });
  assert.equal(totals.cards.cards["/b#T1"].status, "pending");
  assert.equal(totals.cards.checks, 3);
  assert.equal(a.calls.length, 2);
});

test("topicTotals handles a draft, unknown statistics, contained intervals and live runs", () => {
  const empty = { tokens: null, commands: 0, files: 0, elapsed: null, cards: null, known: false };
  assert.deepEqual(topicTotals({}, { runs: [] }), empty);
  assert.deepEqual(topicTotals({}, { runs: [{ dir: "/a", calls: [] }] }), empty);
  const stats = { calls: { a: { first: 1000, last: 10000 }, b: { first: 3000, last: 4000 } } };
  assert.equal(topicTotals(stats, { runs: [
    { dir: "/a", calls: [{ key: "a" }] }, { dir: "/b", calls: [{ key: "b" }] },
  ] }).elapsed, 9000);
  const before = Date.now(), live = topicTotals({}, { runs: [{ dir: "/live", calls: [], live: true, startedAt: before - 1000 }] });
  assert.ok(live.elapsed >= 1000 && live.elapsed <= Date.now() - before + 1000);
});

test("formatting", () => {
  assert.equal(fmtTok(144_600_000), "144.6M");
  assert.equal(fmtTok(9_400), "9.4K");
  assert.equal(fmtTok(812), "812");
  assert.equal(fmtDur(33_060_000), "9h11m");
  assert.equal(fmtDur(240_000), "4m");
  assert.equal(fmtDur(35_000), "35s");
  assert.equal(callSpend({ tokens: { input: 13_000_000, cached: 0, cache_write: 0, output: 500_000 }, commands: 101, files: 1 }), "13.5M tok · 101 条命令 · 1 个文件");
  assert.equal(callSpend(null), "");
});

// pending_decisions in every shape an agent writes: the panel's two readers (model.js pendingMap for "等你",
// stats.js for the list under 需要你处理) and hd_dispatch.py (ask --list / --resolve) must give the same keys,
// or a Task shows 等你 with nothing to answer.
test("pending_decisions: model.js, stats.js and hd_dispatch.py read every shape with the same keys", async () => {
  const { pendingMap } = await import("../cc-dispatch/mods/cc-dispatch/model.js");
  const shapes = [
    { db: "which PG" },
    ["选 A 还是 B？\n细节", "要不要扩大范围", "选 A 还是 B？\n另一个", "", null],
    [{ id: "pick", question: "用哪个方案", options: [{ key: "a", label: "A" }] }, { title: "保留旧接口吗" }, { key: 7, text: "x" }, { options: [] }, { id: true, question: "布尔 id" }],
    "等你确认：要不要上线",
    "   ",
    42,
  ];
  const hd = join(import.meta.dirname, "../../shared/scripts/hd_dispatch.py");
  for (const v of shapes) {
    const { home, run, r } = fixture();
    writeFileSync(join(run, "state.json"), JSON.stringify({ pending_decisions: v }));
    const fromStats = Object.keys(stats(home, statsRequest([r])).pending[run] ?? {});
    const fromHd = JSON.parse(execFileSync("python3", ["-c",
      "import importlib.util,json,sys;s=importlib.util.spec_from_file_location('hd',sys.argv[1]);m=importlib.util.module_from_spec(s);s.loader.exec_module(m);print(json.dumps(list(m.pending_decisions({'pending_decisions':json.loads(sys.argv[2])}))))",
      hd, JSON.stringify(v)], { encoding: "utf8" }));
    const fromModel = Object.keys(pendingMap(v)).sort();
    assert.deepEqual(fromStats.sort(), fromModel, JSON.stringify(v));
    assert.deepEqual(fromHd.sort(), fromModel, JSON.stringify(v));
  }
  assert.deepEqual(Object.keys(pendingMap(shapes[1])), ["选 A 还是 B？", "要不要扩大范围", "选 A 还是 B？·3"]);
  assert.deepEqual(Object.keys(pendingMap(shapes[2])).sort(), ["4", "7", "pick", "保留旧接口吗", "布尔 id"]);
});
