"""Unified cleanup plans run against isolated repositories, homes and terminals."""
import contextlib
import fcntl
import json
import os
from pathlib import Path
import time
import unittest
from unittest import mock

import test_hd_tidy as tidy


class CleanCommands(unittest.TestCase):
    setUp = tidy.TidyCommands.setUp
    git = tidy.TidyCommands.git
    write = tidy.TidyCommands.write
    run_folder = tidy.TidyCommands.run_folder
    topic = tidy.TidyCommands.topic
    helper = tidy.TidyCommands.helper
    invoke = tidy.TidyCommands.invoke
    tree = tidy.TidyCommands.tree

    def plan(self, *scope):
        return json.loads(self.invoke("clean", "plan", *scope, "--json"))

    def execute(self, plan, *scope, select=(), terminal="", code=0):
        options = [value for item in select for value in ("--select", item)]
        return self.invoke("clean", "run", "--plan", plan["plan"], *scope, *options,
                           terminal=terminal, code=code)

    def isolated_home(self):
        user = self.w.root / "user"
        user.mkdir(exist_ok=True)
        patch = mock.patch.object(Path, "home", return_value=user)
        patch.start()
        self.addCleanup(patch.stop)
        return user

    def other_repo(self):
        repo = self.w.root / "other-repo"
        self.hd.hd_format.write_latest(repo)
        self.hd.remember_repo(repo)
        return repo

    def git_at(self, repo, *args):
        result = self.hd.purge_git(repo, *map(str, args))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout

    def test_single_task_json_is_stable_read_only_and_round_trips(self):
        run = self.run_folder(archived=False)
        self.helper(run)
        scope = ("--kind=tidy", "--run", run)
        before = self.tree()
        with mock.patch.object(self.hd, "working_helpers", side_effect=AssertionError("JSON only")), \
                mock.patch.object(self.hd, "queue_lock", side_effect=AssertionError("no queue lock")):
            plan = self.plan(*scope)
            self.assertEqual(self.plan(*scope), plan)
        self.assertEqual(set(plan), {"plan", "scope", "kinds"})
        self.assertEqual(set(plan["kinds"]), {"tidy"})
        self.assertEqual(plan["scope"]["run"], [str(run)])
        self.assertEqual(plan["kinds"]["tidy"]["run"], str(run))
        self.assertEqual(self.tree(), before)
        self.assertIn("TIDIED_CALLS=a", self.execute(plan, *scope))

    def test_topic_and_multiple_repositories_round_trip(self):
        first = self.run_folder("dev-first", archived=False)
        second = self.run_folder("dev-second", archived=False)
        self.helper(first)
        self.helper(second)
        self.topic(runs=[first, second], archived=None)
        scope = ("--kind=tidy", "--repo", self.w.repo, "--topic", "old")
        plan = self.plan(*scope)
        self.assertEqual({child["run"] for child in plan["kinds"]["tidy"]["runs"]},
                         {str(first), str(second)})
        self.execute(plan, *scope)
        self.assertTrue(self.hd.load(first, "a")["tidied"])
        self.assertTrue(self.hd.load(second, "a")["tidied"])
        other = self.other_repo()
        third = other / ".cc-dispatch" / "dev-third"
        self.write(third / "state.json", {"finished": 1})
        self.helper(third)
        scope = ("--kind=tidy", "--repo", self.w.repo, "--repo", other)
        plan = self.plan(*scope)
        self.execute(plan, *scope)
        self.assertTrue(self.hd.load(third, "a")["tidied"])

    def test_mixed_categories_share_one_plan_and_do_not_execute_overlapping_resources_twice(self):
        self.isolated_home()
        run = self.run_folder("dev-live", archived=False)
        self.helper(run)
        archived = self.run_folder("dev-old")
        self.helper(archived)
        self.topic(runs=[archived])
        self.git("branch", "cc/orphan/T1")
        backup = self.write(self.hd.hd_format.GLOBAL / "backup-old" / "data.json", "backup").parent
        scope = ("--repo", self.w.repo)
        plan = self.plan(*scope)
        self.assertEqual(set(plan["kinds"]), set(self.hd.CLEAN_KINDS))
        self.assertEqual(plan["kinds"]["tidy"]["run"], str(run))
        selected = [item["id"] for item in plan["kinds"]["backups"]["items"]]
        output = self.execute(plan, *scope, select=selected)
        self.assertIn("TIDIED_CALLS=a", output)
        self.assertTrue(self.hd.load(run, "a")["tidied"])
        self.assertFalse(archived.exists())
        self.assertFalse(backup.exists())
        self.assertEqual(self.git("branch", "--list", "cc/orphan/T1").strip(), "")

    def test_every_scope_parameter_is_part_of_the_plan(self):
        run = self.run_folder(archived=False)
        self.helper(run)
        self.topic(runs=[run], archived=None)
        scope = ("--kind=tidy", "--run", run)
        plan = self.plan(*scope)
        variants = [("--kind=tidy", "--run", run, "--repo", self.w.repo),
                    ("--kind=tidy", "--repo", self.w.repo),
                    ("--kind=tidy", "--run", run, "--topic", "old", "--repo", self.w.repo),
                    ("--kind=tidy,orphans", "--run", run)]
        for changed in variants:
            with self.subTest(scope=changed):
                before = self.tree()
                self.assertIn("FAILURE=PLAN_CHANGED", self.execute(plan, *changed, code=3))
                self.assertEqual(self.tree(), before)

    def test_agent_mixed_plan_rejects_archived_or_foreign_tidy_before_any_removal(self):
        self.isolated_home()
        self.git("branch", "cc/orphan/T1")
        archived = self.run_folder()
        self.topic(runs=[archived])
        scope = ("--kind=archived,orphans", "--repo", self.w.repo)
        plan = self.plan(*scope)
        before = self.tree()
        self.assertIn("FAILURE=USER_ONLY", self.execute(plan, *scope, terminal="t1", code=3))
        self.assertEqual(self.tree(), before)
        own = self.run_folder("dev-own", archived=False)
        foreign = self.run_folder("dev-foreign", archived=False)
        self.helper(own)
        self.helper(foreign, parent="another")
        scope = ("--kind=tidy,orphans", "--repo", self.w.repo)
        plan = self.plan(*scope)
        before = self.tree()
        output = self.execute(plan, *scope, terminal="t1", code=3)
        self.assertIn("FAILURE=NOT_MINE", output)
        self.assertIn("clean request", output)
        self.assertEqual(self.tree(), before)
        self.assertNotIn("tidied", self.hd.load(own, "a"))

    def test_outdated_bad_newer_and_interrupted_repositories_block_all_shared_categories(self):
        self.isolated_home()
        other = self.other_repo()
        self.write(other / ".cc-dispatch" / "dev-legacy" / "state.json", {})
        for state in ("OUTDATED", "BAD", "NEWER", "INTERRUPTED"):
            with self.subTest(state=state):
                self.hd.hd_format.write_latest(other)
                marker = other / ".cc-dispatch" / "format.json"
                if state == "OUTDATED":
                    marker.unlink()
                elif state == "BAD":
                    marker.write_text("bad")
                elif state == "NEWER":
                    marker.write_text(json.dumps({"format": self.hd.hd_format.LATEST + 1}))
                else:
                    (other / ".cc-dispatch.old").mkdir()
                backup = self.write(self.hd.hd_format.GLOBAL / ("backup-" + state) / "data", "saved").parent
                scope = ("--repo", self.w.repo)
                with contextlib.ExitStack() as patches:
                    for name in ("build_tidy_plan", "build_purge_plan", "build_sweep_plan"):
                        patches.enter_context(mock.patch.object(self.hd, name, side_effect=AssertionError("blocked")))
                    plan = self.plan(*scope)
                for kind in ("tidy", "archived", "orphans"):
                    self.assertEqual(plan["kinds"][kind]["blocked"], "先迁移 " + str(other))
                selected = [item["id"] for item in plan["kinds"]["backups"]["items"]]
                self.execute(plan, *scope, select=selected)
                self.assertFalse(backup.exists())
                if state == "INTERRUPTED":
                    (other / ".cc-dispatch.old").rmdir()

    def test_orphan_branches_keep_live_names_and_references_and_ask_for_unmerged_commits(self):
        self.hd.remember_repo(self.w.repo)
        run = self.run_folder("dev-active", archived=False)
        self.write(run / "control.json", {"state": "stopped"})
        for branch in ("cc/active/integration", "cc/dev-active/T1", "cc/safe/T1", "cc/kept/T1"):
            self.git("branch", branch)
        integration = self.w.repo.parent / ".cc-dispatch-wt" / self.w.repo.name / "unrelated-name"
        self.git("worktree", "add", "-q", str(integration), "cc/active/integration")
        self.write(run / "notes.md", "cc/kept/T1")
        self.git("checkout", "-qb", "cc/ask/T1")
        self.write(self.w.repo / "change.txt", "change")
        self.git("add", "change.txt")
        self.git("-c", "user.name=test", "-c", "user.email=test@example.com", "commit", "-qm", "change")
        self.git("checkout", "-q", self.base)
        scope = ("--kind=orphans", "--repo", self.w.repo)
        plan = self.plan(*scope)
        items = {item["branch"]: item for item in plan["kinds"]["orphans"]["items"]}
        self.assertEqual(set(items), {"cc/safe/T1", "cc/ask/T1"})
        self.assertTrue(items["cc/safe/T1"]["safe"])
        self.assertFalse(items["cc/ask/T1"]["safe"])
        self.execute(plan, *scope)
        self.assertEqual(self.git("branch", "--list", "cc/safe/T1").strip(), "")
        plan = self.plan(*scope)
        self.execute(plan, *scope, select=[items["cc/ask/T1"]["id"]], terminal="t1")
        self.assertEqual(self.git("branch", "--list", "cc/ask/T1").strip(), "")
        self.assertIn("cc/active/integration", self.git("branch", "--list"))
        self.assertTrue(integration.exists())

    def test_import_staging_requires_age_and_an_unheld_import_lock_and_json_has_no_queue_output(self):
        self.hd.remember_repo(self.w.repo)
        stale = self.w.repo / ".cc-dispatch" / ".topic-import-stale"
        recent = stale.with_name(".topic-import-recent")
        stale.mkdir()
        recent.mkdir()
        os.utime(stale, (time.time() - 7200, time.time() - 7200))
        scope = ("--kind=orphans", "--repo", self.w.repo)
        with mock.patch.object(self.hd, "queue_lock", side_effect=AssertionError("no queue lock")), \
                mock.patch.object(self.hd, "working_helpers", side_effect=AssertionError("JSON only")):
            plan = self.plan(*scope)
        self.assertEqual([item["target"] for item in plan["kinds"]["orphans"]["items"]], [str(stale)])
        for lock in (stale.parent / ".topic-import.lock", stale.parent / "topics" / ".new-topic.lock"):
            lock.parent.mkdir(exist_ok=True)
            with lock.open("a") as stream:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                self.assertEqual(self.plan(*scope)["kinds"]["orphans"]["items"], [])
        self.execute(plan, *scope)
        self.assertFalse(stale.exists())
        self.assertTrue(recent.exists())

    def test_run_scope_selects_nested_orphan_worktrees_without_removing_other_runs(self):
        root = self.w.repo.parent / ".cc-dispatch-wt" / self.w.repo.name
        selected = root / "dev-removed" / "T1"
        other = root / "dev-other" / "T1"
        for path, branch in ((selected, "cc/removed/T1"), (other, "cc/other/T1")):
            self.git("worktree", "add", "-q", "-b", branch, str(path), "HEAD")
        run = self.w.repo / ".cc-dispatch" / "dev-removed"
        scope = ("--kind=orphans", "--run", run)
        plan = self.plan(*scope)
        self.assertEqual([item["target"] for item in plan["kinds"]["orphans"]["items"]], [str(selected)])
        self.execute(plan, *scope)
        self.assertFalse(selected.exists())
        self.assertTrue(other.exists())

    def test_backup_sources_are_ask_and_each_repository_keeps_a_latest_recovery_label(self):
        user = self.isolated_home()
        self.write(self.hd.hd_format.GLOBAL / "backup-legacy" / "data", "legacy")
        self.write(user / ".cc-dispatch-backup" / "old" / "data", "old")
        settings = self.write(user / ".claude" / "settings.json.bak-cc-dispatch-old", "settings")
        other = self.other_repo()
        for repo in (self.w.repo, other):
            for index in (1, 2):
                directory = self.hd.hd_format.GLOBAL / "backups" / f"migrate-{index}" / (
                    repo.name + "-" + self.hd.hd_format.repo_key(repo)[:8])
                self.write(directory / "manifest.json", {"repo": str(repo)})
                self.write(directory / ".cc-dispatch" / "format.json", {"format": 0})
                os.utime(directory, (index, index))
        scope = ("--kind=backups",)
        plan = self.plan(*scope)
        items = plan["kinds"]["backups"]["items"]
        self.assertEqual(len(items), 7)
        self.assertEqual({item["kind"] for item in items}, {"legacy", "legacy-dir", "migrate", "settings"})
        self.assertTrue(all(not item["safe"] for item in items))
        latest = [item for item in items if "最近的恢复备份" in item["why"]]
        self.assertEqual({item["repo"] for item in latest}, {str(self.w.repo), str(other)})
        self.assertTrue(all("migrate-2" in item["target"] for item in latest))
        self.execute(plan, *scope, terminal="t1")
        self.assertTrue(all(Path(item["target"]).exists() for item in items))
        settings.write_text("modified")
        self.assertIn("FAILURE=PLAN_CHANGED", self.execute(plan, *scope, code=3))
        plan = self.plan(*scope)
        selected = [item["id"] for item in plan["kinds"]["backups"]["items"] if item["target"] == str(settings)]
        self.execute(plan, *scope, select=selected, terminal="t1")
        self.assertFalse(settings.exists())
        self.assertTrue(all(Path(item["target"]).exists() for item in latest))

    def test_backup_symlink_batches_and_scan_roots_preserve_outside_data(self):
        user = self.isolated_home()
        scope = ("--kind=backups", "--repo", self.w.repo)
        for kind in ("batch", "migrate-root", "legacy-root", "legacy-dir-root", "settings-root"):
            with self.subTest(kind=kind), contextlib.ExitStack() as patches:
                outside = self.w.root / ("outside-" + kind)
                if kind == "batch":
                    link = self.hd.hd_format.GLOBAL / "backups" / "migrate-linked"
                    target = outside / "valuable"
                elif kind == "migrate-root":
                    link = self.hd.hd_format.GLOBAL / "backups"
                    target = outside / "migrate-linked" / "valuable"
                elif kind == "legacy-root":
                    link = self.w.root / "linked-global"
                    patches.enter_context(mock.patch.object(self.hd.hd_format, "GLOBAL", link))
                    target = outside / "backup-valuable"
                elif kind == "legacy-dir-root":
                    link = user / ".cc-dispatch-backup"
                    target = outside / "valuable"
                else:
                    link = user / ".claude"
                    target = outside
                saved = self.write(target / ("settings.json.bak-cc-dispatch-old" if kind == "settings-root"
                                             else "keep.txt"), "valuable")
                if kind != "settings-root":
                    self.write(target / "manifest.json", {"repo": str(self.w.repo)})
                link.parent.mkdir(parents=True, exist_ok=True)
                link.symlink_to(outside, target_is_directory=True)
                try:
                    plan = self.plan(*scope)
                    items = plan["kinds"]["backups"]["items"]
                    self.execute(plan, *scope, select=[item["id"] for item in items])
                    self.assertTrue(saved.exists())
                    self.assertEqual(saved.read_text(), "valuable")
                    self.assertEqual(items, [])
                finally:
                    link.unlink()
                    if kind == "batch":
                        link.parent.rmdir()

    def test_backup_deletion_rechecks_batch_and_root_symlinks(self):
        self.isolated_home()
        original_remove = self.hd.sweep_remove
        for replace_root in (False, True):
            with self.subTest(replace_root=replace_root):
                global_root = self.w.root / ("backup-global-" + str(replace_root))
                with mock.patch.object(self.hd.hd_format, "GLOBAL", global_root):
                    root = global_root / "backups"
                    batch = root / "migrate-old"
                    target = batch / "valuable"
                    self.write(target / "manifest.json", {"repo": str(self.w.repo)})
                    self.write(target / "keep.txt", "original")
                    outside = self.w.root / ("outside-rebound-" + str(replace_root))
                    saved = self.write(outside / ("migrate-old/valuable" if replace_root else "valuable")
                                       / "keep.txt", "outside")
                    scope = ("--kind=backups", "--repo", self.w.repo)
                    plan = self.plan(*scope)
                    item = plan["kinds"]["backups"]["items"][0]

                    def rebound(current):
                        directory = root if replace_root else batch
                        directory.rename(directory.with_name(directory.name + "-saved"))
                        directory.symlink_to(outside, target_is_directory=True)
                        return original_remove(current)

                    with mock.patch.object(self.hd, "sweep_remove", side_effect=rebound):
                        self.assertIn("FAILURE=CLEAN_PARTIAL", self.execute(
                            plan, *scope, select=[item["id"]], code=3))
                    self.assertTrue(saved.exists())
                    self.assertEqual(saved.read_text(), "outside")

    def test_run_scope_keeps_same_named_branches_and_worktrees_in_another_repository(self):
        other = self.other_repo()
        self.git_at(other, "init", "-q")
        self.git_at(other, "-c", "user.email=t@t", "-c", "user.name=t",
                    "commit", "-q", "--allow-empty", "-m", "base")
        worktrees = {}
        for repo in (self.w.repo, other):
            self.git_at(repo, "branch", "cc/removed/T1")
            worktree = repo.parent / ".cc-dispatch-wt" / repo.name / "dev-removed" / "T2"
            self.git_at(repo, "worktree", "add", "-q", "-b", "cc/removed/T2", worktree)
            worktrees[repo] = worktree
        scope = ("--kind=orphans", "--repo", self.w.repo, "--repo", other,
                 "--run", self.w.repo / ".cc-dispatch" / "dev-removed")
        plan = self.plan(*scope)
        self.execute(plan, *scope)
        self.assertTrue(worktrees[other].exists())
        self.assertIn("cc/removed/T1", self.git_at(other, "branch", "--list"))
        self.assertIn("cc/removed/T2", self.git_at(other, "branch", "--list"))
        self.assertFalse(worktrees[self.w.repo].exists())
        self.assertEqual(self.git("branch", "--list", "cc/removed/*").strip(), "")
        self.assertEqual({item["repo"] for item in plan["kinds"]["orphans"]["items"]}, {str(self.w.repo)})

    def test_backup_parent_replaced_after_validation_cannot_redirect_deletion(self):
        self.isolated_home()
        batch = self.hd.hd_format.GLOBAL / "backups" / "migrate-old"
        self.write(batch / "valuable" / "manifest.json", {"repo": str(self.w.repo)})
        self.write(batch / "valuable" / "keep.txt", "original")
        outside = self.w.root / "outside-after-validation"
        saved = self.write(outside / "valuable" / "keep.txt", "outside")
        scope = ("--kind=backups", "--repo", self.w.repo)
        plan = self.plan(*scope)
        selected = [item["id"] for item in plan["kinds"]["backups"]["items"]]
        original_remove = self.hd.sweep_remove
        original_check = self.hd.clean_backup_path

        def checked(path, kind):
            valid = original_check(path, kind)
            batch.rename(batch.with_name("migrate-saved"))
            batch.symlink_to(outside, target_is_directory=True)
            return valid

        def remove(item):
            with mock.patch.object(self.hd, "clean_backup_path", side_effect=checked):
                return original_remove(item)

        with mock.patch.object(self.hd, "sweep_remove", side_effect=remove):
            self.assertIn("FAILURE=CLEAN_PARTIAL", self.execute(plan, *scope, select=selected, code=3))
        self.assertTrue(saved.exists())
        self.assertEqual(saved.read_text(), "outside")
        self.assertEqual((batch.with_name("migrate-saved") / "valuable" / "keep.txt").read_text(), "original")

    def test_backup_removal_unlinks_nested_symlinks_and_preserves_their_targets(self):
        self.isolated_home()
        saved = self.write(self.w.root / "outside-nested-link" / "keep.txt", "outside")
        backup = self.write(self.hd.hd_format.GLOBAL / "backup-linked-content" / "data.txt", "backup").parent
        (backup / "nested").symlink_to(saved.parent, target_is_directory=True)
        scope = ("--kind=backups", "--repo", self.w.repo)
        plan = self.plan(*scope)
        selected = [item["id"] for item in plan["kinds"]["backups"]["items"]]
        self.execute(plan, *scope, select=selected)
        self.assertFalse(backup.exists())
        self.assertTrue(saved.exists())
        self.assertEqual(saved.read_text(), "outside")

    def test_orphan_unmerged_resources_need_selection_on_feature_and_detached_heads(self):
        if self.base != "main":
            self.git("branch", "-m", "main")
        self.git("checkout", "-qb", "feature")
        self.git("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "feature")
        scope = ("--kind=orphans", "--repo", self.w.repo)
        for detached in (False, True):
            with self.subTest(detached=detached):
                if detached:
                    self.git("checkout", "-q", "--detach", "feature")
                branch = "cc/unmerged-" + str(detached) + "/T1"
                attached = "cc/unmerged-" + str(detached) + "/T2"
                self.git("branch", branch)
                worktree = self.w.repo.parent / ".cc-dispatch-wt" / self.w.repo.name / ("unmerged-" + str(detached)) / "T2"
                self.git("worktree", "add", "-q", "-b", attached, worktree)
                plan = self.plan(*scope)
                self.execute(plan, *scope)
                self.assertIn(branch, self.git("branch", "--list"))
                self.assertTrue(worktree.exists())
                items = {item["branch"]: item for item in plan["kinds"]["orphans"]["items"]}
                self.assertFalse(items[branch]["safe"])
                self.assertFalse(items[attached]["safe"])
                self.assertNotEqual(self.hd.purge_git(self.w.repo, "merge-base", "--is-ancestor", branch, "main").returncode, 0)
                self.execute(plan, *scope, select=[items[branch]["id"], items[attached]["id"]])
                self.assertEqual(self.git("branch", "--list", branch).strip(), "")
                self.assertFalse(worktree.exists())

    def test_orphan_branches_need_selection_when_the_primary_branch_is_unknown(self):
        self.git("branch", "-m", "unknown-primary")
        self.git("branch", "cc/old/T1")
        scope = ("--kind=orphans", "--repo", self.w.repo)
        plan = self.plan(*scope)
        self.execute(plan, *scope)
        self.assertIn("cc/old/T1", self.git("branch", "--list"))
        item = next(item for item in plan["kinds"]["orphans"]["items"] if item["branch"] == "cc/old/T1")
        self.assertFalse(item["safe"])

    def test_remote_default_identifies_a_custom_primary_branch(self):
        self.git("branch", "-m", "trunk")
        self.git("update-ref", "refs/remotes/origin/trunk", "HEAD")
        self.git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/trunk")
        self.git("branch", "cc/merged/T1")
        self.git("checkout", "-qb", "feature")
        self.git("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "feature")
        self.git("branch", "cc/unmerged/T1")
        scope = ("--kind=orphans", "--repo", self.w.repo)
        plan = self.plan(*scope)
        items = {item["branch"]: item for item in plan["kinds"]["orphans"]["items"]}
        self.assertTrue(items["cc/merged/T1"]["safe"])
        self.assertFalse(items["cc/unmerged/T1"]["safe"])
        self.execute(plan, *scope)
        self.assertEqual(self.git("branch", "--list", "cc/merged/T1").strip(), "")
        self.assertIn("cc/unmerged/T1", self.git("branch", "--list"))

    def test_nested_repository_lock_preserves_all_tidy_and_archived_resources(self):
        for kind in ("tidy", "archived"):
            with self.subTest(kind=kind):
                nested = self.w.repo / ("inner-" + kind)
                nested.mkdir()
                self.git_at(nested, "init", "-q")
                self.git_at(nested, "-c", "user.email=t@t", "-c", "user.name=t",
                            "commit", "-q", "--allow-empty", "-m", "base")
                worktree = self.w.repo.parent / ".cc-dispatch-wt" / self.w.repo.name / "x" / ("inner-" + kind)
                branch = "cc/x/inner-" + kind
                self.git_at(nested, "worktree", "add", "-q", "-b", branch, worktree)
                run = self.run_folder("test-nested-" + kind, archived=kind == "archived", finished=1,
                                      shards={"one": {"worktree": str(worktree), "branch": branch}})
                self.helper(run, "plain")
                self.helper(run, "one", mode="write", dir=str(worktree))
                scope = ("--kind=" + kind, "--run", run)
                plan = self.plan(*scope)
                before = self.hd.hd_format.fingerprint(run)
                with self.hd.hd_format.ops_lock(nested):
                    self.assertIn("FAILURE=REPO_BUSY", self.execute(plan, *scope, code=3))
                self.assertTrue(run.exists())
                self.assertTrue(nested.exists())
                self.assertTrue(worktree.exists())
                self.assertIn(branch, self.git_at(nested, "branch", "--list"))
                self.assertEqual(self.hd.hd_format.fingerprint(run), before)
                self.execute(plan, *scope)
                self.assertFalse(worktree.exists())

    def test_ops_lock_refuses_concurrent_cleanup_and_rechecks_after_acquiring_it(self):
        user = self.isolated_home()
        self.write(user / ".claude" / "settings.json.bak-cc-dispatch-old", "settings")
        scope = ("--kind=backups", "--repo", self.w.repo)
        plan = self.plan(*scope)
        with self.hd.hd_format.ops_lock(self.w.repo):
            self.assertIn("FAILURE=REPO_BUSY", self.execute(plan, *scope, code=3))
        original = self.hd.hd_format.ops_lock

        @contextlib.contextmanager
        def changed(repo):
            with original(repo):
                self.write(user / ".claude" / "settings.json.bak-cc-dispatch-new", "new")
                yield

        with mock.patch.object(self.hd.hd_format, "ops_lock", side_effect=changed):
            self.assertIn("FAILURE=PLAN_CHANGED", self.execute(plan, *scope, code=3))

    def test_cross_repository_reference_lock_is_held_during_cleanup(self):
        run = self.run_folder(archived=False)
        self.helper(run)
        other = self.other_repo()
        scope = ("--kind=tidy", "--run", run)
        plan = self.plan(*scope)
        with self.hd.hd_format.ops_lock(other):
            self.assertIn("FAILURE=REPO_BUSY", self.execute(plan, *scope, code=3))
        self.assertNotIn("tidied", self.hd.load(run, "a"))

    def test_outdated_explicit_run_is_not_read_by_early_tidy_authority_checks(self):
        other = self.other_repo()
        run = other / ".cc-dispatch" / "dev-legacy"
        self.write(run / "state.json", "damaged legacy data")
        (other / ".cc-dispatch" / "format.json").unlink()
        scope = ("--kind=tidy", "--run", run)
        with mock.patch.object(self.hd, "tidy_authority", side_effect=AssertionError("outdated")), \
                mock.patch.object(self.hd, "tidy_topic_hold", side_effect=AssertionError("outdated")):
            plan = self.plan(*scope)
            self.assertIn("FAILURE=DATA_OUTDATED", self.execute(plan, *scope, code=3))
        self.assertEqual((run / "state.json").read_text(), "damaged legacy data")

    def test_executors_keep_their_own_locked_plan_rechecks(self):
        run = self.run_folder(archived=False)
        self.helper(run)
        scope = ("--kind=tidy", "--run", run)
        plan = self.plan(*scope)
        original_guard = self.hd.run_topic_guard

        @contextlib.contextmanager
        def changed_guard(path, **options):
            with original_guard(path, **options):
                current = self.hd.load(path, "a")
                self.hd.save(path, {**current, "round": 2})
                yield

        with mock.patch.object(self.hd, "run_topic_guard", side_effect=changed_guard):
            self.assertIn("FAILURE=PLAN_CHANGED", self.execute(plan, *scope, code=3))
        self.assertNotIn("tidied", self.hd.load(run, "a"))
        archived = self.run_folder("dev-archived")
        self.topic(runs=[archived])
        scope = ("--kind=archived", "--repo", self.w.repo, "--topic", "old")
        plan = self.plan(*scope)
        original_lock = self.hd.run_lock

        @contextlib.contextmanager
        def changed_lock(path):
            with original_lock(path):
                self.write(path / "state.json", {"run": path.name, "topic": "old", "task": path.name,
                                                  "base_branch": self.base, "tasks": {"T1": {"branch": "cc/new/T1"}}})
                self.git("branch", "cc/new/T1")
                yield

        with mock.patch.object(self.hd, "run_lock", side_effect=changed_lock):
            self.assertIn("FAILURE=PLAN_CHANGED", self.execute(plan, *scope, code=3))
        self.assertTrue(archived.exists())
        self.assertTrue(self.hd.topic_dir(self.w.repo, "old").exists())

    def test_old_entry_points_are_argparse_errors(self):
        for command in (("sweep", "plan"), ("purge", "plan"), ("tidy", "plan"),
                        ("delete", "--run", self.w.run_dir), ("topic", "delete", "--topic", "old")):
            with self.subTest(command=command):
                self.assertIn("invalid choice", self.invoke(*command, code=2))
        self.assertIn("FAILURE=BAD_KIND", self.invoke("clean", "plan", "--kind=unknown", code=2))


if __name__ == "__main__":
    unittest.main()
