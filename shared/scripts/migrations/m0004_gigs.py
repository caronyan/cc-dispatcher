"""为每个 Topic 补齐临时任务记录和编号。"""
from pathlib import Path

from migrations._common import paths, read_json, save

FROM = 3
TITLE = "补齐临时任务记录和下一个编号"


def apply(root: Path, ctx: dict) -> list[str]:
    changes: list[str] = []
    for path in paths(root, "topics/*/topic.json"):
        data = read_json(path)
        data.setdefault("gigs", {})
        data.setdefault("next_gig", 1)
        save(root, path, data, changes, TITLE)
    return changes
