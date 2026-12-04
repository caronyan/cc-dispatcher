"""Preview and remove native agent sessions, and check whether branches were merged."""
from contextlib import closing
import fcntl
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile


def _check_session(agent, sid):
    if agent not in ("claude", "codex", "agy"):
        raise ValueError(f"unknown agent: {agent}")
    if sid and (not isinstance(sid, str) or sid in (".", "..")
                or any(c in sid for c in ("/", "\\", "\0"))):
        raise ValueError("session id must be a single path component")


def _root(env, key, default):
    if env.get(key):
        return Path(env[key])
    return Path(env["HOME"]) / default if env.get("HOME") else None


def _glob(root, pattern, failed):
    if root is None:
        return []
    try:
        return sorted(root.glob(pattern))
    except OSError as error:
        failed.append((str(root), str(error)))
        return []


def _codex_homes(env, failed):
    candidates = [Path(env["CODEX_HOME"])] if env.get("CODEX_HOME") else []
    if env.get("HOME"):
        candidates += _glob(Path(env["HOME"]), ".codex*", failed)
    homes, seen = [], set()
    for home in candidates:
        try:
            real = home.resolve()
            if home.is_dir() and real not in seen:
                homes.append(home)
                seen.add(real)
        except (OSError, RuntimeError) as error:
            failed.append((str(home), str(error)))
    return homes


def _quote(name):
    return '"' + name.replace('"', '""') + '"'


def _connect(db, mode):
    con = sqlite3.connect(db.absolute().as_uri() + f"?mode={mode}", uri=True, timeout=5)
    try:
        con.execute("PRAGMA busy_timeout = 5000")
    except sqlite3.Error:
        con.close()
        raise
    return con


def _columns(con, table):
    return [row[1] for row in con.execute(f"PRAGMA table_info({_quote(table)})")]


def _rollouts(db, sid, failed):
    try:
        with closing(_connect(db, "ro")) as con:
            if not {"id", "rollout_path"}.issubset(_columns(con, "threads")):
                return []
            paths = []
            for (value,) in con.execute("SELECT rollout_path FROM threads WHERE id = ?", (sid,)):
                if value:
                    path = Path(value)
                    paths.append(path if path.is_absolute() else db.parent / path)
            return paths
    except (OSError, ValueError, sqlite3.Error) as error:
        failed.append((str(db), str(error)))
        return []


def _targets(agent, sid, env):
    paths, databases, indexes, failed = [], [], [], []
    if agent == "claude":
        root = _root(env, "CLAUDE_CONFIG_DIR", ".claude")
        projects = root / "projects" if root is not None else None
        tmp = Path(env.get("CC_HD_CLAUDE_TMP") or f"/tmp/claude-{os.getuid()}")
        for project in _glob(projects, "*", failed):
            if project.is_dir():
                paths += [project / f"{sid}.jsonl", project / sid]
        for project in _glob(tmp, "*", failed):
            if project.is_dir():
                paths.append(project / sid)
    elif agent == "codex":
        for home in _codex_homes(env, failed):
            state = _glob(home, "state_*.sqlite", failed)
            databases += state + _glob(home, "thread_history_*.sqlite", failed)
            for db in state:
                paths += _rollouts(db, sid, failed)
            for folder in ("sessions", "archived_sessions"):
                for path in _glob(home / folder, "**/rollout-*.jsonl*", failed):
                    if sid in path.name and path.name.endswith((".jsonl", ".jsonl.zst")):
                        paths.append(path)
            indexes.append(home / "session_index.jsonl")
    else:
        root = _root(env, "CC_HD_AGY_HOME", ".gemini/antigravity-cli")
        if root is not None:
            paths += [root / "conversations" / f"{sid}.db{suffix}" for suffix in ("", "-wal", "-shm")]
            paths += [root / "brain" / sid, root / "annotations" / f"{sid}.pbtxt",
                      root / "implicit" / f"{sid}.pb", root / "presence" / f"{sid}.lock"]
    return sorted(set(paths)), sorted(set(databases)), sorted(set(indexes)), failed


def _index_lines(data, sid):
    kept, matched = [], False
    for line in data.splitlines(keepends=True):
        try:
            row = json.loads(line)
        except (ValueError, UnicodeError):
            row = None
        if isinstance(row, dict) and row.get("id") == sid:
            matched = True
        else:
            kept.append(line)
    return b"".join(kept), matched


def session_files(agent, sid, *, env=os.environ) -> list[Path]:
    """Existing files/directories to remove, including indexes with matching rows.

    Database files and index locks stay in place; database row deletion is reported
    separately by delete_session. An index in this list is rewritten, not removed.
    """
    _check_session(agent, sid)
    if not sid:
        return []
    paths, _, indexes, _ = _targets(agent, sid, env)
    found = {path for path in paths if path.exists() or path.is_symlink()}
    for index in indexes:
        try:
            if _index_lines(index.read_bytes(), sid)[1]:
                found.add(index)
        except OSError:
            pass
    return sorted(found)


def _delete_path(path, result):
    try:
        if path.is_symlink() or not path.is_dir():
            path.unlink()
        else:
            shutil.rmtree(path)
        result["deleted"].append(str(path))
    except FileNotFoundError:
        result["missing"].append(str(path))
    except OSError as error:
        result["failed"].append((str(path), str(error)))


def _delete_rows(db, sid, result):
    try:
        with closing(_connect(db, "rw")) as con:
            with con:
                con.execute("BEGIN IMMEDIATE")
                tables = [row[0] for row in con.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")]
                changed = 0
                # Remove references before the parent thread, within one transaction.
                for table in sorted(tables, key=lambda name: (name == "threads", name)):
                    columns = _columns(con, table)
                    keys = (["id"] if "id" in columns else []) if table == "threads" else [
                        name for name in columns if "thread" in name.lower()]
                    if not keys:
                        continue
                    where = " OR ".join(f"{_quote(name)} = ?" for name in keys)
                    changed += con.execute(
                        f"DELETE FROM {_quote(table)} WHERE {where}", (sid,) * len(keys)).rowcount
            result["deleted" if changed else "missing"].append(str(db))
    except FileNotFoundError:
        result["missing"].append(str(db))
    except (OSError, sqlite3.Error) as error:
        result["failed"].append((str(db), str(error)))


def _rewrite_index(index, sid, result):
    temporary = None
    try:
        if not index.exists():
            result["missing"].append(str(index))
            return
        # Keep the lock inode: replacing it could let a concurrent writer bypass us.
        with index.with_name(index.name + ".lock").open("a+b") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            data, matched = _index_lines(index.read_bytes(), sid)
            if not matched:
                result["missing"].append(str(index))
                return
            with tempfile.NamedTemporaryFile(dir=index.parent, prefix=f".{index.name}.", delete=False) as out:
                temporary = Path(out.name)
                os.fchmod(out.fileno(), index.stat().st_mode & 0o777)
                out.write(data)
                out.flush()
                os.fsync(out.fileno())
            os.replace(temporary, index)
            result["deleted"].append(str(index))
    except FileNotFoundError:
        result["missing"].append(str(index))
    except OSError as error:
        result["failed"].append((str(index), str(error)))
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError as error:
                result["failed"].append((str(temporary), str(error)))


def delete_session(agent, sid, *, env=os.environ) -> dict:
    """Remove a session, returning string paths in deleted/missing and (path, reason) in failed.

    A changed database/index is listed in deleted; neither shared file is removed.
    Every database is transactional, and failure leaves other cleanup work running.
    """
    _check_session(agent, sid)
    result = {"deleted": [], "missing": [], "failed": []}
    if not sid:
        return result
    paths, databases, indexes, failed = _targets(agent, sid, env)
    result["failed"] += failed
    for path in paths:
        _delete_path(path, result)
    unreadable = {path for path, _ in failed}
    for db in databases:
        if str(db) not in unreadable:
            _delete_rows(db, sid, result)
    for index in indexes:
        _rewrite_index(index, sid, result)
    return result


def branch_merged(repo, branch, base) -> bool:
    """Whether the branch is an ancestor of base, or merging it leaves base's tree intact."""
    def git(*args):
        return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)

    try:
        commits = []
        for ref in (branch, base):
            commit = git("rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}")
            if commit.returncode:
                return False
            commits.append(commit.stdout.strip())
        branch_commit, base_commit = commits
        ancestor = git("merge-base", "--is-ancestor", branch_commit, base_commit)
        if ancestor.returncode == 0:
            return True
        if ancestor.returncode != 1:
            return False
        merged = git("merge-tree", "--write-tree", base_commit, branch_commit)
        if merged.returncode:
            return False
        tree = git("rev-parse", f"{base_commit}^{{tree}}")
        return tree.returncode == 0 and merged.stdout.splitlines()[:1] == [tree.stdout.strip()]
    except OSError:
        return False
