"""Native session purging uses only injected homes, small databases and temporary repositories."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import fcntl
import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import threading
import unittest
from unittest import mock

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "hd_purge.py"
SPEC = importlib.util.spec_from_file_location("hd_purge", SCRIPT)
purge = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(purge)


class Sessions(unittest.TestCase):
    sid = "target-session"
    other = "other-session"

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="hd-purge-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.env = {
            "HOME": str(self.root / "home"),
            "CLAUDE_CONFIG_DIR": str(self.root / "claude"),
            "CODEX_HOME": str(self.root / "home" / ".codex-api"),
            "CC_HD_AGY_HOME": str(self.root / "agy"),
            "CC_HD_CLAUDE_TMP": str(self.root / "claude-tmp"),
        }
        for path in self.env.values():
            Path(path).mkdir(parents=True, exist_ok=True)
        # Ambient roots are different from the injected roots and must never be used.
        ambient = {key: str(self.root / "ambient" / key) for key in self.env}
        self.ambient = []
        for value in ambient.values():
            self.ambient.append(self.write(Path(value) / self.sid))
        patch = mock.patch.dict(os.environ, ambient)
        patch.start()
        self.addCleanup(patch.stop)
        patch = mock.patch.object(Path, "home", side_effect=AssertionError("use the injected HOME"))
        patch.start()
        self.addCleanup(patch.stop)

    def tearDown(self):
        for path in self.ambient:
            self.assertEqual(path.read_bytes(), b"fixture")

    def write(self, path, data=b"fixture"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data.encode() if isinstance(data, str) else data)
        return path

    def preview(self, agent):
        return set(purge.session_files(agent, self.sid, env=self.env))

    def delete(self, agent):
        return purge.delete_session(agent, self.sid, env=self.env)

    def assert_deleted(self, agent, expected, databases=()):
        self.assertEqual(self.preview(agent), set(expected))
        result = self.delete(agent)
        self.assertEqual(result["failed"], [])
        self.assertEqual(set(result["deleted"]) - {str(db) for db in databases},
                         {str(path) for path in expected})
        self.assertEqual(self.preview(agent), set())
        result = self.delete(agent)
        self.assertEqual(result["deleted"], [])
        self.assertEqual(result["failed"], [])
        self.assertTrue(result["missing"])
        return result

    def test_claude_removes_all_projects_companions_and_background_tasks(self):
        expected, kept = [], []
        root = Path(self.env["CLAUDE_CONFIG_DIR"])
        tmp = Path(self.env["CC_HD_CLAUDE_TMP"])
        for name in ("project-one", "project-two"):
            project = root / "projects" / name
            expected.append(self.write(project / f"{self.sid}.jsonl"))
            directory = project / self.sid
            self.write(directory / "tool-results" / "result.txt")
            self.write(directory / "subagents" / "agent-a.jsonl")
            self.write(directory / "subagents" / "agent-a.meta.json")
            expected.append(directory)
            kept.append(self.write(project / f"{self.other}.jsonl"))
            kept.append(self.write(project / self.other / "tool-results" / "keep.txt"))
            directory = tmp / name / self.sid
            self.write(directory / "tasks" / "background.output")
            expected.append(directory)
            kept.append(self.write(tmp / name / self.other / "tasks" / "keep.output"))
        self.assert_deleted("claude", expected)
        for path in expected:
            self.assertFalse(path.exists())
        for path in kept:
            self.assertEqual(path.read_bytes(), b"fixture")

    def test_antigravity_removes_sidecars_brain_and_named_metadata(self):
        root = Path(self.env["CC_HD_AGY_HOME"])
        expected, kept = [], []
        for sid, paths in ((self.sid, expected), (self.other, kept)):
            for suffix in ("", "-wal", "-shm"):
                paths.append(self.write(root / "conversations" / f"{sid}.db{suffix}"))
            directory = root / "brain" / sid
            self.write(directory / "nested" / "artifact.md")
            paths.append(directory)
            for folder, suffix in (("annotations", ".pbtxt"), ("implicit", ".pb"), ("presence", ".lock")):
                paths.append(self.write(root / folder / f"{sid}{suffix}"))
        shared = self.write(root / "conversations" / "conversation_summaries.db")
        self.assert_deleted("agy", expected)
        for path in expected:
            self.assertFalse(path.exists())
        for path in [*kept, shared]:
            self.assertTrue(path.exists())

    def state_database(self, home, rollout):
        db = home / "state_5.sqlite"
        with closing(sqlite3.connect(db)) as con, con:
            con.execute("CREATE TABLE threads (id TEXT PRIMARY KEY, rollout_path TEXT)")
            con.executemany("INSERT INTO threads VALUES (?, ?)",
                            [(self.sid, str(rollout)), (self.other, str(home / "keep.jsonl"))])
            for table in ("thread_attachments", "thread_dynamic_tools", "thread_read_receipts", "session_model_ids"):
                con.execute(f"CREATE TABLE {table} (thread_id TEXT REFERENCES threads(id), payload TEXT)")
                con.executemany(f"INSERT INTO {table} VALUES (?, ?)",
                                [(self.sid, "remove"), (self.other, "keep")])
            con.execute("CREATE TABLE thread_spawn_edges (parent_thread_id TEXT, child_thread_id TEXT)")
            con.executemany("INSERT INTO thread_spawn_edges VALUES (?, ?)",
                            [(self.sid, self.other), (self.other, self.sid), (self.other, self.other)])
            con.execute("CREATE TABLE settings (id TEXT, value TEXT)")
            con.execute("INSERT INTO settings VALUES (?, 'keep')", (self.sid,))
        return db

    def history_database(self, home):
        db = home / "thread_history_1.sqlite"
        with closing(sqlite3.connect(db)) as con, con:
            for table in ("thread_items", "thread_turns", "thread_realtime_items", "thread_history_projection_state"):
                con.execute(f"CREATE TABLE {table} (thread_id TEXT, payload TEXT)")
                con.executemany(f"INSERT INTO {table} VALUES (?, ?)",
                                [(self.sid, "remove"), (self.other, "keep")])
        return db

    def test_codex_cleans_all_homes_rollouts_databases_and_index_rows(self):
        homes = [Path(self.env["CODEX_HOME"]), Path(self.env["HOME"]) / ".codex"]
        (Path(self.env["HOME"]) / ".codex-alias").symlink_to(homes[0], target_is_directory=True)
        expected, databases, kept, shared_databases = [], [], [], []
        kept_index = b' {"id":"other-session", "thread_name":"keep"}\r\nbroken json\n\xff\n'
        for home in homes:
            home.mkdir(parents=True, exist_ok=True)
            rollout = self.write(home / "external" / "opaque-log.jsonl")
            expected.append(rollout)
            for folder, suffix in (("sessions/2026/12/04", ".jsonl"),
                                   ("sessions/2026/12/03", ".jsonl.zst"),
                                   ("archived_sessions", ".jsonl.zst")):
                expected.append(self.write(home / folder / f"rollout-date-{self.sid}{suffix}"))
                kept.append(self.write(home / folder / f"rollout-date-{self.other}{suffix}"))
            kept.append(self.write(home / "sessions" / f"rollout-{self.sid}.jsonl.backup"))
            kept.append(self.write(home / "keep.jsonl"))
            databases += [self.state_database(home, rollout), self.history_database(home)]
            index = home / "session_index.jsonl"
            expected.append(self.write(index, json.dumps({"id": self.sid}).encode() + b"\n"
                                       + kept_index + json.dumps({"id": self.sid}).encode()))
            for name in ("logs_2", "goals_1", "queue_1", "memories_1"):
                db = home / f"{name}.sqlite"
                with closing(sqlite3.connect(db)) as con, con:
                    con.execute("CREATE TABLE entries (thread_id TEXT)")
                    con.execute("INSERT INTO entries VALUES (?)", (self.sid,))
                shared_databases.append((db, db.read_bytes()))
        self.assert_deleted("codex", expected, databases)
        for home in homes:
            self.assertEqual((home / "session_index.jsonl").read_bytes(), kept_index)
            self.assertTrue((home / "session_index.jsonl.lock").exists())
            with closing(sqlite3.connect(home / "state_5.sqlite")) as con, con:
                self.assertEqual(con.execute("SELECT id FROM threads").fetchall(), [(self.other,)])
                for table in ("thread_attachments", "thread_dynamic_tools", "thread_read_receipts", "session_model_ids"):
                    self.assertEqual(con.execute(f"SELECT * FROM {table}").fetchall(), [(self.other, "keep")])
                self.assertEqual(con.execute("SELECT * FROM thread_spawn_edges").fetchall(),
                                 [(self.other, self.other)])
                self.assertEqual(con.execute("SELECT * FROM settings").fetchall(), [(self.sid, "keep")])
            with closing(sqlite3.connect(home / "thread_history_1.sqlite")) as con, con:
                for table in ("thread_items", "thread_turns", "thread_realtime_items", "thread_history_projection_state"):
                    self.assertEqual(con.execute(f"SELECT * FROM {table}").fetchall(), [(self.other, "keep")])
        for path in kept:
            self.assertEqual(path.read_bytes(), b"fixture")
        for db, original in shared_databases:
            self.assertEqual(db.read_bytes(), original)

    def test_database_missing_tables_columns_and_quoted_names_are_supported(self):
        home = Path(self.env["CODEX_HOME"])
        db = home / "state_6.sqlite"
        history = home / "thread_history_2.sqlite"
        with closing(sqlite3.connect(db)) as con, con:
            con.execute("CREATE TABLE threads (id TEXT)")
            con.executemany("INSERT INTO threads VALUES (?)", [(self.sid,), (self.other,)])
            con.execute('CREATE TABLE "thread links" ("parent thread" TEXT, "child""thread" TEXT)')
            con.executemany('INSERT INTO "thread links" VALUES (?, ?)',
                            [(self.sid, self.other), (self.other, self.sid), (self.other, self.other)])
        with closing(sqlite3.connect(history)) as con, con:
            con.execute("CREATE TABLE projection (value TEXT)")
            con.execute("INSERT INTO projection VALUES (?)", (self.sid,))
        result = self.delete("codex")
        self.assertEqual(result["failed"], [])
        with closing(sqlite3.connect(db)) as con, con:
            self.assertEqual(con.execute("SELECT * FROM threads").fetchall(), [(self.other,)])
            self.assertEqual(con.execute('SELECT * FROM "thread links"').fetchall(), [(self.other, self.other)])
        with closing(sqlite3.connect(history)) as con, con:
            self.assertEqual(con.execute("SELECT * FROM projection").fetchall(), [(self.sid,)])
        result = self.delete("codex")
        self.assertEqual(result["deleted"], [])
        self.assertEqual(result["failed"], [])

    def test_locked_database_fails_without_stopping_file_or_index_cleanup_and_can_retry(self):
        home = Path(self.env["CODEX_HOME"])
        rollout = self.write(home / "sessions" / f"rollout-{self.sid}.jsonl")
        db = self.state_database(home, rollout)
        index = self.write(home / "session_index.jsonl", json.dumps({"id": self.sid}) + "\n")
        with closing(sqlite3.connect(db)) as locker, locker:
            locker.execute("BEGIN IMMEDIATE")
            result = self.delete("codex")
            self.assertEqual(len(result["failed"]), 1)
            self.assertEqual(result["failed"][0][0], str(db))
            self.assertIn("locked", result["failed"][0][1])
            self.assertFalse(rollout.exists())
            self.assertEqual(index.read_bytes(), b"")
            self.assertEqual(locker.execute("SELECT COUNT(*) FROM threads WHERE id = ?", (self.sid,)).fetchone(), (1,))
            locker.rollback()
        result = self.delete("codex")
        self.assertEqual(result["failed"], [])
        self.assertIn(str(db), result["deleted"])

    def test_database_failure_rolls_back_previously_deleted_related_rows(self):
        home = Path(self.env["CODEX_HOME"])
        rollout = self.write(home / "sessions" / f"rollout-{self.sid}.jsonl")
        db = self.state_database(home, rollout)
        with closing(sqlite3.connect(db)) as con, con:
            con.execute(f"""CREATE TRIGGER refuse_delete BEFORE DELETE ON threads
                            WHEN OLD.id = '{self.sid}'
                            BEGIN SELECT RAISE(ABORT, 'fixture refusal'); END""")
        result = self.delete("codex")
        self.assertEqual(len(result["failed"]), 1)
        self.assertIn("fixture refusal", result["failed"][0][1])
        self.assertFalse(rollout.exists())
        with closing(sqlite3.connect(db)) as con, con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM threads").fetchone(), (2,))
            self.assertEqual(con.execute("SELECT COUNT(*) FROM thread_attachments").fetchone(), (2,))
            self.assertEqual(con.execute("SELECT COUNT(*) FROM thread_spawn_edges").fetchone(), (3,))
            con.execute("DROP TRIGGER refuse_delete")
        self.assertEqual(self.delete("codex")["failed"], [])

    def test_unreadable_database_is_reported_while_rollout_files_are_removed(self):
        home = Path(self.env["CODEX_HOME"])
        db = self.write(home / "state_5.sqlite", b"not a database")
        rollout = self.write(home / "archived_sessions" / f"rollout-{self.sid}.jsonl.zst")
        self.assertEqual(self.preview("codex"), {rollout})
        result = self.delete("codex")
        self.assertEqual(len(result["failed"]), 1)
        self.assertEqual(result["failed"][0][0], str(db))
        self.assertFalse(rollout.exists())

    def test_index_waits_for_its_lock_and_preserves_concurrent_writer_changes(self):
        home = Path(self.env["CODEX_HOME"])
        index = self.write(home / "session_index.jsonl", json.dumps({"id": self.sid}) + "\n")
        lock_path = home / "session_index.jsonl.lock"
        attempted = threading.Event()
        original_flock = fcntl.flock

        def flock(fd, operation):
            if operation == fcntl.LOCK_EX:
                attempted.set()
            return original_flock(fd, operation)

        with lock_path.open("a+b") as lock, ThreadPoolExecutor(max_workers=1) as executor:
            original_flock(lock, fcntl.LOCK_EX)
            inode = lock_path.stat().st_ino
            with mock.patch.object(purge.fcntl, "flock", side_effect=flock):
                future = executor.submit(self.delete, "codex")
                try:
                    self.assertTrue(attempted.wait(timeout=3))
                    self.assertFalse(future.done())
                    keep = b'{"id":"concurrent-session"}\r\n'
                    with index.open("ab") as out:
                        out.write(keep)
                finally:
                    original_flock(lock, fcntl.LOCK_UN)
                result = future.result(timeout=3)
        self.assertEqual(result["failed"], [])
        self.assertEqual(index.read_bytes(), keep)
        self.assertEqual(lock_path.stat().st_ino, inode)

    def test_failed_index_replace_preserves_original_and_removes_temporary_file(self):
        home = Path(self.env["CODEX_HOME"])
        index = self.write(home / "session_index.jsonl", json.dumps({"id": self.sid}) + "\n")
        original = index.read_bytes()
        rollout = self.write(home / "sessions" / f"rollout-{self.sid}.jsonl")
        with mock.patch.object(purge.os, "replace", side_effect=PermissionError("fixture denied")):
            result = self.delete("codex")
        self.assertEqual(result["failed"], [(str(index), "fixture denied")])
        self.assertFalse(rollout.exists())
        self.assertEqual(index.read_bytes(), original)
        self.assertEqual(list(home.glob(".session_index.jsonl.*")), [])
        self.assertEqual(self.delete("codex")["failed"], [])

    def test_directory_failure_does_not_stop_other_paths_and_retry_succeeds(self):
        root = Path(self.env["CC_HD_AGY_HOME"])
        directory = root / "brain" / self.sid
        brain = self.write(directory / "keep-until-retry.txt")
        conversation = self.write(root / "conversations" / f"{self.sid}.db")
        with mock.patch.object(purge.shutil, "rmtree", side_effect=PermissionError("fixture denied")):
            result = self.delete("agy")
        self.assertEqual(result["failed"], [(str(directory), "fixture denied")])
        self.assertFalse(conversation.exists())
        self.assertTrue(brain.exists())
        self.assertEqual(self.delete("agy")["failed"], [])
        self.assertFalse(brain.exists())

    def test_symlinked_session_directory_is_unlinked_without_removing_its_target(self):
        root = Path(self.env["CC_HD_AGY_HOME"])
        kept = self.write(self.root / "unrelated" / "keep.txt")
        link = root / "brain" / self.sid
        link.parent.mkdir(parents=True)
        link.symlink_to(kept.parent, target_is_directory=True)
        self.assert_deleted("agy", [link])
        self.assertEqual(kept.read_bytes(), b"fixture")

    def test_defaults_are_relative_to_the_injected_home(self):
        env = {"HOME": self.env["HOME"], "CC_HD_CLAUDE_TMP": self.env["CC_HD_CLAUDE_TMP"]}
        home = Path(env["HOME"])
        expected = {
            "claude": self.write(home / ".claude" / "projects" / "project" / f"{self.sid}.jsonl"),
            "codex": self.write(home / ".codex" / "sessions" / f"rollout-{self.sid}.jsonl"),
            "agy": self.write(home / ".gemini" / "antigravity-cli" / "implicit" / f"{self.sid}.pb"),
        }
        for agent, path in expected.items():
            self.assertEqual(purge.session_files(agent, self.sid, env=env), [path])
            result = purge.delete_session(agent, self.sid, env=env)
            self.assertEqual(result["failed"], [])
            self.assertEqual(result["deleted"], [str(path)])
        self.assertTrue(Path(self.env["CLAUDE_CONFIG_DIR"]).exists())

    def test_empty_ids_do_nothing_and_unsafe_ids_are_rejected(self):
        for agent in ("claude", "codex", "agy"):
            for sid in ("", None):
                self.assertEqual(purge.session_files(agent, sid, env=self.env), [])
                self.assertEqual(purge.delete_session(agent, sid, env=self.env),
                                 {"deleted": [], "missing": [], "failed": []})
            for sid in ("..", "../outside", "part/id", "part\\id", "part\0id"):
                with self.assertRaises(ValueError):
                    purge.session_files(agent, sid, env=self.env)
                with self.assertRaises(ValueError):
                    purge.delete_session(agent, sid, env=self.env)
        with self.assertRaises(ValueError):
            purge.session_files("unknown", self.sid, env=self.env)


class Branches(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="hd-purge-git-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.repo = self.root / "repo"
        env = {
            "HOME": str(self.root / "home"), "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_AUTHOR_NAME": "Fixture", "GIT_AUTHOR_EMAIL": "fixture@example.test",
            "GIT_COMMITTER_NAME": "Fixture", "GIT_COMMITTER_EMAIL": "fixture@example.test",
        }
        patch = mock.patch.dict(os.environ, env)
        patch.start()
        self.addCleanup(patch.stop)
        self.git("init", "-q", "-b", "main", str(self.repo), cwd=self.root)
        self.commit("file.txt", "original\n")
        self.git("checkout", "-q", "-b", "feature")
        self.commit("file.txt", "feature\n")
        self.git("checkout", "-q", "main")

    def git(self, *args, cwd=None):
        result = subprocess.run(["git", "-C", str(cwd or self.repo), *args], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def commit(self, name, text):
        (self.repo / name).write_text(text)
        self.git("add", name)
        self.git("commit", "-q", "-m", f"change {name}")

    def check_merged(self, expected):
        before = (self.git("rev-parse", "HEAD"), self.git("status", "--porcelain"))
        self.assertEqual(purge.branch_merged(self.repo, "feature", "main"), expected)
        self.assertEqual((self.git("rev-parse", "HEAD"), self.git("status", "--porcelain")), before)

    def test_ancestor_is_merged(self):
        self.git("merge", "-q", "--ff-only", "feature")
        self.commit("other.txt", "later change\n")
        self.check_merged(True)

    def test_squash_merge_is_merged_even_after_unrelated_base_changes(self):
        self.git("merge", "-q", "--squash", "feature")
        self.git("commit", "-q", "-m", "squashed feature")
        self.commit("other.txt", "later change\n")
        self.check_merged(True)
        result = subprocess.run(["git", "-C", str(self.repo), "merge-base", "--is-ancestor", "feature", "main"],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 1)

    def test_unmerged_branch_changes_are_detected(self):
        self.commit("other.txt", "independent change\n")
        self.check_merged(False)

    def test_conflicting_branch_is_not_merged(self):
        self.commit("file.txt", "conflicting main change\n")
        self.check_merged(False)

    def test_unknown_refs_and_missing_repositories_are_not_merged(self):
        self.assertFalse(purge.branch_merged(self.repo, "absent", "main"))
        self.assertFalse(purge.branch_merged(self.repo, "feature", "absent"))
        self.assertFalse(purge.branch_merged(self.root / "missing", "feature", "main"))


if __name__ == "__main__":
    unittest.main()
