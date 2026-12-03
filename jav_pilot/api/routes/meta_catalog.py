"""HTTP handlers for the persistent ``/meta/{kind}/{key}`` product catalog."""

from __future__ import annotations

from http import HTTPStatus
from typing import Any

from ...core.guards import QueryError
from ...search.meta_catalog import (
    MetaCatalogError,
    MetaCatalogRequestError,
    MetaCatalogUnavailableError,
    normalize_meta_key,
    normalize_meta_kind,
)
from ..base import BaseHandler
from ..request import query_params, single_param
from ..services.meta_catalog import meta_catalog_store


class MetaCatalogRoutes(BaseHandler):
    def _handle_meta_catalog_get(self, query_string: str) -> None:
        try:
            params = query_params(query_string)
            kind = normalize_meta_kind(single_param(params, "kind"))
            raw_key = single_param(params, "key").strip()
            if not raw_key:
                raise MetaCatalogRequestError("meta key is invalid")
            _key_norm, key_display = normalize_meta_key(kind, raw_key)
            store = meta_catalog_store()
            entry = store.get(kind, key_display)
        except MetaCatalogRequestError as exc:
            self._send_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return
        except QueryError as exc:
            self._send_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return
        except MetaCatalogUnavailableError as exc:
            self._send_json({"ok": False, "error": str(exc)}, HTTPStatus.SERVICE_UNAVAILABLE)
            return
        except MetaCatalogError as exc:
            self._send_json({"ok": False, "error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)
            return
        if entry is None:
            self._send_json(
                {
                    "ok": True,
                    "found": False,
                    "kind": kind,
                    "key": key_display,
                    "work": None,
                    "seed": None,
                    "gaps": ["cover", "synopsis", "detail"],
                    "complete": False,
                }
            )
            return
        self._send_json({"ok": True, "found": True, **entry})

    def _handle_meta_catalog_save(self) -> None:
        try:
            payload = self._read_json_body(2 * 1024 * 1024)
            if not isinstance(payload, dict):
                raise MetaCatalogRequestError("meta catalog payload is invalid")
            kind = normalize_meta_kind(payload.get("kind"))
            raw_key = str(payload.get("key") or "").strip()
            if not raw_key:
                raise MetaCatalogRequestError("meta key is invalid")
            work = payload.get("work")
            if not isinstance(work, dict):
                raise MetaCatalogRequestError("meta work payload is invalid")
            seed_raw = payload.get("seed")
            seed: dict[str, Any]
            if seed_raw is None:
                seed = {}
            elif isinstance(seed_raw, dict):
                seed = {
                    str(key): value
                    for key, value in seed_raw.items()
                    if isinstance(key, str)
                }
            else:
                raise MetaCatalogRequestError("meta seed payload is invalid")
            entry = meta_catalog_store().upsert(kind, raw_key, work, seed=seed)
        except MetaCatalogRequestError as exc:
            self._send_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return
        except MetaCatalogUnavailableError as exc:
            self._send_json({"ok": False, "error": str(exc)}, HTTPStatus.SERVICE_UNAVAILABLE)
            return
        except MetaCatalogError as exc:
            self._send_json({"ok": False, "error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)
            return
        self._send_json({"ok": True, "found": True, **entry})
