"""SQLite FTS, revisions, comments, SSE presence/events, and WebSocket CRDT handlers."""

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


class CollabRoutesMixin:
    """SQLite FTS, revisions, comments, SSE presence/events, and WebSocket CRDT handlers."""

    def _handle_db_status(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        send_json(handler, 200, self.db.status())

    def _handle_db_sync(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        summary = self.db.sync_from_workspace(self.root_dir)
        send_json(handler, 200, {"synced": True, "summary": summary, "status": self.db.status()})

    def _handle_db_search(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        q = parse_query_params(handler.path)
        query = (get_query_param(q, "q") or "").strip()
        slug = get_query_param(q, "slug")
        if slug:
            slug = self._assert_book_access(handler, slug)
        allowed = self._effective_workspaces(handler)
        limit = max(1, min(200, int(get_query_param(q, "limit", "50") or "50")))
        hits = self.db.fts_search(query, slug=slug, limit=limit, allowed_workspaces=allowed)
        send_json(handler, 200, {"query": query, "slug": slug, "hits": hits, "count": len(hits)})

    def _handle_chapter_revisions_list(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        idx = int(params["index"])
        q = parse_query_params(handler.path)
        limit = max(1, min(100, int(get_query_param(q, "limit", "50") or "50")))
        revs = self.db.list_revisions(slug, idx, limit=limit)
        send_json(handler, 200, {"slug": slug, "index": idx, "revisions": revs, "count": len(revs)})

    def _handle_chapter_revision_restore(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        idx = int(params["index"])
        rev_id = int(params["rev_id"])
        user_obj = getattr(handler, "current_user", None)
        editor_name = (
            str(user_obj.get("username") or "").strip() if isinstance(user_obj, dict) else ""
        ) or "studio"
        restored = self.db.restore_revision(slug, idx, rev_id, editor=editor_name)

        # Keep translated.json & translated.md synchronized with restored revision
        handled, _ = _try_delegate(
            "server.reader_api",
            ("update_chapter_translation", "update_chapter", "save_chapter"),
            {
                "work_dir": self.store.work_dir,
                "slug": slug,
                "index": idx,
                "translation": str(restored.get("translation") or ""),
            },
        )
        if not handled:
            _, translated_path, _ = self._reader_paths(slug)
            if translated_path.is_file():
                tr_data = json.loads(translated_path.read_text(encoding="utf-8"))
                for ch in tr_data.get("chapters") or []:
                    if isinstance(ch, dict) and int(ch.get("index", -1)) == idx:
                        ch["translation"] = restored["translation"]
                        break
                atomic_write_json(translated_path, tr_data, backup=True)

        self.collab.reset_room(
            slug,
            idx,
            text=str(restored.get("translation") or ""),
            version=int(restored["version"]),
            editor=editor_name,
        )
        self.collab.broadcast(
            "chapter_updated",
            {"slug": slug, "index": idx, "version": int(restored["version"]), "editor": editor_name},
        )
        send_json(handler, 200, {"restored": True, "chapter": restored})

    def _handle_chapter_comments_list(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        idx = int(params["index"])
        comments = self.db.list_comments(slug, idx)
        send_json(handler, 200, {"slug": slug, "index": idx, "comments": comments, "count": len(comments)})

    def _handle_chapter_comments_add(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        idx = int(params["index"])
        payload = read_json_body(handler)
        if not isinstance(payload, dict):
            raise ValueError("Comment payload must be a JSON object.")
        user_obj = getattr(handler, "current_user", None)
        author = (
            str(user_obj.get("username") or "").strip() if isinstance(user_obj, dict) else ""
        ) or str(payload.get("author") or "studio").strip()
        body = str(payload.get("body") or "").strip()
        if not body:
            raise ValueError("Comment 'body' cannot be empty.")
        para_idx = int(payload.get("paragraph_index") or 0)
        comment = self.db.add_comment(slug, idx, body, author=author, paragraph_index=para_idx)
        self.collab.broadcast("comment_added", {"slug": slug, "index": idx, "comment": comment})
        send_json(handler, 201, {"comment": comment})

    def _handle_chapter_comments_update(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        idx = int(params["index"])
        payload = read_json_body(handler)
        if not isinstance(payload, dict):
            raise ValueError("Comment update payload must be a JSON object.")
        updated = self.db.update_comment(
            slug,
            idx,
            params["comment_id"],
            resolved=payload.get("resolved"),
            body=payload.get("body"),
        )
        self.collab.broadcast("comment_updated", {"slug": slug, "index": idx, "comment": updated})
        send_json(handler, 200, {"comment": updated})

    def _handle_chapter_comments_delete(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        idx = int(params["index"])
        res = self.db.delete_comment(slug, idx, params["comment_id"])
        self.collab.broadcast("comment_updated", {"slug": slug, "index": idx, "deleted": params["comment_id"]})
        send_json(handler, 200, res)

    def _filter_presence_for_workspaces(
        self,
        items: list[dict[str, Any]],
        allowed_workspaces: set[str] | None,
    ) -> list[dict[str, Any]]:
        """Filter presence snapshots to slugs belonging to `allowed_workspaces`."""
        if allowed_workspaces is None:
            return items
        allowed_slugs = self.store.list_accessible_slugs(allowed_workspaces)
        if allowed_slugs is None:
            return items
        return [
            p
            for p in items
            if not p.get("slug") or str(p["slug"]) in allowed_slugs
        ]

    def _handle_collab_events(
        self, handler: BaseHTTPRequestHandler, _params: dict[str, str]
    ) -> None:
        allowed_ws = self._effective_workspaces(handler)
        allowed_slugs = self.store.list_accessible_slugs(allowed_ws)
        q = self.collab.subscribe()
        begin_sse(handler)
        try:
            initial_presence = self._filter_presence_for_workspaces(
                self.collab.active_presence(), allowed_ws
            )
            if not send_sse_event(
                handler,
                "presence_update",
                {"presence": initial_presence},
            ):
                return
            while True:
                try:
                    event = q.get(timeout=15.0)
                except queue.Empty:
                    if not send_sse_comment(handler, "keepalive"):
                        break
                    continue
                evt_name = str(event.get("event") or "message")
                evt_data = dict(event.get("data") or {})
                current_allowed_slugs = self._allowed_slugs_for_request(handler)
                if current_allowed_slugs is not None:
                    evt_slug = str(evt_data.get("slug") or "").strip()
                    if evt_slug and evt_slug not in current_allowed_slugs:
                        continue
                    if evt_name == "presence_update" and isinstance(evt_data.get("presence"), list):
                        evt_data["presence"] = [
                            p
                            for p in evt_data["presence"]
                            if isinstance(p, dict)
                            and (not p.get("slug") or str(p["slug"]) in current_allowed_slugs)
                        ]
                if not send_sse_event(handler, evt_name, evt_data):
                    break
        finally:
            self.collab.unsubscribe(q)
            handler.close_connection = True

    def _handle_collab_presence(
        self, handler: BaseHTTPRequestHandler, _params: dict[str, str]
    ) -> None:
        payload = read_json_body(handler, allow_empty=True)
        if not isinstance(payload, dict):
            raise ValueError("Presence payload must be a JSON object.")
        allowed_ws = self._effective_workspaces(handler)
        user_obj = getattr(handler, "current_user", None)
        uid = (
            str(user_obj.get("username") or "").strip() if isinstance(user_obj, dict) else ""
        ) or str(payload.get("user_id") or "local").strip()
        display_name = (
            str(user_obj.get("display_name") or uid).strip() if isinstance(user_obj, dict) else ""
        ) or str(payload.get("display_name") or uid).strip()
        if bool(payload.get("leave", False)):
            presence = self.collab.leave(uid)
        else:
            raw_slug = str(payload.get("slug") or "").strip()
            slug = self._assert_book_access(handler, raw_slug) if raw_slug else ""
            raw_idx = payload.get("chapter_index")
            ch_idx = int(raw_idx) if raw_idx is not None and str(raw_idx).strip() != "" else None
            presence = self.collab.heartbeat(
                uid,
                display_name=display_name,
                slug=slug,
                chapter_index=ch_idx,
                view=str(payload.get("view") or "reader"),
                editing=bool(payload.get("editing", False)),
            )
        filtered = self._filter_presence_for_workspaces(presence, allowed_ws)
        send_json(handler, 200, {"presence": filtered, "count": len(filtered)})

    def _load_chapter_text_and_version(self, slug: str, idx: int) -> tuple[str, int]:
        """Load current chapter translation text and OCC version from SQLite or `translated.json`."""
        db_ch = self.db.get_chapter(slug, idx)
        if db_ch is not None:
            return str(db_ch.get("translation") or ""), int(db_ch.get("version") or 1)

        _, translated_path, _ = self._reader_paths(slug)
        if not translated_path.is_file():
            raise FileNotFoundError(f"translated.json not found for slug {slug!r}.")
        tr_data = json.loads(translated_path.read_text(encoding="utf-8"))
        ch = next(
            (c for c in (tr_data.get("chapters") or []) if isinstance(c, dict) and int(c.get("index", -1)) == idx),
            None,
        )
        if ch is None:
            raise FileNotFoundError(f"Translated chapter {idx} not found for slug {slug!r}.")
        return str(ch.get("translation") or ""), 1

    def _handle_collab_ws(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        """Handle RFC 6455 WebSocket upgrade and live CRDT co-editing session."""
        if not is_websocket_upgrade(handler.headers):
            raise HttpRequestError(426, "WebSocket upgrade required.")

        slug = self._assert_book_access(handler, params["slug"])
        try:
            idx = int(params["index"])
        except ValueError as exc:
            raise ValueError(f"Invalid chapter index: {params['index']!r}") from exc

        user_obj = getattr(handler, "current_user", None)
        if isinstance(user_obj, dict):
            user_id = str(user_obj.get("username") or "studio").strip() or "studio"
            display_name = str(user_obj.get("display_name") or user_id).strip() or user_id
            readonly = self.auth.is_enabled() and not role_allows(
                str(user_obj.get("role") or ""), "editor"
            )
        else:
            q = parse_query_params(handler.path)
            user_id = (get_query_param(q, "user_id") or "local").strip() or "local"
            display_name = (get_query_param(q, "display_name") or user_id).strip() or user_id
            readonly = False

        initial_text, current_version = self._load_chapter_text_and_version(slug, idx)

        try:
            ws = WebSocketConnection.handshake(handler)
        except WebSocketProtocolError as exc:
            raise HttpRequestError(400, str(exc)) from exc

        init_payload = self.collab.join_room(
            slug,
            idx,
            initial_text=initial_text,
            version=current_version,
            user_id=user_id,
            display_name=display_name,
            readonly=readonly,
            ws=ws,
        )
        site_id = str(init_payload["site_id"])

        try:
            if not ws.send_json(init_payload):
                return
            idle_pings = 0
            while True:
                try:
                    raw_msg = ws.recv_message(timeout=60.0)
                except TimeoutError:
                    idle_pings += 1
                    if idle_pings > 2 or not ws.send_ping(b"keepalive"):
                        break
                    continue
                idle_pings = 0
                if raw_msg is None:
                    break
                try:
                    msg = json.loads(raw_msg)
                except json.JSONDecodeError:
                    ws.send_json({"type": "error", "error": "Malformed JSON frame."})
                    continue
                if not isinstance(msg, dict):
                    continue

                msg_type = str(msg.get("type") or "").strip().lower()
                if msg_type == "ping":
                    ws.send_json({"type": "pong"})
                elif msg_type == "ops":
                    if readonly:
                        ws.send_json({"type": "error", "error": "Read-only role cannot edit."})
                        continue
                    ops = msg.get("ops")
                    if isinstance(ops, list) and ops:
                        try:
                            self.collab.apply_room_ops(
                                slug,
                                idx,
                                site_id,
                                epoch=msg.get("epoch"),
                                ops=ops,
                            )
                        except ValueError as exc:
                            ws.send_json({"type": "error", "error": str(exc)})
                elif msg_type == "cursor":
                    self.collab.update_peer_cursor(
                        slug,
                        idx,
                        site_id,
                        int(msg.get("start") or 0),
                        int(msg.get("end") or 0),
                    )
                elif msg_type == "save":
                    if readonly:
                        ws.send_json({"type": "error", "error": "Read-only role cannot save."})
                        continue
                    snap = self.collab.get_room_snapshot_for_save(slug, idx)
                    if snap is None:
                        continue
                    room_text, room_ver, saved_clock = snap
                    clean_text = room_text.strip()
                    if not clean_text:
                        ws.send_json({"type": "error", "error": "Cannot save empty translation."})
                        continue
                    try:
                        saved_db, _ = self._persist_chapter_translation(
                            slug,
                            idx,
                            clean_text,
                            expected_version=room_ver,
                            editor_name=user_id,
                            edit_comment=str(msg.get("comment") or "CRDT live save").strip(),
                        )
                        self.collab.mark_room_saved(
                            slug,
                            idx,
                            version=int(saved_db["version"]),
                            editor=user_id,
                            saved_clock=saved_clock,
                        )
                    except Exception as exc:
                        ws.send_json({"type": "error", "error": str(exc)})
        finally:
            self.collab.leave_room(slug, idx, site_id)
            ws.close()

