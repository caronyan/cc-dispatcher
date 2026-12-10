"""Topic decisions use temporary repositories and fake terminals."""
import contextlib
import io
import os
import re
import shutil
import sys
import unittest
from datetime import datetime
from unittest import mock

from test_hd_dispatch import Env, HD, module


class TopicDecide(unittest.TestCase):
    def setUp(self):
        self.w = Env()
        self.addCleanup(shutil.rmtree, self.w.root)
        self.w.set_terminals({"worker": {"address": "t2", "status": "working",
                                         "app": "codex", "argv": ["codex"]}})
        environment = mock.patch.dict(os.environ, self.w.env())
        environment.start()
        self.addCleanup(environment.stop)
        self.hd = module()
        nudge = mock.patch.object(self.hd, "nudge")
        nudge.start()
        self.addCleanup(nudge.stop)
        self.topic = "decisions"
        self.data = self.hd.new_topic_data(self.topic, "决定", self.hd.topic_owner())
        self.hd.save_topic(self.w.repo, self.topic, self.data)
        self.folder = self.hd.topic_dir(self.w.repo, self.topic)
        self.path = self.folder / "decisions.md"

    def command(self, name, *args, code=0, **env):
        output = io.StringIO()
        with mock.patch.dict(os.environ, env), mock.patch.object(
                sys, "argv", [str(HD), "topic", name, "--repo", str(self.w.repo), *map(str, args)]), \
                contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            try:
                self.hd.main()
                actual = 0
            except SystemExit as error:
                actual = error.code
        self.assertEqual(actual, code, output.getvalue())
        return output.getvalue()

    def decide(self, text="选择现有实现，因为接口稳定。", **env):
        return self.command("decide", "--topic", self.topic, "--text", text, **env)

    def bind(self):
        task = self.hd.add_topic_task(self.data, "实现决定", "dev")
        self.data["tasks"][task].update(run=self.w.run_dir.name, started_at=1)
        self.hd.save_topic(self.w.repo, self.topic, self.data)
        self.hd.write_json(self.w.run_dir / "control.json", {"state": "running", "owner": "t2"})
        return task

    def test_owner_and_user_append_timestamped_entries_without_rewriting(self):
        self.assertEqual(self.decide(), "DECIDED=1\n")
        first = self.path.read_bytes()
        heading, blank, text = self.path.read_text().splitlines()
        self.assertEqual(blank, "")
        self.assertEqual(text, "选择现有实现，因为接口稳定。")
        stamp = heading.removeprefix("## ").removesuffix(" · 负责人")
        self.assertIsNotNone(datetime.fromisoformat(stamp).tzinfo)
        self.assertEqual(self.command("decide", "--topic", self.topic, "--text", "第二条\n保留理由",
                                      "--as-user", HC_TERMINAL_ID=""), "DECIDED=2\n")
        self.assertTrue(self.path.read_bytes().startswith(first))
        self.assertRegex(self.path.read_text(), r" · 用户\n\n第二条\n保留理由\n$")
        self.assertEqual(len(re.findall(r"(?m)^## ", self.path.read_text())), 2)

    def test_active_task_controller_is_recorded_with_its_task_id(self):
        task = self.bind()
        self.decide(HC_TERMINAL_ID="t2")
        self.assertIn(f" · Task {task}\n\n", self.path.read_text())

    def test_decide_counts_existing_record_headings(self):
        existing = "## 2026-12-09T10:00:00+08:00 · 用户\n\n第一条\n\n## 2026-12-09T11:00:00+08:00 · 负责人\n\n第二条\n"
        self.path.write_text(existing, encoding="utf-8")
        self.assertEqual(self.decide(), "DECIDED=3\n")
        self.assertTrue(self.path.read_text().startswith(existing))

    def test_task_controller_change_before_attribution_is_refused_without_appending(self):
        self.bind()
        self.decide()
        before = self.path.read_bytes()
        with mock.patch.object(self.hd, "run_message_controller", side_effect=["t2", "t3"]) as controller:
            self.assertIn("FAILURE=NOT_OWNER", self.decide(code=3, HC_TERMINAL_ID="t2"))
        self.assertEqual(controller.call_count, 2)
        self.assertEqual(self.path.read_bytes(), before)

    def test_completed_task_and_unrelated_terminals_cannot_append(self):
        task = self.bind()
        self.data["tasks"][task]["finished_at"] = 2
        self.hd.save_topic(self.w.repo, self.topic, self.data)
        for terminal in ("t2", "outsider"):
            with self.subTest(terminal=terminal):
                self.assertIn("FAILURE=NOT_OWNER", self.decide(code=3, HC_TERMINAL_ID=terminal))
        self.assertFalse(self.path.exists())

    def test_terminal_cannot_impersonate_user(self):
        output = self.command("decide", "--topic", self.topic, "--text", "冒充", "--as-user", code=3)
        self.assertIn("FAILURE=NOT_OWNER", output)
        self.assertFalse(self.path.exists())

    def test_empty_text_and_archived_topic_leave_existing_records_untouched(self):
        self.decide()
        before = self.path.read_bytes()
        self.decide(" \n ", code=2)
        self.data["archived"] = 1
        self.hd.save_topic(self.w.repo, self.topic, self.data)
        self.assertIn("FAILURE=TOPIC_ARCHIVED", self.decide(code=3))
        self.assertEqual(self.path.read_bytes(), before)

    def test_takeover_and_batch_reads_include_decisions_in_contract_order(self):
        self.decide()
        notes = self.folder / "notes.md"
        imported = self.folder / "imported.md"
        summary = self.folder / "summary.md"
        for path in (notes, imported, summary):
            path.write_text("已有讨论")
        self.data.update(owner_notes={"file": str(notes)}, imported={"file": str(imported)})
        self.hd.save_topic(self.w.repo, self.topic, self.data)
        expected = list(map(str, (notes, imported, summary, self.path)))
        output = self.command("takeover", "--topic", self.topic)
        self.assertEqual([line.removeprefix("READ=") for line in output.splitlines()
                          if line.startswith("READ=")], expected)
        self.assertEqual(self.hd.batch_topic_reads(self.w.repo, self.topic, self.data)[0], expected)

    def test_inputs_exposes_current_topic_decisions_to_task_controller(self):
        self.bind()
        self.decide()
        output = self.command("inputs", "--run", self.w.run_dir, HC_TERMINAL_ID="t2")
        self.assertIn(f"READ={self.path}\n", output)
        self.assertIn("INPUTS=0", output)


if __name__ == "__main__":
    unittest.main()
