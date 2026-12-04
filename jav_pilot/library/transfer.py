"""Safe file placement into the media library: hardlink, move, or copy."""

from __future__ import annotations

import os
import shutil
import stat
from pathlib import Path
from typing import Literal

TransferMode = Literal["hardlink", "move", "copy"]
TRANSFER_MODES: frozenset[str] = frozenset({"hardlink", "move", "copy"})
DEFAULT_QB_TRANSFER_MODE: TransferMode = "hardlink"
DEFAULT_WEB_TRANSFER_MODE: TransferMode = "move"


class TransferError(ValueError):
    """Raised when a library transfer cannot be completed safely."""


def normalize_transfer_mode(
    value: object,
    *,
    default: TransferMode,
) -> TransferMode:
    text = str(value or "").strip().lower()
    if not text:
        return default
    if text not in TRANSFER_MODES:
        raise TransferError(
            f"transfer mode must be one of {', '.join(sorted(TRANSFER_MODES))}"
        )
    return text  # type: ignore[return-value]


def same_filesystem(left: Path, right: Path) -> bool:
    """True when both paths (or their existing parents) share a device id."""

    left_dev = _device_id(left)
    right_dev = _device_id(right)
    return left_dev == right_dev


def transfer_file(
    source: Path,
    destination: Path,
    mode: TransferMode,
) -> None:
    """Place ``source`` at ``destination``.

    ``destination`` must not already exist. Parent directory must exist and be a
    regular directory. Hardlink refuses cross-device placement instead of
    silently copying.
    """

    if mode not in TRANSFER_MODES:
        raise TransferError(f"unsupported transfer mode: {mode}")
    _require_regular_file(source, label="source")
    if destination.exists() or destination.is_symlink():
        raise TransferError("destination already exists")
    parent = destination.parent
    try:
        parent_stat = parent.lstat()
    except OSError as exc:
        raise TransferError("destination parent is unavailable") from exc
    if _is_linklike(parent_stat) or not stat.S_ISDIR(parent_stat.st_mode):
        raise TransferError("destination parent is not a safe directory")

    if mode == "hardlink":
        if not same_filesystem(source, parent):
            raise TransferError(
                "hardlink requires source and destination on the same filesystem"
            )
        try:
            os.link(source, destination)
        except OSError as exc:
            raise TransferError("hardlink failed") from exc
        return

    if mode == "move":
        if same_filesystem(source, parent):
            try:
                os.replace(source, destination)
            except OSError as exc:
                raise TransferError("move failed") from exc
            return
        _copy_file(source, destination)
        try:
            source.unlink()
        except OSError as exc:
            try:
                destination.unlink()
            except OSError:
                pass
            raise TransferError("move could not remove the source after copy") from exc
        return

    _copy_file(source, destination)


def transfer_tree(
    source: Path,
    destination: Path,
    mode: TransferMode,
) -> None:
    """Place a file or directory tree at ``destination`` using ``mode``.

    Directory destinations must not exist. Files inside are transferred with the
    same mode; hardlink still requires one filesystem.
    """

    if destination.exists() or destination.is_symlink():
        raise TransferError("destination already exists")
    try:
        source_stat = source.lstat()
    except OSError as exc:
        raise TransferError("source is unavailable") from exc
    if _is_linklike(source_stat):
        raise TransferError("refusing to transfer a linked source path")
    if stat.S_ISREG(source_stat.st_mode):
        destination.parent.mkdir(parents=True, exist_ok=True)
        transfer_file(source, destination, mode)
        return
    if not stat.S_ISDIR(source_stat.st_mode):
        raise TransferError("source must be a regular file or directory")

    if mode == "hardlink" and not same_filesystem(source, destination.parent):
        raise TransferError(
            "hardlink requires source and destination on the same filesystem"
        )

    if mode == "move" and same_filesystem(source, destination.parent):
        try:
            os.replace(source, destination)
        except OSError as exc:
            raise TransferError("move failed") from exc
        return

    created: list[Path] = []
    try:
        destination.mkdir(parents=False, exist_ok=False)
        created.append(destination)
        for root, dirnames, filenames in os.walk(source, followlinks=False):
            root_path = Path(root)
            relative = root_path.relative_to(source)
            target_root = (
                destination.joinpath(*relative.parts) if relative.parts else destination
            )
            for name in sorted(dirnames):
                child = root_path / name
                child_stat = child.lstat()
                if _is_linklike(child_stat) or not stat.S_ISDIR(child_stat.st_mode):
                    raise TransferError("refusing to transfer an unsafe directory entry")
                target_dir = target_root / name
                target_dir.mkdir(parents=False, exist_ok=False)
                created.append(target_dir)
            for name in sorted(filenames):
                child = root_path / name
                child_stat = child.lstat()
                if _is_linklike(child_stat) or not stat.S_ISREG(child_stat.st_mode):
                    raise TransferError("refusing to transfer an unsafe file entry")
                target_file = target_root / name
                transfer_file(child, target_file, mode)
                created.append(target_file)
        if mode == "move":
            _remove_empty_dirs(source)
    except Exception:
        for path in reversed(created):
            try:
                if path.is_dir() and not path.is_symlink():
                    path.rmdir()
                elif path.is_file() and not path.is_symlink():
                    path.unlink()
            except OSError:
                pass
        raise


def _remove_empty_dirs(root: Path) -> None:
    for current, dirnames, filenames in os.walk(root, topdown=False, followlinks=False):
        current_path = Path(current)
        if filenames or dirnames:
            continue
        try:
            current_path.rmdir()
        except OSError:
            pass


def _copy_file(source: Path, destination: Path) -> None:
    temporary = destination.with_name(destination.name + ".jav-transfer-part")
    if temporary.exists() or temporary.is_symlink():
        raise TransferError("transfer temporary path is occupied")
    try:
        with source.open("rb") as reader, temporary.open("xb") as writer:
            shutil.copyfileobj(reader, writer, length=1024 * 1024)
            writer.flush()
            os.fsync(writer.fileno())
        os.replace(temporary, destination)
    except Exception:
        if temporary.exists() and temporary.is_file() and not temporary.is_symlink():
            try:
                temporary.unlink()
            except OSError:
                pass
        raise


def _device_id(path: Path) -> int:
    current = path
    while True:
        try:
            return int(current.lstat().st_dev)
        except FileNotFoundError:
            parent = current.parent
            if parent == current:
                raise TransferError("cannot resolve filesystem for path") from None
            current = parent
        except OSError as exc:
            raise TransferError("cannot resolve filesystem for path") from exc


def _require_regular_file(path: Path, *, label: str) -> None:
    try:
        info = path.lstat()
    except OSError as exc:
        raise TransferError(f"{label} is unavailable") from exc
    if _is_linklike(info) or not stat.S_ISREG(info.st_mode):
        raise TransferError(f"{label} must be a regular file")


def _is_linklike(value: os.stat_result) -> bool:
    attributes = int(getattr(value, "st_file_attributes", 0) or 0)
    # Windows reparse points share the FILE_ATTRIBUTE_REPARSE_POINT bit.
    return bool(stat.S_ISLNK(value.st_mode) or (attributes & 0x400))


__all__ = [
    "DEFAULT_QB_TRANSFER_MODE",
    "DEFAULT_WEB_TRANSFER_MODE",
    "TRANSFER_MODES",
    "TransferError",
    "TransferMode",
    "normalize_transfer_mode",
    "same_filesystem",
    "transfer_file",
    "transfer_tree",
]
