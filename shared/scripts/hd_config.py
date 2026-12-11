"""The dispatch table, config/dispatch.json: who coordinates each kind of Task, whether it starts by itself,
which agent each role goes to (with its model and effort) and its fallback, the next kinds to suggest, and
the global cap on running helpers. Read afresh on every use; $CC_HD_TABLE points elsewhere (tests)."""
from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

TABLE = Path(__file__).resolve().parents[2] / "config" / "dispatch.json"
KINDS = ("research", "design", "review", "dev", "fix", "test", "report", "retro")
AGENTS = ("codex", "claude", "agy")
OWNERS = ("claude",)  # herdr's main agent; the field waits for owners by tier
EFFORTS = ("low", "medium", "high", "xhigh", "max")
GATES = ("auto", "ask")
# Points inside a Task that stop for the person when set to ask, beside the start gate (`gate`): the plan a
# design Task adopts, and merging a dev Task's work into its base branch.
POINTS = {"design": ("pick",), "dev": ("merge",)}
FALLBACKS = (*AGENTS, "skip", "ask")


class TableError(Exception):
    """The table is malformed, or has no such kind or role; the message says what to fix."""


@dataclass
class Choice:
    agent: str
    model: str
    effort: str
    fallback: str  # an agent, "skip" or "ask"


def path() -> Path:
    return Path(os.environ.get("CC_HD_TABLE") or TABLE)


def claude_skill_keys(skills_dir: Path | None = None) -> list[str]:
    root = skills_dir if skills_dir is not None else Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "skills"
    keys: set[str] = set()

    def scan(directory: Path, parts: tuple[str, ...], ancestors: set[Path]) -> None:
        try:
            resolved = directory.resolve()
            if resolved in ancestors or not directory.is_dir():
                return
            entries = list(directory.iterdir())
            if parts and (directory / "SKILL.md").is_file():
                keys.add("__".join(parts))
                return
            for entry in entries:
                if entry.name.startswith(".") or (not parts and entry.name.startswith("cc-herdr-dispatch-")):
                    continue
                scan(entry, (*parts, entry.name), ancestors | {resolved})
        except (OSError, RuntimeError):
            return

    scan(root, (), set())
    return sorted(keys)


def claude_main_settings(path: Path | None = None) -> Path:
    target = (path if path is not None else Path(os.environ.get("CC_HD_MAIN_SETTINGS")
              or Path.home() / ".cc-dispatch" / "claude-main-settings.json")).expanduser().absolute()
    target.parent.mkdir(parents=True, exist_ok=True)
    settings = {"skillOverrides": {key: "name-only" for key in claude_skill_keys()}}
    descriptor, name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=target.parent)
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(settings, stream, ensure_ascii=False)
            stream.write("\n")
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)
    return target


def claude_argv() -> list[str]:
    return ["claude", "--settings", str(claude_main_settings())]


def problems(t: Any) -> list[str]:
    """Everything wrong with a table, as lines naming the field and the fix; [] when it is sound."""
    if not isinstance(t, dict):
        return ["the table must be a JSON object"]
    out: list[str] = []
    workers = (t.get("limits") or {}).get("workers") if isinstance(t.get("limits"), dict) else None
    if not isinstance(workers, int) or isinstance(workers, bool) or workers < 1:
        out.append("limits.workers must be a whole number of at least 1")
    agents = t.get("agents")
    if not isinstance(agents, dict) or set(agents) != set(AGENTS):
        out.append(f"agents must list exactly {', '.join(AGENTS)}")
        agents = {}
    for name, a in agents.items():
        if not isinstance(a, dict) or not isinstance(a.get("model"), str) or not a["model"]:
            out.append(f"agents.{name}.model must be a model name")
        if not isinstance(a, dict) or a.get("effort") not in EFFORTS:
            out.append(f"agents.{name}.effort must be one of {', '.join(EFFORTS)}")
    topic = t.get("topic")
    if not isinstance(topic, dict) or topic.get("owner") not in OWNERS:
        out.append(f"topic.owner must be one of {', '.join(OWNERS)}")
    tasks = t.get("tasks")
    if not isinstance(tasks, dict) or set(tasks) != set(KINDS):
        out.append(f"tasks must have exactly the kinds {', '.join(KINDS)}")
    if not isinstance(tasks, dict):
        tasks = {}
    for kind, spec in tasks.items():
        at = f"tasks.{kind}"
        if not isinstance(spec, dict):
            out.append(f"{at} must be an object")
            continue
        if spec.get("owner") not in OWNERS:
            out.append(f"{at}.owner must be one of {', '.join(OWNERS)}")
        if spec.get("gate") not in GATES:
            out.append(f"{at}.gate must be auto or ask")
        for point in POINTS.get(kind, ()):
            if spec.get(point) not in GATES:
                out.append(f"{at}.{point} must be auto or ask")
        roles = spec.get("roles")
        if not isinstance(roles, dict) or not roles:
            out.append(f"{at}.roles must name at least one role")
            roles = {}
        for role, r in roles.items():
            where = f"{at}.roles.{role}"
            if not isinstance(r, dict) or r.get("agent") not in AGENTS:
                out.append(f"{where}.agent must be one of {', '.join(AGENTS)}")
                continue
            if r.get("fallback") not in FALLBACKS or r.get("fallback") == r["agent"]:
                out.append(f"{where}.fallback must be another agent, skip or ask")
            if "effort" in r and r["effort"] not in EFFORTS:
                out.append(f"{where}.effort must be one of {', '.join(EFFORTS)}")
            if "model" in r and (not isinstance(r["model"], str) or not r["model"]):
                out.append(f"{where}.model must be a model name")
        nxt = spec.get("next")
        if not isinstance(nxt, list) or any(not isinstance(n, dict) or n.get("kind") not in KINDS
                                            or not isinstance(n.get("why"), str) or not n["why"] for n in nxt):
            out.append(f"{at}.next must be a list of {{kind, why}} with a known kind and a reason")
    return out


def dumps(t: Any) -> str:
    """The table as the file keeps it: two-space indent, with each role and each next step on one line."""
    def put(v: Any, depth: int, inline: bool) -> str:
        if isinstance(v, dict) and v and not (inline and all(not isinstance(x, (dict, list)) for x in v.values())):
            pad = "  " * (depth + 1)
            items = [f"{pad}{json.dumps(k, ensure_ascii=False)}: {put(x, depth + 1, depth + 1 >= 3)}" for k, x in v.items()]
            return "{\n" + ",\n".join(items) + "\n" + "  " * depth + "}"
        if isinstance(v, list) and v:
            pad = "  " * (depth + 1)
            return "[\n" + ",\n".join(pad + put(x, depth + 1, True) for x in v) + "\n" + "  " * depth + "]"
        if isinstance(v, dict):
            return "{" + ", ".join(f"{json.dumps(k, ensure_ascii=False)}: {json.dumps(x, ensure_ascii=False)}"
                                   for k, x in v.items()) + "}" if v else "{}"
        return json.dumps(v, ensure_ascii=False)
    return put(t, 0, False) + "\n"


def load() -> dict[str, Any]:
    p = path()
    try:
        t = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise TableError(f"cannot read the dispatch table {p}: {e}") from None
    bad = problems(t)
    if bad:
        raise TableError(f"the dispatch table {p} is malformed: " + "; ".join(bad))
    table: dict[str, Any] = t
    return table


def roles(kind: str, table: dict[str, Any] | None = None) -> dict[str, Any]:
    t = table or load()
    if kind not in t["tasks"]:
        raise TableError(f"no Task kind {kind} in the dispatch table; kinds: {', '.join(KINDS)}")
    r: dict[str, Any] = t["tasks"][kind]["roles"]
    return r


def defaults(agent: str, table: dict[str, Any] | None = None) -> Choice:
    """An agent on its own default model and effort, with no fallback."""
    t = table or load()
    a = t["agents"][agent]
    return Choice(agent, a["model"], a["effort"], "ask")


def route(kind: str, role: str, table: dict[str, Any] | None = None) -> Choice:
    """The agent a role of a kind of Task goes to, its model and effort (the role's own, else the agent's
    default) and its fallback."""
    t = table or load()
    rs = roles(kind, t)
    if role not in rs:
        raise TableError(f"{kind} Tasks have no role {role}; roles: {', '.join(rs)} (config/dispatch.json)")
    r = rs[role]
    d = defaults(r["agent"], t)
    return Choice(r["agent"], r.get("model", d.model), r.get("effort", d.effort), r["fallback"])


def gate(kind: str, point: str = "start", table: dict[str, Any] | None = None) -> str:
    """auto or ask: whether a kind of Task starts, or passes one of its POINTS, without asking the person."""
    t = table or load()
    if kind not in t["tasks"]:
        raise TableError(f"no Task kind {kind} in the dispatch table; kinds: {', '.join(KINDS)}")
    if point != "start" and point not in POINTS.get(kind, ()):
        known = ", ".join(["start", *POINTS.get(kind, ())])
        raise TableError(f"{kind} Tasks have no gate {point}; gates: {known}")
    g: str = t["tasks"][kind]["gate" if point == "start" else point]
    return g


def limit(table: dict[str, Any] | None = None) -> int:
    n: int = (table or load())["limits"]["workers"]
    return n
