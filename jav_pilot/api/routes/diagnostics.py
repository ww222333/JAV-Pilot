"""Diagnostic log endpoints for the Settings → 维护 panel."""

from __future__ import annotations

from http import HTTPStatus
from urllib.parse import parse_qs

from ...core.diagnostic_log import diagnostic_log
from ...core.guards import QueryError
from ..base import BaseHandler
from ..request import int_param, single_param


class DiagnosticRoutes(BaseHandler):
    def _handle_diagnostic_logs(self, query_string: str) -> None:
        params = parse_qs(query_string or "", keep_blank_values=True)
        try:
            limit = int_param(params, "limit", 100)
            if limit < 1 or limit > 500:
                raise QueryError("limit must be between 1 and 500")
        except QueryError as exc:
            self._send_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return
        level = single_param(params, "level").strip().lower() or None
        component = single_param(params, "component").strip().lower() or None
        query = single_param(params, "q").strip() or None
        store = diagnostic_log()
        entries = store.list_entries(
            limit=limit,
            level=level,
            component=component,
            query=query,
        )
        self._send_json(
            {
                "ok": True,
                "entries": [entry.as_dict() for entry in entries],
                "stats": store.stats(),
            }
        )

    def _handle_diagnostic_logs_action(self) -> None:
        try:
            payload = self._read_json_body(1024)
            action = str(payload.get("action") or "").strip().lower()
            if action != "clear" or set(payload) != {"action"}:
                raise ValueError("diagnostic log action is invalid")
        except ValueError as exc:
            self._send_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return
        removed = diagnostic_log().clear()
        self._send_json({"ok": True, "removed": removed})
