"""Read helper recycling and session resumption use fake hc and isolated native homes."""
import contextlib
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
from unittest import mock

from test_hd_run_control import RunFixture


class AutoClose(RunFixture):
    def setUp(self):
        super().setUp()
        self.prompt = self.w.root / "follow-up.md"
        self.prompt.write_text("Answer a follow-up in the same conversation.")

    def completed(self, call="a", mode="read", status="done"):
        meta = self.w.dispatch(call, mode=mode)
        Path(meta["report"]).write_text('{"status":"done"}')
        self.w.patch(meta["name"], status=status, turn=1)
        return meta

    def collect(self, call=None):
        return self.direct("collect", run=str(self.w.run_dir), call=call)

    def send(self, call="a", code=0):
        return self.direct("send", exit_code=code, run=str(self.w.run_dir),
                           call=call, prompt=str(self.prompt))

    def codex_session(self, meta, session="original-thread"):
        home = Path(os.environ["CODEX_HOME"])
        home.mkdir(exist_ok=True)
        rollout = home / (session + ".jsonl")
        rollout.write_text("")
        with contextlib.closing(sqlite3.connect(home / "state_5.sqlite")) as con, con:
            con.execute("CREATE TABLE IF NOT EXISTS threads "
                        "(id TEXT, rollout_path TEXT, created_at INTEGER, first_user_message TEXT)")
            con.execute("INSERT INTO threads VALUES (?, ?, 1, ?)",
                        (session, str(rollout), str(Path(meta["agent_dir"]) / "task-1.md")))
        return home

    def test_collect_and_wait_close_good_read_reports_only_once_when_done_or_idle(self):
        for index, (command, status) in enumerate((("collect", "done"), ("collect", "idle"),
                                                   ("wait", "done"), ("wait", "idle"))):
            with self.subTest(command=command, status=status):
                call = f"read-{index}"
                meta = self.completed(call, status=status)
                if command == "collect":
                    output = self.collect()
                else:
                    output = self.direct("wait", run=str(self.w.run_dir), timeout=0, stall=60)
                self.assertIn("REPORT_OK", output)
                self.assertIn("AUTO_CLOSED=" + call, output)
                self.assertFalse(self.w.meta(call)["open"])
                self.assertEqual(self.w.meta(call)["report_check"], "ok")
                self.assertNotIn(meta["name"], self.w.hc_state()["terminals"])
                self.assertEqual([event["ev"] for event in self.w.events(call)].count("auto_close"), 1)
                self.assertTrue(Path(meta["report"]).is_file())
                self.assertTrue((Path(meta["agent_dir"]) / "report-r1.json").is_file())
                commands = self.w.hc_state()["calls"]
                self.assertIn(["kill", meta["address"]], commands)
                self.assertIn(["rm", meta["address"]], commands)
                self.assertNotIn("AUTO_CLOSED=", self.collect())

    def test_write_net_bad_missing_and_busy_read_calls_stay_open(self):
        cases = (("write", "done", "good"), ("net", "idle", "good"),
                 ("read", "done", "bad"), ("read", "idle", "missing"),
                 ("read", "working", "good"), ("read", "error", "good"),
                 ("read", "blocked", "good"))
        for index, (mode, status, report) in enumerate(cases):
            with self.subTest(mode=mode, status=status, report=report):
                call = f"kept-{index}"
                meta = self.completed(call, mode, status)
                if report == "bad":
                    Path(meta["report"]).write_text("{}")
                elif report == "missing":
                    Path(meta["report"]).unlink()
                output = self.collect(call)
                self.assertNotIn("AUTO_CLOSED=" + call, output)
                if report == "bad":
                    self.assertIn("REPORT_BAD", output)
                self.assertTrue(self.w.meta(call)["open"])
                self.assertIn(meta["name"], self.w.hc_state()["terminals"])
                self.assertNotIn("auto_close", [event["ev"] for event in self.w.events(call)])
                self.w.patch(meta["name"], status="done")

    def test_close_failure_keeps_the_terminal_tracked_and_can_be_retried(self):
        meta = self.completed()
        with mock.patch.object(self.hd, "close_terminal", return_value=False):
            self.assertNotIn("AUTO_CLOSED=", self.collect("a"))
        self.assertTrue(self.w.meta()["open"])
        self.assertNotIn("auto_close", [event["ev"] for event in self.w.events()])
        self.assertIn(meta["name"], self.w.hc_state()["terminals"])
        self.assertIn("AUTO_CLOSED=a", self.collect("a"))
        self.assertFalse(self.w.meta()["open"])

    def test_a_helper_that_started_working_after_observation_is_not_closed(self):
        meta = self.completed()
        observed = self.hd.observe(meta)
        self.w.patch(meta["name"], status="working", turn=2)
        with contextlib.redirect_stdout(io.StringIO()) as output:
            self.hd.collect_one(self.w.run_dir, meta, observed)
        self.assertNotIn("AUTO_CLOSED=", output.getvalue())
        self.assertTrue(self.w.meta()["open"])
        self.assertNotIn(["kill", meta["address"]], self.w.hc_state()["calls"])

    def test_send_reopens_the_original_codex_thread_then_delivers_and_collects_the_new_round(self):
        meta = self.completed()
        home = self.codex_session(meta)
        self.collect()
        before = len(self.w.hc_state()["calls"])
        output = self.send()
        self.assertIn("REOPENED=a", output)
        self.assertIn("SENT=yes", output)
        current = self.w.meta()
        self.assertTrue(current["open"])
        self.assertEqual(current["round"], 2)
        self.assertIsNone(current["acked"])
        self.assertIsNone(current["report_check"])
        self.assertTrue((Path(meta["agent_dir"]) / "task-2.md").is_file())
        self.assertTrue(Path(meta["report"]).with_name("report.r1.json").is_file())
        commands = self.w.hc_state()["calls"][before:]
        run_index = next(index for index, command in enumerate(commands) if command[0] == "run")
        send_index = next(index for index, command in enumerate(commands) if command[0] == "send")
        self.assertLess(run_index, send_index)
        resumed = commands[run_index]
        argv = resumed[resumed.index("--") + 1:]
        self.assertEqual(argv[:4], ["env", f"CODEX_HOME={home}", "codex", "resume"])
        self.assertIn("--no-daemon", argv)
        self.assertEqual(argv[-1], "original-thread")
        self.assertIn("--outlive-parent", resumed)
        self.assertEqual(resumed[resumed.index("--parent") + 1], "t1")
        self.assertEqual(self.w.events()[-2]["ev"], "reopen")
        self.assertEqual(self.w.events()[-2]["session"], "original-thread")
        self.assertEqual(self.w.events()[-1]["ev"], "send")
        Path(meta["report"]).write_text('{"status":"follow-up"}')
        self.w.patch(current["name"], status="done", turn=1)
        self.assertIn("AUTO_CLOSED=a", self.collect())
        self.assertEqual(json.loads((Path(meta["agent_dir"]) / "report-r2.json").read_text()),
                         {"status": "follow-up"})

    def test_claude_and_agy_resume_their_recorded_session(self):
        for agent, flag in (("claude", "--resume"), ("agy", "--conversation")):
            with self.subTest(agent=agent):
                meta = self.completed(agent)
                meta.update(agent=agent, agent_session="original-" + agent)
                self.hd.save(self.w.run_dir, meta)
                self.collect()
                before = len(self.w.hc_state()["calls"])
                output = self.send(agent)
                self.assertIn("REOPENED=" + agent, output)
                self.assertIn("SENT=yes", output)
                resumed = next(command for command in self.w.hc_state()["calls"][before:]
                               if command[0] == "run")
                argv = resumed[resumed.index("--") + 1:]
                self.assertEqual(argv[0], agent)
                self.assertEqual(argv[argv.index(flag) + 1], "original-" + agent)
                self.w.patch(meta["name"], status="done")

    def test_finished_write_call_can_also_resume_without_starting_a_fresh_session(self):
        meta = self.completed(mode="write")
        self.codex_session(meta)
        self.w.patch(meta["name"], state="finished")
        self.assertIn("REOPENED=a", self.send())
        self.assertTrue(self.w.meta()["open"])
        self.assertEqual(self.w.meta()["mode"], "write")

    def test_resume_transport_errors_or_malformed_replies_keep_the_original_not_live_refusal(self):
        meta = self.completed()
        self.collect()
        original = self.hd.hc
        replies = (subprocess.CompletedProcess([], 3, '{"address":"failed"}', "failed"),
                   subprocess.CompletedProcess([], 0, '{"error":"failed"}', ""),
                   subprocess.CompletedProcess([], 0, "not JSON", ""),
                   subprocess.CompletedProcess([], 0, "[]", ""),
                   subprocess.CompletedProcess([], 0, "null", ""), OSError("hc unavailable"))
        for reply in replies:
            with self.subTest(reply=str(reply)):
                attempted = []

                def failing(*args, **kwargs):
                    if args[0] == "run":
                        attempted.append(args)
                        if isinstance(reply, OSError):
                            raise reply
                        return reply
                    return original(*args, **kwargs)

                with mock.patch.object(self.hd, "resume_argv",
                                       return_value=(["codex", "resume", "original-thread"], "original-thread")), \
                        mock.patch.object(self.hd, "hc", side_effect=failing):
                    output = self.send(code=2)
                self.assertIn("NOT_LIVE:", output)
                self.assertNotIn("REOPENED=", output)
                self.assertEqual(len(attempted), 1)
                self.assertFalse(self.w.meta()["open"])
                self.assertEqual(self.w.meta()["round"], 1)
                self.assertEqual(Path(meta["report"]).read_text(), '{"status":"done"}')
                self.assertNotIn("reopen", [event["ev"] for event in self.w.events()])
                self.assertFalse(any(command[0] == "send" for command in self.w.hc_state()["calls"]))

    def test_a_closed_call_without_a_session_is_not_replaced_with_a_fresh_one(self):
        self.completed()
        self.collect()
        before = len(self.w.hc_state()["calls"])
        self.assertIn("NOT_LIVE:", self.send(code=2))
        self.assertFalse(any(command[0] in ("run", "send")
                             for command in self.w.hc_state()["calls"][before:]))

    def test_lost_and_unknown_calls_are_never_automatically_reopened(self):
        meta = self.completed()
        original = dict(meta)
        for state, is_open, lost, report_check in (("gone", True, None, None),
                                                  ("gone", False, {"round": 1}, "ok"),
                                                  ("unknown", False, None, "ok")):
            with self.subTest(state=state, open=is_open, lost=lost):
                meta = {**original, "open": is_open, "lost": lost, "report_check": report_check}
                self.hd.save(self.w.run_dir, meta)
                self.w.patch(meta["name"], state=state)
                with mock.patch.object(self.hd, "resume_argv",
                                       side_effect=AssertionError("must not reopen lost or unknown calls")):
                    self.assertIn("NOT_LIVE:", self.send(code=2))
                self.assertEqual(self.w.meta()["round"], 1)

    def test_paused_stopped_tidied_and_held_topics_refuse_before_resuming(self):
        self.completed()
        self.collect()
        with mock.patch.object(self.hd, "resume_argv",
                               side_effect=AssertionError("must check controls before resuming")):
            for state in ("paused", "stopping", "stopped", "handoff"):
                with self.subTest(state=state):
                    self.hd.set_control(self.w.run_dir, state=state)
                    self.assertIn("RUN_CONTROL=" + state, self.send(code=3))
            self.hd.set_control(self.w.run_dir, state="running")
            topic = self.hd.new_topic_data("held", "Held", {"terminal": "t1"})
            topic["tasks"]["k1"] = {"run": self.w.run_dir.name}
            self.hd.write_json(self.w.run_dir / "state.json", {"topic": "held", "task": "k1"})
            for key, failure in (("paused_at", "TOPIC_PAUSED"), ("stopping_at", "TOPIC_STOPPING"),
                                 ("deleting", "TOPIC_DELETING")):
                with self.subTest(topic_hold=key):
                    self.hd.save_topic(self.w.repo, "held", {**topic, key: 1})
                    self.assertIn("FAILURE=" + failure, self.send(code=3))
            self.hd.save_topic(self.w.repo, "held", topic)
            meta = self.w.meta()
            meta["tidied"] = {"at": 1}
            self.hd.save(self.w.run_dir, meta)
            self.assertIn("FAILURE=TIDIED", self.send(code=3))
