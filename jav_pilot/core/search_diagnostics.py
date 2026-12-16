"""Search stage events shared by the UI diagnostic log and container stdout."""
from __future__ import annotations

from .diagnostic_log import record_diagnostic
import json
import sys
import threading

from .observability import current_correlation_id

_LOCK = threading.Lock()


def search_event(source: str, query: str, event: str, message: str, *, error: object = None, **fields) -> None:
    from ..search.engine import sanitize_source_error

    clean = sanitize_source_error(error)
    level = "error" if clean else "info"
    text = message + (" · " + clean if clean else "")
    request_id = current_correlation_id()
    record_diagnostic(
        level=level, component="source", event=event, message=text,
        source_id=source, detail=query, request_id=request_id,
    )
    payload = {
        "component": "search", "event": event, "level": level,
        "request_id": request_id, "source_id": source,
        "query": query[:160], "message": text, **fields,
    }
    with _LOCK:
        sys.stdout.write(json.dumps(payload, ensure_ascii=True) + "\n")
        sys.stdout.flush()
