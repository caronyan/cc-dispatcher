"""Model discovery against fake magpie and agy executables, with all configuration in a temp HOME."""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from dispatch_fixture import TABLE_FIXTURE

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "shared" / "scripts"
with patch.object(sys, "path", [str(SCRIPTS), *sys.path]):
    import hd_models


LISTING = """Installed agents:
  Antigravity CLI  gemini-fixture-high · effort high /tmp/agy
  Claude Code  sonnet-fixture · effort medium /tmp/claude
  Codex  gpt-fixture · effort medium /tmp/codex
"""
MODELS = """Available models:
  Claude Code
  claude/sonnet-fixture  Claude Fixture  high/none/low/medium/persistent/max/xhigh/ultra
  claude/no-levels  No efforts
  ChatGPT
  codex/gpt-fixture  GPT Fixture  max/medium/low/high/xhigh/low/none
  codex/no-valid-levels  Empty efforts  none/ultra/persistent
  codex/no-levels  No efforts
  OpenAI
  openai/gpt-fixture  GPT API  high/low
  Only filtered
  other/unavailable  Not available  none/ultra/persistent

  is shown every provider's models
  N more models…
  7 more models...
  Note: model choices depend on the account
  Account · usage
  https://example.test/models
    codex/example  Example  medium
    This is an indented explanation
"""


class Models(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="hd-models-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        for name in ("home", "codex", "claude"):
            (self.root / name).mkdir()
        self.table = self.root / "dispatch.json"
        self.table.write_bytes(TABLE_FIXTURE.read_bytes())
        env = {"HOME": str(self.root / "home"), "CODEX_HOME": str(self.root / "codex"),
               "CLAUDE_CONFIG_DIR": str(self.root / "claude"), "PATH": str(self.bin),
               "CC_HD_HOME": str(self.root / "dispatch"), "CC_HD_TABLE": str(self.table),
               "FAKE_MODELS": str(self.root), "PYTHONDONTWRITEBYTECODE": "1"}
        environment = patch.dict(os.environ, env)
        environment.start()
        self.addCleanup(environment.stop)
        executable = f"#!{sys.executable}\n" + textwrap.dedent('''\
            import json
            import os
            import sys
            from pathlib import Path

            root = Path(os.environ["FAKE_MODELS"])
            name = Path(sys.argv[0]).name
            with (root / (name + ".calls")).open("a") as stream:
                stream.write(json.dumps(sys.argv[1:]) + "\\n")
            if sys.stdin.read():
                sys.exit(97)
            responses = json.loads((root / (name + ".json")).read_text())
            response = responses.get(" ".join(sys.argv[1:]), {"code": 98})
            print(response.get("stdout", ""))
            sys.exit(response.get("code", 0))
            ''')
        for name in ("magpie", "agy"):
            command = self.bin / name
            command.write_text(executable)
            command.chmod(0o755)
        self.response("ls", LISTING)
        for agent in ("codex", "claude", "agy"):
            self.response(f"models {agent}", MODELS)
        self.response("status --json", json.dumps({"url": "http://127.0.0.1:3425"}))
        self.response("providers", "Claude Code\nChatGPT\nOpenAI")
        self.response("models", "gemini-fixture-high\tGemini Fixture (high)\n"
                      "gemini-fixture-low\tGemini Fixture (low)\n", name="agy")
        self.agy_models = Mock(return_value=["gemini-fixture-high", "gemini-fixture-low"])

    def tearDown(self):
        for args in self.calls():
            self.assertTrue(args in (["ls"], ["status", "--json"], ["providers"])
                            or len(args) == 2 and args[0] == "models"
                            and args[1] in ("codex", "claude", "agy"), args)

    def response(self, key, stdout="", code=0, name="magpie"):
        path = self.root / f"{name}.json"
        responses = json.loads(path.read_text()) if path.exists() else {}
        responses[key] = {"stdout": stdout, "code": code}
        path.write_text(json.dumps(responses))

    def calls(self, name="magpie"):
        path = self.root / f"{name}.calls"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def config(self, name, text, directory=None):
        path = (directory or self.root / name) / ("config.toml" if name == "codex" else "settings.json")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def test_installed_agents_keep_contract_order_and_only_own_providers(self):
        result = hd_models.choices(self.agy_models)
        self.assertTrue(result["magpie"])
        agents = result["agents"]
        self.assertEqual(list(agents), ["codex", "claude", "agy"])
        for agent, label in hd_models.AGENT_LABELS.items():
            self.assertEqual((agents[agent]["label"], agents[agent]["via"]), (label, "own"))
        self.assertEqual(agents["codex"]["groups"], [{"source": "ChatGPT", "models": [
            {"id": "gpt-fixture", "label": "GPT Fixture", "efforts": list(hd_models.EFFORTS)}]}])
        self.assertEqual(agents["claude"]["groups"], [{"source": "Claude Code", "models": [
            {"id": "sonnet-fixture", "label": "Claude Fixture", "efforts": list(hd_models.EFFORTS)}]}])
        self.agy_models.assert_called_once_with()
        self.assertEqual(self.calls(), [["ls"], ["models", "codex"], ["models", "claude"]])

    def test_two_installed_agents_do_not_query_agy(self):
        self.response("ls", "  Claude Code  sonnet-fixture\n  Codex  gpt-fixture\n"
                      "Other agents: Antigravity CLI\n    Antigravity CLI  example\n")
        result = hd_models.choices(self.agy_models)
        self.assertEqual(list(result["agents"]), ["codex", "claude"])
        self.agy_models.assert_not_called()

    def test_no_installed_dispatch_agents_is_still_a_working_magpie(self):
        self.response("ls", "  Other CLI  other-model\n")
        self.assertEqual(hd_models.choices(self.agy_models), {"magpie": True, "agents": {}})
        self.assertEqual(self.calls(), [["ls"]])
        self.agy_models.assert_not_called()

    def test_missing_magpie_has_only_the_false_flag(self):
        (self.bin / "magpie").unlink()
        self.assertEqual(hd_models.choices(self.agy_models), {"magpie": False})
        self.assertEqual(self.calls(), [])
        self.agy_models.assert_not_called()

    def test_failed_listing_has_only_the_false_flag(self):
        self.response("ls", LISTING, code=1)
        self.assertEqual(hd_models.choices(self.agy_models), {"magpie": False})
        self.assertEqual(self.calls(), [["ls"]])
        self.agy_models.assert_not_called()

    def test_gateway_agents_keep_every_source_and_provider_prefix(self):
        self.config("codex", 'model_provider = "magpie"\n[model_providers.magpie]\napi_key = "ignored"\n')
        self.config("claude", json.dumps({"env": {"ANTHROPIC_BASE_URL": "http://127.0.0.1:3425/",
                                                     "ANTHROPIC_AUTH_TOKEN": "ignored"}}))
        agents = hd_models.choices(self.agy_models)["agents"]
        for agent in ("codex", "claude"):
            self.assertEqual(agents[agent]["via"], "magpie")
            groups = agents[agent]["groups"]
            self.assertEqual([group["source"] for group in groups], ["Claude Code", "ChatGPT", "OpenAI"])
            self.assertEqual([model["id"] for group in groups for model in group["models"]],
                             ["claude/sonnet-fixture", "codex/gpt-fixture", "openai/gpt-fixture"])
            self.assertEqual(groups[-1]["models"][0]["efforts"], ["low", "high"])
        self.assertEqual(agents["agy"]["via"], "own")
        self.assertEqual(self.calls().count(["status", "--json"]), 1)

    def test_config_directory_overrides_take_priority_over_home(self):
        home = self.root / "home"
        self.config("codex", 'model_provider = "magpie"\n', home / ".codex")
        self.config("claude", '{"env":{"ANTHROPIC_BASE_URL":"http://127.0.0.1:3425"}}', home / ".claude")
        self.config("codex", 'model_provider = "other"\n')
        self.config("claude", '{"env":{"ANTHROPIC_BASE_URL":"http://other.test"}}')
        agents = hd_models.choices(self.agy_models)["agents"]
        self.assertEqual([agents[agent]["via"] for agent in ("codex", "claude")], ["own", "own"])
        del os.environ["CODEX_HOME"]
        del os.environ["CLAUDE_CONFIG_DIR"]
        agents = hd_models.choices(self.agy_models)["agents"]
        self.assertEqual([agents[agent]["via"] for agent in ("codex", "claude")], ["magpie", "magpie"])

    def test_only_the_top_level_codex_provider_selects_the_gateway(self):
        self.response("ls", "  Codex  gpt-fixture\n")
        for text, via in [("# model_provider = 'magpie'\n", "own"),
                          ("[model_providers.magpie]\nmodel_provider = 'magpie'\n", "own"),
                          ('model_provider = "other"\n[profiles.test]\nmodel_provider = "magpie"\n', "own"),
                          ("model_provider = invalid\n", "own"),
                          ("'model_provider' = 'magpie' # selected\n", "magpie")]:
            with self.subTest(text=text):
                self.config("codex", text)
                self.assertEqual(hd_models.choices(self.agy_models)["agents"]["codex"]["via"], via)

    def test_codex_follows_the_home_its_wrapper_exports_and_a_provider_on_the_gateway(self):
        del os.environ["CODEX_HOME"]
        wrapped = self.root / "home" / ".codex-api"
        (self.bin / "codex").write_text(f'#!/bin/sh\nexport CODEX_HOME="{wrapped}"\nexec real-codex "$@"\n')
        (self.bin / "codex").chmod(0o755)
        self.config("codex", 'model_provider = "magpie"\n', self.root / "home" / ".codex")
        self.response("models codex", "  Routing groups\n  group/api-first  API First  high/max\n"
                      "  ChatGPT\n  codex/gpt-fixture  GPT Fixture  medium\n")
        for base, via in [("http://127.0.0.1:3425/v1", "magpie"), ("http://127.0.0.1:3425/", "magpie"),
                          ("https://other.test/v1", "own")]:
            with self.subTest(base=base):
                self.config("codex", f'model_provider = "api"\nmodel = "group/api-first"\n'
                            f'[model_providers.api]\nbase_url = "{base}"\n', wrapped)
                codex = hd_models.choices(self.agy_models)["agents"]["codex"]
                self.assertEqual(codex["via"], via)
                if via == "magpie":
                    self.assertEqual(codex["groups"][0], {"source": "路由组", "models": [
                        {"id": "group/api-first", "label": "API First", "efforts": ["high", "max"]}]})
        self.config("codex", 'model_provider = "api"\n[model_providers.other]\nbase_url = "http://127.0.0.1:3425/v1"\n',
                    wrapped)
        self.assertEqual(hd_models.choices(self.agy_models)["agents"]["codex"]["via"], "own")

    def test_unreadable_or_malformed_settings_use_own_accounts(self):
        for text in ("not json", "[]", "null", '{"env":[]}', '{"env":{"ANTHROPIC_BASE_URL":42}}'):
            with self.subTest(text=text):
                self.config("claude", text)
                self.assertEqual(hd_models.choices(self.agy_models)["agents"]["claude"]["via"], "own")
        (self.root / "codex" / "config.toml").write_bytes(b"\xff")
        (self.root / "claude" / "settings.json").write_bytes(b"\xff")
        agents = hd_models.choices(self.agy_models)["agents"]
        self.assertEqual([agents[agent]["via"] for agent in ("codex", "claude")], ["own", "own"])

    def test_missing_or_malformed_gateway_status_uses_own_account(self):
        self.response("ls", "  Claude Code  sonnet-fixture\n")
        self.config("claude", '{"env":{"ANTHROPIC_BASE_URL":"http://127.0.0.1:3425///"}}')
        for stdout, code in [("not json", 0), ("[]", 0), ("{}", 0), ('{"url":null}', 0),
                             ('{"url":"http://other.test"}', 0), ('{"url":"http://127.0.0.1:3425"}', 1)]:
            with self.subTest(stdout=stdout, code=code):
                self.response("status --json", stdout, code)
                self.assertEqual(hd_models.choices(self.agy_models)["agents"]["claude"]["via"], "own")
        self.response("status --json", '{"url":"http://127.0.0.1:3425"}')
        self.assertEqual(hd_models.choices(self.agy_models)["agents"]["claude"]["via"], "magpie")

    def test_agy_groups_families_in_input_order_and_sorts_available_efforts(self):
        self.response("ls", "  Antigravity CLI  gemini-fixture\n")
        self.agy_models.return_value = ["gemini-fixture-max\tGemini Fixture (max)",
                                        "other-family-high\tOther Family (high)",
                                        "gemini-fixture-xhigh\tGemini Fixture (xhigh)",
                                        "gemini-fixture-low\tGemini Fixture (low)",
                                        "gemini-fixture-high\tGemini Fixture (high)",
                                        "gemini-fixture-medium\tGemini Fixture (medium)",
                                        "gemini-fixture-high", "no-effort", "gemini-fixture-ultra",
                                        "gemini-fixture-persistent", "gemini-fixture-none"]
        groups = hd_models.choices(self.agy_models)["agents"]["agy"]["groups"]
        self.assertEqual(groups, [{"source": "Antigravity CLI", "models": [
            {"id": "gemini-fixture", "label": "Gemini Fixture", "efforts": list(hd_models.EFFORTS)},
            {"id": "other-family", "label": "Other Family", "efforts": ["high"]}]}])
        self.assertEqual(self.calls(), [["ls"]])

    def test_agy_bare_ids_and_unavailable_or_empty_models(self):
        self.response("ls", "  Antigravity CLI  gemini-fixture\n")
        groups = hd_models.choices(self.agy_models)["agents"]["agy"]["groups"]
        self.assertEqual(groups[0]["models"], [
            {"id": "gemini-fixture", "label": "gemini-fixture", "efforts": ["low", "high"]}])
        for models in (None, [], ["no-effort", "other-none"]):
            with self.subTest(models=models):
                self.agy_models.return_value = models
                self.assertEqual(hd_models.choices(self.agy_models)["agents"]["agy"]["groups"], [])

    def test_model_and_group_order_is_preserved_and_color_codes_are_removed(self):
        self.response("ls", "  \x1b[32mCodex\x1b[0m  gpt-fixture\n")
        self.response("models codex", "  \x1b[1mSecond source\x1b[0m\n"
                      "  codex/z-first\tFirst label\tmax/low\n"
                      "  other/foreign  Ignored  medium\n"
                      "  codex/a-second  Second label  high/medium\n"
                      "  First source\n  codex/third  Third label  medium\n")
        groups = hd_models.choices(self.agy_models)["agents"]["codex"]["groups"]
        self.assertEqual([group["source"] for group in groups], ["Second source", "First source"])
        self.assertEqual([model["id"] for model in groups[0]["models"]], ["z-first", "a-second"])
        self.assertEqual(groups[0]["models"][0]["efforts"], ["low", "max"])

    def test_failed_models_keep_the_installed_agent_with_no_groups(self):
        self.response("ls", "  Codex  gpt-fixture\n")
        self.response("models codex", MODELS, code=1)
        self.assertEqual(hd_models.choices(self.agy_models), {"magpie": True, "agents": {
            "codex": {"label": "Codex", "via": "own", "groups": []}}})

    def test_read_only_guard_rejects_every_other_command_before_execution(self):
        for args in (["agy", "scope"], [], ["models"], ["models", "other"],
                     ["models", "codex", "extra"], ["ls", "extra"], ["status"], ["quota"]):
            with self.subTest(args=args), self.assertRaises(ValueError):
                hd_models.run_magpie(args)
        self.assertEqual(self.calls(), [])
        self.assertIsNotNone(hd_models.run_magpie(["providers"]))
        self.assertIsNotNone(hd_models.run_magpie(["models", "agy"]))
        self.assertEqual(self.calls(), [["providers"], ["models", "agy"]])

    def test_every_magpie_command_has_a_timeout_and_empty_stdin(self):
        result = subprocess.CompletedProcess([], 0, stdout="fixture")
        for args in (["ls"], ["status", "--json"], ["providers"],
                     ["models", "codex"], ["models", "claude"], ["models", "agy"]):
            with self.subTest(args=args), patch.object(hd_models.subprocess, "run", return_value=result) as run:
                self.assertEqual(hd_models.run_magpie(args), "fixture")
                run.assert_called_once_with(["magpie", *args], capture_output=True, text=True,
                                            timeout=20, stdin=subprocess.DEVNULL)

    def test_discovery_command_errors_do_not_break_table_reads(self):
        for error in (FileNotFoundError(), subprocess.TimeoutExpired("magpie", 20), UnicodeError()):
            with self.subTest(error=error), patch.object(hd_models.subprocess, "run", side_effect=error):
                self.assertEqual(hd_models.choices(self.agy_models), {"magpie": False})
        self.agy_models.assert_not_called()

    def test_table_read_adds_choices_and_save_never_runs_discovery(self):
        def table(*args):
            result = subprocess.run([sys.executable, "-I", "-B", str(SCRIPTS / "hd_dispatch.py"),
                                     "table", *args], capture_output=True, text=True, stdin=subprocess.DEVNULL)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            return result.stdout

        original = self.table.read_text()
        read = json.loads(table())
        self.assertEqual(set(read), {"path", "version", "table", "problems", "choices"})
        self.assertEqual(read["path"], str(self.table))
        self.assertEqual(read["version"], hashlib.sha256(original.encode()).hexdigest()[:16])
        self.assertEqual(read["table"], json.loads(original))
        self.assertEqual(read["problems"], [])
        self.assertEqual(self.table.read_text(), original)
        self.assertEqual(list(read["choices"]["agents"]), ["codex", "claude", "agy"])
        self.assertEqual(read["choices"]["agents"]["agy"]["groups"][0]["models"], [
            {"id": "gemini-fixture", "label": "Gemini Fixture", "efforts": ["low", "high"]}])
        magpie_calls = self.calls()
        self.assertEqual(self.calls("agy"), [["models"]])
        table("--save", json.dumps(read["table"]), "--base", read["version"])
        self.assertEqual(self.table.read_text(), original)
        self.assertEqual(self.calls(), magpie_calls)
        self.assertEqual(self.calls("agy"), [["models"]])


if __name__ == "__main__":
    unittest.main()
