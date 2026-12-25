"""Language profiles, target profiles, script detection, and localization rules for any-to-any translation."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

SUPPORTED_SOURCE_LANGS: tuple[str, ...] = (
    "zh",
    "ja",
    "ko",
    "en",
    "es",
    "fr",
    "de",
    "pt",
    "it",
    "ru",
    "ar",
    "id",
    "vi",
)

_HANGUL_RE = re.compile(r"[\uac00-\ud7af\u1100-\u11ff\u3130-\u318f]")
_KANA_RE = re.compile(r"[\u3040-\u30ff\uff66-\uff9f]")
_HAN_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
_CYRILLIC_RE = re.compile(r"[\u0400-\u04ff]")
_ARABIC_RE = re.compile(r"[\u0600-\u06ff\u0750-\u077f\u08a0-\u08ff]")
_LATIN_CHAR_RE = re.compile(r"[A-Za-zÀ-ÖØ-öø-ÿĀ-žḀ-ỿ]")
_LATIN_WORD_RE = re.compile(r"[A-Za-zÀ-ÖØ-öø-ÿĀ-žḀ-ỿ]+")
_VI_DIACRITIC_RE = re.compile(r"[\u0102\u0103\u0110\u0111\u01a0\u01a1\u01af\u01b0\u1ea0-\u1ef9]")

_LANG_ALIASES: dict[str, str] = {
    "auto": "auto",
    "zh": "zh",
    "cn": "zh",
    "zh-cn": "zh",
    "zh_cn": "zh",
    "zh-tw": "zh",
    "zh_tw": "zh",
    "zh-hans": "zh",
    "zh-hant": "zh",
    "chinese": "zh",
    "ja": "ja",
    "jp": "ja",
    "ja-jp": "ja",
    "ja_jp": "ja",
    "japanese": "ja",
    "ko": "ko",
    "kr": "ko",
    "ko-kr": "ko",
    "ko_kr": "ko",
    "korean": "ko",
    "en": "en",
    "en-us": "en",
    "en_us": "en",
    "en-gb": "en",
    "en_gb": "en",
    "english": "en",
    "es": "es",
    "es-es": "es",
    "es_es": "es",
    "es-419": "es",
    "spanish": "es",
    "espanol": "es",
    "español": "es",
    "fr": "fr",
    "fr-fr": "fr",
    "fr_fr": "fr",
    "french": "fr",
    "francais": "fr",
    "français": "fr",
    "de": "de",
    "de-de": "de",
    "de_de": "de",
    "german": "de",
    "deutsch": "de",
    "pt": "pt",
    "pt-br": "pt",
    "pt_br": "pt",
    "pt-pt": "pt",
    "pt_pt": "pt",
    "portuguese": "pt",
    "portugues": "pt",
    "português": "pt",
    "it": "it",
    "it-it": "it",
    "it_it": "it",
    "italian": "it",
    "italiano": "it",
    "ar": "ar",
    "ar-sa": "ar",
    "ar_sa": "ar",
    "ar-eg": "ar",
    "arabic": "ar",
    "العربية": "ar",
    "ru": "ru",
    "ru-ru": "ru",
    "ru_ru": "ru",
    "russian": "ru",
    "русский": "ru",
    "id": "id",
    "id-id": "id",
    "id_id": "id",
    "indonesian": "id",
    "bahasa indonesia": "id",
    "vi": "vi",
    "vi-vn": "vi",
    "vi_vn": "vi",
    "vietnamese": "vi",
    "tieng viet": "vi",
    "tiếng việt": "vi",
}

_LATIN_STOPWORDS: dict[str, frozenset[str]] = {
    "en": frozenset(
        {
            "the",
            "and",
            "was",
            "were",
            "that",
            "this",
            "with",
            "for",
            "from",
            "his",
            "her",
            "she",
            "they",
            "their",
            "had",
            "have",
            "has",
            "would",
            "could",
            "said",
            "which",
            "there",
            "what",
            "when",
            "into",
            "about",
            "not",
            "but",
        }
    ),
    "es": frozenset(
        {
            "el",
            "los",
            "las",
            "del",
            "que",
            "y",
            "por",
            "para",
            "pero",
            "había",
            "estaba",
            "dijo",
            "también",
            "más",
            "muy",
            "cuando",
            "donde",
            "entonces",
            "mientras",
            "sobre",
            "entre",
            "una",
            "unos",
            "unas",
            "sus",
            "era",
        }
    ),
    "fr": frozenset(
        {
            "le",
            "les",
            "des",
            "du",
            "dans",
            "pour",
            "pas",
            "une",
            "avec",
            "ils",
            "elle",
            "mais",
            "vous",
            "nous",
            "cette",
            "était",
            "avait",
            "aux",
            "ses",
            "tout",
            "très",
            "même",
            "quand",
            "où",
            "chez",
            "est",
            "qui",
            "dit",
        }
    ),
    "de": frozenset(
        {
            "der",
            "die",
            "das",
            "und",
            "ist",
            "ein",
            "eine",
            "nicht",
            "mit",
            "auf",
            "für",
            "von",
            "den",
            "dem",
            "sich",
            "auch",
            "aus",
            "nach",
            "war",
            "hat",
            "aber",
            "noch",
            "über",
            "wie",
            "wenn",
            "er",
            "sie",
            "wir",
            "zu",
        }
    ),
    "pt": frozenset(
        {
            "não",
            "você",
            "também",
            "então",
            "estava",
            "disse",
            "dos",
            "das",
            "uma",
            "isso",
            "muito",
            "mais",
            "já",
            "ainda",
            "quando",
            "onde",
            "com",
            "para",
            "pelo",
            "pela",
            "ele",
            "ela",
            "seu",
            "sua",
            "aos",
            "às",
            "mas",
        }
    ),
    "it": frozenset(
        {
            "il",
            "gli",
            "della",
            "delle",
            "degli",
            "che",
            "non",
            "per",
            "più",
            "anche",
            "aveva",
            "disse",
            "questo",
            "quella",
            "sono",
            "nel",
            "nella",
            "sul",
            "sulla",
            "molto",
            "quando",
            "dove",
            "perché",
            "era",
            "una",
            "con",
        }
    ),
    "id": frozenset(
        {
            "yang",
            "dan",
            "dari",
            "ini",
            "itu",
            "untuk",
            "dengan",
            "tidak",
            "adalah",
            "pada",
            "juga",
            "akan",
            "saya",
            "mereka",
            "bisa",
            "sudah",
            "atau",
            "sebagai",
            "dalam",
            "karena",
            "oleh",
            "namun",
            "tetapi",
            "saat",
            "dia",
            "kami",
            "kita",
        }
    ),
    "vi": frozenset(
        {
            "của",
            "và",
            "là",
            "trong",
            "không",
            "những",
            "một",
            "được",
            "người",
            "cho",
            "với",
            "này",
            "khi",
            "đã",
            "có",
            "như",
            "từ",
            "trên",
            "đến",
            "thì",
            "nếu",
            "nhưng",
            "cũng",
        }
    ),
}

# Shared kaomoji and single-CJK riddle/equation masks used by leak detectors.
KAOMOJI_HANZI_CHARS = set("乛乁益皿艹凸口メ乚乀乂丫")
KAOMOJI_KANA_FACE_CHARS = set("ノへﾉつっミ彡ツシ・")
KAOMOJI_NON_HANZI_FACE_SYMBOLS = set("^_=·・°╯╮╰╭ノงω▽∀Дへﾟ｡ﾉ｀´￣~*()")
KAOMOJI_FACE_SYMBOLS = KAOMOJI_HANZI_CHARS | KAOMOJI_NON_HANZI_FACE_SYMBOLS
KAOMOJI_PAREN_RE = re.compile(r"[（(][^\n（）()]{1,32}[）)]")
KAOMOJI_CLUSTER_RE = re.compile(
    r"(?<![\u4e00-\u9fff])[乛乁艹凸][乛乁益皿艹凸口]{1,6}(?![\u4e00-\u9fff])"
)
KAOMOJI_ISOLATED_CHAR_RE = re.compile(
    r"(?<![\u4e00-\u9fff])[乛乁凸](?![\u4e00-\u9fff])"
)
_SINGLE_CJK_ATOM = (
    r"(?:[\"'“‘「『(\[（【`]\s*)?(?<![\u4e00-\u9fff])[\u4e00-\u9fff](?![\u4e00-\u9fff])(?:\s*[\"'”’」』)\]）】`])?"
)
_EQUATION_ATOM = rf"(?:{_SINGLE_CJK_ATOM}|\d+)"
_EQUATION_OP = r"(?:\s*(?:[+＋=＝×→]|->|=>)\s*|\s+[-\u2212]\s+)"
RIDDLE_EQUATION_RE = re.compile(rf"{_EQUATION_ATOM}(?:{_EQUATION_OP}{_EQUATION_ATOM})+")
QUOTED_SINGLE_HANZI_RE = re.compile(
    r"[\"'“‘「『(\[（【`]\s*(?<![\u4e00-\u9fff])[\u4e00-\u9fff](?![\u4e00-\u9fff])\s*[\"'”’」』)\]）】`]"
)

_COMMON_URL_AD_PATTERNS: tuple[str, ...] = (
    r"https?://\S+",
    r"www\.[a-z0-9-]+(?:\.[a-z0-9-]+)+",
    r"\b(?:m\.)?[a-z0-9-]+\.(?:com|cn|net|org|cc|la|tw|info|vip|xyz|top|me|tv|co|jp|kr)(?:/\S*)?\b",
)


@dataclass(frozen=True)
class LanguageProfile:
    """Configuration and regex/threshold profile for a supported source language."""

    code: str
    name: str
    native_name: str
    encodings: tuple[str, ...]
    source_char_re: re.Pattern[str]
    leak_char_re: re.Pattern[str]
    chapter_header_re: re.Pattern[str]
    ad_patterns: tuple[re.Pattern[str], ...]
    author_note_header_re: re.Pattern[str]
    author_begging_patterns: tuple[re.Pattern[str], ...]
    trailing_promo_patterns: tuple[re.Pattern[str], ...]
    completeness_min_ratio: float
    completeness_short_min_ratio: float
    completeness_severe_ratio: float
    calques_filename: str
    raw_chapter_prefix_re: re.Pattern[str]
    localization_guidance: str


_ZH_PROFILE = LanguageProfile(
    code="zh",
    name="Chinese",
    native_name="中文",
    encodings=("utf-8-sig", "gb18030", "big5"),
    source_char_re=re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]"),
    leak_char_re=re.compile(r"[\u4e00-\u9fff]"),
    chapter_header_re=re.compile(
        r"^(?:#{1,6}[ \t]+)?(?:正文[ \t\u3000]+)?"
        r"(?:"
        r"第[0-9０-９零〇一二三四五六七八九十百千万两]+[章节回卷](?:$|[ \t\u3000:：、.\-—–·].*|[^\s，。！？；“”\"']{1,30}$)"
        r"|"
        r"(?:序章|楔子)(?:$|[ \t\u3000:：、.\-—–·].*)"
        r")$"
    ),
    ad_patterns=tuple(
        re.compile(pattern, re.IGNORECASE)
        for pattern in (
            *_COMMON_URL_AD_PATTERNS,
        )
    ),
    author_note_header_re=re.compile(
        r"^(?:[（(【\[]\s*)?(?:P\.?S\.?\d*|作者有话说|作者的话|作家的话)\s*[：:]",
        re.IGNORECASE,
    ),
    author_begging_patterns=tuple(
        re.compile(pattern)
        for pattern in (
            r"求月票",
            r"求推荐票",
            r"求订阅",
            r"求收藏",
            r"求催更",
            r"求打赏",
            r"感谢大佬打赏",
            r"感谢.*打赏",
        )
    ),
    trailing_promo_patterns=tuple(
        re.compile(pattern)
        for pattern in (
            r"微博",
            r"抖音",
            r"公众号",
            r"直播间",
            r"抽奖",
            r"周边",
            r"爆更",
            r"动画定档",
            r"番剧",
            r"请假条",
            r"求月票",
            r"求推荐票",
        )
    ),
    completeness_min_ratio=0.58,
    completeness_short_min_ratio=0.38,
    completeness_severe_ratio=0.38,
    calques_filename="calques.json",
    raw_chapter_prefix_re=re.compile(
        r"^(?:(?:正文[ \t\u3000]+)?第[0-9０-９零〇一二三四五六七八九十百千万两]+[章节回卷]|Chapter\s+\d+)\s*(?:[:：、.\-—–·]\s*|\s+)?",
        re.IGNORECASE,
    ),
    localization_guidance=(
        "Consistently translate familiar nickname prefixes (`老` -> Old, `小` -> Little/Young, "
        "`哥`/`姐` -> Brother/Sister) rather than leaving mixed Pinyin like 'Lao Yang' or 'Xiao Fan'. "
        "Localize Chinese idioms and set expressions (e.g., `哭笑不得`, or `七窍` rendered naturally "
        "as 'eyes, nose, and mouth' rather than literal 'seven orifices') into natural English equivalents "
        "instead of literal word-for-word phrasing."
    ),
)

_JA_PROFILE = LanguageProfile(
    code="ja",
    name="Japanese",
    native_name="日本語",
    encodings=("utf-8-sig", "cp932", "shift_jis", "euc_jp"),
    source_char_re=re.compile(r"[\u3040-\u30ff\uff66-\uff9f\u3400-\u4dbf\u4e00-\u9fff]"),
    leak_char_re=re.compile(r"[\u3040-\u30ff\u4e00-\u9fff]"),
    chapter_header_re=re.compile(
        r"^(?:#{1,6}[ \t]+)?(?:第[0-9０-９〇一二三四五六七八九十百千万]+[話章幕部編回](?:$|[ \t\u3000:：、.\-—–·].*)"
        r"|(?:プロローグ|エピローグ|序章|終章|幕間|番外編?)(?:$|[ \t\u3000:：、.\-—–·].*)"
        r"|(?:Chapter|Episode)\s+\d+(?:$|[ \t:：.\-—–].*))$"
    ),
    ad_patterns=tuple(
        re.compile(pattern, re.IGNORECASE)
        for pattern in (
            r"ブックマーク(?:登録)?.*お願い",
            r"誤字報告.*(?:お願い|ありがとう)",
            *_COMMON_URL_AD_PATTERNS,
        )
    ),
    author_note_header_re=re.compile(
        r"^(?:[（(【\[※＊*]\s*)?(?:P\.?S\.?\d*|あとがき|作者コメント|作者より|前書き|後書き|著者注)\s*(?:[：:]|$)",
        re.IGNORECASE,
    ),
    author_begging_patterns=tuple(
        re.compile(pattern)
        for pattern in (
            r"ブックマーク.*お願い",
            r"評価.*お願い",
            r"お気に入り登録.*お願い",
            r"感想(?:を)?お待ち",
            r"レビュー.*お願い",
            r"誤字報告",
        )
    ),
    trailing_promo_patterns=tuple(
        re.compile(pattern, re.IGNORECASE)
        for pattern in (
            r"twitter",
            r"pixiv",
            r"fanbox",
            r"コミカライズ",
            r"書籍化",
            r"アニメ化",
            r"ブックマーク",
            r"誤字報告",
            r"次回予告",
        )
    ),
    completeness_min_ratio=0.35,
    completeness_short_min_ratio=0.22,
    completeness_severe_ratio=0.20,
    calques_filename="calques_ja.json",
    raw_chapter_prefix_re=re.compile(
        r"^(?:第[0-9０-９〇一二三四五六七八九十百千万]+[話章幕部編回]|(?:Chapter|Episode)\s+\d+)\s*(?:[:：、.\-—–·]\s*|\s+)?",
        re.IGNORECASE,
    ),
    localization_guidance=(
        "Handle Japanese honorifics and suffixes (`-san`, `-sama`, `-kun`, `-chan`, `-sensei`, `-senpai`, "
        "`-kouhai`, `お兄ちゃん`/`お姉ちゃん`) consistently according to the Story Bible's naming_rules—either "
        "localizing naturally into English forms of address (e.g., 'Mr./Ms.', 'Lord/Lady', 'Master', 'Big Brother') "
        "or retaining select suffixes cleanly without mixing inconsistent conventions. Keep Japanese personal names "
        "in consistent order (typically Given Family in English prose unless Story Bible specifies otherwise). "
        "Avoid stiff Japanese-to-English calques (e.g., render `仕方ない` as 'it can't be helped' / 'no choice', "
        "`よろしくお願いします` contextually, `なるほど` as 'I see' / 'makes sense', and `目が覚めると` fluidly)."
    ),
)

_KO_PROFILE = LanguageProfile(
    code="ko",
    name="Korean",
    native_name="한국어",
    encodings=("utf-8-sig", "cp949", "euc_kr"),
    source_char_re=re.compile(
        r"[\uac00-\ud7af\u1100-\u11ff\u3130-\u318f\u3400-\u4dbf\u4e00-\u9fff]"
    ),
    leak_char_re=re.compile(r"[\uac00-\ud7af\u1100-\u11ff\u3130-\u318f\u4e00-\u9fff]"),
    chapter_header_re=re.compile(
        r"^(?:#{1,6}[ \t]+)?(?:제?[0-9０-９]+[화장회편부권막](?:$|[ \t\u3000:：、.\-—–·].*)"
        r"|(?:프롤로그|에필로그|외전|서막|작가의\s*말)(?:$|[ \t\u3000:：、.\-—–·].*)"
        r"|(?:Chapter|Episode)\s+\d+(?:$|[ \t:：.\-—–].*))$"
    ),
    ad_patterns=tuple(
        re.compile(pattern, re.IGNORECASE)
        for pattern in (
            *_COMMON_URL_AD_PATTERNS,
        )
    ),
    author_note_header_re=re.compile(
        r"^(?:[（(【\[※＊*]\s*)?(?:P\.?S\.?\d*|작가의\s*말|작가\s*후기|후기|작가\s*노트)\s*(?:[：:]|$)",
        re.IGNORECASE,
    ),
    author_begging_patterns=tuple(
        re.compile(pattern)
        for pattern in (
            r"추천.*부탁",
            r"선작.*부탁",
            r"선호작",
            r"댓글.*부탁",
            r"후원.*감사",
            r"별점.*부탁",
            r"구독.*부탁",
        )
    ),
    trailing_promo_patterns=tuple(
        re.compile(pattern, re.IGNORECASE)
        for pattern in (
            r"트위터",
            r"유튜브",
            r"팬카페",
            r"웹툰화",
            r"휴재\s*공지",
            r"연재\s*주기",
            r"선호작",
            r"추천",
        )
    ),
    completeness_min_ratio=0.45,
    completeness_short_min_ratio=0.28,
    completeness_severe_ratio=0.25,
    calques_filename="calques_ko.json",
    raw_chapter_prefix_re=re.compile(
        r"^(?:제?[0-9０-９]+[화장회편부권막]|(?:Chapter|Episode)\s+\d+)\s*(?:[:：、.\-—–·]\s*|\s+)?",
        re.IGNORECASE,
    ),
    localization_guidance=(
        "Handle Korean honorifics and relational terms (`-nim`, `-ssi`, `hyung`, `oppa`, `noona`, `unnie`, "
        "`sunbae`/`sunbaenim`, `hoobae`, `ahjussi`, `ahjumma`) consistently according to the Story Bible's "
        "naming_rules—either localizing naturally (e.g., 'Sir', 'Senior', 'Mr.', 'Brother') or retaining "
        "select forms consistently without awkward hybrid phrasing. Use consistent Romanization for Korean names "
        "and avoid stiff Korean-to-English calques (e.g., render `말도 안 돼` as 'No way' / 'That's ridiculous', "
        "`어쩔 수 없다` as 'There's no helping it', and `미친 놈` naturally in context)."
    ),
)

_NEVER_MATCH_RE = re.compile(r"(?!)")

_EURO_CHAPTER_HEADER_RE = re.compile(
    r"^(?:#{1,6}[ \t]+)?(?:"
    r"(?:Chapter|Chapitre|Cap[ií]tulo|Kapitel|Capitolo|Глава|الفصل|Bab|Ch[uư][oơ]ng)\s+[0-9IVXLCDM]+(?:$|[ \t:：.\-—–].*)"
    r"|(?:Prologue|Epilogue|Pr[oó]logo|Ep[ií]logo|[EÉ]pilogue|Prolog|Epilog|Пролог|Эпилог|المقدمة|الخاتمة|Lời\s+mở\s+đầu)(?:$|[ \t:：.\-—–].*)"
    r")$",
    re.IGNORECASE,
)

_EURO_RAW_CHAPTER_PREFIX_RE = re.compile(
    r"^(?:Chapter|Chapitre|Cap[ií]tulo|Kapitel|Capitolo|Глава|الفصل|Bab|Ch[uư][oơ]ng)\s+[0-9IVXLCDM]+\s*(?:[:：、.\-—–·]\s*|\s+)?",
    re.IGNORECASE,
)

_EURO_AD_PATTERNS = tuple(
    re.compile(pattern, re.IGNORECASE) for pattern in _COMMON_URL_AD_PATTERNS
)

_EURO_AUTHOR_NOTE_HEADER_RE = re.compile(
    r"^(?:[（(【\[]\s*)?(?:P\.?S\.?\d*|Author['’]s\s+Note|Nota\s+del\s+autor|Note\s+de\s+l['’]auteur|Anmerkung\s+des\s+Autors|Nota\s+do\s+autor|Nota\s+dell['’]autore|Примечание\s+автора|ملاحظة\s+الكاتب|Catatan\s+Penulis|Ghi\s+chú\s+của\s+tác\s+giả)\s*[：:]",
    re.IGNORECASE,
)


def _make_non_cjk_profile(
    *,
    code: str,
    name: str,
    native_name: str,
    encodings: tuple[str, ...],
    source_char_re: re.Pattern[str],
    leak_char_re: re.Pattern[str],
    completeness_min_ratio: float = 0.10,
    completeness_short_min_ratio: float = 0.06,
    completeness_severe_ratio: float = 0.05,
    localization_guidance: str,
) -> LanguageProfile:
    """Create a LanguageProfile for European, Cyrillic, Arabic, or Southeast Asian source text."""
    return LanguageProfile(
        code=code,
        name=name,
        native_name=native_name,
        encodings=encodings,
        source_char_re=source_char_re,
        leak_char_re=leak_char_re,
        chapter_header_re=_EURO_CHAPTER_HEADER_RE,
        ad_patterns=_EURO_AD_PATTERNS,
        author_note_header_re=_EURO_AUTHOR_NOTE_HEADER_RE,
        author_begging_patterns=(),
        trailing_promo_patterns=(),
        completeness_min_ratio=completeness_min_ratio,
        completeness_short_min_ratio=completeness_short_min_ratio,
        completeness_severe_ratio=completeness_severe_ratio,
        calques_filename=f"calques_{code}.json",
        raw_chapter_prefix_re=_EURO_RAW_CHAPTER_PREFIX_RE,
        localization_guidance=localization_guidance,
    )


_LATIN_SOURCE_CHAR_RE = re.compile(r"[A-Za-zÀ-ÖØ-öø-ÿĀ-žḀ-ỿ]")

LANGUAGE_PROFILES: dict[str, LanguageProfile] = {
    "zh": _ZH_PROFILE,
    "ja": _JA_PROFILE,
    "ko": _KO_PROFILE,
    "en": _make_non_cjk_profile(
        code="en",
        name="English",
        native_name="English",
        encodings=("utf-8-sig", "utf-8", "cp1252", "latin-1"),
        source_char_re=_LATIN_SOURCE_CHAR_RE,
        leak_char_re=_NEVER_MATCH_RE,
        localization_guidance="Preserve English idioms, dialogue cadence, and locked proper nouns naturally in the target language.",
    ),
    "es": _make_non_cjk_profile(
        code="es",
        name="Spanish",
        native_name="Español",
        encodings=("utf-8-sig", "utf-8", "cp1252", "latin-1"),
        source_char_re=_LATIN_SOURCE_CHAR_RE,
        leak_char_re=_NEVER_MATCH_RE,
        localization_guidance="Localize Spanish idioms, subjunctive nuance, and formal/informal pronouns (tú/usted) naturally into the target language.",
    ),
    "fr": _make_non_cjk_profile(
        code="fr",
        name="French",
        native_name="Français",
        encodings=("utf-8-sig", "utf-8", "cp1252", "latin-1"),
        source_char_re=_LATIN_SOURCE_CHAR_RE,
        leak_char_re=_NEVER_MATCH_RE,
        localization_guidance="Localize French idioms, register shifts (tu/vous), and literary pacing cleanly into the target language.",
    ),
    "de": _make_non_cjk_profile(
        code="de",
        name="German",
        native_name="Deutsch",
        encodings=("utf-8-sig", "utf-8", "cp1252", "latin-1"),
        source_char_re=_LATIN_SOURCE_CHAR_RE,
        leak_char_re=_NEVER_MATCH_RE,
        localization_guidance="Unpack German compound nouns and subordinate clauses into fluid, natural prose in the target language.",
    ),
    "pt": _make_non_cjk_profile(
        code="pt",
        name="Portuguese",
        native_name="Português",
        encodings=("utf-8-sig", "utf-8", "cp1252", "latin-1"),
        source_char_re=_LATIN_SOURCE_CHAR_RE,
        leak_char_re=_NEVER_MATCH_RE,
        localization_guidance="Localize Portuguese idioms, regional expressions, and dialogue tone naturally into the target language.",
    ),
    "it": _make_non_cjk_profile(
        code="it",
        name="Italian",
        native_name="Italiano",
        encodings=("utf-8-sig", "utf-8", "cp1252", "latin-1"),
        source_char_re=_LATIN_SOURCE_CHAR_RE,
        leak_char_re=_NEVER_MATCH_RE,
        localization_guidance="Localize Italian idioms, expressive dialogue, and honorific forms naturally into the target language.",
    ),
    "ru": _make_non_cjk_profile(
        code="ru",
        name="Russian",
        native_name="Русский",
        encodings=("utf-8-sig", "utf-8", "cp1251"),
        source_char_re=re.compile(r"[\u0400-\u04ff]"),
        leak_char_re=re.compile(r"[\u0400-\u04ff]"),
        completeness_min_ratio=0.11,
        completeness_short_min_ratio=0.07,
        completeness_severe_ratio=0.06,
        localization_guidance="Render Russian patronymics, diminutives, and expressive dialogue consistently per the Story Bible without leaving Cyrillic characters behind.",
    ),
    "ar": _make_non_cjk_profile(
        code="ar",
        name="Arabic",
        native_name="العربية",
        encodings=("utf-8-sig", "utf-8", "cp1256"),
        source_char_re=re.compile(r"[\u0600-\u06ff\u0750-\u077f\u08a0-\u08ff]"),
        leak_char_re=re.compile(r"[\u0600-\u06ff]"),
        completeness_min_ratio=0.12,
        completeness_short_min_ratio=0.08,
        completeness_severe_ratio=0.06,
        localization_guidance="Localize Arabic honorifics, classical/colloquial register shifts, and idiomatic expressions naturally without leaving Arabic script behind.",
    ),
    "id": _make_non_cjk_profile(
        code="id",
        name="Indonesian",
        native_name="Bahasa Indonesia",
        encodings=("utf-8-sig", "utf-8", "cp1252", "latin-1"),
        source_char_re=_LATIN_SOURCE_CHAR_RE,
        leak_char_re=_NEVER_MATCH_RE,
        localization_guidance="Localize Indonesian honorifics, particles, and conversational tone cleanly into the target language.",
    ),
    "vi": _make_non_cjk_profile(
        code="vi",
        name="Vietnamese",
        native_name="Tiếng Việt",
        encodings=("utf-8-sig", "utf-8", "cp1252", "latin-1"),
        source_char_re=_LATIN_SOURCE_CHAR_RE,
        leak_char_re=_NEVER_MATCH_RE,
        localization_guidance="Localize Vietnamese kinship pronouns, Sino-Vietnamese cultivation/martial terms, and idioms naturally into the target language.",
    ),
}


@dataclass(frozen=True)
class TargetLanguageProfile:
    """Configuration and formatting profile for a supported target translation language."""

    code: str
    name: str
    native_name: str
    rtl: bool
    chapter_word: str
    word_count_mode: str
    default_edge_voice: str
    style_guidance: str


TARGET_LANGUAGES: dict[str, TargetLanguageProfile] = {
    "en": TargetLanguageProfile(
        code="en",
        name="English",
        native_name="English",
        rtl=False,
        chapter_word="Chapter",
        word_count_mode="words",
        default_edge_voice="en-US-AndrewMultilingualNeural",
        style_guidance="Write natural, fluid, idiomatic literary English prose matching the novel's tone and narrative voice.",
    ),
    "es": TargetLanguageProfile(
        code="es",
        name="Spanish",
        native_name="Español",
        rtl=False,
        chapter_word="Capítulo",
        word_count_mode="words",
        default_edge_voice="es-ES-AlvaroNeural",
        style_guidance="Write natural, expressive literary Spanish (neutro/estándar) with accurate gender agreement, dialogue punctuation, and consistent terminology.",
    ),
    "fr": TargetLanguageProfile(
        code="fr",
        name="French",
        native_name="Français",
        rtl=False,
        chapter_word="Chapitre",
        word_count_mode="words",
        default_edge_voice="fr-FR-HenriNeural",
        style_guidance="Write fluid, idiomatic literary French with consistent register (tu/vous), natural tense usage, and polished prose rhythm.",
    ),
    "de": TargetLanguageProfile(
        code="de",
        name="German",
        native_name="Deutsch",
        rtl=False,
        chapter_word="Kapitel",
        word_count_mode="words",
        default_edge_voice="de-DE-ConradNeural",
        style_guidance="Write natural, idiomatic German prose with accurate case/gender agreement, clear syntax, and consistent character register (du/Sie).",
    ),
    "pt": TargetLanguageProfile(
        code="pt",
        name="Portuguese",
        native_name="Português",
        rtl=False,
        chapter_word="Capítulo",
        word_count_mode="words",
        default_edge_voice="pt-BR-AntonioNeural",
        style_guidance="Write fluid, natural literary Portuguese with consistent pronoun usage, accurate agreement, and engaging dialogue.",
    ),
    "it": TargetLanguageProfile(
        code="it",
        name="Italian",
        native_name="Italiano",
        rtl=False,
        chapter_word="Capitolo",
        word_count_mode="words",
        default_edge_voice="it-IT-DiegoNeural",
        style_guidance="Write natural, evocative literary Italian with accurate agreement, fluid pacing, and consistent formal/informal register.",
    ),
    "ar": TargetLanguageProfile(
        code="ar",
        name="Arabic",
        native_name="العربية",
        rtl=True,
        chapter_word="الفصل",
        word_count_mode="words",
        default_edge_voice="ar-SA-HamedNeural",
        style_guidance="Write eloquent, modern standard literary Arabic (الفصحى السلسة) with natural phrasing, accurate gender/number agreement, and smooth narrative flow.",
    ),
    "ru": TargetLanguageProfile(
        code="ru",
        name="Russian",
        native_name="Русский",
        rtl=False,
        chapter_word="Глава",
        word_count_mode="words",
        default_edge_voice="ru-RU-DmitryNeural",
        style_guidance="Write natural, expressive literary Russian with accurate declensions, idiomatic phrasing, and consistent ты/вы register.",
    ),
    "id": TargetLanguageProfile(
        code="id",
        name="Indonesian",
        native_name="Bahasa Indonesia",
        rtl=False,
        chapter_word="Bab",
        word_count_mode="words",
        default_edge_voice="id-ID-ArdiNeural",
        style_guidance="Write natural, engaging Indonesian prose with appropriate formality levels in dialogue and clean narrative transitions.",
    ),
    "vi": TargetLanguageProfile(
        code="vi",
        name="Vietnamese",
        native_name="Tiếng Việt",
        rtl=False,
        chapter_word="Chương",
        word_count_mode="words",
        default_edge_voice="vi-VN-NamMinhNeural",
        style_guidance="Write natural, vivid Vietnamese prose with accurate kinship pronouns, idiomatic phrasing, and consistent Sino-Vietnamese terminology.",
    ),
    "zh": TargetLanguageProfile(
        code="zh",
        name="Chinese",
        native_name="中文",
        rtl=False,
        chapter_word="章节",
        word_count_mode="cjk_chars",
        default_edge_voice="zh-CN-YunxiNeural",
        style_guidance="Write natural, idiomatic Simplified Chinese web-novel prose with vivid pacing, consistent character terms, and clean punctuation.",
    ),
    "ja": TargetLanguageProfile(
        code="ja",
        name="Japanese",
        native_name="日本語",
        rtl=False,
        chapter_word="チャプター",
        word_count_mode="cjk_chars",
        default_edge_voice="ja-JP-KeitaNeural",
        style_guidance="Write natural, engaging Japanese light-novel prose with appropriate speech registers, honorifics, and dialogue conventions.",
    ),
    "ko": TargetLanguageProfile(
        code="ko",
        name="Korean",
        native_name="한국어",
        rtl=False,
        chapter_word="챕터",
        word_count_mode="cjk_chars",
        default_edge_voice="ko-KR-InJoonNeural",
        style_guidance="Write natural, readable Korean web-novel prose with accurate honorific speech levels (반말/존댓말) and consistent terminology.",
    ),
}

SUPPORTED_TARGET_LANGS: tuple[str, ...] = tuple(TARGET_LANGUAGES.keys())


def normalize_source_lang(lang: str | None) -> str:
    """Normalize a source language identifier or alias to 'auto' or a supported source code."""
    if lang is None:
        return "auto"
    cleaned = str(lang).strip().lower()
    if not cleaned:
        return "auto"
    if cleaned in _LANG_ALIASES:
        return _LANG_ALIASES[cleaned]
    supported = ", ".join(("auto", *SUPPORTED_SOURCE_LANGS))
    raise ValueError(
        f"Unsupported source language {lang!r}. Expected one of: {supported}."
    )


def normalize_target_lang(lang: str | None) -> str:
    """Normalize a target language identifier or alias to a supported target code (default 'en')."""
    if lang is None:
        return "en"
    cleaned = str(lang).strip().lower()
    if not cleaned:
        return "en"
    mapped = _LANG_ALIASES.get(cleaned)
    if mapped and mapped != "auto" and mapped in TARGET_LANGUAGES:
        return mapped
    supported = ", ".join(SUPPORTED_TARGET_LANGS)
    raise ValueError(
        f"Unsupported target language {lang!r}. Expected one of: {supported}."
    )


def get_target_language_profile(lang: str | None) -> TargetLanguageProfile:
    """Return the TargetLanguageProfile for lang (defaulting to 'en' for None/empty)."""
    normalized = normalize_target_lang(lang)
    return TARGET_LANGUAGES[normalized]


def list_target_languages() -> list[dict[str, Any]]:
    """Return metadata dicts for all supported target languages."""
    return [
        {
            "code": prof.code,
            "name": prof.name,
            "native_name": prof.native_name,
            "rtl": prof.rtl,
            "chapter_word": prof.chapter_word,
            "word_count_mode": prof.word_count_mode,
            "default_edge_voice": prof.default_edge_voice,
        }
        for prof in TARGET_LANGUAGES.values()
    ]


def list_source_languages() -> list[dict[str, Any]]:
    """Return metadata dicts for all supported source languages."""
    return [
        {
            "code": prof.code,
            "name": prof.name,
            "native_name": prof.native_name,
        }
        for prof in LANGUAGE_PROFILES.values()
    ]


def detect_source_language(text: str) -> str:
    """Detect source language from script proportions and Latin stopword frequencies."""
    if not text:
        return "zh"
    hangul = len(_HANGUL_RE.findall(text))
    kana = len(_KANA_RE.findall(text))
    han = len(_HAN_RE.findall(text))
    cjk_total = hangul + kana + han

    cyrillic = len(_CYRILLIC_RE.findall(text))
    arabic = len(_ARABIC_RE.findall(text))
    latin_chars = len(_LATIN_CHAR_RE.findall(text))
    alpha_total = cyrillic + arabic + latin_chars

    if cjk_total > 0 and (
        alpha_total == 0 or (cjk_total / (cjk_total + alpha_total)) >= 0.15
    ):
        if (hangul / cjk_total) >= 0.15:
            return "ko"
        if (kana / cjk_total) >= 0.12:
            return "ja"
        return "zh"

    if alpha_total == 0:
        return "zh"
    if (cyrillic / alpha_total) >= 0.20:
        return "ru"
    if (arabic / alpha_total) >= 0.20:
        return "ar"

    words = [w.lower() for w in _LATIN_WORD_RE.findall(text)]
    if not words:
        return "zh"

    scores: dict[str, int] = {code: 0 for code in _LATIN_STOPWORDS}
    for word in words:
        for code, sw_set in _LATIN_STOPWORDS.items():
            if word in sw_set:
                scores[code] += 1
    if _VI_DIACRITIC_RE.search(text):
        scores["vi"] += 3

    best_code = max(scores, key=lambda c: scores[c])
    if len(words) < 12:
        if scores[best_code] >= 1:
            return best_code
        return "zh"

    if scores[best_code] >= 1:
        return best_code
    return "en"


def get_language_profile(lang: str | None) -> LanguageProfile:
    """Return the LanguageProfile for lang (falling back to 'zh' for 'auto' or None)."""
    normalized = normalize_source_lang(lang)
    if normalized == "auto":
        return LANGUAGE_PROFILES["zh"]
    return LANGUAGE_PROFILES[normalized]


_CJK_LANG_CODES = frozenset({"zh", "ja", "ko"})
_DENSE_WORD_TARGET_LANGS = frozenset({"de", "ru", "ar"})
_LATIN_SOURCE_LANGS = frozenset({"en", "es", "fr", "de", "pt", "it", "id", "vi"})
_NON_LATIN_TARGET_LANGS = frozenset({"zh", "ja", "ko", "ru", "ar"})
_CJK_TO_CJK_TARGET_SCALE: dict[str, float] = {
    "zh": 1.30,
    "ja": 1.90,
    "ko": 1.55,
}
_NON_CJK_TO_CJK_TARGET_SCALE: dict[str, float] = {
    "zh": 1.80,
    "ja": 2.40,
    "ko": 2.00,
}

_LATIN_LEAK_SPAN_RE = re.compile(
    r"[A-Za-z\u00C0-\u00D6\u00D8-\u00F6\u00F8-\u024F\u1E00-\u1EFF]"
    r"[A-Za-z0-9\u00C0-\u00D6\u00D8-\u00F6\u00F8-\u024F\u1E00-\u1EFF \t,;:.!?'\"“”‘’()—–\-]*"
    r"[A-Za-z\u00C0-\u00D6\u00D8-\u00F6\u00F8-\u024F\u1E00-\u1EFF]"
)
_LATIN_LEAK_WORD_RE = re.compile(
    r"(?<![A-Za-z0-9])[A-Za-z\u00C0-\u00D6\u00D8-\u00F6\u00F8-\u024F\u1E00-\u1EFF]+"
    r"(?:['’-][A-Za-z\u00C0-\u00D6\u00D8-\u00F6\u00F8-\u024F\u1E00-\u1EFF]+)*(?![A-Za-z0-9])"
)
LATIN_LEAK_MIN_CONSECUTIVE_WORDS = 8


def _target_completeness_scale(source_code: str, target_code: str) -> float:
    """Compute multiplier adjusting English-baseline completeness ratio for target_code."""
    if target_code == "en":
        return 1.0
    if target_code in _CJK_LANG_CODES:
        if source_code in _CJK_LANG_CODES:
            return _CJK_TO_CJK_TARGET_SCALE[target_code]
        return _NON_CJK_TO_CJK_TARGET_SCALE[target_code]
    if target_code in _DENSE_WORD_TARGET_LANGS:
        return 0.85
    return 1.0


def get_completeness_min_ratio(source_lang: str, target_lang: str = "en") -> float:
    """Return target-language-aware minimum completeness ratio for normal chapters."""
    profile = get_language_profile(source_lang)
    target_norm = normalize_target_lang(target_lang)
    if target_norm == "en":
        return profile.completeness_min_ratio
    scale = _target_completeness_scale(profile.code, target_norm)
    return round(profile.completeness_min_ratio * scale, 4)


def get_completeness_short_min_ratio(source_lang: str, target_lang: str = "en") -> float:
    """Return target-language-aware minimum completeness ratio for short chapters."""
    profile = get_language_profile(source_lang)
    target_norm = normalize_target_lang(target_lang)
    if target_norm == "en":
        return profile.completeness_short_min_ratio
    scale = _target_completeness_scale(profile.code, target_norm)
    return round(profile.completeness_short_min_ratio * scale, 4)


def get_completeness_severe_ratio(source_lang: str, target_lang: str = "en") -> float:
    """Return target-language-aware severe completeness threshold."""
    profile = get_language_profile(source_lang)
    target_norm = normalize_target_lang(target_lang)
    if target_norm == "en":
        return profile.completeness_severe_ratio
    scale = _target_completeness_scale(profile.code, target_norm)
    return round(profile.completeness_severe_ratio * scale, 4)


def _find_latin_leak_runs(
    text: str, *, min_words: int = LATIN_LEAK_MIN_CONSECUTIVE_WORDS
) -> list[str]:
    """Detect untranslated Latin-script sentence/paragraph runs (>= min_words consecutive words)."""
    runs: list[str] = []
    for match in _LATIN_LEAK_SPAN_RE.finditer(text):
        span = match.group(0).strip()
        if not span:
            continue
        words = _LATIN_LEAK_WORD_RE.findall(span)
        if len(words) >= min_words:
            runs.append(span)
    return runs


def count_source_chars(text: str, source_lang: str = "zh") -> int:
    """Count source-language script characters in text."""
    if not text:
        return 0
    normalized = normalize_source_lang(source_lang)
    resolved = detect_source_language(text) if normalized == "auto" else normalized
    profile = LANGUAGE_PROFILES[resolved]
    return len(profile.source_char_re.findall(text))


def find_leaked_source_chars(
    text: str, source_lang: str = "zh", target_lang: str = "en"
) -> list[str]:
    """Return genuine leftover source characters (or Latin runs on non-Latin targets)."""
    if not text:
        return []
    profile = get_language_profile(source_lang)
    target_norm = normalize_target_lang(target_lang)
    if (
        profile.code in _LATIN_SOURCE_LANGS
        and target_norm in _NON_LATIN_TARGET_LANGS
    ):
        return _find_latin_leak_runs(text)

    leak_re = profile.leak_char_re
    allowed_face_chars = KAOMOJI_HANZI_CHARS | (
        KAOMOJI_KANA_FACE_CHARS if profile.code == "ja" else set()
    )
    face_symbol_check = (
        KAOMOJI_NON_HANZI_FACE_SYMBOLS
        if profile.code == "ja"
        else KAOMOJI_FACE_SYMBOLS
    )

    def _mask_paren_kaomoji(match: re.Match[str]) -> str:
        span = match.group(0)
        leaked = leak_re.findall(span)
        if not leaked:
            return span
        if all(ch in allowed_face_chars for ch in leaked) and any(
            ch in face_symbol_check for ch in span
        ):
            return " " * len(span)
        return span

    masked = KAOMOJI_PAREN_RE.sub(_mask_paren_kaomoji, text)
    masked = KAOMOJI_CLUSTER_RE.sub(lambda m: " " * len(m.group(0)), masked)

    def _mask_token_kaomoji(match: re.Match[str]) -> str:
        tok = match.group(0)
        leaked = leak_re.findall(tok)
        if (
            leaked
            and all(ch in allowed_face_chars for ch in leaked)
            and any(ch in KAOMOJI_NON_HANZI_FACE_SYMBOLS for ch in tok)
        ):
            return " " * len(tok)
        return tok

    masked = re.sub(r"\S+", _mask_token_kaomoji, masked)
    masked = KAOMOJI_ISOLATED_CHAR_RE.sub(" ", masked)
    masked = RIDDLE_EQUATION_RE.sub(lambda m: " " * len(m.group(0)), masked)
    masked = QUOTED_SINGLE_HANZI_RE.sub(lambda m: " " * len(m.group(0)), masked)
    return leak_re.findall(masked)
