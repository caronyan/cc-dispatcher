import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import test from "node:test";
import { takeoverPrompt, taskTakeoverPrompt, topicTakeoverPrompt } from "../cc-dispatch/mods/cc-dispatch/model.js";

function commandArgs(command) {
  const parsed = spawnSync("sh", ["-c", `set -- ${command}; printf '%s\\000' "$@"`], { encoding: "utf8" });
  assert.equal(parsed.status, 0, parsed.stderr);
  return parsed.stdout.split("\0").slice(0, -1);
}

const commands = (prompt) => Array.from(prompt.matchAll(/`(python3 [^`]+)`/g), (match) => match[1]);

for (const [name, root] of [["spaces", "/my project"], ["single quotes", "/my project's tools"]]) {
  const run = { dir: `${root}/.cc-dispatch/dev-one`, hd: `${root}/shared/scripts/hd_dispatch.py`, kind: "dev" };

  test(`run takeover commands preserve paths with ${name} as single arguments`, () => {
    const [command] = commands(takeoverPrompt(run));
    assert.deepEqual(commandArgs(command), ["python3", run.hd, "takeover", "--run", run.dir]);
  });

  test(`Task takeover commands preserve paths with ${name} and force only a live main agent`, () => {
    for (const live of [false, true]) for (const done of [false, true]) {
      const [command] = commands(taskTakeoverPrompt(run, { id: "k1", title: "Task" }, live, done));
      assert.deepEqual(commandArgs(command), [
        "python3", run.hd, "takeover", "--run", run.dir, ...(live ? ["--force"] : []),
      ]);
    }
  });
}

test("Topic takeover and peer commands retain quoted paths and their existing arguments", () => {
  const hd = "/my project's tools/shared/scripts/hd_dispatch.py", repo = "/my project's repo";
  const topic = { id: "A", title: "Topic" };
  for (const live of [false, true]) {
    const [takeover, peers] = commands(topicTakeoverPrompt(topic, hd, repo, live));
    assert.deepEqual(commandArgs(takeover), [
      "python3", hd, "topic", "takeover", "--topic", "A", "--repo", repo, ...(live ? ["--force"] : []),
    ]);
    assert.deepEqual(commandArgs(peers), ["python3", hd, "topic", "peers", "--topic", "A", "--repo", repo]);
  }
});
