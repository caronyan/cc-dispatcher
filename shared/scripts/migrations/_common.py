"""永久迁移共用的文件操作；此文件与步骤一起纳入 SUMS。"""
import json
import os
import tempfile
from pathlib import Path
from typing import Any


class Blocked(Exception):
    """副本含有必须先由用户处理的状态。"""


def inside(root: Path, path: Path) -> Path:
    if not path.resolve().is_relative_to(root.resolve()):
        raise Blocked(f"{path.relative_to(root)}：符号链接指向迁移目录之外")
    return path


def paths(root: Path, pattern: str) -> list[Path]:
    return [inside(root, path) for path in sorted(root.glob(pattern))]


def read_json(path: Path, default: Any = None) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            stream.write(json.dumps(value, ensure_ascii=False, indent=2) + "\n")
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def run_dirs(root: Path) -> list[Path]:
    runs = []
    for path in paths(root, "*"):
        if not path.is_dir() or path.name in ("topics", "messages", "handoffs"):
            continue
        if any(inside(root, path / name).exists() for name in ("state.json", "control.json", "agents")):
            runs.append(path)
    return runs


def save(root: Path, path: Path, value: Any, changes: list[str], description: str) -> None:
    inside(root, path)
    if path.exists() and read_json(path) == value:
        return
    write_json(path, value)
    changes.append(f"{path.relative_to(root).as_posix()}：{description}")
