"""永久迁移只操作隔离副本；迁后待决项与固定预期逐项比较。"""
import importlib
import json
import os
import shutil
import sys
import unittest
from pathlib import Path
from unittest import mock

from test_hd_dispatch import Env, module

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
FIXTURES = Path(__file__).with_name("fixtures") / "format"
with mock.patch.object(sys, "path", [str(SCRIPTS), *sys.path]):
    common = importlib.import_module("migrations._common")
    artifacts = importlib.import_module("migrations.m0001_artifacts")
    owners = importlib.import_module("migrations.m0002_owner_split")
    legacy = importlib.import_module("migrations.m0003_legacy_reads")
    gigs = importlib.import_module("migrations.m0004_gigs")


class MigrationCase(unittest.TestCase):
    def setUp(self):
        self.world = Env()
        self.addCleanup(shutil.rmtree, self.world.root)
        self.root = self.world.repo / ".cc-dispatch"
        patch = mock.patch.dict(os.environ, self.world.env())
        patch.start()
        self.addCleanup(patch.stop)

    def put(self, relative, value, root=None):
        path = (root or self.root) / relative
        common.write_json(path, value)
        return path

    def read(self, relative, root=None):
        return common.read_json((root or self.root) / relative)

    def files(self, root=None):
        root = root or self.root
        return {str(path.relative_to(root)): path.read_bytes() for path in root.rglob("*") if path.is_file()}

    def fixture(self):
        shutil.copytree(FIXTURES / "v0" / "dispatch", self.root, dirs_exist_ok=True)

    def idempotent(self, step, ctx=None):
        before = self.files()
        self.assertEqual(step.apply(self.root, ctx or {}), [])
        self.assertEqual(self.files(), before)


class M0001Artifacts(MigrationCase):
    STEP = "m0001_artifacts"

    def test_v0_real_shape_gets_artifact_arrays_and_defaults(self):
        self.fixture()
        before = self.read("topics/sample/topic.json")
        self.assertNotIn("purpose", before)
        self.assertIn("artifact", before["tasks"]["k1"])
        changes = artifacts.apply(self.root, {})
        self.assertTrue(changes)
        data = self.read("topics/sample/topic.json")
        self.assertIsNone(data["purpose"])
        self.assertIsNone(data["done_when"])
        task = data["tasks"]["k1"]
        self.assertEqual(task["artifacts"], ["/fixture/result.md"])
        self.assertNotIn("artifact", task)
        self.assertIsNone(task["work_repo"])
        self.assertIsNone(task["next"])
        self.idempotent(artifacts)

    def test_null_artifact_and_existing_new_values_are_preserved(self):
        self.put("topics/A/topic.json", {"purpose": "目标", "done_when": "验收", "tasks": {
            "k1": {"artifact": None},
            "k2": {"artifact": "old.md", "artifacts": ["new.md"], "next": [{"kind": "test"}],
                   "work_repo": "/fixture/other"},
        }})
        artifacts.apply(self.root, {})
        data = self.read("topics/A/topic.json")
        self.assertEqual(data["purpose"], "目标")
        self.assertEqual(data["tasks"]["k1"]["artifacts"], [])
        self.assertEqual(data["tasks"]["k2"], {
            "artifacts": ["new.md", "old.md"], "next": [{"kind": "test"}], "work_repo": "/fixture/other",
        })
        self.idempotent(artifacts)

    def test_external_symlink_is_blocked_without_touching_its_target(self):
        external = self.world.root / "external.json"
        external.write_text('{"tasks":{}}\n')
        folder = self.root / "topics" / "outside"
        folder.mkdir(parents=True)
        (folder / "topic.json").symlink_to(external)
        with self.assertRaises(common.Blocked):
            artifacts.apply(self.root, {})
        self.assertEqual(external.read_text(), '{"tasks":{}}\n')


class M0002OwnerSplit(MigrationCase):
    STEP = "m0002_owner_split"

    def topic(self, name="A", terminal="t1", root=None, **fields):
        data = {"id": name, "owner": dict(owners.EMPTY_OWNER, terminal=terminal, agent="claude", session="old"),
                "tasks": {}, **fields}
        self.put(f"topics/{name}/topic.json", data, root)
        return data

    def make_run(self, name="dev-active", root=None, controller="t1", state=None, control=None):
        self.put(f"{name}/state.json", state or {}, root)
        self.put(f"{name}/control.json", {"state": "running", "owner": controller, **(control or {})}, root)
        return (root or self.root) / name

    def test_v0_fixture_and_owner_change_history_are_idempotent(self):
        self.fixture()
        artifacts.apply(self.root, {})
        self.make_run(controller="fixture-terminal")
        ctx = owners.context([self.world.repo])
        self.assertTrue(owners.apply(self.root, ctx))
        data = self.read("topics/sample/topic.json")
        self.assertEqual(data["owner"], owners.EMPTY_OWNER)
        self.assertEqual(data["owner_changes"][-1]["why"], "migration")
        self.assertNotIn("owner_notes", data)
        self.assertNotIn("release", data)
        self.idempotent(owners, ctx)

    def test_controllers_are_collected_from_both_repositories_with_historical_filters(self):
        other = self.world.root / "other"
        other_root = other / ".cc-dispatch"
        other_root.mkdir(parents=True)
        self.make_run("dev-local", controller="local")
        cases = [("running", {}, {}), ("paused", {}, {"state": "paused"}),
                 ("handoff", {}, {"state": "handoff"}), ("finished", {"finished": 0}, {}),
                 ("stopped", {}, {"state": "stopped"}), ("retired", {}, {"retired": {"at": 0}})]
        originals = {}
        for name, state, control in cases:
            originals[name] = self.topic(name, terminal=name)
            self.make_run("dev-" + name, other_root, name, state, control)
        originals["idle"] = self.topic("idle", terminal="idle")
        ctx = owners.context([self.world.repo, other])
        self.assertEqual(ctx["controllers"], ["handoff", "local", "paused", "running"])
        json.dumps(ctx, sort_keys=True)
        self.assertEqual(ctx, owners.context([other, self.world.repo]))
        owners.apply(self.root, ctx)
        for name in ("running", "paused", "handoff"):
            self.assertEqual(self.read(f"topics/{name}/topic.json")["owner"], owners.EMPTY_OWNER)
        for name in ("finished", "stopped", "retired", "idle"):
            self.assertEqual(self.read(f"topics/{name}/topic.json"), originals[name])
        self.idempotent(owners, ctx)

    def test_finished_abandoned_and_archived_runs_keep_their_owners(self):
        for name, fields in (("finished", {"finished_at": 0}), ("abandoned", {"abandoned_at": 0}),
                             ("archived", {})):
            self.topic(name, terminal=name, tasks={"k1": {"run": "dev-" + name, **fields}})
            run = self.make_run("dev-" + name, controller=name)
            if name == "archived":
                (run / "archived").write_text("1\n")
        before = self.files()
        ctx = owners.context([self.world.repo])
        self.assertEqual(ctx["controllers"], [])
        self.assertEqual(owners.apply(self.root, ctx), [])
        self.assertEqual(self.files(), before)

    def test_newest_helper_is_a_controller_without_samefile_checks(self):
        self.topic(terminal="new")
        self.topic("old", terminal="old")
        self.make_run(controller=None)
        for name, started, adopted in (("old", 1, 0), ("new", 0, 2)):
            self.put(f"dev-active/agents/{name}/meta.json", {
                "parent": name, "started_at": started, "adopted": {"at": adopted},
                "agent_dir": "/original/repository/agents/" + name,
            })
        before = self.files()
        ctx = owners.context([self.world.repo])
        self.assertEqual(ctx["controllers"], ["new"])
        owners.apply(self.root, ctx)
        self.assertEqual(self.read("topics/A/topic.json")["owner"], owners.EMPTY_OWNER)
        self.assertEqual(self.read("topics/old/topic.json")["owner"]["terminal"], "old")
        for path, raw in before.items():
            if path.endswith("meta.json"):
                self.assertEqual((self.root / path).read_bytes(), raw)

    def test_only_old_unstarted_dispatch_requests_change_and_context_freezes_table(self):
        tasks = {}
        for index, (target, extra) in enumerate((
                ("owner", {}), ("new_tab", {}), ("new_tab", {"approved": {"by": "owner"}}),
                ("new_tab", {"approved": None}), ("owner", {"approved": {"by": "owner"}})), 1):
            tasks[f"k{index}"] = {"kind": "dev", "request": {
                "id": f"r{index}", "type": "dispatch", "target": target, "agent": "codex",
                "at": 123, "delivered_at": 0, "delivered_to": "old", "version": 2, **extra,
            }}
        for index, fields in enumerate((
                {"run": "dev-started"}, {"started_at": 0}, {"finished_at": 0},
                {"abandoned_at": 0}, {"consumed_request": "r-old"}), 6):
            tasks[f"k{index}"] = {**json.loads(json.dumps(tasks["k1"])), **fields}
        tasks["refine"] = {"kind": "dev", "request": {"type": "refine", "target": "owner"}}
        self.topic(tasks=tasks)
        original = self.read("topics/A/topic.json")
        ctx = owners.context([self.world.repo])
        with mock.patch.dict(os.environ, CC_HD_TABLE="/missing/table.json"):
            owners.apply(self.root, ctx)
        data = self.read("topics/A/topic.json")
        for key in ("k1", "k2", "k5"):
            self.assertEqual(data["tasks"][key]["request"], dict(
                tasks[key]["request"], target="new_tab", agent="claude", approved={"by": "user"},
                delivered_at=None, delivered_to=None))
        for key in ("k3", "k4", "k6", "k7", "k8", "k9", "k10", "refine"):
            self.assertEqual(data["tasks"][key], original["tasks"][key])
        self.idempotent(owners, ctx)

    def test_only_open_task_request_approvals_change(self):
        self.topic()
        cases = [("open", "request", {"task": "k1", "target": "owner"}),
                 ("open", "request", {"task": "k2"}),
                 ("open", "request", {"task": "k3", "target": "new_tab"}),
                 ("open", "request", {"items": "b1", "target": "owner"}),
                 ("approved", "request", {"task": "k4", "target": "owner"}),
                 ("rejected", "request", {"task": "k5", "target": "owner"}),
                 ("open", "task-edit", {"task": "k6"})]
        items = [{"id": str(index), "state": state, "op": op, "args": args}
                 for index, (state, op, args) in enumerate(cases)]
        self.put("topics/A/approvals.json", {"next": 8, "items": items})
        owners.apply(self.root, owners.context([self.world.repo]))
        after = self.read("topics/A/approvals.json")["items"]
        for index in (0, 1):
            self.assertEqual(after[index], dict(items[index], args=dict(items[index]["args"], target="new_tab")))
        self.assertEqual(after[2:], items[2:])

    def test_open_handoff_blocks_before_any_write(self):
        self.topic(tasks={"k1": {"kind": "dev", "request": {"type": "dispatch", "target": "owner"}}})
        self.put("handoffs/open/batch.json", {"state": "open"})
        before = self.files()
        with self.assertRaisesRegex(common.Blocked, "open handoff batch"):
            owners.apply(self.root, {"controllers": ["t1"], "owners": {"dev": "claude"}})
        self.assertEqual(self.files(), before)


class M0003LegacyReads(MigrationCase):
    STEP = "m0003_legacy_reads"

    def ask_list(self, run):
        result = self.world.hd("ask", "--run", str(run), "--list")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout

    def test_v0_fixture_chain_restores_every_run_and_is_idempotent(self):
        self.fixture()
        artifacts.apply(self.root, {})
        owners.apply(self.root, owners.context([self.world.repo]))
        self.assertTrue(legacy.apply(self.root, {}))
        for run in common.run_dirs(self.root):
            state = common.read_json(run / "state.json")
            topic = self.read(f"topics/{state['topic']}/topic.json")
            self.assertEqual(topic["tasks"][state["task"]]["run"], run.name)
            self.assertNotIn("pending_decisions", state)
        self.assertEqual(self.read("topics/sample/refinements.json")["r-old"]["target"], "owner")
        self.assertEqual(self.read("topics/sample/refinements.json")["r-new"]["target"], "task")
        self.idempotent(legacy)

    def test_all_pending_shapes_preserve_cli_items_cards_and_answers(self):
        variants = json.loads((FIXTURES / "v0" / "pending.json").read_text())
        questions = [
            ["standalone"],
            ["第一行", "standalone", "7", "布尔编号", "重复", "重复·8", "11", "12", "13", "14"],
            ["第一行"], [], [], [], [], [], [],
        ]
        self.assertEqual(len(variants), len(questions))
        for index, (pending, expected_questions) in enumerate(zip(variants, questions)):
            with self.subTest(pending=pending):
                run = self.root / f"dev-pending-{index}"
                self.put(f"{run.name}/state.json", {"tasks": {
                    "T1": {"status": "parked"}, "T1-long": {"status": "parked", "parked_why": "user"},
                    "T2": {"status": "parked", "note": "replaced by T3"},
                }, "pending_decisions": pending})
                self.put(f"{run.name}/asks.json", {"explicit": {"kind": "question", "title": "显式问题", "asked": 50}})
                answers = [{"id": "card:T1", "at": 100, "text": "继续"},
                           {"id": "pending:standalone", "at": 100, "text": "确认"},
                           {"id": "explicit", "at": 10, "text": "过期答案"}]
                (run / "answers.jsonl").write_text("".join(json.dumps(item) + "\n" for item in answers))
                expected = [
                    f"OPEN={3 + len(expected_questions)}",
                    "ASK explicit\tquestion\t显式问题",
                    "ASK card:T1\tdecision\t搁置的卡 T1：继续还是不做\tcard=T1\tANSWERED: 继续",
                    "ASK card:T1-long\tdecision\t搁置的卡 T1-long：继续还是不做\tcard=T1-long",
                ]
                expected.extend(f"ASK pending:{key}\tquestion\t{key}" +
                                ("\tANSWERED: 确认" if key == "standalone" else "")
                                for key in expected_questions)
                legacy.apply(self.root, {})
                self.assertEqual(self.ask_list(run), "\n".join(expected) + "\n")
                self.assertNotIn("pending_decisions", common.read_json(run / "state.json"))
                self.assertEqual((run / "answers.jsonl").read_text(), "".join(json.dumps(item) + "\n" for item in answers))
        self.idempotent(legacy)

    def test_existing_card_asks_and_pending_id_collisions_preserve_expected_cli(self):
        self.put("dev-asks/state.json", {"tasks": {"T1": {"status": "parked"}},
                                       "pending_decisions": {"T1-choice": "旧问题", "collision": "旧内容"}})
        self.put("dev-asks/asks.json", {
            "explicit": {"kind": "decision", "title": "新问题", "card": "T1", "asked": 20},
            "pending:collision": {"kind": "decision", "title": "被旧内容覆盖", "asked": 30},
        })
        legacy.apply(self.root, {})
        self.assertEqual(self.ask_list(self.root / "dev-asks"),
                         "OPEN=2\nASK explicit\tdecision\t新问题\tcard=T1\n"
                         "ASK pending:collision\tquestion\tcollision\n")
        self.assertEqual(set(self.read("dev-asks/asks.json")), {"explicit", "pending:collision"})

    def test_resolve_pending_and_parked_card_keeps_answer_semantics(self):
        self.put("dev-resolve/state.json", {"tasks": {"T1": {"status": "parked"}},
                                          "pending_decisions": {"T1-yes": "是否继续", "standalone": "单独问题"}})
        run = self.root / "dev-resolve"
        legacy.apply(self.root, {})
        for item in ("pending:standalone", "card:T1"):
            result = self.world.hd("ask", "--run", str(run), "--resolve", item, "--decision", "已处理",
                                   HC_TERMINAL_ID="")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("FOUND=yes", result.stdout)
        self.assertEqual(self.read("dev-resolve/asks.json"), {})
        self.assertEqual(self.read("dev-resolve/state.json")["decisions"], {
            "pending:standalone": "已处理", "card:T1": "已处理",
        })

    def test_historical_topic_ids_collisions_archives_kinds_and_existing_bindings(self):
        self.put("topics/hdev-history/topic.json", {"id": "hdev-history", "tasks": {}})
        self.put("topics/hdev-history-2/topic.json", {"id": "hdev-history-2", "tasks": {}})
        self.put("topics/existing/topic.json", {"id": "existing", "tasks": {"k7": {"run": "dev-bound"}}})
        for name in ("dev-history", "旧运行", "test-old", "dev-bound", "dev[old]"):
            self.put(f"{name}/state.json", {"tasks": {}})
        self.put("dev[old]/agents/old/meta.json", {"call": "old"})
        (self.root / "test-old" / "archived").write_text("123.5\n")
        self.put("dev-history/control.json", {"state": "paused", "at": 42})
        legacy.apply(self.root, {})
        self.assertEqual(self.read("dev-history/state.json")["topic"], "hdev-history-3")
        topic = self.read("topics/hdev-history-3/topic.json")
        self.assertEqual((topic["paused_at"], topic["paused_runs"]), (42, ["dev-history"]))
        self.assertEqual(self.read("旧运行/state.json")["topic"], "h---")
        self.assertEqual(self.read("topics/h---/topic.json")["tasks"]["k1"]["kind"], "dev")
        topic = self.read("topics/htest-old/topic.json")
        self.assertEqual(topic["archived"], 123.5)
        self.assertEqual(topic["tasks"]["k1"]["kind"], "test")
        self.assertEqual(self.read("dev-bound/state.json"), {"tasks": {}, "topic": "existing", "task": "k7"})
        self.assertEqual(self.read("dev[old]/agents/old/meta.json")["round"], 1)
        self.assertEqual(self.read("dev[old]/state.json")["topic"], "hdev-old-")
        self.idempotent(legacy)

    def test_missing_metadata_defaults_preserve_existing_values_and_other_bytes(self):
        self.put("dev-meta/control.json", {"state": "running"})
        self.put("dev-meta/agents/old/meta.json", {"call": "old", "parent": "t1", "started_at": 10})
        complete = {"call": "new", "round": 4, "agent": "claude", "mode": "write", "mains": [{"terminal": "t0"}]}
        self.put("dev-meta/agents/new/meta.json", complete)
        protected = self.root / "dev-meta" / "notes.txt"
        protected.write_text("必须原样保留\n")
        legacy.apply(self.root, {})
        old = self.read("dev-meta/agents/old/meta.json")
        self.assertEqual((old["round"], old["agent"], old["name"]), (1, "codex", "old"))
        new = self.read("dev-meta/agents/new/meta.json")
        for key, value in complete.items():
            self.assertEqual(new[key], value)
        self.assertEqual(protected.read_text(), "必须原样保留\n")
        self.idempotent(legacy)


class M0004Gigs(MigrationCase):
    STEP = "m0004_gigs"

    def test_v0_chain_adds_gigs_to_all_topics_and_validates(self):
        (self.root / "format.json").unlink()
        self.fixture()
        migrate = module("hd_migrate")
        steps = [artifacts, owners, legacy, gigs]
        migrate._apply(self.root, steps, [{}, owners.context([self.world.repo]), {}, {}], 0)
        self.assertEqual(self.read("format.json"), {"format": 4})
        self.assertEqual(migrate.validate(self.root), [])
        topics = common.paths(self.root, "topics/*/topic.json")
        self.assertTrue(topics)
        for path in topics:
            topic = common.read_json(path)
            self.assertEqual(topic["gigs"], {})
            self.assertEqual(topic["next_gig"], 1)
        self.idempotent(gigs)

    def test_only_missing_fields_are_added(self):
        records = {"g1": {"run": "gig-20261214-153000-a1b2", "title": "核对结果"}}
        self.put("topics/A/topic.json", {"gigs": records})
        self.put("topics/B/topic.json", {"next_gig": 7})
        self.put("topics/C/topic.json", {"gigs": records, "next_gig": 2})
        changes = gigs.apply(self.root, {})
        self.assertEqual(len(changes), 2)
        self.assertEqual(self.read("topics/A/topic.json"), {"gigs": records, "next_gig": 1})
        self.assertEqual(self.read("topics/B/topic.json"), {"gigs": {}, "next_gig": 7})
        self.assertEqual(self.read("topics/C/topic.json"), {"gigs": records, "next_gig": 2})
        self.idempotent(gigs)

    def test_external_topic_symlink_is_blocked(self):
        external = self.world.root / "external.json"
        external.write_text("{}")
        folder = self.root / "topics" / "outside"
        folder.mkdir(parents=True)
        (folder / "topic.json").symlink_to(external)
        with self.assertRaises(common.Blocked):
            gigs.apply(self.root, {})
        self.assertEqual(external.read_text(), "{}")

    def test_gig_run_requires_matching_topic_record(self):
        migrate = module("hd_migrate")
        run = "gig-20261214-153000-a1b2"
        self.put(f"{run}/state.json", {"topic": "A", "gig": "g1"})
        self.put("topics/A/topic.json", {"gigs": {"g1": {"run": run}}, "next_gig": 2})
        self.assertEqual(migrate.validate(self.root), [])
        for records, reason in (({}, "找不到"), ({"g1": {"run": "other"}}, "不匹配")):
            with self.subTest(records=records):
                self.put("topics/A/topic.json", {"gigs": records})
                problems = migrate.validate(self.root)
                self.assertEqual(len(problems), 1)
                self.assertIn(f"{run}/state.json", problems[0])
                self.assertIn(reason, problems[0])


if __name__ == "__main__":
    unittest.main()
