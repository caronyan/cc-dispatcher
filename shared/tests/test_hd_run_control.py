"""Run ownership, call containment and recoverable controls use temporary repos and fake hc."""
import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import unittest
from unittest import mock

from test_hd_dispatch import Env, module


class RunFixture(unittest.TestCase):
    # Tests that keep more helpers at work than the global limit (limits.workers) set this higher.
    workers = None

    def setUp(self):
        self.w = Env()
        self.addCleanup(shutil.rmtree, self.w.root)
        extra = {}
        if self.workers:
            table = json.loads(Path(os.environ["CC_HD_TABLE"]).read_text())
            table["limits"]["workers"] = self.workers
            (self.w.root / "dispatch.json").write_text(json.dumps(table, ensure_ascii=False))
            extra["CC_HD_TABLE"] = str(self.w.root / "dispatch.json")
        env = mock.patch.dict(os.environ, self.w.env(**extra))
        env.start()
        self.addCleanup(env.stop)
        self.hd = module()

    def command(self, *args, code=0, **env):
        result = self.w.hd(*map(str, args), **env)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return self.w.kv(result)

    def direct(self, command, exit_code=None, **args):
        with contextlib.redirect_stdout(io.StringIO()) as output:
            try:
                getattr(self.hd, "cmd_" + command)(argparse.Namespace(**args))
                actual = 0
            except SystemExit as error:
                if exit_code is None:
                    raise
                actual = error.code
            if exit_code is not None:
                self.assertEqual(actual, exit_code, output.getvalue())
        return output.getvalue()

    def files(self, root=None):
        root = root or self.w.run_dir
        return {str(path.relative_to(root)): path.read_bytes()
                for path in root.rglob("*") if path.is_file()}

    def new_owner(self):
        self.w.set_terminals({"next": {"address": "t2", "status": "working",
                                      "app": "codex", "argv": ["codex"]}})
        self.command("takeover", "--run", self.w.run_dir, "--force", HC_TERMINAL_ID="t2")

    def topic_runs(self):
        runs, tasks = [], {}
        for index in range(3):
            run = self.w.run_dir.parent / f"dev-task-{index}"
            run.mkdir()
            runs.append(run)
            self.hd.write_json(run / "state.json", {"topic": "shared", "task": f"k{index}"})
            self.hd.set_control(run, state="running", owner=f"t{index + 2}")
            tasks[f"k{index}"] = {"title": "Task", "kind": "dev", "run": run.name,
                                  "finished_at": None, "abandoned_at": None}
        self.hd.save_topic(self.w.repo, "shared", {
            "id": "shared", "title": "Shared work", "owner": {"terminal": "t1"},
            "tasks": tasks, "paused_runs": [], "paused_at": None,
        })
        return runs

    def topic_command(self, name, **args):
        return self.direct("topic", repo=str(self.w.repo), topic="shared",
                           topic_cmd=name, wait=0, **args)


class RunOwnership(RunFixture):
    def test_previous_controller_cannot_write_handoff_recovery_or_decisions(self):
        meta = self.w.dispatch(mode="read")
        self.new_owner()
        self.w.patch(meta["name"], state="gone")
        self.hd.write_json(self.w.run_dir / "asks.json", {
            "choice": {"kind": "question", "title": "Choose", "asked": 1},
        })
        addition = self.w.root / "ask.json"
        addition.write_text('{"new": {"kind": "question", "title": "New"}}')
        for args in (("handoff", "--no-notes"), ("recover", "--fresh"),
                     ("ask", "--add", addition),
                     ("ask", "--resolve", "choice", "--decision", "yes")):
            with self.subTest(command=args[0], flags=str(args[1:])):
                files, terminals = self.files(), self.w.hc_state()
                result = self.w.hd(args[0], "--run", str(self.w.run_dir), *map(str, args[1:]))
                self.assertEqual((result.returncode, self.w.kv(result).get("RUN_CONTROL")),
                                 (3, "adopted"), result.stdout + result.stderr)
                self.assertEqual(self.files(), files)
                self.assertEqual(self.w.hc_state(), terminals)
        self.assertEqual(self.command("ask", "--run", self.w.run_dir, "--list")["OPEN"], "1")

    def test_controller_and_user_can_write_handoff_recovery_and_decisions(self):
        meta = self.w.dispatch(mode="read")
        self.new_owner()
        addition = self.w.root / "ask.json"
        addition.write_text('{"choice": {"kind": "question", "title": "Choose"}}')
        for terminal in ("t2", ""):
            with self.subTest(terminal=terminal):
                env = {"HC_TERMINAL_ID": terminal}
                self.command("ask", "--run", self.w.run_dir, "--add", addition, **env)
                self.command("ask", "--run", self.w.run_dir, "--resolve", "choice",
                             "--decision", "yes", **env)
                self.w.patch(self.w.meta()["name"], state="gone")
                self.command("recover", "--run", self.w.run_dir, "--call", "a", "--fresh", **env)
                self.assertTrue(self.w.meta()["open"])
                self.command("handoff", "--run", self.w.run_dir, "--no-notes", **env)
                self.command("resume", "--run", self.w.run_dir, **env)
        self.assertEqual(self.hd.control(self.w.run_dir)["owner"], "t2")
        self.assertEqual(meta["call"], self.w.meta()["call"])

    def test_forced_takeover_can_recover_another_controllers_lost_helper(self):
        meta = self.w.dispatch(mode="read")
        self.hd.set_control(self.w.run_dir, state="running", owner="t1")
        self.w.patch(meta["name"], state="gone")
        self.new_owner()
        control = self.hd.control(self.w.run_dir)
        self.assertEqual((control["owner"], control["state"], control["held"]), ("t2", "paused", ["a"]))
        self.assertTrue(self.w.meta()["open"])

    def test_ownership_is_checked_again_after_acquiring_the_run_lock(self):
        self.w.dispatch(mode="read")
        original = self.hd.run_topic_guard

        @contextlib.contextmanager
        def adopted_before_lock(run, **kwargs):
            self.hd.set_control(run, state="running", owner="t2")
            with original(run, **kwargs):
                yield

        with mock.patch.object(self.hd, "run_topic_guard", side_effect=adopted_before_lock):
            with self.assertRaises(SystemExit) as error:
                self.direct("handoff", run=str(self.w.run_dir), no_notes=True, why="manual")
        self.assertEqual(error.exception.code, 3)
        self.assertEqual(self.hd.control(self.w.run_dir)["state"], "running")
        self.assertFalse((self.w.run_dir / "handoff").exists())

    def test_rejected_writers_do_not_restore_a_missing_topic_state_copy(self):
        self.w.run_dir = self.topic_runs()[0]
        self.hd.write_json(self.w.run_dir / "state.json", {"tasks": {}})
        addition = self.w.root / "ask.json"
        addition.write_text('{"choice": {"kind": "question", "title": "Choose"}}')
        for args in (("handoff", "--no-notes"), ("recover", "--fresh"),
                     ("ask", "--add", addition)):
            with self.subTest(command=args[0]):
                before, terminals = self.files(), self.w.hc_state()
                self.command(args[0], "--run", self.w.run_dir, *args[1:], code=3)
                self.assertEqual(self.files(), before)
                self.assertEqual(self.w.hc_state(), terminals)


class CallContainment(RunFixture):
    def run_args(self, call):
        prompt = self.w.root / "prompt.md"
        prompt.write_text("Do the task.")
        return ("run", "--run", str(self.w.run_dir), "--call", call, "--mode", "read", "--agent", "codex",
                "--dir", str(self.w.repo), "--prompt", str(prompt), "--schema", str(self.w.schema))

    def test_invalid_call_names_are_rejected_before_terminal_or_file_changes(self):
        self.w.dispatch(mode="read")
        foreign = self.w.run_dir.parent / "dev-foreign"
        (foreign / "agents").mkdir(parents=True)
        for call in ("", ".", "..", "../a", "../../dev-foreign/agents/a",
                     str(foreign / "agents" / "a"), "part/name", "part\\name"):
            for command in ("run", "cleanup", "diagnose", "recover", "collect", "freeze", "handover", "send"):
                with self.subTest(call=call, command=command):
                    before, terminals = self.files(self.w.run_dir.parent), self.w.hc_state()
                    args = (self.run_args(call) if command == "run" else
                            (command, "--run", str(self.w.run_dir), "--call", call))
                    if command == "send":
                        args += ("--prompt", str(self.w.root / "prompt.md"))
                    if command in ("freeze", "handover"):
                        args += ("--ask", "0")
                    result = self.w.hd(*args)
                    self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
                    self.assertIn("INVALID_CALL", result.stdout)
                    self.assertEqual(self.files(self.w.run_dir.parent), before)
                    self.assertEqual(self.w.hc_state(), terminals)

    def test_call_directory_and_metadata_links_cannot_target_another_run(self):
        meta = self.w.dispatch(mode="read")
        foreign = self.w.run_dir.parent / "dev-foreign"
        directory = foreign / "agents" / "a"
        directory.mkdir(parents=True)
        foreign_meta = dict(meta, agent_dir=str(directory))
        self.hd.write_json(directory / "meta.json", foreign_meta)
        for link_meta in (False, True):
            local = self.w.run_dir / "agents" / ("file-link" if link_meta else "directory-link")
            if link_meta:
                local.mkdir()
                (local / "meta.json").symlink_to(directory / "meta.json")
            else:
                local.symlink_to(directory, target_is_directory=True)
            for command in ("run", "cleanup", "diagnose", "freeze", "send", "recover", "collect", "handover"):
                with self.subTest(link_meta=link_meta, command=command):
                    before, terminals = self.files(self.w.run_dir.parent), self.w.hc_state()
                    args = (self.run_args(local.name) if command == "run" else
                            (command, "--run", str(self.w.run_dir), "--call", local.name))
                    if command == "send":
                        args += ("--prompt", str(self.w.root / "prompt.md"))
                    if command in ("freeze", "handover"):
                        args += ("--ask", "0")
                    result = self.w.hd(*args)
                    self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
                    self.assertIn("INVALID_CALL", result.stdout)
                    self.assertEqual(self.files(self.w.run_dir.parent), before)
                    self.assertEqual(self.w.hc_state(), terminals)

    def test_metadata_must_identify_its_requested_call_and_directory(self):
        original = self.w.dispatch(mode="read")
        foreign = self.w.root / "foreign"
        foreign.mkdir()
        (foreign / "report-r1.json").write_text("untouched")
        for change in ({"call": "another"}, {"agent_dir": str(foreign)}):
            for command in ("run", "cleanup", "diagnose", "send", "recover", "collect", "handover"):
                with self.subTest(change=change, command=command):
                    self.hd.write_json(Path(original["agent_dir"]) / "meta.json", dict(original, **change))
                    before, terminals = self.files(self.w.run_dir.parent), self.w.hc_state()
                    args = (self.run_args("a") if command == "run" else
                            (command, "--run", str(self.w.run_dir), "--call", "a"))
                    if command == "send":
                        args += ("--prompt", str(self.w.root / "prompt.md"))
                    if command == "handover":
                        args += ("--ask", "0")
                    result = self.w.hd(*args)
                    self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
                    self.assertIn("INVALID_CALL", result.stdout)
                    self.assertEqual(self.files(self.w.run_dir.parent), before)
                    self.assertEqual(self.w.hc_state(), terminals)
                    self.assertEqual((foreign / "report-r1.json").read_text(), "untouched")

    def test_agents_root_link_cannot_create_calls_in_another_run(self):
        foreign = self.w.root / "foreign-agents"
        foreign.mkdir()
        (self.w.run_dir / "agents").symlink_to(foreign, target_is_directory=True)
        before, terminals = self.files(), self.w.hc_state()
        result = self.w.hd(*self.run_args("new"))
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("INVALID_CALL", result.stdout)
        self.assertEqual(list(foreign.iterdir()), [])
        self.assertEqual(self.files(), before)
        self.assertEqual(self.w.hc_state(), terminals)

    def test_save_rejects_foreign_metadata_and_normal_call_names_still_work(self):
        self.w.run_dir = self.w.run_dir.with_name("test-call-names")
        self.w.run_dir.mkdir()
        for call in ("task-1", "item.v2", "name with space", "owner's-task"):
            meta = self.w.dispatch(call=call, mode="read")
            self.assertEqual(self.hd.load(self.w.run_dir, call), meta)
        meta = self.w.meta("task-1")
        before = self.files()
        with contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(SystemExit):
                self.hd.save(self.w.run_dir, dict(meta, agent_dir=str(self.w.root)))
        self.assertEqual(self.files(), before)

    def test_delete_refuses_metadata_for_another_call_before_closing_terminals(self):
        meta = self.w.dispatch(mode="read")
        (self.w.run_dir / "archived").write_text("1\n")
        self.hd.write_json(Path(meta["agent_dir"]) / "meta.json", dict(meta, call="other"))
        before, terminals = self.files(), self.w.hc_state()
        result = self.w.clean("--run", str(self.w.run_dir), HC_TERMINAL_ID="")
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("INVALID_CALL", result.stdout)
        self.assertEqual(self.files(), before)
        self.assertEqual(self.w.hc_state(), terminals)

    def test_resume_keeps_invalid_metadata_held_without_operating_its_terminal(self):
        meta = self.w.dispatch(mode="read")
        self.command("pause", "--run", self.w.run_dir)
        self.hd.write_json(Path(meta["agent_dir"]) / "meta.json", dict(meta, call="other"))
        before, terminals = self.files(), self.w.hc_state()
        result = self.w.hd("resume", "--run", str(self.w.run_dir))
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("INVALID_CALL", result.stdout)
        self.assertEqual(self.files(), before)
        self.assertEqual(self.w.hc_state(), terminals)


class TopicRunControl(RunFixture):
    def test_topic_stop_interrupts_and_notifies_the_run_owner_before_the_first_call(self):
        run = self.topic_runs()[0]
        self.w.set_terminals({"main": {"address": "t2", "status": "working"}})
        output = self.topic_command("stop")
        calls = self.w.hc_state()["calls"]
        actions = [args[0] for args in calls if args[0] in ("interrupt", "send") and args[1] == "t2"]
        self.assertEqual(actions, ["interrupt", "send"])
        self.assertIn(self.hd.STOP_NOTE.format(run=run.name, report=run / "stop.md"),
                      self.w.hc_state()["terminals"]["main"]["sent"])
        self.assertIn("NOTIFIED=yes", output)
        self.assertEqual(self.hd.control(run)["state"], "stopped")

    def test_topic_stop_finishes_and_reports_a_missing_owner_before_the_first_call(self):
        run = self.topic_runs()[0]
        output = self.topic_command("stop")
        self.assertEqual(self.hd.control(run)["state"], "stopped")
        self.assertIn("主终端 t2 已不存在", output)
        self.assertIn("NOTIFIED=no", output)
        self.assertFalse(any(args[0] in ("interrupt", "send") for args in self.w.hc_state()["calls"]))

    def test_topic_controller_can_pause_resume_and_stop_runs_with_distinct_controllers(self):
        runs = self.topic_runs()
        self.hd.set_control(runs[1], state="paused", held=[])
        state = self.hd.read_json(runs[2] / "state.json", {})
        state["finished"] = 1
        self.hd.write_json(runs[2] / "state.json", state)
        self.topic_command("pause")
        self.assertEqual([self.hd.control(run)["state"] for run in runs], ["paused", "paused", "running"])
        self.assertEqual(self.hd.load_topic(self.w.repo, "shared")["paused_runs"], [runs[0].name])
        self.topic_command("resume")
        self.assertEqual([self.hd.control(run)["state"] for run in runs], ["running", "paused", "running"])
        self.topic_command("stop")
        self.assertEqual([self.hd.control(run)["state"] for run in runs], ["stopped", "stopped", "running"])
        self.assertEqual([self.hd.control(run)["owner"] for run in runs], ["t2", "t3", "t4"])
        self.assertIsNotNone(self.hd.read_json(runs[2] / "state.json", {})["finished"])

    def test_direct_run_controls_still_refuse_the_topic_controller(self):
        run = self.topic_runs()[0]
        for command in ("pause", "resume", "stop"):
            with self.subTest(command=command):
                before = self.files(run)
                result = self.w.hd(command, "--run", str(run), *(["--wait", "0"] if command == "stop" else []))
                self.assertEqual((result.returncode, self.w.kv(result).get("RUN_CONTROL")), (3, "adopted"))
                self.assertEqual(self.files(run), before)

    def test_task_controller_can_finish_an_authorized_batch_after_its_own_run_stops(self):
        runs = self.topic_runs()
        with mock.patch.dict(os.environ, HC_TERMINAL_ID="t2"):
            self.topic_command("stop")
        self.assertEqual([self.hd.control(run)["state"] for run in runs], ["stopped"] * 3)

    def test_topic_controls_interrupt_resume_and_close_helpers_of_other_controllers(self):
        runs, metas = self.topic_runs()[:2], []
        for index, run in enumerate(runs):
            self.w.run_dir = run
            self.hd.set_control(run, state="running", owner="t1")
            meta = self.w.dispatch(mode="read")
            self.w.patch(meta["name"], on_send={"status": "working"})
            self.hd.set_control(run, state="running", owner=f"t{index + 2}")
            metas.append(meta)
        self.topic_command("pause")
        self.assertEqual([self.w.hc_state()["terminals"][m["name"]]["status"] for m in metas], ["idle"] * 2)
        self.topic_command("resume")
        self.assertEqual([self.w.hc_state()["terminals"][m["name"]]["status"] for m in metas], ["working"] * 2)
        for meta in metas:
            self.w.patch(meta["name"], status="idle", on_send={
                "status": "done", "turn": 1, "write": [meta["report"], '{"status": "partial"}'],
            })
        self.topic_command("stop")
        self.assertEqual([self.hd.control(run)["state"] for run in runs], ["stopped"] * 2)
        self.assertTrue(all(meta["name"] not in self.w.hc_state()["terminals"] for meta in metas))

    def test_unrelated_terminal_cannot_change_topic_control_state_or_requests(self):
        self.topic_runs()
        for command in ("pause", "resume", "stop"):
            with self.subTest(command=command), mock.patch.dict(os.environ, HC_TERMINAL_ID="t9"):
                before, terminals = self.files(self.w.run_dir.parent), self.w.hc_state()
                with self.assertRaises(SystemExit) as error:
                    self.topic_command(command)
                self.assertEqual(error.exception.code, 3)
                self.assertEqual(self.files(self.w.run_dir.parent), before)
                self.assertEqual(self.w.hc_state(), terminals)

    def test_topic_pause_retry_completes_an_interrupted_run_pause(self):
        run = self.topic_runs()[0]
        self.w.run_dir = run
        self.hd.set_control(run, state="running", owner="t1")
        meta = self.w.dispatch(mode="read")
        self.hd.set_control(run, state="running", owner="t2")
        original = self.hd.interrupt

        def interrupted(meta):
            original(meta)
            raise OSError("interrupt reply lost")

        with mock.patch.object(self.hd, "interrupt", side_effect=interrupted):
            with self.assertRaisesRegex(OSError, "reply lost"):
                self.topic_command("pause")
        self.topic_command("pause")
        self.topic_command("resume")
        self.assertEqual(self.hd.control(run)["state"], "running")
        self.assertEqual(self.w.hc_state()["terminals"][meta["name"]]["sent"][-1],
                         self.hd.RESUME_MSG.format(task=Path(meta["agent_dir"]) / "task-1.md"))

    def test_topic_resume_keeps_failed_runs_available_for_retry(self):
        run = self.topic_runs()[0]
        self.w.run_dir = run
        self.hd.set_control(run, state="running", owner="t1")
        meta = self.w.dispatch(mode="read")
        self.hd.set_control(run, state="running", owner="t2")
        self.topic_command("pause")
        self.w.patch(meta["name"], refuse=True)
        self.topic_command("resume")
        self.assertEqual(self.hd.load_topic(self.w.repo, "shared")["paused_runs"], [run.name])
        self.assertEqual(self.hd.control(run)["held"], ["a"])
        self.w.patch(meta["name"], refuse=False, on_send={"status": "working"})
        self.topic_command("resume")
        self.assertEqual(self.hd.load_topic(self.w.repo, "shared")["paused_runs"], [])
        self.assertEqual(self.w.hc_state()["terminals"][meta["name"]]["status"], "working")


class RecoverableControls(RunFixture):
    def test_resume_keeps_failed_calls_paused_and_retries_only_unsent_helpers(self):
        metas = [self.w.dispatch(call, mode="read") for call in ("a", "b")]
        self.command("pause", "--run", self.w.run_dir)
        self.w.patch(metas[1]["name"], refuse=True)
        self.command("resume", "--run", self.w.run_dir)
        control = self.hd.control(self.w.run_dir)
        self.assertEqual((control["state"], control["held"]), ("paused", ["b"]))
        self.assertIsNone(self.w.meta("b")["acked"])
        sent = len(self.w.hc_state()["terminals"][metas[0]["name"]]["sent"])
        self.assertEqual(self.command("wait", "--run", self.w.run_dir, "--timeout", "0")["RUN_CONTROL"], "paused")
        self.w.patch(metas[1]["name"], refuse=False, on_send={"status": "working"})
        self.command("resume", "--run", self.w.run_dir)
        terminals = self.w.hc_state()["terminals"]
        self.assertEqual(len(terminals[metas[0]["name"]]["sent"]), sent)
        self.assertEqual(terminals[metas[1]["name"]]["status"], "working")
        self.assertEqual(self.hd.control(self.w.run_dir)["state"], "running")

    def test_pause_persists_each_interrupt_and_can_finish_after_a_failure(self):
        metas = [self.w.dispatch(call, mode="read") for call in ("a", "b")]
        for meta in metas:
            self.w.patch(meta["name"], on_send={"status": "working"})
        original = self.hd.interrupt

        def fail_second(meta):
            if meta["call"] == "b":
                raise OSError("second interrupt failed")
            return original(meta)

        with mock.patch.object(self.hd, "interrupt", side_effect=fail_second):
            with self.assertRaisesRegex(OSError, "second interrupt"):
                self.direct("pause", run=str(self.w.run_dir))
        self.assertIn("a", self.hd.control(self.w.run_dir)["held"])
        self.command("pause", "--run", self.w.run_dir)
        control = self.hd.control(self.w.run_dir)
        self.assertEqual(set(control["held"]), {"a", "b"})
        self.assertEqual([self.w.hc_state()["terminals"][m["name"]]["status"] for m in metas], ["idle", "idle"])
        self.command("pause", "--run", self.w.run_dir)
        self.assertEqual(len([e for e in self.w.events("a") if e["ev"] == "pause"]), 1)
        self.command("resume", "--run", self.w.run_dir)
        self.assertEqual([self.w.hc_state()["terminals"][m["name"]]["status"] for m in metas], ["working", "working"])

    def test_interrupted_resume_keeps_per_helper_progress_without_duplicate_messages(self):
        metas = [self.w.dispatch(call, mode="read") for call in ("a", "b")]
        for meta in metas:
            self.w.patch(meta["name"], on_send={"status": "working"})
        self.command("pause", "--run", self.w.run_dir)
        original = self.hd.hc_json

        def fail_second(*args):
            if args[:2] == ("send", metas[1]["name"]):
                raise OSError("second send failed")
            return original(*args)

        with mock.patch.object(self.hd, "hc_json", side_effect=fail_second):
            with self.assertRaisesRegex(OSError, "second send"):
                self.direct("resume", run=str(self.w.run_dir))
        self.assertEqual(self.hd.control(self.w.run_dir)["held"], ["b"])
        sent = len(self.w.hc_state()["terminals"][metas[0]["name"]]["sent"])
        self.command("resume", "--run", self.w.run_dir)
        terminals = self.w.hc_state()["terminals"]
        self.assertEqual(len(terminals[metas[0]["name"]]["sent"]), sent)
        self.assertEqual(terminals[metas[1]["name"]]["status"], "working")

    def test_pause_records_intent_before_an_interrupt_response_is_lost(self):
        meta = self.w.dispatch(mode="read")
        original = self.hd.interrupt

        def reply_lost(meta):
            original(meta)
            raise OSError("interrupt reply lost")

        with mock.patch.object(self.hd, "interrupt", side_effect=reply_lost):
            with self.assertRaisesRegex(OSError, "reply lost"):
                self.direct("pause", run=str(self.w.run_dir))
        self.assertEqual(self.hd.control(self.w.run_dir)["held"], ["a"])
        self.command("resume", "--run", self.w.run_dir)
        self.assertEqual(self.w.hc_state()["terminals"][meta["name"]]["sent"][-1],
                         self.hd.RESUME_MSG.format(task=Path(meta["agent_dir"]) / "task-1.md"))

    def test_cleanup_keeps_a_live_terminal_trackable_when_closing_fails(self):
        meta = self.w.dispatch(mode="read")
        original = self.hd.hc

        def close_failure(*args, **kwargs):
            if args[0] in ("kill", "rm"):
                return subprocess.CompletedProcess(args, 3, stdout="", stderr="connection failed")
            return original(*args, **kwargs)

        with mock.patch.object(self.hd, "hc", side_effect=close_failure):
            output = self.direct("cleanup", run=str(self.w.run_dir), call="a", exit_code=3)
        self.assertTrue(self.w.meta()["open"])
        self.assertNotIn("REMOVED=", output)
        self.assertIn("CLEANUP_FAILED=a", output)
        self.assertFalse(any(e["ev"] == "cleanup" for e in self.w.events()))
        self.command("cleanup", "--run", self.w.run_dir, "--call", "a")
        self.assertFalse(self.w.meta()["open"])
        self.assertNotIn(meta["name"], self.w.hc_state()["terminals"])
        self.assertEqual(self.command("cleanup", "--run", self.w.run_dir, "--call", "a")["REMOVED"], "a")

    def test_cleanup_does_not_treat_an_unknown_connection_as_a_closed_terminal(self):
        self.w.dispatch(mode="read")

        def disconnected(*args, **kwargs):
            return subprocess.CompletedProcess(args, 3, stdout="", stderr="connection failed")

        with mock.patch.object(self.hd, "hc", side_effect=disconnected):
            output = self.direct("cleanup", run=str(self.w.run_dir), call="a", exit_code=3)
        self.assertTrue(self.w.meta()["open"])
        self.assertNotIn("REMOVED=", output)
        self.assertIn("CLEANUP_FAILED=a", output)

    def test_cleanup_accepts_structured_stderr_not_found_for_open_and_closed_calls(self):
        meta = self.w.dispatch(mode="read")
        missing = json.dumps({"error": {"hint": "see hc ls --all", "kind": "not_found",
                                        "message": f"no terminal {meta['address']}"}})
        for initially_open in (True, False):
            with self.subTest(open=initially_open):
                self.hd.save(self.w.run_dir, dict(meta, open=initially_open,
                                                lost={"round": meta["round"], "at": 1}))
                self.assertEqual(self.w.meta()["open"], initially_open)
                before = self.w.events()
                with mock.patch.object(self.hd, "hc", return_value=subprocess.CompletedProcess(
                        ["hc"], 3, stdout="", stderr=missing)) as fake_hc:
                    output = self.direct("cleanup", run=str(self.w.run_dir), call="a")
                self.assertEqual(fake_hc.call_args_list, [
                    mock.call("kill", meta["address"]),
                    mock.call("rm", meta["address"]),
                    mock.call("get", meta["address"], "--json"),
                ])
                self.assertFalse(self.w.meta()["open"])
                self.assertNotIn("lost", self.w.meta())
                self.assertIn("REMOVED=a", output)
                self.assertNotIn("CLEANUP_FAILED=", output)
                self.assertEqual(self.w.events()[:-1], before)
                self.assertEqual(self.w.events()[-1]["ev"], "cleanup")

    def test_cleanup_preserves_tracking_for_unconfirmed_close_results(self):
        meta = self.w.dispatch(mode="read")
        results = (
            (3, "", "terminal not found"),
            (3, "", '{"error":{"kind":"connection_failed","message":"terminal not found"}}'),
            (3, "", '{"error":{"kind":"not_found"'),
            (3, "", '["not_found"]'),
            (3, "", '{"error":{"message":"no terminal"}}'),
            (3, "", '{"state":"finished"}'),
            (3, '{"error":"not found"}', ""),
            (0, "invalid JSON: not found", ""),
            (0, "", ""),
        )
        for initially_open in (True, False):
            for code, stdout, stderr in results:
                with self.subTest(open=initially_open, code=code, stdout=stdout, stderr=stderr):
                    self.hd.save(self.w.run_dir, dict(meta, open=initially_open,
                                                    lost={"round": meta["round"], "at": 1}))
                    before, events = self.w.meta(), self.w.events()

                    def unconfirmed(*args, **kwargs):
                        if args[0] == "get":
                            return subprocess.CompletedProcess(args, code, stdout=stdout, stderr=stderr)
                        return subprocess.CompletedProcess(args, 3, stdout="", stderr="connection failed")

                    with mock.patch.object(self.hd, "hc", side_effect=unconfirmed):
                        output = self.direct("cleanup", run=str(self.w.run_dir), call="a", exit_code=3)
                    self.assertEqual(self.w.meta(), before)
                    self.assertEqual(self.w.events(), events)
                    self.assertNotIn("REMOVED=", output)
                    self.assertIn("CLEANUP_FAILED=a", output)

    def test_cleanup_accepts_legacy_stdout_not_found_after_close_failures(self):
        self.w.dispatch(mode="read")

        def missing(*args, **kwargs):
            if args[0] == "get":
                return subprocess.CompletedProcess(args, 0, stdout='{"error":"not found"}', stderr="")
            return subprocess.CompletedProcess(args, 3, stdout="", stderr="already closed")

        with mock.patch.object(self.hd, "hc", side_effect=missing):
            output = self.direct("cleanup", run=str(self.w.run_dir), call="a")
        self.assertFalse(self.w.meta()["open"])
        self.assertIn("REMOVED=a", output)
        self.assertNotIn("CLEANUP_FAILED=", output)

    def test_cleanup_accepts_a_trustworthy_observation_that_the_terminal_closed(self):
        meta = self.w.dispatch(mode="read")
        self.w.patch(meta["name"], state="finished")
        original = self.hd.hc

        def close_failure(*args, **kwargs):
            if args[0] in ("kill", "rm"):
                return subprocess.CompletedProcess(args, 3, stdout="", stderr="already closed")
            return original(*args, **kwargs)

        with mock.patch.object(self.hd, "hc", side_effect=close_failure):
            output = self.direct("cleanup", run=str(self.w.run_dir), call="a")
        self.assertFalse(self.w.meta()["open"])
        self.assertIn("REMOVED=a", output)

    def test_runs_uses_authoritative_binding_when_state_has_no_topic_copy(self):
        run = self.topic_runs()[0]
        self.hd.write_json(run / "state.json", {"tasks": {}})
        before = (run / "state.json").read_bytes()
        result = self.w.hd("runs", "--repo", str(self.w.repo), "--json")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        rows = {row["name"]: row for row in json.loads(result.stdout)}
        self.assertIn(run.name, rows)
        self.assertIn("task open", rows[run.name]["why"])
        self.assertEqual((run / "state.json").read_bytes(), before)
        data = self.hd.load_topic(self.w.repo, "shared")
        data["tasks"]["k0"]["finished_at"] = 1
        self.hd.save_topic(self.w.repo, "shared", data)
        result = self.w.hd("runs", "--repo", str(self.w.repo), "--json")
        self.assertNotIn(run.name, [row["name"] for row in json.loads(result.stdout)])

    def test_overlapping_handovers_start_only_one_helper_from_a_frozen_package(self):
        meta = self.w.dispatch(mode="read")
        self.w.patch(meta["name"], status="idle")
        original = self.hd.freeze

        def competing_handover(*args):
            package = original(*args)
            self.command("handover", "--run", self.w.run_dir, "--call", "a", "--to", "codex", "--ask", "0")
            return package

        with mock.patch.object(self.hd, "freeze", side_effect=competing_handover), \
                mock.patch.object(self.hd, "helper_digest", return_value={}):
            try:
                self.direct("handover", run=str(self.w.run_dir), call="a", to="codex",
                            effort=None, ask=0, why="manual", note=None, notify=False)
            except SystemExit as error:
                self.assertEqual(error.code, 3)
        latest = self.w.meta()
        live = {name for name, term in self.w.hc_state()["terminals"].items()
                if name != "parent" and term.get("state", "live") == "live"}
        self.assertEqual(live, {latest["name"]})
        self.assertEqual(latest["round"], 2)
        self.assertEqual(len(latest["handovers"]), 1)
        self.assertFalse((Path(meta["agent_dir"]) / "task-3.md").exists())

    def test_slow_freeze_cannot_overwrite_a_completed_handover(self):
        meta = self.w.dispatch(mode="read")
        self.w.patch(meta["name"], status="idle")
        completed = []

        def complete_other_handover(_meta):
            self.command("handover", "--run", self.w.run_dir, "--call", "a", "--ask", "0")
            latest = self.w.meta()
            # Real terminal addresses are unique; the fake otherwise reuses the removed address.
            latest["address"] = "t299"
            self.w.patch(latest["name"], address=latest["address"])
            self.hd.save(self.w.run_dir, latest)
            completed.append(latest)
            return {}

        with mock.patch.object(self.hd, "helper_digest", side_effect=complete_other_handover):
            try:
                self.direct("handover", run=str(self.w.run_dir), call="a", to="codex",
                            effort=None, ask=0, why="manual", note=None, notify=False)
            except SystemExit as error:
                self.assertEqual(error.code, 3)
        latest = self.w.meta()
        live = {name for name, term in self.w.hc_state()["terminals"].items()
                if name != "parent" and term.get("state", "live") == "live"}
        self.assertEqual(live, {latest["name"]})
        self.assertEqual(latest, completed[0])

    def test_handover_can_retry_when_the_previous_launch_failed(self):
        meta = self.w.dispatch(mode="read")
        self.w.patch(meta["name"], status="idle")
        with mock.patch.object(self.hd, "launch", side_effect=OSError("launch unavailable")), \
                mock.patch.object(self.hd, "helper_digest", return_value={}):
            with self.assertRaisesRegex(OSError, "launch unavailable"):
                self.direct("handover", run=str(self.w.run_dir), call="a", to="codex",
                            effort=None, ask=0, why="manual", note=None, notify=False)
        self.assertEqual(self.w.meta()["round"], 1)
        self.command("handover", "--run", self.w.run_dir, "--call", "a", "--ask", "0")
        self.assertEqual(self.w.meta()["round"], 2)
        self.assertTrue(self.w.meta()["open"])


class ShellCommandTemplates(RunFixture):
    def test_handoff_commands_quote_script_run_and_package_paths(self):
        handoff = module("hd_handoff")
        root = self.w.root / "repo owner's files"
        run = root / ".cc-dispatch" / "dev-work"
        run.mkdir(parents=True)
        package = run / "handoff" / "owner's package"
        script = str(self.w.root / "installed scripts" / "owner's hd_dispatch.py")
        handoff.dispatcher_package(run, package, "recover", {"terminal": "t1"}, [], None,
                                   script, {"state": "paused"})
        text = (package / "handoff.md").read_text()
        commands = [shlex.split(command) for command in re.findall(r"`(python3 [^`]+)`", text)]
        self.assertIn(["python3", script, "adopt", "--run", str(run), "--from", str(package)], commands)
        self.assertIn(["python3", script, "resume", "--run", str(run)], commands)

    def test_refinement_command_quotes_the_installed_script_path(self):
        script = self.w.root / "owner's scripts" / "hd_dispatch.py"
        with mock.patch.object(self.hd, "__file__", str(script)):
            message = self.hd.topic_message(self.w.repo, {"id": "shared", "title": "Work"},
                                            {"type": "refine", "id": "req-1"}, item_ids=["b1"])
        command = message.split("\u7528 python3 ", 1)[1].split(" \u4e00\u6b21\u63d0\u4ea4", 1)[0]
        self.assertEqual(shlex.split("python3 " + command), [
            "python3", str(script), "topic", "refined", "--topic", "shared",
            "--ack", "req-1", "--drafts", "<json>",
        ])


if __name__ == "__main__":
    unittest.main()
