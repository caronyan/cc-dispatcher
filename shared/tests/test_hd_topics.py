"""Topic commands use temporary repositories and fake_hc.py; no live terminals are touched."""
import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from dispatch_fixture import TABLE_FIXTURE
from test_hd_dispatch import Env, HD, module


class Topics(unittest.TestCase):
    def setUp(self):
        self.w = Env()
        self.addCleanup(shutil.rmtree, self.w.root)

    def command(self, name, *args, code=0, **env):
        if name not in ("start", "finish", "list", "init"):
            env.setdefault("HC_TERMINAL_ID", "")
        r = self.w.hd("topic", name, "--repo", str(self.w.repo), *map(str, args), **env)
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        return self.w.kv(r)

    def init(self, title="Topic", **env):
        return self.command("init", "--title", title, **env)["TOPIC"]

    def task(self, topic, title="Task", kind="dev", **extra):
        args = ["--topic", topic, "--title", title, "--kind", kind]
        for key, value in extra.items():
            args.extend(["--" + key.replace("_", "-"), value])
        return self.command("task-add", *args)["TASK"]

    def item(self, topic, text="Backlog"):
        return self.command("backlog-add", "--topic", topic, "--text", text)["ITEM"]

    def topic_path(self, topic):
        return self.w.repo / ".cc-dispatch" / "topics" / topic

    def data(self, topic, name="topic.json"):
        return json.loads((self.topic_path(topic) / name).read_text())

    def alter(self, topic, **changes):
        hd = module()
        with hd.topic_lock(self.w.repo, topic):
            data = hd.load_topic(self.w.repo, topic)
            data.update(changes)
            hd.save_topic(self.w.repo, topic, data)

    def request(self, topic, task=None, items=None, **extra):
        args = ["--topic", topic, "--task" if task else "--items", task or ",".join(items)]
        for key, value in extra.items():
            args.extend(["--" + key.replace("_", "-"), value])
        return self.command("request", *args)

    def start(self, topic=None, task=None, run=None, request=None, terminal=None, **extra):
        args = ["--run", run or self.w.run_dir]
        if topic:
            args.extend(["--topic", topic, "--task", task])
        if request:
            args.extend(["--request", request])
        for key, value in extra.items():
            args.extend(["--" + key.replace("_", "-"), value])
        env = {"HC_TERMINAL_ID": terminal} if terminal is not None else {}
        return self.command("start", *args, **env)

    def new_run(self, name):
        run = self.w.repo / ".cc-dispatch" / name
        run.mkdir()
        return run

    def snapshot(self, topic):
        return {p.name: p.read_bytes() for p in self.topic_path(topic).iterdir() if p.is_file()}

    def test_init_complete_schema_and_owner_without_herdr(self):
        topic = self.init("中文标题", HC_TERMINAL_ID="")
        self.assertRegex(topic, r"^\d{8}-[0-9a-f]{4}$")
        data = self.data(topic)
        self.assertEqual(set(data), {"id", "title", "purpose", "done_when", "created_at", "archived", "paused_at", "paused_runs",
                                     "deleting", "owner", "next_task", "tasks", "next_gig", "gigs"})
        self.assertEqual((data["next_gig"], data["gigs"]), (1, {}))
        self.assertEqual(data["owner"], dict.fromkeys(("terminal", "agent", "session", "space", "cwd")))
        self.assertEqual((data["id"], data["title"], data["next_task"], data["tasks"]),
                         (topic, "中文标题", 1, {}))
        self.assertEqual(self.data(topic, "backlog.json"), {"next_item": 1, "items": []})

    def test_init_keeps_empty_owner_and_rejects_owner_argument(self):
        self.w.patch("parent", cwd=str(self.w.repo))
        current = self.data(self.init(CLAUDE_CODE_SESSION_ID="session-x"))["owner"]
        self.assertEqual(current, module().EMPTY_OWNER)
        self.command("init", "--title", "Other", "--owner", "t9", code=2)
        self.assertNotIn(["get", "t9", "--json"], self.w.hc_state()["calls"])

    def test_topic_commands_list_their_repository_once_for_the_panel(self):
        repos = self.w.root / "repos"
        self.init(CC_DISPATCH_REPOS=str(repos))
        self.init(CC_DISPATCH_REPOS=str(repos))
        self.assertEqual(repos.read_text().splitlines(), [str(self.w.repo)])

    def test_repo_defaults_to_git_top_and_accepts_repo_before_subcommand(self):
        r = subprocess.run([sys.executable, str(HD), "topic", "init", "--title", "Default"],
                           cwd=self.w.run_dir, env=self.w.env(HC_TERMINAL_ID=""),
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(self.topic_path(self.w.kv(r)["TOPIC"]).exists())
        r = self.w.hd("topic", "--repo", str(self.w.repo), "init", "--title", "Explicit",
                      HC_TERMINAL_ID="")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(self.topic_path(self.w.kv(r)["TOPIC"]).exists())

    def test_task_and_backlog_crud_keep_monotonic_ids_and_dependencies(self):
        topic = self.init()
        b1 = self.item(topic)
        k1 = self.task(topic, detail="First", from_backlog=b1)
        k2 = self.task(topic, kind="review", depends=k1)
        self.command("task-edit", "--topic", topic, "--task", k2, "--title", "Second",
                     "--kind", "test", "--detail", "Changed", "--depends", k1)
        tasks = self.data(topic)["tasks"]
        self.assertEqual(tasks[k1]["from_backlog"], b1)
        self.assertEqual((tasks[k2]["title"], tasks[k2]["kind"], tasks[k2]["detail"], tasks[k2]["depends_on"]),
                         ("Second", "test", "Changed", [k1]))
        self.assertEqual(set(tasks[k1]), {"title", "kind", "detail", "context", "depends_on", "from_backlog",
                                         "parent_task", "work_repo", "run", "agent", "request", "consumed_request",
                                         "summary_line", "artifacts", "created_at", "started_at", "finished_at",
                                         "end_event"})
        self.assertEqual(self.command("task-rm", "--topic", topic, "--task", k2)["REMOVED"], k2)
        self.assertEqual(self.task(topic), "k3")
        self.command("backlog-edit", "--topic", topic, "--item", b1, "--text", "Changed")
        self.assertEqual(self.data(topic, "backlog.json")["items"][0]["text"], "Changed")
        self.assertEqual(self.command("backlog-rm", "--topic", topic, "--item", b1)["REMOVED"], b1)
        self.assertEqual(self.item(topic), "b2")

    def test_missing_objects_have_failure_codes(self):
        self.assertEqual(self.command("task-add", "--topic", "missing", "--title", "T", "--kind", "dev",
                                      code=3)["FAILURE"], "TOPIC_NOT_FOUND")
        topic = self.init()
        self.assertEqual(self.command("task-edit", "--topic", topic, "--task", "k99", "--title", "T",
                                      code=3)["FAILURE"], "TASK_NOT_FOUND")
        self.assertEqual(self.command("backlog-rm", "--topic", topic, "--item", "b99",
                                      code=3)["FAILURE"], "ITEM_NOT_FOUND")

    def test_task_edit_invalidates_only_changed_kind_or_detail(self):
        topic = self.init()
        task = self.task(topic)
        first = self.request(topic, task)["REQUEST"]
        self.command("task-edit", "--topic", topic, "--task", task, "--title", "Renamed",
                     "--kind", "dev", "--detail", "")
        self.assertEqual(self.data(topic)["tasks"][task]["request"]["id"], first)
        for flag, value in (("--kind", "review"), ("--detail", "New detail")):
            self.command("task-edit", "--topic", topic, "--task", task, flag, value)
            self.assertIsNone(self.data(topic)["tasks"][task]["request"])
            self.request(topic, task)

    def test_task_context_is_kept_with_the_draft_and_given_to_its_agent_at_start(self):
        topic = self.init()
        imported = self.w.root / "讨论.md"
        imported.write_text("# 方案\n", encoding="utf-8")
        missing = self.command("task-add", "--topic", topic, "--title", "T", "--kind", "dev",
                               "--context", str(self.w.root / "gone.md"), code=2)
        self.assertEqual(missing["FAILURE"], "CONTEXT_MISSING")
        task = self.task(topic, detail="Do it", context=str(imported))
        self.assertEqual(self.data(topic)["tasks"][task]["context"], [str(imported.resolve())])
        self.request(topic, task)
        self.command("task-edit", "--topic", topic, "--task", task, "--context", str(imported))
        self.assertIsNotNone(self.data(topic)["tasks"][task]["request"], "an unchanged list keeps the request")
        self.command("task-edit", "--topic", topic, "--task", task, "--clear-context")
        self.assertEqual(self.data(topic)["tasks"][task]["context"], [])
        self.assertIsNone(self.data(topic)["tasks"][task]["request"], "changing the discussions withdraws the request")
        self.command("task-edit", "--topic", topic, "--task", task, "--context", str(imported))
        detail = json.loads(self.start(topic, task)["DETAIL"])
        self.assertTrue(detail.startswith("Do it\n\n"), detail)
        self.assertIn(str(imported.resolve()), detail)
        self.assertIn("开始前先读完", detail)

    def test_backlog_edit_invalidates_request_and_returns_to_open(self):
        topic = self.init()
        item = self.item(topic)
        self.request(topic, items=[item])
        self.command("backlog-edit", "--topic", topic, "--item", item, "--text", "New text")
        saved = self.data(topic, "backlog.json")["items"][0]
        self.assertEqual((saved["status"], saved["request"]), ("open", None))

    def test_bound_tasks_reject_edit_remove_and_request(self):
        topic = self.init()
        task = self.task(topic)
        self.start(topic, task)
        before = self.snapshot(topic)
        for command, args in (("task-edit", ["--title", "Changed"]), ("task-rm", []), ("request", [])):
            result = self.command(command, "--topic", topic, "--task", task, *args, code=3)
            self.assertEqual(result["FAILURE"], "TASK_BOUND")
        self.assertEqual(self.snapshot(topic), before)

    def test_dispatch_messages_select_table_agent_or_explicit_agent(self):
        topic = self.init()
        self.alter(topic, owner={"agent": "claude"})
        task = self.task(topic, kind="research")
        first = self.request(topic, task)
        self.assertEqual(json.loads(first["MESSAGE"]),
                         f"/cc-herdr-dispatch-research --topic {topic} --task {task} --request {first['REQUEST']}")
        other = self.request(topic, task, target="new_tab", agent="codex")
        self.assertNotEqual(first["REQUEST"], other["REQUEST"])
        self.assertEqual(json.loads(other["MESSAGE"]),
                         f"按 cc-herdr-dispatch-research skill 执行，参数：--topic {topic} --task {task}"
                         f" --request {other['REQUEST']}")
        saved = self.data(topic)["tasks"][task]["request"]
        self.assertEqual(set(saved), {"id", "type", "target", "agent", "at", "delivered_at", "approved"})
        self.assertEqual((saved["type"], saved["target"], saved["agent"]), ("dispatch", "new_tab", "codex"))
        self.assertEqual(saved["approved"], {"by": "user"})
        owner = self.data(topic)["owner"]
        owner["agent"] = "agy"
        self.alter(topic, owner=owner)
        self.assertTrue(json.loads(self.request(topic, task)["MESSAGE"]).startswith("/cc-herdr-dispatch-"))

    def test_request_cancel_and_resend_preserve_request_identity(self):
        topic = self.init()
        task = self.task(topic)
        rid = self.request(topic, task)["REQUEST"]
        hd = module()
        with hd.topic_lock(self.w.repo, topic):
            data = hd.load_topic(self.w.repo, topic)
            data["tasks"][task]["request"]["delivered_at"] = 12
            hd.save_topic(self.w.repo, topic, data)
        self.assertEqual(self.command("request", "--topic", topic, "--task", task, "--resend"), {"REQUEST": rid})
        self.assertIsNone(self.data(topic)["tasks"][task]["request"]["delivered_at"])
        self.assertEqual(self.command("request", "--topic", topic, "--task", task, "--cancel"), {"CANCELLED": rid})
        self.assertIsNone(self.data(topic)["tasks"][task]["request"])
        self.assertEqual(self.command("request", "--topic", topic, "--task", task, "--resend",
                                      code=3)["FAILURE"], "REQUEST_STALE")

    def test_refine_request_message_cancel_and_resend(self):
        topic = self.init()
        items = [self.item(topic), self.item(topic)]
        result = self.request(topic, items=items, type="refine")
        rid = result["REQUEST"]
        message = json.loads(result["MESSAGE"])
        self.assertIn(f"backlog 条目 {','.join(items)}", message)
        self.assertIn(str(self.topic_path(topic) / "backlog.json"), message)
        self.assertIn(f"python3 {HD} topic refined --topic {topic} --ack {rid}", message)
        self.assertTrue(message.endswith("只建草稿，不要派发。"))
        for item in self.data(topic, "backlog.json")["items"]:
            self.assertEqual((item["status"], item["request"]["id"]), ("refining", rid))
        args = ["--topic", topic, "--items", ",".join(items)]
        self.assertEqual(self.command("request", *args, "--resend"), {"REQUEST": rid})
        self.assertEqual(self.command("request", *args, "--cancel"), {"CANCELLED": rid})
        self.assertTrue(all(i["request"] is None and i["status"] == "open"
                            for i in self.data(topic, "backlog.json")["items"]))

    def test_request_and_start_refuse_paused_archived_or_deleting_topics(self):
        topic = self.init()
        task = self.task(topic)
        for field, failure in (("paused_at", "TOPIC_PAUSED"), ("archived", "TOPIC_ARCHIVED"),
                               ("deleting", "TOPIC_DELETING")):
            with self.subTest(field=field):
                self.alter(topic, **{field: 1})
                before = self.snapshot(topic)
                for name, args in (("request", ["--topic", topic, "--task", task]),
                                   ("start", ["--run", self.w.run_dir, "--topic", topic, "--task", task])):
                    result = self.command(name, *args, code=3)
                    self.assertEqual(result["FAILURE"], failure)
                self.assertEqual(self.snapshot(topic), before)
                self.alter(topic, **{field: None})

    def test_additions_refuse_archived_or_deleting_topics(self):
        topic = self.init()
        self.alter(topic, archived=1)
        for name, args in (("task-add", ["--title", "T", "--kind", "dev"]),
                           ("backlog-add", ["--text", "B"])):
            self.assertEqual(self.command(name, "--topic", topic, *args, code=3)["FAILURE"], "TOPIC_ARCHIVED")
        self.alter(topic, archived=None, deleting=1)
        self.assertEqual(self.command("task-add", "--topic", topic, "--title", "T", "--kind", "dev",
                                      code=3)["FAILURE"], "TOPIC_DELETING")

    def test_start_explicit_consumes_request_and_preserves_other_state(self):
        topic = self.init()
        task = self.task(topic, detail="需求\n第二行")
        rid = self.request(topic, task)["REQUEST"]
        (self.w.run_dir / "state.json").write_text(json.dumps({"tasks": {"old": "value"}}))
        result = self.start(topic, task, request=rid)
        self.assertEqual((result["TOPIC"], result["TASK"], json.loads(result["DETAIL"])),
                         (topic, task, "需求\n第二行"))
        saved = self.data(topic)["tasks"][task]
        self.assertEqual((saved["run"], saved["agent"], saved["request"], saved["consumed_request"]),
                         (self.w.run_dir.name, "claude", None, rid))
        self.assertIsNotNone(saved["started_at"])
        self.assertEqual(json.loads((self.w.run_dir / "state.json").read_text()),
                         {"tasks": {"old": "value"}, "topic": topic, "task": task})
        (self.w.run_dir / "state.json").unlink()
        self.assertEqual(self.start(topic, task, request=rid)["TASK"], task)
        self.assertEqual(self.data(topic)["tasks"][task]["started_at"], saved["started_at"])

    def test_start_records_the_main_agents_session_for_a_run_without_helpers(self):
        topic = self.init()
        task = self.task(topic)
        self.command("start", "--run", self.w.run_dir, "--topic", topic, "--task", task,
                     CLAUDE_CODE_SESSION_ID="sess-main")
        self.assertEqual(self.data(topic)["tasks"][task]["session"], "sess-main")

    def test_start_with_no_arguments_creates_topic_and_retry_finds_it(self):
        result = self.start(title="Fresh")
        topic, task = result["TOPIC"], result["TASK"]
        self.assertEqual(self.data(topic)["title"], "Fresh")
        self.assertEqual(self.data(topic)["tasks"][task]["title"], "Fresh")
        self.assertEqual(self.data(topic, "backlog.json"), {"next_item": 1, "items": []})
        (self.w.run_dir / "state.json").unlink()
        repeated = self.start(title="Ignored on retry")
        self.assertEqual((repeated["TOPIC"], repeated["TASK"]), (topic, task))
        self.assertEqual(len(list(self.topic_path(topic).parent.glob("*/topic.json"))), 1)

    def test_start_default_title_and_kind_come_from_run(self):
        result = self.start()
        task = self.data(result["TOPIC"])["tasks"][result["TASK"]]
        self.assertEqual((task["title"], task["kind"]), (self.w.run_dir.name, "dev"))

    def test_run_topic_reads_binding_without_writing_state(self):
        topic = self.start()["TOPIC"]
        state = self.w.run_dir / "state.json"
        hd = module()
        for contents in (state.read_bytes(), b'{ "phase": "implement", "tasks": {} }\n', None):
            with self.subTest(state=contents):
                if contents is None:
                    state.unlink()
                else:
                    state.write_bytes(contents)
                with mock.patch.object(hd, "write_json") as write:
                    self.assertEqual(hd.run_topic(self.w.run_dir), topic)
                write.assert_not_called()
                if contents is None:
                    self.assertFalse(state.exists())
                else:
                    self.assertEqual(state.read_bytes(), contents)

    def test_start_without_herdr_recovers_authoritative_binding_despite_stale_state(self):
        result = self.command("start", "--run", self.w.run_dir, HC_TERMINAL_ID="")
        topic, task = result["TOPIC"], result["TASK"]
        self.assertIsNone(self.data(topic)["tasks"][task]["agent"])
        (self.w.run_dir / "state.json").write_text('{"topic":"missing","task":"k999","extra":true}')
        retry = self.command("start", "--run", self.w.run_dir, HC_TERMINAL_ID="")
        self.assertEqual((retry["TOPIC"], retry["TASK"]), (topic, task))
        self.assertEqual(json.loads((self.w.run_dir / "state.json").read_text()),
                         {"topic": topic, "task": task, "extra": True})

    def test_unrelated_broken_topic_does_not_block_start(self):
        broken = self.topic_path("00000000-bad0")
        broken.mkdir(parents=True)
        (broken / "topic.json").write_text("{broken")
        self.assertEqual(self.start()["TASK"], "k1")

    def test_parent_start_inherits_topic_and_parent_task(self):
        original = self.start()
        child = self.new_run("test-child")
        result = self.start(run=child, parent=self.w.run_dir, title="Child")
        self.assertEqual(result["TOPIC"], original["TOPIC"])
        saved = self.data(result["TOPIC"])["tasks"][result["TASK"]]
        self.assertEqual((saved["kind"], saved["parent_task"], saved["run"]),
                         ("test", original["TASK"], child.name))
        self.assertEqual(self.start(run=child, parent=self.w.run_dir)["TASK"], result["TASK"])
        self.assertEqual(len(self.data(result["TOPIC"])["tasks"]), 2)

    def test_start_with_only_a_topic_adds_a_task_there_and_retry_finds_it(self):
        original = self.start(title="Build")
        self.command("finish", "--run", self.w.run_dir, "--line", "Built")
        review = self.new_run("review-later")
        args = ("start", "--run", review, "--topic", original["TOPIC"], "--title", "Review the build")
        result = self.command(*args)
        self.assertEqual(result["TOPIC"], original["TOPIC"])
        self.assertNotEqual(result["TASK"], original["TASK"])
        saved = self.data(original["TOPIC"])["tasks"][result["TASK"]]
        self.assertEqual((saved["kind"], saved["run"], saved["title"], saved.get("parent_task")),
                         ("review", review.name, "Review the build", None))
        self.assertEqual(self.command(*args)["TASK"], result["TASK"])
        self.assertEqual(len(self.data(original["TOPIC"])["tasks"]), 2)
        self.command("start", "--run", self.new_run("test-x"), "--topic", original["TOPIC"],
                     "--parent", review, code=2)

    def test_starts_in_an_unowned_topic_keep_it_unowned(self):
        topic = self.init("Made outside herdr", HC_TERMINAL_ID="")
        self.assertIsNone(self.data(topic)["owner"]["terminal"])
        self.command("start", "--run", self.w.run_dir, "--topic", topic)
        self.assertEqual(self.data(topic)["owner"], module().EMPTY_OWNER)
        self.command("start", "--run", self.new_run("dev-next"), "--topic", topic, HC_TERMINAL_ID="t2")
        self.assertEqual(self.data(topic)["owner"], module().EMPTY_OWNER)

    def test_list_shows_every_open_topic_and_its_tasks(self):
        mine = self.start(title="Build")
        self.command("finish", "--run", self.w.run_dir, "--line", "built it", "--outcome", "done")
        other = self.init("Someone else's", HC_TERMINAL_ID="w9:9")
        gone = self.init("Archived")
        self.alter(gone, archived=1)
        self.alter(self.init("Deleting"), deleting=1)
        r = self.w.hd("topic", "list", "--repo", str(self.w.repo))
        self.assertEqual(r.returncode, 0, r.stderr)
        blocks = [f"TOPIC {mine['TOPIC']}\tBuild\n  目的：未写\n  完成标准：未写\n"
                  f"  {mine['TASK']}\tdev\t{self.w.run_dir.name}\tBuild\tbuilt it\n",
                  f"TOPIC {other}\tSomeone else's\n  目的：未写\n  完成标准：未写\n"]
        self.assertEqual(r.stdout, "".join(sorted(blocks)) + "TOPICS=2\n")

    def list_json(self):
        r = self.w.hd("topic", "list", "--repo", str(self.w.repo), "--json")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return json.loads(r.stdout)

    def test_list_json_only_returns_open_topics_and_public_fields(self):
        self.assertEqual(self.list_json(), {"topics": []})
        self.alter(self.init("Archived"), archived=1)
        self.alter(self.init("Deleting"), deleting=1)
        empty = self.init("空")
        topic = self.command("init", "--title", "建设", "--purpose", "改进", "--done-when", "通过验收")["TOPIC"]
        task = self.task(topic, title="实现", detail="内部说明")
        self.start(topic, task)
        artifact = (self.w.root / "结果.md").resolve()
        artifact.write_text("结果")
        self.command("finish", "--run", self.w.run_dir, "--line", "实现了一部分", "--done", "一\n二",
                     "--open", "三", "--outcome", "partial", "--artifact", artifact)
        finished = self.data(topic)["tasks"][task]["finished_at"]
        self.assertIsInstance(finished, (int, float))
        expected = [
            {"id": empty, "title": "空", "purpose": None, "done_when": None, "tasks": []},
            {"id": topic, "title": "建设", "purpose": "改进", "done_when": "通过验收", "tasks": [
                {"id": task, "kind": "dev", "status": "done", "title": "实现", "run": self.w.run_dir.name,
                 "parent_task": None, "summary_line": "实现了一部分", "summary_done": "一\n二", "summary_open": "三",
                 "outcome": "partial", "artifacts": [str(artifact)], "finished_at": finished},
            ]},
        ]
        self.assertEqual(self.list_json(), {"topics": sorted(expected, key=lambda t: t["id"])})

    def test_list_json_derives_status_and_reads_missing_fields_as_null(self):
        topic = self.init()
        self.alter(topic, tasks={
            "k1": {"kind": "review", "title": "旧结论", "status": "done", "finished_at": 12.5},
            "k2": {"kind": "test", "title": "子任务", "parent_task": "k1", "artifacts": []},
        })
        before = self.snapshot(topic)
        first, second = self.list_json()["topics"][0]["tasks"]
        self.assertEqual(first, {"id": "k1", "kind": "review", "title": "旧结论", "status": "done",
                                 "run": None, "parent_task": None, "summary_line": None, "summary_done": None,
                                 "summary_open": None, "outcome": None, "artifacts": None, "finished_at": 12.5})
        self.assertEqual((second["parent_task"], second["artifacts"], second["finished_at"], second["status"]),
                         ("k1", [], None, "draft"))
        self.assertEqual(self.snapshot(topic), before)

    def test_start_refuses_stale_taken_or_mismatched_requests(self):
        topic = self.init()
        task = self.task(topic)
        old = self.request(topic, task)["REQUEST"]
        current = self.request(topic, task)["REQUEST"]
        args = ["--run", self.w.run_dir, "--topic", topic, "--task", task]
        before = self.snapshot(topic)
        self.assertEqual(self.command("start", *args, "--request", old, code=3)["FAILURE"], "REQUEST_STALE")
        wrong_run = self.new_run("review-other")
        self.assertEqual(self.command("start", "--run", wrong_run, "--topic", topic, "--task", task,
                                      "--request", current, code=3)["FAILURE"], "KIND_MISMATCH")
        self.assertEqual(self.snapshot(topic), before)
        self.start(topic, task, request=current)
        other_run = self.new_run("dev-second")
        self.assertEqual(self.command("start", "--run", other_run, "--topic", topic, "--task", task,
                                      "--request", current, code=3)["FAILURE"], "TASK_TAKEN")
        self.assertEqual(self.command("start", *args, "--request", old, code=3)["FAILURE"], "REQUEST_STALE")

    def test_start_after_detail_edit_refuses_delivered_request(self):
        topic = self.init()
        task = self.task(topic)
        rid = self.request(topic, task)["REQUEST"]
        self.command("task-edit", "--topic", topic, "--task", task, "--detail", "Changed")
        before = self.snapshot(topic)
        self.assertEqual(self.command("start", "--run", self.w.run_dir, "--topic", topic, "--task", task,
                                      "--request", rid, code=3)["FAILURE"], "REQUEST_STALE")
        self.assertEqual(self.snapshot(topic), before)

    def test_start_repairs_an_interrupted_state_write_for_every_entry(self):
        hd = module()
        for entry in ("explicit", "fresh", "parent"):
            with self.subTest(entry=entry):
                if entry == "explicit":
                    topic = self.init()
                    task = self.task(topic)
                    rid = self.request(topic, task)["REQUEST"]
                    args = ["--topic", topic, "--task", task, "--request", rid]
                    run = self.w.run_dir
                elif entry == "fresh":
                    run = self.new_run("dev-fresh")
                    args = []
                else:
                    run = self.new_run("test-retry")
                    args = ["--parent", str(self.w.run_dir)]
                argv = [str(HD), "topic", "start", "--run", str(run), *args]
                original = hd.write_json
                calls = []

                def interrupted(path, value):
                    if path.name in ("topic.json", "state.json"):
                        calls.append(path.name)
                    if path == run / "state.json":
                        raise OSError("interrupted")
                    original(path, value)

                terminal = "t2" if entry == "fresh" else "t1"
                with mock.patch.dict(os.environ, self.w.env(HC_TERMINAL_ID=terminal)), mock.patch.object(sys, "argv", argv):
                    with mock.patch.object(hd, "write_json", side_effect=interrupted), \
                            mock.patch.object(hd.store, "write_json", side_effect=interrupted):
                        with self.assertRaisesRegex(OSError, "interrupted"):
                            hd.main()
                self.assertEqual(calls, ["topic.json", "state.json"])
                self.assertFalse((run / "state.json").exists())
                found = hd.topic_binding(self.w.repo, run)
                result = self.command("start", "--run", run, *args, HC_TERMINAL_ID=terminal)
                self.assertEqual((result["TOPIC"], result["TASK"]), found)
                self.assertEqual(json.loads((run / "state.json").read_text()),
                                 {"topic": found[0], "task": found[1]})

    def test_finish_records_state_and_summary_without_duplicate_conclusion(self):
        result = self.start()
        topic, task = result["TOPIC"], result["TASK"]
        line = "实现完成\n验证通过"
        made = self.w.root / "结果" / '"a".md'
        made.parent.mkdir()
        made.write_text("a")
        made = made.resolve()
        args = ["--run", self.w.run_dir, "--line", line, "--artifact", made, "--artifact", made]
        self.assertEqual(self.command("finish", *args)["FINISHED"], task)
        summary = self.topic_path(topic) / "summary.md"
        expected = f'## {task} {self.w.run_dir.name}（dev）\n{line}\n产物：{made}\n\n'
        self.assertEqual(summary.read_text(), expected)
        self.command("finish", *args)
        self.assertEqual(summary.read_text(), expected)
        saved = self.data(topic)["tasks"][task]
        state = json.loads((self.w.run_dir / "state.json").read_text())
        self.assertEqual((saved["summary_line"], saved["artifacts"]), (line, [str(made)]))
        self.assertIsNone(saved["outcome"])
        self.assertEqual(saved["finished_at"], state["finished"])
        self.command("finish", "--run", self.w.run_dir, "--line", "更新结论")
        self.assertTrue(summary.read_text().endswith("更新结论\n\n"))
        self.assertEqual(summary.read_text().count("产物："), 1)

    def test_finish_records_what_was_done_and_what_is_left_for_the_timeline(self):
        result = self.start()
        topic, task = result["TOPIC"], result["TASK"]
        log = (self.w.root / "log.md")
        log.write_text("log")
        log = log.resolve()
        self.command("finish", "--run", self.w.run_dir, "--line", "做完了",
                     "--done", "- 加了命令\n- 补了测试", "--open", "等你定默认值", "--artifact", log)
        saved = self.data(topic)["tasks"][task]
        self.assertEqual((saved["summary_done"], saved["summary_open"]), ("- 加了命令\n- 补了测试", "等你定默认值"))
        self.assertEqual((self.topic_path(topic) / "summary.md").read_text(),
                         f"## {task} {self.w.run_dir.name}（dev）\n做完了\n已完成：\n- 加了命令\n- 补了测试\n"
                         f"遗留待决：\n等你定默认值\n产物：{log}\n\n")
        self.command("finish", "--run", self.w.run_dir, "--line", "又做完了")
        saved = self.data(topic)["tasks"][task]
        self.assertEqual((saved["summary_done"], saved["summary_open"]), (None, None))

    def test_finish_validates_outcome_and_appends_when_only_outcome_changes(self):
        result = self.start()
        topic, task = result["TOPIC"], result["TASK"]
        args = ["--run", self.w.run_dir, "--line", "同一句结论"]
        before = self.snapshot(topic)
        self.command("finish", *args, "--outcome", "invalid", code=2)
        self.assertEqual(self.snapshot(topic), before)
        summary = self.topic_path(topic) / "summary.md"
        for count, outcome in enumerate(("blocked", "partial", "done", None, "done"), 1):
            options = ["--outcome", outcome] if outcome else []
            self.command("finish", *args, *options)
            self.assertEqual(self.data(topic)["tasks"][task]["outcome"], outcome)
            text = summary.read_text()
            self.assertEqual(text.count("同一句结论"), count)
            self.command("finish", *args, *options)
            self.assertEqual(summary.read_text(), text)
        self.command("finish", "--run", self.w.run_dir, "--line", "另一句结论", "--outcome", "done")
        self.command("finish", *args)
        self.command("finish", "--run", self.w.run_dir, "--line", "另一句结论")
        self.assertTrue(summary.read_text().endswith("另一句结论\n\n"))

    def test_every_skill_finish_line_asks_for_outcome_and_summary(self):
        root = Path(__file__).resolve().parents[2]
        for skill in sorted((root / "skills").glob("cc-herdr-dispatch-*/SKILL.md")):
            for line in skill.read_text().splitlines():
                if '$HD topic finish --run "$RD"' not in line:
                    continue
                self.assertIn("--outcome", line, skill.parent.name)
                if "RUNS=0" not in line:
                    self.assertIn("--done", line, f"{skill.parent.name}: topic finish 要带 --done（已完成）和 --open（遗留待决），面板时间线靠它们")
                    self.assertIn("--open", line, skill.parent.name)

    def test_edit_sets_purpose_and_done_criterion_and_list_shows_them(self):
        topic = self.command("init", "--title", "T", "--purpose", "让面板更清楚")["TOPIC"]
        self.assertEqual((self.data(topic)["purpose"], self.data(topic)["done_when"]), ("让面板更清楚", None))
        self.assertEqual(self.command("edit", "--topic", topic, "--done-when", "面板能看到目的")["UPDATED"], topic)
        self.command("edit", "--topic", topic, "--purpose", " ")
        data = self.data(topic)
        self.assertEqual((data["title"], data["purpose"], data["done_when"]), ("T", None, "面板能看到目的"))
        self.command("edit", "--topic", topic, code=2)
        self.command("edit", "--topic", topic, "--title", " ", code=2)
        self.alter(topic, archived=1)
        self.command("edit", "--topic", topic, "--purpose", "x", code=3)

    def test_finish_keeps_every_artifact_refuses_missing_ones_and_suggests_next_kinds(self):
        result = self.start()
        topic, task = result["TOPIC"], result["TASK"]
        files = []
        for name in ("plan.md", "notes.md"):
            (self.w.root / name).write_text(name)
            files.append(str((self.w.root / name).resolve()))
        r = self.w.hd("topic", "finish", "--repo", str(self.w.repo), "--run", str(self.w.run_dir), "--line", "x",
                      "--artifact", files[0], "--artifact", str(self.w.root / "gone.md"))
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("ARTIFACT_MISSING", r.stdout + r.stderr)
        self.assertIsNone(self.data(topic)["tasks"][task]["finished_at"])
        r = self.w.hd("topic", "finish", "--repo", str(self.w.repo), "--run", str(self.w.run_dir), "--line", "x",
                      "--artifact", files[0], "--artifact", files[1])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        saved = self.data(topic)["tasks"][task]
        self.assertEqual(saved["artifacts"], files)
        table = json.loads(Path(os.environ["CC_HD_TABLE"]).read_text())
        expected = [s for s in table["tasks"]["dev"].get("next", []) if s["kind"] in module().TOPIC_KINDS]
        self.assertTrue(expected, "派发表给 dev 写了下一步建议")
        self.assertEqual(saved["next"], expected)
        self.assertEqual([l.split("=", 1)[1] for l in r.stdout.splitlines() if l.startswith("NEXT=")],
                         [f"{s['kind']}\t{s['why']}\t{table['tasks'][s['kind']]['gate']}" for s in expected])

    def test_a_task_can_work_in_another_repository_and_start_says_where(self):
        other = self.w.root / "other repo"
        (other / ".git").mkdir(parents=True)
        topic = self.init()
        task = self.task(topic, work_repo=other)
        self.assertEqual(self.data(topic)["tasks"][task]["work_repo"], str(other.resolve()))
        self.command("task-add", "--topic", topic, "--title", "x", "--kind", "dev", "--work-repo", self.w.root, code=2)
        own = self.task(topic, "own", work_repo=self.w.repo)
        self.assertIsNone(self.data(topic)["tasks"][own]["work_repo"])
        rid = self.request(topic, task)["REQUEST"]
        result = self.start(topic, task, request=rid)
        self.assertEqual(result["WORK_REPO"], str(other.resolve()))
        self.assertNotIn("WORK_REPO", self.start(topic, own, run=self.new_run("dev-own"), terminal="t2"))
        child = self.start(run=self.new_run("test-child"), parent=self.w.run_dir)
        self.assertEqual(child["WORK_REPO"], str(other.resolve()), "子运行沿用父 Task 的仓库")
        draft = self.task(topic, "draft", work_repo=other)
        self.command("task-edit", "--topic", topic, "--task", draft, "--work-repo", "")
        self.assertIsNone(self.data(topic)["tasks"][draft]["work_repo"])

    def test_inputs_copies_finished_upstream_artifacts_into_the_run(self):
        topic = self.init()
        first = self.task(topic, "调研", kind="research")
        second = self.task(topic, "开发", depends=first)
        upstream = self.new_run("research-up")
        self.start(topic, first, run=upstream)
        plan = self.w.root / "plan.md"
        plan.write_text("方案")
        gone = self.w.root / "gone.md"
        gone.write_text("x")
        self.command("finish", "--run", upstream, "--line", "方案定了", "--artifact", plan, "--artifact", gone)
        gone.unlink()
        self.start(topic, second)
        r = self.w.hd("topic", "inputs", "--repo", str(self.w.repo), "--run", str(self.w.run_dir))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        copied = self.w.run_dir / "inputs" / f"{topic}-{first}" / "plan.md"
        self.assertEqual(copied.read_text(), "方案")
        self.assertIn(f"INPUT={topic}:{first}\tresearch\t调研\t方案定了\t{copied}", r.stdout)
        self.assertIn(f"INPUT_MISSING={gone.resolve()}", r.stdout)
        self.assertIn("INPUTS=1", r.stdout)

    def test_finish_unbound_run_refuses_without_writes(self):
        self.assertEqual(self.command("finish", "--run", self.w.run_dir, "--line", "Done",
                                      code=3)["FAILURE"], "NO_TOPIC")
        self.assertFalse((self.w.run_dir / "state.json").exists())

    def test_refined_creates_drafts_once_and_records_all_items(self):
        topic = self.init()
        items = [self.item(topic), self.item(topic)]
        rid = self.request(topic, items=items)["REQUEST"]
        drafts = [{"title": "草稿一", "kind": "research", "detail": "中文\n引号\""},
                  {"title": "草稿二", "kind": "dev", "depends_on": ["k1"]}]
        path = self.w.root / "drafts.json"
        path.write_text(json.dumps(drafts))
        args = ["--topic", topic, "--ack", rid, "--drafts", path]
        self.assertEqual(self.command("refined", *args), {"TASKS": "k1,k2"})
        tasks = self.data(topic)["tasks"]
        self.assertEqual((tasks["k1"]["detail"], tasks["k2"]["detail"], tasks["k2"]["depends_on"]),
                         ("中文\n引号\"", "", ["k1"]))
        self.assertTrue(all(t["from_backlog"] == items[0] and t["run"] is None for t in tasks.values()))
        for item in self.data(topic, "backlog.json")["items"]:
            self.assertEqual((item["status"], item["task_ids"], item["request"]), ("refined", ["k1", "k2"], None))
        before = self.snapshot(topic)
        self.assertEqual(self.command("refined", *args), {"TASKS": "k1,k2"})
        self.assertEqual(self.snapshot(topic), before)

    def test_refined_rejects_whole_request_if_one_member_changes(self):
        for action in ("edit", "remove", "cancel", "replace"):
            with self.subTest(action=action):
                topic = self.init()
                items = [self.item(topic), self.item(topic)]
                rid = self.request(topic, items=items)["REQUEST"]
                if action == "edit":
                    self.command("backlog-edit", "--topic", topic, "--item", items[0], "--text", "Changed")
                elif action == "remove":
                    self.command("backlog-rm", "--topic", topic, "--item", items[0])
                elif action == "cancel":
                    self.command("request", "--topic", topic, "--items", items[0], "--cancel")
                else:
                    self.request(topic, items=[items[0]])
                before = self.snapshot(topic)
                result = self.command("refined", "--topic", topic, "--ack", rid, "--drafts",
                                      '[{"title":"Draft","kind":"dev"}]', code=3)
                self.assertEqual(result["FAILURE"], "REQUEST_STALE")
                self.assertEqual(self.snapshot(topic), before)
                self.assertEqual(self.data(topic)["tasks"], {})

    def test_refined_rejects_bad_drafts_before_writing(self):
        topic = self.init()
        item = self.item(topic)
        rid = self.request(topic, items=[item])["REQUEST"]
        for drafts in ('[{"title":"T","kind":"unknown"}]', '[{"title":"T","kind":"dev","depends_on":[3]}]', "{}"):
            with self.subTest(drafts=drafts):
                before = self.snapshot(topic)
                self.command("refined", "--topic", topic, "--ack", rid, "--drafts", drafts, code=2)
                self.assertEqual(self.snapshot(topic), before)

    def test_refined_empty_drafts_are_idempotent(self):
        topic = self.init()
        rid = self.request(topic, items=[self.item(topic)])["REQUEST"]
        args = ["--topic", topic, "--ack", rid, "--drafts", "[]"]
        self.assertEqual(self.command("refined", *args), {"TASKS": ""})
        before = self.snapshot(topic)
        self.assertEqual(self.command("refined", *args), {"TASKS": ""})
        self.assertEqual(self.snapshot(topic), before)

    def test_concurrent_processes_add_forty_tasks_without_lost_updates(self):
        topic = self.init()
        script = (
            "import contextlib,io,sys\n"
            "sys.path.insert(0, sys.argv[1])\n"
            "import hd_dispatch as hd\n"
            "repo,topic=sys.argv[2:]\n"
            "for n in range(20):\n"
            " sys.argv=['hd_dispatch.py','topic','task-add','--repo',repo,"
            "'--topic',topic,'--title',str(n),'--kind','dev']\n"
            " with contextlib.redirect_stdout(io.StringIO()): hd.main()\n"
        )
        argv = [sys.executable, "-c", script, str(HD.parent), str(self.w.repo), topic]
        processes = [subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                      text=True, env=self.w.env(HC_TERMINAL_ID="")) for _ in range(2)]
        for process in processes:
            stdout, stderr = process.communicate(timeout=30)
            self.assertEqual(process.returncode, 0, stdout + stderr)
        data = self.data(topic)
        self.assertEqual(data["next_task"], 41)
        self.assertEqual(set(data["tasks"]), {f"k{n}" for n in range(1, 41)})

    def concurrent_starts(self, commands):
        script = (
            "import sys,time\n"
            "from pathlib import Path\n"
            "sys.path.insert(0,sys.argv[1])\n"
            "import hd_dispatch as hd\n"
            "own,other=map(Path,sys.argv[2:4])\n"
            "binding=hd.topic_binding\n"
            "def synchronized(*args):\n"
            " result=binding(*args)\n"
            " if result is None and not own.exists():\n"
            "  own.touch()\n"
            "  deadline=time.monotonic()+10\n"
            "  while not other.exists():\n"
            "   if time.monotonic()>deadline: raise RuntimeError('other start did not read the binding')\n"
            "   time.sleep(0.01)\n"
            " return result\n"
            "hd.topic_binding=synchronized\n"
            "sys.argv=['hd_dispatch.py','topic','start',*sys.argv[4:]]\n"
            "hd.main()\n"
        )
        markers = [self.w.root / f"start-{index}" for index in range(2)]
        processes = [subprocess.Popen(
            [sys.executable, "-c", script, str(HD.parent), str(markers[index]),
             str(markers[1 - index]), "--run", str(self.w.run_dir), *command],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            env=self.w.env(HC_TERMINAL_ID="")) for index, command in enumerate(commands)]
        results = []
        for process in processes:
            try:
                stdout, stderr = process.communicate(timeout=15)
            except subprocess.TimeoutExpired:
                for pending in processes:
                    pending.kill()
                    pending.communicate()
                self.fail("concurrent starts deadlocked")
            results.append((process.returncode, self.w.kv(
                subprocess.CompletedProcess([], process.returncode, stdout, stderr)), stdout + stderr))
        return results

    def run_bindings(self):
        return [(path.parent.name, tid)
                for path in (self.w.repo / ".cc-dispatch" / "topics").glob("*/topic.json")
                for tid, task in json.loads(path.read_text())["tasks"].items()
                if task["run"] == self.w.run_dir.name]

    def test_concurrent_automatic_starts_bind_one_task_and_return_the_same_binding(self):
        results = self.concurrent_starts([[], []])
        self.assertEqual([code for code, _, _ in results], [0, 0], results)
        bindings = self.run_bindings()
        self.assertEqual(len(bindings), 1, bindings)
        state = json.loads((self.w.run_dir / "state.json").read_text())
        self.assertEqual((state["topic"], state["task"]), bindings[0])
        self.assertEqual([(values["TOPIC"], values["TASK"]) for _, values, _ in results],
                         bindings * 2)

    def test_concurrent_starts_in_a_topic_create_only_one_task_for_the_run(self):
        topic = self.init(HC_TERMINAL_ID="")
        results = self.concurrent_starts([["--topic", topic], ["--topic", topic]])
        self.assertEqual([code for code, _, _ in results], [0, 0], results)
        self.assertEqual(self.run_bindings(), [(topic, "k1")])
        self.assertEqual(self.data(topic)["next_task"], 2)
        self.assertEqual([values["TASK"] for _, values, _ in results], ["k1", "k1"])

    def test_concurrent_explicit_starts_refuse_a_second_task_for_the_same_run(self):
        topic = self.init()
        first, second = self.task(topic), self.task(topic)
        results = self.concurrent_starts([
            ["--topic", topic, "--task", first], ["--topic", topic, "--task", second]])
        self.assertEqual(sorted(code for code, _, _ in results), [0, 3], results)
        self.assertEqual(next(values["FAILURE"] for code, values, _ in results if code == 3),
                         "TASK_TAKEN")
        self.assertEqual(len(self.run_bindings()), 1)

    def test_lock_is_reentrant_and_remains_outside_topic_directory(self):
        topic = self.init()
        hd = module()
        self.assertEqual(hd.repo_of_run(self.w.run_dir), self.w.repo)
        with hd.topic_lock(self.w.repo, topic):
            with hd.topic_lock(self.w.repo, topic):
                data = hd.load_topic(self.w.repo, topic)
                data["title"] = "Nested"
                hd.save_topic(self.w.repo, topic, data)
                backlog = hd.load_backlog(self.w.repo, topic)
                hd.save_backlog(self.w.repo, topic, backlog)
        lock_path = self.topic_path(topic).parent / f".{topic}.lock"
        self.assertTrue(lock_path.is_file())
        shutil.rmtree(self.topic_path(topic))
        self.assertTrue(lock_path.is_file())

    def test_text_arguments_round_trip_without_shell_interpretation(self):
        marker = self.w.root / "must-not-exist"
        text = f'中文\n"double" \'single\' $(touch {marker}) $HOME `pwd`'
        topic = self.init(text)
        item = self.item(topic, text)
        task = self.task(topic, title=text, detail=text)
        self.assertEqual(self.data(topic)["title"], text)
        self.assertEqual(self.data(topic)["tasks"][task]["title"], text)
        self.assertEqual(self.data(topic)["tasks"][task]["detail"], text)
        self.assertEqual(self.data(topic, "backlog.json")["items"][0]["text"], text)
        self.command("backlog-edit", "--topic", topic, "--item", item, "--text", text + "\n")
        self.assertEqual(self.data(topic, "backlog.json")["items"][0]["text"], text + "\n")
        self.assertEqual(json.loads(self.start(topic, task)["DETAIL"]), text)
        self.assertFalse(marker.exists())

    def test_argument_errors_use_argparse(self):
        topic = self.init()
        task = self.task(topic)
        for name, args in (("request", ["--topic", topic, "--task", task, "--items", "b1"]),
                           ("request", ["--topic", topic, "--task", task, "--type", "refine"]),
                           ("start", ["--run", self.w.run_dir, "--task", task]),
                           ("start", ["--run", self.w.run_dir, "--request", "r123456"]),
                           ("task-add", ["--topic", topic, "--title", "T", "--kind", "probe"])):
            with self.subTest(name=name, args=args):
                r = self.w.hd("topic", name, "--repo", str(self.w.repo), *map(str, args), HC_TERMINAL_ID="")
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertIn("error:", r.stderr)
                self.assertNotIn("FAILURE=", r.stdout)

    def test_an_ask_gated_kind_starts_only_from_the_panel_or_with_the_persons_approval(self):
        gated = {"CC_HD_TABLE": str(TABLE_FIXTURE)}
        topic = self.init()
        dev = self.task(topic, "开发")
        args = ["--run", self.w.run_dir, "--topic", topic, "--task", dev]
        r = self.w.hd("topic", "start", "--repo", str(self.w.repo), *map(str, args), **gated)
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("FAILURE=GATE_ASK", r.stdout)
        self.assertIn("--approved", r.stdout + r.stderr, "拒绝时说清怎样带上批准")
        self.assertIsNone(self.data(topic)["tasks"][dev].get("run"))
        self.command("start", *args, "--approved", "  ", code=3, **gated)
        self.command("start", *args, "--approved", "选了「直接开发」", **gated)
        self.assertEqual(self.data(topic)["tasks"][dev]["approved"], "选了「直接开发」")
        self.command("start", *args, **gated)  # the bound run starts again without asking twice
        fix = self.task(topic, "修复", kind="fix")
        rid = self.request(topic, fix)["REQUEST"]
        self.w.set_terminals({"fix-worker": {"address": "t2", "status": "working", "app": "claude-code",
                                            "argv": ["claude"]}})
        self.command("start", "--run", self.new_run("fix-a"), "--topic", topic, "--task", fix, "--request", rid,
                     HC_TERMINAL_ID="t2", **gated)
        self.assertNotIn("approved", self.data(topic)["tasks"][fix], "面板请求本身就是批准")
        research = self.task(topic, "调研", kind="research")
        self.command("start", "--run", self.new_run("research-a"), "--topic", topic, "--task", research,
                     HC_TERMINAL_ID="t3", **gated)
        self.command("start", "--run", self.new_run("retro-a"), "--topic", topic, code=3, **gated)
        self.command("start", "--run", self.new_run("fix-b"), "--parent", self.w.run_dir, code=3, **gated)
        self.command("start", "--run", self.new_run("test-a"), "--parent", self.w.run_dir, **gated)

    def test_gate_reads_each_point_from_the_table(self):
        gated = {"CC_HD_TABLE": str(TABLE_FIXTURE)}
        table = json.loads(TABLE_FIXTURE.read_text())
        for kind, point, key in (("dev", "start", "gate"), ("research", "start", "gate"),
                                 ("design", "pick", "pick"), ("dev", "merge", "merge")):
            r = self.w.hd("gate", "--kind", kind, "--point", point, **gated)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual(self.w.kv(r)["GATE"], table["tasks"][kind][key])
        r = self.w.hd("gate", "--kind", "research", "--point", "merge", **gated)
        self.assertEqual((r.returncode, self.w.kv(r).get("FAILURE")), (3, "TABLE"))
        for kind in ("design", "report"):
            self.task(self.init(kind), kind=kind)


if __name__ == "__main__":
    unittest.main()
