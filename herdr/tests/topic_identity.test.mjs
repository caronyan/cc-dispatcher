import assert from "node:assert/strict";
import test from "node:test";
import * as model from "../cc-dispatch/mods/cc-dispatch/model.js";
import { loadRuns } from "../cc-dispatch/mods/cc-dispatch/loader.js";

const section = (sep, path, value) => `\n${sep}${path}\n${JSON.stringify(value)}`;
const topicDump = (repo, id, tasks = {}, extra = {}) => section(model.TOPIC_SEP,
  `${repo === "/" ? "" : repo}/.cc-dispatch/topics/${id}/topic.json`, { id, title: `${repo}:${id}`, tasks, ...extra });
const record = (id, tasks = {}, extra = {}) => ({ topic: { id, tasks, ...extra }, backlog: { items: [] } });
const approval = (repo, id) => ({
  id: "a1", from: { topic: id === "A" ? "B" : "A", task: "k1", run: null },
  op: "task-edit", args: { task: "k2", add_depends: "A:k1" }, state: "open",
  summary: `${repo}:${id}`, reason: "Wait", created: 10,
});
const message = (id, extra = {}) => ({
  id, to: "A", from: { topic: "B", title: "Historical sender" }, kind: "note", text: id, at: 1,
  delivered: null, acked_at: null, answer: null, withdrawn_at: null, dropped: null, ...extra,
});

function mixedDump() {
  let head = "", topics = "", states = "", summaries = "";
  for (const [repo, factor, agent] of [["/r", 1, "codex"], ["/other", 10, "claude-code"]]) {
    for (const [id, name] of [["A", "dev-same"], ["B", "review-same"]]) {
      const dir = `${repo}/.cc-dispatch/${name}`, path = `${repo}/.cc-dispatch/topics/${id}`;
      head += section(model.CONTROL_SEP, `${dir}/control.json`, {
        state: repo === "/r" ? "running" : id === "A" ? "paused" : "stopped", owner: `${repo}-owner`,
      });
      topics += topicDump(repo, id, {
        k1: { title: `${repo}:${id}:k1`, run: name, agent, session: `${repo}:${id}`, started_at: factor },
        k2: { depends_on: [id === "A" ? "B:k1" : "A:k1"] },
      });
      topics += section(model.BACKLOG_SEP, `${path}/backlog.json`, { items: [{ id: "b1", text: `${repo}:${id}` }] });
      topics += section(model.APPROVALS_SEP, `${path}/approvals.json`, { items: [approval(repo, id)], next: 2 });
      states += section(model.STATE_SEP, `${dir}/state.json`,
        repo === "/r" && id === "A" ? { finished: 5 } : { title: `${repo}:${id}` });
      summaries += section(model.MESSAGE_SUMMARY_SEP, `${repo}/.cc-dispatch/messages/${id}.summary.json`, {
        unacked: factor, open_in: factor + 1, last_at: factor * 20,
        by_sender: { [id === "A" ? "B" : "A"]: { answers_unacked: factor + 2, open: factor + 3 } },
      });
    }
  }
  return head + topics + states + summaries;
}

test("one dump retains both repositories once and binds every run and summary to its source", () => {
  const dump = mixedDump(), raw = model.parseTopics(dump), states = model.parseStates(dump);
  assert.deepEqual(Object.keys(raw), ["/r", "/other"].flatMap((repo) =>
    ["A", "B"].map((id) => JSON.stringify([repo, id]))));
  assert.equal(raw.A, undefined);
  assert.equal(Object.values(raw).length, 4);
  assert.equal(new Set(Object.values(raw).map((entry) => entry.topic)).size, 4);
  assert.deepEqual(Object.keys(Object.values(raw)[0]).sort(), ["approvals", "backlog", "topic"]);
  const runs = model.buildRuns([], [], model.parseControls(dump), {}, {}, states, raw);
  const topics = model.buildTopics(runs, raw, states, model.parseMessageSummaries(dump));
  assert.equal(runs.length, 4);
  assert.equal(topics.length, 4);
  for (const [repo, factor, agent] of [["/r", 1, "codex"], ["/other", 10, "claude"]]) {
    for (const id of ["A", "B"]) {
      const topic = model.findTopic(topics, id, repo), task = topic.tasks[0], run = task.run;
      assert.equal(model.topicDir(topic), `${repo}/.cc-dispatch/topics/${id}`);
      assert.equal(model.topicRepo(topic), repo);
      assert.equal(model.topicKey(topic), JSON.stringify([repo, id]));
      assert.equal(run.repo, repo);
      assert.equal(task.runDir, `${repo}/.cc-dispatch/${id === "A" ? "dev-same" : "review-same"}`);
      assert.equal(run.parent, `${repo}-owner`);
      assert.equal(run.startedAt, factor * 1000);
      assert.deepEqual(run.mains, [{ agent, session: `${repo}:${id}` }]);
      assert.equal(run.control?.state ?? "running", repo === "/r" ? "running" : id === "A" ? "paused" : "stopped");
      assert.equal(task.group, repo === "/r" ? id === "A" ? "done" : "active" : id === "A" ? "you" : "done");
      assert.equal(topic.backlog[0].text, `${repo}:${id}`);
      assert.equal(topic.approvals.open[0].summary, `${repo}:${id}`);
      assert.deepEqual(topic.messages, {
        unacked: factor, openIn: factor + 1, answersUnacked: factor + 2, openOut: factor + 3,
      });
      assert.equal(topic.updatedAt, factor * 20_000);
    }
  }
});

test("loadRuns keeps its public shape while both raw consumers receive the composite records", async () => {
  const calls = [];
  const loaded = await loadRuns({ sh: async (script, roots) => {
    calls.push({ script, roots });
    return { code: 0, stdout: mixedDump() };
  } }, "/r", [], ["/other/.cc-dispatch"]);
  assert.deepEqual(Object.keys(loaded).sort(), ["error", "runs", "states", "topics"]);
  assert.equal(loaded.error, null);
  assert.equal(loaded.runs.length, 4);
  assert.equal(loaded.topics.length, 4);
  assert.deepEqual(calls, [{ script: model.LIST_SCRIPT, roots: ["/other/.cc-dispatch", "/r/.cc-dispatch"] }]);
  assert.ok(model.findTopic(loaded.topics, "A", "/r").tasks[0].run.dir.startsWith("/r/"));
  assert.ok(model.findTopic(loaded.topics, "A", "/other").tasks[0].run.dir.startsWith("/other/"));
});

test("parseTopics replaces only a repeated composite key and isolates all older section markers", () => {
  const title = Object.values(model).filter((value) => typeof value === "string" && value.startsWith("@@"))
    .join("\n");
  const dump = topicDump("/r", "A", {}, { title })
    + topicDump("/other", "A") + topicDump("/r", "A", {}, { title: "Latest" })
    + topicDump("/r", "B", {}, { title })
    + section(model.STATE_SEP, "/r/.cc-dispatch/dev-one/state.json", { title });
  const raw = model.parseTopics(dump);
  assert.equal(Object.values(raw).length, 3);
  assert.equal(raw[JSON.stringify(["/r", "A"])].topic.title, "Latest");
  assert.equal(raw[JSON.stringify(["/r", "B"])].topic.title, title);
  for (const parse of [model.parseAsks, model.parseArchived, model.parseControls, model.parseMetaDump]) {
    assert.deepEqual(parse(dump), parse(""));
  }
});

test("source paths, serialized directories and runs define identity without resolving path aliases", () => {
  const raw = model.parseTopics(topicDump("/r", "A", {}, {
    dir: "/wrong/.cc-dispatch/topics/A", repo: "/also-wrong",
  }));
  const scanned = Object.values(raw)[0].topic, built = model.buildTopics([], raw)[0];
  assert.equal(model.topicRepo(scanned), "/r");
  assert.equal(model.topicRepo(built), "/r");
  assert.equal(model.topicDir(built), "/r/.cc-dispatch/topics/A");
  const serialized = { id: "A", dir: "/r/.cc-dispatch/topics/A///", repo: "/wrong" };
  assert.equal(model.topicRepo(serialized), "/r");
  assert.equal(model.topicDir(serialized), "/r/.cc-dispatch/topics/A");
  assert.equal(model.topicKey(serialized), model.topicKey(built));
  assert.equal(model.topicKey({ id: "A", repo: "/r///" }), model.topicKey(built));
  assert.equal(model.topicKey({ id: "A" }), '[null,"A"]');
  assert.equal(model.topicKey({ id: "A" }, "/r///"), model.topicKey(built));
  assert.equal(model.topicRepo({ id: "A", runs: [{ dir: "/r/.cc-dispatch/dev-one", repo: "/wrong" }] }), "/r");
  assert.equal(model.topicRepo({ id: "A", runs: [
    { dir: "/r/.cc-dispatch/dev-one" }, { dir: "/other/.cc-dispatch/dev-two" },
  ] }), null);
  const root = model.buildTopics([], model.parseTopics(topicDump("/", "A")))[0];
  assert.equal(model.topicRepo(root), "/");
  assert.equal(model.topicDir({ id: "A", repo: "///" }), "/.cc-dispatch/topics/A");
  assert.equal(model.repoOf("/.cc-dispatch/dev-one/"), "/");
  assert.notEqual(model.topicKey({ id: "A", repo: "/r/link" }), model.topicKey({ id: "A", repo: "/r/real" }));
  assert.notEqual(model.topicKey({ id: "A", repo: "/r/../real" }), model.topicKey({ id: "A", repo: "/real" }));
  assert.notEqual(model.topicKey({ id: "A", repo: "/R" }), model.topicKey({ id: "A", repo: "/r" }));
  const implicit = { id: "run:dev-one", implicit: true, repo: "/wrong", runs: [
    { dir: "/r/.cc-dispatch/dev-one///", repo: "/also-wrong" },
  ] };
  assert.equal(model.topicRepo(implicit), "/r");
  assert.equal(model.topicKey(implicit), '["/r","run","/r/.cc-dispatch/dev-one"]');
  const serializedRun = { ...implicit, dir: "/other/.cc-dispatch/dev-one///" };
  assert.equal(model.topicRepo(serializedRun), "/other");
  assert.equal(model.topicDir(serializedRun), "/other/.cc-dispatch/dev-one");
  assert.equal(model.topicKey(serializedRun), '["/other","run","/other/.cc-dispatch/dev-one"]');
  assert.notEqual(model.topicKey(implicit, null), model.topicKey({
    ...implicit, runs: [{ dir: "/other/.cc-dispatch/dev-one" }],
  }, null));
});

test("findTopic requires a unique ID in the requested namespace and never falls back from a known repo", () => {
  const first = { id: "A", repo: "/r" }, second = { id: "A", repo: "/other" }, unknown = { id: "A" };
  const topics = [second, unknown, first];
  assert.equal(model.findTopic(topics, "A"), null);
  assert.equal(model.findTopic(topics, "A", "/r/"), first);
  assert.equal(model.findTopic(topics, "A", "/missing"), null);
  assert.equal(model.findTopic([unknown], "A", "/r"), null);
  assert.equal(model.findTopic([unknown], "A"), unknown);
  assert.equal(model.findTopic([first, { ...first }], "A", "/r"), null);
  assert.equal(model.findTopic(topics, "missing"), null);
});

test("old raw records keep unique run bindings while ambiguous basenames remain unresolved in both builders", () => {
  const first = "/r/.cc-dispatch/dev-same", second = "/other/.cc-dispatch/dev-same";
  const raw = { A: record("A", { k1: { run: "dev-same", agent: "codex", session: "old", started_at: 4 } }) };
  const states = { [first]: { finished: 8 }, [second]: {} };
  const ambiguousRuns = model.buildRuns([], [], {}, {}, {}, states, raw);
  assert.ok(ambiguousRuns.every((run) => run.mains.length === 0 && run.startedAt === 0));
  const ambiguous = model.buildTopics(ambiguousRuns, raw, states);
  const task = model.findTopic(ambiguous, "A").tasks[0];
  assert.equal(task.run, null);
  assert.equal(task.runDir, "dev-same");
  assert.equal(task.group, "active");
  assert.equal(ambiguous.filter((topic) => topic.implicit).length, 2);
  assert.equal(new Set(ambiguous.filter((topic) => topic.implicit).map((topic) => model.topicKey(topic))).size, 2);
  const uniqueStates = { [first]: states[first] }, uniqueRuns = model.buildRuns([], [], {}, {}, {}, uniqueStates, raw);
  assert.deepEqual(uniqueRuns[0].mains, [{ agent: "codex", session: "old" }]);
  const unique = model.buildTopics(uniqueRuns, raw, uniqueStates);
  assert.equal(unique.length, 1);
  assert.equal(unique[0].tasks[0].run.dir, first);
  assert.equal(unique[0].tasks[0].group, "done");
  for (const source of [{ repo: "/r///" }, { dir: "/r/.cc-dispatch/topics/A///", repo: "/wrong" }]) {
    const knownRaw = { A: record("A", raw.A.topic.tasks, source) };
    const runs = model.buildRuns([], [], {}, {}, {}, states, knownRaw);
    const known = model.buildTopics(runs, knownRaw, states);
    assert.equal(model.findTopic(known, "A", "/r").tasks[0].run.dir, first);
    assert.equal(runs.find((run) => run.dir === second).mains.length, 0);
  }
  const missingRaw = { A: record("A", raw.A.topic.tasks, { repo: "/missing" }) };
  assert.equal(model.buildTopics(ambiguousRuns, missingRaw, states).find((topic) => topic.id === "A").tasks[0].run, null);
  const conflicting = { A: record("A", { k1: { run: second } }, { repo: "/r" }) };
  const unbound = model.findTopic(model.buildTopics(ambiguousRuns, conflicting, states), "A", "/r").tasks[0];
  assert.equal(unbound.run, null);
  assert.equal(unbound.runDir, null);
});

test("summaries cannot fill an unknown namespace with another repository's counters", () => {
  const summaries = [{ repo: "/other", topic: "A", summary: { unacked: 500, by_sender: { A: { open: 500 } } } }];
  const topic = model.buildTopics([], { A: record("A") }, {}, summaries)[0];
  assert.deepEqual(topic.messages, { unacked: 0, openIn: 0, answersUnacked: 0, openOut: 0 });
  assert.equal(model.buildTopics([], { A: record("A", {}, { repo: "/r/" }) }, {}, summaries)[0].messages.unacked, 0);
  const legacySummary = [{ repo: null, topic: "A", summary: { unacked: 3 } }];
  assert.equal(model.buildTopics([], { A: record("A") }, {}, legacySummary)[0].messages.unacked, 3);
  const mixed = model.buildTopics([], { A: record("A"), C: record("C", {}, { repo: "/r" }) }, {}, legacySummary);
  assert.equal(model.findTopic(mixed, "A").messages.unacked, 0);
  const duplicates = model.buildTopics([], { A: record("A"), copy: record("A") }, {}, legacySummary);
  assert.ok(duplicates.every((item) => item.messages.unacked === 0));
});

test("dependencies, titles, choices and reverse edges use the source repo even with duplicate IDs", () => {
  const topics = model.buildTopics([], model.parseTopics(
    topicDump("/other", "A", { k1: {} })
    + topicDump("/other", "B", { k1: { title: "Wrong task", finished_at: 1 }, k2: { depends_on: ["A:k1"] } })
    + topicDump("/r", "A", { k1: { depends_on: ["B:k1"] }, k2: { depends_on: ["k1"] } })
    + topicDump("/r", "B", { k1: { title: "Right task" }, k2: { depends_on: ["A:k1"] } })
    + topicDump("/r", "C", { k1: { depends_on: ["A:k1"] } }, { deleting: true })));
  const source = model.findTopic(topics, "A", "/r"), task = source.tasks[0];
  const state = model.dependsState(topics, source, "B:k1");
  assert.equal(state.state, "pending");
  assert.equal(state.title, "Right task");
  assert.equal(model.dependencyText(topics, source, state), "等 /r:B·Right task");
  assert.equal(model.dependsState(topics, model.findTopic(topics, "A", "/other"), "B:k1").state, "done");
  assert.equal(model.dependsState(topics, "A", "B:k1").state, "missing");
  assert.equal(model.dependencyText(topics, "A", { ...state, title: "Wrong task" }), "等 B·k1");
  assert.deepEqual(model.taskBlockRefs(topics, source, task).sort(), ["B:k2", "C:k1", "k2"]);
  const choices = model.dependencyChoices(topics, source, task);
  assert.deepEqual(choices.map((group) => group.id), ["A", "B"]);
  assert.equal(choices.find((group) => group.id === "B").title, "/r:B");
  assert.equal(choices.find((group) => group.id === "B").tasks[0].title, "Right task");
  assert.equal(choices.find((group) => group.id === "B").tasks[0].status, "draft");
  topics.push({ id: "remote", repo: "/r", on: "remote", tasks: [{ id: "k1", dependsOn: ["A:k1"] }] },
    { id: "B", title: "Remote B", repo: "/r", on: "remote", tasks: [{ id: "k1" }] });
  const nextChoices = model.dependencyChoices([...topics], source, task);
  assert.equal(nextChoices.some((group) => group.id === "remote"), false);
  assert.equal(nextChoices.find((group) => group.id === "B").title, "/r:B");
});

test("raw dependency sources remain scoped beside an unclaimed stopped run", () => {
  const dir = "/r/.cc-dispatch/dev-stop", states = { [dir]: {} };
  const runs = model.buildRuns([], [], { [dir]: { state: "stopped" } }, {}, {}, states);
  const tasks = { k1: { depends_on: ["B:k1"] } };
  const legacy = model.buildTopics(runs, {
    A: record("A", tasks),
    B: record("B", { k1: { title: "Dependency" } }, { title: "Beta" }),
  }, states);
  const unknown = model.findTopic(legacy, "A");
  assert.equal(model.topicRepo(unknown), null);
  assert.equal(model.findTopic(legacy, "run:dev-stop", "/r").implicit, true);
  assert.equal(model.dependsState(legacy, unknown, "B:k1").state, "missing");
  for (const [dependency, expected, text] of [
    [{}, "pending", "等 Beta·Dependency"],
    [{ run: "dev-stop" }, "stopped", "依赖已终止"],
    [{ abandoned_at: 1 }, "abandoned", "依赖已放弃"],
    [null, "missing", "依赖已删除"],
    [{ depends_on: ["A:k1"] }, "cycle", "依赖成环：B:k1 → A:k1 → B:k1 · 请编辑依赖"],
    [{ finished_at: 1 }, "done", ""],
  ]) {
    const topics = model.buildTopics(runs, {
      foreign: record("B", { k1: { title: "Wrong task", finished_at: 1 } }, { repo: "/other", title: "Wrong repo" }),
      A: record("A", tasks, { repo: "/r" }),
      B: record("B", dependency ? { k1: { title: "Dependency", ...dependency } } : {}, { title: "Beta", repo: "/r" }),
    }, states);
    const source = model.findTopic(topics, "A", "/r");
    const dep = model.dependsState(topics, source, "B:k1");
    assert.equal(dep.state, expected);
    assert.equal(model.dependencyText(topics, source, dep), text);
  }
});

test("missing peers and mixed unknown sources stay unresolved, while a unique pure legacy graph works", () => {
  const a = { id: "A", repo: "/r", tasks: [{ id: "k1", dependsOn: ["B:k1"] }] };
  const foreign = { id: "B", repo: "/other", title: "Wrong repo", tasks: [{ id: "k1", title: "Wrong task", finishedAt: 1 }] };
  const unknown = { id: "B", title: "Unknown source", tasks: [{ id: "k1", finishedAt: 1 }] };
  const topics = [foreign, unknown, a];
  assert.equal(model.dependsState(topics, a, "B:k1").state, "missing");
  assert.equal(model.dependsState(topics, unknown, "k1").state, "missing");
  assert.equal(model.dependsState(topics, "B", "k1").state, "missing");
  assert.equal(model.dependencyText(topics, a, { state: "pending", topic: "B", task: "k1", title: "Wrong task", path: [] }), "等 B·k1");
  const choices = model.dependencyChoices(topics, a, a.tasks[0]);
  assert.equal(choices.find((group) => group.id === "B").title, "B");
  assert.equal(choices.find((group) => group.id === "B").tasks[0].missing, true);
  assert.deepEqual(model.taskBlockRefs(topics, unknown, unknown.tasks[0]), []);
  const legacy = [{ id: "A", tasks: [{ id: "k1", dependsOn: ["B:k1"] }] }, unknown];
  assert.equal(model.dependsState(legacy, "A", "B:k1").state, "done");
  assert.equal(model.dependencyChoices(legacy, legacy[0], legacy[0].tasks[0]).find((group) => group.id === "B").title, "Unknown source");
  const mixed = [...legacy, { id: "C", repo: "/r", tasks: [] }];
  assert.equal(model.dependsState(mixed, "A", "B:k1").state, "missing");
  assert.equal(model.dependsState(mixed, legacy[0], "k1").state, "missing");
  assert.equal(model.dependencyChoices(mixed, legacy[0], legacy[0].tasks[0]).flatMap((group) => group.tasks).every((row) => row.missing), true);
  const duplicate = [...legacy, { ...unknown }];
  assert.equal(model.dependsState(duplicate, "A", "B:k1").state, "missing");
  assert.equal(model.dependsState(duplicate, "B", "k1").state, "missing");
  const uniqueUnknown = [{ id: "A", tasks: [{ id: "k1" }] }, foreign];
  assert.equal(model.dependsState(uniqueUnknown, "A", "B:k1").state, "missing");
});

test("dependency graph, cycle and missing caches are isolated by repository and replaced with the snapshot", () => {
  const expansions = { "/r": 0, "/other": 0 }, count = 800;
  const topics = ["/r", "/other"].map((repo) => ({ id: "A", repo, tasks: Array.from({ length: count }, (_, index) => ({
    id: `k${index + 1}`,
    get dependsOn() { expansions[repo]++; return index ? [`k${index}`] : []; },
    ...(repo === "/other" ? { finishedAt: 1 } : {}),
  })) }));
  let sourceReads = 0;
  Object.defineProperty(topics[0], "repo", { get() { sourceReads++; return "/r"; } });
  for (const task of topics[0].tasks) assert.equal(model.dependsState(topics, topics[0], task.id).state, "pending");
  assert.deepEqual(expansions, { "/r": count, "/other": 0 });
  assert.ok(sourceReads <= 2, "the snapshot indexes each Topic's source once");
  for (const task of topics[1].tasks) assert.equal(model.dependsState(topics, topics[1], task.id).state, "done");
  assert.deepEqual(expansions, { "/r": count, "/other": count });
  for (const topic of topics) for (const task of topic.tasks) model.dependsState(topics, topic, task.id);
  assert.deepEqual(expansions, { "/r": count, "/other": count });
  assert.ok(sourceReads <= 2, "reusing results also reuses the source index");
  const missingR = model.dependsState(topics, topics[0], "B:k1"), missingOther = model.dependsState(topics, topics[1], "B:k1");
  assert.notEqual(missingR, missingOther);
  assert.equal(model.dependsState(topics, topics[0], "B:k1"), missingR);
  const next = [{ ...topics[0], tasks: [{ id: "k1", dependsOn: ["k2"] }, { id: "k2", dependsOn: ["k1"] }, { id: "k3", dependsOn: ["k2"] }] },
    topics[1], { id: "B", repo: "/r", tasks: [{ id: "k1", finishedAt: 1 }] }];
  assert.deepEqual(model.dependsState(next, next[0], "k1").path, ["A:k1", "A:k2", "A:k1"]);
  assert.deepEqual(model.dependsState(next, next[0], "k3").path, ["A:k2", "A:k1", "A:k2"]);
  assert.equal(model.dependsState(next, next[1], "k1").state, "done");
  assert.equal(model.dependsState(next, next[0], "B:k1").state, "done");
  assert.equal(model.dependsState(next, next[1], "B:k1").state, "missing");
  assert.equal(model.dependsState(topics, topics[0], "k1").state, "pending");
});

test("message groups prefer the explicit repo, then data.repo, then a unique source Topic", () => {
  const topics = ["/other", "/r"].flatMap((repo) => [
    { id: "A", repo, title: `${repo}:A` }, { id: "B", repo, title: `${repo}:B` },
  ]);
  const outgoing = message("out", { to: "B", from: { topic: "A" }, kind: "question" });
  const data = { topic: "A", repo: "/other", incoming: [message("in")], answers: [outgoing], outgoing: [outgoing] };
  const before = JSON.stringify(data);
  const explicit = model.messageGroups(data, topics, "/r/");
  assert.equal(explicit.length, 1);
  assert.equal(explicit[0].id, "B");
  assert.equal(explicit[0].title, "/r:B");
  assert.deepEqual(JSON.parse(explicit[0].key), ["/r", "topic", "B"]);
  assert.equal(explicit[0].items.length, 2);
  const own = explicit[0].items.find((row) => row.item.id === "out");
  assert.deepEqual([own.canWithdraw, own.canReject, own.canAck], [true, false, false]);
  const viaData = model.messageGroups(data, topics);
  assert.equal(viaData[0].title, "/other:B");
  assert.notEqual(viaData[0].key, explicit[0].key);
  const { repo: _repo, ...withoutRepo } = data;
  assert.equal(model.messageGroups(withoutRepo, topics.filter((topic) => topic.id !== "A" || topic.repo === "/r"))[0].title, "/r:B");
  assert.equal(JSON.stringify(data), before);
});

test("ambiguous message sources use historical titles and pure legacy peers still resolve uniquely", () => {
  const incoming = message("in"), outgoing = message("out", { to: "B", from: { topic: "A" } });
  const data = { topic: "A", incoming: [incoming], outgoing: [outgoing] };
  const known = [{ id: "A", repo: "/r" }, { id: "A", repo: "/other" }, { id: "B", title: "Wrong repo", repo: "/other" }];
  assert.equal(model.messageGroups(data, known)[0].title, "Historical sender");
  assert.equal(model.messageGroups({ ...data, incoming: [] }, known)[0].title, "B（已删除）");
  assert.equal(model.messageGroups(data, known, "/r")[0].title, "Historical sender");
  assert.equal(model.messageGroups(data, known.filter((topic) => topic.id !== "A"))[0].title, "Historical sender");
  assert.equal(model.messageGroups(data, [{ id: "A" }, known[2]])[0].title, "Historical sender");
  const legacy = [{ id: "B", title: "Legacy sender" }];
  assert.equal(model.messageGroups(data, legacy)[0].title, "Legacy sender");
  assert.deepEqual(JSON.parse(model.messageGroups(data, legacy)[0].key), [null, "topic", "B"]);
  assert.equal(model.messageGroups(data, [...legacy, { id: "B", title: "Duplicate" }])[0].title, "Historical sender");
});

test("user peers and Topics named user have distinct keys without changing message permissions", () => {
  const user = message("same-id", { from: { user: true }, kind: "question" });
  const peer = message("same-id", { from: { topic: "user", title: "Historical user topic" }, kind: "question" });
  const answered = message("answer", { from: { user: true }, kind: "question", answer: { text: "Yes", acked_at: null } });
  const data = { topic: "A", repo: "/r", incoming: [user, peer, answered], answers: [answered] };
  const groups = model.messageGroups(data, [{ id: "user", title: "Topic named user", repo: "/r" }]);
  assert.deepEqual(groups.map((group) => group.id), ["user", "user"]);
  assert.deepEqual(groups.map((group) => group.title), ["用户", "Topic named user"]);
  assert.notEqual(groups[0].key, groups[1].key);
  assert.equal(groups[0].items.length, 2);
  assert.equal(groups[1].items.length, 1);
  assert.deepEqual([groups[0].items[0].canWithdraw, groups[0].items[0].canReject, groups[0].items[0].canAck], [true, false, false]);
  assert.deepEqual([groups[1].items[0].canWithdraw, groups[1].items[0].canReject, groups[1].items[0].canAck], [false, true, true]);
  assert.equal(groups[0].items[1].status, "已回答 · 排队");
  assert.equal(groups[0].items[1].canAck, true);
});
