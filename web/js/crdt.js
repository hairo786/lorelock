/**
 * Replicated Growable Array (RGA) sequence CRDT — wire-compatible with `src/server/crdt.py`.
 */

const ROOT_CLOCK = 0;
const ROOT_SITE = "";
const MAX_PENDING_OPS = 4096;
const MAX_SPLICE_ARGS = 16384;

function compareIds(aClock, aSite, bClock, bSite) {
  if (aClock !== bClock) return aClock > bClock ? 1 : -1;
  if (aSite === bSite) return 0;
  return aSite > bSite ? 1 : -1;
}

function idKey(clock, site) {
  return `${Number(clock)}:${String(site)}`;
}

function isValidNodeClock(clock) {
  return typeof clock === "number" && Number.isInteger(clock) && clock > 0;
}

function isValidParentId(clock, site) {
  return (clock === ROOT_CLOCK && site === ROOT_SITE) || isValidNodeClock(clock);
}

function isSingleCodePoint(ch) {
  if (typeof ch !== "string" || ch.length === 0) return false;
  if (ch.length === 1) return true;
  if (ch.length === 2) {
    const cp = ch.codePointAt(0);
    return cp !== undefined && cp > 0xffff;
  }
  return false;
}

export class RGADocument {
  constructor(siteId = "local") {
    this.siteId = String(siteId || "local");
    this.clock = 0;
    this._seq = [];
    this._byKey = new Map();
    this._posByKey = new Map();
    this._posDirty = false;
    this._lastPosKey = null;
    this._lastPosIdx = -1;
    this._pendingInserts = [];
    this._pendingInsertKeys = new Set();
    this._pendingDeletes = new Set();
  }

  static fromText(text, siteId = "base") {
    const doc = new RGADocument(siteId);
    if (!text) return doc;
    const sid = doc.siteId;
    let pClock = ROOT_CLOCK;
    let pSite = ROOT_SITE;
    let clock = 0;
    for (const ch of String(text)) {
      clock += 1;
      const key = idKey(clock, sid);
      const node = { clock, site: sid, pClock, pSite, char: ch, deleted: false, key };
      doc._seq.push(node);
      doc._byKey.set(key, node);
      pClock = clock;
      pSite = sid;
    }
    doc.clock = clock;
    doc._posDirty = true;
    if (doc._seq.length > 0) {
      const last = doc._seq[doc._seq.length - 1];
      doc._lastPosKey = last.key;
      doc._lastPosIdx = doc._seq.length - 1;
    }
    return doc;
  }

  static fromSnapshot(snapshot, siteId = "local") {
    const doc = new RGADocument(siteId);
    doc.clock = Math.max(0, Number(snapshot?.clock || 0));
    const nodes = Array.isArray(snapshot?.nodes) ? snapshot.nodes : [];
    for (const raw of nodes) {
      if (!Array.isArray(raw) || raw.length < 6) continue;
      const clock = Number(raw[0]);
      const site = String(raw[1]);
      const pClock = Number(raw[2]);
      const pSite = String(raw[3]);
      const char = raw[4];
      if (!isValidNodeClock(clock) || !isValidParentId(pClock, pSite) || !isSingleCodePoint(char)) {
        continue;
      }
      const deleted = Boolean(raw[5]);
      const key = idKey(clock, site);
      if (doc._byKey.has(key)) continue;
      const node = { clock, site, pClock, pSite, char, deleted, key };
      doc._seq.push(node);
      doc._byKey.set(key, node);
      if (clock > doc.clock) doc.clock = clock;
    }
    doc._posDirty = true;
    if (doc._seq.length > 0) {
      const last = doc._seq[doc._seq.length - 1];
      doc._lastPosKey = last.key;
      doc._lastPosIdx = doc._seq.length - 1;
    }
    return doc;
  }

  text() {
    const parts = [];
    for (const node of this._seq) {
      if (!node.deleted) parts.push(node.char);
    }
    return parts.join("");
  }

  visibleLength() {
    let count = 0;
    for (const node of this._seq) {
      if (!node.deleted) count += 1;
    }
    return count;
  }

  _visiblePredecessorWithIndex(visibleIndex) {
    if (visibleIndex <= 0) return [ROOT_CLOCK, ROOT_SITE, -1];
    let seen = 0;
    let lastClock = ROOT_CLOCK;
    let lastSite = ROOT_SITE;
    let lastIdx = -1;
    const seq = this._seq;
    for (let i = 0; i < seq.length; i += 1) {
      const node = seq[i];
      if (!node.deleted) {
        seen += 1;
        lastClock = node.clock;
        lastSite = node.site;
        lastIdx = i;
        if (seen >= visibleIndex) {
          return [lastClock, lastSite, lastIdx];
        }
      }
    }
    return [lastClock, lastSite, lastIdx];
  }

  _visiblePredecessorId(visibleIndex) {
    const [clock, site] = this._visiblePredecessorWithIndex(visibleIndex);
    return [clock, site];
  }

  _visibleIdsSlice(visibleIndex, length) {
    if (length <= 0) return [];
    const start = Math.max(0, Math.floor(visibleIndex));
    const end = start + Math.floor(length);
    const out = [];
    let seen = 0;
    for (const node of this._seq) {
      if (node.deleted) continue;
      if (seen >= start && seen < end) {
        out.push([node.clock, node.site]);
        if (out.length >= length) break;
      }
      seen += 1;
    }
    return out;
  }

  anchorForOffset(visibleOffset) {
    return this._visiblePredecessorId(Math.max(0, Math.floor(Number(visibleOffset) || 0)));
  }

  offsetForAnchor(anchor) {
    if (!Array.isArray(anchor) || anchor.length < 2) return 0;
    const targetClock = Number(anchor[0]);
    const targetSite = String(anchor[1]);
    if (targetClock === ROOT_CLOCK && targetSite === ROOT_SITE) return 0;
    const targetKey = idKey(targetClock, targetSite);
    let vis = 0;
    for (const node of this._seq) {
      if (!node.deleted) vis += 1;
      if (node.key === targetKey) return vis;
    }
    return this.visibleLength();
  }

  _indexOfId(clock, site) {
    if (clock === ROOT_CLOCK && site === ROOT_SITE) return -1;
    const key = idKey(clock, site);
    if (!this._byKey.has(key)) return -2;
    if (
      this._lastPosKey === key &&
      this._lastPosIdx >= 0 &&
      this._lastPosIdx < this._seq.length &&
      this._seq[this._lastPosIdx].key === key
    ) {
      return this._lastPosIdx;
    }
    if (this._posDirty) {
      this._posByKey.clear();
      const seq = this._seq;
      for (let i = 0; i < seq.length; i += 1) {
        this._posByKey.set(seq[i].key, i);
      }
      this._posDirty = false;
    }
    let idx = this._posByKey.get(key);
    if (idx === undefined) {
      this._posByKey.clear();
      const seq = this._seq;
      for (let i = 0; i < seq.length; i += 1) {
        this._posByKey.set(seq[i].key, i);
      }
      this._posDirty = false;
      idx = this._posByKey.get(key);
    }
    return idx === undefined ? -2 : idx;
  }

  _spliceNodesAt(pos, nodes) {
    const count = nodes.length;
    if (count === 0) return;
    const seq = this._seq;
    const seqLen = seq.length;
    if (pos === seqLen) {
      for (let i = 0; i < count; i += 1) {
        const node = nodes[i];
        seq.push(node);
        if (!this._posDirty) {
          this._posByKey.set(node.key, pos + i);
        }
      }
    } else if (count <= MAX_SPLICE_ARGS) {
      seq.splice(pos, 0, ...nodes);
      this._posDirty = true;
    } else {
      const nextSeq = new Array(seqLen + count);
      for (let i = 0; i < pos; i += 1) nextSeq[i] = seq[i];
      for (let i = 0; i < count; i += 1) nextSeq[pos + i] = nodes[i];
      for (let i = pos; i < seqLen; i += 1) nextSeq[i + count] = seq[i];
      this._seq = nextSeq;
      this._posDirty = true;
    }
    this._lastPosKey = nodes[count - 1].key;
    this._lastPosIdx = pos + count - 1;
  }

  _insertNodeNow(clock, site, pClock, pSite, char) {
    if (!isValidNodeClock(clock) || !isValidParentId(pClock, pSite) || !isSingleCodePoint(char)) {
      return false;
    }
    const key = idKey(clock, site);
    if (this._byKey.has(key)) return false;

    const parentIdx = this._indexOfId(pClock, pSite);
    if (parentIdx === -2) return false;

    const seq = this._seq;
    const seqLen = seq.length;
    let pos = parentIdx + 1;
    while (
      pos < seqLen &&
      compareIds(seq[pos].clock, seq[pos].site, clock, site) > 0
    ) {
      pos += 1;
    }

    const deleted = this._pendingDeletes.has(key);
    if (deleted) this._pendingDeletes.delete(key);

    const node = { clock, site, pClock, pSite, char, deleted, key };
    if (pos === seqLen) {
      seq.push(node);
      if (!this._posDirty) this._posByKey.set(key, pos);
    } else {
      seq.splice(pos, 0, node);
      this._posDirty = true;
    }
    this._lastPosKey = key;
    this._lastPosIdx = pos;
    this._byKey.set(key, node);
    if (clock > this.clock) this.clock = clock;
    return true;
  }

  _flushPending() {
    let progressed = true;
    while (progressed && this._pendingInserts.length > 0) {
      progressed = false;
      const nextPending = [];
      const nextKeys = new Set();
      for (const item of this._pendingInserts) {
        const key = item.key;
        if (this._byKey.has(key)) {
          progressed = true;
          continue;
        }
        const pKey = idKey(item.pClock, item.pSite);
        if ((item.pClock === ROOT_CLOCK && item.pSite === ROOT_SITE) || this._byKey.has(pKey)) {
          this._insertNodeNow(item.clock, item.site, item.pClock, item.pSite, item.char);
          progressed = true;
        } else {
          nextPending.push(item);
          nextKeys.add(key);
        }
      }
      this._pendingInserts = nextPending;
      this._pendingInsertKeys = nextKeys;
    }
  }

  applyInsert(clock, site, pClock, pSite, char) {
    if (!isValidNodeClock(clock) || !isValidParentId(pClock, pSite) || !isSingleCodePoint(char)) {
      return false;
    }
    if (clock > this.clock) this.clock = clock;
    const key = idKey(clock, site);
    if (this._byKey.has(key)) return false;
    const pKey = idKey(pClock, pSite);
    if (!(pClock === ROOT_CLOCK && pSite === ROOT_SITE) && !this._byKey.has(pKey)) {
      if (this._pendingInserts.length < MAX_PENDING_OPS && !this._pendingInsertKeys.has(key)) {
        this._pendingInserts.push({ clock, site, pClock, pSite, char, key });
        this._pendingInsertKeys.add(key);
      }
      return false;
    }
    const ok = this._insertNodeNow(clock, site, pClock, pSite, char);
    if (ok && this._pendingInserts.length > 0) this._flushPending();
    return ok;
  }

  applyDelete(clock, site) {
    if (!isValidNodeClock(clock)) return false;
    const key = idKey(clock, site);
    const node = this._byKey.get(key);
    if (!node) {
      if (this._pendingInsertKeys.has(key)) {
        if (!this._pendingDeletes.has(key)) {
          this._pendingDeletes.add(key);
          return true;
        }
        return false;
      }
      if (!this._pendingDeletes.has(key) && this._pendingDeletes.size < MAX_PENDING_OPS) {
        this._pendingDeletes.add(key);
        return true;
      }
      return false;
    }
    if (node.deleted) return false;
    node.deleted = true;
    return true;
  }

  applyOps(ops) {
    const applied = [];
    if (!Array.isArray(ops)) return applied;
    let i = 0;
    const nOps = ops.length;
    while (i < nOps) {
      const op = ops[i];
      i += 1;
      if (!op || typeof op !== "object") continue;
      if (op.t === "i" && Array.isArray(op.id) && op.id.length === 2 && Array.isArray(op.p) && op.p.length === 2) {
        const clock = Number(op.id[0]);
        const site = String(op.id[1]);
        const pClock = Number(op.p[0]);
        const pSite = String(op.p[1]);
        const char = op.c;
        if (!isValidNodeClock(clock) || !isValidParentId(pClock, pSite) || !isSingleCodePoint(char)) {
          continue;
        }
        const key = idKey(clock, site);
        if (this._byKey.has(key) || this._pendingInsertKeys.has(key)) {
          if (clock > this.clock) this.clock = clock;
          continue;
        }
        const pKey = idKey(pClock, pSite);
        if (!(pClock === ROOT_CLOCK && pSite === ROOT_SITE) && !this._byKey.has(pKey)) {
          if (clock > this.clock) this.clock = clock;
          if (this._pendingInserts.length < MAX_PENDING_OPS) {
            this._pendingInserts.push({ clock, site, pClock, pSite, char, key });
            this._pendingInsertKeys.add(key);
            applied.push({ t: "i", id: [clock, site], p: [pClock, pSite], c: char });
          }
          continue;
        }

        // Batch-splice contiguous increasing insert chains in O(N + M)
        const parentIdx = this._indexOfId(pClock, pSite);
        const seq = this._seq;
        const seqLen = seq.length;
        let pos = parentIdx + 1;
        while (pos < seqLen && compareIds(seq[pos].clock, seq[pos].site, clock, site) > 0) {
          pos += 1;
        }

        const batchNodes = [];
        let curClock = clock;
        let curSite = site;
        let curPClock = pClock;
        let curPSite = pSite;
        let curChar = char;
        let curKey = key;

        while (true) {
          const deleted = this._pendingDeletes.has(curKey);
          if (deleted) this._pendingDeletes.delete(curKey);
          const node = {
            clock: curClock,
            site: curSite,
            pClock: curPClock,
            pSite: curPSite,
            char: curChar,
            deleted,
            key: curKey,
          };
          batchNodes.push(node);
          this._byKey.set(curKey, node);
          if (curClock > this.clock) this.clock = curClock;
          applied.push({ t: "i", id: [curClock, curSite], p: [curPClock, curPSite], c: curChar });

          if (i >= nOps) break;
          const nxt = ops[i];
          if (
            !nxt ||
            typeof nxt !== "object" ||
            nxt.t !== "i" ||
            !Array.isArray(nxt.id) ||
            nxt.id.length !== 2 ||
            !Array.isArray(nxt.p) ||
            nxt.p.length !== 2
          ) {
            break;
          }
          const nxtClock = Number(nxt.id[0]);
          const nxtSite = String(nxt.id[1]);
          const nxtPClock = Number(nxt.p[0]);
          const nxtPSite = String(nxt.p[1]);
          const nxtChar = nxt.c;
          const nxtKey = idKey(nxtClock, nxtSite);
          if (
            !isValidNodeClock(nxtClock) ||
            !isSingleCodePoint(nxtChar) ||
            nxtPClock !== curClock ||
            nxtPSite !== curSite ||
            compareIds(nxtClock, nxtSite, curClock, curSite) <= 0 ||
            this._byKey.has(nxtKey) ||
            this._pendingInsertKeys.has(nxtKey)
          ) {
            break;
          }
          curClock = nxtClock;
          curSite = nxtSite;
          curPClock = nxtPClock;
          curPSite = nxtPSite;
          curChar = nxtChar;
          curKey = nxtKey;
          i += 1;
        }

        this._spliceNodesAt(pos, batchNodes);
        if (this._pendingInserts.length > 0) this._flushPending();
      } else if (op.t === "d" && Array.isArray(op.id) && op.id.length === 2) {
        const clock = Number(op.id[0]);
        const site = String(op.id[1]);
        if (this.applyDelete(clock, site)) {
          applied.push({ t: "d", id: [clock, site] });
        }
      }
    }
    return applied;
  }

  localInsertText(visibleIndex, text) {
    if (!text) return [];
    const str = String(text);
    const [initPClock, initPSite, parentIdx] = this._visiblePredecessorWithIndex(
      Math.max(0, Math.floor(visibleIndex))
    );
    const firstClock = Math.max(this.clock, initPClock) + 1;
    const sid = this.siteId;

    const seq = this._seq;
    const seqLen = seq.length;
    let pos = parentIdx + 1;
    while (pos < seqLen && compareIds(seq[pos].clock, seq[pos].site, firstClock, sid) > 0) {
      pos += 1;
    }

    const newNodes = [];
    const ops = [];
    let pClock = initPClock;
    let pSite = initPSite;
    let curClock = firstClock - 1;

    for (const ch of str) {
      curClock += 1;
      const key = idKey(curClock, sid);
      const deleted = this._pendingDeletes.has(key);
      if (deleted) this._pendingDeletes.delete(key);
      const node = {
        clock: curClock,
        site: sid,
        pClock,
        pSite,
        char: ch,
        deleted,
        key,
      };
      newNodes.push(node);
      this._byKey.set(key, node);
      ops.push({ t: "i", id: [curClock, sid], p: [pClock, pSite], c: ch });
      pClock = curClock;
      pSite = sid;
    }

    this.clock = curClock;
    this._spliceNodesAt(pos, newNodes);
    if (this._pendingInserts.length > 0) this._flushPending();
    return ops;
  }

  localDeleteRange(visibleIndex, length) {
    const targets = this._visibleIdsSlice(visibleIndex, length);
    const ops = [];
    for (const [c, s] of targets) {
      if (this.applyDelete(c, s)) {
        ops.push({ t: "d", id: [c, s] });
      }
    }
    return ops;
  }

  diffAndApply(newText) {
    const oldText = this.text();
    const targetText = String(newText ?? "");
    if (oldText === targetText) return [];
    const oldChars = Array.from(oldText);
    const newChars = Array.from(targetText);
    const oldLen = oldChars.length;
    const newLen = newChars.length;
    const limit = Math.min(oldLen, newLen);

    let prefix = 0;
    while (prefix < limit && oldChars[prefix] === newChars[prefix]) {
      prefix += 1;
    }

    let suffix = 0;
    while (
      suffix < oldLen - prefix &&
      suffix < newLen - prefix &&
      oldChars[oldLen - 1 - suffix] === newChars[newLen - 1 - suffix]
    ) {
      suffix += 1;
    }

    const delLen = oldLen - prefix - suffix;
    const insText = newChars.slice(prefix, newLen - suffix).join("");

    const ops = [];
    if (delLen > 0) {
      ops.push(...this.localDeleteRange(prefix, delLen));
    }
    if (insText) {
      ops.push(...this.localInsertText(prefix, insText));
    }
    return ops;
  }
}
