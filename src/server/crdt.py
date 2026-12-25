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
        raw_clock = raw[0]
        if isinstance(raw_clock, bool):
            raise ValueError(f"Invalid RGA NodeId clock: {raw!r}")
        return (int(raw_clock), str(raw[1]))
    raise ValueError(f"Invalid RGA NodeId: {raw!r}")


def _is_valid_node_id(node_id: NodeId) -> bool:
    """Return True iff `node_id` has a strictly positive Lamport clock."""
    return node_id[0] > 0


def _is_valid_parent_id(parent_id: NodeId) -> bool:
    """Return True iff `parent_id` is `ROOT_ID` or has a positive Lamport clock."""
    return parent_id == ROOT_ID or parent_id[0] > 0


def _is_valid_char(char: Any) -> bool:
    """Return True iff `char` is a single Unicode character string."""
    return isinstance(char, str) and len(char) == 1


@dataclass(slots=True)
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
        self._pos_by_id: dict[NodeId, int] = {}
        self._pos_dirty: bool = False
        self._last_pos_hint: tuple[NodeId, int] | None = None
        self._pending_inserts: list[tuple[NodeId, NodeId, str]] = []
        self._pending_insert_ids: set[NodeId] = set()
        self._pending_deletes: set[NodeId] = set()

    @classmethod
    def from_text(cls, text: str, *, site_id: str = "base") -> RGADocument:
        """Initialize an `RGADocument` populated with `text` chained from `ROOT_ID` in O(N)."""
        doc = cls(site_id=site_id)
        if not text:
            return doc
        sid = doc.site_id
        seq: list[RGANode] = []
        by_id: dict[NodeId, RGANode] = {}
        parent_id: NodeId = ROOT_ID
        for clock, ch in enumerate(text, start=1):
            nid: NodeId = (clock, sid)
            node = RGANode(node_id=nid, parent_id=parent_id, char=ch, deleted=False)
            seq.append(node)
            by_id[nid] = node
            parent_id = nid
        doc.clock = len(seq)
        doc._seq = seq
        doc._by_id = by_id
        doc._pos_dirty = True
        doc._last_pos_hint = (seq[-1].node_id, len(seq) - 1)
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
            raw_c, raw_pc = raw[0], raw[2]
            if isinstance(raw_c, bool) or isinstance(raw_pc, bool):
                continue
            nid: NodeId = (int(raw_c), str(raw[1]))
            pid: NodeId = (int(raw_pc), str(raw[3]))
            raw_ch = raw[4]
            if not _is_valid_node_id(nid) or not _is_valid_parent_id(pid) or not _is_valid_char(raw_ch):
                continue
            if nid in by_id:
                continue
            deleted = bool(raw[5])
            node = RGANode(node_id=nid, parent_id=pid, char=raw_ch, deleted=deleted)
            seq.append(node)
            by_id[nid] = node
            if nid[0] > max_clock:
                max_clock = nid[0]
        doc._seq = seq
        doc._by_id = by_id
        doc._pos_dirty = True
        if seq:
            doc._last_pos_hint = (seq[-1].node_id, len(seq) - 1)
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
        if node_id not in self._by_id:
            raise KeyError(f"Parent node {node_id!r} not present.")
        hint = self._last_pos_hint
        if hint is not None:
            h_id, h_idx = hint
            if h_id == node_id and 0 <= h_idx < len(self._seq) and self._seq[h_idx].node_id == node_id:
                return h_idx
        if self._pos_dirty:
            self._pos_by_id = {node.node_id: idx for idx, node in enumerate(self._seq)}
            self._pos_dirty = False
        idx = self._pos_by_id.get(node_id)
        if idx is None:
            self._pos_by_id = {node.node_id: i for i, node in enumerate(self._seq)}
            self._pos_dirty = False
            idx = self._pos_by_id.get(node_id)
        if idx is None:
            raise KeyError(f"Parent node {node_id!r} not present.")
        return idx

    def _visible_predecessor_with_index(self, visible_index: int) -> tuple[NodeId, int]:
        """Return `(node_id, seq_index)` immediately preceding `visible_index`."""
        if visible_index <= 0:
            return ROOT_ID, -1
        seen = 0
        last_id: NodeId = ROOT_ID
        last_idx = -1
        for idx, node in enumerate(self._seq):
            if not node.deleted:
                seen += 1
                last_id = node.node_id
                last_idx = idx
                if seen >= visible_index:
                    return last_id, last_idx
        return last_id, last_idx

    def _visible_predecessor_id(self, visible_index: int) -> NodeId:
        """Return the `NodeId` immediately preceding visible position `visible_index`."""
        node_id, _ = self._visible_predecessor_with_index(visible_index)
        return node_id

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
        if not _is_valid_node_id(node_id) or not _is_valid_parent_id(parent_id) or not _is_valid_char(char):
            return False
        if node_id in self._by_id:
            return False
        if parent_id != ROOT_ID and parent_id not in self._by_id:
            return False

        parent_idx = self._index_of_id(parent_id)
        seq = self._seq
        seq_len = len(seq)
        pos = parent_idx + 1
        while pos < seq_len and seq[pos].node_id > node_id:
            pos += 1

        is_deleted = False
        if self._pending_deletes and node_id in self._pending_deletes:
            self._pending_deletes.discard(node_id)
            is_deleted = True

        node = RGANode(node_id=node_id, parent_id=parent_id, char=char, deleted=is_deleted)
        if pos == seq_len:
            seq.append(node)
            if not self._pos_dirty:
                self._pos_by_id[node_id] = pos
        else:
            seq.insert(pos, node)
            self._pos_dirty = True
        self._last_pos_hint = (node_id, pos)
        self._by_id[node_id] = node
        if node_id[0] > self.clock:
            self.clock = node_id[0]
        return True

    def _insert_chain_at(self, pos: int, nodes: list[RGANode]) -> None:
        """Splice a pre-validated contiguous node chain into `self._seq` at `pos`."""
        if not nodes:
            return
        seq = self._seq
        seq_len = len(seq)
        if pos == seq_len:
            seq.extend(nodes)
            if not self._pos_dirty:
                for offset, node in enumerate(nodes):
                    self._pos_by_id[node.node_id] = pos + offset
        else:
            seq[pos:pos] = nodes
            self._pos_dirty = True
        self._last_pos_hint = (nodes[-1].node_id, pos + len(nodes) - 1)

    def _flush_pending(self) -> None:
        """Apply any buffered out-of-order inserts whose parents have now arrived."""
        progressed = True
        while progressed and self._pending_inserts:
            progressed = False
            remaining: list[tuple[NodeId, NodeId, str]] = []
            remaining_ids: set[NodeId] = set()
            for nid, pid, ch in self._pending_inserts:
                if nid in self._by_id:
                    progressed = True
                    continue
                if pid == ROOT_ID or pid in self._by_id:
                    self._insert_node_now(nid, pid, ch)
                    progressed = True
                else:
                    remaining.append((nid, pid, ch))
                    remaining_ids.add(nid)
            self._pending_inserts = remaining
            self._pending_insert_ids = remaining_ids

    def apply_insert(self, node_id: NodeId, parent_id: NodeId, char: str) -> bool:
        """Apply an insert operation idempotently (buffering if parent has not arrived yet)."""
        if not _is_valid_node_id(node_id) or not _is_valid_parent_id(parent_id) or not _is_valid_char(char):
            return False
        if node_id[0] > self.clock:
            self.clock = node_id[0]
        if node_id in self._by_id:
            return False
        if parent_id != ROOT_ID and parent_id not in self._by_id:
            if (
                len(self._pending_inserts) < MAX_PENDING_OPS
                and node_id not in self._pending_insert_ids
            ):
                self._pending_inserts.append((node_id, parent_id, char))
                self._pending_insert_ids.add(node_id)
            return False
        inserted = self._insert_node_now(node_id, parent_id, char)
        if inserted and self._pending_inserts:
            self._flush_pending()
        return inserted

    def apply_remote_insert(self, node_id: NodeId, parent_id: NodeId, char: str) -> bool:
        """Alias for `apply_insert` with full single-character and positive-clock validation."""
        return self.apply_insert(node_id, parent_id, char)

    def apply_delete(self, node_id: NodeId) -> bool:
        """Apply a delete operation idempotently (recording pending tombstone if out-of-order)."""
        if not _is_valid_node_id(node_id):
            return False
        node = self._by_id.get(node_id)
        if node is None:
            if node_id in self._pending_insert_ids:
                if node_id not in self._pending_deletes:
                    self._pending_deletes.add(node_id)
                    return True
                return False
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
            raw_ch = op.get("c")
            if not _is_valid_char(raw_ch) or not _is_valid_node_id(nid) or not _is_valid_parent_id(pid):
                return False
            return self.apply_insert(nid, pid, raw_ch)
        if op_type == "d":
            nid = _norm_id(op["id"])
            if not _is_valid_node_id(nid):
                return False
            return self.apply_delete(nid)
        raise ValueError(f"Unknown CRDT op type: {op_type!r}")

    def apply_ops(self, ops: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Apply a list of wire ops (batching contiguous insert chains), returning accepted/new ops."""
        applied: list[dict[str, Any]] = []
        n_ops = len(ops)
        idx = 0
        while idx < n_ops:
            op = ops[idx]
            idx += 1
            if not isinstance(op, dict):
                continue
            op_type = op.get("t")
            if op_type == "i":
                if "id" not in op or "p" not in op or "c" not in op:
                    continue
                nid = _norm_id(op["id"])
                pid = _norm_id(op["p"])
                raw_ch = op["c"]
                if not _is_valid_node_id(nid) or not _is_valid_parent_id(pid) or not _is_valid_char(raw_ch):
                    continue
                if nid in self._by_id or nid in self._pending_insert_ids:
                    if nid[0] > self.clock:
                        self.clock = nid[0]
                    continue

                if pid != ROOT_ID and pid not in self._by_id:
                    if nid[0] > self.clock:
                        self.clock = nid[0]
                    if len(self._pending_inserts) < MAX_PENDING_OPS:
                        self._pending_inserts.append((nid, pid, raw_ch))
                        self._pending_insert_ids.add(nid)
                        applied.append({"t": "i", "id": [nid[0], nid[1]], "p": [pid[0], pid[1]], "c": raw_ch})
                    continue

                # Fast-path: splice contiguous increasing insert chains in O(N + M)
                parent_idx = self._index_of_id(pid)
                seq = self._seq
                seq_len = len(seq)
                pos = parent_idx + 1
                while pos < seq_len and seq[pos].node_id > nid:
                    pos += 1

                batch_nodes: list[RGANode] = []
                by_id = self._by_id
                pending_deletes = self._pending_deletes

                cur_nid = nid
                cur_pid = pid
                cur_ch: str = raw_ch
                while True:
                    is_deleted = False
                    if pending_deletes and cur_nid in pending_deletes:
                        pending_deletes.discard(cur_nid)
                        is_deleted = True
                    node = RGANode(node_id=cur_nid, parent_id=cur_pid, char=cur_ch, deleted=is_deleted)
                    batch_nodes.append(node)
                    by_id[cur_nid] = node
                    if cur_nid[0] > self.clock:
                        self.clock = cur_nid[0]
                    applied.append(
                        {"t": "i", "id": [cur_nid[0], cur_nid[1]], "p": [cur_pid[0], cur_pid[1]], "c": cur_ch}
                    )

                    if idx >= n_ops:
                        break
                    nxt = ops[idx]
                    if not isinstance(nxt, dict) or nxt.get("t") != "i":
                        break
                    if "id" not in nxt or "p" not in nxt or "c" not in nxt:
                        break
                    try:
                        nxt_nid = _norm_id(nxt["id"])
                        nxt_pid = _norm_id(nxt["p"])
                    except ValueError:
                        break
                    nxt_ch = nxt["c"]
                    if (
                        not _is_valid_node_id(nxt_nid)
                        or not _is_valid_char(nxt_ch)
                        or nxt_pid != cur_nid
                        or not (nxt_nid > cur_nid)
                        or nxt_nid in by_id
                        or nxt_nid in self._pending_insert_ids
                    ):
                        break
                    cur_nid = nxt_nid
                    cur_pid = nxt_pid
                    cur_ch = nxt_ch
                    idx += 1

                self._insert_chain_at(pos, batch_nodes)
                if self._pending_inserts:
                    self._flush_pending()
            elif op_type == "d":
                if "id" not in op:
                    continue
                nid = _norm_id(op["id"])
                if not _is_valid_node_id(nid):
                    continue
                if self.apply_delete(nid):
                    applied.append({"t": "d", "id": [nid[0], nid[1]]})
        return applied

    def local_insert_text(self, visible_index: int, text: str) -> list[dict[str, Any]]:
        """Insert `text` locally at `visible_index` in O(N + len(text)) and return generated wire ops."""
        if not text:
            return []
        parent_id, parent_idx = self._visible_predecessor_with_index(max(0, int(visible_index)))
        first_clock = max(self.clock, parent_id[0]) + 1
        sid = self.site_id
        first_nid: NodeId = (first_clock, sid)

        seq = self._seq
        seq_len = len(seq)
        pos = parent_idx + 1
        while pos < seq_len and seq[pos].node_id > first_nid:
            pos += 1

        new_nodes: list[RGANode] = []
        ops: list[dict[str, Any]] = []
        by_id = self._by_id
        pending_deletes = self._pending_deletes
        cur_parent = parent_id
        cur_clock = first_clock - 1

        for ch in text:
            cur_clock += 1
            nid: NodeId = (cur_clock, sid)
            is_deleted = False
            if pending_deletes and nid in pending_deletes:
                pending_deletes.discard(nid)
                is_deleted = True
            node = RGANode(node_id=nid, parent_id=cur_parent, char=ch, deleted=is_deleted)
            new_nodes.append(node)
            by_id[nid] = node
            ops.append({"t": "i", "id": [cur_clock, sid], "p": [cur_parent[0], cur_parent[1]], "c": ch})
            cur_parent = nid

        self.clock = cur_clock
        self._insert_chain_at(pos, new_nodes)
        if self._pending_inserts:
            self._flush_pending()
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
