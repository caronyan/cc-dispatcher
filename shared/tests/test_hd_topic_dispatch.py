"""Topic dispatch uses temporary repositories and mocked app calls."""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import unittest
from unittest import mock

from dispatch_fixture import TABLE_FIXTURE
from test_hd_dispatch import Env, HD, module


class TopicDispatch(unittest.TestCase):
    def setUp(self):
        self.w = Env()
        self.addCleanup(shutil.rmtree, self.w.root)
        with mock.patch.dict(os.environ, self.w.env()):
            self.hd = module()
        self.topic = "dispatch-topic"
        data = self.hd.new_topic_data(self.topic, "派发", {"terminal": "t1", "agent": "claude"})
        self.task = self.hd.add_topic_task(data, "实现", "dev")
        self.hd.save_topic(self.w.repo, self.topic, data)
        self.hd.save_backlog(self.w.repo, self.topic, {"next_item": 1, "items": []})
        self.w.set_terminals({"worker": {"address": "t2", "status": "working", "app": "claude-code",
                                         "argv": ["claude"], "labels": {"herdr.space": "s1"}}})

    def invoke(self, name, *args, terminal="", code=0, **env):
        output = io.StringIO()
        with mock.patch.dict(os.environ, self.w.env(HC_TERMINAL_ID=terminal, **env)), mock.patch.object(
                sys, "argv", [str(HD), "topic", name, "--repo", str(self.w.repo), *map(str, args)]), \
                contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            try:
                self.hd.main()
                actual = 0
            except SystemExit as error:
                actual = error.code
        text = output.getvalue()
        self.assertEqual(actual, code, text)
        return dict(line.split("=", 1) for line in text.splitlines()
                    if "=" in line and line.split("=", 1)[0].isupper())

    def dispatch(self, *args, launch=False, **options):
        return self.invoke("dispatch", "--topic", self.topic, "--task", self.task,
                           *(() if launch else ("--no-launch",)), *args, **options)

    def data(self):
        return self.hd.load_topic(self.w.repo, self.topic)

    def request(self):
        return self.data()["tasks"][self.task]["request"]

    def alter_task(self, **changes):
        data = self.data()
        data["tasks"][self.task].update(changes)
        self.hd.save_topic(self.w.repo, self.topic, data)

    def app(self, reply=None, *, machine=None, space="s1"):
        def invoke(*args):
            if args == ("ls",):
                return subprocess.CompletedProcess(args, 0, json.dumps(
                    {"spaces": [{"id": space, "machine": machine, "tabs": []}]}), "")
            self.assertEqual(args[:2], ("do", "tab.new"))
            if isinstance(reply, BaseException):
                raise reply
            return reply or subprocess.CompletedProcess(args, 0, '{"terminal":"t-new"}', "")

        return mock.patch.object(self.hd, "herdr_app", side_effect=invoke)

    def test_user_dispatch_records_approval_and_table_agent_without_launching(self):
        with mock.patch.object(self.hd, "herdr_app") as app:
            result = self.dispatch("--as-user")
        app.assert_not_called()
        request = self.request()
        self.assertEqual(set(request), {"id", "type", "target", "agent", "at", "delivered_at", "approved"})
        self.assertEqual((request["id"], request["type"], request["target"], request["agent"]),
                         (result["REQUEST"], "dispatch", "new_tab", "claude"))
        self.assertEqual(request["approved"], {"by": "user"})
        self.assertIsNone(request["delivered_at"])
        self.assertEqual(set(result), {"REQUEST", "AGENT", "MESSAGE"})
        self.assertEqual(result["AGENT"], "claude")
        self.assertEqual(json.loads(result["MESSAGE"]),
                         f"/cc-herdr-dispatch-dev --topic {self.topic} --task {self.task}"
                         f" --request {result['REQUEST']}")

    def test_agent_aliases_are_normalized_and_other_main_agents_keep_skill_messages(self):
        self.assertEqual(self.dispatch("--agent", "claude-code")["AGENT"], "claude")
        self.alter_task(request=None)
        result = self.dispatch("--agent", "codex")
        self.assertEqual(result["AGENT"], "codex")
        self.assertTrue(json.loads(result["MESSAGE"]).startswith("按 cc-herdr-dispatch-dev skill 执行"))
        self.alter_task(request=None)
        self.assertEqual(self.dispatch("--agent", "unknown", code=3)["FAILURE"], "AGENT_UNAVAILABLE")
        self.assertIsNone(self.request())

    def test_owner_dispatch_requires_ask_gate_approval_and_keeps_the_words(self):
        before = self.data()
        for words in ((), ("--approved", "  ")):
            with self.subTest(words=words):
                self.assertEqual(self.dispatch(*words, terminal="t1", CC_HD_TABLE=str(TABLE_FIXTURE),
                                               code=3)["FAILURE"], "GATE_ASK")
                self.assertEqual(self.data(), before)
        self.dispatch("--approved", "用户选择直接实现", terminal="t1", CC_HD_TABLE=str(TABLE_FIXTURE))
        self.assertEqual(self.request()["approved"], {"by": "owner", "words": "用户选择直接实现"})

    def test_auto_gate_owner_dispatch_records_owner_approval(self):
        self.dispatch(terminal="t1")
        self.assertEqual(self.request()["approved"], {"by": "owner", "words": ""})

    def test_agent_cannot_impersonate_the_user_or_write_another_topic(self):
        self.assertEqual(self.dispatch("--as-user", terminal="t1", code=3)["FAILURE"], "NOT_OWNER")
        self.assertEqual(self.dispatch(terminal="t2", code=3)["FAILURE"], "NOT_OWNER")
        self.assertIsNone(self.request())

    def test_repeated_dispatch_reuses_the_request_without_rewriting_topic(self):
        first = self.dispatch()
        path = self.hd.topic_dir(self.w.repo, self.topic) / "topic.json"
        version = path.stat().st_mtime_ns, path.read_bytes()
        with mock.patch.object(self.hd, "save_topic") as save:
            self.assertEqual(self.dispatch(), first)
            self.assertEqual(self.dispatch("--agent", "claude"), first)
        save.assert_not_called()
        self.assertEqual((path.stat().st_mtime_ns, path.read_bytes()), version)

    def test_dispatch_and_start_keep_dependency_checks(self):
        data = self.data()
        dependency = self.hd.add_topic_task(data, "等待", "dev")
        data["tasks"][self.task]["depends_on"] = [dependency]
        self.hd.save_topic(self.w.repo, self.topic, data)
        self.assertEqual(self.dispatch(code=3)["FAILURE"], "DEPENDS_PENDING")
        self.assertIsNone(self.request())

    def test_taken_task_rejects_dispatch_and_duplicate_start(self):
        request = self.dispatch()["REQUEST"]
        self.invoke("start", "--run", self.w.run_dir, "--topic", self.topic, "--task", self.task,
                    "--request", request, terminal="t2", CC_HD_TABLE=str(TABLE_FIXTURE))
        self.assertEqual(self.dispatch(code=3)["FAILURE"], "TASK_TAKEN")
        other = self.w.run_dir.parent / "dev-duplicate"
        other.mkdir()
        result = self.invoke("start", "--run", other, "--topic", self.topic, "--task", self.task,
                             "--request", request, terminal="t2", code=3)
        self.assertEqual(result["FAILURE"], "TASK_TAKEN")

    def test_start_requires_approval_on_the_request_and_rejects_stale_ids(self):
        request = self.dispatch()["REQUEST"]
        pending = self.request()
        pending.pop("approved")
        self.alter_task(request=pending)
        args = ("--run", self.w.run_dir, "--topic", self.topic, "--task", self.task, "--request")
        self.assertEqual(self.invoke("start", *args, "stale", terminal="t2", code=3)["FAILURE"],
                         "REQUEST_STALE")
        self.assertEqual(self.invoke("start", *args, request, terminal="t2", code=3,
                                     CC_HD_TABLE=str(TABLE_FIXTURE))["FAILURE"], "GATE_ASK")
        self.assertIsNone(self.data()["tasks"][self.task]["run"])
        self.invoke("start", *args, request, "--approved", "用户批准了", terminal="t2",
                    CC_HD_TABLE=str(TABLE_FIXTURE))

    def test_dispatch_cannot_target_owner_and_refinement_cannot_target_a_new_tab(self):
        self.invoke("request", "--topic", self.topic, "--task", self.task, "--type", "dispatch",
                    "--target", "owner", code=2)
        self.invoke("request", "--topic", self.topic, "--items", "b1", "--type", "refine",
                    "--target", "new_tab", code=2)
        self.assertIsNone(self.request())

    def test_launch_always_delegates_to_panel_without_auto_opening_claude(self):
        for agent_args in ((), ("--agent", "claude"), ("--agent", "codex")):
            with self.subTest(agent_args=agent_args):
                self.alter_task(request=None)
                with mock.patch.object(self.hd, "herdr_app") as app:
                    result = self.dispatch("--space", "s1", "--as-user", *agent_args, launch=True)
                self.assertEqual(result["LAUNCH"], "panel")
                app.assert_not_called()
                self.assertIsNone(self.request()["delivered_at"])

    def test_reuse_dispatch_updates_agent_when_user_picks_another_main_agent(self):
        first = self.dispatch("--as-user")
        self.assertEqual(first["AGENT"], "claude")
        second = self.dispatch("--as-user", "--agent", "codex")
        self.assertEqual(second["REQUEST"], first["REQUEST"])
        self.assertEqual(second["AGENT"], "codex")
        self.assertEqual(self.request()["agent"], "codex")
        self.assertTrue(json.loads(second["MESSAGE"]).startswith("按 cc-herdr-dispatch-dev skill 执行"))

    def test_legacy_owner_dispatch_does_not_get_delivered_or_reserve_owner(self):
        self.dispatch()
        request = self.request()
        request.update(target="owner", delivered_at=1, delivered_to="t1")
        self.alter_task(request=request)
        with mock.patch.dict(os.environ, self.w.env()):
            self.assertEqual(self.hd.topic_pending_requests(self.data(), {"items": []}), [])
            self.assertNotIn("t1", self.hd.topic_busy_owners(self.w.repo))

    def test_refinement_waits_for_an_owner_and_then_delivers_without_typing_keys(self):
        data = self.data()
        owner = data["owner"]
        data["owner"] = self.hd.EMPTY_OWNER.copy()
        self.hd.save_topic(self.w.repo, self.topic, data)
        item = self.invoke("backlog-add", "--topic", self.topic, "--text", "细化需求")["ITEM"]
        request = self.invoke("request", "--topic", self.topic, "--items", item,
                              "--type", "refine", "--target", "owner")["REQUEST"]
        self.w.patch("parent", status="idle", screen="\u276f ")
        self.assertEqual(self.invoke("deliver")["DELIVERED"], "")
        backlog = self.hd.load_backlog(self.w.repo, self.topic)
        self.assertIsNone(backlog["items"][0]["request"]["delivered_at"])
        self.assertNotIn("approved", backlog["items"][0]["request"])
        data["owner"] = owner
        self.hd.save_topic(self.w.repo, self.topic, data)
        self.assertEqual(self.invoke("deliver")["DELIVERED"], f"{self.topic}:{request}")
        calls = self.w.hc_state()["calls"]
        self.assertTrue(any(call[:2] == ["send", "t1"] for call in calls))
        self.assertFalse(any(call[0] == "keys" for call in calls))


if __name__ == "__main__":
    unittest.main()
