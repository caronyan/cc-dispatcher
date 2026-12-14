"""Preview, freeze and replace repository data, retaining independent backups."""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from types import ModuleType
from typing import Any


def _module(path: Path, name: str) -> ModuleType:
    module = ModuleType(name)
    module.__file__ = str(path)
    sys.modules[name] = module
    exec(compile(path.read_bytes(), str(path), "exec"), module.__dict__)
    return module


hd_format = sys.modules.get("hd_format") or _module(Path(__file__).with_name("hd_format.py"), "hd_format")


class Refused(Exception):
    def __init__(self, code: str, reason: str):
        self.code = code
        super().__init__(reason)


def load_steps() -> list[ModuleType]:
    root = hd_format.MIGRATIONS
    package = ModuleType("migrations")
    package.__path__ = [str(root)]
    sys.modules["migrations"] = package
    _module(root / "_common.py", "migrations._common")
    paths = sorted(root.glob("m[0-9][0-9][0-9][0-9]_*.py"))
    steps = [_module(path, f"migrations.{path.stem}") for path in paths]
    if len(steps) != hd_format.LATEST or any(
            step.FROM != index or not paths[index].name.startswith(f"m{index + 1:04d}_")
            for index, step in enumerate(steps)):
        raise ValueError("迁移步骤编号与 LATEST 不一致")
    return steps


def validate(root: Path) -> list[str]:
    problems = []
    paths: list[Path] = []
    topic_gigs: dict[str, dict] = {}
    gig_runs: list[tuple[Path, str, str]] = []
    sections = ("topics", "messages", "handoffs")
    for section in sections:
        for directory, _, files in os.walk(root / section, followlinks=False):
            paths.extend(Path(directory) / name for name in files if Path(name).suffix in (".json", ".jsonl"))
    for run in sorted(root.glob("*")):
        if run.name in sections or not run.is_dir():
            continue
        paths.extend(run / name for name in ("state.json", "control.json", "asks.json", "answers.jsonl")
                     if _exists(run / name))
        paths.extend(run.glob("agents/*/meta.json"))
    for path in sorted(paths):
        relative = path.relative_to(root)
        try:
            if not path.resolve().is_relative_to(root.resolve()):
                raise ValueError("符号链接指向迁移目录之外")
            text = path.read_text(encoding="utf-8")
            if path.suffix == ".jsonl":
                for number, line in enumerate(text.splitlines(), 1):
                    try:
                        json.loads(line)
                    except ValueError as error:
                        problems.append(f"{relative}:{number}：{error}")
                continue
            data = json.loads(text)
            if path.name == "topic.json" and path.parent.parent == root / "topics":
                if isinstance(data, dict) and isinstance(data.get("gigs"), dict):
                    topic_gigs[path.parent.name] = data["gigs"]
            if path.name == "state.json" and path.parent.parent == root:
                topic, task = data.get("topic"), data.get("task")
                if "gig" in data:
                    gig = data["gig"]
                    if "task" in data or not isinstance(topic, str) or not isinstance(gig, str) or not gig:
                        problems.append(f"{relative}：运行缺少有效的 topic/gig 归属")
                    else:
                        gig_runs.append((relative, topic, gig))
                    continue
                if (not isinstance(topic, str) or not topic or topic in (".", "..") or Path(topic).name != topic
                        or not isinstance(task, str) or not task
                        or not (root / "topics" / topic / "topic.json").is_file()):
                    problems.append(f"{relative}：运行缺少有效的 topic/task 归属")
        except (OSError, ValueError, AttributeError) as error:
            problems.append(f"{relative}：{error}")
    for relative, topic, gig in gig_runs:
        record = topic_gigs.get(topic, {}).get(gig)
        if not isinstance(record, dict):
            problems.append(f"{relative}：找不到临时任务记录 {topic}/{gig}")
        elif record.get("run") != relative.parent.name:
            problems.append(f"{relative}：临时任务 {topic}/{gig} 的 run 与运行目录名不匹配")
    try:
        version = json.loads((root / hd_format.FORMAT_FILE).read_text())
        if type(version.get("format")) is not int or version["format"] != hd_format.LATEST:
            problems.append("format.json：版本不是 LATEST")
    except (OSError, ValueError, AttributeError) as error:
        problems.append(f"format.json：{error}")
    return problems


def _exists(path: Path) -> bool:
    return path.exists() or path.is_symlink()


def _version(root: Path) -> int:
    path = root / hd_format.FORMAT_FILE
    if not path.exists():
        return 0
    value = json.loads(path.read_text())["format"]
    if type(value) is not int or value < 0:
        raise ValueError("format.json：版本必须是非负整数")
    return value


def _restored_commit(repo: Path, root: Path) -> bool:
    fingerprint = hd_format.fingerprint(root)
    for path in (hd_format.GLOBAL / "backups").glob("migrate-*/*/manifest.json"):
        try:
            manifest = json.loads(path.read_text())
            if (manifest.get("operation") == "restore" and manifest.get("repo") == str(repo)
                    and manifest.get("after") == fingerprint):
                return True
        except (OSError, ValueError, AttributeError):
            continue
    return False


def _layout(repo: Path) -> tuple[Path, str]:
    root, old, shadow = (repo / name for name in (".cc-dispatch", ".cc-dispatch.old", ".cc-dispatch.migrating"))
    if any(path.is_symlink() for path in (root, old, shadow)):
        raise Refused("MIGRATION_INTERRUPTED", "迁移目录不能是符号链接")
    if old.exists():
        if not root.exists():
            return old, "unfreeze"
        if not shadow.exists() and (_version(root) == hd_format.LATEST or _restored_commit(repo, root)):
            return root, "cleanup"
        raise Refused("MIGRATION_INTERRUPTED", f"冻结目录与新目录同时存在，需手动并回：{old}；{root}；文件：{_files(root)}")
    if shadow.exists():
        if not root.exists():
            raise Refused("MIGRATION_INTERRUPTED", "只有影子目录，无法确定原数据位置")
        return root, "discard"
    return root, ""


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=True,
                                     separators=(",", ":")).encode()).hexdigest()[:16]


def _files(root: Path) -> dict[str, str]:
    result = {}
    for directory, folders, files in os.walk(root, followlinks=False):
        for name in folders + files:
            path = Path(directory) / name
            mode = path.lstat().st_mode
            if stat.S_ISLNK(mode):
                content = os.fsencode(os.readlink(path))
            elif stat.S_ISREG(mode):
                content = path.read_bytes()
            else:
                continue
            result[path.relative_to(root).as_posix()] = hashlib.sha256(content).hexdigest()
    return result


def _repos(values: list[str] | None) -> list[Path]:
    if values is None:
        registry = Path(os.environ.get("CC_DISPATCH_REPOS") or hd_format.GLOBAL / "repos")
        values = registry.read_text().splitlines() if registry.exists() else []
    return sorted({Path(value).expanduser().resolve() for value in values if value.strip()})


@contextmanager
def _preview() -> Iterator[Path]:
    home = Path(os.environ.get("CC_HD_HOME", "/tmp/cc-dispatch"))
    created = []
    parent = home
    while not parent.exists():
        created.append(parent)
        parent = parent.parent
    try:
        home.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="migrate-preview-", dir=home) as directory:
            yield Path(directory)
    finally:
        for parent in created:
            try:
                parent.rmdir()
            except OSError:
                pass


def _copy(source: Path, target: Path) -> None:
    shutil.copytree(source, target, symlinks=True)


def _write_json(path: Path, value: Any) -> None:
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            stream.write(json.dumps(value, ensure_ascii=False, separators=(",", ":")) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        directory = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _apply(root: Path, steps: list[ModuleType], contexts: list[dict], version: int) -> list[dict]:
    changes: list[dict[str, Any]] = []
    for step, context in zip(steps[version:], contexts[version:]):
        changes.extend({"step": step.FROM + 1, "change": change} for change in step.apply(root, context))
    _write_json(root / hd_format.FORMAT_FILE, {"format": hd_format.LATEST})
    problems = validate(root)
    if problems:
        raise ValueError("；".join(problems))
    return changes


def _row(repo: Path, steps: list[ModuleType], contexts: list[dict], *, preview: bool = False) -> dict:
    status, version = hd_format.state(repo)
    row: dict[str, Any] = {"repo": str(repo), "state": status, "from": version, "to": hd_format.LATEST,
                           "changes": [], "blocked": [], "recovery": "", "tasks": [],
                           "backup": str(hd_format.GLOBAL / "backups" / "migrate-<YYYYmmdd-HHMMSS-微秒>"
                                         / f"{repo.name}-{hd_format.repo_key(repo)[:8]}")}
    try:
        if not repo.is_dir():
            raise Refused("FAILED", "仓库路径不存在")
        source, recovery = _layout(repo)
        row["recovery"] = recovery
        if status in ("BAD", "NEWER"):
            raise Refused("DATA_FORMAT_BAD" if status == "BAD" else "DATA_FORMAT_NEWER", "请先修复或更新数据格式")
        version = _version(source)
        row["from"] = version
        if version > hd_format.LATEST:
            raise Refused("DATA_FORMAT_NEWER", "数据格式比本机迁移链更新")
        row["fingerprint"] = hd_format.fingerprint(source)
        row["up_to_date"] = not recovery and status in ("NEW", "CURRENT")
        row["identity"] = {"repo": str(repo), "from": version, "to": hd_format.LATEST,
                           "fingerprint": row["fingerprint"],
                           "steps": [{"file": Path(str(step.__file__)).name,
                                      "hash": hashlib.sha256(Path(str(step.__file__)).read_bytes()).hexdigest(),
                                      "ctx": context} for step, context in zip(steps[version:], contexts[version:])],
                           "common": hashlib.sha256((hd_format.MIGRATIONS / "_common.py").read_bytes()).hexdigest()}
        if any(hasattr(step, "context") for step in steps[version:]):
            table = Path(os.environ.get("CC_HD_TABLE") or Path(__file__).resolve().parents[2] / "config" / "dispatch.json")
            row["identity"]["table"] = hashlib.sha256(table.read_bytes()).hexdigest()
        row["plan"] = _digest(row["identity"])
        if preview and not row["up_to_date"] and version < hd_format.LATEST:
            with _preview() as temporary:
                target = temporary / ".cc-dispatch"
                _copy(source, target)
                row["changes"] = _apply(target, steps, contexts, version)
    except Exception as error:
        row["blocked"].append(str(error))
        row["failure"] = error.code if isinstance(error, Refused) else "FAILED"
        row.setdefault("plan", _digest([str(repo), status, version, str(error)]))
    return row


def _contexts(steps: list[ModuleType], repos: list[Path]) -> list[dict]:
    repos = sorted(set(_repos(None)) | {repo.resolve() for repo in repos})
    frozen = [repo for repo in repos if not _exists(repo / ".cc-dispatch") and (repo / ".cc-dispatch.old").is_dir()]
    if not frozen:
        return [step.context(repos) if hasattr(step, "context") else {} for step in steps]
    with _preview() as temporary:
        views = []
        for repo in repos:
            if repo in frozen:
                view = temporary / hd_format.repo_key(repo)
                view.mkdir()
                (view / ".cc-dispatch").symlink_to(repo / ".cc-dispatch.old", target_is_directory=True)
                views.append(view)
            else:
                views.append(repo)
        return [step.context(views) if hasattr(step, "context") else {} for step in steps]


def _plan(repos: list[Path], *, preview: bool = False) -> tuple[dict, list[ModuleType], list[dict]]:
    steps = load_steps()
    contexts = _contexts(steps, repos)
    rows = [_row(repo, steps, contexts, preview=preview) for repo in repos]
    scope = [str(repo) for repo in repos]
    plan = _digest({"scope": scope, "repos": [row["plan"] for row in rows if not row.get("up_to_date")]})
    return {"plan": plan, "scope": scope, "repos": rows}, steps, contexts


def _tasks(repo: Path) -> list[dict]:
    source, _ = _layout(repo)
    tasks = []
    for path in sorted(source.glob("*/state.json")):
        data = json.loads(path.read_text())
        control = path.with_name("control.json")
        owner = json.loads(control.read_text()).get("owner") if control.exists() else None
        if data.get("finished") is None and owner:
            tasks.append({"run": path.parent.name, "terminal": owner, "live": "unknown"})
    if not tasks:
        return tasks
    try:
        result = subprocess.run(["hc", "ls", "--json"], capture_output=True, text=True, timeout=10)
        if result.returncode:
            return tasks
        terminals = json.loads(result.stdout)["terminals"]
        live = {terminal.get(key) for terminal in terminals if terminal.get("state") not in ("dead", "closed", "exited")
                for key in ("name", "address")}
        for task in tasks:
            task["live"] = "yes" if task["terminal"] in live else "no"
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired):
        pass
    return [task for task in tasks if task["live"] != "no"]


def _print_plan(plan: dict, as_json: bool) -> None:
    if as_json:
        print(json.dumps(plan, ensure_ascii=False, sort_keys=True))
        return
    for row in plan["repos"]:
        print(f"REPO={row['repo']}" + (" UP_TO_DATE" if row.get("up_to_date") else ""))
        print(f"FROM={row['from']}\nTO={row['to']}")
        if row["recovery"]:
            print(f"RECOVERY={row['recovery']}")
        for change in row["changes"]:
            print(f"CHANGE={change['step']}\t{change['change']}")
        for reason in row["blocked"]:
            print(f"BLOCKED={reason}")
        for task in row["tasks"]:
            print(f"TASK={task['run']}\t{task['terminal']}\t{task['live']}")
        if row["tasks"]:
            print("迁移时这些标签页不要再写数据，迁完后重新启动 wait；unknown 表示终端存活状态未知。")
        print(f"BACKUP={row['backup']}")
    print(f"PLAN={plan['plan']}")


@contextmanager
def _locks(source: Path) -> Iterator[list[tuple[int, str]]]:
    streams = []
    held = []
    try:
        for directory, _, files in os.walk(source, followlinks=False):
            for name in sorted(files):
                if not name.endswith(".lock"):
                    continue
                path = Path(directory) / name
                if path.is_symlink():
                    raise Refused("REPO_BUSY", f"锁文件是符号链接：{path}")
                stream = path.open("rb")
                streams.append(stream)
                try:
                    fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError as error:
                    raise Refused("REPO_BUSY", f"锁被占用：{path}") from error
                held.append((stream.fileno(), path.relative_to(source).as_posix()))
        yield held
    finally:
        for stream in reversed(streams):
            stream.close()


def _check_open(old: Path, held: list[tuple[int, str]]) -> None:
    try:
        result = subprocess.run(["lsof", "-F", "pfn", "+D", str(old)], capture_output=True,
                                text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise Refused("REPO_BUSY", f"无法确认在途写入：{error}") from error
    if result.returncode not in (0, 1) or result.stderr:
        raise Refused("REPO_BUSY", f"lsof 检查失败：{result.stderr or result.stdout}")
    if not result.stdout:
        return
    if not result.stdout.endswith("\n"):
        raise Refused("REPO_BUSY", "lsof 没有返回完整的文件清单")
    allowed = {(str(os.getpid()), str(descriptor), str(old / relative)) for descriptor, relative in held}
    process, descriptor = "", ""
    opened = []
    seen = set()
    process_files = 0
    for line in result.stdout.splitlines():
        value = line[1:]
        if line.startswith("p"):
            if descriptor or (process and not process_files) or not value.isascii() or not value.isdecimal() or int(value) < 1:
                raise Refused("REPO_BUSY", "无法解析 lsof 的进程记录")
            process, process_files = value, 0
        elif line.startswith("f"):
            if not process or descriptor or not value:
                raise Refused("REPO_BUSY", "无法解析 lsof 的描述符记录")
            descriptor = value
        elif line.startswith("n"):
            record = (process, descriptor, value)
            if not process or not descriptor or not value or record in seen:
                raise Refused("REPO_BUSY", "无法解析 lsof 的文件记录")
            seen.add(record)
            process_files += 1
            if record not in allowed:
                opened.append(f"{process}:{descriptor}\t{value}")
            descriptor = ""
        else:
            raise Refused("REPO_BUSY", "无法解析 lsof 的文件清单")
    if descriptor or not process_files or not seen:
        raise Refused("REPO_BUSY", "无法解析 lsof 的文件清单")
    if opened:
        raise Refused("REPO_BUSY", "仍有打开的描述符：" + "；".join(opened))
    if seen != allowed:
        raise Refused("REPO_BUSY", "lsof 的文件清单缺少已持有的锁描述符")


def _rename(source: Path, target: Path) -> None:
    source.rename(target)


def _recover(repo: Path, recovery: str) -> None:
    root, old, shadow = (repo / name for name in (".cc-dispatch", ".cc-dispatch.old", ".cc-dispatch.migrating"))
    if recovery == "unfreeze":
        if _exists(root):
            raise Refused("MIGRATION_INTERRUPTED", "冻结期间出现新目录，需手动并回")
        _rename(old, root)
    if recovery == "cleanup":
        shutil.rmtree(old)
    if recovery in ("unfreeze", "discard") and shadow.exists():
        shutil.rmtree(shadow)


def _backup(repo: Path) -> Path:
    parent = hd_format.GLOBAL / "backups" / ("migrate-" + datetime.now().strftime("%Y%m%d-%H%M%S-%f"))
    parent.mkdir(parents=True, exist_ok=False)
    target = parent / f"{repo.name}-{hd_format.repo_key(repo)[:8]}"
    target.mkdir()
    return target


def _manifest(backup: Path, repo: Path, before: str, after: str, version: int, target: int,
              operation: str) -> None:
    value = {"repo": str(repo), "from": version, "to": target, "before": before,
             "after": after, "operation": operation}
    _write_json(backup / "manifest.json", value)
    if json.loads((backup / "manifest.json").read_text()) != value:
        raise OSError("manifest.json 写入校验失败")


def _switch(repo: Path, backup: Path, held: list[tuple[int, str]], before: str,
            expected: str | None = None) -> None:
    root, old, shadow = (repo / name for name in (".cc-dispatch", ".cc-dispatch.old", ".cc-dispatch.migrating"))
    _rename(root, old)
    _check_open(old, held)
    actual = hd_format.fingerprint(old)
    if actual != before:
        saved, frozen = _files(backup / ".cc-dispatch"), _files(old)
        changed = sorted(name for name in saved.keys() | frozen.keys() if saved.get(name) != frozen.get(name))
        raise Refused("REPO_BUSY", "备份后数据发生写入：" + "、".join(changed))
    if expected is not None and actual != expected:
        raise Refused("REPO_BUSY", "当前数据不等于 manifest 的迁移后指纹；需确认后使用 --force")
    if _exists(root):
        raise Refused("MIGRATION_INTERRUPTED", f"冻结期间出现新目录，需手动并回：{_files(root)}")
    _rename(shadow, root)


def _abort(repo: Path) -> None:
    root, old, shadow = (repo / name for name in (".cc-dispatch", ".cc-dispatch.old", ".cc-dispatch.migrating"))
    if old.exists():
        if _exists(root):
            raise Refused("MIGRATION_INTERRUPTED", f"原目录与新目录均已保留，需检查：{old}；{root}")
        _rename(old, root)
    if shadow.exists():
        shutil.rmtree(shadow)


def _finish(repo: Path, backup: Path, version: int, target: int, operation: str) -> None:
    try:
        shutil.rmtree(repo / ".cc-dispatch.old")
    except OSError as error:
        print(f"CLEANUP_PENDING={repo}\nBACKUP={backup}")
        raise Refused("MIGRATION_INTERRUPTED", f"已提交，旧目录清理未完成：{error}") from error
    print(f"{'RESTORED' if operation == 'restore' else 'MIGRATED'}={repo}\t{version}→{target}\nBACKUP={backup}")


def _migrate(repo: Path, row: dict, steps: list[ModuleType], repos: list[Path]) -> None:
    with hd_format.ops_lock(repo):
        source, _ = _layout(repo)
        with _locks(source) as held:
            contexts = _contexts(steps, repos)
            current = _row(repo, steps, contexts)
            if current["plan"] != row["plan"]:
                raise Refused("PLAN_CHANGED", "仓库的子计划已变化")
            if current["blocked"]:
                raise Refused(current["failure"], "；".join(current["blocked"]))
            _recover(repo, current["recovery"])
            if current["from"] == hd_format.LATEST or current.get("up_to_date"):
                print(f"REPO={repo} UP_TO_DATE")
                return
            root, shadow = repo / ".cc-dispatch", repo / ".cc-dispatch.migrating"
            backup = _backup(repo)
            try:
                _copy(root, backup / ".cc-dispatch")
                if hd_format.fingerprint(backup / ".cc-dispatch") != current["fingerprint"]:
                    raise Refused("REPO_BUSY", "复制备份期间数据发生写入")
                _copy(backup / ".cc-dispatch", shadow)
                _apply(shadow, steps, contexts, current["from"])
                after = hd_format.fingerprint(shadow)
                _manifest(backup, repo, current["fingerprint"], after, current["from"], hd_format.LATEST, "migrate")
                _switch(repo, backup, held, current["fingerprint"])
            except Exception:
                _abort(repo)
                raise
            _finish(repo, backup, current["from"], hd_format.LATEST, "migrate")


def _restore_plan(repo: Path, backup: Path, force: bool) -> dict:
    data = backup if backup.name == ".cc-dispatch" else backup / ".cc-dispatch"
    manifest = json.loads((data.parent / "manifest.json").read_text())
    if Path(manifest["repo"]).resolve() != repo:
        raise Refused("FAILED", "备份所属仓库与 --repo 不一致")
    if hd_format.fingerprint(data) != manifest["before"]:
        raise Refused("FAILED", "备份数据指纹与 manifest 不一致")
    source, recovery = _layout(repo)
    identity = {"repo": str(repo), "backup": str(data), "manifest": manifest,
                "fingerprint": hd_format.fingerprint(source), "force": force}
    row = {"repo": str(repo), "state": hd_format.state(repo)[0], "from": _version(source),
           "to": manifest["from"], "changes": [], "blocked": [], "tasks": [], "recovery": recovery,
           "backup": str(data.parent), "identity": identity, "plan": _digest(identity),
           "already_restored": identity["fingerprint"] == manifest["before"]}
    if not force and not row["already_restored"] and identity["fingerprint"] != manifest["after"]:
        row["blocked"].append("当前数据不等于 manifest 的迁移后指纹；需确认后使用 --force")
    return {"plan": row["plan"], "scope": [str(repo)], "repos": [row]}


def _restore(repo: Path, backup: Path, force: bool, plan: dict) -> None:
    with hd_format.ops_lock(repo):
        source, _ = _layout(repo)
        with _locks(source) as held:
            current = _restore_plan(repo, backup, force)
            if current["plan"] != plan["plan"]:
                raise Refused("PLAN_CHANGED", "恢复计划已变化")
            row = current["repos"][0]
            if row["blocked"]:
                raise Refused("REPO_BUSY", "；".join(row["blocked"]))
            _recover(repo, row["recovery"])
            if row["already_restored"]:
                print(f"RESTORED={repo}\t{row['from']}→{row['to']}\nBACKUP={row['backup']}")
                return
            shadow = repo / ".cc-dispatch.migrating"
            safety = _backup(repo)
            identity = row["identity"]
            before = identity["fingerprint"]
            try:
                _copy(Path(identity["backup"]), shadow)
                if hd_format.fingerprint(shadow) != identity["manifest"]["before"]:
                    raise Refused("PLAN_CHANGED", "复制期间恢复备份发生变化")
                _copy(repo / ".cc-dispatch", safety / ".cc-dispatch")
                if hd_format.fingerprint(safety / ".cc-dispatch") != before:
                    raise Refused("REPO_BUSY", "复制安全备份期间数据发生写入")
                after = hd_format.fingerprint(shadow)
                _manifest(safety, repo, before, after, row["from"], row["to"], "restore")
                _switch(repo, safety, held, before, None if force else identity["manifest"]["after"])
            except Exception:
                _abort(repo)
                raise
            _finish(repo, safety, row["from"], row["to"], "restore")


def command(args: Any) -> None:
    failures = []
    try:
        if args.migrate_cmd == "restore":
            repo = Path(args.repo).expanduser().resolve()
            backup = Path(args.backup).expanduser().resolve()
            plan = _restore_plan(repo, backup, args.force)
            if args.restore_cmd == "plan":
                _print_plan(plan, args.json)
                return
            if args.plan != plan["plan"]:
                raise Refused("PLAN_CHANGED", "恢复计划已变化，请重新预览")
            _restore(repo, backup, args.force, plan)
        else:
            repos = _repos(args.repo)
            plan, steps, _ = _plan(repos, preview=args.migrate_cmd == "plan")
            if args.migrate_cmd == "plan":
                for row in plan["repos"]:
                    if not row["blocked"] and not row.get("up_to_date"):
                        row["tasks"] = _tasks(Path(row["repo"]))
                _print_plan(plan, args.json)
                return
            if args.plan != plan["plan"]:
                raise Refused("PLAN_CHANGED", "迁移计划已变化，请重新预览")
            for row in plan["repos"]:
                try:
                    if row.get("up_to_date"):
                        print(f"REPO={row['repo']} UP_TO_DATE")
                    elif row["blocked"]:
                        raise Refused(row["failure"], "；".join(row["blocked"]))
                    else:
                        _migrate(Path(row["repo"]), row, steps, repos)
                except Exception as error:
                    code = ("REPO_BUSY" if isinstance(error, hd_format.Busy)
                            else error.code if isinstance(error, Refused) else "FAILED")
                    print(f"FAILED={row['repo']}\t{error}")
                    failures.append(code)
    except Exception as error:
        failures.append("REPO_BUSY" if isinstance(error, hd_format.Busy)
                        else error.code if isinstance(error, Refused) else "FAILED")
        print(str(error))
    if failures:
        print(f"FAILURE={failures[-1]}")
        raise SystemExit(3)


def register(sub: Any) -> dict:
    if sub is None:
        return {}
    parser = sub.add_parser("migrate", help="预览、执行或恢复仓库数据迁移")
    actions = parser.add_subparsers(dest="migrate_cmd", required=True)
    for action in ("plan", "run"):
        child = actions.add_parser(action)
        child.add_argument("--repo", action="append")
        if action == "plan":
            child.add_argument("--json", action="store_true")
        else:
            child.add_argument("--plan", required=True)
    restore = actions.add_parser("restore").add_subparsers(dest="restore_cmd", required=True)
    for action in ("plan", "run"):
        child = restore.add_parser(action)
        child.add_argument("--backup", required=True)
        child.add_argument("--repo", required=True)
        child.add_argument("--force", action="store_true")
        if action == "plan":
            child.add_argument("--json", action="store_true")
        else:
            child.add_argument("--plan", required=True)
    return {"migrate": command}
