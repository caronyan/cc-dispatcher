import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdtempSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { loadHandoffPrompt, topicCmd } from "../cc-dispatch/mods/cc-dispatch/loader.js";

for (const [name, folder] of [["spaces", "my project"], ["single quotes", "my project's tools"]]) {
  test(`panel release commands preserve paths with ${name} and use the script's prompt`, async () => {
    const root = mkdtempSync(join(tmpdir(), "cc-release-argv-")), repo = join(root, folder);
    const hd = join(repo, "hd dispatch.py"), batch = join(repo, ".cc-dispatch/handoffs/panel batch");
    const prompt = "  Script prompt: read the batch and confirm the scope before continuing.\n";
    mkdirSync(batch, { recursive: true });
    writeFileSync(join(batch, "prompt.md"), prompt);
    writeFileSync(hd, [
      "import json, sys",
      "from pathlib import Path",
      'repo = Path(sys.argv[sys.argv.index("--repo") + 1])',
      '(repo / "argv.json").write_text(json.dumps(sys.argv[1:]))',
      'batch = repo / ".cc-dispatch/handoffs/panel batch"',
      'print(f"BATCH={batch}\\nPROMPT={batch / \'prompt.md\'}\\nRUNS=1\\nTOPICS=1")',
    ].join("\n"));
    const io = {
      sh: async (script, args) => {
        const result = spawnSync("sh", ["-c", script, "cc-dispatch-panel", ...args], {
          encoding: "utf8", env: { ...process.env, HC_TERMINAL_ID: "panel-terminal" },
        });
        return { code: result.status, stdout: result.stdout, stderr: result.stderr };
      },
      readText: async (path) => readFileSync(path, "utf8"),
    };
    for (const scope of [["--topic", "A"], ["--run", join(repo, ".cc-dispatch/dev one")]]) {
      const args = ["release", ...scope, "--repo", repo, "--as-user"];
      const result = await topicCmd(io, hd, args);
      assert.equal(result.ok, true, result.out);
      assert.deepEqual(JSON.parse(readFileSync(join(repo, "argv.json"), "utf8")), args);
      assert.equal(result.out, `BATCH=${batch}\nPROMPT=${batch}/prompt.md\nRUNS=1\nTOPICS=1`);
      assert.equal(await loadHandoffPrompt(io, { control: { batch } }), prompt);
    }
  });
}
