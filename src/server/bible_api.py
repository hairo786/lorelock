"""Domain API for reading, editing, validating, and health-checking Story Bibles."""

from __future__ import annotations

import importlib
import json
import os
import re
import shutil
import sys
import threading
import uuid
import warnings
from collections import defaultdict
from pathlib import Path
from typing import Any, Literal

try:
    from typing_extensions import TypedDict
except ImportError:  # pragma: no cover
    from typing import TypedDict

from pydantic import BaseModel, Field, ValidationError

_SRC_DIR = Path(__file__).resolve().parent.parent
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

import app_paths
import glossary_packs
import qa_utils

_BIBLE_WRITE_LOCK = threading.RLock()

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


class _WorldProfileModel(BaseModel):
    genre: str = ""
    tone: str = ""
    naming_rules: str = ""
    discovered_topics: list[str] = Field(default_factory=list)


class _EvolutionNoteModel(TypedDict):
    chapter: int
    note: str


class _CharacterEntryModel(BaseModel):
    zh: str
    en: str
    aliases: list[str] = Field(default_factory=list)
    gender: Literal["male", "female", "neutral", "unknown"] = "unknown"
    role: str = ""
    address_notes: str = ""
    speech_style: str = ""
    strict: bool = True
    first_appearance_chapter: int = 1
    pronunciation: str = ""
    evolution_notes: list[_EvolutionNoteModel] = Field(default_factory=list)


with warnings.catch_warnings():
    warnings.filterwarnings(
        "ignore",
        message=r'Field name "register" in "_RelationshipEntryModel" shadows an attribute in parent "BaseModel"',
        category=UserWarning,
    )

    class _RelationshipEntryModel(BaseModel):
        source: str
        target: str
        relation: str
        address_form: str = ""
        register: str = ""
        chapter: int = 1


class _HierarchyTierModel(BaseModel):
    order: int
    zh: str
    en: str
    strict: bool = True


class _HierarchyLadderModel(BaseModel):
    name: str
    tiers: list[_HierarchyTierModel] = Field(default_factory=list)


class _LoreEntryModel(BaseModel):
    topic: str
    zh: str
    en: str
    usage_note: str = ""
    strict: bool = True
    first_appearance_chapter: int = 1
    pronunciation: str = ""


class _ChapterRecapModel(BaseModel):
    index: int
    recap: str


class _StoryBibleModel(BaseModel):
    world_profile: _WorldProfileModel
    characters: list[_CharacterEntryModel] = Field(default_factory=list)
    hierarchies: list[_HierarchyLadderModel] = Field(default_factory=list)
    lore_entries: list[_LoreEntryModel] = Field(default_factory=list)
    chapter_recaps: list[_ChapterRecapModel] = Field(default_factory=list)
    relationships: list[_RelationshipEntryModel] = Field(default_factory=list)


def _validate_book_dir(work_dir: Path, slug: str) -> Path:
    """Validate slug format and ensure resolved path stays strictly inside work_dir."""
    if not isinstance(slug, str) or not SLUG_RE.fullmatch(slug):
        raise ValueError(f"Invalid book slug: {slug!r}")
    base_resolved = work_dir.resolve()
    book_dir = (work_dir / slug).resolve()
    if not book_dir.is_relative_to(base_resolved) or book_dir == base_resolved:
        raise ValueError(f"Path traversal detected for slug: {slug!r}")
    return book_dir


def _atomic_write_json_with_bak(path: Path, data: Any) -> None:
    """Create a .bak backup of existing JSON and write updated UTF-8 JSON atomically."""
    with _BIBLE_WRITE_LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.is_file():
            bak_path = path.with_name(path.name + ".bak")
            shutil.copy2(path, bak_path)
        tmp_path = path.with_name(f".{path.name}.tmp.{uuid.uuid4().hex[:8]}")
        try:
            with tmp_path.open("w", encoding="utf-8", newline="\n") as fh:
                fh.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
            app_paths.replace_file_with_retry(tmp_path, path)
        finally:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass


def _load_bible_raw(work_dir: Path, slug: str) -> tuple[Path, dict[str, Any]]:
    """Load story_bible.json for a slug, raising FileNotFoundError if absent."""
    book_dir = _validate_book_dir(work_dir, slug)
    bible_path = book_dir / "story_bible.json"
    if not bible_path.is_file():
        raise FileNotFoundError(f"Story Bible not found: {bible_path}")
    data = json.loads(bible_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Story Bible JSON must be an object: {bible_path}")
    return bible_path, data


def _validate_bible_dict(bible_data: dict[str, Any]) -> dict[str, Any]:
    """Validate and normalize Story Bible payload structure while preserving metadata keys."""
    if not isinstance(bible_data, dict):
        raise ValueError("Story Bible payload must be a JSON object.")
    try:
        parsed = _StoryBibleModel.model_validate(bible_data)
    except ValidationError as exc:
        raise ValueError(f"Invalid Story Bible structure: {exc}") from exc
    dumped = parsed.model_dump()
    for meta_key in ("schema_version", "source_lang", "target_lang"):
        if meta_key in bible_data and bible_data[meta_key] is not None:
            dumped[meta_key] = bible_data[meta_key]
    return dumped


def _detect_english_collisions(bible: dict[str, Any]) -> list[dict[str, Any]]:
    """Detect distinct Chinese terms sharing the same case-insensitive English rendering across hierarchies and lore."""
    buckets: dict[str, list[dict[str, str]]] = defaultdict(list)

    for ladder in bible.get("hierarchies") or []:
        if not isinstance(ladder, dict):
            continue
        ladder_name = str(ladder.get("name", "")).strip()
        for tier in ladder.get("tiers") or []:
            if not isinstance(tier, dict):
                continue
            zh = str(tier.get("zh", "")).strip()
            en = str(tier.get("en", "")).strip()
            norm_en = qa_utils.normalize_brackets(en).strip().lower()
            if zh and norm_en:
                buckets[norm_en].append(
                    {"section": f"hierarchy:{ladder_name}", "zh": zh, "en": en}
                )

    for entry in bible.get("lore_entries") or []:
        if not isinstance(entry, dict):
            continue
        zh = str(entry.get("zh", "")).strip()
        en = str(entry.get("en", "")).strip()
        norm_en = qa_utils.normalize_brackets(en).strip().lower()
        if zh and norm_en:
            buckets[norm_en].append({"section": "lore", "zh": zh, "en": en})

    collisions: list[dict[str, Any]] = []
    for norm_en, items in sorted(buckets.items()):
        distinct_zh = {item["zh"] for item in items}
        if len(distinct_zh) > 1:
            collisions.append({"en_normalized": norm_en, "terms": items})
    return collisions


def check_bible_health(work_dir: Path, slug: str) -> dict[str, Any]:
    """Run Pass 1 QA metrics (if chapters.json exists) plus cross-section English collision checks."""
    book_dir = _validate_book_dir(work_dir, slug)
    bible_path = book_dir / "story_bible.json"
    if not bible_path.is_file():
        raise FileNotFoundError(f"Story Bible not found: {bible_path}")

    bible = json.loads(bible_path.read_text(encoding="utf-8"))
    chapters_path = book_dir / "chapters.json"

    if chapters_path.is_file():
        factory_mod = importlib.import_module("06_factory")
        health = factory_mod.evaluate_pass1_qa(bible_path, chapters_path)
    else:
        characters = bible.get("characters", [])
        hierarchies = bible.get("hierarchies", [])
        lore_entries = bible.get("lore_entries", [])
        recaps = bible.get("chapter_recaps", [])
        covered = sum(1 for r in recaps if isinstance(r, dict) and str(r.get("recap", "")).strip())
        one_char_lore = sum(
            1 for e in lore_entries if len(str(e.get("zh", "")).strip()) <= 1
        )
        one_char_alias = sum(
            1
            for c in characters
            for a in c.get("aliases", [])
            if len(str(a).strip()) <= 1
        )
        one_char_total = one_char_lore + one_char_alias
        wordy_lore = sum(
            1 for e in lore_entries if len(str(e.get("en", "")).strip().split()) >= 4
        )
        hard_failures: list[str] = []
        if len(characters) == 0:
            hard_failures.append("Extracted characters count is 0")
        if one_char_total > 0:
            hard_failures.append(
                f"Found {one_char_total} 1-char lore/alias entries "
                f"(lore={one_char_lore}, aliases={one_char_alias})"
            )
        warnings: list[str] = []
        if wordy_lore > 0:
            warnings.append(f"{wordy_lore} wordy lore entry/entries (>=4 words in English)")
        if len(hierarchies) == 0:
            warnings.append("No hierarchy ladders extracted (0)")
        if len(lore_entries) == 0:
            warnings.append("No lore entries extracted (0)")

        passed = len(hard_failures) == 0
        health = {
            "passed": passed,
            "status": "PASS1_QA_PASSED" if passed else "PASS1_QA_FAILED",
            "chapters_total": len(recaps),
            "covered_recaps": covered,
            "recap_coverage_pct": 100.0 if recaps and covered == len(recaps) else 0.0,
            "character_count": len(characters),
            "hierarchy_count": len(hierarchies),
            "tier_count": sum(len(h.get("tiers", [])) for h in hierarchies),
            "lore_count": len(lore_entries),
            "one_char_lore_count": one_char_lore,
            "one_char_alias_count": one_char_alias,
            "one_char_total": one_char_total,
            "wordy_lore_count": wordy_lore,
            "hard_failures": hard_failures,
            "warnings": warnings,
        }

    collisions = _detect_english_collisions(bible)
    health["collisions"] = collisions
    health["collision_count"] = len(collisions)
    if collisions:
        health.setdefault("warnings", []).append(
            f"{len(collisions)} cross-section English term collision(s) across hierarchies/lore"
        )
    return health


def get_bible(work_dir: Path, slug: str) -> dict[str, Any]:
    """Return {slug, exists, bible, health} for a book's Story Bible."""
    book_dir = _validate_book_dir(work_dir, slug)
    bible_path = book_dir / "story_bible.json"
    if not bible_path.is_file():
        return {"slug": slug, "exists": False, "bible": None, "health": None}
    bible = json.loads(bible_path.read_text(encoding="utf-8"))
    health = check_bible_health(work_dir, slug)
    return {"slug": slug, "exists": True, "bible": bible, "health": health}


def save_bible(work_dir: Path, slug: str, bible_data: dict[str, Any]) -> dict[str, Any]:
    """Validate, backup (.bak), atomically write story_bible.json, and return health."""
    book_dir = _validate_book_dir(work_dir, slug)
    bible_path = book_dir / "story_bible.json"
    validated = _validate_bible_dict(bible_data)
    with _BIBLE_WRITE_LOCK:
        _atomic_write_json_with_bak(bible_path, validated)
    health = check_bible_health(work_dir, slug)
    return {"saved": True, "health": health}


def update_world_profile(
    work_dir: Path, slug: str, profile: dict[str, Any]
) -> dict[str, Any]:
    """Update world_profile section of an existing Story Bible."""
    if not isinstance(profile, dict):
        raise ValueError("world_profile must be an object.")
    with _BIBLE_WRITE_LOCK:
        bible_path, bible = _load_bible_raw(work_dir, slug)
        current = dict(bible.get("world_profile") or {})
        merged = {**current, **profile}
        validated_profile = _WorldProfileModel.model_validate(merged).model_dump()
        bible["world_profile"] = validated_profile
        _atomic_write_json_with_bak(bible_path, bible)
    health = check_bible_health(work_dir, slug)
    return {"saved": True, "world_profile": validated_profile, "health": health}


def upsert_character(
    work_dir: Path,
    slug: str,
    char_data: dict[str, Any],
    original_zh: str | None = None,
) -> dict[str, Any]:
    """Insert or update a character entry by original_zh or char_data['zh']."""
    if not isinstance(char_data, dict):
        raise ValueError("char_data must be an object.")
    zh = str(char_data.get("zh", "")).strip()
    en = str(char_data.get("en", "")).strip()
    if not zh or not en:
        raise ValueError("Character requires non-empty 'zh' and 'en'.")

    with _BIBLE_WRITE_LOCK:
        bible_path, bible = _load_bible_raw(work_dir, slug)
        chars: list[dict[str, Any]] = list(bible.get("characters") or [])
        lookup_zh = (original_zh or zh).strip()

        if original_zh is not None and zh != lookup_zh:
            if any(str(c.get("zh", "")).strip() == zh for c in chars):
                raise ValueError(f"Target character zh already exists: {zh!r}")

        existing_char = next(
            (c for c in chars if str(c.get("zh", "")).strip() == lookup_zh),
            None,
        )
        payload = dict(char_data)
        if existing_char is not None:
            for opt_key in ("first_appearance_chapter", "pronunciation", "evolution_notes"):
                if opt_key not in payload and opt_key in existing_char:
                    payload[opt_key] = existing_char[opt_key]
        payload["zh"] = zh
        payload["en"] = en
        if "aliases" in payload and isinstance(payload["aliases"], list):
            payload["aliases"] = [str(a).strip() for a in payload["aliases"] if str(a).strip()]
        try:
            validated_char = _CharacterEntryModel.model_validate(payload).model_dump()
        except ValidationError as exc:
            raise ValueError(f"Invalid character entry: {exc}") from exc

        replaced = False
        for idx, existing in enumerate(chars):
            if str(existing.get("zh", "")).strip() == lookup_zh:
                chars[idx] = validated_char
                replaced = True
                break
        if not replaced:
            chars.append(validated_char)

        bible["characters"] = chars
        _atomic_write_json_with_bak(bible_path, bible)
    health = check_bible_health(work_dir, slug)
    return {"saved": True, "character": validated_char, "health": health}


def delete_character(work_dir: Path, slug: str, zh: str) -> dict[str, Any]:
    """Delete a character entry matching zh."""
    target_zh = (zh or "").strip()
    with _BIBLE_WRITE_LOCK:
        bible_path, bible = _load_bible_raw(work_dir, slug)
        chars: list[dict[str, Any]] = list(bible.get("characters") or [])
        kept = [c for c in chars if str(c.get("zh", "")).strip() != target_zh]
        if len(kept) == len(chars):
            raise ValueError(f"Character not found: {target_zh!r}")
        bible["characters"] = kept
        _atomic_write_json_with_bak(bible_path, bible)
    health = check_bible_health(work_dir, slug)
    return {"saved": True, "deleted": target_zh, "health": health}


def upsert_hierarchy(
    work_dir: Path,
    slug: str,
    hierarchy_data: dict[str, Any],
    original_name: str | None = None,
) -> dict[str, Any]:
    """Insert or update a hierarchy ladder by original_name or hierarchy_data['name']."""
    if not isinstance(hierarchy_data, dict):
        raise ValueError("hierarchy_data must be an object.")
    name = str(hierarchy_data.get("name", "")).strip()
    if not name:
        raise ValueError("Hierarchy requires non-empty 'name'.")

    payload = dict(hierarchy_data)
    payload["name"] = name
    try:
        validated_ladder = _HierarchyLadderModel.model_validate(payload).model_dump()
    except ValidationError as exc:
        raise ValueError(f"Invalid hierarchy ladder: {exc}") from exc

    with _BIBLE_WRITE_LOCK:
        bible_path, bible = _load_bible_raw(work_dir, slug)
        ladders: list[dict[str, Any]] = list(bible.get("hierarchies") or [])
        lookup_name = (original_name or name).strip()

        if original_name is not None and name != lookup_name:
            if any(str(h.get("name", "")).strip() == name for h in ladders):
                raise ValueError(f"Target hierarchy name already exists: {name!r}")

        replaced = False
        for idx, existing in enumerate(ladders):
            if str(existing.get("name", "")).strip() == lookup_name:
                ladders[idx] = validated_ladder
                replaced = True
                break
        if not replaced:
            ladders.append(validated_ladder)

        bible["hierarchies"] = ladders
        _atomic_write_json_with_bak(bible_path, bible)
    health = check_bible_health(work_dir, slug)
    return {"saved": True, "hierarchy": validated_ladder, "health": health}


def delete_hierarchy(work_dir: Path, slug: str, name: str) -> dict[str, Any]:
    """Delete a hierarchy ladder matching name."""
    target_name = (name or "").strip()
    with _BIBLE_WRITE_LOCK:
        bible_path, bible = _load_bible_raw(work_dir, slug)
        ladders: list[dict[str, Any]] = list(bible.get("hierarchies") or [])
        kept = [h for h in ladders if str(h.get("name", "")).strip() != target_name]
        if len(kept) == len(ladders):
            raise ValueError(f"Hierarchy not found: {target_name!r}")
        bible["hierarchies"] = kept
        _atomic_write_json_with_bak(bible_path, bible)
    health = check_bible_health(work_dir, slug)
    return {"saved": True, "deleted": target_name, "health": health}


def upsert_lore(
    work_dir: Path,
    slug: str,
    lore_data: dict[str, Any],
    original_zh: str | None = None,
) -> dict[str, Any]:
    """Insert or update a lore entry by original_zh or lore_data['zh']."""
    if not isinstance(lore_data, dict):
        raise ValueError("lore_data must be an object.")
    zh = str(lore_data.get("zh", "")).strip()
    en = str(lore_data.get("en", "")).strip()
    topic = str(lore_data.get("topic", "")).strip()
    if not zh or not en or not topic:
        raise ValueError("Lore entry requires non-empty 'topic', 'zh', and 'en'.")

    with _BIBLE_WRITE_LOCK:
        bible_path, bible = _load_bible_raw(work_dir, slug)
        entries: list[dict[str, Any]] = list(bible.get("lore_entries") or [])
        lookup_zh = (original_zh or zh).strip()

        if original_zh is not None and zh != lookup_zh:
            if any(str(e.get("zh", "")).strip() == zh for e in entries):
                raise ValueError(f"Target lore zh already exists: {zh!r}")

        existing_lore = next(
            (e for e in entries if str(e.get("zh", "")).strip() == lookup_zh),
            None,
        )
        payload = dict(lore_data)
        if existing_lore is not None:
            for opt_key in ("first_appearance_chapter", "pronunciation"):
                if opt_key not in payload and opt_key in existing_lore:
                    payload[opt_key] = existing_lore[opt_key]
        payload["zh"] = zh
        payload["en"] = en
        payload["topic"] = topic
        try:
            validated_lore = _LoreEntryModel.model_validate(payload).model_dump()
        except ValidationError as exc:
            raise ValueError(f"Invalid lore entry: {exc}") from exc

        replaced = False
        for idx, existing in enumerate(entries):
            if str(existing.get("zh", "")).strip() == lookup_zh:
                entries[idx] = validated_lore
                replaced = True
                break
        if not replaced:
            entries.append(validated_lore)

        bible["lore_entries"] = entries
        _atomic_write_json_with_bak(bible_path, bible)
    health = check_bible_health(work_dir, slug)
    return {"saved": True, "lore_entry": validated_lore, "health": health}


def delete_lore(work_dir: Path, slug: str, zh: str) -> dict[str, Any]:
    """Delete a lore entry matching zh."""
    target_zh = (zh or "").strip()
    with _BIBLE_WRITE_LOCK:
        bible_path, bible = _load_bible_raw(work_dir, slug)
        entries: list[dict[str, Any]] = list(bible.get("lore_entries") or [])
        kept = [e for e in entries if str(e.get("zh", "")).strip() != target_zh]
        if len(kept) == len(entries):
            raise ValueError(f"Lore entry not found: {target_zh!r}")
        bible["lore_entries"] = kept
        _atomic_write_json_with_bak(bible_path, bible)
    health = check_bible_health(work_dir, slug)
    return {"saved": True, "deleted": target_zh, "health": health}


def update_recap(
    work_dir: Path, slug: str, index: int, recap_text: str
) -> dict[str, Any]:
    """Update or insert a chapter recap by integer chapter index."""
    idx_int = int(index)
    cleaned_recap = (recap_text or "").strip()
    validated = _ChapterRecapModel(index=idx_int, recap=cleaned_recap).model_dump()

    with _BIBLE_WRITE_LOCK:
        bible_path, bible = _load_bible_raw(work_dir, slug)
        recaps: list[dict[str, Any]] = list(bible.get("chapter_recaps") or [])
        replaced = False
        for pos, existing in enumerate(recaps):
            if int(existing.get("index", -1)) == idx_int:
                recaps[pos] = validated
                replaced = True
                break
        if not replaced:
            recaps.append(validated)
            recaps.sort(key=lambda r: int(r.get("index", 0)))

        bible["chapter_recaps"] = recaps
        _atomic_write_json_with_bak(bible_path, bible)
    health = check_bible_health(work_dir, slug)
    return {"saved": True, "recap": validated, "health": health}


def apply_glossary_pack(
    work_dir: Path,
    slug: str,
    pack_id: str,
    *,
    overwrite: bool = False,
    filter_to_chapters: bool = False,
) -> dict[str, Any]:
    """Merge a legal built-in starter glossary pack into a book's Story Bible."""
    book_dir = _validate_book_dir(work_dir, slug)
    bible_path = book_dir / "story_bible.json"
    existing: dict[str, Any] | None = None
    if bible_path.is_file():
        _, existing = _load_bible_raw(work_dir, slug)

    pack = glossary_packs.get_glossary_pack(pack_id)
    if filter_to_chapters:
        chapters_path = book_dir / "chapters.json"
        if chapters_path.is_file():
            chapters = json.loads(chapters_path.read_text(encoding="utf-8"))
            if isinstance(chapters, list):
                pack = glossary_packs.filter_glossary_to_chapters(pack, chapters)

    merged, stats = glossary_packs.merge_glossary_into_bible(
        existing, pack, overwrite=bool(overwrite)
    )
    validated = _validate_bible_dict(merged)
    _atomic_write_json_with_bak(bible_path, validated)
    health = check_bible_health(work_dir, slug)
    return {
        "saved": True,
        "pack_id": pack_id,
        "stats": stats,
        "bible": validated,
        "health": health,
    }


def export_book_safe_glossary(
    work_dir: Path,
    slug: str,
    *,
    fmt: str = "json",
) -> tuple[bytes, str, str]:
    """Export a stripped safe glossary (no recaps, bios, or prose) as JSON or CSV bytes."""
    _, bible = _load_bible_raw(work_dir, slug)
    safe = glossary_packs.export_safe_glossary(bible, book_title=slug)
    normalized_fmt = str(fmt or "json").strip().lower()
    if normalized_fmt == "csv":
        csv_text = glossary_packs.safe_glossary_to_csv(safe)
        return (
            csv_text.encode("utf-8"),
            "text/csv; charset=utf-8",
            f"{slug}_safe_glossary.csv",
        )
    if normalized_fmt != "json":
        raise ValueError(f"Unsupported glossary export format: {fmt!r}")
    json_text = json.dumps(safe, ensure_ascii=False, indent=2) + "\n"
    return (
        json_text.encode("utf-8"),
        "application/json; charset=utf-8",
        f"{slug}_safe_glossary.json",
    )


def import_book_safe_glossary(
    work_dir: Path,
    slug: str,
    payload: dict[str, Any] | str,
    *,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Normalize and merge an opt-in safe glossary (JSON or CSV) into a book's Story Bible."""
    book_dir = _validate_book_dir(work_dir, slug)
    bible_path = book_dir / "story_bible.json"
    existing: dict[str, Any] | None = None
    if bible_path.is_file():
        _, existing = _load_bible_raw(work_dir, slug)

    safe = glossary_packs.normalize_glossary_payload(payload)
    merged, stats = glossary_packs.merge_glossary_into_bible(
        existing, safe, overwrite=bool(overwrite)
    )
    validated = _validate_bible_dict(merged)
    _atomic_write_json_with_bak(bible_path, validated)
    health = check_bible_health(work_dir, slug)
    return {
        "saved": True,
        "stats": stats,
        "bible": validated,
        "health": health,
    }
