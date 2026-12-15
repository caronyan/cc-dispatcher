"""The global helper limit and its queue, sweep, prompt clearing and the helper commit check, against temp repos and fake hc."""
import json
import subprocess
import time
from pathlib import Path
from unittest import mock

from test_hd_run_control import RunFixture

GIT = ["-c", "user.email=t@t", "-c", "user.name=t"]


class GlobalQueue(RunFixture):
    def setUp(self):
        super().setUp()
        self.hd.remember_repo(self.w.repo)
        self.addCleanup(self.hd.QUEUE.unlink, missing_ok=True)
        self.hd.QUEUE.unlink(missing_ok=True)
        self.limit = mock.patch.object(self.hd.config_lib(), "limit", return_value=2)
        self.limit.start()
        self.addCleanup(self.limit.stop)

    def run_dir(self, name):
        run = self.w.repo / ".cc-dispatch" / name
        run.mkdir(parents=True, exist_ok=True)
        return run

    def take(self, run, call, working):
        with mock.patch.object(self.hd, "working_helpers", return_value=["x"] * working):
            return self.direct_place(run, call)

    def direct_place(self, run, call):
        import contextlib
        import io
        with contextlib.redirect_stdout(io.StringIO()) as output:
            try:
                with self.hd.queue_lock():
                    self.hd.take_place(run, call, f"title {call}")
                return None, output.getvalue()
            except SystemExit as error:
                return error.code, output.getvalue()

    def queued(self):
        return [(Path(r["run"]).name, r["call"]) for r in self.hd.read_json(self.hd.QUEUE, [])]

    def test_full_probe_reports_retryable_capacity_without_taking_a_queue_position(self):
        run = self.run_dir("dev-a")
        self.take(run, "probe", 2)  # A regular call can have the same name.
        with mock.patch.object(self.hd, "working_helpers", return_value=["x", "y"]):
            text = self.direct("probe")
        self.assertIn("PROBE=failed", text)
        self.assertIn("FAILURE=capacity", text)
        self.assertIn("RETRYABLE=yes", text)
        self.assertNotIn("QUEUED=", text)
        self.assertFalse(list(self.w.home.glob("probe-*")))
        self.assertEqual(self.queued(), [("dev-a", "probe")])
        self.assertEqual(self.take(run, "probe", 1)[0], None)

    def test_an_old_unoffered_probe_cannot_block_a_regular_dispatch(self):
        probe = self.run_dir("probe-old")
        old = int(time.time()) - self.hd.OFFER_TTL - 1
        self.hd.write_json(self.hd.QUEUE, [
            {"run": str(probe), "call": "probe", "kind": "probe", "at": old},
            {"run": str(self.w.run_dir), "call": "T1", "kind": "dev", "at": old},
        ])
        self.assertEqual(self.take(self.w.run_dir, "T2", 1)[0], 3, "a regular waiter keeps its place")
        self.assertEqual(self.queued(), [("dev-x", "T1"), ("dev-x", "T2")])
        self.assertEqual(self.take(self.w.run_dir, "T1", 1)[0], None)

    def test_full_places_queue_calls_in_order_and_earlier_ones_go_first(self):
        a, b = self.run_dir("dev-a"), self.run_dir("dev-b")
        self.assertEqual(self.take(a, "T1", 1)[0], None, "a free place starts at once")
        code, text = self.take(a, "T2", 2)
        self.assertEqual(code, 3)
        self.assertIn("QUEUED=T2", text)
        self.assertIn("POSITION=1", text)
        self.assertIn("FAILURE=QUEUED", text)
        code, text = self.take(b, "R1", 2)
        self.assertIn("POSITION=2", text)
        self.assertEqual(self.take(b, "R1", 2)[1].count("POSITION=2"), 1, "asking again keeps its place")
        self.assertEqual(self.queued(), [("dev-a", "T2"), ("dev-b", "R1")])
        code, _ = self.take(b, "R1", 1)
        self.assertEqual(code, 3, "one free place goes to the call queued first")
        self.assertEqual(self.take(a, "T2", 1)[0], None)
        self.assertEqual(self.queued(), [("dev-b", "R1")])
        code, _ = self.take(a, "T3", 1)
        self.assertEqual(code, 3, "a new call does not jump the queue")
        self.assertEqual(self.queued(), [("dev-b", "R1"), ("dev-a", "T3")])

    def test_wait_hears_its_turn_and_stale_places_leave_the_queue(self):
        a, b = self.run_dir("dev-a"), self.run_dir("dev-b")
        self.take(a, "T1", 2)
        self.take(b, "R1", 2)
        with mock.patch.object(self.hd, "working_helpers", return_value=["x"]):
            self.assertIsNone(self.hd.queue_slot(b), "the place goes to the first in line")
            self.assertEqual(self.hd.queue_slot(a), "T1")
        offered = self.hd.read_json(self.hd.QUEUE, [])[0]
        self.assertIn("offered", offered)
        offered["offered"] = int(time.time()) - self.hd.OFFER_TTL - 1
        self.hd.write_json(self.hd.QUEUE, [offered, *self.hd.read_json(self.hd.QUEUE, [])[1:]])
        with mock.patch.object(self.hd, "working_helpers", return_value=["x"]):
            self.assertEqual(self.hd.queue_slot(b), "R1", "a place not taken in time passes on")
        self.hd.set_control(b, state="stopped")
        with self.hd.queue_lock():
            self.assertEqual(self.hd.queue_rows(), [], "a stopped run's calls leave the queue")

    def test_run_refuses_with_queued_and_starts_nothing(self):
        prompt = self.w.root / "p.md"
        prompt.write_text("do it")
        args = dict(run=str(self.w.run_dir), call="q", mode="read", card=None, effort=None, dir=str(self.w.repo),
                    prompt=str(prompt), schema=str(self.w.schema), title="Queued", agent="codex", model=None,
                    fallback=None, role=None)
        with mock.patch.object(self.hd, "working_helpers", return_value=["x", "y"]):
            text = self.direct("run", exit_code=3, **args)
        self.assertIn("FAILURE=QUEUED", text)
        self.assertFalse(self.hd.meta_path(self.w.run_dir, "q").exists())
        self.assertEqual(self.queued(), [("dev-x", "q")])
        with mock.patch.object(self.hd, "working_helpers", return_value=[]):
            self.direct("run", **args)
        self.assertTrue(self.hd.meta_path(self.w.run_dir, "q").exists())
        self.assertEqual(self.queued(), [])

    def test_working_helpers_counts_live_busy_helpers_in_every_registered_repo(self):
        prompt = self.w.root / "p.md"
        prompt.write_text("do it")
        self.limit.stop()
        self.direct("run", run=str(self.w.run_dir), call="a", mode="read", card=None, effort=None,
                    dir=str(self.w.repo), prompt=str(prompt), schema=str(self.w.schema), title=None,
                    agent="codex", model=None, fallback=None, role=None)
        self.limit.start()
        name = self.w.meta("a")["name"]
        self.w.patch(name, status="working")
        self.assertEqual(self.hd.working_helpers(), [f"{self.w.run_dir}/a"])
        self.w.patch(name, status="idle")
        self.assertEqual(self.hd.working_helpers(), [])


class Sweep(RunFixture):
    def setUp(self):
        super().setUp()
        self.hd.remember_repo(self.w.repo)
        global_path = mock.patch.object(self.hd.hd_format, "GLOBAL", self.hd.REPOS.parent)
        global_path.start()
        self.addCleanup(global_path.stop)
        self.wt_root = self.w.repo.parent / ".cc-dispatch-wt" / self.w.repo.name

    def git(self, *args, cwd=None):
        return subprocess.run(["git", "-C", str(cwd or self.w.repo), *GIT, *args],
                              check=True, capture_output=True, text=True).stdout.strip()

    def worktree(self, name, branch=None):
        path = self.wt_root / name
        self.git("worktree", "add", *(["-b", branch] if branch else ["--detach"]), str(path), "HEAD")
        return path.resolve()

    def plan(self):
        plan = self.hd.build_clean_plan(type("Args", (), {"kind": "orphans", "repo": [], "run": [], "topic": []})())
        return {**plan["kinds"]["orphans"], "plan": plan["plan"]}

    def by_target(self):
        return {Path(i["target"]).name: i for i in self.plan()["items"]}

    def test_lists_what_no_live_run_uses_and_keeps_active_runs(self):
        clean = self.worktree("test-old", branch="cc/old/T1")
        dirty = self.worktree("review-gone-r1")
        (dirty / "new.txt").write_text("work")
        ahead = self.worktree("dev-ahead")
        (ahead / "f.txt").write_text("x")
        self.git("add", "-A", cwd=ahead)
        self.git("commit", "-qm", "work", cwd=ahead)
        self.worktree("dev-x-spike")  # belongs to the running run dev-x
        (self.wt_root / "leftover").mkdir()
        (self.w.home / "h00aa11").mkdir(parents=True)
        items = self.by_target()
        self.assertEqual(set(items), {"test-old", "review-gone-r1", "dev-ahead", "leftover", "h00aa11"})
        self.assertTrue(items["test-old"]["safe"])
        self.assertEqual(items["test-old"]["branch"], "cc/old/T1")
        self.assertFalse(items["review-gone-r1"]["safe"])
        self.assertIn("未提交", items["review-gone-r1"]["why"])
        self.assertFalse(items["dev-ahead"]["safe"])
        self.assertIn("没进主分支", items["dev-ahead"]["why"])
        self.assertFalse(items["leftover"]["safe"])
        self.assertTrue(items["h00aa11"]["safe"])
        self.hd.set_control(self.w.run_dir, state="stopped")
        self.assertIn("dev-x-spike", self.by_target(), "a stopped run's worktrees are listed")

    def test_run_removes_safe_items_and_only_the_ask_items_named(self):
        clean = self.worktree("test-old", branch="cc/old/T1")
        dirty = self.worktree("review-gone-r1")
        (dirty / "new.txt").write_text("work")
        (self.wt_root / "leftover").mkdir()
        plan = self.plan()["plan"]
        text = self.direct("clean", clean_cmd="run", kind="orphans", plan=plan,
                           select=[self.by_target()["leftover"]["id"]])
        self.assertIn("REMOVED=2", text)
        self.assertFalse(clean.exists())
        self.assertFalse((self.wt_root / "leftover").exists())
        self.assertTrue(dirty.exists(), "an ASK item not named stays")
        self.assertNotIn("cc/old/T1", self.git("branch", "--list"))

    def test_run_refuses_a_changed_plan_and_unlisted_targets(self):
        self.worktree("test-old")
        plan = self.plan()["plan"]
        (self.w.home / "h00aa11").mkdir(parents=True)
        self.assertIn("FAILURE=PLAN_CHANGED", self.direct("clean", exit_code=3, clean_cmd="run", kind="orphans", plan=plan, select=[]))
        plan = self.plan()["plan"]
        text = self.direct("clean", exit_code=2, clean_cmd="run", kind="orphans", plan=plan, select=[str(self.w.repo)])
        self.assertIn("FAILURE=NOT_IN_PLAN", text)
        self.assertTrue((self.wt_root / "test-old").exists())

    def test_finished_runs_with_untidied_helpers_are_pointed_at_tidy(self):
        prompt = self.w.root / "p.md"
        prompt.write_text("do it")
        self.direct("run", run=str(self.w.run_dir), call="a", mode="read", card=None, effort=None,
                    dir=str(self.w.repo), prompt=str(prompt), schema=str(self.w.schema), title=None,
                    agent="codex", model=None, fallback=None, role=None)
        self.assertEqual(self.plan()["tidy"], [])
        state = self.hd.read_json(self.w.run_dir / "state.json", {})
        self.hd.write_json(self.w.run_dir / "state.json", {**state, "finished": int(time.time())})
        self.assertEqual(self.plan()["tidy"], [])  # still working: nothing tidy would take yet
        with mock.patch.object(self.hd, "observe", return_value={"state": "live", "status": "done", "turn": 1}):
            self.assertEqual(self.plan()["tidy"], [{"run": str(self.w.run_dir), "untidied": 1}])
            self.hd.write_json(self.w.run_dir / "state.json",
                               {**state, "finished": int(time.time()), "tasks": {"a": {"status": "in_progress"}}})
            self.assertEqual(self.plan()["tidy"], [])  # its only helper is held by an unmerged card


class Prompts(RunFixture):
    def test_trust_questions_are_confirmed_and_notices_dismissed(self):
        pressed = []
        with mock.patch.object(self.hd, "hc", side_effect=lambda *a: pressed.append(a)):
            self.assertTrue(self.hd.clear_prompts("h", "Do you trust the contents of this directory?"))
            self.assertTrue(self.hd.clear_prompts("h", "Auto is now the default agent mode  esc to dismiss"))
            self.assertFalse(self.hd.clear_prompts("h", "› type a message"))
        self.assertEqual(pressed, [("keys", "h", "enter"), ("keys", "h", "esc")])


class HelperCommits(RunFixture):
    def test_commits_a_writing_helper_made_are_counted(self):
        base = subprocess.run(["git", "-C", str(self.w.repo), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
        meta = {"mode": "write", "base": base, "dir": str(self.w.repo)}
        self.assertEqual(self.hd.helper_commits(meta), 0)
        subprocess.run(["git", "-C", str(self.w.repo), *GIT, "commit", "-q", "--allow-empty", "-m", "x"], check=True)
        self.assertEqual(self.hd.helper_commits(meta), 1)
        self.assertEqual(self.hd.helper_commits({**meta, "mode": "read"}), 0)

    def test_writing_helpers_are_told_not_to_commit(self):
        agent_dir = self.w.root / "agent"
        agent_dir.mkdir()
        task = self.hd.compose({"call": "a", "mode": "write", "dir": "/w", "report": "/r.json", "schema": "/s.json",
                                "agent_dir": str(agent_dir)}, "do it", 1)
        self.assertIn("不要 git commit", task.read_text())
