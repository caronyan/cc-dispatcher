"""Where dispatch keeps a Topic: its record (topic.json), its backlog and the locks that serialise writers.

hd_dispatch.py reaches Topic data only through a Store. LocalFiles is the one implementation: JSON files
under <repo>/.cc-dispatch/topics/<id>/, written by replace so a reader never sees half a file, and flock
locks kept beside the folders (removing a Topic folder cannot replace a lock someone holds). Locks are
reentrant within a process, so code holding a Topic's lock may load and save it again.
"""
import fcntl
import json
import os
import re
import threading
from contextlib import contextmanager
from pathlib import Path

EMPTY_BACKLOG = {"next_item": 1, "items": []}
_LOCKS: dict = {}


class BadId(ValueError):
    """A Topic id that cannot name a folder."""


def read_json(path: Path, default):
    try:
        v = json.loads(path.read_text())
        return v if isinstance(v, type(default)) else default
    except (OSError, ValueError):
        return default


def write_json(path: Path, value):
    tmp = path.with_name(path.name + f".{os.getpid()}")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")
    os.replace(tmp, path)


@contextmanager
def file_lock(path: Path):
    key = (os.getpid(), str(path))
    lock = _LOCKS.setdefault(key, {"mutex": threading.RLock(), "depth": 0})
    with lock["mutex"]:
        if not lock["depth"]:
            path.parent.mkdir(parents=True, exist_ok=True)
            stream = path.open("a")
            try:
                fcntl.flock(stream, fcntl.LOCK_EX)
            except BaseException:
                stream.close()
                raise
            lock["stream"] = stream
        lock["depth"] += 1
        try:
            yield
        finally:
            lock["depth"] -= 1
            if not lock["depth"]:
                stream = lock.pop("stream")
                try:
                    fcntl.flock(stream, fcntl.LOCK_UN)
                finally:
                    stream.close()


class LocalFiles:
    """The Store kept in the repository's .cc-dispatch folder."""

    def topics(self, repo) -> Path:
        return Path(repo).resolve() / ".cc-dispatch" / "topics"

    def folder(self, repo, tid) -> Path:
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]*", tid):
            raise BadId(tid)
        return self.topics(repo) / tid

    def lock(self, repo, tid):
        return file_lock(self.folder(repo, tid).parent / f".{tid}.lock")

    def depends_lock(self, repo):
        """Taken before any Topic lock by every dependency edit; Topic locks are named .<id>.lock, so no clash."""
        return file_lock(self.topics(repo) / "_depends.lock")

    def read_topic(self, repo, tid) -> dict:
        """The Topic record, or {} when there is none."""
        with self.lock(repo, tid):
            return read_json(self.folder(repo, tid) / "topic.json", {})

    def write_topic(self, repo, tid, data):
        with self.lock(repo, tid):
            folder = self.folder(repo, tid)
            folder.mkdir(parents=True, exist_ok=True)
            write_json(folder / "topic.json", data)

    def read_backlog(self, repo, tid) -> dict:
        with self.lock(repo, tid):
            return read_json(self.folder(repo, tid) / "backlog.json", json.loads(json.dumps(EMPTY_BACKLOG)))

    def write_backlog(self, repo, tid, data):
        with self.lock(repo, tid):
            write_json(self.folder(repo, tid) / "backlog.json", data)
