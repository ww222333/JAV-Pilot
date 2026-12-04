"""Multi-library profiles for qBittorrent download destinations."""
from __future__ import annotations

import os
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath

from .content_types import CONTENT_TYPE_SET, DEFAULT_CONTENT_TYPE, normalize_content_type
from .qb_paths import (
    DEFAULT_QB_APP_LIBRARY_PATH,
    DEFAULT_QB_LIBRARY_PATH,
    DEFAULT_QB_STAGING_PATH,
    QbPathError,
    is_at_or_below,
    normalize_qb_path,
    validate_qb_library_mapping,
    validate_qb_roots,
    validate_qb_staging_path,
)

_ID_RE = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
_MAX_LIBRARIES = 8


@dataclass(frozen=True)
class QbLibraryProfile:
    id: str
    name: str
    category: str
    tags: str
    save_path: str
    library_path: str
    app_library_path: str
    kind: str = DEFAULT_CONTENT_TYPE
    web_download_path: str = ""

    def public_dict(self) -> dict[str, str]:
        return {
            "id": self.id,
            "name": self.name,
            "category": self.category,
            "tags": self.tags,
            "save_path": self.save_path,
            "library_path": self.library_path,
            "app_library_path": self.app_library_path,
            "kind": self.kind,
            "web_download_path": self.web_download_path,
        }

    def effective_web_download_path(self) -> str:
        """Archive root for Web jobs: dedicated path, else the in-app library."""
        return (self.web_download_path or self.app_library_path or "").strip()


def library_mount_root() -> str:
    # Empty = no parent-root constraint (single-library installs keep working).
    # Multi-library setups should set e.g. /media/nas and mount the NAS parent there.
    return os.environ.get("JAV_PILOT_LIBRARY_MOUNT_ROOT", "").strip()


def primary_library(profiles: Sequence[QbLibraryProfile]) -> QbLibraryProfile:
    if not profiles:
        return default_library_profile()
    return profiles[0]


def validate_library_profiles(
    profiles: Sequence[QbLibraryProfile],
    *,
    require_accessible: bool = False,
) -> None:
    normalize_library_profiles(
        [profile.public_dict() for profile in profiles],
        require_accessible=require_accessible,
    )


def default_library_profile() -> QbLibraryProfile:
    return QbLibraryProfile(
        id="jav",
        name="日本",
        category="jav",
        tags="jav-pilot",
        save_path=DEFAULT_QB_STAGING_PATH,
        library_path=DEFAULT_QB_LIBRARY_PATH,
        app_library_path=DEFAULT_QB_APP_LIBRARY_PATH,
        kind=DEFAULT_CONTENT_TYPE,
    )


def profiles_from_flat_qb(qb: dict[str, object]) -> list[QbLibraryProfile]:
    """Build one profile from legacy flat qbittorrent fields."""
    base = default_library_profile()
    return [
        QbLibraryProfile(
            id="jav",
            name="日本",
            category=str(qb.get("category") or base.category).strip() or base.category,
            tags=str(qb.get("tags") or base.tags).strip() or base.tags,
            save_path=str(qb.get("save_path") or base.save_path).strip() or base.save_path,
            library_path=str(qb.get("library_path") or "").strip(),
            app_library_path=(
                str(qb.get("app_library_path") or base.app_library_path).strip()
                or base.app_library_path
            ),
            kind=normalize_content_type(qb.get("kind") or base.kind),
        )
    ]


def normalize_library_profiles(
    raw: object,
    *,
    fallback_flat: dict[str, object] | None = None,
    require_accessible: bool = False,
    enforce_mount_root: bool = False,
) -> list[QbLibraryProfile]:
    """Normalize library profiles.

    ``enforce_mount_root`` is off for load/migrate so an older ``/media/JAV``
    config still loads after operators set ``JAV_PILOT_LIBRARY_MOUNT_ROOT``.
    Saves pass ``enforce_mount_root=True`` to require paths under that root.
    """
    if raw is None:
        profiles = profiles_from_flat_qb(fallback_flat or {})
    elif not isinstance(raw, list):
        raise QbPathError("qBittorrent libraries must be a list")
    elif not raw:
        profiles = profiles_from_flat_qb(fallback_flat or {})
    else:
        if len(raw) > _MAX_LIBRARIES:
            raise QbPathError(f"at most {_MAX_LIBRARIES} media libraries are allowed")
        profiles = [_normalize_one_profile(item, index) for index, item in enumerate(raw)]

    ids = [profile.id for profile in profiles]
    if len(ids) != len(set(ids)):
        raise QbPathError("media library ids must be unique")
    categories = [profile.category for profile in profiles]
    if len(categories) != len(set(categories)):
        raise QbPathError("media library categories must be unique")

    mount = library_mount_root() if enforce_mount_root else ""
    for profile in profiles:
        validate_qb_staging_path(profile.save_path)
        if profile.library_path:
            validate_qb_roots(profile.save_path, profile.library_path)
        validate_qb_library_mapping(
            profile.library_path,
            profile.app_library_path,
            expected_app_root=mount or None,
            require_accessible=require_accessible and bool(profile.library_path),
        )
        if mount:
            app = PurePosixPath(profile.app_library_path)
            root = PurePosixPath(normalize_qb_path(mount))
            if not is_at_or_below(app, root):
                raise QbPathError(
                    "app library path must be inside JAV_PILOT_LIBRARY_MOUNT_ROOT "
                    f"({mount}); use e.g. {mount.rstrip('/')}/日本"
                )
            if profile.web_download_path:
                web = PurePosixPath(profile.web_download_path)
                if not is_at_or_below(web, root):
                    raise QbPathError(
                        "web download path must be inside JAV_PILOT_LIBRARY_MOUNT_ROOT "
                        f"({mount})"
                    )
        if profile.web_download_path:
            validate_qb_library_mapping(
                "",
                profile.web_download_path,
                expected_app_root=mount or None,
                require_accessible=require_accessible,
            )
    return profiles


def _normalize_one_profile(raw: object, index: int) -> QbLibraryProfile:
    if not isinstance(raw, dict):
        raise QbPathError("media library entry must be an object")
    library_id = str(raw.get("id") or "").strip().lower()
    if not library_id:
        library_id = "jav" if index == 0 else f"lib{index + 1}"
    if not _ID_RE.fullmatch(library_id):
        raise QbPathError("media library id is invalid")
    name = str(raw.get("name") or "").strip() or library_id
    if len(name) > 80:
        raise QbPathError("media library name is too long")
    category = str(raw.get("category") or "").strip()
    if not category or len(category) > 120:
        raise QbPathError("media library category is required")
    tags = str(raw.get("tags") or "").strip()
    if len(tags) > 180:
        raise QbPathError("media library tags are too long")
    save_path = normalize_qb_path(str(raw.get("save_path") or "").strip())
    library_raw = str(raw.get("library_path") or "").strip()
    library_path = normalize_qb_path(library_raw) if library_raw else ""
    app_library_path = normalize_qb_path(
        str(raw.get("app_library_path") or "").strip() or DEFAULT_QB_APP_LIBRARY_PATH
    )
    web_raw = str(raw.get("web_download_path") or "").strip()
    web_download_path = normalize_qb_path(web_raw) if web_raw else ""
    kind = normalize_content_type(raw.get("kind"))
    return QbLibraryProfile(
        id=library_id,
        name=name,
        category=category,
        tags=tags,
        save_path=save_path,
        library_path=library_path,
        app_library_path=app_library_path,
        kind=kind,
        web_download_path=web_download_path,
    )


def resolve_library_by_kind(
    profiles: Sequence[QbLibraryProfile],
    kind: str | None,
) -> QbLibraryProfile | None:
    """First profile whose kind matches, or None when kind is empty/unmatched."""
    needle = str(kind or "").strip().lower()
    if needle not in CONTENT_TYPE_SET:
        return None
    for profile in profiles:
        if profile.kind == needle:
            return profile
    return None


def resolve_library(
    profiles: Sequence[QbLibraryProfile],
    *,
    library_id: str | None = None,
    category: str | None = None,
    kind: str | None = None,
) -> QbLibraryProfile:
    items = list(profiles)
    if not items:
        raise QbPathError("no media libraries are configured")
    if library_id:
        needle = library_id.strip().lower()
        for profile in items:
            if profile.id == needle:
                return profile
        raise QbPathError("media library was not found")
    if category:
        needle = category.strip()
        for profile in items:
            if profile.category == needle:
                return profile
        raise QbPathError("media library category was not found")
    matched = resolve_library_by_kind(items, kind)
    if matched is not None:
        return matched
    return items[0]


def sync_flat_fields(profile: QbLibraryProfile) -> dict[str, str]:
    """Legacy flat keys kept in sync with the primary (first) library."""
    return {
        "category": profile.category,
        "tags": profile.tags,
        "save_path": profile.save_path,
        "library_path": profile.library_path,
        "app_library_path": profile.app_library_path,
    }


__all__ = [
    "QbLibraryProfile",
    "default_library_profile",
    "library_mount_root",
    "normalize_library_profiles",
    "primary_library",
    "profiles_from_flat_qb",
    "resolve_library",
    "resolve_library_by_kind",
    "sync_flat_fields",
    "validate_library_profiles",
]
