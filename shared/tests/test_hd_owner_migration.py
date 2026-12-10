"""Workspace migration uses temporary repositories, HOME and fake hc terminals."""
import contextlib
import copy
import io
import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from test_hd_dispatch import Env, module


MIGRATION = Path(__file__).resolve().parents[1] / "scripts" / "hd_owner_migration.py"


class OwnerMigration(unittest.TestCase):
    def setUp(self):
        self.w = Env()
        self.addCleanup(shutil.rmtree, self.w.root)
        env = mock.patch.dict(os.environ, self.w.env())
        env.start()
        self.addCleanup(env.stop)
        self.migration = module("hd_owner_migration")
        self.hd = self.migration.hd
        self.hd.remember_repo(self.w.repo)
        self.backup = self.w.root / "backup"

    def invoke(self, *args, code=0):
        output = io.StringIO()
        with mock.patch.object(sys, "argv", [str(MIGRATION), *map(str, args)]), contextlib.redirect_stdout(output):
            actual = self.migration.main()
        self.assertEqual(actual, code, output.getvalue())
        return output.getvalue()

    def files(self, root=None):
        root = root or self.w.root
        return {str(path.relative_to(root)): path.read_bytes() for path in root.rglob("*") if path.is_file()}

    def repo(self, name="other"):
        repo = self.w.root / name
        repo.mkdir(parents=True, exist_ok=True)
        self.hd.remember_repo(repo)
        return repo

    def topic(self, name="A", repo=None, terminal="t1", **fields):
        repo = repo or self.w.repo
        owner = dict(self.hd.EMPTY_OWNER, terminal=terminal, agent="claude", session="old", space="s1")
        data = self.hd.new_topic_data(name, name, owner)
        data.update(fields)
        self.hd.save_topic(repo, name, data)
        return data

    def task(self, topic="A", repo=None, request=True, **fields):
        repo = repo or self.w.repo
        data = self.hd.load_topic(repo, topic)
        tid = self.hd.add_topic_task(data, "Task", "dev")
        if request:
            data["tasks"][tid]["request"] = {
                "id": "r-" + tid, "type": "dispatch", "target": "owner", "agent": "codex",
                "at": 123, "delivered_at": 456, "delivered_to": "t1", "version": 2,
            }
        data["tasks"][tid].update(fields)
        self.hd.save_topic(repo, topic, data)
        return tid

    def make_run(self, name="dev-active", repo=None, controller="t1", state=None, control=None):
        repo = repo or self.w.repo
        run = repo / ".cc-dispatch" / name
        run.mkdir(parents=True, exist_ok=True)
        self.hd.write_json(run / "state.json", state or {"tasks": {}})
        self.hd.write_json(run / "control.json", {"state": "running", "owner": controller, **(control or {})})
        return run

    def read_topic(self, topic="A", repo=None):
        return self.hd.load_topic(repo or self.w.repo, topic)

    def approvals(self, topic="A", repo=None):
        repo = repo or self.w.repo
        items = []
        for index, (state, op, args) in enumerate((
                ("open", "request", {"task": "k1", "target": "owner", "agent": "codex"}),
                ("open", "request", {"task": "k2"}),
                ("open", "request", {"task": "k3", "target": "new_tab"}),
                ("open", "request", {"items": "b1", "target": "owner"}),
                ("approved", "request", {"task": "k4", "target": "owner"}),
                ("rejected", "request", {"task": "k5", "target": "owner"}),
                ("open", "task-edit", {"task": "k6", "title": "Change"})), 1):
            items.append({"id": f"a{index}", "from": {"topic": "source", "task": None, "run": None},
                          "op": op, "args": args, "summary": "申请", "reason": "用户需要",
                          "created": 1, "state": state, "decided_at": None, "note": None, "result": None})
        data = {"next": len(items) + 1, "items": items}
        self.hd.write_json(self.hd.topic_dir(repo, topic) / "approvals.json", data)
        return data

    def test_open_batches_abort_all_repositories_without_creating_files(self):
        self.topic()
        self.task()
        other = self.repo()
        self.topic(repo=other)
        paths = []
        for repo in (self.w.repo, other):
            batch = repo / ".cc-dispatch" / "handoffs" / "open-batch"
            batch.mkdir(parents=True)
            path = batch / "batch.json"
            self.hd.write_json(path, {"state": "open"})
            paths.append(path)
        before = self.files()
        for flags in ((), ("--dry-run",)):
            with self.subTest(flags=flags):
                output = self.invoke("--backup", self.backup, *flags, code=2)
                for path in paths:
                    self.assertIn(str(path), output)
                self.assertIn("CHANGED=0", output)
                self.assertNotIn("BACKUP=", output)
                self.assertEqual(self.files(), before)
                self.assertFalse(self.backup.exists())

    def test_damaged_state_files_are_all_reported_before_any_write(self):
        self.topic()
        self.task()
        other = self.repo()
        self.topic(repo=other)
        self.make_run(repo=other)
        paths = [self.hd.topic_dir(self.w.repo, "A") / "backlog.json",
                 self.hd.topic_dir(other, "A") / "approvals.json",
                 other / ".cc-dispatch" / "dev-active" / "state.json",
                 other / ".cc-dispatch" / "dev-active" / "control.json",
                 other / ".cc-dispatch" / "messages" / "A.json"]
        for path in paths:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"\xff{damaged")
        before = self.files()
        output = self.invoke("--backup", self.backup, code=2)
        for path in paths:
            self.assertIn(str(path), output)
        self.assertEqual(self.files(), before)
        self.assertFalse(self.backup.exists())

    def test_unreadable_state_aborts_other_repositories(self):
        self.topic()
        self.task()
        other = self.repo()
        path = self.make_run(repo=other) / "state.json"
        before = self.files()
        original = Path.read_bytes

        def read_bytes(candidate):
            if candidate == path:
                raise PermissionError("拒绝读取")
            return original(candidate)

        with mock.patch.object(Path, "read_bytes", read_bytes):
            output = self.invoke("--backup", self.backup, code=2)
        self.assertIn(str(path), output)
        self.assertEqual(self.files(), before)

    def test_backups_include_topic_messages_approvals_and_all_run_states(self):
        self.topic(owner_notes={"file": "owner.md"}, release={"by": "t1"})
        self.task()
        folder = self.hd.topic_dir(self.w.repo, "A")
        self.hd.save_backlog(self.w.repo, "A", {"next_item": 1, "items": []})
        self.approvals()
        self.hd.write_json(folder / "approval-decisions.json", {})
        (folder / "summary.md").write_text("已有结论\n")
        for message in (folder / "messages" / "one.json", self.w.repo / ".cc-dispatch" / "messages" / "A.json"):
            message.parent.mkdir(parents=True, exist_ok=True)
            self.hd.write_json(message, {"items": [{"body": "持久消息"}]})
        run = self.make_run()
        self.make_run("test-finished", state={"finished": 0})
        before = self.files(self.w.repo)
        with mock.patch.object(self.hd, "set_topic_owner", wraps=self.hd.set_topic_owner) as change_owner:
            output = self.invoke("--backup", self.backup)
        self.assertIn(f"BACKUP={self.backup}", output)
        change_owner.assert_called_once()
        self.assertEqual(change_owner.call_args.args[1:], (self.hd.EMPTY_OWNER, "migration"))
        for relative, contents in before.items():
            if not relative.startswith(".cc-dispatch/") or relative.endswith(".lock"):
                continue
            self.assertEqual((self.backup / self.w.repo.name / relative).read_bytes(), contents, relative)
        data = self.read_topic()
        self.assertEqual(data["owner"], self.hd.EMPTY_OWNER)
        self.assertEqual(data["owner_changes"][-1]["why"], "migration")
        self.assertEqual(data["owner_changes"][-1]["to"], {"terminal": None, "agent": None, "session": None})
        self.assertNotIn("owner_notes", data)
        self.assertNotIn("release", data)
        self.assertEqual((run / "control.json").read_bytes(), before[".cc-dispatch/dev-active/control.json"])

    def test_only_owners_controlling_unfinished_runs_are_cleared_across_repositories(self):
        other = self.repo()
        cases = [("running", {}, {}), ("paused", {}, {"state": "paused"}),
                 ("handoff", {}, {"state": "handoff"}), ("finished", {"finished": 0}, {}),
                 ("stopped", {}, {"state": "stopped"}), ("retired", {}, {"retired": {"at": 0}})]
        original = {}
        for name, state, control in cases:
            original[name] = self.topic(name, terminal=name)
            self.make_run("dev-" + name, repo=other, controller=name, state=state, control=control)
        original["idle"] = self.topic("idle", terminal="idle")
        self.invoke("--backup", self.backup)
        for name, _, _ in cases:
            data = self.read_topic(name)
            if name in ("running", "paused", "handoff"):
                self.assertEqual(data["owner"], self.hd.EMPTY_OWNER)
            else:
                self.assertEqual(data, original[name])
        self.assertEqual(self.read_topic("idle"), original["idle"])

    def test_finished_or_abandoned_tasks_and_archived_runs_keep_their_owner(self):
        original = {}
        for name, fields in (("finished", {"finished_at": 0}), ("abandoned", {"abandoned_at": 0}),
                             ("archived", {})):
            self.topic(name, terminal=name)
            self.task(name, run="dev-" + name, **fields)
            run = self.make_run("dev-" + name, controller=name)
            if name == "archived":
                (run / "archived").touch()
            original[name] = self.read_topic(name)
        before = self.files()
        self.assertIn("CHANGED=0", self.invoke("--backup", self.backup))
        self.assertEqual(self.files(), before)
        for name, data in original.items():
            self.assertEqual(self.read_topic(name), data)

    def test_controller_falls_back_to_the_newest_helper_without_changing_parents(self):
        self.topic(terminal="t2")
        self.topic("old", terminal="t1")
        run = self.make_run(controller=None)
        parents = {}
        for name, terminal, started, adopted in (("old", "t1", 1, 0), ("new", "t2", 0, 2)):
            folder = run / "agents" / name
            folder.mkdir(parents=True)
            path = folder / "meta.json"
            self.hd.write_json(path, {"call": name, "agent_dir": str(folder), "parent": terminal,
                                      "started_at": started, "adopted": {"at": adopted}})
            parents[path] = path.read_bytes()
        self.invoke("--backup", self.backup)
        self.assertEqual(self.read_topic()["owner"], self.hd.EMPTY_OWNER)
        self.assertEqual(self.read_topic("old")["owner"]["terminal"], "t1")
        for path, contents in parents.items():
            self.assertEqual(path.read_bytes(), contents)

    def test_all_unstarted_dispatches_are_normalized_and_request_ids_are_preserved(self):
        self.topic()
        requests = {}
        for target in ("owner", "new_tab"):
            for delivered in (None, 0, 123):
                tid = self.task()
                data = self.read_topic()
                request = data["tasks"][tid]["request"]
                request.update(target=target, delivered_at=delivered, approved={"by": "owner", "words": "旧批准"})
                requests[tid] = copy.deepcopy(request)
                self.hd.save_topic(self.w.repo, "A", data)
        self.invoke("--backup", self.backup)
        for tid, before in requests.items():
            request = self.read_topic()["tasks"][tid]["request"]
            self.assertEqual(request, dict(before, target="new_tab", agent="claude", approved={"by": "user"},
                                           delivered_at=None, delivered_to=None))

    def test_started_tasks_and_refine_requests_are_unchanged(self):
        self.topic()
        for fields in ({"run": "dev-started"}, {"started_at": 0}, {"finished_at": 0},
                       {"abandoned_at": 0}, {"consumed_request": "r-old"}):
            self.task(**fields)
        self.task()
        data = self.read_topic()
        data["tasks"][f"k{data['next_task'] - 1}"]["request"]["type"] = "refine"
        self.hd.save_topic(self.w.repo, "A", data)
        backlog = {"next_item": 2, "items": [{"id": "b1", "request": {
            "id": "r-refine", "type": "refine", "target": "owner", "delivered_at": 123}}]}
        self.hd.save_backlog(self.w.repo, "A", backlog)
        self.task()
        before = self.read_topic()
        self.invoke("--backup", self.backup)
        after = self.read_topic()
        for tid in list(before["tasks"])[:-1]:
            self.assertEqual(after["tasks"][tid], before["tasks"][tid])
        self.assertEqual(self.hd.load_backlog(self.w.repo, "A"), backlog)

    def test_only_pending_dispatch_approval_targets_are_changed(self):
        self.topic()
        before = self.approvals()
        self.invoke("--backup", self.backup)
        after = self.hd.load_approvals(self.w.repo, "A")
        for index, item in enumerate(before["items"]):
            expected = copy.deepcopy(item)
            if index < 2:
                expected["args"]["target"] = "new_tab"
            self.assertEqual(after["items"][index], expected)

    def test_dry_run_prints_changes_without_creating_backups_or_locks(self):
        self.topic()
        self.task()
        self.approvals()
        self.make_run()
        before = self.files()
        output = self.invoke("--dry-run", "--backup", self.backup)
        self.assertIn("CHANGED=1", output)
        self.assertIn("TOPIC=A\tOWNER=empty\tREQUESTS=k1\tAPPROVALS=a1,a2", output)
        self.assertNotIn("BACKUP=", output)
        self.assertEqual(self.files(), before)
        self.assertFalse(self.backup.exists())

    def test_second_run_is_a_noop_even_with_the_same_backup_argument(self):
        self.topic()
        self.task()
        self.approvals()
        self.make_run()
        self.invoke("--backup", self.backup)
        before = self.files()
        output = self.invoke("--backup", self.backup)
        self.assertEqual(output, "CHANGED=0\n")
        self.assertEqual(self.files(), before)

    def test_default_backup_is_timestamped_under_temporary_home(self):
        self.topic()
        self.task()
        output = self.invoke()
        backup = Path(next(line.split("=", 1)[1] for line in output.splitlines() if line.startswith("BACKUP=")))
        self.assertEqual(backup.parent, Path(os.environ["HOME"]) / ".cc-dispatch-backup")
        self.assertRegex(backup.name, r"^owner-migration-\d{8}-\d{6}-\d{6}$")
        self.assertTrue((backup / self.w.repo.name / ".cc-dispatch/topics/A/topic.json").is_file())

    def test_repositories_with_the_same_basename_get_separate_backups(self):
        other = self.repo("nested/repo")
        for repo, title in ((self.w.repo, "First"), (other, "Second")):
            self.topic(repo=repo, title=title)
            self.task(repo=repo)
        self.invoke("--backup", self.backup)
        paths = list(self.backup.glob("repo-*/.cc-dispatch/topics/A/topic.json"))
        self.assertEqual(len(paths), 2)
        self.assertEqual({json.loads(path.read_text())["title"] for path in paths}, {"First", "Second"})

    def test_existing_backup_aborts_before_repository_writes(self):
        self.topic()
        self.task()
        self.backup.mkdir()
        (self.backup / "keep").write_text("旧备份")
        before = self.files()
        self.invoke("--backup", self.backup, code=2)
        self.assertEqual(self.files(), before)

    def test_cli_uses_the_registry_without_a_terminal(self):
        self.topic()
        self.task()
        env = dict(os.environ)
        env.pop("HC_TERMINAL_ID", None)
        result = subprocess.run([sys.executable, str(MIGRATION), "--backup", str(self.backup)],
                                env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("CHANGED=1", result.stdout)
        self.assertEqual(self.read_topic()["tasks"]["k1"]["request"]["target"], "new_tab")


if __name__ == "__main__":
    unittest.main()
