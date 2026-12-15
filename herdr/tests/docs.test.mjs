import { test } from "node:test";
import assert from "node:assert/strict";
import { existsSync, readFileSync, readdirSync, statSync } from "node:fs";
import { wordTone, parseDiff, resultDoc, splitHeadings, eventTone, taskDoc } from "../cc-dispatch/mods/cc-dispatch/model.js";

const call = (extra = {}) => ({ call: "W-1", report: "ok", reportPath: "/tmp/r.json", schema: "/s.json", round: 2, mode: "write", effort: "high", ...extra });

test("wordTone reads verdict and severity words", () => {
  assert.equal(wordTone("LGTM"), "ok");
  assert.equal(wordTone("FAIL"), "bad");
  assert.equal(wordTone("ISSUES"), "warn");
  assert.equal(wordTone("minor"), "muted");
  assert.equal(wordTone("something else"), null);
});

test("parseDiff sorts files into kinds and reads the stat", () => {
  const d = parseDiff("## wt-a @ /w\n M a.js\nA  b.js\n?? c.md\nUU d.js\n\n a.js | 4 +++-\n b.js | 2 ++\n 2 files changed, 5 insertions(+), 1 deletion(-)");
  assert.equal(d.head, "wt-a @ /w");
  assert.deepEqual(d.files.map((f) => f.kind), ["modified", "added", "untracked", "conflict"]);
  assert.deepEqual(d.stat[0], { path: "a.js", n: 4, plus: 3, minus: 1 });
  assert.match(d.total, /2 files changed/);
});

test("resultDoc leads with the verdict, then a node per field, then the worktree changes", () => {
  const text = JSON.stringify({ verdict: "ISSUES", summary: "two problems", findings: [{ title: "x", severity: "high" }, { title: "y", severity: "low" }] });
  const doc = resultDoc(call(), text, ["/tmp/report.r1.json"], "## b @ /w\n?? n.md\n");
  const [over, findings, changes] = doc.nodes;
  assert.equal(over.blocks[0].t, "lead");
  assert.equal(over.blocks[0].tone, "warn");
  assert.equal(over.blocks[0].short, true);
  assert.deepEqual([over.blocks[0].label, over.blocks[0].text, findings.title], ["结论", "有问题", "发现"]);
  assert.equal(over.blocks[1].text, "two problems");
  assert.equal(findings.children.length, 2);
  assert.equal(findings.tone, "bad");
  assert.equal(changes.title, "worktree 里的改动");
  assert.equal(changes.children[0].badge, "未跟踪 1");
});

test("resultDoc without a report says so", () => {
  const doc = resultDoc(call({ report: "missing" }), null);
  assert.equal(doc.nodes.length, 1);
  assert.equal(doc.nodes[0].tone, "bad");
});

test("splitHeadings ignores headings inside code fences", () => {
  const s = splitHeadings("intro\n# A\none\n```\n# not\n```\n## B\ntwo");
  assert.equal(s.preface, "intro");
  assert.deepEqual(s.sections.map((x) => [x.title, x.level]), [["A", 1], ["B", 2]]);
});

test("eventTone: an exited helper with a good report is fine, blocked waits", () => {
  assert.equal(eventTone({ ev: "settle", report: "ok", failure: "exited" }), "ok");
  assert.equal(eventTone({ ev: "settle", report: "ok", failure: "blocked" }), "warn");
  assert.equal(eventTone({ ev: "settle", report: "bad" }), "bad");
  assert.equal(eventTone({ ev: "dispatch" }), "accent");
});

test("taskDoc groups events and task files by round, newest first", () => {
  const ev = [
    { ev: "dispatch", round: 1, t: 100, title: "T" },
    { ev: "settle", round: 1, t: 200, report: "ok" },
    { ev: "send", round: 2, t: 300 },
  ].map((e) => JSON.stringify(e)).join("\n");
  const doc = taskDoc(call({ failure: "exited" }), ev, { 1: "# Task\n## Goal\ng\n### Detail\nd", 2: "plain" });
  assert.deepEqual(doc.nodes.map((n) => n.title), ["概览", "第 2 轮 · 返工", "第 1 轮 · 首次派发"]);
  const failure = doc.nodes[0].blocks[0].rows.find((r) => r.k === "失败");
  assert.equal(failure.tone, "muted");
  const r2 = doc.nodes[1], r1 = doc.nodes[2];
  assert.equal(r2.badge, "当前");
  assert.equal(r2.children[0].blocks[0].rows.length, 1);
  assert.deepEqual(r1.children.slice(2).map((x) => [x.title, x.depth]), [["Task", 1], ["Goal", 2], ["Detail", 3]]);
});

test("panel text keeps technical nouns in English", async () => {
  const { readFileSync, readdirSync } = await import("node:fs");
  const dir = new URL("../cc-dispatch/mods/cc-dispatch/", import.meta.url);
  // 面板文案里的技术名词保留英文，新交互使用中文说明。
  const banned = { "工作树": "worktree", "会话": "session", "令牌": "token" };
  const hits = readdirSync(dir).filter((f) => f.endsWith(".js")).flatMap((f) =>
    readFileSync(new URL(f, dir), "utf8").split("\n").flatMap((line, i) =>
      Object.keys(banned).filter((w) => line.includes(w)).map((w) => `${f}:${i + 1} 用了「${w}」，改写成 ${banned[w]}`)));
  assert.deepEqual(hits, []);
  const main = readFileSync(new URL("main.js", dir), "utf8");
  for (const word of ["新建 Topic", "新建 Task 草稿", "派发 Task", "负责人（", "负责人：不在", "唤起新负责人", "唤回原负责人", "跳到负责人对话", "交接给新负责人", "定位到 Task 终端", "唤回原 session",
    "已排队", "已送达", "改派…", "撤销", "重发", "细化中", "已细化", "摘要", "受影响的 Task", "个 agent 在干活", "项等你"]) {
    assert.ok(main.includes(word), `面板缺少中文文案：${word}`);
  }
  assert.doesNotMatch(main, /renderRun\b|renderGroups\b|还没有子 agent|no helper yet|Needs you/);
});

test("panel toggle and header are named Dispatch", async () => {
  const { readFileSync } = await import("node:fs");
  const main = readFileSync(new URL("../cc-dispatch/mods/cc-dispatch/main.js", import.meta.url), "utf8");
  // 插件名保留英文 Dispatch：右上角开关和面板标题都用它，不译成“派发”。
  assert.equal(main.match(/\.child\("Dispatch"\)/g)?.length, 2, "开关和面板标题都应写 .child(\"Dispatch\")");
  assert.doesNotMatch(main, /\.child\("派发"\)/);
});

test("a Task is one row: agent icon before the name, no id or extra caption", async () => {
  const { readFileSync } = await import("node:fs");
  const main = readFileSync(new URL("../cc-dispatch/mods/cc-dispatch/main.js", import.meta.url), "utf8");
  // Task 行只放主 agent 图标、职责、名称、状态和控制按钮；任务编号和说明文字不上行。
  assert.doesNotMatch(main, /控制这个 Task/, "控制按钮放在 Task 名称同一行，不另起一行写说明");
  assert.doesNotMatch(main, /\.child\(task\.id\)/, "Task 行不显示任务编号（如 k1）");
  assert.match(main, /\.when\(Boolean\(executor\), \(el\) => el\.child\(executor\)\)\s*\.child\(pill\(t, task\.kind\)\)/, "主 agent 图标放在 Task 名称前面");
  assert.match(main, /\.child\(termDot\(t, c\)\)\s*\.children\(\[this\.renderExecutor\(t, c\.agent/, "卡片的 agent 图标放在卡片名称前面");
});

test("Status is an icon after the title and every tag; no group bars or status words under the Topic", async () => {
  const { readFileSync } = await import("node:fs");
  const main = readFileSync(new URL("../cc-dispatch/mods/cc-dispatch/main.js", import.meta.url), "utf8");
  // 状态用图标放在标题和所有标签之后（勾、叉、中间态各有图标），不夹在标题和标签之间；Topic 下不再有“已完成 1”和分组状态栏。
  assert.doesNotMatch(main, /stageTagText|GROUP_WORDS|id\(`tasks-\$\{key\}`\)/, "去掉了文字状态标签、Topic 下的状态汇总和分组状态栏");
  assert.match(main, /pill\(t, task\.kind\)\)[^\n]*\n[^\n]*\.child\(task\.title\)\)\s*\.children\(\[statusMark\(/, "Task 的标签在标题前，状态图标在标题后");
  assert.match(main, /\.when\(Boolean\(c\.retry\)[^\n]*\n\s*\.when\(tagged, \(el\) => el\.children\(\[statusMark\(/, "卡片状态图标在名称和全部标签之后");
  assert.doesNotMatch(main, /\.child\(callLabel\(c\)\)\)\s*\.when\(tagged/, "卡片状态图标不夹在名称和标签之间");
  assert.match(main, /"shell cmd"\)\)\s*\.when\(!running, \(el\) => el\.child\(statusMark\(/, "后台任务状态图标在类型标签之后");
  assert.match(main, /renderActions\(t, c, inset\)/, "卡片展开后的内容和卡片行同一缩进");
});

test("Topic stats: a timeline of Tasks x/y, a progress bar per Task, the card bar above its key", async () => {
  const { readFileSync } = await import("node:fs");
  const main = readFileSync(new URL("../cc-dispatch/mods/cc-dispatch/main.js", import.meta.url), "utf8");
  // 统计区标题写 时间线 x/y，时间线倒序并像后台任务一样保留最近几个、可展开更早历史；每个 Task 右侧是进度条加 x/y，不按卡片切小格；总卡片进度条在图例上方。
  assert.match(main, /\.child\("时间线"\)/);
  assert.match(main, /const tl = statsTimelineView\(topic, this\.timelineMore\?\.get\(tKey\) \?\? 0\)/, "统计区的时间线倒序展示最近几个并支持展开更早的 Task");
  assert.match(main, /for \(const task of timelineTasks\(topic\)\)/, "Task 卡片按时间线排");
  assert.doesNotMatch(main, /卡片合并 \$\{|ids\.map\(\(id\) => div\(\)/, "不写长状态文案，不按卡片切小格");
  assert.match(main, /bar\(cardCounts\(\{ status \}\)/, "每个 Task 一条进度条");
  assert.match(main, /v\.total\)\)\)\s*.child\(div\(\)\.min_w\(30\)[^\n]*\$\{v\.merged\}\/\$\{v\.goal\}/, "总卡片进度条右侧和 Task 行一样写全 Topic 的 x/y");
});

test("free text typed in panel dialogs reaches hd_dispatch as --opt=value, so text starting with a dash is not read as an option", async () => {
  const { readFileSync } = await import("node:fs");
  const main = readFileSync(new URL("../cc-dispatch/mods/cc-dispatch/main.js", import.meta.url), "utf8");
  assert.doesNotMatch(main, /"--(title|text|detail|line|decision|note)",\s*[a-z]/, "用户输入的自由文本用 `--title=${title}` 这样的单参数传给 hd_dispatch：分开传时以 - 开头的内容会被当成参数报错");
  assert.match(main, /`--text=\$\{text\}`/);
});

test("every skill that runs topic start without ids first picks a Topic by the shared rule", async () => {
  const { readFileSync, readdirSync } = await import("node:fs");
  const root = new URL("../../", import.meta.url);
  const shared = readFileSync(new URL("shared/herdr.md", root), "utf8");
  assert.match(shared, /^### 归到哪个 Topic\r?\n/m);
  assert.match(splitHeadings(shared).sections.find((section) => section.title === "归到哪个 Topic").body, /topic list/);
  const skills = readdirSync(new URL("skills/", root)).filter((d) => d.startsWith("cc-herdr-dispatch-"));
  const missing = skills.filter((d) => {
    const doc = readFileSync(new URL(`skills/${d}/SKILL.md`, root), "utf8");
    return doc.includes("topic start") && !doc.includes("shared/herdr.md「归到哪个 Topic」");
  });
  assert.deepEqual(missing, [], "add: --topic、--task、--parent 都没收到时，先按 shared/herdr.md「归到哪个 Topic」选 Topic");
});

const repoRoot = new URL("../../", import.meta.url);
const rulePaths = readdirSync(new URL("shared/", repoRoot)).filter((name) => /^herdr.*\.md$/.test(name)).map((name) => `shared/${name}`).sort();
const ruleHeadings = new Map(rulePaths.map((path) => [path, splitHeadings(readFileSync(new URL(path, repoRoot), "utf8")).sections.map((section) => section.title)]));

function markdownPaths(directory, recursive = true) {
  return readdirSync(new URL(directory, repoRoot), { withFileTypes: true }).flatMap((entry) => {
    const path = `${directory}${entry.name}`;
    if (entry.isDirectory()) return recursive ? markdownPaths(`${path}/`) : [];
    return entry.isFile() && entry.name.endsWith(".md") ? [path] : [];
  }).sort();
}

function ruleReferenceErrors(path, text) {
  const errors = [];
  let fenced = false; // a file tree in a code block names files without pointing at a rule
  for (const [index, line] of text.split("\n").entries()) {
    if (/^\s*```/.test(line)) fenced = !fenced;
    for (const match of line.matchAll(/\[?(shared\/herdr[\w-]*\.md)(?:\]\(([^)\n]+)\))?((?:「[^」\n]*」)*)/g)) {
      const [, target, link, anchors] = match;
      const headings = ruleHeadings.get(target);
      const available = `现有标题：${headings?.map((title) => `「${title}」`).join("、") || "（文件不存在或没有标题）"}`;
      const location = `${path}:${index + 1}`;
      if (!headings) errors.push(`${location}: 缺少文件 ${target}；${available}`);
      if (link && !existsSync(new URL(link, new URL(path, repoRoot)))) errors.push(`${location}: 缺少链接文件 ${link}（${target}）；${available}`);
      if (!anchors && !fenced) errors.push(`${location}: ${target} 缺少「标题」引用；${available}`);
      for (const anchor of anchors.matchAll(/「([^」]*)」/g)) {
        if (headings && !headings.includes(anchor[1])) errors.push(`${location}: ${target} 缺少标题「${anchor[1]}」；${available}`);
      }
    }
  }
  return errors;
}

test("shared rule files each fit in one read under 24000 bytes", () => {
  const oversized = rulePaths.filter((path) => statSync(new URL(path, repoRoot)).size >= 24000);
  assert.deepEqual(oversized, [], `规则文件必须小于 24000 字节：${oversized.join("、")}`);
});

test("every shared rule volume is referenced by a SKILL.md", () => {
  const skills = markdownPaths("skills/").filter((path) => /^skills\/[^/]+\/SKILL\.md$/.test(path));
  const references = new Set(skills.flatMap((path) => [...readFileSync(new URL(path, repoRoot), "utf8").matchAll(/shared\/herdr[\w-]*\.md/g)].map((match) => match[0])));
  const missing = rulePaths.filter((path) => path.startsWith("shared/herdr-") && !references.has(path));
  assert.deepEqual(missing, [], `分册缺少 SKILL.md 读取入口：${missing.join("、")}`);
});

function assertRuleReferences(paths) {
  const errors = paths.flatMap((path) => ruleReferenceErrors(path, readFileSync(new URL(path, repoRoot), "utf8")));
  assert.equal(errors.length, 0, errors.join("\n"));
}

test("skills and shared rule references name existing files and exact headings", () => {
  assertRuleReferences([...markdownPaths("skills/"), ...markdownPaths("shared/", false)]);
});

test("README rule references name existing files and exact headings", () => {
  assertRuleReferences(["README.md", ...markdownPaths("herdr/cc-dispatch/", false)]);
});

test("shared rule reference diagnostics locate missing files, titles and link targets", () => {
  assert.deepEqual(ruleReferenceErrors("skills/cc-herdr-dispatch-dev/SKILL.md", "[shared/herdr.md](shared/herdr.md)「归到哪个 Topic」「通用守则」"), []);
  const errors = ruleReferenceErrors("README.md", "\nshared/herdr-missing.md「不存在」\nshared/herdr.md「不存在」\nshared/herdr.md\n[shared/herdr.md](missing.md)「通用守则」");
  assert.deepEqual(ruleReferenceErrors("README.md", "```\nshared/herdr.md   核心\n```"), []);
  assert.equal(errors.length, 4);
  assert.match(errors[0], /README\.md:2: 缺少文件 shared\/herdr-missing\.md；现有标题：/);
  assert.match(errors[1], /README\.md:3: shared\/herdr\.md 缺少标题「不存在」；现有标题：.*「归到哪个 Topic」/);
  assert.match(errors[2], /README\.md:4: shared\/herdr\.md 缺少「标题」引用；现有标题：/);
  assert.match(errors[3], /README\.md:5: 缺少链接文件 missing\.md/);
});

test("skills load the core and Task dispatch rules according to their role", () => {
  const skills = markdownPaths("skills/").filter((path) => /^skills\/cc-herdr-dispatch-[^/]+\/SKILL\.md$/.test(path));
  for (const path of skills) {
    const text = readFileSync(new URL(path, repoRoot), "utf8");
    const opening = text.split(/^## (?:运行状态|输入|1\. 进入工作区)/m)[0];
    assert.match(opening, /shared\/herdr\.md/, `${path}: 开始时应读核心`);
    assert.doesNotMatch(opening, /shared\/herdr-(?!dispatch\.md)[\w-]+\.md/, `${path}: 分册应在对应情形出现时读`);
    if (/cc-herdr-dispatch-(?:topic|ops)\//.test(path)) {
      assert.doesNotMatch(text, /shared\/herdr-(?:dispatch|takeover-run|tidy)\.md/, `${path}: 非 Task skill 按自身职责读规则`);
    } else {
      assert.match(opening, /shared\/herdr-dispatch\.md/, `${path}: Task 开始时应读派发规则`);
    }
  }
});
