"""TTS Pronunciation Lexicon, CJK/Romanized phonetic heuristics, and SSML override engine."""

from __future__ import annotations

import hashlib
import html
import json
import os
import re
import threading
from pathlib import Path
from typing import Any

try:
    import app_paths
except ImportError:
    from src import app_paths

PRONUNCIATION_FILENAME = "pronunciation.json"

DEFAULT_CJK_PHONETICS: dict[str, str] = {
    # Chinese Pinyin / Xianxia / Wuxia staples routinely butchered by English TTS
    "Xiao": "Sh-yow",
    "Qi": "Chee",
    "Xianxia": "Shyen-shyah",
    "Wuxia": "Woo-shyah",
    "Dantian": "Dahn-tyen",
    "Zhou": "Joe",
    "Qin": "Chin",
    "Qing": "Ching",
    "Xuan": "Shwan",
    "Zhen": "Jen",
    "Shen": "Shun",
    "Qian": "Chyen",
    "Xue": "Shweh",
    "Yuan": "Yoo-ahn",
    "Dao": "Dow",
    "Daoist": "Dow-ist",
    "Jianghu": "Jyahng-hoo",
    "Shifu": "Sher-foo",
    "Shixiong": "Sher-shyong",
    "Shijie": "Sher-jyeh",
    "Shidi": "Sher-dee",
    "Shimei": "Sher-may",
    "Cang": "Tsahng",
    "Cao": "Tsow",
    "Xiang": "Shyahng",
    "Shao": "Show",
    "Xie": "Shyeh",
    "Qiu": "Chyoh",
    "Zhuge": "Joo-guh",
    "Sima": "Sih-mah",
    # Japanese / anime / light-novel staples
    "Nasu": "Nah-soo",
    "Onmyoji": "Ohn-myoh-jee",
    "Yokai": "Yoh-kai",
    "Kitsune": "Keet-soo-nay",
    # Korean / Murim / hunter web-novel staples
    "Murim": "Moo-reem",
    "Hyung": "Hyung",
    "Noona": "Noo-nah",
    "Sunbae": "Sun-bay",
    "Dokkaebi": "Dohk-kay-bee",
    "Ahjussi": "Ah-joo-shee",
    # Cultivation English terms commonly mispronounced
    "Nascent": "Nay-sent",
}

_DEFAULT_PHONETICS_LOWER: dict[str, str] = {
    k.lower(): v for k, v in DEFAULT_CJK_PHONETICS.items()
}

# Tricky romanized CJK / Japanese / Korean syllables that English TTS misreads.
_TRICKY_PINYIN_SYLLABLES: dict[str, str] = {
    "xiao": "Sh-yow",
    "xian": "Shyen",
    "xiang": "Shyahng",
    "xiong": "Shyong",
    "xuan": "Shwan",
    "xue": "Shweh",
    "xie": "Shyeh",
    "xia": "Shyah",
    "xin": "Shin",
    "xing": "Shing",
    "xiu": "Shyoh",
    "xun": "Shwin",
    "xu": "Shoo",
    "qi": "Chee",
    "qin": "Chin",
    "qing": "Ching",
    "qian": "Chyen",
    "qiang": "Chyahng",
    "qiao": "Chyow",
    "qiong": "Chyong",
    "qiu": "Chyoh",
    "quan": "Chwan",
    "que": "Chweh",
    "qun": "Chwin",
    "qu": "Choo",
    "zhou": "Joe",
    "zhen": "Jen",
    "zheng": "Jung",
    "zhao": "Jow",
    "zhang": "Jahng",
    "zhan": "Jahn",
    "zhai": "Jye",
    "zhong": "Johng",
    "zhu": "Joo",
    "zhua": "Jwah",
    "zhuai": "Jwye",
    "zhuan": "Jwahn",
    "zhuang": "Jwahng",
    "zhui": "Jway",
    "zhun": "Jwin",
    "zhuo": "Jwoh",
    "zhi": "Jer",
    "shen": "Shun",
    "shao": "Show",
    "cang": "Tsahng",
    "cao": "Tsow",
    "cai": "Tsye",
    "ceng": "Tsung",
    "cong": "Tsohng",
    "cou": "Tsoh",
    "cui": "Tsway",
    "cun": "Tswin",
    "cuo": "Tswoh",
    "yuan": "Yoo-ahn",
    "dao": "Dow",
    "jiang": "Jyahng",
    "jiao": "Jyow",
    "jie": "Jyeh",
    "jian": "Jyen",
    "juan": "Jwan",
    "jue": "Jweh",
    "zong": "Dzohng",
    "zou": "Dzoh",
    "zui": "Dzway",
    "zun": "Dzwin",
    "zuo": "Dzwoh",
}

# Supplementary non-tricky Pinyin syllables used ONLY for decomposing compound Pinyin words
# (e.g., "Qingxuan" -> "Qing" + "xuan", "Qiankun" -> "Qian" + "kun", "Lingqi" -> "Ling" + "qi").
_COMMON_PINYIN_SYLLABLES: dict[str, str] = {
    "ba": "bah",
    "bai": "bye",
    "ban": "bahn",
    "bang": "bahng",
    "bao": "bow",
    "bei": "bay",
    "ben": "bun",
    "beng": "bung",
    "bi": "bee",
    "bian": "byen",
    "biao": "byow",
    "bie": "byeh",
    "bin": "bin",
    "bing": "bing",
    "bo": "boh",
    "bu": "boo",
    "cha": "chah",
    "chai": "chye",
    "chan": "chahn",
    "chang": "chahng",
    "chao": "chow",
    "che": "chuh",
    "chen": "chun",
    "cheng": "chung",
    "chi": "cher",
    "chong": "chohng",
    "chou": "choh",
    "chu": "choo",
    "chuan": "chwahn",
    "chuang": "chwahng",
    "chui": "chway",
    "chun": "chwin",
    "chuo": "chwoh",
    "da": "dah",
    "dai": "dye",
    "dan": "dahn",
    "dang": "dahng",
    "de": "duh",
    "deng": "dung",
    "di": "dee",
    "dian": "dyen",
    "diao": "dyow",
    "die": "dyeh",
    "ding": "ding",
    "diu": "dyoh",
    "dong": "dohng",
    "dou": "doh",
    "du": "doo",
    "duan": "dwahn",
    "dui": "dway",
    "dun": "dwin",
    "duo": "dwoh",
    "fa": "fah",
    "fan": "fahn",
    "fang": "fahng",
    "fei": "fay",
    "fen": "fun",
    "feng": "fung",
    "fo": "foh",
    "fou": "foh",
    "fu": "foo",
    "ga": "gah",
    "gai": "gye",
    "gan": "gahn",
    "gang": "gahng",
    "gao": "gow",
    "ge": "guh",
    "gei": "gay",
    "gen": "gun",
    "geng": "gung",
    "gong": "gohng",
    "gou": "goh",
    "gu": "goo",
    "gua": "gwah",
    "guai": "gwye",
    "guan": "gwahn",
    "guang": "gwahng",
    "gui": "gway",
    "gun": "gwin",
    "guo": "gwoh",
    "ha": "hah",
    "hai": "hye",
    "han": "hahn",
    "hang": "hahng",
    "hao": "how",
    "he": "huh",
    "hei": "hay",
    "hen": "hun",
    "heng": "hung",
    "hong": "hohng",
    "hou": "hoh",
    "hu": "hoo",
    "hua": "hwah",
    "huai": "hwye",
    "huan": "hwahn",
    "huang": "hwahng",
    "hui": "hway",
    "hun": "hwin",
    "huo": "hwoh",
    "ji": "jee",
    "jia": "jyah",
    "jin": "jin",
    "jing": "jing",
    "jiong": "jyong",
    "jiu": "jyoh",
    "ju": "joo",
    "jun": "jwin",
    "ka": "kah",
    "kai": "kye",
    "kan": "kahn",
    "kang": "kahng",
    "kao": "kow",
    "ke": "kuh",
    "ken": "kun",
    "keng": "kung",
    "kong": "kohng",
    "kou": "koh",
    "ku": "koo",
    "kua": "kwah",
    "kuai": "kwye",
    "kuan": "kwahn",
    "kuang": "kwahng",
    "kui": "kway",
    "kun": "koon",
    "kuo": "kwoh",
    "la": "lah",
    "lai": "lye",
    "lan": "lahn",
    "lang": "lahng",
    "lao": "low",
    "le": "luh",
    "lei": "lay",
    "leng": "lung",
    "li": "lee",
    "lia": "lyah",
    "lian": "lyen",
    "liang": "lyahng",
    "liao": "lyow",
    "lie": "lyeh",
    "lin": "lin",
    "ling": "ling",
    "liu": "lyoh",
    "long": "lohng",
    "lou": "loh",
    "lu": "loo",
    "luan": "lwahn",
    "lun": "lwin",
    "luo": "lwoh",
    "ma": "mah",
    "mai": "mye",
    "man": "mahn",
    "mang": "mahng",
    "mao": "mow",
    "me": "muh",
    "mei": "may",
    "men": "mun",
    "meng": "mung",
    "mi": "mee",
    "mian": "myen",
    "miao": "myow",
    "mie": "myeh",
    "min": "min",
    "ming": "ming",
    "miu": "myoh",
    "mo": "moh",
    "mou": "moh",
    "mu": "moo",
    "na": "nah",
    "nai": "nye",
    "nan": "nahn",
    "nang": "nahng",
    "nao": "now",
    "ne": "nuh",
    "nei": "nay",
    "nen": "nun",
    "neng": "nung",
    "ni": "nee",
    "nian": "nyen",
    "niang": "nyahng",
    "niao": "nyow",
    "nie": "nyeh",
    "nin": "nin",
    "ning": "ning",
    "niu": "nyoh",
    "nong": "nohng",
    "nu": "noo",
    "nuan": "nwahn",
    "nuo": "nwoh",
    "pa": "pah",
    "pai": "pye",
    "pan": "pahn",
    "pang": "pahng",
    "pao": "pow",
    "pei": "pay",
    "pen": "pun",
    "peng": "pung",
    "pi": "pee",
    "pian": "pyen",
    "piao": "pyow",
    "pie": "pyeh",
    "pin": "pin",
    "ping": "ping",
    "po": "poh",
    "pou": "poh",
    "pu": "poo",
    "ran": "rahn",
    "rang": "rahng",
    "rao": "row",
    "re": "ruh",
    "ren": "run",
    "reng": "rung",
    "ri": "rer",
    "rong": "rohng",
    "rou": "roh",
    "ru": "roo",
    "ruan": "rwahn",
    "rui": "rway",
    "run": "rwin",
    "ruo": "rwoh",
    "sa": "sah",
    "sai": "sye",
    "san": "sahn",
    "sang": "sahng",
    "sao": "sow",
    "se": "suh",
    "sen": "sun",
    "seng": "sung",
    "sha": "shah",
    "shai": "shye",
    "shan": "shahn",
    "shang": "shahng",
    "she": "shuh",
    "shei": "shay",
    "sheng": "shung",
    "shi": "sher",
    "shou": "shoh",
    "shu": "shoo",
    "shua": "shwah",
    "shuai": "shwye",
    "shuan": "shwahn",
    "shuang": "shwahng",
    "shui": "shway",
    "shun": "shwin",
    "shuo": "shwoh",
    "si": "sih",
    "song": "sohng",
    "sou": "soh",
    "su": "soo",
    "suan": "swahn",
    "sui": "sway",
    "sun": "swin",
    "suo": "swoh",
    "ta": "tah",
    "tai": "tye",
    "tan": "tahn",
    "tang": "tahng",
    "tao": "tow",
    "te": "tuh",
    "teng": "tung",
    "ti": "tee",
    "tian": "tyen",
    "tiao": "tyow",
    "tie": "tyeh",
    "ting": "ting",
    "tong": "tohng",
    "tou": "toh",
    "tu": "too",
    "tuan": "twahn",
    "tui": "tway",
    "tun": "twin",
    "tuo": "twoh",
    "wa": "wah",
    "wai": "wye",
    "wan": "wahn",
    "wang": "wahng",
    "wei": "way",
    "wen": "wun",
    "weng": "wung",
    "wo": "woh",
    "wu": "woo",
    "xi": "shee",
    "ya": "yah",
    "yan": "yahn",
    "yang": "yahng",
    "yao": "yow",
    "ye": "yeh",
    "yi": "yee",
    "yin": "yin",
    "ying": "ying",
    "yong": "yohng",
    "you": "yoh",
    "yu": "yoo",
    "yue": "yweh",
    "yun": "ywin",
    "za": "dzah",
    "zai": "dzye",
    "zan": "dzahn",
    "zang": "dzahng",
    "zao": "dzow",
    "ze": "dzuh",
    "zei": "dzay",
    "zen": "dzun",
    "zeng": "dzung",
    "zi": "dzih",
    "zu": "dzoo",
    "zuan": "dzwahn",
}

_ALL_PINYIN_SYLLABLES: dict[str, str] = {
    **_COMMON_PINYIN_SYLLABLES,
    **{k: v.lower() for k, v in _TRICKY_PINYIN_SYLLABLES.items()},
}

# Distinctive Korean & Japanese romanized proper-noun tokens / syllables.
_KR_JP_TOKEN_PHONETICS: dict[str, str] = {
    "baek": "Bek",
    "seung": "Sung",
    "hye": "Hyeh",
    "hyeon": "Hyun",
    "gyeong": "Gyung",
    "kyeong": "Kyung",
    "jeong": "Jung",
    "seok": "Suk",
    "yeon": "Yun",
    "chae": "Chay",
    "jae": "Jay",
    "tae": "Tay",
    "choi": "Chweh",
    "kwon": "Kwahn",
    "hwang": "Hwahng",
    "ryu": "Ryoo",
    "eun": "Oon",
    "kyou": "Kyoh",
    "ryou": "Ryoh",
    "daimyo": "Dye-myoh",
    "shinobi": "Shee-noh-bee",
    "shinigami": "Shee-nee-gah-mee",
    "kouhai": "Koh-hai",
    "senpai": "Sen-pai",
    "sensei": "Sen-say",
}

# Standalone tokens from _TRICKY_PINYIN_SYLLABLES that could collide with English words if
# matched without CJK source context.
_AMBIGUOUS_STANDALONE_ENGLISH: frozenset[str] = frozenset(
    {
        "xi",  # Roman numeral XI
        "qu",
        "xu",
        "ju",
        "zu",
    }
)

_ENGLISH_COMPOUND_SAFEGUARD: frozenset[str] = frozenset(
    {
        "quanta",
        "quango",
        "queer",
        "cacao",
        "canto",
        "canton",
        "shaman",
        "shogun",
        "daunt",
        "zombie",
    }
)

_TOKEN_SPLIT_RE = re.compile(r"([A-Za-z]+)")
_CJK_CHAR_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]")
_HANZI_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
_KANA_RE = re.compile(r"[\u3040-\u30ff]")
_HANGUL_RE = re.compile(r"[\uac00-\ud7af]")
_LATIN_RE = re.compile(r"[A-Za-z]")


def _contains_cjk(text: str) -> bool:
    """Return True if `text` contains Hanzi, Kana, or Hangul characters."""
    return bool(_CJK_CHAR_RE.search(text or ""))


def _apply_case(matched: str, replacement: str) -> str:
    """Preserve surface capitalization of `matched` onto `replacement`."""
    if not matched or not replacement:
        return replacement
    if matched.isupper():
        return replacement.upper()
    if matched.islower():
        return replacement.lower()

    m_words = matched.split(" ")
    r_words = replacement.split(" ")
    if len(m_words) == len(r_words) and len(m_words) > 1:
        out_words: list[str] = []
        for mw, rw in zip(m_words, r_words):
            if not rw:
                out_words.append(rw)
            elif mw.isupper():
                out_words.append(rw.upper())
            elif mw.islower():
                out_words.append(rw.lower())
            elif mw and mw[0].isupper():
                out_words.append(rw[0].upper() + rw[1:])
            else:
                out_words.append(rw)
        return " ".join(out_words)

    if matched[0].isupper():
        return replacement[0].upper() + replacement[1:]
    return replacement


def _segment_pinyin_word(lower_word: str) -> list[str] | None:
    """Segment a lowercase romanized word completely into valid Pinyin syllables (longest-first DP)."""
    n = len(lower_word)
    if n < 2 or not lower_word.isalpha():
        return None

    # dp[i] holds the optimal (fewest-syllable) list of syllables for lower_word[i:]
    dp: list[list[str] | None] = [None] * (n + 1)
    dp[n] = []
    max_syl_len = 6

    for i in range(n - 1, -1, -1):
        best: list[str] | None = None
        for end in range(min(n, i + max_syl_len), i + 1, -1):
            piece = lower_word[i:end]
            if piece in _ALL_PINYIN_SYLLABLES and dp[end] is not None:
                cand = [piece, *dp[end]]
                if best is None or len(cand) < len(best):
                    best = cand
        dp[i] = best

    return dp[0]


def _guess_single_token(token: str, *, source_term: str = "") -> str | None:
    """Return a phonetic hint for a single alphabetic token, or None if no override is needed."""
    low = token.lower()
    if not low:
        return None

    has_hanzi = bool(_HANZI_RE.search(source_term or ""))
    has_kana = bool(_KANA_RE.search(source_term or ""))
    has_hangul = bool(_HANGUL_RE.search(source_term or ""))

    if low in _DEFAULT_PHONETICS_LOWER:
        return _apply_case(token, _DEFAULT_PHONETICS_LOWER[low])

    if low in _TRICKY_PINYIN_SYLLABLES:
        if low in _AMBIGUOUS_STANDALONE_ENGLISH and not has_hanzi:
            return None
        return _apply_case(token, _TRICKY_PINYIN_SYLLABLES[low])

    if low in _KR_JP_TOKEN_PHONETICS:
        return _apply_case(token, _KR_JP_TOKEN_PHONETICS[low])

    # Compound Pinyin word (e.g. "Qingxuan", "Xuanyuan", "Xiaoyao", "Qiankun", "Shenzhou").
    if len(low) >= 4 and low not in _ENGLISH_COMPOUND_SAFEGUARD:
        syllables = _segment_pinyin_word(low)
        if syllables and len(syllables) >= 2:
            has_tricky = any(s in _TRICKY_PINYIN_SYLLABLES for s in syllables)
            if has_tricky:
                rendered_parts = [
                    _TRICKY_PINYIN_SYLLABLES[s].lower()
                    if s in _TRICKY_PINYIN_SYLLABLES
                    else _ALL_PINYIN_SYLLABLES[s]
                    for s in syllables
                ]
                joined = "-".join(rendered_parts)
                return _apply_case(token, joined)

    # Japanese romanized heuristics when source_term explicitly contains Kana.
    if has_kana and len(low) >= 3:
        jp_mapped = low
        changed = False
        for src_seq, dst_seq in (("tsu", "tsoo"), ("ou", "oh"), ("ei", "ay")):
            if src_seq in jp_mapped:
                jp_mapped = jp_mapped.replace(src_seq, dst_seq)
                changed = True
        if changed:
            return _apply_case(token, jp_mapped)

    # Korean romanized compound heuristics when source_term explicitly contains Hangul.
    if has_hangul and len(low) >= 4:
        for kr_syl, kr_ph in (
            ("gyeong", "gyung"),
            ("kyeong", "kyung"),
            ("hyeon", "hyun"),
            ("jeong", "jung"),
            ("seung", "sung"),
            ("baek", "bek"),
            ("seok", "suk"),
            ("yeon", "yun"),
            ("chae", "chay"),
            ("jae", "jay"),
            ("tae", "tay"),
            ("hye", "hyeh"),
        ):
            if low.startswith(kr_syl) and len(low) > len(kr_syl):
                rest = low[len(kr_syl) :]
                return _apply_case(token, f"{kr_ph}-{rest}")
            if low.endswith(kr_syl) and len(low) > len(kr_syl):
                head = low[: -len(kr_syl)]
                return _apply_case(token, f"{head}-{kr_ph}")

    return None


def guess_phonetic_hint(term: str, source_term: str = "") -> str:
    """Generate a phonetic respelling hint for Pinyin/CJK/Japanese/Korean romanized proper nouns."""
    cleaned = str(term or "").strip()
    if not cleaned:
        return ""

    # Whole-term exact match against curated dictionary first.
    exact = _DEFAULT_PHONETICS_LOWER.get(cleaned.lower())
    if exact is not None:
        return _apply_case(cleaned, exact)

    if not _LATIN_RE.search(cleaned):
        return ""

    parts = _TOKEN_SPLIT_RE.split(cleaned)
    changed = False
    out_parts: list[str] = []
    for part in parts:
        if not part:
            continue
        if part.isalpha():
            hint = _guess_single_token(part, source_term=source_term)
            if hint is not None:
                out_parts.append(hint)
                changed = True
            else:
                out_parts.append(part)
        else:
            out_parts.append(part)

    if not changed:
        return ""
    return "".join(out_parts)


def _normalize_entry(raw: Any) -> dict[str, Any] | None:
    """Validate and normalize a single pronunciation lexicon entry dict."""
    if not isinstance(raw, dict):
        return None
    term = str(raw.get("term") or "").strip()
    if not term:
        return None
    phonetic = str(raw.get("phonetic") or "").strip()
    ipa = str(raw.get("ipa") or "").strip()
    source = str(raw.get("source") or "manual").strip() or "manual"
    notes = str(raw.get("notes") or "").strip()
    enabled_raw = raw.get("enabled", True)
    enabled = bool(enabled_raw) if not isinstance(enabled_raw, str) else (
        enabled_raw.strip().lower() not in ("false", "0", "no", "off", "")
    )
    return {
        "term": term,
        "phonetic": phonetic,
        "ipa": ipa,
        "source": source,
        "notes": notes,
        "enabled": enabled,
    }


def _normalize_lexicon_payload(payload: Any) -> dict[str, Any]:
    """Normalize a lexicon payload into `{"version": 1, "entries": [...]}`."""
    raw_entries: list[Any] = []
    if isinstance(payload, dict):
        maybe = payload.get("entries")
        if isinstance(maybe, list):
            raw_entries = maybe
    elif isinstance(payload, list):
        raw_entries = payload

    dedup: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for item in raw_entries:
        norm = _normalize_entry(item)
        if norm is None:
            continue
        key = norm["term"].lower()
        if key not in dedup:
            order.append(key)
        dedup[key] = norm

    return {
        "version": 1,
        "entries": [dedup[k] for k in order],
    }


def load_pronunciation_lexicon(book_dir: Path) -> dict[str, Any]:
    """Load `work/<slug>/pronunciation.json`, returning a normalized empty lexicon if absent."""
    lex_path = Path(book_dir) / PRONUNCIATION_FILENAME
    if not lex_path.is_file():
        return {"version": 1, "entries": []}
    try:
        raw = json.loads(lex_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"version": 1, "entries": []}
    return _normalize_lexicon_payload(raw)


def save_pronunciation_lexicon(book_dir: Path, payload: dict[str, Any]) -> dict[str, Any]:
    """Validate, normalize, and atomically write `work/<slug>/pronunciation.json`."""
    normalized = _normalize_lexicon_payload(payload)
    book_path = Path(book_dir)
    book_path.mkdir(parents=True, exist_ok=True)
    target = book_path / PRONUNCIATION_FILENAME
    tmp = target.with_name(f"{target.name}.tmp.{os.getpid()}.{threading.get_ident()}")
    serialized = (json.dumps(normalized, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    try:
        with tmp.open("wb") as fh:
            fh.write(serialized)
            fh.flush()
            os.fsync(fh.fileno())
        app_paths.replace_file_with_retry(tmp, target)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
    return normalized


def auto_seed_pronunciation_from_bible(
    bible: dict[str, Any],
    *,
    existing: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Auto-seed pronunciation entries from Story Bible while preserving all user-edited entries."""
    base = _normalize_lexicon_payload(existing) if existing is not None else {"version": 1, "entries": []}
    merged_entries: list[dict[str, Any]] = [dict(e) for e in base["entries"]]
    seen_lower: set[str] = {e["term"].lower() for e in merged_entries}

    if not isinstance(bible, dict):
        return {"version": 1, "entries": merged_entries}

    def _maybe_add(
        term: str,
        *,
        explicit_phonetic: str = "",
        explicit_ipa: str = "",
        source_term: str = "",
        source_kind: str = "story_bible",
        notes: str = "",
    ) -> None:
        clean_term = str(term or "").strip()
        if not clean_term:
            return
        key = clean_term.lower()
        if key in seen_lower:
            return
        phonetic = str(explicit_phonetic or "").strip()
        ipa = str(explicit_ipa or "").strip()
        if not phonetic:
            phonetic = guess_phonetic_hint(clean_term, source_term=source_term)
        if not phonetic and not ipa:
            return
        seen_lower.add(key)
        merged_entries.append(
            {
                "term": clean_term,
                "phonetic": phonetic,
                "ipa": ipa,
                "source": source_kind,
                "notes": notes.strip(),
                "enabled": True,
            }
        )

    # 1) Characters (canonical English names + Latin aliases)
    raw_chars = bible.get("characters")
    if isinstance(raw_chars, list):
        for ch in raw_chars:
            if not isinstance(ch, dict):
                continue
            en_name = str(ch.get("en") or "").strip()
            zh_name = str(ch.get("zh") or "").strip()
            explicit_pron = str(ch.get("pronunciation") or "").strip()
            explicit_ipa = str(ch.get("ipa") or "").strip()
            role = str(ch.get("role") or "").strip()
            note_bits = [bit for bit in (zh_name, role) if bit]
            note_str = f"Character ({', '.join(note_bits)})" if note_bits else "Character"
            if en_name:
                _maybe_add(
                    en_name,
                    explicit_phonetic=explicit_pron,
                    explicit_ipa=explicit_ipa,
                    source_term=zh_name,
                    source_kind="character",
                    notes=note_str,
                )
            raw_aliases = ch.get("aliases")
            if isinstance(raw_aliases, list):
                for alias in raw_aliases:
                    alias_str = str(alias or "").strip()
                    if not alias_str or not _LATIN_RE.search(alias_str):
                        continue
                    _maybe_add(
                        alias_str,
                        source_term=zh_name,
                        source_kind="alias",
                        notes=f"Alias of {en_name}" if en_name else "Character alias",
                    )

    # 2) Hierarchies (cultivation/ranking tiers)
    raw_hierarchies = bible.get("hierarchies")
    if isinstance(raw_hierarchies, list):
        for ladder in raw_hierarchies:
            if not isinstance(ladder, dict):
                continue
            ladder_name = str(ladder.get("name") or "").strip()
            tiers = ladder.get("tiers")
            if not isinstance(tiers, list):
                continue
            for tier in tiers:
                if not isinstance(tier, dict):
                    continue
                en_tier = str(tier.get("en") or "").strip()
                zh_tier = str(tier.get("zh") or "").strip()
                explicit_pron = str(tier.get("pronunciation") or "").strip()
                explicit_ipa = str(tier.get("ipa") or "").strip()
                note_bits = [bit for bit in (ladder_name, zh_tier) if bit]
                note_str = f"Hierarchy ({' - '.join(note_bits)})" if note_bits else "Hierarchy tier"
                if en_tier:
                    _maybe_add(
                        en_tier,
                        explicit_phonetic=explicit_pron,
                        explicit_ipa=explicit_ipa,
                        source_term=zh_tier,
                        source_kind="hierarchy",
                        notes=note_str,
                    )

    # 3) Lore entries (realms, sects, skills, items, concepts)
    raw_lore = bible.get("lore_entries")
    if not isinstance(raw_lore, list):
        raw_lore = bible.get("glossary")
    if isinstance(raw_lore, list):
        for entry in raw_lore:
            if not isinstance(entry, dict):
                continue
            en_term = str(entry.get("en") or "").strip()
            zh_term = str(entry.get("zh") or "").strip()
            topic = str(entry.get("topic") or "").strip()
            explicit_pron = str(entry.get("pronunciation") or "").strip()
            explicit_ipa = str(entry.get("ipa") or "").strip()
            note_bits = [bit for bit in (topic, zh_term) if bit]
            note_str = f"Lore ({' - '.join(note_bits)})" if note_bits else "Lore term"
            if en_term:
                _maybe_add(
                    en_term,
                    explicit_phonetic=explicit_pron,
                    explicit_ipa=explicit_ipa,
                    source_term=zh_term,
                    source_kind="lore",
                    notes=note_str,
                )

    return {"version": 1, "entries": merged_entries}


def _build_whole_word_pattern(term: str) -> str:
    """Build a regex fragment matching `term` on whole-word boundaries."""
    escaped = re.escape(term)
    if _contains_cjk(term):
        return escaped
    prefix = r"(?<!\w)" if (term[0].isalnum() or term[0] == "_") else ""
    suffix = r"(?!\w)" if (term[-1].isalnum() or term[-1] == "_") else ""
    return f"{prefix}{escaped}{suffix}"


def apply_pronunciation_lexicon(
    text: str,
    entries: list[dict[str, Any]],
    *,
    use_ssml: bool = False,
) -> str:
    """Apply longest-match whole-word case-preserving phonetic or IPA SSML overrides."""
    if not text or not entries:
        return text

    active_by_lower: dict[str, dict[str, Any]] = {}
    for raw in entries:
        norm = _normalize_entry(raw)
        if norm is None or not norm["enabled"]:
            continue
        if use_ssml:
            if not norm["ipa"] and not norm["phonetic"]:
                continue
        else:
            if not norm["phonetic"]:
                continue
        active_by_lower[norm["term"].lower()] = norm

    if not active_by_lower:
        return text

    # Longest terms first so multi-word or longer terms win over substrings (e.g. Daoist > Dao).
    sorted_entries = sorted(
        active_by_lower.values(),
        key=lambda e: len(e["term"]),
        reverse=True,
    )
    pattern = re.compile(
        "|".join(_build_whole_word_pattern(e["term"]) for e in sorted_entries),
        re.IGNORECASE,
    )

    def _replace(match: re.Match[str]) -> str:
        matched = match.group(0)
        entry = active_by_lower.get(matched.lower())
        if entry is None:
            return matched
        if use_ssml and entry["ipa"]:
            escaped_ph = html.escape(entry["ipa"], quote=True)
            escaped_txt = html.escape(matched, quote=False)
            return f'<phoneme alphabet="ipa" ph="{escaped_ph}">{escaped_txt}</phoneme>'
        phonetic = entry["phonetic"]
        if not phonetic:
            return matched
        return _apply_case(matched, phonetic)

    return pattern.sub(_replace, text)


def lexicon_fingerprint(entries: list[dict[str, Any]] | None) -> str:
    """Return a deterministic SHA-256 fingerprint of active pronunciation rules (or `""` if none)."""
    if not entries:
        return ""
    active: list[tuple[str, str, str]] = []
    for raw in entries:
        norm = _normalize_entry(raw)
        if norm is None or not norm["enabled"]:
            continue
        if not norm["phonetic"] and not norm["ipa"]:
            continue
        active.append((norm["term"].lower(), norm["phonetic"], norm["ipa"]))
    if not active:
        return ""
    active.sort()
    payload = json.dumps(active, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()
