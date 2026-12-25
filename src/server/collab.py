"""Thread-safe real-time collaboration presence tracker and SSE event broadcast hub."""

from __future__ import annotations

import queue
import secrets
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from .crdt import RGADocument

PEER_PALETTE: tuple[str, ...] = (
    "#5c9ce6",
    "#3fb97a",
    "#e5a93c",
    "#e05d6f",
    "#a371f7",
    "#39c5cf",
    "#f778ba",
)

VALID_EVENT_TYPES = frozenset(
    {
        "presence_update",
        "chapter_updated",
        "bible_updated",
        "comment_added",
        "comment_updated",
    }
)


def _utc_now_iso() -> str:
    """Return an ISO-8601 UTC timestamp."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass
class RoomPeer:
    """Connected WebSocket co-editor inside a CRDT chapter room."""

    site_id: str
    user_id: str
    display_name: str
    color: str
    readonly: bool
    ws: Any
    cursor_start: int = 0
    cursor_end: int = 0

    def public_dict(self) -> dict[str, Any]:
        return {
            "site_id": self.site_id,
            "user_id": self.user_id,
            "display_name": self.display_name,
            "color": self.color,
            "readonly": self.readonly,
            "cursor_start": self.cursor_start,
            "cursor_end": self.cursor_end,
        }


DEFAULT_EMPTY_DIRTY_ROOM_TTL_SECONDS = 300.0
DEFAULT_MAX_CRDT_ROOMS = 64


@dataclass
class CRDTDocumentRoom:
    """In-memory RGA CRDT document room for `(slug, chapter_index)`."""

    slug: str
    chapter_index: int
    doc: RGADocument
    version: int = 1
    epoch: int = 1
    dirty: bool = False
    peers: dict[str, RoomPeer] = field(default_factory=dict)
    last_empty_at: float | None = None


class CollaborationHub:
    """In-memory presence registry, SSE fan-out hub, and CRDT WebSocket rooms."""

    def __init__(
        self,
        presence_ttl_seconds: float = 60.0,
        *,
        empty_dirty_room_ttl_seconds: float = DEFAULT_EMPTY_DIRTY_ROOM_TTL_SECONDS,
        max_rooms: int = DEFAULT_MAX_CRDT_ROOMS,
    ) -> None:
        self._ttl = max(0.01, float(presence_ttl_seconds))
        self._empty_dirty_room_ttl = max(0.0, float(empty_dirty_room_ttl_seconds))
        self._max_rooms = max(1, int(max_rooms))
        self._lock = threading.RLock()
        self._subscribers: list[queue.Queue[dict[str, Any]]] = []
        self._presence: dict[str, dict[str, Any]] = {}
        self._rooms: dict[tuple[str, int], CRDTDocumentRoom] = {}
        self._peer_seq: int = 0

    def subscribe(self, *, maxsize: int = 256) -> queue.Queue[dict[str, Any]]:
        """Register and return a new bounded SSE subscriber queue."""
        q: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=max(1, int(maxsize)))
        with self._lock:
            self._subscribers.append(q)
        return q

    def unsubscribe(self, q: queue.Queue[dict[str, Any]]) -> None:
        """Unregister an SSE subscriber queue safely."""
        with self._lock:
            self._subscribers = [sub for sub in self._subscribers if sub is not q]

    def _prune_expired_locked(self, now_mono: float) -> list[dict[str, Any]]:
        """Remove expired presence entries while holding `self._lock`; return removed snapshots."""
        expired_ids = [
            uid
            for uid, entry in self._presence.items()
            if (now_mono - float(entry["_last_seen_mono"])) > self._ttl
        ]
        removed: list[dict[str, Any]] = []
        for uid in expired_ids:
            removed.append(self._public_entry(self._presence.pop(uid)))
        return removed

    @staticmethod
    def _public_entry(entry: dict[str, Any]) -> dict[str, Any]:
        """Return a JSON-safe copy of an internal presence record."""
        return {
            "user_id": str(entry["user_id"]),
            "display_name": str(entry["display_name"]),
            "slug": str(entry["slug"]),
            "chapter_index": entry["chapter_index"],
            "view": str(entry["view"]),
            "editing": bool(entry["editing"]),
            "last_seen": str(entry["last_seen"]),
        }

    def _snapshot_presence_locked(
        self,
        *,
        slug: str | None = None,
        chapter_index: int | None = None,
    ) -> list[dict[str, Any]]:
        """Filter and sort active presence records while holding `self._lock`."""
        clean_slug = slug.strip() if slug is not None and slug.strip() else None
        target_chapter = int(chapter_index) if chapter_index is not None else None

        items: list[dict[str, Any]] = []
        for entry in self._presence.values():
            if clean_slug is not None and entry["slug"] != clean_slug:
                continue
            if target_chapter is not None and entry["chapter_index"] != target_chapter:
                continue
            items.append(self._public_entry(entry))
        items.sort(key=lambda item: (item["slug"], item["user_id"]))
        return items

    def heartbeat(
        self,
        user_id: str,
        *,
        display_name: str = "",
        slug: str = "",
        chapter_index: int | None = None,
        view: str = "reader",
        editing: bool = False,
    ) -> list[dict[str, Any]]:
        """Record or refresh a collaborator's active presence and broadcast `presence_update`."""
        uid = str(user_id or "").strip()
        if not uid:
            raise ValueError("user_id is required.")

        clean_slug = str(slug or "").strip()
        clean_name = str(display_name or "").strip() or uid
        clean_view = str(view or "reader").strip() or "reader"
        idx = int(chapter_index) if chapter_index is not None else None
        now_mono = time.monotonic()
        now_iso = _utc_now_iso()

        with self._lock:
            self._prune_expired_locked(now_mono)
            self._presence[uid] = {
                "user_id": uid,
                "display_name": clean_name,
                "slug": clean_slug,
                "chapter_index": idx,
                "view": clean_view,
                "editing": bool(editing),
                "last_seen": now_iso,
                "_last_seen_mono": now_mono,
            }
            scoped_presence = self._snapshot_presence_locked(
                slug=clean_slug if clean_slug else None
            )

        self.broadcast(
            "presence_update",
            {
                "slug": clean_slug,
                "chapter_index": idx,
                "presence": scoped_presence,
            },
        )
        return scoped_presence

    def leave(self, user_id: str) -> list[dict[str, Any]]:
        """Remove a collaborator immediately and broadcast `presence_update`."""
        uid = str(user_id or "").strip()
        if not uid:
            raise ValueError("user_id is required.")

        now_mono = time.monotonic()
        with self._lock:
            self._prune_expired_locked(now_mono)
            removed = self._presence.pop(uid, None)
            prev_slug = str(removed["slug"]) if removed else ""
            remaining = self._snapshot_presence_locked()
            scoped = (
                self._snapshot_presence_locked(slug=prev_slug)
                if prev_slug
                else remaining
            )

        self.broadcast(
            "presence_update",
            {
                "slug": prev_slug,
                "user_id": uid,
                "presence": scoped,
            },
        )
        return remaining

    def active_presence(
        self,
        *,
        slug: str | None = None,
        chapter_index: int | None = None,
    ) -> list[dict[str, Any]]:
        """Return active collaborators after pruning expired heartbeats."""
        now_mono = time.monotonic()
        with self._lock:
            self._prune_expired_locked(now_mono)
            return self._snapshot_presence_locked(
                slug=slug,
                chapter_index=chapter_index,
            )

    def broadcast(self, event_type: str, payload: dict[str, Any]) -> int:
        """Fan out an event to all live SSE subscriber queues without blocking slow clients."""
        clean_type = str(event_type or "").strip()
        if not clean_type:
            raise ValueError("event_type is required.")

        event = {
            "event": clean_type,
            "data": dict(payload or {}),
            "timestamp": _utc_now_iso(),
        }

        with self._lock:
            subs = list(self._subscribers)

        delivered = 0
        for q in subs:
            try:
                q.put_nowait(event)
                delivered += 1
            except queue.Full:
                try:
                    q.get_nowait()
                except queue.Empty:
                    pass
                try:
                    q.put_nowait(event)
                    delivered += 1
                except queue.Full:
                    pass
        return delivered

    # ------------------------------------------------------------------
    # CRDT WebSocket Co-Editing Rooms
    # ------------------------------------------------------------------

    @staticmethod
    def _broadcast_room_sockets(
        sockets: list[Any],
        message: dict[str, Any],
    ) -> None:
        """Send a JSON CRDT frame to each socket outside the hub lock."""
        for ws in sockets:
            try:
                ws.send_json(message)
            except Exception:
                pass

    def _prune_empty_rooms_locked(self, now_mono: float | None = None) -> int:
        """Evict clean empty rooms, expired empty dirty rooms, and excess empty rooms over cap."""
        now = time.monotonic() if now_mono is None else float(now_mono)
        evicted = 0
        for key, room in list(self._rooms.items()):
            if room.peers:
                continue
            if not room.dirty:
                self._rooms.pop(key, None)
                evicted += 1
                continue
            if room.last_empty_at is None:
                room.last_empty_at = now
            elif (now - room.last_empty_at) >= self._empty_dirty_room_ttl:
                self._rooms.pop(key, None)
                evicted += 1

        if len(self._rooms) > self._max_rooms:
            empty_candidates = sorted(
                ((key, room) for key, room in self._rooms.items() if not room.peers),
                key=lambda item: item[1].last_empty_at if item[1].last_empty_at is not None else 0.0,
            )
            excess = len(self._rooms) - self._max_rooms
            for key, _room in empty_candidates[:excess]:
                self._rooms.pop(key, None)
                evicted += 1
        return evicted

    def prune_empty_rooms(self, *, now_mono: float | None = None) -> int:
        """Public helper to evict expired or excess empty CRDT rooms."""
        with self._lock:
            return self._prune_empty_rooms_locked(now_mono=now_mono)

    def join_room(
        self,
        slug: str,
        chapter_index: int,
        *,
        initial_text: str,
        version: int,
        user_id: str,
        display_name: str,
        readonly: bool,
        ws: Any,
    ) -> dict[str, Any]:
        """Join (or lazily create) a CRDT co-editing room and return its `init` payload."""
        key = (str(slug), int(chapter_index))
        clean_uid = str(user_id or "local").strip() or "local"
        clean_name = str(display_name or clean_uid).strip() or clean_uid
        now_mono = time.monotonic()

        with self._lock:
            self._prune_empty_rooms_locked(now_mono)
            room = self._rooms.get(key)
            if room is None:
                room = CRDTDocumentRoom(
                    slug=key[0],
                    chapter_index=key[1],
                    doc=RGADocument.from_text(initial_text, site_id="base"),
                    version=int(version or 1),
                )
                self._rooms[key] = room
            else:
                room.last_empty_at = None

            self._peer_seq += 1
            site_id = f"s{self._peer_seq}_{secrets.token_hex(3)}"
            color = PEER_PALETTE[(self._peer_seq - 1) % len(PEER_PALETTE)]
            peer = RoomPeer(
                site_id=site_id,
                user_id=clean_uid,
                display_name=clean_name,
                color=color,
                readonly=bool(readonly),
                ws=ws,
            )
            room.peers[site_id] = peer
            if len(self._rooms) > self._max_rooms:
                self._prune_empty_rooms_locked(now_mono)
            peers_snapshot = [p.public_dict() for p in room.peers.values()]
            other_sockets = [p.ws for sid, p in room.peers.items() if sid != site_id]
            init_payload = {
                "type": "init",
                "slug": room.slug,
                "index": room.chapter_index,
                "site_id": site_id,
                "color": color,
                "epoch": room.epoch,
                "version": room.version,
                "readonly": bool(readonly),
                "dirty": room.dirty,
                "snapshot": room.doc.to_snapshot(),
                "peers": peers_snapshot,
            }
            peer_public = peer.public_dict()

        if other_sockets:
            self._broadcast_room_sockets(
                other_sockets,
                {"type": "peer_joined", "peer": peer_public, "peers": peers_snapshot},
            )
        return init_payload

    def leave_room(self, slug: str, chapter_index: int, site_id: str) -> None:
        """Remove a peer from a CRDT room, prune empty rooms, and notify remaining co-editors."""
        key = (str(slug), int(chapter_index))
        other_sockets: list[Any] = []
        peers_snapshot: list[dict[str, Any]] = []
        now_mono = time.monotonic()
        with self._lock:
            room = self._rooms.get(key)
            if room is None:
                self._prune_empty_rooms_locked(now_mono)
                return
            room.peers.pop(site_id, None)
            if not room.peers:
                room.last_empty_at = now_mono
                if not room.dirty:
                    self._rooms.pop(key, None)
                self._prune_empty_rooms_locked(now_mono)
                return
            peers_snapshot = [p.public_dict() for p in room.peers.values()]
            other_sockets = [p.ws for p in room.peers.values()]

        if other_sockets:
            self._broadcast_room_sockets(
                other_sockets,
                {"type": "peer_left", "site_id": site_id, "peers": peers_snapshot},
            )

    def apply_room_ops(
        self,
        slug: str,
        chapter_index: int,
        site_id: str,
        *,
        epoch: int | None,
        ops: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Apply CRDT operations from `site_id` (bounded per batch) and broadcast deltas."""
        if len(ops) > 5000:
            raise ValueError("CRDT batch exceeds maximum of 5000 operations per message.")
        key = (str(slug), int(chapter_index))
        other_sockets: list[Any] = []
        applied: list[dict[str, Any]] = []
        cur_epoch = 1

        with self._lock:
            room = self._rooms.get(key)
            if room is None:
                return []
            peer = room.peers.get(site_id)
            if peer is None or peer.readonly:
                return []
            if epoch is not None and int(epoch) != room.epoch:
                return []
            applied = room.doc.apply_ops(ops)
            if not applied:
                return []
            room.dirty = True
            cur_epoch = room.epoch
            other_sockets = [p.ws for sid, p in room.peers.items() if sid != site_id]

        if other_sockets:
            self._broadcast_room_sockets(
                other_sockets,
                {
                    "type": "ops",
                    "from": site_id,
                    "epoch": cur_epoch,
                    "ops": applied,
                },
            )
        return applied

    def update_peer_cursor(
        self,
        slug: str,
        chapter_index: int,
        site_id: str,
        start: int,
        end: int,
    ) -> None:
        """Update a co-editor's selection range and broadcast to other room peers."""
        key = (str(slug), int(chapter_index))
        other_sockets: list[Any] = []
        payload: dict[str, Any] | None = None
        with self._lock:
            room = self._rooms.get(key)
            if room is None:
                return
            peer = room.peers.get(site_id)
            if peer is None:
                return
            peer.cursor_start = max(0, int(start))
            peer.cursor_end = max(0, int(end))
            other_sockets = [p.ws for sid, p in room.peers.items() if sid != site_id]
            payload = {
                "type": "peer_cursor",
                "site_id": site_id,
                "cursor_start": peer.cursor_start,
                "cursor_end": peer.cursor_end,
            }
        if other_sockets and payload is not None:
            self._broadcast_room_sockets(other_sockets, payload)

    def get_room_text(self, slug: str, chapter_index: int) -> tuple[str, int] | None:
        """Return `(materialized_text, room_version)` if the room is open, else None."""
        key = (str(slug), int(chapter_index))
        with self._lock:
            room = self._rooms.get(key)
            if room is None:
                return None
            return room.doc.text(), room.version

    def get_room_snapshot_for_save(
        self, slug: str, chapter_index: int
    ) -> tuple[str, int, int] | None:
        """Return `(materialized_text, room_version, doc_clock)` atomically for race-free saves."""
        key = (str(slug), int(chapter_index))
        with self._lock:
            room = self._rooms.get(key)
            if room is None:
                return None
            return room.doc.text(), room.version, int(room.doc.clock)

    def mark_room_saved(
        self,
        slug: str,
        chapter_index: int,
        *,
        version: int,
        editor: str,
        saved_clock: int | None = None,
    ) -> None:
        """Update room version/dirty flag after persistence and notify room peers."""
        key = (str(slug), int(chapter_index))
        sockets: list[Any] = []
        with self._lock:
            room = self._rooms.get(key)
            if room is None:
                return
            room.version = int(version)
            # Only clear dirty when no newer CRDT ops arrived while disk/DB save was running
            if saved_clock is None or int(room.doc.clock) == int(saved_clock):
                room.dirty = False
            if not room.peers:
                if not room.dirty:
                    self._rooms.pop(key, None)
                elif room.last_empty_at is None:
                    room.last_empty_at = time.monotonic()
                return
            sockets = [p.ws for p in room.peers.values()]
        if sockets:
            self._broadcast_room_sockets(
                sockets,
                {
                    "type": "saved",
                    "slug": str(slug),
                    "index": int(chapter_index),
                    "version": int(version),
                    "editor": str(editor),
                },
            )

    def reset_room(
        self,
        slug: str,
        chapter_index: int,
        *,
        text: str,
        version: int,
        editor: str = "studio",
    ) -> None:
        """Reset an active CRDT room (e.g. after external REST save or revision restore)."""
        key = (str(slug), int(chapter_index))
        sockets: list[Any] = []
        reset_msg: dict[str, Any] | None = None
        with self._lock:
            room = self._rooms.get(key)
            if room is None:
                return
            room.epoch += 1
            room.doc = RGADocument.from_text(text, site_id="base")
            room.version = int(version)
            room.dirty = False
            if not room.peers:
                self._rooms.pop(key, None)
                return
            sockets = [p.ws for p in room.peers.values()]
            reset_msg = {
                "type": "doc_reset",
                "slug": room.slug,
                "index": room.chapter_index,
                "epoch": room.epoch,
                "version": room.version,
                "snapshot": room.doc.to_snapshot(),
                "editor": str(editor),
            }
        if sockets and reset_msg is not None:
            self._broadcast_room_sockets(sockets, reset_msg)
