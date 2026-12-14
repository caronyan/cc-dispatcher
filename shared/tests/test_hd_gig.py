"""Temporary delegations use real temporary git repositories and fake terminals and agents."""
import json
import os
from pathlib import Path
import shutil
from unittest import mock

from test_hd_dispatch import git, module
from test_hd_run_control import RunFixture


class Gigs(RunFixture):
    workers = 4

    def setUp(self):
        super().setUp()
        for program in ("git", "sh"):
            (self.w.bin / program).symlink_to(shutil.which(program))
        env = mock.patch.dict(os.environ, PATH=str(self.w.bin))
        env.start()
        self.addCleanup(env.stop)
        self.repo = self.w.repo
        self.root = self.repo / ".cc-dispatch"
        self.topic = self.command("topic", "init", "--repo", self.repo, "--title", "核对")["TOPIC"]
        self.prompt = self.w.root / "prompt.md"
        self.prompt.write_text("核对结果")

    def data(self):
        return self.hd.load_topic(self.repo, self.topic)

    def start(self, *args, code=0):
        return self.command("gig", "start", "--dir", self.repo, "--title", "核对结果", *args, code=code)

    def dispatch(self, run, call="a", *, directory=None, code=0, agent="codex"):
        return self.command("run", "--run", run, "--call", call, "--agent", agent,
                            "--mode", "write" if directory else "read", "--dir", directory or self.repo,
                            "--prompt", self.prompt, "--schema", self.w.schema, "--title", "check", code=code)

    def topic_action(self, action, code=0):
        return self.command("topic", action, "--topic", self.topic, "--repo", self.repo,
                            HC_TERMINAL_ID="", code=code)

    def test_start_and_agent_preference(self):
        self.assertEqual((self.data()["gigs"], self.data()["next_gig"]), ({}, 1))
        for agent in ("claude", "agy"):
            shutil.copy(self.w.bin / "codex", self.w.bin / agent)
        result = self.start("--topic", self.topic)
        run = Path(result["RUN"])
        self.assertEqual(run.parent, self.root)
        self.assertRegex(run.name, r"^gig-\d{8}-\d{6}-[a-f0-9]{4}$")
        self.assertEqual(result, {"RUN": str(run), "TOPIC": self.topic, "GIG": "g1", "MODE": "read",
                                  "AGENT": "codex", "WORKTREE": "-", "SNAP": "-", "FAILURE": "none"})
        self.assertEqual(json.loads((run / "state.json").read_text()),
                         {"gig": "g1", "topic": self.topic, "mode": "read", "snapshot": None, "target": str(self.repo)})
        data = self.data()
        self.assertEqual((data["tasks"], data["next_gig"]), ({}, 2))
        self.assertIsInstance(data["gigs"]["g1"].pop("created_at"), float)
        self.assertEqual(data["gigs"]["g1"], {"title": "核对结果", "run": run.name, "terminal": "t1",
                                             "agent": "claude", "mode": "read",
                                             "finished_at": None, "summary_line": None})
        (self.w.bin / "codex").unlink()
        second = self.start("--topic", self.topic)
        self.assertEqual((second["GIG"], second["AGENT"]), ("g2", "claude"))
        self.dispatch(second["RUN"], agent="claude")
        (self.w.bin / "claude").unlink()
        self.assertEqual(self.start("--topic", self.topic)["AGENT"], "agy")
        (self.w.bin / "agy").unlink()
        before = self.files(self.root)
        self.assertEqual(self.start("--topic", self.topic, code=3)["FAILURE"], "NO_AGENT")
        self.assertEqual(self.files(self.root), before)
        self.assertEqual((self.repo / ".git/info/exclude").read_text().splitlines().count(".cc-dispatch/"), 1)

    def test_explicit_topic_still_requires_a_terminal_before_write_setup(self):
        before = self.files(self.repo)
        result = self.command("gig", "start", "--dir", self.repo, "--topic", self.topic,
                              "--title", "检查", "--mode", "write", HC_TERMINAL_ID="", code=3)
        self.assertEqual(result["FAILURE"], "NOT_IN_HERDR")
        self.assertEqual(self.files(self.repo), before)
        self.assertFalse(list(self.root.glob("gig-*")))
        self.assertFalse((self.repo.parent / ".cc-dispatch-wt").exists())

    def test_missing_ambiguous_and_finished_task_do_not_create_runs(self):
        before = self.files(self.root)
        self.assertEqual(self.start(code=3), {"FAILURE": "NO_TOPIC"})
        self.assertEqual(self.files(self.root), before)
        other = self.hd.new_topic_data("other", "其他", {"terminal": "t1"})
        data = self.data()
        data["owner"]["terminal"] = "t1"
        self.hd.save_topic(self.repo, self.topic, data)
        self.hd.save_topic(self.repo, "other", other)
        before = self.files(self.root)
        self.assertEqual(self.start(code=3), {"FAILURE": "NO_TOPIC",
                                              "CANDIDATES": ",".join(sorted([self.topic, "other"]))})
        self.assertEqual(self.files(self.root), before)
        self.assertFalse(list(self.root.glob("gig-*")))
        self.assertEqual(self.start("--topic", self.topic)["TOPIC"], self.topic)
        data = self.data()
        for item in (data, other):
            item["owner"]["terminal"] = None
            self.hd.save_topic(self.repo, item["id"], item)
        self.hd.set_control(self.w.run_dir, state="running", owner="t1")
        data["tasks"]["k1"] = {"run": self.w.run_dir.name, "finished_at": 1}
        self.hd.save_topic(self.repo, self.topic, data)
        self.assertEqual(self.start(code=3)["FAILURE"], "NO_TOPIC")

    def test_start_from_subdirectory_and_no_topic_in_new_repository(self):
        nested = self.repo / "src"
        nested.mkdir()
        cwd = Path.cwd()
        try:
            os.chdir(nested)
            result = self.command("gig", "start", "--topic", self.topic, "--title", "检查")
        finally:
            os.chdir(cwd)
        self.assertEqual(json.loads((Path(result["RUN"]) / "state.json").read_text())["target"], str(self.repo))
        other = self.w.root / "empty"
        git(self.w.root, "init", "-q", str(other))
        self.assertTrue((other / ".git").is_dir())
        result = self.command("gig", "start", "--dir", other, "--title", "检查", code=3)
        self.assertEqual(result["FAILURE"], "NO_TOPIC")
        self.assertFalse((other / ".cc-dispatch").exists())

    def check_conversation(self):
        result = self.start()
        self.assertEqual(result["TOPIC"], self.topic)
        run = Path(result["RUN"])
        self.dispatch(run)
        meta = self.hd.load(run, "a")
        defaults = json.loads(Path(os.environ["CC_HD_TABLE"]).read_text())["agents"]["codex"]
        self.assertEqual((meta["model"], meta["effort"], meta["role"]), (defaults["model"], defaults["effort"], None))
        self.assertEqual(meta["name"], "gig-a-check")
        self.w.patch(meta["name"], status="done")
        self.assertEqual(self.command("send", "--run", run, "--call", "a", "--prompt", self.prompt)["SENT"], "yes")
        Path(meta["report"]).write_text('{"status":"done"}')
        self.w.patch(meta["name"], status="done", turn=2)
        self.assertEqual(self.command("wait", "--run", run, "--timeout", 0)["WORKING"], "none")
        self.command("collect", "--run", run)
        self.command("cleanup", "--run", run)
        self.assertFalse(self.hd.load(run, "a")["open"])

    def test_task_controller_can_delegate_and_keep_the_original_task(self):
        self.command("topic", "start", "--topic", self.topic, "--run", self.w.run_dir, "--title", "正式任务")
        self.check_conversation()
        self.w.dispatch(mode="read")

    def test_topic_owner_can_delegate(self):
        self.command("topic", "takeover", "--topic", self.topic, "--repo", self.repo)
        self.check_conversation()
        self.hd.role_guard("t1", "owner")

    def test_only_global_limit_counts(self):
        run = Path(self.start("--topic", self.topic)["RUN"])
        state = json.loads((run / "state.json").read_text())
        self.hd.write_json(run / "state.json", {**state, "tasks": {"T1": {}}})
        for index in range(4):
            self.dispatch(run, f"T1-check-{index}")
        self.assertFalse((run / "asks.json").exists())
        other = self.start("--topic", self.topic)["RUN"]
        result = self.dispatch(other, code=3)
        self.assertEqual((result["FAILURE"], result["WORKING"]), ("QUEUED", "4"))
        self.command("gig", "finish", "--run", other, "--line", "不再等待")
        self.assertFalse(self.hd.queued_here(Path(other)))

    def test_holds_and_mismatched_binding(self):
        run = Path(self.start("--topic", self.topic)["RUN"])
        data = self.data()
        for field, reason in (("archived", "TOPIC_ARCHIVED"), ("paused_at", "TOPIC_PAUSED"),
                              ("stopping_at", "TOPIC_STOPPING"), ("deleting", "TOPIC_DELETING")):
            with self.subTest(field=field):
                self.hd.save_topic(self.repo, self.topic, {**data, field: 1})
                self.assertEqual(self.start("--topic", self.topic, code=3)["FAILURE"], reason)
                if field != "archived":
                    self.assertEqual(self.dispatch(run, code=3)["FAILURE"], reason)
        data["gigs"]["g1"]["run"] = "gig-other"
        self.hd.save_topic(self.repo, self.topic, data)
        self.assertEqual(self.dispatch(run, code=3)["FAILURE"], "TASK_TAKEN")
        self.assertEqual(self.command("gig", "finish", "--run", run, "--line", "结果", code=3)["FAILURE"], "TASK_TAKEN")
        self.assertFalse((run / "agents").exists())

    def test_topic_lifecycle_and_clean(self):
        run = Path(self.start("--topic", self.topic)["RUN"])
        self.assertEqual(self.hd.topic_runs(self.repo, self.data()), [run])
        self.assertEqual(self.topic_action("archive", code=3)["FAILURE"], "ARCHIVE_BLOCKED")
        self.topic_action("pause")
        self.assertEqual(self.hd.control(run)["state"], "paused")
        self.assertEqual(self.dispatch(run, code=3)["FAILURE"], "TOPIC_PAUSED")
        self.topic_action("resume")
        self.assertEqual(self.hd.control(run)["state"], "running")
        self.topic_action("stop")
        self.assertEqual(self.hd.control(run)["state"], "stopped")
        self.topic_action("archive")
        self.assertTrue((run / "archived").exists())
        self.topic_action("unarchive")
        self.assertFalse((run / "archived").exists())
        plan = self.w.hd("clean", "plan", "--kind=tidy", "--topic", self.topic, "--repo", self.repo, "--json")
        self.assertEqual(plan.returncode, 0, plan.stdout + plan.stderr)
        self.assertEqual(json.loads(plan.stdout)["kinds"]["tidy"]["run"], str(run))
        self.topic_action("archive")
        removed = self.w.clean("--topic", self.topic, HC_TERMINAL_ID="")
        self.assertEqual(removed.returncode, 0, removed.stdout + removed.stderr)
        self.assertFalse(run.exists())
        self.assertFalse((self.root / "topics" / self.topic).exists())

    def test_finish_during_topic_pause_allows_archived_cleanup(self):
        run = Path(self.start("--topic", self.topic)["RUN"])
        self.topic_action("pause")
        self.assertEqual(self.hd.control(run)["state"], "paused")
        self.assertIn(run.name, self.data()["paused_runs"])
        self.command("gig", "finish", "--run", run, "--line", "已核对")
        self.assertNotIn(run.name, self.data()["paused_runs"])
        self.topic_action("resume")
        self.assertEqual(self.hd.control(run)["state"], "running")
        self.topic_action("archive")
        plan = self.w.hd("clean", "plan", "--kind=archived", "--topic", self.topic, "--repo", self.repo, "--json")
        self.assertEqual(plan.returncode, 0, plan.stdout + plan.stderr)
        archived = json.loads(plan.stdout)["kinds"]["archived"]
        self.assertIn(run.name, [row["run"] for row in archived["runs"]])
        self.assertEqual(archived["blocked"], [])

    def test_write_snapshot_and_idempotent_finish(self):
        tracked = self.repo / "tracked"
        tracked.write_text("staged")
        git(self.repo, "add", "tracked")
        tracked.write_text("unstaged")
        (self.repo / "new").write_text("untracked")
        index = (self.repo / ".git/index").read_bytes()
        head = git(self.repo, "rev-parse", "HEAD")
        result = self.start("--topic", self.topic, "--mode", "write")
        run, tree = Path(result["RUN"]), Path(result["WORKTREE"])
        self.assertEqual(tree, self.repo.parent / ".cc-dispatch-wt" / self.repo.name / run.name / "w")
        self.assertEqual(git(tree, "rev-parse", "HEAD").strip(), result["SNAP"])
        self.assertEqual(git(tree, "branch", "--show-current").strip(), "")
        self.assertEqual(json.loads((run / "state.json").read_text())["snapshot"], result["SNAP"])
        self.assertFalse((tree / ".cc-dispatch").exists())
        self.assertEqual(((tree / "tracked").read_text(), (tree / "new").read_text()), ("unstaged", "untracked"))
        (tree / "tracked").write_text("discard")
        self.dispatch(run, "w", directory=tree)
        self.dispatch(run, "review")
        for name in ("w", "review"):
            Path(self.hd.load(run, name)["report"]).write_text('{"status":"done"}')
        finish = ("gig", "finish", "--run", run, "--line")
        expected = {"GIG": "g1", "FINISHED": "1", "FAILURE": "none"}
        self.assertEqual(self.command(*finish, "已核对"), expected)
        self.assertEqual(self.hd.control(run)["state"], "running")
        self.assertFalse(tree.exists())
        self.assertNotIn(str(tree), git(self.repo, "worktree", "list", "--porcelain"))
        self.assertEqual((self.repo / ".git/index").read_bytes(), index)
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), head)
        self.assertEqual((tracked.read_text(), (self.repo / "new").read_text()), ("unstaged", "untracked"))
        record = self.data()["gigs"]["g1"]
        self.assertEqual(record["summary_line"], "已核对")
        self.assertIsInstance(record["finished_at"], float)
        self.assertEqual(json.loads((run / "state.json").read_text())["finished"], record["finished_at"])
        for name in ("w", "review"):
            meta = self.hd.load(run, name)
            self.assertTrue(self.hd.is_tidied(meta))
            self.assertFalse(meta["open"])
            self.assertNotIn(meta["name"], self.w.hc_state()["terminals"])
            self.assertEqual((Path(meta["agent_dir"]) / "report-r1.json").read_text(), '{"status":"done"}')
            self.assertIn('"tidied"', (Path(meta["agent_dir"]) / "events.jsonl").read_text())
        before = self.files(self.root)
        self.assertEqual(self.command(*finish, "重复"), expected)
        self.assertEqual(self.files(self.root), before)

    def test_single_and_batch_handoff(self):
        run = Path(self.start("--topic", self.topic)["RUN"])
        self.dispatch(run)
        handoff = module("hd_handoff")
        self.assertNotIn("gig", handoff.SKILL_KINDS)
        pkg = self.command("handoff", "--run", run, "--no-notes")["HANDOFF"]
        self.assertEqual(handoff.read(Path(pkg))["skill"], "cc-herdr-dispatch-gig")
        self.command("resume", "--run", run)
        batch = self.command("handoff", "--all", "--repo", self.repo, "--notes", self.prompt)["BATCH"]
        self.assertIn("cc-herdr-dispatch-gig", (Path(batch) / "prompt.md").read_text())

    def test_finish_retries_after_terminal_close_failure(self):
        result = self.start("--topic", self.topic, "--mode", "write")
        run, tree = Path(result["RUN"]), Path(result["WORKTREE"])
        self.dispatch(run, "w", directory=tree)
        with mock.patch.object(self.hd, "close_terminal", return_value=False):
            self.direct("gig", gig_cmd="finish", run=str(run), line="结果", exit_code=3)
        self.assertTrue(tree.exists())
        self.assertTrue(self.hd.load(run, "w")["open"])
        self.assertIsNone(self.data()["gigs"]["g1"]["finished_at"])
        self.command("gig", "finish", "--run", run, "--line", "结果")
        self.assertFalse(tree.exists())
        self.assertTrue(self.hd.is_tidied(self.hd.load(run, "w")))

    def test_format_gate_precedes_both_commands(self):
        run = self.start("--topic", self.topic)["RUN"]
        self.hd.write_json(self.root / "format.json", {"format": self.hd.hd_format.LATEST + 1})
        before = self.files(self.root)
        self.assertEqual(self.start(code=3)["FAILURE"], "DATA_FORMAT_NEWER")
        self.assertEqual(self.start("--topic", self.topic, code=3)["FAILURE"], "DATA_FORMAT_NEWER")
        self.assertEqual(self.command("gig", "finish", "--run", run, "--line", "结果", code=3)["FAILURE"],
                         "DATA_FORMAT_NEWER")
        self.assertEqual(self.files(self.root), before)
