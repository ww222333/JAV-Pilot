from __future__ import annotations

import os
from pathlib import Path

import pytest

from jav_pilot.library.transfer import (
    TransferError,
    normalize_transfer_mode,
    same_filesystem,
    transfer_file,
    transfer_tree,
)


@pytest.mark.parametrize(
    ("value", "default", "expected"),
    [
        ("", "hardlink", "hardlink"),
        (None, "move", "move"),
        ("COPY", "hardlink", "copy"),
        ("Move", "hardlink", "move"),
        ("hardlink", "move", "hardlink"),
    ],
)
def test_normalize_transfer_mode_accepts_known_values(
    value: object, default: str, expected: str
) -> None:
    assert normalize_transfer_mode(value, default=default) == expected  # type: ignore[arg-type]


@pytest.mark.parametrize("value", ["symlink", "clone", "hard-link", 123])
def test_normalize_transfer_mode_rejects_unknown_values(value: object) -> None:
    with pytest.raises(TransferError, match="transfer mode"):
        normalize_transfer_mode(value, default="hardlink")


def test_transfer_file_hardlink_keeps_source_and_shares_inode(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.bin"
    destination = tmp_path / "dest.bin"
    source.write_bytes(b"payload")
    transfer_file(source, destination, "hardlink")
    assert source.read_bytes() == b"payload"
    assert destination.read_bytes() == b"payload"
    assert source.stat().st_ino == destination.stat().st_ino


def test_transfer_file_copy_keeps_source(tmp_path: Path) -> None:
    source = tmp_path / "source.bin"
    destination = tmp_path / "dest.bin"
    source.write_bytes(b"copied")
    transfer_file(source, destination, "copy")
    assert source.exists()
    assert destination.read_bytes() == b"copied"
    if same_filesystem(source, destination.parent):
        assert source.stat().st_ino != destination.stat().st_ino


def test_transfer_file_move_removes_source(tmp_path: Path) -> None:
    source = tmp_path / "source.bin"
    destination = tmp_path / "dest.bin"
    source.write_bytes(b"moved")
    transfer_file(source, destination, "move")
    assert not source.exists()
    assert destination.read_bytes() == b"moved"


def _try_symlink(link: Path, target: Path) -> bool:
    try:
        link.symlink_to(target)
    except OSError:
        return False
    return True


@pytest.mark.parametrize(
    ("mode", "setup"),
    [
        ("hardlink", "exists"),
        ("copy", "exists"),
        ("move", "exists"),
        ("hardlink", "symlink_dest"),
        ("copy", "missing_parent"),
        ("hardlink", "symlink_source"),
    ],
)
def test_transfer_file_rejects_unsafe_targets(
    tmp_path: Path, mode: str, setup: str
) -> None:
    source = tmp_path / "source.bin"
    source.write_bytes(b"x")
    destination = tmp_path / "nested" / "dest.bin"
    if setup == "exists":
        destination.parent.mkdir()
        destination.write_bytes(b"taken")
    elif setup == "symlink_dest":
        destination.parent.mkdir()
        if not _try_symlink(destination, source):
            pytest.skip("symlinks unavailable")
    elif setup == "missing_parent":
        pass
    elif setup == "symlink_source":
        linked = tmp_path / "linked.bin"
        if not _try_symlink(linked, source):
            pytest.skip("symlinks unavailable")
        source = linked
        destination.parent.mkdir()
    with pytest.raises(TransferError):
        transfer_file(source, destination, mode)  # type: ignore[arg-type]


def test_transfer_tree_hardlink_directory(tmp_path: Path) -> None:
    source = tmp_path / "tree"
    nested = source / "a"
    nested.mkdir(parents=True)
    (nested / "one.bin").write_bytes(b"one")
    (source / "two.bin").write_bytes(b"two")
    destination = tmp_path / "out"
    transfer_tree(source, destination, "hardlink")
    assert (destination / "a" / "one.bin").read_bytes() == b"one"
    assert (destination / "two.bin").read_bytes() == b"two"
    assert source.exists()
    assert (nested / "one.bin").stat().st_ino == (
        destination / "a" / "one.bin"
    ).stat().st_ino


def test_transfer_tree_move_directory_same_filesystem(tmp_path: Path) -> None:
    source = tmp_path / "tree"
    source.mkdir()
    (source / "clip.mp4").write_bytes(b"video")
    destination = tmp_path / "library" / "CODE"
    destination.parent.mkdir()
    transfer_tree(source, destination, "move")
    assert not source.exists()
    assert (destination / "clip.mp4").read_bytes() == b"video"


def test_transfer_tree_refuses_existing_destination(tmp_path: Path) -> None:
    source = tmp_path / "tree"
    source.mkdir()
    (source / "clip.mp4").write_bytes(b"video")
    destination = tmp_path / "out"
    destination.mkdir()
    with pytest.raises(TransferError, match="already exists"):
        transfer_tree(source, destination, "copy")


@pytest.mark.skipif(os.name == "nt", reason="symlink privilege varies on Windows")
def test_transfer_tree_refuses_symlinked_entries(tmp_path: Path) -> None:
    source = tmp_path / "tree"
    source.mkdir()
    real = tmp_path / "real.bin"
    real.write_bytes(b"x")
    (source / "link.bin").symlink_to(real)
    with pytest.raises(TransferError, match="unsafe"):
        transfer_tree(source, tmp_path / "out", "copy")
