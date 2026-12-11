"""固定保存负责人拆分规则；外部状态只在 context 中读取。"""
import os
from pathlib import Path

from migrations._common import Blocked, inside, paths, read_json, run_dirs, save

FROM = 1
TITLE = "分离 Topic 负责人与运行控制终端并转换旧派发请求"
EMPTY_OWNER = {"terminal": None, "agent": None, "session": None, "space": None, "cwd": None}


def main_key(program: str) -> str:
    name = Path(program).name.lower()
    return next((key for key, aliases in (("claude", ("claude",)), ("codex", ("codex",)),
                                          ("agy", ("agy", "antigravity")))
                 if any(alias in name for alias in aliases)), program)


def context(repos: list[Path]) -> dict:
    controllers = set()
    for repo in sorted(set(repos)):
        root = repo / ".cc-dispatch"
        tasks = {task["run"]: task for path in paths(root, "topics/*/topic.json")
                 for task in read_json(path).get("tasks", {}).values() if task.get("run")}
        for run in run_dirs(root):
            state = read_json(inside(root, run / "state.json"), {})
            control = read_json(inside(root, run / "control.json"), {})
            task = tasks.get(run.name, {})
            if (state.get("finished") is not None or control.get("state") == "stopped"
                    or control.get("retired") or inside(root, run / "archived").exists()
                    or task.get("finished_at") is not None or task.get("abandoned_at") is not None):
                continue
            controller = control.get("owner")
            if not controller:
                metas = [read_json(path) for path in paths(run, "agents/*/meta.json")]
                newest: dict = max(metas, key=lambda meta: max((meta.get("adopted") or {}).get("at") or 0,
                                                         meta.get("started_at") or 0), default={})
                controller = newest.get("parent")
            if controller:
                if not isinstance(controller, str):
                    raise Blocked(f"{run.name}/control.json：运行控制终端不是字符串")
                controllers.add(controller)
    table = read_json(Path(os.environ.get("CC_HD_TABLE") or
                           Path(__file__).resolve().parents[3] / "config" / "dispatch.json"))
    return {"controllers": sorted(controllers),
            "owners": {kind: main_key(spec["owner"]) for kind, spec in sorted(table["tasks"].items())}}


def apply(root: Path, ctx: dict) -> list[str]:
    for path in paths(root, "handoffs/*/batch.json"):
        if read_json(path).get("state") == "open":
            raise Blocked("open handoff batch")
    changes: list[str] = []
    for path in paths(root, "topics/*/topic.json"):
        data = read_json(path)
        owner = data.get("owner") or {}
        if owner.get("terminal") and owner["terminal"] in ctx.get("controllers", []):
            data["owner"] = dict(EMPTY_OWNER)
            data.setdefault("owner_changes", []).append({
                "from": {key: owner.get(key) for key in ("agent", "terminal", "session")},
                "to": {key: None for key in ("agent", "terminal", "session")},
                "at": ctx.get("at", 0), "why": "migration",
            })
            data.pop("owner_notes", None)
            data.pop("release", None)
        for task in data.get("tasks", {}).values():
            request = task.get("request")
            if (not request or request.get("type") != "dispatch" or task.get("run")
                    or any(task.get(key) is not None for key in (
                        "started_at", "finished_at", "abandoned_at", "consumed_request"))):
                continue
            if not (request.get("target") == "owner"
                    or request.get("target") == "new_tab" and "approved" not in request):
                continue
            task["request"] = dict(request, target="new_tab", agent=ctx["owners"][task["kind"]],
                                   approved={"by": "user"}, delivered_at=None, delivered_to=None)
        save(root, path, data, changes, "分离负责人并转换旧派发请求")
        approvals_path = inside(root, path.with_name("approvals.json"))
        approvals = read_json(approvals_path, {})
        for item in approvals.get("items", []):
            args = item.get("args") or {}
            if (item.get("state") == "open" and item.get("op") == "request" and args.get("task")
                    and args.get("target") != "new_tab"):
                args["target"] = "new_tab"
        if approvals_path.exists():
            save(root, approvals_path, approvals, changes, "将待审批的 Task 请求改为新终端")
    return changes
