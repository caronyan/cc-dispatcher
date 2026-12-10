// What the panel reads from disk. Takes its I/O as arguments ({ sh, py, readText }) so
// herdr/tests/loader.test.mjs can run it under node; main.js passes Herdr's exec/readTextFile.
import { LIST_SCRIPT, EXISTS_SCRIPT, DIFF_SCRIPT, CONTROL_SCRIPT, TOPIC_SCRIPT, QUOTA_SCRIPT, parseJSON, parseMetaDump, parseControls, parseArchived, parseAsks, parseTopics, parseStates, parseMessageSummaries, queuedByRun, ANSWER_SCRIPT, ARCHIVE_SCRIPT, buildRuns, buildTopics, topicDir, runRoots, prettyReport, taskPath, mainKey } from "./model.js";
import { STATS_PY, statsRequest } from "./stats.js";
import { BG_PY, bgRequest, LIVE_SCRIPT, parseLive } from "./bg.js";

/** The repository a folder belongs to (its git top level), else the folder itself. */
export async function findRepo({ sh }, folder) {
  if (!folder) return null;
  const r = await sh('git -C "$1" rev-parse --show-toplevel 2>/dev/null || printf "%s\\n" "$1"', [folder]);
  return (r.stdout ?? "").trim().split("\n")[0] || folder;
}

/**
 * The run folders of every repository hd_dispatch.py has worked in (its REPOS list, one path per line)
 * that still has one, so a space shows the Topics it started wherever they are kept.
 */
export async function knownRoots({ sh }) {
  const r = await sh('f="${CC_DISPATCH_REPOS:-$HOME/.cc-dispatch/repos}"; [ -f "$f" ] || exit 0; while IFS= read -r d; do [ -d "$d/.cc-dispatch" ] && printf "%s/.cc-dispatch\\n" "$d"; done < "$f"; exit 0');
  return (r.stdout ?? "").split("\n").filter(Boolean);
}

/** One request per execution machine, beside that machine's repository registry. */
export async function loadPurgeRequest({ sh }) {
  const r = await sh('f="${CC_DISPATCH_REPOS:-$HOME/.cc-dispatch/repos}"; d=$(dirname "$f"); [ -f "$d/purge-request.json" ] || exit 0; cat "$d/purge-request.json"');
  if (r.code !== 0) return { request: null, error: (r.stderr ?? "").trim() || `退出码 ${r.code}` };
  if (!(r.stdout ?? "").trim()) return { request: null, error: null };
  const p = parseJSON(r.stdout);
  if (!p || !["open", "done", "cancelled"].includes(p.state) || typeof p.id !== "string" || !p.id
    || !Array.isArray(p.repos) || !p.repos.every((repo) => typeof repo === "string" && repo.startsWith("/"))
    || typeof p.why !== "string" || !p.by || (p.by.agent !== null && typeof p.by.agent !== "string")) {
    return { request: null, error: "purge-request.json 格式不正确，请检查删除申请。" };
  }
  return { request: p.state === "open" ? p : null, error: null };
}

/**
 * Runs under the shown repo, under the `known` run folders (knownRoots) and under every live helper's run
 * folder, merged with the live terminals. Returns { runs, topics, states, error }; Topics include drafts
 * without helpers.
 */
export async function loadRuns({ sh }, repo, terminals, known = []) {
  const roots = [...new Set([...runRoots(repo, terminals), ...known])].sort();
  if (!roots.length) return { runs: [], topics: [], states: {}, error: null };
  const r = await sh(LIST_SCRIPT, roots);
  if (r.code !== 0 && !r.stdout) return { runs: [], topics: [], states: {}, error: (r.stderr ?? "").trim() || `退出码 ${r.code}` };
  const states = parseStates(r.stdout);
  const topics = parseTopics(r.stdout);
  const runs = buildRuns(parseMetaDump(r.stdout), terminals, parseControls(r.stdout), parseArchived(r.stdout), parseAsks(r.stdout), states, topics);
  const queue = queuedByRun(r.stdout);
  for (const run of runs) run.queued = queue[run.dir] ?? [];
  return { runs, topics: buildTopics(runs, topics, states, parseMessageSummaries(r.stdout)), states, error: null };
}

/** Archive or unarchive a run (op "archive" | "unarchive"): { ok, error }. */
export async function archiveRun({ sh }, r, op) {
  const x = await sh(ARCHIVE_SCRIPT, [op, r.dir]);
  return { ok: x.code === 0, error: x.code === 0 ? null : (x.stderr ?? "").trim() || `退出码 ${x.code}` };
}

/** Records the person's answer to one of a run's open items (model.js answerRecord) in <run>/answers.jsonl. */
export async function saveAnswer({ sh }, dir, record) {
  const x = await sh(ANSWER_SCRIPT, [dir, JSON.stringify(record)]);
  return { ok: x.code === 0, error: x.code === 0 ? null : (x.stderr ?? "").trim() || `退出码 ${x.code}` };
}

/** Where hd_dispatch.py keeps a copy of round k's report in the run folder (/tmp does not survive a reboot). */
export const backupPath = (c, k) => `${c.agentDir}/report-r${k}.json`;

/** A call's report: { text, exists, path }; tidied calls only read the durable run-folder copy. */
export async function loadReport({ readText }, c) {
  const kept = c.agentDir && backupPath(c, c.round);
  for (const path of (c.tidied ? [kept] : [c.reportPath, kept]).filter(Boolean)) {
    const text = await readText(path);
    if (text != null) return { text: prettyReport(text), exists: true, path };
  }
  return { text: null, exists: false, path: null };
}

/** Pause, resume or stop a run with hd_dispatch.py → { ok, text } (stop only starts in the background). */
export async function controlRun({ sh }, r, op) {
  const res = await sh(CONTROL_SCRIPT, [r.hd ?? "", op, r.dir]);
  const text = [res.stdout, res.stderr].filter(Boolean).join("\n").trim();
  return { ok: res.code === 0, text };
}

/** Tidy and purge look up every helper's native sessions and can run past exec's 30-second default. */
const LONG_COMMANDS = new Set(["tidy", "purge"]);
export const LONG_COMMAND_TIMEOUT = 600000;

/** Invoke hd_dispatch.py with literal argv, including the leading command ("topic", "release", ...). */
export async function topicCmd({ sh }, hd, args) {
  const argv = [hd ?? "", ...args];
  const res = await (LONG_COMMANDS.has(args[0]) ? sh(TOPIC_SCRIPT, argv, LONG_COMMAND_TIMEOUT) : sh(TOPIC_SCRIPT, argv));
  const out = [res.stdout, res.stderr].filter(Boolean).join("\n").trim();
  const cleanupFailed = args[0] === "cleanup" && /^CLEANUP_FAILED=/m.test(out);
  return { ok: res.code === 0 && !cleanupFailed, out, code: res.code };
}

/** Read the same Claude prompt as terminal_delivery_check; unknown screens cannot confirm empty input. */
export async function loadOwnerDraft({ sh }, owner) {
  if (!owner?.terminal || mainKey(owner.agent) !== "claude") return null;
  const res = await sh(TOPIC_SCRIPT, ["", "owner-input", "--agent", owner.agent, "--terminal", owner.terminal]);
  if (res.code !== 0) return null;
  const draft = (res.stdout ?? "").match(/^DRAFT=(true|false)$/m);
  return draft ? draft[1] === "true" : null;
}

/** Explicit Topic summaries, or the first existing conclusion document for a historical run. */
export async function loadSummary({ readText }, topic) {
  const dir = topicDir(topic);
  if (!dir) return null;
  for (const name of topic.implicit ? ["research.md", "result.md", "log.md"] : ["summary.md"]) {
    const text = await readText(`${dir}/${name}`);
    if (text != null) return text;
  }
  return null;
}

export async function loadDecisions({ readText }, topic) {
  const dir = topicDir(topic);
  return dir && !topic.implicit ? (await readText(`${dir}/decisions.md`)) ?? "" : "";
}

/**
 * Hand a helper over to `to` (hd_dispatch.py handover --notify, in the background: freezing it takes up
 * to 3 minutes) → { ok, text }. Its log is <agent_dir>/handover.log.
 */
export async function handOver({ sh }, r, c, to) {
  const res = await sh(CONTROL_SCRIPT, [r.hd ?? c.hd ?? "", "handover", r.dir, c.call, to]);
  const text = [res.stdout, res.stderr].filter(Boolean).join("\n").trim();
  return { ok: res.code === 0 && /HANDOVER_STARTED/.test(text), text };
}

/** A run being handed off: its package's handoff.md, or null. */
export const loadHandoff = ({ readText }, r) => r.control?.package ? readText(`${r.control.package}/handoff.md`) : Promise.resolve(null);

/** A run being handed off: the prompt for the next main agent, or null. */
export const loadHandoffPrompt = ({ readText }, r) => {
  const path = r.control?.batch ? `${r.control.batch}/prompt.md` : r.control?.prompt;
  return path ? readText(path) : Promise.resolve(null);
};

/** A stopped run's stop.md, or null. */
export const loadStopReport = ({ readText }, r) => readText(r.control?.report || `${r.dir}/stop.md`);

/** A call's events.jsonl (hd_dispatch.py), or null. */
export const loadEvents = ({ readText }, c) => readText(`${c.agentDir}/events.jsonl`);

/** A call's newest task file, or null. */
export const loadTask = ({ readText }, c) => readText(taskPath(c));

/** Every round's task file: { k: text or null }. */
export async function loadTasks({ readText }, c) {
  const out = {};
  for (let k = 1; k <= (c.round ?? 1); k++) out[k] = await readText(`${c.agentDir}/task-${k}.md`);
  return out;
}

/** A write/net helper's worktree changes as text. */
export async function loadDiff({ sh }, c) {
  const r = await sh(DIFF_SCRIPT, [c.dir]);
  return (r.stdout || r.stderr || "").trim() || "没有改动。";
}

/** Earlier reports that exist; tidied calls only use the run folder's report-r<k>.json copies. */
export async function earlierReports({ sh }, c) {
  if (c.round <= 1 || (!c.reportPath && !c.agentDir)) return [];
  const pairs = [];
  for (let k = 1; k < c.round; k++) {
    pairs.push([c.tidied ? null : c.reportPath?.replace(/report\.json$/, `report.r${k}.json`), c.agentDir ? backupPath(c, k) : null]);
  }
  const r = await sh(EXISTS_SCRIPT, pairs.flat().filter(Boolean));
  const have = new Set((r.stdout ?? "").split("\n").map((s) => s.trim()).filter(Boolean));
  return pairs.map(([tmp, kept]) => (have.has(tmp) ? tmp : have.has(kept) ? kept : null)).filter(Boolean);
}

/**
 * What the given runs' helpers spent (stats.js): { calls: {key: stats}, runs: {dir: cards} }, or
 * { error } when the script could not run (no python3, a remote machine without it).
 */
export async function loadStats({ py }, runs) {
  if (!runs.length) return { calls: {}, runs: {}, finished: {}, pending: {} };
  const r = await py(STATS_PY, [JSON.stringify(statsRequest(runs))]);
  const v = r.code === 0 ? parseJSON(r.stdout) : null;
  if (!v || typeof v !== "object") return { error: ((r.stderr ?? "").trim().split("\n").pop() || `退出码 ${r.code}`) };
  return { calls: v.calls ?? {}, runs: v.runs ?? {}, finished: v.finished ?? {}, pending: v.pending ?? {} };
}

/**
 * The main agents' background tasks for these runs, whatever program they are (bg.js adapters):
 * { runs: {dir: [session]}, sessions: {session: [task]} }, or { error }.
 */
export async function loadBg({ py }, runs) {
  if (!runs.length) return { runs: {}, sessions: {} };
  const r = await py(BG_PY, [JSON.stringify(bgRequest(runs))]);
  const v = r.code === 0 ? parseJSON(r.stdout) : null;
  if (!v || typeof v !== "object") return { error: ((r.stderr ?? "").trim().split("\n").pop() || `退出码 ${r.code}`) };
  return { runs: v.runs ?? {}, sessions: v.sessions ?? {} };
}

/** The main agent's quota through hd_usage.py (magpie first): its JSON, or null when nothing is known. */
export async function loadQuota({ sh }, hd, agent) {
  if (!agent) return null;
  const r = await sh(QUOTA_SCRIPT, [hd ?? "", agent]);
  const v = r.code === 0 ? parseJSON(r.stdout) : null;
  return v && typeof v === "object" ? v : null;
}

/** The end of a background task's output file (at most 200 KB), or null. */
export async function loadOutput({ sh }, path) {
  if (!path) return null;
  const r = await sh('[ -f "$1" ] && tail -c 200000 "$1"', [path]);
  return r.code === 0 ? r.stdout : null;
}

/** A running task's output file, its processes and its end: parseLive's shape, or null. */
export async function loadLive({ sh }, path) {
  if (!path) return null;
  const r = await sh(LIVE_SCRIPT, [path]);
  return r.stdout ? parseLive(r.stdout) : null;
}
