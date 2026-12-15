import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

const source = readFileSync(new URL("../cc-dispatch/mods/cc-dispatch/main.js", import.meta.url), "utf8");

test("each dialog role is routed to exactly one dialog", () => {
  const start = source.indexOf("\n  renderDialog() {");
  assert.ok(start >= 0, "renderDialog not found");
  const end = source.indexOf("\n  }\n", start);
  const body = source.slice(start, end);
  const roles = [];
  for (const m of body.matchAll(/^    if \(p\.role === "([^"]+)"\)/gm)) roles.push(m[1]);
  for (const m of body.matchAll(/^    if \(\[([^\]]+)\]\.includes\(p\.role\)\)/gm)) {
    for (const r of m[1].matchAll(/"([^"]+)"/g)) roles.push(r[1]);
  }
  const seen = new Set(), dupes = new Set();
  for (const r of roles) (seen.has(r) ? dupes : seen).add(r);
  assert.deepEqual([...dupes], [],
    "renderDialog routes these roles more than once; later branches are unreachable. Give each dialog its own role name.");
  assert.ok(roles.length > 5, "parsed too few roles; update this check if renderDialog changed shape");
});
