"""Call-level tidy uses isolated repositories, terminals and native session homes."""
import contextlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import unittest
from unittest import mock

import test_hd_purge_cmd as purge


class TidyCommands(unittest.TestCase):
    setUp = purge.PurgeCommands.setUp
    git = purge.PurgeCommands.git
    write = purge.PurgeCommands.write
    run_folder = purge.PurgeCommands.run_folder
    topic = purge.PurgeCommands.topic
    claude = purge.PurgeCommands.claude
    codex = purge.PurgeCommands.codex
    invoke = purge.PurgeCommands.invoke
    tree = purge.PurgeCommands.tree

    def helper(self, run, call="a", agent="codex", **extra):
        temporary = self.w.home / ("h" + run.name) / call
        meta = purge.PurgeCommands.helper(
            self, run, call, agent, **{"mode": "read", "round": 1, "parent": "t1",
                                     "dispatcher_agent": "claude", "schema": str(self.w.schema),
                                     "report": str(temporary / "report.json"),
                                     "workdir": str(temporary), **extra})
        self.write(run / "agents" / "tag", "h" + run.name + "\n")
        self.write(temporary / "report.json", {"status": "done"})
        self.write(Path(meta["agent_dir"]) / f"task-{meta['round']}.md", "task")
        self.write(Path(meta["agent_dir"]) / "events.jsonl", '{"ev":"dispatch"}\n')
        return meta

    def plan(self, run):
        plan = json.loads(self.invoke("clean", "plan", "--kind=tidy", "--run", run, "--json"))
        return {**plan["kinds"]["tidy"], "plan": plan["plan"]}

    def execute(self, run, plan=None, code=0, terminal=""):
        plan = plan or self.plan(run)
        return self.invoke("clean", "run", "--kind=tidy", "--run", run, "--plan", plan["plan"], code=code, terminal=terminal)

    def meta(self, run, call="a"):
        return self.hd.load(run, call)

    def worktree(self, name, branch=None):
        path = self.w.repo.parent / ".cc-dispatch-wt" / self.w.repo.name / "x" / name
        self.git("worktree", "add", "-q", *(("-b", branch) if branch else ("--detach",)), path)
        return path

    def test_a_run_in_a_folder_outside_git_tidies_without_snapshot_branch_or_worktree_steps(self):
        run = self.run_folder(title="Task")
        self.helper(run)
        shutil.rmtree(self.w.repo / ".git")
        plan = self.plan(run)
        self.assertEqual([item["call"] for item in plan["tidy"]], ["a"])
        output = self.execute(run, plan)
        self.assertIn("TIDIED_CALLS=a", output)
        self.assertNotIn("FAILED=", output)

    def test_a_folder_written_another_way_or_since_moved_still_tidies(self):
        run = self.run_folder(title="Task")
        moved = str(self.w.root / "old-place" / "repo" / ".cc-dispatch" / run.name / "agents" / "a")
        variants = {"moved": moved}
        upper = str(run / "agents" / "a").upper()
        if Path(upper).exists():  # a case-insensitive disk (macOS by default)
            variants["case"] = upper
        for how, written in variants.items():
            with self.subTest(how=how):
                meta = self.helper(run)
                self.write(Path(meta["agent_dir"]) / "meta.json", {**meta, "agent_dir": written})
                output = self.execute(run)
                self.assertIn("TIDIED_CALLS=a", output)
                self.assertEqual(self.meta(run)["agent_dir"], str(run / "agents" / "a"))
                self.assertTrue((run / "agents" / "a" / "report-r1.json").is_file())

    def test_metadata_naming_another_existing_call_folder_is_refused(self):
        run = self.run_folder(title="Task")
        meta = self.helper(run)
        other = self.helper(run, "b")
        self.write(Path(meta["agent_dir"]) / "meta.json", {**meta, "agent_dir": other["agent_dir"]})
        with self.assertRaises(SystemExit):
            self.hd.load(run, "a")

    def test_qualification_order_covers_all_keep_and_tidy_kinds(self):
        run = self.run_folder(archived=False, title="Task")
        tasks = {}
        for call, status in (("merged", "merged"), ("parked", "parked"), ("unmerged", "accepting"),
                             ("pending", "pending"), ("running", "running")):
            self.helper(run, call, mode="write")
            tasks[call] = {"status": status, "title": "Card " + call}
        tasks["working"] = tasks["lost"] = tasks["frozen"] = {"status": "merged"}
        self.helper(run, "read")
        self.helper(run, "write", mode="write")
        self.helper(run, "net", mode="net")
        self.helper(run, "working", mode="write", open=True)
        self.w.set_terminals({"helper-dev-x-working": {"state": "live", "status": "error"}})
        self.helper(run, "lost", open=True)
        self.helper(run, "frozen", frozen={"round": 1})
        self.helper(run, "handed-over", round=2, frozen={"round": 1})
        self.helper(run, "retry", retry={"round": 1, "key": "settled:1", "kind": "capacity"})
        self.helper(run, "network", net_down=1)
        self.write(run / "state.json", {"title": "Task", "tasks": tasks})
        plan = self.plan(run)
        self.assertEqual({item["call"]: item["kind"] for item in plan["tidy"]},
                         {"merged": "merged", "read": "read", "handed-over": "read"})
        self.assertEqual({item["call"]: item["reason"] for item in plan["keep"]}, {
            "working": "working", "lost": "lost", "frozen": "frozen", "retry": "working",
            "network": "working", "parked": "parked", "unmerged": "unmerged", "pending": "unmerged",
            "running": "unmerged", "write": "run_open", "net": "run_open"})
        self.assertEqual(plan["unmerged"], ["pending", "running", "unmerged"])
        self.assertEqual(next(item["title"] for item in plan["tidy"] if item["call"] == "merged"),
                         "Card merged")
        for status in ("working", "blocked", None):
            self.w.patch("helper-dev-x-working", status=status)
            self.assertEqual(next(item["reason"] for item in self.plan(run)["keep"]
                                  if item["call"] == "working"), "working")
        original = self.hd.observe
        with mock.patch.object(self.hd, "observe", side_effect=lambda meta: {
                "state": "unknown", "status": None, "turn": 0} if meta["call"] == "read" else original(meta)):
            self.assertEqual(next(item["reason"] for item in self.plan(run)["keep"]
                                  if item["call"] == "read"), "working")

    def test_nondev_write_and_net_require_finished_or_archived(self):
        for ending in ("finished", "archived"):
            with self.subTest(ending=ending):
                run = self.run_folder("test-" + ending, archived=False)
                for call in ("write", "net"):
                    self.helper(run, call, mode=call)
                self.assertEqual({item["reason"] for item in self.plan(run)["keep"]}, {"run_open"})
                if ending == "finished":
                    self.write(run / "state.json", {"finished": 1})
                else:
                    self.write(run / "archived", "1")
                self.assertEqual({item["kind"] for item in self.plan(run)["tidy"]}, {"run_finished"})
                self.assertIn("TIDIED=2", self.execute(run))

    def test_tidy_preserves_reports_history_and_unselected_resources_across_agents_and_rounds(self):
        wt = self.worktree("T1", "cc/x/T1")
        kept_wt = self.worktree("T2", "cc/x/T2")
        integration = self.worktree("integration", "cc/x/integration")
        run = self.run_folder(archived=False, integration="cc/x/integration", wt_root=str(wt.parent),
                              tasks={"T1": {"status": "merged", "branch": "cc/x/T1", "worktree": str(wt)},
                                     "T2": {"status": "accepting", "branch": "cc/x/T2", "worktree": str(kept_wt)}})
        meta = self.helper(run, "T1", mode="write", dir=str(wt), round=3, agent="agy",
                           agent_session="agy-current", claude_sessions=["claude-old", "shared"],
                           report_check="ok", open=True)
        self.helper(run, "T2", mode="write", dir=str(kept_wt), agent="claude", agent_session="shared")
        check = self.helper(run, "T2-check-r1", dir=str(kept_wt))
        directory = Path(meta["agent_dir"])
        temporary = Path(meta["report"]).parent
        self.write(temporary / "report.r1.json", {"round": 1})
        self.write(temporary / "report.r2.json", {"round": 2})
        first = self.write(directory / "report-r1.json", {"original": True})
        old_claude, shared = self.claude("claude-old"), self.claude("shared")
        unrelated = self.claude("purge-only")
        self.write(run / ".purge.json", {"sessions": [{"role": "helper", "agent": "claude", "id": "purge-only"}]})
        self.write(directory / "handoff" / "r1" / "handoff.json",
                   {"round": 1, "from": {"agent": "claude", "session": "claude-old"}})
        codex_old, db = self.codex("codex-old", str(directory / "task-2.md"))
        recovered, _ = self.codex("codex-recovered")
        self.write(directory / "handoff" / "r2" / "handoff.json", {
            "round": 2, "from": {"agent": "codex", "session": "codex-old", "rollouts": [str(codex_old)]}})
        meta["recovered"] = [{"round": 2, "session": "codex-recovered"}]
        self.hd.save(run, meta)
        agy = Path(os.environ["CC_HD_AGY_HOME"])
        agy_paths = []
        for sid in ("agy-current", "agy-discovered"):
            agy_paths.append(self.write(agy / "conversations" / f"{sid}.db", str(directory / "task-3.md")))
            agy_paths.append(self.write(agy / "brain" / sid / "notes", "native"))
        self.w.set_terminals({meta["name"]: {"address": "t-helper", "state": "live", "status": "done", "turn": 3}})
        meta["address"] = "t-helper"
        self.hd.save(run, meta)
        for call in ("T1", "T2"):
            for k in (1, 2):
                self.git("update-ref", f"refs/cc-dispatch/{run.name}/{call}/r{k}", "HEAD")
        before_first = first.read_bytes()
        plan = self.plan(run)
        row = next(item for item in plan["tidy"] if item["call"] == "T1")
        self.assertTrue(row["terminal"])
        self.assertTrue(all("sessions" not in item for item in plan["tidy"]))
        self.assertIsNone(next(item for item in plan["tidy"] if item["call"] == check["call"])["worktree"])
        self.assertIn("TIDIED=2", self.execute(run, plan))
        self.assertFalse(wt.exists())
        self.assertFalse(temporary.exists())
        for path in (old_claude, codex_old, recovered, *agy_paths):
            self.assertTrue(path.exists(), path)
        self.assertTrue(shared.exists())
        self.assertTrue(unrelated.exists())
        for path in (kept_wt, integration, self.w.repo):
            self.assertTrue(path.is_dir())
        self.assertTrue(Path(self.meta(run, "T2")["report"]).exists())
        self.assertEqual(first.read_bytes(), before_first)
        self.assertEqual(json.loads((directory / "report-r2.json").read_text()), {"round": 2})
        self.assertEqual(json.loads((directory / "report-r3.json").read_text()), {"status": "done"})
        self.assertTrue((directory / "task-3.md").exists())
        self.assertTrue((directory / "handoff" / "r1" / "handoff.json").exists())
        events = [json.loads(line) for line in (directory / "events.jsonl").read_text().splitlines()]
        self.assertEqual([entry["ev"] for entry in events], ["dispatch", "tidied"])
        tidy = self.meta(run, "T1")["tidied"]
        self.assertNotIn("sessions", tidy)
        self.assertEqual((tidy["kind"], tidy["worktree"], tidy["branch"]),
                         ("merged", str(wt), "cc/x/T1"))
        self.assertFalse(self.meta(run, "T1")["open"])
        self.assertEqual(self.meta(run, "T1")["report_check"], "ok")
        self.assertEqual(self.git("branch", "--list", "cc/x/T1").strip(), "")
        for branch in ("cc/x/T2", "cc/x/integration", self.base):
            self.assertTrue(self.git("branch", "--list", branch).strip())
        self.assertEqual(self.git("for-each-ref", "--format=%(refname)",
                                  f"refs/cc-dispatch/{run.name}/").split(),
                         [f"refs/cc-dispatch/{run.name}/T2/r1", f"refs/cc-dispatch/{run.name}/T2/r2"])
        with contextlib.closing(sqlite3.connect(db)) as con:
            self.assertEqual(con.execute("SELECT id FROM threads ORDER BY id").fetchall(),
                             [("codex-old",), ("codex-recovered",)])
        self.assertEqual(self.plan(run)["tidy"], [])

    def test_plan_is_stable_read_only_and_does_not_create_missing_tag(self):
        run = self.run_folder(archived=False)
        meta = self.helper(run, agent="claude", agent_session="claude-read")
        self.claude("claude-read")
        self.codex("task-thread", str(Path(meta["agent_dir"]) / "task-1.md"))
        (run / "agents" / "tag").unlink()
        before = self.tree()
        first, second = self.plan(run), self.plan(run)
        self.assertEqual(first, second)
        self.assertEqual(len(first["plan"]), 16)
        self.assertEqual(self.tree(), before)
        self.assertFalse((run / "agents" / "tag").exists())
        text = self.invoke("clean", "plan", "--kind=tidy", "--run", run)
        self.assertIn(f"PLAN={first['plan']}", text)
        self.assertIn("TIDY_CALL=a\tread\ta", text)
        self.assertEqual(self.tree(), before)

    def test_plan_and_run_never_look_up_native_sessions_even_with_wal_rows(self):
        run = self.run_folder()
        meta = self.helper(run)
        _, db = self.codex("checkpointed", str(Path(meta["agent_dir"]) / "task-1.md"))
        first = self.plan(run)
        with contextlib.closing(sqlite3.connect(db)) as con:
            con.execute("PRAGMA journal_mode=WAL")
            path = self.write(db.parent / "sessions" / "rollout-in-wal.jsonl",
                              {"type": "session_meta", "payload": {"id": "in-wal"}})
            con.execute("INSERT INTO threads VALUES (?, ?, ?, 2)",
                        ("in-wal", str(Path(meta["agent_dir"]) / "task-2.md"), str(path)))
            con.commit()
            before = self.tree()
            native = {path: path.read_bytes() for path in db.parent.rglob("*") if path.is_file()}
            with contextlib.ExitStack() as patches:
                for name in ("purge_preview_homes", "purge_helper_refs", "purge_agy_index",
                             "purge_lib", "helper_usage", "codex_rollouts"):
                    patches.enter_context(mock.patch.object(
                        self.hd, name, side_effect=AssertionError("tidy must not look up native sessions")))
                self.assertEqual(self.plan(run), first)
                self.assertEqual(self.tree(), before)
                self.execute(run, first)
            self.assertEqual({path: path.read_bytes() for path in native}, native)

    def test_home_alias_is_resolved_but_call_directory_symlink_is_protected(self):
        run = self.run_folder()
        meta = self.helper(run)
        alias = self.w.root / "hd-alias"
        alias.symlink_to(self.w.home, target_is_directory=True)
        with mock.patch.object(self.hd, "HOME", alias):
            plan = self.plan(run)
            self.assertEqual(plan["tidy"][0]["temp"], str(Path(meta["report"]).parent))
            self.execute(run, plan)
        self.assertFalse(Path(meta["report"]).parent.exists())
        self.assertTrue(alias.is_symlink())
        other = self.run_folder("test-symlink")
        meta = self.helper(other)
        temporary = Path(meta["report"]).parent
        outside = self.w.root / "external-temp"
        temporary.rename(outside)
        temporary.symlink_to(outside, target_is_directory=True)
        plan = self.plan(other)
        self.assertIsNone(plan["tidy"][0]["temp"])
        self.execute(other, plan)
        self.assertTrue(temporary.is_symlink())
        self.assertTrue((outside / "report.json").exists())

    def test_tidy_preserves_recorded_usage_and_native_logs(self):
        run = self.run_folder()
        meta = self.helper(run)
        rollout, _ = self.codex("usage", str(Path(meta["agent_dir"]) / "task-1.md"))
        with rollout.open("a") as stream:
            stream.write("\n" + json.dumps({
                "type": "event_msg", "payload": {"type": "token_count", "info": {
                    "total_token_usage": {"input_tokens": 120, "cached_input_tokens": 30, "output_tokens": 9}}}
            }) + "\n")
        expected = self.hd.helper_usage(meta)
        self.hd.event(meta, "codex", **expected)
        self.execute(run)
        self.assertTrue(rollout.exists())
        events = [json.loads(line) for line in (Path(meta["agent_dir"]) / "events.jsonl").read_text().splitlines()]
        snapshot = next(entry for entry in events if entry["ev"] == "codex")
        self.assertEqual(snapshot["tokens"], expected["tokens"])
        self.assertEqual(snapshot["sessions"], expected["sessions"])

    def test_changed_round_name_or_state_rejects_plan_without_mutation(self):
        run = self.run_folder(archived=False)
        meta = self.helper(run)
        for key, value in (("round", 2), ("name", "renamed"), ("mode", "write")):
            with self.subTest(key=key):
                self.hd.save(run, meta)
                plan = self.plan(run)
                self.hd.save(run, {**meta, key: value})
                before = self.tree()
                output = self.execute(run, plan, code=3)
                self.assertIn("FAILURE=PLAN_CHANGED", output)
                self.assertIn("PLAN=", output)
                self.assertEqual(self.tree(), before)
        self.assertFalse(any(command[0] in ("kill", "rm") for command in self.w.hc_state()["calls"]))

    def test_only_user_or_run_controller_can_execute_including_adoption(self):
        run = self.run_folder()
        self.helper(run)
        plan = self.plan(run)
        before = self.tree()
        with mock.patch.object(self.hd, "build_tidy_plan", side_effect=AssertionError("authorize first")):
            self.assertIn("FAILURE=NOT_MINE", self.execute(run, plan, code=3, terminal="another-agent"))
        self.assertEqual(self.tree(), before)
        self.write(run / "control.json", {"state": "running", "owner": "t-new"})
        output = self.execute(run, plan, code=3, terminal="t1")
        self.assertIn("FAILURE=NOT_MINE", output)
        self.assertIn("RUN_CONTROL=adopted", output)
        self.assertIn("clean request", output)
        self.assertIn("TIDIED=1", self.execute(run, plan, terminal="t-new"))
        second = self.run_folder("test-user")
        self.helper(second)
        self.assertIn("TIDIED=1", self.execute(second))

    def test_topic_holds_are_respected_without_repairing_state(self):
        run = self.run_folder(archived=False)
        self.helper(run)
        data = self.topic(runs=[run], archived=None)
        for key, failure in (("deleting", "TOPIC_DELETING"), ("stopping_at", "TOPIC_STOPPING"),
                             ("paused_at", "TOPIC_PAUSED")):
            with self.subTest(key=key):
                path = self.hd.topic_dir(self.w.repo, "old") / "topic.json"
                self.write(path, {**data, key: 1})
                plan = self.plan(run)
                before = self.tree()
                self.assertIn("FAILURE=" + failure, self.execute(run, plan, code=3))
                self.assertEqual(self.tree(), before)

    def test_worktree_and_branch_guards_protect_shared_integration_target_repo_and_symlinks(self):
        disposable = self.worktree("owned", "cc/x/owned")
        shared = self.worktree("shared", "cc/x/shared")
        integration = self.worktree("integration", "cc/x/integration")
        target = self.worktree("target", "cc/x/target")
        external = self.write(self.w.root / "external" / "kept", "kept").parent
        symlink = disposable.parent / "link"
        symlink.symlink_to(external, target_is_directory=True)
        paths = {"owned": disposable, "shared": shared, "integration": integration, "target": target,
                 "repo": self.w.repo, "external": external, "symlink": symlink}
        run = self.run_folder(archived=False, integration="cc/x/integration",
                              target={"path": str(target)}, base_branch=self.base,
                              tasks={call: {"status": "merged", "worktree": str(path),
                                            "branch": "cc/x/" + call if call != "repo" else self.base}
                                     for call, path in paths.items()})
        for call, path in paths.items():
            self.helper(run, call, mode="write", dir=str(path))
        self.helper(run, "keep-review", dir=str(shared), frozen={"round": 1})
        plan = self.plan(run)
        self.assertEqual([item["worktree"] for item in plan["tidy"] if item["worktree"]], [str(disposable)])
        self.assertEqual([item["branch"] for item in plan["tidy"] if item["branch"]], ["cc/x/owned"])
        self.execute(run, plan)
        self.assertFalse(disposable.exists())
        for call, path in paths.items():
            if call != "owned":
                self.assertTrue(path.exists(), call)
        self.assertTrue(symlink.is_symlink())

    def test_missing_registered_worktree_is_pruned_and_shard_branch_removed(self):
        wt = self.worktree("shard", "cc/x/shard")
        run = self.run_folder("test-shards", finished=1,
                              shards={"one": {"worktree": str(wt), "branch": "cc/x/shard"}})
        self.helper(run, "one", mode="write", dir=str(wt))
        shutil.rmtree(wt)
        plan = self.plan(run)
        self.assertEqual(plan["tidy"][0]["worktree"], str(wt))
        self.execute(run, plan)
        self.assertNotIn(str(wt), self.git("worktree", "list", "--porcelain"))
        self.assertFalse(self.git("branch", "--list", "cc/x/shard").strip())

    def test_a_worktree_of_a_repository_nested_in_the_runs_is_removed_from_that_repository(self):
        nested = self.w.repo / "inner"
        nested.mkdir()
        for args in (("init", "-q"), ("commit", "-q", "--allow-empty", "-m", "base")):
            subprocess.run(["git", "-C", str(nested), "-c", "user.email=t@t", "-c", "user.name=t", *args], check=True)
        wt = self.w.repo.parent / ".cc-dispatch-wt" / self.w.repo.name / "x" / "inner-card"
        subprocess.run(["git", "-C", str(nested), "worktree", "add", "-q", "-b", "cc/x/inner", str(wt)], check=True)
        run = self.run_folder("test-nested", finished=1,
                              shards={"one": {"worktree": str(wt), "branch": "cc/x/inner"}})
        self.helper(run, "one", mode="write", dir=str(wt))
        output = self.execute(run)
        self.assertNotIn("FAILED=", output)
        self.assertFalse(wt.exists())
        self.assertFalse(wt.parent.exists())  # the folder it leaves empty goes too
        listed = subprocess.run(["git", "-C", str(nested), "branch", "--list", "cc/x/inner"],
                                capture_output=True, text=True).stdout
        self.assertFalse(listed.strip())

    def test_worktrees_holding_unsaved_work_are_kept(self):
        dirty = self.worktree("dirty", "cc/x/dirty")
        (dirty / "new.txt").write_text("work")
        ahead = self.worktree("ahead")
        subprocess.run(["git", "-C", str(ahead), "-c", "user.email=t@t", "-c", "user.name=t",
                        "commit", "-q", "--allow-empty", "-m", "only here"], check=True)
        run = self.run_folder("test-unsaved", finished=1, shards={
            "one": {"worktree": str(dirty), "branch": "cc/x/dirty"}, "two": {"worktree": str(ahead)}})
        self.helper(run, "one", mode="write", dir=str(dirty))
        self.helper(run, "two", mode="write", dir=str(ahead))
        plan = self.plan(run)
        self.assertEqual(plan["tidy"], [])
        self.assertEqual({row["call"]: row["reason"] for row in plan["keep"]}, {"one": "unsaved", "two": "unsaved"})
        self.assertTrue(dirty.exists() and ahead.exists())

    def test_shared_sessions_in_kept_and_other_run_calls_are_never_deleted(self):
        run = self.run_folder(archived=False)
        self.helper(run, agent="claude", agent_session="same-run", claude_sessions=["other-run"])
        self.helper(run, "keep", agent="claude", agent_session="same-run", frozen={"round": 1})
        other = self.run_folder("test-other", archived=False)
        self.helper(other, agent="claude", agent_session="other-run")
        paths = [self.claude(sid) for sid in ("same-run", "other-run")]
        self.assertNotIn("sessions", self.plan(run)["tidy"][0])
        self.execute(run)
        self.assertTrue(all(path.exists() for path in paths))

    def test_stale_tidied_failure_can_retry_while_unindexed_rollouts_are_kept(self):
        run = self.run_folder()
        meta = self.helper(run, tidied={"at": 1}, tidy_failed=["session: interrupted"])
        rollout = self.write(self.w.root / "native" / "unusual.jsonl",
                             {"type": "session_meta", "payload": {"id": "recorded-rollout"}})
        old = self.write(self.w.root / "native" / "older.jsonl",
                         {"type": "session_meta", "payload": {"id": "handoff-rollout"}})
        meta["rollouts"] = [str(rollout)]
        self.hd.save(run, meta)
        self.write(Path(meta["agent_dir"]) / "handoff" / "r0" / "handoff.json",
                   {"round": 0, "from": {"agent": "codex", "rollouts": [str(old)]}})
        plan = self.plan(run)
        self.assertNotIn("sessions", plan["tidy"][0])
        self.execute(run, plan)
        self.assertTrue(rollout.exists())
        self.assertTrue(old.exists())
        self.assertIsNone(self.meta(run).get("tidy_failed"))
        self.assertNotIn("sessions", self.meta(run)["tidied"])

    def test_partial_temp_failure_retries_without_touching_native_sessions(self):
        wt = self.worktree("T1", "cc/x/T1")
        run = self.run_folder(tasks={"T1": {"status": "merged", "branch": "cc/x/T1", "worktree": str(wt)}})
        meta = self.helper(run, "T1", mode="write", dir=str(wt))
        temporary = Path(meta["report"]).parent
        arbitrary, db = self.codex("arbitrary", str(Path(meta["agent_dir"]) / "task-1.md"), arbitrary=True)
        native_claude = self.claude("also-kept")
        meta["claude_sessions"] = ["also-kept"]
        self.hd.save(run, meta)
        original = self.hd.purge_remove

        def fail_temporary(path):
            if Path(path) == temporary:
                raise OSError("fixture deletion failed")
            return original(path)

        with mock.patch.object(self.hd, "purge_remove", side_effect=fail_temporary):
            output = self.execute(run, code=3)
        self.assertIn("TIDY_PARTIAL=1", output)
        self.assertIn("FAILED=T1\ttemp:", output)
        self.assertIsNone(self.meta(run, "T1").get("tidied"))
        self.assertTrue(self.meta(run, "T1")["tidy_failed"])
        self.assertNotIn("sessions", self.meta(run, "T1")["tidy_pending"])
        self.assertNotIn("sessions_done", self.meta(run, "T1")["tidy_pending"])
        self.assertFalse(wt.exists())
        self.assertFalse(self.git("branch", "--list", "cc/x/T1").strip())
        self.assertTrue(native_claude.exists())
        self.assertTrue(arbitrary.exists())
        self.assertTrue(temporary.exists())
        with contextlib.closing(sqlite3.connect(db)) as con:
            self.assertEqual(con.execute("SELECT id FROM threads").fetchall(), [("arbitrary",)])
        plan = self.plan(run)
        self.assertNotIn("sessions", plan["tidy"][0])
        self.assertIn("TIDIED=1", self.execute(run, plan))
        self.assertTrue(arbitrary.exists())
        self.assertTrue(native_claude.exists())
        self.assertFalse(temporary.exists())
        self.assertEqual(self.meta(run, "T1")["tidied"]["worktree"], str(wt))
        self.assertEqual(self.meta(run, "T1")["tidied"]["branch"], "cc/x/T1")
        self.assertIsNone(self.meta(run, "T1").get("tidy_failed"))
        self.assertNotIn("tidy_pending", self.meta(run, "T1"))

    def test_report_copy_failure_keeps_temporary_reports_and_can_retry(self):
        run = self.run_folder()
        meta = self.helper(run)
        temporary = Path(meta["report"]).parent
        self.write(temporary / "report.r0.json", {"old": True})
        plan = self.plan(run)
        original = Path.write_bytes

        def fail_copy(path, content):
            if path.name.endswith(".tidy"):
                raise OSError("fixture report copy failed")
            return original(path, content)

        with mock.patch.object(Path, "write_bytes", new=fail_copy):
            self.assertIn("FAILED=a\treport:", self.execute(run, plan, code=3))
        self.assertTrue(temporary.exists())
        self.assertFalse((Path(meta["agent_dir"]) / "report-r0.json").exists())
        self.assertIsNone(self.meta(run).get("tidied"))
        self.execute(run)
        self.assertFalse(temporary.exists())
        self.assertEqual(json.loads((Path(meta["agent_dir"]) / "report-r0.json").read_text()), {"old": True})

    def test_terminal_must_be_confirmed_closed_before_deleting_anything(self):
        run = self.run_folder()
        meta = self.helper(run, open=True, agent="claude", agent_session="keep-until-closed")
        native = self.claude("keep-until-closed")
        self.w.set_terminals({meta["name"]: {"state": "live", "status": "idle"}})
        plan = self.plan(run)
        with mock.patch.object(self.hd, "close_terminal", return_value=True):
            self.assertIn("FAILED=a\tterminal:", self.execute(run, plan, code=3))
        self.assertTrue(native.exists())
        self.assertTrue(Path(meta["report"]).exists())
        self.assertTrue(self.meta(run)["open"])
        self.assertIsNone(self.meta(run).get("tidied"))
        self.execute(run)
        self.assertTrue(native.exists())

    def test_close_with_transient_unknown_observation_stays_retryable_instead_of_lost(self):
        run = self.run_folder()
        meta = self.helper(run, open=True)
        self.w.set_terminals({meta["name"]: {"state": "live", "status": "done"}})
        plan = self.plan(run)
        observe, close = self.hd.observe, self.hd.close_terminal
        uncertain = []

        def close_then_unknown(meta):
            result = close(meta)
            uncertain.append(True)
            return result

        def transient_observe(meta):
            if uncertain:
                uncertain.pop()
                return {"state": "unknown", "status": None, "turn": 0}
            return observe(meta)

        with mock.patch.object(self.hd, "observe", side_effect=transient_observe), mock.patch.object(
                self.hd, "close_terminal", side_effect=close_then_unknown):
            self.assertIn("TIDY_PARTIAL=1", self.execute(run, plan, code=3))
        self.assertTrue(self.meta(run)["tidy_failed"])
        self.assertEqual([item["call"] for item in self.plan(run)["tidy"]], ["a"])
        self.execute(run)
        self.assertTrue(self.meta(run)["tidied"])
        self.assertNotIn("lost", self.meta(run))

    def unmerged_run(self):
        run = self.run_folder(archived=False, title="Task title", tasks={"T1": {"status": "accepting"}})
        self.helper(run, "T1", mode="write")
        self.helper(run, "review")
        return run

    def test_user_notification_matches_contract_and_is_sent_only_to_controller(self):
        run = self.unmerged_run()
        self.w.patch("parent", status="idle")
        self.write(run / "control.json", {"state": "running", "owner": "t1"})
        self.topic(runs=[run], owner={"terminal": "another-owner", "agent": "codex"})
        plan = self.plan(run)
        self.assertEqual(plan["main"], {"address": "t1"})
        self.assertIn("NOTIFIED=t1", self.execute(run, plan))
        messages = self.w.hc_state()["terminals"]["parent"]["sent"]
        expected = (f"[cc-dispatch 面板] 用户整理了 Task「{run.name}」（{run}）。"
                    f"T1 已完成但改动还没合进集成分支：请按流程验收并合并，然后运行 python3 "
                    f"{Path(self.hd.__file__).resolve()} clean plan --kind=tidy --run {run} 查看，再用 clean run --kind=tidy --run {run} "
                    "--plan <PLAN> 整理它们。")
        self.assertEqual(messages, [expected])
        sends = [command for command in self.w.hc_state()["calls"] if command[0] == "send"]
        self.assertEqual(len(sends), 1)
        self.assertIn("--if", sends[0])

    def test_notification_unavailable_busy_wrong_program_and_draft_do_not_fail_tidy(self):
        for condition, expected in (("offline", "主 agent 不在线"), ("busy", "主 agent 正忙"),
                                    ("agent", "主 agent 不在线"), ("draft", "输入框有未发送文字")):
            with self.subTest(condition=condition):
                run = self.run_folder("dev-" + condition, archived=False, tasks={"T1": {"status": "pending"}})
                self.helper(run, "T1", mode="write")
                self.helper(run, "read")
                self.w.patch("parent", state="live", status="idle", argv=["claude"],
                             app="claude-code", screen="", styled="")
                if condition == "offline":
                    self.w.patch("parent", state="gone")
                elif condition == "busy":
                    self.w.patch("parent", status="working")
                elif condition == "agent":
                    self.w.patch("parent", argv=["codex"], app="codex")
                else:
                    self.w.patch("parent", screen="❯ unsent text", styled="\x1b[0m❯ unsent text")
                output = self.execute(run)
                self.assertIn("TIDIED=1", output)
                self.assertIn("NOTIFY=skipped\t", output)
                self.assertIn(expected, output)
                self.assertNotIn("TIDY_PARTIAL", output)
        self.assertFalse(any(command[0] == "send" for command in self.w.hc_state()["calls"]))

    def test_controller_execution_never_notifies_itself(self):
        run = self.unmerged_run()
        self.w.patch("parent", status="idle")
        output = self.execute(run, terminal="t1")
        self.assertNotIn("NOTIF", output)
        self.assertFalse(any(command[0] == "send" for command in self.w.hc_state()["calls"]))

    def test_tidied_calls_are_skipped_or_refused_and_status_preserves_report_verdict(self):
        run = self.run_folder(archived=False)
        meta = self.helper(run, report_check="ok")
        self.execute(run)
        before = self.tree()
        commands = [
            ("send", "--prompt", self.w.schema),
            ("handover", "--ask", "0"),
            ("freeze", "--ask", "0"),
            ("recover",),
            ("collect",),
            ("run", "--mode", "read", "--dir", self.w.repo, "--prompt", self.w.schema, "--schema", self.w.schema),
        ]
        for command in commands:
            with self.subTest(command=command[0]):
                output = self.invoke(command[0], "--run", run, "--call", "a", *command[1:], code=3)
                self.assertIn("FAILURE=TIDIED", output)
                self.assertIn("这个调用已整理，开新调用", output)
                self.assertEqual(self.tree(), before)
        self.assertIn("WAIT=nothing_running", self.invoke("wait", "--run", run, "--timeout", "0"))
        self.assertIn("WORKING=none", self.invoke("collect", "--run", run))
        self.assertIn("\ttidied\t", self.invoke("status", "--run", run))
        self.assertEqual(self.meta(run)["report_check"], "ok")
        self.assertFalse(Path(meta["report"]).parent.exists())

    def test_controls_and_handoff_keep_tidied_call_history_and_verdict(self):
        run = self.run_folder(archived=False)
        meta = self.helper(run, report_check="ok")
        self.execute(run)
        self.write(run / "control.json", {"state": "paused", "held": ["a"]})
        self.invoke("resume", "--run", run)
        self.invoke("pause", "--run", run)
        self.invoke("resume", "--run", run)
        self.invoke("stop", "--run", run, "--wait", "0")
        self.w.set_terminals({meta["name"]: {"state": "live", "status": "working", "address": "reused-name"}})
        self.invoke("cleanup", "--run", run, "--call", "a")
        self.assertEqual(self.w.hc_state()["terminals"][meta["name"]]["state"], "live")
        self.assertEqual(self.meta(run)["report_check"], "ok")
        rows = self.hd.call_rows(run)
        self.assertEqual((len(rows), rows[0]["state"], rows[0]["report"]), (1, "gone", "ok"))
        self.assertEqual(rows[0]["report_path"], str(Path(meta["agent_dir"]) / "report-r1.json"))
        summary = self.hd.run_summary(run, {meta["name"]: {"state": "live"}})
        self.assertEqual((summary["calls"], summary["live"], summary["lost"]), (1, 0, 0))
        self.assertFalse(Path(meta["report"]).parent.exists())
        self.assertFalse(any(command[0] == "send" and command[1] == meta["name"]
                             for command in self.w.hc_state()["calls"]))


if __name__ == "__main__":
    unittest.main()
