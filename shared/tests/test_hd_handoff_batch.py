"""Consent batches use isolated repositories, disk records and fake hc terminals."""
import contextlib
import io
import os
from pathlib import Path
import shlex
import shutil
import sys
import unittest
from unittest import mock

from test_hd_dispatch import Env, HD, module


class HandoffBatch(unittest.TestCase):
    def setUp(self):
        self.w = Env()
        self.addCleanup(shutil.rmtree, self.w.root)
        self.w.set_terminals({
            "next": {"address": "t2", "status": "working", "app": "codex", "argv": ["codex"]},
            "other": {"address": "t3", "status": "working", "app": "codex", "argv": ["codex"]},
        })
        env = mock.patch.dict(os.environ, self.w.env())
        env.start()
        self.addCleanup(env.stop)
        self.hd = module()
        nudge = mock.patch.object(self.hd, "nudge", side_effect=self.assert_unlocked)
        self.nudge = nudge.start()
        self.addCleanup(nudge.stop)
        self.notes = self.w.root / "total.md"
        self.notes.write_text("用户要完成交接；已核实进度，下一步验收。")

    def assert_unlocked(self, repo):
        self.assertEqual(repo, self.w.repo)
        self.assertFalse(any(lock["depth"] for lock in self.hd._TOPIC_LOCKS.values()))

    def invoke(self, *args, code=0, terminal="t1"):
        output = io.StringIO()
        with mock.patch.dict(os.environ, HC_TERMINAL_ID=terminal), mock.patch.object(
                sys, "argv", [str(HD), *map(str, args)]), contextlib.redirect_stdout(output):
            try:
                self.hd.main()
                actual = 0
            except SystemExit as error:
                actual = error.code
        self.assertEqual(actual, code, output.getvalue())
        return output.getvalue()

    def values(self, output, key):
        return [line.split("=", 1)[1] for line in output.splitlines() if line.startswith(key + "=")]

    def value(self, output, key):
        return self.values(output, key)[-1]

    def topic(self, name, owner="t1", **fields):
        data = self.hd.new_topic_data(name, name, {
            "terminal": owner, "agent": "claude" if owner == "t1" else "codex",
            "session": "old-session", "space": "s1", "cwd": str(self.w.repo),
        } if owner else {})
        data.update(fields)
        self.hd.save_topic(self.w.repo, name, data)
        (self.hd.topic_dir(self.w.repo, name) / "summary.md").write_text("Topic 进度\n")
        return data

    def data(self, topic):
        return self.hd.load_topic(self.w.repo, topic)

    def make_run(self, name, topic=None, controller="t1", state="running", **fields):
        run = self.w.repo / ".cc-dispatch" / name
        run.mkdir(exist_ok=True)
        st = {"tasks": {"T1": {"status": "implementing"}}, **fields}
        if topic:
            data = self.data(topic)
            tid = self.hd.add_topic_task(data, name, "dev")
            data["tasks"][tid].update(run=name, agent="claude", session="old-session")
            self.hd.save_topic(self.w.repo, topic, data)
            st.update(topic=topic, task=tid)
        self.hd.write_json(run / "state.json", st)
        self.hd.set_control(run, state=state, owner=controller, held=["a"] if state == "paused" else [])
        return run

    def mixed(self):
        self.topic("A")
        self.topic("B", owner="t3")
        return [self.make_run("dev-a1", "A"), self.make_run("dev-a2", "A", state="paused"), self.make_run("dev-b1", "B")]

    def handoff(self, **kwargs):
        output = self.invoke("handoff", "--all", "--repo", self.w.repo, "--notes", self.notes, **kwargs)
        batch = Path(self.value(output, "BATCH"))
        return batch, self.hd.read_batch(batch), output

    def take(self, batch, **kwargs):
        return self.invoke("takeover", "--batch", batch, terminal="t2", **kwargs)

    def files(self):
        root = self.w.repo / ".cc-dispatch"
        return {str(path.relative_to(root)): path.read_bytes() for path in root.rglob("*") if path.is_file()}

    def stops(self):
        return self.hd.read_json(self.hd.old_stops_path(self.w.repo), [])

    def checked_hc(self, *args, **kwargs):
        if args[0] in ("kill", "send"):
            self.assert_unlocked(self.w.repo)
        return self.original_hc(*args, **kwargs)

    def test_batch_stops_old_main_without_removing_it_or_ending_new_helpers(self):
        meta = self.w.dispatch(mode="read")
        batch, _, _ = self.handoff()
        self.original_hc = self.hd.hc
        with mock.patch.object(self.hd, "hc", side_effect=self.checked_hc):
            output = self.take(batch)
        self.assertIn("OLD_MAIN=t1\tstopped\t", output)
        state = self.w.hc_state()
        self.assertEqual(state["terminals"]["parent"]["state"], "finished")
        self.assertEqual(state["terminals"][meta["name"]]["state"], "live")
        self.assertFalse(state["terminals"][meta["name"]]["die_with_parent"])
        self.assertIn("--outlive-parent", next(call for call in state["calls"] if call[0] == "run"))
        self.assertFalse(any(call[:2] == ["rm", "t1"] for call in state["calls"]))
        self.assertNotIn("sent", state["terminals"]["parent"])
        # Replaying a taken batch cannot stop a new program the user has started in the old terminal.
        self.w.patch("parent", state="live", argv=["codex", "resume", "other"])
        output = self.take(batch)
        self.assertNotIn("OLD_MAIN=", output)
        self.assertEqual(sum(call[:2] == ["kill", "t1"] for call in self.w.hc_state()["calls"]), 1)

    def deferred_stop(self, checker):
        meta = self.w.dispatch(mode="read")
        self.w.patch(meta["name"], die_with_parent=True)
        batch, _, _ = self.handoff()
        self.original_hc = self.hd.hc
        with mock.patch.object(self.hd, "hc", side_effect=self.checked_hc):
            output = self.take(batch)
        self.assertIn("OLD_MAIN=t1\twaiting\t", output)
        state = self.w.hc_state()
        self.assertEqual(state["terminals"]["parent"].get("state", "live"), "live")
        self.assertEqual(state["terminals"][meta["name"]]["state"], "live")
        record, = self.stops()
        self.assertEqual((record["terminal"], record["by"], record["batch"], record["argv"]),
                         ("t1", "t2", str(batch), ["claude"]))
        self.assertEqual(record["waiting"], [meta["address"]])
        self.assertEqual(len(state["terminals"]["parent"]["sent"]), 1)
        reminder = state["terminals"]["parent"]["sent"][0]
        for text in ("已由终端 t2 接手", "通知不要处理", "不要改代码、合并或清理", "结束当前回答后停下"):
            self.assertIn(text, reminder)
        self.take(batch)  # Still waiting, without repeating the reminder.
        self.assertEqual(len(self.w.hc_state()["terminals"]["parent"]["sent"]), 1)
        self.w.patch(meta["name"], state="finished")
        with mock.patch.object(self.hd, "hc", side_effect=self.checked_hc):
            output = (self.take(batch) if checker == "takeover" else
                      self.invoke(checker, "--run", self.w.run_dir,
                                  *(["--timeout", "0"] if checker == "wait" else []), terminal="t2"))
        self.assertIn("OLD_MAIN=t1\tstopped\t", output)
        self.assertEqual(self.w.hc_state()["terminals"]["parent"]["state"], "finished")
        self.assertEqual(self.stops(), [])
        self.assertFalse(any(call[:2] == ["rm", "t1"] for call in self.w.hc_state()["calls"]))

    def test_collect_finishes_a_deferred_stop_after_legacy_children_exit(self):
        self.deferred_stop("collect")

    def test_wait_finishes_a_deferred_stop_after_legacy_children_exit(self):
        self.deferred_stop("wait")

    def test_repeated_takeover_finishes_a_deferred_stop_after_legacy_children_exit(self):
        self.deferred_stop("takeover")

    def test_a_missing_legacy_child_also_allows_the_deferred_stop(self):
        meta = self.w.dispatch(mode="read")
        self.w.patch(meta["name"], die_with_parent=True)
        batch, _, _ = self.handoff()
        self.take(batch)
        state = self.w.hc_state()
        state["terminals"].pop(meta["name"])
        self.hd.write_json(self.w.state, state)
        self.invoke("collect", "--run", self.w.run_dir, terminal="t2")
        self.assertEqual(self.w.hc_state()["terminals"]["parent"]["state"], "finished")
        self.assertEqual(self.stops(), [])

    def test_deferred_stop_observes_recorded_children_even_if_ls_omits_them(self):
        meta = self.w.dispatch(mode="read")
        self.w.patch(meta["name"], die_with_parent=True)
        batch, _, _ = self.handoff()
        self.take(batch)
        original = self.hd.hc_json

        def missing_from_list(*args, **kwargs):
            observed = original(*args, **kwargs)
            if args == ("ls",):
                observed["terminals"] = [term for term in observed["terminals"]
                                         if term["address"] != meta["address"]]
            return observed

        with mock.patch.object(self.hd, "hc_json", side_effect=missing_from_list):
            self.invoke("collect", "--run", self.w.run_dir, terminal="t2")
        self.assertEqual(len(self.stops()), 1)
        self.assertEqual(self.w.hc_state()["terminals"][meta["name"]]["state"], "live")
        self.assertFalse(any(call[:2] == ["kill", "t1"] for call in self.w.hc_state()["calls"]))

    def test_reused_or_finished_old_terminal_discards_pending_stop_without_kill(self):
        meta = self.w.dispatch(mode="read")
        self.w.patch(meta["name"], die_with_parent=True)
        batch, _, _ = self.handoff()
        self.take(batch)
        record, = self.stops()
        for changes in ({"argv": ["codex"]}, {"argv": ["claude", "--resume", "another-session"]},
                        {"argv": ["zsh"]}, {"argv": ["claude"], "state": "finished"}):
            with self.subTest(changes=changes):
                self.hd.write_json(self.hd.old_stops_path(self.w.repo), [record])
                self.w.patch("parent", **changes)
                self.invoke("collect", "--run", self.w.run_dir, terminal="t2")
                self.assertEqual(self.stops(), [])
                self.assertFalse(any(call[:2] == ["kill", "t1"] for call in self.w.hc_state()["calls"]))
        self.assertEqual(len(self.w.hc_state()["terminals"]["parent"]["sent"]), 1)

    def test_only_the_taking_terminal_checks_a_pending_stop(self):
        meta = self.w.dispatch(mode="read")
        self.w.patch(meta["name"], die_with_parent=True)
        batch, _, _ = self.handoff()
        self.take(batch)
        self.w.patch(meta["name"], state="finished")
        self.invoke("collect", "--run", self.w.run_dir, terminal="t3")
        self.assertEqual(len(self.stops()), 1)
        self.assertFalse(any(call[:2] == ["kill", "t1"] for call in self.w.hc_state()["calls"]))

    def test_deferred_stop_rechecks_other_work_before_killing(self):
        meta = self.w.dispatch(mode="read")
        self.w.patch(meta["name"], die_with_parent=True)
        batch, _, _ = self.handoff()
        self.take(batch)
        self.w.patch(meta["name"], state="finished")
        other = self.make_run("dev-other", state="paused")
        self.invoke("collect", "--run", self.w.run_dir, terminal="t2")
        self.assertEqual(len(self.stops()), 1)
        self.assertFalse(any(call[:2] == ["kill", "t1"] for call in self.w.hc_state()["calls"]))
        self.hd.write_json(other / "state.json", {"finished": 1})
        self.invoke("collect", "--run", self.w.run_dir, terminal="t2")
        self.assertEqual(self.stops(), [])
        self.assertEqual(self.w.hc_state()["terminals"]["parent"]["state"], "finished")

    def test_single_run_adoption_keeps_old_main_with_another_unfinished_run(self):
        run = self.make_run("dev-moving")
        self.make_run("dev-other", state="stopped")
        package = self.value(self.invoke("handoff", "--run", run, "--no-notes"), "HANDOFF")
        output = self.invoke("adopt", "--run", run, "--from", package, terminal="t2")
        self.assertIn("OLD_MAIN=t1\tkept\t", output)
        self.assertIn("dev-other", self.value(output, "OLD_MAIN"))
        self.assertFalse(any(call[:2] == ["kill", "t1"] for call in self.w.hc_state()["calls"]))
        self.assertEqual(len(self.w.hc_state()["terminals"]["parent"]["sent"]), 1)
        self.assertEqual(self.stops(), [])

    def test_control_only_bound_run_still_keeps_its_old_controller(self):
        self.topic("Other", owner="t3")
        other = self.make_run("dev-control-only", "Other")
        (other / "state.json").unlink()
        self.make_run("dev-moving")
        batch, _, _ = self.handoff()
        output = self.take(batch)
        self.assertIn("OLD_MAIN=t1\tkept\t", output)
        self.assertIn("dev-control-only", self.value(output, "OLD_MAIN"))
        self.assertFalse(any(call[:2] == ["kill", "t1"] for call in self.w.hc_state()["calls"]))

    def test_single_run_takeover_keeps_old_main_with_another_topic(self):
        self.topic("Other")
        run = self.make_run("dev-moving")
        self.invoke("handoff", "--run", run, "--no-notes")
        output = self.invoke("takeover", "--run", run, terminal="t2")
        self.assertIn("OLD_MAIN=t1\tkept\t", output)
        self.assertIn("Topic Other", self.value(output, "OLD_MAIN"))
        self.assertFalse(any(call[:2] == ["kill", "t1"] for call in self.w.hc_state()["calls"]))
        self.assertEqual(len(self.w.hc_state()["terminals"]["parent"]["sent"]), 1)

    def test_live_helpers_outside_adopted_runs_keep_old_main_even_in_another_repo(self):
        self.topic("A")
        self.w.set_terminals({"external": {
            "address": "t9", "parent": "t1", "die_with_parent": False, "argv": ["codex"],
            "labels": {"cc.dir": str(self.w.root / "other-repo" / ".cc-dispatch" / "dev-else")},
        }})
        batch, _, _ = self.handoff()
        output = self.take(batch)
        self.assertIn("OLD_MAIN=t1\tkept\t", output)
        self.assertIn("t9", self.value(output, "OLD_MAIN"))
        self.assertFalse(any(call[:2] == ["kill", "t1"] for call in self.w.hc_state()["calls"]))
        self.assertEqual(len(self.w.hc_state()["terminals"]["parent"]["sent"]), 1)
        self.assertEqual(self.stops(), [])

    def ignored_old_main(self, **changes):
        self.topic("A")
        batch, _, _ = self.handoff()
        self.w.patch("parent", **changes)
        output = self.take(batch)
        self.assertNotIn("OLD_MAIN=", output)
        state = self.w.hc_state()
        self.assertFalse(any(call[0] in ("kill", "send") for call in state["calls"]))

    def test_shell_old_main_is_neither_stopped_nor_notified(self):
        self.ignored_old_main(argv=["-zsh"])  # Even with herdr's stale claude-code app.

    def test_finished_old_main_is_neither_stopped_nor_notified(self):
        self.ignored_old_main(state="finished")

    def test_self_takeover_is_neither_stopped_nor_notified(self):
        self.topic("A")
        batch, _, _ = self.handoff()
        output = self.invoke("takeover", "--batch", batch)
        self.assertNotIn("OLD_MAIN=", output)
        self.assertFalse(any(call[0] in ("kill", "send") for call in self.w.hc_state()["calls"]))

    def test_failed_kill_notifies_old_main_after_unlocking(self):
        self.topic("A")
        batch, _, _ = self.handoff()
        original = self.hd.hc

        def cannot_kill(*args, **kwargs):
            if args[:2] == ("kill", "t1"):
                self.assert_unlocked(self.w.repo)
                return type("Result", (), {"returncode": 1})()
            if args[0] == "send":
                self.assert_unlocked(self.w.repo)
            return original(*args, **kwargs)

        with mock.patch.object(self.hd, "hc", side_effect=cannot_kill):
            output = self.take(batch)
        self.assertIn("OLD_MAIN=t1\tnotified\t", output)
        self.assertEqual(len(self.w.hc_state()["terminals"]["parent"]["sent"]), 1)

    def test_topic_only_handoff_takes_over_a_live_owner_and_refuses_old_writers(self):
        self.topic("A")
        batch, record, output = self.handoff()
        self.assertEqual(record["runs"], [])
        self.assertEqual(record["topics"], ["A"])
        self.assertEqual((record["via"], record["why"], record["from"]["terminal"]), ("agent", "manual", "t1"))
        self.assertEqual(Path(record["notes"]).read_text(), self.notes.read_text())
        self.assertEqual(self.data("A")["release"], {
            "batch": str(batch), "by": "t1", "at": record["at"], "via": "agent", "notes": record["notes"],
        })
        self.assertIn("----- prompt for the next main agent -----", output)
        output = self.take(batch)
        self.assertIn("TOPIC_ADOPTED=A", output)
        self.assertIn("OLD_MAIN=t1\tstopped\t", output)
        self.assertEqual(self.values(output, "READ"), [str(batch / "notes.md"),
                                                      str(self.hd.topic_dir(self.w.repo, "A") / "summary.md")])
        self.assertEqual(self.data("A")["owner"]["terminal"], "t2")
        self.assertEqual(self.data("A")["owner_changes"][-1]["why"], "takeover")
        self.assertNotIn("release", self.data("A"))
        self.assertEqual(self.hd.read_batch(batch)["taken"]["by"], "t2")
        self.nudge.assert_called_once_with(self.w.repo)
        denied = self.invoke("topic", "task-add", "--repo", self.w.repo, "--topic", "A",
                             "--title", "Old writer", "--kind", "dev", code=3)
        self.assertIn("FAILURE=NOT_OWNER", denied)
        again = self.take(batch)
        self.assertIn("TAKEOVER=self", again)
        self.assertIn("READ=" + str(batch / "notes.md"), again)
        self.nudge.assert_called_once()
        self.assertIn("FAILURE=BATCH_CLOSED",
                      self.invoke("takeover", "--batch", batch, terminal="t3", code=3))

    def test_all_runs_across_topics_are_adopted_before_switching_the_released_owner(self):
        runs = self.mixed()
        (runs[0] / "handoff-notes.md").write_text("这个运行自己的说明")
        batch, record, _ = self.handoff()
        self.assertEqual({entry["run"] for entry in record["runs"]}, {run.name for run in runs})
        self.assertEqual(record["topics"], ["A"])
        self.assertNotIn("release", self.data("B"))
        for entry in record["runs"]:
            run = self.w.repo / ".cc-dispatch" / entry["run"]
            c = self.hd.control(run)
            self.assertEqual((c["state"], c["batch"]), ("handoff", str(batch)))
            package = module("hd_handoff").read(entry["package"])
            note = "这个运行自己的说明" if run == runs[0] else self.notes.read_text()
            self.assertEqual((Path(package["_dir"]) / "notes.md").read_text(), note)
        output = self.take(batch)
        adopted = [line.split("\t") for line in self.values(output, "RUN_ADOPTED")]
        self.assertEqual({line[0] for line in adopted}, {run.name for run in runs})
        self.assertEqual({line[2] for line in adopted}, {"handoff"})
        self.assertNotIn("OWNER_KEPT=", output)
        self.assertLess(output.rindex("RUN_ADOPTED="), output.index("TOPIC_ADOPTED="))
        self.assertEqual(self.data("A")["owner"]["terminal"], "t2")
        self.assertEqual(self.data("B")["owner"]["terminal"], "t3")
        self.assertEqual(self.hd.control(runs[1])["state"], "paused")
        self.nudge.assert_called_once()
        for run in runs:
            with self.subTest(run=run.name):
                self.assertEqual(self.hd.control(run)["owner"], "t2")
                denied = self.invoke("send", "--run", run, "--call", "a", "--prompt", self.notes, code=3)
                self.assertIn("RUN_CONTROL=adopted", denied)
                denied = self.invoke("run", "--run", run, "--call", "a", "--mode", "write", "--agent", "codex",
                                     "--dir", self.w.repo, "--prompt", self.notes, "--schema", self.w.schema, code=3)
                self.assertIn("RUN_CONTROL=adopted", denied)

    def test_cancel_restores_prev_without_activating_or_resuming_paused_work(self):
        runs = self.mixed()
        previous = {run: self.hd.control(run) for run in runs}
        batch, _, _ = self.handoff()
        st = self.hd.read_json(runs[1] / "state.json", {})
        st["finished"] = 12
        self.hd.write_json(runs[1] / "state.json", st)
        (runs[1] / "archived").touch()
        with mock.patch.object(self.hd, "activate_run", side_effect=AssertionError("must not activate")):
            output = self.invoke("handoff", "--cancel", "--batch", batch)
        self.assertIn("HANDOFF=cancelled", output)
        self.assertIn("RUNS=3", output)
        self.assertIn("TOPICS=1", output)
        for run in runs:
            self.assertEqual(self.hd.control(run), previous[run])
        self.assertEqual(self.hd.read_json(runs[1] / "state.json", {})["finished"], 12)
        self.assertTrue((runs[1] / "archived").exists())
        self.assertNotIn("release", self.data("A"))
        record = self.hd.read_batch(batch)
        self.assertEqual(record["state"], "cancelled")
        self.assertIsInstance(record["cancelled_at"], int)
        self.assertIn("FAILURE=BATCH_CLOSED", self.take(batch, code=3))
        self.nudge.assert_not_called()

    def test_cancel_preserves_an_already_adopted_run_and_checks_the_original_terminal(self):
        runs = self.mixed()
        batch, record, _ = self.handoff()
        before = self.files()
        self.assertIn("FAILURE=NOT_OWNER",
                      self.invoke("handoff", "--cancel", "--batch", batch, terminal="t2", code=3))
        self.assertEqual(self.files(), before)
        package = next(entry["package"] for entry in record["runs"] if entry["run"] == runs[0].name)
        self.invoke("adopt", "--run", runs[0], "--from", package, terminal="t2")
        adopted = (runs[0] / "control.json").read_bytes()
        output = self.invoke("handoff", "--cancel", "--batch", batch)
        self.assertIn("ADOPTED_ALREADY=" + runs[0].name, output)
        self.assertIn("RUNS=2", output)
        self.assertEqual((runs[0] / "control.json").read_bytes(), adopted)
        self.assertEqual(self.hd.control(runs[1])["state"], "paused")

    def test_resume_removes_only_its_run_from_the_batch(self):
        runs = self.mixed()
        batch, _, _ = self.handoff()
        self.invoke("resume", "--run", runs[1])
        self.assertEqual(self.hd.control(runs[1])["state"], "paused")
        self.assertNotIn("batch", self.hd.control(runs[1]))
        self.assertEqual({entry["run"] for entry in self.hd.read_batch(batch)["runs"]},
                         {runs[0].name, runs[2].name})
        output = self.take(batch)
        self.assertIn("OWNER_KEPT=A:k2", output)
        self.assertEqual(self.data("A")["owner"]["terminal"], "t1")

    def test_panel_topic_release_never_observes_the_old_agent_or_changes_run_control(self):
        self.topic("A")
        run = self.make_run("dev-one", "A")
        before = (run / "control.json").read_bytes()
        with mock.patch.object(self.hd, "hc_json", side_effect=AssertionError("release must not observe")):
            output = self.invoke("release", "--repo", self.w.repo, "--topic", "A", terminal="")
        batch = Path(self.value(output, "BATCH"))
        record = self.hd.read_batch(batch)
        self.assertEqual((record["via"], record["why"], record["notes"]), ("panel", "panel", None))
        self.assertEqual((run / "control.json").read_bytes(), before)
        self.assertFalse((batch / "notes.md").exists())
        original = self.hd.hc_json

        def unknown(*args, **kwargs):
            if args[:2] == ("get", "t1"):
                return None
            return original(*args, **kwargs)

        with mock.patch.object(self.hd, "hc_json", side_effect=unknown):
            output = self.take(batch)
        self.assertIn(f"RUN_ADOPTED={run.name}\tk1\tpanel", output)
        self.assertIn("TOPIC_ADOPTED=A", output)
        self.assertNotIn("OWNER_KEPT=", output)
        package = Path(self.hd.control(run)["adopted"]["package"])
        self.assertEqual(module("hd_handoff").read(package)["why"], "panel")
        self.assertEqual(self.data("A")["owner"]["terminal"], "t2")
        self.nudge.assert_called_once()

    def test_panel_run_release_keeps_existing_single_run_topic_owner_rules(self):
        self.topic("A")
        run = self.make_run("dev-one", "A")
        before = self.hd.control(run)
        output = self.invoke("release", "--run", run, terminal="")
        batch = Path(self.value(output, "BATCH"))
        record = self.hd.read_batch(batch)
        self.assertEqual(record["topics"], [])
        self.assertEqual(record["runs"][0]["task"], "k1")
        self.assertEqual(self.hd.control(run), before)
        self.assertNotIn("release", self.data("A"))
        self.assertIn(f"RUN_ADOPTED={run.name}\tk1\tpanel", self.take(batch))
        self.assertEqual(self.data("A")["owner"]["terminal"], "t2")
        self.assertEqual(self.data("A")["owner_changes"][-1]["why"], "task_takeover")
        self.nudge.assert_called_once()

    def test_panel_can_include_an_existing_handoff_package(self):
        self.topic("A")
        run = self.make_run("dev-one", "A")
        output = self.invoke("handoff", "--run", run, "--no-notes")
        package = self.value(output, "HANDOFF")
        before = (run / "control.json").read_bytes()
        output = self.invoke("release", "--run", run, "--as-user")
        batch = Path(self.value(output, "BATCH"))
        self.assertEqual(self.hd.read_batch(batch)["runs"][0]["package"], package)
        self.assertEqual((run / "control.json").read_bytes(), before)
        self.assertIn(f"RUN_ADOPTED={run.name}\tk1\thandoff", self.take(batch))
        self.assertEqual(self.hd.control(run)["adopted"]["package"], package)

    def test_panel_release_requires_user_identity_and_handles_an_unowned_topic(self):
        self.topic("A", owner=None)
        before = self.files()
        output = self.invoke("release", "--repo", self.w.repo, "--topic", "A", code=3)
        self.assertIn("FAILURE=NOT_OWNER", output)
        self.assertEqual(self.files(), before)
        output = self.invoke("release", "--repo", self.w.repo, "--topic", "A", "--as-user")
        batch = Path(self.value(output, "BATCH"))
        self.assertIsNone(self.hd.read_batch(batch)["from"]["terminal"])
        self.assertIsNone(self.data("A")["release"]["by"])
        self.take(batch)
        self.assertEqual(self.data("A")["owner"]["terminal"], "t2")

    def test_panel_release_reuses_equal_scope_and_cancels_a_replaced_batch(self):
        self.topic("A")
        run = self.make_run("dev-one", "A")
        output = self.invoke("release", "--repo", self.w.repo, "--topic", "A", terminal="")
        batch = Path(self.value(output, "BATCH"))
        before = self.hd.read_batch(batch)
        output = self.invoke("release", "--repo", self.w.repo, "--topic", "A", terminal="")
        self.assertEqual(self.value(output, "BATCH"), str(batch))
        self.assertEqual(self.hd.read_batch(batch), before)
        second = self.make_run("dev-two", "A")
        controls = {path: (path / "control.json").read_bytes() for path in (run, second)}
        output = self.invoke("release", "--repo", self.w.repo, "--topic", "A", terminal="")
        replacement = Path(self.value(output, "BATCH"))
        self.assertNotEqual(replacement, batch)
        self.assertEqual(self.hd.read_batch(batch)["state"], "cancelled")
        self.assertEqual(self.data("A")["release"]["batch"], str(replacement))
        self.assertEqual(len(self.hd.read_batch(replacement)["runs"]), 2)
        for path, content in controls.items():
            self.assertEqual((path / "control.json").read_bytes(), content)

    def test_topic_takeover_with_release_delegates_to_the_entire_batch(self):
        runs = self.mixed()
        batch, _, _ = self.handoff()
        output = self.invoke("topic", "takeover", "--repo", self.w.repo, "--topic", "A", terminal="t2")
        self.assertEqual(len(self.values(output, "RUN_ADOPTED")), 3)
        self.assertIn("OLD_MAIN=t1\tstopped\t", output)
        self.assertIn("TAKEOVER=adopted", output)
        self.assertNotIn("OWNER_KEPT=", output)
        self.assertTrue(all(self.hd.control(run)["owner"] == "t2" for run in runs))
        self.assertEqual(self.hd.read_batch(batch)["state"], "taken")
        self.assertEqual(self.data("B")["owner"]["terminal"], "t3")
        self.nudge.assert_called_once()

    def test_unreleased_live_topic_still_refuses_and_explains_the_consent_paths(self):
        self.topic("A")
        before = self.data("A")
        output = self.invoke("topic", "takeover", "--repo", self.w.repo, "--topic", "A", terminal="t2", code=3)
        for text in ("FAILURE=OWNER_LIVE", "准备交接", "handoff --all", "面板", "--force"):
            self.assertIn(text, output)
        self.assertEqual(self.data("A"), before)
        self.nudge.assert_not_called()

    def test_stopping_run_preflight_writes_nothing(self):
        runs = self.mixed()
        self.hd.set_control(runs[-1], state="stopping")
        before = self.files()
        output = self.invoke("handoff", "--all", "--repo", self.w.repo, "--notes", self.notes, code=3)
        self.assertIn("FAILURE=RUN_STOPPING", output)
        self.assertEqual(self.files(), before)
        self.assertFalse((self.w.repo / ".cc-dispatch" / "handoffs").exists())

    def test_stopping_or_deleting_topic_preflight_writes_nothing(self):
        self.topic("A")
        for field, failure in (("stopping_at", "TOPIC_STOPPING"), ("deleting", "TOPIC_DELETING")):
            with self.subTest(field=field):
                self.topic("A", **{field: 0})
                before = self.files()
                output = self.invoke("handoff", "--all", "--repo", self.w.repo, "--notes", self.notes, code=3)
                self.assertIn("FAILURE=" + failure, output)
                self.assertEqual(self.files(), before)
                self.assertFalse((self.w.repo / ".cc-dispatch" / "handoffs").exists())

    def test_scope_and_notes_errors_leave_no_batch(self):
        self.topic("Archived", archived=1)
        self.topic("Other", owner="t3")
        self.make_run("dev-finished", finished=1)
        archived = self.make_run("dev-archived")
        (archived / "archived").touch()
        self.make_run("dev-other", controller="t3")
        self.make_run("dev-unknown", controller=None)
        before = self.files()
        output = self.invoke("handoff", "--all", "--repo", self.w.repo, "--notes", self.notes, code=3)
        self.assertIn("FAILURE=NOTHING_TO_HAND_OFF", output)
        for flags in ((), ("--notes", self.w.root / "missing"), ("--notes", self.notes)):
            self.notes.write_text(" \n")
            output = self.invoke("handoff", "--all", "--repo", self.w.repo, *flags, code=2)
            self.assertIn("FAILURE=NOTES_MISSING", output)
        self.assertIn("FAILURE=NOT_IN_HERDR",
                      self.invoke("handoff", "--all", "--repo", self.w.repo, terminal="", code=2))
        self.assertEqual(self.files(), before)

    def test_stopped_unbound_runs_and_newest_helper_controllers_are_in_scope(self):
        stopped = self.make_run("dev-stopped", state="stopped")
        self.w.dispatch("a", mode="read")
        self.hd.write_json(self.w.run_dir / "state.json", {"tasks": {"T1": {"status": "implementing"}}})
        batch, record, _ = self.handoff()
        self.assertEqual({entry["run"] for entry in record["runs"]}, {stopped.name, self.w.run_dir.name})
        self.assertEqual(record["topics"], [])
        output = self.take(batch)
        self.assertEqual(len(self.values(output, "RUN_ADOPTED")), 2)
        self.assertEqual(self.w.meta()["parent"], "t2")
        self.assertEqual(self.hd.control(stopped)["state"], "stopped")

    def test_third_party_adopted_run_is_skipped_while_the_rest_are_taken(self):
        runs = self.mixed()
        batch, record, _ = self.handoff()
        package = next(entry["package"] for entry in record["runs"] if entry["run"] == runs[0].name)
        self.invoke("adopt", "--run", runs[0], "--from", package, terminal="t3")
        self.hd.write_json(runs[0] / "state.json", {"phase": "implement"})
        before = {str(path.relative_to(runs[0])): path.read_bytes()
                  for path in runs[0].rglob("*") if path.is_file()}
        output = self.take(batch)
        self.assertIn(f"SKIPPED_RUN={runs[0].name}\tt3", output)
        self.assertEqual(len(self.values(output, "RUN_ADOPTED")), 2)
        self.assertEqual({str(path.relative_to(runs[0])): path.read_bytes()
                          for path in runs[0].rglob("*") if path.is_file()}, before)
        self.assertEqual(self.data("A")["owner"]["terminal"], "t2")
        self.assertEqual(self.hd.read_batch(batch)["state"], "taken")

    def test_new_task_outside_the_batch_keeps_the_previous_topic_owner(self):
        self.mixed()
        batch, _, _ = self.handoff()
        extra = self.make_run("dev-later", "A")
        output = self.take(batch)
        self.assertIn("OWNER_KEPT=A:k3", output)
        self.assertNotIn("TOPIC_ADOPTED=A", output)
        self.assertEqual(self.data("A")["owner"]["terminal"], "t1")
        self.assertEqual(self.hd.control(extra)["owner"], "t1")

    def test_changed_owner_clears_release_and_is_not_overwritten_by_batch_takeover(self):
        self.topic("A")
        self.make_run("dev-one", "A")
        batch, _, _ = self.handoff()
        data = self.data("A")
        self.hd.set_topic_owner(data, {"terminal": "t3", "agent": "codex"}, "takeover")
        self.hd.save_topic(self.w.repo, "A", data)
        self.assertNotIn("release", data)
        output = self.take(batch)
        self.assertIn("TOPIC_SKIPPED=A\tstale", output)
        self.assertEqual(self.data("A")["owner"]["terminal"], "t3")

    def test_batch_reads_owner_notes_imports_summary_and_aggregates_topic_counts(self):
        for topic in ("A", "B"):
            self.topic(topic, owner_notes={"file": f"/{topic}/notes.md", "state": "ready"},
                       imported={"file": f"/{topic}/import.md"})
            data = self.data(topic)
            tid = self.hd.add_topic_task(data, "Waiting", "dev")
            data["tasks"][tid]["request"] = {"id": topic, "type": "dispatch", "target": "owner", "at": 1}
            self.hd.save_topic(self.w.repo, topic, data)
            messages = self.hd.load_messages(self.w.repo, topic)
            messages["items"].append(self.hd.new_message(topic, {"terminal": "t1"}, "note", "Needs ack", []))
            self.hd.save_messages(self.w.repo, topic, messages)
        batch, _, _ = self.handoff()
        output = self.take(batch)
        reads = self.values(output, "READ")
        self.assertEqual(reads, [str(batch / "notes.md"), "/A/notes.md", "/A/import.md",
                                 str(self.hd.topic_dir(self.w.repo, "A") / "summary.md"),
                                 "/B/notes.md", "/B/import.md",
                                 str(self.hd.topic_dir(self.w.repo, "B") / "summary.md")])
        self.assertIn("PENDING_REQUESTS=2", output)
        self.assertIn("UNACKED_MESSAGES=2", output)
        self.assertNotIn("owner_notes", self.data("A"))
        self.nudge.assert_called_once()

    def test_rehandoff_preserves_the_original_prev_and_children_are_included_by_controller(self):
        self.topic("A")
        parent = self.make_run("dev-parent", "A", state="paused", children=["fix-child"])
        child = self.make_run("fix-child")
        old = self.invoke("handoff", "--run", parent, "--no-notes")
        first = Path(self.value(old, "HANDOFF"))
        previous = self.hd.control(parent)["prev"]
        batch, record, _ = self.handoff()
        self.assertEqual(self.hd.control(parent)["prev"], previous)
        self.assertNotEqual(Path(self.hd.control(parent)["package"]), first)
        self.assertEqual({entry["run"] for entry in record["runs"]}, {parent.name, child.name})
        self.invoke("handoff", "--cancel", "--batch", batch)
        self.assertEqual(self.hd.control(parent), previous)

    def test_handoff_rechecks_ownership_after_waiting_for_the_run_lock(self):
        runs = self.mixed()
        original = self.hd.run_topic_guard

        @contextlib.contextmanager
        def transferred(run, **kwargs):
            with original(run, **kwargs):
                if run == runs[0]:
                    self.hd.set_control(run, state="running", owner="t3")
                yield

        with mock.patch.object(self.hd, "run_topic_guard", side_effect=transferred):
            batch, record, output = self.handoff(code=3)
        self.assertIn("FAILED_RUN=" + runs[0].name, output)
        self.assertEqual({entry["run"] for entry in record["runs"]}, {runs[1].name, runs[2].name})
        self.assertFalse((runs[0] / "handoff").exists())
        self.assertEqual(self.hd.control(runs[0])["owner"], "t3")
        self.assertEqual(self.hd.read_batch(batch)["state"], "open")

    def test_panel_release_lifecycle_preflight_and_takeover_environment(self):
        self.topic("A")
        run = self.make_run("dev-one", "A")
        for field, failure in (("archived", "TOPIC_ARCHIVED"), ("stopping_at", "TOPIC_STOPPING"),
                               ("deleting", "TOPIC_DELETING")):
            with self.subTest(field=field):
                data = self.data("A")
                data[field] = 0
                self.hd.save_topic(self.w.repo, "A", data)
                before = self.files()
                output = self.invoke("release", "--repo", self.w.repo, "--topic", "A", terminal="", code=3)
                self.assertIn("FAILURE=" + failure, output)
                self.assertEqual(self.files(), before)
                data[field] = None
                self.hd.save_topic(self.w.repo, "A", data)
        self.hd.set_control(run, state="stopping")
        before = self.files()
        output = self.invoke("release", "--run", run, terminal="", code=3)
        self.assertIn("FAILURE=RUN_STOPPING", output)
        self.assertEqual(self.files(), before)
        self.hd.set_control(run, state="running")
        (run / "archived").touch()
        self.assertIn("FAILURE=NO_RUN", self.invoke("release", "--run", run, terminal="", code=3))
        (run / "archived").unlink()
        data = self.data("A")
        data["tasks"]["k1"]["abandoned_at"] = 0
        self.hd.save_topic(self.w.repo, "A", data)
        self.assertIn("FAILURE=NO_RUN", self.invoke("release", "--run", run, terminal="", code=3))
        self.assertIn("FAILURE=NOT_IN_HERDR",
                      self.invoke("takeover", "--batch", self.w.root / "missing", terminal="", code=2))

    def test_panel_unknown_controller_is_included_and_lost_helpers_are_reopened(self):
        self.topic("A")
        unknown = self.make_run("dev-unknown", "A", controller=None)
        self.w.dispatch("a", mode="read")
        self.make_run(self.w.run_dir.name, "A")
        helper = self.w.meta()["name"]
        state = self.w.hc_state()
        state["terminals"].pop(helper)
        self.hd.write_json(self.w.state, state)
        output = self.invoke("release", "--repo", self.w.repo, "--topic", "A", terminal="")
        batch = Path(self.value(output, "BATCH"))
        self.assertEqual(len(self.hd.read_batch(batch)["runs"]), 2)
        output = self.take(batch)
        self.assertIn("FRESH=a", output)
        self.assertEqual(self.hd.control(unknown)["owner"], "t2")
        self.assertEqual(self.hd.control(self.w.run_dir)["state"], "paused")
        self.assertEqual(self.hd.control(self.w.run_dir)["held"], ["a"])
        self.assertEqual(self.data("A")["owner"]["terminal"], "t2")
        self.nudge.assert_called_once()

    def test_partial_panel_takeover_can_retry_and_keeps_the_first_run_package(self):
        self.topic("A")
        runs = [self.make_run("dev-a1", "A"), self.make_run("dev-a2", "A")]
        output = self.invoke("release", "--repo", self.w.repo, "--topic", "A", terminal="")
        batch = Path(self.value(output, "BATCH"))
        self.hd.set_control(runs[1], state="stopping")
        self.assertIn("FAILURE=RUN_STOPPING", self.take(batch, code=3))
        record = self.hd.read_batch(batch)
        first_package = next(entry["package"] for entry in record["runs"] if entry["run"] == runs[0].name)
        self.assertTrue(Path(first_package).is_dir())
        self.assertEqual(record["state"], "open")
        self.hd.set_control(runs[1], state="running")
        output = self.take(batch)
        self.assertIn("RUN_ADOPTED=dev-a1\tk1\tself", output)
        self.assertIn("READ=" + str(Path(first_package) / "handoff.md"), output)
        self.assertEqual(self.data("A")["owner"]["terminal"], "t2")
        self.assertEqual(self.hd.read_batch(batch)["state"], "taken")

    def test_failed_package_restores_that_run_and_keeps_only_successful_batch_entries(self):
        runs = self.mixed()
        previous = self.hd.control(runs[0])
        lib = module("hd_handoff")
        original = lib.dispatcher_package

        def package(run, *args, **kwargs):
            if run == runs[0]:
                raise OSError("package write failed")
            return original(run, *args, **kwargs)

        with mock.patch.object(lib, "dispatcher_package", side_effect=package), mock.patch.object(
                self.hd, "handoff_lib", return_value=lib):
            _, record, output = self.handoff(code=3)
        self.assertIn("FAILED_RUN=dev-a1\tpackage write failed", output)
        self.assertEqual(self.hd.control(runs[0]), previous)
        self.assertEqual({entry["run"] for entry in record["runs"]}, {runs[1].name, runs[2].name})

    def test_panel_run_release_does_not_restore_a_missing_topic_state_copy(self):
        self.topic("A")
        run = self.make_run("dev-one", "A")
        self.hd.write_json(run / "state.json", {"phase": "implement"})
        before = {path.name: path.read_bytes() for path in run.iterdir() if path.is_file()}
        output = self.invoke("release", "--run", run, terminal="")
        batch = Path(self.value(output, "BATCH"))
        self.assertEqual(self.hd.read_batch(batch)["runs"][0]["topic"], "A")
        self.assertEqual({path.name: path.read_bytes() for path in run.iterdir() if path.is_file()}, before)

    def test_control_only_task_updates_its_executor_from_the_authoritative_binding(self):
        self.topic("A")
        run = self.make_run("dev-one", "A")
        (run / "state.json").unlink()
        output = self.invoke("release", "--repo", self.w.repo, "--topic", "A", terminal="")
        batch = Path(self.value(output, "BATCH"))
        self.take(batch)
        data = self.data("A")
        self.assertEqual(data["owner"]["terminal"], "t2")
        self.assertEqual(self.hd.control(run)["owner"], "t2")
        self.assertEqual(data["tasks"]["k1"]["agent"], "codex")
        self.assertEqual(data["tasks"]["k1"]["handoffs"][-1]["from"], "claude")
        self.assertEqual(data["tasks"]["k1"]["handoffs"][-1]["to"], "codex")

    def test_a_codex_taker_herdr_does_not_recognise_is_recorded_as_codex(self):
        # While Codex runs the command its terminal's foreground is a shell, and herdr names no app.
        self.w.patch("next", argv=["/bin/zsh"], app=None)
        self.topic("A")
        self.make_run("dev-one", "A")
        output = self.invoke("release", "--repo", self.w.repo, "--topic", "A", terminal="")
        with mock.patch.dict(os.environ, CODEX_THREAD_ID="thread-2", CLAUDE_CODE_SESSION_ID="",
                             ANTIGRAVITY_CONVERSATION_ID=""):
            self.take(Path(self.value(output, "BATCH")))
        task = self.data("A")["tasks"]["k1"]
        self.assertEqual((task["agent"], task["session"]), ("codex", "thread-2"))
        self.assertEqual(task["handoffs"][-1], {**task["handoffs"][-1], "from": "claude", "to": "codex"})

    def test_cancelling_a_panel_release_does_not_claim_the_running_run_was_adopted(self):
        self.topic("A")
        run = self.make_run("dev-one", "A")
        output = self.invoke("release", "--repo", self.w.repo, "--topic", "A", terminal="")
        batch = Path(self.value(output, "BATCH"))
        before = (run / "control.json").read_bytes()
        output = self.invoke("handoff", "--cancel", "--batch", batch)
        self.assertNotIn("ADOPTED_ALREADY=", output)
        self.assertIn("RUNS=0", output)
        self.assertEqual((run / "control.json").read_bytes(), before)
        self.assertNotIn("release", self.data("A"))
        self.assertEqual(self.hd.read_batch(batch)["state"], "cancelled")

    def test_panel_release_rejects_a_directory_outside_dispatch_runs(self):
        run = self.w.root / "ordinary"
        run.mkdir()
        self.hd.write_json(run / "control.json", {"state": "running", "owner": "t1"})
        self.assertIn("FAILURE=NO_RUN", self.invoke("release", "--run", run, terminal="", code=3))

    def test_prompt_shell_quoting_for_script_repo_batch_and_run_paths(self):
        repo = self.w.root / "repo space's"
        self.w.repo.rename(repo)
        self.w.repo = repo
        self.topic("A")
        self.make_run("dev-run space's", "A")
        batch, record, _ = self.handoff()
        prompt = (batch / "prompt.md").read_text()
        command = next(line.removeprefix("2. 运行：") for line in prompt.splitlines() if line.startswith("2. 运行："))
        self.assertEqual(shlex.split(command), ["python3", str(HD), "takeover", "--batch", str(batch)])
        script = self.w.root / "script space's" / "hd_dispatch.py"
        prompt = module("hd_handoff").batch_prompt(batch, record, str(script))
        command = next(line.removeprefix("2. 运行：") for line in prompt.splitlines() if line.startswith("2. 运行："))
        self.assertEqual(shlex.split(command), ["python3", str(script), "takeover", "--batch", str(batch)])
        self.assertIn("用户要求交接", prompt)
        self.assertIn("我确认之前，不要派发、发送、合并或清理", prompt)
        self.assertNotIn("--force", prompt)


if __name__ == "__main__":
    unittest.main()
