import { after, test } from "node:test";
import assert from "node:assert/strict";
import { execFileSync, spawnSync } from "node:child_process";
import { mkdtempSync, mkdirSync, writeFileSync, readFileSync, existsSync, realpathSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { findRepo, knownRoots, loadRuns, loadReport, loadTask, loadDiff, earlierReports, handOver, topicCmd, loadSummary, loadOwnerDraft, loadHandoffPrompt } from "../cc-dispatch/mods/cc-dispatch/loader.js";
import { TOPIC_SCRIPT, topicRepo, topicKey, findTopic } from "../cc-dispatch/mods/cc-dispatch/model.js";

const metaDefaults = {
  card: null, mode: "", effort: "", round: 1, address: null, parent: null, session: null,
  space: null, claude_cwd: null, dispatcher_agent: null, mains: [], title: "", dir: "",
  workdir: "", report: "", schema: "", started_at: 0, hd: null, agent: "codex",
  claude_sessions: [], tidied: null, acked: null, role: null, model: null, fallback: null,
  open: true, failure: null, tidy_failed: null,
};

const latest = readFileSync(new URL("../../shared/scripts/migrations/LATEST", import.meta.url), "utf8");
const panelHome = realpathSync(mkdtempSync(join(tmpdir(), "ccd-panel-home-")));
const panelScripts = join(panelHome, ".claude/skills/cc-herdr-dispatch-dev/shared/scripts");
mkdirSync(join(panelScripts, "migrations"), { recursive: true });
writeFileSync(join(panelScripts, "hd_dispatch.py"), "raise RuntimeError('must not execute hd_dispatch.py')\n");
writeFileSync(join(panelScripts, "migrations/LATEST"), latest);
after(() => rmSync(panelHome, { recursive: true, force: true }));

// The same I/O main.js gives the loader, on a real shell.
const io = {
  sh: async (script, args = []) => {
    const r = spawnSync("sh", ["-c", script, "cc-dispatch-panel", ...args], { encoding: "utf8", env: { ...process.env, HOME: panelHome } });
    return { code: r.status, stdout: r.stdout, stderr: r.stderr };
  },
  readText: async (p) => (existsSync(p) ? readFileSync(p, "utf8") : null),
};

test("owner input ignores dim suggestions while preserving typed drafts and unknown screens", async () => {
  const root = realpathSync(mkdtempSync(join(tmpdir(), "cc-owner-input-")));
  const bin = join(root, "bin"), state = join(root, "hc.json");
  mkdirSync(bin);
  const fake = new URL("../../shared/tests/fake_hc.py", import.meta.url).pathname;
  const hd = new URL("../../shared/scripts/hd_dispatch.py", import.meta.url).pathname;
  writeFileSync(join(bin, "hc"), `#!/bin/sh\nexec python3 '${fake}' "$@"\n`, { mode: 0o755 });
  const sh = async (script, args) => {
    const argv = [...args];
    if (argv[0] === "") argv[0] = hd;
    const r = spawnSync("sh", ["-c", script.replace("export PATH", 'PATH="$CC_TEST_BIN:$PATH"; export PATH'), "_", ...argv], { encoding: "utf8",
      env: { ...process.env, CC_TEST_BIN: bin, FAKE_HC: state, PYTHONDONTWRITEBYTECODE: "1" } });
    return { code: r.status, stdout: r.stdout, stderr: r.stderr };
  };
  for (const [screen, styled, expected] of [
    ["\u276f suggest next step", "\u276f \u001b[2msuggest next step\u001b[22m", false],
    ["\u276f draft", "\u276f draft", true],
    ["\u276f draft suggestion", "\u276f draft\u001b[2m suggestion\u001b[22m", true],
    ["\u276f ", "\u276f ", false],
    ["\u276f earlier message\nreply\n\u276f ", "\u276f ", false],
    ["\u276f \nreply\n\u276f draft", "\u276f draft", true],
    ["unrecognized screen", "unrecognized screen", null],
  ]) {
    writeFileSync(state, JSON.stringify({ terminals: {
      owner: { address: "t1", state: "live", status: "idle", app: "claude-code", argv: ["claude"], screen, styled },
    }, calls: [] }));
    assert.equal(await loadOwnerDraft({ sh }, { terminal: "t1", agent: "claude" }), expected, styled);
    const calls = JSON.parse(readFileSync(state, "utf8")).calls;
    assert.ok(calls.every(([command]) => ["get", "read", "attach"].includes(command)), "input inspection remains read only");
  }
});

function fixture(topicId = "topic-a") {
  const repo = realpathSync(mkdtempSync(join(tmpdir(), "ccd-")));
  execFileSync("git", ["init", "-q", repo]);
  const run = join(repo, ".cc-dispatch", "review-0107");
  const agent = join(run, "agents", "a");
  mkdirSync(agent, { recursive: true });
  writeFileSync(join(repo, ".cc-dispatch/format.json"), JSON.stringify({ format: Number(latest) }) + "\n");
  const topic = join(repo, ".cc-dispatch/topics", topicId);
  mkdirSync(topic, { recursive: true });
  writeFileSync(join(topic, "topic.json"), JSON.stringify({ id: topicId, tasks: { k1: { run: "review-0107", kind: "review" } } }));
  writeFileSync(join(topic, "backlog.json"), JSON.stringify({ items: [] }));
  writeFileSync(join(run, "state.json"), JSON.stringify({ topic: topicId, task: "k1" }));
  const report = join(repo, "report.json");
  writeFileSync(join(agent, "meta.json"), JSON.stringify({ ...metaDefaults, call: "a", name: "review-a", mode: "read", effort: "high",
    dir: repo, round: 2, report, agent_dir: agent, started_at: 1, report_check: "ok" }));
  writeFileSync(join(agent, "task-2.md"), "# 任务 a（第 2 轮）\n");
  writeFileSync(report, '{"ok":true}');
  writeFileSync(join(repo, "report.r1.json"), "{}");
  return { repo, run };
}

test("findRepo gives the git top level, or the folder", async () => {
  const { repo } = fixture();
  mkdirSync(join(repo, "sub"));
  assert.equal(await findRepo(io, join(repo, "sub")), repo);
  const plain = realpathSync(mkdtempSync(join(tmpdir(), "ccd-plain-")));
  assert.equal(await findRepo(io, plain), plain);
  assert.equal(await findRepo(io, ""), null);
});

test("loadRuns reads the repo's runs and the ones live helpers point at", async () => {
  const { repo, run } = fixture();
  const other = fixture();
  const { runs, error } = await loadRuns(io, repo, [{ address: "t5", state: "live", status: "working", name: "review-a",
    labels: { "cc.dir": other.run } }]);
  assert.equal(error, null);
  assert.deepEqual(runs.map((r) => r.dir).sort(), [run, other.run].sort());
  const empty = realpathSync(mkdtempSync(join(tmpdir(), "ccd-empty-")));
  assert.deepEqual((await loadRuns(io, empty, [])).runs, []);
});

test("loadRuns preserves same Topic IDs and run basenames across repositories", async () => {
  const repos = [fixture("A"), fixture("A")];
  for (const [index, { repo, run }] of repos.entries()) {
    writeFileSync(join(run, "state.json"), JSON.stringify(index ? { finished: 8 } : { title: "First" }));
    writeFileSync(join(run, "control.json"), JSON.stringify({ state: index ? "stopped" : "paused" }));
    mkdirSync(join(repo, ".cc-dispatch/messages"));
    for (const id of ["A", "B"]) {
      const dir = join(repo, ".cc-dispatch/topics", id);
      mkdirSync(dir, { recursive: true });
      writeFileSync(join(dir, "topic.json"), JSON.stringify({ id, title: `${repo}:${id}`,
        tasks: id === "A" ? { k1: { run: "review-0107" } } : {} }));
      writeFileSync(join(dir, "backlog.json"), JSON.stringify({ items: [{ id: "b1", text: `${repo}:${id}` }] }));
      writeFileSync(join(dir, "approvals.json"), JSON.stringify({ next: 2, items: [{
        id: "a1", from: { topic: id === "A" ? "B" : "A" }, op: "task-edit", args: { task: "k1" },
        state: "open", summary: `${repo}:${id}`, reason: "", created: 1,
      }] }));
      writeFileSync(join(repo, ".cc-dispatch/messages", `${id}.summary.json`),
        JSON.stringify({ unacked: index + 1, open_in: index + 2 }));
    }
  }
  const loaded = await loadRuns(io, repos[0].repo, [], [join(repos[1].repo, ".cc-dispatch")]);
  assert.equal(loaded.error, null);
  assert.equal(loaded.runs.length, 2);
  assert.equal(loaded.topics.length, 4);
  assert.equal(new Set(loaded.topics.map((topic) => topicKey(topic))).size, 4);
  for (const [index, { repo, run }] of repos.entries()) {
    const topic = findTopic(loaded.topics, "A", repo);
    assert.equal(topicRepo(topic), repo);
    assert.equal(topic.tasks[0].run.dir, run);
    assert.equal(topic.tasks[0].group, index ? "done" : "you");
    assert.equal(topic.backlog[0].text, `${repo}:A`);
    assert.equal(topic.approvals.open[0].summary, `${repo}:A`);
    assert.equal(topic.messages.unacked, index + 1);
    assert.equal(findTopic(loaded.topics, "B", repo).messages.openIn, index + 2);
  }
});

test("the panel reads every repository hd_dispatch.py listed that still has run folders", async () => {
  const { repo, run } = fixture();
  const gone = realpathSync(mkdtempSync(join(tmpdir(), "ccd-gone-")));
  const list = join(realpathSync(mkdtempSync(join(tmpdir(), "ccd-repos-"))), "repos");
  writeFileSync(list, `${repo}\n${gone}\n${join(gone, "missing")}\n`);
  const saved = process.env.CC_DISPATCH_REPOS;
  process.env.CC_DISPATCH_REPOS = list;
  try {
    const known = await knownRoots(io);
    assert.deepEqual(known, [join(repo, ".cc-dispatch")]);
    const elsewhere = realpathSync(mkdtempSync(join(tmpdir(), "ccd-elsewhere-")));
    assert.deepEqual((await loadRuns(io, elsewhere, [], known)).runs.map((r) => r.dir), [run], "别的仓库里记下的运行也读进来");
    process.env.CC_DISPATCH_REPOS = join(gone, "none");
    assert.deepEqual(await knownRoots(io), []);
  } finally {
    if (saved == null) delete process.env.CC_DISPATCH_REPOS; else process.env.CC_DISPATCH_REPOS = saved;
  }
});

test("report, task, earlier rounds and diff", async () => {
  const { repo } = fixture();
  const { runs } = await loadRuns(io, repo, []);
  const c = runs[0].calls[0];
  assert.deepEqual(await loadReport(io, c), { text: '{\n  "ok": true\n}', exists: true, path: c.reportPath });
  assert.deepEqual(await loadReport(io, { ...c, reportPath: join(repo, "none.json") }), { text: null, exists: false, path: null });
  assert.match(await loadTask(io, c), /第 2 轮/);
  assert.deepEqual(await earlierReports(io, c), [join(repo, "report.r1.json")]);
});

test("reports gone from /tmp are read from the run folder's copies", async () => {
  const { repo } = fixture();
  const c = (await loadRuns(io, repo, [])).runs[0].calls[0];
  const gone = { ...c, reportPath: join(repo, "gone", "report.json") };
  writeFileSync(join(c.agentDir, "report-r2.json"), '{"kept":1}');
  writeFileSync(join(c.agentDir, "report-r1.json"), "{}");
  assert.deepEqual(await loadReport(io, gone), { text: '{\n  "kept": 1\n}', exists: true, path: join(c.agentDir, "report-r2.json") });
  assert.deepEqual(await earlierReports(io, gone), [join(c.agentDir, "report-r1.json")]);
  assert.deepEqual(await earlierReports(io, c), [join(repo, "report.r1.json")]);
  writeFileSync(join(repo, "new.txt"), "x");
  assert.match(await loadDiff(io, c), /\?\? new\.txt/);
});

test("handoff prompts prefer the batch file and retain legacy run prompts without a batch", async () => {
  const { run } = fixture(), batch = join(run, "..", "handoffs", "panel batch");
  const legacy = join(run, "prompt.md"), batchFile = join(batch, "prompt.md");
  const prompt = "  Batch prompt with its original whitespace.\n";
  mkdirSync(batch, { recursive: true });
  writeFileSync(legacy, "Legacy run prompt\n");
  writeFileSync(batchFile, prompt);
  assert.equal(await loadHandoffPrompt(io, { control: { batch, prompt: legacy } }), prompt);
  assert.equal(await loadHandoffPrompt(io, { control: { batch } }), prompt);
  assert.equal(await loadHandoffPrompt(io, { control: { prompt: legacy } }), "Legacy run prompt\n");
  assert.equal(await loadHandoffPrompt(io, { control: { batch: join(batch, "missing"), prompt: legacy } }), null);
  assert.equal(await loadHandoffPrompt(io, { control: {} }), null);
});

test("loadRuns carries Topic release and run batch metadata through disk scanning", async () => {
  const { repo, run } = fixture(), dir = join(repo, ".cc-dispatch/topics/topic-a");
  const batch = join(repo, ".cc-dispatch/handoffs/panel"), release = { batch, by: "t1", at: 200, via: "panel", notes: null };
  mkdirSync(dir, { recursive: true });
  writeFileSync(join(dir, "topic.json"), JSON.stringify({
    id: "topic-a", release, tasks: { k1: { run: "review-0107" } },
  }));
  writeFileSync(join(run, "control.json"), JSON.stringify({ state: "handoff", batch, owner: "t1" }));
  const loaded = await loadRuns(io, repo, []);
  assert.deepEqual(loaded.topics[0].release, release);
  assert.equal(loaded.topics[0].updatedAt, 200000);
  assert.equal(loaded.runs[0].control.batch, batch);
});

test("handOver runs hd_dispatch.py handover in the background and logs beside the call", async () => {
  const home = mkdtempSync(join(tmpdir(), "cc-handover-"));
  const bin = join(home, "bin"), run = join(home, "run");
  mkdirSync(bin); mkdirSync(join(run, "agents/T1"), { recursive: true });
  writeFileSync(join(bin, "hc"), "#!/bin/sh\n", { mode: 0o755 });
  const hd = join(home, "hd_dispatch.py");
  writeFileSync(hd, "import sys, json\nprint(json.dumps(sys.argv[1:]))\n");
  const sh = async (script, args) => {
    const r = spawnSync("sh", ["-c", script, "sh", ...args], { encoding: "utf8", env: { ...process.env, HOME: home, PATH: `${bin}:${process.env.PATH}` } });
    return { code: r.status, stdout: r.stdout, stderr: r.stderr };
  };
  const r = await handOver({ sh }, { dir: run, hd }, { call: "T1" }, "claude");
  assert.ok(r.ok, r.text);
  const log = join(run, "agents/T1/handover.log");
  for (let i = 0; i < 50 && !(existsSync(log) && readFileSync(log, "utf8")); i++) await new Promise((ok) => setTimeout(ok, 50));
  assert.deepEqual(JSON.parse(readFileSync(log, "utf8")), ["handover", "--run", run, "--call", "T1", "--to", "claude", "--why", "manual", "--notify"]);
});

test("loadRuns scans Topic drafts, bound runs without helpers and corrupt files without losing old runs", async () => {
  const { repo, run } = fixture();
  const dir = join(repo, ".cc-dispatch/topics/topic-a"), draft = join(repo, ".cc-dispatch/topics/draft");
  const stateRun = join(repo, ".cc-dispatch/test-child"), broken = join(repo, ".cc-dispatch/dev-broken");
  for (const path of [dir, draft, stateRun, broken]) mkdirSync(path, { recursive: true });
  writeFileSync(join(dir, "topic.json"), JSON.stringify({
    id: "topic-a", title: "Parent", created_at: 1, tasks: {
      k1: { title: "Parent", kind: "review", run: "review-0107" },
      k2: { title: "Child", kind: "test", run: "test-child", parent_task: "k1" },
    },
  }));
  writeFileSync(join(dir, "backlog.json"), JSON.stringify({ items: [{ id: "b1", text: "Idea", created_at: 3 }] }));
  writeFileSync(join(draft, "topic.json"), JSON.stringify({ id: "draft", title: "Draft", created_at: 2, tasks: {} }));
  writeFileSync(join(draft, "backlog.json"), "{broken");
  writeFileSync(join(run, "state.json"), JSON.stringify({ topic: "topic-a", task: "k1", finished: 5 }));
  writeFileSync(join(stateRun, "state.json"), JSON.stringify({ topic: "topic-a", task: "k2" }));
  writeFileSync(join(broken, "state.json"), "{broken");
  mkdirSync(join(repo, ".cc-dispatch/topics/broken"));
  writeFileSync(join(repo, ".cc-dispatch/topics/broken/topic.json"), "{broken");
  const loaded = await loadRuns(io, repo, []);
  assert.equal(loaded.error, null);
  assert.deepEqual(loaded.runs.map((r) => r.dir).sort(), [run, stateRun].sort());
  assert.deepEqual(loaded.states[run], { topic: "topic-a", task: "k1", finished: 5 });
  assert.deepEqual(loaded.topics.map((t) => t.id).sort(), ["draft", "topic-a"]);
  const topic = loaded.topics.find((t) => t.id === "topic-a");
  assert.equal(topic.tasks[0].group, "done");
  assert.equal(topic.tasks[1].run.dir, stateRun);
  assert.equal(topic.tasks[1].group, "active");
  assert.equal(topic.backlog[0].createdAt, 3000);
  assert.deepEqual(loaded.topics.find((t) => t.id === "draft").backlog, []);
});

test("loadRuns exposes consistent Topic data when no roots exist or scanning fails", async () => {
  assert.deepEqual(await loadRuns(io, null, []), { runs: [], topics: [], states: {}, formats: {}, error: null });
  const failed = await loadRuns({ sh: async () => ({ code: 1, stdout: "", stderr: "failed" }) }, "/repo", []);
  assert.deepEqual(failed, { runs: [], topics: [], states: {}, formats: {}, error: "failed" });
});

test("topicCmd passes each literal argument to sh and returns command output and code", async () => {
  const args = ["topic", "task-add", "--title", '中文\n"quoted" \'single\' $(touch /nope) `echo nope`', "--detail", "a\nb"];
  const calls = [];
  const r = await topicCmd({ sh: async (...call) => {
    calls.push(call);
    return { code: 3, stdout: "reason\n", stderr: "FAILURE=TOPIC_PAUSED\n" };
  } }, "/path with spaces/hd.py", args);
  assert.deepEqual(calls, [[TOPIC_SCRIPT, ["/path with spaces/hd.py", ...args]]]);
  assert.deepEqual(r, { ok: false, out: "reason\n\nFAILURE=TOPIC_PAUSED", code: 3 });
});

test("topicCmd's real shell preserves Chinese, multiline, quotes, substitutions and backticks as argv", async () => {
  const home = mkdtempSync(join(tmpdir(), "cc-topic-argv-"));
  const hd = join(home, "hd dispatch.py"), marker = join(home, "injected");
  writeFileSync(hd, "import json, sys\nprint(json.dumps(sys.argv[1:], ensure_ascii=False))\n");
  const text = `中文\n"double" 'single' $(touch "${marker}") \`touch "${marker}"\` \\ literal`;
  const args = ["topic", "task-add", "--title", text, "--detail", `${text}\nsecond line`, "--repo", home];
  const result = await topicCmd(io, hd, args);
  assert.equal(result.ok, true, result.out);
  assert.equal(result.code, 0);
  assert.deepEqual(JSON.parse(result.out), args);
  assert.equal(existsSync(marker), false);
});

test("topicCmd finds an installed hd_dispatch.py without requiring hc", async () => {
  const home = mkdtempSync(join(tmpdir(), "cc-topic-fallback-"));
  const scripts = join(home, ".claude/skills/cc-herdr-dispatch-dev/shared/scripts");
  mkdirSync(scripts, { recursive: true });
  writeFileSync(join(scripts, "hd_dispatch.py"), "import json, sys\nprint(json.dumps(sys.argv[1:]))\n");
  const sh = async (script, args) => {
    const res = spawnSync("sh", ["-c", script, "sh", ...args], { encoding: "utf8", env: { ...process.env, HOME: home } });
    return { code: res.status, stdout: res.stdout, stderr: res.stderr };
  };
  const args = ["topic", "init", "--title", "Draft", "--repo", home];
  assert.deepEqual(JSON.parse((await topicCmd({ sh }, "/missing/hd_dispatch.py", args)).out), args);
});

test("topicCmd stop launches hd_dispatch.py through nohup in the background", async () => {
  const dir = mkdtempSync(join(tmpdir(), "cc-topic-stop-")), hd = join(dir, "hd.py"), output = join(dir, "argv.json");
  writeFileSync(hd, "import json, sys, time\nfrom pathlib import Path\ntime.sleep(0.2)\nPath(sys.argv[-1]).write_text(json.dumps(sys.argv[1:]))\n");
  const args = ["topic", "stop", "--topic", "topic-a", "--repo", output];
  const result = await topicCmd(io, hd, args);
  assert.deepEqual(result, { ok: true, out: "STOP_STARTED=1", code: 0 });
  for (let i = 0; i < 50 && !(existsSync(output) && readFileSync(output, "utf8")); i++) await new Promise((ok) => setTimeout(ok, 50));
  assert.deepEqual(JSON.parse(readFileSync(output, "utf8")), args);
});

test("loadSummary reads scanned Topic summaries including empty drafts", async () => {
  const { repo } = fixture(), dir = join(repo, ".cc-dispatch/topics/draft");
  mkdirSync(dir, { recursive: true });
  writeFileSync(join(dir, "topic.json"), JSON.stringify({ id: "draft", title: "Draft", tasks: {} }));
  writeFileSync(join(dir, "research.md"), "Do not read this for an explicit Topic");
  const { topics } = await loadRuns(io, repo, []);
  const draft = topics.find((t) => t.id === "draft");
  assert.equal(await loadSummary(io, draft), null);
  writeFileSync(join(dir, "summary.md"), "");
  assert.equal(await loadSummary(io, draft), "");
  writeFileSync(join(dir, "summary.md"), "## k1\n结论\n");
  assert.equal(await loadSummary(io, draft), "## k1\n结论\n");

});

test("the run-list dump is cut into sections by plain string search, never a pattern split", () => {
  // The panel's script runtime stalls on a pattern split over the ~1MB dump, and the list never loads.
  const src = readFileSync(new URL("../cc-dispatch/mods/cc-dispatch/model.js", import.meta.url), "utf8");
  const offenders = src.split("\n").map((line, i) => [i + 1, line]).filter(([, line]) => /\.split\(\s*(new RegExp|\/)/.test(line));
  assert.deepEqual(offenders, [], "model.js: split the dump with indexOf/split(\"<marker>\") like beforeSections, not with a RegExp");
});
