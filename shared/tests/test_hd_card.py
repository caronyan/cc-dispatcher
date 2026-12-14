"""Card ownership and immediate cleanup use the same isolated fixtures as tidy."""
import json
from pathlib import Path
import unittest
from unittest import mock

import test_hd_tidy as tidy


class CardCommands(unittest.TestCase):
    setUp = tidy.TidyCommands.setUp
    git = tidy.TidyCommands.git
    write = tidy.TidyCommands.write
    run_folder = tidy.TidyCommands.run_folder
    topic = tidy.TidyCommands.topic
    helper = tidy.TidyCommands.helper
    claude = tidy.TidyCommands.claude
    invoke = tidy.TidyCommands.invoke
    tree = tidy.TidyCommands.tree
    meta = tidy.TidyCommands.meta
    worktree = tidy.TidyCommands.worktree
    plan = tidy.TidyCommands.plan

    def merged(self, run, card="T2", **kwargs):
        return self.invoke("card", "merged", "--run", run, "--card", card, **kwargs)

    def test_call_card_prefers_known_explicit_card_then_longest_name_match(self):
        state = {"tasks": {"T1": {}, "T12": {}, "T2": {}, "T2-check": {}}}
        cases = [
            ({"call": "T2", "card": "T1"}, "T1"),
            ({"call": "survey", "card": "T12"}, "T12"),
            ({"call": "T12-x"}, "T12"),
            ({"call": "T2"}, "T2"),
            ({"call": "T2-check-r1"}, "T2-check"),
            ({"call": "T2-check-r1", "card": "missing"}, "T2-check"),
            ({"call": "T12x"}, None),
            ({"call": "survey"}, None),
            ({}, None),
        ]
        for meta, expected in cases:
            with self.subTest(meta=meta):
                self.assertEqual(self.hd.call_card(state, meta), expected)
        self.assertIsNone(self.hd.call_card({"tasks": None}, {"call": "T2"}))

    def test_run_records_explicit_and_inferred_cards_and_status_displays_them(self):
        run = self.run_folder(archived=False, tasks={"T1": {}, "T12": {}, "T2": {}})
        for call, flags, card in (
                ("T2-check-r1", (), "T2"), ("T12-x", (), "T12"), ("survey", (), None),
                ("diagnose", ("--card", "T2"), "T2"), ("T2-explicit", ("--card", "T1"), "T1")):
            with self.subTest(call=call):
                self.invoke("run", "--run", run, "--call", call, "--mode", "read", "--agent", "codex",
                            "--dir", self.w.repo, "--prompt", self.w.schema, "--schema", self.w.schema,
                            *flags, terminal="t1")
                meta = self.meta(run, call)
                self.w.patch(meta["name"], status="done")  # finished helpers leave room under the parallel limit
                if card is None:
                    self.assertIsNone(meta.get("card"))
                else:
                    self.assertEqual(meta["card"], card)
                line = next(line for line in self.invoke("status", "--run", run).splitlines()
                            if line.startswith(call + "\t"))
                self.assertIn(f"\tcard={card or '-'}\t", line)

    def test_unknown_explicit_card_refuses_before_creating_or_reactivating_call(self):
        run = self.run_folder(finished=1, tasks={"T2": {"status": "accepting"}})
        state = (run / "state.json").read_bytes()
        with mock.patch.object(self.hd, "launch", side_effect=AssertionError("validate card first")):
            output = self.invoke("run", "--run", run, "--call", "unknown", "--card", "T9", "--agent", "codex",
                                 "--mode", "read", "--dir", self.w.repo, "--prompt", self.w.schema,
                                 "--schema", self.w.schema, code=2, terminal="t1")
        self.assertIn("FAILURE=UNKNOWN_CARD", output)
        self.assertFalse((run / "agents" / "unknown").exists())
        self.assertFalse((run / "agents" / "tag").exists())
        self.assertEqual((run / "state.json").read_bytes(), state)
        self.assertTrue((run / "archived").exists())

    def test_merged_card_qualifies_inferred_and_explicit_write_helpers(self):
        run = self.run_folder(archived=False, tasks={"T2": {"status": "merged"}})
        self.helper(run, "T2-spike", mode="write")
        self.helper(run, "diagnose", mode="write", card="T2")
        self.helper(run, "T2x", mode="write")
        self.helper(run, "survey", mode="read")
        plan = self.plan(run)
        self.assertEqual({item["call"]: item["kind"] for item in plan["tidy"]},
                         {"T2-spike": "merged", "diagnose": "merged", "survey": "read"})
        self.assertEqual([(item["call"], item["reason"]) for item in plan["keep"]], [("T2x", "run_open")])

    def test_merged_tidies_all_owned_helpers_keeps_working_and_is_idempotent(self):
        wt = self.worktree("T2", "cc/x/T2")
        spike = self.worktree("T2-spike")
        run = self.run_folder(archived=False, title="Task", decisions={"kept": "yes"}, tasks={
            "T2": {"status": "accepting", "title": "Card", "branch": "cc/x/T2", "worktree": str(wt)},
            "T12": {"status": "merged"},
        })
        self.helper(run, "T2", mode="write", dir=str(wt), agent="claude", agent_session="keep-native")
        self.helper(run, "T2-check-r1")
        self.helper(run, "T2-spike", mode="write", dir=str(spike))
        self.helper(run, "diagnose", card="T2")
        working = self.helper(run, "T2-check-r2", open=True)
        self.helper(run, "T12", mode="write")
        native = self.claude("keep-native")
        self.w.set_terminals({working["name"]: {"state": "live", "status": "working"}})
        before = json.loads((run / "state.json").read_text())
        for call in ("T2", "T2-check-r1", "T2-spike", "diagnose"):
            self.git("update-ref", f"refs/cc-dispatch/{run.name}/{call}/r1", "HEAD")
        output = self.merged(run, terminal="t1")
        self.assertIn("CARD=T2\nSTATUS=merged\n", output)
        self.assertIn("TIDIED_CALLS=T2,T2-check-r1,T2-spike,diagnose", output)
        self.assertIn("KEPT_CALL=T2-check-r2\tworking", output)
        self.assertNotIn("KEPT_CALL=T12", output)
        after = json.loads((run / "state.json").read_text())
        before["tasks"]["T2"]["status"] = "merged"
        self.assertEqual(after, before)
        for call in ("T2", "T2-check-r1", "T2-spike", "diagnose"):
            meta = self.meta(run, call)
            self.assertEqual(meta["tidied"]["kind"], "merged")
            self.assertTrue((Path(meta["agent_dir"]) / "report-r1.json").exists())
            self.assertFalse(Path(meta["report"]).parent.exists())
        self.assertFalse(wt.exists())
        self.assertFalse(spike.exists())
        self.assertFalse(self.git("branch", "--list", "cc/x/T2").strip())
        self.assertFalse(self.git("for-each-ref", "--format=%(refname)", f"refs/cc-dispatch/{run.name}/").strip())
        self.assertTrue(native.exists())
        self.assertIsNone(self.meta(run, "T2-check-r2").get("tidied"))
        self.assertIsNone(self.meta(run, "T12").get("tidied"))
        snapshot = self.tree()
        output = self.merged(run, terminal="t1")
        self.assertIn("TIDIED_CALLS=none", output)
        self.assertIn("KEPT_CALL=T2-check-r2\tworking", output)
        self.assertEqual(self.tree(), snapshot)

    def test_merged_preserves_lost_and_frozen_helpers(self):
        run = self.run_folder(archived=False, tasks={"T2": {"status": "accepting"}})
        self.helper(run, "T2-lost", open=True)
        self.helper(run, "T2-frozen", frozen={"round": 1})
        output = self.merged(run)
        self.assertIn("TIDIED_CALLS=none", output)
        self.assertIn("KEPT_CALL=T2-lost\tlost", output)
        self.assertIn("KEPT_CALL=T2-frozen\tfrozen", output)
        self.assertEqual(json.loads((run / "state.json").read_text())["tasks"]["T2"]["status"], "merged")

    def test_merged_cannot_delete_worktree_or_branch_used_by_another_eligible_card(self):
        wt = self.worktree("shared", "cc/x/shared")
        run = self.run_folder(archived=False, tasks={
            "T2": {"status": "accepting", "branch": "cc/x/shared", "worktree": str(wt)},
            "T3": {"status": "merged", "branch": "cc/x/shared", "worktree": str(wt)},
        })
        self.helper(run, "T2", mode="write", dir=str(wt))
        self.helper(run, "T3", mode="write", dir=str(wt))
        self.assertIn("TIDIED_CALLS=T2", self.merged(run))
        self.assertTrue(wt.exists())
        self.assertTrue(self.git("branch", "--list", "cc/x/shared").strip())
        self.assertIsNone(self.meta(run, "T3").get("tidied"))

    def test_only_user_or_current_controller_can_merge_and_unknown_cards_are_rejected(self):
        run = self.run_folder(archived=False, tasks={"T2": {"status": "accepting"}})
        self.helper(run, "T2", mode="write")
        for owner, terminal in ((None, "another-agent"), ("t-new", "t1")):
            with self.subTest(owner=owner):
                if owner:
                    self.write(run / "control.json", {"state": "running", "owner": owner})
                before = self.tree()
                with mock.patch.object(self.hd, "build_tidy_plan", side_effect=AssertionError("authorize first")):
                    output = self.merged(run, terminal=terminal, code=3)
                self.assertIn("FAILURE=NOT_MINE", output)
                self.assertEqual(self.tree(), before)
        self.assertIn("TIDIED_CALLS=T2", self.merged(run, terminal="t-new"))
        state = (run / "state.json").read_bytes()
        self.assertIn("FAILURE=UNKNOWN_CARD", self.merged(run, card="T9", code=2))
        self.assertEqual((run / "state.json").read_bytes(), state)
        empty = self.run_folder("dev-empty", archived=False, tasks={"T2": {"status": "accepting", "title": "Kept"}})
        self.assertIn("TIDIED_CALLS=none", self.merged(empty))
        self.assertEqual(json.loads((empty / "state.json").read_text())["tasks"]["T2"],
                         {"status": "merged", "title": "Kept"})

    def test_topic_holds_refuse_merge_without_changing_state(self):
        run = self.run_folder(archived=False, tasks={"T2": {"status": "accepting"}})
        self.helper(run, "T2", mode="write")
        data = self.topic(runs=[run], archived=None)
        for key, failure in (("deleting", "TOPIC_DELETING"), ("stopping_at", "TOPIC_STOPPING"),
                             ("paused_at", "TOPIC_PAUSED")):
            with self.subTest(key=key):
                self.write(self.hd.topic_dir(self.w.repo, "old") / "topic.json", {**data, key: 1})
                before = self.tree()
                self.assertIn("FAILURE=" + failure, self.merged(run, code=3))
                self.assertEqual(self.tree(), before)

    def test_partial_cleanup_keeps_merged_status_tidies_other_calls_and_can_retry(self):
        run = self.run_folder(archived=False, tasks={"T2": {"status": "accepting"}})
        self.helper(run, "T2", mode="write")
        self.helper(run, "T2-check-r1")
        original = self.hd.tidy_call

        def fail_card(run, row):
            if row["meta"]["call"] == "T2":
                raise OSError("fixture cleanup failed")
            return original(run, row)

        with mock.patch.object(self.hd, "tidy_call", side_effect=fail_card):
            output = self.merged(run, code=3)
        self.assertIn("TIDIED_CALLS=T2-check-r1", output)
        self.assertIn("FAILED=T2\tcall: fixture cleanup failed", output)
        self.assertIn("TIDY_PARTIAL=1", output)
        self.assertEqual(json.loads((run / "state.json").read_text())["tasks"]["T2"]["status"], "merged")
        self.assertTrue(self.meta(run, "T2")["tidy_failed"])
        self.assertIn("TIDIED_CALLS=T2\n", self.merged(run))
        self.assertIsNone(self.meta(run, "T2").get("tidy_failed"))
        self.assertIn("TIDIED_CALLS=none", self.merged(run))


if __name__ == "__main__":
    unittest.main()
