"""Topic owner transitions use temporary repositories and fake hc terminals."""
import contextlib
import io
import json
import os
import shutil
import sys
import unittest
from pathlib import Path
from unittest import mock

from test_hd_dispatch import Env, HD, module


class TopicOwner(unittest.TestCase):
    def setUp(self):
        self.w = Env()
        self.addCleanup(shutil.rmtree, self.w.root)
        self.w.set_terminals({
            "next": {"address": "t2", "status": "idle", "app": "codex", "argv": ["codex"]},
            "other": {"address": "t3", "status": "idle", "app": "codex", "argv": ["codex"]},
        })
        env = mock.patch.dict(os.environ, self.w.env())
        env.start()
        self.addCleanup(env.stop)
        self.hd = module()
        nudge = mock.patch.object(self.hd, "nudge")
        self.nudge = nudge.start()
        self.addCleanup(nudge.stop)
        self.topic = self.command("init", "--title", "Owner")["TOPIC"]
        self.folder = self.hd.topic_dir(self.w.repo, self.topic)
        self.alter(owner=self.hd.topic_owner())

    def invoke(self, *args, code=0, **env):
        output = io.StringIO()
        with mock.patch.dict(os.environ, env), mock.patch.object(
                sys, "argv", [str(HD), *map(str, args)]), contextlib.redirect_stdout(output):
            try:
                self.hd.main()
                actual = 0
            except SystemExit as error:
                actual = error.code
        self.assertEqual(actual, code, output.getvalue())
        return output.getvalue()

    def raw(self, name, *args, **env):
        return self.invoke("topic", name, "--repo", self.w.repo, *args, **env)

    def command(self, name, *args, **env):
        return dict(line.split("=", 1) for line in self.raw(name, *args, **env).splitlines()
                    if "=" in line and line.split("=", 1)[0].isupper())

    def data(self):
        return self.hd.load_topic(self.w.repo, self.topic)

    def alter(self, **changes):
        with self.hd.topic_lock(self.w.repo, self.topic):
            data = self.data()
            data.update(changes)
            self.hd.save_topic(self.w.repo, self.topic, data)

    def add_task(self, title="Task"):
        return self.command("task-add", "--topic", self.topic, "--title", title, "--kind", "dev",
                            HC_TERMINAL_ID=(self.data().get("owner") or {}).get("terminal") or "")["TASK"]

    def stub_task(self, title="Task", controller="t1", state="running", **fields):
        tid = self.add_task(title)
        run = self.w.repo / ".cc-dispatch" / f"dev-{tid}"
        run.mkdir()
        self.hd.write_json(run / "control.json", {"state": state, "owner": controller})
        with self.hd.topic_lock(self.w.repo, self.topic):
            data = self.data()
            data["tasks"][tid].update(run=run.name, **fields)
            self.hd.save_topic(self.w.repo, self.topic, data)
        return tid, run

    def request_task(self, agent=None):
        tid = self.add_task()
        flags = ["--agent", agent] if agent else []
        request = self.command("dispatch", "--topic", self.topic, "--task", tid,
                               "--no-launch", *flags,
                               HC_TERMINAL_ID=(self.data().get("owner") or {}).get("terminal") or "")
        return tid, request["REQUEST"]

    def request_refine(self):
        items = [self.command("backlog-add", "--topic", self.topic, "--text", title)["ITEM"]
                 for title in ("First", "Second")]
        rid = self.command("request", "--topic", self.topic, "--items", ",".join(items))["REQUEST"]
        return items, rid

    def takeover(self, *args, **env):
        env.setdefault("HC_TERMINAL_ID", "t2")
        return self.command("takeover", "--topic", self.topic, *args, **env)

    def absent(self):
        self.w.patch("parent", argv=["zsh"], app="claude-code")

    def start(self, tid, request=None, run=None, **env):
        run = run or self.w.run_dir
        flags = ["--request", request] if request else []
        return self.command("start", "--run", run, "--topic", self.topic, "--task", tid, *flags, **env)

    def reopen(self, *args, code=0):
        return self.command("reopen", "--topic", self.topic, *args, code=code) if code == 0 else \
            dict(line.split("=", 1) for line in self.invoke("topic", "reopen", "--repo", self.w.repo, "--topic",
                                                            self.topic, *args, code=code).splitlines() if "=" in line)

    def test_reopen_owner_resumes_the_recorded_session_only_while_nobody_holds_it(self):
        before = self.data()
        self.assertEqual(self.reopen(code=3)["FAILURE"], "OWNER_PRESENT")
        self.alter(owner={"terminal": "t9", "agent": "claude", "session": "s-own", "space": None, "cwd": "/w/sub"})
        result = self.reopen()
        self.assertEqual((result["WHO"], result["CWD"]), ("owner", "/w/sub"))
        self.assertEqual(json.loads(result["ARGV"]), ["claude", "--settings", str(self.w.main_settings), "--resume", "s-own"])
        self.assertIn(f"topic takeover --topic {self.topic}", json.loads(result["MESSAGE"]))
        # An emptied owner falls back to the latest earlier owner with a session, unless that one is still open.
        self.alter(owner=dict(self.hd.EMPTY_OWNER), owner_changes=[
            {"from": {"agent": "claude", "terminal": "t8", "session": "s-first"}, "to": {}, "at": 1},
            {"from": {"agent": "codex", "terminal": "t2", "session": "s-codex"}, "to": {}, "at": 2}])
        self.assertEqual(self.reopen(code=3)["FAILURE"], "SESSION_OPEN")
        self.alter(owner_changes=[{"from": {"agent": "codex", "terminal": "t9", "session": "s-codex"}, "to": {}, "at": 2}])
        result = self.reopen()
        self.assertEqual(json.loads(result["ARGV"]), ["codex", "resume", "--sandbox", "danger-full-access", "s-codex"])
        self.assertEqual(result["CWD"], str(self.w.repo))
        self.alter(owner_changes=[])
        self.assertEqual(self.reopen(code=3)["FAILURE"], "NO_SESSION")
        self.assertEqual({k: v for k, v in self.data().items() if k not in ("owner", "owner_changes")},
                         {k: v for k, v in before.items() if k not in ("owner", "owner_changes")})

    def test_reopen_task_resumes_its_main_agent_only_when_its_terminal_is_gone(self):
        tid, run = self.stub_task(controller="t1", agent="claude", session="s-task")
        self.assertEqual(self.reopen("--task", tid, code=3)["FAILURE"], "TASK_LIVE")
        self.hd.write_json(run / "control.json", {"state": "running", "owner": "t9"})
        result = self.reopen("--task", tid)
        self.assertEqual(json.loads(result["ARGV"]), ["claude", "--settings", str(self.w.main_settings), "--resume", "s-task"])
        self.assertIn(f"takeover --run {run}", json.loads(result["MESSAGE"]))
        self.alter(tasks={**self.data()["tasks"], tid: {**self.data()["tasks"][tid], "finished_at": 5}})
        self.assertIn("已经结束", json.loads(self.reopen("--task", tid)["MESSAGE"]))
        other, _ = self.stub_task(controller="t9")
        self.assertEqual(self.reopen("--task", other, code=3)["FAILURE"], "NO_SESSION")

    def test_presence_uses_exact_terminal_and_actual_program(self):
        owner = self.data()["owner"]
        self.assertEqual(self.hd.owner_presence(None), "absent")
        self.w.patch("parent", address="t9")
        self.assertEqual(self.hd.owner_presence(owner), "absent")
        for changes in ({"address": "t1", "state": "finished"},
                        {"state": "live", "argv": ["zsh"]},
                        {"argv": ["vim"]}, {"argv": ["codex"]}):
            with self.subTest(changes=changes):
                self.w.patch("parent", **changes)
                self.assertEqual(self.hd.owner_presence(owner), "absent")

    def test_presence_maps_status_strings_and_objects(self):
        owner = {"terminal": "t2", "agent": "codex"}
        for status, expected in (("idle", "idle"), ("done", "idle"), ("working", "busy"),
                                 ("blocked", "busy"), ("error", "busy"), ("unknown", "online"),
                                 (None, "online")):
            for wrapped in (False, True):
                info = {"state": "live", "foreground": {"argv": ["codex"]},
                        "status": {"state": status, "app": "codex"} if wrapped else status}
                with self.subTest(status=status, wrapped=wrapped), mock.patch.object(
                        self.hd, "hc_json", return_value=info):
                    self.assertEqual(self.hd.owner_presence(owner), expected)

    def test_task_controllers_cannot_take_topic_ownership(self):
        for state in ("running", "paused", "handoff"):
            with self.subTest(state=state):
                tid, run = self.stub_task(state, controller="t2", state=state)
                before = self.data()
                self.assertEqual(self.takeover("--force", code=3)["FAILURE"], "TASK_AGENT")
                self.assertEqual(self.data(), before)
                data = self.data()
                data["tasks"][tid]["finished_at"] = 0
                self.hd.save_topic(self.w.repo, self.topic, data)

    def test_role_guard_uses_the_newest_call_parent(self):
        tid, run = self.stub_task(controller=None)
        for name, parent, at in (("old", "t1", 1), ("new", "t3", 2)):
            folder = run / "agents" / name
            folder.mkdir(parents=True)
            self.hd.write_json(folder / "meta.json", {"call": name, "agent_dir": str(folder),
                                                     "parent": parent, "started_at": at})
        self.hd.role_guard("t2", "owner")
        with self.assertRaises(SystemExit), contextlib.redirect_stdout(io.StringIO()) as output:
            self.hd.role_guard("t3", "owner")
        self.assertIn("FAILURE=TASK_AGENT", output.getvalue())
        shutil.rmtree(run)
        self.hd.role_guard("t3", "owner")

    def test_finished_tasks_do_not_require_readable_old_call_metadata(self):
        _, run = self.stub_task(finished_at=0, controller=None)
        folder = run / "agents" / "old"
        folder.mkdir(parents=True)
        (folder / "meta.json").write_text("{damaged")
        self.hd.role_guard("t2", "owner")
        self.absent()
        self.assertEqual(self.takeover()["TAKEOVER"], "adopted")

    def test_owner_change_appends_small_snapshots_and_clears_notes_without_io(self):
        data = self.data()
        old = dict(data["owner"])
        data["owner_notes"] = {"file": "old.md", "at": 1, "state": "ready"}
        data["owner_changes"] = [{"previous": True}]
        with mock.patch.object(self.hd.time, "time", return_value=42.25):
            self.hd.set_topic_owner(data, {"agent": "codex", "terminal": "t2", "session": "secret"},
                                    "takeover")
        self.assertEqual(data["owner_changes"], [{"previous": True}, {
            "from": {"agent": "claude", "terminal": "t1", "session": old["session"]},
            "to": {"agent": "codex", "terminal": "t2", "session": "secret"}, "at": 42.25, "why": "takeover"}])
        self.assertNotIn("owner_notes", data)
        self.assertEqual(self.data()["owner"], old)
        self.nudge.assert_not_called()

    def test_busy_follows_controller_across_topics_and_ignores_unknown_controller(self):
        _, run = self.stub_task(controller="t2")
        self.assertTrue(self.hd.topic_owner_busy(self.w.repo, "t2"))
        self.assertFalse(self.hd.topic_owner_busy(self.w.repo, "t1"))
        self.assertFalse(self.hd.topic_owner_busy(self.w.repo, None))
        self.hd.write_json(run / "control.json", {"state": "paused"})
        self.assertFalse(self.hd.topic_owner_busy(self.w.repo, "t1"))
        self.assertFalse(self.hd.topic_owner_busy(self.w.repo, "t2"))

    def test_dispatch_stays_queued_after_owner_change_without_occupying_either_owner(self):
        tid, rid = self.request_task()
        self.w.patch("parent", status="idle", screen="\u276f ")
        self.assertEqual(self.command("deliver")["DELIVERED"], "")
        receipt = self.data()["tasks"][tid]["request"]
        self.assertEqual((receipt["id"], receipt["target"], receipt["delivered_at"]),
                         (rid, "new_tab", None))
        self.assertFalse(self.hd.topic_owner_busy(self.w.repo, "t1"))
        self.assertEqual(self.takeover("--force")["PENDING_REQUESTS"], "0")
        self.assertEqual(self.data()["tasks"][tid]["request"], receipt)
        self.assertFalse(self.hd.topic_owner_busy(self.w.repo, "t1"))
        self.assertFalse(self.hd.topic_owner_busy(self.w.repo, "t2"))
        self.assertEqual(self.command("deliver")["DELIVERED"], "")
        self.assertEqual(self.data()["tasks"][tid]["request"], receipt)

    def test_refinement_group_redelivers_all_items_without_rewriting_backlog_on_switch(self):
        items, rid = self.request_refine()
        self.w.patch("parent", status="done", screen="\u276f ")
        self.assertEqual(self.command("deliver")["DELIVERED"], f"{self.topic}:{rid}")
        path = self.folder / "backlog.json"
        previous = path.read_bytes()
        self.assertEqual(self.takeover("--force")["PENDING_REQUESTS"], "1")
        self.assertEqual(path.read_bytes(), previous)
        self.assertFalse(self.hd.topic_owner_busy(self.w.repo, "t1"))
        self.assertFalse(self.hd.topic_owner_busy(self.w.repo, "t2"))
        self.assertEqual(self.command("deliver")["DELIVERED"], f"{self.topic}:{rid}")
        saved = self.hd.load_backlog(self.w.repo, self.topic)["items"]
        self.assertEqual([item["id"] for item in saved], items)
        self.assertTrue(all(item["request"]["delivered_to"] == "t2" for item in saved))
        self.assertEqual(self.command("deliver")["DELIVERED"], "")

    def test_legacy_delivered_requests_are_not_replayed_after_switch(self):
        tid, _ = self.request_task()
        self.request_refine()
        data = self.data()
        data["tasks"][tid]["request"]["delivered_at"] = 0
        self.hd.save_topic(self.w.repo, self.topic, data)
        backlog = self.hd.load_backlog(self.w.repo, self.topic)
        for item in backlog["items"]:
            item["request"]["delivered_at"] = 0
        self.hd.save_backlog(self.w.repo, self.topic, backlog)
        self.assertEqual(self.takeover("--force")["PENDING_REQUESTS"], "0")
        self.assertEqual(self.command("deliver")["DELIVERED"], "")
        self.assertFalse(self.hd.topic_owner_busy(self.w.repo, "t1"))
        self.assertFalse(self.hd.topic_owner_busy(self.w.repo, "t2"))

    def test_new_tab_requests_are_never_delivered_or_counted_busy_for_owner(self):
        tid, _ = self.request_task("codex")
        data = self.data()
        data["tasks"][tid]["request"].update(delivered_at=0, delivered_to="t1")
        self.hd.save_topic(self.w.repo, self.topic, data)
        self.assertFalse(self.hd.topic_owner_busy(self.w.repo, "t1"))
        self.assertEqual(self.takeover("--force")["PENDING_REQUESTS"], "0")

    def test_takeover_requires_herdr_and_refuses_live_owner_without_force(self):
        before = self.data()
        self.assertEqual(self.takeover(HC_TERMINAL_ID="", code=3)["FAILURE"], "NOT_IN_HERDR")
        self.assertEqual(self.takeover(code=3)["FAILURE"], "OWNER_LIVE")
        self.assertEqual(self.data(), before)
        result = self.takeover("--force")
        self.assertEqual(result["TAKEOVER"], "adopted")
        self.assertTrue(result["OLD_MAIN"].startswith("t1\tstopped\t"))
        self.assertEqual(self.w.hc_state()["terminals"]["parent"]["state"], "finished")
        self.assertEqual(self.data()["owner"]["terminal"], "t2")
        self.assertEqual(self.data()["owner_changes"][-1]["why"], "takeover")
        self.nudge.assert_called_once_with(self.w.repo)

    def test_takeover_self_refuses_a_legacy_task_controller(self):
        self.stub_task()
        notes = {"file": str(self.folder / "notes" / "pending.md"), "at": 0, "state": "requested"}
        self.alter(owner_notes=notes)
        before = self.data()
        result = self.takeover(HC_TERMINAL_ID="t1", code=3)
        self.assertEqual(result["FAILURE"], "TASK_AGENT")
        self.assertEqual(self.data(), before)
        self.nudge.assert_not_called()

    def test_takeover_leaves_all_old_owners_runs_unchanged(self):
        tasks = [self.stub_task(state, state=state) for state in ("running", "paused", "handoff")]
        tasks.append(self.stub_task("Unknown", controller=None))
        self.stub_task("Independent", controller="t3")
        self.absent()
        before = {str(run): (run / "control.json").read_bytes() for _, run in tasks}
        self.assertEqual(self.takeover()["TAKEOVER"], "adopted")
        self.assertEqual(self.data()["owner_changes"][-1]["why"], "summon")
        self.assertEqual({str(run): (run / "control.json").read_bytes() for _, run in tasks}, before)

    def test_takeover_refuses_lifecycle_markers_and_missing_topics(self):
        for field, failure in (("archived", "TOPIC_ARCHIVED"), ("stopping_at", "TOPIC_STOPPING"),
                               ("deleting", "TOPIC_DELETING")):
            with self.subTest(field=field):
                self.alter(**{field: 0})
                self.assertEqual(self.takeover("--force", code=3)["FAILURE"], failure)
                self.alter(**{field: None})
        result = self.command("takeover", "--topic", "missing", "--force",
                              HC_TERMINAL_ID="t2", code=3)
        self.assertEqual(result["FAILURE"], "TOPIC_NOT_FOUND")

    def test_takeover_preserves_pause_and_independent_tasks(self):
        tid, run = self.stub_task(controller="t3", state="paused")
        self.alter(paused_at=0, paused_runs=[run.name])
        self.absent()
        self.assertEqual(self.takeover()["TAKEOVER"], "adopted")
        data = self.data()
        self.assertEqual((data["paused_at"], data["paused_runs"]), (0, [run.name]))
        self.assertEqual(data["tasks"][tid]["run"], run.name)
        self.assertEqual(self.hd.control(run)["owner"], "t3")

    def test_takeover_reads_notes_import_summary_and_counts_requests_and_unacked_messages(self):
        self.request_task()
        self.request_refine()
        notes = {"file": str(self.folder / "notes" / "pending.md"), "at": 1, "state": "requested"}
        imported = {"file": str(self.folder / "imports" / "old.md"), "from_title": "Old", "at": 1}
        for path in (notes["file"], imported["file"], str(self.folder / "summary.md"), str(self.folder / "decisions.md")):
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            Path(path).write_text("讨论记录")
        self.alter(owner_notes=notes, imported=imported)
        messages = self.hd.load_messages(self.w.repo, self.topic)
        for field in (None, "acked_at", "withdrawn_at", "dropped"):
            item = self.hd.new_message(self.topic, {"terminal": "t1"}, "note", "Snapshot", [])
            if field:
                item[field] = 0
            messages["items"].append(item)
        self.hd.save_messages(self.w.repo, self.topic, messages)
        other = self.command("init", "--title", "Other", HC_TERMINAL_ID="t3")["TOPIC"]
        external = self.hd.load_messages(self.w.repo, other)
        question = self.hd.new_message(other, {"topic": self.topic, "terminal": "t1"},
                                       "question", "Question", [])
        question["answer"] = {"text": "Answer", "at": 0, "acked_at": None}
        external["items"].append(question)
        self.hd.save_messages(self.w.repo, other, external)
        previous = (self.hd.MSG_DIR(self.w.repo) / f"{self.topic}.json").read_bytes()
        output = self.raw("takeover", "--topic", self.topic, "--force", HC_TERMINAL_ID="t2")
        reads = [line.removeprefix("READ=") for line in output.splitlines() if line.startswith("READ=")]
        self.assertEqual(reads, [notes["file"], imported["file"], str(self.folder / "summary.md"),
                                 str(self.folder / "decisions.md")])
        self.assertIn("PENDING_REQUESTS=1", output)
        self.assertIn("UNACKED_MESSAGES=2", output)
        self.assertIn("NOTES_PENDING=" + notes["file"], output)
        self.assertNotIn("owner_notes", self.data())
        self.assertEqual((self.hd.MSG_DIR(self.w.repo) / f"{self.topic}.json").read_bytes(), previous)

    def test_new_tab_keeps_absent_owner_and_retry_is_idempotent(self):
        tid, rid = self.request_task("codex")
        self.alter(owner_notes={"file": "old.md", "at": 0, "state": "ready"})
        self.absent()
        before = self.data()
        result = self.start(tid, rid, HC_TERMINAL_ID="t2", CODEX_THREAD_ID="new-session")
        self.assertNotIn("OWNER", result)
        data = self.data()
        self.assertEqual(data["owner"], before["owner"])
        self.assertNotIn("owner_changes", data)
        self.assertEqual(data["owner_notes"], before["owner_notes"])
        self.assertEqual(self.hd.control(self.w.run_dir)["owner"], "t2")
        self.assertEqual(data["tasks"][tid]["consumed_request"], rid)
        self.start(tid, rid, HC_TERMINAL_ID="t2", CODEX_THREAD_ID="new-session")
        self.assertNotIn("owner_changes", self.data())
        self.nudge.assert_not_called()

    def test_new_tab_starts_without_claiming_when_old_owner_has_paused_handoff_or_unknown_tasks(self):
        for state in ("paused", "handoff"):
            self.stub_task(state=state)
        self.stub_task(controller=None)
        tid, rid = self.request_task("codex")
        owner = self.data()["owner"]
        self.absent()
        result = self.start(tid, rid, HC_TERMINAL_ID="t2")
        self.assertNotIn("OWNER", result)
        self.assertEqual(self.data()["owner"], owner)
        self.assertEqual(self.data()["tasks"][tid]["run"], self.w.run_dir.name)
        self.nudge.assert_not_called()

    def test_new_tab_does_not_replace_a_live_owner(self):
        tid, rid = self.request_task("codex")
        owner = self.data()["owner"]
        result = self.start(tid, rid, HC_TERMINAL_ID="t2")
        self.assertNotIn("OWNER", result)
        self.assertEqual(self.data()["owner"], owner)
        self.assertFalse(self.hd.topic_owner_busy(self.w.repo, "t1"))
        self.assertTrue(self.hd.topic_owner_busy(self.w.repo, "t2"))

    def test_new_tab_start_keeps_independent_tasks_with_their_original_controller(self):
        independent, run = self.stub_task(controller="t3")
        self.hd.write_json(run / "control.json", {
            "state": "running", "owner": "t3", "adopted": {"from": "t9"}})
        tid, rid = self.request_task("codex")
        self.absent()
        self.assertNotIn("OWNER", self.start(tid, rid, HC_TERMINAL_ID="t2"))
        self.assertEqual(self.data()["tasks"][independent]["run"], run.name)
        self.assertEqual(self.hd.control(run)["owner"], "t3")
        self.assertEqual(self.hd.topic_deliverable(self.w.repo, self.topic), (True, "t1"))
        self.assertIsNone(self.hd.topic_delivery_target(self.data()))

    def test_pending_dependencies_prevent_new_tab_start(self):
        upstream, _ = self.stub_task()
        tid, rid = self.request_task("codex")
        data = self.data()
        data["tasks"][tid]["depends_on"] = [upstream]
        self.hd.save_topic(self.w.repo, self.topic, data)
        self.absent()
        result = self.start(tid, rid, HC_TERMINAL_ID="t2", code=3)
        self.assertEqual(result["FAILURE"], "DEPENDS_PENDING")
        self.assertEqual(self.data(), data)

    def test_invalid_new_tab_start_leaves_topic_unchanged(self):
        tid, rid = self.request_task("codex")
        self.absent()
        before = self.data()
        for request, terminal, run, failure in (
                ("stale", "t2", self.w.run_dir, "REQUEST_STALE"),
                (rid, "t1", self.w.run_dir, "NOT_OWNER")):
            result = self.start(tid, request, run, HC_TERMINAL_ID=terminal, code=3)
            self.assertEqual(result["FAILURE"], failure)
            self.assertEqual(self.data(), before)
        wrong = self.w.repo / ".cc-dispatch" / "review-wrong"
        wrong.mkdir()
        self.assertEqual(self.start(tid, rid, wrong, HC_TERMINAL_ID="t2", code=3)["FAILURE"],
                         "KIND_MISMATCH")
        self.assertEqual(self.data(), before)

    def test_start_without_owner_keeps_empty_owner(self):
        self.alter(owner=self.hd.EMPTY_OWNER.copy())
        tid = self.add_task()
        result = self.start(tid)
        self.assertNotIn("OWNER", result)
        self.assertEqual(self.data()["owner"], self.hd.EMPTY_OWNER)
        self.assertNotIn("owner_changes", self.data())

    def test_independent_task_handoff_does_not_block_topic_delivery(self):
        tid, run = self.stub_task(controller="t3")
        folder = run / "agents" / "helper"
        folder.mkdir(parents=True)
        self.hd.write_json(folder / "meta.json", {"call": "helper", "agent_dir": str(folder),
                                                 "parent": "t3", "started_at": 1})
        _, rid = self.request_refine()
        self.assertTrue(self.hd.topic_deliverable(self.w.repo, self.topic)[0])
        self.w.patch("parent", status="idle", screen="\u276f ")
        self.assertEqual(self.command("deliver")["DELIVERED"], f"{self.topic}:{rid}")
        self.hd.write_json(run / "control.json", {"state": "handoff", "owner": "t3"})
        self.assertTrue(self.hd.topic_deliverable(self.w.repo, self.topic)[0])
        self.assertEqual(self.data()["tasks"][tid]["run"], run.name)

    def test_task_controller_mismatch_does_not_block_present_topic_owner(self):
        _, run = self.stub_task(controller="t3")
        self.assertTrue(self.hd.topic_deliverable(self.w.repo, self.topic)[0])
        self.hd.write_json(run / "control.json", {
            "state": "running", "owner": "t3", "adopted": {"from": "t2"}})
        self.assertTrue(self.hd.topic_deliverable(self.w.repo, self.topic)[0])

    def adopt(self, with_other=False, action="adopt"):
        tid = self.add_task("Moving")
        owner = self.data()["owner"]
        self.alter(owner=self.hd.EMPTY_OWNER.copy())
        self.start(tid)
        self.alter(owner=owner)
        blocking = self.stub_task("Still owned", state="paused")[0] if with_other else None
        self.stub_task("Independent", controller="t3")
        self.alter(owner_notes={"file": "previous.md", "at": 0, "state": "ready"})
        if action == "adopt":
            package_output = self.invoke("handoff", "--run", self.w.run_dir, "--no-notes")
            package = next(line.split("=", 1)[1] for line in package_output.splitlines()
                           if line.startswith("HANDOFF="))
            flags = ["--from", package]
        else:
            flags = ["--force"]
        output = self.invoke(action, "--run", self.w.run_dir, *flags, HC_TERMINAL_ID="t2")
        self.assertEqual(self.hd.control(self.w.run_dir)["owner"], "t2")
        return output, blocking

    def test_adopt_only_changes_task_controller(self):
        output, _ = self.adopt()
        self.assertEqual(self.data()["owner"]["terminal"], "t1")
        self.assertNotIn("owner_changes", self.data())
        self.assertEqual(self.data()["owner_notes"]["file"], "previous.md")
        self.nudge.assert_not_called()

    def test_adopt_keeps_owner_and_notes_when_predecessor_has_other_unfinished_tasks(self):
        output, blocking = self.adopt(with_other=True)
        self.assertIn("OLD_MAIN=t1\tkept\t", output)
        self.assertEqual(self.w.hc_state()["terminals"]["parent"].get("state", "live"), "live")
        self.assertEqual(len(self.w.hc_state()["terminals"]["parent"]["sent"]), 1)
        self.assertEqual(self.data()["owner"]["terminal"], "t1")
        self.assertEqual(self.data()["owner_notes"]["file"], "previous.md")
        self.assertNotIn("owner_changes", self.data())
        self.nudge.assert_not_called()

    def test_run_takeover_uses_the_same_other_task_guard(self):
        output, blocking = self.adopt(with_other=True, action="takeover")
        self.assertEqual(self.data()["owner"]["terminal"], "t1")

    def notes_request(self, *args, **env):
        env.setdefault("HC_TERMINAL_ID", "")
        return self.command("notes", "--topic", self.topic, "--request", *args, **env)

    def test_notes_request_sends_direct_instruction_and_owner_confirms_nonempty_file(self):
        self.w.patch("parent", status="idle", screen="\u276f ")
        result = self.notes_request()
        path = Path(result["NOTES"])
        self.assertEqual((result["STATE"], path.parent), ("requested", self.folder / "notes"))
        self.assertTrue(path.is_absolute())
        self.assertEqual(self.data()["owner_notes"]["file"], str(path))
        message, = self.w.hc_state()["terminals"]["parent"]["sent"]
        self.assertIn(str(path), message)
        self.assertIn(f"topic notes --topic {self.topic} --ready", message)
        self.assertEqual(self.hd.load_messages(self.w.repo, self.topic)["items"], [])
        self.assertEqual(self.command("notes", "--topic", self.topic, "--ready", code=3)["FAILURE"],
                         "NOTES_MISSING")
        path.write_text(" \n")
        self.assertEqual(self.command("notes", "--topic", self.topic, "--ready", code=3)["FAILURE"],
                         "NOTES_MISSING")
        path.write_text("Discussion and decisions.\n")
        self.assertEqual(self.command("notes", "--topic", self.topic, "--ready")["STATE"], "ready")
        self.assertEqual(self.data()["owner_notes"]["state"], "ready")

    def test_notes_request_checks_user_identity_and_ready_checks_current_owner(self):
        self.w.patch("parent", status="done", screen="\u276f ")
        self.assertEqual(self.notes_request(HC_TERMINAL_ID="t1", code=3)["FAILURE"], "NOT_OWNER")
        result = self.notes_request("--as-user", HC_TERMINAL_ID="t2")
        Path(result["NOTES"]).write_text("Ready.\n")
        for terminal in ("t2", ""):
            self.assertEqual(self.command("notes", "--topic", self.topic, "--ready",
                                          HC_TERMINAL_ID=terminal, code=3)["FAILURE"], "NOT_OWNER")
        self.assertEqual(self.command("notes", "--topic", self.topic, "--ready")["STATE"], "ready")

    def test_notes_ready_without_request_is_refused_and_old_owner_cannot_confirm_after_switch(self):
        self.assertEqual(self.command("notes", "--topic", self.topic, "--ready", code=3)["FAILURE"],
                         "NOTES_NOT_REQUESTED")
        self.w.patch("parent", status="idle", screen="\u276f ")
        result = self.notes_request()
        self.takeover("--force")
        Path(result["NOTES"]).write_text("Late.\n")
        self.assertEqual(self.command("notes", "--topic", self.topic, "--ready", code=3)["FAILURE"],
                         "NOT_OWNER")
        self.assertEqual(self.command("notes", "--topic", self.topic, "--ready",
                                      HC_TERMINAL_ID="t2", code=3)["FAILURE"], "NOTES_NOT_REQUESTED")

    def test_notes_checks_terminal_availability_without_blocking_on_tasks(self):
        for changes, reason in (
                ({"state": "finished", "status": "idle"}, "offline"),
                ({"state": "live", "status": "working"}, "busy"),
                ({"status": "idle", "argv": ["vim"]}, "agent"),
                ({"argv": ["zsh"]}, "agent"),
                ({"argv": ["claude"], "screen": "\u276f draft"}, "draft")):
            with self.subTest(reason=reason, changes=changes), mock.patch.object(
                    self.hd, "styled_screen", return_value="\u276f draft"):
                self.w.patch("parent", **changes)
                result = self.notes_request(code=3)
                self.assertEqual((result["FAILURE"], result["REASON"]), ("NOTES_UNAVAILABLE", reason))
                self.assertNotIn("owner_notes", self.data())
        self.w.patch("parent", screen="\u276f ")
        self.stub_task(state="paused")
        self.assertEqual(self.notes_request()["STATE"], "requested")

    def test_owner_input_distinguishes_suggestions_drafts_and_unknown_screens_without_writes(self):
        before = self.data()
        for screen, styled, expected in (
                ("\u276f next step", "\u276f \x1b[2mnext step\x1b[22m", "false"),
                ("\u276f draft", "\u276f draft", "true"),
                ("\u276f draft suggestion", "\u276f draft\x1b[2m suggestion\x1b[22m", "true"),
                ("\u276f ", None, "false"),
                ("unknown screen", None, "unknown"),
                ("\u276f draft", None, "unknown")):
            with self.subTest(expected=expected, styled=styled), mock.patch.object(
                    self.hd, "styled_screen", return_value=styled):
                self.w.patch("parent", status="idle", screen=screen)
                start = len(self.w.hc_state()["calls"])
                output = self.invoke("owner-input", "--terminal", "t1", "--agent", "claude")
                self.assertEqual(output, f"DRAFT={expected}\n")
                calls = self.w.hc_state()["calls"][start:]
                self.assertTrue(all(call[0] == "read" for call in calls), calls)
                self.assertEqual(self.data(), before)
        self.assertEqual(self.invoke("owner-input", "--terminal", "t2", "--agent", "codex"),
                         "DRAFT=unknown\n")

    def test_failed_notes_send_leaves_no_requested_record(self):
        self.w.patch("parent", status="idle", screen="\u276f ", refuse=True)
        result = self.notes_request(code=3)
        self.assertEqual((result["FAILURE"], result["REASON"]), ("NOTES_UNAVAILABLE", "busy"))
        self.assertNotIn("owner_notes", self.data())

    def test_list_shows_every_open_topic_whoever_coordinates_it(self):
        busy = self.command("init", "--title", "Live", HC_TERMINAL_ID="t3")["TOPIC"]
        data = self.hd.load_topic(self.w.repo, busy)
        data["owner"] = {"terminal": "t3", "agent": "codex"}
        self.hd.save_topic(self.w.repo, busy, data)
        listed = self.raw("list", HC_TERMINAL_ID="t2")
        self.assertIn(f"TOPIC {busy}\tLive\n", listed)
        self.assertIn(f"TOPIC {self.topic}\tOwner\n", listed)
        self.assertNotIn("可接手", listed)

    def records(self):
        return {str(path.relative_to(self.w.root)): path.read_bytes()
                for root in (self.w.repo / ".cc-dispatch", self.w.home)
                for path in root.rglob("*") if path.is_file() and not path.name.endswith(".lock")}

    def test_owner_cannot_start_or_adopt_takeover_recover_a_run(self):
        tid = self.add_task()
        before = self.records()
        self.assertEqual(self.start(tid, code=3)["FAILURE"], "OWNER_COORDINATES")
        self.assertEqual(self.records(), before)
        self.start(tid, HC_TERMINAL_ID="t2")
        package_output = self.invoke("handoff", "--run", self.w.run_dir, "--no-notes", HC_TERMINAL_ID="t2")
        package = next(line.split("=", 1)[1] for line in package_output.splitlines() if line.startswith("HANDOFF="))
        for action, flags in (("adopt", ["--from", package]), ("takeover", ["--force"]), ("recover", [])):
            with self.subTest(action=action):
                if action == "recover":
                    self.hd.write_json(self.w.run_dir / "control.json", {"state": "running"})
                before = self.records()
                output = self.invoke(action, "--run", self.w.run_dir, *flags, code=3)
                self.assertIn("FAILURE=OWNER_COORDINATES", output)
                self.assertEqual(self.records(), before)

    def test_nonowner_starts_without_request_and_only_one_independent_task(self):
        tid = self.add_task()
        owner = self.data()["owner"]
        self.start(tid, HC_TERMINAL_ID="t2")
        self.start(tid, HC_TERMINAL_ID="t2")
        next_task = self.add_task("Next")
        run = self.w.repo / ".cc-dispatch" / "dev-next"
        run.mkdir()
        before = self.records()
        result = self.start(next_task, run=run, HC_TERMINAL_ID="t2", code=3)
        self.assertEqual(result["FAILURE"], "TASK_BUSY")
        self.assertEqual(self.records(), before)
        self.assertEqual(self.data()["owner"], owner)

    def test_resume_completed_task_rejects_new_owner_or_busy_terminal(self):
        tid = self.add_task()
        self.start(tid, HC_TERMINAL_ID="t2")
        self.invoke("topic", "finish", "--run", self.w.run_dir, "--line", "完成", HC_TERMINAL_ID="t2")
        self.takeover("--force")
        before = self.records()
        output = self.invoke("resume", "--run", self.w.run_dir, HC_TERMINAL_ID="t2", code=3)
        self.assertIn("FAILURE=OWNER_COORDINATES", output)
        self.assertEqual(self.records(), before)
        self.alter(owner=self.hd.EMPTY_OWNER.copy())
        next_task = self.add_task("Next")
        run = self.w.repo / ".cc-dispatch" / "dev-next"
        run.mkdir()
        self.start(next_task, run=run, HC_TERMINAL_ID="t2")
        for action in ("resume", "run"):
            flags = []
            if action == "run":
                flags = ["--call", "a", "--mode", "read", "--agent", "codex", "--dir", self.w.repo,
                         "--prompt", self.w.schema, "--schema", self.w.schema]
            before = self.records()
            output = self.invoke(action, "--run", self.w.run_dir, *flags, HC_TERMINAL_ID="t2", code=3)
            self.assertIn("FAILURE=TASK_BUSY", output)
            self.assertEqual(self.records(), before)
        self.assertIsNotNone(self.data()["tasks"][tid]["finished_at"])

    def test_role_guard_checks_registered_repos_and_only_observes_matching_owners(self):
        repo = self.w.root / "other-repo"
        repo.mkdir()
        data = self.hd.new_topic_data("other", "Other", {"terminal": "t2", "agent": "codex"})
        self.hd.save_topic(repo, "other", data)
        self.hd.remember_repo(repo)
        tid = self.add_task()
        before = self.records()
        self.assertEqual(self.start(tid, HC_TERMINAL_ID="t2", code=3)["FAILURE"], "OWNER_COORDINATES")
        self.assertEqual(self.records(), before)
        data["archived"] = 0
        self.hd.save_topic(repo, "other", data)
        self.start(tid, HC_TERMINAL_ID="t2")
        self.assertEqual(self.takeover("--force", code=3)["FAILURE"], "TASK_AGENT")

    def test_parent_chain_allows_children_and_rejects_other_controllers(self):
        tid = self.add_task()
        self.start(tid, HC_TERMINAL_ID="t2")
        child = self.w.repo / ".cc-dispatch" / "test-child"
        child.mkdir()
        self.hd.set_control(child, state="running", owner="t2")
        output = self.invoke("topic", "start", "--run", child, "--parent", self.w.run_dir, HC_TERMINAL_ID="t2")
        self.assertIn("TOPIC=" + self.topic, output)
        self.invoke("topic", "start", "--run", child, HC_TERMINAL_ID="t2")
        denied = self.w.repo / ".cc-dispatch" / "test-denied"
        denied.mkdir()
        before = self.records()
        output = self.invoke("topic", "start", "--run", denied, "--parent", self.w.run_dir,
                             HC_TERMINAL_ID="t3", code=3)
        self.assertIn("FAILURE=NOT_OWNER", output)
        self.assertEqual(self.records(), before)
        self.hd.set_control(self.w.run_dir, state="running", owner="t3")
        self.invoke("topic", "start", "--run", child, HC_TERMINAL_ID="t2")

    def test_unfinished_task_in_another_repo_blocks_new_task_and_topic_ownership(self):
        repo = self.w.root / "remote-repo"
        repo.mkdir()
        data = self.hd.new_topic_data("remote", "Remote", self.hd.EMPTY_OWNER.copy())
        tid = self.hd.add_topic_task(data, "Remote work", "dev")
        data["tasks"][tid]["run"] = "dev-remote"
        self.hd.save_topic(repo, "remote", data)
        run = repo / ".cc-dispatch" / "dev-remote"
        run.mkdir()
        self.hd.set_control(run, state="paused", owner="t2")
        self.hd.remember_repo(repo)
        local = self.add_task()
        before = self.records()
        result = self.start(local, HC_TERMINAL_ID="t2", code=3)
        self.assertEqual(result["FAILURE"], "TASK_BUSY")
        self.assertEqual(self.takeover("--force", code=3)["FAILURE"], "TASK_AGENT")
        self.assertEqual(self.records(), before)
        with mock.patch.object(self.hd, "hc_json", side_effect=AssertionError("unrelated owners are not observed")):
            with self.assertRaises(SystemExit), contextlib.redirect_stdout(io.StringIO()) as output:
                self.hd.role_guard("t2", "task", run=self.w.run_dir)
        self.assertIn("remote/k1", output.getvalue())


if __name__ == "__main__":
    unittest.main()
