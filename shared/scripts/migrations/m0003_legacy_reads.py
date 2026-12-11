"""将原先读时补齐的数据永久写入副本，保持待决项的编号和回答关联。"""
import json
import re
from pathlib import Path

from migrations._common import inside, paths, read_json, run_dirs, save

FROM = 2
TITLE = "规范待决项、历史运行归属、细化回执与调用元数据"
KINDS = ("research", "design", "review", "dev", "fix", "test", "report", "retro")
EMPTY_OWNER = {"terminal": None, "agent": None, "session": None, "space": None, "cwd": None}
META_DEFAULTS: dict = {
    "card": None, "mode": "", "effort": "", "round": 1, "address": None, "parent": None,
    "session": None, "space": None, "claude_cwd": None, "dispatcher_agent": None, "mains": [],
    "title": "", "dir": "", "workdir": "", "report": "", "schema": "", "started_at": 0,
    "hd": None, "agent": "codex", "claude_sessions": [], "tidied": None, "acked": None,
    "role": None, "model": None, "fallback": None, "open": False, "failure": None,
    "tidy_failed": None,
}


def pending_map(value) -> dict:
    if isinstance(value, dict):
        return value

    def head(text: str) -> str:
        return text.strip().split("\n")[0].strip()[:80]

    if isinstance(value, str):
        return {head(value): value} if head(value) else {}
    result: dict = {}
    for index, item in enumerate(value if isinstance(value, list) else []):
        if item is None or item == "":
            continue
        obj = item if isinstance(item, dict) else None
        words = next((obj[key] for key in ("question", "title", "text", "decision")
                      if obj.get(key) is not None), None) if obj else item
        key = obj.get("id") if obj and obj.get("id") is not None else (obj.get("key") if obj else None)
        if isinstance(key, (str, int, float)) and not isinstance(key, bool):
            key = str(key)
        else:
            key = (head(words) if isinstance(words, str) else "") or str(index + 1)
        while key in result:
            key += f"·{index + 1}"
        result[key] = item if isinstance(item, str) else json.dumps(item, ensure_ascii=False)
    return result


def parked_for_user(card: dict) -> bool:
    reason = card.get("parked_why")
    if reason in ("user", "superseded", "dropped"):
        return reason == "user"
    return not re.search(r"supersed|replaced by|取代|替代|dropped|abandon|不做|放弃",
                         f"{card.get('note') or ''} {card.get('result') or ''}", re.I)


def migrate_pending(root: Path, run: Path, state: dict, changes: list[str]) -> None:
    if "pending_decisions" not in state:
        return
    path = inside(root, run / "asks.json")
    items = {key: value for key, value in read_json(path, {}).items() if isinstance(value, dict)}
    tasks = state.get("tasks")
    if not isinstance(tasks, dict):
        tasks = {}
    asked_cards = {value.get("card") for value in items.values()}
    parked = [key for key, value in tasks.items() if isinstance(value, dict)
              and value.get("status") == "parked" and parked_for_user(value)]
    for key in parked:
        if key not in asked_cards:
            items[f"card:{key}"] = {"kind": "decision", "title": f"搁置的卡 {key}：继续还是不做", "card": key}
    for key, value in pending_map(state.pop("pending_decisions")).items():
        text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        card = next((candidate for candidate in sorted(parked, key=len, reverse=True)
                     if key == candidate or key.startswith(candidate + "-")), None)
        if card and f"card:{card}" in items:
            items[f"card:{card}"].setdefault("pending", []).append(key)
            items[f"card:{card}"]["context"] = text
        elif not card or card not in asked_cards:
            items[f"pending:{key}"] = {"kind": "question", "title": key, "context": text}
    if items or path.exists():
        save(root, path, items, changes, "固化旧待决项并保留卡片与回答编号")


def new_topic(tid: str, run: Path, state: dict, metas: list[dict], control: dict, archived) -> dict:
    newest = max(metas, key=lambda meta: max((meta.get("adopted") or {}).get("at") or 0,
                                           meta.get("started_at") or 0), default={})
    created = min((meta["started_at"] for meta in metas if meta.get("started_at")), default=0)
    kind = run.name.split("-", 1)[0]
    data: dict = {"id": tid, "title": run.name, "purpose": None, "done_when": None, "created_at": created,
            "archived": archived, "paused_at": control.get("at") if control.get("state") == "paused" else None,
            "paused_runs": [run.name] if control.get("state") == "paused" else [], "deleting": None,
            "owner": dict(EMPTY_OWNER), "next_task": 2, "tasks": {}}
    data["tasks"]["k1"] = {
        "title": state.get("title") or run.name, "kind": kind if kind in KINDS else "dev", "detail": "",
        "context": [], "depends_on": [], "from_backlog": None, "parent_task": None, "work_repo": None,
        "run": run.name, "agent": newest.get("dispatcher_agent"), "session": newest.get("session"),
        "request": None, "consumed_request": None, "summary_line": None, "artifacts": [], "next": None,
        "created_at": created, "started_at": created or None, "finished_at": None, "end_event": None,
    }
    return data


def apply(root: Path, ctx: dict) -> list[str]:
    changes: list[str] = []
    bindings = {task["run"]: (path.parent.name, task_id)
                for path in paths(root, "topics/*/topic.json")
                for task_id, task in read_json(path).get("tasks", {}).items() if task.get("run")}
    for path in paths(root, "topics/*/refinements.json"):
        data = read_json(path)
        for receipt in data.values():
            receipt.setdefault("target", "owner")
        save(root, path, data, changes, "补齐细化回执的目标")
    for run in run_dirs(root):
        state_path = inside(root, run / "state.json")
        state = read_json(state_path, {})
        migrate_pending(root, run, state, changes)
        metas = []
        for path in paths(run, "agents/*/meta.json"):
            meta = read_json(path)
            for key, value in META_DEFAULTS.items():
                meta.setdefault(key, value)
            meta.setdefault("call", path.parent.name)
            meta.setdefault("name", meta["call"])
            save(root, path, meta, changes, "补齐调用元数据的固定默认值")
            metas.append(meta)
        if run.name not in bindings:
            base = "h" + re.sub(r"[^a-zA-Z0-9_-]", "-", run.name)
            tid, suffix = base, 2
            while inside(root, root / "topics" / tid).exists():
                tid, suffix = f"{base}-{suffix}", suffix + 1
            archive_path = inside(root, run / "archived")
            archived = None
            if archive_path.exists():
                try:
                    archived = float(archive_path.read_text().strip())
                except ValueError:
                    archived = 1.0
            control = read_json(inside(root, run / "control.json"), {})
            topic = new_topic(tid, run, state, metas, control, archived)
            save(root, root / "topics" / tid / "topic.json", topic, changes, "为历史运行建立实体 Topic")
            save(root, root / "topics" / tid / "backlog.json", {"next_item": 1, "items": []}, changes,
                 "建立空待细化清单")
            bindings[run.name] = (tid, "k1")
        state.update(zip(("topic", "task"), bindings[run.name]))
        save(root, state_path, state, changes, "保存规范待决项与运行归属")
    return changes
