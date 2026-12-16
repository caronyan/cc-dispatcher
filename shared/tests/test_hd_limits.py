"""Dev dispatch allowances use temporary runs and fake hc only."""
import json
import os
from pathlib import Path
from unittest import mock

from test_hd_run_control import RunFixture


class DispatchLimits(RunFixture):
    workers = 50  # these tests pile up more working helpers than the global limit
    def setUp(self):
        super().setUp()
        self.prompt = self.w.root / "follow-up.md"
        self.prompt.write_text("Continue the assigned task.")
        self.hd.write_json(self.w.run_dir / "state.json", {
            "tasks": {"T1": {"status": "running"}, "T2": {"status": "running"}},
        })

    def run_args(self, call, mode="read", card=None, role=None, agent="codex"):
        return dict(run=str(self.w.run_dir), call=call, mode=mode, card=card,
                    effort=None, dir=str(self.w.repo), prompt=str(self.prompt),
                    schema=str(self.w.schema), title=None, agent=agent, model=None,
                    fallback=None, role=role)

    def dispatch(self, call, mode="read", status="done", card=None, role=None, agent="codex"):
        self.direct("run", **self.run_args(call, mode, card, role=role, agent=agent))
        meta = self.w.meta(call)
        self.w.patch(meta["name"], status=status)
        return meta

    def send(self, call, code=0):
        return self.direct("send", exit_code=code, run=str(self.w.run_dir),
                           call=call, prompt=str(self.prompt))

    def round(self, call, value):
        meta = self.w.meta(call)
        meta["round"] = value
        self.hd.save(self.w.run_dir, meta)
        return meta

    def answer(self, ask_id, choice="allow"):
        with (self.w.run_dir / "answers.jsonl").open("a") as stream:
            stream.write(json.dumps({"id": ask_id, "choice": choice}) + "\n")

    def assert_limit(self, output, kind, used, limit, ask_id, card):
        kv = dict(line.split("=", 1) for line in output.splitlines()
                  if "=" in line and line.split("=", 1)[0].isupper())
        self.assertEqual({key: kv.get(key) for key in ("FAILURE", "USED", "LIMIT", "ASK")},
                         {"FAILURE": "LIMIT_" + kind.upper(), "USED": str(used),
                          "LIMIT": str(limit), "ASK": ask_id})
        item = self.hd.read_json(self.w.run_dir / "asks.json", {})[ask_id]
        self.assertIsNone(self.hd.check_ask(ask_id, item))
        self.assertEqual(item["card"], card)
        self.assertIsInstance(item["asked"], int)
        self.assertIn(str(used), item["context"])
        self.assertIn(str(limit), item["context"])
        self.assertEqual([option["key"] for option in item["options"]],
                         ["allow", "wait"] if kind == "parallel" else ["allow", "rethink", "park"])
        self.assertEqual(item["recommend"], "wait" if kind == "parallel" else "rethink")

    def assert_not_started(self, call, before):
        self.assertFalse((self.w.run_dir / "agents" / call).exists())
        tag = (self.w.run_dir / "agents" / "tag").read_text().strip()
        self.assertFalse((self.w.home / tag / call).exists())
        self.assertFalse(any(command[0] in ("run", "send")
                             for command in self.w.hc_state()["calls"][before:]))

    def test_rework_limit_refuses_before_reopening_a_closed_card_session(self):
        meta = self.dispatch("T1", mode="write")
        self.round("T1", 4)
        self.w.patch(meta["name"], state="finished")
        before = len(self.w.hc_state()["calls"])
        with mock.patch.object(self.hd, "resume_argv",
                               return_value=(["codex", "resume", "original-thread"], "original-thread")):
            output = self.send("T1", code=3)
        self.assert_limit(output, "rework", 3, 3, "limit:T1:rework", "T1")
        self.assertFalse(any(command[0] in ("run", "send")
                             for command in self.w.hc_state()["calls"][before:]))
        self.assertEqual(self.w.meta("T1")["round"], 4)
        self.assertNotIn("reopen", [event["ev"] for event in self.w.events("T1")])

    def test_fourth_round_exhausts_rework_and_preserves_other_questions(self):
        self.dispatch("T1", mode="write")
        meta = self.round("T1", 4)
        Path(meta["report"]).write_text('{"status":"done"}')
        self.hd.write_json(self.w.run_dir / "asks.json", {
            "unrelated": {"kind": "question", "title": "Choose the environment.", "asked": 1},
        })
        before = len(self.w.hc_state()["calls"])
        output = self.send("T1", code=3)
        self.assert_limit(output, "rework", 3, 3, "limit:T1:rework", "T1")
        self.assertIn("unrelated", self.hd.read_json(self.w.run_dir / "asks.json", {}))
        self.assertEqual(self.w.meta("T1")["round"], 4)
        self.assertEqual(Path(meta["report"]).read_text(), '{"status":"done"}')
        self.assertFalse((Path(meta["agent_dir"]) / "task-5.md").exists())
        self.assertFalse(any(command[0] in ("run", "send")
                             for command in self.w.hc_state()["calls"][before:]))

    def test_each_allow_adds_three_reworks_even_after_the_question_was_resolved(self):
        self.dispatch("T1", mode="write")
        self.round("T1", 4)
        self.send("T1", code=3)
        self.answer("limit:T1:rework", "rethink")
        self.answer("limit:T2:rework")
        with (self.w.run_dir / "answers.jsonl").open("a") as stream:
            stream.write("incomplete JSON\n[]\n")
        self.assertEqual(self.hd.grants(self.w.run_dir, "limit:T1:rework"), 0)
        for grant in (1, 2):
            with self.subTest(grant=grant):
                self.answer("limit:T1:rework")
                (self.w.run_dir / "asks.json").unlink()
                output = self.send("T1")
                self.assertIn("SENT=yes", output)
                self.assertEqual(self.hd.grants(self.w.run_dir, "limit:T1:rework"), grant)
                self.round("T1", 4 + 3 * grant)
                output = self.send("T1", code=3)
                self.assert_limit(output, "rework", 3 + 3 * grant, 3 + 3 * grant,
                                  "limit:T1:rework", "T1")

    def test_rework_only_limits_the_card_itself(self):
        for call, mode, card in (("T1-review", "read", None),
                                 ("diagnosis", "write", "T1"), ("unowned", "write", None)):
            with self.subTest(call=call):
                self.dispatch(call, mode=mode, card=card)
                self.round(call, 20)
                self.assertIn("SENT=yes", self.send(call))
                self.assertEqual(self.w.meta(call)["round"], 21)
        self.assertFalse((self.w.run_dir / "asks.json").exists())

    def test_checks_count_tidied_helpers_but_exclude_the_card(self):
        self.dispatch("T1")
        for index in range(1, 4):
            meta = self.dispatch(f"T1-check-r{index}")
            if index == 2:
                meta.update(tidied={"at": 1}, open=False)
                self.hd.save(self.w.run_dir, meta)
        before = len(self.w.hc_state()["calls"])
        output = self.direct("run", exit_code=3, **self.run_args("T1-check-r4"))
        self.assert_limit(output, "checks", 3, 3, "limit:T1:checks", "T1")
        self.assert_not_started("T1-check-r4", before)
        self.dispatch("T1-implementation", mode="write")
        self.dispatch("T1-network", mode="net")

    def test_explicit_card_overrides_the_name_for_check_counts(self):
        self.dispatch("T1-prefixed", card="T2")
        self.dispatch("T2-review")
        self.dispatch("external-review", card="T2")
        self.dispatch("T1-check-r1")
        before = len(self.w.hc_state()["calls"])
        output = self.direct("run", exit_code=3, **self.run_args("external-fourth", card="T2"))
        self.assert_limit(output, "checks", 3, 3, "limit:T2:checks", "T2")
        self.assert_not_started("external-fourth", before)
        self.dispatch("T1-check-r2")

    def test_allow_adds_three_checks_and_the_card_can_start_at_the_limit(self):
        for index in range(1, 4):
            self.dispatch(f"T1-check-r{index}")
        self.dispatch("T1")
        self.answer("limit:T1:checks")
        for index in range(4, 7):
            self.dispatch(f"T1-check-r{index}")
        output = self.direct("run", exit_code=3, **self.run_args("T1-check-r7"))
        self.assert_limit(output, "checks", 6, 6, "limit:T1:checks", "T1")

    def test_three_working_calls_block_the_fourth_without_creating_it(self):
        for index in range(3):
            self.dispatch(f"worker-{index}", mode="write", status="working")
        before = len(self.w.hc_state()["calls"])
        output = self.direct("run", exit_code=3, **self.run_args("worker-fourth", mode="write"))
        self.assert_limit(output, "parallel", 3, 3, "limit:run:parallel", None)
        self.assert_not_started("worker-fourth", before)

    def test_parallel_counts_live_error_blocked_and_unknown_status(self):
        for index, status in enumerate(("error", "blocked", None)):
            self.dispatch(f"worker-{index}", mode="write", status=status)
        output = self.direct("run", exit_code=3, **self.run_args("worker-fourth"))
        self.assert_limit(output, "parallel", 3, 3, "limit:run:parallel", None)

    def test_parallel_skips_done_idle_tidied_and_absent_or_unknown_terminals(self):
        for call, state, status in (("done", "live", "done"), ("idle", "live", "idle"),
                                     ("gone", "gone", "working"), ("finished", "finished", "working"),
                                     ("unknown", "unknown", "working"), ("tidied", "live", "done")):
            meta = self.dispatch(call, mode="write")
            self.w.patch(meta["name"], state=state, status=status)
            if call == "tidied":
                meta.update(tidied={"at": 1}, open=False)
                self.hd.save(self.w.run_dir, meta)
                self.w.patch(meta["name"], status="working")
        for index in range(3):
            self.dispatch(f"worker-{index}", mode="write", status="working")
        output = self.direct("run", exit_code=3, **self.run_args("worker-fourth"))
        self.assert_limit(output, "parallel", 3, 3, "limit:run:parallel", None)

    def test_parallel_allow_adds_three_slots_and_wait_does_not_grant_any(self):
        workers = [self.dispatch(f"worker-{index}", mode="write", status="working") for index in range(3)]
        self.answer("limit:run:parallel", "wait")
        self.direct("run", exit_code=3, **self.run_args("worker-fourth"))
        self.answer("limit:run:parallel")
        for index in range(3, 6):
            self.dispatch(f"worker-{index}", mode="write", status="working")
        output = self.direct("run", exit_code=3, **self.run_args("worker-seventh"))
        self.assert_limit(output, "parallel", 6, 6, "limit:run:parallel", None)
        self.w.patch(workers[0]["name"], status="done")
        self.dispatch("worker-seventh", mode="write", status="working")

    def test_other_kinds_are_exempt_from_all_three_limits(self):
        for name in ("test-unlimited", "research-unlimited", "review-unlimited", "fix-unlimited"):
            with self.subTest(run=name):
                self.w.run_dir = self.w.run_dir.parent / name
                self.w.run_dir.mkdir()
                self.hd.write_json(self.w.run_dir / "state.json", {"tasks": {"T1": {}}})
                terminal = f"worker-{name}"
                self.w.set_terminals({terminal: {"address": terminal, "status": "working",
                                                "app": "claude-code", "argv": ["claude"]}})
                with mock.patch.dict(os.environ, HC_TERMINAL_ID=terminal):
                    self.dispatch("T1", mode="write")
                    self.round("T1", 20)
                    self.assertIn("SENT=yes", self.send("T1"))
                    for index in range(5):
                        self.dispatch(f"T1-check-r{index}", status="working")
                self.assertFalse((self.w.run_dir / "asks.json").exists())

    def test_dev_runs_without_a_prefix_are_limited(self):
        self.w.run_dir = self.w.run_dir.parent / "20261108-spec-remaining"
        self.w.run_dir.mkdir()
        self.hd.write_json(self.w.run_dir / "state.json", {"tasks": {"T1": {}}})
        self.dispatch("T1", mode="write")
        self.round("T1", 4)
        output = self.send("T1", code=3)
        self.assertIn("FAILURE=LIMIT_REWORK", output)

    def test_run_controls_and_existing_call_rejections_precede_limits(self):
        self.dispatch("T1", mode="write")
        self.round("T1", 4)
        for state in ("paused", "stopping", "stopped", "handoff"):
            with self.subTest(state=state):
                self.hd.set_control(self.w.run_dir, state=state)
                before = self.w.hc_state()
                self.assertIn("RUN_CONTROL=" + state, self.send("T1", code=3))
                self.assertEqual(self.w.hc_state(), before)
                self.assertFalse((self.w.run_dir / "asks.json").exists())
        self.hd.set_control(self.w.run_dir, state="running")
        meta = self.w.meta("T1")
        meta["tidied"] = {"at": 1}
        self.hd.save(self.w.run_dir, meta)
        self.assertIn("FAILURE=TIDIED", self.send("T1", code=3))
        self.assertFalse((self.w.run_dir / "asks.json").exists())
        output = self.direct("run", exit_code=2, **self.run_args("bad-card", card="T9"))
        self.assertIn("FAILURE=UNKNOWN_CARD", output)
        self.assertFalse((self.w.run_dir / "agents" / "bad-card").exists())

    def test_implementer_alt_gets_two_reworks_and_one_escalation_per_card(self):
        self.dispatch("T1", mode="write", role="implementer")
        self.dispatch("T1-alt", mode="write", card="T1", role="implementer-alt")
        self.round("T1-alt", 2)
        self.assertIn("SENT=yes", self.send("T1-alt"))
        self.assertEqual(self.w.meta("T1-alt")["round"], 3)
        output = self.send("T1-alt", code=3)
        self.assert_limit(output, "rework", 2, 2, "limit:T1:rework", "T1")

        before = len(self.w.hc_state()["calls"])
        output = self.direct("run", exit_code=3,
                             **self.run_args("T1-alt2", mode="write", card="T1", role="implementer-alt"))
        self.assert_limit(output, "escalate", 1, 1, "limit:T1:escalate", "T1")
        self.assert_not_started("T1-alt2", before)

        self.answer("limit:T1:escalate")
        self.dispatch("T1-alt2", mode="write", card="T1", role="implementer-alt")
        output = self.direct("run", exit_code=3,
                             **self.run_args("T1-alt3", mode="write", card="T1", role="implementer-alt"))
        self.assert_limit(output, "escalate", 2, 2, "limit:T1:escalate", "T1")

    def test_split_cards_share_origin_escalation_budget_with_implementer_alt(self):
        self.hd.write_json(self.w.run_dir / "state.json", {
            "tasks": {
                "T1": {"status": "parked", "parked_why": "superseded"},
                "T1a": {"status": "running", "origin_card": "T1"},
                "T1b": {"status": "running", "origin_card": "T1"},
                "T1a1": {"status": "running", "origin_card": "T1a"},
                "T2": {"status": "running"},
                "T2a": {"status": "running", "origin_card": "T2"},
            },
        })
        # First-generation split siblings are both allowed.
        self.dispatch("T1a", mode="write", card="T1a", role="implementer")
        self.dispatch("T1b", mode="write", card="T1b", role="implementer")
        # A split child cannot also escalate to implementer-alt without user approval.
        output = self.direct("run", exit_code=3,
                             **self.run_args("T1a-alt", mode="write", card="T1a", role="implementer-alt"))
        self.assert_limit(output, "escalate", 1, 1, "limit:T1:escalate", "T1")
        # A second-generation split is also blocked under the root card's budget.
        output = self.direct("run", exit_code=3,
                             **self.run_args("T1a1", mode="write", card="T1a1", role="implementer"))
        self.assert_limit(output, "escalate", 1, 1, "limit:T1:escalate", "T1")
        # Conversely, a card that already used implementer-alt cannot auto-split.
        self.dispatch("T2-alt", mode="write", card="T2", role="implementer-alt")
        output = self.direct("run", exit_code=3,
                             **self.run_args("T2a", mode="write", card="T2a", role="implementer"))
        self.assert_limit(output, "escalate", 1, 1, "limit:T2:escalate", "T2")
