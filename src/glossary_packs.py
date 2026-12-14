"""Legal genre starter glossary packs and stripped portable safe-glossary utilities."""

from __future__ import annotations

import copy
import csv
import io
import json
import sys
from pathlib import Path
from typing import Any

_SRC_DIR = Path(__file__).resolve().parent
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

import qa_utils  # noqa: E402

SAFE_GLOSSARY_SCHEMA = "lorelock.safe_glossary.v1"
MAX_DISCOVERED_TOPICS = 20

BUILTIN_GLOSSARY_PACKS: dict[str, dict[str, Any]] = {
    "xianxia_cultivation": {
        "id": "xianxia_cultivation",
        "name": "Xianxia & Cultivation (ZH)",
        "lang": "zh",
        "description": (
            "Core Chinese cultivation realms, Daoist terminology, sect ranks, and "
            "classic xianxia proper terms."
        ),
        "builtin": True,
        "world_profile": {
            "genre": "Xianxia / Cultivation Fantasy",
            "tone": "Evocative, mythic, and formal martial-Daoist prose",
            "naming_rules": (
                "Keep Chinese personal names in Pinyin (Surname Given-name), use established "
                "English cultivation realm names, and translate sect titles consistently."
            ),
            "discovered_topics": [
                "realms",
                "cultivation",
                "sects",
                "artifacts",
                "alchemy",
                "formations",
                "beasts",
                "locations",
            ],
        },
        "characters": [],
        "hierarchies": [
            {
                "name": "Cultivation Realm",
                "tiers": [
                    {"order": 1, "zh": "练气", "en": "Qi Condensation"},
                    {"order": 2, "zh": "筑基", "en": "Foundation Establishment"},
                    {"order": 3, "zh": "金丹", "en": "Golden Core"},
                    {"order": 4, "zh": "元婴", "en": "Nascent Soul"},
                    {"order": 5, "zh": "化神", "en": "Spirit Severing"},
                    {"order": 6, "zh": "炼虚", "en": "Void Refinement"},
                    {"order": 7, "zh": "合体", "en": "Body Integration"},
                    {"order": 8, "zh": "大乘", "en": "Mahayana"},
                    {"order": 9, "zh": "渡劫", "en": "Tribulation"},
                ],
            }
        ],
        "lore_entries": [
            {"topic": "cultivation", "zh": "灵气", "en": "Spiritual Qi"},
            {"topic": "alchemy", "zh": "丹药", "en": "Elixir Pill"},
            {"topic": "cultivation", "zh": "灵石", "en": "Spirit Stone"},
            {"topic": "artifacts", "zh": "储物袋", "en": "Storage Pouch"},
            {"topic": "artifacts", "zh": "法宝", "en": "Magic Treasure"},
            {"topic": "formations", "zh": "阵法", "en": "Formation Array"},
            {"topic": "locations", "zh": "洞府", "en": "Cave Abode"},
            {"topic": "artifacts", "zh": "玉简", "en": "Jade Slip"},
            {"topic": "cultivation", "zh": "心魔", "en": "Heart Demon"},
            {"topic": "cultivation", "zh": "飞升", "en": "Ascension"},
            {"topic": "sects", "zh": "宗门", "en": "Sect"},
            {"topic": "sects", "zh": "长老", "en": "Elder"},
            {"topic": "sects", "zh": "师兄", "en": "Senior Brother"},
            {"topic": "sects", "zh": "师姐", "en": "Senior Sister"},
            {"topic": "sects", "zh": "师弟", "en": "Junior Brother"},
            {"topic": "sects", "zh": "师妹", "en": "Junior Sister"},
            {"topic": "sects", "zh": "师尊", "en": "Master"},
            {"topic": "cultivation", "zh": "道友", "en": "Fellow Daoist"},
            {"topic": "beasts", "zh": "妖兽", "en": "Demonic Beast"},
            {"topic": "locations", "zh": "秘境", "en": "Secret Realm"},
        ],
    },
    "wuxia_jianghu": {
        "id": "wuxia_jianghu",
        "name": "Wuxia & Jianghu (ZH)",
        "lang": "zh",
        "description": (
            "Traditional Chinese martial arts realms, jianghu factions, internal energy "
            "concepts, and period idioms."
        ),
        "builtin": True,
        "world_profile": {
            "genre": "Wuxia / Martial Arts",
            "tone": "Chivalric, crisp, and grounded historical martial prose",
            "naming_rules": (
                "Keep character names in Pinyin, preserve Jianghu and Qinggong where iconic, "
                "and render martial titles naturally in English."
            ),
            "discovered_topics": [
                "realms",
                "martial_arts",
                "factions",
                "titles",
                "weapons",
                "currency",
                "locations",
            ],
        },
        "characters": [],
        "hierarchies": [
            {
                "name": "Martial Realm",
                "tiers": [
                    {"order": 1, "zh": "三流", "en": "Third-Rate"},
                    {"order": 2, "zh": "二流", "en": "Second-Rate"},
                    {"order": 3, "zh": "一流", "en": "First-Rate"},
                    {"order": 4, "zh": "后天", "en": "Acquired Realm"},
                    {"order": 5, "zh": "先天", "en": "Innate Realm"},
                    {"order": 6, "zh": "宗师", "en": "Grandmaster"},
                    {"order": 7, "zh": "大宗师", "en": "Great Grandmaster"},
                ],
            }
        ],
        "lore_entries": [
            {"topic": "locations", "zh": "江湖", "en": "Jianghu"},
            {"topic": "factions", "zh": "武林", "en": "Martial World"},
            {"topic": "martial_arts", "zh": "内力", "en": "Internal Force"},
            {"topic": "martial_arts", "zh": "真气", "en": "True Qi"},
            {"topic": "martial_arts", "zh": "轻功", "en": "Qinggong"},
            {"topic": "titles", "zh": "掌门", "en": "Sect Leader"},
            {"topic": "titles", "zh": "帮主", "en": "Guild Master"},
            {"topic": "locations", "zh": "客栈", "en": "Inn"},
            {"topic": "currency", "zh": "银两", "en": "Silver Taels"},
            {"topic": "martial_arts", "zh": "闭关", "en": "Secluded Cultivation"},
            {"topic": "martial_arts", "zh": "走火入魔", "en": "Qi Deviation"},
            {"topic": "martial_arts", "zh": "点穴", "en": "Acupoint Strike"},
            {"topic": "weapons", "zh": "暗器", "en": "Hidden Weapon"},
            {"topic": "titles", "zh": "侠客", "en": "Knight-Errant"},
            {"topic": "factions", "zh": "镖局", "en": "Escort Agency"},
            {"topic": "titles", "zh": "盟主", "en": "Alliance Chief"},
        ],
    },
    "urban_system": {
        "id": "urban_system",
        "name": "Urban / System / Infinite Flow (ZH)",
        "lang": "zh",
        "description": (
            "LitRPG system UI ranks, quests, instance dungeons, talents, and modern "
            "Chinese urban/infinite-flow terminology."
        ),
        "builtin": True,
        "world_profile": {
            "genre": "Urban Fantasy / LitRPG System / Infinite Flow",
            "tone": "Fast-paced, sharp, and punchy modern prose with clean UI formatting",
            "naming_rules": (
                "Render system ranks with clean hyphenated grades (e.g., S-Rank) and format "
                "system notifications cleanly in brackets."
            ),
            "discovered_topics": [
                "ranks",
                "system_ui",
                "quests",
                "abilities",
                "items",
                "currencies",
                "instances",
            ],
        },
        "characters": [],
        "hierarchies": [
            {
                "name": "System Grade",
                "tiers": [
                    {"order": 1, "zh": "F级", "en": "F-Rank"},
                    {"order": 2, "zh": "E级", "en": "E-Rank"},
                    {"order": 3, "zh": "D级", "en": "D-Rank"},
                    {"order": 4, "zh": "C级", "en": "C-Rank"},
                    {"order": 5, "zh": "B级", "en": "B-Rank"},
                    {"order": 6, "zh": "A级", "en": "A-Rank"},
                    {"order": 7, "zh": "S级", "en": "S-Rank"},
                    {"order": 8, "zh": "SS级", "en": "SS-Rank"},
                    {"order": 9, "zh": "SSS级", "en": "SSS-Rank"},
                ],
            }
        ],
        "lore_entries": [
            {"topic": "system_ui", "zh": "系统", "en": "System"},
            {"topic": "system_ui", "zh": "属性面板", "en": "Status Panel"},
            {"topic": "instances", "zh": "副本", "en": "Instance"},
            {"topic": "quests", "zh": "主线任务", "en": "Main Quest"},
            {"topic": "quests", "zh": "支线任务", "en": "Side Quest"},
            {"topic": "currencies", "zh": "积分", "en": "System Points"},
            {"topic": "system_ui", "zh": "系统商城", "en": "System Shop"},
            {"topic": "items", "zh": "新手礼包", "en": "Starter Pack"},
            {"topic": "system_ui", "zh": "签到", "en": "Daily Check-In"},
            {"topic": "abilities", "zh": "天赋", "en": "Talent"},
            {"topic": "system_ui", "zh": "称号", "en": "Title"},
            {"topic": "abilities", "zh": "技能", "en": "Skill"},
            {"topic": "abilities", "zh": "觉醒", "en": "Awakening"},
            {"topic": "items", "zh": "空间背包", "en": "Spatial Inventory"},
        ],
    },
    "ja_isekai_fantasy": {
        "id": "ja_isekai_fantasy",
        "name": "Isekai & Light Novel Fantasy (JA)",
        "lang": "ja",
        "description": (
            "Japanese light-novel adventurer ranks, guild terminology, magic items, and "
            "isekai staples."
        ),
        "builtin": True,
        "world_profile": {
            "genre": "Isekai / Japanese Light Novel Fantasy",
            "tone": "Crisp, readable light-novel narrative voice with natural dialogue",
            "naming_rules": (
                "Use standard English fantasy renderings for katakana loanwords and keep "
                "adventurer ranks uniform."
            ),
            "discovered_topics": [
                "ranks",
                "guilds",
                "magic",
                "skills",
                "items",
                "locations",
                "titles",
            ],
        },
        "characters": [],
        "hierarchies": [
            {
                "name": "Adventurer Rank",
                "tiers": [
                    {"order": 1, "zh": "Fランク", "en": "F-Rank"},
                    {"order": 2, "zh": "Eランク", "en": "E-Rank"},
                    {"order": 3, "zh": "Dランク", "en": "D-Rank"},
                    {"order": 4, "zh": "Cランク", "en": "C-Rank"},
                    {"order": 5, "zh": "Bランク", "en": "B-Rank"},
                    {"order": 6, "zh": "Aランク", "en": "A-Rank"},
                    {"order": 7, "zh": "Sランク", "en": "S-Rank"},
                ],
            }
        ],
        "lore_entries": [
            {"topic": "guilds", "zh": "冒険者", "en": "Adventurer"},
            {"topic": "guilds", "zh": "ギルド", "en": "Guild"},
            {"topic": "magic", "zh": "魔力", "en": "Mana"},
            {"topic": "skills", "zh": "スキル", "en": "Skill"},
            {"topic": "skills", "zh": "ステータス", "en": "Status Window"},
            {"topic": "locations", "zh": "ダンジョン", "en": "Dungeon"},
            {"topic": "titles", "zh": "魔王", "en": "Demon Lord"},
            {"topic": "titles", "zh": "勇者", "en": "Hero"},
            {"topic": "magic", "zh": "転生", "en": "Reincarnation"},
            {"topic": "magic", "zh": "召喚", "en": "Summoning"},
            {"topic": "skills", "zh": "鑑定", "en": "Appraisal"},
            {"topic": "items", "zh": "アイテムボックス", "en": "Item Box"},
            {"topic": "items", "zh": "ポーション", "en": "Potion"},
            {"topic": "items", "zh": "魔石", "en": "Magic Stone"},
            {"topic": "titles", "zh": "聖女", "en": "Saintess"},
            {"topic": "locations", "zh": "王国", "en": "Kingdom"},
        ],
    },
    "ko_hunter_system": {
        "id": "ko_hunter_system",
        "name": "Hunter / Gate / Dungeon (KO)",
        "lang": "ko",
        "description": (
            "Korean modern-dungeon hunter ranks, gates, raids, mana crystals, and status "
            "window terminology."
        ),
        "builtin": True,
        "world_profile": {
            "genre": "Korean Hunter / Gate / Dungeon Action",
            "tone": "Tense, modern, and cinematic action prose",
            "naming_rules": (
                "Romanize Korean names cleanly in Revised Romanization (Family Given) and "
                "keep Hunter ranks and Gate terms consistent."
            ),
            "discovered_topics": [
                "ranks",
                "gates",
                "guilds",
                "skills",
                "system_ui",
                "items",
                "raids",
            ],
        },
        "characters": [],
        "hierarchies": [
            {
                "name": "Hunter Rank",
                "tiers": [
                    {"order": 1, "zh": "E급", "en": "E-Rank"},
                    {"order": 2, "zh": "D급", "en": "D-Rank"},
                    {"order": 3, "zh": "C급", "en": "C-Rank"},
                    {"order": 4, "zh": "B급", "en": "B-Rank"},
                    {"order": 5, "zh": "A급", "en": "A-Rank"},
                    {"order": 6, "zh": "S급", "en": "S-Rank"},
                    {"order": 7, "zh": "국가권력급", "en": "National-Level"},
                ],
            }
        ],
        "lore_entries": [
            {"topic": "guilds", "zh": "헌터", "en": "Hunter"},
            {"topic": "gates", "zh": "게이트", "en": "Gate"},
            {"topic": "gates", "zh": "던전", "en": "Dungeon"},
            {"topic": "guilds", "zh": "각성자", "en": "Awakener"},
            {"topic": "guilds", "zh": "길드", "en": "Guild"},
            {"topic": "items", "zh": "마석", "en": "Mana Stone"},
            {"topic": "items", "zh": "마정석", "en": "Mana Crystal"},
            {"topic": "system_ui", "zh": "상태창", "en": "Status Window"},
            {"topic": "skills", "zh": "스킬", "en": "Skill"},
            {"topic": "system_ui", "zh": "칭호", "en": "Title"},
            {"topic": "raids", "zh": "레이드", "en": "Raid"},
            {"topic": "raids", "zh": "보스", "en": "Boss"},
            {"topic": "skills", "zh": "마력", "en": "Mana"},
            {"topic": "guilds", "zh": "협회", "en": "Association"},
            {"topic": "gates", "zh": "던전 브레이크", "en": "Dungeon Break"},
        ],
    },
    "ko_murim": {
        "id": "ko_murim",
        "name": "Korean Murim (KO)",
        "lang": "ko",
        "description": (
            "Korean Murim realm progression, orthodox/unorthodox sects, internal energy, "
            "and martial manual terminology."
        ),
        "builtin": True,
        "world_profile": {
            "genre": "Korean Murim / Martial Arts",
            "tone": "Atmospheric, disciplined, and dramatic martial-arts prose",
            "naming_rules": (
                "Romanize Korean personal names consistently, preserve Murim and Dantian, "
                "and keep martial realm tiers uniform."
            ),
            "discovered_topics": [
                "realms",
                "martial_arts",
                "sects",
                "factions",
                "items",
                "titles",
            ],
        },
        "characters": [],
        "hierarchies": [
            {
                "name": "Murim Realm",
                "tiers": [
                    {"order": 1, "zh": "삼류", "en": "Third-Rate"},
                    {"order": 2, "zh": "이류", "en": "Second-Rate"},
                    {"order": 3, "zh": "일류", "en": "First-Rate"},
                    {"order": 4, "zh": "절정", "en": "Peak Realm"},
                    {"order": 5, "zh": "초절정", "en": "Transcendent Realm"},
                    {"order": 6, "zh": "화경", "en": "Harmonious Realm"},
                    {"order": 7, "zh": "현경", "en": "Profound Realm"},
                ],
            }
        ],
        "lore_entries": [
            {"topic": "factions", "zh": "무림", "en": "Murim"},
            {"topic": "factions", "zh": "강호", "en": "Kangho"},
            {"topic": "martial_arts", "zh": "내공", "en": "Internal Energy"},
            {"topic": "martial_arts", "zh": "진기", "en": "True Qi"},
            {"topic": "martial_arts", "zh": "경공", "en": "Lightness Skill"},
            {"topic": "sects", "zh": "문파", "en": "Sect"},
            {"topic": "titles", "zh": "장문인", "en": "Sect Leader"},
            {"topic": "factions", "zh": "마교", "en": "Demonic Cult"},
            {"topic": "factions", "zh": "정파", "en": "Orthodox Faction"},
            {"topic": "factions", "zh": "사파", "en": "Unorthodox Faction"},
            {"topic": "items", "zh": "비급", "en": "Martial Manual"},
            {"topic": "martial_arts", "zh": "단전", "en": "Dantian"},
            {"topic": "martial_arts", "zh": "주화입마", "en": "Qi Deviation"},
            {"topic": "factions", "zh": "무림맹", "en": "Murim Alliance"},
            {"topic": "martial_arts", "zh": "검기", "en": "Sword Qi"},
        ],
    },
}


def _norm_en(text: str) -> str:
    """Normalize English terminology for case-insensitive collision checks."""
    return qa_utils.normalize_brackets(str(text or "")).strip().lower()


def _dedupe_strs(items: list[Any], *, limit: int | None = None) -> list[str]:
    """Deduplicate non-empty stripped strings preserving order."""
    seen: set[str] = set()
    out: list[str] = []
    for raw in items:
        val = str(raw or "").strip()
        if not val or val in seen:
            continue
        seen.add(val)
        out.append(val)
        if limit is not None and len(out) >= limit:
            break
    return out


def list_glossary_packs(lang: str | None = None) -> list[dict[str, Any]]:
    """Return metadata summaries for built-in legal genre starter glossary packs."""
    lang_filter = str(lang or "").strip().lower()
    if lang_filter == "auto":
        lang_filter = ""

    packs: list[dict[str, Any]] = []
    for pack_id, pack in BUILTIN_GLOSSARY_PACKS.items():
        pack_lang = str(pack.get("lang") or "").strip().lower()
        if lang_filter and pack_lang != lang_filter:
            continue
        hierarchies = pack.get("hierarchies") or []
        tier_count = sum(len(h.get("tiers") or []) for h in hierarchies)
        lore_entries = pack.get("lore_entries") or []
        wp = pack.get("world_profile") or {}
        packs.append(
            {
                "id": pack_id,
                "name": pack["name"],
                "lang": pack_lang,
                "description": pack["description"],
                "builtin": bool(pack.get("builtin", True)),
                "hierarchy_count": len(hierarchies),
                "tier_count": tier_count,
                "lore_count": len(lore_entries),
                "topics": list(wp.get("discovered_topics") or []),
            }
        )
    return packs


def get_glossary_pack(pack_id: str) -> dict[str, Any]:
    """Return a deep copy of a built-in starter glossary pack by ID."""
    key = str(pack_id or "").strip()
    if key not in BUILTIN_GLOSSARY_PACKS:
        raise KeyError(f"Unknown glossary pack: {pack_id!r}")
    return copy.deepcopy(BUILTIN_GLOSSARY_PACKS[key])


def export_safe_glossary(
    bible: dict[str, Any],
    *,
    book_title: str = "",
    source_lang: str = "",
) -> dict[str, Any]:
    """Strip a Story Bible down to pure source->target terminology (no recaps, bios, or prose)."""
    if not isinstance(bible, dict):
        raise ValueError("Story Bible payload must be a JSON object.")

    wp_raw = bible.get("world_profile") if isinstance(bible.get("world_profile"), dict) else {}
    world_profile = {
        "genre": str(wp_raw.get("genre") or "").strip(),
        "tone": str(wp_raw.get("tone") or "").strip(),
        "naming_rules": str(wp_raw.get("naming_rules") or "").strip(),
        "discovered_topics": _dedupe_strs(
            list(wp_raw.get("discovered_topics") or []),
            limit=MAX_DISCOVERED_TOPICS,
        ),
    }

    characters: list[dict[str, Any]] = []
    for ch in bible.get("characters") or []:
        if not isinstance(ch, dict):
            continue
        zh = str(ch.get("zh") or ch.get("original") or "").strip()
        en = str(ch.get("en") or "").strip()
        if not zh or not en:
            continue
        gender = str(ch.get("gender") or "unknown").strip().lower()
        if gender not in ("male", "female", "neutral", "unknown"):
            gender = "unknown"
        aliases = _dedupe_strs(
            [a for a in (ch.get("aliases") or []) if len(str(a or "").strip()) > 1]
        )
        characters.append(
            {
                "zh": zh,
                "en": en,
                "aliases": aliases,
                "gender": gender,
            }
        )

    hierarchies: list[dict[str, Any]] = []
    for ladder in bible.get("hierarchies") or []:
        if not isinstance(ladder, dict):
            continue
        name = str(ladder.get("name") or "").strip()
        if not name:
            continue
        tiers: list[dict[str, Any]] = []
        for idx, tier in enumerate(ladder.get("tiers") or [], start=1):
            if not isinstance(tier, dict):
                continue
            zh = str(tier.get("zh") or tier.get("original") or "").strip()
            en = str(tier.get("en") or "").strip()
            if not zh or not en:
                continue
            try:
                order = int(tier.get("order") or idx)
            except (TypeError, ValueError):
                order = idx
            tiers.append({"order": order, "zh": zh, "en": en})
        tiers.sort(key=lambda t: int(t["order"]))
        if tiers:
            hierarchies.append({"name": name, "tiers": tiers})

    lore_entries: list[dict[str, Any]] = []
    for entry in bible.get("lore_entries") or []:
        if not isinstance(entry, dict):
            continue
        zh = str(entry.get("zh") or entry.get("original") or "").strip()
        en = str(entry.get("en") or "").strip()
        topic = str(entry.get("topic") or "lore").strip() or "lore"
        if not zh or not en:
            continue
        lore_entries.append({"topic": topic, "zh": zh, "en": en})

    return {
        "schema": SAFE_GLOSSARY_SCHEMA,
        "recaps_omitted": True,
        "prose_omitted": True,
        "book_title": str(book_title or "").strip(),
        "source_lang": str(source_lang or "").strip(),
        "world_profile": world_profile,
        "characters": characters,
        "hierarchies": hierarchies,
        "lore_entries": lore_entries,
    }


def safe_glossary_to_csv(glossary: dict[str, Any]) -> str:
    """Serialize a safe glossary payload into a portable UTF-8 CSV table."""
    safe = export_safe_glossary(glossary)
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(["section", "group", "order", "source", "target", "aliases", "gender"])

    for ch in safe["characters"]:
        writer.writerow(
            [
                "character",
                "",
                "",
                ch["zh"],
                ch["en"],
                "|".join(ch.get("aliases") or []),
                ch.get("gender", "unknown"),
            ]
        )

    for ladder in safe["hierarchies"]:
        for tier in ladder.get("tiers") or []:
            writer.writerow(
                [
                    "hierarchy",
                    ladder["name"],
                    str(tier["order"]),
                    tier["zh"],
                    tier["en"],
                    "",
                    "",
                ]
            )

    for entry in safe["lore_entries"]:
        writer.writerow(
            [
                "lore",
                entry.get("topic", "lore"),
                "",
                entry["zh"],
                entry["en"],
                "",
                "",
            ]
        )

    return buf.getvalue()


def parse_safe_glossary_csv(csv_text: str) -> dict[str, Any]:
    """Parse a portable safe-glossary CSV into a normalized `lorelock.safe_glossary.v1` dict."""
    cleaned_text = (csv_text or "").lstrip("\ufeff").strip()
    if not cleaned_text:
        raise ValueError("Glossary CSV is empty.")

    reader = csv.DictReader(io.StringIO(cleaned_text))
    if not reader.fieldnames:
        raise ValueError("Glossary CSV is missing a header row.")
    normalized_fields = {f.strip().lower() for f in reader.fieldnames if f}
    if "source" not in normalized_fields or "target" not in normalized_fields:
        raise ValueError("Glossary CSV must include 'source' and 'target' columns.")

    characters: list[dict[str, Any]] = []
    hierarchies_by_name: dict[str, list[dict[str, Any]]] = {}
    lore_entries: list[dict[str, Any]] = []
    topics: list[str] = []

    for row in reader:
        lowered = {str(k or "").strip().lower(): str(v or "").strip() for k, v in row.items()}
        section = (lowered.get("section") or "lore").lower()
        group = lowered.get("group") or ""
        order_raw = lowered.get("order") or ""
        source = lowered.get("source") or ""
        target = lowered.get("target") or ""
        aliases_raw = lowered.get("aliases") or ""
        gender = (lowered.get("gender") or "unknown").lower()

        if not source or not target:
            continue

        if section in ("character", "characters", "char"):
            aliases = [
                a.strip()
                for a in aliases_raw.split("|")
                if a.strip() and len(a.strip()) > 1
            ]
            if gender not in ("male", "female", "neutral", "unknown"):
                gender = "unknown"
            characters.append(
                {
                    "zh": source,
                    "en": target,
                    "aliases": _dedupe_strs(aliases),
                    "gender": gender,
                }
            )
        elif section in ("hierarchy", "hierarchies", "tier", "ladder"):
            ladder_name = group or "Progression"
            bucket = hierarchies_by_name.setdefault(ladder_name, [])
            try:
                order_val = int(order_raw) if order_raw else len(bucket) + 1
            except ValueError:
                order_val = len(bucket) + 1
            bucket.append({"order": order_val, "zh": source, "en": target})
        else:
            topic = group or "lore"
            if topic not in topics:
                topics.append(topic)
            lore_entries.append({"topic": topic, "zh": source, "en": target})

    hierarchies = [
        {"name": name, "tiers": sorted(tiers, key=lambda t: int(t["order"]))}
        for name, tiers in hierarchies_by_name.items()
    ]
    return export_safe_glossary(
        {
            "world_profile": {
                "genre": "",
                "tone": "",
                "naming_rules": "",
                "discovered_topics": topics[:MAX_DISCOVERED_TOPICS],
            },
            "characters": characters,
            "hierarchies": hierarchies,
            "lore_entries": lore_entries,
        }
    )


def normalize_glossary_payload(payload: dict[str, Any] | str) -> dict[str, Any]:
    """Normalize a safe glossary JSON dict, Story Bible dict, or CSV/JSON string."""
    if isinstance(payload, dict):
        return export_safe_glossary(
            payload,
            book_title=str(payload.get("book_title") or ""),
            source_lang=str(payload.get("source_lang") or ""),
        )
    if isinstance(payload, str):
        raw = payload.lstrip("\ufeff").strip()
        if not raw:
            raise ValueError("Glossary payload cannot be empty.")
        if raw.startswith("{"):
            try:
                parsed = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise ValueError(f"Invalid glossary JSON: {exc}") from exc
            if not isinstance(parsed, dict):
                raise ValueError("Glossary JSON must be an object.")
            return export_safe_glossary(
                parsed,
                book_title=str(parsed.get("book_title") or ""),
                source_lang=str(parsed.get("source_lang") or ""),
            )
        return parse_safe_glossary_csv(raw)
    raise ValueError("Glossary payload must be a JSON object or CSV/JSON string.")


def load_glossary_file(path: Path) -> dict[str, Any]:
    """Load and normalize a `.json` or `.csv` safe glossary file from disk."""
    if not path.is_file():
        raise FileNotFoundError(f"Glossary file not found: {path}")
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".csv":
        return parse_safe_glossary_csv(text)
    if path.suffix.lower() == ".json":
        parsed = json.loads(text)
        if not isinstance(parsed, dict):
            raise ValueError(f"Glossary JSON must be an object: {path}")
        return normalize_glossary_payload(parsed)
    return normalize_glossary_payload(text)


def combine_glossaries(glossaries: list[dict[str, Any]]) -> dict[str, Any]:
    """Combine multiple glossary packs or safe glossaries into one collision-free safe glossary."""
    merged_bible: dict[str, Any] | None = None
    for item in glossaries:
        safe = normalize_glossary_payload(item)
        merged_bible, _ = merge_glossary_into_bible(merged_bible, safe, overwrite=False)
    if merged_bible is None:
        return export_safe_glossary({})
    return export_safe_glossary(merged_bible)


def filter_glossary_to_chapters(
    glossary: dict[str, Any],
    chapters: list[dict[str, Any]],
) -> dict[str, Any]:
    """Filter a glossary to terms actually occurring in `chapters` (keeping matched ladders intact)."""
    safe = normalize_glossary_payload(glossary)
    blob = "\n".join(
        f"{ch.get('title', '')}\n{ch.get('text', '')}"
        for ch in chapters
        if isinstance(ch, dict)
    )
    if not blob:
        return export_safe_glossary(
            {
                "world_profile": safe["world_profile"],
                "characters": [],
                "hierarchies": [],
                "lore_entries": [],
            },
            book_title=safe.get("book_title", ""),
            source_lang=safe.get("source_lang", ""),
        )

    matched_chars = [
        ch
        for ch in safe["characters"]
        if ch["zh"] in blob or any(alias in blob for alias in ch.get("aliases") or [])
    ]
    matched_hierarchies = [
        ladder
        for ladder in safe["hierarchies"]
        if any(tier["zh"] in blob for tier in ladder.get("tiers") or [])
    ]
    matched_lore = [
        entry for entry in safe["lore_entries"] if entry["zh"] in blob
    ]

    return {
        "schema": SAFE_GLOSSARY_SCHEMA,
        "recaps_omitted": True,
        "prose_omitted": True,
        "book_title": safe.get("book_title", ""),
        "source_lang": safe.get("source_lang", ""),
        "world_profile": copy.deepcopy(safe["world_profile"]),
        "characters": copy.deepcopy(matched_chars),
        "hierarchies": copy.deepcopy(matched_hierarchies),
        "lore_entries": copy.deepcopy(matched_lore),
    }


def merge_glossary_into_bible(
    bible: dict[str, Any] | None,
    glossary: dict[str, Any],
    *,
    overwrite: bool = False,
) -> tuple[dict[str, Any], dict[str, int]]:
    """Merge a safe glossary or starter pack into a Story Bible without introducing collisions."""
    safe = normalize_glossary_payload(glossary)
    target: dict[str, Any] = copy.deepcopy(bible) if isinstance(bible, dict) else {}

    wp = dict(target.get("world_profile") or {})
    src_wp = safe.get("world_profile") or {}
    for field in ("genre", "tone", "naming_rules"):
        incoming_val = str(src_wp.get(field) or "").strip()
        existing_val = str(wp.get(field) or "").strip()
        if incoming_val and (overwrite or not existing_val):
            wp[field] = incoming_val
        elif field not in wp:
            wp[field] = existing_val
    wp["discovered_topics"] = _dedupe_strs(
        list(wp.get("discovered_topics") or []) + list(src_wp.get("discovered_topics") or []),
        limit=MAX_DISCOVERED_TOPICS,
    )
    target["world_profile"] = wp

    characters: list[dict[str, Any]] = [
        dict(c) for c in (target.get("characters") or []) if isinstance(c, dict)
    ]
    hierarchies: list[dict[str, Any]] = [
        {
            "name": str(h.get("name") or "").strip(),
            "tiers": [dict(t) for t in (h.get("tiers") or []) if isinstance(t, dict)],
        }
        for h in (target.get("hierarchies") or [])
        if isinstance(h, dict) and str(h.get("name") or "").strip()
    ]
    lore_entries: list[dict[str, Any]] = [
        dict(e) for e in (target.get("lore_entries") or []) if isinstance(e, dict)
    ]
    chapter_recaps: list[dict[str, Any]] = [
        dict(r) for r in (target.get("chapter_recaps") or []) if isinstance(r, dict)
    ]

    en_owner: dict[str, str] = {}
    for ladder in hierarchies:
        for tier in ladder["tiers"]:
            t_zh = str(tier.get("zh") or "").strip()
            t_en_norm = _norm_en(tier.get("en") or "")
            if t_zh and t_en_norm and t_en_norm not in en_owner:
                en_owner[t_en_norm] = t_zh
    for entry in lore_entries:
        e_zh = str(entry.get("zh") or "").strip()
        e_en_norm = _norm_en(entry.get("en") or "")
        if e_zh and e_en_norm and e_en_norm not in en_owner:
            en_owner[e_en_norm] = e_zh

    stats: dict[str, int] = {
        "added_characters": 0,
        "updated_characters": 0,
        "added_hierarchies": 0,
        "added_tiers": 0,
        "added_lore": 0,
        "updated_lore": 0,
        "skipped_existing": 0,
        "skipped_collisions": 0,
    }

    char_by_zh: dict[str, int] = {
        str(c.get("zh") or "").strip(): idx
        for idx, c in enumerate(characters)
        if str(c.get("zh") or "").strip()
    }
    for inc_ch in safe["characters"]:
        zh = inc_ch["zh"]
        en = inc_ch["en"]
        aliases = _dedupe_strs(
            [a for a in inc_ch.get("aliases") or [] if len(a) > 1 and a != zh]
        )
        if zh in char_by_zh:
            cur = characters[char_by_zh[zh]]
            cur_aliases = _dedupe_strs(
                [a for a in (cur.get("aliases") or []) if len(str(a or "").strip()) > 1]
            )
            new_aliases = [a for a in aliases if a not in cur_aliases]
            changed = False
            if new_aliases:
                cur["aliases"] = cur_aliases + new_aliases
                changed = True
            if overwrite:
                cur["en"] = en
                if inc_ch.get("gender") and inc_ch["gender"] != "unknown":
                    cur["gender"] = inc_ch["gender"]
                changed = True
            else:
                stats["skipped_existing"] += 1
            if changed:
                stats["updated_characters"] += 1
            continue

        characters.append(
            {
                "zh": zh,
                "en": en,
                "aliases": aliases,
                "gender": inc_ch.get("gender", "unknown"),
                "role": "",
                "address_notes": "",
                "speech_style": "",
            }
        )
        char_by_zh[zh] = len(characters) - 1
        stats["added_characters"] += 1

    ladder_by_name: dict[str, dict[str, Any]] = {
        h["name"].lower(): h for h in hierarchies
    }
    for inc_ladder in safe["hierarchies"]:
        lname = inc_ladder["name"]
        lkey = lname.lower()
        existing_ladder = ladder_by_name.get(lkey)
        if existing_ladder is None:
            kept_tiers: list[dict[str, Any]] = []
            for tier in inc_ladder["tiers"]:
                t_zh = tier["zh"]
                t_en = tier["en"]
                if len(t_zh) <= 1:
                    continue
                t_en_norm = _norm_en(t_en)
                owner = en_owner.get(t_en_norm)
                if owner is not None and owner != t_zh:
                    stats["skipped_collisions"] += 1
                    continue
                kept_tiers.append({"order": int(tier["order"]), "zh": t_zh, "en": t_en})
                if t_en_norm:
                    en_owner[t_en_norm] = t_zh
            if kept_tiers:
                kept_tiers.sort(key=lambda t: int(t["order"]))
                new_ladder = {"name": lname, "tiers": kept_tiers}
                hierarchies.append(new_ladder)
                ladder_by_name[lkey] = new_ladder
                stats["added_hierarchies"] += 1
                stats["added_tiers"] += len(kept_tiers)
            continue

        tiers_by_zh = {
            str(t.get("zh") or "").strip(): t for t in existing_ladder["tiers"]
        }
        for tier in inc_ladder["tiers"]:
            t_zh = tier["zh"]
            t_en = tier["en"]
            if len(t_zh) <= 1:
                continue
            t_en_norm = _norm_en(t_en)
            owner = en_owner.get(t_en_norm)
            if owner is not None and owner != t_zh:
                stats["skipped_collisions"] += 1
                continue
            if t_zh in tiers_by_zh:
                if overwrite:
                    old_en_norm = _norm_en(tiers_by_zh[t_zh].get("en") or "")
                    if old_en_norm in en_owner and en_owner[old_en_norm] == t_zh:
                        del en_owner[old_en_norm]
                    tiers_by_zh[t_zh]["en"] = t_en
                    tiers_by_zh[t_zh]["order"] = int(tier["order"])
                    if t_en_norm:
                        en_owner[t_en_norm] = t_zh
                else:
                    stats["skipped_existing"] += 1
                continue
            new_tier = {"order": int(tier["order"]), "zh": t_zh, "en": t_en}
            existing_ladder["tiers"].append(new_tier)
            tiers_by_zh[t_zh] = new_tier
            if t_en_norm:
                en_owner[t_en_norm] = t_zh
            stats["added_tiers"] += 1
        existing_ladder["tiers"].sort(key=lambda t: int(t.get("order", 0)))

    lore_by_zh: dict[str, int] = {
        str(e.get("zh") or "").strip(): idx
        for idx, e in enumerate(lore_entries)
        if str(e.get("zh") or "").strip()
    }
    for inc_lore in safe["lore_entries"]:
        zh = inc_lore["zh"]
        en = inc_lore["en"]
        topic = inc_lore.get("topic") or "lore"
        if len(zh) <= 1:
            continue
        en_norm = _norm_en(en)
        owner = en_owner.get(en_norm)
        if owner is not None and owner != zh:
            stats["skipped_collisions"] += 1
            continue

        if zh in lore_by_zh:
            if overwrite:
                idx = lore_by_zh[zh]
                old_en_norm = _norm_en(lore_entries[idx].get("en") or "")
                if old_en_norm in en_owner and en_owner[old_en_norm] == zh:
                    del en_owner[old_en_norm]
                lore_entries[idx]["en"] = en
                lore_entries[idx]["topic"] = topic
                if en_norm:
                    en_owner[en_norm] = zh
                stats["updated_lore"] += 1
            else:
                stats["skipped_existing"] += 1
            continue

        lore_entries.append(
            {
                "topic": topic,
                "zh": zh,
                "en": en,
                "usage_note": "",
            }
        )
        lore_by_zh[zh] = len(lore_entries) - 1
        if en_norm:
            en_owner[en_norm] = zh
        stats["added_lore"] += 1

    target["characters"] = characters
    target["hierarchies"] = hierarchies
    target["lore_entries"] = lore_entries
    target["chapter_recaps"] = chapter_recaps
    return target, stats


def format_seed_glossary_for_prompt(
    glossary: dict[str, Any],
    *,
    max_chars: int = 8000,
) -> str:
    """Format a safe glossary as a compact prompt seed block for Pass 1 extraction."""
    safe = normalize_glossary_payload(glossary)
    lines: list[str] = [
        "=== SEEDED LOCKED GLOSSARY (REUSE THESE EXACT TRANSLATIONS WHEN THESE TERMS APPEAR) ==="
    ]

    wp = safe.get("world_profile") or {}
    if wp.get("genre"):
        lines.append(f"Suggested Genre: {wp['genre']}")
    if wp.get("tone"):
        lines.append(f"Suggested Tone: {wp['tone']}")

    if safe["characters"]:
        lines.append("Seeded Characters:")
        for ch in safe["characters"]:
            aliases = f" (aliases: {', '.join(ch['aliases'])})" if ch.get("aliases") else ""
            lines.append(f"- {ch['zh']} -> {ch['en']} [{ch['gender']}]{aliases}")

    if safe["hierarchies"]:
        lines.append("Seeded Hierarchies:")
        for ladder in safe["hierarchies"]:
            tiers_str = " -> ".join(
                f"{t['order']}. {t['zh']}={t['en']}" for t in ladder["tiers"]
            )
            lines.append(f"- {ladder['name']}: {tiers_str}")

    if safe["lore_entries"]:
        lines.append("Seeded Lore Terms:")
        for entry in safe["lore_entries"]:
            lines.append(f"- {entry['zh']} -> {entry['en']} [{entry['topic']}]")

    if len(lines) == 1:
        return ""

    out: list[str] = []
    total = 0
    for line in lines:
        add_len = len(line) + 1
        if total + add_len > max_chars:
            break
        out.append(line)
        total += add_len
    return "\n".join(out)
