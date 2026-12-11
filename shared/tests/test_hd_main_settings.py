"""Claude settings are generated from isolated skill directories for every launch."""
import json
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test_hd_dispatch import HD, module


class MainSettings(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="hd-main-settings-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.skills = self.root / "claude" / "skills"
        self.settings = self.root / "settings dir" / "main's.json"
        environment = mock.patch.dict(os.environ, {
            "CLAUDE_CONFIG_DIR": str(self.skills.parent),
            "CC_HD_MAIN_SETTINGS": str(self.settings),
        })
        environment.start()
        self.addCleanup(environment.stop)
        self.hd = module()
        self.config = self.hd.config_lib()

    def skill(self, relative):
        directory = self.skills / relative
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "SKILL.md").write_text("skill", encoding="utf-8")
        return directory

    def test_keys_include_top_level_and_nested_skills_and_skip_hidden_and_dispatch(self):
        for relative in ("z-last", "a-first", "synced/id/docx", ".hidden", "synced/.hidden/docx",
                         "cc-herdr-dispatch-dev", "cc-herdr-dispatch-test/nested", "parent/cc-herdr-dispatch-nested"):
            self.skill(relative)
        (self.skills / "empty").mkdir()
        (self.skills / "file").write_text("not a directory", encoding="utf-8")
        self.assertEqual(self.config.claude_skill_keys(), [
            "a-first", "parent__cc-herdr-dispatch-nested", "synced__id__docx", "z-last"])

    def test_symlinks_follow_alias_paths_skip_broken_links_and_stop_at_a_skill(self):
        external = self.root / "external"
        external.mkdir()
        (external / "SKILL.md").write_text("external", encoding="utf-8")
        self.skills.mkdir(parents=True)
        (self.skills / "linked").symlink_to(external, target_is_directory=True)
        (self.skills / "alias").symlink_to(external, target_is_directory=True)
        (self.skills / "broken").symlink_to(self.root / "missing", target_is_directory=True)
        self.skill("parent")
        self.skill("parent/inside")
        self.skill("synced/id/docx")
        (self.skills / "synced" / "id" / "loop").symlink_to(self.skills, target_is_directory=True)
        (self.skills / "linked-container").symlink_to(self.skills / "synced", target_is_directory=True)
        self.assertEqual(self.config.claude_skill_keys(), [
            "alias", "linked", "linked-container__id__docx", "parent", "synced__id__docx"])

    def test_unreadable_directories_do_not_hide_other_skills(self):
        denied = self.skill("denied")
        self.skill("readable")
        original = Path.iterdir

        def entries(directory):
            if directory == denied:
                raise PermissionError("denied")
            return original(directory)

        with mock.patch.object(Path, "iterdir", entries):
            self.assertEqual(self.config.claude_skill_keys(), ["readable"])

    def test_missing_skills_directory_writes_empty_overrides(self):
        self.assertEqual(self.config.claude_skill_keys(), [])
        target = self.config.claude_main_settings()
        self.assertEqual(target, self.settings)
        self.assertEqual(json.loads(target.read_text()), {"skillOverrides": {}})

    def test_explicit_skill_directory_and_default_home_paths(self):
        home = self.root / "home"
        default_skills = home / ".claude" / "skills"
        (default_skills / "default").mkdir(parents=True)
        (default_skills / "default" / "SKILL.md").write_text("default", encoding="utf-8")
        self.skill("override")
        self.assertEqual(self.config.claude_skill_keys(default_skills), ["default"])
        with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": "", "CC_HD_MAIN_SETTINGS": ""}), \
                mock.patch.object(Path, "home", return_value=home):
            self.assertEqual(self.config.claude_skill_keys(), ["default"])
            target = self.config.claude_main_settings()
        self.assertEqual(target, home / ".cc-dispatch" / "claude-main-settings.json")
        self.assertEqual(json.loads(target.read_text()), {"skillOverrides": {"default": "name-only"}})

    def test_atomic_replace_writes_complete_json_beside_destination(self):
        self.skill("docx")
        self.skill("cc-herdr-dispatch-dev")
        self.settings.parent.mkdir()
        self.settings.write_text("previous", encoding="utf-8")
        expected = {"skillOverrides": {"docx": "name-only"}}
        original = Path.replace

        def replace(temporary, destination):
            self.assertEqual(temporary.parent, destination.parent)
            self.assertNotEqual(temporary, destination)
            self.assertEqual(destination.read_text(), "previous")
            self.assertEqual(json.loads(temporary.read_text()), expected)
            return original(temporary, destination)

        with mock.patch.object(Path, "replace", autospec=True, side_effect=replace) as replaced:
            self.assertEqual(self.config.claude_main_settings(), self.settings)
        replaced.assert_called_once()
        self.assertEqual(json.loads(self.settings.read_text()), expected)
        self.assertEqual(list(self.settings.parent.iterdir()), [self.settings])

    def test_failed_replace_preserves_previous_file_and_cleans_up_temporary(self):
        self.settings.parent.mkdir()
        self.settings.write_text("previous", encoding="utf-8")
        with mock.patch.object(Path, "replace", side_effect=OSError("cannot replace")), \
                self.assertRaises(OSError):
            self.config.claude_main_settings()
        self.assertEqual(self.settings.read_text(), "previous")
        self.assertEqual(list(self.settings.parent.iterdir()), [self.settings])

    def test_explicit_destination_and_launch_rescan_added_and_removed_skills(self):
        self.skill("before")
        explicit = self.root / "explicit" / "settings.json"
        self.assertEqual(self.config.claude_main_settings(explicit), explicit)
        self.assertFalse(self.settings.exists())
        self.assertEqual(self.config.claude_argv(), ["claude", "--settings", str(self.settings)])
        self.assertEqual(json.loads(self.settings.read_text()), {"skillOverrides": {"before": "name-only"}})
        (self.skills / "before" / "SKILL.md").unlink()
        self.skill("after")
        self.config.claude_argv()
        self.assertEqual(json.loads(self.settings.read_text()), {"skillOverrides": {"after": "name-only"}})

    def test_main_settings_command_outputs_one_absolute_path_and_refreshes_it(self):
        for name in ("first", "second"):
            self.skill(name)
            result = subprocess.run([sys.executable, "-B", str(HD), "main-settings"],
                                    capture_output=True, text=True, env=os.environ.copy())
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(result.stdout, f"SETTINGS={self.settings}\n")
            self.assertEqual(result.stderr, "")
        self.assertEqual(json.loads(self.settings.read_text()), {
            "skillOverrides": {"first": "name-only", "second": "name-only"}})

    def test_main_resume_commands_quote_paths_and_refresh_claude_only(self):
        for session in (None, "session 'quoted"):
            with self.subTest(session=session):
                command = self.hd.resume_main({"agent": "claude", "cwd": "/repo dir", "session": session})
                words = shlex.split(command)
                expected = ["--resume", session] if session else ["--continue"]
                self.assertEqual(words, ["cd", "/repo dir", "&&", "claude", "--settings", str(self.settings), *expected])
        with mock.patch.object(self.config, "claude_main_settings", side_effect=AssertionError("Claude only")):
            for agent, words in (("codex", ["codex", "resume", "--sandbox", "danger-full-access"]),
                                 ("agy", ["agy", "--dangerously-skip-permissions"])):
                for session in (None, "recorded"):
                    with self.subTest(agent=agent, session=session):
                        suffix = ([session] if session else []) if agent == "codex" else \
                            (["--conversation", session] if session else ["--continue"])
                        result = self.hd.main_resume_command(self.hd.MAIN_AGENTS[agent], session)
                        self.assertEqual(shlex.split(result), [*words, *suffix])

    def test_claude_helper_launch_and_resume_refresh_settings_before_message_separator(self):
        self.skill("first")
        for mode in ("read", "write"):
            with self.subTest(mode=mode):
                meta = {"agent": "claude", "agent_session": "helper-session", "effort": "high",
                        "mode": mode, "dir": str(self.root)}
                argv = self.hd.claude_argv(meta, "helper-session", "message")
                self.assertEqual(argv[:3], ["claude", "--settings", str(self.settings)])
                self.assertEqual(argv[-2:], ["--", "message"])
                self.assertLess(argv.index("--settings"), argv.index("--"))
                self.skill("added")
                resumed, session = self.hd.resume_argv(meta)
                self.assertEqual(session, "helper-session")
                self.assertEqual(resumed[:3], ["claude", "--settings", str(self.settings)])
                self.assertEqual(resumed[resumed.index("--resume") + 1], session)
                self.assertNotIn("--session-id", resumed)
                self.assertEqual(json.loads(self.settings.read_text()), {
                    "skillOverrides": {"added": "name-only", "first": "name-only"}})


if __name__ == "__main__":
    unittest.main()
