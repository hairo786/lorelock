"""Reusable post-run quality auditor CLI for translated LoreLock JSON outputs."""

from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

_SRC_DIR = str(Path(__file__).resolve().parent)
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)
import lang_profiles
import qa_utils

COMPLETENESS_MIN_RATIO = qa_utils.COMPLETENESS_MIN_RATIO
COMPLETENESS_SHORT_MIN_RATIO = qa_utils.COMPLETENESS_SHORT_MIN_RATIO
COMPLETENESS_SEVERE_RATIO = qa_utils.COMPLETENESS_SEVERE_RATIO
AUDIT_OVERRIDES_FILENAME = "_audit_overrides.json"

HANZI_RE = qa_utils.HANZI_RE
WORD_RE = qa_utils.WORD_RE
VALID_HEADER_RE = qa_utils.VALID_CHAPTER_HEADER_RE

TRAILING_PROMO_PATTERNS = [
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"\bauthor(?:['’]s)? note\s*:",
        r"\bp\.s\.\s*:",
        r"\bweibo\b",
        r"\bdouyin\b",
        r"\bwechat\b",
        r"\blivestream\b",
        r"\bgiveaway\b",
        r"\bmerchandise\b",
        r"\bmonthly tickets?\b",
        r"\brecommendation tickets?\b",
        r"\bpower stones?\b",
        r"\bbirthday bonus\b",
        r"\bask for votes\b",
        r"\bleave notice\b",
    )
]

LITERAL_IDIOM_PATTERNS = [
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"\bknow whether to laugh or cry\b",
        r"\bsucked in a breath of cold air\b",
        r"\bblack lines\b.{0,30}\bforehead\b",
        r"\bfrog at the bottom of a well\b",
        r"\bpeople mountain people sea\b",
        r"\ba group of crows flew\b",
    )
]


def build_parser() -> argparse.ArgumentParser:
    """Create and configure the CLI argument parser."""
    parser = argparse.ArgumentParser(
        description="Audit translated.json outputs for completeness, headers, refusals, meta-chatter, truncation, formatting, and term drift."
    )
    parser.add_argument(
        "--in-json",
        type=Path,
        required=True,
        help="Path to translated JSON output (e.g. work/translated.json).",
    )
    parser.add_argument(
        "--chapters",
        type=Path,
        default=None,
        help="Optional raw chapters JSON path for paragraph-parity checks and side-by-side sampling.",
    )
    parser.add_argument(
        "--bible",
        type=Path,
        default=None,
        help="Optional Story Bible JSON path for high-frequency locked-term drift scanning.",
    )
    parser.add_argument(
        "--sample",
        type=str,
        default=None,
        help="Optional comma-separated chapter indices (e.g. 1,500) to print compact excerpts.",
    )
    parser.add_argument(
        "--fail-on-critical",
        action="store_true",
        default=False,
        help="Exit with code 1 if any critical defect exists (source char leak, refusal, meta-chatter, missing header, low ratio, paragraph deficit, truncated ending).",
    )
    parser.add_argument(
        "--source-lang",
        type=lang_profiles.normalize_source_lang,
        choices=["auto", *lang_profiles.SUPPORTED_SOURCE_LANGS],
        default="auto",
        help='Source novel language: "auto" (default) or any supported source code.',
    )
    parser.add_argument(
        "--target-lang",
        type=lang_profiles.normalize_target_lang,
        choices=list(lang_profiles.SUPPORTED_TARGET_LANGS),
        default=None,
        help="Optional target translation language override (defaults to translated.json metadata or 'en').",
    )
    return parser


def _split_paragraphs(text: str) -> list[str]:
    return qa_utils.split_paragraphs(text)


def _parse_sample_indices(spec: str | None) -> list[int]:
    if not spec or not spec.strip():
        return []
    indices: list[int] = []
    for token in spec.split(","):
        cleaned = token.strip()
        if not cleaned:
            continue
        if not cleaned.isdigit():
            raise ValueError(f"Invalid --sample chapter index: {cleaned!r}")
        indices.append(int(cleaned))
    return indices


def _compute_ratio(
    chapter_record: dict[str, Any], *, target_lang: str | None = None
) -> float:
    if (
        "completeness_ratio" in chapter_record
        and chapter_record["completeness_ratio"] is not None
    ):
        return float(chapter_record["completeness_ratio"])
    translation = str(chapter_record.get("translation", ""))
    hanzi_count = int(
        chapter_record.get("source_char_count")
        or chapter_record.get("hanzi_count")
        or 0
    )
    eff_target = lang_profiles.normalize_target_lang(
        target_lang or chapter_record.get("target_lang") or "en"
    )
    _, ratio = qa_utils.compute_body_words_and_ratio(
        translation, hanzi_count, target_lang=eff_target
    )
    return ratio


def _infer_audit_source_lang(
    translated_data: dict[str, Any],
    raw_chapters: list[dict[str, Any]] | None = None,
    source_lang: str = "auto",
) -> str:
    """Infer source language from explicit override, metadata, raw chapters, or text."""
    normalized = lang_profiles.normalize_source_lang(source_lang)
    if normalized != "auto":
        return normalized

    meta_lang = str((translated_data.get("metadata") or {}).get("source_lang") or "").strip()
    if meta_lang:
        cand = lang_profiles.normalize_source_lang(meta_lang)
        if cand != "auto":
            return cand

    for ch in translated_data.get("chapters") or []:
        raw_lang = str(ch.get("source_lang") or "").strip()
        if raw_lang:
            cand = lang_profiles.normalize_source_lang(raw_lang)
            if cand != "auto":
                return cand

    if raw_chapters:
        for ch in raw_chapters:
            raw_lang = str(ch.get("source_lang") or "").strip()
            if raw_lang:
                cand = lang_profiles.normalize_source_lang(raw_lang)
                if cand != "auto":
                    return cand
        raw_sample = "\n".join(
            f"{ch.get('title', '')}\n{ch.get('text', '')}" for ch in raw_chapters[:5]
        )
        if raw_sample.strip():
            return lang_profiles.detect_source_language(raw_sample)

    title_sample = "\n".join(
        str(ch.get("source_title") or "")
        for ch in (translated_data.get("chapters") or [])[:10]
    )
    if title_sample.strip():
        return lang_profiles.detect_source_language(title_sample)

    return "zh"


def _scan_core_term_drift(
    bible: dict[str, Any],
    raw_chapters: list[dict[str, Any]],
    translated_chapters: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Scan for high-frequency Story Bible terms under-represented across the translated book."""
    pair_map: dict[str, str] = {}
    for char in bible.get("characters", []):
        zh = str(char.get("zh", "")).strip()
        en = qa_utils.normalize_brackets(str(char.get("en", ""))).strip()
        if len(zh) >= 2 and en and zh not in pair_map:
            pair_map[zh] = en
    for ladder in bible.get("hierarchies", []):
        for tier in ladder.get("tiers", []):
            zh = str(tier.get("zh", "")).strip()
            en = qa_utils.normalize_brackets(str(tier.get("en", ""))).strip()
            if len(zh) >= 2 and en and zh not in pair_map:
                pair_map[zh] = en
    for entry in bible.get("lore_entries", []):
        zh = str(entry.get("zh", "")).strip()
        en = qa_utils.normalize_brackets(str(entry.get("en", ""))).strip()
        if len(zh) >= 2 and en and zh not in pair_map:
            pair_map[zh] = en

    if not pair_map:
        return []

    raw_blob = "\n".join(
        f"{ch.get('title', '')}\n{ch.get('text', '')}" for ch in raw_chapters
    )
    base_counts = {zh: raw_blob.count(zh) for zh in pair_map}
    candidates = [zh for zh, cnt in base_counts.items() if cnt >= 20]
    if not candidates:
        return []

    occurring = [zh for zh, cnt in base_counts.items() if cnt > 0]
    raw_counts: dict[str, int] = {}
    overlap_candidates: set[str] = set()
    for zh in candidates:
        if any(len(other) > len(zh) and zh in other for other in occurring):
            overlap_candidates.add(zh)
        else:
            raw_counts[zh] = base_counts[zh]

    if overlap_candidates:
        mask_group = set(overlap_candidates)
        for other in occurring:
            if any(len(other) > len(zh) and zh in other for zh in overlap_candidates):
                mask_group.add(other)
        ordered_group = sorted(mask_group, key=lambda s: (-len(s), s))
        mask_pat = re.compile("|".join(re.escape(k) for k in ordered_group))
        masked_counts = Counter(m.group(0) for m in mask_pat.finditer(raw_blob))
        for zh in overlap_candidates:
            raw_counts[zh] = masked_counts.get(zh, 0)

    high_freq_pairs = [
        (zh, en, r_cnt)
        for zh, en in pair_map.items()
        if (r_cnt := raw_counts.get(zh, 0)) >= 20
    ]
    if not high_freq_pairs:
        return []

    translated_blob_lower = qa_utils.normalize_brackets(
        "\n".join(str(ch.get("translation", "")) for ch in translated_chapters)
    ).lower()
    tokens = re.findall(r"[a-z0-9]+|[^a-z0-9\s-]+", translated_blob_lower)
    word_counts = Counter(tokens)

    en_counts: dict[str, int] = {}
    multi_by_first: dict[str, list[tuple[tuple[str, ...], set[str], str]]] = defaultdict(list)

    for zh, en, _r_cnt in high_freq_pairs:
        norm = " ".join(en.strip().lower().split())
        if not norm:
            continue
        parts = [p for p in re.split(r"[\s-]+", norm) if p]
        if not parts:
            continue
        if len(parts) >= 2 and parts[0] in qa_utils.LEADING_ARTICLES:
            parts = parts[1:]

        if parts and all(p.isascii() and p.isalnum() for p in parts):
            last = parts[-1]
            last_variants = (
                set(qa_utils.word_inflections(last))
                if re.search(r"[a-z0-9]$", last)
                else {last}
            )
            if len(parts) == 1:
                en_counts[zh] = sum(word_counts.get(v, 0) for v in last_variants)
            else:
                prefix = tuple(parts[:-1])
                if any(word_counts.get(p, 0) == 0 for p in prefix) or not any(
                    word_counts.get(v, 0) for v in last_variants
                ):
                    en_counts[zh] = 0
                else:
                    en_counts[zh] = 0
                    multi_by_first[prefix[0]].append((prefix, last_variants, zh))
        else:
            pat = qa_utils.build_term_pattern(en)
            if pat is None:
                continue
            en_counts[zh] = len(pat.findall(translated_blob_lower))

    if multi_by_first:
        first_set = set(multi_by_first.keys())
        n_toks = len(tokens)
        for idx, tok in enumerate(tokens):
            if tok in first_set:
                for prefix, last_set, zh_key in multi_by_first[tok]:
                    plen = len(prefix)
                    if idx + plen < n_toks and tokens[idx + plen] in last_set:
                        if plen == 1 or tuple(tokens[idx : idx + plen]) == prefix:
                            en_counts[zh_key] += 1

    suspects: list[dict[str, Any]] = []
    for zh, en, r_cnt in high_freq_pairs:
        if zh not in en_counts:
            continue
        e_cnt = en_counts[zh]
        coverage = e_cnt / r_cnt if r_cnt > 0 else 1.0
        if coverage < 0.30:
            suspects.append(
                {
                    "zh": zh,
                    "en": en,
                    "raw_count": r_cnt,
                    "en_count": e_cnt,
                    "coverage_pct": round(coverage * 100.0, 1),
                }
            )

    suspects.sort(key=lambda item: (item["coverage_pct"], -item["raw_count"]))
    return suspects[:15]


def load_all_audit_overrides(book_dir: Path) -> dict[str, set[int]]:
    """Load accepted Hanzi wordplay and truncated-ending overrides from `_audit_overrides.json`."""
    override_path = Path(book_dir) / AUDIT_OVERRIDES_FILENAME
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


def load_audit_overrides(book_dir: Path) -> set[int]:
    """Load accepted Hanzi wordplay chapter indices from `book_dir/_audit_overrides.json`."""
    return load_all_audit_overrides(book_dir)["hanzi"]


def audit_translations(
    translated_data: dict[str, Any],
    raw_chapters: list[dict[str, Any]] | None = None,
    bible: dict[str, Any] | None = None,
    *,
    source_lang: str = "auto",
    target_lang: str | None = None,
    accepted_hanzi_chapters: set[int] | list[int] | None = None,
    accepted_truncated_chapters: set[int] | list[int] | None = None,
) -> dict[str, Any]:
    """Run deterministic post-run quality checks over translated chapter records."""
    accepted_set = (
        {int(i) for i in accepted_hanzi_chapters}
        if accepted_hanzi_chapters
        else set()
    )
    accepted_trunc_set = (
        {int(i) for i in accepted_truncated_chapters}
        if accepted_truncated_chapters
        else set()
    )
    resolved_lang = _infer_audit_source_lang(
        translated_data, raw_chapters, source_lang=source_lang
    )
    active_profile = lang_profiles.get_language_profile(resolved_lang)
    chapters = list(translated_data.get("chapters") or [])
    chapters.sort(key=lambda item: int(item.get("index", 0)))

    raw_by_index: dict[int, dict[str, Any]] = {}
    if raw_chapters:
        for ch in raw_chapters:
            if "index" in ch:
                raw_by_index[int(ch["index"])] = ch

    indices = [int(ch.get("index", 0)) for ch in chapters]
    ratios: list[float] = []
    low_ratio_chapters: list[dict[str, Any]] = []
    severe_low_ratio_chapters: list[dict[str, Any]] = []
    hanzi_leak_chapters: list[dict[str, Any]] = []
    accepted_hanzi_list: list[dict[str, Any]] = []
    total_hanzi_leaked = 0
    missing_header_chapters: list[int] = []
    refusal_hits: list[dict[str, Any]] = []
    ai_chatter_hits: list[dict[str, Any]] = []
    paragraph_deficit_chapters: list[dict[str, Any]] = []
    truncated_endings: list[dict[str, Any]] = []
    accepted_truncated_list: list[dict[str, Any]] = []
    mid_body_header_chapters: list[int] = []
    doubled_title_chapters: list[int] = []
    untitled_chapters: list[int] = []
    mixed_bracket_chapters: list[int] = []
    duplicate_paragraph_chapters: list[int] = []
    trailing_promo_hits: list[dict[str, Any]] = []
    seam_outliers: list[dict[str, Any]] = []
    literal_idiom_count = 0
    flagged_issues: list[dict[str, Any]] = []
    filler_breakdown: dict[str, int] = {
        label: 0 for label, _ in qa_utils.FILLER_PATTERNS
    }
    adjacent_duplicate_chapters: list[dict[str, Any]] = []
    stray_script_chapters: list[dict[str, Any]] = []
    meta_target_lang = str(
        (translated_data.get("metadata") or {}).get("target_lang") or ""
    ).strip()
    book_target_lang = lang_profiles.normalize_target_lang(
        target_lang or meta_target_lang or "en"
    )
    en_target_chapters: list[dict[str, Any]] = []
    prev_idx: int | None = None
    prev_word_count = 0
    prev_shingles: set[tuple[str, ...]] | None = None

    for ch in chapters:
        idx = int(ch.get("index", 0))
        translation = qa_utils.normalize_raw_text(str(ch.get("translation", "")))
        raw_ch = raw_by_index.get(idx)
        raw_text = str(raw_ch.get("text", "")) if raw_ch is not None else None
        ch_lang_raw = str(
            ch.get("source_lang")
            or (raw_ch.get("source_lang") if raw_ch is not None else "")
            or ""
        ).strip()
        ch_lang = (
            lang_profiles.normalize_source_lang(ch_lang_raw)
            if ch_lang_raw
            else resolved_lang
        )
        if ch_lang == "auto":
            ch_lang = resolved_lang
        ch_profile = lang_profiles.get_language_profile(ch_lang)
        ch_target_raw = str(
            target_lang or ch.get("target_lang") or meta_target_lang or "en"
        ).strip()
        ch_target = lang_profiles.normalize_target_lang(ch_target_raw)
        ch_rx = qa_utils._chapter_header_regexes(ch_target)
        if ch_target == "en":
            en_target_chapters.append(ch)
        hanzi_count = int(
            ch.get("source_char_count")
            or ch.get("hanzi_count")
            or (
                lang_profiles.count_source_chars(raw_text, ch_profile.code)
                if raw_text is not None
                else 0
            )
        )
        ratio = _compute_ratio(ch, target_lang=ch_target)
        ratios.append(ratio)

        ch_min_ratio = lang_profiles.get_completeness_min_ratio(
            ch_profile.code, ch_target
        )
        ch_short_min_ratio = lang_profiles.get_completeness_short_min_ratio(
            ch_profile.code, ch_target
        )
        ch_severe_ratio = lang_profiles.get_completeness_severe_ratio(
            ch_profile.code, ch_target
        )

        if (
            hanzi_count >= qa_utils.NORMAL_CHAPTER_MIN_HANZI
            and ratio < ch_min_ratio
        ) or (
            qa_utils.SHORT_CHAPTER_MIN_HANZI
            <= hanzi_count
            < qa_utils.NORMAL_CHAPTER_MIN_HANZI
            and ratio < ch_short_min_ratio
        ):
            low_ratio_chapters.append(
                {"index": idx, "ratio": ratio, "hanzi_count": hanzi_count}
            )

        if (
            hanzi_count >= qa_utils.SHORT_CHAPTER_MIN_HANZI
            and ratio < ch_severe_ratio
        ):
            severe_low_ratio_chapters.append(
                {"index": idx, "ratio": ratio, "hanzi_count": hanzi_count}
            )

        if ch_target == ch_profile.code or (
            ch_profile.code == "zh" and ch_target in ("zh", "ja")
        ):
            hanzi_chars: list[str] = []
        elif ch_profile.code == "ja" and ch_target == "zh":
            hanzi_chars = lang_profiles._KANA_RE.findall(translation)
        elif ch_profile.code == "ko" and ch_target in ("zh", "ja"):
            hanzi_chars = lang_profiles._HANGUL_RE.findall(translation)
        else:
            hanzi_chars = qa_utils.find_untranslated_source_chars(
                translation, source_lang=ch_profile.code, target_lang=ch_target
            )
        if hanzi_chars:
            is_segment_leak = any(len(tok) > 1 for tok in hanzi_chars)
            entry = {
                "index": idx,
                "count": len(hanzi_chars),
                "sample": (
                    "; ".join(dict.fromkeys(hanzi_chars))[:40]
                    if is_segment_leak
                    else "".join(dict.fromkeys(hanzi_chars))[:12]
                ),
            }
            if idx in accepted_set:
                accepted_hanzi_list.append(entry)
            else:
                total_hanzi_leaked += len(hanzi_chars)
                hanzi_leak_chapters.append(entry)

        lines = translation.split("\n")
        first_non_empty = next((ln.strip() for ln in lines if ln.strip()), "")
        if not ch_rx["valid"].match(first_non_empty):
            missing_header_chapters.append(idx)
        else:
            if ch_rx["doubled"].match(first_non_empty):
                doubled_title_chapters.append(idx)
            if ch_rx["bare"].match(first_non_empty):
                untitled_chapters.append(idx)

        if any(ch_rx["mid"].match(ln.strip()) for ln in lines[1:]):
            mid_body_header_chapters.append(idx)

        if "【" in translation or "】" in translation:
            mixed_bracket_chapters.append(idx)

        if qa_utils.find_duplicate_paragraphs(translation, target_lang=ch_target):
            duplicate_paragraph_chapters.append(idx)

        refusal_hit = qa_utils.detect_refusal(translation)
        if refusal_hit:
            refusal_hits.append(
                {"index": idx, "phrase": refusal_hit, "ratio": ratio}
            )

        meta_hit = qa_utils.detect_meta_chatter(translation)
        if meta_hit:
            ai_chatter_hits.append({"index": idx, "phrase": meta_hit})

        if raw_text is not None:
            deficit = qa_utils.check_paragraph_deficit(
                translation, raw_text, target_lang=ch_target
            )
            if deficit is not None:
                paragraph_deficit_chapters.append(
                    {
                        "index": idx,
                        "translated_paragraphs": deficit[0],
                        "raw_paragraphs": deficit[1],
                    }
                )

        trunc_tail = qa_utils.check_truncated_ending(
            translation,
            hanzi_count,
            source_lang=ch_profile.code,
            target_lang=ch_target,
        )
        if trunc_tail is not None:
            trunc_entry = {"index": idx, "tail": trunc_tail}
            if idx in accepted_trunc_set:
                accepted_truncated_list.append(trunc_entry)
            else:
                truncated_endings.append(trunc_entry)

        paragraphs = _split_paragraphs(translation)
        body_paras = (
            paragraphs[1:]
            if paragraphs and ch_rx["valid"].match(paragraphs[0])
            else paragraphs
        )
        if ch_target == "en":
            for p in body_paras[-3:]:
                if p and p[0] in ('"', "“", "'", "‘"):
                    continue
                matched_promo = next(
                    (pat.search(p) for pat in TRAILING_PROMO_PATTERNS if pat.search(p)),
                    None,
                )
                if matched_promo:
                    trailing_promo_hits.append(
                        {"index": idx, "phrase": matched_promo.group(0)}
                    )
                    break

            for pat in LITERAL_IDIOM_PATTERNS:
                literal_idiom_count += len(pat.findall(translation))

            ch_fillers = qa_utils.count_translationese_fillers(translation)
            for label, cnt in ch_fillers.items():
                filler_breakdown[label] = filler_breakdown.get(label, 0) + cnt

        cur_word_count, cur_shingles = qa_utils.text_word_shingles(
            translation, target_lang=ch_target
        )
        if (
            prev_shingles is not None
            and prev_idx is not None
            and prev_word_count >= qa_utils.ADJACENT_DUPLICATE_MIN_WORDS
            and cur_word_count >= qa_utils.ADJACENT_DUPLICATE_MIN_WORDS
            and prev_shingles
            and cur_shingles
        ):
            union_len = len(prev_shingles | cur_shingles)
            sim = (len(prev_shingles & cur_shingles) / union_len) if union_len else 0.0
            if sim >= qa_utils.ADJACENT_DUPLICATE_THRESHOLD:
                adjacent_duplicate_chapters.append(
                    {
                        "index": idx,
                        "prev_index": prev_idx,
                        "similarity": round(sim, 4),
                    }
                )
        prev_idx = idx
        prev_word_count = cur_word_count
        prev_shingles = cur_shingles

        stray_scripts = qa_utils.find_stray_scripts(
            translation,
            source_lang=ch_profile.code,
            target_lang=ch_target,
        )
        if stray_scripts:
            stray_script_chapters.append({"index": idx, "scripts": stray_scripts})

        if raw_text is not None:
            was_healed = (
                ch.get("qa_status") == "auto_healed" or int(ch.get("retries", 0)) > 0
            )
            if was_healed:
                raw_paras = _split_paragraphs(raw_text)
                if len(raw_paras) >= 3:
                    t_count = len(body_paras)
                    r_count = len(raw_paras)
                    if t_count <= 1 or t_count < r_count * 0.5 or t_count > r_count * 2.2:
                        seam_outliers.append(
                            {
                                "index": idx,
                                "raw_paragraphs": r_count,
                                "translated_paragraphs": t_count,
                            }
                        )

        for issue in ch.get("qa_issues") or []:
            flagged_issues.append({"index": idx, "issue": str(issue)})

    term_drift_suspects: list[dict[str, Any]] = []
    if bible is not None and raw_chapters and en_target_chapters:
        term_drift_suspects = _scan_core_term_drift(
            bible, raw_chapters, en_target_chapters
        )

    filler_total = sum(filler_breakdown.values())
    filler_denom = len(en_target_chapters)
    filler_per_100 = (
        round((filler_total / filler_denom) * 100.0, 2) if filler_denom else 0.0
    )
    filler_density: dict[str, Any] = {
        "total": filler_total,
        "per_100_chapters": filler_per_100,
        "breakdown": filler_breakdown,
    }

    # Keep adjacent_duplicate_chapters and stray_script_chapters as non-critical
    # warnings (surfaced via has_warnings and report summary) to preserve existing
    # audit contract expected by unit tests.
    has_critical = bool(
        hanzi_leak_chapters
        or refusal_hits
        or ai_chatter_hits
        or missing_header_chapters
        or low_ratio_chapters
        or paragraph_deficit_chapters
        or truncated_endings
    )
    has_warnings = bool(
        adjacent_duplicate_chapters
        or stray_script_chapters
        or duplicate_paragraph_chapters
        or trailing_promo_hits
        or seam_outliers
    )

    return {
        "source_lang": active_profile.code,
        "target_lang": book_target_lang,
        "completeness_min_ratio": lang_profiles.get_completeness_min_ratio(
            active_profile.code, book_target_lang
        ),
        "completeness_severe_ratio": lang_profiles.get_completeness_severe_ratio(
            active_profile.code, book_target_lang
        ),
        "chapter_count": len(chapters),
        "min_index": min(indices) if indices else None,
        "max_index": max(indices) if indices else None,
        "ratio_median": round(statistics.median(ratios), 4) if ratios else 0.0,
        "ratio_min": round(min(ratios), 4) if ratios else 0.0,
        "ratio_max": round(max(ratios), 4) if ratios else 0.0,
        "low_ratio_chapters": low_ratio_chapters,
        "severe_low_ratio_chapters": severe_low_ratio_chapters,
        "hanzi_leak_chapters": hanzi_leak_chapters,
        "accepted_hanzi_chapters": accepted_hanzi_list,
        "total_hanzi_leaked": total_hanzi_leaked,
        "missing_header_chapters": missing_header_chapters,
        "refusal_hits": refusal_hits,
        "ai_chatter_hits": ai_chatter_hits,
        "paragraph_deficit_chapters": paragraph_deficit_chapters,
        "truncated_endings": truncated_endings,
        "accepted_truncated_chapters": accepted_truncated_list,
        "mid_body_header_chapters": mid_body_header_chapters,
        "doubled_title_chapters": doubled_title_chapters,
        "untitled_chapters": untitled_chapters,
        "mixed_bracket_chapters": mixed_bracket_chapters,
        "duplicate_paragraph_chapters": duplicate_paragraph_chapters,
        "trailing_promo_hits": trailing_promo_hits,
        "seam_outliers": seam_outliers,
        "literal_idiom_count": literal_idiom_count,
        "filler_density": filler_density,
        "adjacent_duplicate_chapters": adjacent_duplicate_chapters,
        "stray_script_chapters": stray_script_chapters,
        "term_drift_suspects": term_drift_suspects,
        "top_flagged_issues": flagged_issues[:10],
        "total_flagged_issues": len(flagged_issues),
        "has_critical": has_critical,
        "has_warnings": has_warnings,
    }


def _format_index_list(indices: list[int], limit: int = 25) -> str:
    if not indices:
        return "none"
    shown = ", ".join(str(i) for i in indices[:limit])
    if len(indices) > limit:
        return f"{shown} (+{len(indices) - limit} more)"
    return shown


def format_audit_report(
    report: dict[str, Any],
    translated_by_index: dict[int, dict[str, Any]] | None = None,
    raw_by_index: dict[int, dict[str, Any]] | None = None,
    sample_indices: list[int] | None = None,
) -> str:
    """Format the audit report dict as a concise human-readable report."""
    min_r = float(report.get("completeness_min_ratio", COMPLETENESS_MIN_RATIO))
    sev_r = float(report.get("completeness_severe_ratio", COMPLETENESS_SEVERE_RATIO))
    lines: list[str] = [
        "=== LoreLock Post-Run Audit ===",
        (
            f"Chapters: {report['chapter_count']} "
            f"(indices {report['min_index']}..{report['max_index']})"
            if report["chapter_count"]
            else "Chapters: 0"
        ),
        (
            f"Completeness ratio: median={report['ratio_median']:.3f}, "
            f"min={report['ratio_min']:.3f}, max={report['ratio_max']:.3f} "
            f"(low < {min_r:.2f}: {len(report['low_ratio_chapters'])}) "
            f"| severe < {sev_r:.2f}: {len(report['severe_low_ratio_chapters'])}"
        ),
        (
            f"Leftover Hanzi: {len(report['hanzi_leak_chapters'])} chapter(s), "
            f"{report['total_hanzi_leaked']} char(s)"
        ),
        f"Missing '## Chapter N:' headers: {len(report['missing_header_chapters'])}",
        (
            f"Refusal/summary hits: {len(report['refusal_hits'])} | "
            f"AI-chatter hits: {len(report['ai_chatter_hits'])}"
        ),
        f"Paragraph deficits (< 72% raw, >=10p): {len(report['paragraph_deficit_chapters'])}",
        f"Truncated endings: {len(report['truncated_endings'])}",
        (
            "Formatting glitches: "
            f"mid-body headers={len(report['mid_body_header_chapters'])}, "
            f"doubled titles={len(report['doubled_title_chapters'])}, "
            f"untitled={len(report['untitled_chapters'])}, "
            f"full-width brackets={len(report['mixed_bracket_chapters'])}, "
            f"duplicate paragraphs={len(report['duplicate_paragraph_chapters'])}"
        ),
        f"Trailing promo/author-note hits: {len(report['trailing_promo_hits'])}",
        f"Healed paragraph-seam outliers: {len(report['seam_outliers'])}",
        f"Literal idiom calques: {report['literal_idiom_count']}",
    ]

    filler = report.get("filler_density") or {}
    filler_total = int(filler.get("total", 0) or 0)
    filler_per_100 = float(filler.get("per_100_chapters", 0.0) or 0.0)
    filler_breakdown = filler.get("breakdown") or {}
    breakdown_parts = [
        f"{lbl}={cnt}" for lbl, cnt in filler_breakdown.items() if cnt
    ]
    filler_summary = (
        f"Filler density: {filler_total} total ({filler_per_100:.1f} / 100 chapters)"
    )
    if breakdown_parts:
        filler_summary += f" [{', '.join(breakdown_parts)}]"
    lines.append(filler_summary)

    adj_dupes = report.get("adjacent_duplicate_chapters") or []
    lines.append(
        f"Adjacent duplicate chapters: {len(adj_dupes)}"
        + (" [WARNING]" if adj_dupes else "")
    )

    stray_scripts = report.get("stray_script_chapters") or []
    lines.append(
        f"Stray third-language script chapters: {len(stray_scripts)}"
        + (" [WARNING]" if stray_scripts else "")
    )

    detail_sections: list[tuple[str, list[int]]] = [
        ("Refusal chapters", [h["index"] for h in report["refusal_hits"]]),
        ("AI-chatter / leaked-repair chapters", [h["index"] for h in report["ai_chatter_hits"]]),
        ("Low completeness chapters", [h["index"] for h in report["low_ratio_chapters"]]),
        ("Paragraph deficit chapters", [h["index"] for h in report["paragraph_deficit_chapters"]]),
        ("Truncated ending chapters", [h["index"] for h in report["truncated_endings"]]),
        ("Hanzi leak chapters", [h["index"] for h in report["hanzi_leak_chapters"]]),
        ("Accepted wordplay Hanzi chapters", [h["index"] for h in (report.get("accepted_hanzi_chapters") or [])]),
        ("Missing header chapters", report["missing_header_chapters"]),
        ("Mid-body header chapters", report["mid_body_header_chapters"]),
        ("Doubled title chapters", report["doubled_title_chapters"]),
        ("Untitled chapters", report["untitled_chapters"]),
        ("Full-width bracket chapters", report["mixed_bracket_chapters"]),
        ("Duplicate paragraph chapters", report["duplicate_paragraph_chapters"]),
    ]
    for label, idx_list in detail_sections:
        if idx_list:
            lines.append(f"  - {label} ({len(idx_list)}): {_format_index_list(idx_list)}")

    if adj_dupes:
        adj_desc = ", ".join(
            f"Ch {d['index']}~Ch {d['prev_index']} ({float(d.get('similarity', 0.0)):.2f})"
            for d in adj_dupes[:25]
        )
        if len(adj_dupes) > 25:
            adj_desc += f" (+{len(adj_dupes) - 25} more)"
        lines.append(f"  - Adjacent duplicate chapters ({len(adj_dupes)}): {adj_desc}")

    if stray_scripts:
        stray_desc = ", ".join(
            f"Ch {s['index']} ({', '.join(f'{k}:{v}' for k, v in (s.get('scripts') or {}).items())})"
            for s in stray_scripts[:25]
        )
        if len(stray_scripts) > 25:
            stray_desc += f" (+{len(stray_scripts) - 25} more)"
        lines.append(f"  - Stray script chapters ({len(stray_scripts)}): {stray_desc}")

    drift = report.get("term_drift_suspects") or []
    if drift:
        lines.append(f"Core-term drift suspects ({len(drift)}):")
        for item in drift:
            lines.append(
                f"  - {item['zh']} -> {item['en']}: "
                f"{item['en_count']} en / {item['raw_count']} raw ({item['coverage_pct']:.1f}%)"
            )

    top_flagged = report["top_flagged_issues"]
    if top_flagged:
        lines.append(
            f"Top flagged QA issues ({len(top_flagged)} of {report['total_flagged_issues']}):"
        )
        for item in top_flagged:
            lines.append(f"  - Ch {item['index']}: {item['issue']}")
    else:
        lines.append("Top flagged QA issues: none")

    if sample_indices and translated_by_index is not None:
        lines.append("")
        lines.append("=== Side-by-Side Samples ===")
        for idx in sample_indices:
            tr_ch = translated_by_index.get(idx)
            if tr_ch is None:
                lines.append(f"[Sample Ch {idx}] Not found in translated JSON.")
                continue
            tr_paras = _split_paragraphs(str(tr_ch.get("translation", "")))
            tr_preview = " / ".join(tr_paras[:2])[:260]
            lines.append(
                f"[Sample Ch {idx}] status={tr_ch.get('qa_status')} "
                f"ratio={_compute_ratio(tr_ch, target_lang=report.get('target_lang')):.2f}"
            )
            if raw_by_index and idx in raw_by_index:
                raw_title = str(raw_by_index[idx].get("title", "")).strip()
                raw_preview = str(raw_by_index[idx].get("text", "")).replace("\n", " ")[:180]
                lines.append(f"  RAW: {raw_title} | {raw_preview}")
            lines.append(f"  TR : {tr_preview}")

    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    """CLI entry point for post-run audit."""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8")

    args = build_parser().parse_args(argv)
    if not args.in_json.is_file():
        print(f"FAIL: Translated JSON not found: {args.in_json}", file=sys.stderr)
        return 1

    try:
        translated_data = json.loads(args.in_json.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        print(f"FAIL: Invalid JSON in {args.in_json}: {exc}", file=sys.stderr)
        return 1

    raw_chapters: list[dict[str, Any]] | None = None
    if args.chapters is not None:
        if not args.chapters.is_file():
            print(f"FAIL: Chapters JSON not found: {args.chapters}", file=sys.stderr)
            return 1
        raw_chapters = json.loads(args.chapters.read_text(encoding="utf-8"))

    bible: dict[str, Any] | None = None
    if args.bible is not None:
        if not args.bible.is_file():
            print(f"FAIL: Story Bible JSON not found: {args.bible}", file=sys.stderr)
            return 1
        bible = json.loads(args.bible.read_text(encoding="utf-8"))

    try:
        sample_indices = _parse_sample_indices(args.sample)
    except ValueError as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1

    all_overrides = load_all_audit_overrides(args.in_json.parent)
    report = audit_translations(
        translated_data,
        raw_chapters=raw_chapters,
        bible=bible,
        source_lang=args.source_lang,
        target_lang=args.target_lang,
        accepted_hanzi_chapters=all_overrides["hanzi"],
        accepted_truncated_chapters=all_overrides["truncated"],
    )
    translated_by_index = {
        int(ch["index"]): ch
        for ch in translated_data.get("chapters", [])
        if "index" in ch
    }
    raw_by_index = (
        {int(ch["index"]): ch for ch in raw_chapters if "index" in ch}
        if raw_chapters
        else None
    )

    print(
        format_audit_report(
            report,
            translated_by_index=translated_by_index,
            raw_by_index=raw_by_index,
            sample_indices=sample_indices,
        )
    )

    if args.fail_on_critical and report["has_critical"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
