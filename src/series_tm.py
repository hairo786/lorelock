"""Series / Universe Shared Story Bible & Translation Memory (TM) across multi-book sequels."""

from __future__ import annotations

import json
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from server.store import (
    atomic_write_json,
    resolve_contained_path,
    validate_slug,
)

SERIES_DIRNAME = "_series"
SERIES_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_SERIES_LOCK = threading.RLock()


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def validate_series_id(series_id: str) -> str:
    cleaned = str(series_id or "").strip().lower()
    if not cleaned or not SERIES_ID_RE.fullmatch(cleaned):
        raise ValueError(
            f"Invalid series_id {series_id!r}. Use lowercase letters, digits, '-' or '_'."
        )
    return cleaned


def _series_dir(work_dir: Path) -> Path:
    return resolve_contained_path(Path(work_dir).resolve(), SERIES_DIRNAME)


def _series_path(work_dir: Path, series_id: str) -> Path:
    valid = validate_series_id(series_id)
    return resolve_contained_path(_series_dir(work_dir), f"{valid}.json")


def _empty_series_doc(series_id: str, name: str = "", description: str = "") -> dict[str, Any]:
    now = _utc_now_iso()
    return {
        "version": 1,
        "id": series_id,
        "name": (name or "").strip() or series_id,
        "description": (description or "").strip(),
        "books": [],
        "shared_glossary": {
            "characters": [],
            "hierarchies": [],
            "lore_entries": [],
            "relationships": [],
        },
        "translation_memory": [],
        "created_at": now,
        "updated_at": now,
    }


def list_series(work_dir: Path | str) -> list[dict[str, Any]]:
    """List all Series / Universe TM definitions under `work/_series/`."""
    sdir = _series_dir(Path(work_dir))
    if not sdir.is_dir():
        return []
    out: list[dict[str, Any]] = []
    with _SERIES_LOCK:
        for path in sorted(sdir.glob("*.json")):
            try:
                doc = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if not isinstance(doc, dict) or not doc.get("id"):
                continue
            sg = doc.get("shared_glossary") if isinstance(doc.get("shared_glossary"), dict) else {}
            out.append(
                {
                    "id": str(doc["id"]),
                    "name": str(doc.get("name") or doc["id"]),
                    "description": str(doc.get("description") or ""),
                    "books": [str(b) for b in (doc.get("books") or []) if str(b).strip()],
                    "character_count": len(sg.get("characters") or []),
                    "lore_count": len(sg.get("lore_entries") or []),
                    "tm_count": len(doc.get("translation_memory") or []),
                    "updated_at": str(doc.get("updated_at") or ""),
                }
            )
    return out


def get_series(work_dir: Path | str, series_id: str) -> dict[str, Any]:
    """Load one Series TM document by ID."""
    path = _series_path(Path(work_dir), series_id)
    with _SERIES_LOCK:
        if not path.is_file():
            raise FileNotFoundError(f"Series {series_id!r} not found.")
        doc = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(doc, dict):
            raise ValueError(f"Series file corrupted: {series_id!r}")
        return doc


def upsert_series(
    work_dir: Path | str,
    *,
    series_id: str | None = None,
    name: str = "",
    description: str = "",
    books: list[str] | None = None,
    translation_memory: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Create or update a Series / Universe Translation Memory."""
    wd = Path(work_dir).resolve()
    seed = (series_id or "").strip().lower()
    if not seed:
        derived = re.sub(r"[^a-z0-9]+", "_", (name or "series").strip().lower()).strip("_")[:48]
        seed = derived if derived and derived[0].isalnum() else "series_1"
    valid_id = validate_series_id(seed)
    path = _series_path(wd, valid_id)

    with _SERIES_LOCK:
        if path.is_file():
            try:
                doc = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                doc = _empty_series_doc(valid_id, name, description)
        else:
            doc = _empty_series_doc(valid_id, name, description)

        if name and str(name).strip():
            doc["name"] = str(name).strip()
        if description is not None:
            doc["description"] = str(description).strip()
        if books is not None:
            cleaned_books: list[str] = []
            for raw_slug in books:
                s = validate_slug(str(raw_slug).strip())
                if s not in cleaned_books:
                    cleaned_books.append(s)
            doc["books"] = cleaned_books
        if translation_memory is not None:
            cleaned_tm: list[dict[str, str]] = []
            seen_src: set[str] = set()
            for item in translation_memory:
                if not isinstance(item, dict):
                    continue
                src = str(item.get("source") or "").strip()
                tgt = str(item.get("target") or "").strip()
                if not src or not tgt or src in seen_src:
                    continue
                seen_src.add(src)
                note_val = str(
                    item.get("note")
                    if item.get("note") is not None
                    else (item.get("notes") or "")
                ).strip()
                cleaned_tm.append(
                    {
                        "source": src,
                        "target": tgt,
                        "note": note_val,
                    }
                )
            doc["translation_memory"] = cleaned_tm

        doc["updated_at"] = _utc_now_iso()
        atomic_write_json(path, doc, backup=False)
        return doc


def delete_series(work_dir: Path | str, series_id: str) -> dict[str, str]:
    """Delete a Series TM definition."""
    path = _series_path(Path(work_dir), series_id)
    with _SERIES_LOCK:
        if not path.is_file():
            raise FileNotFoundError(f"Series {series_id!r} not found.")
        path.unlink()
    return {"deleted": validate_series_id(series_id)}


def _tier_order(tier: dict[str, Any]) -> int:
    try:
        return int(tier.get("order", 0))
    except (TypeError, ValueError):
        return 0


def _merge_hierarchies(
    existing_hierarchies: list[Any],
    incoming_hierarchies: list[Any],
    *,
    overwrite: bool = False,
) -> list[dict[str, Any]]:
    """Merge hierarchy ladders by name, merging missing tiers by `zh` and re-sorting by `order`."""
    hier_by_name: dict[str, dict[str, Any]] = {}
    for raw_h in existing_hierarchies or []:
        if not isinstance(raw_h, dict):
            continue
        hname = str(raw_h.get("name") or "").strip()
        if not hname:
            continue
        key = hname.lower()
        tiers = [dict(t) for t in (raw_h.get("tiers") or []) if isinstance(t, dict)]
        tiers.sort(key=_tier_order)
        if key not in hier_by_name:
            copy_h = dict(raw_h)
            copy_h["name"] = hname
            copy_h["tiers"] = tiers
            hier_by_name[key] = copy_h
        else:
            target = hier_by_name[key]
            existing_tiers = list(target.get("tiers") or [])
            seen_zh = {
                str(t.get("zh") or "").strip()
                for t in existing_tiers
                if str(t.get("zh") or "").strip()
            }
            for t in tiers:
                t_zh = str(t.get("zh") or "").strip()
                if t_zh and t_zh not in seen_zh:
                    existing_tiers.append(t)
                    seen_zh.add(t_zh)
            existing_tiers.sort(key=_tier_order)
            target["tiers"] = existing_tiers

    for raw_h in incoming_hierarchies or []:
        if not isinstance(raw_h, dict):
            continue
        hname = str(raw_h.get("name") or "").strip()
        if not hname:
            continue
        key = hname.lower()
        incoming_tiers = [dict(t) for t in (raw_h.get("tiers") or []) if isinstance(t, dict)]
        if key not in hier_by_name:
            deduped: list[dict[str, Any]] = []
            seen_zh: set[str] = set()
            for t in incoming_tiers:
                t_zh = str(t.get("zh") or "").strip()
                if t_zh and t_zh in seen_zh:
                    continue
                if t_zh:
                    seen_zh.add(t_zh)
                deduped.append(t)
            deduped.sort(key=_tier_order)
            copy_h = dict(raw_h)
            copy_h["name"] = hname
            copy_h["tiers"] = deduped
            hier_by_name[key] = copy_h
        else:
            target = hier_by_name[key]
            existing_tiers = [dict(t) for t in (target.get("tiers") or []) if isinstance(t, dict)]
            tier_idx_by_zh: dict[str, int] = {
                str(t.get("zh") or "").strip(): idx
                for idx, t in enumerate(existing_tiers)
                if str(t.get("zh") or "").strip()
            }
            for t in incoming_tiers:
                t_zh = str(t.get("zh") or "").strip()
                if not t_zh:
                    continue
                if t_zh not in tier_idx_by_zh:
                    tier_idx_by_zh[t_zh] = len(existing_tiers)
                    existing_tiers.append(t)
                elif overwrite:
                    existing_tiers[tier_idx_by_zh[t_zh]] = t
            existing_tiers.sort(key=_tier_order)
            target["tiers"] = existing_tiers

    return list(hier_by_name.values())


def _merge_relationships(
    existing_rels: list[Any],
    incoming_rels: list[Any],
    *,
    overwrite: bool = False,
) -> list[dict[str, Any]]:
    """Merge relationships deduplicating case-insensitively on (source, target, relation)."""
    rel_by_key: dict[tuple[str, str, str], dict[str, Any]] = {}
    for r in existing_rels or []:
        if not isinstance(r, dict):
            continue
        src = str(r.get("source") or "").strip()
        tgt = str(r.get("target") or "").strip()
        if not src or not tgt:
            continue
        rel = str(r.get("relation") or "").strip()
        key = (src.lower(), tgt.lower(), rel.lower())
        if key not in rel_by_key:
            rel_by_key[key] = dict(r)
    for r in incoming_rels or []:
        if not isinstance(r, dict):
            continue
        src = str(r.get("source") or "").strip()
        tgt = str(r.get("target") or "").strip()
        if not src or not tgt:
            continue
        rel = str(r.get("relation") or "").strip()
        key = (src.lower(), tgt.lower(), rel.lower())
        if key not in rel_by_key or overwrite:
            rel_by_key[key] = dict(r)
    return list(rel_by_key.values())


def _merge_translation_memory(
    existing_tm: list[Any],
    incoming_tm: list[Any],
    *,
    overwrite: bool = False,
) -> tuple[list[dict[str, str]], int]:
    """Merge Translation Memory phrase entries deduplicating by exact stripped `source`."""
    tm_by_source: dict[str, dict[str, str]] = {}
    for raw in existing_tm or []:
        if not isinstance(raw, dict):
            continue
        src = str(raw.get("source") or "").strip()
        tgt = str(raw.get("target") or "").strip()
        if not src or not tgt or src in tm_by_source:
            continue
        note_val = str(
            raw.get("note") if raw.get("note") is not None else (raw.get("notes") or "")
        ).strip()
        tm_by_source[src] = {"source": src, "target": tgt, "note": note_val}

    applied = 0
    for raw in incoming_tm or []:
        if not isinstance(raw, dict):
            continue
        src = str(raw.get("source") or "").strip()
        tgt = str(raw.get("target") or "").strip()
        if not src or not tgt:
            continue
        note_val = str(
            raw.get("note") if raw.get("note") is not None else (raw.get("notes") or "")
        ).strip()
        if src not in tm_by_source or overwrite:
            tm_by_source[src] = {"source": src, "target": tgt, "note": note_val}
            applied += 1
    return list(tm_by_source.values()), applied


def sync_book_to_series(
    work_dir: Path | str,
    series_id: str,
    slug: str,
) -> dict[str, Any]:
    """Merge a book's Story Bible characters, hierarchies, lore, and relationships into the Series TM."""
    wd = Path(work_dir).resolve()
    valid_slug = validate_slug(slug)
    valid_series = validate_series_id(series_id)
    bible_path = resolve_contained_path(wd, valid_slug, "story_bible.json")
    if not bible_path.is_file():
        raise FileNotFoundError(f"Story Bible not found for book {valid_slug!r}.")
    bible = json.loads(bible_path.read_text(encoding="utf-8"))

    with _SERIES_LOCK:
        doc = get_series(wd, valid_series)
        books = list(doc.get("books") or [])
        if valid_slug not in books:
            books.append(valid_slug)
        doc["books"] = books

        sg = doc.setdefault(
            "shared_glossary",
            {"characters": [], "hierarchies": [], "lore_entries": [], "relationships": []},
        )

        # Merge characters by `zh`
        char_by_zh = {
            str(c.get("zh") or ""): dict(c)
            for c in (sg.get("characters") or [])
            if isinstance(c, dict) and str(c.get("zh") or "").strip()
        }
        chars_added = 0
        for ch in bible.get("characters") or []:
            if not isinstance(ch, dict):
                continue
            zh = str(ch.get("zh") or "").strip()
            if not zh:
                continue
            if zh not in char_by_zh:
                char_by_zh[zh] = dict(ch)
                chars_added += 1
            else:
                existing = char_by_zh[zh]
                if existing.get("gender") in ("", "unknown", None) and ch.get("gender") not in ("", "unknown", None):
                    existing["gender"] = ch["gender"]
                merged_aliases = list(dict.fromkeys([*(existing.get("aliases") or []), *(ch.get("aliases") or [])]))
                existing["aliases"] = merged_aliases
                if not existing.get("pronunciation") and ch.get("pronunciation"):
                    existing["pronunciation"] = ch["pronunciation"]
        sg["characters"] = list(char_by_zh.values())

        # Merge lore entries by `zh`
        lore_by_zh = {
            str(item.get("zh") or ""): dict(item)
            for item in (sg.get("lore_entries") or [])
            if isinstance(item, dict) and str(item.get("zh") or "").strip()
        }
        lore_added = 0
        for item in bible.get("lore_entries") or []:
            if not isinstance(item, dict):
                continue
            zh = str(item.get("zh") or "").strip()
            if not zh:
                continue
            if zh not in lore_by_zh:
                lore_by_zh[zh] = dict(item)
                lore_added += 1
        sg["lore_entries"] = list(lore_by_zh.values())

        # Merge hierarchies by `name`, merging missing tiers by `zh` and re-sorting by `order`
        sg["hierarchies"] = _merge_hierarchies(
            sg.get("hierarchies") or [],
            bible.get("hierarchies") or [],
            overwrite=False,
        )

        # Merge relationships deduplicating case-insensitively on (source, target, relation)
        sg["relationships"] = _merge_relationships(
            sg.get("relationships") or [],
            bible.get("relationships") or [],
            overwrite=False,
        )

        # Merge any book-level translation_memory phrase entries into the series TM
        if isinstance(bible.get("translation_memory"), list) and bible["translation_memory"]:
            merged_tm, _ = _merge_translation_memory(
                doc.get("translation_memory") or [],
                bible.get("translation_memory") or [],
                overwrite=False,
            )
            doc["translation_memory"] = merged_tm

        doc["updated_at"] = _utc_now_iso()
        atomic_write_json(_series_path(wd, valid_series), doc, backup=False)

    return {
        "ok": True,
        "series_id": valid_series,
        "slug": valid_slug,
        "characters_added": chars_added,
        "lore_added": lore_added,
        "total_characters": len(sg["characters"]),
        "total_lore": len(sg["lore_entries"]),
    }


def apply_series_to_book(
    work_dir: Path | str,
    series_id: str,
    slug: str,
    *,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Seed/merge a Series Universe glossary & relationships into a sequel book's `story_bible.json`."""
    wd = Path(work_dir).resolve()
    valid_slug = validate_slug(slug)
    valid_series = validate_series_id(series_id)
    doc = get_series(wd, valid_series)
    sg = doc.get("shared_glossary") if isinstance(doc.get("shared_glossary"), dict) else {}

    book_dir = resolve_contained_path(wd, valid_slug)
    book_dir.mkdir(parents=True, exist_ok=True)
    bible_path = resolve_contained_path(book_dir, "story_bible.json")
    if bible_path.is_file():
        bible = json.loads(bible_path.read_text(encoding="utf-8"))
    else:
        bible = {
            "schema_version": 2,
            "world_profile": {
                "genre": str(doc.get("genre") or "Unknown"),
                "tone": "Consistent with series",
                "naming_rules": "Preserve locked series terminology",
                "discovered_topics": ["factions", "locations", "abilities", "items", "ranks"],
            },
            "characters": [],
            "hierarchies": [],
            "lore_entries": [],
            "relationships": [],
            "chapter_recaps": [],
        }

    char_by_zh = {
        str(c.get("zh") or ""): dict(c)
        for c in (bible.get("characters") or [])
        if isinstance(c, dict) and str(c.get("zh") or "").strip()
    }
    chars_applied = 0
    for c in sg.get("characters") or []:
        if not isinstance(c, dict) or not str(c.get("zh") or "").strip():
            continue
        zh = str(c["zh"]).strip()
        if zh not in char_by_zh or overwrite:
            char_by_zh[zh] = dict(c)
            chars_applied += 1
    bible["characters"] = list(char_by_zh.values())

    lore_by_zh = {
        str(item.get("zh") or ""): dict(item)
        for item in (bible.get("lore_entries") or [])
        if isinstance(item, dict) and str(item.get("zh") or "").strip()
    }
    lore_applied = 0
    for item in sg.get("lore_entries") or []:
        if not isinstance(item, dict) or not str(item.get("zh") or "").strip():
            continue
        zh = str(item["zh"]).strip()
        if zh not in lore_by_zh or overwrite:
            lore_by_zh[zh] = dict(item)
            lore_applied += 1
    bible["lore_entries"] = list(lore_by_zh.values())

    bible["hierarchies"] = _merge_hierarchies(
        bible.get("hierarchies") or [],
        sg.get("hierarchies") or [],
        overwrite=overwrite,
    )

    bible["relationships"] = _merge_relationships(
        bible.get("relationships") or [],
        sg.get("relationships") or [],
        overwrite=overwrite,
    )

    merged_tm, tm_applied = _merge_translation_memory(
        bible.get("translation_memory") or [],
        doc.get("translation_memory") or [],
        overwrite=overwrite,
    )
    if merged_tm or "translation_memory" in bible:
        bible["translation_memory"] = merged_tm

    atomic_write_json(bible_path, bible, backup=bible_path.is_file())
    return {
        "ok": True,
        "series_id": valid_series,
        "slug": valid_slug,
        "characters_applied": chars_applied,
        "lore_applied": lore_applied,
        "tm_applied": tm_applied,
    }
