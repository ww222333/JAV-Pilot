"""Shared lane markers for private-tracker downloads in qBittorrent."""

from __future__ import annotations

PT_TAG = "jav-pilot-pt"
PT_LANES = frozenset({"bt", "pt"})


def merge_pt_tags(existing: object) -> str:
    tags = [
        part.strip()
        for part in str(existing or "").split(",")
        if part and part.strip()
    ]
    if PT_TAG not in tags:
        tags.append(PT_TAG)
    return ",".join(dict.fromkeys(tags))


def task_has_pt_tag(task: dict[str, object]) -> bool:
    raw = task.get("tags")
    if isinstance(raw, (list, tuple, set)):
        return PT_TAG in {str(item).strip() for item in raw if str(item).strip()}
    return PT_TAG in {
        part.strip() for part in str(raw or "").split(",") if part.strip()
    }


def filter_tasks_for_lane(
    tasks: list[dict[str, object]],
    lane: str,
) -> list[dict[str, object]]:
    clean = str(lane or "bt").strip().lower()
    if clean not in PT_LANES:
        clean = "bt"
    if clean == "pt":
        return [task for task in tasks if task_has_pt_tag(task)]
    return [task for task in tasks if not task_has_pt_tag(task)]
