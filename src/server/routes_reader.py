"""Chapter reader, persistence, boilerplate removal, audit, replace, and re-translation handlers."""

from __future__ import annotations

import base64
import hmac
import importlib
import json
import os
import platform
import queue
import re
import secrets
import sys
import tempfile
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
from .security import resolve_client_ip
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


class ReaderRoutesMixin:
    """Chapter reader, persistence, boilerplate removal, audit, replace, and re-translation handlers."""

    def _reader_paths(self, slug: str) -> tuple[Path, Path, Path]:
        valid = validate_slug(slug)
        work_dir = self.store.work_book_dir(valid)
        return (
            resolve_contained_path(work_dir, "chapters.json"),
            resolve_contained_path(work_dir, "translated.json"),
            resolve_contained_path(work_dir, "story_bible.json"),
        )

    def _handle_book_boilerplate_get(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        chapters_path, _, _ = self._reader_paths(slug)
        if not chapters_path.is_file():
            send_json(handler, 200, {"slug": slug, "candidates": []})
            return
        raw = json.loads(chapters_path.read_text(encoding="utf-8"))
        chapters = raw if isinstance(raw, list) else []
        ingest_mod = self._import_module("01_ingest")
        candidates = ingest_mod.detect_repeated_boilerplate(chapters)
        send_json(handler, 200, {"slug": slug, "candidates": candidates})

    def _handle_book_boilerplate_remove(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        payload = read_json_body(handler)
        if not isinstance(payload, dict) or not isinstance(payload.get("lines"), list):
            raise ValueError("Payload must include a 'lines' array.")
        selected = [str(x).strip() for x in payload["lines"] if str(x).strip()]
        if not selected:
            raise ValueError("Select at least one line to remove.")
        chapters_path, _, _ = self._reader_paths(slug)
        if not chapters_path.is_file():
            raise FileNotFoundError(f"chapters.json not found for {slug!r}.")
        raw = json.loads(chapters_path.read_text(encoding="utf-8"))
        chapters = raw if isinstance(raw, list) else []
        ingest_mod = self._import_module("01_ingest")
        updated, stats = ingest_mod.remove_selected_boilerplate_lines(chapters, selected)
        atomic_write_json(chapters_path, updated, backup=True)
        try:
            reader_api_mod = self._import_module("server.reader_api")
            reader_api_mod.invalidate_book_cache(self.store.work_dir, slug)
        except Exception:
            pass
        try:
            self.db.sync_single_book(slug, self.root_dir)
        except Exception:
            pass
        remaining = ingest_mod.detect_repeated_boilerplate(updated)
        send_json(
            handler,
            200,
            {
                "ok": True,
                "slug": slug,
                "stats": stats,
                "remaining_candidates": remaining,
            },
        )

    def _handle_chapters_list(self, handler: BaseHTTPRequestHandler, params: dict[str, str]) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        chapters_path, translated_path, _ = self._reader_paths(slug)
        q = parse_query_params(handler.path)
        page = max(1, int(get_query_param(q, "page", "1") or "1"))
        page_size = max(1, min(2000, int(get_query_param(q, "page_size", "50") or "50")))
        search = (get_query_param(q, "q") or get_query_param(q, "search") or "").strip()
        qa_filter = (get_query_param(q, "qa_status") or get_query_param(q, "status") or "").strip()

        handled, result = _try_delegate(
            "server.reader_api",
            ("list_chapters", "get_chapters"),
            {
                "work_dir": self.store.work_dir,
                "slug": slug,
                "page": page,
                "page_size": page_size,
                "status": qa_filter or None,
                "search": search or None,
            },
        )
        if handled:
            send_json(handler, 200, result)
            return

        if not chapters_path.is_file() and not translated_path.is_file():
            raise FileNotFoundError(f"No chapters or translation data found for {slug!r}.")

        raw_list = json.loads(chapters_path.read_text(encoding="utf-8")) if chapters_path.is_file() else []
        tr_payload = json.loads(translated_path.read_text(encoding="utf-8")) if translated_path.is_file() else {}
        tr_by_idx = {
            int(ch["index"]): ch
            for ch in (tr_payload.get("chapters") or [])
            if isinstance(ch, dict) and "index" in ch
        }
        raw_by_idx = {
            int(ch["index"]): ch
            for ch in raw_list
            if isinstance(ch, dict) and "index" in ch
        }
        all_indices = sorted(set(raw_by_idx) | set(tr_by_idx))
        items: list[dict[str, Any]] = []
        for idx in all_indices:
            raw_ch = raw_by_idx.get(idx, {})
            tr_ch = tr_by_idx.get(idx, {})
            translation = str(tr_ch.get("translation", ""))
            first_line = next((ln.strip() for ln in translation.splitlines() if ln.strip()), "")
            qa_status = str(tr_ch.get("qa_status") or ("untranslated" if not tr_ch else "unknown"))
            item = {
                "index": idx,
                "source_title": raw_ch.get("title") or tr_ch.get("source_title") or f"Chapter {idx}",
                "translated_title": first_line.lstrip("# ").strip() if first_line.startswith("##") else "",
                "hanzi_count": int(raw_ch.get("hanzi_count") or tr_ch.get("hanzi_count") or 0),
                "english_word_count": int(tr_ch.get("english_word_count") or 0),
                "completeness_ratio": tr_ch.get("completeness_ratio"),
                "qa_status": qa_status,
                "qa_issues": tr_ch.get("qa_issues") or [],
                "retries": int(tr_ch.get("retries") or 0),
                "has_translation": bool(translation.strip()),
            }
            if qa_filter and qa_status.lower() != qa_filter:
                continue
            if search:
                hay = f"{idx} {item['source_title']} {item['translated_title']}".lower()
                if search not in hay:
                    continue
            items.append(item)

        total = len(items)
        start = (page - 1) * page_size
        end = start + page_size
        send_json(
            handler,
            200,
            {
                "slug": slug,
                "total": total,
                "page": page,
                "page_size": page_size,
                "chapters": items[start:end],
            },
        )

    def _handle_chapter_get(self, handler: BaseHTTPRequestHandler, params: dict[str, str]) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        try:
            idx = int(params["index"])
        except ValueError as exc:
            raise ValueError(f"Invalid chapter index: {params['index']!r}") from exc

        chapters_path, translated_path, bible_path = self._reader_paths(slug)
        handled, result = _try_delegate(
            "server.reader_api",
            ("get_chapter",),
            {
                "work_dir": self.store.work_dir,
                "slug": slug,
                "index": idx,
            },
        )
        if handled:
            db_ch = self.db.get_chapter(slug, idx)
            if isinstance(result, dict):
                result["version"] = int(db_ch["version"]) if db_ch else 1
            send_json(handler, 200, result)
            return

        raw_ch = None
        if chapters_path.is_file():
            for ch in json.loads(chapters_path.read_text(encoding="utf-8")):
                if isinstance(ch, dict) and int(ch.get("index", -1)) == idx:
                    raw_ch = ch
                    break

        tr_ch = None
        if translated_path.is_file():
            tr_data = json.loads(translated_path.read_text(encoding="utf-8"))
            for ch in tr_data.get("chapters") or []:
                if isinstance(ch, dict) and int(ch.get("index", -1)) == idx:
                    tr_ch = ch
                    break

        if raw_ch is None and tr_ch is None:
            raise FileNotFoundError(f"Chapter {idx} not found for slug {slug!r}.")

        db_ch = self.db.get_chapter(slug, idx)
        send_json(
            handler,
            200,
            {
                "slug": slug,
                "index": idx,
                "raw": raw_ch,
                "translated": tr_ch,
                "version": int(db_ch["version"]) if db_ch else 1,
            },
        )

    def _persist_chapter_translation(
        self,
        slug: str,
        idx: int,
        clean_translation: str,
        *,
        expected_version: int | None = None,
        editor_name: str = "studio",
        edit_comment: str = "",
        qa_status: str | None = None,
        tl_notes: Any = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Persist chapter translation to SQLite OCC, `translated.json`, and `translated.md`."""
        _, translated_path, _ = self._reader_paths(slug)
        if not translated_path.is_file():
            raise FileNotFoundError(f"translated.json not found for slug {slug!r}.")

        # Sanitize before SQLite persistence so DB, FTS, translated.json, and CRDT stay byte-identical
        try:
            qa_mod = self._import_module("qa_utils")
            sanitize_fn = getattr(qa_mod, "sanitize_chapter_markdown", None)
            if callable(sanitize_fn):
                sanitized = sanitize_fn(clean_translation)
                if isinstance(sanitized, str) and sanitized.strip():
                    clean_translation = sanitized
        except Exception:
            pass

        # Seed SQLite chapter row if absent so OCC checks work on first edit
        if self.db.get_chapter(slug, idx) is None:
            try:
                existing_ch: dict[str, Any] | None = None
                seeded_ok, seeded_res = _try_delegate(
                    "server.reader_api",
                    ("get_chapter",),
                    {
                        "work_dir": self.store.work_dir,
                        "slug": slug,
                        "index": idx,
                    },
                )
                if seeded_ok and isinstance(seeded_res, dict):
                    existing_ch = seeded_res
                else:
                    existing_tr = json.loads(translated_path.read_text(encoding="utf-8"))
                    existing_ch = next(
                        (
                            c
                            for c in (existing_tr.get("chapters") or [])
                            if isinstance(c, dict) and int(c.get("index", -1)) == idx
                        ),
                        None,
                    )
                if existing_ch is not None:
                    self.db.save_chapter_occ(
                        slug,
                        idx,
                        str(existing_ch.get("translation") or ""),
                        expected_version=None,
                        editor="sync",
                        en_title=str(existing_ch.get("en_title") or ""),
                        qa_status=str(existing_ch.get("qa_status") or "passed_first_try"),
                        qa_issues=list(existing_ch.get("qa_issues") or []),
                    )
            except Exception:
                pass

        saved_db = self.db.save_chapter_occ(
            slug,
            idx,
            clean_translation,
            expected_version=expected_version,
            editor=editor_name,
            comment=edit_comment,
            qa_status=str(qa_status or "manual_edit"),
        )

        handled, result = _try_delegate(
            "server.reader_api",
            ("update_chapter_translation", "update_chapter", "save_chapter", "put_chapter"),
            {
                "work_dir": self.store.work_dir,
                "slug": slug,
                "index": idx,
                "translation": clean_translation,
                "tl_notes": tl_notes,
            },
        )
        if handled:
            if isinstance(result, dict):
                result["version"] = int(saved_db["version"])
            self.collab.broadcast(
                "chapter_updated",
                {"slug": slug, "index": idx, "version": int(saved_db["version"]), "editor": editor_name},
            )
            return saved_db, result

        tr_data = json.loads(translated_path.read_text(encoding="utf-8"))
        chapters = tr_data.get("chapters") or []
        target = next(
            (ch for ch in chapters if isinstance(ch, dict) and int(ch.get("index", -1)) == idx),
            None,
        )
        if target is None:
            raise FileNotFoundError(f"Translated chapter {idx} not found for slug {slug!r}.")

        word_count = len(WORD_COUNT_RE.findall(clean_translation))
        hanzi_count = int(target.get("hanzi_count") or 0)
        ratio = round(word_count / hanzi_count, 4) if hanzi_count > 0 else 0.0

        target["translation"] = clean_translation
        target["english_word_count"] = word_count
        target["completeness_ratio"] = ratio
        if qa_status is not None:
            target["qa_status"] = str(qa_status)
        elif HANZI_CHAR_RE.search(clean_translation):
            target["qa_status"] = "edited_needs_review"
        else:
            target["qa_status"] = "manual_edit"
            target["qa_issues"] = []

        atomic_write_json(translated_path, tr_data, backup=True)
        try:
            reader_api_mod = self._import_module("server.reader_api")
            reader_api_mod.invalidate_book_cache(self.store.work_dir, slug)
        except Exception:
            pass
        md_path = resolve_contained_path(self.store.work_book_dir(slug), "translated.md")
        atomic_write_text(md_path, _rebuild_translated_md(chapters), backup=False)

        self.collab.broadcast(
            "chapter_updated",
            {"slug": slug, "index": idx, "version": int(saved_db["version"]), "editor": editor_name},
        )
        return saved_db, {"slug": slug, "index": idx, "version": int(saved_db["version"]), "chapter": target}

    def _handle_chapter_put(self, handler: BaseHTTPRequestHandler, params: dict[str, str]) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        try:
            idx = int(params["index"])
        except ValueError as exc:
            raise ValueError(f"Invalid chapter index: {params['index']!r}") from exc

        payload = read_json_body(handler)
        if not isinstance(payload, dict):
            raise ValueError("Chapter update payload must be a JSON object.")

        translation = payload.get("translation")
        if translation is None or not str(translation).strip():
            raise ValueError("Chapter update requires non-empty 'translation'.")
        clean_translation = str(translation).strip()

        raw_expected = payload.get("expected_version")
        expected_version = int(raw_expected) if raw_expected is not None and str(raw_expected).strip() != "" else None
        user_obj = getattr(handler, "current_user", None)
        editor_name = (
            str(user_obj.get("username") or "").strip()
            if isinstance(user_obj, dict)
            else ""
        ) or "studio"
        edit_comment = str(payload.get("comment") or "").strip()
        qa_status = str(payload["qa_status"]) if "qa_status" in payload else None

        saved_db, response_body = self._persist_chapter_translation(
            slug,
            idx,
            clean_translation,
            expected_version=expected_version,
            editor_name=editor_name,
            edit_comment=edit_comment,
            qa_status=qa_status,
            tl_notes=payload.get("tl_notes"),
        )
        self.collab.reset_room(
            slug,
            idx,
            text=clean_translation,
            version=int(saved_db["version"]),
            editor=editor_name,
        )
        send_json(handler, 200, response_body)

    def _handle_book_audit(self, handler: BaseHTTPRequestHandler, params: dict[str, str]) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        chapters_path, translated_path, bible_path = self._reader_paths(slug)
        if not translated_path.is_file():
            raise FileNotFoundError(f"translated.json not found for slug {slug!r}.")

        refresh = get_query_bool(parse_query_params(handler.path), "refresh", False)
        handled, result = _try_delegate(
            "server.reader_api",
            ("run_book_audit", "get_audit", "run_audit", "audit_book"),
            {
                "work_dir": self.store.work_dir,
                "slug": slug,
                "force_refresh": refresh,
            },
        )
        if handled:
            send_json(handler, 200, result)
            return

        audit_mod = importlib.import_module("05_audit")
        translated_data = json.loads(translated_path.read_text(encoding="utf-8"))
        raw_chapters = (
            json.loads(chapters_path.read_text(encoding="utf-8"))
            if chapters_path.is_file()
            else None
        )
        bible = (
            json.loads(bible_path.read_text(encoding="utf-8"))
            if bible_path.is_file()
            else None
        )
        report = audit_mod.audit_translations(
            translated_data, raw_chapters=raw_chapters, bible=bible
        )
        send_json(handler, 200, {"slug": slug, "audit": report})

    def _handle_book_audit_overrides(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        _, translated_path, _ = self._reader_paths(slug)
        if not translated_path.is_file():
            raise FileNotFoundError(f"translated.json not found for slug {slug!r}.")
        payload = read_json_body(handler, allow_empty=False)
        if not isinstance(payload, dict):
            raise ValueError("Audit override payload must be a JSON object.")
        accepted = bool(payload.get("accepted", True))
        kind = str(payload.get("kind") or "hanzi").strip().lower()
        default_reason = "intentional_ending" if kind == "truncated" else "wordplay"
        reason = str(payload.get("reason") or default_reason)

        reader_api_mod = self._import_module("server.reader_api")
        if "chapter_indices" in payload:
            raw_indices = payload["chapter_indices"]
            if not isinstance(raw_indices, list) or not raw_indices:
                raise ValueError("chapter_indices must be a non-empty list of integers >= 1.")
            chapter_indices: list[int] = []
            for raw_item in raw_indices:
                if isinstance(raw_item, bool):
                    raise ValueError("chapter_indices must be a non-empty list of integers >= 1.")
                try:
                    item_int = int(raw_item)
                except (TypeError, ValueError) as exc:
                    raise ValueError(
                        "chapter_indices must be a non-empty list of integers >= 1."
                    ) from exc
                if item_int < 1:
                    raise ValueError("chapter_indices must be a non-empty list of integers >= 1.")
                chapter_indices.append(item_int)
            result = reader_api_mod.set_audit_overrides_bulk(
                self.store.work_dir,
                slug,
                chapter_indices,
                accepted,
                kind=kind,
                reason=reason,
            )
        else:
            if "chapter_index" not in payload:
                raise ValueError("Missing required field: chapter_index")
            try:
                chapter_index = int(payload["chapter_index"])
            except (TypeError, ValueError) as exc:
                raise ValueError("chapter_index must be an integer.") from exc
            if chapter_index < 1:
                raise ValueError("chapter_index must be >= 1.")
            result = reader_api_mod.set_audit_override(
                self.store.work_dir,
                slug,
                chapter_index,
                accepted,
                kind=kind,
                reason=reason,
            )
        send_json(handler, 200, {"ok": True, **result})

    def _build_replace_candidates(self, slug: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Build adaptive keyword arguments for `server.editor_tools`."""
        find_text = payload.get("find_text")
        if find_text is None:
            find_text = payload.get("find")
        if find_text is None:
            find_text = payload.get("old_text")
        if find_text is None:
            find_text = payload.get("search") or payload.get("pattern") or ""

        replace_text = payload.get("replace_text")
        if replace_text is None:
            replace_text = payload.get("replace")
        if replace_text is None:
            replace_text = payload.get("new_text")
        if replace_text is None:
            replace_text = ""

        use_regex = payload.get("use_regex")
        if use_regex is None:
            use_regex = payload.get("regex")

        return {
            "root_dir": self.root_dir,
            "work_dir": self.store.work_dir,
            "store": self.store,
            "slug": slug,
            "find_text": str(find_text),
            "replace_text": str(replace_text),
            "find": str(find_text),
            "replace": str(replace_text),
            "case_sensitive": payload.get("case_sensitive"),
            "whole_word": payload.get("whole_word"),
            "use_regex": use_regex,
            "regex": use_regex,
            "start_chapter": payload.get("start_chapter"),
            "end_chapter": payload.get("end_chapter"),
            "max_previews": payload.get("max_previews"),
            "payload": payload,
        }

    def _handle_replace_preview(self, handler: BaseHTTPRequestHandler, params: dict[str, str]) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        payload = read_json_body(handler)
        if not isinstance(payload, dict):
            raise ValueError("Replace preview payload must be a JSON object.")
        result = self._call_module(
            "server.editor_tools",
            ("preview_replace", "replace_preview"),
            self._build_replace_candidates(slug, payload),
        )
        send_json(handler, 200, result)

    def _handle_replace_apply(self, handler: BaseHTTPRequestHandler, params: dict[str, str]) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        payload = read_json_body(handler)
        if not isinstance(payload, dict):
            raise ValueError("Replace apply payload must be a JSON object.")
        result = self._call_module(
            "server.editor_tools",
            ("apply_replace", "replace_apply"),
            self._build_replace_candidates(slug, payload),
        )
        try:
            reader_api_mod = self._import_module("server.reader_api")
            reader_api_mod.invalidate_book_cache(self.store.work_dir, slug)
        except Exception:
            pass
        try:
            self.db.sync_single_book(slug, self.root_dir)
        except Exception:
            pass
        # Reset any open CRDT rooms for replaced chapters so live editors stay synced
        try:
            changed_chapters = result.get("chapters_modified") or result.get("modified_chapters") or []
            if isinstance(changed_chapters, list):
                for item in changed_chapters:
                    ch_i = int(item.get("index")) if isinstance(item, dict) and "index" in item else int(item)
                    db_ch = self.db.get_chapter(slug, ch_i)
                    if db_ch is not None:
                        self.collab.reset_room(
                            slug,
                            ch_i,
                            text=str(db_ch.get("translation") or ""),
                            version=int(db_ch.get("version") or 1),
                            reason="bulk_replace",
                        )
        except Exception:
            pass
        send_json(handler, 200, result)

    def _handle_chapter_retranslate(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        try:
            chapter_idx = int(params["index"])
        except ValueError as exc:
            raise ValueError(f"Invalid chapter index: {params['index']!r}") from exc
        payload = read_json_body(handler, allow_empty=True)
        if not isinstance(payload, dict):
            raise ValueError("Retranslate payload must be a JSON object.")
        instruction = (
            payload.get("custom_instruction")
            or payload.get("instruction")
            or payload.get("notes")
            or payload.get("guidance")
            or payload.get("prompt")
            or ""
        )
        style_profile_id = (
            payload.get("style_profile_id")
            or payload.get("profile_id")
            or payload.get("profile")
            or payload.get("style_profile")
        )
        result = self._call_module(
            "server.chapter_actions",
            ("retranslate_chapter_preview", "retranslate_chapter", "retranslate"),
            {
                "root_dir": self.root_dir,
                "work_dir": self.store.work_dir,
                "store": self.store,
                "slug": slug,
                "index": chapter_idx,
                "chapter_index": chapter_idx,
                "mode": payload.get("mode") or "retranslate",
                "provider": payload.get("provider") or "anthropic",
                "model": payload.get("model"),
                "service_tier": payload.get("service_tier") or "standard",
                "custom_instruction": str(instruction),
                "instruction": str(instruction),
                "style_profile_id": style_profile_id,
                "options": payload,
            },
        )
        send_json(handler, 200, result)

    def _handle_chapter_prompt_preview(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        try:
            chapter_idx = int(params["index"])
        except ValueError as exc:
            raise ValueError(f"Invalid chapter index: {params['index']!r}") from exc
        q = parse_query_params(handler.path)
        source_lang = get_query_param(q, "source_lang", "auto") or "auto"
        target_lang = get_query_param(q, "target_lang", "en") or "en"
        raw_lookahead_pct = get_query_param(q, "lookahead_pct")
        lookahead_pct: float | None = None
        if raw_lookahead_pct is not None and raw_lookahead_pct.strip() != "":
            try:
                lookahead_pct = float(raw_lookahead_pct)
            except ValueError as exc:
                raise ValueError(
                    f"Invalid lookahead_pct: {raw_lookahead_pct!r}"
                ) from exc
            if not (0.0 <= lookahead_pct <= 25.0):
                raise ValueError(
                    f"lookahead_pct must be between 0 and 25 (got {lookahead_pct:g})."
                )
        result = self._call_module(
            "server.chapter_actions",
            ("inspect_chapter_prompt",),
            {
                "work_dir": self.store.work_dir,
                "slug": slug,
                "index": chapter_idx,
                "source_lang": source_lang,
                "target_lang": target_lang,
                "lookahead_pct": lookahead_pct,
            },
        )
        send_json(handler, 200, result)

    def _handle_chapter_retranslate_paragraph(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        try:
            chapter_idx = int(params["index"])
        except ValueError as exc:
            raise ValueError(f"Invalid chapter index: {params['index']!r}") from exc
        payload = read_json_body(handler)
        if not isinstance(payload, dict):
            raise ValueError("Paragraph retranslate payload must be a JSON object.")
        raw_para = payload.get("paragraph_index")
        if raw_para is None or str(raw_para).strip() == "":
            raise ValueError("paragraph_index is required.")
        try:
            para_idx = int(raw_para)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Invalid paragraph_index: {raw_para!r}") from exc
        instruction = (
            payload.get("custom_instruction")
            or payload.get("instruction")
            or payload.get("notes")
            or payload.get("guidance")
            or payload.get("prompt")
            or ""
        )
        result = self._call_module(
            "server.chapter_actions",
            ("retranslate_paragraph_preview",),
            {
                "work_dir": self.store.work_dir,
                "slug": slug,
                "index": chapter_idx,
                "paragraph_index": para_idx,
                "provider": payload.get("provider") or "anthropic",
                "model": payload.get("model"),
                "service_tier": payload.get("service_tier") or "standard",
                "custom_instruction": str(instruction),
            },
        )
        send_json(handler, 200, result)

    def _handle_chapter_judge(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        try:
            chapter_idx = int(params["index"])
        except ValueError as exc:
            raise ValueError(f"Invalid chapter index: {params['index']!r}") from exc
        payload = read_json_body(handler, allow_empty=True)
        if not isinstance(payload, dict):
            payload = {}
        book_dir = self.store.work_book_dir(slug)
        chapters_path = resolve_contained_path(book_dir, "chapters.json")
        translated_path = resolve_contained_path(book_dir, "translated.json")
        bible_path = resolve_contained_path(book_dir, "story_bible.json")
        if not translated_path.is_file():
            raise FileNotFoundError(f"translated.json not found for slug {slug!r}.")

        tr_doc = json.loads(translated_path.read_text(encoding="utf-8"))
        tr_list = tr_doc.get("chapters", []) if isinstance(tr_doc, dict) else tr_doc
        tr_ch = next(
            (c for c in (tr_list or []) if isinstance(c, dict) and int(c.get("index", -1)) == chapter_idx),
            None,
        )
        if tr_ch is None:
            raise FileNotFoundError(f"Chapter {chapter_idx} not found for slug {slug!r}.")

        raw_text = ""
        if chapters_path.is_file():
            raw_doc = json.loads(chapters_path.read_text(encoding="utf-8"))
            raw_list = raw_doc.get("chapters", []) if isinstance(raw_doc, dict) else raw_doc
            raw_ch = next(
                (c for c in (raw_list or []) if isinstance(c, dict) and int(c.get("index", -1)) == chapter_idx),
                None,
            )
            if isinstance(raw_ch, dict):
                raw_text = str(raw_ch.get("text") or "")

        bible = json.loads(bible_path.read_text(encoding="utf-8")) if bible_path.is_file() else None
        judge_mod = self._import_module("llm_judge")
        result = judge_mod.judge_chapter_translation(
            raw_text,
            str(tr_ch.get("translation") or ""),
            bible=bible,
            provider=str(payload.get("provider") or "heuristic"),
            model=payload.get("model"),
            source_lang=str(tr_ch.get("source_lang") or "zh"),
            target_lang=str(tr_ch.get("target_lang") or "en"),
        )
        send_json(handler, 200, {"slug": slug, "index": chapter_idx, **result})

    def _handle_export_anki(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        book_dir = self.store.work_book_dir(slug)
        be_mod = self._import_module("bilingual_epub")
        lib_state = None
        try:
            lib_mod = self._import_module("server.library_api")
            user_obj = getattr(handler, "current_user", None)
            user_id = str(user_obj.get("id") or "").strip() if isinstance(user_obj, dict) else None
            full_state = lib_mod.get_library_state(self.store.work_dir, user_id=user_id or None)
            if isinstance(full_state, dict):
                books_map = full_state.get("books")
                if isinstance(books_map, dict) and slug in books_map:
                    lib_state = books_map[slug]
                else:
                    lib_state = full_state
        except Exception:
            lib_state = None
        tsv = be_mod.export_anki_tsv(book_dir, book_title=slug, library_state=lib_state)
        send_bytes(
            handler,
            200,
            tsv.encode("utf-8"),
            "text/tab-separated-values; charset=utf-8",
            headers={
                "Content-Disposition": _content_disposition_header(f"{slug}_anki.tsv"),
                "Cache-Control": "no-store",
            },
        )

    def _handle_export_bilingual_epub(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        q = parse_query_params(handler.path)
        mode = (get_query_param(q, "mode", "interleaved") or "interleaved").strip().lower()
        include_ruby = get_query_bool(q, "ruby", True)
        include_tooltips = get_query_bool(q, "tooltips", True)
        book_dir = self.store.work_book_dir(slug)
        cat = next((e for e in self.store.list_catalog() if e.get("slug") == slug), {})
        be_mod = self._import_module("bilingual_epub")
        out_epub = resolve_contained_path(book_dir, f"{slug}_bilingual.epub")
        be_mod.export_bilingual_epub(
            book_dir,
            out_epub,
            title=str(cat.get("en_title") or slug),
            author=str(cat.get("author") or "Unknown"),
            mode=mode,
            include_ruby=include_ruby,
            include_tooltips=include_tooltips,
            cover_path=self.store.find_cover_file(slug),
        )
        if not serve_static_file(
            handler,
            book_dir,
            out_epub.name,
            download_name=f"{slug}_bilingual.epub",
            cache_control="no-store",
        ):
            raise FileNotFoundError("Failed to generate bilingual EPUB.")

    def _handle_export_read_along_epub(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        book_dir = self.store.work_book_dir(slug)
        cat = next((e for e in self.store.list_catalog() if e.get("slug") == slug), {})
        smil_mod = self._import_module("smil_epub")
        out_epub = resolve_contained_path(book_dir, f"{slug}_read_along.epub")
        smil_mod.export_read_along_epub(
            book_dir,
            out_epub,
            title=str(cat.get("en_title") or slug),
            author=str(cat.get("author") or "Unknown"),
            cover_path=self.store.find_cover_file(slug),
        )
        if not serve_static_file(
            handler,
            book_dir,
            out_epub.name,
            download_name=f"{slug}_read_along.epub",
            cache_control="no-store",
        ):
            raise FileNotFoundError("Failed to generate Read-Along EPUB.")

    def _handle_chapter_audio_stream(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        try:
            chapter_idx = int(params["index"])
        except ValueError as exc:
            raise ValueError(f"Invalid chapter index: {params['index']!r}") from exc
        audio_dir = resolve_contained_path(self.store.work_book_dir(slug), "audio")
        for cand_name in (f"ch_{chapter_idx:04d}.mp3", f"chapter_{chapter_idx:04d}.mp3"):
            if serve_static_file(handler, audio_dir, cand_name, cache_control="private, max-age=3600"):
                return
        raise FileNotFoundError(f"Chapter {chapter_idx} audio not yet synthesized for {slug!r}.")

    def _handle_chapter_audio_timings(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        try:
            chapter_idx = int(params["index"])
        except ValueError as exc:
            raise ValueError(f"Invalid chapter index: {params['index']!r}") from exc
        smil_mod = self._import_module("smil_epub")
        timings = smil_mod.load_chapter_timings(self.store.work_book_dir(slug), chapter_idx)
        if timings is None:
            send_json(
                handler,
                200,
                {
                    "slug": slug,
                    "chapter_index": chapter_idx,
                    "has_audio": False,
                    "duration_sec": 0.0,
                    "sentences": [],
                    "segments": [],
                },
            )
            return
        send_json(
            handler,
            200,
            {
                "slug": slug,
                "has_audio": True,
                "audio_url": f"/api/books/{slug}/audio/chapter/{chapter_idx}",
                "segments": list(timings.get("sentences") or []),
                **timings,
            },
        )

