"""Repository data versions and the shared lock for maintenance operations."""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import stat
import sys
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

GLOBAL = Path(os.environ.get("CC_DISPATCH_REPOS") or Path.home() / ".cc-dispatch" / "repos").parent
MIGRATIONS = Path(__file__).resolve().parent / "migrations"
LATEST: int = int((MIGRATIONS / "LATEST").read_text())
FORMAT_FILE = "format.json"


def state(repo: Path) -> tuple[str, int | None]:
    repo = Path(repo)
    root = repo / ".cc-dispatch"
    version = root / FORMAT_FILE
    try:
        for name in (".cc-dispatch.migrating", ".cc-dispatch.old"):
            marker = repo / name
            if marker.exists() or marker.is_symlink():
                return "INTERRUPTED", None
        if version.exists() or version.is_symlink():
            data = json.loads(version.read_text())
            number = data.get("format") if isinstance(data, dict) else None
            if type(number) is not int or number < 0:
                return "BAD", None
            if number < LATEST:
                return "OUTDATED", number
            if number > LATEST:
                return "NEWER", number
            return "CURRENT", number
        if not root.exists():
            return "NEW", None
        for name in ("topics", "messages", "handoffs"):
            folder = root / name
            if folder.exists() and any(folder.iterdir()):
                return "OUTDATED", 0
        for folder in root.iterdir():
            if folder.is_dir() and any((folder / name).exists() for name in ("state.json", "control.json", "agents")):
                return "OUTDATED", 0
    except (OSError, ValueError):
        return "BAD", None
    return "NEW", None


def write_latest(repo: Path) -> None:
    root = Path(repo) / ".cc-dispatch"
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=root, prefix=".format-", delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(f'{{"format":{LATEST}}}\n')
            stream.close()
            os.replace(temporary, root / FORMAT_FILE)
        finally:
            temporary.unlink(missing_ok=True)


def ensure_current(repo: Path) -> bool:
    status, _ = state(repo)
    if status == "NEW":
        write_latest(repo)
        return True
    return status == "CURRENT"


def is_current(repo: Path) -> bool:
    return state(repo)[0] in ("CURRENT", "NEW")


def require_current(repo: Path) -> None:
    status, number = state(repo)
    if status == "NEW":
        write_latest(repo)
        return
    if status == "CURRENT":
        return
    failures = {"OUTDATED": "DATA_OUTDATED", "NEWER": "DATA_FORMAT_NEWER",
                "BAD": "DATA_FORMAT_BAD", "INTERRUPTED": "MIGRATION_INTERRUPTED"}
    messages = {"OUTDATED": "仓库数据格式已落后，请先迁移再继续。", "NEWER": "仓库数据格式较新，请先更新 cc-dispatcher。",
                "BAD": "仓库数据版本文件损坏，请先检查 format.json。", "INTERRUPTED": "仓库迁移尚未完成，请先恢复或完成迁移。"}
    print(messages[status])
    print(f"REPO={Path(repo).resolve()}")
    print(f"FORMAT={number}")
    print(f"LATEST={LATEST}")
    print(f"FAILURE={failures[status]}")
    sys.exit(3)


def _fingerprint(root: Path, *, ignore_record: bool = False) -> str:
    root = Path(root)
    if not root.exists():
        return "absent"
    entries = []
    for directory, folders, files in os.walk(root, followlinks=False):
        parent = Path(directory)
        for name in folders + files:
            path = parent / name
            relative = path.relative_to(root).as_posix()
            if ignore_record and relative == ".cc-dispatcher":
                continue
            mode = path.lstat().st_mode
            if stat.S_ISLNK(mode):
                content = os.fsencode(os.readlink(path))
            elif stat.S_ISREG(mode):
                content = path.read_bytes()
            else:
                continue
            entries.append((relative, hashlib.sha256(content).hexdigest()))
    digest = hashlib.sha256()
    for relative, content_hash in sorted(entries):
        digest.update(os.fsencode(relative) + b"\0" + content_hash.encode("ascii") + b"\n")
    return digest.hexdigest()


def fingerprint(root: Path) -> str:
    return _fingerprint(root)


def mod_hash(root: Path) -> str:
    return _fingerprint(root, ignore_record=True)


def repo_key(repo: Path) -> str:
    return hashlib.sha256(str(Path(repo).resolve()).encode()).hexdigest()[:16]


class Busy(Exception):
    def __init__(self, path: Path):
        self.path = path
        super().__init__(str(path))


@contextmanager
def ops_lock(repo: Path, *, wait: bool = False) -> Iterator[None]:
    path = GLOBAL / "locks" / f"{repo_key(repo)}.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        except BlockingIOError as error:
            raise Busy(path) from error
        try:
            yield
        finally:
            fcntl.flock(stream, fcntl.LOCK_UN)
