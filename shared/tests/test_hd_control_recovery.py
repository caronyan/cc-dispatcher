"""Control races and transport failures use temporary repositories and fake hc."""
import contextlib
import json
import os
from pathlib import Path
import select
import shlex
import shutil
import subprocess
import sys
import time
from unittest import mock

from test_hd_dispatch import HD
from test_hd_run_control import RunFixture


class OwnershipSerialization(RunFixture):
    def transfer_during_write(self, operation, bound, transfer="takeover"):
        self.w.dispatch(mode="read")
        self.hd.set_control(self.w.run_dir, state="running", owner="t1")
        self.w.set_terminals({"next": {"address": "t2", "status": "working",
                                      "app": "codex", "argv": ["codex"]}})
        if bound:
            self.command("topic", "start", "--run", self.w.run_dir)
        flags = []
        if transfer == "adopt":
            package = self.command("handoff", "--run", self.w.run_dir, "--no-notes")["HANDOFF"]
            flags = ["--from", package]
        else:
            flags = ["--force"]
        original = self.hd.set_control
        contenders, premature = [], []

        def write_after_transfer(run, **state):
            if not contenders:
                contender = subprocess.Popen(
                    [sys.executable, str(HD), transfer, "--run", str(run), *flags],
                    env=self.w.env(HC_TERMINAL_ID="t2"),
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                )
                contenders.append(contender)
                try:
                    contender.communicate(timeout=1)
                    premature.append(contender.returncode)
                except subprocess.TimeoutExpired:
                    pass
            return original(run, **state)

        with mock.patch.object(self.hd, "set_control", side_effect=write_after_transfer):
            self.direct(operation, run=str(self.w.run_dir), no_notes=True, why="manual")
        for contender in contenders:
            try:
                stdout, stderr = contender.communicate(timeout=10)
            except subprocess.TimeoutExpired:
                contender.kill()
                contender.communicate()
                self.fail("ownership transfer deadlocked with the current writer")
            self.assertEqual(contender.returncode, 0, stdout + stderr)
        self.assertEqual(premature, [], "ownership changed before the current writer released its lock")
        self.assertEqual(self.hd.control(self.w.run_dir)["owner"], "t2")
        self.assertEqual(self.w.meta()["parent"], "t2")
        if operation == "pause":
            self.assertEqual(self.hd.control(self.w.run_dir)["state"], "paused")
            self.assertEqual(self.hd.control(self.w.run_dir)["held"], ["a"])

    def test_takeover_waits_for_an_authorized_pause_without_a_topic(self):
        self.transfer_during_write("pause", False)

    def test_takeover_waits_for_an_authorized_pause_with_a_topic(self):
        self.transfer_during_write("pause", True)

    def test_takeover_waits_for_an_authorized_handoff_without_a_topic(self):
        self.transfer_during_write("handoff", False)

    def test_takeover_waits_for_an_authorized_handoff_with_a_topic(self):
        self.transfer_during_write("handoff", True)

    def test_adopt_rechecks_the_handoff_after_the_current_writer_finishes(self):
        self.transfer_during_write("handoff", False, "adopt")


class TopicWriterSerialization(RunFixture):
    def old_writer_waiting_for_lock(self, operation):
        repo, topic = self.w.repo, "source"
        data = self.hd.new_topic_data(topic, "Source", {"terminal": "t1", "agent": "claude"})
        self.hd.add_topic_task(data, "Draft", "dev")
        self.hd.save_topic(repo, topic, data)
        self.hd.save_backlog(repo, topic, {"next_item": 2, "items": [
            {"id": "b1", "text": "Original", "status": "open", "request": None, "task_ids": []},
        ]})
        self.w.set_terminals({"next": {"address": "t2", "status": "idle",
                                      "app": "codex", "argv": ["codex"]}})
        target = self.hd.new_topic_data("target", "Target", {"terminal": "t3", "agent": "codex"})
        self.hd.add_topic_task(target, "Target draft", "dev")
        self.hd.save_topic(repo, "target", target)
        self.command("topic", "task-edit", "--repo", repo, "--topic", topic,
                     "--task", "k1", "--blocks", "target:k1")
        approval_before = self.hd.load_approvals(repo, "target")
        self.assertEqual(approval_before["items"][0]["state"], "open")
        marker = self.w.root / "authorized"
        script = (
            "import sys\n"
            "from pathlib import Path\n"
            "sys.path.insert(0,sys.argv[1])\n"
            "import hd_dispatch as hd\n"
            "marker=Path(sys.argv[2])\n"
            "original=hd.require_topic_writer\n"
            "def checked(*args):\n"
            "    original(*args)\n"
            "    marker.touch()\n"
            "hd.require_topic_writer=checked\n"
            "sys.argv=['hd_dispatch.py',*sys.argv[3:]]\n"
            "hd.main()\n"
        )
        flags = (["--task", "k1"] if operation == "task-rm"
                 else ["--item", "b1", "--text", "Changed"])
        lock = self.hd.depends_lock(repo) if operation == "task-rm" else self.hd.topic_lock(repo, topic)
        with lock:
            writer = subprocess.Popen(
                [sys.executable, "-c", script, str(HD.parent), str(marker),
                 "topic", operation, "--repo", str(repo), "--topic", topic, *flags],
                env=self.w.env(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            try:
                deadline = time.monotonic() + 5
                while not marker.exists() and writer.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertTrue(marker.exists(), "writer did not reach its initial authorization")
                with mock.patch.dict(os.environ, HC_TERMINAL_ID="t2"):
                    self.direct("topic_takeover", repo=str(repo), topic=topic, force=True)
            except BaseException:
                writer.kill()
                writer.communicate()
                raise
        stdout, stderr = writer.communicate(timeout=10)
        self.assertEqual(writer.returncode, 3, stdout + stderr)
        self.assertIn("FAILURE=NOT_OWNER", stdout)
        self.assertIn("k1", self.hd.load_topic(repo, topic)["tasks"])
        self.assertEqual(self.hd.load_backlog(repo, topic)["items"][0]["text"], "Original")
        self.assertEqual(self.hd.load_approvals(repo, "target"), approval_before)

    def test_task_removal_rechecks_ownership_after_waiting_for_dependencies(self):
        self.old_writer_waiting_for_lock("task-rm")

    def test_backlog_edit_rechecks_ownership_after_waiting_for_the_topic(self):
        self.old_writer_waiting_for_lock("backlog-edit")


class TakeoverPresence(RunFixture):
    workers = 50  # these tests pile up more working helpers than the global limit
    UNKNOWN = (
        (3, "", "connection failed"),
        (0, "{broken", ""),
        (0, "[]", ""),
        (0, '{"state":"live"}', ""),
        (0, '{"state":"live","status":{"app":"claude-code"}}', ""),
        (0, '{"state":"live","foreground":{"argv":[]},"status":{"app":"claude-code"}}', ""),
        (0, '{"state":"live","foreground":{"argv":"claude"}}', ""),
        (0, '{"error":{"kind":"connection_failed"}}', ""),
        (3, '{"state":"live","foreground":{"argv":["claude"]}}', ""),
    )
    ABSENT = (
        (3, "", '{"error":{"kind":"not_found"}}'),
        (0, '{"state":"finished"}', ""),
        (0, '{"state":"live","foreground":{"argv":["-zsh"]},'
            '"status":{"state":"idle","app":null}}', ""),
    )

    def setup_owner(self, suffix, owner_terminal="t3"):
        shutil.rmtree(self.w.repo / ".cc-dispatch", ignore_errors=True)
        self.w.run_dir = self.w.repo / ".cc-dispatch" / f"dev-presence-{suffix}"
        self.w.run_dir.mkdir(parents=True)
        self.w.dispatch(mode="read")
        self.hd.set_control(self.w.run_dir, state="running", owner="t1")
        self.w.set_terminals({name: {"address": terminal, "status": "idle",
                                    "app": "codex", "argv": ["codex"]}
                              for name, terminal in (("next", "t2"), ("coordinator", "t3"),
                                                     ("replacement", "t4"))})
        topic = f"presence-{suffix}"
        self.hd.save_topic(self.w.repo, topic, self.hd.new_topic_data(
            topic, "Presence", {"terminal": owner_terminal,
                                "agent": "claude" if owner_terminal == "t1" else "codex"}))
        return topic

    @contextlib.contextmanager
    def owner_query(self, response):
        original = self.hd.hc

        def queried(*args, **kwargs):
            if args[:2] in (("get", "t1"), ("get", "t3")):
                code, stdout, stderr = response
                return subprocess.CompletedProcess(args, code, stdout=stdout, stderr=stderr)
            return original(*args, **kwargs)

        with mock.patch.object(self.hd, "hc", side_effect=queried):
            yield

    def test_run_takeover_requires_force_when_the_previous_owner_cannot_be_observed(self):
        for index, response in enumerate(self.UNKNOWN):
            with self.subTest(response=response):
                self.setup_owner(f"run-{index}")
                before = self.files()
                with self.owner_query(response), mock.patch.dict(os.environ, HC_TERMINAL_ID="t2"):
                    output = self.direct("takeover", run=str(self.w.run_dir), force=False, exit_code=3)
                self.assertIn("MAIN=unknown", output)
                self.assertEqual(self.files(), before)
                self.assertFalse((self.w.run_dir / "handoff").exists())
                self.assertEqual(self.w.hc_state()["terminals"][self.w.meta()["name"]]["status"], "working")

    def test_topic_takeover_keeps_ownership_when_the_previous_owner_cannot_be_observed(self):
        for index, response in enumerate(self.UNKNOWN):
            with self.subTest(response=response):
                topic = self.setup_owner(f"topic-{index}", owner_terminal="t1")
                before = self.files(self.w.repo / ".cc-dispatch")
                with self.owner_query(response), mock.patch.dict(os.environ, HC_TERMINAL_ID="t2"):
                    self.direct("topic_takeover", repo=str(self.w.repo), topic=topic,
                                force=False, exit_code=3)
                self.assertEqual(self.files(self.w.repo / ".cc-dispatch"), before)

    def test_confirmed_missing_finished_and_shell_owners_can_be_replaced(self):
        for index, response in enumerate(self.ABSENT):
            with self.subTest(response=response):
                topic = self.setup_owner(f"absent-{index}")
                with self.owner_query(response), mock.patch.dict(os.environ, HC_TERMINAL_ID="t2"):
                    self.direct("takeover", run=str(self.w.run_dir), force=False)
                    with mock.patch.dict(os.environ, HC_TERMINAL_ID="t4"):
                        self.direct("topic_takeover", repo=str(self.w.repo), topic=topic, force=False)
                self.assertEqual(self.hd.control(self.w.run_dir)["owner"], "t2")
                self.assertEqual(self.w.meta()["parent"], "t2")
                self.assertEqual(self.hd.load_topic(self.w.repo, topic)["owner"]["terminal"], "t4")

    def test_unknown_owner_still_allows_self_recovery_handoff_and_explicit_force(self):
        for mode in ("self", "handoff", "force"):
            with self.subTest(mode=mode):
                topic = self.setup_owner(mode)
                if mode == "handoff":
                    self.command("handoff", "--run", self.w.run_dir, "--no-notes")
                terminal = "t1" if mode == "self" else "t2"
                with self.owner_query(self.UNKNOWN[0]), mock.patch.dict(os.environ, HC_TERMINAL_ID=terminal):
                    output = self.direct("takeover", run=str(self.w.run_dir), force=mode == "force")
                    if mode != "handoff":
                        with mock.patch.dict(os.environ, HC_TERMINAL_ID="t3" if mode == "self" else "t4"):
                            self.direct("topic_takeover", repo=str(self.w.repo), topic=topic,
                                        force=mode == "force")
                self.assertIn(f"TAKEOVER={'self' if mode == 'self' else 'adopted'}", output)
                self.assertEqual(self.hd.control(self.w.run_dir)["owner"], terminal)


class RetirementPresence(RunFixture):
    UNKNOWN = (
        (3, "", '{"error":{"kind":"connection_failed"}}'),
        (0, "{broken", ""),
        (0, "[]", ""),
        (0, '{"state":"live"}', ""),
        (0, '{"error":{"kind":"connection_failed"}}', ""),
        (3, '{"state":"live","foreground":{"argv":["codex"]}}', ""),
    )

    def setup_owner(self, suffix, bound):
        shutil.rmtree(self.w.repo / ".cc-dispatch", ignore_errors=True)
        self.w.run_dir = self.w.repo / ".cc-dispatch" / f"dev-retirement-{suffix}"
        self.w.run_dir.mkdir(parents=True)
        meta = self.w.dispatch(mode="read")
        if bound:
            started = self.command("topic", "start", "--run", self.w.run_dir)
            other = self.w.run_dir.with_name(self.w.run_dir.name + "-other")
            other.mkdir()
            self.w.set_terminals({"other-task": {"address": "t3", "status": "working",
                                                 "app": "codex", "argv": ["codex"]}})
            self.command("topic", "start", "--run", other, "--topic", started["TOPIC"],
                         HC_TERMINAL_ID="t3")
        self.new_owner()
        if bound:
            data = self.hd.load_topic(self.w.repo, started["TOPIC"])
            data["owner"] = self.hd.topic_owner()
            self.hd.save_topic(self.w.repo, started["TOPIC"], data)
        self.w.patch(meta["name"], status="idle")
        self.assertEqual(self.hd.control(self.w.run_dir)["owner"], "t2")
        self.assertEqual(self.w.meta()["parent"], "t2")
        self.assertEqual(self.w.hc_state()["terminals"]["next"]["status"], "working")
        state = self.hd.read_json(self.w.run_dir / "state.json", {})
        if bound:
            self.assertEqual(self.hd.load_topic(self.w.repo, state["topic"])["owner"]["terminal"], "t1")
        return (state["topic"], state["task"]) if bound else None

    @contextlib.contextmanager
    def owner_query(self, response, close_failure=False):
        original = self.hd.hc

        def queried(*args, **kwargs):
            if args[:2] == ("get", "t2"):
                code, stdout, stderr = response
                return subprocess.CompletedProcess(args, code, stdout=stdout, stderr=stderr)
            if close_failure and args[0] in ("kill", "rm"):
                return subprocess.CompletedProcess(args, 3, stdout="", stderr="connection failed")
            return original(*args, **kwargs)

        with mock.patch.object(self.hd, "hc", side_effect=queried):
            yield

    def end_run(self, binding, force=False, exit_code=0):
        if binding:
            topic, task = binding
            return self.direct("topic_abandon", repo=str(self.w.repo), topic=topic,
                               task=task, reason="User requested", force=force, exit_code=exit_code)
        return self.direct("retire", run=str(self.w.run_dir), keep=False,
                           force=force, exit_code=exit_code)

    def assert_ended(self, binding, output):
        self.assertIn("CLOSED=a", output)
        self.assertFalse(self.w.meta()["open"])
        self.assertEqual(self.w.meta()["parent"], "t2")
        self.assertNotIn(self.w.meta()["name"], self.w.hc_state()["terminals"])
        control = self.hd.control(self.w.run_dir)
        self.assertEqual(control["owner"], "t2")
        state = self.hd.read_json(self.w.run_dir / "state.json", {})
        self.assertEqual(state["finished"], control["retired"]["at"])
        self.assertEqual((self.w.run_dir / "archived").exists(), binding is None)
        if binding:
            topic, task = binding
            self.assertIn(f"ABANDONED={task}", output)
            self.assertIsNotNone(self.hd.load_topic(self.w.repo, topic)["tasks"][task]["abandoned_at"])
        else:
            self.assertIn("ARCHIVED=yes", output)

    def refuse_unknown_owner(self, bound):
        for index, response in enumerate(self.UNKNOWN):
            with self.subTest(response=response):
                binding = self.setup_owner(str(index), bound)
                before = self.files(self.w.repo / ".cc-dispatch")
                terminals = self.w.hc_state()
                with self.owner_query(response):
                    output = self.end_run(binding, exit_code=3)
                self.assertIn("MAIN_UNKNOWN", output)
                self.assertIn(f"FAILURE={'MAIN_LIVE' if bound else 'other'}", output)
                self.assertEqual(self.files(self.w.repo / ".cc-dispatch"), before)
                after = self.w.hc_state()
                self.assertEqual(after["terminals"], terminals["terminals"])
                self.assertEqual([call for call in after["calls"][len(terminals["calls"]):]
                                  if call[0] not in ("get", "read", "ls", "attach", "wait")], [])
                self.assertTrue(self.w.meta()["open"])
                self.assertNotIn("retired", self.hd.control(self.w.run_dir))
                self.assertNotIn("finished", self.hd.read_json(self.w.run_dir / "state.json", {}))
                self.assertFalse((self.w.run_dir / "archived").exists())

    def test_retire_preserves_another_owners_run_when_the_owner_cannot_be_observed(self):
        self.refuse_unknown_owner(False)

    def test_topic_abandon_preserves_the_task_and_run_when_the_controller_cannot_be_observed(self):
        self.refuse_unknown_owner(True)

    def test_confirmed_missing_finished_and_shell_owners_allow_retirement_and_abandonment(self):
        for bound in (False, True):
            for index, response in enumerate(TakeoverPresence.ABSENT):
                with self.subTest(bound=bound, response=response):
                    binding = self.setup_owner(f"absent-{bound}-{index}", bound)
                    with self.owner_query(response):
                        output = self.end_run(binding)
                    self.assert_ended(binding, output)

    def test_unknown_owner_preserves_self_handoff_user_and_force_retirement_paths(self):
        for bound in (False, True):
            for mode in ("self", "handoff", "user", "force"):
                with self.subTest(bound=bound, mode=mode):
                    binding = self.setup_owner(f"{mode}-{bound}", bound)
                    if mode in ("handoff", "user"):
                        self.command("handoff", "--run", self.w.run_dir, "--no-notes",
                                     HC_TERMINAL_ID="t2")
                    terminal = "t2" if mode == "self" else "" if mode == "user" else "t1"
                    with self.owner_query(self.UNKNOWN[0]), \
                            mock.patch.dict(os.environ, HC_TERMINAL_ID=terminal):
                        output = self.end_run(binding, force=mode == "force")
                    self.assert_ended(binding, output)

    def test_force_retains_open_helpers_until_their_closure_is_confirmed(self):
        for bound in (False, True):
            with self.subTest(bound=bound):
                binding = self.setup_owner(f"unconfirmed-{bound}", bound)
                before = self.files(self.w.repo / ".cc-dispatch")
                terminals = self.w.hc_state()["terminals"]
                with self.owner_query(self.UNKNOWN[0], close_failure=True):
                    output = self.end_run(binding, force=True, exit_code=3)
                self.assertIn("RETIRE_FAILED=a", output)
                self.assertEqual(self.files(self.w.repo / ".cc-dispatch"), before)
                self.assertEqual(self.w.hc_state()["terminals"], terminals)
                self.assertTrue(self.w.meta()["open"])
                self.assertFalse((self.w.run_dir / "archived").exists())


class RetirementSerialization(RunFixture):
    def retire_during_takeover(self, bound):
        meta = self.w.dispatch(mode="read")
        self.w.patch(meta["name"], status="idle")
        self.hd.set_control(self.w.run_dir, state="running", owner="t1")
        self.w.set_terminals({"next": {"address": "t2", "status": "working",
                                      "app": "codex", "argv": ["codex"]}})
        if bound:
            self.command("topic", "start", "--run", self.w.run_dir)
        original = self.hd.observe
        contenders, premature = [], []
        script = (
            "import contextlib,sys\n"
            "sys.path.insert(0,sys.argv[1])\n"
            "import hd_dispatch as hd\n"
            "original=hd.run_topic_guard\n"
            "@contextlib.contextmanager\n"
            "def ready(run, **kw):\n"
            "    print('READY',flush=True)\n"
            "    with original(run, **kw):\n"
            "        yield\n"
            "hd.run_topic_guard=ready\n"
            "sys.argv=['hd_dispatch.py','takeover','--run',sys.argv[2],'--force']\n"
            "hd.main()\n"
        )

        def observed(meta):
            result = original(meta)
            if not contenders:
                contender = subprocess.Popen(
                    [sys.executable, "-c", script, str(HD.parent), str(self.w.run_dir)],
                    env=self.w.env(HC_TERMINAL_ID="t2"), stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE, text=True,
                )
                contenders.append(contender)
                self.assertTrue(select.select([contender.stdout], [], [], 5)[0],
                                "takeover did not reach the run guard")
                self.assertEqual(contender.stdout.readline().strip(), "READY")
                try:
                    contender.communicate(timeout=0.5)
                    premature.append(contender.returncode)
                except subprocess.TimeoutExpired:
                    pass
            return result

        try:
            with mock.patch.object(self.hd, "observe", side_effect=observed):
                self.direct("retire", run=str(self.w.run_dir), keep=False, force=False)
            stdout, stderr = contenders[0].communicate(timeout=10)
            self.assertEqual(contenders[0].returncode, 0, stdout + stderr)
        finally:
            for contender in contenders:
                if contender.poll() is None:
                    contender.kill()
                    contender.communicate()
        self.assertEqual(premature, [], "takeover completed inside retirement's stale observation")
        self.assertEqual(self.hd.control(self.w.run_dir)["owner"], "t2")
        self.assertEqual(self.w.meta()["parent"], "t2")
        self.assertFalse(self.w.meta()["open"])
        self.assertTrue((self.w.run_dir / "archived").exists())

    def test_direct_retirement_serializes_takeover_during_helper_observation(self):
        self.retire_during_takeover(False)

    def test_bound_retirement_serializes_takeover_in_topic_then_run_order(self):
        self.retire_during_takeover(True)

    def test_retirement_rechecks_the_owner_after_waiting_for_the_guard(self):
        self.w.dispatch(mode="read")
        self.w.patch(self.w.meta()["name"], status="idle")
        original = self.hd.run_topic_guard
        adopted = []

        @contextlib.contextmanager
        def after_takeover(run):
            self.new_owner()
            adopted.append(self.files())
            with original(run):
                yield

        with mock.patch.object(self.hd, "run_topic_guard", side_effect=after_takeover):
            output = self.direct("retire", run=str(self.w.run_dir), keep=False,
                                 force=False, exit_code=3)
        self.assertIn("MAIN_LIVE", output)
        self.assertEqual(self.files(), adopted[0])


class MessageAcknowledgementSerialization(RunFixture):
    def setup_message(self, cross=False, independent=False):
        source, destination = "z-source", "a-destination" if cross else "z-source"
        owner = "t3" if independent else "t1"
        data = self.hd.new_topic_data(source, "Source", {"terminal": owner, "agent": "claude"})
        if independent:
            self.w.dispatch(mode="read")
            self.hd.set_control(self.w.run_dir, state="running", owner="t1")
            task = self.hd.add_topic_task(data, "Independent", "dev")
            data["tasks"][task]["run"] = self.w.run_dir.name
            self.hd.write_json(self.w.run_dir / "state.json", {"topic": source, "task": task})
        self.hd.save_topic(self.w.repo, source, data)
        if cross:
            self.hd.save_topic(self.w.repo, destination, self.hd.new_topic_data(
                destination, "Destination", {"terminal": "t3", "agent": "codex"}))
        sender = ({"topic": source, "terminal": "t1"} if cross else {"user": True})
        item = self.hd.new_message(destination, sender, "question" if cross else "note", "Message", [])
        if cross:
            item["answer"] = {"text": "Answer", "at": time.time(), "acked_at": None}
        self.hd.save_messages(self.w.repo, destination, {"version": 0, "items": [item]})
        self.w.set_terminals({"next": {"address": "t2", "status": "idle",
                                      "app": "codex", "argv": ["codex"]}})
        return source, destination, item["id"]

    def acknowledge_after_transfer(self, cross=False, independent=False):
        source, destination, mid = self.setup_message(cross, independent)
        script = (
            "import contextlib,sys\n"
            "sys.path.insert(0,sys.argv[1])\n"
            "import hd_dispatch as hd\n"
            "original=hd.topic_lock\n"
            "destination=sys.argv[2]\n"
            "@contextlib.contextmanager\n"
            "def ready(repo,topic):\n"
            "    if topic==destination:\n"
            "        print('READY',flush=True)\n"
            "    with original(repo,topic):\n"
            "        yield\n"
            "hd.topic_lock=ready\n"
            "sys.argv=['hd_dispatch.py',*sys.argv[3:]]\n"
            "hd.main()\n"
        )
        identity = ["--run", str(self.w.run_dir)] if independent else ["--topic", source]
        writer = None
        try:
            with self.hd.topic_lock(self.w.repo, destination):
                writer = subprocess.Popen(
                    [sys.executable, "-c", script, str(HD.parent), destination, "topic", "msg-ack",
                     "--repo", str(self.w.repo), *identity, "--ids", mid],
                    env=self.w.env(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                )
                self.assertTrue(select.select([writer.stdout], [], [], 5)[0],
                                "acknowledgement did not reach its message lock")
                self.assertEqual(writer.stdout.readline().strip(), "READY")
                with mock.patch.dict(os.environ, HC_TERMINAL_ID="t2"):
                    if independent:
                        self.direct("takeover", run=str(self.w.run_dir), force=True)
                    else:
                        self.direct("topic_takeover", repo=str(self.w.repo), topic=source, force=True)
                before = self.hd.load_messages(self.w.repo, destination)
            stdout, stderr = writer.communicate(timeout=10)
            self.assertEqual(writer.returncode, 3, stdout + stderr)
            self.assertIn("FAILURE=NOT_OWNER", stdout)
        finally:
            if writer is not None and writer.poll() is None:
                writer.kill()
                writer.communicate()
        self.assertEqual(self.hd.load_messages(self.w.repo, destination), before)
        record = before["items"][0]["answer"] if cross else before["items"][0]
        self.assertIsNone(record.get("acked_at"))
        inbox = self.command("topic", "inbox", "--repo", self.w.repo, "--topic", source,
                             HC_TERMINAL_ID="t2")
        visible = json.loads(inbox["MESSAGE_DATA"])["answers" if cross else "incoming"]
        self.assertEqual([item["id"] for item in visible], [mid])

    def test_acknowledgement_rechecks_the_owner_after_waiting_for_its_topic(self):
        self.acknowledge_after_transfer()

    def test_answer_acknowledgement_rechecks_its_source_owner_while_waiting_for_the_message(self):
        self.acknowledge_after_transfer(cross=True)

    def test_answer_acknowledgement_rechecks_an_independent_task_controller_after_waiting(self):
        self.acknowledge_after_transfer(cross=True, independent=True)

    def test_an_independent_unfinished_task_controller_can_acknowledge_answers(self):
        source, destination, mid = self.setup_message(cross=True, independent=True)
        self.command("topic", "msg-ack", "--repo", self.w.repo, "--run", self.w.run_dir, "--ids", mid)
        answer = self.hd.load_messages(self.w.repo, destination)["items"][0]["answer"]
        self.assertIsNotNone(answer["acked_at"])
        self.assertEqual(answer["acked_by"], "agent")
        self.hd.write_json(self.w.run_dir / "state.json", {"finished": 1})
        result = self.command("topic", "msg-ack", "--repo", self.w.repo, "--run", self.w.run_dir,
                              "--ids", mid, code=3)
        self.assertEqual(result["FAILURE"], "NOT_OWNER")

    def test_answer_acknowledgement_holds_its_source_owner_until_the_write_finishes(self):
        source, destination, mid = self.setup_message(cross=True)
        original = self.hd.save_messages
        contenders, premature = [], []
        # Optional notification delivery can wait on the mailbox after ownership has already committed.
        script = (
            "import contextlib,sys\n"
            "sys.path.insert(0,sys.argv[1])\n"
            "import hd_dispatch as hd\n"
            "original=hd.topic_lock\n"
            "source=sys.argv[2]\n"
            "hd.nudge=lambda repo:None\n"
            "@contextlib.contextmanager\n"
            "def ready(repo,topic):\n"
            "    if topic==source:\n"
            "        print('READY',flush=True)\n"
            "    with original(repo,topic):\n"
            "        yield\n"
            "hd.topic_lock=ready\n"
            "sys.argv=['hd_dispatch.py',*sys.argv[3:]]\n"
            "hd.main()\n"
        )

        def save(repo, topic, data):
            if not contenders:
                contender = subprocess.Popen(
                    [sys.executable, "-c", script, str(HD.parent), source, "topic", "takeover",
                     "--repo", str(repo), "--topic", source, "--force"],
                    env=self.w.env(HC_TERMINAL_ID="t2"), stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE, text=True,
                )
                contenders.append(contender)
                self.assertTrue(select.select([contender.stdout], [], [], 5)[0],
                                "takeover did not reach the source Topic")
                self.assertEqual(contender.stdout.readline().strip(), "READY")
                try:
                    contender.communicate(timeout=0.5)
                    premature.append(contender.returncode)
                except subprocess.TimeoutExpired:
                    pass
                owner = self.hd.read_json(self.hd.topic_dir(repo, source) / "topic.json", {})["owner"]
                self.assertEqual(owner["terminal"], "t1", "source ownership changed during the ack write")
            return original(repo, topic, data)

        try:
            with mock.patch.object(self.hd, "save_messages", side_effect=save):
                self.direct("topic_msg_ack", repo=str(self.w.repo), topic=source, ids=mid, as_user=False)
            stdout, stderr = contenders[0].communicate(timeout=10)
            self.assertEqual(contenders[0].returncode, 0, stdout + stderr)
        finally:
            for contender in contenders:
                if contender.poll() is None:
                    contender.kill()
                    contender.communicate()
        self.assertEqual(premature, [], "source ownership changed before acknowledgement committed")
        self.assertEqual(self.hd.load_topic(self.w.repo, source)["owner"]["terminal"], "t2")
        self.assertIsNotNone(self.hd.load_messages(self.w.repo, destination)["items"][0]["answer"]["acked_at"])


class TransportRecovery(RunFixture):
    def close_failure(self, *args, **kwargs):
        if args[0] in ("kill", "rm"):
            return subprocess.CompletedProcess(args, 3, stdout="", stderr="connection failed")
        return self.original_hc(*args, **kwargs)

    def retire_after_transport_failure(self, unknown, force):
        first, second = [self.w.dispatch(call, mode="read") for call in ("a", "b")]
        self.w.patch(second["name"], status="idle")
        Path(first["report"]).write_text('{"status":"done"}')
        state_path = self.w.run_dir / "state.json"
        state_path.write_text('{"tasks":{"a":{"status":"accepting"}}}')
        before = state_path.read_bytes(), self.hd.control(self.w.run_dir)
        wrapper = self.w.bin / "hc"
        original = wrapper.read_text()
        patterns = [f"kill:{first['address']}", f"rm:{first['address']}"]
        if unknown:
            patterns += [f"get:{first['name']}", f"get:{first['address']}"]
        wrapper.write_text(
            "#!/bin/sh\n"
            f"case \"$1:$2\" in {'|'.join(patterns)}) "
            "printf '%s\\n' '{\"error\":{\"kind\":\"connection_failed\"}}' >&2; exit 3;; esac\n"
            + original.split("\n", 1)[1],
        )
        result = self.w.hd("retire", "--run", str(self.w.run_dir), *(["--force"] if force else []))
        self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
        self.assertIn("RETIRE_FAILED=a", result.stdout)
        self.assertIn("CLOSED=b", result.stdout)
        self.assertTrue(self.w.meta("a")["open"])
        self.assertFalse(self.w.meta("b")["open"])
        self.assertEqual(self.w.hc_state()["terminals"][first["name"]]["status"], "working")
        self.assertEqual((state_path.read_bytes(), self.hd.control(self.w.run_dir)), before)
        self.assertFalse((self.w.run_dir / "archived").exists())
        self.assertEqual((Path(first["agent_dir"]) / "report-r1.json").read_text(),
                         '{"status":"done"}')
        self.assertFalse(any(e["ev"] == "cleanup" for e in self.w.events("a")))
        second_closes = [c for c in self.w.hc_state()["calls"]
                         if c[0] in ("kill", "rm") and c[1] == second["address"]]
        wrapper.write_text(original)
        self.w.patch(first["name"], status="idle")
        result = self.command("retire", "--run", self.w.run_dir)
        self.assertEqual((result["CLOSED"], result["ARCHIVED"]), ("a", "yes"))
        self.assertFalse(self.w.meta("a")["open"])
        self.assertEqual(self.hd.control(self.w.run_dir)["retired"]["at"],
                         self.hd.read_json(state_path, {})["finished"])
        self.assertTrue((self.w.run_dir / "archived").exists())
        self.assertEqual([c for c in self.w.hc_state()["calls"]
                          if c[0] in ("kill", "rm") and c[1] == second["address"]], second_closes)
        self.assertEqual(len([e for e in self.w.events("b") if e["ev"] == "cleanup"]), 1)

    def test_forced_retire_requires_confirmed_closures_before_archiving(self):
        self.retire_after_transport_failure(unknown=False, force=True)

    def test_retire_retains_unknown_calls_and_retries_only_unconfirmed_closures(self):
        self.retire_after_transport_failure(unknown=True, force=False)

    def test_pause_retains_unknown_calls_and_retries_without_resuming_finished_helpers(self):
        self.w.run_dir = self.w.run_dir.with_name("test-pause-unknown")
        self.w.run_dir.mkdir()
        pending, working, done, gone, finished, closed = [
            self.w.dispatch(call, mode="read") for call in ("a", "b", "c", "d", "e", "f")
        ]
        for meta in (pending, working):
            self.w.patch(meta["name"], on_send={"status": "working"})
        self.w.patch(done["name"], status="done", turn=1)
        Path(done["report"]).write_text('{"status":"done"}')
        self.w.patch(gone["name"], state="gone")
        self.w.patch(finished["name"], state="finished")
        closed["open"] = False
        self.hd.save(self.w.run_dir, closed)
        wrapper = self.w.bin / "hc"
        original = wrapper.read_text()
        wrapper.write_text(
            "#!/bin/sh\n"
            f"case \"$1:$2\" in get:{pending['name']}) "
            "printf '%s\\n' '{\"error\":{\"kind\":\"connection_failed\"}}' >&2; exit 3;; esac\n"
            + original.split("\n", 1)[1],
        )
        result = self.w.hd("pause", "--run", str(self.w.run_dir))
        self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
        self.assertIn("INTERRUPT_FAILED=a", result.stdout)
        self.assertIn("FAILURE=other", result.stdout)
        control = self.hd.control(self.w.run_dir)
        self.assertEqual((control["state"], control["held"]), ("paused", ["a", "b"]))
        self.assertEqual(self.w.hc_state()["terminals"][pending["name"]]["status"], "working")
        self.assertEqual(self.w.hc_state()["terminals"][working["name"]]["status"], "idle")
        wrapper.write_text(original)
        self.command("pause", "--run", self.w.run_dir)
        self.assertEqual(self.w.hc_state()["terminals"][pending["name"]]["status"], "idle")
        self.assertEqual(len([e for e in self.w.events("b") if e["ev"] == "pause"]), 1)
        self.w.patch(working["name"], status="done", turn=1)
        Path(working["report"]).write_text('{"status":"done"}')
        before = {m["name"]: self.w.hc_state()["terminals"][m["name"]].get("sent", [])
                  for m in (working, done, gone, finished, closed)}
        self.command("resume", "--run", self.w.run_dir)
        self.assertEqual(self.hd.control(self.w.run_dir)["state"], "running")
        self.assertEqual(self.w.hc_state()["terminals"][pending["name"]]["status"], "working")
        self.command("resume", "--run", self.w.run_dir)
        self.assertEqual(len(self.w.hc_state()["terminals"][pending["name"]]["sent"]), 2)
        self.assertEqual({name: self.w.hc_state()["terminals"][name].get("sent", [])
                          for name in before}, before)

    def test_pause_reports_failed_interrupts_and_retries_only_working_helpers(self):
        first, second = [self.w.dispatch(call, mode="read") for call in ("a", "b")]
        wrapper = self.w.bin / "hc"
        original = wrapper.read_text()
        wrapper.write_text(
            "#!/bin/sh\n"
            f"case \"$1:$2\" in interrupt:{first['address']}) "
            "printf '%s\\n' '{\"error\":{\"kind\":\"connection_failed\"}}' >&2; exit 3;; esac\n"
            + original.split("\n", 1)[1],
        )
        result = self.w.hd("pause", "--run", str(self.w.run_dir))
        self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
        self.assertIn("INTERRUPT_FAILED=a", result.stdout)
        self.assertIn("FAILURE=other", result.stdout)
        self.assertEqual(self.hd.control(self.w.run_dir)["held"], ["a", "b"])
        self.assertEqual(self.w.hc_state()["terminals"][first["name"]]["status"], "working")
        self.assertEqual(self.w.hc_state()["terminals"][second["name"]]["status"], "idle")
        wrapper.write_text(original)
        self.command("pause", "--run", self.w.run_dir)
        self.assertEqual(self.w.hc_state()["terminals"][first["name"]]["status"], "idle")
        self.assertEqual(len([e for e in self.w.events("b") if e["ev"] == "pause"]), 1)

    def test_resume_retains_held_calls_when_terminal_state_is_unknown(self):
        meta = self.w.dispatch(mode="read")
        self.w.patch(meta["name"], on_send={"status": "working"})
        self.command("pause", "--run", self.w.run_dir)
        original = self.hd.hc

        def unavailable_get(*args, **kwargs):
            if args[:2] == ("get", meta["name"]):
                return subprocess.CompletedProcess(
                    args, 3, stdout="", stderr='{"error":{"kind":"connection_failed"}}',
                )
            return original(*args, **kwargs)

        with mock.patch.object(self.hd, "hc", side_effect=unavailable_get):
            output = self.direct("resume", run=str(self.w.run_dir))
        control = self.hd.control(self.w.run_dir)
        self.assertEqual((control["state"], control.get("held")), ("paused", ["a"]))
        self.assertIn("RESUME_FAILED=a", output)
        self.command("resume", "--run", self.w.run_dir)
        self.assertEqual(self.w.hc_state()["terminals"][meta["name"]]["status"], "working")

    def test_resume_releases_a_held_call_only_for_a_confirmed_missing_terminal(self):
        meta = self.w.dispatch(mode="read")
        self.command("pause", "--run", self.w.run_dir)
        original = self.hd.hc

        def missing_get(*args, **kwargs):
            if args[:2] == ("get", meta["name"]):
                return subprocess.CompletedProcess(
                    args, 3, stdout="", stderr='{"error":{"kind":"not_found"}}',
                )
            return original(*args, **kwargs)

        with mock.patch.object(self.hd, "hc", side_effect=missing_get):
            self.direct("resume", run=str(self.w.run_dir))
        self.assertEqual(self.hd.control(self.w.run_dir)["state"], "running")

    def test_handover_preserves_the_old_worker_until_closure_is_confirmed(self):
        old = self.w.dispatch(mode="write")
        self.original_hc = self.hd.hc
        with mock.patch.object(self.hd, "hc", side_effect=self.close_failure), \
                mock.patch.object(self.hd.time, "sleep"), \
                mock.patch.object(self.hd, "helper_digest", return_value={}):
            with self.assertRaises(SystemExit) as error:
                self.direct("handover", run=str(self.w.run_dir), call="a", to="codex",
                            effort=None, ask=0, why="manual", note=None, notify=False)
        self.assertEqual(error.exception.code, 3)
        current = self.w.meta()
        self.assertEqual((current["round"], current["address"], current["open"]),
                         (old["round"], old["address"], True))
        self.assertNotIn("frozen", current)
        self.assertEqual(set(self.w.hc_state()["terminals"]), {"parent", old["name"]})
        self.command("handover", "--run", self.w.run_dir, "--call", "a", "--to", "codex", "--ask", "0")
        self.assertEqual(self.w.meta()["round"], old["round"] + 1)

    def test_freeze_accepts_structured_missing_terminal_after_failed_close_requests(self):
        meta = self.w.dispatch(mode="read")
        with mock.patch.object(self.hd, "hc", return_value=subprocess.CompletedProcess(
                ["hc"], 3, stdout="", stderr='{"error":{"kind":"not_found"}}')), \
                mock.patch.object(self.hd, "helper_digest", return_value={}):
            self.direct("freeze", run=str(self.w.run_dir), call="a", ask=0, why="manual")
        self.assertFalse(self.w.meta()["open"])
        self.assertEqual(self.w.meta()["frozen"]["round"], meta["round"])

    def test_stop_retains_failed_closures_and_retries_them_before_finishing(self):
        meta = self.w.dispatch(mode="read")
        Path(meta["report"]).write_text('{"status":"partial"}')
        self.w.patch(meta["name"], status="idle")
        self.original_hc = self.hd.hc
        with mock.patch.object(self.hd, "hc", side_effect=self.close_failure), \
                mock.patch.object(self.hd.time, "sleep"), \
                mock.patch.object(self.hd, "helper_usage", return_value=None):
            output = self.direct("stop", run=str(self.w.run_dir), wait=0)
        self.assertTrue(self.w.meta()["open"])
        self.assertEqual(self.hd.control(self.w.run_dir)["state"], "stopping")
        self.assertIn("STOP_FAILED=a", output)
        self.assertFalse((self.w.run_dir / "stop.md").exists())
        self.command("stop", "--run", self.w.run_dir, "--wait", "0")
        self.assertFalse(self.w.meta()["open"])
        self.assertEqual(self.hd.control(self.w.run_dir)["state"], "stopped")
        self.assertNotIn(meta["name"], self.w.hc_state()["terminals"])

    def test_cleanup_returns_failure_after_reporting_every_call(self):
        metas = [self.w.dispatch(call, mode="read") for call in ("a", "b")]
        fake = HD.parent.parent / "tests" / "fake_hc.py"
        wrapper = self.w.bin / "hc"
        wrapper.write_text(
            "#!/bin/sh\n"
            f"case \"$1:$2\" in kill:{metas[0]['address']}|rm:{metas[0]['address']}) "
            "printf '%s\\n' 'connection failed' >&2; exit 3;; esac\n"
            f"exec {shlex.quote(sys.executable)} {shlex.quote(str(fake))} \"$@\"\n",
        )
        result = self.w.hd("cleanup", "--run", str(self.w.run_dir))
        self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
        self.assertIn("CLEANUP_FAILED=a", result.stdout)
        self.assertIn("REMOVED=b", result.stdout)
        self.assertTrue(self.w.meta("a")["open"])
        self.assertFalse(self.w.meta("b")["open"])


class HandoffSideEffects(RunFixture):
    def setup_helper(self, status="working"):
        self.meta = self.w.dispatch(mode="read")
        self.hd.set_control(self.w.run_dir, state="running", owner="t1")
        self.progress = Path(self.meta["report"]).parent / "progress-r1.md"
        self.progress.write_text("Existing progress\n")
        self.screen = Path(self.meta["agent_dir"]) / "screen-r1.txt"
        self.screen.write_text("Existing screen\n")
        self.w.patch(self.meta["name"], status=status, screen="Current screen",
                     on_send={"status": "idle", "turn": 1,
                              "write": [str(self.progress), "Unexpected old-owner request\n"]})
        self.transferred = []

    def record_transfer(self, advance=False):
        if advance:
            self.command("handover", "--run", self.w.run_dir, "--call", "a", "--to", "codex", "--ask", "0")
        else:
            self.new_owner()
        self.transferred.append((self.files(), self.w.hc_state()["calls"],
                                 self.progress.read_bytes() if self.progress.exists() else None))

    def assert_no_later_side_effects(self):
        files, calls, progress = self.transferred[0]
        self.assertEqual(self.files(), files)
        self.assertEqual(self.progress.read_bytes() if self.progress.exists() else None, progress)
        mutations = {"interrupt", "send", "keys", "label", "kill", "rm", "run"}
        self.assertEqual([call for call in self.w.hc_state()["calls"][len(calls):]
                          if call[0] in mutations], [])

    def after_initial_observation(self, command, advance=False):
        self.setup_helper()
        original = self.hd.observe

        def observed(meta):
            result = original(meta)
            if not self.transferred:
                self.record_transfer(advance)
            return result

        with mock.patch.object(self.hd, "observe", side_effect=observed), \
                mock.patch.object(self.hd, "helper_digest", return_value={}), \
                mock.patch.object(self.hd.time, "sleep"):
            output = self.direct(command, run=str(self.w.run_dir), call="a", ask=1, why="manual",
                                 to="codex", notify=False, effort=None, note=None, exit_code=3)
        self.assertIn("STALE_HANDOFF" if advance else "RUN_ADOPTED", output)
        self.assert_no_later_side_effects()

    def test_freeze_rechecks_ownership_before_interrupting_or_removing_progress(self):
        self.after_initial_observation("freeze")

    def test_handover_rechecks_ownership_before_relabeling_the_helper(self):
        self.after_initial_observation("handover")

    def test_freeze_rechecks_the_worker_after_an_observation_of_the_previous_round(self):
        self.after_initial_observation("freeze", advance=True)

    def test_freeze_rechecks_ownership_before_requesting_progress_after_a_wait(self):
        self.setup_helper()

        def waited(_seconds):
            if not self.transferred:
                self.record_transfer()

        with mock.patch.object(self.hd.time, "sleep", side_effect=waited), \
                mock.patch.object(self.hd, "helper_digest", return_value={}):
            output = self.direct("freeze", run=str(self.w.run_dir), call="a", ask=1,
                                 why="manual", exit_code=3)
        self.assertIn("RUN_ADOPTED", output)
        self.assert_no_later_side_effects()

    def test_freeze_rechecks_ownership_before_interrupting_an_unfinished_progress_request(self):
        self.setup_helper(status="idle")
        original = self.hd.observe
        observations = []

        def observed(meta):
            observations.append(meta["call"])
            if len(observations) == 3:
                self.w.patch(meta["name"], status="working")
            result = original(meta)
            if len(observations) == 3:
                self.record_transfer()
            return result

        with mock.patch.object(self.hd, "observe", side_effect=observed), \
                mock.patch.object(self.hd, "helper_digest", return_value={}):
            output = self.direct("freeze", run=str(self.w.run_dir), call="a", ask=1,
                                 why="manual", exit_code=3)
        self.assertIn("RUN_ADOPTED", output)
        self.assert_no_later_side_effects()

    def test_freeze_rechecks_ownership_before_saving_a_slow_screen_read(self):
        self.setup_helper(status="idle")
        original = self.hd.hc

        def read_screen(*args, **kwargs):
            result = original(*args, **kwargs)
            if args[0] == "read" and args[-1] == "200" and not self.transferred:
                self.record_transfer()
            return result

        with mock.patch.object(self.hd, "hc", side_effect=read_screen), \
                mock.patch.object(self.hd, "helper_digest", return_value={}):
            output = self.direct("freeze", run=str(self.w.run_dir), call="a", ask=0,
                                 why="manual", exit_code=3)
        self.assertIn("RUN_ADOPTED", output)
        self.assert_no_later_side_effects()


class ObservationSerialization(RunFixture):
    def handover(self):
        self.command("handover", "--run", self.w.run_dir, "--call", "a", "--to", "codex", "--ask", "0")
        return self.w.meta()

    def assert_current_round(self, expected):
        current = self.w.meta()
        for field in ("round", "name", "address", "handovers"):
            self.assertEqual(current.get(field), expected.get(field), field)

    def test_freeze_preserves_controller_updates_committed_during_its_digest(self):
        self.w.dispatch(mode="read")
        self.hd.set_control(self.w.run_dir, state="running", owner="t1")
        adopted = []

        def takeover_during_digest(_meta):
            self.new_owner()
            adopted.append(self.w.meta())
            return {}

        with mock.patch.dict(os.environ, HC_TERMINAL_ID=""), \
                mock.patch.object(self.hd, "helper_digest", side_effect=takeover_during_digest), \
                mock.patch.object(self.hd.time, "sleep"):
            self.direct("freeze", run=str(self.w.run_dir), call="a", ask=0, why="manual")
        frozen = self.w.meta()
        for field in ("parent", "dispatcher_agent", "dispatcher_session", "adopted", "mains"):
            self.assertEqual(frozen.get(field), adopted[0].get(field), field)
        self.assertEqual(self.hd.control(self.w.run_dir)["owner"], "t2")
        self.command("handover", "--run", self.w.run_dir, "--call", "a", "--to", "codex", "--ask", "0",
                     HC_TERMINAL_ID="t2")
        current = self.w.meta()
        self.assertEqual((current["parent"], self.w.hc_state()["terminals"][current["name"]]["parent"]),
                         ("t2", "t2"))
        self.assertEqual(current["adopted"], adopted[0]["adopted"])

    def test_freeze_preserves_a_report_collected_during_its_digest(self):
        meta = self.w.dispatch(mode="read")
        self.w.patch(meta["name"], status="idle")
        Path(meta["report"]).write_text('{"status":"done"}')
        collected = []

        def collect_during_digest(_meta):
            self.direct("collect", run=str(self.w.run_dir), call="a")
            collected.append(self.w.meta())
            return {}

        with mock.patch.object(self.hd, "helper_digest", side_effect=collect_during_digest):
            self.direct("freeze", run=str(self.w.run_dir), call="a", ask=0, why="manual")
        self.assertEqual(collected[0]["report_check"], "ok")
        self.assertEqual(self.w.meta().get("report_check"), "ok")
        self.assertEqual((Path(meta["agent_dir"]) / "report-r1.json").read_text(),
                         '{"status":"done"}')
        self.assertTrue((Path(self.w.meta()["frozen"]["package"]) / "handoff.json").is_file())

    def test_stale_freeze_preserves_the_delivered_snapshot_ref_and_package(self):
        self.w.dispatch(mode="write")
        work = self.w.repo / "work.txt"
        work.write_text("frozen work\n")
        lib = self.hd.handoff_lib()
        snapshot = lib.snapshot
        completed, package_files = [], []

        def snapshot_after_handover(*args, **kwargs):
            if not completed:
                completed.append(self.handover())
                package_files.append(self.files(Path(completed[0]["frozen"]["package"])))
                work.write_text("continued work\n")
            return snapshot(*args, **kwargs)

        with mock.patch.object(self.hd, "handoff_lib", return_value=lib), \
                mock.patch.object(lib, "snapshot", side_effect=snapshot_after_handover), \
                mock.patch.object(self.hd, "helper_digest", return_value={}), \
                mock.patch.object(self.hd.time, "sleep"):
            output = self.direct("freeze", run=str(self.w.run_dir), call="a", ask=0, why="manual",
                                 exit_code=3)
        self.assertIn("STALE_HANDOFF", output)
        self.assert_current_round(completed[0])
        package = Path(completed[0]["frozen"]["package"])
        self.assertEqual(self.files(package), package_files[0])
        recorded = json.loads((package / "handoff.json").read_text())["snapshot"]
        self.assertEqual(lib.git(self.w.repo, "show", recorded["commit"] + ":work.txt"), "frozen work\n")
        self.assertEqual(lib.git(self.w.repo, "show", recorded["ref"] + ":work.txt"), "frozen work\n")
        self.assertEqual(lib.git(self.w.repo, "rev-parse", recorded["ref"]).strip(), recorded["commit"])
        self.assertEqual(lib.git(self.w.repo, "for-each-ref", "--format=%(refname)",
                                 "refs/cc-dispatch/").splitlines(), [recorded["ref"]])
        self.assertEqual(work.read_text(), "continued work\n")

    def test_overlapping_freezes_preserve_the_first_delivered_snapshot(self):
        self.w.dispatch(mode="write")
        work = self.w.repo / "work.txt"
        work.write_text("delivered work\n")
        lib = self.hd.handoff_lib()
        snapshot = lib.snapshot
        completed, package_files = [], []

        def snapshot_after_freeze(*args, **kwargs):
            if not completed:
                self.command("freeze", "--run", self.w.run_dir, "--call", "a", "--ask", "0")
                completed.append(self.w.meta())
                package_files.append(self.files(Path(completed[0]["frozen"]["package"])))
                work.write_text("later work\n")
            return snapshot(*args, **kwargs)

        with mock.patch.object(self.hd, "handoff_lib", return_value=lib), \
                mock.patch.object(lib, "snapshot", side_effect=snapshot_after_freeze), \
                mock.patch.object(self.hd, "helper_digest", return_value={}), \
                mock.patch.object(self.hd.time, "sleep"):
            self.direct("freeze", run=str(self.w.run_dir), call="a", ask=0, why="manual")
        self.assertEqual(self.w.meta(), completed[0])
        package = Path(completed[0]["frozen"]["package"])
        self.assertEqual(self.files(package), package_files[0])
        recorded = json.loads((package / "handoff.json").read_text())["snapshot"]
        self.assertEqual(lib.git(self.w.repo, "show", recorded["ref"] + ":work.txt"), "delivered work\n")
        self.assertEqual(lib.git(self.w.repo, "rev-parse", recorded["ref"]).strip(), recorded["commit"])
        self.assertEqual(lib.git(self.w.repo, "for-each-ref", "--format=%(refname)",
                                 "refs/cc-dispatch/").splitlines(), [recorded["ref"]])

    def test_failed_freeze_leaves_snapshot_refs_and_packages_unpublished(self):
        for failure in ("digest", "close", "package", "publish", "save"):
            with self.subTest(failure=failure):
                meta = self.w.dispatch(call=failure, mode="write")
                self.w.patch(meta["name"], status="idle")
                (self.w.repo / "work.txt").write_text(failure + "\n")
                ref = f"refs/cc-dispatch/{self.w.run_dir.name}/{failure}/r1"
                package = Path(meta["agent_dir"]) / "handoff" / "r1"
                lib = self.hd.handoff_lib()
                git, hc = lib.git, self.hd.hc

                def unavailable_close(*args, **kwargs):
                    if args[0] in ("kill", "rm"):
                        return subprocess.CompletedProcess(args, 3, stdout="", stderr="connection failed")
                    return hc(*args, **kwargs)

                def unavailable_publish(directory, *args, **kwargs):
                    if args[:2] == ("update-ref", ref):
                        return None
                    return git(directory, *args, **kwargs)

                with contextlib.ExitStack() as stack:
                    stack.enter_context(mock.patch.object(self.hd, "handoff_lib", return_value=lib))
                    stack.enter_context(mock.patch.object(self.hd, "helper_digest", return_value={}))
                    if failure == "digest":
                        stack.enter_context(mock.patch.object(self.hd, "helper_digest",
                                                              side_effect=OSError("digest unavailable")))
                    elif failure == "close":
                        stack.enter_context(mock.patch.object(self.hd, "hc", side_effect=unavailable_close))
                    elif failure == "package":
                        stack.enter_context(mock.patch.object(lib, "helper_package",
                                                              side_effect=OSError("package unavailable")))
                    elif failure == "publish":
                        stack.enter_context(mock.patch.object(lib, "git", side_effect=unavailable_publish))
                    else:
                        stack.enter_context(mock.patch.object(self.hd, "save",
                                                              side_effect=OSError("save unavailable")))
                    if failure in ("close", "publish"):
                        self.direct("freeze", run=str(self.w.run_dir), call=failure, ask=0, why="manual",
                                    exit_code=3)
                    else:
                        with self.assertRaisesRegex(OSError, failure + " unavailable"):
                            self.direct("freeze", run=str(self.w.run_dir), call=failure, ask=0, why="manual")
                self.assertEqual(git(self.w.repo, "for-each-ref", "--format=%(refname)",
                                     f"refs/cc-dispatch/{self.w.run_dir.name}/{failure}/").splitlines(), [])
                self.assertFalse(package.exists())
                self.assertTrue(self.w.meta(failure)["open"])
                self.assertNotIn("frozen", self.w.meta(failure))

    def test_collect_discards_usage_results_from_a_previous_worker(self):
        old = self.w.dispatch(mode="write")
        self.w.patch(old["name"], status="idle")
        newest = []

        def handover_during_usage(_meta):
            newest.append(self.handover())
            return {"model": "old-worker"}

        with mock.patch.object(self.hd, "helper_usage", side_effect=handover_during_usage):
            self.direct("collect", run=str(self.w.run_dir), call="a")
        self.assert_current_round(newest[0])
        self.assertIsNone(self.w.meta()["report_check"])
        self.assertFalse(any(e["ev"] == "codex" and e.get("model") == "old-worker"
                             for e in self.w.events()))
        self.handover()
        live = [t for n, t in self.w.hc_state()["terminals"].items()
                if n != "parent" and t.get("state", "live") == "live"]
        self.assertEqual(len(live), 1)

    def test_wait_discards_working_timestamps_from_a_previous_worker(self):
        old = self.w.dispatch(mode="read")
        observed = self.hd.observe(old)
        newest = self.handover()
        with mock.patch.object(self.hd, "pending", return_value=([], [(old, observed)], [])), \
                mock.patch.object(self.hd, "deliver_topics", return_value=([], [], [])), \
                mock.patch.object(self.hd, "wait_messages", return_value=[]):
            self.direct("wait", run=str(self.w.run_dir), timeout=0, stall=600)
        self.assert_current_round(newest)
        self.assertIsNone(self.w.meta()["working_since"])

    def test_network_observation_discards_results_from_a_previous_worker(self):
        old = self.w.dispatch(mode="read")
        observed = self.hd.observe(old)
        newest = []

        def handover_during_network_probe():
            newest.append(self.handover())
            return False

        with mock.patch.object(self.hd, "online", side_effect=handover_during_network_probe):
            self.hd.mark_net(self.w.run_dir, [(old, observed)])
        self.assert_current_round(newest[0])
        self.assertFalse(self.w.meta().get("net_down"))

    def test_retry_scheduling_discards_results_from_a_previous_worker(self):
        old = self.w.dispatch(mode="read")
        self.w.patch(old["name"], status="error", screen="server overloaded")
        observed = self.hd.observe(old)
        newest = []

        def handover_during_retry_probe(*_args):
            newest.append(self.handover())
            return "capacity"

        with mock.patch.object(self.hd, "retry_kind", side_effect=handover_during_retry_probe):
            self.hd.retry_step(self.w.run_dir, old, observed, self.hd.news_key(observed))
        self.assert_current_round(newest[0])
        self.assertIsNone(self.w.meta()["retry"])

    def test_due_network_retry_discards_results_from_a_previous_worker(self):
        old = self.w.dispatch(mode="read")
        self.w.patch(old["name"], status="error")
        observed = self.hd.observe(old)
        key = self.hd.news_key(observed)
        old["retry"] = {"round": old["round"], "n": 1, "kind": "network", "key": key, "at": 0}
        self.hd.save(self.w.run_dir, old)
        newest = []

        def handover_during_network_probe():
            newest.append(self.handover())
            return False

        with mock.patch.object(self.hd, "online", side_effect=handover_during_network_probe):
            self.hd.retry_step(self.w.run_dir, old, observed, key)
        self.assert_current_round(newest[0])
        self.assertIsNone(self.w.meta()["retry"])
