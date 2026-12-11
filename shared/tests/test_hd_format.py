"""Data version checks reject unsupported repositories before command side effects."""
import argparse
import contextlib
import hashlib
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from test_hd_dispatch import Env, HD, module


class FormatState(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="hd-format-")
        self.addCleanup(self.temporary.cleanup)
        self.repo = Path(self.temporary.name).resolve() / "repo"
        self.repo.mkdir()
        self.root = self.repo / ".cc-dispatch"
        self.fmt = module("hd_format")
        self.fmt.LATEST = 3
        self.fmt.GLOBAL = Path(self.temporary.name) / "global"

    def write(self, relative, content="{}"):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        return path

    def test_absent_empty_and_precreated_empty_runs_are_new_without_writes(self):
        for directory in (None, self.root, self.root / "dev-x"):
            with self.subTest(directory=directory):
                if directory:
                    directory.mkdir(parents=True, exist_ok=True)
                before = self.fmt.fingerprint(self.repo)
                self.assertEqual(self.fmt.state(self.repo), ("NEW", None))
                self.assertTrue(self.fmt.is_current(self.repo))
                self.assertEqual(before, self.fmt.fingerprint(self.repo))
                self.assertFalse((self.root / "format.json").exists())

    def test_empty_business_directories_are_new(self):
        for name in ("topics", "messages", "handoffs"):
            (self.root / name).mkdir(parents=True)
        self.assertEqual(self.fmt.state(self.repo), ("NEW", None))

    def test_unversioned_business_data_is_outdated_even_at_latest_zero(self):
        for relative in ("topics/t/topic.json", "messages/m.json", "handoffs/b/batch.json",
                         "dev-x/state.json", "dev-x/control.json", "dev-x/agents/a/meta.json"):
            with self.subTest(relative=relative):
                self.write(relative)
                for latest in (0, 3):
                    self.fmt.LATEST = latest
                    self.assertEqual(self.fmt.state(self.repo), ("OUTDATED", 0))
                    self.assertFalse(self.fmt.is_current(self.repo))
                    before = self.fmt.fingerprint(self.repo)
                    self.assertFalse(self.fmt.ensure_current(self.repo))
                    self.assertEqual(before, self.fmt.fingerprint(self.repo))
                shutil.rmtree(self.root)

    def test_versioned_empty_agent_directory_is_business_data(self):
        (self.root / "dev-x" / "agents").mkdir(parents=True)
        self.assertEqual(self.fmt.state(self.repo), ("OUTDATED", 0))

    def test_explicit_versions(self):
        for version, status in ((0, "OUTDATED"), (2, "OUTDATED"), (3, "CURRENT"), (4, "NEWER")):
            with self.subTest(version=version):
                self.write("format.json", json.dumps({"format": version}))
                self.assertEqual(self.fmt.state(self.repo), (status, version))
                self.assertEqual(self.fmt.is_current(self.repo), status == "CURRENT")

    def test_invalid_version_values_are_bad(self):
        for content in ("broken", "[]", "null", "{}", '{"format":-1}', '{"format":true}',
                        '{"format":false}', '{"format":2.0}', '{"format":"3"}', '{"format":null}'):
            with self.subTest(content=content):
                self.write("format.json", content)
                self.assertEqual(self.fmt.state(self.repo), ("BAD", None))

    def test_interrupted_has_priority_and_never_recreates_data(self):
        for marker in (".cc-dispatch.old", ".cc-dispatch.migrating"):
            path = self.repo / marker
            path.mkdir()
            for content in (None, "broken", '{"format":3}'):
                with self.subTest(marker=marker, content=content):
                    if content is not None:
                        self.write("format.json", content)
                    before = self.fmt.fingerprint(self.repo)
                    self.assertEqual(self.fmt.state(self.repo), ("INTERRUPTED", None))
                    self.assertFalse(self.fmt.ensure_current(self.repo))
                    self.assertEqual(before, self.fmt.fingerprint(self.repo))
            path.rmdir()
            shutil.rmtree(self.root)

    def test_ensure_and_require_stamp_new_repositories(self):
        self.assertTrue(self.fmt.ensure_current(self.repo))
        self.assertEqual((self.root / "format.json").read_text(), '{"format":3}\n')
        self.assertEqual(self.fmt.state(self.repo), ("CURRENT", 3))
        with mock.patch.object(self.fmt, "write_latest") as write:
            self.fmt.require_current(self.repo)
            self.assertTrue(self.fmt.ensure_current(self.repo))
            write.assert_not_called()
        shutil.rmtree(self.root)
        self.fmt.require_current(self.repo)
        self.assertEqual(self.fmt.state(self.repo), ("CURRENT", 3))

    def test_atomic_write_preserves_previous_file_on_replace_failure(self):
        self.write("format.json", '{"format":2}\n')
        before = self.fmt.fingerprint(self.repo)
        with mock.patch.object(self.fmt.os, "replace", side_effect=OSError("replace failed")):
            with self.assertRaises(OSError):
                self.fmt.write_latest(self.repo)
        self.assertEqual(before, self.fmt.fingerprint(self.repo))

    def test_require_reports_machine_fields_and_failure_without_mutations(self):
        cases = ((None, "DATA_OUTDATED", "0"), ("broken", "DATA_FORMAT_BAD", "None"),
                 ('{"format":4}', "DATA_FORMAT_NEWER", "4"))
        self.write("topics/t/topic.json")
        for content, failure, number in cases:
            with self.subTest(failure=failure):
                if content is not None:
                    self.write("format.json", content)
                before = self.fmt.fingerprint(self.repo)
                with contextlib.redirect_stdout(io.StringIO()) as output, self.assertRaises(SystemExit) as exited:
                    self.fmt.require_current(self.repo)
                self.assertEqual(exited.exception.code, 3)
                self.assertEqual(output.getvalue().splitlines()[-4:],
                                 [f"REPO={self.repo}", f"FORMAT={number}", "LATEST=3", f"FAILURE={failure}"])
                self.assertEqual(before, self.fmt.fingerprint(self.repo))

    def test_fingerprint_orders_paths_and_includes_symlink_targets_without_following(self):
        self.write("b", "second")
        self.write("a", "first")
        target = self.repo / "outside"
        target.mkdir()
        (target / "private").write_text("original")
        (self.root / "link").symlink_to(target, target_is_directory=True)
        (self.root / "broken").symlink_to("missing")
        entries = {"a": b"first", "b": b"second", "link": os.fsencode(str(target)), "broken": b"missing"}
        expected = hashlib.sha256(b"".join(name.encode() + b"\0" + hashlib.sha256(content).hexdigest().encode() + b"\n"
                                          for name, content in sorted(entries.items()))).hexdigest()
        self.assertEqual(self.fmt.fingerprint(self.root), expected)
        (target / "private").write_text("changed")
        self.assertEqual(self.fmt.fingerprint(self.root), expected)
        self.write("a", "changed")
        self.assertNotEqual(self.fmt.fingerprint(self.root), expected)
        self.assertEqual(self.fmt.fingerprint(self.repo / "absent"), "absent")

    def test_mod_hash_ignores_only_the_install_record(self):
        self.write("main.js", "code")
        before = self.fmt.mod_hash(self.root)
        self.write(".cc-dispatcher", "install record")
        self.assertEqual(self.fmt.mod_hash(self.root), before)
        self.assertNotEqual(self.fmt.fingerprint(self.root), before)
        self.write("nested/.cc-dispatcher", "business")
        self.assertNotEqual(self.fmt.mod_hash(self.root), before)

    def test_ops_lock_is_exclusive_releases_and_uses_the_resolved_repo_key(self):
        expected = hashlib.sha256(str(self.repo.resolve()).encode()).hexdigest()[:16]
        self.assertEqual(self.fmt.repo_key(self.repo / ".." / "repo"), expected)
        with self.assertRaisesRegex(RuntimeError, "release"):
            with self.fmt.ops_lock(self.repo):
                with self.assertRaises(self.fmt.Busy) as busy:
                    with self.fmt.ops_lock(self.repo):
                        self.fail("the second lock must not be acquired")
                self.assertEqual(busy.exception.path, self.fmt.GLOBAL / "locks" / f"{expected}.lock")
                raise RuntimeError("release")
        with self.fmt.ops_lock(self.repo):
            pass

    def test_waiting_ops_lock_acquires_after_release(self):
        acquired, waiting = threading.Event(), threading.Event()

        def worker():
            waiting.set()
            with self.fmt.ops_lock(self.repo, wait=True):
                acquired.set()

        with self.fmt.ops_lock(self.repo):
            thread = threading.Thread(target=worker, daemon=True)
            thread.start()
            self.assertTrue(waiting.wait(2))
            self.assertFalse(acquired.wait(0.05))
        thread.join(2)
        self.assertTrue(acquired.is_set())


class EntryGates(unittest.TestCase):
    def setUp(self):
        self.w = Env()
        self.addCleanup(shutil.rmtree, self.w.root)
        patch = mock.patch.dict(os.environ, self.w.env())
        patch.start()
        self.addCleanup(patch.stop)
        self.hd = module()
        self.fmt = self.hd.hd_format
        latest = mock.patch.object(self.fmt, "LATEST", 3)
        latest.start()
        self.addCleanup(latest.stop)

    def invoke(self, *args):
        with mock.patch.object(sys, "argv", [str(HD), *map(str, args)]), contextlib.redirect_stdout(io.StringIO()) as output:
            try:
                self.hd.main()
                code = 0
            except SystemExit as exited:
                code = exited.code
        return code, output.getvalue()

    def unsupported(self, kind):
        root = self.w.repo / ".cc-dispatch"
        version = root / "format.json"
        if kind == "OUTDATED":
            version.unlink()
            (self.w.run_dir / "state.json").write_text("{}")
        elif kind == "BAD":
            version.write_text("broken")
        elif kind == "NEWER":
            version.write_text('{"format":4}')
        else:
            root.rename(self.w.repo / ".cc-dispatch.old")

    def test_every_repository_command_refuses_unsupported_data_before_side_effects(self):
        commands = [
            ("topic", "list", "--repo", self.w.repo),
            ("topic", "start", "--repo", self.w.repo, "--run", self.w.run_dir),
            ("topic", "init", "--repo", self.w.repo, "--title", "new"),
            ("runs", "--repo", self.w.repo),
            ("ask", "--list", "--run", self.w.run_dir),
            ("status", "--run", self.w.run_dir),
            ("wait", "--run", self.w.run_dir),
            ("handoff", "--run", self.w.run_dir),
            ("handoff", "--all", "--repo", self.w.repo, "--notes", self.w.root / "notes.md"),
            ("retire", "--run", self.w.run_dir),
            ("collect", "--run", self.w.run_dir),
            ("cleanup", "--run", self.w.run_dir),
            ("pause", "--run", self.w.run_dir),
            ("resume", "--run", self.w.run_dir),
            ("stop", "--run", self.w.run_dir),
            ("recover", "--run", self.w.run_dir),
            ("takeover", "--run", self.w.run_dir),
            ("release", "--topic", "t", "--repo", self.w.repo),
            ("handoff", "--cancel", "--batch", self.w.repo / ".cc-dispatch" / "handoffs" / "batch"),
            ("takeover", "--batch", self.w.repo / ".cc-dispatch" / "handoffs" / "batch"),
        ]
        failures = {"OUTDATED": "DATA_OUTDATED", "BAD": "DATA_FORMAT_BAD",
                    "NEWER": "DATA_FORMAT_NEWER", "INTERRUPTED": "MIGRATION_INTERRUPTED"}
        for kind, failure in failures.items():
            self.unsupported(kind)
            before = self.fmt.fingerprint(self.w.root)
            for command in commands:
                with self.subTest(kind=kind, command=command[:2]):
                    code, output = self.invoke(*command)
                    self.assertEqual(code, 3, output)
                    self.assertTrue(output.endswith(f"FAILURE={failure}\n"), output)
                    self.assertEqual(before, self.fmt.fingerprint(self.w.root))
                    self.assertFalse(self.hd.REPOS.exists())
                    self.assertFalse(list(self.w.root.rglob("*.lock")))
            if kind == "INTERRUPTED":
                self.assertFalse((self.w.repo / ".cc-dispatch").exists())
                (self.w.repo / ".cc-dispatch.old").rename(self.w.repo / ".cc-dispatch")
            self.fmt.write_latest(self.w.repo)

    def test_topic_fallback_gate_runs_before_remembering_the_repo(self):
        self.unsupported("OUTDATED")
        with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(SystemExit) as exited:
            self.hd.topic_repo(argparse.Namespace(repo=str(self.w.repo)))
        self.assertEqual(exited.exception.code, 3)
        self.assertFalse(self.hd.REPOS.exists())

    def test_topic_without_repo_resolves_git_top_level_before_writing(self):
        self.unsupported("BAD")
        previous = Path.cwd()
        try:
            os.chdir(self.w.repo)
            code, output = self.invoke("topic", "list")
        finally:
            os.chdir(previous)
        self.assertEqual(code, 3)
        self.assertIn("FAILURE=DATA_FORMAT_BAD", output)
        self.assertFalse(self.hd.REPOS.exists())

    def test_repo_argument_inside_git_is_checked_at_the_repository_root(self):
        self.unsupported("BAD")
        subdirectory = self.w.repo / "src"
        subdirectory.mkdir()
        code, output = self.invoke("runs", "--repo", subdirectory)
        self.assertEqual(code, 3, output)
        self.assertIn("FAILURE=DATA_FORMAT_BAD", output)
        self.assertFalse((subdirectory / ".cc-dispatch").exists())

    def test_multi_repo_failure_does_not_stamp_an_earlier_new_repository(self):
        self.unsupported("BAD")
        new = self.w.root / "new"
        new.mkdir()
        code, output = self.invoke("clean", "plan", "--repo", new, "--repo", self.w.repo, "--json")
        self.assertEqual(code, 0, output)
        plan = json.loads(output)
        for kind in ("tidy", "archived", "orphans"):
            self.assertIn(str(self.w.repo), plan["kinds"][kind]["blocked"])
        self.assertIsNone(plan["kinds"]["backups"].get("blocked"))
        self.assertIn("items", plan["kinds"]["backups"])
        self.assertFalse((new / ".cc-dispatch").exists())

    def test_first_topic_start_stamps_a_precreated_empty_run(self):
        (self.w.repo / ".cc-dispatch" / "format.json").unlink()
        result = self.w.hd("topic", "start", "--repo", str(self.w.repo), "--run", str(self.w.run_dir))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((self.w.repo / ".cc-dispatch" / "format.json").read_text(),
                         f'{{"format":{module("hd_format").LATEST}}}\n')
        self.assertTrue((self.w.run_dir / "state.json").exists())

    def test_ungated_commands_and_extensions_bypass_repository_checks(self):
        self.unsupported("BAD")
        commands = (("gate", "--kind", "dev"), ("table",), ("snapshot", "--dir", str(self.w.repo)))
        for command in commands:
            with self.subTest(command=command[0]):
                with mock.patch.object(self.fmt, "require_current", side_effect=AssertionError("unexpected gate")):
                    code, output = self.invoke(*command)
                self.assertEqual(code, 0, output)
        for command in self.hd.UNGATED:
            self.hd.gate_repo(argparse.Namespace(cmd=command, repo=str(self.w.repo)))
        for name in ("hd_migrate", "hd_ops"):
            registered = module(name).register(argparse.ArgumentParser().add_subparsers())
            self.assertTrue(registered)
            self.assertLessEqual(set(registered), self.hd.UNGATED)

    def test_registered_handlers_are_added_to_the_parser_and_dispatch(self):
        handler = mock.Mock()

        def register(sub):
            sub.add_parser("check").add_argument("--repo")
            return {"check": handler}

        with mock.patch.object(self.hd._sibling("hd_ops"), "register", side_effect=register):
            code, output = self.invoke("check", "--repo", self.w.repo)
        self.assertEqual(code, 0, output)
        self.assertEqual(handler.call_args.args[0].repo, str(self.w.repo))

    def test_cross_repository_scans_skip_business_data_and_count_live_labels(self):
        self.fmt.write_latest(self.w.repo)
        old = self.w.root / "old"
        meta = old / ".cc-dispatch" / "dev-old" / "agents" / "a" / "meta.json"
        meta.parent.mkdir(parents=True)
        meta.write_text("broken business data")
        (self.w.run_dir / "control.json").write_text('{"state":"running"}')
        self.hd.REPOS.parent.mkdir(parents=True)
        self.hd.REPOS.write_text(f"{old}\n{self.w.repo}\n")
        self.hd.QUEUE.write_text(json.dumps([{"run": str(meta.parents[2]), "call": "a"},
                                             {"run": str(self.w.run_dir), "call": "b"}]))
        live = {"state": "live", "status": {"state": "working"},
                "labels": {"cc.dir": str(meta.parents[2]), "cc.call": "a"}}
        terminals = [live, {**live, "state": "finished"}, {**live, "status": "idle"},
                     {**live, "labels": {"cc.dir": str(old) + "-other/dev-run", "cc.call": "c"}},
                     {**live, "name": "legacy-helper", "labels": {"cc.dir": str(meta.parents[2])}},
                     {**live, "labels": {}}]
        original = self.hd.read_json

        def checked_read(path, default):
            self.assertFalse(Path(path).is_relative_to(old), f"unsupported business read: {path}")
            return original(path, default)

        with mock.patch.object(self.hd, "read_json", side_effect=checked_read), \
                mock.patch.object(self.hd, "hc_json", return_value={"terminals": terminals}) as listed, \
                contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(self.hd.working_helpers(), [str(meta.parents[2]) + "/a", str(meta.parents[2]) + "/legacy-helper"])
            self.assertEqual([row["call"] for row in self.hd.queue_rows()], ["b"])
            self.assertNotIn(old, self.hd.purge_known_repos([old, self.w.repo]))
        self.assertGreaterEqual(output.getvalue().count(f"OUTDATED={old}"), 3)
        listed.assert_called_once_with("ls")

    def test_retro_and_handoff_reject_before_reading_or_writing_business_data(self):
        retro, handoff = module("hd_retro"), module("hd_handoff")
        package = self.w.run_dir / "handoff" / "1"
        package.mkdir(parents=True)
        (package / "handoff.json").write_text("broken")
        self.unsupported("BAD")
        output = self.w.root / "digest.md"
        operations = (
            lambda: retro.runs_of(self.w.repo, 14, False),
            lambda: retro.cmd_digest(argparse.Namespace(root=str(self.w.repo), run=[str(self.w.run_dir)],
                                                        out=str(output))),
            lambda: retro.cmd_mark(argparse.Namespace(root=str(self.w.repo), run=[str(self.w.run_dir)], retro="retro-x")),
            lambda: handoff.read(package),
        )
        before = self.fmt.fingerprint(self.w.root)
        for operation in operations:
            with self.subTest(operation=operation), contextlib.redirect_stdout(io.StringIO()) as text:
                with self.assertRaises(SystemExit) as exited:
                    operation()
                self.assertEqual(exited.exception.code, 3)
                self.assertTrue(text.getvalue().endswith("FAILURE=DATA_FORMAT_BAD\n"))
                self.assertEqual(before, self.fmt.fingerprint(self.w.root))

    def test_retro_explicit_run_checks_its_own_repository(self):
        self.fmt.write_latest(self.w.repo)
        old = self.w.root / "old"
        run = old / ".cc-dispatch" / "dev-old"
        (run / "agents").mkdir(parents=True)
        retro = module("hd_retro")
        with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(SystemExit) as exited:
            retro.cmd_digest(argparse.Namespace(root=str(self.w.repo), run=[str(run)], out=str(self.w.root / "out.md")))
        self.assertEqual(exited.exception.code, 3)
        self.assertFalse((self.w.root / "out.md").exists())

    def test_retro_rejection_does_not_initialize_an_unrelated_new_root(self):
        self.unsupported("BAD")
        new = self.w.root / "new"
        new.mkdir()
        retro = module("hd_retro")
        args = argparse.Namespace(root=str(new), run=[str(self.w.run_dir)],
                                  out=str(self.w.root / "out.md"), retro="retro-x")
        before = self.fmt.fingerprint(self.w.root)
        for command in (retro.cmd_digest, retro.cmd_mark):
            with self.subTest(command=command.__name__), contextlib.redirect_stdout(io.StringIO()):
                with self.assertRaises(SystemExit) as exited:
                    command(args)
                self.assertEqual(exited.exception.code, 3)
                self.assertEqual(before, self.fmt.fingerprint(self.w.root))

    def test_copied_handoff_checks_the_recorded_run_repository(self):
        package = self.w.root / "copied"
        package.mkdir()
        handoff = module("hd_handoff")
        (package / "handoff.json").write_text(json.dumps({"format": handoff.FORMAT, "run": str(self.w.run_dir)}))
        self.unsupported("BAD")
        before = self.fmt.fingerprint(self.w.root)
        with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(SystemExit) as exited:
            handoff.read(package)
        self.assertEqual(exited.exception.code, 3)
        self.assertEqual(before, self.fmt.fingerprint(self.w.root))

    def test_handoff_without_a_repository_run_does_not_initialize_arbitrary_parents(self):
        package = self.w.root / "copied"
        package.mkdir()
        handoff = module("hd_handoff")
        (package / "handoff.json").write_text(json.dumps({"format": handoff.FORMAT,
                                                           "run": str(self.w.root / "other" / "run")}))
        before = self.fmt.fingerprint(self.w.root)
        self.assertEqual(handoff.read(package)["_dir"], str(package))
        self.assertEqual(before, self.fmt.fingerprint(self.w.root))


if __name__ == "__main__":
    unittest.main()
