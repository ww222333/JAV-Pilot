"""Browse directories under JAV_PILOT_LIBRARY_MOUNT_ROOT for settings pickers."""

from __future__ import annotations

import os
from itertools import islice
from pathlib import Path, PurePosixPath

from .qb_libraries import library_mount_root
from .qb_paths import QbPathError, is_at_or_below, normalize_qb_path


def browse_library_mount(path: str | None = None, *, offset: int = 0) -> dict[str, object]:
    """List child directories under the configured library mount root.

    ``path`` may be empty (mount root), a relative path under the root, or an
    absolute path that stays inside the mount root.
    """
    mount = library_mount_root()
    if not mount:
        raise QbPathError("JAV_PILOT_LIBRARY_MOUNT_ROOT is not configured")
    if not 0 <= offset <= 100_000:
        raise QbPathError("directory offset is invalid")

    root = PurePosixPath(normalize_qb_path(mount))
    root_path = Path(root.as_posix())
    if root_path.is_symlink() or not root_path.is_dir():
        raise QbPathError("library mount root is not an accessible directory")

    relative = _relative_under_mount(path, root)
    if relative in {"", "."}:
        target = root_path
        absolute = root.as_posix()
        parent: str | None = None
    else:
        parts = PurePosixPath(relative).parts
        if any(part in {"", ".", ".."} for part in parts):
            raise QbPathError("library browse path is invalid")
        target = root_path.joinpath(*parts)
        if target.is_symlink() or not target.is_dir():
            raise QbPathError("library browse path is unavailable")
        absolute_path = PurePosixPath(Path(os.path.abspath(target)).as_posix())
        if not is_at_or_below(absolute_path, root):
            raise QbPathError("library browse path left the mount root")
        absolute = (root / PurePosixPath(*parts)).as_posix()
        parent_rel = PurePosixPath(*parts).parent
        parent = (
            root.as_posix()
            if parent_rel.as_posix() in {".", ""}
            else (root / parent_rel).as_posix()
        )

    rows: list[dict[str, str]] = []
    consumed = 0
    try:
        with os.scandir(target) as entries:
            for entry in islice(entries, offset, offset + 101):
                consumed += 1
                if consumed == 101:
                    break
                if entry.name.startswith(".") or entry.is_symlink():
                    continue
                if not entry.is_dir(follow_symlinks=False):
                    continue
                child_absolute = f"{absolute.rstrip('/')}/{entry.name}"
                rows.append({"name": entry.name, "path": child_absolute})
    except OSError as exc:
        raise QbPathError("library browse path is unavailable") from exc

    rows.sort(key=lambda item: item["name"].casefold())
    return {
        "ok": True,
        "mount_root": root.as_posix(),
        "path": absolute,
        "relative": "" if relative in {"", "."} else relative,
        "parent": parent,
        "items": rows,
        "next": offset + 100 if consumed > 100 else None,
    }


def _relative_under_mount(path: str | None, root: PurePosixPath) -> str:
    raw = str(path or "").strip().replace("\\", "/")
    if not raw or raw in {".", root.as_posix()}:
        return "."
    if raw.startswith("/"):
        absolute = PurePosixPath(normalize_qb_path(raw))
        if not is_at_or_below(absolute, root):
            raise QbPathError("library browse path must stay inside the mount root")
        if absolute == root:
            return "."
        return absolute.relative_to(root).as_posix()
    pure = PurePosixPath(raw)
    if pure.is_absolute() or any(part in {"", ".", ".."} for part in pure.parts):
        raise QbPathError("library browse path is invalid")
    return pure.as_posix()


__all__ = ["browse_library_mount"]
