"""Delivery phases use temporary Topics, fake hc, and bounded subprocess gates."""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from test_hd_dispatch import Env, HD, module


class DeliveryPhases(unittest.TestCase):
    def setUp(self):
        self.w = Env()
        self.addCleanup(shutil.rmtree, self.w.root)
        self.w.patch("parent", status="idle", screen="\u276f suggested")
        self.w.set_terminals({
            "next": {"address": "t2", "status": "idle", "app": "claude-code",
                     "argv": ["claude"], "screen": "\u276f suggested"},
            "third": {"address": "t3", "status": "idle", "app": "codex", "argv": ["codex"]},
        })
        env = mock.patch.dict(os.environ, self.w.env())
        env.start()
        self.addCleanup(env.stop)
        self.hd = module()
        nudge = mock.patch.object(self.hd, "nudge")
        nudge.start()
        self.addCleanup(nudge.stop)
        self.gate_number = 0

    def new_topic(self, topic="A", terminal="t1", agent="claude"):
        owner = {"terminal": terminal, "agent": agent, "session": "session",
                 "space": "space", "cwd": str(self.w.repo)}
        data = self.hd.new_topic_data(topic, topic + " title", owner)
        self.hd.save_topic(self.w.repo, topic, data)
        self.hd.save_backlog(self.w.repo, topic, {"next_item": 1, "items": []})
        return topic

    def data(self, topic="A"):
        return self.hd.delivery_topic_data(self.w.repo, topic)

    def task(self, topic="A", request=True, **fields):
        data = self.data(topic)
        tid = f"k{data['next_task']}"
        data["next_task"] += 1
        task = {"title": tid, "kind": "dev", "detail": "work", "context": [],
                "depends_on": [], "from_backlog": [], "run": None, "request": None}
        if request:
            task["request"] = self.request(f"r-{topic}-{tid}") if request is True else request
        task.update(fields)
        data["tasks"][tid] = task
        self.hd.save_topic(self.w.repo, topic, data)
        return tid

    def request(self, rid, kind="dispatch", **fields):
        request = {"id": rid, "at": 1, "type": kind,
                   "target": "new_tab" if kind == "dispatch" else "owner", "agent": None,
                   "delivered_at": None, **fields}
        if kind == "dispatch":
            request["approved"] = {"by": "user"}
        return request

    def refine(self, topic="A", count=2):
        request = self.request(f"r-{topic}-refine", kind="refine", at=2)
        items = [{"id": f"b{i}", "text": f"item {i}", "status": "refining",
                  "request": dict(request), "task_ids": [], "created_at": 1, "updated_at": 1}
                 for i in range(1, count + 1)]
        self.hd.save_backlog(self.w.repo, topic, {"next_item": count + 1, "items": items})
        return request["id"]

    def bound_task(self, topic, controller="t1", **fields):
        tid = self.task(topic, request=False, **fields)
        run = self.w.repo / ".cc-dispatch" / f"dev-{topic}-{tid}"
        run.mkdir()
        self.hd.write_json(run / "control.json", {"state": "running", "owner": controller})
        data = self.data(topic)
        data["tasks"][tid]["run"] = run.name
        self.hd.save_topic(self.w.repo, topic, data)
        return tid, run

    def notice(self, source="A", terminal="t1", event_id="e1", **fields):
        event = {"id": event_id, "at": 1, "op": "notice", "to": None,
                 "from": {"topic": source}, "text": event_id + " result", "refs": [],
                 "reason": "approval", "user_seen": True, "terminal": terminal,
                 "agent": "claude", "delivered_at": None, **fields}
        with self.hd.topic_lock(self.w.repo, source):
            self.hd.outbox_add(self.w.repo, source, [event])
        return self.hd.MSG_DIR(self.w.repo) / f"{source}.outbox.json"

    def sent(self, name="parent"):
        return self.w.hc_state()["terminals"][name].get("sent", [])

    def deliver(self, **kwargs):
        with mock.patch.object(self.hd, "styled_screen", return_value="\u276f "):
            return self.hd.deliver_topics(self.w.repo, **kwargs)

    def process(self, script, *args, terminal=""):
        return subprocess.Popen(
            [sys.executable, "-B", "-c", script, str(HD.parent), *map(str, args)],
            env=self.w.env(HC_TERMINAL_ID=terminal), stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True)

    def finish(self, process, code=0):
        stdout, stderr = process.communicate(timeout=10)
        self.assertEqual((process.returncode, stderr), (code, ""), stdout + stderr)
        return stdout

    @contextlib.contextmanager
    def observing(self, operation="request", topic="A", package=""):
        self.gate_number += 1
        ready = self.w.root / f"ready-{self.gate_number}"
        release = self.w.root / f"release-{self.gate_number}"
        script = (
            "import json,os,pathlib,sys,time,types\n"
            "sys.path.insert(0,sys.argv.pop(1))\n"
            "import hd_dispatch as hd\n"
            "repo,ready,release=map(pathlib.Path,sys.argv[1:4])\n"
            "operation,topic=sys.argv[4:6]\n"
            "visited=False\n"
            "def screen(*args,**kwargs):\n"
            "    global visited\n"
            "    if not visited:\n"
            "        visited=True; ready.touch(); deadline=time.monotonic()+20\n"
            "        while not release.exists():\n"
            "            if time.monotonic()>deadline: raise TimeoutError('screen gate expired')\n"
            "            time.sleep(.01)\n"
            "    return '\\u276f '\n"
            "hd.styled_screen=screen\n"
            "if operation=='request':\n"
            "    print('RESULT='+json.dumps(hd.deliver_topics(repo,report=False)))\n"
            "elif operation=='notice':\n"
            "    print('RESULT='+json.dumps(hd.deliver_terminal_notices(repo,set())))\n"
            "elif operation in ('adopt','takeover'):\n"
            "    os.environ['HC_TERMINAL_ID']='t2'\n"
            "    args=types.SimpleNamespace(run=str(repo/'.cc-dispatch'/'dev-x'),"
            "frm=sys.argv[6],force=True)\n"
            "    (hd.cmd_adopt if operation=='adopt' else hd.cmd_takeover)(args)\n"
            "    hd.deliver_topics(repo,report=False)\n"
            "else:\n"
            "    hd.cmd_topic_notes(types.SimpleNamespace(repo=str(repo),topic=topic,"
            "ready=False,as_user=False))\n"
        )
        process = self.process(script, self.w.repo, ready, release, operation, topic, package)
        try:
            deadline = time.monotonic() + 10
            while not ready.exists():
                if process.poll() is not None:
                    self.fail("observer exited before the gate: " + repr(process.communicate()))
                self.assertLess(time.monotonic(), deadline, "observer did not reach styled_screen")
                time.sleep(.01)
            yield process, release
        finally:
            release.touch()
            if process.poll() is None:
                process.kill()
            process.communicate(timeout=5)

    def writer(self, topic, code):
        script = (
            "import pathlib,shutil,sys\n"
            "sys.path.insert(0,sys.argv.pop(1))\n"
            "import hd_dispatch as hd\n"
            "repo=pathlib.Path(sys.argv[1]); topic=sys.argv[2]\n"
            "with hd.topic_lock(repo,topic):\n"
            "    data=hd.delivery_topic_data(repo,topic)\n"
            "    exec(sys.argv[3])\n"
        )
        process = self.process(script, self.w.repo, topic, code)
        try:
            return self.finish(process)
        finally:
            if process.poll() is None:
                process.kill()
            process.communicate(timeout=5)

    def result(self, output):
        return json.loads(next(line.removeprefix("RESULT=") for line in output.splitlines()
                               if line.startswith("RESULT=")))

    def clear_topics(self):
        for folder in ("topics", "messages"):
            shutil.rmtree(self.w.repo / ".cc-dispatch" / folder, ignore_errors=True)
        for path in (self.w.repo / ".cc-dispatch").glob("dev-*-k*"):
            shutil.rmtree(path)

    def test_status_checks_only_get_and_normalizes_status(self):
        base = {"state": "live", "address": "t1", "foreground": {"argv": ["claude"]}}
        for status in ("idle", "done", {"state": "idle", "app": "claude-code"}):
            with self.subTest(status=status), mock.patch.object(
                    self.hd, "hc_json", return_value={**base, "status": status}) as get, \
                    mock.patch.object(self.hd, "hc") as hc, \
                    mock.patch.object(self.hd, "styled_screen") as screen:
                info, reason = self.hd.terminal_delivery_status("t1", "claude-code")
                self.assertIsNone(reason)
                self.assertIn(info["status"]["state"], ("idle", "done"))
                get.assert_called_once_with("get", "t1")
                hc.assert_not_called()
                screen.assert_not_called()
        for info, reason in (
                (None, "offline"), ({**base, "state": "finished"}, "offline"),
                ({**base, "status": "working"}, "busy"),
                ({**base, "status": "idle", "foreground": {"argv": ["zsh"]}}, "agent"),
                ({**base, "status": "idle", "foreground": {"argv": ["codex"]}}, "agent")):
            with self.subTest(reason=reason), mock.patch.object(self.hd, "hc_json", return_value=info):
                self.assertEqual(self.hd.terminal_delivery_status("t1", "claude"), (None, reason))

    def test_request_sender_uses_explicit_info_without_observation(self):
        self.new_topic()
        self.refine(count=1)
        data = self.data()
        request = self.hd.delivery_backlog(self.w.repo, "A")["items"][0]["request"]
        info, _ = self.hd.terminal_delivery_status("t1", "claude")
        with mock.patch.object(self.hd, "terminal_delivery_check",
                               side_effect=AssertionError("unexpected observation")):
            self.assertEqual(self.hd.deliver_topic_request(
                self.w.repo, data, request, None, ["b1"], info=info), "t1")
        call = self.w.hc_state()["calls"][-1]
        self.assertEqual(call[:2], ["send", "t1"])
        self.assertEqual(call[-3:], ["--if", "idle", "--json"])
        self.assertIsNone(self.hd.delivery_backlog(self.w.repo, "A")["items"][0]["request"]["delivered_at"])
        for reply in ('{"started":false}', '{"error":"refused"}'):
            with self.subTest(reply=reply), mock.patch.object(
                    self.hd, "hc", return_value=subprocess.CompletedProcess([], 0, reply, "")):
                self.assertIsNone(self.hd.deliver_topic_request(
                    self.w.repo, data, request, None, ["b1"], info=info))

    def test_request_observation_releases_topic_lock_and_keeps_concurrent_data(self):
        self.new_topic()
        self.refine(count=1)
        with self.observing() as (process, release):
            self.writer("A", "data['concurrent']={'kept':True}; hd.save_topic(repo,topic,data)")
            expected = self.data()
            release.touch()
            self.assertEqual(self.result(self.finish(process))[0], ["A:r-A-refine"])
        self.assertEqual(self.data(), expected)
        self.assertEqual(len(self.sent()), 1)
        self.assertEqual(self.deliver()[0], [])
        self.assertEqual(self.data()["concurrent"], {"kept": True})

    def test_request_revalidates_identity_content_binding_and_lifecycle(self):
        changes = {
            "owner_terminal": "data['owner'].update(terminal='t3',agent='codex')",
            "owner_session": "data['owner']['session']='new-session'",
            "cancel": "backlog['items'][0]['request']=None",
            "replace": "backlog['items'][0]['request']['id']='new-request'",
            "target": "backlog['items'][0]['request']['target']='new_tab'",
            "resend": "backlog['items'][0]['request']['delivered_at']=None",
            "kind": "backlog['items'][0]['request']['type']='dispatch'",
            "detail": "backlog['items'][0]['text']='new work'",
            "membership": "backlog['items'].append(dict(backlog['items'][0],id='b2'))",
            "archived": "data['archived']=0",
            "paused": "data['paused_at']=0",
            "deleting": "data['deleting']=0",
            "stopping": "data['stopping_at']=0",
        }
        for name, change in changes.items():
            with self.subTest(change=name):
                self.clear_topics()
                self.new_topic()
                self.refine(count=1)
                with self.observing() as (process, release):
                    self.writer("A", "backlog=hd.delivery_backlog(repo,topic); " + change
                                + "; hd.save_topic(repo,topic,data); hd.save_backlog(repo,topic,backlog)")
                    expected = self.data()
                    backlog = self.hd.delivery_backlog(self.w.repo, "A")
                    release.touch()
                    self.assertEqual(self.result(self.finish(process))[0], [])
                self.assertEqual(self.data(), expected)
                self.assertEqual(self.hd.delivery_backlog(self.w.repo, "A"), backlog)
                self.assertFalse(self.sent())

    def test_deleted_request_topic_is_not_recreated(self):
        self.new_topic()
        self.refine(count=1)
        with self.observing() as (process, release):
            self.writer("A", "shutil.rmtree(hd.topic_dir(repo,topic))")
            release.touch()
            self.assertEqual(self.result(self.finish(process))[0], [])
        self.assertFalse(self.hd.topic_dir(self.w.repo, "A").exists())
        self.assertFalse(self.sent())

    def test_dispatch_rechecks_dependency_facts_before_queuing(self):
        for was_done in (False, True):
            with self.subTest(was_done=was_done):
                self.clear_topics()
                self.new_topic()
                self.new_topic("P", terminal="t3", agent="codex")
                self.task("P", request=False, **({"finished_at": 0} if was_done else {}))
                self.task(request=False, depends_on=["P:k1"])
                for done in (was_done, not was_done):
                    self.writer("P", "data['tasks']['k1']['finished_at']=" + ("0" if done else "None")
                                + "; hd.save_topic(repo,topic,data)")
                    result = self.w.hd("topic", "dispatch", "--repo", str(self.w.repo),
                                       "--topic", "A", "--task", "k1", "--no-launch")
                    self.assertEqual(result.returncode, 0 if done else 3, result.stdout + result.stderr)
                    if done:
                        self.assertEqual(self.data()["tasks"]["k1"]["request"]["target"], "new_tab")
                    else:
                        self.assertEqual(self.w.kv(result)["FAILURE"], "DEPENDS_PENDING")
                    self.assertEqual(self.deliver()[0], [])
                self.assertFalse(self.sent())

    def test_dependency_failure_is_reported_even_when_terminal_is_busy(self):
        self.new_topic()
        self.new_topic("P", terminal="t3", agent="codex")
        self.task("P", request=False)
        self.task(request=False, depends_on=["P:k1"])
        self.w.patch("parent", status="working")
        result = self.w.hd("topic", "dispatch", "--repo", str(self.w.repo), "--topic", "A",
                           "--task", "k1", "--no-launch")
        self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
        self.assertIn("DEPENDS=P:k1", result.stdout)
        self.assertEqual(self.w.kv(result)["FAILURE"], "DEPENDS_PENDING")
        self.assertIsNone(self.data()["tasks"]["k1"]["request"])

    def test_refine_rechecks_members_and_updates_only_pending_member_receipts(self):
        self.new_topic()
        self.refine()
        path = self.hd.topic_dir(self.w.repo, "A") / "backlog.json"
        with self.observing() as (process, release):
            self.writer("A",
                        "backlog=hd.delivery_backlog(repo,topic)\n"
                        "backlog['items'].append({**backlog['items'][0],'id':'b3'})\n"
                        "hd.save_backlog(repo,topic,backlog)")
            expected = json.loads(path.read_text())
            release.touch()
            self.assertEqual(self.result(self.finish(process))[0], [])
        self.assertEqual(json.loads(path.read_text()), expected)
        self.assertFalse(self.sent())
        backlog = self.hd.delivery_backlog(self.w.repo, "A")
        backlog["items"][0]["request"].update(delivered_at=123, delivered_to="t1")
        self.hd.save_backlog(self.w.repo, "A", backlog)
        self.assertEqual(self.deliver()[0], ["A:r-A-refine"])
        saved = json.loads(path.read_text())["items"]
        self.assertEqual(saved[0]["request"]["delivered_at"], 123)
        self.assertTrue(all(item["request"]["delivered_to"] == "t1" for item in saved))

    def test_refine_cancel_resend_and_text_changes_stay_queued(self):
        for change in ("backlog['items'][0]['request']=None",
                       "backlog['items'][0]['text']='edited'",
                       "backlog['items'][0]['request']['delivered_at']=None"):
            with self.subTest(change=change):
                self.clear_topics()
                self.new_topic()
                self.refine()
                with self.observing() as (process, release):
                    self.writer("A", "backlog=hd.delivery_backlog(repo,topic)\n" + change
                                + "\nhd.save_backlog(repo,topic,backlog)")
                    expected = self.hd.delivery_backlog(self.w.repo, "A")
                    release.touch()
                    self.assertEqual(self.result(self.finish(process))[0], [])
                self.assertEqual(self.hd.delivery_backlog(self.w.repo, "A"), expected)
                self.assertFalse(self.sent())

    def test_commit_rechecks_terminal_status_address_and_program(self):
        for changes in ({"status": "working"}, {"state": "finished"},
                        {"address": "t9"}, {"argv": ["codex"], "app": "codex"}):
            with self.subTest(changes=changes):
                self.clear_topics()
                self.w.patch("parent", state="live", status="idle", address="t1",
                             argv=["claude"], app="claude-code")
                self.new_topic(terminal="parent")
                self.refine(count=1)
                with self.observing() as (process, release):
                    self.w.patch("parent", **changes)
                    release.touch()
                    self.assertEqual(self.result(self.finish(process))[0], [])
                self.assertIsNone(self.hd.delivery_backlog(self.w.repo, "A")["items"][0]["request"]["delivered_at"])
                self.assertFalse(self.sent())

    def test_notices_reload_outbox_and_keep_appended_events_and_latest_source(self):
        self.new_topic()
        path = self.notice()
        with self.observing("notice") as (process, release):
            self.writer("A",
                        "data['owner']['terminal']='t3'; data['archived']=0\n"
                        "hd.save_topic(repo,topic,data)\n"
                        "hd.outbox_add(repo,topic,[{'id':'e2','at':2,'op':'notice','to':None,"
                        "'terminal':'t2','agent':'claude','text':'second','delivered_at':None}])")
            release.touch()
            self.assertEqual(self.result(self.finish(process)), ["terminal:t1"])
        events = json.loads(path.read_text())["events"]
        self.assertEqual([event["id"] for event in events], ["e1", "e2"])
        self.assertIsNotNone(events[0]["delivered_at"])
        self.assertIsNone(events[1]["delivered_at"])
        self.assertEqual(self.sent(), ["e1 result"])
        self.assertEqual(self.data()["owner"]["terminal"], "t3")
        with mock.patch.object(self.hd, "styled_screen", return_value="\u276f "):
            self.assertEqual(self.hd.deliver_terminal_notices(self.w.repo, set()), ["terminal:t2"])
        self.assertEqual(self.sent("next"), ["second"])

    def test_notices_recheck_modified_removed_and_already_delivered_events(self):
        for change in (
                "queued['events'][0]['text']='new result'",
                "queued['events'][0]['terminal']='t3'",
                "queued['events'][0]['agent']='codex'",
                "queued['events'][0]['delivered_at']=123",
                "queued['events'].pop(0)"):
            with self.subTest(change=change):
                self.clear_topics()
                self.new_topic()
                path = self.notice()
                self.notice(terminal="t2", event_id="e2")
                with self.observing("notice") as (process, release):
                    self.writer("A", "path=hd.MSG_DIR(repo)/(topic+'.outbox.json')\n"
                                "queued=hd.read_json_strict(path,{'events':[]})\n" + change
                                + "\nhd.write_json(path,queued)")
                    expected = json.loads(path.read_text())["events"][0]
                    release.touch()
                    self.assertEqual(self.result(self.finish(process)), ["terminal:t2"])
                events = json.loads(path.read_text())["events"]
                if expected["id"] == "e1":
                    self.assertEqual(events[0], expected)
                self.assertIsNotNone(events[-1]["delivered_at"])
                self.assertFalse(self.sent())

    def test_notice_can_commit_after_source_topic_is_deleted(self):
        self.new_topic()
        path = self.notice()
        with self.observing("notice") as (process, release):
            self.writer("A", "shutil.rmtree(hd.topic_dir(repo,topic))")
            release.touch()
            self.assertEqual(self.result(self.finish(process)), ["terminal:t1"])
        self.assertIsNotNone(json.loads(path.read_text())["events"][0]["delivered_at"])
        self.assertFalse(self.hd.topic_dir(self.w.repo, "A").exists())

    def test_notice_rechecks_terminal_identity_without_reobserving(self):
        self.new_topic()
        path = self.notice(terminal="parent")
        with self.observing("notice") as (process, release):
            self.w.patch("parent", address="t9")
            release.touch()
            self.assertEqual(self.result(self.finish(process)), [])
        self.assertIsNone(json.loads(path.read_text())["events"][0]["delivered_at"])
        self.assertFalse(self.sent())

    def test_notes_recheck_owner_and_competing_requested_or_ready_notes(self):
        changes = {
            "owner": "data['owner']['terminal']='t3'",
            "session": "data['owner']['session']='changed'",
            "requested":
                "data['owner_notes']={'state':'requested','at':123,'file':'competing.md'}",
            "ready": "data['owner_notes']={'state':'ready','at':123,'file':'competing.md'}",
        }
        for name, change in changes.items():
            with self.subTest(change=name):
                self.clear_topics()
                self.new_topic()
                with self.observing("notes") as (process, release):
                    self.writer("A", change + "; hd.save_topic(repo,topic,data)")
                    expected = self.data()
                    release.touch()
                    self.assertIn("FAILURE=NOTES_UNAVAILABLE", self.finish(process, code=3))
                self.assertEqual(self.data(), expected)
                self.assertFalse(self.sent())

    def test_notes_preserve_pause_rule_and_use_latest_title(self):
        self.new_topic()
        with self.observing("notes") as (process, release):
            self.writer("A", "data.update(paused_at=0,title='Latest title'); "
                        "hd.save_topic(repo,topic,data)")
            release.touch()
            self.assertIn("STATE=requested", self.finish(process))
        self.assertIn("Latest title", self.sent()[0])
        self.assertEqual(self.data()["owner_notes"]["state"], "requested")
        first = self.data()["owner_notes"]
        with mock.patch.dict(os.environ, {"HC_TERMINAL_ID": ""}), mock.patch.object(
                self.hd, "styled_screen", return_value="\u276f "), contextlib.redirect_stdout(io.StringIO()):
            self.hd.cmd_topic_notes(SimpleNamespace(repo=str(self.w.repo), topic="A",
                                                   ready=False, as_user=False))
        self.assertNotEqual(self.data()["owner_notes"]["file"], first["file"])
        self.assertEqual(len(self.sent()), 2)

    def test_notes_recheck_lifecycle_and_terminal_before_sending(self):
        for change in ("data['archived']=0", "data['deleting']=0", "data['stopping_at']=0"):
            with self.subTest(change=change):
                self.clear_topics()
                self.new_topic()
                with self.observing("notes") as (process, release):
                    self.writer("A", change + "; hd.save_topic(repo,topic,data)")
                    expected = self.data()
                    release.touch()
                    self.assertIn("FAILURE=TOPIC_", self.finish(process, code=3))
                self.assertEqual(self.data(), expected)
                self.assertFalse(self.sent())
        self.clear_topics()
        self.new_topic(terminal="parent")
        with self.observing("notes") as (process, release):
            self.w.patch("parent", address="t9")
            release.touch()
            self.assertIn("FAILURE=NOTES_UNAVAILABLE", self.finish(process, code=3))
        self.assertNotIn("owner_notes", self.data())

    def test_busy_index_is_built_once_after_all_observations_and_uses_current_facts(self):
        for starts_busy in (False, True):
            with self.subTest(starts_busy=starts_busy):
                self.clear_topics()
                self.new_topic()
                self.new_topic("B", terminal="t2")
                self.new_topic("Z", terminal="t3", agent="codex")
                self.refine(count=1)
                self.refine("B", count=1)
                _, run = self.bound_task("Z", finished_at=None if starts_busy else 0)
                events = []
                indexes = []
                real_index = self.hd.topic_busy_owners

                def observe(terminal):
                    events.append("observe:" + terminal)
                    if terminal == "t2":
                        with self.hd.topic_lock(self.w.repo, "Z"):
                            data = self.data("Z")
                            data["tasks"]["k1"]["finished_at"] = 0 if starts_busy else None
                            self.hd.save_topic(self.w.repo, "Z", data)
                    return "\u276f "

                def index(repo):
                    self.assertFalse(any(lock["depth"] for lock in self.hd.store._LOCKS.values()))
                    events.append("index")
                    indexes.append(real_index(repo))
                    return indexes[-1]

                with mock.patch.object(self.hd, "styled_screen", side_effect=observe), \
                        mock.patch.object(self.hd, "topic_busy_owners", side_effect=index) as indexed, \
                        mock.patch.object(self.hd, "topic_owner_busy",
                                          side_effect=AssertionError("per-candidate busy scan")):
                    delivered = self.hd.deliver_topics(self.w.repo, report=False)[0]
                self.assertEqual(events, ["observe:t1", "observe:t2", "index"])
                indexed.assert_called_once_with(self.w.repo)
                self.assertEqual(indexes, [set() if starts_busy else {"t1"}])
                self.assertEqual(delivered, ["A:r-A-refine", "B:r-B-refine"])
                self.assertEqual(self.hd.control(run)["owner"], "t1")

    def test_busy_index_preserves_receipt_controller_fallback_and_completion_rules(self):
        self.new_topic(terminal="receipt", agent="codex")
        self.task(request=self.request("legacy", delivered_at=0))
        self.task(request=self.request("old-owner", delivered_at=0, delivered_to="old"))
        self.task(request=self.request("new-tab", delivered_at=0, target="new_tab"))
        self.task(request=self.request("refine", kind="refine", delivered_at=0))
        self.task()
        self.new_topic("B", terminal="unrelated", agent="codex")
        _, owned = self.bound_task("B", controller="controller")
        folder = owned / "agents" / "helper"
        folder.mkdir(parents=True)
        self.hd.write_json(folder / "meta.json",
                           {"call": "helper", "agent_dir": str(folder),
                            "parent": ["ignored"], "started_at": 1})
        self.bound_task("B", controller=None)
        _, fallback = self.bound_task("B", controller=None)
        for name, parent, at in (("old", {"terminal": "old-parent"}, 1), ("new", "new-parent", 2)):
            folder = fallback / "agents" / name
            folder.mkdir(parents=True)
            self.hd.write_json(folder / "meta.json",
                               {"call": name, "agent_dir": str(folder), "parent": parent, "started_at": at})
        for fields in ({"finished_at": 0}, {"abandoned_at": 0}):
            _, ended = self.bound_task("B", controller="ended", **fields)
            (ended / "control.json").write_text("{damaged")
        for state in ({"state": "stopped", "owner": {"terminal": "stopped"}},
                      {"state": "running", "owner": ["retired"], "retired": {"at": 0}}):
            _, ended = self.bound_task("B")
            self.hd.write_json(ended / "control.json", state)
            (ended / "state.json").write_text("{damaged")
        _, finished = self.bound_task("B", controller=True)
        self.hd.write_json(finished / "state.json", {"finished": 0})
        expected = {"controller", "new-parent"}
        self.assertEqual(self.hd.topic_busy_owners(self.w.repo), expected)
        for terminal in (*expected, "receipt", "old", "old-parent", "ended", "stopped", "retired", None):
            self.assertEqual(self.hd.topic_owner_busy(self.w.repo, terminal), terminal in expected)

    def test_deduplicated_observation_and_aliases_allow_one_send_per_round(self):
        for topic, terminal in (("A", "t1"), ("B", "t1"), ("C", "parent")):
            self.new_topic(topic, terminal=terminal)
            self.refine(topic, count=1)
        self.notice(source="C", terminal="parent")
        request_checks = []
        real_notices = self.hd.deliver_terminal_notices

        def terminal_notices(*args, **kwargs):
            request_checks.extend(check.call_args_list)
            return real_notices(*args, **kwargs)

        with mock.patch.object(self.hd, "terminal_delivery_check",
                               wraps=self.hd.terminal_delivery_check) as check, \
                mock.patch.object(self.hd, "styled_screen", return_value="\u276f "), \
                mock.patch.object(self.hd, "deliver_terminal_notices", side_effect=terminal_notices):
            delivered, notices, _ = self.hd.deliver_topics(self.w.repo, report=False)
        self.assertEqual(delivered, ["A:r-A-refine"])
        self.assertEqual(notices, [])
        self.assertEqual(request_checks,
                         [mock.call("t1", "claude"), mock.call("parent", "claude")])
        self.assertEqual(len(self.sent()), 1)

    def assert_adoption_observes_without_topic_lock(self, command):
        self.w.dispatch()
        self.w.patch("third", app="claude-code", argv=["claude"], screen="\u276f suggested")
        self.new_topic(terminal="t3")
        self.task(request=False, run=self.w.run_dir.name)
        self.hd.set_control(self.w.run_dir, state="running", owner="t1")
        self.hd.write_json(self.w.run_dir / "state.json", {"topic": "A", "task": "k1"})
        self.refine()
        result = self.w.hd("handoff", "--run", str(self.w.run_dir), "--no-notes")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        package = self.w.kv(result)["HANDOFF"]
        with self.observing(command, package=package) as (process, release):
            self.writer("A", "data['concurrent']='kept'; hd.save_topic(repo,topic,data)")
            release.touch()
            output = self.finish(process)
        self.assertIn("ADOPTED=dev-x", output)
        self.assertEqual(self.data()["owner"]["terminal"], "t3")
        self.assertEqual(self.hd.control(self.w.run_dir)["owner"], "t2")
        self.assertEqual(self.data()["concurrent"], "kept")
        self.assertEqual(len(self.sent("third")), 1)
        self.assertTrue(all(item["request"]["delivered_to"] == "t3"
                            for item in self.hd.delivery_backlog(self.w.repo, "A")["items"]))

    def test_adopt_allows_delivery_after_releasing_the_outer_topic_and_run_locks(self):
        self.assert_adoption_observes_without_topic_lock("adopt")

    def test_takeover_allows_delivery_after_releasing_the_outer_topic_and_run_locks(self):
        self.assert_adoption_observes_without_topic_lock("takeover")

    def test_unreadable_busy_facts_defer_dispatch_but_keep_refine_and_notices(self):
        self.new_topic()
        self.task()
        self.new_topic("B", terminal="t2")
        self.refine("B")
        self.new_topic("Z", terminal="t3", agent="codex")
        bad = self.hd.topic_dir(self.w.repo, "Z") / "topic.json"
        bad.write_text("{damaged")
        self.notice(source="A", terminal="t3", agent="codex")
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            delivered, notices, _ = self.deliver()
        self.assertIn("SKIPPED=", output.getvalue())
        self.assertEqual(delivered, ["B:r-B-refine"])
        self.assertEqual(notices, ["terminal:t3"])
        self.assertIsNone(self.data()["tasks"]["k1"]["request"]["delivered_at"])
        self.assertEqual(bad.read_text(), "{damaged")

    def test_bad_run_facts_are_not_treated_as_unknown_or_idle(self):
        for filename, payload in (("control.json", "{damaged"), ("state.json", "{damaged"),
                                  ("agents/helper/meta.json", "{damaged"),
                                  ("agents/helper/meta.json", "{}")):
            with self.subTest(filename=filename, payload=payload):
                self.clear_topics()
                self.new_topic()
                _, run = self.bound_task("A", controller=None)
                bad = run / filename
                bad.parent.mkdir(parents=True, exist_ok=True)
                bad.write_text(payload)
                with self.assertRaises(self.hd.FileUnreadable):
                    self.hd.topic_busy_owners(self.w.repo)
                self.assertEqual(bad.read_text(), payload)

    def test_invalid_controller_metadata_defers_dispatch_without_blocking_a_notice(self):
        self.new_topic()
        self.task()
        self.new_topic("Z", terminal="t3", agent="codex")
        _, run = self.bound_task("Z", controller=None)
        bad = run / "agents" / "helper" / "meta.json"
        bad.parent.mkdir(parents=True)
        bad.write_text("{}")
        self.notice(terminal="t3", agent="codex")
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            delivered, notices, _ = self.deliver()
        self.assertEqual(delivered, [])
        self.assertEqual(notices, ["terminal:t3"])
        self.assertIn("SKIPPED=", output.getvalue())
        self.assertIn(str(bad), output.getvalue())
        self.assertEqual(bad.read_text(), "{}")
        self.assertIsNone(self.data()["tasks"]["k1"]["request"]["delivered_at"])

    def assert_invalid_controller_is_retryable(self, value, fallback=False):
        self.clear_topics()
        self.new_topic()
        self.task()
        self.new_topic("Z", terminal="t3", agent="codex")
        _, run = self.bound_task("Z", controller=None if fallback else value)
        bad = run / "control.json"
        field = "owner"
        if fallback:
            for name, parent, started_at, adopted_at in (
                    ("old", "t1", 10, None), ("helper", value, 1, 11)):
                folder = run / "agents" / name
                folder.mkdir(parents=True)
                self.hd.write_json(folder / "meta.json",
                                   {"call": name, "agent_dir": str(folder), "parent": parent,
                                    "started_at": started_at, "adopted": {"at": adopted_at}})
            bad = run / "agents" / "helper" / "meta.json"
            field = "parent"
        original = bad.read_bytes()
        outbox = self.notice(terminal="t2", agent="claude")
        sent_before, notices_before = self.sent(), self.sent("next")
        with self.assertRaises(self.hd.FileUnreadable) as raised:
            self.hd.topic_busy_owners(self.w.repo)
        self.assertTrue(raised.exception.damaged)
        self.assertIn(str(bad), str(raised.exception))
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            delivered, notices, messages = self.deliver()
        self.assertEqual((delivered, notices, messages), ([], ["terminal:t2"], []))
        self.assertIn("SKIPPED=", output.getvalue())
        self.assertIn(str(bad), output.getvalue())
        self.assertEqual(bad.read_bytes(), original)
        self.assertIsNone(self.data()["tasks"]["k1"]["request"]["delivered_at"])
        self.assertEqual(self.sent(), sent_before)
        self.assertIsNotNone(json.loads(outbox.read_text())["events"][0]["delivered_at"])
        self.assertEqual(self.sent("next"), [*notices_before, "e1 result"])
        repaired = json.loads(original)
        repaired[field] = "t3"
        self.hd.write_json(bad, repaired)
        self.assertEqual(self.deliver(), ([], [], []))
        self.assertEqual(self.data()["tasks"]["k1"]["request"]["target"], "new_tab")
        self.assertIsNone(self.data()["tasks"]["k1"]["request"]["delivered_at"])
        self.assertEqual(self.sent(), sent_before)
        self.assertEqual(self.sent("next"), [*notices_before, "e1 result"])

    def test_invalid_control_owner_defers_dispatch_and_sends_independent_notice(self):
        for value in ({"terminal": "t1"}, ["t1"], 1, 1.5, True):
            with self.subTest(owner=value):
                self.assert_invalid_controller_is_retryable(value)

    def test_invalid_fallback_parent_defers_dispatch_and_sends_independent_notice(self):
        for value in ({"terminal": "t1"}, ["t1"], 1, 1.5, True):
            with self.subTest(parent=value):
                self.assert_invalid_controller_is_retryable(value, fallback=True)

    def test_invalid_controller_keeps_refine_mailbox_and_terminal_notices_deliverable(self):
        self.new_topic()
        self.task()
        self.refine()
        self.new_topic("B", terminal="t2")
        with self.hd.topic_lock(self.w.repo, "B"):
            mailbox = self.hd.load_messages(self.w.repo, "B")
            message = self.hd.new_message("B", {"topic": "A"}, "note", "message", [])
            mailbox["items"].append(message)
            self.hd.save_messages(self.w.repo, "B", mailbox)
        self.new_topic("Z", terminal="t3", agent="codex")
        _, run = self.bound_task("Z", controller={"terminal": "t1"})
        bad = run / "control.json"
        original = bad.read_bytes()
        outbox = self.notice(terminal="t3", agent="codex")
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            delivered, notices, messages = self.deliver()
        self.assertEqual((delivered, notices, messages),
                         (["A:r-A-refine"], ["B", "terminal:t3"], []))
        self.assertIn(str(bad), output.getvalue())
        self.assertEqual(bad.read_bytes(), original)
        self.assertIsNone(self.data()["tasks"]["k1"]["request"]["delivered_at"])
        self.assertTrue(all(item["request"]["delivered_at"] is not None
                            for item in self.hd.delivery_backlog(self.w.repo, "A")["items"]))
        self.assertEqual(len(self.sent()), 1)
        self.assertIn("refine", self.sent()[0])
        item, = self.hd.load_messages(self.w.repo, "B")["items"]
        self.assertEqual(item["delivered"]["terminal"], "t2")
        self.assertEqual(item["delivered"]["via"], "terminal")
        self.assertIsNone(item["claiming"])
        self.assertEqual(len(self.sent("next")), 1)
        self.assertIn("Topic B title", self.sent("next")[0])
        self.assertIsNotNone(json.loads(outbox.read_text())["events"][0]["delivered_at"])
        self.assertEqual(self.sent("third"), ["e1 result"])

    def test_damaged_backlog_during_observation_is_kept_for_retry(self):
        self.new_topic()
        self.refine()
        path = self.hd.topic_dir(self.w.repo, "A") / "backlog.json"
        with self.observing() as (process, release):
            self.writer("A", "(hd.topic_dir(repo,topic)/'backlog.json').write_text('{damaged')")
            release.touch()
            self.assertEqual(self.result(self.finish(process))[0], [])
        self.assertEqual(path.read_text(), "{damaged")
        self.assertFalse(self.sent())

    def assert_new_owner_collects(self, command):
        meta = self.w.dispatch()
        self.new_topic(terminal="t3", agent="codex")
        self.task(request=False, run=self.w.run_dir.name)
        meta.update(parent="t3", dispatcher_agent="codex", adopted={"from": "t1", "at": 1})
        self.hd.save(self.w.run_dir, meta)
        self.hd.set_control(self.w.run_dir, state="running", owner="t3")
        Path(meta["report"]).write_text('{"status":"done"}')
        self.w.patch(meta["name"], status="done", turn=1)
        self.assertEqual(self.w.hc_state()["terminals"][meta["name"]]["parent"], "t1")
        output = io.StringIO()
        args = [str(HD), command, "--run", str(self.w.run_dir)]
        if command == "wait":
            args.extend(["--timeout", "0"])
        with mock.patch.dict(os.environ, {"HC_TERMINAL_ID": "t3"}), \
                mock.patch.object(sys, "argv", args), contextlib.redirect_stdout(output):
            self.hd.main()
        self.assertIn("REPORT_OK", output.getvalue())
        self.assertEqual(self.w.meta()["report_check"], "ok")

    def test_new_owner_collect_checks_report_without_a_parent_notification(self):
        self.assert_new_owner_collects("collect")

    def test_new_owner_wait_checks_report_without_a_parent_notification(self):
        self.assert_new_owner_collects("wait")


if __name__ == "__main__":
    unittest.main()
