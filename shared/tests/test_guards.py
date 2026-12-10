"""Guards over the dispatch table and the skill texts: the table is sound, every role a skill dispatches exists
for its kind, files the skills point at exist, and models and efforts live only in config/dispatch.json."""
import importlib.util
import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("hd_config", ROOT / "shared" / "scripts" / "hd_config.py")
cfg = importlib.util.module_from_spec(spec)
sys.modules["hd_config"] = cfg
spec.loader.exec_module(cfg)

COORDINATOR_SKILL = "cc-herdr-dispatch-topic"
SKILLS = sorted((ROOT / "skills").glob("cc-herdr-dispatch-*"))
SHARED_TEXTS = [ROOT / "shared" / "herdr.md", ROOT / "shared" / "survey.md"]
# shared texts used by these kinds' skills: the roles they dispatch must exist for each
SHARED_USERS = {"survey.md": ("dev", "fix")}
ROLE_RE = re.compile(r"--role\s+([a-z][a-z-]*)")
MODEL_RE = re.compile(r"--effort\s+(low|medium|high|xhigh|max)|gemini-\d|Gemini \d|gpt-\d|claude-(opus|sonnet|haiku|fable)",
                      re.I)


def texts(skill: Path):
    return [p for p in skill.rglob("*.md") if not p.is_symlink() and "shared" not in p.relative_to(skill).parts]


class Table(unittest.TestCase):
    def test_the_table_is_sound(self):
        table = json.loads((ROOT / "config" / "dispatch.json").read_text())
        self.assertEqual(cfg.problems(table), [])

    def test_a_malformed_table_names_what_to_fix(self):
        table = json.loads((ROOT / "config" / "dispatch.json").read_text())
        table["limits"]["workers"] = 0
        table["tasks"]["dev"]["gate"] = "maybe"
        table["tasks"]["review"]["roles"]["reviewer"]["fallback"] = "codex"  # itself
        del table["tasks"]["report"]
        del table["tasks"]["dev"]["merge"]
        table["tasks"]["design"]["pick"] = "later"
        bad = "\n".join(cfg.problems(table))
        for field in ("limits.workers", "tasks.dev.gate", "tasks.review.roles.reviewer.fallback", "tasks must have",
                      "tasks.dev.merge", "tasks.design.pick"):
            self.assertIn(field, bad)

    def test_a_role_takes_the_agent_defaults_unless_it_names_its_own(self):
        table = json.loads((ROOT / "config" / "dispatch.json").read_text())
        table["tasks"]["dev"]["roles"]["implementer"]["effort"] = "high"
        c = cfg.route("dev", "implementer", table)
        self.assertEqual((c.agent, c.model, c.effort), ("codex", table["agents"]["codex"]["model"], "high"))
        with self.assertRaises(cfg.TableError):
            cfg.route("dev", "nobody", table)


class TableFile(unittest.TestCase):
    """The panel's model editor reads and saves the table with `hd_dispatch.py table`."""

    def setUp(self):
        import os, subprocess, tempfile
        self.dir = Path(tempfile.mkdtemp())
        self.path = self.dir / "dispatch.json"
        self.path.write_text((ROOT / "config" / "dispatch.json").read_text())
        env = dict(os.environ, CC_HD_TABLE=str(self.path))
        self.hd = lambda *args: subprocess.run([sys.executable, str(ROOT / "shared" / "scripts" / "hd_dispatch.py"),
                                                "table", *args], capture_output=True, text=True, env=env)

    def tearDown(self):
        import shutil
        shutil.rmtree(self.dir)

    def test_saving_keeps_the_files_layout_so_an_unchanged_table_writes_the_same_bytes(self):
        text = (ROOT / "config" / "dispatch.json").read_text()
        self.assertEqual(cfg.dumps(json.loads(text)), text)

    def test_a_save_is_checked_against_the_version_read_and_the_tables_rules(self):
        read = json.loads(self.hd().stdout)
        self.assertEqual(read["problems"], [])
        table = read["table"]
        table["agents"]["codex"]["model"] = "gpt-next"
        table["tasks"]["dev"]["roles"]["implementer"]["effort"] = "high"
        broken = json.loads(json.dumps(table))
        broken["agents"]["agy"]["effort"] = "huge"
        bad = self.hd("--save", json.dumps(broken), "--base", read["version"])
        self.assertIn("FAILURE=TABLE", bad.stdout)
        self.assertIn("agents.agy.effort", bad.stdout)
        saved = self.hd("--save", json.dumps(table), "--base", read["version"])
        self.assertEqual(saved.returncode, 0, saved.stdout)
        on_disk = json.loads(self.path.read_text())
        self.assertEqual(on_disk["agents"]["codex"]["model"], "gpt-next")
        self.assertEqual(on_disk["tasks"]["dev"]["roles"]["implementer"], {"agent": "codex", "fallback": "ask", "effort": "high"})
        stale = self.hd("--save", json.dumps(table), "--base", read["version"])
        self.assertIn("FAILURE=TABLE_CHANGED", stale.stdout)


class Skills(unittest.TestCase):
    def test_front_matter_reads_as_yaml(self):
        """A stray quote inside a quoted value breaks the whole header, and Claude Code then lists the skill
        under its first heading. Write quotes inside a quoted value as \\" or leave them out."""
        broken = []
        for skill in SKILLS:
            text = (skill / "SKILL.md").read_text()
            head = text.split("---\n")[1] if text.startswith("---\n") else ""
            keys = {}
            for line in head.splitlines():
                key, _, value = line.partition(": ")
                keys[key] = value
                if value.startswith('"') and not re.fullmatch(r'"(?:[^"\\]|\\.)*"', value):
                    broken.append(f"{skill.name}: {key} has a quote that ends the value early")
            for key in ("name", "description"):
                if not keys.get(key):
                    broken.append(f"{skill.name}: no {key} in the front matter")
        self.assertEqual(broken, [])

    def test_every_role_a_skill_dispatches_is_in_the_table_for_its_kind(self):
        table = json.loads((ROOT / "config" / "dispatch.json").read_text())
        missing = []
        for skill in SKILLS:
            kind = skill.name.removeprefix("cc-herdr-dispatch-")
            for p in texts(skill):
                for role in ROLE_RE.findall(p.read_text()):
                    if role not in table["tasks"].get(kind, {}).get("roles", {}):
                        missing.append(f"{p.relative_to(ROOT)}: {kind} has no role {role}")
        for p in SHARED_TEXTS:
            for role in ROLE_RE.findall(p.read_text()):
                for kind in SHARED_USERS.get(p.name, ()):
                    if role not in table["tasks"][kind]["roles"]:
                        missing.append(f"{p.relative_to(ROOT)}: {kind} has no role {role}")
        self.assertEqual(missing, [], "add the role to config/dispatch.json or use one it has")

    def test_every_dispatch_names_a_role(self):
        bare = []
        for p in [*(t for s in SKILLS for t in texts(s)), *SHARED_TEXTS]:
            for m in re.finditer(r"\$HD run\b[^`]*?(?=\n\S|\n\n|```)", p.read_text(), re.S):
                if "--role" not in m.group(0) and "<角色>" not in m.group(0):
                    bare.append(f"{p.relative_to(ROOT)}: {m.group(0)[:60]}")
        self.assertEqual(bare, [], "every `$HD run` in a skill gives --role (the table picks agent, model, effort)")

    def test_no_model_or_effort_is_written_into_skill_texts(self):
        found = []
        for p in [*(t for s in SKILLS for t in texts(s)), *SHARED_TEXTS]:
            for n, line in enumerate(p.read_text().splitlines(), 1):
                if MODEL_RE.search(line):
                    found.append(f"{p.relative_to(ROOT)}:{n}: {line.strip()[:80]}")
        self.assertEqual(found, [], "models and efforts belong in config/dispatch.json only")

    def test_no_model_is_written_into_the_scripts(self):
        found = []
        for p in sorted((ROOT / "shared" / "scripts").glob("*.py")):
            for n, line in enumerate(p.read_text().splitlines(), 1):
                if re.search(r"gpt-\d|gemini-\d+-[a-z]+|claude-(opus|sonnet|haiku|fable)-\d", line):
                    found.append(f"{p.name}:{n}")
        self.assertEqual(found, [], "models belong in config/dispatch.json only")

    def test_files_the_skills_point_at_exist(self):
        broken = []
        for skill in SKILLS:
            for p in texts(skill):
                body = p.read_text()
                for target in re.findall(r"\]\(([^)#\s]+)\)", body):
                    if "://" in target:
                        continue
                    if not (p.parent / target).exists() and not (skill / target).exists():
                        broken.append(f"{p.relative_to(ROOT)} → {target}")
                for target in re.findall(r"\$SKILL_DIR/([\w./-]+\.\w+)", body):
                    if not (skill / target).exists():
                        broken.append(f"{p.relative_to(ROOT)} → $SKILL_DIR/{target}")
        self.assertEqual(broken, [])


class Kinds(unittest.TestCase):
    def test_every_kind_has_its_skill_and_every_list_of_kinds_names_them_all(self):
        kinds = set(cfg.KINDS)
        self.assertEqual({s.name.removeprefix("cc-herdr-dispatch-") for s in SKILLS
                          if s.name != COORDINATOR_SKILL}, kinds,
                         "each Task kind has its skill; the coordinator skill is not a Task kind")
        handoff = (ROOT / "shared" / "scripts" / "hd_handoff.py").read_text()
        listed = set(re.findall(r'"(\w+)"', re.search(r"SKILL_KINDS = \(([^)]*)\)", handoff).group(1)))
        self.assertEqual(listed, kinds - {"dev"}, "hd_handoff.SKILL_KINDS: every kind but dev (the default)")
        mod = ROOT / "herdr" / "cc-dispatch" / "mods" / "cc-dispatch"
        for name, pattern, extra in (("model.js", r"export const KINDS = \[([^\]]*)\]", {"probe"}),
                                     ("main.js", r"const TASK_KINDS = \[([^\]]*)\]", set())):
            listed = set(re.findall(r'"(\w+)"', re.search(pattern, (mod / name).read_text()).group(1)))
            self.assertEqual(listed, kinds | extra, f"{name} lists every Task kind")
        guide = re.search(r"const KIND_GUIDE = \{(.*?)\n\};", (mod / "main.js").read_text(), re.S).group(1)
        self.assertEqual(set(re.findall(r"^  (\w+): \{", guide, re.M)), kinds, "main.js KIND_GUIDE explains every kind")


if __name__ == "__main__":
    unittest.main()
