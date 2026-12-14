"""Tests for direct ended-Topic deletion (--include-ended) with 3-level guards and global backup cleanup."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TESTS = Path(__file__).resolve().parent
SCRIPTS = TESTS.parent / "scripts"
sys.path.insert(0, str(TESTS))
sys.path.insert(0, str(SCRIPTS))

import hd_dispatch as hd
import hd_format
from test_hd_dispatch import Env, HD


def run_cli(env, *args, expect=0):
    proc = subprocess.run(
        [sys.executable, str(HD), *args],
        env={**os.environ, **env, "HC_TERMINAL_ID": ""},
        text=True, capture_output=True,
    )
    if proc.returncode != expect:
        raise AssertionError(f"exit {proc.returncode} != {expect}\nstdout:\n{proc.stdout}\nstderr:\n{proc.stderr}")
    return proc


class DirectDeleteAndBackupsTest(unittest.TestCase):
    def setUp(self):
        self.w = Env()
        self.addCleanup(shutil.rmtree, self.w.root)
        self.env = self.w.env()
        self.repo = self.w.repo
        # Create an ended unarchived Topic with a finished Task and run
        res = run_cli(self.env, "topic", "init", "--repo", str(self.repo), "--title=Ended Topic")
        self.tid = next(line.split("=", 1)[1] for line in res.stdout.splitlines() if line.startswith("TOPIC="))
        run_dir = self.repo / ".cc-dispatch" / "dev-done"
        (run_dir / "agents").mkdir(parents=True, exist_ok=True)
        (run_dir / "state.json").write_text(json.dumps({"topic": self.tid, "task": "k1", "finished": 1000, "tasks": {"T1": {"status": "merged"}}}))
        (run_dir / "control.json").write_text(json.dumps({"state": "running"}))
        tpath = hd.topic_dir(self.repo, self.tid) / "topic.json"
        data = json.loads(tpath.read_text())
        data["tasks"] = {"k1": {"id": "k1", "title": "Done Task", "kind": "dev", "run": "dev-done", "finished_at": 1000}}
        tpath.write_text(json.dumps(data, ensure_ascii=False))
        self.run_dir = run_dir
        self.tpath = tpath

    def test_without_include_ended_still_requires_archive(self):
        proc = run_cli(self.env, "clean", "plan", "--kind=archived", "--repo", str(self.repo), "--topic", self.tid, "--json")
        plan = json.loads(proc.stdout)
        self.assertIn(f"{self.tid}: NOT_ARCHIVED", plan["kinds"]["archived"]["blocked"])

    def test_include_ended_deletes_unarchived_ended_topic_directly(self):
        proc = run_cli(self.env, "clean", "plan", "--kind=archived", "--include-ended", "--repo", str(self.repo), "--topic", self.tid, "--json")
        plan = json.loads(proc.stdout)
        self.assertEqual(plan["kinds"]["archived"]["blocked"], [])
        self.assertEqual([t["id"] for t in plan["kinds"]["archived"]["topics"]], [self.tid])
        run_cli(self.env, "clean", "run", "--kind=archived", "--include-ended", "--repo", str(self.repo), "--topic", self.tid, "--plan", plan["plan"])
        self.assertFalse(hd.topic_dir(self.repo, self.tid).exists())
        self.assertFalse(self.run_dir.exists())

    def test_stub_bound_run_folder_without_agents_or_state_can_still_be_deleted(self):
        stub_run = self.repo / ".cc-dispatch" / "fix-20261209-stub"
        stub_run.mkdir(parents=True)
        (stub_run / "control.json").write_text(json.dumps({"state": "stopped"}))
        data = json.loads(self.tpath.read_text())
        data["tasks"]["k2"] = {"id": "k2", "title": "Stub Run Task", "kind": "fix", "run": "fix-20261209-stub", "finished_at": 1001}
        self.tpath.write_text(json.dumps(data, ensure_ascii=False))
        plan = json.loads(run_cli(self.env, "clean", "plan", "--kind=archived", "--include-ended", "--repo", str(self.repo), "--topic", self.tid, "--json").stdout)
        self.assertEqual(plan["kinds"]["archived"]["blocked"], [])
        run_cli(self.env, "clean", "run", "--kind=archived", "--include-ended", "--repo", str(self.repo), "--topic", self.tid, "--plan", plan["plan"])
        self.assertFalse(stub_run.exists())
        self.assertFalse(hd.topic_dir(self.repo, self.tid).exists())

    def test_include_ended_blocks_in_progress_task_and_card_and_gig_and_approvals(self):
        # 1. Task in progress
        data = json.loads(self.tpath.read_text())
        data["tasks"]["k1"]["finished_at"] = None
        (self.run_dir / "state.json").write_text(json.dumps({"topic": self.tid, "task": "k1", "tasks": {"T1": {"status": "running"}}}))
        self.tpath.write_text(json.dumps(data, ensure_ascii=False))
        plan = json.loads(run_cli(self.env, "clean", "plan", "--kind=archived", "--include-ended", "--repo", str(self.repo), "--topic", self.tid, "--json").stdout)
        blocked = plan["kinds"]["archived"]["blocked"]
        self.assertTrue(any("TASK_IN_PROGRESS" in b for b in blocked), blocked)
        self.assertTrue(any("CARD_IN_PROGRESS" in b for b in blocked), blocked)

        # 2. Task finished, but open approval & active gig block deletion
        data["tasks"]["k1"]["finished_at"] = 1000
        data["gigs"] = {"g1": {"id": "g1", "title": "Active gig", "finished_at": None}}
        (self.run_dir / "state.json").write_text(json.dumps({"topic": self.tid, "task": "k1", "finished": 1000, "tasks": {"T1": {"status": "merged"}}}))
        self.tpath.write_text(json.dumps(data, ensure_ascii=False))
        (hd.topic_dir(self.repo, self.tid) / "approvals.json").write_text(json.dumps({"items": [{"id": "a1", "state": "open"}]}))
        plan = json.loads(run_cli(self.env, "clean", "plan", "--kind=archived", "--include-ended", "--repo", str(self.repo), "--topic", self.tid, "--json").stdout)
        blocked = plan["kinds"]["archived"]["blocked"]
        self.assertTrue(any("OPEN_APPROVALS" in b for b in blocked), blocked)
        self.assertTrue(any("GIG_IN_PROGRESS" in b for b in blocked), blocked)

    def test_global_migration_backup_cleanup(self):
        with tempfile.TemporaryDirectory() as tmp:
            b1 = Path(tmp) / ".cc-dispatch" / "backups" / "migrate-20261214-000001"
            b1.mkdir(parents=True)
            (b1 / "data.txt").write_text("backup-payload")
            env = {**self.env, "HOME": tmp, "CC_DISPATCH_REPOS": str(Path(tmp) / ".cc-dispatch" / "repos")}
            plan = json.loads(run_cli(env, "clean", "plan", "--kind=backups", "--json").stdout)
            items = [i for i in plan["kinds"]["backups"]["items"] if i["kind"] == "migrate"]
            self.assertEqual(len(items), 1)
            self.assertEqual(Path(items[0]["target"]).resolve(), b1.resolve())
            run_cli(env, "clean", "run", "--kind=backups", "--plan", plan["plan"], "--select", items[0]["id"])
            self.assertFalse(b1.exists())


if __name__ == "__main__":
    unittest.main()
