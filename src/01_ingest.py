"""Pre-flight cleaning, corruption checking, chapter splitting, and slicing for raw novel .txt files."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

_SRC_DIR = str(Path(__file__).resolve().parent)
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)
import lang_profiles

_ZH_PROFILE = lang_profiles.get_language_profile("zh")
HANZI_RE = _ZH_PROFILE.source_char_re
MAX_STRAY_FFFD = 5

CHAPTER_HEADER_RE = _ZH_PROFILE.chapter_header_re

AD_LINE_PATTERNS = list(_ZH_PROFILE.ad_patterns)

AUTHOR_BEGGING_PATTERNS = list(_ZH_PROFILE.author_begging_patterns)

TRAILING_PROMO_PATTERNS = list(_ZH_PROFILE.trailing_promo_patterns)

AUTHOR_NOTE_HEADER_RE = _ZH_PROFILE.author_note_header_re

QUOTED_SEGMENT_RE = re.compile(r"[“「『\"][^”」』\"]+[”」』\"]")
MD_HEADING_PREFIX_RE = re.compile(r"^#{1,6}[ \t]+")

_COMMON_KO_SYLLABLES = frozenset("다이은는가을를의에고하서로지어한그있것수보")
_COMMON_ZH_CHARS = frozenset(
    "的一是不了我在人有他这中大为上个国以要她出时也得里后自之這為國裡後，。"
)
_RU_VOWELS = frozenset("аеиоуыэюяёАЕИОУЫЭЮЯЁ")
_CP1251_ALLOWED_PUNCT = frozenset("«»—–…“”‘’№")
_CP1256_ALLOWED_PUNCT = frozenset("«»—–…“”‘’،؛؟")
_ALL_LATIN_STOPWORDS: frozenset[str] = frozenset().union(
    *lang_profiles._LATIN_STOPWORDS.values()
)
_CYRILLIC_MIDWORD_UPPER_RE = re.compile(r"[\u0430-\u044f\u0451][\u0410-\u042f\u0401]")

DEFAULT_MIN_CHAPTER_CHARS = 50
NON_CJK_MIN_CHAPTER_CHARS = 200
_CJK_LANG_CODES = frozenset({"zh", "ja", "ko"})


def get_default_min_chapter_chars(source_lang: str = "zh") -> int:
    """Return script-scaled default minimum source-char threshold to filter TOC stubs."""
    normalized = lang_profiles.normalize_source_lang(source_lang)
    if normalized in ("auto", *_CJK_LANG_CODES):
        return DEFAULT_MIN_CHAPTER_CHARS
    return NON_CJK_MIN_CHAPTER_CHARS


def build_parser() -> argparse.ArgumentParser:
    """Create and configure the CLI argument parser."""
    parser = argparse.ArgumentParser(
        description="Pre-flight clean, validate, split, and slice raw novel .txt files (ZH/JA/KO)."
    )
    parser.add_argument(
        "raw_file",
        type=Path,
        help="Path to raw novel .txt file.",
    )
    parser.add_argument(
        "--slice",
        default="1-15,500-510",
        help='Comma-separated 1-based chapter indices or ranges, or "all" (default: "1-15,500-510").',
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=Path("work/chapters.json"),
        help='Output UTF-8 JSON path (default: "work/chapters.json").',
    )
    parser.add_argument(
        "--source-lang",
        type=lang_profiles.normalize_source_lang,
        choices=["auto", *lang_profiles.SUPPORTED_SOURCE_LANGS],
        default="auto",
        help='Source novel language: "auto" (default) or any supported source code.',
    )
    return parser


def _score_auto_decoded_text(encoding: str, text: str) -> float:
    """Score non-UTF-8 candidate decodings across CJK, Cyrillic, Arabic, and European Latin."""
    sample = text[:8000]
    fw_kana = sum(1 for ch in sample if "\u3040" <= ch <= "\u30ff")
    hw_kana = sum(1 for ch in sample if "\uff66" <= ch <= "\uff9f")
    hangul = sum(1 for ch in sample if "\uac00" <= ch <= "\ud7af")
    han = sum(1 for ch in sample if "\u4e00" <= ch <= "\u9fff")
    cjk_total = fw_kana + hw_kana + hangul + han

    cyrillic_upper = sum(
        1 for ch in sample if ("\u0410" <= ch <= "\u042f") or ch == "\u0401"
    )
    cyrillic_lower = sum(
        1 for ch in sample if ("\u0430" <= ch <= "\u044f") or ch == "\u0451"
    )
    cyrillic = sum(1 for ch in sample if "\u0400" <= ch <= "\u04ff")
    arabic = sum(1 for ch in sample if "\u0600" <= ch <= "\u06ff")
    ascii_alpha = sum(1 for ch in sample if ("A" <= ch <= "Z") or ("a" <= ch <= "z"))
    latin_ext = sum(
        1
        for ch in sample
        if ("\u00c0" <= ch <= "\u00d6")
        or ("\u00d8" <= ch <= "\u00f6")
        or ("\u00f8" <= ch <= "\u024f")
    )
    c1_ctrl = sum(1 for ch in sample if "\x80" <= ch <= "\x9f")
    non_ws = sum(1 for ch in sample if not ch.isspace())
    total_letters = cjk_total + cyrillic + arabic + ascii_alpha + latin_ext

    if encoding in ("cp932", "shift_jis", "euc_jp"):
        if cjk_total == 0 or (cjk_total / max(1, total_letters)) < 0.20:
            return -1.0
        if hw_kana > fw_kana or (fw_kana / cjk_total) < 0.12:
            return -1.0
        return 1.0 + (fw_kana / cjk_total)

    if encoding in ("cp949", "euc_kr"):
        if cjk_total == 0 or (cjk_total / max(1, total_letters)) < 0.20:
            return -1.0
        ko_common = sum(1 for ch in sample if ch in _COMMON_KO_SYLLABLES)
        hangul_ratio = hangul / cjk_total
        if hangul_ratio < 0.15:
            return -1.0
        if hangul_ratio < 0.85 and (ko_common / max(1, hangul)) < 0.08:
            return -1.0
        return 1.0 + hangul_ratio + (ko_common / max(1, hangul))

    if encoding in ("gb18030", "big5"):
        if cjk_total == 0:
            return -1.0
        han_share = han / max(1, total_letters)
        if han_share < 0.25:
            return -1.0
        zh_common_ratio = sum(1 for ch in sample if ch in _COMMON_ZH_CHARS) / max(
            1, han
        )
        return (
            (han / cjk_total) * han_share
            - (hw_kana / cjk_total)
            + min(0.5, zh_common_ratio * 2.0)
        )

    if encoding == "cp1251":
        if cyrillic < 4 or (cyrillic / max(1, total_letters)) < 0.50:
            return -1.0
        cyrillic_cased = cyrillic_lower + cyrillic_upper
        if (cyrillic_cased / max(1, cyrillic)) < 0.80:
            return -1.0
        weird_symbols = sum(
            1
            for ch in sample
            if ord(ch) >= 0x80
            and not ("\u0400" <= ch <= "\u04ff")
            and ch not in _CP1251_ALLOWED_PUNCT
        )
        if (weird_symbols / max(1, non_ws)) > 0.08:
            return -1.0
        lower_ratio = cyrillic_lower / max(1, cyrillic_cased)
        midword_upper = len(_CYRILLIC_MIDWORD_UPPER_RE.findall(sample))
        if cyrillic_cased >= 12 and (
            lower_ratio < 0.55 or (midword_upper / max(1, cyrillic_cased)) > 0.05
        ):
            return -1.0
        if cyrillic_cased >= 20:
            ru_vowels = sum(1 for ch in sample if ch in _RU_VOWELS)
            if (ru_vowels / cyrillic_cased) < 0.20:
                return -1.0
        return 1.0 + (cyrillic / max(1, non_ws)) + (0.3 * lower_ratio)

    if encoding == "cp1256":
        if arabic < 4 or (arabic / max(1, total_letters)) < 0.50:
            return -1.0
        if (latin_ext / max(1, arabic + latin_ext)) > 0.05:
            return -1.0
        weird_symbols = sum(
            1
            for ch in sample
            if ord(ch) >= 0x80
            and not ("\u0600" <= ch <= "\u06ff")
            and ch not in _CP1256_ALLOWED_PUNCT
        )
        if (weird_symbols / max(1, non_ws)) > 0.06:
            return -1.0
        if non_ws >= 40 and (sample.count(" ") / max(1, len(sample))) < 0.05:
            return -1.0
        return 1.0 + (arabic / max(1, non_ws))

    if encoding in ("cp1252", "latin-1"):
        latin_total = ascii_alpha + latin_ext
        if latin_total < 4:
            return -1.0
        ascii_share = ascii_alpha / max(1, latin_total)
        if ascii_share < 0.50 or (latin_total / max(1, non_ws)) < 0.45:
            return -1.0
        words = [w.lower() for w in lang_profiles._LATIN_WORD_RE.findall(sample)]
        stop_hits = sum(1 for w in words if w in _ALL_LATIN_STOPWORDS)
        stop_ratio = stop_hits / max(1, len(words))
        enc_bonus = 0.05 if encoding == "cp1252" else 0.0
        if c1_ctrl > 0:
            enc_bonus -= 0.5
        return 1.0 + (0.5 * ascii_share) + min(0.5, stop_ratio * 2.0) + enc_bonus

    return 0.0


def decode_raw_bytes(data: bytes, source_lang: str = "auto") -> tuple[str, str]:
    """Decode raw bytes using UTF-16 BOM / UTF-8-SIG first, then language-appropriate encodings."""
    normalized_lang = lang_profiles.normalize_source_lang(source_lang)

    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            return data.decode("utf-16"), "utf-16"
        except UnicodeDecodeError:
            pass

    try:
        return data.decode("utf-8-sig"), "utf-8-sig"
    except UnicodeDecodeError:
        pass

    if normalized_lang != "auto":
        profile = lang_profiles.get_language_profile(normalized_lang)
        non_utf8_encs = [
            enc for enc in profile.encodings if enc not in ("utf-8-sig", "utf-8")
        ]
        for enc in non_utf8_encs:
            try:
                return data.decode(enc), enc
            except UnicodeDecodeError:
                continue
        fallback_enc = non_utf8_encs[0] if non_utf8_encs else "gb18030"
        return data.decode(fallback_enc, errors="replace"), f"{fallback_enc} (replace)"

    best_score = -1.0
    best_result: tuple[str, str] | None = None
    for enc in (
        "gb18030",
        "cp932",
        "cp949",
        "big5",
        "euc_jp",
        "euc_kr",
        "cp1251",
        "cp1256",
        "cp1252",
        "latin-1",
    ):
        try:
            decoded = data.decode(enc)
        except UnicodeDecodeError:
            continue
        score = _score_auto_decoded_text(enc, decoded)
        if best_result is None or score > best_score:
            best_score = score
            best_result = (decoded, enc)

    if best_result is not None:
        return best_result

    return data.decode("gb18030", errors="replace"), "gb18030 (replace)"


def scan_corruption(text: str) -> tuple[int, int]:
    """Count U+FFFD replacement chars and PUA glyphs (U+E000-U+F8FF)."""
    fffd_count = text.count("\ufffd")
    pua_count = sum(1 for ch in text if 0xE000 <= ord(ch) <= 0xF8FF)
    return fffd_count, pua_count


def count_hanzi(text: str) -> int:
    """Count CJK Unified Ideographs (including Extension A) in text."""
    return len(HANZI_RE.findall(text))


def _collapse_blank_lines(lines: list[str]) -> str:
    """Trim leading/trailing blank lines and collapse 3+ consecutive newlines to 2."""
    trimmed = "\n".join(lines).strip("\n")
    return re.sub(r"\n{3,}", "\n\n", trimmed)


def _resolve_profile(text: str, source_lang: str) -> lang_profiles.LanguageProfile:
    """Resolve explicit or auto-detected LanguageProfile for text."""
    normalized = lang_profiles.normalize_source_lang(source_lang)
    code = lang_profiles.detect_source_language(text) if normalized == "auto" else normalized
    return lang_profiles.get_language_profile(code)


def _is_dialogue_line(
    line: str,
    *,
    author_note_header_re: re.Pattern[str] = AUTHOR_NOTE_HEADER_RE,
    author_begging_patterns: tuple[re.Pattern[str], ...] | list[re.Pattern[str]] = AUTHOR_BEGGING_PATTERNS,
) -> bool:
    """Return True when a line represents character dialogue rather than an author note."""
    stripped = line.strip()
    if not stripped:
        return False
    if stripped[0] in ("“", "「", "『", '"'):
        return True

    quoted_spans = [m.span() for m in QUOTED_SEGMENT_RE.finditer(stripped)]
    if not quoted_spans:
        return False

    for pattern in author_begging_patterns:
        for match in pattern.finditer(stripped):
            if any(start <= match.start() and match.end() <= end for start, end in quoted_spans):
                return True
    match = author_note_header_re.match(stripped)
    if match and any(start <= match.start() and match.end() <= end for start, end in quoted_spans):
        return True
    return False


def _is_author_note_line(
    line: str,
    *,
    chapter_header_re: re.Pattern[str] = CHAPTER_HEADER_RE,
    author_note_header_re: re.Pattern[str] = AUTHOR_NOTE_HEADER_RE,
    author_begging_patterns: tuple[re.Pattern[str], ...] | list[re.Pattern[str]] = AUTHOR_BEGGING_PATTERNS,
) -> bool:
    """Return True if a non-dialogue line is an author PS or ticket/reward begging line."""
    stripped = line.strip()
    if not stripped:
        return False
    if _is_dialogue_line(
        stripped,
        author_note_header_re=author_note_header_re,
        author_begging_patterns=author_begging_patterns,
    ):
        return False
    if author_note_header_re.match(stripped):
        return True
    if len(stripped) <= 100 and chapter_header_re.match(stripped):
        return False
    return any(pattern.search(stripped) for pattern in author_begging_patterns)


def _is_trailing_promo_line(
    line: str,
    *,
    chapter_header_re: re.Pattern[str] = CHAPTER_HEADER_RE,
    trailing_promo_patterns: tuple[re.Pattern[str], ...] | list[re.Pattern[str]] = TRAILING_PROMO_PATTERNS,
) -> bool:
    """Return True if a non-dialogue trailing line contains social/merch/promo keywords."""
    stripped = line.strip()
    if not stripped:
        return False
    if len(stripped) <= 100 and chapter_header_re.match(stripped):
        return False
    if stripped[0] in ("“", "「", "『", '"'):
        return False
    unquoted = QUOTED_SEGMENT_RE.sub("", stripped)
    return any(pattern.search(unquoted) for pattern in trailing_promo_patterns)


def strip_author_notes(text: str, source_lang: str = "zh") -> str:
    """Strip end-of-chapter begging/PS lines and trailing promo notes without touching dialogue."""
    profile = _resolve_profile(text, source_lang)
    chapter_header_re = CHAPTER_HEADER_RE if profile.code == "zh" else profile.chapter_header_re
    author_note_header_re = (
        AUTHOR_NOTE_HEADER_RE if profile.code == "zh" else profile.author_note_header_re
    )
    author_begging_patterns = (
        AUTHOR_BEGGING_PATTERNS if profile.code == "zh" else profile.author_begging_patterns
    )
    trailing_promo_patterns = (
        TRAILING_PROMO_PATTERNS if profile.code == "zh" else profile.trailing_promo_patterns
    )

    lines = text.split("\n")
    kept_lines: list[str] = []
    i = 0
    total = len(lines)

    while i < total:
        line = lines[i]
        stripped = line.strip()

        if (
            stripped
            and not _is_dialogue_line(
                stripped,
                author_note_header_re=author_note_header_re,
                author_begging_patterns=author_begging_patterns,
            )
            and author_note_header_re.match(stripped)
        ):
            # Look ahead to the next chapter header or EOF; if <= 4 non-empty non-dialogue
            # lines follow, treat the whole trailing block as an author's note.
            lookahead = i + 1
            non_empty_following = 0
            all_non_dialogue = True
            while lookahead < total:
                next_stripped = lines[lookahead].strip()
                if (
                    next_stripped
                    and len(next_stripped) <= 100
                    and chapter_header_re.match(next_stripped)
                    and not author_note_header_re.match(next_stripped)
                ):
                    break
                if next_stripped:
                    if _is_dialogue_line(
                        next_stripped,
                        author_note_header_re=author_note_header_re,
                        author_begging_patterns=author_begging_patterns,
                    ):
                        all_non_dialogue = False
                        break
                    non_empty_following += 1
                    if non_empty_following > 4:
                        break
                lookahead += 1

            if all_non_dialogue and non_empty_following <= 4:
                i = lookahead
                continue
            i += 1
            continue

        if _is_author_note_line(
            line,
            chapter_header_re=chapter_header_re,
            author_note_header_re=author_note_header_re,
            author_begging_patterns=author_begging_patterns,
        ):
            i += 1
            continue

        kept_lines.append(line)
        i += 1

    # Second pass: strip modern social/merch/adaptation promos ONLY in the final 3
    # non-empty non-dialogue paragraphs/lines of each chapter.
    sections: list[tuple[str | None, list[str]]] = []
    current_header: str | None = None
    current_body: list[str] = []
    for ln in kept_lines:
        stripped = ln.strip()
        if stripped and len(stripped) <= 100 and chapter_header_re.match(stripped):
            if current_header is not None or current_body:
                sections.append((current_header, current_body))
            current_header = ln
            current_body = []
        else:
            current_body.append(ln)
    if current_header is not None or current_body:
        sections.append((current_header, current_body))

    final_lines: list[str] = []
    for header, body in sections:
        if header is not None:
            final_lines.append(header)
        non_empty_idx = [idx for idx, ln in enumerate(body) if ln.strip()]
        tail_set = set(non_empty_idx[-3:])
        for idx, ln in enumerate(body):
            if idx in tail_set and _is_trailing_promo_line(
                ln,
                chapter_header_re=chapter_header_re,
                trailing_promo_patterns=trailing_promo_patterns,
            ):
                continue
            final_lines.append(ln)

    return _collapse_blank_lines(final_lines)


def clean_text(text: str, source_lang: str = "zh") -> str:
    """Normalize line endings to LF and strip common mirror-site ad and author-note lines."""
    profile = _resolve_profile(text, source_lang)
    ad_patterns = AD_LINE_PATTERNS if profile.code == "zh" else profile.ad_patterns
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    kept_lines: list[str] = []
    for line in normalized.split("\n"):
        if any(pattern.search(line) for pattern in ad_patterns):
            continue
        kept_lines.append(line.rstrip(" \t"))
    return strip_author_notes(_collapse_blank_lines(kept_lines), source_lang=profile.code)


def split_chapters(
    text: str, min_hanzi: int | None = None, source_lang: str = "zh"
) -> list[dict[str, int | str]]:
    """Split cleaned text into chapters, skipping preamble and TOC stubs below min_hanzi."""
    profile = _resolve_profile(text, source_lang)
    effective_min_chars = (
        get_default_min_chapter_chars(profile.code)
        if min_hanzi is None
        else int(min_hanzi)
    )
    chapter_header_re = CHAPTER_HEADER_RE if profile.code == "zh" else profile.chapter_header_re
    sections: list[tuple[str, list[str]]] = []
    current_title: str | None = None
    current_lines: list[str] = []

    for line in text.split("\n"):
        stripped = line.strip()
        if stripped and len(stripped) <= 100 and chapter_header_re.match(stripped):
            if current_title is not None:
                sections.append((current_title, current_lines))
            current_title = MD_HEADING_PREFIX_RE.sub("", stripped).strip()
            current_lines = []
        elif current_title is not None:
            current_lines.append(line)

    if current_title is not None:
        sections.append((current_title, current_lines))

    chapters: list[dict[str, int | str]] = []
    for title, body_lines in sections:
        body_text = _collapse_blank_lines(body_lines)
        source_char_count = (
            count_hanzi(body_text)
            if profile.code == "zh"
            else lang_profiles.count_source_chars(body_text, profile.code)
        )
        if source_char_count < effective_min_chars:
            continue
        chapters.append(
            {
                "index": len(chapters) + 1,
                "title": title,
                "text": body_text,
                "hanzi_count": source_char_count,
                "source_char_count": source_char_count,
                "source_lang": profile.code,
            }
        )

    return chapters


def detect_repeated_boilerplate(
    chapters: list[dict],
    *,
    min_chapters: int = 3,
    max_line_len: int = 160,
    max_results: int = 25,
) -> list[dict]:
    """Find short non-dialogue lines repeating across multiple chapters for user review."""
    total = len(chapters)
    if total < 2:
        return []

    effective_min = 2 if total <= 4 else max(2, int(min_chapters))
    line_chapters: dict[str, list[int]] = {}
    seen_in_chapter: dict[str, set[int]] = {}

    for pos, ch in enumerate(chapters, start=1):
        if not isinstance(ch, dict):
            continue
        ch_idx = int(ch.get("index") or pos)
        text = str(ch.get("text") or "")
        if not text:
            continue
        for raw_line in text.splitlines():
            stripped = raw_line.strip()
            if len(stripped) < 4 or len(stripped) > max_line_len:
                continue
            if stripped[0] in ('"', "“", "‘", "「", "『"):
                continue
            seen = seen_in_chapter.setdefault(stripped, set())
            if ch_idx in seen:
                continue
            seen.add(ch_idx)
            line_chapters.setdefault(stripped, []).append(ch_idx)

    candidates: list[dict] = []
    for line, ch_indices in line_chapters.items():
        count = len(ch_indices)
        pct = (count / total) * 100.0
        if count < effective_min:
            continue
        if total >= 5 and pct < 30.0 and count < 5:
            continue
        candidates.append(
            {
                "line": line,
                "chapter_count": count,
                "total_chapters": total,
                "chapter_pct": round(pct, 1),
                "sample_chapters": ch_indices[:5],
            }
        )

    candidates.sort(key=lambda item: (-int(item["chapter_count"]), len(str(item["line"])), str(item["line"])))
    return candidates[: max(1, int(max_results))]


def remove_selected_boilerplate_lines(
    chapters: list[dict],
    selected_lines: list[str],
) -> tuple[list[dict], dict[str, int]]:
    """Remove only lines explicitly selected by the user from ingested `chapters`."""
    targets = {str(line).strip() for line in (selected_lines or []) if str(line).strip()}
    if not targets:
        return chapters, {"removed_occurrences": 0, "chapters_modified": 0, "selected_patterns": 0}

    removed_occurrences = 0
    chapters_modified = 0
    updated: list[dict] = []

    for ch in chapters:
        if not isinstance(ch, dict):
            updated.append(ch)
            continue
        copy_ch = dict(ch)
        raw_text = str(copy_ch.get("text") or "")
        lines = raw_text.splitlines()
        kept: list[str] = []
        removed_here = 0
        for raw_line in lines:
            if raw_line.strip() in targets:
                removed_here += 1
            else:
                kept.append(raw_line)

        if removed_here > 0:
            cleaned_text = _collapse_blank_lines(kept)
            copy_ch["text"] = cleaned_text
            lang_code = str(copy_ch.get("source_lang") or "zh")
            char_count = (
                count_hanzi(cleaned_text)
                if lang_code == "zh"
                else lang_profiles.count_source_chars(cleaned_text, lang_code)
            )
            copy_ch["hanzi_count"] = char_count
            copy_ch["source_char_count"] = char_count
            removed_occurrences += removed_here
            chapters_modified += 1
        updated.append(copy_ch)

    return updated, {
        "removed_occurrences": removed_occurrences,
        "chapters_modified": chapters_modified,
        "selected_patterns": len(targets),
    }


def parse_slice_spec(spec: str, total: int) -> set[int]:
    """Parse a slice specification like '1-15,500-510' or 'all' into 1-based chapter indices."""
    stripped_spec = spec.strip()
    if not stripped_spec:
        raise ValueError("Slice specification cannot be empty.")

    if stripped_spec.lower() == "all":
        return set(range(1, total + 1))

    selected: set[int] = set()
    for raw_token in stripped_spec.split(","):
        token = raw_token.strip()
        if not token:
            raise ValueError(f"Empty token in slice specification: {spec!r}")

        if "-" in token:
            parts = token.split("-")
            if len(parts) != 2 or not parts[0].strip().isdigit() or not parts[1].strip().isdigit():
                raise ValueError(f"Invalid range token in slice specification: {token!r}")
            start = int(parts[0].strip())
            end = int(parts[1].strip())
            if start < 1 or start > end:
                raise ValueError(f"Invalid range bounds in slice specification: {token!r}")
            if start <= total:
                selected.update(range(start, min(end, total) + 1))
        else:
            if not token.isdigit():
                raise ValueError(f"Invalid index token in slice specification: {token!r}")
            idx = int(token)
            if idx < 1:
                raise ValueError(f"Chapter index must be >= 1: {token!r}")
            if idx <= total:
                selected.add(idx)

    return selected


def main(argv: list[str] | None = None) -> int:
    """CLI entry point for raw Chinese novel ingestion."""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8")

    parser = build_parser()
    args = parser.parse_args(argv)

    raw_file: Path = args.raw_file
    if not raw_file.is_file():
        print(f"FAIL: Input file not found: {raw_file}", file=sys.stderr)
        return 1

    data = raw_file.read_bytes()
    text, encoding = decode_raw_bytes(data, source_lang=args.source_lang)

    fffd_count, pua_count = scan_corruption(text)
    if pua_count > 0 or fffd_count > MAX_STRAY_FFFD:
        print(
            f"FAIL: Corrupted/obfuscated characters detected in {raw_file} "
            f"(U+FFFD: {fffd_count}, PUA U+E000-U+F8FF: {pua_count})"
        )
        return 1
    if fffd_count > 0:
        text = text.replace("\ufffd", "")
        print(
            f"WARNING: Stripped {fffd_count} stray U+FFFD character(s) from {raw_file}"
        )

    resolved_lang = (
        args.source_lang
        if args.source_lang != "auto"
        else lang_profiles.detect_source_language(text)
    )
    cleaned = clean_text(text, source_lang=resolved_lang)
    chapters = split_chapters(cleaned, source_lang=resolved_lang)
    total_chapters = len(chapters)
    if total_chapters == 0:
        min_req = get_default_min_chapter_chars(resolved_lang)
        print(f"FAIL: No valid chapters (>={min_req} source chars) found in {raw_file}")
        return 1

    try:
        selected_indices = parse_slice_spec(args.slice, total_chapters)
    except ValueError as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1

    sliced = [ch for ch in chapters if ch["index"] in selected_indices]
    if not sliced:
        print(
            f"FAIL: No chapters matched slice {args.slice!r} "
            f"out of {total_chapters} total chapters in {raw_file}"
        )
        return 1

    out_path: Path = args.out
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(sliced, ensure_ascii=False, indent=2) + "\n")

    print(
        f"PASS: {raw_file} (encoding={encoding}, source_lang={resolved_lang}) | "
        f"total_chapters={total_chapters} | sliced={len(sliced)} | out={out_path}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
