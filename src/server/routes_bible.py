"""Story Bible CRUD and glossary pack route handlers."""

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


class BibleRoutesMixin:
    """Story Bible CRUD and glossary pack route handlers."""

    def _bible_path(self, slug: str) -> Path:
        valid = validate_slug(slug)
        return resolve_contained_path(self.store.work_book_dir(valid), "story_bible.json")

    def _load_bible_dict(self, slug: str) -> tuple[Path, dict[str, Any]]:
        bible_path = self._bible_path(slug)
        if not bible_path.is_file():
            raise FileNotFoundError(f"story_bible.json not found for slug {slug!r}.")
        data = json.loads(bible_path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("story_bible.json must contain a JSON object.")
        data.setdefault("world_profile", {})
        data.setdefault("characters", [])
        data.setdefault("hierarchies", [])
        data.setdefault("lore_entries", [])
        data.setdefault("chapter_recaps", [])
        return bible_path, data

    def _handle_bible_get(self, handler: BaseHTTPRequestHandler, params: dict[str, str]) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        handled, result = _try_delegate(
            "server.bible_api",
            ("get_bible", "load_bible"),
            {"work_dir": self.store.work_dir, "slug": slug},
        )
        if not handled:
            _, bible = self._load_bible_dict(slug)
            result = {"slug": slug, "exists": True, "bible": bible}
        send_json(handler, 200, result)

    def _handle_bible_put(self, handler: BaseHTTPRequestHandler, params: dict[str, str]) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        bible_path = self._bible_path(slug)
        payload = read_json_body(handler)
        if not isinstance(payload, dict):
            raise ValueError("Story Bible payload must be a JSON object.")
        bible_payload = payload.get("bible") if isinstance(payload.get("bible"), dict) and "world_profile" not in payload else payload
        handled, result = _try_delegate(
            "server.bible_api",
            ("save_bible", "put_bible", "update_bible"),
            {
                "work_dir": self.store.work_dir,
                "slug": slug,
                "bible_data": bible_payload,
            },
        )
        if not handled:
            for key in ("world_profile", "characters", "hierarchies", "lore_entries", "chapter_recaps"):
                if key not in bible_payload:
                    raise ValueError(f"Missing required Story Bible section: {key!r}")
            atomic_write_json(bible_path, bible_payload, backup=True)
            result = {"saved": True, "bible": bible_payload}
        send_json(handler, 200, result)

    def _handle_bible_world_profile(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        bible_path = self._bible_path(slug)
        payload = read_json_body(handler)
        if not isinstance(payload, dict):
            raise ValueError("world_profile payload must be a JSON object.")
        handled, result = _try_delegate(
            "server.bible_api",
            ("update_world_profile",),
            {
                "work_dir": self.store.work_dir,
                "slug": slug,
                "profile": payload,
            },
        )
        if not handled:
            _, bible = self._load_bible_dict(slug)
            wp = dict(bible.get("world_profile") or {})
            for k in ("genre", "tone", "naming_rules", "discovered_topics"):
                if k in payload:
                    wp[k] = payload[k]
            bible["world_profile"] = wp
            atomic_write_json(bible_path, bible, backup=True)
            result = {"saved": True, "world_profile": wp}
        send_json(handler, 200, result)

    def _handle_bible_character_upsert(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        bible_path = self._bible_path(slug)
        payload = read_json_body(handler)
        if not isinstance(payload, dict):
            raise ValueError("Character payload must be a JSON object.")
        handled, result = _try_delegate(
            "server.bible_api",
            ("upsert_character", "save_character", "add_character"),
            {
                "work_dir": self.store.work_dir,
                "slug": slug,
                "char_data": payload,
                "original_zh": payload.get("original_zh"),
            },
        )
        if not handled:
            _, bible = self._load_bible_dict(slug)
            zh = str(payload.get("zh", "")).strip()
            en = str(payload.get("en", "")).strip()
            if not zh or not en:
                raise ValueError("Character requires non-empty 'zh' and 'en'.")
            entry = {
                "zh": zh,
                "en": en,
                "aliases": [str(a).strip() for a in (payload.get("aliases") or []) if str(a).strip()],
                "gender": str(payload.get("gender") or "unknown").strip() or "unknown",
                "role": str(payload.get("role") or "").strip(),
                "address_notes": str(payload.get("address_notes") or "").strip(),
                "speech_style": str(payload.get("speech_style") or "").strip(),
            }
            chars = list(bible.get("characters") or [])
            idx = next((i for i, c in enumerate(chars) if isinstance(c, dict) and c.get("zh") == zh), None)
            if idx is None:
                chars.append(entry)
            else:
                chars[idx] = entry
            bible["characters"] = chars
            atomic_write_json(bible_path, bible, backup=True)
            result = {"saved": True, "character": entry}
        send_json(handler, 200, result)

    def _handle_bible_character_delete(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        zh = params["zh_encoded"].strip()
        bible_path = self._bible_path(slug)
        handled, result = _try_delegate(
            "server.bible_api",
            ("delete_character", "remove_character"),
            {
                "work_dir": self.store.work_dir,
                "slug": slug,
                "zh": zh,
            },
        )
        if not handled:
            _, bible = self._load_bible_dict(slug)
            chars = list(bible.get("characters") or [])
            remaining = [c for c in chars if not (isinstance(c, dict) and c.get("zh") == zh)]
            if len(remaining) == len(chars):
                raise FileNotFoundError(f"Character not found: {zh!r}")
            bible["characters"] = remaining
            atomic_write_json(bible_path, bible, backup=True)
            result = {"saved": True, "deleted": zh}
        send_json(handler, 200, result)

    def _handle_bible_hierarchy_upsert(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        bible_path = self._bible_path(slug)
        payload = read_json_body(handler)
        if not isinstance(payload, dict):
            raise ValueError("Hierarchy payload must be a JSON object.")
        handled, result = _try_delegate(
            "server.bible_api",
            ("upsert_hierarchy", "save_hierarchy", "add_hierarchy"),
            {
                "work_dir": self.store.work_dir,
                "slug": slug,
                "hierarchy_data": payload,
                "original_name": payload.get("original_name"),
            },
        )
        if not handled:
            _, bible = self._load_bible_dict(slug)
            name = str(payload.get("name", "")).strip()
            if not name:
                raise ValueError("Hierarchy requires non-empty 'name'.")
            tiers_raw = payload.get("tiers") or []
            if not isinstance(tiers_raw, list):
                raise ValueError("Hierarchy 'tiers' must be a list.")
            tiers = [
                {
                    "order": int(t.get("order", i)),
                    "zh": str(t.get("zh", "")).strip(),
                    "en": str(t.get("en", "")).strip(),
                }
                for i, t in enumerate(tiers_raw, start=1)
                if isinstance(t, dict)
            ]
            entry = {"name": name, "tiers": tiers}
            ladders = list(bible.get("hierarchies") or [])
            idx = next((i for i, h in enumerate(ladders) if isinstance(h, dict) and h.get("name") == name), None)
            if idx is None:
                ladders.append(entry)
            else:
                ladders[idx] = entry
            bible["hierarchies"] = ladders
            atomic_write_json(bible_path, bible, backup=True)
            result = {"saved": True, "hierarchy": entry}
        send_json(handler, 200, result)

    def _handle_bible_hierarchy_delete(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        name = params["name_encoded"].strip()
        bible_path = self._bible_path(slug)
        handled, result = _try_delegate(
            "server.bible_api",
            ("delete_hierarchy", "remove_hierarchy"),
            {
                "work_dir": self.store.work_dir,
                "slug": slug,
                "name": name,
            },
        )
        if not handled:
            _, bible = self._load_bible_dict(slug)
            ladders = list(bible.get("hierarchies") or [])
            remaining = [h for h in ladders if not (isinstance(h, dict) and h.get("name") == name)]
            if len(remaining) == len(ladders):
                raise FileNotFoundError(f"Hierarchy not found: {name!r}")
            bible["hierarchies"] = remaining
            atomic_write_json(bible_path, bible, backup=True)
            result = {"saved": True, "deleted": name}
        send_json(handler, 200, result)

    def _handle_bible_lore_upsert(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        bible_path = self._bible_path(slug)
        payload = read_json_body(handler)
        if not isinstance(payload, dict):
            raise ValueError("Lore entry payload must be a JSON object.")
        handled, result = _try_delegate(
            "server.bible_api",
            ("upsert_lore", "upsert_lore_entry", "save_lore", "add_lore"),
            {
                "work_dir": self.store.work_dir,
                "slug": slug,
                "lore_data": payload,
                "original_zh": payload.get("original_zh"),
            },
        )
        if not handled:
            _, bible = self._load_bible_dict(slug)
            zh = str(payload.get("zh", "")).strip()
            en = str(payload.get("en", "")).strip()
            if not zh or not en:
                raise ValueError("Lore entry requires non-empty 'zh' and 'en'.")
            entry = {
                "topic": str(payload.get("topic") or "general").strip(),
                "zh": zh,
                "en": en,
                "usage_note": str(payload.get("usage_note") or "").strip(),
            }
            lore = list(bible.get("lore_entries") or [])
            idx = next((i for i, item in enumerate(lore) if isinstance(item, dict) and item.get("zh") == zh), None)
            if idx is None:
                lore.append(entry)
            else:
                lore[idx] = entry
            bible["lore_entries"] = lore
            atomic_write_json(bible_path, bible, backup=True)
            result = {"saved": True, "lore_entry": entry}
        send_json(handler, 200, result)

    def _handle_bible_lore_delete(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        zh = params["zh_encoded"].strip()
        bible_path = self._bible_path(slug)
        handled, result = _try_delegate(
            "server.bible_api",
            ("delete_lore", "delete_lore_entry", "remove_lore"),
            {
                "work_dir": self.store.work_dir,
                "slug": slug,
                "zh": zh,
            },
        )
        if not handled:
            _, bible = self._load_bible_dict(slug)
            lore = list(bible.get("lore_entries") or [])
            remaining = [item for item in lore if not (isinstance(item, dict) and item.get("zh") == zh)]
            if len(remaining) == len(lore):
                raise FileNotFoundError(f"Lore entry not found: {zh!r}")
            bible["lore_entries"] = remaining
            atomic_write_json(bible_path, bible, backup=True)
            result = {"saved": True, "deleted": zh}
        send_json(handler, 200, result)

    def _handle_bible_recap_put(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        try:
            chapter_idx = int(params["index"])
        except ValueError as exc:
            raise ValueError(f"Invalid chapter index: {params['index']!r}") from exc
        bible_path = self._bible_path(slug)
        payload = read_json_body(handler)
        if not isinstance(payload, dict):
            raise ValueError("Recap payload must be a JSON object.")
        recap_text = str(payload.get("recap", "")).strip()
        handled, result = _try_delegate(
            "server.bible_api",
            ("update_recap", "upsert_recap", "put_recap"),
            {
                "work_dir": self.store.work_dir,
                "slug": slug,
                "index": chapter_idx,
                "recap_text": recap_text,
            },
        )
        if not handled:
            _, bible = self._load_bible_dict(slug)
            recaps = list(bible.get("chapter_recaps") or [])
            pos = next(
                (i for i, r in enumerate(recaps) if isinstance(r, dict) and int(r.get("index", -1)) == chapter_idx),
                None,
            )
            item = {"index": chapter_idx, "recap": recap_text}
            if pos is None:
                recaps.append(item)
                recaps.sort(key=lambda r: int(r.get("index", 0)))
            else:
                recaps[pos] = item
            bible["chapter_recaps"] = recaps
            atomic_write_json(bible_path, bible, backup=True)
            result = {"saved": True, "recap": item}
        send_json(handler, 200, result)

    def _handle_glossary_packs_list(
        self, handler: BaseHTTPRequestHandler, _params: dict[str, str]
    ) -> None:
        q = parse_query_params(handler.path)
        lang = get_query_param(q, "lang")
        mod = self._import_module("glossary_packs")
        packs = mod.list_glossary_packs(lang=lang)
        send_json(handler, 200, {"packs": packs, "count": len(packs)})

    def _handle_glossary_pack_get(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        pack_id = str(params.get("pack_id") or "").strip()
        mod = self._import_module("glossary_packs")
        pack = mod.get_glossary_pack(pack_id)
        send_json(handler, 200, {"pack": pack})

    def _handle_bible_apply_pack(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        payload = read_json_body(handler)
        if not isinstance(payload, dict):
            raise ValueError("Apply-pack payload must be a JSON object.")
        pack_id = str(payload.get("pack_id") or "").strip()
        if not pack_id:
            raise ValueError("Missing required 'pack_id'.")
        overwrite = bool(payload.get("overwrite", False))
        filter_to_chapters = bool(payload.get("filter_to_chapters", False))
        mod = self._import_module("server.bible_api")
        result = mod.apply_glossary_pack(
            self.store.work_dir,
            slug,
            pack_id,
            overwrite=overwrite,
            filter_to_chapters=filter_to_chapters,
        )
        send_json(handler, 200, result)

    def _handle_bible_export_glossary(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        q = parse_query_params(handler.path)
        fmt = (get_query_param(q, "format", "json") or "json").strip().lower()
        download = get_query_bool(q, "download", True)
        mod = self._import_module("server.bible_api")
        raw_bytes, mime, filename = mod.export_book_safe_glossary(
            self.store.work_dir, slug, fmt=fmt
        )
        if not download and fmt == "json":
            send_json(handler, 200, json.loads(raw_bytes.decode("utf-8")))
            return
        headers = {"Content-Disposition": _content_disposition_header(filename)}
        send_bytes(handler, 200, raw_bytes, mime, headers=headers)

    def _handle_bible_import_glossary(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        payload = read_json_body(handler)
        if not isinstance(payload, dict):
            raise ValueError("Import-glossary payload must be a JSON object.")
        overwrite = bool(payload.get("overwrite", False))
        if isinstance(payload.get("csv"), str):
            glossary_input: dict[str, Any] | str = str(payload["csv"])
        elif isinstance(payload.get("glossary"), dict):
            glossary_input = dict(payload["glossary"])
        else:
            glossary_input = payload
        mod = self._import_module("server.bible_api")
        result = mod.import_book_safe_glossary(
            self.store.work_dir,
            slug,
            glossary_input,
            overwrite=overwrite,
        )
        send_json(handler, 200, result)

    def _handle_bible_glossary_tooltips(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        q = parse_query_params(handler.path)
        raw_ch = get_query_param(q, "chapter", "1") or "1"
        try:
            chapter_idx = max(1, int(raw_ch))
        except ValueError:
            chapter_idx = 1
        bible_path = resolve_contained_path(self.store.work_book_dir(slug), "story_bible.json")
        if not bible_path.is_file():
            send_json(handler, 200, {"slug": slug, "chapter": chapter_idx, "terms": []})
            return
        bible = json.loads(bible_path.read_text(encoding="utf-8"))
        chapters_data = None
        chapters_path = resolve_contained_path(self.store.work_book_dir(slug), "chapters.json")
        if chapters_path.is_file():
            try:
                loaded_ch = json.loads(chapters_path.read_text(encoding="utf-8"))
                if isinstance(loaded_ch, list):
                    chapters_data = loaded_ch
            except (OSError, json.JSONDecodeError):
                chapters_data = None
        sb_mod = self._import_module("02_story_bible")
        if hasattr(sb_mod, "build_spoiler_safe_tooltips"):
            result = sb_mod.build_spoiler_safe_tooltips(
                bible, chapter_idx, chapters=chapters_data
            )
        else:
            result = {"chapter": chapter_idx, "terms": []}
        send_json(handler, 200, {"slug": slug, **result})

    def _handle_bible_graph(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        bible_path = resolve_contained_path(self.store.work_book_dir(slug), "story_bible.json")
        if not bible_path.is_file():
            send_json(handler, 200, {"slug": slug, "nodes": [], "edges": [], "timeline": []})
            return
        bible = json.loads(bible_path.read_text(encoding="utf-8"))
        sb_mod = self._import_module("02_story_bible")
        if hasattr(sb_mod, "build_relationship_graph"):
            result = sb_mod.build_relationship_graph(bible)
        else:
            result = {"nodes": [], "edges": [], "timeline": []}
        send_json(handler, 200, {"slug": slug, **result})

    def _handle_pronunciation_get(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        pron_mod = self._import_module("pronunciation")
        data = pron_mod.load_pronunciation_lexicon(self.store.work_book_dir(slug))
        send_json(handler, 200, {"slug": slug, **data})

    def _handle_pronunciation_put(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        payload = read_json_body(handler)
        if not isinstance(payload, dict):
            raise ValueError("Pronunciation payload must be a JSON object.")
        pron_mod = self._import_module("pronunciation")
        saved = pron_mod.save_pronunciation_lexicon(self.store.work_book_dir(slug), payload)
        send_json(handler, 200, {"slug": slug, "saved": True, **saved})

    def _handle_pronunciation_seed(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        read_json_body(handler, allow_empty=True)
        book_dir = self.store.work_book_dir(slug)
        bible_path = resolve_contained_path(book_dir, "story_bible.json")
        bible = json.loads(bible_path.read_text(encoding="utf-8")) if bible_path.is_file() else {}
        pron_mod = self._import_module("pronunciation")
        existing = pron_mod.load_pronunciation_lexicon(book_dir)
        seeded = pron_mod.auto_seed_pronunciation_from_bible(bible, existing=existing)
        saved = pron_mod.save_pronunciation_lexicon(book_dir, seeded)
        send_json(handler, 200, {"slug": slug, "seeded": True, **saved})

    def _handle_series_list(
        self, handler: BaseHTTPRequestHandler, _params: dict[str, str]
    ) -> None:
        tm_mod = self._import_module("series_tm")
        items = tm_mod.list_series(self.store.work_dir)
        allowed_slugs = self._allowed_slugs_for_request(handler)
        if allowed_slugs is not None:
            scoped_items: list[dict[str, Any]] = []
            for item in items:
                books = [str(b) for b in (item.get("books") or []) if str(b).strip()]
                if books and not any(b in allowed_slugs for b in books):
                    continue
                if books:
                    filtered_item = dict(item)
                    filtered_item["books"] = [b for b in books if b in allowed_slugs]
                    scoped_items.append(filtered_item)
                else:
                    scoped_items.append(item)
            items = scoped_items
        send_json(handler, 200, {"series": items, "count": len(items)})

    def _handle_series_upsert(
        self, handler: BaseHTTPRequestHandler, _params: dict[str, str]
    ) -> None:
        payload = read_json_body(handler)
        if not isinstance(payload, dict):
            raise ValueError("Series payload must be a JSON object.")
        books = payload.get("books")
        if isinstance(books, list):
            for b in books:
                if str(b or "").strip():
                    self._assert_book_access(handler, str(b).strip())
        tm_mod = self._import_module("series_tm")
        saved = tm_mod.upsert_series(
            self.store.work_dir,
            series_id=payload.get("id") or payload.get("series_id"),
            name=str(payload.get("name") or ""),
            description=str(payload.get("description") or ""),
            books=[str(b) for b in books] if isinstance(books, list) else None,
            translation_memory=payload.get("translation_memory")
            if isinstance(payload.get("translation_memory"), list)
            else None,
        )
        send_json(handler, 200, {"series": saved})

    def _handle_series_delete(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        tm_mod = self._import_module("series_tm")
        allowed_slugs = self._allowed_slugs_for_request(handler)
        if allowed_slugs is not None:
            existing = tm_mod.get_series(self.store.work_dir, params["series_id"])
            books = [str(b) for b in (existing.get("books") or []) if str(b).strip()]
            if any(b not in allowed_slugs for b in books):
                raise ForbiddenError(
                    "Forbidden: series includes books outside your authorized workspace."
                )
        res = tm_mod.delete_series(self.store.work_dir, params["series_id"])
        send_json(handler, 200, res)

    def _handle_series_sync(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        read_json_body(handler, allow_empty=True)
        tm_mod = self._import_module("series_tm")
        res = tm_mod.sync_book_to_series(self.store.work_dir, params["series_id"], slug)
        send_json(handler, 200, res)

    def _handle_series_apply(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        payload = read_json_body(handler, allow_empty=True)
        overwrite = bool(payload.get("overwrite", False)) if isinstance(payload, dict) else False
        tm_mod = self._import_module("series_tm")
        res = tm_mod.apply_series_to_book(
            self.store.work_dir, params["series_id"], slug, overwrite=overwrite
        )
        send_json(handler, 200, res)

