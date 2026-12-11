import json
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from test_hd_dispatch import module

USAGE = Path(__file__).resolve().parent.parent / "scripts" / "hd_usage.py"


class Usage(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="hd-usage-")).resolve()
        self.home = self.root / "hd"
        self.repo = self.root / "repo"
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        module("hd_format").write_latest(self.repo)
        self.run_dir = self.repo / ".cc-dispatch" / "dev-x"
        (self.run_dir / "agents" / "a").mkdir(parents=True)
        (self.run_dir / "agents" / "a" / "meta.json").write_text(json.dumps({"call": "a", "parent": "t1", "session": "s1"}))

    def sh(self, *args, stdin="", **env):
        e = dict(os.environ, CC_HD_HOME=str(self.home), HC_TERMINAL_ID="t1", MAGPIE_PORT="1",
                 CC_HD_QUOTA_JSON=str(self.root / "quota.json"))
        e.update(env)
        return subprocess.run([sys.executable, str(USAGE), *args], input=stdin, capture_output=True, text=True, env=e)

    def magpie(self, five, seven=20, fable=None):
        wins = [{"name": "5 hours", "used": five, "resetsAt": "2099-01-01T00:00:00Z"},
                {"name": "7 days", "used": seven, "resetsAt": "2099-01-08T00:00:00Z"}]
        if fable is not None:
            wins.append({"name": "7 days · Fable", "used": fable})
        (self.root / "quota.json").write_text(json.dumps([
            {"provider": "codex", "kind": "subscription", "windows": [{"name": "7 days", "used": 3}]},
            {"provider": "claude", "kind": "subscription", "user": "a", "last": True, "windows": wins}]))
        for f in (self.home / "usage").glob("quota-*.json"):
            f.unlink()  # past the 60 s cache

    def hook(self, sid="s1", model=None, call=None, **env):
        d = {"session_id": sid, "cwd": str(self.repo), "hook_event_name": "PostToolUse", **(call or {})}
        if model:
            t = self.root / "transcript.jsonl"
            t.write_text(json.dumps({"type": "assistant", "message": {"model": model}}) + "\n")
            d["transcript_path"] = str(t)
        r = self.sh("hook", stdin=json.dumps(d), **env)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)["hookSpecificOutput"]["additionalContext"] if r.stdout.strip() else None

    def test_quota_is_magpies_last_served_account_and_cached(self):
        self.magpie(42.4, 31, fable=88)
        q = json.loads(self.sh("quota", "claude").stdout)
        self.assertEqual((q["source"], q["account"], [w["used"] for w in q["windows"]]), ("magpie", "a", [42.4, 31, 88]))
        self.assertEqual(json.loads(self.sh("quota", "codex").stdout)["windows"][0]["used"], 3)
        (self.root / "quota.json").unlink()  # magpie stops answering within the minute
        self.assertEqual(json.loads(self.sh("quota", "claude").stdout)["windows"][0]["used"], 42.4)
        for f in (self.home / "usage").glob("quota-*.json"):
            f.unlink()
        self.assertIsNone(json.loads(self.sh("quota", "claude").stdout))  # nothing known

    def test_agy_reads_the_antigravity_subscription_with_its_window_names_turned_round(self):
        (self.root / "quota.json").write_text(json.dumps([
            {"provider": "antigravity-bridge", "kind": "subscription", "windows": [
                {"name": "Gemini · 5 hours", "used": 12}, {"name": "Claude & GPT · 7 days", "used": 40}]}]))
        q = json.loads(self.sh("quota", "agy").stdout)
        self.assertEqual([(w["name"], w["used"]) for w in q["windows"]],
                         [("5 hours · Gemini", 12), ("7 days · Claude & GPT", 40)])

    def test_a_window_for_another_model_does_not_prompt(self):
        self.magpie(50, 20, fable=95)
        self.assertIsNone(self.hook(model="claude-opus-5-5"))
        self.assertIn("USAGE=claude:7d_Fable:95", self.hook(model="claude-fable-5-2"))

    def test_hook_asks_once_per_window_for_a_main_agent(self):
        self.magpie(50)
        self.assertIsNone(self.hook())
        self.magpie(91)
        note = self.hook()
        self.assertIn("CC_HANDOFF=usage USAGE=claude:5h:91", note)
        self.assertIn(str(self.run_dir), note)
        self.assertIn("AskUserQuestion", note)
        self.assertIn("问之前不要开始交接", note)
        self.assertIn("handoff --all --notes <总说明文件> --why usage", note)
        self.assertIsNone(self.hook())  # once
        self.magpie(95, 93)
        self.assertIn("USAGE=claude:7d:93", self.hook())  # another window
        self.assertIsNone(self.hook())

    def test_hook_stays_quiet_when_not_the_main_agent(self):
        self.magpie(95)
        self.assertIsNone(self.hook(sid="other", HC_TERMINAL_ID="t9"))  # dispatches nothing here
        self.assertIsNone(self.hook(HC_TERMINAL_ID=""))  # not in herdr
        (self.run_dir / "control.json").write_text(json.dumps({"state": "handoff"}))
        self.assertIsNone(self.hook())  # already handing off
        (self.run_dir / "control.json").write_text(json.dumps({"state": "running", "owner": "t5"}))
        self.assertIsNone(self.hook())  # adopted by another main agent
        (self.run_dir / "control.json").unlink()
        (self.run_dir / "state.json").write_text(json.dumps({"finished": 1}))
        self.assertIsNone(self.hook())  # finished, with no control.json left
        (self.run_dir / "state.json").unlink()
        (self.run_dir / "control.json").write_text(json.dumps({"state": "running"}))
        (self.root / "quota.json").unlink()
        self.assertIsNone(self.hook())  # nothing known

    def test_hook_skips_unsupported_repository_formats_without_output(self):
        self.magpie(95)
        version = self.repo / ".cc-dispatch" / "format.json"
        for content in (None, "broken", '{"format":999999}'):
            with self.subTest(content=content):
                if content is None:
                    version.unlink(missing_ok=True)
                else:
                    version.write_text(content)
                before = {str(path): path.read_bytes() for path in self.repo.rglob("*") if path.is_file()}
                result = self.sh("hook", stdin=json.dumps({"session_id": "s1", "cwd": str(self.repo),
                                      "hook_event_name": "PostToolUse", **self.ask_call([], {})}))
                self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))
                self.assertEqual(before, {str(path): path.read_bytes() for path in self.repo.rglob("*") if path.is_file()})
        module("hd_format").write_latest(self.repo)
        (self.repo / ".cc-dispatch.old").mkdir()
        self.assertIsNone(self.hook())

    def ask_call(self, questions, answers):
        return {"tool_name": "AskUserQuestion", "tool_input": {"questions": questions},
                "tool_response": {"questions": questions, "answers": answers}}

    def answers(self):
        f = self.run_dir / "answers.jsonl"
        return [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []

    def test_an_answer_given_in_the_conversation_reaches_the_panels_open_item(self):
        (self.run_dir / "asks.json").write_text(json.dumps({
            "api": {"kind": "decision", "title": "分页接口返回游标还是页码", "asked": 100,
                    "options": [{"key": "cursor", "label": "游标分页"}, {"key": "page", "label": "页码分页"}]},
            "env": {"kind": "question", "title": "测试库用哪个账号", "asked": 100, "options": []},
            "old": {"kind": "decision", "title": "别的事", "asked": 100,
                    "options": [{"key": "a", "label": "甲"}, {"key": "b", "label": "乙"}]}}))
        q1 = {"question": "分页用哪种？", "header": "分页", "multiSelect": False,
              "options": [{"label": "游标分页（推荐）", "description": ""}, {"label": "页码分页", "description": ""}]}
        q2 = {"question": "测试库用哪个账号？", "header": "账号", "multiSelect": False,
              "options": [{"label": "staging", "description": ""}, {"label": "prod", "description": ""}]}
        q3 = {"question": "无关的问题", "header": "x", "multiSelect": False,
              "options": [{"label": "是", "description": ""}, {"label": "否", "description": ""}]}
        note = self.hook(call=self.ask_call([q1, q2, q3], {q1["question"]: "游标分页（推荐）",
                                                          q2["question"]: "用 qa 账号", q3["question"]: "是"}))
        got = {a["id"]: a for a in self.answers()}
        self.assertEqual(set(got), {"api", "env"})
        self.assertEqual((got["api"]["choice"], got["api"]["label"], got["api"]["text"], got["api"]["by"]),
                         ("cursor", "游标分页", "", "conversation"))
        self.assertEqual((got["env"]["choice"], got["env"]["text"]), (None, "用 qa 账号"))
        self.assertIn("--resolve api", note)
        self.assertIn("--resolve env", note)
        self.hook(call=self.ask_call([q1], {q1["question"]: "页码分页"}))
        self.assertEqual(len(self.answers()), 2)  # already answered since asked: not again

    def test_answer_sync_reaches_a_run_whose_main_agent_works_alone(self):
        alone = self.repo / ".cc-dispatch" / "research-y"
        alone.mkdir(parents=True)
        (alone / "control.json").write_text(json.dumps({"state": "running", "owner": "t1"}))
        (alone / "asks.json").write_text(json.dumps({"go": {"kind": "decision", "title": "继续吗", "asked": 1,
            "options": [{"key": "yes", "label": "继续"}, {"key": "no", "label": "停"}]}}))
        q = {"question": "要继续吗", "options": [{"label": "继续"}, {"label": "停"}]}
        self.hook(call=self.ask_call([q], {q["question"]: "停"}))
        self.assertEqual(json.loads((alone / "answers.jsonl").read_text())["choice"], "no")

    def test_settings_refresh_old_hook_paths_and_preserve_other_hooks(self):
        for old_path in ("/old/shared/scripts/hd_usage.py", "/old checkout/shared/scripts/hd_usage.py"):
            with self.subTest(old_path=old_path):
                settings = self.root / "settings.json"
                current = {"type": "command", "command": f"python3 {shlex.quote(str(USAGE))} hook", "timeout": 7}
                unrelated = {"type": "command", "command": "echo unrelated", "timeout": 3}
                original = {"model": "x", "hooks": {
                    "PreToolUse": [{"matcher": "Read", "hooks": [unrelated]}],
                    "PostToolUse": [
                        {"matcher": "Bash", "hooks": [
                            {"type": "command", "command": f"python3 -B {shlex.quote(old_path)} hook", "timeout": 17},
                            unrelated]},
                        {"matcher": "Read", "hooks": [unrelated]},
                        {"matcher": "*", "hooks": [current,
                            {"type": "command", "command": f"python3 {shlex.quote(old_path)} hook", "timeout": 9}]}]}}
                settings.write_text(json.dumps(original))
                before = settings.read_bytes()
                result = self.sh("settings", "--file", str(settings))
                self.assertEqual(result.returncode, 0, result.stderr)
                backup = next(line.removeprefix("BACKUP=") for line in result.stdout.splitlines()
                              if line.startswith("BACKUP="))
                self.assertEqual(Path(backup).read_bytes(), before)
                expected = json.loads(json.dumps(original))
                expected["hooks"]["PostToolUse"][0]["hooks"][0]["command"] = shlex.join(
                    ["python3", "-B", str(USAGE), "hook"])
                expected["hooks"]["PostToolUse"][2]["hooks"][1]["command"] = shlex.join(
                    ["python3", str(USAGE), "hook"])
                self.assertEqual(json.loads(settings.read_text()), expected)
                refreshed = settings.read_bytes()
                result = self.sh("settings", "--file", str(settings))
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("SETTINGS=unchanged", result.stdout)
                self.assertEqual(settings.read_bytes(), refreshed)

    def test_settings_add_the_hook_and_take_out_the_old_status_line(self):
        f = self.root / "settings.json"
        me = "python3 /x/hd_usage.py"
        f.write_text(json.dumps({"model": "x", "statusLine": {"type": "command", "padding": 1, "refreshInterval": 30,
                                 "command": f"{me} statusline --refresh-added --inner 'echo hi'"}}))
        r = self.sh("settings", "--file", str(f))
        self.assertIn("BACKUP=", r.stdout)
        s = json.loads(f.read_text())
        self.assertEqual(s["statusLine"], {"type": "command", "padding": 1, "command": "echo hi"})
        self.assertEqual(len(s["hooks"]["PostToolUse"]), 1)
        self.assertIn("SETTINGS=unchanged", self.sh("settings", "--file", str(f)).stdout)
        self.sh("settings", "--file", str(f), "--remove")
        self.assertEqual(json.loads(f.read_text()), {"model": "x", "statusLine": {"type": "command", "padding": 1, "command": "echo hi"}})
        g = self.root / "old.json"
        g.write_text(json.dumps({"statusLine": {"type": "command", "command": f"{me} statusline", "refreshInterval": 30}}))
        self.sh("settings", "--file", str(g))
        self.assertEqual(set(json.loads(g.read_text())), {"hooks"})
        self.sh("settings", "--file", str(g), "--remove")
        self.assertEqual(json.loads(g.read_text()), {})


if __name__ == "__main__":
    unittest.main()
