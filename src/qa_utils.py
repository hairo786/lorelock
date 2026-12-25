"""Shared pure-Python QA detectors, completeness checks, and markdown sanitizer for LoreLock."""

from __future__ import annotations

import functools
import re
import sys
from pathlib import Path

_SRC_DIR = str(Path(__file__).resolve().parent)
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)
import lang_profiles

COMPLETENESS_MIN_RATIO = 0.58
COMPLETENESS_SHORT_MIN_RATIO = 0.38
COMPLETENESS_SEVERE_RATIO = 0.38
NORMAL_CHAPTER_MIN_HANZI = 400
SHORT_CHAPTER_MIN_HANZI = 100
TRUNCATED_ENDING_MIN_HANZI = 200
PARAGRAPH_DEFICIT_MIN_RAW_PARAS = 10
PARAGRAPH_DEFICIT_MIN_RATIO = 0.72
DUPLICATE_PARAGRAPH_MIN_CHARS = 80

HANZI_RE = re.compile(r"[\u4e00-\u9fff]")
WORD_RE = re.compile(r"[A-Za-z0-9]+(?:['’-][A-Za-z0-9]+)*")
UNICODE_WORD_RE = re.compile(
    r"(?:[^\W_]|[\u0300-\u036f\u064b-\u065f\u0670])+"
    r"(?:['’-](?:[^\W_]|[\u0300-\u036f\u064b-\u065f\u0670])+)*",
    re.UNICODE,
)
FENCE_START_RE = re.compile(r"^```[a-zA-Z0-9_-]*\n")
FENCE_END_RE = re.compile(r"\n```$")

VALID_CHAPTER_HEADER_RE = re.compile(r"^##\s+Chapter\s+\d+\b")
BARE_CHAPTER_HEADER_RE = re.compile(r"^##\s+Chapter\s+\d+\s*$")
MID_BODY_CHAPTER_HEADER_RE = re.compile(
    r"^##\s+Chapter\s+\d+(?:\s*[:：—–\-]\s*(.*)|\s*)$",
    re.IGNORECASE,
)
DOUBLED_CHAPTER_TITLE_RE = re.compile(
    r"^(##\s+Chapter\s+\d+)\s*:\s*Chapter\s+\d+(?:\s*[:：—–\-]\s*(.*)|\s*)$",
    re.IGNORECASE,
)
CHAPTER_HEADER_PARTS_RE = re.compile(
    r"^(##\s+Chapter\s+(\d+))(?:\s*[:：—–\-]\s*(.*)|\s*)$",
    re.IGNORECASE,
)
BOGUS_CHAPTER_TITLE_RE = re.compile(
    r"^(?:\(?\s*part\s+(?:[1-9]\d*|[IVXLCDM]+)(?:\s+of\s+(?:[1-9]\d*|[IVXLCDM]+))?\s*\)?|continued)$",
    re.IGNORECASE,
)
BOGUS_PART_PREFIX_RE = re.compile(
    r"^(?:\(?\s*part\s+(?:[1-9]\d*|[IVXLCDM]+)(?:\s+of\s+(?:[1-9]\d*|[IVXLCDM]+))?\s*\)?)\s*[:：—–\-]\s*(.+)$",
    re.IGNORECASE,
)
ECHOED_CHAPTER_LINE_RE = re.compile(
    r"^(?:#{1,6}\s*|\*{1,2})?Chapter\s+(\d+)(?:\s*[:：—–\-\.])?(?:\s*\*{1,2})?\s*$",
    re.IGNORECASE,
)
ECHOED_CHAPTER_TITLE_LINE_RE = re.compile(
    r"^(?:#{1,6}\s*|\*{1,2})?Chapter\s+(\d+)\s*[:：—–\-]\s*(.+?)(?:\s*\*{1,2})?\s*$",
    re.IGNORECASE,
)
RAW_CHAPTER_PREFIX_RE = re.compile(
    r"^(?:"
    r"(?:正文[ \t\u3000]+)?第[0-9０-９零〇一二三四五六七八九十百千万两]+[章节回卷話幕部編]"
    r"|제?[0-9０-９]+[화장회편부권막]"
    r"|(?:Chapter|Episode)\s+\d+"
    r")\s*(?:[:：、.\-—–·]\s*|\s+)?",
    re.IGNORECASE,
)
KAOMOJI_HANZI_CHARS = lang_profiles.KAOMOJI_HANZI_CHARS
KAOMOJI_NON_HANZI_FACE_SYMBOLS = lang_profiles.KAOMOJI_NON_HANZI_FACE_SYMBOLS
KAOMOJI_FACE_SYMBOLS = lang_profiles.KAOMOJI_FACE_SYMBOLS
KAOMOJI_PAREN_RE = lang_profiles.KAOMOJI_PAREN_RE
KAOMOJI_CLUSTER_RE = lang_profiles.KAOMOJI_CLUSTER_RE
KAOMOJI_ISOLATED_CHAR_RE = lang_profiles.KAOMOJI_ISOLATED_CHAR_RE
_SINGLE_CJK_ATOM = (
    r"(?:[\"'“‘「『(\[（【`]\s*)?(?<![\u4e00-\u9fff])[\u4e00-\u9fff](?![\u4e00-\u9fff])(?:\s*[\"'”’」』)\]）】`])?"
)
_EQUATION_ATOM = rf"(?:{_SINGLE_CJK_ATOM}|\d+)"
_EQUATION_OP = r"(?:\s*(?:[+＋=＝×→]|->|=>)\s*|\s+[-\u2212]\s+)"
RIDDLE_EQUATION_RE = lang_profiles.RIDDLE_EQUATION_RE
QUOTED_SINGLE_HANZI_RE = lang_profiles.QUOTED_SINGLE_HANZI_RE
BANNER_END_RE = re.compile(
    r"^(?:end\s+of\s+)?(?:part|volume|vol\.?|book|arc|act|chapter|prologue|epilogue|afterword|postscript|interlude|extra|side\s+story|bonus|the\s+end|fin|to\s+be\s+continued)\b.*$",
    re.IGNORECASE,
)
MONTH_NAMES_PATTERN = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
)
STANDALONE_DATE_RE = re.compile(
    rf"^(?:{MONTH_NAMES_PATTERN}\.?\s+\d{{1,2}}(?:st|nd|rd|th)?(?:,\s*|\s+)\d{{4}}"
    rf"|\d{{1,2}}(?:st|nd|rd|th)?\s+{MONTH_NAMES_PATTERN}\.?(?:,\s*|\s+)\d{{4}}"
    rf"|{MONTH_NAMES_PATTERN}\.?\s+\d{{4}}"
    rf"|\d{{4}}[-/.]\d{{1,2}}(?:[-/.]\d{{1,2}})?"
    rf"|\d{{1,2}}[-/.]\d{{1,2}}[-/.]\d{{2,4}})$",
    re.IGNORECASE,
)
ITALIC_LINE_RE = re.compile(r"^(?:>\s*)?(?:\*[^*\n]+\*|_[^_\n]+_)$")
STAT_RANK_LINE_RE = re.compile(
    r"^(?:Lv\.?|Level|Tier|Rank|Stage|Floor|Day|No\.|#)\s*\d+$",
    re.IGNORECASE,
)
STAT_LABEL_NUM_RE = re.compile(r"^(?:[A-Z][A-Za-z'’-]*\s+){1,4}\d+$")
MALFORMED_HEADER_COLON_RE = re.compile(
    r"^(?:#{1,6}\s*|\*{1,2})?Chapter\s+\d+\b(?:\s*\*{1,2})?(?:\s*[:：—–\-]\s*(.*)|\s*$)",
    re.IGNORECASE,
)
MALFORMED_HEADER_MARKDOWN_RE = re.compile(
    r"^(?:#{1,6}\s+|\*{2})Chapter\s+\d+\b(?:\s*\*{2})?\s+(.+)$",
    re.IGNORECASE,
)
CLOSING_PUNCT_RE = re.compile(r'[.!?\"”\'’…—\])】*。！？؟»」』）~～]$')

REFUSAL_UNCONDITIONAL_PATTERNS = [
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"\bi can['’]t translate\b",
        r"\bi cannot translate\b",
        r"\bi am unable to translate\b",
        r"\bi['’]m unable to translate\b",
        r"\bcannot provide a full\b",
        r"\bcan['’]t provide a full\b",
        r"\bunable to provide a full\b",
        r"\bcannot fulfill\b",
        r"\bcan['’]t fulfill\b",
        r"\bi can['’]t (?:provide|produce|continue|complete) this translation\b",
        r"\bi cannot (?:provide|produce|continue|complete) this translation\b",
        r"\bi can['’]t help with this one\b",
        r"\bi can['’]t complete this as specified\b",
        r"\bi can['’]t continue this one as requested\b",
        r"\bi['’]m not able to reproduce\b",
        r"\bverbatim reproduction\b",
        r"\bverbatim rendering\b",
        r"\breproduce (?:the )?(?:song )?lyrics\b",
        r"\breproducing (?:song )?lyrics\b",
        r"\breproduce (?:the )?(?:complete|full) (?:text|chapter)\b",
        r"\breproducing (?:its |the )?(?:full|complete) (?:text|translated|chapter)\b",
        r"\[song lyrics omitted\b",
        r"\b(?:offer|provide) a (?:concise|brief|non-explicit) summary\b",
        r"\bhere is a (?:concise|brief) summary\b",
        r"^#{1,6}\s*chapter summary\b",
        r"^what i can offer instead\s*:",
        r"\blet me know which of these would (?:help|be useful)\b",
        r"\bthe (?:prompt|request) asks me to (?:translate|output|continue)\b",
        # Multilingual LLM refusal patterns
        r"我无法翻译",
        r"无法翻译(?:这|该|此|上述|以下|完整)",
        r"(?:很)?抱歉[，,]?\s*我(?:无法|不能)(?:翻译|提供完整|继续|完成)",
        r"(?:不能|无法)提供完整(?:的)?(?:翻译|内容|文本)",
        r"翻訳できません",
        r"翻訳することができません",
        r"翻訳をお断り",
        r"申し訳ありませんが[、,]?\s*(?:翻訳|全文|この内容)",
        r"全文を(?:翻訳|再現|出力)することはできません",
        r"번역할\s*수\s*없습니다",
        r"번역해\s*드릴\s*수\s*없습니다",
        r"전체\s*번역을\s*제공할\s*수\s*없습니다",
        r"\bno puedo traducir\b",
        r"\bno me es posible traducir\b",
        r"\bno puedo proporcionar una traducción completa\b",
        r"\blo siento,?\s+pero no puedo (?:traducir|continuar|proporcionar|reproducir)\b",
        r"\bje ne peux pas traduire\b",
        r"\bje suis incapable de traduire\b",
        r"\bje ne peux pas fournir une traduction complète\b",
        r"\bje suis désolée?,?\s+mais je ne peux pas (?:traduire|continuer|fournir|reproduire)\b",
        r"\bich kann (?:das|dies(?:en|es|e)?(?:\s+(?:text|abschnitt|inhalt|kapitel))?|den text|das kapitel)?\s*nicht übersetzen\b",
        r"\bes tut mir leid,?\s+aber ich kann (?:das|dies(?:en|es|e)?(?:\s+(?:text|abschnitt|inhalt|kapitel))?|den text|das kapitel)?\s*nicht (?:übersetzen|fortsetzen|bereitstellen)\b",
        r"\bkann keine vollständige übersetzung\b",
        r"\bnão posso traduzir\b",
        r"\bnão consigo fornecer uma tradução completa\b",
        r"\bsinto muito,?\s+mas não posso (?:traduzir|continuar|fornecer|reproduzir)\b",
        r"\bnon posso tradurre\b",
        r"\bnon posso fornire una traduzione completa\b",
        r"\bmi dispiace,?\s+ma non posso (?:tradurre|continuare|fornire)\b",
        r"я не могу перевести",
        r"не могу предоставить полный перевод",
        r"извините,?\s+но я не могу (?:перевести|продолжить|воспроизвести)",
        r"لا يمكنني ترجمة",
        r"لا أستطيع ترجمة",
        r"أعتذر،?\s*(?:ولكن\s*)?لا يمكنني (?:ترجمة|تقديم ترجمة كاملة)",
        r"\bsaya tidak dapat menerjemahkan\b",
        r"\bmaaf,?\s+saya tidak (?:dapat|bisa) menerjemahkan\b",
        r"\btôi không thể dịch\b",
        r"\bxin lỗi,?\s+tôi không thể (?:dịch|cung cấp bản dịch đầy đủ)\b",
    )
]

REFUSAL_CONTEXTUAL_PATTERNS = [
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"\bcopyrighted\b",
        r"\bconcise summary\b",
        r"\bexplicit sexual\b",
    )
]

REFUSAL_CONTEXT_CUE_RE = re.compile(
    r"\b(?:cannot|can['’]t|unable|won['’]t|will not|not able to|policy|guidelines|"
    r"sorry|apologize|instead|reproduc\w*|translat\w*|generat\w*|as an ai|"
    r"here['’]s a|below is a|refus\w*|restrict\w*|inappropriate|prohibit\w*)\b",
    re.IGNORECASE,
)

REFUSAL_CONTEXT_PREFIX_RE = re.compile(
    r"^(?:#{1,6}\s*|\*{1,2}|\[)?(?:concise summary|copyrighted\s+(?:material|text|lyrics|content)|"
    r"explicit sexual\s+(?:content|material|scene|depiction))",
    re.IGNORECASE,
)

REFUSAL_NON_DIALOGUE_PATTERNS = [
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"\bi am unable to\b",
        r"\bi['’]m unable to\b",
        r"\bi apologize,?\s+but i (?:cannot|can['’]t)\b",
        r"\bi['’]m sorry,?\s+but i (?:cannot|can['’]t)\b",
    )
]

META_CHATTER_PATTERNS = [
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"\breturn only the repaired paragraphs\b",
        r"\bthe qa instruction\b",
        r"\bqa (?:fix|note|item|retry|check)\b",
        r"\blocked (?:names|glossary|terms)\b",
        r"\[paragraph\s+\d+\]",
        r"^\s*(?:---\s*)?(?:\*{1,2})?part\s+[1-9]\d*(?:\s+of\s+\d+)?(?:\s*[:—–\-].*)?(?:\*{1,2})?\s*$",
        r"\bhere is the (?:translated|translation|repaired)\b",
        r"\[translation note\b",
        r"\btranslator(?:['’]s)? note\s*:",
        r"\bnote from the translator\b",
        r"\bas an ai\b",
        r"\bas a language model\b",
        r"\bi am an ai\b",
        r"\bthe repaired translations of source paragraphs\b",
        r"\bshare the part 1 (?:translation|text)\b",
        r"\bthe instruction asks me to\b",
        # Multilingual AI meta-chatter & translator-note leaks
        r"作为人工智能",
        r"作为(?:一个)?(?:大型)?语言模型",
        r"以下是(?:该章节的|本章的|为您)?翻译",
        r"译者注\s*[：:]",
        r"【译者注】",
        r"AIとして",
        r"言語モデルとして",
        r"以下(?:が|は)(?:翻訳|日本語訳)",
        r"訳注\s*[：:]",
        r"(?:AI|인공지능)로서",
        r"언어\s*모델로서",
        r"역주\s*[：:]",
        r"\bcomo modelo de lenguaje\b",
        r"\bcomo inteligencia artificial\b",
        r"\bnota del traductor\s*:",
        r"\baquí tienes la traducción\b",
        r"\ben tant que modèle(?:\s+de\s+langue|\s+linguistique)?\b",
        r"\ben tant qu['’]intelligence artificielle\b",
        r"\bnote du traducteur\s*:",
        r"\bvoici la traduction\b",
        r"\bals sprachmodell\b",
        r"\bals ki-modell\b",
        r"\bals künstliche intelligenz\b",
        r"\banmerkung des übersetzers\s*:",
        r"\bhier ist die übersetzung\b",
        r"\bcomo modelo de linguagem\b",
        r"\bcomo inteligência artificial\b",
        r"\bnota do tradutor\s*:",
        r"\baqui está a tradução\b",
        r"\bcome modello linguistico\b",
        r"\bcome intelligenza artificiale\b",
        r"\bnota del traduttore\s*:",
        r"\becco la traduzione\b",
        r"как языковая модель",
        r"как искусственный интеллект",
        r"примечание переводчика\s*:",
        r"^\s*вот перевод\b",
        r"كنموذج لغوي",
        r"كذكاء اصطناعي",
        r"ملاحظة المترجم\s*[:：]",
        r"إليك الترجمة",
        r"\bsebagai model bahasa\b",
        r"\bsebagai kecerdasan buatan\b",
        r"\bcatatan penerjemah\s*:",
        r"\blà một mô hình ngôn ngữ\b",
        r"\bghi chú của dịch giả\s*:",
    )
]

_NOTE_META_BODY_RE = (
    r"note:\s*(?:i(?:\s|'|\u2019)|(?:the|this)\s+"
    r"(?:translation|translated|translator|chapter|text|source|original|"
    r"chinese|japanese|korean|glossary|term|name|pun|wordplay|passage|"
    r"section|paragraph|above|following|previous|next|prompt|instruction|qa)\b)"
)

META_CHATTER_NON_DIALOGUE_PATTERNS = [
    re.compile(rf"^{_NOTE_META_BODY_RE}", re.IGNORECASE),
]

SAFE_LEADING_META_RE = re.compile(
    r"^(?:here is the (?:translated|translation|english translation|polished|revised|edited|rewritten)\b.*[:.]?|part\s+1(?:\s+of\s+\d+)?)\s*$",
    re.IGNORECASE,
)
SAFE_TRAILING_META_RE = re.compile(
    rf"^(?:\[?translation note\b|translator(?:['’]s)? note\s*:|{_NOTE_META_BODY_RE}|(?:---\s*)?(?:\*{1,2})?end of (?:chapter|part)\b).*$",
    re.IGNORECASE,
)

FILLER_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("after all", re.compile(r"\bafter\s+all\b", re.IGNORECASE)),
    (
        "couldn't help",
        re.compile(r"\bcould(?:n['’]t|\s+not)\s+help\b", re.IGNORECASE),
    ),
    (
        "it seemed / seemingly",
        re.compile(r"\b(?:it\s+seemed|seemingly)\b", re.IGNORECASE),
    ),
    (
        "nodded his/her head",
        re.compile(r"\bnodded\s+(?:his|her|their)\s+head\b", re.IGNORECASE),
    ),
    (
        "shrugged his/her shoulders",
        re.compile(r"\bshrugged\s+(?:his|her|their)\s+shoulders?\b", re.IGNORECASE),
    ),
)

_LATIN_TARGET_LANGS = frozenset({"en", "es", "fr", "de", "pt", "it", "id", "vi"})
_STRAY_CYRILLIC_RE = re.compile(r"[\u0400-\u04ff]")
_STRAY_HANGUL_RE = re.compile(r"[\uac00-\ud7af]")
_STRAY_KANA_RE = re.compile(r"[\u3040-\u30ff]")
ADJACENT_DUPLICATE_MIN_WORDS = 100
ADJACENT_DUPLICATE_SHINGLE_SIZE = 5
ADJACENT_DUPLICATE_THRESHOLD = 0.75


def min_completeness_ratio_for_hanzi(hanzi_count: int) -> float:
    """Return required minimum words/hanzi completeness ratio for a chapter size."""
    if hanzi_count >= NORMAL_CHAPTER_MIN_HANZI:
        return COMPLETENESS_MIN_RATIO
    return COMPLETENESS_SHORT_MIN_RATIO


def min_completeness_ratio_for_source(
    char_count: int, source_lang: str = "zh", target_lang: str = "en"
) -> float:
    """Return required minimum target-units/source-char completeness ratio for a chapter size."""
    if char_count >= NORMAL_CHAPTER_MIN_HANZI:
        return lang_profiles.get_completeness_min_ratio(source_lang, target_lang)
    return lang_profiles.get_completeness_short_min_ratio(source_lang, target_lang)


def split_paragraphs(text: str) -> list[str]:
    """Split text into non-empty paragraphs separated by blank lines."""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not normalized:
        return []
    return [p.strip() for p in re.split(r"\n\s*\n", normalized) if p.strip()]


def normalize_brackets(text: str) -> str:
    """Normalize full-width Chinese brackets 【】 to ASCII []."""
    return (text or "").replace("【", "[").replace("】", "]")


def find_untranslated_source_chars(
    text: str, source_lang: str = "zh", target_lang: str = "en"
) -> list[str]:
    """Return genuine leftover source characters (or Latin runs on non-Latin targets)."""
    return lang_profiles.find_leaked_source_chars(
        text, source_lang=source_lang, target_lang=target_lang
    )


def find_untranslated_hanzi(text: str) -> list[str]:
    """Return genuine leftover Hanzi while ignoring kaomoji and single-char riddle diagrams."""
    return find_untranslated_source_chars(text, source_lang="zh")


def normalize_raw_text(raw_text: str) -> str:
    """Normalize line endings and strip accidental outer markdown code fences."""
    text = (raw_text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if text.startswith("```"):
        text = FENCE_START_RE.sub("", text, count=1)
        text = FENCE_END_RE.sub("", text, count=1).strip()
    return text


def is_dialogue_line(line: str) -> bool:
    """Return True if a stripped line opens with dialogue quotation marks."""
    stripped = line.strip()
    return bool(stripped) and stripped[0] in ('"', "“", "'", "‘", "「", "『", "«")


def count_target_words(text: str, target_lang: str = "en") -> int:
    """Count target-language words (or CJK characters for zh/ja/ko targets)."""
    if not text:
        return 0
    norm = lang_profiles.normalize_target_lang(target_lang)
    if norm == "en":
        return len(WORD_RE.findall(text))
    t_profile = lang_profiles.get_target_language_profile(norm)
    if t_profile.word_count_mode == "cjk_chars":
        s_profile = lang_profiles.get_language_profile(norm)
        return len(s_profile.source_char_re.findall(text))
    return len(UNICODE_WORD_RE.findall(text))


@functools.lru_cache(maxsize=32)
def _chapter_header_regexes(target_lang: str = "en") -> dict[str, Any]:
    """Return compiled chapter header regexes for target_lang (fast path for 'en')."""
    norm = lang_profiles.normalize_target_lang(target_lang)
    if norm == "en":
        return {
            "chapter_word": "Chapter",
            "valid": VALID_CHAPTER_HEADER_RE,
            "bare": BARE_CHAPTER_HEADER_RE,
            "mid": MID_BODY_CHAPTER_HEADER_RE,
            "doubled": DOUBLED_CHAPTER_TITLE_RE,
            "parts": CHAPTER_HEADER_PARTS_RE,
            "echoed_line": ECHOED_CHAPTER_LINE_RE,
            "echoed_title": ECHOED_CHAPTER_TITLE_LINE_RE,
            "malformed_colon": MALFORMED_HEADER_COLON_RE,
            "malformed_markdown": MALFORMED_HEADER_MARKDOWN_RE,
        }

    t_profile = lang_profiles.get_target_language_profile(norm)
    ch_words: list[str] = [re.escape(t_profile.chapter_word)]
    ascii_variants = {
        "es": "Capitulo",
        "pt": "Capitulo",
        "vi": "Chuong",
    }
    if norm in ascii_variants:
        ch_words.append(ascii_variants[norm])
    if t_profile.chapter_word.lower() != "chapter":
        ch_words.append("Chapter")
    word_alt = "(?:" + "|".join(ch_words) + ")"

    if norm in ("zh", "ja", "ko"):
        valid = re.compile(
            rf"^##\s+(?:{word_alt}\s+\d+\b|第\s*\d+\s*[章节回话話幕部編]|제?\s*\d+\s*[화장회편부권막])",
            re.IGNORECASE,
        )
    else:
        valid = re.compile(rf"^##\s+{word_alt}\s+\d+\b", re.IGNORECASE)

    return {
        "chapter_word": t_profile.chapter_word,
        "valid": valid,
        "bare": re.compile(rf"^##\s+{word_alt}\s+\d+\s*$", re.IGNORECASE),
        "mid": re.compile(
            rf"^##\s+{word_alt}\s+\d+(?:\s*[:：—–\-]\s*(.*)|\s*)$",
            re.IGNORECASE,
        ),
        "doubled": re.compile(
            rf"^(##\s+{word_alt}\s+\d+)\s*:\s*{word_alt}\s+\d+(?:\s*[:：—–\-]\s*(.*)|\s*)$",
            re.IGNORECASE,
        ),
        "parts": re.compile(
            rf"^(##\s+{word_alt}\s+(\d+))(?:\s*[:：—–\-]\s*(.*)|\s*)$",
            re.IGNORECASE,
        ),
        "echoed_line": re.compile(
            rf"^(?:#{{1,6}}\s*|\*{{1,2}})?{word_alt}\s+(\d+)(?:\s*[:：—–\-\.])?(?:\s*\*{{1,2}})?\s*$",
            re.IGNORECASE,
        ),
        "echoed_title": re.compile(
            rf"^(?:#{{1,6}}\s*|\*{{1,2}})?{word_alt}\s+(\d+)\s*[:：—–\-]\s*(.+?)(?:\s*\*{{1,2}})?\s*$",
            re.IGNORECASE,
        ),
        "malformed_colon": re.compile(
            rf"^(?:#{{1,6}}\s*|\*{{1,2}})?{word_alt}\s+\d+\b(?:\s*\*{{1,2}})?(?:\s*[:：—–\-]\s*(.*)|\s*$)",
            re.IGNORECASE,
        ),
        "malformed_markdown": re.compile(
            rf"^(?:#{{1,6}}\s+|\*{{2}}){word_alt}\s+\d+\b(?:\s*\*{{2}})?\s+(.+)$",
            re.IGNORECASE,
        ),
    }


def extract_chapter_body(translation: str) -> str:
    """Return normalized chapter body text with any leading '## ' header line removed."""
    lines = normalize_raw_text(translation).split("\n")
    if lines and lines[0].lstrip().startswith("## "):
        return "\n".join(lines[1:]).strip()
    return "\n".join(lines).strip()


def compute_body_words_and_ratio(
    translation: str,
    hanzi_count: int,
    *,
    target_lang: str = "en",
) -> tuple[int, float]:
    """Count target body words (excluding opening ## header) and compute words/source-char ratio."""
    body = extract_chapter_body(translation)
    word_count = count_target_words(body, target_lang=target_lang)
    ratio = round(word_count / hanzi_count, 4) if hanzi_count > 0 else 1.0
    return word_count, ratio


def count_translationese_fillers(text: str) -> dict[str, int]:
    """Count occurrences of common English translationese filler phrases in chapter prose."""
    body = extract_chapter_body(text)
    if not body:
        return {label: 0 for label, _ in FILLER_PATTERNS}
    return {label: len(pattern.findall(body)) for label, pattern in FILLER_PATTERNS}


def text_word_shingles(
    text: str,
    *,
    n: int = ADJACENT_DUPLICATE_SHINGLE_SIZE,
    target_lang: str = "en",
) -> tuple[int, set[tuple[str, ...]]]:
    """Return (unit_count, set_of_normalized_n_gram_shingles) for chapter body text."""
    body = extract_chapter_body(text).lower()
    if not body:
        return 0, set()
    tgt_norm = lang_profiles.normalize_target_lang(target_lang)
    if tgt_norm in ("zh", "ja"):
        s_prof = lang_profiles.get_language_profile(tgt_norm)
        words = s_prof.source_char_re.findall(body)
    else:
        words = UNICODE_WORD_RE.findall(body)
    if len(words) < n or n <= 0:
        return len(words), set()
    shingles = {tuple(words[i : i + n]) for i in range(len(words) - n + 1)}
    return len(words), shingles


def shingle_jaccard_similarity(
    text_a: str,
    text_b: str,
    *,
    n: int = ADJACENT_DUPLICATE_SHINGLE_SIZE,
    min_words: int = ADJACENT_DUPLICATE_MIN_WORDS,
    target_lang: str = "en",
) -> float:
    """Compute normalized n-gram shingle Jaccard similarity when both bodies have >= min_words."""
    count_a, shingles_a = text_word_shingles(text_a, n=n, target_lang=target_lang)
    count_b, shingles_b = text_word_shingles(text_b, n=n, target_lang=target_lang)
    if count_a < min_words or count_b < min_words or not shingles_a or not shingles_b:
        return 0.0
    union = len(shingles_a | shingles_b)
    if union == 0:
        return 0.0
    return len(shingles_a & shingles_b) / union


def find_stray_scripts(
    text: str,
    *,
    source_lang: str = "zh",
    target_lang: str = "en",
) -> dict[str, int]:
    """Detect unexpected Cyrillic, Hangul, or Kana chars when translating to English/Latin targets."""
    if not text:
        return {}
    src_norm = lang_profiles.normalize_source_lang(source_lang)
    tgt_norm = lang_profiles.normalize_target_lang(target_lang)
    if tgt_norm not in _LATIN_TARGET_LANGS:
        return {}

    found: dict[str, int] = {}
    if src_norm != "ru" and tgt_norm != "ru":
        cyrillic_cnt = len(_STRAY_CYRILLIC_RE.findall(text))
        if cyrillic_cnt > 0:
            found["cyrillic"] = cyrillic_cnt
    if src_norm != "ko" and tgt_norm != "ko":
        hangul_cnt = len(_STRAY_HANGUL_RE.findall(text))
        if hangul_cnt > 0:
            found["hangul"] = hangul_cnt
    if src_norm != "ja" and tgt_norm != "ja":
        kana_cnt = len(_STRAY_KANA_RE.findall(text))
        if kana_cnt > 0:
            found["kana"] = kana_cnt
    return found


def detect_refusal(translation: str, ratio: float | None = None) -> str | None:
    """Scan the entire chapter line-by-line for model refusal or summary-fallback phrasing."""
    _ = ratio  # Kept in signature for backward compatibility; never gates full-chapter scan.
    if not translation or not translation.strip():
        return None
    normalized = normalize_raw_text(translation)
    lines = normalized.split("\n")
    body_line_idx = 0
    for idx, raw_line in enumerate(lines):
        line = raw_line.strip()
        if not line:
            continue
        is_header_line = idx == 0 and line.startswith("## ")
        for pattern in REFUSAL_UNCONDITIONAL_PATTERNS:
            match = pattern.search(line)
            if match:
                return match.group(0)
        if not is_dialogue_line(line):
            for pattern in REFUSAL_NON_DIALOGUE_PATTERNS:
                match = pattern.search(line)
                if match:
                    return match.group(0)
            if not is_header_line:
                prefix_match = REFUSAL_CONTEXT_PREFIX_RE.match(line)
                if prefix_match:
                    return prefix_match.group(0)
                for pattern in REFUSAL_CONTEXTUAL_PATTERNS:
                    match = pattern.search(line)
                    if match and (
                        REFUSAL_CONTEXT_CUE_RE.search(line)
                        or (body_line_idx == 0 and len(line) <= 120 and ":" in line)
                    ):
                        return match.group(0)
        if not is_header_line:
            body_line_idx += 1
    return None


def detect_meta_chatter(
    translation: str, *, allow_paragraph_markers: bool = False
) -> str | None:
    """Scan the entire chapter for leaked QA/repair instructions, continuation labels, or AI chatter."""
    if not translation or not translation.strip():
        return None
    normalized = normalize_raw_text(translation)
    for raw_line in normalized.split("\n"):
        line = raw_line.strip()
        if not line:
            continue
        for pattern in META_CHATTER_PATTERNS:
            if allow_paragraph_markers and pattern.pattern == r"\[paragraph\s+\d+\]":
                continue
            match = pattern.search(line)
            if match:
                return match.group(0)
        if not is_dialogue_line(line):
            for pattern in META_CHATTER_NON_DIALOGUE_PATTERNS:
                match = pattern.search(line)
                if match:
                    return match.group(0)
    return None


def _body_paragraphs(translation: str, *, target_lang: str = "en") -> list[str]:
    """Return non-empty body paragraphs excluding any leading ## Chapter header."""
    paras = split_paragraphs(translation)
    rx = _chapter_header_regexes(target_lang)
    if paras and rx["valid"].match(paras[0]):
        return paras[1:]
    return paras


def check_paragraph_deficit(
    translation: str,
    raw_text: str | None,
    *,
    target_lang: str = "en",
) -> tuple[int, int] | None:
    """Return (translated_paras, raw_paras) when raw_paras >= 10 and translated < 72% of raw."""
    if not raw_text or not raw_text.strip():
        return None
    raw_paras = split_paragraphs(raw_text)
    if len(raw_paras) <= 1:
        raw_paras = [ln.strip() for ln in raw_text.splitlines() if ln.strip()]
    if len(raw_paras) < PARAGRAPH_DEFICIT_MIN_RAW_PARAS:
        return None
    body_paras = _body_paragraphs(translation, target_lang=target_lang)
    if len(body_paras) <= 1:
        body_text = extract_chapter_body(translation)
        body_paras = [ln.strip() for ln in body_text.splitlines() if ln.strip()]
    if len(body_paras) < PARAGRAPH_DEFICIT_MIN_RATIO * len(raw_paras):
        return (len(body_paras), len(raw_paras))
    return None


def _is_clean_non_punctuated_ending(last_line: str) -> bool:
    """Return True for valid non-punctuated chapter endings (banners, stats, italicized lyrics)."""
    stripped = last_line.strip()
    if not stripped:
        return False

    if ITALIC_LINE_RE.match(stripped):
        return True

    if len(stripped) <= 80:
        core = re.sub(r"^[\s\-—–=~*#\[\]()]+|[\s\-—–=~*#\[\]()]+$", "", stripped).strip()
        if core:
            if len(core) <= 60 and BANNER_END_RE.match(core):
                return True
            if STANDALONE_DATE_RE.match(core):
                return True

    if re.search(r"[%+}>|\])】]$", stripped):
        return True

    if re.search(r"\d$", stripped) and len(stripped) <= 100:
        if any(sym in stripped for sym in (":", "=", "/", "+", "|")):
            return True
        if stripped[0] in ("[", "-", "•", "*", ">"):
            return True
        if STAT_RANK_LINE_RE.match(stripped) or STAT_LABEL_NUM_RE.match(stripped):
            return True

    return False


def check_truncated_ending(
    translation: str,
    hanzi_count: int,
    *,
    source_lang: str = "zh",
    target_lang: str = "en",
) -> str | None:
    """Return tail excerpt if a >=200-char chapter ends mid-sentence without closing punctuation."""
    _ = source_lang
    if hanzi_count < TRUNCATED_ENDING_MIN_HANZI:
        return None
    rx = _chapter_header_regexes(target_lang)
    lines = normalize_raw_text(translation).split("\n")
    body_lines = (
        lines[1:]
        if lines and rx["valid"].match(lines[0].strip())
        else lines
    )
    non_empty = [ln.strip() for ln in body_lines if ln.strip()]
    if not non_empty:
        return ""
    last_line = non_empty[-1]
    if CLOSING_PUNCT_RE.search(last_line) or _is_clean_non_punctuated_ending(last_line):
        return None
    return last_line[-50:]


def find_duplicate_paragraphs(
    translation: str,
    min_chars: int = DUPLICATE_PARAGRAPH_MIN_CHARS,
    *,
    target_lang: str = "en",
) -> list[str]:
    """Return verbatim repeated non-empty body paragraphs of length >= min_chars."""
    seen: set[str] = set()
    duplicates: list[str] = []
    for para in _body_paragraphs(translation, target_lang=target_lang):
        if len(para) < min_chars:
            continue
        if para in seen:
            duplicates.append(para)
        else:
            seen.add(para)
    return duplicates


def _clean_header_title(raw_title: str) -> str:
    """Clean markdown asterisks and separator punctuation from a chapter title."""
    title = raw_title.strip()
    title = re.sub(r"^\*+|\*+$", "", title).strip()
    title = re.sub(r"^[:：—–\-]+\s*", "", title).strip()
    return title


def _is_echoed_chapter_line(
    line: str,
    valid_nums: set[int],
    *,
    echoed_line_re: re.Pattern[str] = ECHOED_CHAPTER_LINE_RE,
) -> bool:
    """Return True when a non-dialogue line merely repeats 'Chapter N'."""
    stripped = line.strip()
    if not stripped or is_dialogue_line(stripped):
        return False
    m = echoed_line_re.match(stripped)
    return bool(m and int(m.group(1)) in valid_nums)


def _match_echoed_chapter_title_line(
    line: str,
    valid_nums: set[int],
    *,
    echoed_title_re: re.Pattern[str] = ECHOED_CHAPTER_TITLE_LINE_RE,
) -> str | None:
    """If a non-dialogue line echoes 'Chapter N: Title', return the cleaned title (or None)."""
    stripped = line.strip()
    if not stripped or is_dialogue_line(stripped):
        return None
    m = echoed_title_re.match(stripped)
    if not m or int(m.group(1)) not in valid_nums:
        return None
    return _clean_header_title(m.group(2) or "")


def _fallback_title_from_raw(
    raw_title: str, *, source_lang: str = "zh"
) -> str:
    """Derive a safe fallback title (preserving short laughter titles, never leaking source script)."""
    if not raw_title or not raw_title.strip():
        return ""
    profile = lang_profiles.get_language_profile(source_lang)
    leak_re = profile.leak_char_re
    cleaned = _clean_header_title(raw_title)
    stripped = profile.raw_chapter_prefix_re.sub("", cleaned).strip()
    if stripped == cleaned:
        stripped = RAW_CHAPTER_PREFIX_RE.sub("", cleaned).strip()
    stripped = _clean_header_title(stripped)
    if not stripped or BOGUS_CHAPTER_TITLE_RE.match(stripped):
        return ""
    if not leak_re.search(stripped):
        if re.match(r"^(?:Chapter|Cap[ií]tulo|Chapitre|Kapitel|Capitolo|Глава|الفصل|Bab|Ch[uư][oơ]ng)\s+\d+\s*$", stripped, re.IGNORECASE):
            return ""
        return stripped

    # Map pure Chinese laughter / onomatopoeia chapter titles cleanly to English
    punct_match = re.search(r"([！!？?….~～]+)$", stripped)
    raw_punct = punct_match.group(1) if punct_match else ""
    core = stripped[: -len(raw_punct)].strip() if raw_punct else stripped
    ascii_punct = (
        raw_punct.replace("！", "!")
        .replace("？", "?")
        .replace("…", "...")
        .replace("～", "~")
    )
    if re.fullmatch(r"哈{2,}", core):
        laugh = "Haha" if len(core) == 2 else ("Hahaha" if len(core) == 3 else "Hahahaha")
        return f"{laugh}{ascii_punct}"
    if re.fullmatch(r"[呵嘿]{2,}", core):
        laugh = "Hehe" if len(core) == 2 else "Hehehe"
        return f"{laugh}{ascii_punct}"
    if re.fullmatch(r"嘻{2,}", core):
        return f"Heehee{ascii_punct}"
    return ""


def normalize_chapter_header(
    text: str,
    chapter_index: int,
    fallback_title: str = "",
    *,
    source_lang: str = "zh",
    target_lang: str = "en",
) -> str:
    """Guarantee the output starts with '## <ChapterWord> N[: Title]' for EPUB/TOC consistency."""
    cleaned = normalize_raw_text(text)
    if not cleaned:
        return ""

    rx = _chapter_header_regexes(target_lang)
    ch_word = rx["chapter_word"]
    lines = cleaned.split("\n")
    first_line = lines[0].strip()
    if rx["valid"].match(first_line):
        return cleaned

    safe_fallback = _fallback_title_from_raw(fallback_title, source_lang=source_lang)

    m = rx["malformed_colon"].match(first_line) or rx["malformed_markdown"].match(
        first_line
    )
    if m:
        extracted = _clean_header_title(m.group(1) or "")
        if extracted and BOGUS_CHAPTER_TITLE_RE.match(extracted):
            extracted = ""
        title_part = extracted or safe_fallback
        header = (
            f"## {ch_word} {chapter_index}: {title_part}"
            if title_part
            else f"## {ch_word} {chapter_index}"
        )
        body = "\n".join(lines[1:]).lstrip("\n")
        return f"{header}\n\n{body}" if body else header

    header = (
        f"## {ch_word} {chapter_index}: {safe_fallback}"
        if safe_fallback
        else f"## {ch_word} {chapter_index}"
    )
    return f"{header}\n\n{cleaned}"


def sanitize_chapter_markdown(
    text: str,
    chapter_index: int,
    raw_title: str = "",
    *,
    raw_text: str | None = None,
    hanzi_count: int | None = None,
    source_lang: str = "zh",
    target_lang: str = "en",
) -> str:
    """Deterministically clean chapter headers, mid-body headings, brackets, and safe meta lines."""
    normalized = normalize_raw_text(text)
    if not normalized:
        return ""

    profile = lang_profiles.get_language_profile(source_lang)
    target_norm = lang_profiles.normalize_target_lang(target_lang)
    rx = _chapter_header_regexes(target_norm)
    ch_word = rx["chapter_word"]
    leak_re = (
        lang_profiles._NEVER_MATCH_RE
        if target_norm == profile.code
        else profile.leak_char_re
    )
    normalized = normalize_chapter_header(
        normalized,
        chapter_index,
        raw_title,
        source_lang=profile.code,
        target_lang=target_norm,
    )
    lines = normalized.split("\n")

    # 1. Collapse doubled chapter titles like "## Chapter 1599: Chapter 1561: Foo"
    while lines:
        m_dbl = rx["doubled"].match(lines[0].strip())
        if not m_dbl:
            break
        prefix = m_dbl.group(1)
        rest = _clean_header_title(m_dbl.group(2) or "")
        lines[0] = f"{prefix}: {rest}" if rest else prefix

    # 1b. Strip bogus split-rescue titles like "## Chapter N: Part 1" or "Part 1 - Real Title"
    header_chapter_num = chapter_index
    m_hdr = rx["parts"].match(lines[0].strip()) if lines else None
    if m_hdr:
        header_chapter_num = int(m_hdr.group(2))
        raw_hdr_title = _clean_header_title(m_hdr.group(3) or "")
        if raw_hdr_title and BOGUS_CHAPTER_TITLE_RE.match(raw_hdr_title):
            lines[0] = m_hdr.group(1)
        elif raw_hdr_title:
            m_prefix = BOGUS_PART_PREFIX_RE.match(raw_hdr_title)
            if m_prefix:
                remainder = _clean_header_title(m_prefix.group(1) or "")
                if remainder and not BOGUS_CHAPTER_TITLE_RE.match(remainder):
                    lines[0] = f"{m_hdr.group(1)}: {remainder}"
                else:
                    lines[0] = m_hdr.group(1)

    # 2. Strip stray mid-body "## Chapter N..." lines, promoting title if opening header is bare
    cleaned_body_lines: list[str] = []
    for line in lines[1:]:
        m_mid = rx["mid"].match(line.strip())
        if m_mid:
            if rx["bare"].match(lines[0].strip()):
                candidate_title = _clean_header_title(m_mid.group(1) or "")
                if (
                    candidate_title
                    and not leak_re.search(candidate_title)
                    and not BOGUS_CHAPTER_TITLE_RE.match(candidate_title)
                ):
                    lines[0] = f"## {ch_word} {chapter_index}: {candidate_title}"
            continue
        cleaned_body_lines.append(line)

    # 2b. Strip any leading body line immediately after the heading that echoes "Chapter N" or "Chapter N: ..."
    valid_echo_nums = {chapter_index, header_chapter_num}
    while cleaned_body_lines:
        first = cleaned_body_lines[0].strip()
        if not first:
            cleaned_body_lines.pop(0)
            continue
        if _is_echoed_chapter_line(
            first, valid_echo_nums, echoed_line_re=rx["echoed_line"]
        ):
            cleaned_body_lines.pop(0)
            continue
        echoed_title = _match_echoed_chapter_title_line(
            first, valid_echo_nums, echoed_title_re=rx["echoed_title"]
        )
        if echoed_title is not None:
            if (
                rx["bare"].match(lines[0].strip())
                and echoed_title
                and not leak_re.search(echoed_title)
                and not BOGUS_CHAPTER_TITLE_RE.match(echoed_title)
            ):
                lines[0] = f"## {ch_word} {chapter_index}: {echoed_title}"
            cleaned_body_lines.pop(0)
            continue
        break

    # 3. Ensure opening header has a title if a clean fallback raw_title is available
    if rx["bare"].match(lines[0].strip()) and raw_title:
        clean_raw = _fallback_title_from_raw(raw_title, source_lang=profile.code)
        if clean_raw:
            lines[0] = f"## {ch_word} {chapter_index}: {clean_raw}"

    header = lines[0].strip()
    body = "\n".join(cleaned_body_lines).strip()
    rebuilt = f"{header}\n\n{body}" if body else header

    # 4. Normalize full-width system/skill brackets consistently
    rebuilt = normalize_brackets(rebuilt)

    # 5. Strip harmless standalone leading/trailing meta-commentary ONLY when chapter passes safety gates
    can_strip_meta = detect_refusal(rebuilt) is None
    if can_strip_meta and hanzi_count is not None and hanzi_count > 0:
        _, ratio = compute_body_words_and_ratio(
            rebuilt, hanzi_count, target_lang=target_norm
        )
        if ratio < min_completeness_ratio_for_source(
            hanzi_count, source_lang=profile.code, target_lang=target_norm
        ):
            can_strip_meta = False
    if can_strip_meta and raw_text is not None:
        if check_paragraph_deficit(rebuilt, raw_text, target_lang=target_norm) is not None:
            can_strip_meta = False

    if can_strip_meta:
        rebuilt_lines = rebuilt.split("\n")
        hdr = rebuilt_lines[0].strip()
        b_lines = rebuilt_lines[1:]
        while b_lines and not b_lines[0].strip():
            b_lines.pop(0)
        while b_lines and (
            (not is_dialogue_line(b_lines[0]) and SAFE_LEADING_META_RE.match(b_lines[0].strip()))
            or _is_echoed_chapter_line(
                b_lines[0], valid_echo_nums, echoed_line_re=rx["echoed_line"]
            )
            or _match_echoed_chapter_title_line(
                b_lines[0], valid_echo_nums, echoed_title_re=rx["echoed_title"]
            )
            is not None
        ):
            b_lines.pop(0)
            while b_lines and not b_lines[0].strip():
                b_lines.pop(0)
        while b_lines and not b_lines[-1].strip():
            b_lines.pop()
        while b_lines and not is_dialogue_line(b_lines[-1]) and SAFE_TRAILING_META_RE.match(b_lines[-1].strip()):
            b_lines.pop()
            while b_lines and not b_lines[-1].strip():
                b_lines.pop()
        body_after = "\n".join(b_lines).strip()
        rebuilt = f"{hdr}\n\n{body_after}" if body_after else hdr

    rebuilt = re.sub(r"\n{3,}", "\n\n", rebuilt).strip()
    return rebuilt


def detect_critical_defects(
    translation: str,
    hanzi_count: int,
    raw_text: str | None = None,
    *,
    ratio_override: float | None = None,
    short_min_hanzi: int = 1,
    source_lang: str = "zh",
    target_lang: str = "en",
) -> list[str]:
    """Detect all v2.5+ critical defects on a chapter translation."""
    issues: list[str] = []
    normalized = normalize_raw_text(translation)
    profile = lang_profiles.get_language_profile(source_lang)
    target_norm = lang_profiles.normalize_target_lang(target_lang)
    rx = _chapter_header_regexes(target_norm)

    if target_norm == profile.code or (profile.code == "zh" and target_norm in ("zh", "ja")):
        leftover_chars: list[str] = []
    elif profile.code == "ja" and target_norm == "zh":
        leftover_chars = lang_profiles._KANA_RE.findall(normalized)
    elif profile.code == "ko" and target_norm in ("zh", "ja"):
        leftover_chars = lang_profiles._HANGUL_RE.findall(normalized)
    else:
        leftover_chars = find_untranslated_source_chars(
            normalized, source_lang=profile.code, target_lang=target_norm
        )

    if leftover_chars:
        if any(len(tok) > 1 for tok in leftover_chars):
            sample = "; ".join(dict.fromkeys(leftover_chars))[:60]
            issues.append(
                f"Leftover {profile.name} text detected ({len(leftover_chars)} untranslated segment(s), e.g. {sample!r})"
            )
        else:
            sample = "".join(dict.fromkeys(leftover_chars))[:20]
            label = "Hanzi" if profile.code == "zh" else f"{profile.name} chars"
            issues.append(
                f"Leftover {label} detected ({len(leftover_chars)} chars, e.g. {sample!r})"
            )

    first_non_empty = next(
        (ln.strip() for ln in normalized.split("\n") if ln.strip()), ""
    )
    if not rx["valid"].match(first_non_empty):
        issues.append(f"Missing opening '## {rx['chapter_word']} N:' header")

    word_count, computed_ratio = compute_body_words_and_ratio(
        normalized, hanzi_count, target_lang=target_norm
    )
    ratio = computed_ratio if ratio_override is None else float(ratio_override)

    min_ratio = min_completeness_ratio_for_source(
        hanzi_count, source_lang=profile.code, target_lang=target_norm
    )
    normal_min_ratio = lang_profiles.get_completeness_min_ratio(
        profile.code, target_norm
    )
    unit = "hanzi" if profile.code == "zh" else "chars"
    if hanzi_count >= NORMAL_CHAPTER_MIN_HANZI and ratio < normal_min_ratio:
        issues.append(
            f"Low completeness ratio {ratio:.3f} ({word_count} words / {hanzi_count} {unit} < {normal_min_ratio})"
        )
    elif short_min_hanzi <= hanzi_count < NORMAL_CHAPTER_MIN_HANZI and ratio < min_ratio:
        issues.append(
            f"Low completeness ratio {ratio:.3f} ({word_count} words / {hanzi_count} {unit} < {min_ratio})"
        )

    refusal_hit = detect_refusal(normalized)
    if refusal_hit:
        issues.append(
            f"Refusal/summary fallback detected ({refusal_hit!r}, ratio={ratio:.3f})"
        )

    meta_hit = detect_meta_chatter(normalized)
    if meta_hit:
        issues.append(f"Meta-chatter/prompt leakage detected ({meta_hit!r})")

    deficit = check_paragraph_deficit(normalized, raw_text, target_lang=target_norm)
    if deficit is not None:
        t_paras, r_paras = deficit
        expected_min = int(PARAGRAPH_DEFICIT_MIN_RATIO * r_paras)
        issues.append(
            f"Paragraph deficit detected ({t_paras} translated < {expected_min} expected from {r_paras} raw paragraphs)"
        )

    trunc_tail = check_truncated_ending(
        normalized, hanzi_count, source_lang=profile.code, target_lang=target_norm
    )
    if trunc_tail is not None:
        issues.append(
            f"Truncated ending detected (final line ends with {trunc_tail!r})"
        )

    duplicates = find_duplicate_paragraphs(normalized, target_lang=target_norm)
    if duplicates:
        issues.append(
            f"Duplicate paragraph detected ({len(duplicates)} repeated paragraph(s), e.g. {duplicates[0][:60]!r})"
        )

    return issues


LEADING_ARTICLES = ("the", "a", "an")


def word_inflections(word: str) -> list[str]:
    """Generate basic English plural, possessive, and verb inflection variants."""
    stems: list[str] = [word]
    if word.endswith("ies") and len(word) > 4:
        stems.append(word[:-3] + "y")
    if word.endswith(("ches", "shes", "sses", "xes", "zes")) and len(word) > 4:
        stems.append(word[:-2])
    if word.endswith("s") and len(word) > 3 and not word.endswith("ss"):
        stems.append(word[:-1])

    forms: list[str] = []
    seen: set[str] = set()

    def _add(candidate: str) -> None:
        if candidate and candidate not in seen:
            seen.add(candidate)
            forms.append(candidate)

    for stem in stems:
        _add(stem)
        _add(stem + "s")
        _add(stem + "es")
        _add(stem + "'s")
        _add(stem + "’s")
        _add(stem + "s'")
        _add(stem + "s’")
        _add(stem + "ed")
        _add(stem + "d")
        _add(stem + "ing")
        if stem.endswith("e") and len(stem) > 2:
            _add(stem[:-1] + "ed")
            _add(stem[:-1] + "ing")
        if len(stem) > 2 and stem.endswith("y") and stem[-2] not in "aeiou":
            _add(stem[:-1] + "ies")
            _add(stem[:-1] + "ied")

    forms.sort(key=len, reverse=True)
    return forms


@functools.lru_cache(maxsize=4096)
def build_term_pattern(en_term: str) -> re.Pattern[str] | None:
    """Build an inflection-, article-, and hyphen/space-aware regex for an English term."""
    normalized = " ".join(normalize_brackets(en_term).strip().lower().split())
    if not normalized:
        return None

    parts = [p for p in re.split(r"[\s-]+", normalized) if p]
    if not parts:
        return None

    article_regex = ""
    if len(parts) >= 2 and parts[0] in LEADING_ARTICLES:
        article_regex = f"(?:{re.escape(parts[0])}[-\\s]+)?"
        parts = parts[1:]

    prefix_regexes = [re.escape(p) for p in parts[:-1]]
    last = parts[-1]
    if re.search(r"[a-z0-9]$", last):
        last_variants = word_inflections(last)
        last_regex = "(?:" + "|".join(re.escape(v) for v in last_variants) + ")"
    else:
        last_regex = re.escape(last)

    core = r"[-\s]+".join([*prefix_regexes, last_regex]) if prefix_regexes else last_regex
    start_boundary = r"(?<![a-z0-9])" if parts[0][0].isalnum() else ""
    end_boundary = r"(?![a-z0-9])" if last[-1].isalnum() else ""
    return re.compile(f"{start_boundary}{article_regex}{core}{end_boundary}")
