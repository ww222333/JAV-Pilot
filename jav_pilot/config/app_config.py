from __future__ import annotations

import os
from dataclasses import dataclass
from urllib.parse import urlsplit, urlunsplit

from .qb_libraries import (
    QbLibraryProfile,
    default_library_profile,
    library_mount_root,
    normalize_library_profiles,
    profiles_from_flat_qb,
    resolve_library,
)
from .qb_paths import (
    DEFAULT_QB_APP_LIBRARY_PATH,
    DEFAULT_QB_LIBRARY_PATH,
    DEFAULT_QB_STAGING_PATH,
)
from .runtime_config import RuntimeConfigError, load_runtime_config


@dataclass(frozen=True)
class QbittorrentConfig:
    url: str = ""
    username: str = ""
    password: str = ""
    libraries: tuple[QbLibraryProfile, ...] = ()
    # Legacy flat fields kept for callers; always mirror libraries[0].
    category: str = "jav"
    save_path: str = DEFAULT_QB_STAGING_PATH
    library_path: str = DEFAULT_QB_LIBRARY_PATH
    app_library_path: str = DEFAULT_QB_APP_LIBRARY_PATH
    tags: str = "jav-pilot"

    @property
    def configured(self) -> bool:
        return bool(self.url)

    def primary(self) -> QbLibraryProfile:
        if self.libraries:
            return self.libraries[0]
        return default_library_profile()

    def library(
        self,
        *,
        library_id: str | None = None,
        category: str | None = None,
        kind: str | None = None,
    ) -> QbLibraryProfile:
        return resolve_library(
            self.libraries or (self.primary(),),
            library_id=library_id,
            category=category,
            kind=kind,
        )

    def public_dict(self) -> dict[str, object]:
        primary = self.primary()
        return {
            "configured": self.configured,
            "url": _public_url(self.url),
            "username": self.username,
            "has_password": bool(self.password),
            "category": primary.category,
            "save_path": primary.save_path,
            "library_path": primary.library_path,
            "app_library_path": primary.app_library_path,
            "tags": primary.tags,
            "libraries": [item.public_dict() for item in self.libraries],
            "library_mount_root": library_mount_root(),
        }


@dataclass(frozen=True)
class AppConfig:
    qbittorrent: QbittorrentConfig

    @classmethod
    def from_env(cls) -> "AppConfig":
        try:
            runtime = load_runtime_config()
        except RuntimeConfigError:
            runtime = {}
        qb = runtime.get("qbittorrent", {})
        if not isinstance(qb, dict):
            qb = {}
        try:
            profiles = normalize_library_profiles(
                qb.get("libraries"),
                fallback_flat=qb,
            )
        except Exception:
            profiles = profiles_from_flat_qb(qb)
        if not profiles:
            profiles = [default_library_profile()]
        primary = profiles[0]
        return cls(
            qbittorrent=QbittorrentConfig(
                url=_setting(qb, "url", "JAV_PILOT_QB_URL"),
                username=_setting(qb, "username", "JAV_PILOT_QB_USERNAME"),
                password=_setting(qb, "password", "JAV_PILOT_QB_PASSWORD"),
                libraries=tuple(profiles),
                category=primary.category,
                save_path=primary.save_path,
                library_path=primary.library_path,
                app_library_path=primary.app_library_path,
                tags=primary.tags,
            )
        )

    def public_dict(self) -> dict[str, object]:
        return {"qbittorrent": self.qbittorrent.public_dict()}


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _setting(section: dict[str, object], key: str, env_name: str, default: str = "") -> str:
    if key in section:
        return str(section.get(key) or "").strip()
    return _env(env_name, default)


def _public_url(url: str) -> str:
    text = str(url or "").strip()
    if not text:
        return ""
    parsed = urlsplit(text)
    if parsed.username or parsed.password:
        return urlunsplit(
            (parsed.scheme, parsed.hostname or "", parsed.path, parsed.query, parsed.fragment)
        )
    return text

