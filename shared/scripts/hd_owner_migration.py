#!/usr/bin/env python3
"""Back up registered repositories and migrate pending dispatches to workspace mode."""
import argparse
import copy
import hashlib
import importlib.util
import json
import os
import re
import sys
from collections import Counter
from contextlib import ExitStack
from datetime import datetime
from pathlib import Path


sys.dont_write_bytecode = True
_spec = importlib.util.spec_from_file_location("hd_dispatch", Path(__file__).with_name("hd_dispatch.py"))
assert _spec is not None and _spec.loader is not None
hd = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(hd)

TOPIC_STATE = {"topic.json", "backlog.json", "approvals.json", "approval-decisions.json", "refinements.json"}


def preflight():
    errors, snapshots = [], []
    try:
        repos = sorted(set(repo.resolve() for repo in hd.registered_repos()))
    except (OSError, UnicodeError, ValueError) as error:
        return [], [f"{hd.REPOS}: {error}"]
    for repo in repos:
        files, topics, runs = {}, [], []

        def read_file(path):
            if path in files:
                return files[path]
            try:
                files[path] = path.read_bytes()
                return files[path]
            except OSError as error:
                errors.append(f"{path}: {error}")

        def read_object(path):
            raw = files.get(path)
            if raw is None:
                return {}
            try:
                data = json.loads(raw.decode("utf-8"))
                if not isinstance(data, dict):
                    raise ValueError("状态必须是 JSON object")
                return data
            except (ValueError, UnicodeError) as error:
                errors.append(f"{path}: {error}")
                return {}

        def read_tree(folder):
            if not folder.exists():
                return
            for current, directories, names in os.walk(folder, onerror=lambda error: errors.append(str(error))):
                directories.sort()
                for name in sorted(names):
                    read_file(Path(current) / name)

        root = repo / ".cc-dispatch"
        try:
            folders = sorted((root / "topics").iterdir()) if (root / "topics").exists() else []
            for folder in folders:
                if not folder.is_dir():
                    continue
                if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]*", folder.name):
                    errors.append(f"{folder}: 无效的 Topic 编号")
                    continue
                read_tree(folder)
                objects = {name: read_object(folder / name) for name in TOPIC_STATE}
                data = objects["topic.json"]
                tasks = data.get("tasks", {})
                approvals = objects["approvals.json"]
                valid = (folder / "topic.json" in files and isinstance(tasks, dict)
                         and isinstance(data.get("owner") or {}, dict)
                         and all(isinstance(task, dict)
                                 and isinstance(task.get("request") or {}, dict)
                                 and (not task.get("run") or isinstance(task["run"], str)
                                      and task["run"] not in (".", "..")
                                      and Path(task["run"]).name == task["run"])
                                 for task in tasks.values())
                         and isinstance(approvals.get("items", []), list)
                         and all(isinstance(item, dict) and isinstance(item.get("args"), dict)
                                 for item in approvals.get("items", [])))
                if not valid:
                    errors.append(f"{folder}: Topic 或审批状态损坏")
                    continue
                for path in files.copy():
                    if path.is_relative_to(folder / "messages") and path.suffix == ".json":
                        read_object(path)
                topics.append({"id": folder.name, "data": data, "approvals": approvals})
            read_tree(root / "messages")
            for path in files.copy():
                if path.is_relative_to(root / "messages") and path.suffix == ".json":
                    read_object(path)
            batches = root / "handoffs"
            for batch in sorted(batches.iterdir()) if batches.exists() else []:
                if not batch.is_dir():
                    continue
                path = batch / "batch.json"
                read_file(path)
                data = read_object(path)
                if data.get("state") == "open":
                    errors.append(f"{path}: 交接批次尚未关闭")
                elif data.get("state") not in ("taken", "cancelled"):
                    errors.append(f"{path}: 无效的交接批次状态")
            tasks = {task["run"]: task for topic in topics for task in topic["data"].get("tasks", {}).values()
                     if task.get("run")}
            for run in sorted(root.iterdir()) if root.exists() else []:
                if (not run.is_dir() or run.name in ("topics", "messages", "handoffs")
                        or not any((run / name).exists() for name in ("state.json", "control.json", "agents"))):
                    continue
                for name in ("state.json", "control.json"):
                    if (run / name).exists():
                        read_file(run / name)
                state, control = read_object(run / "state.json"), read_object(run / "control.json")
                task = tasks.get(run.name, {})
                done = (state.get("finished") is not None or control.get("state") == "stopped"
                        or bool(control.get("retired")) or (run / "archived").exists()
                        or task.get("finished_at") is not None or task.get("abandoned_at") is not None)
                controller = None
                if not done:
                    if not control.get("owner"):
                        for path in sorted((run / "agents").glob("*/meta.json")):
                            read_file(path)
                            meta = read_object(path)
                            if not hd.meta_belongs(path.parent, path.parent.name, meta):
                                errors.append(f"{path}: helper 元数据损坏")
                    try:
                        controller = hd.run_message_controller(run, control)
                    except (OSError, ValueError, TypeError, AttributeError, SystemExit) as error:
                        errors.append(f"{run}: 无法确定运行控制终端：{error}")
                runs.append({"path": run, "controller": controller})
        except (OSError, ValueError, TypeError) as error:
            errors.append(f"{repo}: {error}")
        snapshots.append({"repo": repo, "files": files, "topics": topics, "runs": runs})
    return snapshots, errors


def migration_plan(snapshots, table):
    controllers = {run["controller"] for snapshot in snapshots for run in snapshot["runs"]
                   if run["controller"]}
    changes = []
    for snapshot in snapshots:
        for topic in snapshot["topics"]:
            data, approvals = copy.deepcopy(topic["data"]), copy.deepcopy(topic["approvals"])
            clear_owner = bool((data.get("owner") or {}).get("terminal") in controllers)
            requests, applications = [], []
            for tid, task in data.get("tasks", {}).items():
                request = task.get("request")
                if (not request or request.get("type") != "dispatch"
                        or request.get("target") not in ("owner", "new_tab") or task.get("run")
                        or any(task.get(key) is not None for key in (
                            "started_at", "finished_at", "abandoned_at", "consumed_request"))):
                    continue
                owner = table["tasks"][task["kind"]]["owner"]
                updated = dict(request, target="new_tab", agent=hd.main_key(owner) or owner,
                               approved={"by": "user"}, delivered_at=None, delivered_to=None)
                if updated != request:
                    task["request"] = updated
                    requests.append(tid)
            for item in approvals.get("items", []):
                if (item.get("state") == "open" and item.get("op") == "request"
                        and item["args"].get("task") and item["args"].get("target") != "new_tab"):
                    item["args"]["target"] = "new_tab"
                    applications.append(item["id"])
            if clear_owner or requests or applications:
                changes.append({"repo": snapshot["repo"], "topic": topic["id"], "data": data,
                                "approvals": approvals, "clear_owner": clear_owner,
                                "requests": requests, "applications": applications})
    return changes


def backup_snapshots(snapshots, destination):
    if any(destination.is_relative_to(snapshot["repo"] / ".cc-dispatch") for snapshot in snapshots):
        raise ValueError("备份目录必须位于待迁移状态目录之外")
    destination.mkdir(parents=True, exist_ok=False)
    names = Counter(snapshot["repo"].name for snapshot in snapshots)
    for snapshot in snapshots:
        repo = snapshot["repo"]
        name = repo.name
        if names[name] > 1:
            name += "-" + hashlib.sha256(str(repo).encode()).hexdigest()[:8]
        for path, contents in sorted(snapshot["files"].items()):
            target = destination / name / path.relative_to(repo)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(contents)
    print(f"BACKUP={destination}")


def migrate(backup=None, dry_run=False):
    snapshots, errors = preflight()
    if errors:
        for error in errors:
            print(f"ERROR={error}")
        print("CHANGED=0")
        return 2
    try:
        changes = migration_plan(snapshots, hd.config_lib().load())
        if changes and not dry_run:
            destination = Path(backup).expanduser().resolve() if backup else (
                Path.home() / ".cc-dispatch-backup" / datetime.now().strftime("owner-migration-%Y%m%d-%H%M%S-%f"))
            backup_snapshots(snapshots, destination)
            with ExitStack() as locks:
                for snapshot in snapshots:
                    locks.enter_context(hd.batches_lock(snapshot["repo"]))
                    locks.enter_context(hd.depends_lock(snapshot["repo"]))
                for change in changes:
                    locks.enter_context(hd.approval_decision_lock(change["repo"], change["topic"]))
                    locks.enter_context(hd.topic_lock(change["repo"], change["topic"]))
                current, errors = preflight()
                if errors or [(snap["repo"], snap["files"]) for snap in current] != [
                        (snap["repo"], snap["files"]) for snap in snapshots]:
                    raise ValueError("；".join(errors) if errors else "预检后状态发生变化，请重新运行迁移")
                for change in changes:
                    repo, topic = change["repo"], change["topic"]
                    if change["clear_owner"]:
                        hd.set_topic_owner(change["data"], hd.EMPTY_OWNER, "migration")
                    if change["clear_owner"] or change["requests"]:
                        hd.save_topic(repo, topic, change["data"])
                    if change["applications"]:
                        hd.write_json(hd.topic_dir(repo, topic) / "approvals.json", change["approvals"])
        for change in changes:
            print(f"REPO={change['repo']}\tTOPIC={change['topic']}\t"
                  f"OWNER={'empty' if change['clear_owner'] else '-'}\t"
                  f"REQUESTS={','.join(change['requests']) or '-'}\t"
                  f"APPROVALS={','.join(change['applications']) or '-'}")
        print(f"CHANGED={len(changes)}")
        return 0
    except (OSError, ValueError, KeyError, TypeError, hd.config_lib().TableError) as error:
        print(f"ERROR={error}")
        return 2


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backup", help="备份目录（必须尚不存在）")
    parser.add_argument("--dry-run", action="store_true", help="只打印改动，不备份或写入")
    args = parser.parse_args()
    return migrate(args.backup, args.dry_run)


if __name__ == "__main__":
    raise SystemExit(main())
