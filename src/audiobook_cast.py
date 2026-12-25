"""Multi-voice casting, dialogue attribution, and ambient audio mixing for LoreLock."""

from __future__ import annotations

import hashlib
import json
import os
import random
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

from pydantic import BaseModel, Field

try:
    import app_paths
except ImportError:
    from src import app_paths

DEFAULT_TAGGER_MODELS: dict[str, str] = {
    "anthropic": "claude-haiku-5-5",
    "gemini": "gemini-3.8-flash",
    "deepseek": "deepseek-flash",
    "local": "qwen3.5-9b",
    "openrouter": "google/gemini-3.8-flash",
    "openai": "gpt-5-mini",
}


class DialogueTagItem(BaseModel):
    """Structured speaker attribution for a single dialogue segment."""

    segment_index: int
    speaker: str
    confidence: float = 1.0
    emotion: str = ""


class DialogueTagBatch(BaseModel):
    """Batch of speaker attributions returned by the LLM dialogue tagger."""

    tags: list[DialogueTagItem] = Field(default_factory=list)

SPEECH_VERBS: tuple[str, ...] = (
    "said",
    "say",
    "says",
    "whispered",
    "whisper",
    "whispers",
    "shouted",
    "shout",
    "shouts",
    "asked",
    "ask",
    "asks",
    "replied",
    "reply",
    "replies",
    "murmured",
    "murmur",
    "murmurs",
    "snapped",
    "snap",
    "snaps",
    "laughed",
    "laugh",
    "laughs",
    "scoffed",
    "scoff",
    "scoffs",
    "growled",
    "growl",
    "growls",
    "muttered",
    "mutter",
    "mutters",
    "called",
    "call",
    "calls",
    "exclaimed",
    "exclaim",
    "exclaims",
    "sighed",
    "sigh",
    "sighs",
    "answered",
    "spoke",
    "retorted",
    "yelled",
    "roared",
    "barked",
    "hissed",
    "chuckled",
    "added",
    "continued",
)

_SPEECH_VERB_RE = re.compile(
    r"\b(?:" + "|".join(re.escape(v) for v in SPEECH_VERBS) + r")\b",
    re.IGNORECASE,
)
_PRONOUN_VERB_RE = re.compile(
    r"\b(?P<pronoun>he|she)\s+(?:[a-z]+\s+)?"
    r"(?:" + "|".join(re.escape(v) for v in SPEECH_VERBS) + r")\b",
    re.IGNORECASE,
)

_QUOTE_SPAN_RE = re.compile(
    r'"([^"\n]+)"'
    r"|“([^”\n]+)”"
    r"|「([^」\n]+)」"
    r"|『([^』\n]+)』"
    r"|(?<!\w)'((?!\s)(?:[^'\n]|(?<=\w)'(?=\w))+?(?<!\s))'(?!\w)"
    r"|(?<!\w)‘((?!\s)(?:[^’\n]|(?<=\w)’(?=\w))+?(?<!\s))’(?!\w)"
)
_HEADING_RE = re.compile(r"^\s*#{1,6}\s+(.+?)\s*$")
_INLINE_TL_RE = re.compile(r"\[TL:\s*[^\[\]]*?\]", re.IGNORECASE)
_MD_LINK_RE = re.compile(r"\[([^\[\]]+)\]\([^\)\s]+\)")
_BOLD_STAR_RE = re.compile(r"\*\*(?!\s)([^\*\n]+?)(?<!\s)\*\*")
_BOLD_UNDER_RE = re.compile(r"__(?!\s)([^_\n]+?)(?<!\s)__")
_ITALIC_STAR_RE = re.compile(r"(?<!\*)\*(?!\s)([^\*\n]+?)(?<!\s)\*(?!\*)")
_ITALIC_UNDER_RE = re.compile(r"(?<!\w)_(?!\s)([^_\n]+?)(?<!\s)_(?!\w)")
_CODE_SPAN_RE = re.compile(r"`([^`\n]+)`")
_SCENE_BREAK_LINE_RE = re.compile(
    r"^\s*(?:\*{3,}|\*\s+\*\s+\*|-{3,}|-\s+-\s+-|_{3,}|\.{3,}|…+|—{2,}|~{3,})\s*$"
)
_SYSTEM_LINE_RE = re.compile(
    r"^\s*\[\s*((?:system|quest|skill|status|notification|alert|level\s*up)\b[^\]]*)\]\s*(.*)$",
    re.IGNORECASE,
)

# Voice pools per backend, grouped by gender for automatic Story Bible casting.
VOICE_POOLS: dict[str, dict[str, Any]] = {
    "edge": {
        "narrator": "en-US-AndrewMultilingualNeural",
        "system": "en-US-SteffanNeural",
        "male": [
            "en-US-AndrewMultilingualNeural",
            "en-US-GuyNeural",
            "en-GB-RyanNeural",
            "en-US-BrianNeural",
            "en-AU-WilliamNeural",
        ],
        "female": [
            "en-US-AriaNeural",
            "en-GB-SoniaNeural",
            "en-US-JennyNeural",
            "en-US-EmmaMultilingualNeural",
            "en-AU-NatashaNeural",
        ],
        "neutral": [
            "en-US-AndrewMultilingualNeural",
            "en-US-AvaMultilingualNeural",
            "en-GB-RyanNeural",
            "en-US-JennyNeural",
        ],
    },
    "openai": {
        "narrator": "onyx",
        "system": "alloy",
        "male": ["onyx", "echo", "ash", "fable"],
        "female": ["nova", "shimmer", "coral", "sage"],
        "neutral": ["alloy", "fable", "sage"],
    },
    "gemini": {
        "narrator": "Charon",
        "system": "Kore",
        "male": ["Charon", "Fenrir", "Puck", "Orus"],
        "female": ["Kore", "Aoede", "Leda", "Zephyr"],
        "neutral": ["Puck", "Aoede", "Charon"],
    },
    "piper": {
        "narrator": "en_US-lessac-medium",
        "system": "en_US-arctic-medium",
        "male": [
            "en_US-lessac-medium",
            "en_US-ryan-high",
            "en_GB-alan-medium",
            "en_US-arctic-medium",
        ],
        "female": [
            "en_US-amy-medium",
            "en_US-kathleen-low",
            "en_GB-alba-medium",
            "en_US-libritts-high",
        ],
        "neutral": ["en_US-lessac-medium", "en_US-amy-medium"],
    },
    "kokoro": {
        "narrator": "am_michael",
        "system": "bf_emma",
        "male": ["am_adam", "am_michael", "bm_george", "bm_lewis"],
        "female": ["af_heart", "af_bella", "af_sarah", "bf_emma"],
        "neutral": ["af_heart", "am_adam"],
    },
    "elevenlabs": {
        "narrator": "pNInz6obpgDQGcFmaJgB",
        "system": "EXAVITQu4vr4xnSDxMaL",
        "male": [
            "pNInz6obpgDQGcFmaJgB",
            "TxGEqnHWrfWFTfGW9XjX",
            "VR6AewLTigWG4xSOukaG",
            "ErXwobaYiN019PkySvjV",
        ],
        "female": [
            "21m00Tcm4TlvDq8ikWAM",
            "EXAVITQu4vr4xnSDxMaL",
            "MF3mGyEYCl7XYWbV9V6O",
            "AZnzlk1XvdvUeBnXmlld",
        ],
        "neutral": ["21m00Tcm4TlvDq8ikWAM", "pNInz6obpgDQGcFmaJgB"],
    },
    "openai_compat": {
        "narrator": "onyx",
        "system": "alloy",
        "male": ["onyx", "echo", "fable"],
        "female": ["nova", "shimmer", "alloy"],
        "neutral": ["alloy", "fable"],
    },
    "qwen3_tts": {
        "narrator": "warm, articulate audiobook narrator",
        "system": "crisp, neutral synthetic system announcement voice",
        "male": [
            "calm, resonant male narrator",
            "energetic young protagonist",
            "raspy, wise elderly martial sect elder",
        ],
        "female": [
            "crisp, expressive female narrator",
            "warm, poised young woman voice",
            "cool, authoritative noblewoman voice",
        ],
        "neutral": [
            "warm, articulate audiobook narrator",
            "clear, calm storyteller voice",
        ],
    },
    "chatterbox": {
        "narrator": "narrator",
        "system": "system",
        "male": ["male_lead", "elder", "narrator"],
        "female": ["female_lead", "narrator"],
        "neutral": ["narrator", "system"],
    },
    "sapi": {
        "narrator": "default",
        "system": "default",
        "male": ["default"],
        "female": ["default"],
        "neutral": ["default"],
    },
    "silent": {
        "narrator": "silent",
        "system": "silent",
        "male": ["silent"],
        "female": ["silent"],
        "neutral": ["silent"],
    },
}

_EDGE_LANG_POOLS: dict[str, dict[str, Any]] = {
    "ja": {
        "narrator": "ja-JP-KeitaNeural",
        "system": "ja-JP-NanamiNeural",
        "male": ["ja-JP-KeitaNeural"],
        "female": ["ja-JP-NanamiNeural"],
        "neutral": ["ja-JP-KeitaNeural", "ja-JP-NanamiNeural"],
    },
    "ko": {
        "narrator": "ko-KR-InJoonNeural",
        "system": "ko-KR-SunHiNeural",
        "male": ["ko-KR-InJoonNeural"],
        "female": ["ko-KR-SunHiNeural"],
        "neutral": ["ko-KR-InJoonNeural", "ko-KR-SunHiNeural"],
    },
    "zh": {
        "narrator": "zh-CN-YunxiNeural",
        "system": "zh-CN-XiaoxiaoNeural",
        "male": ["zh-CN-YunxiNeural", "zh-CN-YunjianNeural"],
        "female": ["zh-CN-XiaoxiaoNeural", "zh-CN-XiaoyiNeural"],
        "neutral": ["zh-CN-YunxiNeural", "zh-CN-XiaoxiaoNeural"],
    },
}


def _strip_markdown(text: str) -> str:
    """Remove markdown heading prefixes, inline links, TL notes, and emphasis markers."""
    cleaned = _INLINE_TL_RE.sub("", text)
    cleaned = _MD_LINK_RE.sub(r"\1", cleaned)
    cleaned = _BOLD_STAR_RE.sub(r"\1", cleaned)
    cleaned = _BOLD_UNDER_RE.sub(r"\1", cleaned)
    cleaned = _ITALIC_STAR_RE.sub(r"\1", cleaned)
    cleaned = _ITALIC_UNDER_RE.sub(r"\1", cleaned)
    cleaned = _CODE_SPAN_RE.sub(r"\1", cleaned)
    cleaned = cleaned.replace("**", "").replace("__", "")
    cleaned = re.sub(r"(?<!\w)\*(?!\w)|(?<=\s)\*|\*(?=\s)", "", cleaned)
    cleaned = cleaned.replace("`", "")
    return cleaned


def _contains_cjk(text: str) -> bool:
    """Return True if `text` contains any CJK/Hangul/Kana character."""
    for ch in text:
        code = ord(ch)
        if (
            0x4E00 <= code <= 0x9FFF
            or 0x3040 <= code <= 0x30FF
            or 0xAC00 <= code <= 0xD7AF
        ):
            return True
    return False


def _compile_character_index(
    characters: list[dict[str, Any]] | None,
) -> tuple[list[tuple[re.Pattern[str], str]], dict[str, str]]:
    """Build compiled `(pattern, canonical_name)` list and `{canonical_name: gender}` map."""
    if not characters:
        return [], {}

    candidates: list[tuple[str, str]] = []
    genders: dict[str, str] = {}
    for entry in characters:
        if not isinstance(entry, dict):
            continue
        en_name = str(entry.get("en") or "").strip()
        zh_name = str(entry.get("zh") or "").strip()
        canonical = en_name or zh_name
        if not canonical:
            continue
        gender = str(entry.get("gender") or "unknown").strip().lower()
        if gender not in ("male", "female", "neutral"):
            gender = "unknown"
        genders[canonical] = gender

        terms: list[str] = []
        if en_name:
            terms.append(en_name)
        if zh_name:
            terms.append(zh_name)
        raw_aliases = entry.get("aliases")
        if isinstance(raw_aliases, list):
            for alias in raw_aliases:
                alias_str = str(alias or "").strip()
                if alias_str:
                    terms.append(alias_str)

        seen_lower: set[str] = set()
        for term in terms:
            key = term.lower()
            if key in seen_lower:
                continue
            seen_lower.add(key)
            candidates.append((term, canonical))

    # Longest names first so "Elder Chen" matches before "Chen".
    candidates.sort(key=lambda item: len(item[0]), reverse=True)
    compiled: list[tuple[re.Pattern[str], str]] = []
    for term, canonical in candidates:
        escaped = re.escape(term)
        if _contains_cjk(term):
            pat = re.compile(escaped)
        else:
            pat = re.compile(rf"(?<!\w){escaped}(?!['’]s\b)(?!\w)", re.IGNORECASE)
        compiled.append((pat, canonical))
    return compiled, genders


def _find_character_mentions(
    text: str,
    compiled_chars: list[tuple[re.Pattern[str], str]],
) -> list[tuple[int, int, str]]:
    """Find non-overlapping character mentions in `text` ordered by start offset."""
    if not text or not compiled_chars:
        return []
    occupied: list[tuple[int, int]] = []
    hits: list[tuple[int, int, str]] = []
    for pat, canonical in compiled_chars:
        for m in pat.finditer(text):
            s, e = m.start(), m.end()
            if any(not (e <= os_ or s >= oe) for os_, oe in occupied):
                continue
            occupied.append((s, e))
            hits.append((s, e, canonical))
    hits.sort(key=lambda item: item[0])
    return hits


def _match_speaker_in_clause(
    clause: str,
    compiled_chars: list[tuple[re.Pattern[str], str]],
    *,
    is_before_quote: bool,
) -> str | None:
    """Attribute speaker when a character mention appears near a speech verb in `clause`."""
    if not clause or not compiled_chars:
        return None
    verb_matches = list(_SPEECH_VERB_RE.finditer(clause))
    if not verb_matches:
        return None

    char_hits = _find_character_mentions(clause, compiled_chars)
    if not char_hits:
        return None

    # Focus on the clause closest to the quote.
    target_verb = verb_matches[-1] if is_before_quote else verb_matches[0]
    v_start, v_end = target_verb.start(), target_verb.end()

    # 1) Prefer Character closely preceding the speech verb (e.g. "Lin Mo said to Su Yan").
    best_before: tuple[int, str] | None = None
    for c_start, c_end, canonical in char_hits:
        if c_end <= v_start and (v_start - c_end) <= 45:
            between = clause[c_end:v_start]
            if re.search(r"[.!?]", between):
                continue
            dist = v_start - c_end
            if best_before is None or dist < best_before[0]:
                best_before = (dist, canonical)
    if best_before is not None:
        return best_before[1]

    # 2) Inverted tag: Speech verb followed by Character (e.g. "shouted Su Yan").
    best_after: tuple[int, str] | None = None
    for c_start, c_end, canonical in char_hits:
        if c_start >= v_end and (c_start - v_end) <= 35:
            between = clause[v_end:c_start]
            if re.search(r"[.!?]", between):
                continue
            if re.search(r"\b(?:to|at|toward|towards|with)\s*$", between, re.IGNORECASE):
                continue
            dist = c_start - v_end
            if best_after is None or dist < best_after[0]:
                best_after = (dist, canonical)
    if best_after is not None:
        return best_after[1]

    return None


def _resolve_pronoun_from_candidates(
    clause: str,
    candidates: list[str],
    genders: dict[str, str],
) -> str | None:
    """Resolve `he said` / `she asked` against an ordered list of recent speaker/mention candidates."""
    if not clause or not candidates:
        return None
    m = _PRONOUN_VERB_RE.search(clause)
    if not m:
        return None
    pronoun = m.group("pronoun").lower()
    expected_gender = "male" if pronoun == "he" else "female"

    unique_candidates: list[str] = []
    for name in candidates:
        if name and name not in unique_candidates:
            unique_candidates.append(name)

    exact = [name for name in unique_candidates if genders.get(name, "unknown") == expected_gender]
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:
        return None

    compatible = [
        name for name in unique_candidates if genders.get(name, "unknown") in (expected_gender, "unknown")
    ]
    if len(compatible) == 1:
        return compatible[0]
    return None


def _resolve_pronoun_speaker(
    clause: str,
    context_text: str,
    compiled_chars: list[tuple[re.Pattern[str], str]],
    genders: dict[str, str],
) -> str | None:
    """Resolve `he said` / `she asked` using unambiguous same-paragraph character mentions."""
    if not clause or not context_text or not compiled_chars:
        return None
    mentions = _find_character_mentions(context_text, compiled_chars)
    if not mentions:
        return None
    return _resolve_pronoun_from_candidates(
        clause, [canonical for _, _, canonical in mentions], genders
    )


def parse_chapter_script(
    chapter_text: str,
    *,
    characters: list[dict[str, Any]] | None = None,
    narrator_id: str = "narrator",
    system_id: str = "system",
) -> list[dict[str, str]]:
    """Segment chapter text into `{speaker, kind, text}` narration, system, and dialogue items."""
    normalized = (chapter_text or "").replace("\r\n", "\n").replace("\r", "\n")
    if not normalized.strip():
        return []

    compiled_chars, genders = _compile_character_index(characters)
    segments: list[dict[str, str]] = []

    # Track 2-speaker alternating conversation state and recent 2 speakers across adjacent paragraphs.
    exchange_speakers: list[str] = []
    recent_speakers: list[str] = []
    prev_para_mentions: list[str] = []
    last_speaker: str | None = None
    exchange_ambiguous = False
    narration_gap = 0

    def _reset_exchange() -> None:
        nonlocal exchange_speakers, recent_speakers, prev_para_mentions, last_speaker, exchange_ambiguous, narration_gap
        exchange_speakers = []
        recent_speakers = []
        prev_para_mentions = []
        last_speaker = None
        exchange_ambiguous = False
        narration_gap = 0

    def _record_speaker(speaker: str) -> None:
        nonlocal last_speaker, exchange_ambiguous, narration_gap
        narration_gap = 0
        if speaker == narrator_id:
            return
        if speaker not in exchange_speakers:
            exchange_speakers.append(speaker)
            if len(exchange_speakers) > 2:
                exchange_ambiguous = True
        if speaker in recent_speakers:
            recent_speakers.remove(speaker)
        recent_speakers.append(speaker)
        if len(recent_speakers) > 2:
            recent_speakers.pop(0)
        last_speaker = speaker

    raw_blocks = re.split(r"\n\s*\n+", normalized)
    for block in raw_blocks:
        lines = [ln.strip() for ln in block.split("\n") if ln.strip()]
        if not lines:
            continue

        # Process line-by-line when blocks contain headings, scene breaks, or [System ...] tags.
        para_buffer: list[str] = []

        def _flush_paragraph() -> None:
            nonlocal narration_gap, last_speaker, prev_para_mentions
            if not para_buffer:
                return
            raw_para = " ".join(para_buffer)
            para_buffer.clear()

            cleaned_para = _strip_markdown(raw_para)
            cleaned_para = re.sub(r"\s+", " ", cleaned_para).strip()
            if not cleaned_para:
                return

            para_mentions = [
                canonical for _, _, canonical in _find_character_mentions(cleaned_para, compiled_chars)
            ]

            quote_matches = list(_QUOTE_SPAN_RE.finditer(cleaned_para))
            if not quote_matches:
                segments.append(
                    {"speaker": narrator_id, "kind": "narration", "text": cleaned_para}
                )
                narration_gap += 1
                if narration_gap >= 2:
                    _reset_exchange()
                if para_mentions:
                    prev_para_mentions = para_mentions
                return

            cursor = 0
            para_speaker: str | None = None
            for idx, qm in enumerate(quote_matches):
                q_start, q_end = qm.start(), qm.end()
                pre_text = cleaned_para[cursor:q_start].strip()
                if pre_text:
                    segments.append(
                        {"speaker": narrator_id, "kind": "narration", "text": pre_text}
                    )

                next_q_start = (
                    quote_matches[idx + 1].start()
                    if idx + 1 < len(quote_matches)
                    else len(cleaned_para)
                )
                post_text = cleaned_para[q_end:next_q_start].strip()
                quote_inner = next((g for g in qm.groups() if g is not None), "").strip()

                speaker: str | None = None
                # 1) Check after the quote first (e.g. '"Hello," Lin Mo said.')
                if post_text:
                    speaker = _match_speaker_in_clause(
                        post_text, compiled_chars, is_before_quote=False
                    )
                # 2) Check before the quote (e.g. 'Lin Mo said, "Hello."')
                if speaker is None:
                    before_window = cleaned_para[:q_start].strip()
                    speaker = _match_speaker_in_clause(
                        before_window, compiled_chars, is_before_quote=True
                    )
                # 3) Pronoun + speech verb resolution within paragraph, then across adjacent paragraphs.
                if speaker is None:
                    before_window = cleaned_para[:q_start].strip()
                    if post_text:
                        speaker = _resolve_pronoun_speaker(
                            post_text, before_window or cleaned_para, compiled_chars, genders
                        )
                    if speaker is None and before_window:
                        speaker = _resolve_pronoun_speaker(
                            before_window, before_window, compiled_chars, genders
                        )
                    # Cross-paragraph pronoun tracking using last 2 speakers, then previous paragraph mentions.
                    if speaker is None and recent_speakers:
                        if post_text:
                            speaker = _resolve_pronoun_from_candidates(
                                post_text, recent_speakers, genders
                            )
                        if speaker is None and before_window:
                            speaker = _resolve_pronoun_from_candidates(
                                before_window, recent_speakers, genders
                            )
                    if speaker is None and prev_para_mentions:
                        if post_text:
                            speaker = _resolve_pronoun_from_candidates(
                                post_text, prev_para_mentions, genders
                            )
                        if speaker is None and before_window:
                            speaker = _resolve_pronoun_from_candidates(
                                before_window, prev_para_mentions, genders
                            )
                # 4) Continuation of same speaker in split quote within one paragraph.
                if speaker is None and para_speaker is not None:
                    speaker = para_speaker
                # 5) Turn-taking fallback when 2 distinct speakers alternate.
                if (
                    speaker is None
                    and not exchange_ambiguous
                    and len(exchange_speakers) == 2
                    and last_speaker in exchange_speakers
                ):
                    other = (
                        exchange_speakers[1]
                        if last_speaker == exchange_speakers[0]
                        else exchange_speakers[0]
                    )
                    speaker = other

                resolved_speaker = speaker or narrator_id
                if quote_inner:
                    segments.append(
                        {
                            "speaker": resolved_speaker,
                            "kind": "dialogue",
                            "text": quote_inner,
                        }
                    )
                if resolved_speaker != narrator_id:
                    para_speaker = resolved_speaker
                    _record_speaker(resolved_speaker)

                cursor = q_end

            tail_text = cleaned_para[cursor:].strip()
            if tail_text:
                segments.append(
                    {"speaker": narrator_id, "kind": "narration", "text": tail_text}
                )
            if para_mentions:
                prev_para_mentions = para_mentions

        for raw_line in lines:
            if _SCENE_BREAK_LINE_RE.match(raw_line):
                _flush_paragraph()
                _reset_exchange()
                continue

            heading_m = _HEADING_RE.match(raw_line)
            if heading_m:
                _flush_paragraph()
                _reset_exchange()
                heading_text = re.sub(r"\s+", " ", _strip_markdown(heading_m.group(1))).strip()
                if heading_text:
                    segments.append(
                        {"speaker": narrator_id, "kind": "narration", "text": heading_text}
                    )
                continue

            line_no_blockquote = re.sub(r"^>\s*", "", raw_line).strip()
            unwrapped = _strip_markdown(line_no_blockquote).strip()
            sys_m = _SYSTEM_LINE_RE.match(unwrapped)
            if sys_m:
                _flush_paragraph()
                _reset_exchange()
                sys_tag = re.sub(r"\s+", " ", sys_m.group(1)).strip()
                trailing = re.sub(r"\s+", " ", sys_m.group(2)).strip()
                if sys_tag and trailing:
                    sys_text = f"{sys_tag}. {trailing}" if sys_tag[-1] not in ".!?…" else f"{sys_tag} {trailing}"
                else:
                    sys_text = sys_tag or trailing
                if sys_text:
                    segments.append(
                        {"speaker": system_id, "kind": "system", "text": sys_text}
                    )
                continue

            para_buffer.append(line_no_blockquote)

        _flush_paragraph()

    return segments


def _build_alias_lookup(characters: list[dict[str, Any]] | None) -> tuple[dict[str, str], str]:
    """Build a lowercase alias -> canonical name lookup and formatted cast roster."""
    alias_map: dict[str, str] = {}
    roster_lines: list[str] = []
    if not characters:
        return alias_map, "(No Story Bible character entries provided.)"

    for entry in characters:
        if not isinstance(entry, dict):
            continue
        en_name = str(entry.get("en") or "").strip()
        zh_name = str(entry.get("zh") or "").strip()
        canonical = en_name or zh_name
        if not canonical:
            continue
        alias_map.setdefault(canonical.lower(), canonical)
        if en_name:
            alias_map.setdefault(en_name.lower(), canonical)
        if zh_name:
            alias_map.setdefault(zh_name.lower(), canonical)

        aliases: list[str] = []
        raw_aliases = entry.get("aliases")
        if isinstance(raw_aliases, list):
            for alias in raw_aliases:
                a_str = str(alias or "").strip()
                if a_str:
                    aliases.append(a_str)
                    alias_map.setdefault(a_str.lower(), canonical)

        gender = str(entry.get("gender") or "unknown").strip().lower()
        role = str(entry.get("role") or "").strip()
        style = str(entry.get("speech_style") or "").strip()
        parts = [f"- {canonical} ({gender})"]
        if aliases:
            parts.append(f"aliases: {', '.join(aliases)}")
        if role:
            parts.append(f"role: {role}")
        if style:
            parts.append(f"style: {style}")
        roster_lines.append(" | ".join(parts))

    roster = "\n".join(roster_lines) if roster_lines else "(No Story Bible character entries provided.)"
    return alias_map, roster


def _invoke_tagger_llm(
    *,
    provider: str,
    model: str,
    system_instruction: str,
    prompt: str,
) -> DialogueTagBatch:
    """Invoke the selected LLM provider expecting a validated DialogueTagBatch."""
    src_dir = Path(__file__).resolve().parent
    if str(src_dir) not in sys.path:
        sys.path.insert(0, str(src_dir))

    norm_provider = str(provider or "anthropic").strip().lower()
    if norm_provider == "gemini":
        from google import genai  # type: ignore[import-not-found]
        from google.genai import types  # type: ignore[import-not-found]
        import llm_client

        api_key = os.getenv("GEMINI_API_KEY", "").strip()
        if not api_key:
            raise RuntimeError("GEMINI_API_KEY is missing for Gemini dialogue tagger.")
        client = genai.Client(api_key=api_key)
        cfg = types.GenerateContentConfig(
            system_instruction=system_instruction,
            response_mime_type="application/json",
            response_schema=DialogueTagBatch,
            temperature=0.1,
        )
        resp = client.models.generate_content(
            model=model,
            contents=prompt,
            config=cfg,
        )
        parsed = getattr(resp, "parsed", None)
        if isinstance(parsed, DialogueTagBatch):
            return parsed
        raw_text = llm_client.strip_thinking_and_fences(getattr(resp, "text", "") or "")
        return DialogueTagBatch.model_validate_json(raw_text)

    import llm_client

    if norm_provider == "anthropic":
        client = llm_client.get_anthropic_client()
        parsed, _usage = llm_client.call_anthropic_json(
            client,
            model=model,
            system_instruction=system_instruction,
            prompt=prompt,
            schema_cls=DialogueTagBatch,
            max_tokens=8192,
            thinking_level="LOW",
        )
        return parsed

    if norm_provider in ("deepseek", "local", "openrouter", "openai"):
        client = llm_client.get_openai_client(norm_provider)
        parsed, _usage = llm_client.call_openai_json(
            client,
            provider=norm_provider,
            model=model,
            system_instruction=system_instruction,
            prompt=prompt,
            schema_cls=DialogueTagBatch,
            enable_thinking=False,
            temperature=0.1,
        )
        return parsed

    raise ValueError(f"Unsupported dialogue tagger provider: {provider!r}")


def tag_dialogue_with_llm(
    segments: list[dict[str, Any]],
    *,
    characters: list[dict[str, Any]] | None = None,
    provider: str = "anthropic",
    model: str | None = None,
    narrator_id: str = "narrator",
    system_id: str = "system",
    only_ambiguous: bool = False,
    chunk_size: int = 80,
    strict: bool = False,
    max_chunk_retries: int = 2,
    retry_base_delay: float = 0.25,
    llm_caller: Callable[..., DialogueTagBatch | dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Refine dialogue speaker attributions on segmented scripts using an LLM pass."""
    copied: list[dict[str, Any]] = []
    for seg in segments:
        if not isinstance(seg, dict):
            continue
        item = dict(seg)
        item.setdefault("attribution", "heuristic")
        copied.append(item)

    target_indices: list[int] = []
    for idx, seg in enumerate(copied):
        if str(seg.get("kind") or "") != "dialogue":
            continue
        if only_ambiguous and str(seg.get("speaker") or "") != narrator_id:
            continue
        target_indices.append(idx)

    if not target_indices:
        return copied

    norm_provider = str(provider or "anthropic").strip().lower()
    resolved_model = (
        str(model).strip()
        if model is not None and str(model).strip()
        else DEFAULT_TAGGER_MODELS.get(norm_provider, "claude-haiku-5-5")
    )
    alias_map, roster_text = _build_alias_lookup(characters)
    step = max(1, int(chunk_size))

    system_instruction = (
        "You are an expert literary dialogue attribution tagger for multi-voice audiobooks.\n"
        "Given a numbered sequence of chapter segments (narration, dialogue, system) and a Story Bible cast roster,\n"
        "assign the exact speaker to each requested TARGET dialogue segment index.\n"
        "Rules:\n"
        "1. Output ONLY DialogueTagBatch JSON matching the schema.\n"
        "2. Use the exact canonical character name from the Story Bible roster whenever possible.\n"
        "3. If a named minor character speaks in the text and is not in the roster, use that character's name.\n"
        "4. Use 'narrator' ONLY if the speaker is genuinely unidentifiable or an anonymous crowd.\n"
        "5. Never rewrite, summarize, or alter any segment text, and only return tags for TARGET indices.\n"
        "6. Optionally provide a brief 1-word vocal emotion (e.g. 'calm', 'angry', 'whisper', 'teasing') in emotion."
    )

    target_set = set(target_indices)
    for start in range(0, len(copied), step):
        end = min(len(copied), start + step)
        active_targets = [i for i in range(start, end) if i in target_set]
        if not active_targets:
            continue

        ctx_start = max(0, start - 4)
        lines: list[str] = []
        for i in range(ctx_start, end):
            seg = copied[i]
            kind = str(seg.get("kind") or "narration")
            cur_speaker = str(seg.get("speaker") or narrator_id)
            seg_text = str(seg.get("text") or "")
            if i < start:
                lines.append(f"[CONTEXT {i}] ({kind}, speaker={cur_speaker}): {seg_text}")
            elif i in active_targets:
                lines.append(f"[TARGET {i}] (dialogue, heuristic={cur_speaker}): \"{seg_text}\"")
            else:
                lines.append(f"[{i}] ({kind}, speaker={cur_speaker}): {seg_text}")

        prompt = (
            f"Story Bible Cast Roster:\n{roster_text}\n\n"
            f"Target dialogue segment indices to attribute: {active_targets}\n"
            f"(Do not re-tag [CONTEXT] lines or non-dialogue lines; ignore {system_id!r} boxes.)\n\n"
            "Chapter Segments:\n" + "\n".join(lines)
        )

        batch: DialogueTagBatch | None = None
        last_exc: Exception | None = None
        attempts = max(0, int(max_chunk_retries)) + 1
        for attempt in range(attempts):
            try:
                if llm_caller is not None:
                    raw_resp = llm_caller(
                        provider=norm_provider,
                        model=resolved_model,
                        system_instruction=system_instruction,
                        prompt=prompt,
                        target_indices=active_targets,
                    )
                else:
                    raw_resp = _invoke_tagger_llm(
                        provider=norm_provider,
                        model=resolved_model,
                        system_instruction=system_instruction,
                        prompt=prompt,
                    )

                if isinstance(raw_resp, DialogueTagBatch):
                    batch = raw_resp
                elif isinstance(raw_resp, dict):
                    batch = DialogueTagBatch.model_validate(raw_resp)
                else:
                    batch = DialogueTagBatch.model_validate_json(str(raw_resp))
                last_exc = None
                break
            except Exception as exc:
                last_exc = exc
                if attempt + 1 < attempts:
                    delay = max(0.0, float(retry_base_delay)) * (2 ** attempt)
                    if delay > 0:
                        time.sleep(min(10.0, delay + random.uniform(0.0, delay * 0.25)))

        if batch is None:
            if strict and last_exc is not None:
                raise last_exc
            print(
                f"Warning: LLM dialogue tagger failed on chunk {start}-{end} ({last_exc}); "
                "keeping heuristic speaker attributions for this chunk.",
                file=sys.stderr,
            )
            continue

        active_set = set(active_targets)
        for tag in batch.tags:
            seg_idx = int(tag.segment_index)
            if seg_idx not in active_set:
                continue
            seg = copied[seg_idx]
            if str(seg.get("kind") or "") != "dialogue":
                continue

            raw_speaker = str(tag.speaker or "").strip()
            if raw_speaker:
                if raw_speaker.lower() == narrator_id.lower():
                    seg["speaker"] = narrator_id
                else:
                    seg["speaker"] = alias_map.get(raw_speaker.lower(), raw_speaker)
            seg["attribution"] = "llm"
            try:
                conf = float(tag.confidence)
            except (TypeError, ValueError):
                conf = 1.0
            seg["confidence"] = round(max(0.0, min(1.0, conf)), 3)
            emotion = str(tag.emotion or "").strip()
            if emotion:
                seg["emotion"] = emotion

    return copied


def _script_cache_fingerprint(
    chapter_text: str,
    characters: list[dict[str, Any]] | None,
    provider: str,
    model: str,
    only_ambiguous: bool,
) -> str:
    """Compute a deterministic SHA-256 fingerprint for LLM-tagged chapter script caching."""
    char_entries: list[dict[str, Any]] = []
    for c in characters or []:
        if not isinstance(c, dict):
            continue
        en_name = str(c.get("en") or "").strip()
        zh_name = str(c.get("zh") or "").strip()
        canonical = en_name or zh_name
        if not canonical:
            continue
        raw_aliases = c.get("aliases")
        aliases = sorted(
            {
                str(a or "").strip()
                for a in (raw_aliases if isinstance(raw_aliases, list) else [])
                if str(a or "").strip()
            }
        )
        char_entries.append(
            {
                "name": canonical,
                "en": en_name,
                "zh": zh_name,
                "aliases": aliases,
                "gender": str(c.get("gender") or "unknown").strip().lower(),
                "role": str(c.get("role") or "").strip(),
            }
        )
    char_entries.sort(key=lambda item: (item["name"].lower(), item["zh"], item["en"]))
    payload = json.dumps(
        {
            "text": chapter_text,
            "chars": char_entries,
            "provider": provider,
            "model": model,
            "only_ambiguous": bool(only_ambiguous),
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def parse_chapter_script_smart(
    chapter_text: str,
    *,
    characters: list[dict[str, Any]] | None = None,
    narrator_id: str = "narrator",
    system_id: str = "system",
    use_llm_tagger: bool = False,
    llm_provider: str = "anthropic",
    llm_model: str | None = None,
    only_ambiguous: bool = False,
    cache_path: Path | None = None,
    strict_llm: bool = False,
    llm_caller: Callable[..., Any] | None = None,
) -> list[dict[str, Any]]:
    """Parse a chapter script via heuristics and optionally refine dialogue via LLM."""
    base_segments: list[dict[str, Any]] = [
        {**seg, "attribution": "heuristic"}
        for seg in parse_chapter_script(
            chapter_text,
            characters=characters,
            narrator_id=narrator_id,
            system_id=system_id,
        )
    ]
    if not use_llm_tagger or not base_segments:
        return base_segments

    norm_provider = str(llm_provider or "anthropic").strip().lower()
    resolved_model = (
        str(llm_model).strip()
        if llm_model is not None and str(llm_model).strip()
        else DEFAULT_TAGGER_MODELS.get(norm_provider, "claude-haiku-5-5")
    )
    fp = _script_cache_fingerprint(
        chapter_text, characters, norm_provider, resolved_model, only_ambiguous
    )

    cache_file = Path(cache_path) if cache_path is not None else None
    if cache_file is not None and cache_file.is_file():
        try:
            cached = json.loads(cache_file.read_text(encoding="utf-8"))
            if (
                isinstance(cached, dict)
                and cached.get("fingerprint") == fp
                and isinstance(cached.get("segments"), list)
            ):
                return [dict(s) for s in cached["segments"] if isinstance(s, dict)]
        except (OSError, json.JSONDecodeError):
            pass

    tagged = tag_dialogue_with_llm(
        base_segments,
        characters=characters,
        provider=norm_provider,
        model=resolved_model,
        narrator_id=narrator_id,
        system_id=system_id,
        only_ambiguous=only_ambiguous,
        strict=strict_llm,
        llm_caller=llm_caller,
    )

    has_dialogue = any(str(s.get("kind") or "") == "dialogue" for s in tagged)
    any_llm_tagged = any(s.get("attribution") == "llm" for s in tagged)
    if cache_file is not None and (any_llm_tagged or not has_dialogue):
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = cache_file.with_name(
            f"{cache_file.name}.tmp.{os.getpid()}.{threading.get_ident()}"
        )
        serialized = json.dumps(
            {
                "fingerprint": fp,
                "provider": norm_provider,
                "model": resolved_model,
                "segments": tagged,
            },
            ensure_ascii=False,
            indent=2,
        ) + "\n"
        try:
            with tmp_path.open("wb") as fh:
                fh.write(serialized.encode("utf-8"))
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_path, cache_file)
        finally:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass

    return tagged


def build_default_voice_cast(
    story_bible: dict[str, Any] | None,
    *,
    backend: str = "edge",
    target_lang: str = "en",
    narrator_voice: str | None = None,
) -> dict[str, Any]:
    """Build a multi-voice cast map matching Story Bible character genders to backend voice pools."""
    pool = dict(VOICE_POOLS.get(backend) or VOICE_POOLS["edge"])
    if backend == "edge" and target_lang in _EDGE_LANG_POOLS:
        pool = dict(_EDGE_LANG_POOLS[target_lang])

    resolved_narrator = (narrator_voice or "").strip() or str(pool["narrator"])
    resolved_system = str(pool["system"])

    male_voices: list[str] = list(pool.get("male") or [resolved_narrator])
    female_voices: list[str] = list(pool.get("female") or [resolved_narrator])
    neutral_voices: list[str] = list(pool.get("neutral") or [resolved_narrator])

    # Avoid picking the exact narrator voice first if other gender voices exist.
    male_candidates = [v for v in male_voices if v != resolved_narrator] or male_voices
    female_candidates = [v for v in female_voices if v != resolved_narrator] or female_voices
    neutral_candidates = [v for v in neutral_voices if v != resolved_narrator] or neutral_voices

    counters = {"male": 0, "female": 0, "neutral": 0}
    cast_characters: dict[str, dict[str, str]] = {}

    raw_chars = story_bible.get("characters", []) if isinstance(story_bible, dict) else []
    if isinstance(raw_chars, list):
        for entry in raw_chars:
            if not isinstance(entry, dict):
                continue
            name = str(entry.get("en") or entry.get("zh") or "").strip()
            if not name or name in cast_characters:
                continue
            raw_gender = str(entry.get("gender") or "unknown").strip().lower()
            if raw_gender == "female":
                bucket = "female"
                choices = female_candidates
            elif raw_gender == "male":
                bucket = "male"
                choices = male_candidates
            else:
                bucket = "neutral"
                choices = neutral_candidates
                raw_gender = "unknown" if raw_gender not in ("neutral", "unknown") else raw_gender

            idx = counters[bucket]
            counters[bucket] += 1
            assigned_voice = choices[idx % len(choices)]
            cast_characters[name] = {
                "voice": assigned_voice,
                "gender": raw_gender,
                "rate": "+0%",
                "pitch": "+0Hz",
            }

    return {
        "backend": backend,
        "target_lang": target_lang,
        "narrator": {
            "voice": resolved_narrator,
            "rate": "+0%",
            "pitch": "+0Hz",
        },
        "system": {
            "voice": resolved_system,
            "rate": "+5%",
            "pitch": "-2Hz",
        },
        "characters": cast_characters,
    }


def load_voice_cast(book_dir: Path) -> dict[str, Any] | None:
    """Load `voice_cast.json` from `book_dir` if present and valid."""
    cast_path = Path(book_dir) / "voice_cast.json"
    if not cast_path.is_file():
        return None
    try:
        data = json.loads(cast_path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    except (OSError, json.JSONDecodeError):
        return None
    return None


def save_voice_cast(book_dir: Path, cast: dict[str, Any]) -> Path:
    """Atomically save `cast` to `book_dir/voice_cast.json`."""
    book_path = Path(book_dir)
    book_path.mkdir(parents=True, exist_ok=True)
    cast_path = book_path / "voice_cast.json"
    tmp_path = cast_path.with_name(
        f"{cast_path.name}.tmp.{os.getpid()}.{threading.get_ident()}"
    )
    serialized = json.dumps(cast, ensure_ascii=False, indent=2) + "\n"
    try:
        with tmp_path.open("wb") as fh:
            fh.write(serialized.encode("utf-8"))
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, cast_path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
    return cast_path


def _output_codec_args(out_path: Path) -> list[str]:
    """Return FFmpeg audio codec arguments appropriate for `out_path` suffix."""
    ext = out_path.suffix.lower()
    if ext == ".wav":
        return ["-c:a", "pcm_s16le", "-f", "wav"]
    if ext in (".m4a", ".m4b", ".mp4"):
        return ["-c:a", "aac", "-b:a", "128k", "-f", "mp4"]
    return ["-c:a", "libmp3lame", "-b:a", "128k", "-f", "mp3"]


def build_ambient_mix_command(
    ffmpeg_path: str,
    voice_audio: Path,
    out_path: Path,
    *,
    ambient_audio: Path | None = None,
    ambient_volume: float = 0.12,
    intro_chime: bool = False,
    fade_seconds: float = 1.5,
) -> list[str]:
    """Construct the FFmpeg command to mix looping ambient audio and/or prepend an intro chime."""
    vol = max(0.0, min(2.0, float(ambient_volume)))
    fade = max(0.0, float(fade_seconds))
    cmd: list[str] = [ffmpeg_path, "-y"]

    if ambient_audio is not None and intro_chime:
        cmd.extend(
            [
                "-i",
                str(voice_audio),
                "-stream_loop",
                "-1",
                "-i",
                str(ambient_audio),
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=528:duration=0.35",
            ]
        )
        filter_complex = (
            "[2:a]volume=0.25,afade=t=in:st=0:d=0.04,afade=t=out:st=0.20:d=0.15,"
            "aresample=44100,aformat=channel_layouts=stereo[chime];"
            "[0:a]aresample=44100,aformat=channel_layouts=stereo[voice];"
            "[chime][voice]concat=n=2:v=0:a=1[voiced];"
            f"[1:a]volume={vol},afade=t=in:st=0:d={fade},"
            "aresample=44100,aformat=channel_layouts=stereo[amb];"
            "[voiced][amb]amix=inputs=2:duration=first:dropout_transition=2:normalize=0[out]"
        )
        cmd.extend(["-filter_complex", filter_complex, "-map", "[out]"])
    elif ambient_audio is not None:
        cmd.extend(
            [
                "-i",
                str(voice_audio),
                "-stream_loop",
                "-1",
                "-i",
                str(ambient_audio),
            ]
        )
        filter_complex = (
            "[0:a]aresample=44100,aformat=channel_layouts=stereo[voice];"
            f"[1:a]volume={vol},afade=t=in:st=0:d={fade},"
            "aresample=44100,aformat=channel_layouts=stereo[amb];"
            "[voice][amb]amix=inputs=2:duration=first:dropout_transition=2:normalize=0[out]"
        )
        cmd.extend(["-filter_complex", filter_complex, "-map", "[out]"])
    elif intro_chime:
        cmd.extend(
            [
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=528:duration=0.35",
                "-i",
                str(voice_audio),
            ]
        )
        filter_complex = (
            "[0:a]volume=0.25,afade=t=in:st=0:d=0.04,afade=t=out:st=0.20:d=0.15,"
            "aresample=44100,aformat=channel_layouts=stereo[chime];"
            "[1:a]aresample=44100,aformat=channel_layouts=stereo[voice];"
            "[chime][voice]concat=n=2:v=0:a=1[out]"
        )
        cmd.extend(["-filter_complex", filter_complex, "-map", "[out]"])
    else:
        cmd.extend(["-i", str(voice_audio), "-vn"])

    cmd.extend(_output_codec_args(out_path))
    cmd.append(str(out_path))
    return cmd


def mix_ambient_audio(
    voice_audio: Path,
    out_path: Path,
    *,
    ambient_audio: Path | None = None,
    ambient_volume: float = 0.12,
    intro_chime: bool = False,
    fade_seconds: float = 1.5,
    ffmpeg_path: str | None = None,
    timeout: int | float = 300,
) -> Path:
    """Apply optional ambient background loop and/or intro chime to `voice_audio`."""
    voice_path = Path(voice_audio)
    if not voice_path.is_file():
        raise FileNotFoundError(f"Voice audio file not found: {voice_path}")
    if ambient_audio is not None and not Path(ambient_audio).is_file():
        raise FileNotFoundError(f"Ambient audio file not found: {ambient_audio}")

    out_file = Path(out_path)
    out_file.parent.mkdir(parents=True, exist_ok=True)

    if ambient_audio is None and not intro_chime:
        if voice_path.resolve() != out_file.resolve():
            shutil.copy2(voice_path, out_file)
        return out_file

    resolved_ffmpeg = ffmpeg_path
    if not resolved_ffmpeg:
        try:
            from audiobook import find_ffmpeg

            resolved_ffmpeg = find_ffmpeg()
        except Exception:
            resolved_ffmpeg = shutil.which("ffmpeg")
    if not resolved_ffmpeg:
        raise RuntimeError("ffmpeg is required for ambient audio mixing or intro chime.")

    suffix = out_file.suffix or ".mp3"
    tmp_out = out_file.with_name(
        f"{out_file.stem}.tmp.{os.getpid()}.{threading.get_ident()}{suffix}"
    )
    try:
        cmd = build_ambient_mix_command(
            resolved_ffmpeg,
            voice_path,
            tmp_out,
            ambient_audio=Path(ambient_audio) if ambient_audio is not None else None,
            ambient_volume=ambient_volume,
            intro_chime=intro_chime,
            fade_seconds=fade_seconds,
        )
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                check=False,
                **app_paths.subprocess_no_window_kwargs(),
            )
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(
                f"ffmpeg timed out after {timeout}s during ambient audio mixing."
            ) from exc
        if proc.returncode != 0 or not tmp_out.is_file():
            stderr_tail = (proc.stderr or proc.stdout or "").strip()[-800:]
            raise RuntimeError(
                f"ffmpeg failed during ambient audio mixing (exit {proc.returncode}): {stderr_tail}"
            )
        app_paths.replace_file_with_retry(tmp_out, out_file)
        return out_file
    finally:
        if tmp_out.exists():
            try:
                tmp_out.unlink()
            except OSError:
                pass
