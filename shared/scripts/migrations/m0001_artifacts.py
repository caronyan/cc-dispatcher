"""固定保存 6eccb75 引入的 Topic 与 Task 字段。"""
from pathlib import Path

from migrations._common import paths, read_json, save

FROM = 0
TITLE = "将单个产物转换为产物数组并补齐目标字段"


def apply(root: Path, ctx: dict) -> list[str]:
    changes: list[str] = []
    for path in paths(root, "topics/*/topic.json"):
        data = read_json(path)
        data.setdefault("purpose", None)
        data.setdefault("done_when", None)
        for task in data.get("tasks", {}).values():
            artifact = task.pop("artifact", None)
            task.setdefault("artifacts", [])
            if artifact and artifact not in task["artifacts"]:
                task["artifacts"].append(artifact)
            task.setdefault("work_repo", None)
            task.setdefault("next", None)
        save(root, path, data, changes, "规范产物数组并补齐目标与后续字段")
    return changes
