"""Replicated Growable Array (RGA) sequence CRDT for conflict-free live co-editing."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

NodeId = tuple[int, str]
ROOT_ID: NodeId = (0, "")
MAX_PENDING_OPS = 4096


def _norm_id(raw: Any) -> NodeId:
    """Normalize `[clock, site]` or `(clock, site)` into a hashable `NodeId`."""
    if isinstance(raw, (list, tuple)) and len(raw) == 2:
        return (int(raw[0]), str(raw[1]))
    raise ValueError(f"Invalid RGA NodeId: {raw!r}")


@dataclass
class RGANode:
    """Single character atom (or tombstone) inside an `RGADocument`."""

    node_id: NodeId
    parent_id: NodeId
    char: str
    deleted: bool = False


class RGADocument:
    """Conflict-free Replicated Growable Array (RGA) sequence CRDT.

    Concurrent inserts after the same parent atom are totally ordered in descending
    Lamport `(clock, site_id)` order, guaranteeing identical convergence across all
    replicas regardless of operation delivery order.
    """

    def __init__(self, site_id: str = "local") -> None:
        self.site_id: str = str(site_id or "local")
        self.clock: int = 0
        self._seq: list[RGANode] = []
        self._by_id: dict[NodeId, RGANode] = {}
        self._pending_inserts: list[tuple[NodeId, NodeId, str]] = []
        self._pending_deletes: set[NodeId] = set()

    @classmethod
    def from_text(cls, text: str, *, site_id: str = "base") -> RGADocument:
        """Initialize an `RGADocument` populated with `text` chained from `ROOT_ID`."""
        doc = cls(site_id=site_id)
        if text:
            doc.local_insert_text(0, text)
        return doc

    @classmethod
    def from_snapshot(cls, snapshot: dict[str, Any], *, site_id: str = "local") -> RGADocument:
        """Reconstruct an `RGADocument` from a serialized snapshot dict."""
        doc = cls(site_id=site_id)
        doc.clock = max(0, int(snapshot.get("clock") or 0))
        nodes = snapshot.get("nodes") or []
        seq: list[RGANode] = []
        by_id: dict[NodeId, RGANode] = {}
        max_clock = doc.clock
        for raw in nodes:
            if not isinstance(raw, (list, tuple)) or len(raw) < 6:
                continue
            nid: NodeId = (int(raw[0]), str(raw[1]))
            pid: NodeId = (int(raw[2]), str(raw[3]))
            ch = str(raw[4])
            deleted = bool(raw[5])
            node = RGANode(node_id=nid, parent_id=pid, char=ch, deleted=deleted)
            seq.append(node)
            by_id[nid] = node
            if nid[0] > max_clock:
                max_clock = nid[0]
        doc._seq = seq
        doc._by_id = by_id
        doc.clock = max_clock
        return doc

    def to_snapshot(self) -> dict[str, Any]:
        """Serialize full CRDT state (including tombstones) for snapshot synchronization."""
        return {
            "clock": self.clock,
            "nodes": [
                [
                    n.node_id[0],
                    n.node_id[1],
                    n.parent_id[0],
                    n.parent_id[1],
                    n.char,
                    1 if n.deleted else 0,
                ]
                for n in self._seq
            ],
        }

    def text(self) -> str:
        """Materialize the current visible document string."""
        return "".join(n.char for n in self._seq if not n.deleted)

    def visible_length(self) -> int:
        """Return count of non-deleted characters."""
        return sum(1 for n in self._seq if not n.deleted)

    def _index_of_id(self, node_id: NodeId) -> int:
        """Return index of `node_id` in `self._seq`, or `-1` for `ROOT_ID`."""
        if node_id == ROOT_ID:
            return -1
        for idx, node in enumerate(self._seq):
            if node.node_id == node_id:
                return idx
        raise KeyError(f"Parent node {node_id!r} not present.")

    def _visible_predecessor_id(self, visible_index: int) -> NodeId:
        """Return the `NodeId` immediately preceding visible position `visible_index`."""
        if visible_index <= 0:
            return ROOT_ID
        seen = 0
        last_id: NodeId = ROOT_ID
        for node in self._seq:
            if not node.deleted:
                seen += 1
                last_id = node.node_id
                if seen >= visible_index:
                    return last_id
        return last_id

    def _visible_ids_slice(self, visible_index: int, length: int) -> list[NodeId]:
        """Collect up to `length` visible `NodeId`s starting at `visible_index`."""
        if length <= 0:
            return []
        start = max(0, int(visible_index))
        end = start + int(length)
        collected: list[NodeId] = []
        seen = 0
        for node in self._seq:
            if node.deleted:
                continue
            if start <= seen < end:
                collected.append(node.node_id)
                if len(collected) >= length:
                    break
            seen += 1
        return collected

    def anchor_for_offset(self, visible_offset: int) -> NodeId:
        """Return a stable `NodeId` anchor at or just before `visible_offset`."""
        return self._visible_predecessor_id(max(0, int(visible_offset)))

    def offset_for_anchor(self, anchor_id: NodeId | list[Any] | None) -> int:
        """Resolve a previously captured `NodeId` anchor back to a current visible offset."""
        if anchor_id is None:
            return 0
        nid = _norm_id(anchor_id)
        if nid == ROOT_ID:
            return 0
        vis = 0
        for node in self._seq:
            if not node.deleted:
                vis += 1
            if node.node_id == nid:
                return vis
        return self.visible_length()

    def _insert_node_now(self, node_id: NodeId, parent_id: NodeId, char: str) -> bool:
        """Insert a node whose parent is already present, returning True if newly inserted."""
        if node_id in self._by_id:
            return False
        if parent_id != ROOT_ID and parent_id not in self._by_id:
            return False

        parent_idx = self._index_of_id(parent_id)
        pos = parent_idx + 1
        while pos < len(self._seq) and self._seq[pos].node_id > node_id:
            pos += 1

        is_deleted = node_id in self._pending_deletes
        if is_deleted:
            self._pending_deletes.discard(node_id)

        node = RGANode(node_id=node_id, parent_id=parent_id, char=char, deleted=is_deleted)
        self._seq.insert(pos, node)
        self._by_id[node_id] = node
        if node_id[0] > self.clock:
            self.clock = node_id[0]
        return True

    def _flush_pending(self) -> None:
        """Apply any buffered out-of-order inserts whose parents have now arrived."""
        progressed = True
        while progressed and self._pending_inserts:
            progressed = False
            remaining: list[tuple[NodeId, NodeId, str]] = []
            for nid, pid, ch in self._pending_inserts:
                if nid in self._by_id:
                    progressed = True
                    continue
                if pid == ROOT_ID or pid in self._by_id:
                    self._insert_node_now(nid, pid, ch)
                    progressed = True
                else:
                    remaining.append((nid, pid, ch))
            self._pending_inserts = remaining

    def apply_insert(self, node_id: NodeId, parent_id: NodeId, char: str) -> bool:
        """Apply an insert operation idempotently (buffering if parent has not arrived yet)."""
        if node_id[0] > self.clock:
            self.clock = node_id[0]
        if node_id in self._by_id:
            return False
        if parent_id != ROOT_ID and parent_id not in self._by_id:
            if (
                len(self._pending_inserts) < MAX_PENDING_OPS
                and not any(item[0] == node_id for item in self._pending_inserts)
            ):
                self._pending_inserts.append((node_id, parent_id, char))
            return False
        inserted = self._insert_node_now(node_id, parent_id, char)
        if inserted:
            self._flush_pending()
        return inserted

    def apply_delete(self, node_id: NodeId) -> bool:
        """Apply a delete operation idempotently (recording pending tombstone if out-of-order)."""
        node = self._by_id.get(node_id)
        if node is None:
            for idx, (pnid, ppid, pch) in enumerate(self._pending_inserts):
                if pnid == node_id:
                    self._pending_deletes.add(node_id)
                    return True
            if node_id not in self._pending_deletes and len(self._pending_deletes) < MAX_PENDING_OPS:
                self._pending_deletes.add(node_id)
                return True
            return False
        if node.deleted:
            return False
        node.deleted = True
        return True

    def apply_op(self, op: dict[str, Any]) -> bool:
        """Apply a single wire op (`{'t': 'i'|'d', ...}`), returning True if state changed."""
        op_type = op.get("t")
        if op_type == "i":
            nid = _norm_id(op["id"])
            pid = _norm_id(op["p"])
            ch = str(op["c"])
            return self.apply_insert(nid, pid, ch)
        if op_type == "d":
            nid = _norm_id(op["id"])
            return self.apply_delete(nid)
        raise ValueError(f"Unknown CRDT op type: {op_type!r}")

    def apply_ops(self, ops: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Apply a list of wire ops, returning the ops that were accepted/new."""
        applied: list[dict[str, Any]] = []
        for op in ops:
            if not isinstance(op, dict):
                continue
            op_type = op.get("t")
            if op_type == "i":
                nid = _norm_id(op["id"])
                pid = _norm_id(op["p"])
                ch = str(op["c"])
                was_present = nid in self._by_id or any(x[0] == nid for x in self._pending_inserts)
                self.apply_insert(nid, pid, ch)
                if not was_present:
                    applied.append({"t": "i", "id": [nid[0], nid[1]], "p": [pid[0], pid[1]], "c": ch})
            elif op_type == "d":
                nid = _norm_id(op["id"])
                if self.apply_delete(nid):
                    applied.append({"t": "d", "id": [nid[0], nid[1]]})
        return applied

    def local_insert_text(self, visible_index: int, text: str) -> list[dict[str, Any]]:
        """Insert `text` locally at `visible_index` and return generated wire ops."""
        if not text:
            return []
        parent_id = self._visible_predecessor_id(max(0, int(visible_index)))
        ops: list[dict[str, Any]] = []
        for ch in text:
            self.clock = max(self.clock, parent_id[0]) + 1
            nid: NodeId = (self.clock, self.site_id)
            self._insert_node_now(nid, parent_id, ch)
            ops.append({"t": "i", "id": [nid[0], nid[1]], "p": [parent_id[0], parent_id[1]], "c": ch})
            parent_id = nid
        return ops

    def local_delete_range(self, visible_index: int, length: int) -> list[dict[str, Any]]:
        """Delete `length` visible characters starting at `visible_index` and return wire ops."""
        targets = self._visible_ids_slice(visible_index, length)
        ops: list[dict[str, Any]] = []
        for nid in targets:
            if self.apply_delete(nid):
                ops.append({"t": "d", "id": [nid[0], nid[1]]})
        return ops

    def diff_and_apply(self, new_text: str) -> list[dict[str, Any]]:
        """Compute minimal prefix/suffix diff from current text to `new_text`, apply it, and return ops."""
        old_text = self.text()
        if old_text == new_text:
            return []

        old_len = len(old_text)
        new_len = len(new_text)
        prefix = 0
        limit = min(old_len, new_len)
        while prefix < limit and old_text[prefix] == new_text[prefix]:
            prefix += 1

        suffix = 0
        while (
            suffix < (old_len - prefix)
            and suffix < (new_len - prefix)
            and old_text[old_len - 1 - suffix] == new_text[new_len - 1 - suffix]
        ):
            suffix += 1

        del_len = old_len - prefix - suffix
        ins_text = new_text[prefix : new_len - suffix]

        ops: list[dict[str, Any]] = []
        if del_len > 0:
            ops.extend(self.local_delete_range(prefix, del_len))
        if ins_text:
            ops.extend(self.local_insert_text(prefix, ins_text))
        return ops
