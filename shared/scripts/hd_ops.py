"""Read-only checks of the installation and local maintenance resources."""
import argparse
import json
import os
import shlex
import shutil
import stat
import subprocess
from pathlib import Path
from typing import Any

import hd_format

ROOT = Path(__file__).resolve().parents[2]
BRIEF_FOOTER = "其他机器上的仓库请在那台机器的空间里检查，或在面板点提示行"


def _children(path: Path) -> list[Path]:
    try:
        return sorted(path.iterdir())
    except OSError:
        return []


def _read(path: Path) -> str:
    try:
        return path.read_text()
    except (OSError, UnicodeError):
        return ""


def _json(path: Path) -> Any:
    try:
        return json.loads(_read(path))
    except ValueError:
        return None


def _bytes(path: Path) -> int:
    try:
        mode = path.lstat().st_mode
        if stat.S_ISREG(mode) or stat.S_ISLNK(mode):
            return path.lstat().st_size
        if not stat.S_ISDIR(mode):
            return 0
    except OSError:
        return 0
    try:
        result = subprocess.run(["du", "-sk", str(path)], capture_output=True, text=True, timeout=10)
        if result.returncode == 0:
            kilobytes = int(result.stdout.split()[0])
            if kilobytes >= 0:
                return kilobytes * 1024
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        pass
    total = 0
    for directory, folders, files in os.walk(path, followlinks=False):
        for name in folders + files:
            try:
                entry = (Path(directory) / name).lstat()
                if stat.S_ISREG(entry.st_mode) or stat.S_ISLNK(entry.st_mode):
                    total += entry.st_size
            except OSError:
                continue
    return total


def _human_bytes(number: int) -> str:
    units = ("B", "KB", "MB", "GB", "TB", "PB")
    size = float(number)
    index = 0
    while size >= 1024 and index < len(units) - 1:
        size /= 1024
        index += 1
    return f"{size:.1f} {units[index]}"


def _directories(path: Path) -> list[Path]:
    return [entry for entry in _children(path) if not entry.is_symlink() and entry.is_dir()]


def _links() -> list[dict[str, str]]:
    home = Path.home()
    homes = [Path(os.environ.get("CLAUDE_SKILLS_DIR") or home / ".claude" / "skills")]
    codex = os.environ.get("CODEX_SKILLS_HOMES")
    codex_homes = [Path(part) for part in codex.split()] if codex else [home / ".codex", home / ".codex-api"]
    homes.extend(path / "skills" for path in codex_homes if path.is_dir())
    agy = os.environ.get("AGY_SKILLS_DIR")
    if agy or (home / ".gemini").is_dir() or shutil.which("agy"):
        homes.append(Path(agy) if agy else home / ".gemini" / "config" / "skills")
    skills = [path for path in _directories(ROOT / "skills") if path.name.startswith("cc-herdr-dispatch-")]
    links = []
    for directory in dict.fromkeys(homes):
        for skill in skills:
            link = directory / skill.name
            status = "missing"
            if link.exists() or link.is_symlink():
                try:
                    status = "ok" if link.is_symlink() and link.resolve() == skill.resolve() else "foreign"
                except (OSError, RuntimeError):
                    status = "foreign"
            links.append({"home": str(directory), "skill": skill.name, "status": status})
    return links


def _hook() -> dict[str, str]:
    settings = _json(Path.home() / ".claude" / "settings.json")
    hooks = settings.get("hooks") if isinstance(settings, dict) else None
    groups = hooks.get("PostToolUse") if isinstance(hooks, dict) else None
    expected = (ROOT / "shared" / "scripts" / "hd_usage.py").resolve()
    paths = []
    for group in groups if isinstance(groups, list) else []:
        entries = group.get("hooks") if isinstance(group, dict) else None
        for hook in entries if isinstance(entries, list) else []:
            command = hook.get("command") if isinstance(hook, dict) else None
            if not isinstance(command, str) or hook.get("type", "command") != "command":
                continue
            try:
                words = shlex.split(command)
            except ValueError:
                if "hd_usage.py" in command:
                    return {"status": "stale", "path": command}
                continue
            for index, word in enumerate(words[:-1]):
                if Path(word).name == "hd_usage.py" and words[index + 1] == "hook":
                    paths.append(Path(os.path.expandvars(word)).expanduser())
    for path in paths:
        try:
            if path.resolve() == expected:
                continue
        except (OSError, RuntimeError):
            pass
        return {"status": "stale", "path": str(path)}
    return {"status": "ok" if paths else "missing", "path": str(paths[0]) if paths else ""}


def _commit() -> str:
    try:
        result = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True,
                                text=True, timeout=5, env=dict(os.environ, GIT_OPTIONAL_LOCKS="0"))
        return result.stdout.strip() if result.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return ""


def _panel() -> dict[str, str]:
    app = Path(os.environ.get("HERDR_APP_HOME") or Path.home() / ".config" / "herdr-app")
    panel = app / "mods" / "cc-dispatch"
    result = {"status": "missing", "commit": "", "hash": ""}
    if not panel.is_dir():
        return result
    result["status"] = "unknown"
    record = _json(panel / ".cc-dispatcher")
    if not isinstance(record, dict):
        return result
    for key in ("commit", "hash"):
        if isinstance(record.get(key), str):
            result[key] = record[key]
    if (not isinstance(record.get("source"), str) or not result["commit"] or not result["hash"]
            or type(record.get("dirty")) is not bool):
        return result
    try:
        source = Path(record["source"]).expanduser().resolve()
        latest_hash = hd_format.mod_hash(ROOT / "herdr" / "cc-dispatch" / "mods" / "cc-dispatch")
        installed_hash = hd_format.mod_hash(panel)
    except (OSError, RuntimeError):
        return result
    commit = _commit()
    if (source != ROOT.resolve() or result["hash"] != latest_hash or result["hash"] != installed_hash
            or (commit and result["commit"] != commit)):
        result["status"] = "stale"
    elif commit:
        result["status"] = "ok"
    return result


def _runs(root: Path) -> int:
    count = 0
    for run in _directories(root):
        if run.name in ("topics", "messages", "handoffs") or run.name.startswith("."):
            continue
        metas = [path / "meta.json" for path in _directories(run / "agents") if (path / "meta.json").is_file()]
        if not metas:
            count += int((run / "state.json").is_file())
        else:
            for path in metas:
                meta = _json(path)
                if not isinstance(meta, dict) or not meta.get("tidied") or meta.get("tidy_failed"):
                    count += 1
                    break
    return count


def _repo(repo: Path) -> dict[str, Any]:
    root = repo / ".cc-dispatch"
    worktrees = repo.parent / ".cc-dispatch-wt" / repo.name
    status, number = hd_format.state(repo) if repo.is_dir() else ("GONE", None)
    return {"repo": str(repo), "state": status, "format": number, "latest": hd_format.LATEST,
            "runs": _runs(root), "worktrees": len(_directories(worktrees)),
            "bytes": {"data": _bytes(root), "worktrees": _bytes(worktrees)}}


def _machine() -> dict[str, Any]:
    home = Path.home()
    patterns = ((hd_format.GLOBAL, "backup-", "legacy"),
                (home / ".cc-dispatch-backup", "", "legacy-dir"),
                (hd_format.GLOBAL / "backups", "migrate-", "migrate"),
                (home / ".claude", "settings.json.bak-cc-dispatch-", "settings"))
    backups = []
    for directory, prefix, kind in patterns:
        for path in _children(directory):
            if not path.name.startswith(prefix):
                continue
            try:
                modified = path.lstat().st_mtime
            except OSError:
                continue
            backups.append({"path": str(path), "kind": kind, "mtime": modified, "bytes": _bytes(path)})
    temporary = Path(os.environ.get("CC_HD_HOME", "/tmp/cc-dispatch"))
    return {"backups": backups, "temp": {"path": str(temporary), "dirs": len(_directories(temporary))}}


def _todo(report: dict[str, Any]) -> list[str]:
    todo = []
    links: dict[tuple[str, str], list[str]] = {}
    for link in report["install"]["links"]:
        if link["status"] != "ok":
            links.setdefault((link["home"], link["status"]), []).append(link["skill"])
    for (home, status), skills in links.items():
        action = "补齐 skill 链接" if status == "missing" else "修正指向其他位置的 skill 链接"
        todo.append(f"{action}：{home}（{', '.join(skills)}）")
    hook = report["install"]["hook"]
    if hook["status"] == "missing":
        todo.append("安装全局 hook：~/.claude/settings.json 缺少 hd_usage.py hook")
    elif hook["status"] == "stale":
        todo.append(f"更新全局 hook：{hook['path']} 指向旧路径")
    panel = report["install"]["panel"]
    panel_actions = {"missing": "安装面板副本", "stale": "更新过时的面板副本", "unknown": "重新安装面板副本以确认版本"}
    if panel["status"] in panel_actions:
        todo.append(panel_actions[panel["status"]])
    actions = {"GONE": "移除已不存在的仓库登记", "INTERRUPTED": "恢复或完成中断的迁移",
               "OUTDATED": "迁移落后的仓库数据", "BAD": "检查损坏的数据版本文件",
               "NEWER": "更新 cc-dispatcher 以读取较新的仓库数据"}
    for repo in report["repos"]:
        if repo["state"] in actions:
            todo.append(f"{actions[repo['state']]}：{repo['repo']}")
        if repo["runs"]:
            todo.append(f"检查未整理的运行：{repo['repo']}（{repo['runs']} 个）")
        if repo["worktrees"]:
            todo.append(f"检查遗留 worktree：{repo['repo']}（{repo['worktrees']} 个，{_human_bytes(repo['bytes']['worktrees'])}）")
    for backup in report["machine"]["backups"]:
        label = "迁移恢复备份" if backup["kind"] == "migrate" else "旧备份"
        todo.append(f"确认是否清理{label}：{backup['path']}（{_human_bytes(backup['bytes'])}）")
    return todo


def cmd_check(args: argparse.Namespace) -> int:
    registry = Path(os.environ.get("CC_DISPATCH_REPOS") or hd_format.GLOBAL / "repos")
    names = args.repo if args.repo is not None else _read(registry).splitlines()
    repos = list(dict.fromkeys(Path(name.strip()).expanduser().resolve() for name in names if name.strip()))
    report: dict[str, Any] = {"install": {"links": _links(), "hook": _hook(), "panel": _panel()},
                              "repos": [_repo(repo) for repo in repos], "machine": _machine()}
    report["todo"] = _todo(report)
    if args.json:
        print(json.dumps(report, ensure_ascii=False))
        return 0
    if not args.brief:
        for link in report["install"]["links"]:
            print(f"skill 链接：{link['home']}/{link['skill']} STATUS={link['status']}")
        hook = report["install"]["hook"]
        panel = report["install"]["panel"]
        print(f"全局 hook：STATUS={hook['status']} PATH={hook['path']}")
        print(f"面板副本：STATUS={panel['status']} COMMIT={panel['commit']} HASH={panel['hash']}")
        for repo in report["repos"]:
            print(f"仓库：{repo['repo']} STATE={repo['state']} FORMAT={repo['format']} LATEST={repo['latest']} "
                  f"未整理运行={repo['runs']} worktree={repo['worktrees']} "
                  f"数据={repo['bytes']['data']} 字节 worktree占用={repo['bytes']['worktrees']} 字节")
        for backup in report["machine"]["backups"]:
            print(f"备份：{backup['path']} KIND={backup['kind']} MTIME={backup['mtime']} 占用={backup['bytes']} 字节")
        temporary = report["machine"]["temp"]
        print(f"临时目录：{temporary['path']} 目录数={temporary['dirs']}")
    print("\n".join(report["todo"]) if report["todo"] else "cc-dispatcher 状态正常")
    print(BRIEF_FOOTER)
    return 0


def register(sub) -> dict:
    check = sub.add_parser("check", help="只读检查本机安装、仓库数据与遗留资源")
    check.add_argument("--repo", action="append", metavar="PATH", help="只检查给定仓库；可重复")
    check.add_argument("--brief", action="store_true", help="每行打印一条中文待办")
    check.add_argument("--json", action="store_true", help="输出 JSON 体检报告")
    return {"check": cmd_check}
