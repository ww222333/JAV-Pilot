"""In-memory diagnostic log for search / magnet troubleshooting in the UI."""

from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Iterable

_MAX_ENTRIES = 500
_MAX_MESSAGE = 500
_MAX_DETAIL = 160
_LEVELS = frozenset({"debug", "info", "warning", "error"})
_COMPONENTS = frozenset({"search", "magnet", "source", "system"})


@dataclass(frozen=True, slots=True)
class DiagnosticEntry:
    id: int
    timestamp: float
    level: str
    component: str
    event: str
    message: str
    source_id: str | None = None
    code: str | None = None
    detail: str | None = None
    request_id: str | None = None

    def as_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "timestamp": self.timestamp,
            "level": self.level,
            "component": self.component,
            "event": self.event,
            "message": self.message,
            "source_id": self.source_id,
            "code": self.code,
            "detail": self.detail,
            "request_id": self.request_id,
        }


class DiagnosticLog:
    def __init__(self, *, maxlen: int = _MAX_ENTRIES) -> None:
        self._lock = threading.Lock()
        self._entries: deque[DiagnosticEntry] = deque(maxlen=max(50, int(maxlen)))
        self._next_id = 1

    def record(
        self,
        *,
        level: str,
        component: str,
        event: str,
        message: str,
        source_id: str | None = None,
        code: str | None = None,
        detail: str | None = None,
        request_id: str | None = None,
    ) -> DiagnosticEntry | None:
        clean_level = str(level or "").strip().lower()
        if clean_level not in _LEVELS:
            clean_level = "info"
        clean_component = str(component or "").strip().lower()
        if clean_component not in _COMPONENTS:
            clean_component = "system"
        clean_event = _short_token(event, fallback="event", maximum=64)
        clean_message = _clip(message, _MAX_MESSAGE)
        if not clean_message:
            return None
        entry = DiagnosticEntry(
            id=0,
            timestamp=time.time(),
            level=clean_level,
            component=clean_component,
            event=clean_event,
            message=clean_message,
            source_id=_optional_clip(source_id, 64),
            code=_optional_clip(code, 64),
            detail=_optional_clip(detail, _MAX_DETAIL),
            request_id=_optional_clip(request_id, 80),
        )
        with self._lock:
            if self._entries:
                previous = self._entries[-1]
                if (
                    previous.component == entry.component
                    and previous.event == entry.event
                    and previous.message == entry.message
                    and previous.source_id == entry.source_id
                    and previous.code == entry.code
                ):
                    return previous
            stored = DiagnosticEntry(
                id=self._next_id,
                timestamp=entry.timestamp,
                level=entry.level,
                component=entry.component,
                event=entry.event,
                message=entry.message,
                source_id=entry.source_id,
                code=entry.code,
                detail=entry.detail,
                request_id=entry.request_id,
            )
            self._next_id += 1
            self._entries.append(stored)
            return stored

    def list_entries(
        self,
        *,
        limit: int = 100,
        level: str | None = None,
        component: str | None = None,
        query: str | None = None,
    ) -> list[DiagnosticEntry]:
        clean_limit = max(1, min(int(limit or 100), _MAX_ENTRIES))
        level_filter = str(level or "").strip().lower() or None
        component_filter = str(component or "").strip().lower() or None
        needle = str(query or "").strip().casefold()
        with self._lock:
            items = list(self._entries)
        items.reverse()
        selected: list[DiagnosticEntry] = []
        for entry in items:
            if level_filter and entry.level != level_filter:
                continue
            if component_filter and entry.component != component_filter:
                continue
            if needle and needle not in _search_blob(entry):
                continue
            selected.append(entry)
            if len(selected) >= clean_limit:
                break
        return selected

    def clear(self) -> int:
        with self._lock:
            removed = len(self._entries)
            self._entries.clear()
            return removed

    def stats(self) -> dict[str, object]:
        with self._lock:
            total = len(self._entries)
            by_level = {"debug": 0, "info": 0, "warning": 0, "error": 0}
            for entry in self._entries:
                by_level[entry.level] = by_level.get(entry.level, 0) + 1
            return {
                "total": total,
                "capacity": self._entries.maxlen or _MAX_ENTRIES,
                "by_level": by_level,
            }


_LOG = DiagnosticLog()


def diagnostic_log() -> DiagnosticLog:
    return _LOG


def record_diagnostic(
    *,
    level: str,
    component: str,
    event: str,
    message: str,
    source_id: str | None = None,
    code: str | None = None,
    detail: str | None = None,
    request_id: str | None = None,
) -> None:
    _LOG.record(
        level=level,
        component=component,
        event=event,
        message=message,
        source_id=source_id,
        code=code,
        detail=detail,
        request_id=request_id,
    )


def record_source_errors(
    *,
    source_id: str,
    code: str | None,
    title: str | None,
    errors: Iterable[tuple[str, str | None]],
    request_id: str | None = None,
) -> None:
    for event, message in errors:
        if not message:
            continue
        component = "magnet" if event.startswith("magnet") else "search"
        record_diagnostic(
            level="error",
            component=component,
            event=event,
            message=message,
            source_id=source_id,
            code=code,
            detail=title,
            request_id=request_id,
        )


def _clip(value: object, maximum: int) -> str:
    text = " ".join(str(value or "").replace("\r", " ").replace("\n", " ").split())
    if len(text) <= maximum:
        return text
    return text[: max(0, maximum - 3)] + "..."


def _optional_clip(value: object, maximum: int) -> str | None:
    text = _clip(value, maximum)
    return text or None


def _short_token(value: object, *, fallback: str, maximum: int) -> str:
    text = "".join(
        char if char.isalnum() or char in {"_", "-"} else "_"
        for char in str(value or "").strip().lower()
    ).strip("_")
    text = text[:maximum]
    return text or fallback


def _search_blob(entry: DiagnosticEntry) -> str:
    parts = [
        entry.message,
        entry.event,
        entry.component,
        entry.source_id or "",
        entry.code or "",
        entry.detail or "",
        entry.request_id or "",
    ]
    return " ".join(parts).casefold()
