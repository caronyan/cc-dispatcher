import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import test from "node:test";

// Only these checks validate the repository's own table and its role names.
const allowed = new Set([
  "shared/tests/test_guards.py:test_the_table_is_sound",
  "shared/tests/test_guards.py:test_every_role_a_skill_dispatches_is_in_the_table_for_its_kind",
]);
// Literal paths, concatenated strings and components passed to join/resolve or pathlib.
const tablePath = /["'`/]config(?:\/|\/?["'`]\s*[,/+]\s*["'`]\/?)dispatch\.json["'`]/g;

test("dispatch tests use the fixture instead of the user's table", () => {
  const errors = [];
  for (const dir of ["herdr/tests", "shared/tests"]) {
    const root = new URL(`../../${dir}/`, import.meta.url);
    for (const file of readdirSync(root, { recursive: true })) {
      if (!/\.(?:[cm]?[jt]s|py)$/.test(file)) continue;
      const source = readFileSync(new URL(file, root), "utf8");
      for (const match of source.matchAll(tablePath)) {
        const before = source.slice(0, match.index);
        const method = [...before.matchAll(/^[ \t]*def (\w+)\(/gm)].at(-1)?.[1];
        if (allowed.has(`${dir}/${file}:${method}`)) continue;
        errors.push(`${dir}/${file}:${before.split("\n").length} 改读 herdr/tests/fixtures 下的样例`);
      }
    }
  }
  assert.equal(errors.length, 0, errors.join("\n"));
});
