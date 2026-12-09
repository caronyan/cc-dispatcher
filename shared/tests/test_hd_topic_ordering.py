"""Topic pause/stop against helpers being started, and a Topic pause interrupted mid-way."""

import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_hd_dispatch import Env, HD, module


class TopicControlOrdering(unittest.TestCase):
    def setUp(self):
        self.world = Env()
        self.addCleanup(shutil.rmtree, self.world.root)
        self.env = mock.patch.dict(os.environ, self.world.env())
        self.env.start()
        self.addCleanup(self.env.stop)
        self.hd = module()
        result = self.invoke("topic", "start", "--run", self.world.run_dir)
        self.topic = result["TOPIC"]

    def invoke(self, *args):
        argv = ["hd_dispatch.py", *map(str, args)]
        with mock.patch.object(sys, "argv", argv):
            with contextlib.redirect_stdout(io.StringIO()) as output:
                self.hd.main()
        return dict(
            line.split("=", 1)
            for line in output.getvalue().splitlines()
            if "=" in line and line.split("=", 1)[0].isupper()
        )

    def invoke_control(self, name):
        args = argparse.Namespace(
            repo=str(self.world.repo), topic=self.topic, wait=0
        )
        with contextlib.redirect_stdout(io.StringIO()):
            getattr(self.hd, "cmd_topic_" + name)(args)

    def start_helper_while_topic_control_runs(self, operation):
        prompt = self.world.root / "prompt.md"
        prompt.write_text("Do the work.")
        original_launch = self.hd.launch
        controllers = []

        def control_before_launch(*args):
            # A Topic pause/stop from another process lands between the checks and the launch.
            script = (
                "import argparse,sys\n"
                "sys.path.insert(0,sys.argv[1])\n"
                "import hd_dispatch as hd\n"
                "args=argparse.Namespace(repo=sys.argv[3],topic=sys.argv[4],wait=0)\n"
                "getattr(hd,'cmd_topic_'+sys.argv[2])(args)\n"
            )
            controller = subprocess.Popen(
                [sys.executable, "-c", script, str(HD.parent), operation,
                 str(self.world.repo), self.topic],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            controllers.append(controller)
            try:
                controller.communicate(timeout=1)
            except subprocess.TimeoutExpired:
                # It waits for the Topic lock the start holds; finish it after the launch.
                pass
            return original_launch(*args)

        with mock.patch.object(
            self.hd, "launch", side_effect=control_before_launch
        ):
            self.invoke(
                "run", "--run", self.world.run_dir,
                "--call", "helper", "--mode", "write", "--agent", "codex",
                "--dir", self.world.repo, "--schema", self.world.schema,
                "--prompt", prompt,
            )
        for controller in controllers:
            stdout, stderr = controller.communicate(timeout=15)
            self.assertEqual(controller.returncode, 0, stdout + stderr)
        control = self.hd.control(self.world.run_dir)
        actual = self.world.hc_state()["terminals"]
        working = [
            name for name, term in actual.items()
            if name != "parent"
            and term["state"] == "live"
            and term["status"] == "working"
        ]
        self.assertEqual(
            working, [],
            f"Topic {operation} returned; control={control}; "
            f"new helpers still started: {working}",
        )

    def test_topic_pause_during_helper_start_leaves_no_helper_working(self):
        self.start_helper_while_topic_control_runs("pause")

    def test_topic_stop_during_helper_start_leaves_no_helper_working(self):
        self.start_helper_while_topic_control_runs("stop")

    def test_topic_pause_failing_midway_still_lets_resume_restart_its_run(self):
        meta = self.world.dispatch()
        original_save = self.hd.save_topic

        def fail_paused_runs_write(repo, topic, data):
            if data.get("paused_runs"):
                raise OSError("interrupted before paused_runs commit")
            return original_save(repo, topic, data)

        with mock.patch.object(
            self.hd, "save_topic", side_effect=fail_paused_runs_write
        ):
            with self.assertRaisesRegex(OSError, "paused_runs"):
                self.invoke_control("pause")
        self.invoke_control("pause")
        self.invoke_control("resume")
        topic = self.hd.load_topic(self.world.repo, self.topic)
        self.assertIsNone(topic["paused_at"])
        self.assertEqual(
            self.hd.control(self.world.run_dir)["state"], "running",
            "Retrying Topic pause then resume leaves its helper paused: "
            + json.dumps(self.world.hc_state()["terminals"][meta["name"]]),
        )


class RunControlOrdering(unittest.TestCase):
    def control_during_helper_action(self, operation, action, bound):
        world = Env()
        self.addCleanup(shutil.rmtree, world.root)
        with mock.patch.dict(os.environ, world.env()):
            hd = module()

            def invoke(*args):
                with mock.patch.object(sys, "argv", [str(HD), *map(str, args)]), \
                        contextlib.redirect_stdout(io.StringIO()):
                    hd.main()

            if bound:
                invoke("topic", "start", "--run", world.run_dir)
            prompt = world.root / "next.md"
            prompt.write_text("Continue the work.")
            if action != "run":
                meta = world.dispatch()
                if action == "resume":
                    invoke("pause", "--run", world.run_dir)
                world.patch(meta["name"], status="error" if action == "retry" else "idle",
                            on_send={"status": "working"})
                meta = world.meta()
                if action == "retry":
                    observed = hd.observe(meta)
                    key = hd.news_key(observed)
                    meta["retry"] = {"round": meta["round"], "n": 1, "kind": "capacity",
                                     "key": key, "at": 0}
                    hd.save(world.run_dir, meta)

            controllers, finished_before_action = [], []
            original_launch, original_hc_json = hd.launch, hd.hc_json

            def start_control():
                script = (
                    "import argparse,sys\n"
                    "sys.path.insert(0,sys.argv[1])\n"
                    "import hd_dispatch as hd\n"
                    "getattr(hd,'cmd_'+sys.argv[2])(argparse.Namespace(run=sys.argv[3],wait=0))\n"
                )
                controller = subprocess.Popen(
                    [sys.executable, "-c", script, str(HD.parent), operation, str(world.run_dir)],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=world.env(),
                )
                controllers.append(controller)
                try:
                    controller.communicate(timeout=1)
                    finished_before_action.append(controller.returncode)
                except subprocess.TimeoutExpired:
                    pass

            def launch_after_control(*args):
                start_control()
                return original_launch(*args)

            def send_after_control(*args):
                if args[0] == "send":
                    start_control()
                return original_hc_json(*args)

            with mock.patch.object(hd, "launch", side_effect=launch_after_control), \
                    mock.patch.object(hd, "hc_json", side_effect=send_after_control):
                if action == "run":
                    invoke("run", "--run", world.run_dir, "--call", "a", "--mode", "write", "--agent", "codex",
                           "--dir", world.repo, "--schema", world.schema, "--prompt", prompt)
                elif action == "retry":
                    self.assertTrue(hd.retry_step(world.run_dir, meta, observed, key))
                else:
                    args = [action, "--run", world.run_dir]
                    if action == "send":
                        args.extend(["--call", "a", "--prompt", prompt])
                    invoke(*args)

            for controller in controllers:
                try:
                    stdout, stderr = controller.communicate(timeout=15)
                except subprocess.TimeoutExpired:
                    controller.kill()
                    controller.communicate()
                    self.fail(f"run {operation} deadlocked with {action}")
                self.assertEqual(controller.returncode, 0, stdout + stderr)
            self.assertEqual(len(controllers), 1)
            expected = "paused" if operation == "pause" else "stopped"
            self.assertEqual(hd.control(world.run_dir)["state"], expected)
            working = [name for name, terminal in world.hc_state()["terminals"].items()
                       if name != "parent" and terminal.get("state", "live") == "live"
                       and terminal["status"] == "working"]
            self.assertEqual(working, [], f"{operation} returned while {action} woke {working}")
            self.assertEqual(finished_before_action, [],
                             f"{operation} finished between the checks and {action}")
            self.assertFalse((world.meta().get("retry") or {}).get("key"))

    def check_helper_action(self, operation, action):
        for bound in (False, True):
            with self.subTest(bound=bound):
                self.control_during_helper_action(operation, action, bound)

    def test_pause_during_helper_start_leaves_no_helper_working(self):
        self.check_helper_action("pause", "run")

    def test_stop_during_helper_start_leaves_no_helper_working(self):
        self.check_helper_action("stop", "run")

    def test_pause_during_rework_leaves_no_helper_working(self):
        self.check_helper_action("pause", "send")

    def test_stop_during_rework_waits_for_the_checked_send(self):
        self.check_helper_action("stop", "send")

    def test_pause_during_resume_leaves_the_run_paused(self):
        self.check_helper_action("pause", "resume")

    def test_stop_during_resume_leaves_the_run_stopped(self):
        self.check_helper_action("stop", "resume")

    def test_pause_during_retry_leaves_no_helper_working(self):
        self.check_helper_action("pause", "retry")

    def test_stop_during_retry_waits_for_the_checked_send(self):
        self.check_helper_action("stop", "retry")


if __name__ == "__main__":
    unittest.main(verbosity=2)
