"""Cost estimation, jobs/SSE, settings/calques, acquisition, profiles, watcher, OCR, audiobooks, scheduler, and system paths."""

from __future__ import annotations

import base64
import hmac
import importlib
import inspect
import json
import os
import platform
import queue
import re
import secrets
import sys
import tempfile
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any

from .auth import (
    ForbiddenError,
    SESSION_COOKIE_NAME,
    SESSION_TTL_SECONDS,
    UnauthorizedError,
    role_allows,
)
from .db import LoreLockDB
from .http_router import (
    HttpRequestError,
    _content_disposition_header,
    begin_sse,
    extract_upload_payload,
    get_query_bool,
    get_query_param,
    guess_mime_type,
    parse_query_params,
    read_body,
    read_json_body,
    send_bytes,
    send_error_json,
    send_json,
    send_sse_comment,
    send_sse_event,
    serve_static_file,
)
from .jobs import TERMINAL_STATUSES
from .route_helpers import (
    HANZI_CHAR_RE,
    SERVER_VERSION,
    WORD_COUNT_RE,
    _bind_and_call,
    _rebuild_translated_md,
    _try_delegate,
)
from .security import (
    LOOPBACK_HOSTS,
    resolve_client_ip,
    resolve_direct_peer_ip,
    validate_outbound_base_url,
)
from .store import (
    DEFAULT_WORKSPACE_ID,
    atomic_write_json,
    atomic_write_text,
    resolve_contained_path,
    validate_slug,
    validate_workspace_id,
)
from .tls import generate_self_signed_cert, inspect_certificate
from .ws import WebSocketConnection, WebSocketProtocolError, is_websocket_upgrade


class OpsRoutesMixin:
    """Cost estimation, jobs/SSE, settings/calques, acquisition, profiles, watcher, OCR, audiobooks, scheduler, and system paths."""

    def _handle_estimate(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        payload = read_json_body(handler, allow_empty=True)
        if not isinstance(payload, dict):
            raise ValueError("Estimate payload must be a JSON object.")

        try:
            est_mod = importlib.import_module("cost_estimator")
        except ImportError as exc:
            raise HttpRequestError(501, f"Cost estimator module unavailable: {exc}") from exc

        slug = payload.get("slug")
        est_opts = {
            "provider": payload.get("provider") or payload.get("pass2_provider") or "anthropic",
            "pass1_worker_model": payload.get("pass1_worker_model") or payload.get("pass1_model"),
            "pass1_anchor_model": payload.get("pass1_anchor_model"),
            "pass2_model": payload.get("pass2_model") or payload.get("model"),
            "batch": bool(payload.get("batch", True)),
            "service_tier": payload.get("service_tier") or "standard",
            "subtext_scout": bool(payload.get("subtext_scout", False)),
            "literary_escalation": bool(payload.get("literary_escalation", False)),
        }

        if slug:
            valid_slug = self._assert_book_access(handler, str(slug))
            book_est = est_mod.estimate_book_cost(
                self.store.work_dir,
                self.store.raw_dir,
                valid_slug,
                **est_opts,
            )
            if payload.get("compare_all"):
                profiles = _bind_and_call(
                    est_mod.estimate_all_profiles,
                    {
                        "chapters_count": int(book_est["chapters_count"]),
                        "total_hanzi": int(book_est["total_hanzi"]),
                        "subtext_scout": est_opts["subtext_scout"],
                        "literary_escalation": est_opts["literary_escalation"],
                    },
                )
                send_json(
                    handler,
                    200,
                    {
                        **book_est,
                        "estimate": book_est,
                        "profiles": profiles,
                    },
                )
                return
            send_json(handler, 200, book_est)
            return

        chapters_count = int(payload.get("chapters_count") or payload.get("chapters") or 0)
        total_hanzi = int(payload.get("total_hanzi") or payload.get("hanzi_count") or 0)
        result = est_mod.estimate_cost(
            chapters_count=chapters_count,
            total_hanzi=total_hanzi,
            **est_opts,
        )
        if payload.get("compare_all"):
            profiles = _bind_and_call(
                est_mod.estimate_all_profiles,
                {
                    "chapters_count": chapters_count,
                    "total_hanzi": total_hanzi,
                    "subtext_scout": est_opts["subtext_scout"],
                    "literary_escalation": est_opts["literary_escalation"],
                },
            )
            send_json(
                handler,
                200,
                {
                    **result,
                    "estimate": result,
                    "profiles": profiles,
                },
            )
            return

        send_json(handler, 200, result)

    def _handle_jobs_list(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        q = parse_query_params(handler.path)
        slug = get_query_param(q, "slug")
        if slug:
            slug = self._assert_book_access(handler, slug)
        status = get_query_param(q, "status")
        limit = int(get_query_param(q, "limit", "100") or "100")
        allowed_slugs = self._allowed_slugs_for_request(handler)
        jobs = self.jobs.list_jobs(slug=slug, status=status, limit=limit)
        if allowed_slugs is not None:
            jobs = [j for j in jobs if not j.get("slug") or j["slug"] in allowed_slugs]
        send_json(handler, 200, {"jobs": jobs, "active_count": self.jobs.active_count()})

    def _handle_job_get(self, handler: BaseHTTPRequestHandler, params: dict[str, str]) -> None:
        q = parse_query_params(handler.path)
        log_limit = int(get_query_param(q, "log_limit", "500") or "500")
        job = self.jobs.get_job(params["job_id"], include_logs=True, log_limit=log_limit)
        if job.get("slug"):
            self._assert_book_access(handler, str(job["slug"]))
        send_json(handler, 200, job)

    def _handle_job_start(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        payload = read_json_body(handler)
        if not isinstance(payload, dict):
            raise ValueError("Job start payload must be a JSON object.")
        job_type = payload.get("job_type") or payload.get("type")
        slug = payload.get("slug")
        if isinstance(payload.get("options"), dict):
            options = dict(payload["options"])
        else:
            options = {
                k: v
                for k, v in payload.items()
                if k not in ("job_type", "type", "slug", "options")
            }
        clean_type = str(job_type or "").strip().lower()
        user = getattr(handler, "current_user", None)
        is_admin = (not self.auth.is_enabled()) or (
            isinstance(user, dict) and role_allows(str(user.get("role") or ""), "admin")
        )

        raw_base_url = options.get("base_url")
        if raw_base_url is not None and str(raw_base_url).strip():
            if not is_admin:
                raise ForbiddenError(
                    "Only administrators can specify a custom provider base_url."
                )
            prov_name = str(options.get("provider") or "").strip().lower()
            options["base_url"] = validate_outbound_base_url(
                str(raw_base_url),
                allow_private=(prov_name == "local"),
            )

        target_slug = str(slug or options.get("slug") or "").strip()
        if clean_type == "factory" and not target_slug and not is_admin:
            raise ForbiddenError(
                "Only administrators can run a multi-workspace factory job."
            )
        if clean_type == "repair_batch":
            raw_slugs = options.get("slugs")
            slug_items = (
                [s.strip() for s in raw_slugs.split(",") if s.strip()]
                if isinstance(raw_slugs, str)
                else [str(s).strip() for s in (raw_slugs or []) if str(s).strip()]
            )
            for item_slug in slug_items:
                self._assert_book_access(handler, item_slug)
        if target_slug:
            valid_slug = validate_slug(target_slug)
            if clean_type == "fetch":
                target_ws = self._resolve_write_workspace(
                    handler, options.get("workspace_id") or options.get("workspace")
                )
                if any(e["slug"] == valid_slug for e in self.store.list_catalog()):
                    self._assert_book_access(handler, valid_slug)
                else:
                    # Pre-register or tag fetched book workspace if requested
                    if target_ws != DEFAULT_WORKSPACE_ID:
                        options["workspace_id"] = target_ws
            else:
                self._assert_book_access(handler, valid_slug)
        summary = self.jobs.start_job(str(job_type or ""), slug=slug, options=options)
        send_json(handler, 201, summary)

    def _handle_job_cancel(self, handler: BaseHTTPRequestHandler, params: dict[str, str]) -> None:
        existing = self.jobs.get_job(params["job_id"], include_logs=False)
        if existing.get("slug"):
            self._assert_book_access(handler, str(existing["slug"]))
        summary = self.jobs.cancel_job(params["job_id"])
        send_json(handler, 200, summary)

    def _handle_jobs_clear(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        q = parse_query_params(handler.path)
        status = get_query_param(q, "status")
        if not status and handler.command.upper() == "POST":
            payload = read_json_body(handler, allow_empty=True)
            if isinstance(payload, dict) and payload.get("status") is not None:
                status = str(payload.get("status") or "").strip() or None
        allowed_slugs = self._allowed_slugs_for_request(handler)
        res = self.jobs.clear_history(status=status, allowed_slugs=allowed_slugs)
        send_json(handler, 200, res)

    def _handle_job_stream(self, handler: BaseHTTPRequestHandler, params: dict[str, str]) -> None:
        job_id = params["job_id"]
        existing = self.jobs.get_job(job_id, include_logs=False)
        if existing.get("slug"):
            self._assert_book_access(handler, str(existing["slug"]))
        q = self.jobs.subscribe(job_id)
        begin_sse(handler)
        try:
            while True:
                try:
                    event = q.get(timeout=15.0)
                except queue.Empty:
                    if not send_sse_comment(handler, "keepalive"):
                        break
                    continue

                evt_name = str(event.get("event") or "log")
                evt_data = event.get("data") or {}
                if not send_sse_event(handler, evt_name, evt_data):
                    break

                if (
                    evt_name == "status"
                    and evt_data.get("status") in TERMINAL_STATUSES
                    and q.empty()
                ):
                    break
        finally:
            self.jobs.unsubscribe(job_id, q)
            handler.close_connection = True

    def _handle_calques_get(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        q = parse_query_params(handler.path)
        lang = get_query_param(q, "lang", "zh") or "zh"
        send_json(handler, 200, self.store.get_calques(lang=lang))

    def _handle_calques_put(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        q = parse_query_params(handler.path)
        payload = read_json_body(handler)
        lang = (
            get_query_param(q, "lang")
            or (payload.get("lang") if isinstance(payload, dict) else None)
            or "zh"
        )
        send_json(handler, 200, self.store.save_calques(payload, lang=str(lang)))

    def _handle_settings_get(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        send_json(handler, 200, self.store.get_provider_settings())

    def _handle_settings_put(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        payload = read_json_body(handler)
        send_json(handler, 200, self.store.update_provider_settings(payload))

    def _handle_settings_delete_key(self, handler: BaseHTTPRequestHandler, params: dict[str, str]) -> None:
        send_json(handler, 200, self.store.delete_provider_key(params["provider"]))

    def _handle_settings_test_key(self, handler: BaseHTTPRequestHandler, params: dict[str, str]) -> None:
        provider = str(params.get("provider") or "").strip().lower()
        if provider not in ("gemini", "anthropic", "deepseek", "openrouter", "local", "openai"):
            raise ValueError(f"Unsupported provider: {provider!r}")
        payload = read_json_body(handler, allow_empty=True)
        if not isinstance(payload, dict):
            raise ValueError("Provider test payload must be a JSON object.")
        api_key = payload.get("api_key")
        base_url = payload.get("base_url")
        if base_url is not None and str(base_url).strip():
            base_url = validate_outbound_base_url(
                str(base_url), allow_private=(provider == "local")
            )
        model = payload.get("model")
        smoke_mod = self._import_module("00_smoke_test")
        result = smoke_mod.test_provider_connection(
            provider,
            api_key=str(api_key).strip() if api_key is not None and str(api_key).strip() else None,
            base_url=str(base_url).strip() if base_url is not None and str(base_url).strip() else None,
            model=str(model).strip() if model is not None and str(model).strip() else None,
            data_dir=self.root_dir,
        )
        send_json(handler, 200, result)

    def _import_module(self, module_name: str) -> Any:
        """Import a v4.0 module from `src/`, raising HTTP 501 if missing."""
        try:
            return importlib.import_module(module_name)
        except ImportError as exc:
            raise HttpRequestError(501, f"Module {module_name!r} unavailable: {exc}") from exc

    def _call_module(
        self,
        module_name: str,
        fn_names: tuple[str, ...],
        candidates: dict[str, Any],
    ) -> Any:
        """Import `module_name` and invoke the first available function cleanly."""
        mod = self._import_module(module_name)
        for name in fn_names:
            fn = getattr(mod, name, None)
            if callable(fn):
                return _bind_and_call(fn, candidates)
        raise HttpRequestError(
            501, f"No compatible handler ({', '.join(fn_names)}) in {module_name!r}."
        )

    def _handle_acquire_preview(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        q = parse_query_params(handler.path)
        content_type = (handler.headers.get("Content-Type") or "").lower()
        if "application/json" in content_type:
            payload = read_json_body(handler)
            if not isinstance(payload, dict):
                raise ValueError("Acquire preview payload must be a JSON object.")
            filename = str(payload.get("filename") or get_query_param(q, "filename") or "preview.txt").strip()
            raw_content = payload.get("content") if payload.get("content") is not None else payload.get("text")
            if raw_content is None:
                raise ValueError("Acquire preview JSON requires 'content' or 'text'.")
            text_val: str | None = str(raw_content)
            data_bytes = text_val.encode("utf-8")
            source_lang = str(payload.get("source_lang") or get_query_param(q, "source_lang") or "auto").strip()
        else:
            filename, data_bytes, fields = extract_upload_payload(handler)
            filename = filename or get_query_param(q, "filename") or "upload.txt"
            text_val = None
            source_lang = str(fields.get("source_lang") or get_query_param(q, "source_lang") or "auto").strip()

        result = self._call_module(
            "acquirer",
            ("preview_source", "preview_novel_source", "preview_import", "preview_upload", "preview"),
            {
                "root_dir": self.root_dir,
                "store": self.store,
                "filename": filename,
                "raw_bytes": data_bytes,
                "data_bytes": data_bytes,
                "content_bytes": data_bytes,
                "data": data_bytes,
                "content": text_val,
                "text": text_val,
                "source_lang": source_lang or "auto",
            },
        )
        send_json(handler, 200, result)

    def _handle_acquire_import(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        q = parse_query_params(handler.path)
        content_type = (handler.headers.get("Content-Type") or "").lower()
        if "application/json" in content_type:
            payload = read_json_body(handler)
            if not isinstance(payload, dict):
                raise ValueError("Acquire import payload must be a JSON object.")
            mode = str(payload.get("mode") or "paste").strip().lower()
            raw_content = payload.get("text") if payload.get("text") is not None else payload.get("content")
            if raw_content is None:
                raise ValueError("Acquire import JSON requires 'text' or 'content'.")
            text_val: str | None = str(raw_content)
            data_bytes = text_val.encode("utf-8")
            slug = payload.get("slug") or get_query_param(q, "slug")
            filename = str(
                payload.get("filename")
                or get_query_param(q, "filename")
                or (f"{slug}.txt" if slug else "pasted_novel.txt")
            ).strip()
            en_title = str(payload.get("en_title") or get_query_param(q, "en_title") or "").strip()
            zh_title = str(payload.get("zh_title") or get_query_param(q, "zh_title") or "").strip()
            author = str(payload.get("author") or get_query_param(q, "author") or "").strip() or "Unknown"
            genre = str(payload.get("genre") or get_query_param(q, "genre") or "").strip()
            book_id = str(payload.get("book_id") or get_query_param(q, "book_id") or "").strip()
            source_lang = str(payload.get("source_lang") or get_query_param(q, "source_lang") or "auto").strip()
            register_catalog = bool(
                payload.get("register_catalog", get_query_bool(q, "register_catalog", True))
            )
            overwrite = bool(payload.get("overwrite", get_query_bool(q, "overwrite", True)))
            req_workspace = payload.get("workspace_id") or payload.get("workspace") or get_query_param(q, "workspace")
        else:
            filename, data_bytes, fields = extract_upload_payload(handler)
            filename = filename or get_query_param(q, "filename") or "upload.txt"
            mode = "upload"
            text_val = None
            slug = fields.get("slug") or get_query_param(q, "slug")
            en_title = str(fields.get("en_title") or get_query_param(q, "en_title") or "").strip()
            zh_title = str(fields.get("zh_title") or get_query_param(q, "zh_title") or "").strip()
            author = str(fields.get("author") or get_query_param(q, "author") or "").strip() or "Unknown"
            genre = str(fields.get("genre") or get_query_param(q, "genre") or "").strip()
            book_id = str(fields.get("book_id") or get_query_param(q, "book_id") or "").strip()
            source_lang = str(fields.get("source_lang") or get_query_param(q, "source_lang") or "auto").strip()
            register_catalog = get_query_bool(q, "register_catalog", True)
            overwrite = get_query_bool(q, "overwrite", True)
            req_workspace = fields.get("workspace_id") or fields.get("workspace") or get_query_param(q, "workspace")

        if slug is not None and str(slug).strip():
            slug = validate_slug(str(slug).strip())
            if self.store.work_book_dir(slug).exists() or self.store.raw_book_dir(slug).exists():
                self._assert_book_access(handler, slug)
        else:
            slug = None
        target_ws = self._resolve_write_workspace(handler, req_workspace)

        fn_names = (
            ("import_pasted_text", "import_novel_source")
            if mode == "paste" and text_val is not None
            else ("import_novel_source", "import_source", "acquire_import", "import_upload")
        )
        result = self._call_module(
            "acquirer",
            fn_names,
            {
                "root_dir": self.root_dir,
                "store": self.store,
                "mode": mode,
                "filename": filename,
                "raw_bytes": data_bytes,
                "data_bytes": data_bytes,
                "content_bytes": data_bytes,
                "data": data_bytes,
                "text": text_val,
                "content": text_val,
                "slug": slug,
                "en_title": en_title,
                "zh_title": zh_title,
                "author": author,
                "genre": genre,
                "book_id": book_id,
                "source_lang": source_lang or "auto",
                "register_catalog": register_catalog,
                "overwrite": overwrite,
                "workspace_id": target_ws,
            },
        )
        if isinstance(result, dict) and result.get("slug"):
            self.db.set_book_workspace(str(result["slug"]), target_ws)
        send_json(handler, 201, result)

    def _handle_book_append_chapters(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        q = parse_query_params(handler.path)
        content_type = (handler.headers.get("Content-Type") or "").lower()
        if "application/json" in content_type:
            payload = read_json_body(handler)
            if not isinstance(payload, dict):
                raise ValueError("Append chapters payload must be a JSON object.")
            raw_content = payload.get("text") if payload.get("text") is not None else payload.get("content")
            if raw_content is None:
                raise ValueError("Append chapters JSON requires 'text' or 'content'.")
            text_val: str | None = str(raw_content)
            data_bytes: bytes | None = None
            filename = str(
                payload.get("filename")
                or get_query_param(q, "filename")
                or "append.txt"
            ).strip()
            source_lang = str(
                payload.get("source_lang") or get_query_param(q, "source_lang") or "auto"
            ).strip()
            skip_duplicates = bool(
                payload.get("skip_duplicates", get_query_bool(q, "skip_duplicates", True))
            )
        else:
            filename, data_bytes, fields = extract_upload_payload(handler)
            filename = filename or get_query_param(q, "filename") or "append.txt"
            text_val = None
            source_lang = str(
                fields.get("source_lang") or get_query_param(q, "source_lang") or "auto"
            ).strip()
            raw_skip = fields.get("skip_duplicates")
            if raw_skip is not None:
                skip_duplicates = str(raw_skip).strip().lower() not in ("0", "false", "no", "off")
            else:
                skip_duplicates = get_query_bool(q, "skip_duplicates", True)

        acquirer_mod = self._import_module("acquirer")
        result = acquirer_mod.append_chapters_to_book(
            root_dir=self.root_dir,
            slug=slug,
            filename=filename,
            raw_bytes=data_bytes,
            text=text_val,
            source_lang=source_lang or "auto",
            skip_duplicates=skip_duplicates,
        )
        try:
            reader_api_mod = importlib.import_module("server.reader_api")
            if hasattr(reader_api_mod, "invalidate_book_cache"):
                reader_api_mod.invalidate_book_cache(self.store.work_dir, slug)
        except Exception:
            pass
        self.db.sync_single_book(slug, self.root_dir)
        send_json(handler, 200, result)

    def _handle_profiles_list(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        result = self._call_module(
            "prompt_profiles",
            ("list_profiles", "get_profiles", "load_profiles"),
            {"root_dir": self.root_dir, "work_dir": self.store.work_dir, "store": self.store},
        )
        if isinstance(result, list):
            result = {"profiles": result, "count": len(result)}
        send_json(handler, 200, result)

    def _handle_profiles_upsert(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        payload = read_json_body(handler)
        if not isinstance(payload, dict):
            raise ValueError("Profile payload must be a JSON object.")
        profile_obj = dict(payload)
        if not str(profile_obj.get("id") or "").strip():
            name_seed = str(profile_obj.get("name") or profile_obj.get("label") or "").strip()
            if name_seed:
                derived = re.sub(r"[^a-z0-9]+", "_", name_seed.lower()).strip("_")[:48]
                if not derived or not derived[0].isalnum():
                    derived = f"custom_{abs(hash(name_seed)) % 100000}"
                profile_obj["id"] = derived
        if not profile_obj.get("pass2_model") and profile_obj.get("model"):
            profile_obj["pass2_model"] = profile_obj["model"]
        if not profile_obj.get("pass1_anchor_model") and profile_obj.get("anchor_model"):
            profile_obj["pass1_anchor_model"] = profile_obj["anchor_model"]

        mod = self._import_module("prompt_profiles")
        for name in ("save_custom_profile", "save_profile", "upsert_profile", "create_profile", "add_profile"):
            fn = getattr(mod, name, None)
            if callable(fn):
                sig = inspect.signature(fn)
                candidates: dict[str, Any] = {
                    "root_dir": self.root_dir,
                    "work_dir": self.store.work_dir,
                    "store": self.store,
                    "profile": profile_obj,
                    "profile_data": profile_obj,
                    "data": profile_obj,
                    "payload": profile_obj,
                }
                for k, v in profile_obj.items():
                    if k in sig.parameters and k not in candidates:
                        candidates[k] = v
                saved = _bind_and_call(fn, candidates)
                resp = (
                    {"saved": True, "profile": saved, **saved}
                    if isinstance(saved, dict)
                    else saved
                )
                send_json(handler, 200, resp)
                return
        raise HttpRequestError(501, "No compatible profile save function in 'prompt_profiles'.")

    def _handle_profiles_delete(self, handler: BaseHTTPRequestHandler, params: dict[str, str]) -> None:
        profile_id = params["profile_id"].strip()
        result = self._call_module(
            "prompt_profiles",
            ("delete_custom_profile", "delete_profile", "remove_profile"),
            {
                "root_dir": self.root_dir,
                "work_dir": self.store.work_dir,
                "store": self.store,
                "profile_id": profile_id,
                "id": profile_id,
            },
        )
        if result is False:
            raise FileNotFoundError(f"Custom profile not found: {profile_id!r}")
        if isinstance(result, bool):
            result = {"deleted": profile_id}
        send_json(handler, 200, result)

    def _require_watcher(self) -> Any:
        if self.watcher is None:
            raise HttpRequestError(501, "InboxWatcher module is unavailable.")
        return self.watcher

    def _handle_watcher_status(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        watcher = self._require_watcher()
        fn = getattr(watcher, "status", None) or getattr(watcher, "get_status", None)
        if not callable(fn):
            raise HttpRequestError(501, "InboxWatcher.status() unavailable.")
        send_json(handler, 200, fn())

    def _handle_watcher_start(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        watcher = self._require_watcher()
        payload = read_json_body(handler, allow_empty=True)
        if not isinstance(payload, dict):
            raise ValueError("Watcher start payload must be a JSON object.")
        res = _bind_and_call(watcher.start, payload)
        if res is None and callable(getattr(watcher, "status", None)):
            res = watcher.status()
        send_json(handler, 200, res)

    def _handle_watcher_stop(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        watcher = self._require_watcher()
        res = watcher.stop()
        if res is None and callable(getattr(watcher, "status", None)):
            res = watcher.status()
        send_json(handler, 200, res)

    def _handle_watcher_scan(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        watcher = self._require_watcher()
        payload = read_json_body(handler, allow_empty=True)
        if not isinstance(payload, dict):
            raise ValueError("Watcher scan payload must be a JSON object.")
        if "auto_launch" in payload:
            watcher.auto_launch = bool(payload["auto_launch"])
        fn = getattr(watcher, "scan_once", None) or getattr(watcher, "scan", None)
        if not callable(fn):
            raise HttpRequestError(501, "InboxWatcher.scan_once() unavailable.")
        res = _bind_and_call(fn, payload)
        if isinstance(res, list):
            status_data = watcher.status() if callable(getattr(watcher, "status", None)) else {}
            res = {**status_data, "events": res}
        send_json(handler, 200, res)

    def _handle_audiobook_backends(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        mod = self._import_module("audiobook")
        send_json(handler, 200, mod.list_backends())

    def _handle_audiobook_status(self, handler: BaseHTTPRequestHandler, params: dict[str, str]) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        mod = self._import_module("audiobook")
        status_data = mod.get_audiobook_status(self.root_dir, slug)
        if status_data.get("has_m4b"):
            status_data["m4b_url"] = f"/api/books/{slug}/download/m4b"
        if status_data.get("has_mp3_zip"):
            status_data["mp3_zip_url"] = f"/api/books/{slug}/download/mp3_zip"
        send_json(handler, 200, status_data)

    def _handle_languages_list(
        self, handler: BaseHTTPRequestHandler, _params: dict[str, str]
    ) -> None:
        lp = self._import_module("lang_profiles")
        send_json(
            handler,
            200,
            {
                "source_languages": lp.list_source_languages(),
                "target_languages": lp.list_target_languages(),
            },
        )

    def _handle_ocr_import(
        self, handler: BaseHTTPRequestHandler, _params: dict[str, str]
    ) -> None:
        q = parse_query_params(handler.path)
        filename, data_bytes, fields = extract_upload_payload(handler)
        if not data_bytes:
            raise ValueError("OCR import requires a non-empty image or CBZ/ZIP upload.")
        safe_name = Path(filename or get_query_param(q, "filename") or "page.png").name
        raw_slug = str(fields.get("slug") or get_query_param(q, "slug") or Path(safe_name).stem).lower()
        cleaned_slug = re.sub(r"[^a-z0-9_-]+", "_", raw_slug).strip("_-")[:48] or "ocr_book"
        slug = validate_slug(cleaned_slug)
        req_workspace = fields.get("workspace_id") or fields.get("workspace") or get_query_param(q, "workspace")
        if (
            self.store.work_book_dir(slug).exists()
            or self.store.raw_book_dir(slug).exists()
            or any(e["slug"] == slug for e in self.store.list_catalog())
        ):
            self._assert_book_access(handler, slug)
        target_ws = self._resolve_write_workspace(handler, req_workspace)
        provider = str(fields.get("provider") or get_query_param(q, "provider") or "gemini").strip()
        model = str(fields.get("model") or get_query_param(q, "model") or "").strip() or None
        source_lang = str(fields.get("source_lang") or get_query_param(q, "source_lang") or "auto").strip()
        mode = str(fields.get("mode") or get_query_param(q, "mode") or "novel_page").strip()

        mod = self._import_module("ocr_import")
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_file = Path(tmpdir) / safe_name
            tmp_file.write_bytes(data_bytes)
            result = mod.ocr_archive_to_book(
                tmp_file,
                self.root_dir,
                slug=slug,
                source_lang=source_lang,
                provider=provider,
                model=model,
                mode=mode,
            )
        self.db.set_book_workspace(slug, target_ws)
        send_json(handler, 201, result)

    def _handle_book_illustrations_list(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        ill_dir = resolve_contained_path(self.store.work_book_dir(slug), "illustrations")
        manifest_path = ill_dir / "illustrations_manifest.json"
        items: list[dict[str, Any]] = []
        if manifest_path.is_file():
            try:
                loaded = json.loads(manifest_path.read_text(encoding="utf-8"))
                if isinstance(loaded, list):
                    items = [i for i in loaded if isinstance(i, dict)]
                elif isinstance(loaded, dict):
                    raw_list = loaded.get("illustrations")
                    if not isinstance(raw_list, list):
                        raw_list = loaded.get("pages")
                    if isinstance(raw_list, list):
                        items = [dict(i) for i in raw_list if isinstance(i, dict)]
            except (OSError, json.JSONDecodeError):
                items = []
        if not items and ill_dir.is_dir():
            for p in sorted(ill_dir.iterdir()):
                if p.is_file() and p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp", ".gif"):
                    items.append({"chapter_index": 0, "filename": p.name, "alt": p.stem})

        for item in items:
            if isinstance(item, dict) and item.get("filename"):
                fn_enc = urllib.parse.quote(str(item["filename"]), safe="")
                item["url"] = f"/api/books/{slug}/illustrations/{fn_enc}"
        send_json(handler, 200, {"slug": slug, "illustrations": items, "count": len(items)})

    def _handle_book_illustration_file(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        ill_dir = resolve_contained_path(self.store.work_book_dir(slug), "illustrations")
        rel_name = Path(params["filename"]).name
        is_svg = Path(rel_name).suffix.lower() == ".svg"
        extra_hdrs = (
            {"Content-Security-Policy": "sandbox; default-src 'none'"}
            if is_svg
            else None
        )
        if not serve_static_file(
            handler,
            ill_dir,
            rel_name,
            download_name=rel_name if is_svg else None,
            cache_control="private, max-age=3600",
            extra_headers=extra_hdrs,
        ):
            raise FileNotFoundError(f"Illustration not found: {rel_name!r}")

    def _handle_audiobook_cast_get(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        book_dir = self.store.work_book_dir(slug)
        cast_mod = self._import_module("audiobook_cast")
        cast = cast_mod.load_voice_cast(book_dir)
        if cast is None:
            bible_path = resolve_contained_path(book_dir, "story_bible.json")
            bible = json.loads(bible_path.read_text(encoding="utf-8")) if bible_path.is_file() else None
            cast = cast_mod.build_default_voice_cast(bible)
            generated = True
        else:
            generated = False
        send_json(handler, 200, {"slug": slug, "generated": generated, "cast": cast})

    def _handle_audiobook_cast_put(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        payload = read_json_body(handler)
        if not isinstance(payload, dict):
            raise ValueError("Voice cast payload must be a JSON object.")
        cast_obj = payload.get("cast") if isinstance(payload.get("cast"), dict) else payload
        cast_mod = self._import_module("audiobook_cast")
        saved_path = cast_mod.save_voice_cast(self.store.work_book_dir(slug), cast_obj)
        send_json(handler, 200, {"slug": slug, "saved": True, "path": str(saved_path), "cast": cast_obj})

    def _handle_audiobook_cast_auto(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        payload = read_json_body(handler, allow_empty=True)
        if not isinstance(payload, dict):
            raise ValueError("Auto-cast payload must be a JSON object.")
        book_dir = self.store.work_book_dir(slug)
        bible_path = resolve_contained_path(book_dir, "story_bible.json")
        bible = json.loads(bible_path.read_text(encoding="utf-8")) if bible_path.is_file() else None
        cast_mod = self._import_module("audiobook_cast")
        cast = cast_mod.build_default_voice_cast(
            bible,
            backend=str(payload.get("backend") or "edge"),
            target_lang=str(payload.get("target_lang") or "en"),
            narrator_voice=payload.get("narrator_voice"),
        )
        if bool(payload.get("save", True)):
            cast_mod.save_voice_cast(book_dir, cast)
        send_json(handler, 200, {"slug": slug, "cast": cast})

    def _handle_audiobook_script_preview(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        payload = read_json_body(handler, allow_empty=True)
        if not isinstance(payload, dict):
            raise ValueError("Script preview payload must be a JSON object.")
        book_dir = self.store.work_book_dir(slug)
        text = payload.get("text")
        script_cache_path: Path | None = None
        if text is None:
            idx = int(payload.get("chapter_index") or 1)
            translated_path = resolve_contained_path(book_dir, "translated.json")
            if not translated_path.is_file():
                raise FileNotFoundError(f"translated.json not found for slug {slug!r}.")
            tr_data = json.loads(translated_path.read_text(encoding="utf-8"))
            ch = next(
                (c for c in (tr_data.get("chapters") or []) if isinstance(c, dict) and int(c.get("index", -1)) == idx),
                None,
            )
            if ch is None:
                raise FileNotFoundError(f"Translated chapter {idx} not found for slug {slug!r}.")
            text = str(ch.get("translation") or "")
            script_cache_path = resolve_contained_path(book_dir, "audio", "scripts", f"ch_{idx:04d}_llm.json")

        bible_path = resolve_contained_path(book_dir, "story_bible.json")
        bible = json.loads(bible_path.read_text(encoding="utf-8")) if bible_path.is_file() else {}
        characters = list(bible.get("characters") or []) if isinstance(bible, dict) else []
        use_llm = bool(payload.get("use_llm_tagger") or payload.get("llm_dialogue_tagger"))
        tagger_provider = str(payload.get("tagger_provider") or "anthropic").strip() or "anthropic"
        tagger_model = str(payload.get("tagger_model") or "").strip() or None
        only_ambiguous = bool(payload.get("only_ambiguous", False))

        cast_mod = self._import_module("audiobook_cast")
        segments = cast_mod.parse_chapter_script_smart(
            str(text),
            characters=characters,
            use_llm_tagger=use_llm,
            llm_provider=tagger_provider,
            llm_model=tagger_model,
            only_ambiguous=only_ambiguous,
            cache_path=script_cache_path,
        )
        llm_tagged_count = sum(1 for s in segments if isinstance(s, dict) and s.get("attribution") == "llm")
        send_json(
            handler,
            200,
            {
                "slug": slug,
                "segments": segments,
                "count": len(segments),
                "tagger_mode": "llm" if use_llm else "heuristic",
                "llm_tagged_count": llm_tagged_count,
            },
        )

    def _handle_windows_scheduler_status(
        self, handler: BaseHTTPRequestHandler, _params: dict[str, str]
    ) -> None:
        mod = self._import_module("windows_scheduler")
        send_json(handler, 200, mod.get_scheduler_overview(self.root_dir))

    def _handle_windows_scheduler_install(
        self, handler: BaseHTTPRequestHandler, _params: dict[str, str]
    ) -> None:
        payload = read_json_body(handler, allow_empty=True)
        if not isinstance(payload, dict):
            raise ValueError("Scheduler install payload must be a JSON object.")
        mod = self._import_module("windows_scheduler")
        target = str(payload.get("target") or "tracker").strip().lower()
        dry_run = bool(payload.get("dry_run", False))
        if target == "server":
            res = mod.install_logon_server_task(
                self.root_dir,
                host=str(payload.get("host") or self.host),
                port=int(payload.get("port") or self.port),
                tls=bool(payload.get("tls", self.tls_enabled)),
                require_auth=bool(payload.get("require_auth", self.require_auth)),
                lan=bool(payload.get("lan", self.lan_mode)),
                dry_run=dry_run,
            )
        else:
            res = mod.install_tracker_task(
                self.root_dir,
                interval_minutes=int(payload.get("interval_minutes") or 60),
                dry_run=dry_run,
                dry_run_flag=bool(payload.get("tracker_dry_run", False)),
            )
        send_json(handler, 200, res)

    def _handle_windows_scheduler_remove(
        self, handler: BaseHTTPRequestHandler, _params: dict[str, str]
    ) -> None:
        payload = read_json_body(handler, allow_empty=True)
        if not isinstance(payload, dict):
            raise ValueError("Scheduler remove payload must be a JSON object.")
        mod = self._import_module("windows_scheduler")
        target = str(payload.get("target") or "tracker").strip().lower()
        dry_run = bool(payload.get("dry_run", False))
        res = (
            mod.remove_logon_server_task(dry_run=dry_run)
            if target == "server"
            else mod.remove_tracker_task(dry_run=dry_run)
        )
        send_json(handler, 200, res)

    def _handle_windows_scheduler_run_now(
        self, handler: BaseHTTPRequestHandler, _params: dict[str, str]
    ) -> None:
        payload = read_json_body(handler, allow_empty=True)
        if not isinstance(payload, dict):
            raise ValueError("Scheduler run-now payload must be a JSON object.")
        mod = self._import_module("windows_scheduler")
        target = str(payload.get("target") or "tracker").strip().lower()
        task_name = mod.TASK_NAME_SERVER if target == "server" else mod.TASK_NAME_TRACKER
        send_json(handler, 200, mod.run_task_now(task_name))

    def _handle_system_paths(
        self, handler: BaseHTTPRequestHandler, _params: dict[str, str]
    ) -> None:
        send_json(
            handler,
            200,
            {
                "root_dir": str(self.root_dir.resolve()),
                "raw_dir": str(self.store.raw_dir.resolve()),
                "work_dir": str(self.store.work_dir.resolve()),
                "library_dir": str(self.store.library_dir.resolve()),
                "is_windows": os.name == "nt",
            },
        )

    def _handle_system_open_folder(
        self, handler: BaseHTTPRequestHandler, _params: dict[str, str]
    ) -> None:
        payload = read_json_body(handler, allow_empty=True)
        if not isinstance(payload, dict):
            raise ValueError("Open folder payload must be a JSON object.")

        slug_raw = str(payload.get("slug") or "").strip()
        target = str(payload.get("target") or "work").strip().lower()
        dry_run = bool(payload.get("dry_run", False))

        if slug_raw:
            slug = self._assert_book_access(handler, slug_raw)
            target_dir = self.store.work_book_dir(slug)
        elif target == "library":
            target_dir = self.store.library_dir
        elif target == "raw":
            target_dir = self.store.raw_dir
        elif target == "root":
            target_dir = self.root_dir
        else:
            target_dir = self.store.work_dir

        resolved_target = target_dir.resolve()
        resolved_root = self.root_dir.resolve()
        if resolved_target != resolved_root and not resolved_target.is_relative_to(resolved_root):
            raise ValueError("Target folder escapes workspace root.")
        resolved_target.mkdir(parents=True, exist_ok=True)

        direct_ip = resolve_direct_peer_ip(handler)
        opened = False
        if not dry_run and direct_ip in LOOPBACK_HOSTS:
            if os.name == "nt":
                startfile = getattr(os, "startfile", None)
                if callable(startfile):
                    startfile(str(resolved_target))
                    opened = True
            elif sys.platform == "darwin":
                import subprocess as _sp

                _sp.Popen(["open", str(resolved_target)])
                opened = True
            else:
                import shutil as _sh
                import subprocess as _sp

                if _sh.which("xdg-open"):
                    _sp.Popen(["xdg-open", str(resolved_target)])
                    opened = True

        send_json(
            handler,
            200,
            {
                "ok": True,
                "opened": opened,
                "path": str(resolved_target),
            },
        )

    def _handle_system_shutdown(
        self, handler: BaseHTTPRequestHandler, _params: dict[str, str]
    ) -> None:
        if not self.auth.is_enabled():
            client_ip = resolve_client_ip(handler, trust_proxy=self.trust_proxy)
            if self.lan_mode or client_ip not in LOOPBACK_HOSTS:
                raise ForbiddenError(
                    "Shutdown endpoint is restricted to localhost when authentication is disabled."
                )

        payload = read_json_body(handler, allow_empty=True)
        if not isinstance(payload, dict):
            raise ValueError("Shutdown payload must be a JSON object.")

        force = bool(payload.get("force", False))
        dry_run = bool(payload.get("dry_run", False))
        active = self.jobs.active_job_count()
        if active > 0 and not force:
            send_error_json(
                handler,
                409,
                f"{active} job(s) are still running.",
                extra={"active_jobs": active, "requires_force": True},
            )
            return

        if dry_run:
            send_json(
                handler,
                200,
                {
                    "ok": True,
                    "shutting_down": False,
                    "dry_run": True,
                    "active_jobs": active,
                },
            )
            return

        send_json(
            handler,
            200,
            {
                "ok": True,
                "shutting_down": True,
                "active_jobs": active,
            },
        )
        t = threading.Timer(0.25, self.shutdown)
        t.daemon = True
        t.start()

    def _handle_demo_install(
        self, handler: BaseHTTPRequestHandler, _params: dict[str, str]
    ) -> None:
        read_json_body(handler, allow_empty=True)
        target_ws = self._resolve_write_workspace(handler)
        demo_mod = self._import_module("demo_book")
        result = demo_mod.install_demo_book(self.root_dir, workspace_id=target_ws)
        try:
            self.db.sync_single_book(str(result["slug"]), self.root_dir)
        except Exception:
            pass
        send_json(handler, 201, result)

