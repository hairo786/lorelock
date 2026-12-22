/**
 * Replicated Growable Array (RGA) sequence CRDT — wire-compatible with `src/server/crdt.py`.
 */

const ROOT_CLOCK = 0;
const ROOT_SITE = "";

function compareIds(aClock, aSite, bClock, bSite) {
  if (aClock !== bClock) return aClock > bClock ? 1 : -1;
  if (aSite === bSite) return 0;
  return aSite > bSite ? 1 : -1;
}

function idKey(clock, site) {
  return `${Number(clock)}:${String(site)}`;
}

export class RGADocument {
  constructor(siteId = "local") {
    this.siteId = String(siteId || "local");
    this.clock = 0;
    this._seq = [];
    this._byKey = new Map();
    this._pendingInserts = [];
    this._pendingDeletes = new Set();
  }

  static fromText(text, siteId = "base") {
    const doc = new RGADocument(siteId);
    if (text) doc.localInsertText(0, text);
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
      const char = String(raw[4]);
      const deleted = Boolean(raw[5]);
      const key = idKey(clock, site);
      const node = { clock, site, pClock, pSite, char, deleted, key };
      doc._seq.push(node);
      doc._byKey.set(key, node);
      if (clock > doc.clock) doc.clock = clock;
    }
    return doc;
  }

  text() {
    let out = "";
    for (const node of this._seq) {
      if (!node.deleted) out += node.char;
    }
    return out;
  }

  visibleLength() {
    let count = 0;
    for (const node of this._seq) {
      if (!node.deleted) count += 1;
    }
    return count;
  }

  _visiblePredecessorId(visibleIndex) {
    if (visibleIndex <= 0) return [ROOT_CLOCK, ROOT_SITE];
    let seen = 0;
    let lastClock = ROOT_CLOCK;
    let lastSite = ROOT_SITE;
    for (const node of this._seq) {
      if (!node.deleted) {
        seen += 1;
        lastClock = node.clock;
        lastSite = node.site;
        if (seen >= visibleIndex) {
          return [lastClock, lastSite];
        }
      }
    }
    return [lastClock, lastSite];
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
    for (let i = 0; i < this._seq.length; i += 1) {
      if (this._seq[i].key === key) return i;
    }
    return -2;
  }

  _insertNodeNow(clock, site, pClock, pSite, char) {
    const key = idKey(clock, site);
    if (this._byKey.has(key)) return false;

    const parentIdx = this._indexOfId(pClock, pSite);
    if (parentIdx === -2) return false;

    let pos = parentIdx + 1;
    while (
      pos < this._seq.length &&
      compareIds(this._seq[pos].clock, this._seq[pos].site, clock, site) > 0
    ) {
      pos += 1;
    }

    const deleted = this._pendingDeletes.has(key);
    if (deleted) this._pendingDeletes.delete(key);

    const node = { clock, site, pClock, pSite, char, deleted, key };
    this._seq.splice(pos, 0, node);
    this._byKey.set(key, node);
    if (clock > this.clock) this.clock = clock;
    return true;
  }

  _flushPending() {
    let progressed = true;
    while (progressed && this._pendingInserts.length > 0) {
      progressed = false;
      const nextPending = [];
      for (const item of this._pendingInserts) {
        const key = idKey(item.clock, item.site);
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
        }
      }
      this._pendingInserts = nextPending;
    }
  }

  applyInsert(clock, site, pClock, pSite, char) {
    if (clock > this.clock) this.clock = clock;
    const key = idKey(clock, site);
    if (this._byKey.has(key)) return false;
    const pKey = idKey(pClock, pSite);
    if (!(pClock === ROOT_CLOCK && pSite === ROOT_SITE) && !this._byKey.has(pKey)) {
      if (!this._pendingInserts.some((x) => x.key === key)) {
        this._pendingInserts.push({ clock, site, pClock, pSite, char, key });
      }
      return false;
    }
    const ok = this._insertNodeNow(clock, site, pClock, pSite, char);
    if (ok) this._flushPending();
    return ok;
  }

  applyDelete(clock, site) {
    const key = idKey(clock, site);
    const node = this._byKey.get(key);
    if (!node) {
      if (!this._pendingDeletes.has(key)) {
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
    for (const op of ops) {
      if (!op || typeof op !== "object") continue;
      if (op.t === "i" && Array.isArray(op.id) && Array.isArray(op.p)) {
        const clock = Number(op.id[0]);
        const site = String(op.id[1]);
        const pClock = Number(op.p[0]);
        const pSite = String(op.p[1]);
        const char = String(op.c ?? "");
        const key = idKey(clock, site);
        const existed = this._byKey.has(key) || this._pendingInserts.some((x) => x.key === key);
        this.applyInsert(clock, site, pClock, pSite, char);
        if (!existed) {
          applied.push({ t: "i", id: [clock, site], p: [pClock, pSite], c: char });
        }
      } else if (op.t === "d" && Array.isArray(op.id)) {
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
    let [pClock, pSite] = this._visiblePredecessorId(Math.max(0, Math.floor(visibleIndex)));
    const ops = [];
    for (const ch of text) {
      this.clock = Math.max(this.clock, pClock) + 1;
      const c = this.clock;
      const s = this.siteId;
      this._insertNodeNow(c, s, pClock, pSite, ch);
      ops.push({ t: "i", id: [c, s], p: [pClock, pSite], c: ch });
      pClock = c;
      pSite = s;
    }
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
