"""Migration plans and directory switches preserve concurrent writes and backups."""
import argparse
import contextlib
import fcntl
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from dispatch_fixture import TABLE_FIXTURE
from test_hd_dispatch import HD, module


class Interrupted(BaseException):
    pass


class Migration(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="hd-migrate-")
        self.addCleanup(self.temporary.cleanup)
        self.world = Path(self.temporary.name).resolve()
        self.migrate = module("hd_migrate")
        self.fmt = self.migrate.hd_format
        self.repo = self.make_repo("repo")
        steps = self.world / "steps"
        shutil.copytree(HD.parent / "migrations", steps)
        table = self.world / "table.json"
        shutil.copyfile(TABLE_FIXTURE, table)
        self.patch(mock.patch.object(self.fmt, "GLOBAL", self.world / "global"))
        self.patch(mock.patch.object(self.fmt, "MIGRATIONS", steps))
        self.patch(mock.patch.dict(os.environ, CC_HD_HOME=str(self.world / "preview"),
                                   CC_HD_TABLE=str(table), CC_DISPATCH_REPOS=str(self.world / "global" / "repos")))

    def patch(self, patcher):
        value = patcher.start()
        self.addCleanup(patcher.stop)
        return value

    def make_repo(self, name):
        repo = self.world / name
        repo.mkdir()
        source = Path(__file__).parent / "fixtures" / "format" / "v0" / "dispatch"
        shutil.copytree(source, repo / ".cc-dispatch")
        subprocess.run(["git", "init", "-q", str(repo)], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo), "-c", "user.name=fixture", "-c", "user.email=fixture@example.invalid",
                        "commit", "-q", "--allow-empty", "-m", "fixture"], check=True, capture_output=True)
        return repo

    def invoke(self, *arguments):
        parser = argparse.ArgumentParser()
        handlers = self.migrate.register(parser.add_subparsers(dest="cmd", required=True))
        args = parser.parse_args(["migrate", *map(str, arguments)])
        output = io.StringIO()
        code = 0
        with contextlib.redirect_stdout(output):
            try:
                handlers[args.cmd](args)
            except SystemExit as error:
                code = error.code
        return code, output.getvalue()

    def plan(self, repo=None):
        code, output = self.invoke("plan", "--repo", repo or self.repo, "--json")
        self.assertEqual(code, 0, output)
        return json.loads(output)

    def run_plan(self, plan=None, repo=None):
        return self.invoke("run", "--repo", repo or self.repo, "--plan", (plan or self.plan(repo))["plan"])

    def migrate_ok(self):
        code, output = self.run_plan()
        self.assertEqual(code, 0, output)
        return Path(next(line.split("=", 1)[1] for line in output.splitlines() if line.startswith("BACKUP=")))

    def restore_plan(self, backup, force=False):
        arguments = ["restore", "plan", "--backup", backup, "--repo", self.repo, "--json"]
        if force:
            arguments.append("--force")
        code, output = self.invoke(*arguments)
        self.assertEqual(code, 0, output)
        return json.loads(output)

    def restore(self, backup, force=False, plan=None):
        arguments = ["restore", "run", "--backup", backup, "--repo", self.repo,
                     "--plan", (plan or self.restore_plan(backup, force))["plan"]]
        if force:
            arguments.append("--force")
        return self.invoke(*arguments)

    def clean_lsof(self):
        return mock.patch.object(self.migrate, "_check_open")

    def registered_controllers(self, include_selected=True):
        other = self.make_repo("second")
        for repo, controller in ((self.repo, "first-controller"), (other, "other-controller")):
            (repo / ".cc-dispatch" / "dev-legacy" / "control.json").write_text(json.dumps({"owner": controller}))
        registry = Path(os.environ["CC_DISPATCH_REPOS"])
        registry.parent.mkdir(parents=True, exist_ok=True)
        registry.write_text("\n".join(map(str, [self.repo, other] if include_selected else [other])) + "\n")
        return other

    def test_plan_is_read_only_stable_and_reports_changes(self):
        before = self.fmt.fingerprint(self.world)
        refs = subprocess.run(["git", "-C", str(self.repo), "show-ref"], capture_output=True, check=True).stdout
        first = self.plan()
        self.assertEqual(first["plan"], self.plan()["plan"])
        code, text = self.invoke("plan", "--repo", self.repo)
        self.assertEqual(code, 0, text)
        for field in ("REPO=", "FROM=", "TO=", "CHANGE=", "BACKUP=", "PLAN="):
            self.assertIn(field, text)
        self.assertEqual(first["repos"][0]["from"], 0)
        self.assertEqual(first["repos"][0]["blocked"], [])
        self.assertEqual(before, self.fmt.fingerprint(self.world))
        self.assertEqual(refs, subprocess.run(["git", "-C", str(self.repo), "show-ref"],
                                              capture_output=True, check=True).stdout)
        self.assertFalse((self.world / "global").exists())
        self.assertFalse((self.world / "preview").exists())
        (self.repo / ".cc-dispatch" / "handoffs" / "open").mkdir(parents=True)
        (self.repo / ".cc-dispatch" / "handoffs" / "open" / "batch.json").write_text('{"state":"open"}')
        code, text = self.invoke("plan", "--repo", self.repo)
        self.assertIn("BLOCKED=open handoff batch", text)

    def test_up_to_date_is_reported_and_run_does_not_create_locks(self):
        with self.clean_lsof():
            self.migrate_ok()
        before = self.fmt.fingerprint(self.world)
        plan = self.plan()
        self.assertTrue(plan["repos"][0]["up_to_date"])
        code, output = self.run_plan(plan)
        self.assertEqual(code, 0, output)
        self.assertIn("UP_TO_DATE", output)
        self.assertEqual(before, self.fmt.fingerprint(self.world))

    def test_context_or_step_changes_refuse_old_plan_without_writes(self):
        for change in ("table", "step", "common"):
            with self.subTest(change=change):
                plan = self.plan()
                if change == "table":
                    path = Path(os.environ["CC_HD_TABLE"])
                    table = json.loads(path.read_text())
                    table["tasks"]["dev"]["owner"] = "fixture-other-agent"
                    path.write_text(json.dumps(table))
                else:
                    path = self.fmt.MIGRATIONS / ("m0001_artifacts.py" if change == "step" else "_common.py")
                    path.write_text(path.read_text() + "\n")
                before = self.fmt.fingerprint(self.world)
                code, output = self.run_plan(plan)
                self.assertEqual(code, 3, output)
                self.assertTrue(output.endswith("FAILURE=PLAN_CHANGED\n"), output)
                self.assertEqual(before, self.fmt.fingerprint(self.world))

    def test_every_existing_lock_blocks_without_creating_locks(self):
        names = ("topics/.sample.lock", "topics/.sample.approvals.lock", "topics/_depends.lock",
                 "handoffs/.lock", "handoffs/.stops.lock", ".dev-legacy.lock", ".deliver.lock")
        for name in names:
            with self.subTest(name=name):
                path = self.repo / ".cc-dispatch" / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()
                plan = self.plan()
                before = self.fmt.fingerprint(self.repo)
                with path.open("rb") as stream:
                    fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    code, output = self.run_plan(plan)
                self.assertEqual(code, 3, output)
                self.assertIn("FAILURE=REPO_BUSY", output)
                self.assertIn(name, output)
                self.assertEqual(before, self.fmt.fingerprint(self.repo))

    def test_dispatch_table_changed_while_acquiring_ops_lock_is_refused(self):
        plan = self.plan()
        before = self.fmt.fingerprint(self.repo)
        acquire = self.fmt.ops_lock

        @contextlib.contextmanager
        def change_under_lock(repo):
            with acquire(repo):
                table_path = Path(os.environ["CC_HD_TABLE"])
                table = json.loads(table_path.read_text())
                table["tasks"]["dev"]["owner"] = "fixture-changed-under-lock"
                table_path.write_text(json.dumps(table))
                yield

        with mock.patch.object(self.fmt, "ops_lock", side_effect=change_under_lock):
            code, output = self.run_plan(plan)
        self.assertEqual(code, 3, output)
        self.assertIn("FAILURE=PLAN_CHANGED", output)
        self.assertEqual(before, self.fmt.fingerprint(self.repo))

    def test_selected_context_includes_registered_controllers_and_unregistered_target(self):
        other = self.registered_controllers(include_selected=False)
        topic_path = self.repo / ".cc-dispatch" / "topics" / "sample" / "topic.json"
        topic = json.loads(topic_path.read_text())
        topic["owner"]["terminal"] = "other-controller"
        topic_path.write_text(json.dumps(topic))
        before = self.fmt.fingerprint(self.world)
        plan, _, contexts = self.migrate._plan([self.repo], preview=True)
        self.assertEqual(contexts[1]["controllers"], ["first-controller", "other-controller"])
        self.assertEqual(plan["scope"], [str(self.repo)])
        self.assertEqual([row["repo"] for row in plan["repos"]], [str(self.repo)])
        self.assertEqual(plan["repos"][0]["blocked"], [])
        self.assertEqual(before, self.fmt.fingerprint(self.world))
        with self.clean_lsof():
            code, output = self.run_plan(plan)
        self.assertEqual(code, 0, output)
        self.assertIsNone(json.loads(topic_path.read_text())["owner"]["terminal"])
        self.assertEqual(self.fmt.state(other), ("OUTDATED", 0))
        self.assertEqual(Path(os.environ["CC_DISPATCH_REPOS"]).read_text(), str(other) + "\n")

    def test_other_registered_controller_change_invalidates_selected_plan_without_writes(self):
        other = self.registered_controllers()
        with mock.patch.object(self.migrate, "_tasks", return_value=[]):
            plan = self.plan()
            (other / ".cc-dispatch" / "dev-legacy" / "control.json").write_text('{"owner":"changed-controller"}')
            changed = self.plan()
        self.assertNotEqual(plan["plan"], changed["plan"])
        before = self.fmt.fingerprint(self.world)
        code, output = self.run_plan(plan)
        self.assertEqual(code, 3, output)
        self.assertTrue(output.endswith("FAILURE=PLAN_CHANGED\n"), output)
        self.assertEqual(before, self.fmt.fingerprint(self.world))
        self.assertEqual(self.fmt.state(self.repo), ("OUTDATED", 0))
        self.assertFalse((self.fmt.GLOBAL / "locks").exists())
        self.assertFalse((self.fmt.GLOBAL / "backups").exists())

    def test_controller_change_after_all_locks_refuses_before_backup(self):
        other = self.registered_controllers()
        plan, _, _ = self.migrate._plan([self.repo, other])
        before = self.fmt.fingerprint(self.repo)
        acquire = self.migrate._locks

        @contextlib.contextmanager
        def change_after_locks(source):
            with acquire(source) as held:
                if source.parent == self.repo:
                    (other / ".cc-dispatch" / "dev-legacy" / "control.json").write_text('{"owner":"changed-controller"}')
                yield held

        with mock.patch.object(self.migrate, "_locks", side_effect=change_after_locks), \
                mock.patch.object(self.migrate, "_backup") as backup, \
                mock.patch.object(self.migrate, "_apply") as apply:
            code, output = self.invoke("run", "--repo", self.repo, "--repo", other, "--plan", plan["plan"])
        self.assertEqual(code, 3, output)
        self.assertIn(f"FAILED={self.repo}", output)
        self.assertIn("FAILURE=PLAN_CHANGED", output)
        self.assertNotIn("MIGRATED=", output)
        backup.assert_not_called()
        apply.assert_not_called()
        self.assertEqual(before, self.fmt.fingerprint(self.repo))
        self.assertEqual(self.fmt.state(self.repo), ("OUTDATED", 0))
        self.assertFalse((self.fmt.GLOBAL / "backups").exists())
        for repo in (self.repo, other):
            self.assertFalse((repo / ".cc-dispatch.migrating").exists())

    def test_multiple_controlled_repos_recompute_contexts_after_each_migration(self):
        other = self.registered_controllers()
        Path(os.environ["CC_DISPATCH_REPOS"]).unlink()
        plan, _, contexts = self.migrate._plan([self.repo, other])
        collect = self.migrate._contexts
        execute = self.migrate._apply
        with mock.patch.object(self.migrate, "_contexts", wraps=collect) as collected, \
                mock.patch.object(self.migrate, "_apply", wraps=execute) as applied, self.clean_lsof():
            code, output = self.invoke("run", "--repo", self.repo, "--repo", other, "--plan", plan["plan"])
        self.assertEqual(code, 0, output)
        self.assertEqual(collected.call_count, 3)
        self.assertEqual(applied.call_count, 2)
        for call in applied.call_args_list:
            self.assertEqual(call.args[2], contexts)
        self.assertEqual(self.fmt.state(self.repo), ("CURRENT", self.fmt.LATEST))
        self.assertEqual(self.fmt.state(other), ("CURRENT", self.fmt.LATEST))

    def test_lsof_allows_only_held_lock_descriptors(self):
        lock = self.repo / ".cc-dispatch" / "topics" / ".sample.lock"
        lock.touch()
        with self.migrate._locks(self.repo / ".cc-dispatch") as held:
            old = self.repo / ".cc-dispatch.old"
            self.migrate._rename(self.repo / ".cc-dispatch", old)
            listing = "".join(f"p{os.getpid()}\nf{descriptor}\nn{old / relative}\n" for descriptor, relative in held)
            try:
                for returncode in (0, 1):
                    result = subprocess.CompletedProcess([], returncode, listing, "")
                    with mock.patch.object(self.migrate.subprocess, "run", return_value=result):
                        self.migrate._check_open(old, held)
                    for relative in ("dev-legacy/state.json", "topics/.sample.lock"):
                        with (old / relative).open("rb") as stream:
                            result = subprocess.CompletedProcess([], returncode,
                                listing + f"f{stream.fileno()}\nn{old / relative}\n", "")
                            with mock.patch.object(self.migrate.subprocess, "run", return_value=result):
                                with self.assertRaises(self.migrate.Refused) as caught:
                                    self.migrate._check_open(old, held)
                            self.assertEqual(caught.exception.code, "REPO_BUSY")
                descriptor, relative = held[0]
                for process, number, path in ((os.getpid() + 1, descriptor, old / relative),
                                               (os.getpid(), descriptor + 100, old / relative),
                                               (os.getpid(), descriptor, old / "wrong.lock")):
                    result = subprocess.CompletedProcess([], 0, f"p{process}\nf{number}\nn{path}\n", "")
                    with mock.patch.object(self.migrate.subprocess, "run", return_value=result):
                        with self.assertRaises(self.migrate.Refused):
                            self.migrate._check_open(old, held)
            finally:
                self.migrate._rename(old, self.repo / ".cc-dispatch")
        check = self.migrate._check_open

        def complete_scan(old, held):
            listing = "".join(f"p{os.getpid()}\nf{descriptor}\nn{old / relative}\n" for descriptor, relative in held)
            result = subprocess.CompletedProcess([], 1, listing, "")
            with mock.patch.object(self.migrate.subprocess, "run", return_value=result):
                check(old, held)

        with mock.patch.object(self.migrate, "_check_open", side_effect=complete_scan):
            self.migrate_ok()

    def test_lsof_incomplete_or_failed_results_refuse_switch_and_preserve_data(self):
        lock = self.repo / ".cc-dispatch" / "topics" / ".sample.lock"
        lock.touch()
        plan = self.plan()
        before = self.fmt.fingerprint(self.repo)
        check = self.migrate._check_open
        cases = ("truncated-descriptor", "truncated-process", "missing-newline", "empty-name",
                 "extra-name", "unknown-field", "missing-held-lock", "stderr", "failed-with-lock")
        for case, returncode in ((case, returncode) for case in cases for returncode in (0, 1)):
            with self.subTest(case=case, returncode=returncode):
                def incomplete_scan(old, held):
                    descriptor, relative = held[0]
                    listing = f"p{os.getpid()}\nf{descriptor}\nn{old / relative}\n"
                    if case == "truncated-descriptor":
                        listing += "f999\n"
                    elif case == "truncated-process":
                        listing += "p999\n"
                    elif case == "missing-newline":
                        listing = listing[:-1]
                    elif case == "empty-name":
                        listing += "f999\nn\n"
                    elif case == "extra-name":
                        listing += "n/unknown\n"
                    elif case == "unknown-field":
                        listing += "unknown\n"
                    elif case == "missing-held-lock":
                        held = held + [(descriptor + 100, relative)]
                    result = subprocess.CompletedProcess([], 2 if case == "failed-with-lock" else returncode,
                                                         listing, "incomplete scan" if case == "stderr" else "")
                    with mock.patch.object(self.migrate.subprocess, "run", return_value=result):
                        check(old, held)

                with mock.patch.object(self.migrate, "_check_open", side_effect=incomplete_scan):
                    code, output = self.run_plan(plan)
                self.assertEqual(code, 3, output)
                self.assertIn("FAILURE=REPO_BUSY", output)
                self.assertEqual(before, self.fmt.fingerprint(self.repo))
                self.assertFalse((self.repo / ".cc-dispatch.old").exists())
                self.assertFalse((self.repo / ".cc-dispatch.migrating").exists())

    def test_lsof_absence_failure_and_malformed_results_refuse(self):
        plan = self.plan()
        before = self.fmt.fingerprint(self.repo)
        with mock.patch.dict(os.environ, PATH=str(self.world / "missing-bin")):
            code, output = self.run_plan(plan)
        self.assertEqual(code, 3, output)
        self.assertIn("FAILURE=REPO_BUSY", output)
        self.assertEqual(before, self.fmt.fingerprint(self.repo))
        for returncode in (0, 1):
            result = subprocess.CompletedProcess([], returncode, "", "")
            with mock.patch.object(self.migrate.subprocess, "run", return_value=result):
                self.migrate._check_open(self.repo / ".cc-dispatch", [(123, "topics/.sample.lock")])
        for returncode, stdout, stderr in ((2, "", "failure"), (2, "", ""), (-9, "", ""),
                                           (1, "p123\n", ""), (0, "p123\n", ""),
                                           (0, "", "incomplete scan"), (1, "", "incomplete scan"),
                                           (1, "\n", ""), (1, "", "\n")):
            with self.subTest(returncode=returncode, stdout=stdout, stderr=stderr):
                result = subprocess.CompletedProcess([], returncode, stdout, stderr)
                with mock.patch.object(self.migrate.subprocess, "run", return_value=result):
                    with self.assertRaises(self.migrate.Refused) as caught:
                        self.migrate._check_open(self.repo / ".cc-dispatch", [])
                    self.assertEqual(caught.exception.code, "REPO_BUSY")

    def test_real_lsof_allows_held_locks(self):
        if not shutil.which("lsof"):
            self.skipTest("未找到真实 lsof，无法运行端到端迁移测试")
        root = self.repo / ".cc-dispatch"
        locks = (".deliver.lock", ".dev-legacy.lock", "topics/.sample.lock", "handoffs/.lock")
        for relative in locks:
            (root / relative).parent.mkdir(parents=True, exist_ok=True)
            (root / relative).touch()
        before = self.fmt.fingerprint(root)
        backup = self.migrate_ok()
        self.assertEqual(self.fmt.state(self.repo), ("CURRENT", self.fmt.LATEST))
        self.assertEqual(before, self.fmt.fingerprint(backup / ".cc-dispatch"))
        for relative in locks:
            self.assertTrue((root / relative).is_file())
        self.assertFalse((self.repo / ".cc-dispatch.old").exists())
        self.assertFalse((self.repo / ".cc-dispatch.migrating").exists())

    def test_real_lsof_rejects_subprocess_descriptor_and_preserves_data(self):
        if not shutil.which("lsof"):
            self.skipTest("未找到真实 lsof，无法运行子进程描述符端到端测试")
        state = self.repo / ".cc-dispatch" / "dev-legacy" / "state.json"
        plan = self.plan()
        before = self.fmt.fingerprint(self.repo)
        script = "import sys\nwith open(sys.argv[1], 'rb'):\n    print('ready', flush=True)\n    sys.stdin.read()\n"
        with subprocess.Popen([sys.executable, "-I", "-B", "-c", script, str(state)],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              text=True) as process:
            try:
                self.assertEqual(process.stdout.readline(), "ready\n")
                code, output = self.run_plan(plan)
                self.assertEqual(code, 3, output)
                self.assertIn("FAILURE=REPO_BUSY", output)
                self.assertIn("仍有打开的描述符", output)
                self.assertIn(f"{process.pid}:", output)
                self.assertIn("dev-legacy/state.json", output)
                self.assertEqual(before, self.fmt.fingerprint(self.repo))
                self.assertFalse((self.repo / ".cc-dispatch.old").exists())
                self.assertFalse((self.repo / ".cc-dispatch.migrating").exists())
            finally:
                try:
                    process.communicate(input="", timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.communicate()
            self.assertEqual(process.returncode, 0)

    def test_copy_time_writes_are_preserved_and_refused(self):
        original = self.migrate._copy
        state = self.repo / ".cc-dispatch" / "dev-legacy" / "state.json"

        def copy(source, target):
            original(source, target)
            if target.name == ".cc-dispatch.migrating":
                state.write_text(state.read_text() + "\n")

        with mock.patch.object(self.migrate, "_copy", side_effect=copy), self.clean_lsof():
            code, output = self.run_plan()
        self.assertEqual(code, 3, output)
        self.assertIn("FAILURE=REPO_BUSY", output)
        self.assertIn("dev-legacy/state.json", output)
        self.assertTrue(state.read_text().endswith("\n\n"))
        self.assertFalse((self.repo / ".cc-dispatch.old").exists())
        self.assertFalse((self.repo / ".cc-dispatch.migrating").exists())

    def test_open_descriptor_after_fingerprint_cannot_silently_append(self):
        state = self.repo / ".cc-dispatch" / "dev-legacy" / "state.json"
        before = state.read_bytes()
        with state.open("ab") as stream:
            code, output = self.run_plan()
            stream.write(b"\n")
            stream.flush()
        self.assertEqual(code, 3, output)
        self.assertIn("FAILURE=REPO_BUSY", output)
        self.assertEqual(state.read_bytes(), before + b"\n")

    def test_append_through_preopened_descriptor_after_freeze_is_preserved(self):
        state = self.repo / ".cc-dispatch" / "dev-legacy" / "state.json"
        before = state.read_bytes()
        rename = self.migrate._rename
        with state.open("ab") as stream:
            def append_after_freeze(source, target):
                rename(source, target)
                if target.name == ".cc-dispatch.old":
                    stream.write(b"\n")
                    stream.flush()

            with mock.patch.object(self.migrate, "_rename", side_effect=append_after_freeze):
                code, output = self.run_plan()
        self.assertEqual(code, 3, output)
        self.assertIn("FAILURE=REPO_BUSY", output)
        self.assertEqual(state.read_bytes(), before + b"\n")

    def test_writer_recreating_root_preserves_all_directories(self):
        rename = self.migrate._rename

        def recreate(source, target):
            rename(source, target)
            if target.name == ".cc-dispatch.old":
                root = self.repo / ".cc-dispatch"
                root.mkdir()
                (root / "writer.json").write_text('{"new":"data"}')

        before = self.fmt.fingerprint(self.repo / ".cc-dispatch")
        with mock.patch.object(self.migrate, "_rename", side_effect=recreate), self.clean_lsof():
            code, output = self.run_plan()
        self.assertEqual(code, 3, output)
        self.assertIn("FAILURE=MIGRATION_INTERRUPTED", output)
        self.assertEqual(before, self.fmt.fingerprint(self.repo / ".cc-dispatch.old"))
        self.assertTrue((self.repo / ".cc-dispatch" / "writer.json").exists())
        blocked = self.plan()
        snapshot = self.fmt.fingerprint(self.repo)
        code, output = self.run_plan(blocked)
        self.assertEqual(code, 3, output)
        self.assertEqual(snapshot, self.fmt.fingerprint(self.repo))

    def test_success_backup_and_manifest_match_both_versions(self):
        before = self.fmt.fingerprint(self.repo / ".cc-dispatch")
        with self.clean_lsof():
            backup = self.migrate_ok()
        self.assertEqual(self.fmt.state(self.repo), ("CURRENT", self.fmt.LATEST))
        self.assertEqual(before, self.fmt.fingerprint(backup / ".cc-dispatch"))
        manifest = json.loads((backup / "manifest.json").read_text())
        self.assertEqual(manifest["before"], before)
        self.assertEqual(manifest["after"], self.fmt.fingerprint(self.repo / ".cc-dispatch"))
        self.assertEqual(manifest["repo"], str(self.repo))
        self.assertEqual(self.migrate.validate(self.repo / ".cc-dispatch"), [])

    def test_steps_and_manifest_failures_leave_live_data_unchanged(self):
        for failure in ("step", "manifest"):
            with self.subTest(failure=failure):
                before = self.fmt.fingerprint(self.repo)
                plan = self.plan()
                target = "_apply" if failure == "step" else "_manifest"
                with mock.patch.object(self.migrate, target, side_effect=ValueError("fixture failure")):
                    code, output = self.run_plan(plan)
                self.assertEqual(code, 3, output)
                self.assertIn("FAILURE=FAILED", output)
                self.assertEqual(before, self.fmt.fingerprint(self.repo))

    def test_crash_before_freeze_and_after_first_rename_recover_on_next_run(self):
        for phase in ("step", "freeze"):
            repo = self.make_repo("crash-" + phase)
            rename = self.migrate._rename

            def interrupt(source, target):
                rename(source, target)
                if target.name == ".cc-dispatch.old":
                    raise Interrupted()

            patcher = (mock.patch.object(self.migrate, "_apply", side_effect=Interrupted()) if phase == "step"
                       else mock.patch.object(self.migrate, "_rename", side_effect=interrupt))
            plan = self.plan(repo)
            with patcher, self.assertRaises(Interrupted):
                self.run_plan(plan, repo)
            self.assertEqual(self.fmt.state(repo)[0], "INTERRUPTED")
            self.assertTrue(self.plan(repo)["repos"][0]["recovery"])
            self.assertEqual(self.plan(repo)["plan"], plan["plan"])
            with self.clean_lsof():
                code, output = self.run_plan(plan, repo)
            self.assertEqual(code, 0, output)
            self.assertEqual(self.fmt.state(repo), ("CURRENT", self.fmt.LATEST))

    def test_crash_after_commit_or_partial_cleanup_keeps_manifest_and_can_restore(self):
        for phase in ("commit", "cleanup", "deleted"):
            with self.subTest(phase=phase):
                if phase != "commit":
                    shutil.rmtree(self.repo / ".cc-dispatch")
                    source = Path(__file__).parent / "fixtures" / "format" / "v0" / "dispatch"
                    shutil.copytree(source, self.repo / ".cc-dispatch")
                plan = self.plan()
                before = self.fmt.fingerprint(self.repo / ".cc-dispatch")
                rename, remove = self.migrate._rename, self.migrate.shutil.rmtree

                def interrupt_rename(source, target):
                    rename(source, target)
                    if source.name == ".cc-dispatch.migrating":
                        raise Interrupted()

                def interrupt_remove(path, *args, **kwargs):
                    if Path(path).name == ".cc-dispatch.old":
                        if phase == "deleted":
                            remove(path, *args, **kwargs)
                        else:
                            next(Path(path).rglob("state.json")).unlink()
                        raise Interrupted()
                    return remove(path, *args, **kwargs)

                patcher = (mock.patch.object(self.migrate, "_rename", side_effect=interrupt_rename) if phase == "commit"
                           else mock.patch.object(self.migrate.shutil, "rmtree", side_effect=interrupt_remove))
                with patcher, self.clean_lsof(), self.assertRaises(Interrupted):
                    self.run_plan(plan)
                manifests = list((self.world / "global" / "backups").glob("*/*/manifest.json"))
                backup = max(manifests, key=lambda path: path.parent.parent.name).parent
                self.assertEqual(before, self.fmt.fingerprint(backup / ".cc-dispatch"))
                with self.clean_lsof():
                    code, output = self.restore(backup)
                self.assertEqual(code, 0, output)
                self.assertEqual(before, self.fmt.fingerprint(self.repo / ".cc-dispatch"))

    def test_cleanup_error_reports_pending_and_next_run_finishes(self):
        remove = self.migrate.shutil.rmtree

        def fail(path, *args, **kwargs):
            if Path(path).name == ".cc-dispatch.old":
                raise OSError("fixture cleanup")
            return remove(path, *args, **kwargs)

        with mock.patch.object(self.migrate.shutil, "rmtree", side_effect=fail), self.clean_lsof():
            code, output = self.run_plan()
        self.assertEqual(code, 3, output)
        self.assertIn("CLEANUP_PENDING=", output)
        with self.clean_lsof():
            code, output = self.run_plan()
        self.assertEqual(code, 0, output)
        self.assertEqual(self.fmt.state(self.repo), ("CURRENT", self.fmt.LATEST))

    def test_regular_commands_reject_residue_without_recreating_root(self):
        (self.repo / ".cc-dispatch").rename(self.repo / ".cc-dispatch.old")
        before = self.fmt.fingerprint(self.repo)
        result = subprocess.run([sys.executable, "-B", str(HD), "topic", "list", "--repo", str(self.repo)],
                                capture_output=True, text=True, env=dict(os.environ, CLAUDE_CODE_SESSION_ID="fixture-session"))
        self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
        self.assertIn("FAILURE=MIGRATION_INTERRUPTED", result.stdout)
        self.assertFalse((self.repo / ".cc-dispatch").exists())
        self.assertEqual(before, self.fmt.fingerprint(self.repo))

    def test_multiple_repos_keep_independent_plans_and_continue_after_failure(self):
        other = self.make_repo("second")
        arguments = ["--repo", str(self.repo), "--repo", str(other)]
        code, output = self.invoke("plan", *arguments, "--json")
        plan = json.loads(output)
        apply = self.migrate._apply

        def fail_first(root, steps, contexts, version):
            if root.parent == self.repo:
                raise ValueError("fixture first repo")
            return apply(root, steps, contexts, version)

        with mock.patch.object(self.migrate, "_apply", side_effect=fail_first), self.clean_lsof():
            code, output = self.invoke("run", *arguments, "--plan", plan["plan"])
        self.assertEqual(code, 3, output)
        self.assertEqual(self.fmt.state(other), ("CURRENT", self.fmt.LATEST))
        self.assertEqual(self.fmt.state(self.repo), ("OUTDATED", 0))
        third = self.make_repo("third")
        code, output = self.invoke("plan", "--repo", self.repo, "--repo", third, "--json")
        with self.clean_lsof():
            code, output = self.invoke("run", "--repo", self.repo, "--repo", third, "--plan", json.loads(output)["plan"])
        self.assertEqual(code, 0, output)
        self.assertEqual(self.fmt.state(self.repo), ("CURRENT", self.fmt.LATEST))
        self.assertEqual(self.fmt.state(third), ("CURRENT", self.fmt.LATEST))

    def test_ops_lock_prevents_two_runs_from_executing(self):
        plan, steps, _ = self.migrate._plan([self.repo])
        entered, release = threading.Event(), threading.Event()
        original = self.migrate._copy
        errors = []

        def copy(source, target):
            entered.set()
            if not release.wait(10):
                raise RuntimeError("fixture timeout")
            original(source, target)

        def first():
            try:
                with contextlib.redirect_stdout(io.StringIO()):
                    self.migrate._migrate(self.repo, plan["repos"][0], steps, [self.repo])
            except BaseException as error:
                errors.append(error)

        with mock.patch.object(self.migrate, "_copy", side_effect=copy), self.clean_lsof():
            worker = threading.Thread(target=first)
            worker.start()
            try:
                self.assertTrue(entered.wait(10))
                with self.assertRaises(self.fmt.Busy):
                    self.migrate._migrate(self.repo, plan["repos"][0], steps, [self.repo])
            finally:
                release.set()
                worker.join(10)
        self.assertFalse(worker.is_alive())
        self.assertEqual(errors, [])

    def test_restore_rejects_modified_children_and_force_preserves_safety_backup(self):
        with self.clean_lsof():
            backup = self.migrate_ok()
        target = self.repo / ".cc-dispatch" / "dev-legacy" / "state.json"
        target.write_text(target.read_text() + "\n")
        before = self.fmt.fingerprint(self.repo / ".cc-dispatch")
        code, output = self.restore(backup)
        self.assertEqual(code, 3, output)
        self.assertIn("FAILURE=REPO_BUSY", output)
        self.assertEqual(before, self.fmt.fingerprint(self.repo / ".cc-dispatch"))
        with self.clean_lsof():
            code, output = self.restore(backup, force=True)
        self.assertEqual(code, 0, output)
        safety = Path(next(line.split("=", 1)[1] for line in output.splitlines() if line.startswith("BACKUP=")))
        self.assertEqual(before, self.fmt.fingerprint(safety / ".cc-dispatch"))
        self.assertEqual(self.fmt.fingerprint(backup / ".cc-dispatch"), self.fmt.fingerprint(self.repo / ".cc-dispatch"))

    def test_restore_force_still_refuses_writes_after_safety_backup(self):
        with self.clean_lsof():
            backup = self.migrate_ok()
        copy = self.migrate._copy
        target = self.repo / ".cc-dispatch" / "dev-legacy" / "state.json"
        before = target.read_bytes()

        def write_after_copy(source, destination):
            copy(source, destination)
            if destination.name == ".cc-dispatch" and source == self.repo / ".cc-dispatch":
                target.write_bytes(before + b"\n")

        with mock.patch.object(self.migrate, "_copy", side_effect=write_after_copy), self.clean_lsof():
            code, output = self.restore(backup, force=True)
        self.assertEqual(code, 3, output)
        self.assertIn("FAILURE=REPO_BUSY", output)
        self.assertEqual(target.read_bytes(), before + b"\n")

    def test_restore_refuses_open_append_descriptor_even_with_force(self):
        with self.clean_lsof():
            backup = self.migrate_ok()
        target = self.repo / ".cc-dispatch" / "dev-legacy" / "answers.jsonl"
        target.touch()
        with target.open("ab") as stream:
            code, output = self.restore(backup, force=True)
            stream.write(b'{"kept":true}\n')
            stream.flush()
        self.assertEqual(code, 3, output)
        self.assertIn("FAILURE=REPO_BUSY", output)
        self.assertEqual(target.read_bytes(), b'{"kept":true}\n')

    def test_validate_rejects_json_jsonl_version_and_unbound_run(self):
        with self.clean_lsof():
            self.migrate_ok()
        root = self.repo / ".cc-dispatch"
        (root / "topics" / "sample" / "invalid.json").write_text("broken")
        (root / "messages").mkdir()
        (root / "messages" / "events.jsonl").write_text('{}\ninvalid\n')
        (root / "format.json").write_text('{"format":false}')
        (root / "dev-legacy" / "state.json").write_text('{}')
        problems = self.migrate.validate(root)
        for needle in ("topics/sample/invalid.json", "messages/events.jsonl:2", "format.json", "dev-legacy/state.json"):
            self.assertTrue(any(needle in problem for problem in problems), problems)

    def test_invalid_run_evidence_does_not_block_plan_or_migration(self):
        root = self.repo / ".cc-dispatch"
        artifacts = ("dev-legacy/evidence/x.json", "dev-legacy/agents/a/whatever.json",
                     "dev-legacy/T14-owner-r1/syntax-fixture/synthetic.json",
                     "dev-legacy/originals/hash.json", "dev-legacy/selftest-stdout.json", "extra.json")
        for relative in artifacts:
            path = root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"deliberately invalid JSON\n")
        before = self.fmt.fingerprint(self.world)
        plan = self.plan()
        self.assertEqual(plan["repos"][0]["blocked"], [])
        self.assertEqual(before, self.fmt.fingerprint(self.world))
        with self.clean_lsof():
            code, output = self.run_plan(plan)
        self.assertEqual(code, 0, output)
        self.assertEqual(self.fmt.state(self.repo), ("CURRENT", self.fmt.LATEST))
        self.assertEqual(self.migrate.validate(root), [])
        backup = Path(next(line.split("=", 1)[1] for line in output.splitlines() if line.startswith("BACKUP=")))
        for relative in artifacts:
            with self.subTest(relative=relative):
                self.assertEqual((root / relative).read_bytes(), b"deliberately invalid JSON\n")
                self.assertEqual((backup / ".cc-dispatch" / relative).read_bytes(), b"deliberately invalid JSON\n")

    def test_invalid_state_still_blocks_plan_and_run(self):
        plan = self.plan()
        root = self.repo / ".cc-dispatch"
        (root / "dev-legacy" / "state.json").write_text("invalid state JSON")
        problems = self.migrate.validate(root)
        self.assertTrue(any("dev-legacy/state.json" in problem for problem in problems), problems)
        before = self.fmt.fingerprint(self.world)
        code, output = self.invoke("plan", "--repo", self.repo)
        self.assertEqual(code, 3, output)
        self.assertIn("FAILURE=FAILED", output)
        code, output = self.run_plan(plan)
        self.assertEqual(code, 3, output)
        self.assertIn("FAILURE=FAILED", output)
        self.assertEqual(before, self.fmt.fingerprint(self.world))

    def test_validate_rejects_invalid_owned_files_at_each_boundary(self):
        with self.clean_lsof():
            self.migrate_ok()
        root = self.repo / ".cc-dispatch"
        files = ("topics/sample/nested/data.json", "messages/nested/data.jsonl", "handoffs/nested/data.json",
                 "dev-legacy/control.json", "dev-legacy/asks.json", "dev-legacy/answers.jsonl",
                 "dev-legacy/agents/a/meta.json")
        for relative in files:
            with self.subTest(relative=relative):
                path = root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("invalid JSON")
                try:
                    problems = self.migrate.validate(root)
                    self.assertTrue(any(relative in problem for problem in problems), problems)
                finally:
                    path.unlink()
        self.assertEqual(self.migrate.validate(root), [])

    def test_unknown_terminal_does_not_block_preview(self):
        control = self.repo / ".cc-dispatch" / "dev-legacy" / "control.json"
        control.write_text('{"owner":"fixture-main"}')
        with mock.patch.dict(os.environ, PATH=str(self.world / "absent-bin")):
            plan = self.plan()
        self.assertEqual(plan["repos"][0]["tasks"][0]["live"], "unknown")
        self.assertEqual(plan["repos"][0]["blocked"], [])

    def test_isolated_cli_registers_migrate_without_import_side_effects(self):
        before = self.fmt.fingerprint(self.world)
        result = subprocess.run([sys.executable, "-I", "-B", str(HD), "migrate", "plan",
                                 "--repo", str(self.repo), "--json"], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads(result.stdout)["repos"][0]["blocked"], [])
        self.assertEqual(before, self.fmt.fingerprint(self.world))

    def test_registry_scope_is_used_without_registering_explicit_repos(self):
        registry = Path(os.environ["CC_DISPATCH_REPOS"])
        registry.parent.mkdir()
        registry.write_text(str(self.repo) + "\n")
        before = self.fmt.fingerprint(registry.parent)
        code, output = self.invoke("plan", "--json")
        self.assertEqual(code, 0, output)
        self.assertEqual(json.loads(output)["scope"], [str(self.repo)])
        other = self.make_repo("unregistered")
        code, output = self.invoke("plan", "--repo", other, "--json")
        self.assertEqual(code, 0, output)
        self.assertEqual(json.loads(output)["scope"], [str(other)])
        self.assertEqual(registry.read_text(), str(self.repo) + "\n")
        self.assertEqual(before, self.fmt.fingerprint(self.world / "global"))

    def test_frozen_context_keeps_original_plan_and_controller_identity(self):
        control = self.repo / ".cc-dispatch" / "dev-legacy" / "control.json"
        control.write_text('{"owner":"fixture-terminal"}')
        with mock.patch.object(self.migrate, "_tasks", return_value=[]):
            plan = self.plan()
        original = self.migrate._rename

        def interrupt(source, target):
            original(source, target)
            if target.name == ".cc-dispatch.old":
                raise Interrupted()

        with mock.patch.object(self.migrate, "_rename", side_effect=interrupt), self.assertRaises(Interrupted):
            self.run_plan(plan)
        snapshot = self.fmt.fingerprint(self.world)
        with mock.patch.object(self.migrate, "_tasks", return_value=[]):
            recovered = self.plan()
        self.assertEqual(plan["plan"], recovered["plan"])
        self.assertEqual(snapshot, self.fmt.fingerprint(self.world))
        with self.clean_lsof():
            code, output = self.run_plan(plan)
        self.assertEqual(code, 0, output)
        topic = json.loads((self.repo / ".cc-dispatch" / "topics" / "sample" / "topic.json").read_text())
        self.assertIsNone(topic["owner"]["terminal"])

    def test_restore_interruption_can_finish_cleanup_or_repeat_safely(self):
        with self.clean_lsof():
            backup = self.migrate_ok()
        original = self.migrate._rename

        def interrupt(source, target):
            original(source, target)
            if source.name == ".cc-dispatch.migrating":
                raise Interrupted()

        with mock.patch.object(self.migrate, "_rename", side_effect=interrupt), self.clean_lsof(), self.assertRaises(Interrupted):
            self.restore(backup)
        self.assertEqual(self.fmt.state(self.repo)[0], "INTERRUPTED")
        code, output = self.restore(backup)
        self.assertEqual(code, 0, output)
        self.assertEqual(self.fmt.state(self.repo), ("OUTDATED", 0))
        before = self.fmt.fingerprint(self.world)
        code, output = self.restore(backup)
        self.assertEqual(code, 0, output)
        self.assertEqual(before, self.fmt.fingerprint(self.world))


if __name__ == "__main__":
    unittest.main()
