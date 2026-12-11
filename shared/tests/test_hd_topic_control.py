"""Topic delivery and lifecycle controls use temporary repos and fake_hc.py only."""
import argparse
import contextlib
import fcntl
import io
import json
import os
import shutil
import subprocess
import unittest
from unittest import mock

from test_hd_dispatch import Env, module


class TopicControl(unittest.TestCase):
    def setUp(self):
        self.w = Env()
        self.addCleanup(shutil.rmtree, self.w.root)
        with mock.patch.dict(os.environ, self.w.env()):
            self.hd = module()
        self.w.patch("parent", status="idle", screen="previous output\n❯ ")
        self.topic = self.init()

    def command(self, name, *args, code=0):
        env = {}
        if name == "clean":
            env = dict(HC_TERMINAL_ID="", CC_HD_AGY_HOME=str(self.w.root / "agy"),
                       CC_HD_CLAUDE_TMP=str(self.w.root / "claude-tmp"),
                       CC_DISPATCH_REPOS=str(self.w.root / "registry" / "repos"))
        if name in self.hd.TOPIC_WRITER_COMMANDS and "--topic" in args:
            topic = args[args.index("--topic") + 1]
            data = self.hd.read_json(self.hd.topic_dir(self.w.repo, topic) / "topic.json", {})
            env["HC_TERMINAL_ID"] = (data.get("owner") or {}).get("terminal") or ""
        if name == "start":
            run = self.hd.Path(args[args.index("--run") + 1])
            parent = self.hd.Path(args[args.index("--parent") + 1]) if "--parent" in args else run
            terminal = self.hd.run_message_controller(parent) or f"task-{run.name}"
            self.w.set_terminals({terminal: {"address": terminal, "status": "idle",
                                            "app": "claude-code", "argv": ["claude"]}})
            env["HC_TERMINAL_ID"] = terminal
        if name == "finish":
            run = self.hd.Path(args[args.index("--run") + 1])
            env["HC_TERMINAL_ID"] = self.hd.run_message_controller(run) or ""
        if name == "clean":
            result = self.w.clean(*args, **env)
        else:
            result = self.w.hd("topic", name, "--repo", str(self.w.repo), *map(str, args), **env)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return self.w.kv(result)

    def init(self, owner=None):
        topic = self.command("init", "--title", "Topic")["TOPIC"]
        with mock.patch.dict(os.environ, self.w.env(HC_TERMINAL_ID=owner or "t1")):
            self.alter(topic, owner=self.hd.topic_owner())
        return topic

    def task(self, topic=None):
        return self.command("task-add", "--topic", topic or self.topic, "--title", "Task",
                            "--kind", "dev")["TASK"]

    def item(self, topic=None):
        return self.command("backlog-add", "--topic", topic or self.topic, "--text", "Backlog")["ITEM"]

    def request(self, *args, task=None, items=None, topic=None):
        return self.command("request", "--topic", topic or self.topic,
                            "--task" if task else "--items", task or ",".join(items), *args)

    def start(self, task, run=None, topic=None):
        run = run or self.w.run_dir
        run.mkdir(exist_ok=True)
        self.command("start", "--run", run, "--topic", topic or self.topic, "--task", task)
        return run

    def dispatch(self):
        return self.w.dispatch(HC_TERMINAL_ID=self.hd.run_message_controller(self.w.run_dir))

    def data(self, topic=None):
        return self.hd.load_topic(self.w.repo, topic or self.topic)

    def backlog(self, topic=None):
        return self.hd.load_backlog(self.w.repo, topic or self.topic)

    def alter(self, topic=None, **changes):
        topic = topic or self.topic
        with self.hd.topic_lock(self.w.repo, topic):
            data = self.data(topic)
            data.update(changes)
            self.hd.save_topic(self.w.repo, topic, data)

    def set_task(self, task, topic=None, **changes):
        topic = topic or self.topic
        with self.hd.topic_lock(self.w.repo, topic):
            data = self.data(topic)
            data["tasks"][task].update(changes)
            self.hd.save_topic(self.w.repo, topic, data)

    def direct(self, name, **extra):
        args = argparse.Namespace(repo=str(self.w.repo), topic=self.topic, **extra)
        env = self.w.env(HC_TERMINAL_ID="") if name == "clean" else self.w.env()
        with mock.patch.dict(os.environ, env), mock.patch.object(
                self.hd.hd_format, "GLOBAL", self.hd.REPOS.parent), contextlib.redirect_stdout(io.StringIO()) as output:
            if name == "clean":
                args = argparse.Namespace(clean_cmd="run", kind="archived", repo=[str(self.w.repo)],
                                          topic=[self.topic], run=[], select=[], **extra)
                args.plan = self.hd.build_clean_plan(args)["plan"]
                self.hd.cmd_clean(args)
            else:
                getattr(self.hd, "cmd_topic_" + name)(args)
        return dict(line.split("=", 1) for line in output.getvalue().splitlines()
                    if "=" in line and line.split("=", 1)[0].isupper())

    def delivery(self):
        return self.command("deliver")["DELIVERED"]

    def owner_sent(self):
        return self.w.hc_state()["terminals"]["parent"].get("sent", [])

    def test_fake_conditional_send_does_not_record_a_status_mismatch(self):
        before = self.w.hc_state()
        result = subprocess.run(["hc", "send", "t1", "blocked", "--if", "working", "--json"],
                                capture_output=True, text=True, env=self.w.env())
        self.assertEqual(result.returncode, 10)
        self.assertEqual(json.loads(result.stdout)["error"], "status_mismatch")
        self.assertEqual(self.w.hc_state(), before)
        result = subprocess.run(["hc", "send", "--if", "idle", "t1", "delivered", "--json"],
                                capture_output=True, text=True, env=self.w.env())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.owner_sent(), ["delivered"])
        result = subprocess.run(["hc", "read", "t1"], capture_output=True, text=True, env=self.w.env())
        self.assertEqual(result.stdout, "previous output\n❯ ")

    def test_fake_keys_join_characters_and_submit_only_at_enter(self):
        for keys, expected in ((["/", "x", "space", "-", "-", "a"], []),
                               (["enter"], ["/x --a"])):
            result = subprocess.run(["hc", "keys", "t1", *keys], capture_output=True, text=True,
                                    env=self.w.env())
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(self.owner_sent(), expected)
        self.assertEqual(self.w.hc_state()["calls"][-1], ["keys", "t1", "enter"])

    def test_fake_conditional_send_rejects_unsupported_statuses(self):
        before = self.w.hc_state()
        for status in ("done", "blocked", "invalid"):
            with self.subTest(status=status):
                result = subprocess.run(["hc", "send", "t1", "blocked", "--if", status, "--json"],
                                        capture_output=True, text=True, env=self.w.env())
                self.assertEqual(result.returncode, 2)
                self.assertIn("invalid value", result.stderr)
                self.assertEqual(self.w.hc_state(), before)

    def test_claude_refinement_send_and_resend_do_not_duplicate_delivery(self):
        item = self.item()
        request = self.request(items=[item])
        expected = f"{self.topic}:{request['REQUEST']}"
        self.assertEqual(self.delivery(), expected)
        message = json.loads(request["MESSAGE"])
        self.assertEqual(self.owner_sent(), [message])
        sends = [call for call in self.w.hc_state()["calls"] if call[0] == "send"]
        self.assertEqual(sends, [["send", "t1", message, "--if", "idle", "--json"]])
        at = self.backlog()["items"][0]["request"]["delivered_at"]
        self.assertIsInstance(at, (float, int))
        self.assertEqual(self.delivery(), "")
        self.assertEqual(self.backlog()["items"][0]["request"]["delivered_at"], at)
        self.command("request", "--topic", self.topic, "--items", item, "--resend")
        self.assertEqual(self.delivery(), expected)
        self.assertEqual(self.owner_sent(), [message, message])

    def test_claude_checks_only_the_last_prompt_and_allows_done(self):
        self.request(items=[self.item()])
        self.w.patch("parent", screen="❯ earlier\noutput\n│ ❯ draft still being typed")
        self.assertEqual(self.delivery(), "")
        self.assertFalse(self.owner_sent())
        self.w.patch("parent", status="done", screen="❯ earlier\noutput\n❯ ")
        self.assertTrue(self.delivery())
        self.assertEqual(len(self.owner_sent()), 1)

    def test_deliver_skips_new_tabs_topic_states_and_unavailable_owners(self):
        task = self.task()
        self.request(task=task, *("--target", "new_tab"))
        self.assertEqual(self.delivery(), "")
        self.request(items=[self.item()])
        for field in ("archived", "paused_at", "deleting"):
            with self.subTest(field=field):
                self.alter(**{field: 0})
                self.assertEqual(self.delivery(), "")
                self.alter(**{field: None})
        for change in ({"state": "finished"}, {"status": "working"}, {"status": "blocked"},
                       {"status": "error"}):
            with self.subTest(change=change):
                self.w.patch("parent", **dict({"state": "live", "status": "idle"}, **change))
                self.assertEqual(self.delivery(), "")
        self.w.patch("parent", state="live", status="idle")
        owner = self.data()["owner"]
        for terminal in (None, "missing"):
            self.alter(owner=dict(owner, terminal=terminal))
            self.assertEqual(self.delivery(), "")
        self.assertFalse(self.owner_sent())

    def test_refine_groups_items_into_one_conditional_send_even_with_active_task(self):
        self.start(self.task())
        self.dispatch()
        items = [self.item(), self.item()]
        request = self.request(items=items)
        self.assertEqual(self.delivery(), f"{self.topic}:{request['REQUEST']}")
        self.assertEqual(self.owner_sent(), [json.loads(request["MESSAGE"])])
        sends = [call for call in self.w.hc_state()["calls"] if call[0] == "send"]
        self.assertEqual(sends, [["send", "t1", json.loads(request["MESSAGE"]), "--if", "idle", "--json"]])
        delivered = [item["request"]["delivered_at"] for item in self.backlog()["items"]]
        self.assertTrue(all(at is not None for at in delivered))
        self.assertEqual(len(set(delivered)), 1)
        self.assertEqual(self.delivery(), "")

    def test_non_claude_refinement_uses_owner_agent_and_conditional_send(self):
        owner = dict(self.data()["owner"], agent="codex")
        self.alter(owner=owner)
        self.w.patch("parent", app="codex", argv=["codex"], screen="❯ user draft")
        request = self.request(items=[self.item()], *("--agent", "claude"))
        self.assertTrue(self.delivery())
        self.assertEqual(self.owner_sent(), [json.loads(request["MESSAGE"])])
        self.assertIn("请细化 Topic", self.owner_sent()[0])
        self.assertFalse(any(call[0] in ("keys", "read") for call in self.w.hc_state()["calls"]))
        self.assertEqual(self.w.hc_state()["calls"][-1][-3:], ["--if", "idle", "--json"])

    def test_done_owner_receives_refinement_without_a_condition(self):
        for agent in ("codex", "agy", "claude"):
            with self.subTest(agent=agent):
                self.alter(owner=dict(self.data()["owner"], agent=agent))
                self.w.patch("parent", app=agent, argv=[agent], status="done")
                item = self.item()
                request = self.request(items=[item])
                try:
                    self.assertEqual(self.delivery(), f"{self.topic}:{request['REQUEST']}")
                    call = self.w.hc_state()["calls"][-1]
                    self.assertEqual(call, ["send", "t1", json.loads(request["MESSAGE"]), "--json"])
                    saved = self.backlog()["items"][-1]
                    self.assertIsNotNone(saved["request"]["delivered_at"])
                finally:
                    self.request(items=[item], *("--cancel",))

    def test_delivery_requires_the_current_recognized_owner_agent(self):
        task = self.task()
        item = self.item()
        for request_type in ("dispatch", "refine"):
            for app, argv in ((None, ["/bin/zsh"]), ("vim", ["/usr/bin/vim"]),
                              ("codex", ["/usr/local/bin/codex"])):
                with self.subTest(request_type=request_type, app=app):
                    self.w.patch("parent", app=app, argv=argv)
                    self.request(task=task if request_type == "dispatch" else None,
                                 items=[item] if request_type == "refine" else None)
                    before = self.owner_sent()
                    self.assertEqual(self.delivery(), "")
                    self.assertEqual(self.owner_sent(), before)
                    saved = (self.data()["tasks"][task] if request_type == "dispatch"
                             else self.backlog()["items"][0])
                    self.assertIsNone(saved["request"]["delivered_at"])
            self.request(task=task if request_type == "dispatch" else None,
                         items=[item] if request_type == "refine" else None, *("--cancel",))

    def test_delivery_normalizes_owner_agent_names_before_sending_refinement(self):
        self.alter(owner=dict(self.data()["owner"], agent="claude-code"))
        self.w.patch("parent", app="claude-code", argv=["/usr/local/bin/claude"])
        request = self.request(items=[self.item()])
        self.assertEqual(self.delivery(), f"{self.topic}:{request['REQUEST']}")
        self.assertEqual(self.owner_sent(), [json.loads(request["MESSAGE"])])
        self.assertEqual(self.w.hc_state()["calls"][-1][0], "send")

    def test_refinement_title_replaces_line_breaks_and_controls_with_spaces(self):
        title = "First\nSecond\r\t\x1b\x7f\x85\u2028\u2029\u200bLast"
        self.alter(title=title)
        item = self.item()
        request = self.request(items=[item])
        message = self.hd.topic_message(self.w.repo, self.data(), self.backlog()["items"][0]["request"],
                                        item_ids=[item])
        self.assertTrue(all(ch.isprintable() for ch in message), repr(message))
        self.assertEqual(json.loads(request["MESSAGE"]), message)
        self.assertIn("First Second" + " " * 8 + "Last", message)
        self.assertEqual(self.delivery(), f"{self.topic}:{request['REQUEST']}")
        self.assertEqual(self.owner_sent(), [message])
        self.assertEqual(self.data()["title"], title)

    def test_failed_send_or_observation_leaves_request_undelivered(self):
        self.request(items=[self.item()])
        self.w.patch("parent", refuse=True)
        self.assertEqual(self.delivery(), "")
        self.assertIsNone(self.backlog()["items"][0]["request"]["delivered_at"])
        self.alter(owner=dict(self.data()["owner"], agent="codex"))
        self.w.patch("parent", app="codex", argv=["codex"])
        self.assertEqual(self.delivery(), "")
        self.assertIsNone(self.backlog()["items"][0]["request"]["delivered_at"])
        self.alter(owner=dict(self.data()["owner"], agent="claude"))
        self.w.patch("parent", app="claude-code", argv=["claude"])
        self.w.patch("parent", refuse=False, screen="❯ draft")
        with mock.patch.object(self.hd, "styled_screen", return_value=None):
            self.assertEqual(self.direct("deliver")["DELIVERED"], "")
        self.assertIsNone(self.backlog()["items"][0]["request"]["delivered_at"])

    def test_conditional_send_closes_the_status_change_race(self):
        self.alter(owner=dict(self.data()["owner"], agent="codex"))
        self.w.patch("parent", app="codex", argv=["codex"])
        self.request(items=[self.item()])
        real_hc = self.hd.hc

        def change_status(*args, **kwargs):
            if args[0] == "send":
                self.w.patch("parent", status="working")
            return real_hc(*args, **kwargs)

        with mock.patch.object(self.hd, "hc", side_effect=change_status):
            self.assertEqual(self.direct("deliver")["DELIVERED"], "")
        self.assertIsNone(self.backlog()["items"][0]["request"]["delivered_at"])
        self.assertFalse(self.owner_sent())
        self.assertFalse(any(call[0] == "send" for call in self.w.hc_state()["calls"]))

    def test_dispatch_stays_in_new_tab_queue_while_active_tasks_change_state(self):
        task = self.task()
        request = self.request(task=task)
        other = self.init()
        active = self.task(other)
        run = self.start(active, topic=other)
        self.assertEqual(self.delivery(), "")
        self.set_task(active, topic=other, finished_at=0)
        self.assertEqual(self.delivery(), "")
        self.command("request", "--topic", self.topic, "--task", task, "--resend")
        self.set_task(active, topic=other, finished_at=None)
        state = self.hd.read_json(run / "state.json", {})
        state["finished"] = 0
        self.hd.write_json(run / "state.json", state)
        self.assertEqual(self.delivery(), "")
        self.command("request", "--topic", self.topic, "--task", task, "--resend")
        state.pop("finished")
        self.hd.write_json(run / "state.json", state)
        for control in ({"state": "paused"}, {"state": "stopping"}, {"state": "handoff"}):
            self.hd.set_control(run, **control)
            self.assertEqual(self.delivery(), "")
        for control in ({"state": "stopped"}, {"state": "running", "retired": {"at": 0}}):
            self.hd.set_control(run, **control)
            self.assertEqual(self.delivery(), "")
            self.command("request", "--topic", self.topic, "--task", task, "--resend")
        self.set_task(active, topic=other, run=None)
        self.hd.set_control(run, state="running")
        local = self.task()
        self.start(local, run=run)
        self.assertEqual(self.delivery(), "")
        self.assertEqual(self.data()["tasks"][task]["request"]["id"], request["REQUEST"])
        self.assertIsNone(self.data()["tasks"][task]["request"]["delivered_at"])
        self.assertFalse(self.owner_sent())
        self.assertFalse(self.hd.topic_owner_busy(self.w.repo, "t1"))

    def test_unbound_dispatch_keeps_both_topics_owner_available_until_cancelled(self):
        first_task = self.task()
        first_request = self.request(task=first_task)["REQUEST"]
        self.assertEqual(self.delivery(), "")
        self.assertFalse(self.hd.topic_owner_busy(self.w.repo, "t1"))
        other = self.init()
        second_task = self.task(other)
        second_request = self.request(task=second_task, topic=other)["REQUEST"]
        self.assertEqual(self.delivery(), "")
        self.assertIsNone(self.data(other)["tasks"][second_task]["request"]["delivered_at"])
        self.assertEqual(self.data()["tasks"][first_task]["request"]["id"], first_request)
        self.assertFalse(self.owner_sent())
        self.request(task=first_task, *("--cancel",))
        self.assertEqual(self.delivery(), "")
        self.assertEqual(self.data(other)["tasks"][second_task]["request"]["id"], second_request)
        self.assertFalse(self.owner_sent())
        self.assertFalse(self.hd.topic_owner_busy(self.w.repo, "t1"))

    def test_refinement_bypasses_a_dispatch_blocked_by_an_active_task(self):
        self.start(self.task())
        self.dispatch()
        queued = self.task()
        self.request(task=queued)
        refined = self.request(items=[self.item()])
        self.assertEqual(self.delivery(), f"{self.topic}:{refined['REQUEST']}")
        self.assertIsNone(self.data()["tasks"][queued]["request"]["delivered_at"])
        self.assertEqual(self.owner_sent(), [json.loads(refined["MESSAGE"])])

    def test_refinement_bypasses_queued_new_tab_dispatch_requests(self):
        delivered = self.task()
        self.request(task=delivered)
        self.assertEqual(self.delivery(), "")
        queued = self.task()
        self.request(task=queued)
        refined = self.request(items=[self.item()])
        self.assertEqual(self.delivery(), f"{self.topic}:{refined['REQUEST']}")
        self.assertIsNone(self.data()["tasks"][queued]["request"]["delivered_at"])
        self.assertEqual(self.owner_sent()[-1], json.loads(refined["MESSAGE"]))

    def test_delivery_picks_oldest_and_limits_each_owner_across_topics(self):
        old = self.item()
        first = self.request(items=[old])["REQUEST"]
        task = self.task()
        self.request(task=task)
        other = self.init()
        other_task = self.task(other)
        self.request(task=other_task, topic=other)
        self.w.set_terminals({"another": {"address": "t9", "status": "idle", "argv": ["codex"]}})
        separate = self.init("t9")
        separate_item = self.item(separate)
        separate_request = self.request(items=[separate_item], topic=separate)["REQUEST"]
        delivered = self.delivery().split(",")
        owner_topics = {entry.split(":")[0] for entry in delivered} - {separate}
        self.assertEqual(len(owner_topics), 1)
        if self.topic in owner_topics:
            self.assertIn(f"{self.topic}:{first}", delivered)
        self.assertIn(f"{separate}:{separate_request}", delivered)
        self.assertEqual(len(self.owner_sent()), 1)

    def test_repository_delivery_lock_does_not_wait_or_send(self):
        self.request(items=[self.item()])
        path = self.w.repo / ".cc-dispatch" / "topics" / ".deliver.lock"
        with path.open("a") as stream:
            fcntl.flock(stream, fcntl.LOCK_EX)
            self.assertEqual(self.delivery(), "")
        self.assertFalse(self.owner_sent())
        self.assertTrue(self.delivery())

    def test_pause_resume_preserves_independently_paused_runs_and_is_idempotent(self):
        run = self.start(self.task())
        meta = self.dispatch()
        separate = self.start(self.task(), run=run.parent / "dev-separate")
        independent = self.start(self.task(), run=run.parent / "dev-independent")
        paused = self.w.hd("pause", "--run", str(independent),
                           HC_TERMINAL_ID=self.hd.run_message_controller(independent))
        self.assertEqual(paused.returncode, 0, paused.stdout + paused.stderr)
        before = self.hd.control(independent)
        result = self.command("pause", "--topic", self.topic)
        self.assertEqual(set(result["PAUSED"].split(",")), {run.name, separate.name})
        self.assertEqual(set(self.data()["paused_runs"]), {run.name, separate.name})
        self.assertIsNotNone(self.data()["paused_at"])
        self.assertEqual(self.hd.control(run)["held"], ["a"])
        self.assertEqual(self.w.hc_state()["terminals"][meta["name"]]["status"], "idle")
        self.command("pause", "--topic", self.topic)
        self.assertEqual(set(self.data()["paused_runs"]), {run.name, separate.name})
        result = self.command("resume", "--topic", self.topic)
        self.assertEqual(set(result["RESUMED"].split(",")), {run.name, separate.name})
        self.assertIsNone(self.data()["paused_at"])
        self.assertEqual(self.data()["paused_runs"], [])
        self.assertEqual(self.hd.control(run)["state"], "running")
        self.assertEqual(self.hd.control(separate)["state"], "running")
        self.assertEqual(self.hd.control(independent), before)
        self.assertEqual(self.command("resume", "--topic", self.topic)["RESUMED"], "")

    def test_pause_and_resume_leave_finished_tasks_finished(self):
        done_task = self.task()
        done = self.start(done_task, run=self.w.run_dir.parent / "dev-done")
        self.command("finish", "--run", done, "--line", "Done")
        live = self.start(self.task())
        result = self.command("pause", "--topic", self.topic)
        self.assertEqual(result["PAUSED"], live.name)
        self.command("resume", "--topic", self.topic)
        self.assertIsNotNone(self.data()["tasks"][done_task]["finished_at"])

    def test_pause_blocks_start_and_queued_requests_deliver_after_resume(self):
        task = self.task()
        self.request(task=task)
        request = self.request(items=[self.item()])["REQUEST"]
        self.command("pause", "--topic", self.topic)
        self.assertEqual(self.delivery(), "")
        self.assertEqual(self.command("start", "--run", self.w.run_dir, "--topic", self.topic,
                                      "--task", task, code=3)["FAILURE"], "TOPIC_PAUSED")
        self.command("resume", "--topic", self.topic)
        self.assertEqual(self.delivery(), f"{self.topic}:{request}")

    def test_paused_topic_allows_cancelling_dispatch_and_refinement_requests(self):
        task = self.task()
        item = self.item()
        dispatch = self.request(task=task)["REQUEST"]
        refine = self.request(items=[item])["REQUEST"]
        self.command("pause", "--topic", self.topic)
        self.assertEqual(self.request(task=task, *("--cancel",)), {"CANCELLED": dispatch})
        self.assertEqual(self.request(items=[item], *("--cancel",)), {"CANCELLED": refine})
        self.assertIsNone(self.data()["tasks"][task]["request"])
        self.assertEqual((self.backlog()["items"][0]["status"],
                          self.backlog()["items"][0]["request"]), ("open", None))
        self.assertEqual(self.command("request", "--topic", self.topic, "--task", task,
                                      "--resend", code=3)["FAILURE"], "TOPIC_PAUSED")
        self.command("resume", "--topic", self.topic)
        self.assertEqual(self.delivery(), "")

    def test_cancellation_still_refuses_archived_or_deleting_topics(self):
        task = self.task()
        item = self.item()
        self.request(task=task)
        self.request(items=[item])
        for field, failure in (("archived", "TOPIC_ARCHIVED"), ("deleting", "TOPIC_DELETING")):
            with self.subTest(field=field):
                self.alter(**{field: 0})
                for flag, value in (("--task", task), ("--items", item)):
                    result = self.command("request", "--topic", self.topic, flag, value, "--cancel", code=3)
                    self.assertEqual(result["FAILURE"], failure)
                self.assertIsNotNone(self.data()["tasks"][task]["request"])
                self.assertIsNotNone(self.backlog()["items"][0]["request"])
                self.alter(**{field: None})

    def test_stop_clears_topic_pause_without_allowing_resume_to_restart_stopped_runs(self):
        run = self.start(self.task())
        self.command("pause", "--topic", self.topic)
        self.assertEqual(self.data()["paused_runs"], [run.name])
        self.direct("stop", wait=0)
        self.assertIsNone(self.data()["paused_at"])
        self.assertEqual(self.data()["paused_runs"], [])
        self.assertEqual(self.command("resume", "--topic", self.topic)["RESUMED"], "")
        self.assertEqual(self.hd.control(run)["state"], "stopped")

    def test_topic_resume_only_restores_runs_that_remain_paused(self):
        runs = [self.start(self.task(), run=self.w.run_dir.parent / ("dev-" + state))
                for state in ("stopped", "running", "handoff", "stopping", "paused")]
        self.command("pause", "--topic", self.topic)
        for state, run in zip(("stopped", "running", "handoff", "stopping", "paused"), runs):
            self.hd.set_control(run, state=state)
        self.assertEqual(self.command("resume", "--topic", self.topic)["RESUMED"], runs[-1].name)
        self.assertEqual([self.hd.control(run)["state"] for run in runs],
                         ["stopped", "running", "handoff", "stopping", "running"])
        self.assertEqual(self.data()["paused_runs"], [])

    def test_stopping_topic_blocks_requests_and_delivery(self):
        task = self.task()
        item = self.item()
        self.request(task=task)
        self.request(items=[item])
        self.alter(stopping_at=0)
        self.assertEqual(self.delivery(), "")
        for flag, value in (("--task", task), ("--items", item)):
            self.assertEqual(self.command("request", "--topic", self.topic, flag, value,
                                          code=3)["FAILURE"], "TOPIC_STOPPING")
        self.assertFalse(self.owner_sent())

    def test_stop_blocks_starts_and_resume_until_all_bound_runs_finish(self):
        run = self.start(self.task())
        another = self.start(self.task(), run=run.parent / "dev-another")
        draft = self.task()
        child = run.parent / "dev-child"
        child.mkdir()
        original_stop = self.hd.cmd_stop

        def stop_while_starting(args):
            result = self.command("start", "--run", child, "--parent", run, code=3)
            self.assertEqual(result["FAILURE"], "TOPIC_STOPPING")
            result = self.command("start", "--run", child, "--topic", self.topic, "--task", draft, code=3)
            self.assertEqual(result["FAILURE"], "TOPIC_STOPPING")
            self.assertIsNotNone(self.data().get("stopping_at"))
            for action in ("pause", "resume", "stop"):
                self.assertEqual(self.command(action, "--topic", self.topic, code=3)["FAILURE"],
                                 "TOPIC_STOPPING")
            original_stop(args)

        with mock.patch.object(self.hd, "cmd_stop", side_effect=stop_while_starting):
            stopped = self.direct("stop", wait=0)["STOPPED"]
        self.assertEqual(set(stopped.split(",")), {run.name, another.name})
        self.assertIsNone(self.data().get("stopping_at"))
        self.assertEqual([self.hd.control(bound)["state"] for bound in (run, another)],
                         ["stopped", "stopped"])
        self.assertIsNone(self.data()["tasks"][draft]["run"])
        self.assertEqual(self.command("start", "--run", child, "--parent", run)["TOPIC"], self.topic)

    def test_stop_clears_its_marker_when_a_run_cannot_be_stopped(self):
        self.start(self.task())

        def interrupted(args):
            self.assertIsNotNone(self.data().get("stopping_at"))
            raise OSError("stop interrupted")

        with mock.patch.object(self.hd, "cmd_stop", side_effect=interrupted):
            with self.assertRaisesRegex(OSError, "stop interrupted"):
                self.direct("stop", wait=0)
        self.assertIsNone(self.data().get("stopping_at"))
        self.assertEqual(self.command("resume", "--topic", self.topic)["RESUMED"], "")

    def test_resume_preserves_activation_changes_in_topic_and_state(self):
        task = self.task()
        run = self.start(task)
        self.command("pause", "--topic", self.topic)
        self.command("finish", "--run", run, "--line", "Finished")
        self.alter(archived=123)
        (run / "archived").write_text("123\n")
        self.command("resume", "--topic", self.topic)
        self.assertIsNone(self.data()["archived"])
        self.assertIsNone(self.data()["tasks"][task]["finished_at"])
        self.assertNotIn("finished", self.hd.read_json(run / "state.json", {}))
        self.assertFalse((run / "archived").exists())
        self.assertEqual(self.data()["paused_runs"], [])

    def test_stop_cancels_delivered_and_queued_requests_keeps_drafts_and_notifies(self):
        run = self.start(self.task())
        meta = self.dispatch()
        self.w.patch(meta["name"], status="idle", on_send={"status": "done", "turn": 1,
                     "write": [meta["report"], '{"status": "partial"}']})
        item = self.item()
        self.request(items=[item])
        draft = self.task()
        self.request(task=draft)
        self.assertTrue(self.delivery())
        finished_task = self.task()
        finished_run = self.start(finished_task, run=run.parent / "dev-finished")
        self.command("finish", "--run", finished_run, "--line", "Already done")
        with mock.patch.object(self.hd, "cmd_stop", wraps=self.hd.cmd_stop) as stop:
            result = self.direct("stop", wait=0)
        self.assertEqual(result["STOPPED"], run.name)
        self.assertEqual(stop.call_count, 1)
        self.assertEqual(stop.call_args.args[0].wait, 0)
        self.assertEqual(self.hd.control(run)["state"], "stopped")
        self.assertEqual(self.hd.control(finished_run)["state"], "running")
        self.assertTrue((run / "stop.md").exists())
        self.assertIn(draft, self.data()["tasks"])
        self.assertIsNone(self.data()["tasks"][draft]["request"])
        self.assertEqual((self.backlog()["items"][0]["status"],
                          self.backlog()["items"][0]["request"]), ("open", None))
        self.assertIn(self.hd.STOP_NOTE.format(run=run.name, report=run / "stop.md"),
                      self.w.hc_state()["terminals"][meta["parent"]].get("sent", []))

    def test_archive_reports_all_unfinished_tasks_and_unanswered_items_without_changes(self):
        task = self.task()
        run = self.start(task)
        other_task = self.task()
        other_run = self.start(other_task, run=run.parent / "dev-child")
        self.hd.write_json(other_run / "asks.json", {"choice": {"title": "Choose", "asked": 10}})
        draft = self.task()
        request = self.request(task=draft)["REQUEST"]
        before = self.data()
        result = self.w.hd("topic", "archive", "--repo", str(self.w.repo), "--topic", self.topic)
        self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
        self.assertEqual(self.w.kv(result)["FAILURE"], "ARCHIVE_BLOCKED")
        for reason in (task, other_task, "choice", other_run.name):
            self.assertIn(reason, result.stdout)
        self.assertEqual(self.data(), before)
        self.assertEqual(self.data()["tasks"][draft]["request"]["id"], request)
        self.assertFalse((run / "archived").exists())
        self.assertFalse((other_run / "archived").exists())

    def test_archive_accepts_each_completion_source_and_unarchive_removes_all_markers(self):
        runs = []
        for name in ("task", "state", "stopped", "retired"):
            task = self.task()
            run = self.start(task, run=self.w.run_dir.parent / ("dev-" + name))
            runs.append(run)
            if name == "task":
                self.set_task(task, finished_at=0)
            elif name == "state":
                state = self.hd.read_json(run / "state.json", {})
                self.hd.write_json(run / "state.json", dict(state, finished=0))
            elif name == "stopped":
                self.hd.set_control(run, state="stopped")
            else:
                self.hd.set_control(run, state="running", retired={"at": 0})
        draft = self.task()
        self.request(task=draft)
        item = self.item()
        self.request(items=[item])
        self.assertEqual(self.command("archive", "--topic", self.topic)["ARCHIVED"], self.topic)
        self.assertIsNotNone(self.data()["archived"])
        self.assertTrue(all((run / "archived").exists() for run in runs))
        self.assertIn(draft, self.data()["tasks"])
        self.assertIsNone(self.data()["tasks"][draft]["request"])
        self.assertEqual((self.backlog()["items"][0]["status"],
                          self.backlog()["items"][0]["request"]), ("open", None))
        self.assertEqual(self.command("request", "--topic", self.topic, "--task", draft,
                                      code=3)["FAILURE"], "TOPIC_ARCHIVED")
        self.assertEqual(self.command("start", "--run", self.w.run_dir, "--topic", self.topic,
                                      "--task", draft, code=3)["FAILURE"], "TOPIC_ARCHIVED")
        self.assertEqual(self.delivery(), "")
        self.assertEqual(self.command("unarchive", "--topic", self.topic)["UNARCHIVED"], self.topic)
        self.assertIsNone(self.data()["archived"])
        self.assertTrue(all(not (run / "archived").exists() for run in runs))

    def test_archive_requires_current_answers_including_parked_cards_and_migrated_pending(self):
        task = self.task()
        run = self.start(task)
        self.set_task(task, finished_at=1)
        state = self.hd.read_json(run / "state.json", {})
        state.update(tasks={"card": {"status": "parked", "parked_why": "user"}})
        self.hd.write_json(run / "state.json", state)
        self.hd.write_json(run / "asks.json", {
            "ask": {"title": "Question", "asked": 10},
            "pending:other": {"kind": "question", "title": "other", "context": "Choose"}})
        (run / "answers.jsonl").write_text('{"id": "ask", "at": 9}\n')
        result = self.w.hd("topic", "archive", "--repo", str(self.w.repo), "--topic", self.topic)
        self.assertEqual(result.returncode, 3)
        for key in ("ask", "card:card", "pending:other"):
            self.assertIn(key, result.stdout)
        with (run / "answers.jsonl").open("a") as stream:
            for key in ("ask", "card:card", "pending:other"):
                stream.write(json.dumps({"id": key, "at": 20}) + "\n")
        self.command("archive", "--topic", self.topic)

    def archived_runs(self):
        runs = [self.start(self.task()), self.start(self.task(), run=self.w.run_dir.parent / "dev-second")]
        for task in self.data()["tasks"]:
            self.set_task(task, finished_at=1)
        self.command("archive", "--topic", self.topic)
        return runs

    def test_delete_requires_archiving_and_preflights_all_runs_before_deleting_any(self):
        self.assertEqual(self.command("clean", "--topic", self.topic, code=3)["FAILURE"], "NOT_ARCHIVED")
        first, second = self.archived_runs()
        before = self.data()
        for state in ("paused", "stopping", "handoff"):
            with self.subTest(state=state):
                self.hd.set_control(second, state=state)
                result = self.w.clean("--topic", self.topic, HC_TERMINAL_ID="")
                self.assertEqual(result.returncode, 3)
                self.assertEqual(self.w.kv(result)["FAILURE"], "DELETE_BLOCKED")
                self.assertIn(second.name, result.stdout)
                self.assertIn(state, result.stdout)
                self.assertTrue(first.exists())
                self.assertTrue(second.exists())
                self.assertEqual(self.data(), before)
        self.hd.set_control(second, state="running")
        (second / "archived").unlink()
        self.assertEqual(self.command("clean", "--topic", self.topic, code=3)["FAILURE"], "DELETE_BLOCKED")
        self.assertTrue(first.exists())
        self.assertIsNone(self.data()["deleting"])

    def test_delete_blocks_live_working_helpers_using_retire_rule(self):
        task = self.task()
        self.start(task)
        meta = self.dispatch()
        self.set_task(task, finished_at=1)
        self.command("archive", "--topic", self.topic)
        result = self.w.clean("--topic", self.topic, HC_TERMINAL_ID="")
        self.assertEqual(result.returncode, 3)
        self.assertIn("HELPERS_AT_WORK", result.stdout)
        self.assertTrue(self.w.run_dir.exists())
        self.assertIsNone(self.data()["deleting"])
        self.assertFalse(any(call[0] in ("kill", "rm") for call in self.w.hc_state()["calls"]))
        self.w.patch(meta["name"], status="done")
        self.command("clean", "--topic", self.topic)
        self.assertFalse(self.w.run_dir.exists())

    def test_delete_removes_bound_runs_topic_and_preserves_external_lock(self):
        runs = self.archived_runs()
        result = self.command("clean", "--topic", self.topic)
        self.assertEqual(result["DELETED"], self.topic)
        self.assertEqual(result["RUNS"], "2")
        self.assertTrue(all(not run.exists() for run in runs))
        self.assertFalse(self.hd.topic_dir(self.w.repo, self.topic).exists())
        self.assertTrue((self.w.repo / ".cc-dispatch" / "topics" / f".{self.topic}.lock").exists())

    def test_partial_delete_preserves_deleting_blocks_send_and_resumes_missing_runs(self):
        first, second = self.archived_runs()
        real_delete = self.hd.purge_remove

        def fail_second(path):
            if str(path) == str(second):
                raise OSError("injected delete failure")
            real_delete(path)

        with mock.patch.object(self.hd, "purge_remove", side_effect=fail_second):
            with self.assertRaises(SystemExit) as raised:
                self.direct("clean")
        self.assertEqual(raised.exception.code, 3)
        self.assertFalse(first.exists())
        self.assertTrue(second.exists())
        deleting = self.data()["deleting"]
        self.assertIsNotNone(deleting)
        prompt = self.w.root / "send.md"
        prompt.write_text("Continue")
        result = self.w.hd("send", "--run", str(second), "--call", "missing", "--prompt", str(prompt),
                           HC_TERMINAL_ID=self.hd.run_message_controller(second))
        self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
        self.assertEqual(self.w.kv(result)["FAILURE"], "TOPIC_DELETING")
        self.assertEqual(self.data()["deleting"], deleting)
        self.assertEqual(self.delivery(), "")
        self.assertEqual(self.command("clean", "--topic", self.topic)["RUNS"], "2")
        self.assertFalse(second.exists())
        self.assertFalse(self.hd.topic_dir(self.w.repo, self.topic).exists())


if __name__ == "__main__":
    unittest.main()
