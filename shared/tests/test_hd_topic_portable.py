"""Portable Topics use temporary files and fake hc; no live terminals are touched."""
import contextlib
import copy
import io
import json
import os
import re
import shutil
import sys
import unittest
from pathlib import Path
from unittest import mock

from test_hd_dispatch import Env, HD, module


NOTICE = ("本文件只含讨论与结论，不含项目代码、制品、终端、空间和密钥。"
          "接手的负责人需要代码或制品时向用户要，不影响接手。")
IMPORT_HINT = "先读完导入的 Topic 记录；缺代码或制品时向用户要，不要因此停下"


class TopicPortable(unittest.TestCase):
    def setUp(self):
        self.w = Env()
        self.addCleanup(shutil.rmtree, self.w.root)
        env = mock.patch.dict(os.environ, self.w.env(HC_TERMINAL_ID=""))
        env.start()
        self.addCleanup(env.stop)
        self.hd = module()
        nudge = mock.patch.object(self.hd, "nudge")
        nudge.start()
        self.addCleanup(nudge.stop)
        self.topic = "portable-source"
        self.source = self.hd.new_topic_data(self.topic, "可携带的讨论", {"terminal": "old", "agent": "claude"})
        self.folder = self.hd.topic_dir(self.w.repo, self.topic)
        self.hd.save_topic(self.w.repo, self.topic, self.source)
        self.hd.save_backlog(self.w.repo, self.topic, {"next_item": 1, "items": []})
        self.export_file = self.w.root / "discussion-topic.md"

    def command(self, name, *args, code=0, **env):
        output = io.StringIO()
        with mock.patch.dict(os.environ, env), mock.patch.object(
                sys, "argv", [str(HD), "topic", name, "--repo", str(self.w.repo), *map(str, args)]), \
                contextlib.redirect_stdout(output):
            try:
                self.hd.main()
                actual = 0
            except SystemExit as error:
                actual = error.code
        self.assertEqual(actual, code, output.getvalue())
        return dict(line.split("=", 1) for line in output.getvalue().splitlines()
                    if "=" in line and line.split("=", 1)[0].isupper())

    def task(self, title="Task", **fields):
        tid = self.hd.add_topic_task(self.source, title, "dev")
        self.source["tasks"][tid].update(fields)
        self.hd.save_topic(self.w.repo, self.topic, self.source)
        return tid

    def export(self):
        return self.command("export", "--topic", self.topic, "--out", self.export_file)

    def load(self, topic):
        return self.hd.load_topic(self.w.repo, topic)

    def payload(self):
        text = self.export_file.read_text(encoding="utf-8")
        opening = list(re.finditer(r"(?m)^(`{3,})cc-dispatch-topic-v1\n", text))[-1]
        return json.loads(text[opening.end():].rsplit("\n" + opening[1], 1)[0])

    def import_file(self):
        return self.command("import", "--file", self.export_file)["TOPIC"]

    def test_decisions_are_exported_in_markdown_and_payload_after_redaction(self):
        decisions = self.folder / "decisions.md"
        original = ("## 2026-12-10T10:00:00+08:00 · 用户\n\n"
                    "选择 /Users/previous/private/decision.txt；token=private-secret\n")
        decisions.write_text(original, encoding="utf-8")
        result = self.export()
        payload = self.payload()
        self.assertEqual(payload["decisions_md"],
                         "## 2026-12-10T10:00:00+08:00 · 用户\n\n选择 decision.txt；[已移除]\n")
        text = self.export_file.read_text()
        self.assertIn("## 决定记录", text)
        self.assertIn("选择 decision.txt；[已移除]", text)
        self.assertNotIn("/Users/previous/private", text)
        self.assertNotIn("private-secret", text)
        self.assertEqual(result["REDACTED"], "2")
        self.assertEqual(decisions.read_text(), original)
        self.assertEqual(self.hd.topic_portable_parse(text)["decisions_md"], payload["decisions_md"])

    def test_legacy_exports_without_decisions_remain_readable(self):
        self.export()
        payload = self.payload()
        payload.pop("decisions_md")
        text = self.hd.topic_portable_markdown(payload)
        self.assertNotIn("decisions_md", self.hd.topic_portable_parse(text))
        payload["decisions_md"] = []
        with self.assertRaisesRegex(ValueError, "invalid Topic payload"):
            self.hd.topic_portable_parse("```cc-dispatch-topic-v1\n" + json.dumps(payload) + "\n```\n")

    def directories(self):
        return {path.name for path in self.folder.parent.iterdir() if path.is_dir()}

    def test_round_trip_recreates_only_drafts_remaps_dependencies_and_opens_backlog(self):
        done = self.task("历史结论", run="dev-history", started_at=1, finished_at=2,
                         summary_line="采用现有方案", summary_done="已经完成", summary_open="后续验证",
                         artifacts=["/Users/previous/work/report.md"])
        draft = self.task("继续讨论", detail="先核对结论")
        self.task("正在进行", run="dev-running", started_at=3)
        self.task("下一步", depends_on=[draft, f"{self.topic}:{draft}", done, "elsewhere:k1"])
        self.task("已放弃", run="dev-abandoned", started_at=3, abandoned_at=4)
        self.hd.save_backlog(self.w.repo, self.topic, {
            "next_item": 8, "items": [
                {"id": "b4", "text": "继续细化", "status": "refined", "request": {"secret": True}},
                {"id": "b7", "text": "待讨论", "status": "open", "task_ids": [draft]}]})
        before = copy.deepcopy(self.source)
        result = self.export()
        self.assertEqual(result, {"EXPORTED": str(self.export_file), "REDACTED": "0"})
        topic = self.import_file()
        self.assertNotEqual(topic, self.topic)
        data = self.load(topic)
        self.assertEqual(data["title"], self.source["title"])
        self.assertEqual(data["owner"], dict.fromkeys(("terminal", "agent", "session", "space", "cwd")))
        self.assertEqual(list(data["tasks"]), ["k1", "k2"])
        self.assertEqual([task["title"] for task in data["tasks"].values()], ["继续讨论", "下一步"])
        self.assertEqual(data["tasks"]["k1"]["detail"], "先核对结论")
        self.assertEqual(data["tasks"]["k2"]["depends_on"], ["k1"])
        for task in data["tasks"].values():
            self.assertIsNone(task["run"])
            self.assertIsNone(task["started_at"])
            self.assertIsNone(task["request"])
        backlog = self.hd.load_backlog(self.w.repo, topic)
        self.assertEqual(backlog["next_item"], 3)
        self.assertEqual([(item["id"], item["text"], item["status"]) for item in backlog["items"]],
                         [("b1", "继续细化", "open"), ("b2", "待讨论", "open")])
        self.assertTrue(all(item["request"] is None and item["task_ids"] == [] for item in backlog["items"]))
        imported = data["imported"]
        self.assertEqual(set(imported), {"file", "from_title", "at"})
        self.assertEqual(imported["from_title"], self.source["title"])
        self.assertIsInstance(imported["at"], float)
        copied = Path(imported["file"])
        self.assertEqual(copied.parent, self.hd.topic_dir(self.w.repo, topic) / "imports")
        self.assertEqual(copied.read_bytes(), self.export_file.read_bytes())
        self.assertIn("历史结论", copied.read_text())
        self.assertIn("正在进行", copied.read_text())
        self.assertIn("已放弃", copied.read_text())
        self.assertEqual(self.load(self.topic), before)
        self.assertEqual(self.w.hc_state()["calls"], [])

    def test_export_is_a_whitelist_and_never_reads_context_artifacts_or_run_metadata(self):
        run = self.w.run_dir
        forbidden = self.w.root / "must-not-read.md"
        forbidden.write_text("DO_NOT_EXPORT_FILE_CONTENT")
        tid = self.task(
            run=run.name, session="DO_NOT_EXPORT_SESSION", context=[str(forbidden)],
            artifacts=[str(forbidden)], agent="DO_NOT_EXPORT_AGENT",
            request={"messages": "DO_NOT_EXPORT_REQUEST"}, consumed_request="DO_NOT_EXPORT_REQUEST",
            follows=["DO_NOT_EXPORT_FOLLOWS"], depends_on=["other:k1"],
            imported={"file": str(forbidden)}, paused_at=1, stopping_at=1, archived=1)
        self.source.update(
            owner={"terminal": "DO_NOT_EXPORT_TERMINAL", "space": "DO_NOT_EXPORT_SPACE"},
            owner_changes=[{"from": "DO_NOT_EXPORT_OWNER_CHANGES"}], imported={"file": str(forbidden)},
            archived=1, paused_at=1, paused_runs=[run.name], stopping_at=1, deleting=1,
            messages={"text": "DO_NOT_EXPORT_MESSAGES"}, approvals=["DO_NOT_EXPORT_APPROVALS"],
            follows=["DO_NOT_EXPORT_FOLLOWS"])
        self.hd.save_topic(self.w.repo, self.topic, self.source)
        for name in ("control.json", "meta.json", "messages.json", "approvals.json"):
            (run / name).write_text("{invalid JSON DO_NOT_EXPORT}")
        with mock.patch.object(self.hd, "read_json", wraps=self.hd.read_json) as read:
            self.export()
        read_paths = {Path(call.args[0]) for call in read.call_args_list}
        self.assertNotIn(forbidden, read_paths)
        self.assertFalse(any(path.name in ("control.json", "meta.json", "messages.json", "approvals.json")
                             for path in read_paths))
        payload = self.payload()
        self.assertEqual(set(payload), {"version", "title", "purpose", "done_when", "exported_at", "excluded",
                                        "tasks", "asks", "backlog", "notes_md", "decisions_md"})
        self.assertEqual(payload["excluded"], ["code", "artifacts", "terminals", "spaces", "secrets"])
        task = payload["tasks"][0]
        self.assertEqual(set(task), {"id", "title", "kind", "detail", "depends_on", "status",
                                     "summary_line", "summary_done", "summary_open", "artifact_names",
                                     "started_at", "finished_at", "abandoned_at"})
        self.assertEqual(task["id"], tid)
        self.assertEqual(task["artifact_names"], ["must-not-read.md"])
        self.assertEqual(task["depends_on"], [])
        text = self.export_file.read_text()
        self.assertNotIn("DO_NOT_EXPORT", text)
        self.assertNotIn(str(forbidden), text)
        self.assertNotIn(run.name, text)

        def keys(value):
            if isinstance(value, dict):
                return set(value).union(*(keys(item) for item in value.values()))
            if isinstance(value, list):
                return set().union(*(keys(item) for item in value))
            return set()

        for key in ("owner", "owner_changes", "run", "session", "control", "meta", "request",
                    "messages", "approvals", "follows", "context", "imports", "imported", "paused_at",
                    "paused_runs", "stopping_at", "archived", "deleting"):
            with self.subTest(key=key):
                self.assertNotIn(key, keys(payload))

    def test_redacts_paths_and_known_secrets_once_before_rendering_both_copies(self):
        aws_key = "AKIA" + "A" * 16
        token_value = "portable-token"
        pem = "-----" + "BEGIN PRIVATE KEY-----\nSECRET_BODY\n-----" + "END PRIVATE KEY-----"
        detail = ('读 /Users/alice/work/notes.md 和 "/home/alice/My Project/report.md"。\n'
                  f"sk-secret123 ghp_secret456 {aws_key} token={token_value}\n{pem}\n"
                  "https://example.com/project/page")
        self.task(detail=detail, summary_line="结论见 /Users/alice/result/conclusion.md")
        notes = self.folder / "notes" / "latest.md"
        notes.parent.mkdir()
        notes.write_text("参见 /private/tmp/decision.txt；token=notesSecret", encoding="utf-8")
        self.source["owner_notes"] = {"file": str(notes), "state": "ready", "at": 1}
        self.hd.save_topic(self.w.repo, self.topic, self.source)
        result = self.export()
        self.assertEqual(result["REDACTED"], "10")
        text = self.export_file.read_text()
        for secret in ("/Users/", "/home/", "/private/", "sk-secret123", "ghp_secret456",
                       aws_key, token_value, "notesSecret", "SECRET_BODY", "-----BEGIN"):
            self.assertNotIn(secret, text)
        payload = self.payload()
        self.assertIn('读 notes.md 和 "report.md"。', payload["tasks"][0]["detail"])
        self.assertIn("https://example.com/project/page", payload["tasks"][0]["detail"])
        self.assertEqual(payload["tasks"][0]["summary_line"], "结论见 conclusion.md")
        self.assertEqual(payload["notes_md"], "参见 decision.txt；[已移除]")
        self.assertEqual(text.count("[已移除]"), 12)

    def test_redaction_handles_windows_paths_quoted_tokens_and_unterminated_keys(self):
        value, count = self.hd.topic_portable_redact(
            r'Read C:\Users\alice\file.txt and "C:\My Project\notes.md"; token="a b"' +
            "\n-----BEGIN PRIVATE KEY-----\nSECRET_TO_END")
        self.assertEqual(count, 4)
        self.assertEqual(value, 'Read file.txt and "notes.md"; [已移除]\n[已移除]')

    def test_redaction_keeps_network_urls_and_shrinks_local_file_urls(self):
        value, count = self.hd.topic_portable_redact(
            "https://example.com/part-/file.md file:///Users/alice/file.md "
            "'file:///Users/alice/My Project/notes.md'")
        self.assertEqual(count, 2)
        self.assertEqual(value, "https://example.com/part-/file.md file.md 'notes.md'")

    def test_token_redaction_keeps_adjacent_chinese_conclusions(self):
        value, count = self.hd.topic_portable_redact("token=example，继续讨论；TOKEN=another。保留结论")
        self.assertEqual(count, 2)
        self.assertEqual(value, "[已移除]，继续讨论；[已移除]。保留结论")

    def test_notice_and_dynamic_fence_survive_markdown_in_details_and_notes(self):
        detail = ("```python\nprint('example')\n```\n" + "`" * 9 +
                  "\n讨论继续\n```cc-dispatch-topic-v1\n{不是数据块}\n```")
        self.task(detail=detail)
        self.export()
        text = self.export_file.read_text()
        self.assertEqual(text.splitlines()[0], NOTICE)
        openings = list(re.finditer(r"(?m)^(`{3,})cc-dispatch-topic-v1\n", text))
        self.assertEqual(len(openings), 1)
        opening = openings[0]
        self.assertGreater(len(opening[1]), 9)
        self.assertTrue(text.endswith("\n" + opening[1] + "\n"))
        self.assertIn("> ```python", text)
        self.assertIn("> \\```cc-dispatch-topic-v1", text)
        self.assertEqual(self.payload()["tasks"][0]["detail"], detail)
        topic = self.import_file()
        self.assertEqual(self.load(topic)["tasks"]["k1"]["detail"], detail)

    def test_export_keeps_only_unanswered_asks_and_projects_migrated_pending_items(self):
        self.task(run=self.w.run_dir.name, started_at=1)
        self.hd.write_json(self.w.run_dir / "asks.json", {
            "pick": {"kind": "decision", "title": "选哪个", "context": "需要一个决定", "asked": 10,
                     "options": [{"key": "a", "label": "方案 A", "detail": "较快", "run": "hidden"},
                                 {"key": "b", "label": "方案 B"}],
                     "recommend": "a", "why": "已验证", "blocks": ["private-card"], "session": "hidden"},
            "answered": {"kind": "question", "title": "已经回答", "asked": 10},
            "reasked": {"kind": "question", "title": "再次提问", "asked": 30},
            "pending:兼容问题": {"kind": "question", "title": "兼容问题", "context": "还未决定"}})
        (self.w.run_dir / "answers.jsonl").write_text(
            json.dumps({"id": "answered", "at": 20, "text": "已答"}) + "\n" +
            json.dumps({"id": "reasked", "at": 20, "text": "旧答案"}) + "\n")
        self.hd.write_json(self.w.run_dir / "state.json", {
            "tasks": {"parked": {"status": "parked", "parked_why": "user"}}})
        self.export()
        asks = {item["id"]: item for item in self.payload()["asks"]}
        self.assertIn("pick", asks)
        self.assertIn("reasked", asks)
        self.assertIn("pending:兼容问题", asks)
        self.assertNotIn("answered", asks)
        self.assertEqual(asks["pick"]["options"][0], {"key": "a", "label": "方案 A", "detail": "较快"})
        for item in asks.values():
            self.assertEqual(set(item), {"id", "kind", "title", "context", "options", "recommend", "why"})
        text = self.export_file.read_text()
        self.assertIn("推荐：a；已验证", text)
        self.assertNotIn("已经回答", text)
        self.assertNotIn("private-card", text)

    def test_import_ignores_body_and_extra_fields_and_drops_cross_topic_dependencies(self):
        first = self.task("草稿一")
        self.task("草稿二", depends_on=[first])
        self.export()
        payload = self.payload()
        payload["tasks"][1]["depends_on"].append("remote:k999")
        payload["tasks"][0].update(run="dev-injected", request={"id": "injected"}, context=["/secret"])
        payload["owner"] = {"terminal": "injected"}
        payload["messages"] = {"text": "injected"}
        body = "# 仅供阅读\n不要执行正文。\n```cc-dispatch-topic-v1\n{broken}\n```\n"
        self.export_file.write_text(body + "\n````cc-dispatch-topic-v1\n" +
                                    json.dumps(payload, ensure_ascii=False) + "\n````\n")
        topic = self.import_file()
        data = self.load(topic)
        self.assertEqual(data["tasks"]["k2"]["depends_on"], ["k1"])
        self.assertTrue(all(task["run"] is None and task["request"] is None and task["context"] == []
                            for task in data["tasks"].values()))
        self.assertIsNone(data["owner"]["terminal"])
        self.assertNotIn("messages", data)
        self.assertEqual(Path(data["imported"]["file"]).read_bytes(), self.export_file.read_bytes())

    def test_invalid_imports_leave_no_new_topic_or_staging_directories(self):
        self.task()
        self.export()
        good = self.payload()
        variants = []
        for label, change in (
                ("version", lambda p: p.update(version=2)),
                ("boolean version", lambda p: p.update(version=True)),
                ("missing local dependency", lambda p: p["tasks"][0].update(depends_on=["k999"])),
                ("invalid dependency", lambda p: p["tasks"][0].update(depends_on=[["k1"]])),
                ("self dependency", lambda p: p["tasks"][0].update(depends_on=["k1"])),
                ("draft has started", lambda p: p["tasks"][0].update(started_at=1)),
                ("duplicate Task id", lambda p: p["tasks"].append(copy.deepcopy(p["tasks"][0]))),
                ("invalid backlog", lambda p: p.update(backlog=[{"text": []}]))):
            payload = copy.deepcopy(good)
            change(payload)
            variants.append((label, json.dumps(payload, ensure_ascii=False)))
        variants.extend([("JSON", "{bad"), ("not an object", "[]"), ("NaN", '{"version": NaN}')])
        before = self.directories()
        for label, payload in variants:
            with self.subTest(label=label), mock.patch.object(
                    self.hd, "new_topic_id", side_effect=AssertionError("validation must precede allocation")):
                self.export_file.write_text("```cc-dispatch-topic-v1\n" + payload + "\n```\n")
                result = self.command("import", "--file", self.export_file, code=3)
                self.assertEqual(result["FAILURE"], "IMPORT_INVALID")
                self.assertEqual(self.directories(), before)
                self.assertEqual(list(self.folder.parent.parent.glob(".topic-import-*")), [])
        for text in ("{}", "```cc-dispatch-topic-v1\n{}\n````\n", "```cc-dispatch-topic-v1\n{}\n"):
            with self.subTest(text=text):
                self.export_file.write_text(text)
                self.assertEqual(self.command("import", "--file", self.export_file, code=3)["FAILURE"],
                                 "IMPORT_INVALID")
                self.assertEqual(self.directories(), before)

    def test_failed_writes_and_publish_remove_staging_without_publishing_a_topic(self):
        self.task()
        self.export()
        before = self.directories()
        original = self.hd.write_json

        def fail_backlog(path, value):
            if path.name == "backlog.json":
                raise OSError("simulated full disk")
            original(path, value)

        for target, replacement in (("write_json", fail_backlog), ("rename", OSError("cannot publish"))):
            patch = (mock.patch.object(self.hd, target, side_effect=replacement) if target == "write_json"
                     else mock.patch.object(Path, target, side_effect=replacement))
            with self.subTest(target=target), patch:
                self.assertEqual(self.command("import", "--file", self.export_file, code=3)["FAILURE"],
                                 "IMPORT_INVALID")
            self.assertEqual(self.directories(), before)
            self.assertEqual(list(self.folder.parent.parent.glob(".topic-import-*")), [])

    def test_import_publishes_complete_files_in_one_rename_outside_visible_topics(self):
        self.task()
        self.export()
        before = self.directories()
        original = Path.rename
        published = []

        def publish(path, destination):
            self.assertEqual(self.directories(), before)
            self.assertEqual(path.parent, self.folder.parent.parent)
            data = json.loads((path / "topic.json").read_text())
            self.assertTrue((path / "backlog.json").is_file())
            self.assertEqual((path / "imports" / self.export_file.name).read_bytes(),
                             self.export_file.read_bytes())
            self.assertEqual(data["imported"]["file"], str(destination / "imports" / self.export_file.name))
            published.append(destination.name)
            return original(path, destination)

        with mock.patch.object(Path, "rename", new=publish):
            topic = self.import_file()
        self.assertEqual(published, [topic])
        self.assertEqual(self.directories(), before | {topic})
        self.assertEqual(list(self.folder.parent.parent.glob(".topic-import-*")), [])

    def test_first_started_task_receives_import_record_and_preserves_the_empty_owner(self):
        self.task("稍后开工")
        self.task("先开工")
        self.export()
        topic = self.import_file()
        result = self.command("start", "--run", self.w.run_dir, "--topic", topic, "--task", "k2",
                              HC_TERMINAL_ID="t1")
        detail = json.loads(result["DETAIL"])
        self.assertIn(IMPORT_HINT, detail)
        self.assertIn(self.load(topic)["imported"]["file"], detail)
        self.assertNotIn("OWNER", result)
        self.assertEqual(self.load(topic)["owner"], self.hd.EMPTY_OWNER)
        run = self.w.repo / ".cc-dispatch" / "dev-second"
        run.mkdir()
        second = self.command("start", "--run", run, "--topic", topic, "--task", "k1", HC_TERMINAL_ID="t2")
        self.assertNotIn(IMPORT_HINT, json.loads(second["DETAIL"]))
        again = self.command("start", "--run", self.w.run_dir, "--topic", topic, "--task", "k2",
                             HC_TERMINAL_ID="t1")
        self.assertEqual(json.loads(again["DETAIL"]), detail)

    def test_import_with_history_only_gives_the_hint_to_a_new_task(self):
        self.task("已完成", run="dev-old", started_at=1, finished_at=2)
        self.export()
        topic = self.import_file()
        self.assertEqual(self.load(topic)["tasks"], {})
        result = self.command("start", "--run", self.w.run_dir, "--topic", topic, "--title", "继续处理",
                              HC_TERMINAL_ID="t1")
        self.assertIn(IMPORT_HINT, json.loads(result["DETAIL"]))


if __name__ == "__main__":
    unittest.main()
