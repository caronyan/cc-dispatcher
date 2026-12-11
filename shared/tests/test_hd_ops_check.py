"""Maintenance checks inspect isolated installations without changing their files."""
import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import hd_format
import hd_ops


class CheckCommands(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="hd-ops-check-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.home = self.root / "user"
        self.home.mkdir()
        self.global_dir = self.home / ".cc-dispatch"
        self.registry = self.global_dir / "repos"
        self.temp = self.root / "temporary"
        self.app = self.home / ".config" / "herdr-app"
        self.panel = self.app / "mods" / "cc-dispatch"
        self.source = self.root / "source with spaces"
        self.skill_names = ("cc-herdr-dispatch-dev", "cc-herdr-dispatch-topic")
        for name in self.skill_names:
            self.write(self.source / "skills" / name / "SKILL.md", "skill")
        self.write(self.source / "shared" / "scripts" / "hd_usage.py", "usage")
        self.mod_source = self.source / "herdr" / "cc-dispatch" / "mods" / "cc-dispatch"
        self.write(self.mod_source / "main.js", "panel")
        self.write(self.mod_source / "icons" / "icon.svg", "icon")
        self.bin = self.root / "bin"
        self.write(self.bin / "git", '#!/bin/sh\n[ "$GIT_OPTIONAL_LOCKS" = 0 ] || exit 99\nprintf "fixture-commit\\n"\n')
        self.write(self.bin / "hc", f"#!/bin/sh\necho called > {shlex.quote(str(self.root / 'hc-called'))}\nexit 99\n")
        for path in self.bin.iterdir():
            path.chmod(0o755)
        self.addCleanup(mock.patch.stopall)
        mock.patch.dict(os.environ, {"HOME": str(self.home), "PATH": str(self.bin),
                                   "CC_DISPATCH_REPOS": str(self.registry), "CC_HD_HOME": str(self.temp),
                                   "HERDR_APP_HOME": str(self.app), "CLAUDE_CODE_SESSION_ID": "fixture-session",
                                   "PYTHONDONTWRITEBYTECODE": "1"}, clear=True).start()
        mock.patch.object(hd_ops, "ROOT", self.source).start()
        mock.patch.object(hd_format, "GLOBAL", self.global_dir).start()
        mock.patch.object(hd_format, "LATEST", 3).start()

    def write(self, path, content):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(content) if isinstance(content, (dict, list)) else content)
        return path

    def invoke(self, *arguments):
        parser = argparse.ArgumentParser()
        handlers = hd_ops.register(parser.add_subparsers(dest="cmd", required=True))
        args = parser.parse_args(["check", *map(str, arguments)])
        with contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(handlers[args.cmd](args), 0)
        return output.getvalue()

    def collect(self, *arguments):
        return json.loads(self.invoke(*arguments, "--json"))

    def hook(self, commands=None):
        commands = commands if commands is not None else [f"python3 {shlex.quote(str(self.source / 'shared/scripts/hd_usage.py'))} hook"]
        self.write(self.home / ".claude" / "settings.json",
                   {"hooks": {"PostToolUse": [{"matcher": "*", "hooks": [
                       {"type": "command", "command": command, "timeout": 10} for command in commands]}]}})

    def install(self):
        homes = [self.home / ".claude" / "skills", self.home / ".codex" / "skills",
                 self.home / ".codex-api" / "skills", self.home / ".gemini" / "config" / "skills"]
        for home in homes:
            home.mkdir(parents=True, exist_ok=True)
            for skill in self.skill_names:
                (home / skill).symlink_to(self.source / "skills" / skill)
        self.hook()
        shutil.copytree(self.mod_source, self.panel)
        self.record()

    def record(self, **changes):
        record = {"source": str(self.source), "commit": "fixture-commit", "dirty": False,
                  "hash": hd_format.mod_hash(self.mod_source), **changes}
        self.write(self.panel / ".cc-dispatcher", record)

    def repository(self, name, state="CURRENT"):
        repo = self.root / "repos" / name
        repo.mkdir(parents=True)
        data = repo / ".cc-dispatch"
        if state in ("CURRENT", "OUTDATED", "NEWER"):
            version = {"CURRENT": 3, "OUTDATED": 2, "NEWER": 4}[state]
            self.write(data / "format.json", {"format": version})
        elif state == "BAD":
            self.write(data / "format.json", "broken")
        elif state == "INTERRUPTED":
            (repo / ".cc-dispatch.migrating").mkdir()
        elif state == "UNVERSIONED":
            self.write(data / "dev-old" / "state.json", {})
        elif state == "GONE":
            repo.rmdir()
        return repo

    def register(self, *repos):
        self.write(self.registry, "\n".join(map(str, repos)) + "\n")

    def snapshot(self):
        entries = {}
        for directory, folders, files in os.walk(self.root, followlinks=False):
            for name in folders + files:
                path = Path(directory) / name
                if path.is_symlink():
                    value = ("link", os.readlink(path))
                elif path.is_file():
                    value = ("file", path.read_bytes(), path.stat().st_mtime_ns, path.stat().st_mode)
                else:
                    value = ("directory",)
                entries[str(path.relative_to(self.root))] = value
        return entries

    def test_complete_installation_and_healthy_brief(self):
        self.install()
        repo = self.repository("healthy")
        fresh = self.repository("fresh", "NEW")
        self.register(repo, fresh)
        report = self.collect()
        self.assertEqual(set(report), {"install", "repos", "machine", "todo"})
        self.assertEqual(len(report["install"]["links"]), 8)
        self.assertEqual({link["status"] for link in report["install"]["links"]}, {"ok"})
        self.assertEqual(report["install"]["hook"],
                         {"status": "ok", "path": str(self.source / "shared/scripts/hd_usage.py")})
        self.assertEqual(report["install"]["panel"],
                         {"status": "ok", "commit": "fixture-commit", "hash": hd_format.mod_hash(self.mod_source)})
        self.assertEqual(report["todo"], [])
        self.assertEqual(self.invoke("--brief").splitlines(), ["cc-dispatcher 状态正常", hd_ops.BRIEF_FOOTER])
        self.assertFalse((fresh / ".cc-dispatch").exists())

    def test_missing_foreign_and_broken_skill_links_have_separate_todos(self):
        self.install()
        skills = self.home / ".claude" / "skills"
        (skills / self.skill_names[0]).unlink()
        target = self.home / ".codex" / "skills" / self.skill_names[0]
        target.unlink()
        target.symlink_to(self.root / "other-source")
        other = skills / self.skill_names[1]
        other.unlink()
        other.mkdir()
        looping = self.home / ".codex-api" / "skills" / self.skill_names[0]
        looping.unlink()
        looping.symlink_to(looping.name)
        report = self.collect()
        statuses = {(link["home"], link["skill"]): link["status"] for link in report["install"]["links"]}
        self.assertEqual(statuses[(str(skills), self.skill_names[0])], "missing")
        self.assertEqual(statuses[(str(skills), self.skill_names[1])], "foreign")
        self.assertEqual(statuses[(str(target.parent), target.name)], "foreign")
        self.assertEqual(statuses[(str(looping.parent), looping.name)], "foreign")
        brief = self.invoke("--brief").splitlines()
        self.assertEqual(brief[:-1], report["todo"])
        self.assertEqual(len([line for line in brief if "补齐 skill 链接" in line]), 1)
        self.assertEqual(len([line for line in brief if "修正指向其他位置" in line]), 3)

    def test_custom_skill_directories_follow_installer_environment(self):
        claude = self.root / "custom claude skills"
        codex = self.root / "custom-codex"
        codex.mkdir()
        agy = self.root / "custom agy skills"
        with mock.patch.dict(os.environ, {"CLAUDE_SKILLS_DIR": str(claude),
                                          "CODEX_SKILLS_HOMES": f"{codex} {self.root / 'absent'}",
                                          "AGY_SKILLS_DIR": str(agy)}):
            links = self.collect()["install"]["links"]
        self.assertEqual({link["home"] for link in links}, {str(claude), str(codex / "skills"), str(agy)})
        self.assertEqual({link["status"] for link in links}, {"missing"})

    def test_agy_on_path_is_detected_without_running_it(self):
        agy = self.write(self.bin / "agy", "#!/bin/sh\nexit 99\n")
        agy.chmod(0o755)
        links = self.collect()["install"]["links"]
        self.assertIn(str(self.home / ".gemini/config/skills"), {link["home"] for link in links})

    def test_hook_missing_stale_and_duplicate_old_paths(self):
        missing = self.collect()
        self.assertEqual(missing["install"]["hook"], {"status": "missing", "path": ""})
        self.assertEqual(len([todo for todo in missing["todo"] if "安装全局 hook" in todo]), 1)
        old = self.root / "old source" / "shared/scripts/hd_usage.py"
        self.hook([f"python3 -I {shlex.quote(str(old))} hook"])
        stale = self.collect()
        self.assertEqual(stale["install"]["hook"], {"status": "stale", "path": str(old)})
        self.assertEqual(len([todo for todo in stale["todo"] if "更新全局 hook" in todo]), 1)
        current = self.source / "shared/scripts/hd_usage.py"
        self.hook([f"python3 {shlex.quote(str(current))} hook", f"python3 {shlex.quote(str(old))} hook"])
        self.assertEqual(self.collect()["install"]["hook"]["status"], "stale")
        self.hook([f"python3 {shlex.quote(str(current))} quota", "echo hd_usage.py"])
        self.assertEqual(self.collect()["install"]["hook"]["status"], "missing")

    def test_malformed_settings_and_hook_groups_are_reported_without_failure(self):
        for settings in ("broken", [], {"hooks": []}, {"hooks": {"PostToolUse": [None, {"hooks": [None]}]}}):
            with self.subTest(settings=settings):
                self.write(self.home / ".claude/settings.json", settings)
                self.assertEqual(self.collect()["install"]["hook"]["status"], "missing")
        self.hook(["python3 'old/hd_usage.py hook"])
        self.assertEqual(self.collect()["install"]["hook"]["status"], "stale")

    def test_panel_missing_unrecorded_legacy_and_bad_records_are_distinct(self):
        self.assertEqual(self.collect()["install"]["panel"]["status"], "missing")
        shutil.copytree(self.mod_source, self.panel)
        for record in (None, str(self.source), "broken", {}, {"hash": "partial", "commit": "saved"}):
            with self.subTest(record=record):
                if record is not None:
                    self.write(self.panel / ".cc-dispatcher", record)
                report = self.collect()
                self.assertEqual(report["install"]["panel"]["status"], "unknown")
                self.assertEqual(len([todo for todo in report["todo"] if "重新安装面板副本" in todo]), 1)

    def test_panel_compares_commit_source_record_hash_and_copy_contents(self):
        self.install()
        for change in ({"hash": "old"}, {"commit": "old-commit"}, {"source": str(self.root / "old-source")}):
            with self.subTest(change=change):
                self.record(**change)
                report = self.collect()
                self.assertEqual(report["install"]["panel"]["status"], "stale")
                self.assertEqual(len([todo for todo in report["todo"] if "更新过时的面板副本" in todo]), 1)
        self.record(dirty=True)
        self.assertEqual(self.collect()["install"]["panel"]["status"], "ok")
        self.write(self.panel / "main.js", "modified installed copy")
        self.assertEqual(self.collect()["install"]["panel"]["status"], "stale")
        self.write(self.panel / "main.js", "panel")
        self.write(self.mod_source / "main.js", "new source")
        self.assertEqual(self.collect()["install"]["panel"]["status"], "stale")

    def test_missing_git_keeps_panel_unknown_and_exit_successful(self):
        self.install()
        (self.bin / "git").unlink()
        self.assertEqual(self.collect()["install"]["panel"]["status"], "unknown")

    def test_all_repo_states_versions_and_brief_actions(self):
        self.install()
        states = ("CURRENT", "NEW", "OUTDATED", "BAD", "NEWER", "INTERRUPTED", "GONE", "UNVERSIONED")
        repos = [self.repository(state.lower(), state) for state in states]
        self.register(*repos, repos[0])
        report = self.collect()
        self.assertEqual([repo["repo"] for repo in report["repos"]], list(map(str, repos)))
        expected = [("CURRENT", 3), ("NEW", None), ("OUTDATED", 2), ("BAD", None),
                    ("NEWER", 4), ("INTERRUPTED", None), ("GONE", None), ("OUTDATED", 0)]
        self.assertEqual([(repo["state"], repo["format"]) for repo in report["repos"]], expected)
        for repo in report["repos"]:
            self.assertEqual(repo["latest"], 3)
            self.assertEqual(set(repo), {"repo", "state", "format", "latest", "runs", "worktrees", "bytes"})
        brief = self.invoke("--brief").splitlines()
        for phrase in ("迁移落后", "检查损坏", "读取较新", "中断的迁移", "不存在的仓库登记"):
            self.assertTrue(any(phrase in line for line in brief), phrase)
        self.assertEqual(brief[:-1], report["todo"])
        self.assertEqual(brief[-1], hd_ops.BRIEF_FOOTER)

    def test_runs_count_once_per_run_and_use_tidied_metadata_without_terminals(self):
        repo = self.repository("counts")
        data = repo / ".cc-dispatch"
        self.register(repo)
        self.write(data / "dev-open" / "state.json", {"finished": 1})
        self.write(data / "dev-open" / "agents/a/meta.json", {"open": False, "tidied": {"at": 1}})
        self.write(data / "dev-open" / "agents/b/meta.json", {"open": False})
        self.write(data / "dev-open" / "agents/c/meta.json", {})
        self.write(data / "dev-tidied" / "state.json", {})
        self.write(data / "dev-tidied" / "agents/a/meta.json", {"tidied": {"at": 1}})
        self.write(data / "dev-failed" / "agents/a/meta.json", {"tidied": {"at": 1}, "tidy_failed": ["worktree"]})
        self.write(data / "dev-meta-only" / "agents/a/meta.json", {})
        self.write(data / "dev-state-only" / "state.json", {})
        self.write(data / "dev-corrupt" / "agents/a/meta.json", "broken")
        self.write(data / "topics/t/state.json", {})
        (data / "empty").mkdir()
        trees = repo.parent / ".cc-dispatch-wt" / repo.name
        self.write(trees / "run-one" / "T1" / "file", "tree-one")
        self.write(trees / "run-two" / "file", "tree-two")
        self.write(trees / "note.txt", "note")
        outside = self.write(self.root / "outside" / "large", "x" * 1000).parent
        (trees / "linked").symlink_to(outside)
        (data / "linked").symlink_to(outside)
        before = self.snapshot()
        report = self.collect()
        self.assertEqual(report["repos"][0]["runs"], 5)
        self.assertEqual(report["repos"][0]["worktrees"], 2)
        for key, root in (("data", data), ("worktrees", trees)):
            expected = sum(path.lstat().st_size for path in root.rglob("*") if path.is_file() or path.is_symlink())
            self.assertEqual(report["repos"][0]["bytes"][key], expected)
        self.assertEqual(before, self.snapshot())
        self.assertFalse((self.root / "hc-called").exists())

    def test_all_backup_kinds_mtimes_bytes_and_temp_directories(self):
        self.install()
        paths = [(self.global_dir / "backup-20261201" / "state.json", "legacy"),
                 (self.home / ".cc-dispatch-backup" / "snapshot" / "state.json", "legacy-dir"),
                 (self.global_dir / "backups" / "migrate-20261201" / "repo" / "state.json", "migrate"),
                 (self.home / ".claude" / "settings.json.bak-cc-dispatch-20261201", "settings")]
        backups = {}
        for index, (path, kind) in enumerate(paths):
            self.write(path, "x" * (index + 1))
            backup = (self.global_dir / "backups" / "migrate-20261201" if kind == "migrate" else
                      path if kind == "settings" else path.parent)
            os.utime(backup, (1700000000 + index, 1700000000 + index))
            backups[str(backup)] = {"kind": kind, "mtime": 1700000000 + index, "bytes": index + 1}
        self.write(self.global_dir / "backups" / "unrelated", "ignored")
        self.write(self.temp / "tag-a" / "call" / "report.json", {})
        (self.temp / "tag-b").mkdir()
        self.write(self.temp / "cache.json", {})
        (self.temp / "linked").symlink_to(self.home)
        report = self.collect()
        self.assertEqual({entry["path"]: {key: entry[key] for key in ("kind", "mtime", "bytes")}
                          for entry in report["machine"]["backups"]}, backups)
        self.assertEqual(report["machine"]["temp"], {"path": str(self.temp), "dirs": 2})
        brief = self.invoke("--brief").splitlines()
        self.assertEqual(len([line for line in brief if "确认是否清理" in line]), 4)
        self.assertFalse(any("检查临时目录" in line for line in brief))

    def test_temporary_directories_do_not_create_todos(self):
        self.install()
        self.write(self.temp / "tag-a" / "call" / "report.json", {})
        (self.temp / "tag-b").mkdir()
        report = self.collect()
        self.assertEqual(report["machine"]["temp"], {"path": str(self.temp), "dirs": 2})
        self.assertEqual(report["todo"], [])
        self.assertEqual(self.invoke("--brief").splitlines(), ["cc-dispatcher 状态正常", hd_ops.BRIEF_FOOTER])

    def test_brief_sizes_use_readable_units_and_json_preserves_raw_bytes(self):
        self.install()
        repo = self.repository("large")
        self.register(repo)
        self.write(repo.parent / ".cc-dispatch-wt" / repo.name / "run" / "file", "worktree")
        self.write(self.global_dir / "backup-old" / "file", "backup")
        du = self.write(self.bin / "du", '#!/bin/sh\n[ "$1" = -sk ] || exit 99\nprintf "26992865\\t%s\\n" "$2"\n')
        du.chmod(0o755)
        before = self.snapshot()
        report = self.collect()
        self.assertEqual(report["repos"][0]["bytes"], {"data": 26992865 * 1024, "worktrees": 26992865 * 1024})
        self.assertEqual(report["machine"]["backups"][0]["bytes"], 26992865 * 1024)
        brief = self.invoke("--brief").splitlines()
        sizes = [line for line in brief if "worktree" in line or "确认是否清理" in line]
        self.assertEqual(len(sizes), 2)
        self.assertTrue(all("25.7 GB" in line for line in sizes))
        self.assertFalse(any("字节" in line for line in brief))
        self.assertEqual(before, self.snapshot())

    def test_size_units_keep_one_decimal(self):
        for number, expected in ((0, "0.0 B"), (500, "500.0 B"), (1024, "1.0 KB"),
                                 (494 * 1024, "494.0 KB"), (1024 ** 2, "1.0 MB"),
                                 (27640693343, "25.7 GB"), (1024 ** 4, "1.0 TB")):
            with self.subTest(number=number):
                self.assertEqual(hd_ops._human_bytes(number), expected)

    def test_du_success_avoids_python_directory_walk(self):
        directory = self.write(self.root / "large directory" / "file", "contents").parent
        du = self.write(self.bin / "du", '#!/bin/sh\n[ "$1" = -sk ] || exit 99\nprintf "1234\\t%s\\n" "$2"\n')
        du.chmod(0o755)
        before = self.snapshot()
        with mock.patch.object(hd_ops.os, "walk", side_effect=AssertionError("must use du")):
            self.assertEqual(hd_ops._bytes(directory), 1234 * 1024)
        self.assertEqual(before, self.snapshot())

    def test_du_failures_fall_back_to_read_only_directory_walk(self):
        directory = self.write(self.root / "fallback directory" / "file", "contents").parent
        for command in ("exit 1", "printf 'invalid\\n'", "printf ''", "printf -- '-1\\n'"):
            with self.subTest(command=command):
                du = self.write(self.bin / "du", f"#!/bin/sh\n{command}\n")
                du.chmod(0o755)
                before = self.snapshot()
                self.assertEqual(hd_ops._bytes(directory), len("contents"))
                self.assertEqual(before, self.snapshot())
        du.unlink()
        before = self.snapshot()
        self.assertEqual(hd_ops._bytes(directory), len("contents"))
        self.assertEqual(before, self.snapshot())

    def test_native_du_counts_directory_occupancy_without_writes(self):
        native_du = shutil.which("du", path=os.defpath)
        if not native_du:
            self.skipTest("本机没有 du；其他用例已验证遍历回退")
        directory = self.write(self.root / "native directory" / "file", "contents").parent
        du = self.write(self.bin / "du", f'#!/bin/sh\nexec {shlex.quote(native_du)} "$@"\n')
        du.chmod(0o755)
        before = self.snapshot()
        result = subprocess.run([native_du, "-sk", str(directory)], capture_output=True, text=True, check=True)
        self.assertEqual(hd_ops._bytes(directory), int(result.stdout.split()[0]) * 1024)
        self.assertEqual(before, self.snapshot())

    def test_repo_filters_do_not_read_registry_or_other_repositories(self):
        selected = self.repository("selected", "NEW")
        unwanted = self.repository("unwanted", "BAD")
        self.register(unwanted, self.root / "absent")
        with mock.patch.object(hd_ops, "_read", wraps=hd_ops._read) as read:
            report = self.collect("--repo", selected, "--repo", selected)
        self.assertEqual([repo["repo"] for repo in report["repos"]], [str(selected)])
        self.assertNotIn(mock.call(self.registry), read.call_args_list)
        self.assertNotIn(mock.call(unwanted / ".cc-dispatch/format.json"), read.call_args_list)
        self.assertFalse((selected / ".cc-dispatch").exists())

    def test_json_and_brief_are_read_only_even_for_new_and_interrupted_repos(self):
        self.install()
        fresh = self.repository("fresh", "NEW")
        interrupted = self.repository("interrupted", "INTERRUPTED")
        self.register(fresh, interrupted, self.root / "missing")
        self.write(self.global_dir / "backup-old" / "data", "backup")
        self.write(self.temp / "h123456" / "T1/report.json", {})
        before = self.snapshot()
        with mock.patch.object(hd_format, "write_latest", side_effect=AssertionError("must not write")), \
                mock.patch.object(hd_format, "ops_lock", side_effect=AssertionError("must not lock")):
            report = self.collect()
            self.assertEqual(self.invoke("--brief").splitlines()[:-1], report["todo"])
            detailed = self.invoke()
        self.assertIn("STATE=NEW", detailed)
        self.assertIn("KIND=legacy", detailed)
        self.assertEqual(before, self.snapshot())
        self.assertFalse((self.global_dir / "locks").exists())

    def test_absent_registry_and_home_subdirectories_are_never_created(self):
        before = self.snapshot()
        report = self.collect()
        self.assertEqual(report["repos"], [])
        self.assertEqual(report["machine"], {"backups": [], "temp": {"path": str(self.temp), "dirs": 0}})
        self.assertEqual(before, self.snapshot())

    def test_command_line_integration_including_isolated_python_is_read_only(self):
        repo = self.repository("new-cli", "NEW")
        other = self.repository("outdated-cli", "UNVERSIONED")
        self.register(other)
        before = self.snapshot()
        for isolated, options in ((False, ("--json",)), (True, ("--brief",))):
            with self.subTest(isolated=isolated):
                result = subprocess.run([sys.executable, "-B", *(["-I"] if isolated else []),
                                         str(SCRIPTS / "hd_dispatch.py"), "check", "--repo", str(repo), *options],
                                        capture_output=True, text=True, env=dict(os.environ), timeout=30)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stderr, "")
                if not isolated:
                    self.assertEqual([entry["repo"] for entry in json.loads(result.stdout)["repos"]], [str(repo)])
                else:
                    self.assertEqual(result.stdout.splitlines()[-1], hd_ops.BRIEF_FOOTER)
        self.assertEqual(before, self.snapshot())
        self.assertFalse((self.root / "hc-called").exists())


if __name__ == "__main__":
    unittest.main()
