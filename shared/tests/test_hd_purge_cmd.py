"""Archived purge commands operate only on temporary repositories and native homes."""
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import unittest
from unittest import mock

from test_hd_dispatch import Env, HD, module


class PurgeEnv(Env):
    def env(self, **extra):
        return super().env(**{
            "HC_TERMINAL_ID": "",
            "CC_DISPATCH_REPOS": str(self.root / "registry" / "repos"),
            "CC_HD_AGY_HOME": str(self.root / "agy"),
            "CC_HD_CLAUDE_TMP": str(self.root / "claude-tmp"),
            **extra,
        })


class PurgeCommands(unittest.TestCase):
    def setUp(self):
        self.w = PurgeEnv()
        self.addCleanup(shutil.rmtree, self.w.root)
        patch = mock.patch.dict(os.environ, self.w.env())
        patch.start()
        self.addCleanup(patch.stop)
        self.hd = module()
        global_path = mock.patch.object(self.hd.hd_format, "GLOBAL", self.hd.REPOS.parent)
        global_path.start()
        self.addCleanup(global_path.stop)
        self.base = self.git("symbolic-ref", "--short", "HEAD").strip()

    def git(self, *args):
        result = subprocess.run(["git", "-C", str(self.w.repo), *map(str, args)],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def write(self, path, data):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(data, (dict, list)):
            path.write_text(json.dumps(data))
        elif isinstance(data, bytes):
            path.write_bytes(data)
        else:
            path.write_text(data)
        return path

    def run_folder(self, name="dev-x", archived=True, **state):
        run = self.w.repo / ".cc-dispatch" / name
        self.write(run / "state.json", {"run": name.split("-", 1)[-1], "base_branch": self.base, **state})
        if archived:
            self.write(run / "archived", "1\n")
        return run

    def topic(self, tid="old", runs=(), owner=None, archived=1):
        data = self.hd.new_topic_data(tid, "Topic " + tid, owner or {})
        data["archived"] = archived
        for run in runs:
            data["tasks"][run.name] = {"run": run.name, "finished_at": 1, "title": run.name}
        self.write(self.hd.topic_dir(self.w.repo, tid) / "topic.json", data)
        return data

    def helper(self, run, call="a", agent="codex", **extra):
        directory = run / "agents" / call
        meta = {"call": call, "agent_dir": str(directory), "agent": agent, "round": 2,
                "name": "helper-" + run.name + "-" + call, "open": False,
                "dir": str(self.w.repo), "claude_cwd": str(self.w.repo), **extra}
        self.write(directory / "meta.json", meta)
        return meta

    def claude(self, sid):
        root = Path(os.environ["CLAUDE_CONFIG_DIR"]) / "projects" / "project"
        path = self.write(root / f"{sid}.jsonl", "{}\n")
        self.write(root / sid / "tool-results" / "result.txt", "kept until purge")
        self.write(Path(os.environ["CC_HD_CLAUDE_TMP"]) / "project" / sid / "tasks" / "bg.txt", "bg")
        return path

    def codex(self, sid, task=None, arbitrary=False):
        home = Path(os.environ["CODEX_HOME"])
        rollout = self.write(home / "sessions" / ("unusual.jsonl" if arbitrary else f"rollout-{sid}.jsonl"),
                             {"type": "session_meta", "payload": {"id": sid}})
        db = home / "state_5.sqlite"
        with contextlib.closing(sqlite3.connect(db)) as con, con:
            con.execute("CREATE TABLE IF NOT EXISTS threads (id TEXT, first_user_message TEXT, rollout_path TEXT, created_at INT)")
            con.execute("INSERT INTO threads VALUES (?, ?, ?, 1)", (sid, task or "", str(rollout)))
        self.write(home / "session_index.jsonl", json.dumps({"id": sid}) + "\n")
        return rollout, db

    def invoke(self, *args, terminal="", code=0):
        output = io.StringIO()
        with mock.patch.dict(os.environ, HC_TERMINAL_ID=terminal), mock.patch.object(
                sys, "argv", [str(HD), *map(str, args)]), contextlib.redirect_stdout(output), \
                contextlib.redirect_stderr(output):
            try:
                self.hd.main()
                actual = 0
            except SystemExit as error:
                actual = error.code
        self.assertEqual(actual, code, output.getvalue())
        return output.getvalue()

    def plan(self, *selectors):
        plan = json.loads(self.invoke("clean", "plan", "--kind=archived", "--repo", self.w.repo, *selectors, "--json"))
        return {**plan["kinds"]["archived"], "plan": plan["plan"]}

    def execute(self, plan, *selectors, code=0):
        return self.invoke("clean", "run", "--kind=archived", "--repo", self.w.repo, *selectors, "--plan", plan["plan"], code=code)

    def tree(self):
        # fake_hc records read-only observations in hc.json; all actual purge resources are compared.
        return {str(path.relative_to(self.w.root)): path.read_bytes() if path.is_file() else None
                for path in self.w.root.rglob("*") if path != self.w.state}

    def test_plan_is_stable_read_only_and_includes_implicit_archives(self):
        run = self.run_folder()
        self.topic(runs=[run], owner={"agent": "claude", "session": "main"})
        self.claude("main")
        implicit = self.run_folder("test-implicit")
        self.run_folder("dev-active", archived=False)
        wt = self.w.repo.parent / ".cc-dispatch-wt" / self.w.repo.name / "x" / "T1"
        self.git("worktree", "add", "-q", "-b", "cc/x/T1", wt)
        self.write(wt / "change", "branch")
        subprocess.run(["git", "-C", str(wt), "add", "change"], check=True)
        subprocess.run(["git", "-C", str(wt), "-c", "user.email=t@t", "-c", "user.name=t",
                        "commit", "-qm", "branch"], check=True)
        self.write(self.w.repo / "base", "different base")
        self.git("add", "base")
        self.git("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "base")
        state = json.loads((run / "state.json").read_text())
        state["tasks"] = {"T1": {"branch": "cc/x/T1", "worktree": str(wt)}}
        self.write(run / "state.json", state)
        before = self.tree()
        refs = self.git("show-ref")
        first = self.plan()
        second = self.plan()
        self.assertEqual(first, second)
        self.assertEqual(self.tree(), before)
        self.assertEqual(self.git("show-ref"), refs)
        self.assertEqual(set(first), {"plan", "repos", "topics", "runs", "worktrees", "folders", "branches", "tabs",
                                     "spaces", "kept_windows", "sessions", "temp", "batches", "blocked"})
        self.assertEqual({row["run"] for row in first["runs"]}, {run.name, implicit.name})
        self.assertEqual(first["worktrees"], [str(wt)])
        self.assertEqual(first["branches"], [{"repo": str(self.w.repo), "branch": "cc/x/T1", "merged": False}])
        self.assertEqual(first["blocked"], [])

    def test_users_confirm_the_same_plan_and_agents_cannot_execute_any_delete_entry(self):
        run = self.run_folder()
        self.topic(runs=[run])
        plan = self.plan()
        before = self.tree()
        for command in (("clean", "run", "--kind=archived", "--plan", plan["plan"], "--repo", self.w.repo),
                        ("clean", "run", "--kind=archived", "--plan", plan["plan"], "--repo", self.w.repo, "--topic", "old"),
                        ("clean", "run", "--kind=archived", "--plan", plan["plan"], "--run", run)):
            with self.subTest(command=command), mock.patch.object(
                    self.hd, "build_purge_plan", side_effect=AssertionError("reject identity first")):
                self.assertIn("FAILURE=USER_ONLY", self.invoke(*command, terminal="t1", code=3))
                self.assertEqual(self.tree(), before)
        self.run_folder("dev-added")
        before = self.tree()
        text = self.execute(plan, code=3)
        self.assertIn("FAILURE=PLAN_CHANGED", text)
        self.assertIn("PLAN=", text)
        self.assertEqual(self.tree(), before)
        self.assertIn("FAILURE=PLAN_CHANGED", self.invoke(
            "clean", "run", "--kind=archived", "--repo", self.w.repo, "--topic", "old", "--plan", "outdated", code=3))

    def test_plan_does_not_create_wal_or_shm_files_in_native_homes(self):
        run = self.run_folder()
        self.topic(runs=[run])
        meta = self.helper(run)
        _, db = self.codex("wal-session", str(Path(meta["agent_dir"]) / "task-1.md"))
        with contextlib.closing(sqlite3.connect(db)) as con:
            con.execute("PRAGMA journal_mode=WAL")
        before = self.tree()
        plan = self.plan()
        self.assertEqual({item["id"] for item in plan["sessions"]["delete"]}, {"wal-session"})
        self.assertEqual(self.tree(), before)

    def test_plan_reads_current_wal_rows_without_touching_the_original_database(self):
        run = self.run_folder()
        self.topic(runs=[run])
        meta = self.helper(run)
        _, db = self.codex("checkpointed", str(Path(meta["agent_dir"]) / "task-1.md"))
        with contextlib.closing(sqlite3.connect(db)) as con:
            con.execute("PRAGMA journal_mode=WAL")
            log = self.write(db.parent / "sessions" / "rollout-in-wal.jsonl",
                             {"type": "session_meta", "payload": {"id": "in-wal"}})
            con.execute("INSERT INTO threads VALUES (?, ?, ?, 2)",
                        ("in-wal", str(Path(meta["agent_dir"]) / "task-2.md"), str(log)))
            con.commit()
            before = self.tree()
            plan = self.plan()
            self.assertEqual({item["id"] for item in plan["sessions"]["delete"]}, {"checkpointed", "in-wal"})
            self.assertEqual(self.tree(), before)

    def test_preflight_rejections_change_nothing(self):
        run = self.run_folder()
        self.topic(runs=[run])
        meta = self.helper(run)
        for condition in ("not archived", "paused", "stopping", "handoff", "working", "invalid metadata"):
            with self.subTest(condition=condition):
                self.write(run / "archived", "1")
                self.write(run / "control.json", {"state": "running"})
                self.write(Path(meta["agent_dir"]) / "meta.json", meta)
                self.w.set_terminals({meta["name"]: {"address": "t-helper", "state": "gone"}})
                if condition == "not archived":
                    (run / "archived").unlink()
                elif condition in ("paused", "stopping", "handoff"):
                    self.write(run / "control.json", {"state": condition})
                elif condition == "working":
                    self.w.patch(meta["name"], state="live", status="working")
                else:
                    self.write(Path(meta["agent_dir"]) / "meta.json", {**meta, "call": "foreign"})
                before = self.tree()
                plan = self.plan()
                self.assertTrue(plan["blocked"])
                self.assertIn("FAILURE=DELETE_BLOCKED", self.execute(plan, code=3))
                self.assertEqual(self.tree(), before)
                self.assertIsNone(json.loads((self.hd.topic_dir(self.w.repo, "old") / "topic.json").read_text())["deleting"])
        self.assertFalse(any(call[0] in ("kill", "rm") for call in self.w.hc_state()["calls"]))

    def test_run_removes_code_sessions_batches_snapshots_tags_mail_and_caches(self):
        run = self.run_folder()
        main_log = self.claude("exclusive-main")
        old_helper_log = self.claude("earlier-helper")
        self.w.patch("parent", argv=["/bin/zsh"], app=None, status="idle")
        data = self.topic(runs=[run], owner={"agent": "claude", "session": "exclusive-main", "terminal": "t1"})
        self.topic("active", archived=None)
        meta = self.helper(run, parent="t1", dispatcher_agent="claude", session="exclusive-main",
                           report=str(self.w.home / "htag" / "a" / "report.json"))
        self.write(Path(meta["report"]), {"status": "done"})
        self.write(run / "agents" / "tag", "htag\n")
        self.write(self.w.home / "hother" / "kept", "unrelated")
        self.write(Path(meta["agent_dir"]) / "handoff" / "r1" / "handoff.json", {
            "round": 1, "from": {"agent": "claude", "session": "earlier-helper"}})
        codex_log, db = self.codex("discovered-helper", str(Path(meta["agent_dir"]) / "task-1.md"))
        agy = Path(os.environ["CC_HD_AGY_HOME"])
        for sid in ("agy-old", "agy-new"):
            self.write(agy / "conversations" / f"{sid}.db",
                       str(Path(meta["agent_dir"]) / "task-1.md").encode())
            self.write(agy / "brain" / sid / "note", "native")
        wt_root = self.w.repo.parent / ".cc-dispatch-wt" / self.w.repo.name / "x"
        for branch, folder in (("cc/x/integration", "integration"), ("cc/x/T1", "T1")):
            self.git("worktree", "add", "-q", "-b", branch, wt_root / folder)
        state = json.loads((run / "state.json").read_text())
        state.update(wt_root=str(wt_root), integration="cc/x/integration",
                     tasks={"T1": {"worktree": str(wt_root / "T1"), "branch": "cc/x/T1"}})
        self.write(run / "state.json", state)
        self.git("branch", "cc/xy/keep")
        self.git("update-ref", "refs/cc-dispatch/dev-x/a/r1", "HEAD")
        self.git("update-ref", "refs/cc-dispatch/dev-xy/a/r1", "HEAD")
        handoffs = self.w.repo / ".cc-dispatch" / "handoffs"
        self.write(handoffs / "all" / "batch.json", {"runs": [{"run": run.name}], "topics": ["old"], "from": {}})
        self.write(handoffs / "mixed" / "batch.json", {
            "runs": [{"run": run.name}, {"run": "dev-keep"}], "topics": ["old", "active"], "from": {}})
        self.write(handoffs / "stops.json", [
            {"terminal": "old", "runs": [str(run)], "topics": ["old"]},
            {"terminal": "keep", "runs": [str(run), "dev-keep"], "topics": ["old"]}])
        messages = self.hd.MSG_DIR(self.w.repo)
        self.write(messages / "old.json", {"version": 0, "items": []})
        self.write(messages / "old.summary.json", {})
        self.write(messages / "old.outbox.json", {"events": [{
            "id": "queued", "at": 1, "op": "notice", "to": "active", "from": {"topic": "old"},
            "text": "deliver before removal", "refs": [], "reason": "approval"}]})
        self.write(self.w.home / ".panel-stats.json", {"logs": {str(main_log): {}, str(codex_log): {}, "kept": {}}})
        self.write(self.w.home / ".panel-bg.json", {
            "logs": {str(old_helper_log): {}, "kept": {}}, "resolved": {f"claude|{run}": "main", "else": "keep"},
            "packages": {str(run / "handoff" / "1" / "handoff.json"): {}}})
        self.write(self.w.repo / ".cc-dispatch" / ".retro-reviewed.json", {run.name: "retro", "kept": "retro"})
        plan = self.plan("--topic", "old")
        self.assertEqual(len(plan["sessions"]["delete"]), 5)
        self.assertEqual(set(plan["batches"]["delete"]), {str(handoffs / "all")})
        self.assertEqual(set(plan["batches"]["trim"]), {str(handoffs / "mixed")})
        output = self.execute(plan, "--topic", "old")
        self.assertIn("DELETED_TOPICS=1", output)
        self.assertIn("DELETED_RUNS=1", output)
        self.assertIn("WORKTREES=2", output)
        self.assertIn("BRANCHES=2", output)
        self.assertFalse(run.exists())
        self.assertFalse(self.hd.topic_dir(self.w.repo, "old").exists())
        self.assertFalse(wt_root.exists())
        self.assertFalse((self.w.home / "htag").exists())
        self.assertTrue((self.w.home / "hother").exists())
        self.assertFalse(main_log.exists())
        self.assertFalse(old_helper_log.exists())
        self.assertFalse(codex_log.exists())
        self.assertEqual(list((agy / "conversations").glob("*")), [])
        self.assertFalse((handoffs / "all").exists())
        self.assertEqual(json.loads((handoffs / "mixed" / "batch.json").read_text())["runs"], [{"run": "dev-keep"}])
        self.assertEqual(len(json.loads((handoffs / "stops.json").read_text())), 1)
        self.assertEqual(list(messages.glob("old*")), [])
        self.assertEqual(json.loads((messages / "active.json").read_text())["items"][0]["text"], "deliver before removal")
        self.assertEqual(json.loads((self.w.home / ".panel-stats.json").read_text())["logs"], {"kept": {}})
        self.assertEqual(json.loads((self.w.home / ".panel-bg.json").read_text())["logs"], {"kept": {}})
        self.assertEqual(self.git("for-each-ref", "--format=%(refname)", "refs/cc-dispatch/").split(),
                         ["refs/cc-dispatch/dev-xy/a/r1"])
        self.assertEqual(self.git("branch", "--list", "cc/x/*").strip(), "")
        self.assertTrue(self.git("branch", "--list", "cc/xy/keep").strip())
        with contextlib.closing(sqlite3.connect(db)) as con:
            self.assertEqual(con.execute("SELECT * FROM threads").fetchall(), [])
        self.assertEqual(data["tasks"][run.name]["run"], "dev-x")

    def test_worktree_scope_protects_main_target_and_external_directories(self):
        external = self.w.root / "external"
        self.write(external / "kept", "keep")
        target = self.w.repo.parent / ".cc-dispatch-wt" / self.w.repo.name / "shared-target"
        self.git("worktree", "add", "-q", "--detach", target)
        disposable = target.parent / "test-x" / "one"
        self.git("worktree", "add", "-q", "--detach", disposable)
        run = self.run_folder("test-x", target={"path": str(target)},
                              shards={"one": {"worktree": str(disposable)},
                                      "main": {"worktree": str(self.w.repo)},
                                      "external": {"worktree": str(external)},
                                      "target": {"worktree": str(target)}})
        self.helper(run, dir=str(target))
        plan = self.plan("--run", run)
        self.assertEqual(plan["worktrees"], [str(disposable)])
        self.execute(plan, "--run", run)
        self.assertTrue(target.is_dir())
        self.assertTrue((external / "kept").is_file())
        self.assertTrue((self.w.repo / ".git").exists())
        protected_parent = target.parent / "plain-target"
        nested = protected_parent / "shard"
        self.git("worktree", "add", "-q", "--detach", nested)
        run = self.run_folder("test-nested", target={"path": str(protected_parent)},
                              shards={"one": {"worktree": str(nested)}})
        self.execute(self.plan("--run", run), "--run", run)
        self.assertTrue(protected_parent.is_dir())
        self.assertEqual(list(protected_parent.iterdir()), [])

    def test_run_folder_goes_whole_and_stale_leftovers_are_skipped_without_holding_the_topic(self):
        root = self.w.repo.parent / ".cc-dispatch-wt" / self.w.repo.name
        folder = root / "x"
        unrecorded = folder / "CLOSE-integrated"
        self.git("worktree", "add", "-q", "-b", "cc/x/CLOSE-integrated", unrecorded)
        self.write(folder / "plain-copy" / "notes.md", "a copy whose .git is gone")
        (folder / "link").symlink_to(self.w.repo)
        elsewhere = root / "someone-else"
        self.git("worktree", "add", "-q", "-b", "cc/x/held", elsewhere)
        recorded = folder / "gone"
        run = self.run_folder("dev-x", tasks={"T1": {"worktree": str(recorded)}, "T2": {"worktree": str(folder / "plain-copy")}})
        self.topic("old", runs=[run])
        plan = self.plan("--topic", "old")
        self.assertEqual(plan["folders"], [str(folder)])
        self.assertIn(str(unrecorded), plan["worktrees"])
        self.assertIn(str(folder / "plain-copy"), plan["worktrees"])
        self.assertEqual({b["branch"] for b in plan["branches"]}, {"cc/x/CLOSE-integrated", "cc/x/held"})
        out = self.execute(plan, "--topic", "old")
        self.assertNotIn("FAILED=", out)
        self.assertIn("SKIPPED=WORKTREE\t" + str(folder / "plain-copy"), out)
        self.assertIn("SKIPPED=BRANCH\tcc/x/held", out)
        self.assertFalse(folder.exists())
        self.assertTrue(self.w.repo.is_dir() and (self.w.repo / ".git").exists())
        self.assertTrue(elsewhere.is_dir())
        self.assertFalse(run.exists())
        self.assertFalse(self.hd.topic_dir(self.w.repo, "old").exists())
        self.assertEqual(self.git("branch", "--list", "cc/x/*").split(), ["+", "cc/x/held"])
        self.assertNotIn(str(unrecorded), self.git("worktree", "list"))

    def test_the_topics_own_tabs_and_spaces_close_and_anything_shared_or_busy_stays_open(self):
        def term(address, status="idle"):
            return {address: {"address": address, "status": status, "app": "claude-code", "argv": ["claude"],
                              "cwd": str(self.w.repo)}}
        for address, status in (("t-own", "idle"), ("t-task", "done"), ("t-shared", "idle"), ("t-busy", "working"),
                                ("t-mixed", "idle"), ("t-other", "idle"), ("t-live", "idle")):
            self.w.set_terminals(term(address, status))
        data = self.topic("old", owner={"terminal": "t-own", "agent": "claude", "session": "s-own", "space": "s-old"})
        for key, terminal in (("k1", "t-task"), ("k2", "t-shared"), ("k3", "t-busy"), ("k4", "t-mixed")):
            data["tasks"][key] = {"title": key, "finished_at": 1, "agent": "claude", "session": f"s-{key}",
                                  "terminal": terminal}
        self.write(self.hd.topic_dir(self.w.repo, "old") / "topic.json", data)
        self.topic("live", archived=None, owner={"terminal": "t-shared", "agent": "claude", "session": "s-live",
                                                  "space": "s-kept"})
        tab = lambda tid, *terminals: {"id": tid, "name": tid, "terminals": [{"terminal": t} for t in terminals]}
        layout = {"spaces": [
            {"id": "s-old", "name": "old", "machine": None, "tabs": [tab("tab-own", "t-own")]},
            {"id": "s-main", "name": "main", "machine": None, "tabs": [
                tab("tab-task", "t-task"), tab("tab-busy", "t-busy"), tab("tab-mixed", "t-mixed", "t-other")]},
            {"id": "s-kept", "name": "kept", "machine": None, "tabs": [tab("tab-shared", "t-shared")]},
            {"id": "s-far", "name": "far", "machine": "vps", "tabs": [tab("tab-far", "t-own")]}]}
        herdr = self.w.root / "herdr.json"
        self.write(herdr, layout)
        plan = self.plan("--topic", "old")
        self.assertEqual([space["id"] for space in plan["spaces"]], ["s-old"])
        self.assertEqual([item["id"] for item in plan["tabs"]], ["tab-task"])
        kept = {item["where"]: item["reason"] for item in plan["kept_windows"]}
        self.assertEqual(kept, {"main / tab-busy": "终端 t-busy 还在工作",
                                "main / tab-mixed": "标签页里还有别的终端 t-other",
                                "kept / tab-shared": "终端 t-shared 还被Topic「Topic live」 用着"})
        self.assertIn("s-own", {item["id"] for item in plan["sessions"]["delete"]})
        self.assertIn("s-k1", {item["id"] for item in plan["sessions"]["delete"]})
        self.assertNotIn("s-k3", {item["id"] for item in plan["sessions"]["delete"]})
        output = self.execute(plan, "--topic", "old")
        self.assertIn("SPACES=1", output)
        self.assertIn("TABS=1", output)
        after = json.loads(herdr.read_text())
        self.assertEqual(after["done"], [["space.close", {"id": "s-old", "confirmed": True}],
                                         ["tab.close", {"id": "tab-task", "confirmed": True}]])
        self.assertEqual([space["id"] for space in after["spaces"]], ["s-main", "s-kept", "s-far"])
        herdr.unlink()
        self.topic("again", owner={"terminal": "t-live", "agent": "claude", "session": "s-again"})
        plan = self.plan("--topic", "again")
        self.assertEqual(plan["kept_windows"], [{"where": "全部", "reason": "读不到窗口里的空间和标签页"}])
        self.assertEqual(plan["blocked"], [])

    def test_paths_and_branches_another_run_still_names_block_the_deletion(self):
        root = self.w.repo.parent / ".cc-dispatch-wt" / self.w.repo.name
        shared = root / "x" / "CLOSE-combined-source"
        self.git("worktree", "add", "-q", "-b", "cc/x/CLOSE-combined-source", shared)
        old = self.run_folder("dev-x")
        self.write(old / "owner" / "record.json", {"kept": True})
        self.topic("old", runs=[old])
        live = self.run_folder("dev-later", archived=False, tasks={"T8": {"worktree": str(shared)}})
        self.write(live / "run.sh", f"cat {old}/owner/record.json\n")
        plan = self.plan("--topic", "old")
        self.assertIn(f"{shared}: 还被运行 dev-later 用着", plan["blocked"])
        self.assertIn(f"{old}: 还被运行 dev-later 用着", plan["blocked"])
        self.execute(plan, "--topic", "old", code=3)
        self.assertTrue(shared.is_dir() and (old / "owner" / "record.json").is_file())
        (live / "run.sh").unlink()
        self.write(live / "state.json", {"run": "later"})
        plan = self.plan("--topic", "old")
        self.assertEqual(plan["blocked"], [])

    def test_all_outboxes_flush_before_any_deleted_topics_mailbox_is_removed(self):
        self.topic("first")
        self.topic("second")
        messages = self.hd.MSG_DIR(self.w.repo)
        for source, target in (("first", "second"), ("second", "first")):
            self.write(messages / f"{source}.outbox.json", {"events": [{
                "id": "approval-" + source, "op": "notice", "to": target, "at": 1,
                "from": {"topic": source}, "reason": "approval", "text": "receipt", "refs": []}]})
        plan = self.plan()
        self.execute(plan)
        self.assertEqual(list(messages.glob("*.json")), [])

    def test_shared_main_sessions_in_other_repos_tasks_and_finished_runs_are_kept(self):
        run = self.run_folder()
        self.topic(runs=[run], owner={"agent": "claude", "session": "shared-topic"})
        self.helper(run, dispatcher_agent="claude", session="shared-run")
        topic_log, run_log = self.claude("shared-topic"), self.claude("shared-run")
        other = self.w.root / "other-repo"
        module("hd_format").write_latest(other)
        self.write(other / ".cc-dispatch" / "topics" / "other" / "topic.json", {
            "title": "Other Topic", "archived": None, "tasks": {"k1": {"agent": "claude", "session": "shared-topic"}}})
        directory = other / ".cc-dispatch" / "dev-finished"
        self.write(directory / "state.json", {"finished": 1})
        self.write(directory / "agents" / "a" / "meta.json", {
            "call": "a", "agent_dir": str(directory / "agents" / "a"),
            "dispatcher_agent": "claude", "session": "shared-run"})
        self.write(self.hd.REPOS, str(other) + "\n")
        plan = self.plan("--topic", "old")
        kept = {item["id"]: item["reason"] for item in plan["sessions"]["keep"]}
        self.assertIn("Other Topic", kept["shared-topic"])
        self.assertIn("dev-finished", kept["shared-run"])
        self.execute(plan, "--topic", "old")
        self.assertTrue(topic_log.exists())
        self.assertTrue(run_log.exists())

    def test_single_bound_run_excludes_the_topic_owner_session(self):
        run = self.run_folder()
        data = self.topic(runs=[run], owner={"agent": "claude", "session": "owner"})
        data["tasks"][run.name].update(agent="codex", session="task-main")
        self.write(self.hd.topic_dir(self.w.repo, "old") / "topic.json", data)
        plan = self.plan("--run", run)
        self.assertEqual({item["id"] for item in plan["sessions"]["keep"]}, {"task-main"})
        self.assertEqual(plan["sessions"]["delete"], [])

    def test_topic_purge_includes_two_owner_sessions_and_run_purge_excludes_them(self):
        self.topic(archived=None)
        self.w.set_terminals({
            "next": {"address": "t2", "status": "idle", "argv": ["claude"]},
            "last": {"address": "t3", "status": "idle", "argv": ["claude"]},
        })
        for terminal, session in (("t2", "owner-first"), ("t3", "owner-second")):
            self.claude(session)
            with mock.patch.dict(os.environ, CLAUDE_CODE_SESSION_ID=session):
                self.invoke("topic", "takeover", "--repo", self.w.repo, "--topic", "old", "--force", terminal=terminal)
        run = self.run_folder(finished=1)
        data = self.hd.load_topic(self.w.repo, "old")
        self.assertEqual([entry["to"]["session"] for entry in data["owner_changes"]], ["owner-first", "owner-second"])
        data["tasks"]["k1"] = {"run": run.name, "finished_at": 1, "agent": "codex", "session": "task-main"}
        data["archived"] = 1
        self.hd.save_topic(self.w.repo, "old", data)
        plan = self.plan("--topic", "old")
        sessions = {item["id"] for group in plan["sessions"].values() for item in group}
        self.assertTrue({"owner-first", "owner-second"}.issubset(sessions))
        plan = self.plan("--run", run)
        sessions = {item["id"] for group in plan["sessions"].values() for item in group}
        self.assertEqual(sessions, {"task-main"})

    def test_main_terminal_liveness_keeps_live_and_unknown_but_allows_shell_or_gone(self):
        run = self.run_folder()
        self.topic(runs=[run])
        self.helper(run, mains=[
            {"agent": "claude", "session": sid, "terminal": terminal}
            for sid, terminal in (("live", "t1"), ("unknown", "unknown"),
                                  ("shell", "shell"), ("gone", "gone"))])
        for sid in ("live", "unknown", "shell", "gone"):
            self.claude(sid)
        real = self.hd.purge_terminal
        self.w.set_terminals({"shell": {"address": "shell", "argv": ["zsh"], "status": "idle"}})
        with mock.patch.object(self.hd, "purge_terminal",
                               side_effect=lambda terminal: None if terminal == "unknown" else real(terminal)):
            plan = self.plan()
        kept = {item["id"]: item["reason"] for item in plan["sessions"]["keep"]}
        self.assertEqual(set(kept), {"live", "unknown"})
        self.assertIn("终端 t1 还开着", kept["live"])
        self.assertEqual(kept["unknown"], "无法确认终端已关闭")
        self.assertEqual({item["id"] for item in plan["sessions"]["delete"]}, {"shell", "gone"})

    def test_partial_failure_continues_and_retains_discovery_for_retry_after_sqlite_rows_are_gone(self):
        first, second = self.run_folder(), self.run_folder("dev-second")
        self.topic(runs=[first, second])
        meta = self.helper(first)
        bad, db = self.codex("failed-helper", str(Path(meta["agent_dir"]) / "task-1.md"), arbitrary=True)
        good = self.claude("other-main")
        self.helper(second, dispatcher_agent="claude", session="other-main")
        lib = self.hd.purge_lib()
        real = lib._delete_path

        def refuse(path, result):
            if path == bad:
                result["failed"].append((str(path), "fixture permission denied"))
            else:
                real(path, result)

        plan = self.plan("--topic", "old")
        with mock.patch.object(self.hd, "purge_lib", return_value=lib), \
                mock.patch.object(lib, "_delete_path", side_effect=refuse):
            output = self.execute(plan, "--topic", "old", code=3)
        self.assertIn("FAILURE=PURGE_PARTIAL", output)
        self.assertIn("FAILED=SESSION\t" + str(bad), output)
        self.assertTrue(first.exists())
        self.assertFalse(second.exists())
        self.assertFalse(good.exists())
        self.assertTrue(bad.exists())
        topic = json.loads((self.hd.topic_dir(self.w.repo, "old") / "topic.json").read_text())
        self.assertIsNotNone(topic["deleting"])
        with contextlib.closing(sqlite3.connect(db)) as con:
            self.assertEqual(con.execute("SELECT * FROM threads").fetchall(), [])
        retry = self.plan("--topic", "old")
        self.assertIn(str(bad), next(item["files"] for item in retry["sessions"]["delete"]
                                     if item["id"] == "failed-helper"))
        self.execute(retry, "--topic", "old")
        self.assertFalse(first.exists())
        self.assertFalse(bad.exists())
        self.assertFalse(self.hd.topic_dir(self.w.repo, "old").exists())

    def test_purge_and_delete_remove_all_rounds_of_native_sessions_after_tidy(self):
        for command in ("purge", "delete"):
            with self.subTest(command=command):
                run = self.run_folder("dev-tidied-" + command)
                temporary = self.w.home / ("h" + run.name) / "a"
                meta = self.helper(
                    run, agent="claude", round=3, mode="read", parent="t1", dispatcher_agent="claude",
                    schema=str(self.w.schema), report=str(temporary / "report.json"),
                    workdir=str(temporary), agent_session=command + "-claude-current",
                    claude_sessions=[command + "-claude-old"],
                    recovered=[{"round": 1, "session": command + "-codex-recovered"}])
                directory = Path(meta["agent_dir"])
                for k in (1, 2, 3):
                    self.write(directory / f"task-{k}.md", "task")
                self.write(temporary / "report.json", {"status": "done"})
                claude_paths = [self.claude(command + "-claude-" + suffix) for suffix in ("old", "current")]
                codex_old, db = self.codex(command + "-codex-old", str(directory / "task-1.md"))
                codex_recovered, _ = self.codex(command + "-codex-recovered", arbitrary=True)
                codex_discovered, _ = self.codex(command + "-codex-discovered", str(directory / "task-2.md"))
                unindexed = self.write(self.w.root / "unindexed" / f"{command}.jsonl", {
                    "type": "session_meta", "payload": {"id": command + "-codex-unindexed"}})
                handoff_log = self.write(self.w.root / "unindexed" / f"{command}-handoff.jsonl", {
                    "type": "session_meta", "payload": {"id": command + "-codex-handoff"}})
                meta["rollouts"] = [str(unindexed)]
                self.hd.save(run, meta)
                self.write(directory / "handoff" / "r1" / "handoff.json", {
                    "round": 1, "from": {"agent": "codex", "session": command + "-codex-old",
                                        "rollouts": [str(codex_old), str(handoff_log)]}})
                self.write(directory / "handoff" / "r2" / "handoff.json", {
                    "round": 2, "from": {"agent": "claude", "session": command + "-claude-old"}})
                agy_id = command + "-agy-old"
                agy = Path(os.environ["CC_HD_AGY_HOME"])
                agy_paths = [
                    self.write(agy / "conversations" / f"{agy_id}.db", str(directory / "task-1.md")),
                    self.write(agy / "brain" / agy_id / "notes", "native"),
                ]
                codex_ids = [command + "-codex-" + suffix for suffix in
                             ("old", "recovered", "discovered", "unindexed", "handoff")]
                index = self.write(db.parent / "session_index.jsonl",
                                   "".join(json.dumps({"id": sid}) + "\n" for sid in codex_ids))
                history = db.parent / "thread_history_1.sqlite"
                with contextlib.closing(sqlite3.connect(history)) as con, con:
                    con.execute("CREATE TABLE IF NOT EXISTS history (thread_id TEXT, body TEXT)")
                    con.executemany("INSERT INTO history VALUES (?, 'round')", [(sid,) for sid in codex_ids])
                native_paths = [*claude_paths, codex_old, codex_recovered, codex_discovered,
                                unindexed, handoff_log, *agy_paths, db, history, index]
                native_before = {path: path.read_bytes() for path in native_paths}
                plan = json.loads(self.invoke("clean", "plan", "--kind=tidy", "--run", run, "--json"))
                self.assertNotIn("sessions", plan["kinds"]["tidy"]["tidy"][0])
                self.assertIn("TIDIED_CALLS=a", self.invoke(
                    "clean", "run", "--kind=tidy", "--run", run, "--plan", plan["plan"]))
                self.assertTrue(self.hd.load(run, "a")["tidied"])
                self.assertFalse(temporary.exists())
                self.assertTrue((directory / "report-r3.json").exists())
                self.assertEqual({path: path.read_bytes() for path in native_paths}, native_before)
                if command == "purge":
                    deletion = self.plan("--run", run)
                    self.assertEqual({item["id"] for item in deletion["sessions"]["delete"]},
                                     {*codex_ids, command + "-claude-old", command + "-claude-current", agy_id})
                    self.execute(deletion, "--run", run)
                else:
                    self.execute(self.plan("--run", run), "--run", run)
                self.assertFalse(run.exists())
                for path in native_paths[:-3]:
                    self.assertFalse(path.exists(), path)
                for path in claude_paths:
                    self.assertFalse(path.with_suffix("").exists())
                with contextlib.closing(sqlite3.connect(db)) as con:
                    self.assertEqual(con.execute("SELECT id FROM threads").fetchall(), [])
                with contextlib.closing(sqlite3.connect(history)) as con:
                    self.assertEqual(con.execute("SELECT thread_id FROM history").fetchall(), [])
                self.assertEqual(index.read_text(), "")

    def test_single_run_and_topic_delete_use_the_executor_and_accept_plan_ids(self):
        first = self.run_folder()
        self.topic(runs=[first])
        plan = self.plan("--topic", "old")
        output = self.execute(plan, "--topic", "old")
        self.assertIn("DELETED=old", output)
        second = self.run_folder("dev-single")
        self.git("branch", "cc/single/T1")
        output = self.execute(self.plan("--run", second), "--run", second)
        self.assertIn("DELETED=" + str(second), output)
        self.assertEqual(self.git("branch", "--list", "cc/single/*").strip(), "")

    def test_topics_in_a_folder_outside_git_delete_without_snapshot_branch_or_worktree_steps(self):
        run = self.run_folder()
        self.helper(run)
        self.topic(runs=[run])
        shutil.rmtree(self.w.repo / ".git")
        plan = self.plan("--topic", "old")
        output = self.execute(plan, "--topic", "old")
        self.assertNotIn("FAILED=", output)
        self.assertFalse(run.exists())
        self.assertFalse(self.hd.topic_dir(self.w.repo, "old").exists())

    def test_failed_batch_only_main_does_not_hold_unrelated_topics_or_runs(self):
        first, second = self.run_folder(), self.run_folder("dev-second")
        self.topic("first", runs=[first])
        self.topic("second", runs=[second])
        bad = self.claude("batch-only-main")
        self.write(self.w.repo / ".cc-dispatch" / "handoffs" / "batch" / "batch.json", {
            "runs": [{"run": first.name}], "topics": ["first"],
            "from": {"agent": "claude", "session": "batch-only-main"}})
        lib = self.hd.purge_lib()
        real = lib._delete_path

        def refuse(path, result):
            if path == bad:
                result["failed"].append((str(path), "fixture failure"))
            else:
                real(path, result)

        plan = self.plan()
        with mock.patch.object(self.hd, "purge_lib", return_value=lib), \
                mock.patch.object(lib, "_delete_path", side_effect=refuse):
            self.execute(plan, code=3)
        self.assertTrue(first.exists())
        self.assertFalse(second.exists())
        self.assertFalse(self.hd.topic_dir(self.w.repo, "second").exists())
        self.execute(self.plan())
        self.assertFalse(first.exists())
        self.assertFalse(bad.exists())

    def test_partially_removed_run_and_topic_directories_keep_retryable_records(self):
        for target_kind in ("run", "topic"):
            with self.subTest(target=target_kind):
                tid = "restore-" + target_kind
                run = self.run_folder("dev-" + tid)
                self.topic(tid, runs=[run], owner={"agent": "claude", "session": tid})
                self.claude(tid)
                target = run if target_kind == "run" else self.hd.topic_dir(self.w.repo, tid)
                real = self.hd.purge_remove
                injected = []

                def partial(path):
                    if Path(path) == target and not injected:
                        injected.append(True)
                        (target / ("state.json" if target_kind == "run" else "topic.json")).unlink()
                        (target / ".purge.json").unlink()
                        raise OSError("fixture partially removed directory")
                    real(path)

                plan = self.plan("--topic", tid)
                with mock.patch.object(self.hd, "purge_remove", side_effect=partial):
                    self.execute(plan, "--topic", tid, code=3)
                self.assertTrue((target / ".purge.json").exists())
                retry = self.plan("--topic", tid)
                self.assertEqual(retry["blocked"], [])
                self.execute(retry, "--topic", tid)
                self.assertFalse(run.exists())
                self.assertFalse(self.hd.topic_dir(self.w.repo, tid).exists())

    def test_requests_are_one_open_record_users_close_and_notify_only_the_initiator(self):
        run = self.run_folder()
        before = self.tree()
        self.assertIn("FAILURE=NOT_IN_HERDR", self.invoke("clean", "request", code=3))
        self.assertEqual(self.tree(), before)
        output = self.invoke("clean", "request", "--repo", self.w.repo, "--why", "first", terminal="t1")
        self.assertIn("已请用户在面板确认", output)
        path = self.hd.REPOS.parent / "clean-request.json"
        first = json.loads(path.read_text())
        self.assertEqual(set(first), {"id", "scope", "terminal", "why", "state", "result"})
        self.assertEqual(first["terminal"], "t1")
        self.invoke("clean", "request", "--repo", self.w.repo, "--why", "updated", terminal="t1")
        self.assertEqual(json.loads(path.read_text())["id"], first["id"])
        self.assertEqual(json.loads(path.read_text())["why"], "updated")
        self.invoke("clean", "request", "--repo", self.w.repo, "--why", "another agent", terminal="other")
        self.assertEqual(json.loads(path.read_text())["terminal"], first["terminal"])
        self.assertEqual(json.loads(path.read_text())["scope"], first["scope"])
        before = self.tree()
        text = self.invoke("clean", "request", "--close", first["id"], "--state", "done",
                           terminal="t1", code=3)
        self.assertIn("FAILURE=USER_ONLY", text)
        self.assertEqual(self.tree(), before)
        self.invoke("clean", "request", "--close", first["id"], "--state", "done", "--result", "finished")
        self.assertEqual(json.loads(path.read_text())["result"], "finished")
        sends = [call for call in self.w.hc_state()["calls"] if call[0] == "send"]
        self.assertEqual(len(sends), 1)
        self.assertEqual(sends[0][1], "t1")
        self.assertIn("finished", sends[0][2])
        self.invoke("clean", "request", "--close", first["id"], "--state", "done")
        self.assertEqual(len([call for call in self.w.hc_state()["calls"] if call[0] == "send"]), 1)
        self.assertTrue(run.exists())
        self.invoke("clean", "request", "--repo", self.w.repo, terminal="t1")
        self.assertNotEqual(json.loads(path.read_text())["id"], first["id"])


if __name__ == "__main__":
    unittest.main()
