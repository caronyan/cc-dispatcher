"""hd_dispatch.py against a fake hc (fake_hc.py). Run: python3 -m unittest discover -s shared/tests"""
import contextlib
import io
import json
import os
import shlex
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
# Tests never add their temp repositories to the person's list of repositories (hd_dispatch.REPOS).
os.environ["CC_DISPATCH_REPOS"] = str(Path(tempfile.mkdtemp(prefix="hd-repos-")) / "repos")
HD = HERE.parent / "scripts" / "hd_dispatch.py"
ROOT = HERE.parent.parent
# The real dispatch table. Tests start Tasks of every kind without anyone approving, so the table they run on
# (CC_HD_TABLE) opens every start gate; gate tests pass CC_HD_TABLE=str(REAL_TABLE).
REAL_TABLE = ROOT / "config" / "dispatch.json"
_table = json.loads(REAL_TABLE.read_text())
for _spec in _table["tasks"].values():
    _spec["gate"] = "auto"
os.environ["CC_HD_TABLE"] = str(Path(tempfile.mkdtemp(prefix="hd-table-")) / "dispatch.json")
Path(os.environ["CC_HD_TABLE"]).write_text(json.dumps(_table, ensure_ascii=False))
SCHEMA = {"type": "object", "required": ["status"], "properties": {"status": {"type": "string"}}}


def clean_command(hd, *scope):
    scope = list(map(str, scope))
    with mock.patch.object(sys, "argv", [str(HD), "clean", "plan", "--kind=archived", *scope, "--json"]), \
            contextlib.redirect_stdout(io.StringIO()) as output:
        hd.main()
    plan = json.loads(output.getvalue())["plan"]
    return ["clean", "run", "--kind=archived", *scope, "--plan", plan]


class Env:
    """A temp world: a git repo with a run folder, CC_HD_HOME, a fake hc on PATH and its state."""

    def __init__(self):
        self.root = Path(tempfile.mkdtemp(prefix="hd-test-")).resolve()
        self.bin = self.root / "bin"
        self.bin.mkdir()
        hc = self.bin / "hc"
        hc.write_text(f"#!/bin/sh\nexec {sys.executable} {HERE / 'fake_hc.py'} \"$@\"\n")
        hc.chmod(0o755)
        app = self.bin / "herdr-app"
        app.write_text(f"#!/bin/sh\nexec {sys.executable} {HERE / 'fake_herdr_app.py'} \"$@\"\n")
        app.chmod(0o755)
        codex = self.bin / "codex"
        codex.write_text("#!/bin/sh\nexit 0\n")
        codex.chmod(0o755)
        self.state = self.root / "hc.json"
        self.home = self.root / "hd"
        self.main_settings = self.root / "main settings's.json"
        self.repo = self.root / "repo"
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        subprocess.run(["git", "-C", str(self.repo), "-c", "user.email=t@t", "-c", "user.name=t",
                        "commit", "-q", "--allow-empty", "-m", "init"], check=True)
        self.run_dir = self.repo / ".cc-dispatch" / "dev-x"
        self.run_dir.mkdir(parents=True)
        module("hd_format").write_latest(self.repo)
        self.schema = self.root / "schema.json"
        self.schema.write_text(json.dumps(SCHEMA))
        self.set_terminals({"parent": {"address": "t1", "status": "working", "app": "claude-code",
                                       "argv": ["claude"], "labels": {"herdr.space": "s1"}}})

    def env(self, **extra):
        e = dict(os.environ, PATH=f"{self.bin}:{os.environ['PATH']}", FAKE_HC=str(self.state), FAKE_HERDR=str(self.root / "herdr.json"),
                 CC_HD_HOME=str(self.home), HC_TERMINAL_ID="t1", CODEX_HOME=str(self.root / "nocodex"),
                 HOME=str(self.root / "user"), CLAUDE_CONFIG_DIR=str(self.root / "claude"),
                 CC_HD_MAIN_SETTINGS=str(self.main_settings),
                 CC_HD_RETRY_DELAYS="0", CC_HD_NET="up",
                 CC_HD_QUOTA_JSON=str(self.root / "no-quota.json"),
                 CC_DISPATCH_REPOS=str(self.root / "registry" / "repos"))
        e.update(extra)
        return e

    def hd(self, *args, **env):
        r = subprocess.run([sys.executable, str(HD), *args], capture_output=True, text=True, env=self.env(**env))
        return r

    def clean(self, *selectors, **env):
        scope = ["--repo", str(self.repo), *map(str, selectors)]
        result = self.hd("clean", "plan", "--kind=archived", *scope, "--json", **env)
        if result.returncode:
            return result
        plan = json.loads(result.stdout)["plan"]
        return self.hd("clean", "run", "--kind=archived", *scope, "--plan", plan, **env)

    def kv(self, r):
        return dict(l.split("=", 1) for l in r.stdout.splitlines() if "=" in l and l.split("=", 1)[0].isupper())

    def hc_state(self):
        return json.loads(self.state.read_text())

    def set_terminals(self, terms):
        st = self.hc_state() if self.state.exists() else {"terminals": {}, "calls": []}
        st["terminals"].update(terms)
        self.state.write_text(json.dumps(st))

    def patch(self, name, **kv):
        st = self.hc_state()
        st["terminals"][name].update(kv)
        self.state.write_text(json.dumps(st))

    def dispatch(self, call="a", mode="write", prompt="do it", **env):
        p = self.root / f"prompt-{call}.md"
        p.write_text(prompt)
        r = self.hd("run", "--run", str(self.run_dir), "--call", call, "--mode", mode,
                    *(("--role", "checker" if mode == "read" else "implementer") if self.run_dir.name.startswith("dev-")
                      else ("--agent", "codex")), "--dir", str(self.repo), "--prompt", str(p), "--schema", str(self.schema), **env)
        assert r.returncode == 0, r.stdout + r.stderr
        return self.meta(call)

    def meta(self, call="a"):
        return json.loads((self.run_dir / "agents" / call / "meta.json").read_text())

    def events(self, call="a"):
        f = self.run_dir / "agents" / call / "events.jsonl"
        return [json.loads(l) for l in f.read_text().splitlines()] if f.exists() else []


class Archive(unittest.TestCase):
    def test_retire_ends_a_handoff_nobody_adopted_and_dispatching_again_undoes_it(self):
        w = Env()
        m = w.dispatch("a")
        w.patch(m["name"], status="working")
        (w.run_dir / "state.json").write_text(json.dumps({"tasks": {"a": {"status": "accepting"}}}))
        (w.run_dir / "handoff-notes.md").write_text("交出去")
        self.assertEqual(w.hd("handoff", "--run", str(w.run_dir), "--why", "usage").returncode, 0)
        r = w.hd("retire", "--run", str(w.run_dir))
        self.assertIn("HELPERS_AT_WORK", r.stdout)  # a helper still at work
        w.patch(m["name"], status="done", turn=1)
        r = w.hd("retire", "--run", str(w.run_dir), HC_TERMINAL_ID="")  # from the panel
        kv = w.kv(r)
        self.assertEqual((kv.get("WAS"), kv.get("CLOSED"), kv.get("ARCHIVED")), ("handoff", "a", "yes"), r.stdout + r.stderr)
        c = json.loads((w.run_dir / "control.json").read_text())
        self.assertEqual((c["state"], c["retired"]["from"], c["retired"]["by"]), ("running", "handoff", "panel"))
        st = json.loads((w.run_dir / "state.json").read_text())
        self.assertEqual(st["finished"], c["retired"]["at"])
        self.assertTrue((w.run_dir / "archived").exists())
        self.assertFalse(w.meta()["open"])
        self.assertIn(["kill", m["address"]], [x[:2] for x in w.hc_state()["calls"]])
        rows = json.loads(w.hd("runs", "--repo", str(w.repo), "--json").stdout)
        self.assertEqual(rows, [])  # finished and archived: nothing to carry on
        w.dispatch("b")
        self.assertNotIn("retired", json.loads((w.run_dir / "control.json").read_text()))
        self.assertNotIn("finished", json.loads((w.run_dir / "state.json").read_text()))
        self.assertFalse((w.run_dir / "archived").exists())

    def test_retire_refuses_a_run_its_live_main_agent_still_has(self):
        w = Env()
        w.dispatch("a")
        w.patch(w.meta()["name"], status="done", turn=1)
        r = w.hd("retire", "--run", str(w.run_dir), HC_TERMINAL_ID="t9")
        self.assertIn("MAIN_LIVE", r.stdout)
        self.assertFalse((w.run_dir / "archived").exists())
        self.assertEqual(w.kv(w.hd("retire", "--run", str(w.run_dir), "--keep"))["ARCHIVED"], "no")  # its own main agent may

    def test_dispatching_again_takes_the_run_out_of_the_archive(self):
        w = Env()
        w.dispatch("a")
        (w.run_dir / "archived").write_text("1\n")
        w.dispatch("b")
        self.assertFalse((w.run_dir / "archived").exists())


    def test_delete_refuses_a_run_that_is_not_archived(self):
        w = Env()
        w.dispatch("a")
        r = w.clean("--run", str(w.run_dir), HC_TERMINAL_ID="")
        self.assertIn("NOT_ARCHIVED", r.stdout)
        self.assertTrue(w.run_dir.exists())

    def test_delete_removes_the_archived_run_and_its_code_resources(self):
        w = Env()
        m = w.dispatch("a")
        report_dir = Path(m["report"]).parent
        Path(m["report"]).write_text('{"status": "done"}')
        git = lambda *a: subprocess.run(["git", "-C", str(w.repo), *a], capture_output=True, text=True)
        git("update-ref", "refs/cc-dispatch/dev-x/a/r1", "HEAD")
        git("update-ref", "refs/cc-dispatch/dev-xy/a/r1", "HEAD")  # another run, a longer name
        git("branch", "cc/x/T1")
        other = w.home / "hother"
        other.mkdir(parents=True)
        (w.home / ".panel-bg.json").write_text(json.dumps({"v": 4, "resolved": {f"claude|{w.run_dir}": "s1", "claude|/else": "s2"},
            "packages": {str(w.run_dir / "handoff/1/handoff.json"): ["claude", "s1"]}, "logs": {}}))
        ledger = w.repo / ".cc-dispatch" / ".retro-reviewed.json"
        ledger.write_text(json.dumps({"dev-x": "retro-1", "dev-y": "retro-1"}))
        (w.run_dir / "archived").write_text("1\n")
        w.patch(m["name"], status="done", turn=1)
        r = w.clean("--run", str(w.run_dir), HC_TERMINAL_ID="",
                 CC_HD_AGY_HOME=str(w.root / "agy"), CC_HD_CLAUDE_TMP=str(w.root / "claude-tmp"),
                 CC_DISPATCH_REPOS=str(w.root / "registry" / "repos"))
        kv = w.kv(r)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual((kv["HELPERS"], kv["CLOSED"], kv["SNAPSHOTS"]), ("1", "1", "1"))
        self.assertFalse(w.run_dir.exists())
        self.assertFalse(report_dir.parent.exists())
        self.assertTrue(other.exists())
        self.assertNotIn(m["name"], w.hc_state()["terminals"])
        refs = git("for-each-ref", "--format=%(refname)", "refs/cc-dispatch/").stdout.split()
        self.assertEqual(refs, ["refs/cc-dispatch/dev-xy/a/r1"])
        self.assertEqual(git("branch", "--list", "cc/x/T1").stdout.strip(), "")
        bgc = json.loads((w.home / ".panel-bg.json").read_text())
        self.assertEqual((bgc["resolved"], bgc["packages"]), ({"claude|/else": "s2"}, {}))
        self.assertEqual(json.loads(ledger.read_text()), {"dev-y": "retro-1"})


class ReportBackup(unittest.TestCase):
    def test_collect_and_send_keep_a_copy_in_the_run_folder(self):
        w = Env()
        m = w.dispatch()
        Path(m["report"]).write_text('{"status": "done"}')
        w.patch(m["name"], status="done", turn=1)
        r = w.hd("collect", "--run", str(w.run_dir))
        self.assertIn("REPORT_OK", r.stdout, r.stdout + r.stderr)
        kept = Path(m["agent_dir"]) / "report-r1.json"
        self.assertEqual(json.loads(kept.read_text()), {"status": "done"})
        # send moves round 1's report aside; the run folder still has it, and round 2's lands beside it
        p = w.root / "p2.md"
        p.write_text("again")
        w.hd("send", "--run", str(w.run_dir), "--call", "a", "--prompt", str(p))
        Path(m["report"]).write_text('{"status": "r2"}')
        w.patch(m["name"], status="done", turn=2)
        w.hd("collect", "--run", str(w.run_dir))
        self.assertEqual(json.loads((Path(m["agent_dir"]) / "report-r2.json").read_text()), {"status": "r2"})
        self.assertTrue(kept.exists())


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True).stdout


class Freeze(unittest.TestCase):
    def test_asks_for_a_note_snapshots_the_worktree_and_leaves_a_package(self):
        w = Env()
        (w.repo / "kept.txt").write_text("v1\n")
        git(w.repo, "add", "kept.txt")
        git(w.repo, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "kept")
        m = w.dispatch(prompt="implement the thing")
        (w.repo / "kept.txt").write_text("v2\n")
        (w.repo / "new.txt").write_text("fresh\n")
        progress = Path(m["report"]).parent / "progress-r1.md"
        w.patch(m["name"], status="working", on_send={"status": "done", "turn": 1,
                                                     "write": [str(progress), "## 已完成\n- kept.txt 改成 v2\n"]})
        head = git(w.repo, "rev-parse", "HEAD")
        r = w.hd("freeze", "--run", str(w.run_dir), "--call", "a", "--ask", "20", "--why", "manual")
        kv = w.kv(r)
        self.assertEqual(kv.get("FROZEN"), "a", r.stdout + r.stderr)
        self.assertEqual(kv["PROGRESS"], "yes")
        ref = kv["SNAPSHOT"]
        self.assertEqual(ref, "refs/cc-dispatch/dev-x/a/r1")
        # the snapshot has the uncommitted and untracked files; HEAD, index and worktree are untouched
        self.assertEqual(git(w.repo, "show", f"{ref}:new.txt"), "fresh\n")
        self.assertEqual(git(w.repo, "show", f"{ref}:kept.txt"), "v2\n")
        self.assertEqual(git(w.repo, "rev-parse", "HEAD"), head)
        self.assertIn("?? new.txt", git(w.repo, "status", "--short"))
        self.assertIn(" M kept.txt", git(w.repo, "status", "--short"))
        # the helper was interrupted, asked, and its terminal closed
        st = w.hc_state()
        self.assertNotIn(m["name"], st["terminals"])
        self.assertTrue(any(c[0] == "interrupt" for c in st["calls"]))
        meta = w.meta()
        self.assertFalse(meta["open"])
        self.assertEqual(meta["frozen"]["round"], 1)
        self.assertEqual(meta["acked"], "gone")
        pkg = Path(kv["HANDOFF"])
        data = json.loads((pkg / "handoff.json").read_text())
        self.assertEqual(data["format"], "cc-dispatch-handoff/1")
        self.assertEqual((data["level"], data["call"], data["round"], data["mode"]), ("helper", "a", 1, "write"))
        self.assertEqual(data["snapshot"]["ref"], ref)
        self.assertEqual(sorted(data["files"]), sorted(["handoff.json", "handoff.md", "prompt.md", "changes.diff", "progress.md"]))
        md = (pkg / "handoff.md").read_text()
        self.assertIn("implement the thing", md)
        self.assertIn("kept.txt 改成 v2", md)
        self.assertIn("+v2", md)
        self.assertIn("handoff.md", (pkg / "prompt.md").read_text())
        self.assertEqual([e["ev"] for e in w.events()][-1], "freeze")
        # wait does not report the closed terminal; a second freeze changes nothing
        self.assertIn("WAIT=nothing_running", w.hd("wait", "--run", str(w.run_dir), "--timeout", "5").stdout)
        self.assertEqual(w.kv(w.hd("freeze", "--run", str(w.run_dir), "--call", "a"))["HANDOFF"], str(pkg))

    def test_a_full_context_is_frozen_at_collect_without_asking(self):
        w = Env()
        m = w.dispatch(mode="read")
        w.patch(m["name"], status="error", turn=1,
                screen="■ Codex ran out of room in the model's context window. Start a new thread.\n")
        r = w.hd("collect", "--run", str(w.run_dir))
        kv = w.kv(r)
        self.assertEqual(kv.get("FAILURE"), "context_limit", r.stdout)
        self.assertTrue(Path(kv["HANDOFF"], "handoff.json").exists())
        st = w.hc_state()
        self.assertNotIn(m["name"], st["terminals"])
        self.assertFalse(any(c[0] == "send" for c in st["calls"]))
        meta = w.meta()
        self.assertIsNone(meta["frozen"]["snapshot"])
        self.assertIn("context window", Path(m["agent_dir"], "screen-r1.txt").read_text())


class Network(unittest.TestCase):
    def test_offline_waits_without_using_a_retry_then_carries_on(self):
        w = Env()
        m = w.dispatch()
        w.patch(m["name"], status="error", turn=1, screen="■ stream disconnected before completion: error sending request\n")
        r = w.hd("collect", "--run", str(w.run_dir), CC_HD_NET="down")
        kv = w.kv(r)
        self.assertEqual((kv["RETRYING"], kv.get("NET"), kv.get("FAILURE")), ("a(network)", "down", None), r.stdout)
        t = w.hc_state()["terminals"][m["name"]]
        self.assertEqual(t["labels"].get("cc.net"), "down")
        self.assertNotIn("cc.retry", t["labels"])
        self.assertEqual(len(t["sent"]), 1)  # just the dispatch
        # still down a long while later: still waiting, still no retry used, nothing reported
        meta = w.meta()
        meta["retry"]["at"] = 0
        (w.run_dir / "agents" / "a" / "meta.json").write_text(json.dumps(meta))
        r = w.hd("wait", "--run", str(w.run_dir), "--timeout", "1", CC_HD_NET="down")
        self.assertIn("WAIT=timeout", r.stdout)
        self.assertEqual(w.meta()["retry"]["n"], 0)
        self.assertEqual(len(w.hc_state()["terminals"][m["name"]]["sent"]), 1)
        # back online: told to carry on, the label goes, and the four retries are all still there
        meta = w.meta()
        meta["retry"]["at"] = 0
        (w.run_dir / "agents" / "a" / "meta.json").write_text(json.dumps(meta))
        w.patch(m["name"], on_send={"status": "working", "turn": 1})
        r = w.hd("collect", "--run", str(w.run_dir))
        t = w.hc_state()["terminals"][m["name"]]
        self.assertIn("网络中断", t["sent"][-1])
        self.assertNotIn("cc.net", t["labels"])
        self.assertNotIn("NET", w.kv(r))
        self.assertEqual(w.meta()["retry"]["n"], 0)
        evs = [json.loads(l)["ev"] for l in (Path(m["agent_dir"]) / "events.jsonl").read_text().splitlines()]
        self.assertIn("offline", evs)

    def test_offline_marks_working_helpers_and_auth_is_still_reported(self):
        w = Env()
        m = w.dispatch("a")
        n = w.dispatch("b")
        w.patch(m["name"], status="working", turn=0)
        w.patch(n["name"], status="error", turn=1, screen="error: 401 Unauthorized, run codex login\n")
        r = w.hd("collect", "--run", str(w.run_dir), CC_HD_NET="down")
        self.assertEqual(w.kv(r).get("FAILURE"), "auth", r.stdout)
        self.assertEqual(w.hc_state()["terminals"][m["name"]]["labels"].get("cc.net"), "down")


class Quota(unittest.TestCase):
    def test_wait_asks_any_main_agent_once_per_window_past_the_threshold(self):
        w = Env()
        w.dispatch()
        st = w.hc_state()
        st["terminals"]["parent"]["argv"] = ["/opt/bin/codex", "--sandbox", "danger-full-access"]
        w.state.write_text(json.dumps(st))
        q = w.root / "quota.json"
        reset = int(time.time()) + 3600
        q.write_text(json.dumps([
            {"provider": "claude", "kind": "subscription", "windows": [{"name": "5 hours", "used": 99}]},
            {"provider": "codex", "kind": "subscription", "user": "old", "windows": [{"name": "7 days", "used": 95}]},
            {"provider": "codex", "kind": "subscription", "user": "me", "last": True,
             "windows": [{"name": "5 hours", "used": 92, "resetsAt": reset}, {"name": "7 days", "used": 40}]}]))
        r = w.hd("collect", "--run", str(w.run_dir), CC_HD_QUOTA_JSON=str(q))
        self.assertIn("CC_HANDOFF=usage USAGE=codex:5h:92", r.stdout)
        self.assertIn(str(w.run_dir), r.stdout)
        self.assertIn("先问用户要不要现在交接", r.stdout)
        self.assertNotIn(":7d:", r.stdout.split("CC_HANDOFF")[1].splitlines()[0])
        r = w.hd("collect", "--run", str(w.run_dir), CC_HD_QUOTA_JSON=str(q))
        self.assertNotIn("CC_HANDOFF", r.stdout)  # once per window until it resets
        r = w.hd("collect", "--run", str(w.run_dir), CC_HD_QUOTA_JSON=str(q), HC_TERMINAL_ID="t9")
        self.assertNotIn("CC_HANDOFF", r.stdout)  # not this run's main agent


class CallShape(unittest.TestCase):
    """A call's meta.json holds every field the data migrations guarantee, so the panel needs no fallbacks."""

    def required(self):
        sys.path.insert(0, str(HD.parent))
        try:
            import importlib
            return set(importlib.import_module("migrations.m0003_legacy_reads").META_DEFAULTS)
        finally:
            sys.path.remove(str(HD.parent))

    def test_a_dispatched_call_has_every_field(self):
        w = Env()
        w.dispatch()
        missing = self.required() - set(w.meta())
        self.assertFalse(missing, f"hd_dispatch.py CALL_META 缺少这些字段，新调用写出后面板会读到空值：{sorted(missing)}")

    def test_a_handed_over_call_keeps_every_field(self):
        w = Env()
        m = w.dispatch()
        w.patch(m["name"], status="error", turn=1,
                screen="\u25a0 Codex ran out of room in the model's context window.\n")
        w.hd("collect", "--run", str(w.run_dir))
        Path(m["report"]).write_text('{"status": "partial"}')
        w.hd("handover", "--run", str(w.run_dir), "--call", "a", "--why", "context_limit", "--note", "x")
        self.assertFalse(self.required() - set(w.meta()))


class Handover(unittest.TestCase):
    def test_codex_to_a_fresh_codex_keeps_call_report_and_worktree(self):
        w = Env()
        m = w.dispatch()
        w.patch(m["name"], status="error", turn=1,
                screen="■ Codex ran out of room in the model's context window.\n")
        w.hd("collect", "--run", str(w.run_dir))  # freezes it
        Path(m["report"]).write_text('{"status": "partial"}')
        r = w.hd("handover", "--run", str(w.run_dir), "--call", "a", "--why", "context_limit", "--note", "先跑测试")
        kv = w.kv(r)
        self.assertEqual((kv.get("AGENT"), kv.get("ROUND"), kv.get("FIRST_MESSAGE")), ("codex", "2", "sent"), r.stdout + r.stderr)
        meta = w.meta()
        self.assertEqual((meta["call"], meta["round"], meta["agent"], meta["open"]), ("a", 2, "codex", True))
        self.assertEqual(meta["report"], m["report"])
        self.assertEqual(meta["handovers"][0]["from"], "codex")
        self.assertTrue(Path(m["report"]).with_name("report.r1.json").exists())
        task = Path(m["agent_dir"], "task-2.md").read_text()
        self.assertIn("handoff.md", task)
        self.assertIn("先跑测试", task)
        self.assertIn(f"回报文件：{m['report']}", task)
        t = w.hc_state()["terminals"][meta["name"]]
        self.assertEqual((t["argv"][:1], t["labels"]["cc.agent"], t["labels"]["cc.round"], t["cwd"]),
                         (["codex"], "codex", "2", str(w.repo)))
        self.assertEqual(w.events()[-1]["ev"], "handover")
        # the new terminal is simply working: wait reports nothing until it settles
        self.assertIn("WAIT=timeout", w.hd("wait", "--run", str(w.run_dir), "--timeout", "1").stdout)

    def test_from_the_panel_the_new_helper_stays_under_its_main_agent(self):
        w = Env()  # its main agent is the live terminal "parent" at t1
        m = w.dispatch()
        self.assertEqual(w.hc_state()["terminals"][m["name"]]["parent"], "t1")
        w.patch(m["name"], status="error", turn=1, screen="■ Codex ran out of room in the model's context window.\n")
        w.hd("collect", "--run", str(w.run_dir))
        r = w.hd("handover", "--run", str(w.run_dir), "--call", "a", "--why", "manual", HC_TERMINAL_ID="")
        self.assertEqual(w.kv(r).get("FIRST_MESSAGE"), "sent", r.stdout + r.stderr)
        self.assertEqual(w.hc_state()["terminals"][w.meta()["name"]]["parent"], "t1")
        self.assertTrue(all("--outlive-parent" in call for call in w.hc_state()["calls"] if call[0] == "run"))
        self.assertFalse(w.hc_state()["terminals"][w.meta()["name"]]["die_with_parent"])

    def test_a_main_agent_that_is_gone_is_not_named_as_parent(self):
        w = Env()
        w.patch("parent", state="gone")
        m = w.dispatch()
        self.assertIsNone(w.hc_state()["terminals"][m["name"]]["parent"])

    def test_to_claude_from_the_panel_tells_the_dispatcher(self):
        w = Env()
        m = w.dispatch(mode="read")
        w.patch(m["name"], status="working",
                on_send={"status": "done", "turn": 1, "write": [str(Path(m["report"]).parent / "progress-r1.md"), "进度"]})
        r = w.hd("handover", "--run", str(w.run_dir), "--call", "a", "--to", "claude", "--ask", "10", "--notify")
        kv = w.kv(r)
        self.assertEqual((kv.get("AGENT"), kv.get("ISOLATION"), kv.get("NOTIFIED")), ("claude", "weak", "yes"), r.stdout + r.stderr)
        meta = w.meta()
        st = w.hc_state()
        run_call = [c for c in st["calls"] if c[0] == "run"][-1]
        argv = run_call[run_call.index("--") + 1:]
        self.assertEqual(argv[:5], ["claude", "--settings", str(w.main_settings), "--session-id", meta["agent_session"]])
        self.assertIn("--disallowedTools", argv)
        self.assertIn("--add-dir", argv)
        self.assertIn("task-2.md", argv[-1])
        self.assertIn("移交给了 Claude Code", st["terminals"]["parent"]["sent"][-1])
        self.assertEqual(meta["claude_sessions"], [meta["agent_session"]])
        self.assertIn(["label", m["address"], "cc.handover=claude"], [c[:3] for c in st["calls"]])

    def test_to_agy_runs_it_with_the_task_on_its_command_line(self):
        w = Env()
        agy = w.bin / "agy"
        agy.write_text("#!/bin/sh\nexit 0\n")
        agy.chmod(0o755)
        m = w.dispatch(mode="read")
        w.patch(m["name"], status="working",
                on_send={"status": "done", "turn": 1, "write": [str(Path(m["report"]).parent / "progress-r1.md"), "进度"]})
        r = w.hd("handover", "--run", str(w.run_dir), "--call", "a", "--to", "agy", "--ask", "10",
                 CC_HD_AGY_HOME=str(w.root / "noagy"))
        kv = w.kv(r)
        self.assertEqual((kv.get("AGENT"), kv.get("ISOLATION")), ("agy", "weak"), r.stdout + r.stderr)
        meta = w.meta()
        run_call = [c for c in w.hc_state()["calls"] if c[0] == "run"][-1]
        argv = run_call[run_call.index("--") + 1:]
        self.assertEqual(argv[:2], ["agy", "--dangerously-skip-permissions"])
        self.assertIn("--add-dir", argv)
        self.assertEqual(argv[-2], "-i")
        self.assertIn("task-2.md", argv[-1])
        self.assertIsNone(meta.get("agent_session"))

    def test_refused_while_paused(self):
        w = Env()
        w.dispatch()
        w.hd("pause", "--run", str(w.run_dir))
        r = w.hd("handover", "--run", str(w.run_dir), "--call", "a")
        self.assertEqual(r.returncode, 3)
        self.assertEqual(w.meta()["round"], 1)


class DefaultAgent(unittest.TestCase):
    """run picks the helper by the run's kind: agy (Gemini 4 Neon) for research, Codex otherwise."""

    def agy(self, w, models="gemini-4-neon-low\ngemini-4-neon-medium\ngemini-4-neon-high\n"):
        f = w.bin / "agy"
        f.write_text(f"#!/bin/sh\nif [ \"$1\" = models ]; then printf '%s' '{models}'; fi\nexit 0\n")
        f.chmod(0o755)

    def research(self, w, call="web", *extra, **env):
        rd = w.repo / ".cc-dispatch" / "research-x"
        rd.mkdir(parents=True, exist_ok=True)
        p = w.root / f"prompt-{call}.md"
        p.write_text("look it up")
        r = w.hd("run", "--run", str(rd), "--call", call, "--mode", "read", "--dir", str(w.repo),
                 "--prompt", str(p), "--schema", str(w.schema), *(extra or ("--role", "investigator")), CC_HD_AGY_HOME=str(w.root / "noagy"), **env)
        return rd, r

    def argv(self, w):
        c = [c for c in w.hc_state()["calls"] if c[0] == "run"][-1]
        return c[c.index("--") + 1:] if "--" in c else c[c.index("--json") + 1:]

    def test_research_goes_to_agy_on_gemini_4_neon(self):
        w = Env()
        self.agy(w)
        rd, r = self.research(w)
        kv = w.kv(r)
        self.assertEqual((kv.get("AGENT"), kv.get("MODEL"), kv.get("EFFORT"), kv.get("FALLBACK")),
                         ("agy", "gemini-4-neon", "medium", None), r.stdout + r.stderr)
        argv = self.argv(w)
        self.assertEqual(argv[argv.index("--model") + 1], "gemini-4-neon-medium")
        meta = json.loads((rd / "agents" / "web" / "meta.json").read_text())
        self.assertEqual((meta["agent"], meta["model"], meta["fallback"], meta["role"]),
                         ("agy", "gemini-4-neon", "codex", "investigator"))

    def test_the_user_named_model_and_effort_override_the_table(self):
        w = Env()
        self.agy(w)
        _, r = self.research(w, "web", "--role", "investigator", "--effort", "high")
        argv = self.argv(w)
        self.assertEqual(argv[argv.index("--model") + 1], "gemini-4-neon-high", r.stdout + r.stderr)
        _, r = self.research(w, "web2", "--role", "investigator", "--agent", "codex", "--model", "gpt-x")
        argv = self.argv(w)
        self.assertEqual((w.kv(r).get("AGENT"), argv[argv.index("-m") + 1]), ("codex", "gpt-x"), r.stdout)
        self.assertIn("model_reasoning_effort=xhigh", argv)  # Codex's default effort, not agy's

    def test_a_run_without_a_role_names_the_roles_of_its_kind(self):
        w = Env()
        _, r = self.research(w, "web", "--title", "无角色")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("MISSING_ROLE", r.stdout + r.stderr)
        self.assertIn("investigator", r.stdout + r.stderr)

    def test_an_unknown_role_is_refused(self):
        w = Env()
        _, r = self.research(w, "web", "--role", "implementer")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("BAD_TABLE", r.stdout + r.stderr)

    def test_agy_sends_no_notes_and_its_passing_blocked_report_is_not_a_failure(self):
        w = Env()
        self.agy(w)
        rd, r = self.research(w)
        self.assertEqual(w.kv(r).get("AGENT"), "agy", r.stdout + r.stderr)
        name = json.loads((rd / "agents" / "web" / "meta.json").read_text())["name"]
        self.assertFalse(w.hc_state()["terminals"][name]["notify"])  # hc types no notes into the main agent
        w.patch(name, status="blocked", app="antigravity", status_ms=int(time.time() * 1000))
        r = w.hd("collect", "--run", str(rd))
        self.assertNotIn("FAILURE=", r.stdout)  # agy reports blocked (auth) for a few seconds as it starts
        self.assertIn("WORKING=web", r.stdout)
        w.patch(name, status_ms=int(time.time() * 1000) - 60_000)
        r = w.hd("collect", "--run", str(rd))
        self.assertIn("FAILURE=blocked", r.stdout)  # still blocked half a minute later: a person is needed

    def test_codex_helpers_keep_hc_notes(self):
        w = Env()
        m = w.dispatch()
        self.assertTrue(w.hc_state()["terminals"][m["name"]]["notify"])

    def test_other_kinds_go_to_codex_on_the_tables_model_and_effort(self):
        w = Env()
        self.agy(w)
        m = w.dispatch()
        self.assertEqual((m["agent"], m["model"], m["effort"], m["role"]), ("codex", "gpt-6.1-sol", "xhigh", "implementer"))
        argv = self.argv(w)
        self.assertEqual(argv[:2], ["codex", "--no-daemon"])
        self.assertEqual(argv[argv.index("-m") + 1], "gpt-6.1-sol")
        self.assertIn("model_reasoning_effort=xhigh", argv)

    def test_without_agy_research_falls_back_to_codex(self):
        w = Env()
        rd, r = self.research(w, PATH=f"{w.bin}:/usr/bin:/bin")  # no agy on it
        kv = w.kv(r)
        self.assertEqual((kv.get("AGENT"), kv.get("FALLBACK")), ("codex", "agy→codex why=agy_missing"), r.stdout)
        argv = self.argv(w)
        self.assertEqual(argv[argv.index("-m") + 1], "gpt-6.1-sol")  # the fallback on its own defaults
        meta = json.loads((rd / "agents" / "web" / "meta.json").read_text())
        self.assertEqual((meta["agent"], meta["model"], meta["effort"], meta["fell_back"]["why"]),
                         ("codex", "gpt-6.1-sol", "xhigh", "agy_missing"))

    def test_a_model_agy_does_not_list_falls_back(self):
        w = Env()
        self.agy(w, models="gemini-3-pro\n")
        _, r = self.research(w)
        self.assertEqual(w.kv(r).get("FALLBACK"), "agy→codex why=model_unavailable", r.stdout)

    def test_a_used_up_gemini_window_falls_back(self):
        w = Env()
        self.agy(w)
        q = w.root / "quota.json"
        q.write_text(json.dumps([{"provider": "antigravity-bridge", "kind": "subscription", "windows": [
            {"name": "Gemini · 5 hours", "used": 100, "resetsAt": int(time.time()) + 3600},
            {"name": "Claude & GPT · 7 days", "used": 10}]}]))
        _, r = self.research(w, CC_HD_QUOTA_JSON=str(q))
        self.assertEqual(w.kv(r).get("FALLBACK"), "agy→codex why=quota:5h_Gemini", r.stdout)

    def test_a_fallback_of_ask_fails_and_asks_the_user(self):
        w = Env()
        rd, r = self.research(w, "web", "--role", "investigator", "--fallback", "ask", PATH=f"{w.bin}:/usr/bin:/bin")
        self.assertEqual(r.returncode, 3)
        self.assertIn("AGENT_UNAVAILABLE", r.stdout)
        self.assertEqual(w.kv(r).get("FAILURE"), "agent_unavailable")
        self.assertFalse((rd / "agents" / "web" / "meta.json").exists())

    def test_a_skipped_side_role_is_not_dispatched(self):
        w = Env()
        rd = w.repo / ".cc-dispatch" / "review-x"
        rd.mkdir(parents=True)
        p = w.root / "prompt-side.md"
        p.write_text("review it")
        r = w.hd("run", "--run", str(rd), "--call", "reviewer-gemini", "--role", "side-reviewer", "--mode", "read",
                 "--dir", str(w.repo), "--prompt", str(p), "--schema", str(w.schema),
                 CC_HD_AGY_HOME=str(w.root / "noagy"), PATH=f"{w.bin}:/usr/bin:/bin")
        self.assertEqual((r.returncode, w.kv(r).get("FAILURE")), (3, "role_skipped"), r.stdout + r.stderr)
        self.assertIn("ROLE_SKIPPED", r.stdout)
        self.assertFalse((rd / "agents" / "reviewer-gemini" / "meta.json").exists())

    def test_agy_stopping_on_its_quota_hands_the_call_to_codex(self):
        w = Env()
        self.agy(w)
        rd, _ = self.research(w)
        meta = json.loads((rd / "agents" / "web" / "meta.json").read_text())
        w.patch(meta["name"], status="error", turn=1, screen="Error: RESOURCE_EXHAUSTED: Gemini quota used up\n")
        r = w.hd("collect", "--run", str(rd))
        kv = w.kv(r)
        self.assertEqual(kv.get("FAILURE"), "quota", r.stdout)
        self.assertTrue(kv.get("FALLBACK", "").startswith("web agy→codex why=quota round=2"), r.stdout + r.stderr)
        meta = json.loads((rd / "agents" / "web" / "meta.json").read_text())
        self.assertEqual((meta["agent"], meta["round"], meta["handovers"][-1]["why"]), ("codex", 2, "fallback:quota"))
        self.assertEqual((meta["model"], meta["effort"], meta["fallback"]), ("gpt-6.1-sol", "xhigh", "ask"))
        argv = self.argv(w)
        self.assertEqual(argv[argv.index("-m") + 1], "gpt-6.1-sol")

    def test_agy_without_fallback_is_reported_as_it_is(self):
        w = Env()
        self.agy(w)
        rd, _ = self.research(w, "web", "--role", "investigator", "--fallback", "ask")
        meta = json.loads((rd / "agents" / "web" / "meta.json").read_text())
        w.patch(meta["name"], status="error", turn=1, screen="Error: model gemini-4-neon-medium not available\n")
        r = w.hd("collect", "--run", str(rd))
        self.assertEqual(w.kv(r).get("FAILURE"), "model_unavailable", r.stdout)
        self.assertNotIn("FALLBACK", r.stdout)
        self.assertEqual(json.loads((rd / "agents" / "web" / "meta.json").read_text())["agent"], "agy")


class DispatcherHandoff(unittest.TestCase):
    def test_needs_notes_then_stops_new_work_and_leaves_a_package(self):
        w = Env()
        w.dispatch()
        r = w.hd("handoff", "--run", str(w.run_dir))
        self.assertEqual(r.returncode, 2)
        self.assertIn("NOTES_MISSING", r.stdout + r.stderr)
        (w.run_dir / "handoff-notes.md").write_text("用户要修 X；T1 在跑，下一步验收")
        (w.run_dir / "state.json").write_text(json.dumps({"phase": "implement", "children": ["fix-1"]}))
        r = w.hd("handoff", "--run", str(w.run_dir), "--why", "usage")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        kv = w.kv(r)
        pkg = Path(kv["HANDOFF"])
        self.assertEqual(pkg, w.run_dir / "handoff" / "1")
        self.assertIn("----- prompt for the next main agent -----", r.stdout)
        data = module("hd_handoff").read(pkg)
        self.assertEqual((data["level"], data["skill"], data["from"]["agent"], data["from"]["terminal"]),
                         ("dispatcher", "cc-herdr-dispatch-dev", "claude", "t1"))
        self.assertEqual([c["call"] for c in data["calls"]], ["a"])
        self.assertEqual(data["children"], ["fix-1"])
        self.assertIn("notes.md", data["files"])
        md = (pkg / "handoff.md").read_text()
        self.assertIn("用户要修 X", md)
        self.assertIn(f"adopt --run {w.run_dir} --from {pkg}", md)
        self.assertIn("自己的用量快到上限", md)
        ctl = json.loads((w.run_dir / "control.json").read_text())
        self.assertEqual((ctl["state"], ctl["prev"]["state"]), ("handoff", "running"))
        # no new work, and the old dispatcher's wait ends at once
        p = w.root / "p.md"
        p.write_text("more")
        r = w.hd("send", "--run", str(w.run_dir), "--call", "a", "--prompt", str(p))
        self.assertEqual((r.returncode, w.kv(r).get("RUN_CONTROL")), (3, "handoff"))
        r = w.hd("wait", "--run", str(w.run_dir), "--timeout", "30")
        self.assertEqual(w.kv(r).get("RUN_CONTROL"), "handoff")
        self.assertNotIn("WAIT=timeout", r.stdout)
        # a second handoff is the next package, keeping the state from before the first
        r = w.hd("handoff", "--run", str(w.run_dir))
        self.assertEqual(Path(w.kv(r)["HANDOFF"]).name, "2")
        self.assertEqual(json.loads((w.run_dir / "control.json").read_text())["prev"]["state"], "running")
        # resume cancels it
        r = w.hd("resume", "--run", str(w.run_dir))
        self.assertEqual(w.kv(r).get("HANDOFF"), "cancelled")
        self.assertEqual(json.loads((w.run_dir / "control.json").read_text())["state"], "running")

    def test_a_paused_run_goes_back_to_paused_when_cancelled(self):
        w = Env()
        w.dispatch()
        w.hd("pause", "--run", str(w.run_dir))
        w.hd("handoff", "--run", str(w.run_dir), "--no-notes")
        w.hd("resume", "--run", str(w.run_dir))
        self.assertEqual(json.loads((w.run_dir / "control.json").read_text())["state"], "paused")

    def test_adopt_moves_the_run_to_the_new_main_agent(self):
        w = Env()
        w.dispatch()
        w.set_terminals({"next": {"address": "t2", "status": "working", "app": "codex",
                                  "argv": ["/usr/local/bin/codex"], "labels": {"herdr.space": "s1"}}})
        # nothing to adopt before a handoff
        r = w.hd("adopt", "--run", str(w.run_dir), "--from", str(w.run_dir / "handoff" / "1"), HC_TERMINAL_ID="t2")
        self.assertNotEqual(r.returncode, 0)
        pkg = w.kv(w.hd("handoff", "--run", str(w.run_dir), "--no-notes"))["HANDOFF"]
        r = w.hd("adopt", "--run", str(w.run_dir), "--from", pkg, HC_TERMINAL_ID="t2")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        kv = w.kv(r)
        self.assertEqual((kv["ADOPTED"], kv["CALLS"], kv["RUN_CONTROL"], kv["AGENT"]), ("dev-x", "a", "running", "codex"))
        m = w.meta()
        self.assertEqual((m["parent"], m["dispatcher_agent"], m["adopted"]["from"]), ("t2", "codex", "t1"))
        self.assertEqual(w.events()[-1]["ev"], "adopt")
        ctl = json.loads((w.run_dir / "control.json").read_text())
        self.assertEqual((ctl["state"], ctl["owner"]), ("running", "t2"))
        # adopting again is a no-op; the old main agent is shut out
        r = w.hd("adopt", "--run", str(w.run_dir), "--from", pkg, HC_TERMINAL_ID="t2")
        self.assertEqual(w.kv(r).get("ALREADY"), "yes")
        p = w.root / "p.md"
        p.write_text("more")
        r = w.hd("send", "--run", str(w.run_dir), "--call", "a", "--prompt", str(p))
        self.assertEqual((r.returncode, w.kv(r).get("RUN_CONTROL")), (3, "adopted"))
        r = w.hd("wait", "--run", str(w.run_dir), "--timeout", "30")
        self.assertEqual(w.kv(r).get("RUN_CONTROL"), "adopted")
        for cmd in ("cleanup", "pause", "resume", "stop", "freeze"):
            r = w.hd(cmd, "--run", str(w.run_dir), *(["--call", "a"] if cmd == "freeze" else []))
            self.assertEqual((cmd, r.returncode, w.kv(r).get("RUN_CONTROL")), (cmd, 3, "adopted"))
        self.assertTrue(w.meta()["open"])
        # pause by the new owner keeps it the owner
        w.hd("pause", "--run", str(w.run_dir), HC_TERMINAL_ID="t2")
        ctl = json.loads((w.run_dir / "control.json").read_text())
        self.assertEqual((ctl["state"], ctl["owner"]), ("paused", "t2"))


class Lost(unittest.TestCase):
    def vanish(self, w, call):
        st = w.hc_state()
        st["terminals"].pop(w.meta(call)["name"])
        w.state.write_text(json.dumps(st))

    def test_a_terminal_that_vanished_while_open_is_lost(self):
        w = Env()
        w.dispatch("a")
        w.dispatch("b")
        Path(w.meta("b")["report"]).write_text('{"status": "done"}')  # b handed in a good report
        w.patch(w.meta("b")["name"], status="done")
        w.hd("collect", "--run", str(w.run_dir))
        self.assertEqual(w.meta("b")["report_check"], "ok")
        self.vanish(w, "a")
        self.vanish(w, "b")
        r = w.hd("collect", "--run", str(w.run_dir))
        self.assertIn("FAILURE=lost", r.stdout)
        self.assertEqual(w.meta("a")["failure"], "lost")
        self.assertEqual(w.meta("a")["lost"]["round"], 1)
        self.assertIn("lost", [e["ev"] for e in w.events("a")])
        self.assertNotEqual(w.meta("b").get("failure"), "lost")  # its work is in
        st = w.hd("status", "--run", str(w.run_dir)).stdout
        self.assertIn("\tlost\t", st.splitlines()[0])
        # cleanup is the main agent dealing with it
        w.hd("cleanup", "--run", str(w.run_dir), "--call", "a")
        self.assertNotIn("lost", w.meta("a"))

    def test_cleanup_records_a_report_that_was_read_without_collect(self):
        w = Env()
        w.dispatch("a")
        Path(w.meta("a")["report"]).write_text('{"status": "done"}')
        w.hd("cleanup", "--run", str(w.run_dir), "--call", "a")
        self.assertEqual(w.meta("a")["report_check"], "ok")
        self.assertIn(("settle", "ok"), [(e["ev"], e.get("report")) for e in w.events("a")])
        w.dispatch("b")
        w.hd("cleanup", "--run", str(w.run_dir), "--call", "b")
        self.assertIsNone(w.meta("b").get("report_check"))  # nothing handed in: still not a finished card

    def test_cleaned_up_is_not_lost(self):
        w = Env()
        w.dispatch("a")
        w.hd("cleanup", "--run", str(w.run_dir), "--call", "a")
        r = w.hd("collect", "--run", str(w.run_dir))
        self.assertNotIn("FAILURE=lost", r.stdout)

    def test_a_cleaned_up_call_does_not_wake_wait_while_others_work(self):
        w = Env()
        w.dispatch("a")
        w.dispatch("b")
        w.hd("cleanup", "--run", str(w.run_dir), "--call", "a")
        r = w.hd("collect", "--run", str(w.run_dir))
        self.assertNotIn("CALL=a ", r.stdout)  # dealt with: not news, not an exit
        self.assertNotIn("FAILURE=", r.stdout)
        self.assertIn("WORKING=b", r.stdout)


class Recover(unittest.TestCase):
    def lose(self, w, call):
        st = w.hc_state()
        st["terminals"].pop(w.meta(call)["name"])
        w.state.write_text(json.dumps(st))
        w.hd("collect", "--run", str(w.run_dir))
        self.assertEqual(w.meta(call)["failure"], "lost")

    def thread(self, w, call):
        home = w.root / "nocodex"
        home.mkdir(exist_ok=True)
        log = home / "rollout-x.jsonl"
        log.write_text("")
        subprocess.run(["sqlite3", str(home / "state_5.sqlite"),
                        "create table threads (id text, rollout_path text, created_at integer, first_user_message text);"
                        f"insert into threads values ('th-1', '{log}', 5, '读取任务文件 {w.run_dir}/agents/{call}/task-1.md');"],
                       check=True)
        return home

    def test_reopens_its_own_session_idle_and_holds_it(self):
        w = Env()
        w.dispatch("a")
        w.dispatch("b")
        home = self.thread(w, "a")
        self.lose(w, "a")
        r = w.hd("recover", "--run", str(w.run_dir))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        kv = w.kv(r)
        self.assertEqual((kv["RECOVERED"], kv["FRESH"], kv["FAILED"], kv["MAIN"]), ("a", "none", "none", "live"))
        run_call = [c for c in w.hc_state()["calls"] if c[0] == "run"][-1]
        self.assertIn("--outlive-parent", run_call)
        argv = run_call[run_call.index("--") + 1:]
        self.assertEqual(argv[:4], ["env", f"CODEX_HOME={home}", "codex", "resume"])
        self.assertEqual(argv[-1], "th-1")
        self.assertIn("workspace-write", argv)
        m = w.meta("a")
        self.assertNotIn("lost", m)
        self.assertEqual((m["open"], m["recovered"][-1]["how"]), (True, "resume"))
        ctl = json.loads((w.run_dir / "control.json").read_text())
        self.assertEqual((ctl["state"], ctl["held"]), ("paused", ["a"]))
        # resume tells it to carry on with its task
        w.patch(m["name"], status="idle", turn=0)
        r = w.hd("resume", "--run", str(w.run_dir))
        self.assertEqual(w.kv(r)["RESUMED"], "a")
        self.assertIn("task-1.md", w.hc_state()["terminals"][m["name"]]["sent"][-1])

    def test_without_its_session_a_new_one_reads_the_task(self):
        w = Env()
        w.dispatch("a")
        self.lose(w, "a")
        r = w.hd("recover", "--run", str(w.run_dir))
        self.assertEqual(w.kv(r)["FRESH"], "a")
        t = w.hc_state()["terminals"][w.meta("a")["name"]]
        self.assertIn("被意外中断", " ".join(t["sent"]))
        self.assertIn("task-1.md", " ".join(t["sent"]))

    def test_main_agent_gone_too_hands_the_run_off_paused(self):
        w = Env()
        base = w.env  # the dispatching Claude Code has a session, whatever runs the tests
        w.env = lambda **e: base(**{"CLAUDE_CODE_SESSION_ID": "s-main", **e})
        w.dispatch("a")
        self.lose(w, "a")
        st = w.hc_state()
        st["terminals"].pop("parent")
        w.state.write_text(json.dumps(st))
        r = w.hd("recover", "--run", str(w.run_dir), HC_TERMINAL_ID="")
        kv = w.kv(r)
        self.assertEqual(kv["MAIN"], "gone")
        self.assertIn(f"claude --settings {shlex.quote(str(w.main_settings))} --resume s-main", kv["RESUME_MAIN"])
        self.assertIn("----- prompt for the next main agent -----", r.stdout)
        md = (Path(kv["HANDOFF"]) / "handoff.md").read_text()
        self.assertIn("recover", md)
        self.assertIn(" resume --run ", md)
        ctl = json.loads((w.run_dir / "control.json").read_text())
        self.assertEqual((ctl["state"], ctl["prev"]["state"], ctl["prev"]["held"]), ("handoff", "paused", ["a"]))
        w.set_terminals({"next": {"address": "t2", "status": "working", "argv": ["claude"], "labels": {}}})
        r = w.hd("adopt", "--run", str(w.run_dir), "--from", kv["HANDOFF"], HC_TERMINAL_ID="t2")
        self.assertEqual(w.kv(r)["RUN_CONTROL"], "paused")

    def test_nothing_lost_nothing_done(self):
        w = Env()
        w.dispatch("a")
        r = w.hd("recover", "--run", str(w.run_dir))
        self.assertEqual((w.kv(r)["RECOVERED"], w.kv(r)["FRESH"]), ("none", "none"))


class Takeover(unittest.TestCase):
    """A new main agent (any program) carries a run on with one command; runs lists the ones to carry on."""

    def gone(self, w, name):
        st = w.hc_state()
        st["terminals"].pop(name)
        w.state.write_text(json.dumps(st))

    def newcomer(self, w, app="codex", argv=("codex",)):
        w.set_terminals({"next": {"address": "t2", "status": "working", "app": app, "argv": list(argv), "labels": {}}})

    def ctl(self, w):
        return json.loads((w.run_dir / "control.json").read_text())

    def test_main_agent_and_a_helper_gone_recovers_and_adopts_in_one_step(self):
        w = Env()
        p = w.root / "p.md"
        p.write_text("x")
        r = w.hd("run", "--run", str(w.run_dir), "--call", "a", "--mode", "write", "--role", "implementer", "--dir",
                 str(w.repo), "--prompt", str(p), "--schema", str(w.schema), CLAUDE_CODE_SESSION_ID="sess-1")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.gone(w, w.meta()["name"])
        self.gone(w, "parent")
        self.newcomer(w)
        r = w.hd("takeover", "--run", str(w.run_dir), HC_TERMINAL_ID="t2")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        kv = w.kv(r)
        self.assertEqual((kv["TAKEOVER"], kv["VIA"], kv["FRESH"], kv["RUN_CONTROL"], kv["AGENT"]),
                         ("adopted", "recover", "a", "paused", "codex"))
        self.assertIn(f"claude --settings {shlex.quote(str(w.main_settings))} --resume sess-1", kv["RESUME_MAIN"])
        self.assertIn("handoff.md", kv["READ"])
        ctl = self.ctl(w)
        self.assertEqual((ctl["state"], ctl["owner"], ctl["held"]), ("paused", "t2", ["a"]))
        self.assertEqual((w.meta()["parent"], w.meta()["dispatcher_agent"]), ("t2", "codex"))
        # the replaced main agent's session stays on record (the panel reads its background tasks)
        self.assertEqual([(m["terminal"], m["session"]) for m in w.meta()["mains"]], [("t1", "sess-1")])
        r = w.hd("takeover", "--run", str(w.run_dir), HC_TERMINAL_ID="t2")
        self.assertEqual(w.kv(r)["TAKEOVER"], "self")

    def test_refused_while_the_old_main_agent_runs_unless_forced(self):
        w = Env()
        w.dispatch()
        self.newcomer(w, app="claude-code", argv=("claude",))
        r = w.hd("takeover", "--run", str(w.run_dir), HC_TERMINAL_ID="t2")
        self.assertEqual(r.returncode, 3)
        kv = w.kv(r)
        self.assertEqual((kv["TAKEOVER"], kv["MAIN"], kv["MAIN_TERMINAL"]), ("refused", "live", "t1"))
        self.assertIn("准备交接", r.stdout)
        self.assertFalse((w.run_dir / "control.json").exists())
        self.assertFalse(any(call[0] == "kill" for call in w.hc_state()["calls"]))
        r = w.hd("takeover", "--run", str(w.run_dir), "--force", HC_TERMINAL_ID="t2")
        kv = w.kv(r)
        self.assertEqual((kv["TAKEOVER"], kv["VIA"], kv["RUN_CONTROL"], kv["AGENT"]), ("adopted", "forced", "running", "claude"))
        self.assertNotIn("RESUME_MAIN", kv)
        self.assertIn("OLD_MAIN=t1\tstopped\t", r.stdout)
        self.assertEqual(w.hc_state()["terminals"]["parent"]["state"], "finished")
        self.assertEqual(w.hc_state()["terminals"][w.meta()["name"]]["state"], "live")
        p = w.root / "p.md"
        p.write_text("more")
        r = w.hd("send", "--run", str(w.run_dir), "--call", "a", "--prompt", str(p))  # the old one, from t1
        self.assertEqual(w.kv(r).get("RUN_CONTROL"), "adopted")

    def test_a_terminal_back_at_its_shell_is_a_gone_main_agent(self):
        w = Env()
        w.dispatch()
        w.patch("parent", argv=["-zsh"], app=None)
        self.newcomer(w)
        r = w.hd("takeover", "--run", str(w.run_dir), HC_TERMINAL_ID="t2")
        kv = w.kv(r)
        self.assertEqual((kv["TAKEOVER"], kv["VIA"], kv["RECOVERED"], kv["RUN_CONTROL"]), ("adopted", "takeover", "none", "running"))
        self.assertIn("没来得及交接", (Path(kv["HANDOFF"]) / "handoff.md").read_text())
        self.assertNotIn("OLD_MAIN=", r.stdout)
        self.assertFalse(any(call[0] == "kill" for call in w.hc_state()["calls"]))

    def test_a_run_being_handed_off_is_adopted(self):
        w = Env()
        w.dispatch()
        w.hd("handoff", "--run", str(w.run_dir), "--no-notes")
        self.newcomer(w)
        r = w.hd("takeover", "--run", str(w.run_dir), HC_TERMINAL_ID="t2")
        kv = w.kv(r)
        self.assertEqual((kv["TAKEOVER"], kv["VIA"], kv["RUN_CONTROL"]), ("adopted", "handoff", "running"))
        self.assertEqual(self.ctl(w)["owner"], "t2")

    def test_a_codex_main_agent_is_reopened_by_its_thread(self):
        w = Env()
        w.patch("parent", argv=["/opt/bin/codex"], app="codex")
        p = w.root / "p.md"
        p.write_text("x")
        w.hd("run", "--run", str(w.run_dir), "--call", "a", "--mode", "write", "--role", "implementer", "--dir",
             str(w.repo), "--prompt", str(p), "--schema", str(w.schema), CODEX_THREAD_ID="th-9", CLAUDE_CODE_SESSION_ID="")
        self.assertEqual((w.meta()["dispatcher_agent"], w.meta()["session"]), ("codex", "th-9"))
        self.gone(w, "parent")
        self.newcomer(w, app="claude-code", argv=("claude",))
        kv = w.kv(w.hd("takeover", "--run", str(w.run_dir), HC_TERMINAL_ID="t2"))
        self.assertIn("codex resume --sandbox danger-full-access th-9", kv["RESUME_MAIN"])

    def test_a_terminal_a_helper_started_itself_is_closed(self):
        w = Env()
        m = w.dispatch()
        w.set_terminals({"stray": {"address": "n1", "parent": m["address"], "status": "working"}})
        Path(m["report"]).write_text('{"status": "done"}')
        w.patch(m["name"], status="done", turn=1)
        r = w.hd("collect", "--run", str(w.run_dir))
        self.assertIn("NESTED=n1", r.stdout)
        self.assertNotIn("stray", w.hc_state()["terminals"])

    def test_runs_lists_what_is_left_to_carry_on(self):
        w = Env()
        w.dispatch()
        (w.run_dir / "state.json").write_text(json.dumps({"tasks": {
            "a": {"status": "running"}, "b": {"status": "merged"}, "c": {"status": "parked", "note": "superseded by b"},
            "d": {"status": "parked", "parked_why": "user"}, "a-check-r1": {"status": "merged"}}}))
        done = w.repo / ".cc-dispatch" / "test-y"
        done.mkdir()
        (done / "state.json").write_text(json.dumps({"finished": 1}))
        hidden = w.repo / ".cc-dispatch" / "review-z"
        hidden.mkdir()
        (hidden / "state.json").write_text("{}")
        (hidden / "control.json").write_text(json.dumps({"state": "paused"}))
        (hidden / "archived").write_text("1")
        r = w.hd("runs", "--repo", str(w.repo))
        kv = w.kv(r)
        self.assertEqual(kv["RUNS"], "1")
        line = [l for l in r.stdout.splitlines() if l.startswith("RUN=")][0]
        self.assertIn("skill=cc-herdr-dispatch-dev", line)
        self.assertIn("main=live(claude)", line)
        self.assertIn("cards=1/2 merged", line)  # parked ones are not meant to be merged
        self.assertIn("open=1 cards open, 1 waiting on you", line)
        rows = json.loads(w.hd("runs", "--repo", str(w.repo), "--all", "--json").stdout)
        self.assertEqual(sorted(r["name"] for r in rows), ["dev-x", "review-z", "test-y"])
        self.gone(w, "parent")
        self.assertIn("main=gone(claude)", w.hd("runs", "--repo", str(w.repo)).stdout)


class Asks(unittest.TestCase):
    """What waits on the person: asks.json items and parked cards; answers from the panel."""

    def item(self, w, body):
        f = w.root / "ask.json"
        f.write_text(json.dumps(body))
        return w.hd("ask", "--run", str(w.run_dir), "--add", str(f))

    def test_add_list_answer_and_resolve(self):
        w = Env()
        w.dispatch()
        (w.run_dir / "state.json").write_text(json.dumps({"tasks": {
            "b": {"status": "parked", "parked_why": "user", "note": "3 轮没过"},
            "c": {"status": "parked", "note": "superseded by b"}}}))
        (w.run_dir / "asks.json").write_text(json.dumps({
            "card:b": {"kind": "decision", "title": "搁置的卡 b：继续还是不做", "card": "b",
                       "pending": ["b-redaction"], "context": "要不要扩大脱敏范围"},
            "pending:db": {"kind": "question", "title": "db", "context": "用哪个 PG 版本"}}))
        bad = self.item(w, {"x": {"kind": "decision", "title": "t", "options": [{"key": "A", "label": "a"}]}})
        self.assertNotEqual(bad.returncode, 0)
        self.assertIn("at least 2 options", bad.stdout)
        r = self.item(w, {"id": "api-shape", "kind": "decision", "title": "接口返回 409 还是 410",
                          "options": [{"key": "A", "label": "409"}, {"key": "B", "label": "410"}], "recommend": "B"})
        self.assertEqual(w.kv(r)["ASKED"], "api-shape")
        listed = w.hd("ask", "--run", str(w.run_dir), "--list").stdout
        self.assertEqual(w.kv(w.hd("ask", "--run", str(w.run_dir), "--list"))["OPEN"], "3")
        self.assertIn("ASK card:b\tdecision", listed)
        self.assertIn("ASK pending:db\tquestion", listed)
        self.assertNotIn("card:c", listed)                   # superseded: nothing to decide
        with open(w.run_dir / "answers.jsonl", "a") as f:
            f.write(json.dumps({"id": "api-shape", "at": int(time.time()), "choice": "B", "label": "410", "text": "前端已按 410 写"}) + "\n")
            f.write(json.dumps({"id": "gone-item", "at": int(time.time()), "text": "x"}) + "\n")
        r = w.hd("collect", "--run", str(w.run_dir))
        kv = w.kv(r)
        self.assertEqual(kv["ANSWERS"], "api-shape")
        self.assertIn("ANSWER api-shape: B. 410；前端已按 410 写", r.stdout)
        asks = json.loads((w.run_dir / "asks.json").read_text())
        asks["api-shape"]["asked"] += 5                      # asked again later: the answer is older
        (w.run_dir / "asks.json").write_text(json.dumps(asks))
        self.assertNotIn("ANSWERS", w.kv(w.hd("collect", "--run", str(w.run_dir))))
        kv = w.kv(w.hd("ask", "--run", str(w.run_dir), "--resolve", "api-shape", "--decision", "410（用户选定）"))
        self.assertEqual((kv["RESOLVED"], kv["FOUND"]), ("api-shape", "yes"))
        self.assertNotIn("ANSWERS", w.kv(w.hd("collect", "--run", str(w.run_dir))))
        w.hd("ask", "--run", str(w.run_dir), "--resolve", "card:b", "--decision", "不做了")
        st = json.loads((w.run_dir / "state.json").read_text())
        self.assertEqual(st["decisions"], {"api-shape": "410（用户选定）", "card:b": "不做了"})
        self.assertEqual(json.loads((w.run_dir / "asks.json").read_text()), {
            "pending:db": {"kind": "question", "title": "db", "context": "用哪个 PG 版本"}})

    def test_wait_returns_when_the_person_answers(self):
        w = Env()
        w.dispatch()
        self.item(w, {"id": "q", "kind": "question", "title": "哪个环境"})
        p = subprocess.Popen([sys.executable, str(HD), "wait", "--run", str(w.run_dir), "--timeout", "60"],
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=w.env())
        time.sleep(2)
        with open(w.run_dir / "answers.jsonl", "a") as f:
            f.write(json.dumps({"id": "q", "at": int(time.time()), "text": "staging"}) + "\n")
        out, err = p.communicate(timeout=30)
        self.assertIn("WAIT=answer", out, out + err)
        self.assertIn("ANSWERS=q", out)


class Digest(unittest.TestCase):
    def test_codex_and_claude_logs(self):
        lib = module("hd_handoff")
        d = Path(tempfile.mkdtemp())
        rows = [
            {"type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "<environment_context>x"}]}},
            {"type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "读取任务文件 /t.md"}]}},
            {"type": "response_item", "payload": {"type": "function_call", "name": "exec_command", "call_id": "c1", "arguments": json.dumps({"cmd": "npm test"})}},
            {"type": "response_item", "payload": {"type": "function_call_output", "call_id": "c1", "output": "Chunk ID: x\nProcess exited with code 1\nOutput:\nok 1\nnot ok 2 - boom\n"}},
            {"type": "response_item", "payload": {"type": "custom_tool_call", "name": "apply_patch", "call_id": "c2", "input": "*** Begin Patch\n*** Update File: /w/a.py\n@@\n"}},
            {"type": "response_item", "payload": {"type": "function_call", "name": "update_plan", "call_id": "c3", "arguments": json.dumps({"plan": [{"step": "fix", "status": "in_progress"}]})}},
            {"type": "response_item", "payload": {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "测试还差一个"}]}},
        ]
        f = d / "rollout.jsonl"
        f.write_text("".join(json.dumps(r) + "\n" for r in rows))
        g = lib.codex_digest([str(f)])
        self.assertEqual(g["commands"], [{"cmd": "npm test", "exit": 1, "tail": "ok 1 | not ok 2 - boom"}])
        self.assertEqual(g["files"], ["/w/a.py"])
        self.assertEqual(g["plan"][0]["step"], "fix")
        self.assertEqual(g["messages"], ["测试还差一个"])
        self.assertEqual(g["asked"], ["读取任务文件 /t.md"])
        md = "\n".join(lib.digest_md(g))
        self.assertIn("`[1]` `npm test` → ok 1 | not ok 2 - boom", md)
        t = d / "s.jsonl"
        t.write_text("".join(json.dumps(r) + "\n" for r in [
            {"type": "user", "message": {"content": "读取任务文件 /t.md"}},
            {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "u1", "name": "Bash", "input": {"command": "pytest -q"}},
                                                           {"type": "tool_use", "id": "u2", "name": "Edit", "input": {"file_path": "/w/b.py"}}]}},
            {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "u1", "content": "1 failed", "is_error": True}]}},
            {"type": "assistant", "message": {"content": [{"type": "text", "text": "还差一个"}]}},
        ]))
        c = lib.claude_digest(str(t))
        self.assertEqual(c["commands"], [{"cmd": "pytest -q", "exit": 1, "tail": "1 failed"}])
        self.assertEqual((c["files"], c["messages"], c["asked"]), (["/w/b.py"], ["还差一个"], ["读取任务文件 /t.md"]))


class Usage(unittest.TestCase):
    def test_codex_and_claude_sessions_add_up(self):
        hd = module()
        root = Path(tempfile.mkdtemp())
        roll = root / "rollout.jsonl"
        roll.write_text("".join(json.dumps(r) + "\n" for r in [
            {"timestamp": "2026-11-08T03:00:00Z", "type": "turn_context", "payload": {"model": "gpt"}},
            {"type": "response_item", "payload": {"type": "function_call", "name": "exec_command", "arguments": "{}"}},
            {"type": "event_msg", "payload": {"type": "token_count", "info": {"total_token_usage": {
                "input_tokens": 1000, "cached_input_tokens": 800, "cache_write_input_tokens": 0, "output_tokens": 10}}}}]))
        proj = root / "claude" / "projects" / "-w"
        proj.mkdir(parents=True)
        u = {"input_tokens": 1, "cache_read_input_tokens": 100, "cache_creation_input_tokens": 20, "output_tokens": 5}
        (proj / "s1.jsonl").write_text("".join(json.dumps(r) + "\n" for r in [
            {"type": "assistant", "timestamp": "2026-11-08T04:00:00Z", "message": {"id": "m1", "model": "opus", "usage": u,
                                                                               "content": [{"type": "text", "text": "x"}]}},
            {"type": "assistant", "timestamp": "2026-11-08T04:00:01Z", "message": {"id": "m1", "model": "opus", "usage": u,
                                                                               "content": [{"type": "tool_use", "name": "Bash", "input": {}}]}},
            {"type": "assistant", "message": {"id": "m2", "usage": u, "content": [
                {"type": "tool_use", "name": "Write", "input": {"file_path": "/w/n.py"}}]}}]))
        old = os.environ.get("CLAUDE_CONFIG_DIR")
        os.environ["CLAUDE_CONFIG_DIR"] = str(root / "claude")
        try:
            meta = {"agent": "claude", "agent_dir": str(root / "a"), "workdir": "/w", "rollouts": [str(roll)],
                    "claude_sessions": ["s1", "gone"]}
            got = hd.helper_usage(meta)
        finally:
            if old is None:
                os.environ.pop("CLAUDE_CONFIG_DIR")
            else:
                os.environ["CLAUDE_CONFIG_DIR"] = old
        self.assertEqual(got["tokens"], {"input": 1000 + 2 * 121, "cached": 800 + 200, "cache_write": 40, "output": 20})
        self.assertEqual((got["commands"], got["files"], got["sessions"], got["model"]), (2, 1, 2, "opus"))


def module(name="hd_dispatch"):
    import importlib.util
    spec = importlib.util.spec_from_file_location(name, HD.with_name(f"{name}.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


class Classify(unittest.TestCase):
    def test_a_full_conversation_is_not_an_empty_account(self):
        hd = module()
        self.assertEqual(hd.classify("■ Codex ran out of room in the model's context window. Start a new thread"), "context_limit")
        self.assertEqual(hd.classify("error: context_length_exceeded"), "context_limit")
        self.assertEqual(hd.classify("■ You've hit your usage limit. Try again at 3:00 PM."), "quota")
        self.assertEqual(hd.classify("stream disconnected before completion"), "capacity")
        self.assertNotIn("context_limit", hd.RETRYABLE)

    def test_a_model_it_may_not_use_and_an_exhausted_resource(self):
        hd = module()
        self.assertEqual(hd.classify("Error: model gemini-4-neon-high is not available for your account"), "model_unavailable")
        self.assertEqual(hd.classify("unknown model: gpt-9"), "model_unavailable")
        self.assertEqual(hd.classify("429 RESOURCE_EXHAUSTED"), "quota")
        self.assertIn("model_unavailable", hd.NO_ASK)


class Snapshot(unittest.TestCase):
    def test_snapshot_holds_untracked_files_and_leaves_index_and_tree_alone(self):
        d = Path(tempfile.mkdtemp())
        g = lambda *a: subprocess.run(["git", "-C", str(d), *a], capture_output=True, text=True, check=True).stdout
        g("init", "-q")
        (d / "a").write_text("1")
        g("add", "a")
        g("-c", "user.email=x@x", "-c", "user.name=x", "commit", "-qm", "i")
        (d / "a").write_text("2")
        (d / "new").write_text("n")
        before = g("status", "--porcelain")
        r = subprocess.run([sys.executable, str(HD), "snapshot", "--dir", str(d)], capture_output=True, text=True)
        snap = r.stdout.strip().removeprefix("SNAP=")
        self.assertEqual(g("show", f"{snap}:new"), "n")
        self.assertEqual(g("show", f"{snap}:a"), "2")
        self.assertEqual(g("status", "--porcelain"), before)
        self.assertEqual(list(d.joinpath(".git").glob("cc-snap-*")), [])

    def test_skills_freeze_with_the_snapshot_command(self):
        for f in (ROOT / "skills").glob("*/SKILL.md"):
            self.assertNotIn("stash create", f.read_text(), f"{f}: freeze with `python3 $HD snapshot --dir ...` "
                             "so untracked files are in the snapshot and nothing is copied by hand")


if __name__ == "__main__":
    unittest.main()
