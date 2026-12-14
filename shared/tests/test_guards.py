"""Guards over the dispatch table and the skill texts: the table is sound, every role a skill dispatches exists
for its kind, files the skills point at exist, and models and efforts live only in config/dispatch.json."""
import argparse
import ast
import hashlib
import importlib.util
import inspect
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("hd_config", ROOT / "shared" / "scripts" / "hd_config.py")
cfg = importlib.util.module_from_spec(spec)
sys.modules["hd_config"] = cfg
spec.loader.exec_module(cfg)

NON_TASK_SKILLS = {"cc-herdr-dispatch-topic", "cc-herdr-dispatch-ops", "cc-herdr-dispatch-gig"}
SKILLS = sorted((ROOT / "skills").glob("cc-herdr-dispatch-*"))
SHARED_TEXTS = sorted((ROOT / "shared").glob("*.md"))
# shared texts used by these kinds' skills: the roles they dispatch must exist for each
SHARED_USERS = {"survey.md": ("dev", "fix")}
ROLE_RE = re.compile(r"--role\s+([a-z][a-z-]*)")
MODEL_RE = re.compile(r"--effort\s+(low|medium|high|xhigh|max)|gemini-\d|Gemini \d|gpt-\d|claude-(opus|sonnet|haiku|fable)",
                      re.I)


def texts(skill: Path):
    return [p for p in skill.rglob("*.md") if not p.is_symlink() and "shared" not in p.relative_to(skill).parts]


def dispatch_commands():
    dispatch_spec = importlib.util.spec_from_file_location("guard_hd_dispatch", ROOT / "shared/scripts/hd_dispatch.py")
    dispatch = importlib.util.module_from_spec(dispatch_spec)
    sys.modules[dispatch_spec.name] = dispatch
    dispatch_spec.loader.exec_module(dispatch)
    with patch.object(argparse.ArgumentParser, "parse_args", autospec=True, side_effect=SystemExit) as parse_args:
        try:
            dispatch.main()
        except SystemExit:
            pass
    parser = parse_args.call_args.args[0]

    def children(parser):
        return {name: children(child) for action in parser._actions
                if isinstance(action, argparse._SubParsersAction) for name, child in action.choices.items()}

    return children(parser)


def command_paths(root):
    paths = [root / "README.md", *(root / "shared").glob("*.md"),
             *(root / "herdr/cc-dispatch").glob("*.md"),
             *(root / "shared/scripts").glob("*.py"),
             *(root / "herdr/cc-dispatch/mods").rglob("*.js")]
    paths.extend(path for path in (root / "skills").rglob("*")
                 if path.suffix in {".md", ".json", ".py", ".js", ".sh", ".txt"}
                 and not {"fixtures", "tests", "shared"}.intersection(path.relative_to(root / "skills").parts))
    return sorted({path for path in paths if path.is_file() and not path.is_symlink()})


COMMAND_RE = re.compile(
    r'''(?:\$(?:HD\b|\{HD\})["']?|(?:\bpython3\s+["']?(?:[^\s`"']*/)?|(?<=[`"'])|^[ \t]+)hd_dispatch\.py["']?)'''
    r'''(?P<words>(?:[ \t]+[a-z][a-z-]*){1,3})''', re.M)
PANEL_COMMAND_RE = re.compile(
    r"\b(?:topicCmd\([^;]*?|sh\(\s*(?P<script>TOPIC|CONTROL)_SCRIPT\s*,\s*|"
    r"(?:const|let)\s+(?:args|argv|command|\w*(?:Args|Argv))\s*=\s*)\[(?P<items>[^\]]*)\]", re.S)
JS_WORD_RE = re.compile(r'''\s*(["'])(?P<word>[a-z][a-z-]*)\1\s*(?:,|$)''')


def command_reference_errors(path, text, commands):
    references = [(match.start("words"), match.group("words").split()) for match in COMMAND_RE.finditer(text)]
    if path.suffix == ".js":
        for match in PANEL_COMMAND_RE.finditer(text):
            items = match.group("items")
            offset = items.find(",") + 1 if match.group("script") else 0
            words = []
            first_word = offset
            while word := JS_WORD_RE.match(items, offset):
                if not words:
                    first_word = word.start("word")
                words.append(word.group("word"))
                offset = word.end()
            if words:
                references.append((match.start("items") + first_word, words))
    errors = []
    replacements = {"sweep": "clean plan/run --kind=orphans", "purge": "clean plan/run/request --kind=archived",
                    "tidy": "clean plan/run --kind=tidy", "delete": "clean request --kind=archived",
                    "topic delete": "clean request --kind=archived"}
    for offset, words in references:
        choices = commands
        prefix = []
        for word in words:
            prefix.append(word)
            if word not in choices:
                name = " ".join(prefix)
                replacement = replacements.get(name, "hd_dispatch.py " + " ".join(prefix[:-1] + ["--help"]))
                line = text.count("\n", 0, offset) + 1
                errors.append(f"{path}:{line} 用了不存在的子命令 {name}，改用 {replacement}")
                break
            choices = choices[word]
            if not choices:
                break
    return errors


class Commands(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.commands = dispatch_commands()

    def errors(self, root):
        return [error for path in command_paths(root)
                for error in command_reference_errors(path.relative_to(root), path.read_text(), self.commands)]

    def test_documented_and_panel_commands_exist_in_argparse(self):
        self.assertEqual(self.errors(ROOT), [], "文档、面板参数和脚本提示必须使用 argparse 现存命令")

    def test_temporary_document_with_removed_command_fails_the_guard(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "README.md").write_text("清理机器\npython3 $HD sweep plan\n")
            with self.assertRaisesRegex(AssertionError, "README.md:2 用了不存在的子命令 sweep，改用 clean"):
                self.assertEqual(self.errors(root), [])

    def test_removed_commands_in_scripts_panel_arrays_and_nested_commands_are_located(self):
        examples = [
            ("skills/example/SKILL.md", "\npython3 $HD tidy plan", "tidy"),
            ("shared/herdr-example.md", "\n`hd_dispatch.py purge run`", "purge"),
            ("shared/scripts/example.py", '\nprint("python3 shared/scripts/hd_dispatch.py delete --run DIR")', "delete"),
            ("shared/scripts/example.py", '\nprint("hd_dispatch.py sweep plan")', "sweep"),
            ("shared/scripts/example.py", "\n  hd_dispatch.py sweep plan", "sweep"),
            ("herdr/cc-dispatch/mods/cc-dispatch/main.js", '\nawait topicCmd(io(on), hd, ["sweep", "plan"]);', "sweep"),
            ("herdr/cc-dispatch/mods/cc-dispatch/main.js", "\nawait topicCmd(io(on), hd, ['topic', 'delete', '--topic', id]);", "topic delete"),
            ("herdr/cc-dispatch/mods/cc-dispatch/main.js", '\nconst args = ["sweep", "plan"];', "sweep"),
            ("herdr/cc-dispatch/mods/cc-dispatch/loader.js", '\nawait sh(TOPIC_SCRIPT, [hd, "purge", "plan"]);', "purge"),
            ("herdr/cc-dispatch/mods/cc-dispatch/loader.js", '\nawait sh(CONTROL_SCRIPT, [r.hd ?? "", "tidy", r.dir]);', "tidy"),
            ("README.md", '\npython3 "$HD" clean missing', "clean missing"),
            ("README.md", "\npython3 ${HD} migrate restore missing", "migrate restore missing"),
        ]
        for name, text, command in examples:
            with self.subTest(path=name, command=command):
                errors = command_reference_errors(Path(name), text, self.commands)
                self.assertEqual(len(errors), 1, errors)
                self.assertIn(f"{name}:2 用了不存在的子命令 {command}，改用 ", errors[0])

    def test_multiline_panel_command_reports_the_command_line(self):
        text = 'await topicCmd(io(on), hd, [\n  "topic", "delete",\n  "--topic", id]);'
        errors = command_reference_errors(Path("main.js"), text, self.commands)
        self.assertEqual(len(errors), 1, errors)
        self.assertIn("main.js:2 用了不存在的子命令 topic delete，改用 clean", errors[0])

    def test_current_commands_and_unrelated_panel_arrays_are_accepted(self):
        text = '''python3 $HD clean plan --kind=tidy
python3 shared/scripts/hd_dispatch.py check --brief
python3 $HD migrate restore plan --repo DIR
await topicCmd(io(on), hd, ["topic", "task-edit", "--topic", id]);
await topicCmd(io(on), hd, ["clean", "run", "--plan", id]);
await sh(TOPIC_SCRIPT, ["", "owner-input", "--terminal", terminal]);
await sh(CONTROL_SCRIPT, [r.hd ?? "", "handover", r.dir]);
const states = ["paused", "stopping", "handoff"];
// The repositories hd_dispatch.py has worked in.
hd_dispatch.py reaches Topic data only through a Store.
'''
        self.assertEqual(command_reference_errors(Path("main.js"), text, self.commands), [])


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
                if p.is_relative_to(ROOT / "skills/cc-herdr-dispatch-gig") and "--agent" in m.group(0):
                    continue
                if "--role" not in m.group(0) and "<角色>" not in m.group(0):
                    bare.append(f"{p.relative_to(ROOT)}: {m.group(0)[:60]}")
        self.assertEqual(bare, [], "every `$HD run` gives --role or, in the gig skill only, --agent")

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
                          if s.name not in NON_TASK_SKILLS}, kinds,
                         "each Task kind has its skill; non-Task skills are excluded")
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


def format_structure(value):
    if isinstance(value, dict):
        return {key: format_structure(item) for key, item in sorted(value.items())}
    if isinstance(value, list):
        shapes = {json.dumps(format_structure(item), ensure_ascii=False, sort_keys=True) for item in value}
        return {"array": [json.loads(shape) for shape in sorted(shapes)]}
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    return "string"


def current_format_snapshot():
    import shutil
    from test_hd_dispatch import Env

    world = Env()
    try:
        def command(*args, **env):
            result = world.hd(*map(str, args), **env)
            if result.returncode:
                raise AssertionError(result.stdout + result.stderr)
            return world.kv(result)

        repo = world.repo
        first = command("topic", "init", "--repo", repo, "--title", "格式快照")['TOPIC']
        peer = command("topic", "init", "--repo", repo, "--title", "接收方")['TOPIC']
        task = command("topic", "task-add", "--repo", repo, "--topic", first,
                       "--title", "快照任务", "--kind", "dev", HC_TERMINAL_ID="")['TASK']
        command("topic", "start", "--repo", repo, "--topic", first, "--task", task,
                "--run", world.run_dir)
        world.dispatch(mode="read")
        asks = world.root / "asks-input.json"
        asks.write_text(json.dumps({"choice": {"kind": "question", "title": "选择下一步", "card": "T1",
                                              "context": "完整上下文", "options": [{"key": "A", "label": "继续", "detail": "执行下一步"}]}}))
        command("ask", "--run", world.run_dir, "--add", asks)
        command("topic", "msg", "--repo", repo, "--topic", first, "--to", peer, "--text", "进度消息",
                "--kind", "question", "--as-user", HC_TERMINAL_ID="")
        notes = world.root / "handoff-notes.md"
        notes.write_text("快照中的交接进度与后续工作。\n")
        batch = command("handoff", "--all", "--repo", repo, "--notes", notes, "--why", "manual")['BATCH']
        gig = command("gig", "start", "--dir", repo, "--topic", first, "--title", "临时核对")["RUN"]
        identifiers = {first: "topic", peer: "peer", Path(batch).name: "batch", Path(gig).name: "gig-x"}
        snapshot = {}
        root = repo / ".cc-dispatch"
        for path in sorted(root.rglob("*.json")):
            relative = path.relative_to(root).as_posix()
            for identifier, name in identifiers.items():
                relative = relative.replace(identifier, name)
            snapshot[relative] = format_structure(json.loads(path.read_text()))
        return dict(sorted(snapshot.items()))
    finally:
        shutil.rmtree(world.root)


class Migrations(unittest.TestCase):
    folder = ROOT / "shared" / "scripts" / "migrations"

    def test_step_numbers_latest_and_test_classes_agree(self):
        import test_migrations

        steps = sorted(self.folder.glob("m*.py"))
        numbers = []
        tested = [cls.STEP for _, cls in inspect.getmembers(test_migrations, inspect.isclass)
                  if issubclass(cls, unittest.TestCase) and hasattr(cls, "STEP")]
        for path in steps:
            match = re.fullmatch(r"m(\d{4})_[a-z_]+\.py", path.name)
            self.assertIsNotNone(match, path.name)
            number = int(match.group(1))
            numbers.append(number)
            self.assertEqual(tested.count(path.stem), 1, f"{path.name} 必须有一个独立测试类")
            step_spec = importlib.util.spec_from_file_location("migrations." + path.stem, path)
            module = importlib.util.module_from_spec(step_spec)
            step_spec.loader.exec_module(module)
            self.assertEqual(module.FROM, number - 1)
            self.assertTrue(module.TITLE)
            self.assertTrue(callable(module.apply))
        self.assertEqual(numbers, list(range(1, len(steps) + 1)))
        self.assertEqual(int((self.folder / "LATEST").read_text()), len(steps))

    def test_permanent_sources_match_sums(self):
        sources = sorted([self.folder / "_common.py", *self.folder.glob("m*.py")])
        expected = "".join(f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}\n" for path in sources)
        self.assertEqual((self.folder / "SUMS").read_text(), expected,
                         "永久迁移内容变化：核实历史步骤并显式更新 SUMS")

    def test_steps_import_only_the_standard_library_and_permanent_helpers(self):
        forbidden = {"hd_dispatch", "hd_store", "hd_format"}
        for path in sorted(self.folder.glob("*.py")):
            with self.subTest(path=path.name):
                for node in ast.walk(ast.parse(path.read_text())):
                    if isinstance(node, ast.Import):
                        names = [alias.name for alias in node.names]
                    elif isinstance(node, ast.ImportFrom):
                        names = [node.module or "", *(alias.name for alias in node.names)]
                    else:
                        continue
                    self.assertFalse(any(set(name.split(".")) & forbidden for name in names), names)
                    if isinstance(node, ast.ImportFrom) and node.module == "migrations._common":
                        continue
                    imports = [alias.name for alias in node.names] if isinstance(node, ast.Import) else [node.module or ""]
                    for name in imports:
                        self.assertIn(name.split(".")[0], sys.stdlib_module_names,
                                      f"{path.name} 不得依赖会随版本变化的业务模块：{name}")

    def test_current_writers_match_the_latest_format_snapshot(self):
        fixture = ROOT / "shared" / "tests" / "fixtures" / "format" / "latest.json"
        self.assertEqual(current_format_snapshot(), json.loads(fixture.read_text()),
                         "数据格式变了：新增迁移步骤 mNNNN 并更新快照")


if __name__ == "__main__":
    unittest.main()
