"""System instructions, calque loading, and chapter prompt builders."""

import json
import re
import sys
import threading
import unicodedata
from pathlib import Path
from typing import Any

_SRC_DIR = str(Path(__file__).resolve().parent.parent)
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)
import app_paths
import lang_profiles
import qa_utils

from .common import (
    CONTINUATION_SYSTEM_INSTRUCTION,
    DEFAULT_LOOKAHEAD_PCT,
    LITERARY_ESCALATION_SYSTEM_INSTRUCTION,
    LOOKAHEAD_MAX_CHARS,
    LOOKAHEAD_MIN_CHARS,
    MAX_BOOK_CACHE_CHARS,
    MAX_LOOKAHEAD_PCT,
    MIN_LOOKAHEAD_PCT,
    NO_SILENT_LYRIC_OMISSION_RULE,
    PARAGRAPH_SURGERY_SYSTEM_INSTRUCTION,
    SUBTEXT_SCOUT_SYSTEM_INSTRUCTION,
    SYSTEM_INSTRUCTION,
    _resolve_chapter_source_lang,
)

def resolve_calques_path(
    source_lang: str = "zh", calques_path: Path | None = None
) -> Path:
    """Resolve explicit --calques override or language-default calques JSON path."""
    if calques_path is not None:
        return calques_path
    profile = lang_profiles.get_language_profile(source_lang)
    return app_paths.resolve_calques_file(profile.calques_filename)

_CALQUES_LOCK = threading.RLock()
_CALQUES_CACHE: dict[str, tuple[tuple[int, int], dict[str, str]]] = {}


def load_calques(
    path: Path | None = None, *, source_lang: str = "zh"
) -> dict[str, str]:
    """Load optional calques JSON map (source term -> natural English guidance), returning {} if missing."""
    target = resolve_calques_path(source_lang=source_lang, calques_path=path)
    cache_key = str(target)
    if not target.is_file():
        with _CALQUES_LOCK:
            _CALQUES_CACHE.pop(cache_key, None)
        return {}
    try:
        st = target.stat()
    except OSError:
        return {}
    sig = (int(st.st_mtime_ns), int(st.st_size))
    with _CALQUES_LOCK:
        cached = _CALQUES_CACHE.get(cache_key)
        if cached is not None and cached[0] == sig:
            return dict(cached[1])
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except Exception:
        return {}
    mapping: dict[str, str] = {}
    if isinstance(raw, dict):
        for k, v in raw.items():
            term = str(k).strip()
            guide = str(v).strip()
            if term and guide:
                mapping[term] = guide
    elif isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict):
                term = str(
                    item.get("zh") or item.get("term") or item.get("source") or ""
                ).strip()
                guide = str(item.get("guidance") or item.get("en") or "").strip()
                if term and guide:
                    mapping[term] = guide
    with _CALQUES_LOCK:
        _CALQUES_CACHE[cache_key] = (sig, mapping)
    return dict(mapping)

def build_system_instruction(
    source_lang: str = "zh",
    target_lang: str = "en",
) -> str:
    """Build Pass 2 translation system instruction for the active source/target languages."""
    profile = lang_profiles.get_language_profile(source_lang)
    target_profile = lang_profiles.get_target_language_profile(target_lang)
    if profile.code == "zh" and target_profile.code == "en":
        return SYSTEM_INSTRUCTION
    if profile.code == target_profile.code:
        return f"""You are a professional literary editor and web-novel localization specialist polishing an existing {target_profile.name} translation or rough machine translation (MTL) into publication-grade {target_profile.name} prose.

Refine and rewrite the provided {target_profile.name} chapter into natural, fluid, engaging {target_profile.name} ({target_profile.native_name}) prose that matches the novel's tone and narrative voice.

Strict editorial polish rules:
1. Enforce EVERY locked character name, gender/pronoun, speech_style/voice, form of address, hierarchy tier, and lore term provided in the chapter context with 100% consistency (unifying any drifted or garbled rough/MTL spellings onto the canonical locked terms).
2. Repair MTL pronoun swaps (he/she/they), awkward literal calques/translationese, broken syntax, and repetitive phrasing while elevating cadence and clarity.
3. Preserve 100% of plot beats, scene order, dialogue meaning, character intent, paragraph breaks, and [System] / status panel formatting cleanly.
4. Zero omissions, zero summarizing, zero invented plot events, and zero editorial notes or commentary.
5. {NO_SILENT_LYRIC_OMISSION_RULE}
6. Output ONLY the polished chapter in {target_profile.name}, starting strictly on the first line with:
## {target_profile.chapter_word} {{index}}: {{Polished Title}}
followed by a single blank line and the complete polished body. Do not wrap output in markdown code fences."""
    if target_profile.code == "en":
        return f"""You are a professional {profile.name}-to-English web novel translator.

Translate the provided {profile.name} web novel chapter into natural, fluid, engaging English prose that matches the novel's tone and narrative voice.

Strict translation rules:
1. Follow EVERY locked character name, gender/pronoun, speech_style/voice, form of address, hierarchy tier, and lore term provided in the chapter context with 100% consistency (note: the `zh` key in context entries holds the original {profile.name} term).
2. {profile.localization_guidance}
3. Translate the chapter title using the exact same locked glossary terms.
4. Preserve all paragraph breaks and [System] / status panel formatting cleanly.
5. Zero omissions, zero summarizing, zero {profile.name} characters left behind, and zero translator notes or commentary.
6. {NO_SILENT_LYRIC_OMISSION_RULE}
7. Output ONLY the translated chapter, starting strictly on the first line with:
## Chapter {{index}}: {{Translated Title}}
followed by a single blank line and the complete translated body. Do not wrap output in markdown code fences."""

    same_script_note = (
        ""
        if profile.code == target_profile.code
        else f"zero leftover {profile.name} source text, "
    )
    return f"""You are a professional {profile.name}-to-{target_profile.name} web novel translator.

Translate the provided {profile.name} web novel chapter into natural, fluid, engaging {target_profile.name} ({target_profile.native_name}) prose that matches the novel's tone and narrative voice.

Strict translation rules:
1. Follow EVERY locked character name, gender/pronoun, speech_style/voice, form of address, hierarchy tier, and lore term provided in the chapter context with 100% consistency (note: `zh` holds the source {profile.name} term and `en` holds the canonical reference gloss—adapt concepts naturally into {target_profile.name} while keeping character names consistent).
2. {target_profile.style_guidance}
3. {profile.localization_guidance}
4. Translate the chapter title into {target_profile.name} using the exact same consistent terminology.
5. Preserve all paragraph breaks and [System] / status panel formatting cleanly.
6. Zero omissions, zero summarizing, {same_script_note}and zero translator notes or commentary.
7. {NO_SILENT_LYRIC_OMISSION_RULE}
8. Output ONLY the translated chapter in {target_profile.name}, starting strictly on the first line with:
## {target_profile.chapter_word} {{index}}: {{Translated Title}}
followed by a single blank line and the complete translated body. Do not wrap output in markdown code fences."""

def build_continuation_system_instruction(
    source_lang: str = "zh",
    target_lang: str = "en",
) -> str:
    """Build Pass 2 continuation-chunk system instruction for the active source/target languages."""
    profile = lang_profiles.get_language_profile(source_lang)
    target_profile = lang_profiles.get_target_language_profile(target_lang)
    if profile.code == "zh" and target_profile.code == "en":
        return CONTINUATION_SYSTEM_INSTRUCTION
    if profile.code == target_profile.code:
        return f"""You are a professional literary editor and web-novel localization specialist polishing an existing continuation segment of a {target_profile.name} translation or rough machine translation (MTL) into publication-grade {target_profile.name} prose.

Strict editorial polish rules:
1. Enforce EVERY locked character name, gender/pronoun, speech_style/voice, form of address, hierarchy tier, and lore term provided in the chapter context with 100% consistency.
2. Repair MTL pronoun swaps (he/she/they), awkward literal calques/translationese, broken syntax, and repetitive phrasing while preserving 100% of plot beats and paragraph breaks.
3. Zero omissions, zero summarizing, zero invented plot events, and zero editorial notes or commentary.
4. {NO_SILENT_LYRIC_OMISSION_RULE}
5. Continue seamlessly from the previous segment. Output ONLY the continued polished {target_profile.name} body prose with NO `## {target_profile.chapter_word}` heading, NO "Part 2" or continuation labels, and NO recap or meta-commentary. Do not wrap output in markdown code fences."""
    if target_profile.code == "en":
        return f"""You are a professional {profile.name}-to-English web novel translator.

Translate the provided continuation segment of a {profile.name} web novel chapter into natural, fluid, engaging English prose that matches the novel's tone and narrative voice.

Strict translation rules:
1. Follow EVERY locked character name, gender/pronoun, speech_style/voice, form of address, hierarchy tier, and lore term provided in the chapter context with 100% consistency (note: the `zh` key in context entries holds the original {profile.name} term).
2. {profile.localization_guidance}
3. Preserve all paragraph breaks and [System] / status panel formatting cleanly.
4. Zero omissions, zero summarizing, zero {profile.name} characters left behind, and zero translator notes or commentary.
5. {NO_SILENT_LYRIC_OMISSION_RULE}
6. Continue seamlessly from the previous segment. Output ONLY the continued body prose with NO `## Chapter` heading, NO "Part 2" or continuation labels, and NO recap or meta-commentary. Do not wrap output in markdown code fences."""

    return f"""You are a professional {profile.name}-to-{target_profile.name} web novel translator.

Translate the provided continuation segment of a {profile.name} web novel chapter into natural, fluid, engaging {target_profile.name} prose that matches the novel's tone and narrative voice.

Strict translation rules:
1. Follow EVERY locked character name, gender/pronoun, speech_style/voice, form of address, hierarchy tier, and lore term provided in the chapter context with 100% consistency.
2. {target_profile.style_guidance}
3. {profile.localization_guidance}
4. Preserve all paragraph breaks and [System] / status panel formatting cleanly.
5. Zero omissions, zero summarizing, and zero translator notes or commentary.
6. {NO_SILENT_LYRIC_OMISSION_RULE}
7. Continue seamlessly from the previous segment. Output ONLY the continued {target_profile.name} body prose with NO `## {target_profile.chapter_word}` heading, NO "Part 2" or continuation labels, and NO recap or meta-commentary. Do not wrap output in markdown code fences."""

def build_paragraph_surgery_system_instruction(
    source_lang: str = "zh",
    target_lang: str = "en",
) -> str:
    """Build Paragraph Surgery system instruction for the active source/target languages."""
    profile = lang_profiles.get_language_profile(source_lang)
    target_profile = lang_profiles.get_target_language_profile(target_lang)
    if profile.code == "zh" and target_profile.code == "en":
        return PARAGRAPH_SURGERY_SYSTEM_INSTRUCTION
    if profile.code == target_profile.code:
        return f"""You are a professional {target_profile.name} web-novel line editor performing targeted Paragraph Surgery on a polished chapter.

You will receive ONLY the specific paragraph(s) that failed automated QA checks (missing locked canonical glossary terms or structural defects), along with the matching draft snippets and locked terminology.

Rules:
1. Repair ONLY the provided `[PARAGRAPH N]` blocks in natural, fluid {target_profile.name} to fix every listed QA issue while enforcing all locked names and terminology.
2. Output ONLY the repaired blocks using the exact `[PARAGRAPH N]` header before each block.
3. Zero editorial commentary, zero notes, and do not add extra paragraphs."""
    if target_profile.code == "en":
        return f"""You are a professional {profile.name}-to-English web novel localization editor performing targeted Paragraph Surgery.

You will receive ONLY the specific paragraph(s) from a translated chapter that failed automated QA checks (leftover {profile.name} characters or missing locked glossary terms), along with matching {profile.name} source snippets and locked terminology.

Rules:
1. Repair ONLY the provided `[PARAGRAPH N]` blocks to fix every listed QA issue while keeping natural prose and locked terminology/names.
2. Output ONLY the repaired blocks using the exact `[PARAGRAPH N]` header before each block.
3. Zero leftover {profile.name} characters, zero translator notes, and do not add extra paragraphs."""

    return f"""You are a professional {profile.name}-to-{target_profile.name} web novel localization editor performing targeted Paragraph Surgery.

You will receive ONLY the specific paragraph(s) from a translated chapter that failed automated QA checks, along with matching {profile.name} source snippets and locked terminology.

Rules:
1. Repair ONLY the provided `[PARAGRAPH N]` blocks in natural {target_profile.name} to fix every listed QA issue while keeping locked names consistent.
2. Output ONLY the repaired blocks using the exact `[PARAGRAPH N]` header before each block.
3. Zero translator notes, zero commentary, and do not add extra paragraphs."""

def build_subtext_scout_system_instruction(source_lang: str = "zh") -> str:
    """Build Subtext Scout system instruction for the active source language."""
    profile = lang_profiles.get_language_profile(source_lang)
    if profile.code == "zh":
        return SUBTEXT_SCOUT_SYSTEM_INSTRUCTION
    if profile.code == "en":
        return """You are a senior English web-novel continuity and MTL-rescue editor scouting a draft English chapter for translationese and consistency traps.

Identify ONLY genuine editorial traps that a quick polish pass might overlook:
- garbled idioms, literal calques, or awkward MTL phrasing whose intended meaning needs clarification
- pronoun swaps (he/she/they) or ambiguous speaker attribution
- inconsistent character names, titles, realm tiers, or skill renderings that conflict with Story Bible conventions

Rules:
1. If a chapter has NO genuine editorial traps, return `notes: []`. Never pad with ordinary vocabulary.
2. Keep each `explanation` and `suggested_en` concise and actionable (store the problematic draft phrase in `term_zh`).
3. Set `needs_tl_note: true` ONLY when a brief 1–2 sentence pop-up footnote (`tl_note`) genuinely helps a reader; otherwise set `needs_tl_note: false` and `tl_note: ""`."""
    return f"""You are a {profile.name}-native web novel editor scouting a raw {profile.name} chapter for non-literal translation traps.

Identify ONLY genuine subtext traps that a literal translation would botch:
- wordplay, puns, double-meaning names, and honorific/register shifts
- ACG / gaming / {profile.name} internet slang or pop-culture references
- idioms, proverbs, or cultural/historical allusions with crucial backstory

Rules:
1. If a chapter has NO genuine subtext traps, return `notes: []`. Never pad with ordinary vocabulary.
2. Keep each `explanation` and `suggested_en` concise and actionable (store the source term in `term_zh`).
3. Set `needs_tl_note: true` ONLY when a brief 1–2 sentence pop-up footnote (`tl_note`) genuinely enhances a reader's understanding; otherwise set `needs_tl_note: false` and `tl_note: ""`."""

def build_literary_escalation_system_instruction(
    source_lang: str = "zh",
    target_lang: str = "en",
) -> str:
    """Build Literary Escalation system instruction for the active source/target languages."""
    profile = lang_profiles.get_language_profile(source_lang)
    target_profile = lang_profiles.get_target_language_profile(target_lang)
    if profile.code == "zh" and target_profile.code == "en":
        return LITERARY_ESCALATION_SYSTEM_INSTRUCTION
    if profile.code == target_profile.code:
        return f"""You are an award-winning {target_profile.name} literary line editor elevating high-craft passages in an existing {target_profile.name} web-novel draft.

Refine rhythm, cadence, emotional resonance, and clarity in natural {target_profile.name} while respecting every locked name, lore term, and plot beat.

Rules:
1. Polish ONLY the provided `[PARAGRAPH N]` blocks, matching the exact `[PARAGRAPH N]` header before each block.
2. Keep the exact paragraph count and do NOT output `[CONTEXT BEFORE]` or `[CONTEXT AFTER]` lines.
3. Zero editorial commentary or notes, and never drop or alter any locked character name or glossary term."""
    return f"""You are an award-winning literary {profile.name}-to-{target_profile.name} translator performing targeted transcreation on high-craft passages.

Preserve meter, rhythm, wordplay, and emotional punch in natural {target_profile.name} while respecting all locked names and terminology.

Rules:
1. Transcreate ONLY the provided `[PARAGRAPH N]` blocks, matching the exact `[PARAGRAPH N]` header before each block.
2. Keep the exact paragraph count and do NOT output `[CONTEXT BEFORE]` or `[CONTEXT AFTER]` lines.
3. Zero commentary or translator notes, and never drop or alter any locked character name."""

def _load_json(path: Path, label: str) -> Any:
    """Read and parse a UTF-8 JSON file, raising a clear error if missing."""
    if not path.is_file():
        raise FileNotFoundError(f"{label} file not found: {path}")
    return json.loads(path.read_text(encoding="utf-8"))

def _is_strict_entry(entry: dict[str, Any]) -> bool:
    """Return True unless entry explicitly sets strict=False."""
    strict = entry.get("strict", True)
    return True if strict is None else bool(strict)

_SENTENCE_END_RE = re.compile(r"[。！？.!?…][”」』\"'\u2019)]?")

_CLAUSE_BREAK_RE = re.compile(r"[，,;；\s]")

def _normalize_lookahead_pct(lookahead_pct: float | None) -> float:
    """Clamp optional lookahead percentage into [MIN_LOOKAHEAD_PCT, MAX_LOOKAHEAD_PCT]."""
    if lookahead_pct is None:
        return DEFAULT_LOOKAHEAD_PCT
    val = float(lookahead_pct)
    if val <= MIN_LOOKAHEAD_PCT:
        return MIN_LOOKAHEAD_PCT
    return min(MAX_LOOKAHEAD_PCT, val)

def _trim_to_clean_boundary(text: str, budget: int) -> str:
    """Trim text within budget to the cleanest paragraph, sentence, or clause boundary."""
    if budget <= 0:
        return ""
    if len(text) <= budget:
        return text
    window = text[:budget]

    para_floor = int(budget * 0.55)
    last_para = window.rfind("\n\n")
    if last_para >= para_floor:
        trimmed = window[:last_para].rstrip()
        if trimmed:
            return trimmed

    sent_floor = int(budget * 0.55)
    last_sent_end = -1
    for m in _SENTENCE_END_RE.finditer(window):
        if m.end() >= sent_floor:
            last_sent_end = m.end()
    if last_sent_end > 0:
        trimmed = window[:last_sent_end].rstrip()
        if trimmed:
            return trimmed

    clause_floor = int(budget * 0.75)
    last_clause_end = -1
    for m in _CLAUSE_BREAK_RE.finditer(window):
        if m.start() >= clause_floor:
            last_clause_end = m.end() if m.group(0) in ("，", ",", ";", "；") else m.start()
    if last_clause_end > 0:
        trimmed = window[:last_clause_end].rstrip()
        if trimmed:
            return trimmed

    return window.rstrip()

def extract_lookahead_preview(
    next_chapter: dict[str, Any] | None,
    max_chars: int | None = None,
    *,
    lookahead_pct: float = DEFAULT_LOOKAHEAD_PCT,
    min_chars: int = LOOKAHEAD_MIN_CHARS,
    max_cap_chars: int = LOOKAHEAD_MAX_CHARS,
) -> str | None:
    """Return normalized opening preview of the next chapter's text, or None."""
    if not next_chapter or not isinstance(next_chapter, dict):
        return None
    if max_chars is not None:
        if max_chars <= 0:
            return None
        flat = re.sub(r"\s+", " ", str(next_chapter.get("text") or "")).strip()
        if not flat:
            return None
        return flat if len(flat) <= max_chars else flat[:max_chars].rstrip()

    raw = str(next_chapter.get("text") or "").replace("\r\n", "\n").replace("\r", "\n")
    paragraphs = [
        re.sub(r"[ \t\n]+", " ", block).strip()
        for block in re.split(r"\n\s*\n", raw)
        if block.strip()
    ]
    normalized = "\n\n".join(paragraphs).strip()
    if not normalized:
        return None

    pct = _normalize_lookahead_pct(lookahead_pct)
    if pct <= 0.0:
        return None
    raw_target = int(round(len(normalized) * (pct / 100.0)))
    effective_floor = min(len(normalized), max(0, int(min_chars)))
    effective_ceil = max(effective_floor, int(max_cap_chars))
    budget = min(len(normalized), max(effective_floor, min(effective_ceil, raw_target)))

    trimmed = _trim_to_clean_boundary(normalized, budget)
    return trimmed or None

def build_next_chapter_map(
    chapters: list[dict[str, Any]],
) -> dict[int, dict[str, Any]]:
    """Map each chapter index to the immediate next chapter when index+1 exists."""
    by_index: dict[int, dict[str, Any]] = {}
    for ch in chapters:
        if isinstance(ch, dict) and "index" in ch:
            by_index[int(ch["index"])] = ch
    return {
        idx: by_index[idx + 1]
        for idx in by_index
        if (idx + 1) in by_index
    }

_BOUNDARY_SCRIPT_TERM_RE = re.compile(
    r"[A-Za-z0-9\u00C0-\u024F\u0400-\u04FF\u0600-\u06FF'’\- ]+"
)


def _nfkc_clean(text: str) -> str:
    """Normalize compatibility forms (e.g., full-width ASCII) and strip whitespace."""
    return unicodedata.normalize("NFKC", str(text or "")).strip()


def _is_boundary_script_term(norm_term: str) -> bool:
    """Return True if term is purely Latin/Cyrillic/Arabic/digits/punctuation needing word boundaries."""
    return bool(norm_term and _BOUNDARY_SCRIPT_TERM_RE.fullmatch(norm_term))


def _term_match_key(raw_term: str) -> str:
    """Return canonical NFKC-normalized lookup key (lowercased for boundary-script terms)."""
    norm = _nfkc_clean(raw_term)
    if not norm:
        return ""
    return norm.lower() if _is_boundary_script_term(norm) else norm


def _build_boundary_term_re(norm_term: str) -> re.Pattern[str]:
    """Compile case-insensitive Unicode word-boundary regex for Latin/Cyrillic/Arabic source terms."""
    return re.compile(
        r"(?<!\w)" + re.escape(norm_term) + r"(?!\w)",
        re.IGNORECASE | re.UNICODE,
    )


def _term_matches_normalized_blob(
    raw_term: str,
    norm_blob: str,
    norm_blob_lower: str,
) -> bool:
    """Return True when raw_term matches norm_blob using NFKC + boundary-aware rules."""
    norm_term = _nfkc_clean(raw_term)
    if not norm_term:
        return False
    if _is_boundary_script_term(norm_term):
        if norm_term.lower() not in norm_blob_lower:
            return False
        return bool(_build_boundary_term_re(norm_term).search(norm_blob))
    return norm_term in norm_blob


def _parse_chapter_num(raw_val: Any, default: int = 1) -> int:
    """Parse a positive 1-based chapter index, falling back to `default`."""
    try:
        val = int(raw_val) if raw_val is not None else default
        return max(1, val)
    except (TypeError, ValueError):
        return default


def _filter_temporal_relationships(
    relationships: list[Any],
    current_chapter_index: int | None,
) -> list[dict[str, Any]]:
    """Filter relationships to chapter <= current_chapter_index, picking latest state per (source, target)."""
    if current_chapter_index is None:
        out: list[dict[str, Any]] = []
        for raw_rel in relationships or []:
            rel = raw_rel.model_dump() if hasattr(raw_rel, "model_dump") else raw_rel
            if isinstance(rel, dict):
                out.append(rel)
        return out

    limit = int(current_chapter_index)
    best_by_pair: dict[tuple[str, str], tuple[int, int, dict[str, Any]]] = {}
    for pos, raw_rel in enumerate(relationships or []):
        rel = raw_rel.model_dump() if hasattr(raw_rel, "model_dump") else raw_rel
        if not isinstance(rel, dict):
            continue
        src = str(rel.get("source") or "").strip()
        tgt = str(rel.get("target") or "").strip()
        if not src or not tgt:
            continue
        rel_ch = _parse_chapter_num(rel.get("chapter", 1), default=1)
        if rel_ch > limit:
            continue
        pair_key = (src.lower(), tgt.lower())
        prev = best_by_pair.get(pair_key)
        if prev is None or rel_ch > prev[0] or (rel_ch == prev[0] and pos >= prev[1]):
            best_by_pair[pair_key] = (rel_ch, pos, rel)
    return [
        entry
        for _, _, entry in sorted(
            best_by_pair.values(),
            key=lambda item: (
                item[0],
                str(item[2].get("source") or ""),
                str(item[2].get("target") or ""),
            ),
        )
    ]


def _filter_character_evolution_notes(
    char: dict[str, Any],
    current_chapter_index: int | None,
    *,
    limit: int = 3,
) -> list[dict[str, Any]]:
    """Return up to `limit` most recent character evolution notes with chapter <= current_chapter_index."""
    raw_notes = char.get("evolution_notes") or []
    if not isinstance(raw_notes, list) or not raw_notes:
        return []
    cleaned: list[dict[str, Any]] = []
    seen: set[tuple[int, str]] = set()
    for item in raw_notes:
        if isinstance(item, dict):
            raw_ch = item.get("chapter", 1)
            raw_note = item.get("note", "")
        else:
            raw_ch = getattr(item, "chapter", 1)
            raw_note = getattr(item, "note", "")
        note_text = str(raw_note or "").strip()
        if not note_text:
            continue
        ch_num = _parse_chapter_num(raw_ch, default=1)
        if current_chapter_index is not None and ch_num > int(current_chapter_index):
            continue
        dedup_key = (ch_num, note_text.lower())
        if dedup_key in seen:
            continue
        seen.add(dedup_key)
        cleaned.append({"chapter": ch_num, "note": note_text})
    cleaned.sort(key=lambda n: n["chapter"])
    return cleaned[-limit:] if limit > 0 else cleaned


def match_bible_entries(
    source_blob: str,
    bible: dict[str, Any],
    *,
    current_chapter_index: int | None = None,
) -> dict[str, Any]:
    """Match Story Bible entries using NFKC normalization, word boundaries, and longest-match-first masking."""
    norm_blob = unicodedata.normalize("NFKC", source_blob or "")
    norm_blob_lower = norm_blob.lower()
    norm_blob_chars = set(norm_blob)

    candidates_by_key: dict[str, tuple[str, bool]] = {}

    def _register_term(raw_term: Any) -> None:
        norm = _nfkc_clean(str(raw_term or ""))
        if not norm:
            return
        is_boundary = _is_boundary_script_term(norm)
        key = norm.lower() if is_boundary else norm
        if key not in candidates_by_key:
            candidates_by_key[key] = (norm, is_boundary)

    for char in bible.get("characters", []):
        _register_term(char.get("zh", ""))
        for alias in char.get("aliases", []):
            _register_term(alias)

    for ladder in bible.get("hierarchies", []):
        for tier in ladder.get("tiers", []):
            _register_term(tier.get("zh", ""))

    for entry in bible.get("lore_entries", []):
        _register_term(entry.get("zh", ""))

    present_candidates: list[tuple[str, str, bool]] = []
    for key, (norm_term, is_boundary) in candidates_by_key.items():
        if is_boundary:
            if key in norm_blob_lower:
                present_candidates.append((key, norm_term, True))
        else:
            if norm_term[0] in norm_blob_chars and norm_term in norm_blob:
                present_candidates.append((key, norm_term, False))

    remaining_blob = norm_blob
    matched_keys: set[str] = set()
    for key, norm_term, is_boundary in sorted(
        present_candidates, key=lambda item: (-len(item[1]), item[1])
    ):
        if is_boundary:
            pat = _build_boundary_term_re(norm_term)
            if pat.search(remaining_blob):
                matched_keys.add(key)
                remaining_blob = pat.sub(
                    lambda m: "\x00" * (m.end() - m.start()),
                    remaining_blob,
                )
        else:
            if norm_term in remaining_blob:
                matched_keys.add(key)
                remaining_blob = remaining_blob.replace(
                    norm_term, "\x00" * len(norm_term)
                )

    matched_characters: list[dict[str, Any]] = []
    required_glossary: list[tuple[str, str]] = []
    seen_pairs: set[tuple[str, str]] = set()

    def _add_glossary_pair(zh: str, en: str) -> None:
        key = (zh.strip(), qa_utils.normalize_brackets(en).strip())
        if key[0] and key[1] and key not in seen_pairs:
            seen_pairs.add(key)
            required_glossary.append(key)

    for char in bible.get("characters", []):
        zh = str(char.get("zh", "")).strip()
        en = str(char.get("en", "")).strip()
        aliases = [str(a).strip() for a in char.get("aliases", []) if str(a).strip()]
        zh_key = _term_match_key(zh)
        zh_matched = bool(zh_key and zh_key in matched_keys)
        alias_matched = any(_term_match_key(alias) in matched_keys for alias in aliases)
        if zh_matched or alias_matched:
            matched_characters.append(char)
            if zh_matched and _is_strict_entry(char):
                _add_glossary_pair(zh, en)

    matched_hierarchies: list[dict[str, Any]] = []
    for ladder in bible.get("hierarchies", []):
        tiers = sorted(ladder.get("tiers", []), key=lambda t: int(t.get("order", 0)))
        matched_tiers = [
            tier
            for tier in tiers
            if _term_match_key(str(tier.get("zh", ""))) in matched_keys
        ]
        if matched_tiers:
            ladder_out: dict[str, Any] = {"name": ladder.get("name", ""), "tiers": tiers}
            if "strict" in ladder:
                ladder_out["strict"] = ladder.get("strict")
            matched_hierarchies.append(ladder_out)
            ladder_strict = _is_strict_entry(ladder)
            for tier in matched_tiers:
                if ladder_strict and _is_strict_entry(tier):
                    _add_glossary_pair(
                        str(tier.get("zh", "")),
                        str(tier.get("en", "")),
                    )

    matched_lore: list[dict[str, Any]] = []
    for entry in bible.get("lore_entries", []):
        zh = str(entry.get("zh", "")).strip()
        zh_key = _term_match_key(zh)
        if zh_key and zh_key in matched_keys:
            matched_lore.append(entry)
            if _is_strict_entry(entry):
                _add_glossary_pair(zh, str(entry.get("en", "")))

    matched_char_keys: set[str] = set()
    for char in matched_characters:
        for tok in (
            char.get("zh", ""),
            char.get("en", ""),
            *(char.get("aliases") or []),
        ):
            tok_key = _term_match_key(str(tok or ""))
            if tok_key:
                matched_char_keys.add(tok_key)

    matched_relationships: list[dict[str, Any]] = []
    seen_rel_keys: set[tuple[str, str, str, str, str]] = set()
    for raw_rel in bible.get("relationships") or []:
        rel = raw_rel.model_dump() if hasattr(raw_rel, "model_dump") else raw_rel
        if not isinstance(rel, dict):
            continue
        src = str(rel.get("source") or "").strip()
        tgt = str(rel.get("target") or "").strip()
        if not src or not tgt:
            continue
        src_key = _term_match_key(src)
        tgt_key = _term_match_key(tgt)
        src_present = bool(
            (src_key and src_key in matched_char_keys)
            or _term_matches_normalized_blob(src, norm_blob, norm_blob_lower)
        )
        tgt_present = bool(
            (tgt_key and tgt_key in matched_char_keys)
            or _term_matches_normalized_blob(tgt, norm_blob, norm_blob_lower)
        )
        if not (src_present and tgt_present):
            continue
        dedup = (
            src_key,
            tgt_key,
            str(rel.get("relation") or "").strip().lower(),
            str(rel.get("address_form") or "").strip().lower(),
            str(rel.get("register") or "").strip().lower(),
        )
        if dedup in seen_rel_keys:
            continue
        seen_rel_keys.add(dedup)
        matched_relationships.append(rel)

    if current_chapter_index is not None:
        matched_relationships = _filter_temporal_relationships(
            matched_relationships, current_chapter_index
        )

    return {
        "characters": matched_characters,
        "hierarchies": matched_hierarchies,
        "lore_entries": matched_lore,
        "required_glossary": required_glossary,
        "matched_relationships": matched_relationships,
    }

def build_chapter_context(
    chapter: dict[str, Any],
    bible: dict[str, Any],
    recap_by_index: dict[int, str],
    calques: dict[str, str] | None = None,
    scout_notes: list[dict[str, Any]] | None = None,
    *,
    source_lang: str = "auto",
    target_lang: str = "en",
    next_chapter_preview: str | None = None,
    style_guidance: str = "",
) -> dict[str, Any]:
    """Pre-filter Story Bible context, calques, lookahead preview, and subtext scout notes."""
    source_blob = f"{chapter['title']}\n{chapter['text']}"
    norm_blob = unicodedata.normalize("NFKC", source_blob)
    norm_blob_lower = norm_blob.lower()
    index = int(chapter["index"])
    resolved_lang = _resolve_chapter_source_lang(chapter, source_lang)
    resolved_target = lang_profiles.normalize_target_lang(target_lang)

    world_profile = bible.get("world_profile", {})
    rolling_recaps: list[dict[str, Any]] = []
    for prev_idx in (index - 3, index - 2, index - 1):
        if prev_idx >= 1:
            recap_text = str(recap_by_index.get(prev_idx) or "").strip()
            if recap_text:
                rolling_recaps.append({"index": prev_idx, "recap": recap_text})

    if len(rolling_recaps) > 1:
        prev_recap: str | None = "\n".join(
            f"Ch. {item['index']}: {item['recap']}" for item in rolling_recaps
        )
    elif len(rolling_recaps) == 1:
        prev_recap = (
            rolling_recaps[0]["recap"]
            if rolling_recaps[0]["index"] == index - 1
            else f"Ch. {rolling_recaps[0]['index']}: {rolling_recaps[0]['recap']}"
        )
    else:
        prev_recap = None

    matched = match_bible_entries(
        source_blob, bible, current_chapter_index=index
    )
    scoped_characters: list[dict[str, Any]] = []
    for char in matched["characters"]:
        if isinstance(char, dict) and char.get("evolution_notes"):
            scoped_characters.append(
                {
                    **char,
                    "evolution_notes": _filter_character_evolution_notes(
                        char, index, limit=3
                    ),
                }
            )
        else:
            scoped_characters.append(char)

    if calques is not None:
        calque_map = calques
    elif resolved_target == "en":
        calque_map = load_calques(source_lang=resolved_lang)
    else:
        calque_map = {}

    locked_source_keys: set[str] = set()
    for char in scoped_characters:
        ck = _term_match_key(str(char.get("zh", "")))
        if ck:
            locked_source_keys.add(ck)
        for alias in char.get("aliases", []):
            ak = _term_match_key(str(alias))
            if ak:
                locked_source_keys.add(ak)
    for ladder in matched["hierarchies"]:
        for tier in ladder.get("tiers", []):
            tk = _term_match_key(str(tier.get("zh", "")))
            if tk:
                locked_source_keys.add(tk)
    for entry in matched["lore_entries"]:
        lk = _term_match_key(str(entry.get("zh", "")))
        if lk:
            locked_source_keys.add(lk)

    matched_calques = [
        {"zh": zh, "guidance": guide}
        for zh, guide in calque_map.items()
        if zh
        and _term_match_key(zh) not in locked_source_keys
        and _term_matches_normalized_blob(zh, norm_blob, norm_blob_lower)
    ]

    matched_tm_entries: list[dict[str, str]] = []
    seen_tm_keys: set[str] = set()
    for raw_tm in (bible.get("translation_memory") or []) if isinstance(bible, dict) else []:
        if not isinstance(raw_tm, dict):
            continue
        tm_src = str(raw_tm.get("source") or "").strip()
        tm_tgt = str(raw_tm.get("target") or "").strip()
        if not tm_src or not tm_tgt:
            continue
        tm_key = _term_match_key(tm_src)
        if not tm_key or tm_key in seen_tm_keys:
            continue
        if _term_matches_normalized_blob(tm_src, norm_blob, norm_blob_lower):
            seen_tm_keys.add(tm_key)
            tm_note = str(
                raw_tm.get("note")
                if raw_tm.get("note") is not None
                else (raw_tm.get("notes") or "")
            ).strip()
            matched_tm_entries.append(
                {"source": tm_src, "target": tm_tgt, "note": tm_note}
            )

    cleaned_preview = (
        re.sub(r"\s+", " ", str(next_chapter_preview)).strip() or None
        if next_chapter_preview
        else None
    )
    raw_bible_target = (
        str(bible.get("target_lang") or "").strip()
        if isinstance(bible, dict)
        else ""
    )
    bible_target_lang = (
        lang_profiles.normalize_target_lang(raw_bible_target)
        if raw_bible_target
        else None
    )

    ctx: dict[str, Any] = {
        "world_profile": {
            "genre": world_profile.get("genre", ""),
            "tone": world_profile.get("tone", ""),
            "naming_rules": world_profile.get("naming_rules", ""),
        },
        "prev_recap": prev_recap,
        "prev_recaps": rolling_recaps,
        "next_chapter_preview": cleaned_preview,
        "characters": scoped_characters,
        "matched_relationships": matched["matched_relationships"],
        "hierarchies": matched["hierarchies"],
        "lore_entries": matched["lore_entries"],
        "required_glossary": matched["required_glossary"],
        "tm_entries": matched_tm_entries,
        "calques": matched_calques,
        "scout_notes": [dict(n) for n in (scout_notes or []) if isinstance(n, dict)],
    }
    if bible_target_lang is not None:
        ctx["bible_target_lang"] = bible_target_lang
    cleaned_style = str(style_guidance or "").strip()
    if cleaned_style:
        ctx["style_guidance"] = cleaned_style
    return ctx

def build_book_cache_prefix(
    bible: dict[str, Any],
    *,
    target_lang: str = "en",
    max_chars: int = MAX_BOOK_CACHE_CHARS,
) -> str:
    """Build a deterministic, recap-free per-book Story Bible reference prefix for prompt caching."""
    if not isinstance(bible, dict) or max_chars <= 0:
        return ""
    wp = bible.get("world_profile") if isinstance(bible.get("world_profile"), dict) else {}
    resolved_target = lang_profiles.normalize_target_lang(target_lang)

    lines: list[str] = [
        "=== BOOK-WIDE LOCKED STORY BIBLE REFERENCE (PER-BOOK CACHE) ===",
        f"Genre: {str(wp.get('genre') or '').strip()}",
        f"Tone: {str(wp.get('tone') or '').strip()}",
        f"Naming Rules: {str(wp.get('naming_rules') or '').strip()}",
    ]
    if resolved_target != "en":
        t_profile = lang_profiles.get_target_language_profile(resolved_target)
        lines.append(f"Target Language: {t_profile.name} ({t_profile.native_name})")

    hierarchies = [h for h in (bible.get("hierarchies") or []) if isinstance(h, dict)]
    if hierarchies:
        lines.append("")
        lines.append("Locked Hierarchies:")
        for ladder in hierarchies:
            tiers = sorted(
                [t for t in (ladder.get("tiers") or []) if isinstance(t, dict)],
                key=lambda t: int(t.get("order", 0)),
            )
            if not tiers:
                continue
            ladder_strict = _is_strict_entry(ladder)
            tiers_str = " -> ".join(
                f"{int(t.get('order', 0))}. {str(t.get('zh', '')).strip()}="
                f"{qa_utils.normalize_brackets(str(t.get('en', ''))).strip()}"
                + ("" if (ladder_strict and _is_strict_entry(t)) else " [reference]")
                for t in tiers
            )
            lines.append(f"- {str(ladder.get('name') or '').strip()}: {tiers_str}")

    characters = [c for c in (bible.get("characters") or []) if isinstance(c, dict)]
    if characters:
        lines.append("")
        lines.append("Locked Character Roster:")
        for ch in characters:
            zh = str(ch.get("zh") or "").strip()
            en = qa_utils.normalize_brackets(str(ch.get("en") or "")).strip()
            if not zh or not en:
                continue
            gender = str(ch.get("gender") or "unknown").strip()
            aliases = [str(a).strip() for a in (ch.get("aliases") or []) if str(a).strip()]
            alias_part = f" | aliases: {', '.join(aliases)}" if aliases else ""
            voice = str(ch.get("speech_style") or "").strip()
            voice_part = f" | voice: {voice}" if voice else ""
            ref_tag = "" if _is_strict_entry(ch) else " [reference]"
            lines.append(f"- {zh} -> {en}{ref_tag} | {gender}{alias_part}{voice_part}")

    lore_entries = [e for e in (bible.get("lore_entries") or []) if isinstance(e, dict)]
    if lore_entries:
        lines.append("")
        lines.append("Locked Lore Glossary:")
        for entry in lore_entries:
            zh = str(entry.get("zh") or "").strip()
            en = qa_utils.normalize_brackets(str(entry.get("en") or "")).strip()
            if not zh or not en:
                continue
            topic = str(entry.get("topic") or "lore").strip()
            ref_tag = "" if _is_strict_entry(entry) else " [reference]"
            lines.append(f"- {zh} -> {en}{ref_tag} [{topic}]")

    out: list[str] = []
    total = 0
    for line in lines:
        add_len = len(line) + 1
        if total + add_len > max_chars:
            break
        out.append(line)
        total += add_len
    return "\n".join(out).strip()

_WORDPLAY_PUZZLE_RULE = (
    "WORDPLAY / CHARACTER PUZZLE RULE: If the source text discusses splitting, combining, or referencing "
    "specific Chinese/CJK characters or radicals, NEVER leave raw CJK characters in the output. Instead, "
    "render them using romanized pinyin plus English meaning (e.g., \"the character 'shi' (scholar)\" or "
    "\"the radical 'mu' (wood)\") so the puzzle stays clear in English with zero raw CJK characters."
)

def _has_leftover_source_char_issue(qa_feedback: list[str] | None) -> bool:
    """Return True when QA feedback mentions leftover/untranslated source characters."""
    for item in qa_feedback or ():
        lower = str(item).lower()
        if "leftover" in lower or "hanzi" in lower or "untranslated" in lower:
            return True
    return False

def _load_all_audit_overrides(book_dir: Path) -> dict[str, set[int]]:
    """Read accepted Hanzi and truncated-ending overrides from `book_dir/_audit_overrides.json`."""
    override_path = book_dir / "_audit_overrides.json"
    result: dict[str, set[int]] = {"hanzi": set(), "truncated": set()}
    if not override_path.is_file():
        return result
    try:
        payload = json.loads(override_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return result
    if not isinstance(payload, dict):
        return result
    for dest_key, field in (
        ("hanzi", "accepted_hanzi_chapters"),
        ("truncated", "accepted_truncated_chapters"),
    ):
        for item in payload.get(field) or []:
            try:
                idx = int(item)
                if idx > 0:
                    result[dest_key].add(idx)
            except (TypeError, ValueError):
                continue
    return result

def _load_accepted_hanzi_overrides(book_dir: Path) -> set[int]:
    """Read accepted Hanzi wordplay chapter indices from `book_dir/_audit_overrides.json`."""
    return _load_all_audit_overrides(book_dir)["hanzi"]

def _is_hanzi_only_defect(defect: str) -> bool:
    """Return True when a critical defect string is strictly a leftover-source-char warning."""
    lower = str(defect or "").lower()
    return lower.startswith("leftover ") or "hanzi" in lower or "source characters" in lower

def _is_truncated_only_defect(defect: str) -> bool:
    """Return True when a defect string is strictly a truncated-ending flag."""
    return str(defect or "").lower().startswith("truncated ending")

def _is_duplicate_paragraph_defect(defect: str) -> bool:
    """Return True when a defect string is strictly a non-critical duplicate-paragraph warning."""
    return str(defect or "").lower().startswith("duplicate paragraph")

def build_translation_prompt(
    chapter: dict[str, Any],
    context: dict[str, Any],
    qa_feedback: list[str] | None = None,
    *,
    target_lang: str = "en",
    style_guidance: str = "",
    cached_prefix: str = "",
) -> str:
    """Format chapter source text and filtered Story Bible context into a prompt.

    When `cached_prefix` is non-empty, omits static World Profile and already-cached
    hierarchy/lore definitions verbatim and emits only the active-chapter delta.
    """
    wp = context["world_profile"]
    resolved_target = lang_profiles.normalize_target_lang(target_lang)
    eff_cached_prefix = str(cached_prefix or "").strip()
    current_chapter_index: int | None = (
        int(chapter["index"])
        if isinstance(chapter, dict) and chapter.get("index") is not None
        else None
    )

    if eff_cached_prefix:
        sections: list[str] = [
            "[Static World Profile & Locked Book Glossary provided in cached system prefix]",
        ]
        if resolved_target != "en":
            t_profile = lang_profiles.get_target_language_profile(resolved_target)
            if f"Target Language: {t_profile.name}" not in eff_cached_prefix:
                sections.append(
                    f"Target Language: {t_profile.name} ({t_profile.native_name})"
                )
        sections.append("")
    else:
        sections = [
            "=== WORLD PROFILE ===",
            f"Genre: {wp['genre']}",
            f"Tone: {wp['tone']}",
            f"Naming Rules: {wp['naming_rules']}",
        ]
        if resolved_target != "en":
            t_profile = lang_profiles.get_target_language_profile(resolved_target)
            sections.append(
                f"Target Language: {t_profile.name} ({t_profile.native_name})"
            )
        sections.append("")

    eff_style = str(style_guidance or context.get("style_guidance") or "").strip()
    if eff_style:
        sections.extend(
            [
                "=== CUSTOM STYLE GUIDANCE ===",
                eff_style,
                "",
            ]
        )

    recap_suppressed = "prev_recap" in context and not context.get("prev_recap")
    rolling_recaps = (
        []
        if recap_suppressed
        else [
            r
            for r in (context.get("prev_recaps") or [])
            if isinstance(r, dict)
            and r.get("index") is not None
            and str(r.get("recap") or "").strip()
        ]
    )
    if rolling_recaps:
        if len(rolling_recaps) == 1:
            recap_ch = int(rolling_recaps[0]["index"])
            recap_body = str(rolling_recaps[0]["recap"]).strip()
            if current_chapter_index is None or recap_ch == current_chapter_index - 1:
                rendered_recap = recap_body
            else:
                rendered_recap = f"Ch. {recap_ch}: {recap_body}"
            sections.extend(
                [
                    f"=== PREVIOUS CHAPTER RECAP (Chapter {recap_ch}) ===",
                    rendered_recap,
                    "",
                ]
            )
        else:
            first_ch = int(rolling_recaps[0]["index"])
            last_ch = int(rolling_recaps[-1]["index"])
            sections.append(
                f"=== PREVIOUS CHAPTER RECAPS (Chapters {first_ch}–{last_ch}) ==="
            )
            for item in rolling_recaps:
                sections.append(
                    f"Ch. {int(item['index'])}: {str(item['recap']).strip()}"
                )
            sections.append("")
    elif context.get("prev_recap"):
        prev_ch_label = (
            current_chapter_index - 1 if current_chapter_index is not None else 0
        )
        sections.extend(
            [
                f"=== PREVIOUS CHAPTER RECAP (Chapter {prev_ch_label}) ===",
                str(context["prev_recap"]),
                "",
            ]
        )

    if context["characters"]:
        if eff_cached_prefix:
            char_delta_lines: list[str] = []
            for char in context["characters"]:
                char_zh = str(char.get("zh", "")).strip()
                char_en = qa_utils.normalize_brackets(str(char.get("en", ""))).strip()
                ref_tag = "" if _is_strict_entry(char) else " [reference]"
                speech_style = str(char.get("speech_style", "")).strip()
                role = str(char.get("role", "")).strip()
                address_notes = str(char.get("address_notes", "")).strip()
                recent_evo = _filter_character_evolution_notes(
                    char, current_chapter_index, limit=3
                )
                evo_str = "; ".join(
                    f"Ch. {n['chapter']}: {n['note']}" for n in recent_evo
                )
                in_cache = bool(
                    char_zh and char_en and f"- {char_zh} -> {char_en}" in eff_cached_prefix
                )
                if in_cache:
                    delta_parts = [f"- {char_zh} -> {char_en}{ref_tag}"]
                    if role:
                        delta_parts.append(f"role: {role}")
                    if speech_style:
                        delta_parts.append(f"speech_style: {speech_style}")
                    if address_notes:
                        delta_parts.append(f"address: {address_notes}")
                    if evo_str:
                        delta_parts.append(f"evolution: {evo_str}")
                    if len(delta_parts) > 1:
                        char_delta_lines.append(" | ".join(delta_parts))
                else:
                    aliases = ", ".join(char.get("aliases", [])) or "none"
                    style_part = f" | speech_style: {speech_style}" if speech_style else ""
                    evo_part = f" | evolution: {evo_str}" if evo_str else ""
                    char_delta_lines.append(
                        f"- {char['zh']} -> {char_en}{ref_tag} | gender: {char.get('gender', 'unknown')} | "
                        f"aliases: {aliases} | role: {role}{style_part} | address: {address_notes}{evo_part}"
                    )
            if char_delta_lines:
                sections.append("=== ACTIVE CHAPTER CHARACTER NOTES ===")
                sections.extend(char_delta_lines)
                sections.append("")
        else:
            sections.append("=== LOCKED CHARACTERS (USE EXACT NAMES & GENDERS) ===")
            for char in context["characters"]:
                aliases = ", ".join(char.get("aliases", [])) or "none"
                speech_style = str(char.get("speech_style", "")).strip()
                style_part = f" | speech_style: {speech_style}" if speech_style else ""
                char_en = qa_utils.normalize_brackets(str(char.get("en", ""))).strip()
                ref_tag = "" if _is_strict_entry(char) else " [reference]"
                recent_evo = _filter_character_evolution_notes(
                    char, current_chapter_index, limit=3
                )
                evo_part = (
                    " | evolution: "
                    + "; ".join(f"Ch. {n['chapter']}: {n['note']}" for n in recent_evo)
                    if recent_evo
                    else ""
                )
                sections.append(
                    f"- {char['zh']} -> {char_en}{ref_tag} | gender: {char.get('gender', 'unknown')} | "
                    f"aliases: {aliases} | role: {char.get('role', '')}{style_part} | address: {char.get('address_notes', '')}{evo_part}"
                )
            sections.append("")

    raw_matched_rels = (
        context.get("matched_relationships") or context.get("relationships") or []
    )
    matched_rels = _filter_temporal_relationships(
        raw_matched_rels, current_chapter_index
    )
    if matched_rels:
        char_display: dict[str, str] = {}
        for char in context.get("characters") or []:
            c_zh = str(char.get("zh") or "").strip()
            c_en = qa_utils.normalize_brackets(str(char.get("en") or "")).strip()
            disp = (
                f"{c_zh} ({c_en})"
                if (c_zh and c_en and c_zh.lower() != c_en.lower())
                else (c_en or c_zh)
            )
            if not disp:
                continue
            for token in (c_zh, c_en, *(char.get("aliases") or [])):
                tok_key = _term_match_key(str(token or ""))
                if tok_key and tok_key not in char_display:
                    char_display[tok_key] = disp

        rel_lines: list[str] = []
        for raw_rel in matched_rels:
            rel = raw_rel.model_dump() if hasattr(raw_rel, "model_dump") else raw_rel
            if not isinstance(rel, dict):
                continue
            raw_src = str(rel.get("source") or "").strip()
            raw_tgt = str(rel.get("target") or "").strip()
            if not raw_src or not raw_tgt:
                continue
            src_disp = char_display.get(_term_match_key(raw_src), raw_src)
            tgt_disp = char_display.get(_term_match_key(raw_tgt), raw_tgt)
            parts = [f"- {src_disp} -> {tgt_disp}"]
            relation = str(rel.get("relation") or "").strip()
            if relation:
                parts.append(f"relation: {relation}")
            address_form = str(rel.get("address_form") or "").strip()
            if address_form:
                parts.append(f"address_form: {address_form}")
            register = str(rel.get("register") or "").strip()
            if register:
                parts.append(f"register: {register}")
            rel_lines.append(" | ".join(parts))

        if rel_lines:
            sections.append(
                "=== CHARACTER RELATIONSHIPS & SPEECH REGISTERS (enforce speaker -> addressee forms of address): ==="
            )
            sections.extend(rel_lines)
            sections.append("")

    if context["hierarchies"]:
        hierarchies_to_render = context["hierarchies"]
        if eff_cached_prefix:
            uncached_hierarchies: list[dict[str, Any]] = []
            for ladder in context["hierarchies"]:
                tiers = ladder.get("tiers") or []
                tier_checks = [
                    (
                        str(t.get("zh", "")).strip(),
                        qa_utils.normalize_brackets(str(t.get("en", ""))).strip(),
                    )
                    for t in tiers
                    if str(t.get("zh", "")).strip()
                ]
                all_cached = bool(tier_checks) and all(
                    (
                        f"{t_zh}={t_en}" in eff_cached_prefix
                        or f"{t_zh} -> {t_en}" in eff_cached_prefix
                    )
                    for t_zh, t_en in tier_checks
                )
                if not all_cached:
                    uncached_hierarchies.append(ladder)
            hierarchies_to_render = uncached_hierarchies
        if hierarchies_to_render:
            sections.append("=== LOCKED HIERARCHY LADDERS (LOWEST TO HIGHEST) ===")
            for ladder in hierarchies_to_render:
                ladder_strict = _is_strict_entry(ladder)
                tiers_str = " -> ".join(
                    f"{tier.get('order', 0)}. {tier['zh']} = {qa_utils.normalize_brackets(str(tier.get('en', ''))).strip()}"
                    + ("" if (ladder_strict and _is_strict_entry(tier)) else " [reference]")
                    for tier in ladder["tiers"]
                )
                sections.append(f"- {ladder['name']}: {tiers_str}")
            sections.append("")

    if context["lore_entries"]:
        lore_to_render = context["lore_entries"]
        if eff_cached_prefix:
            uncached_lore: list[dict[str, Any]] = []
            for entry in context["lore_entries"]:
                entry_zh = str(entry.get("zh", "")).strip()
                entry_en = qa_utils.normalize_brackets(str(entry.get("en", ""))).strip()
                if not (
                    entry_zh
                    and entry_en
                    and f"- {entry_zh} -> {entry_en}" in eff_cached_prefix
                ):
                    uncached_lore.append(entry)
            lore_to_render = uncached_lore
        if lore_to_render:
            sections.append("=== LOCKED LORE TERMS ===")
            for entry in lore_to_render:
                entry_en = qa_utils.normalize_brackets(str(entry.get("en", ""))).strip()
                ref_tag = "" if _is_strict_entry(entry) else " [reference]"
                sections.append(
                    f"- {entry['zh']} -> {entry_en}{ref_tag} [{entry.get('topic', 'lore')}]: {entry.get('usage_note', '')}"
                )
            sections.append("")

    tm_entries = context.get("tm_entries") or []
    if tm_entries:
        tm_lines: list[str] = []
        for tm in tm_entries:
            if not isinstance(tm, dict):
                continue
            tm_src = str(tm.get("source") or "").strip()
            tm_tgt = qa_utils.normalize_brackets(str(tm.get("target") or "")).strip()
            if not tm_src or not tm_tgt:
                continue
            tm_note = str(
                tm.get("note")
                if tm.get("note") is not None
                else (tm.get("notes") or "")
            ).strip()
            note_part = f" ({tm_note})" if tm_note else ""
            tm_lines.append(f"- {tm_src} -> {tm_tgt}{note_part}")
        if tm_lines:
            sections.append("=== SERIES TRANSLATION MEMORY (LOCKED PHRASES) ===")
            sections.extend(tm_lines)
            sections.append("")

    if context.get("scout_notes"):
        sections.append("=== SUBTEXT, PUNS & CULTURAL NOTES (THIS CHAPTER) ===")
        for note in context["scout_notes"]:
            term_zh = str(note.get("term_zh", "")).strip()
            suggested = str(note.get("suggested_en", "")).strip()
            explanation = str(note.get("explanation", "")).strip()
            if term_zh:
                sections.append(
                    f"- {term_zh} -> suggested: {suggested or '(adapt naturally)'} | nuance: {explanation}"
                )
        sections.append("")

    if context.get("calques"):
        sections.append("=== IDIOM & CALQUE GUIDANCE (LOCALIZE NATURALLY) ===")
        for item in context["calques"]:
            sections.append(f"- {item['zh']} -> {item['guidance']}")
        sections.append("")

    next_preview = str(context.get("next_chapter_preview") or "").strip()
    if next_preview:
        sections.extend(
            [
                "=== NEXT CHAPTER OPENING (READ-ONLY CONTEXT — DO NOT TRANSLATE) ===",
                next_preview,
                "Warning: Read-only continuity preview — do NOT translate or summarize any part of this next-chapter opening into the current chapter.",
                "",
            ]
        )

    if qa_feedback:
        sections.append("=== QA FIXES REQUIRED (RETRY) ===")
        sections.append(
            "Your previous translation failed automated QA checks. Fix every issue below:"
        )
        for issue in qa_feedback:
            sections.append(f"- {issue}")
        if _has_leftover_source_char_issue(qa_feedback):
            sections.append(f"- {_WORDPLAY_PUZZLE_RULE}")
        sections.append("")

    sections.extend(
        [
            "=== SOURCE CHAPTER TO TRANSLATE ===",
            f"Chapter Index: {chapter['index']}",
            f"Source Title: {chapter['title']}",
            "",
            chapter["text"],
        ]
    )
    return "\n".join(sections)

def build_chapter_prompt_preview(
    chapter: dict[str, Any],
    bible: dict[str, Any],
    recap_by_index: dict[int, str],
    *,
    next_chapter: dict[str, Any] | None = None,
    calques: dict[str, str] | None = None,
    scout_notes: list[dict[str, Any]] | None = None,
    source_lang: str = "auto",
    target_lang: str = "en",
    lookahead_pct: float = DEFAULT_LOOKAHEAD_PCT,
    style_guidance: str = "",
    cached_prefix: str = "",
) -> dict[str, Any]:
    """Build a zero-cost preview of system_instruction, user_prompt, context, and prompt stats."""
    resolved_lang = _resolve_chapter_source_lang(chapter, source_lang)
    resolved_target = lang_profiles.normalize_target_lang(target_lang)
    effective_pct = _normalize_lookahead_pct(lookahead_pct)
    next_preview = extract_lookahead_preview(
        next_chapter, lookahead_pct=effective_pct
    )
    context = build_chapter_context(
        chapter,
        bible,
        recap_by_index,
        calques=calques,
        scout_notes=scout_notes,
        source_lang=resolved_lang,
        target_lang=resolved_target,
        next_chapter_preview=next_preview,
        style_guidance=style_guidance,
    )
    system_instruction = build_system_instruction(resolved_lang, resolved_target)
    user_prompt = build_translation_prompt(
        chapter,
        context,
        qa_feedback=None,
        target_lang=resolved_target,
        style_guidance=style_guidance,
        cached_prefix=cached_prefix,
    )
    total_chars = len(system_instruction) + len(user_prompt)
    stats = {
        "characters": len(context["characters"]),
        "matched_relationships": len(context.get("matched_relationships") or []),
        "hierarchies": len(context["hierarchies"]),
        "lore_entries": len(context["lore_entries"]),
        "required_glossary": len(context["required_glossary"]),
        "tm_entries": len(context.get("tm_entries") or []),
        "calques": len(context["calques"]),
        "scout_notes": len(context["scout_notes"]),
        "has_prev_recap": bool(context.get("prev_recap")),
        "has_next_lookahead": bool(context.get("next_chapter_preview")),
        "lookahead_pct": effective_pct,
        "lookahead_chars": len(next_preview or ""),
        "system_chars": len(system_instruction),
        "user_chars": len(user_prompt),
        "approx_tokens": max(1, (total_chars + 3) // 4),
    }
    return {
        "system_instruction": system_instruction,
        "user_prompt": user_prompt,
        "context": context,
        "stats": stats,
    }
