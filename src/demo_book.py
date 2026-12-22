"""Built-in 2-chapter fictional public-domain-style demo book for zero-friction onboarding."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from server.store import (
    DEFAULT_WORKSPACE_ID,
    WorkspaceStore,
    atomic_write_json,
    atomic_write_text,
    resolve_contained_path,
)

DEMO_SLUG = "demo_azure_spire"
DEMO_TITLE = "Chronicles of the Azure Spire (Sample)"
DEMO_ZH_TITLE = "青霄塔纪事（示例）"
DEMO_AUTHOR = "LoreLock Sample Studio"
DEMO_GENRE = "Xianxia / Cultivation"


def _build_demo_chapters() -> list[dict[str, Any]]:
    ch1_raw = (
        "第一章 青霄入门\n\n"
        "林霄站在青霄宗山门前，深吸了一口气。石阶尽头，青霄塔直插云霄，塔身流转着淡淡的灵气。\n\n"
        "“新弟子林霄，上前测灵。”白须长老墨渊负手而立，目光如电，“若能引气入体，便可入外门。”\n\n"
        "林霄拱手行礼：“弟子遵命，见过墨长老。”他掌心贴上测灵碑，丹田微微一震，一道青光冲天而起。\n\n"
        "站在人群中的苏清雪轻声笑道：“师兄这一手，倒像是早就摸到了炼气三层的门槛。”"
    )
    ch2_raw = (
        "第二章 试剑坪风波\n\n"
        "翌日清晨，试剑坪上早已聚满外门弟子。林霄手握青锋剑，静静看着对面的赵铁山。\n\n"
        "“林师弟，莫怪师兄不留情面！”赵铁山大喝一声，筑基初期的威压骤然压下。\n\n"
        "高台之上，墨渊长老微微颔首，对身旁的苏清雪低声道：“此子心性沉稳，日后未必不能窥见金丹大道。”\n\n"
        "林霄横剑胸前，丹田真气奔涌，竟在重压之下稳稳站定，嘴角扬起一抹淡笑：“赵师兄，请赐教。”"
    )
    return [
        {
            "index": 1,
            "title": "第一章 青霄入门",
            "text": ch1_raw,
            "hanzi_count": 195,
            "source_lang": "zh",
        },
        {
            "index": 2,
            "title": "第二章 试剑坪风波",
            "text": ch2_raw,
            "hanzi_count": 198,
            "source_lang": "zh",
        },
    ]


def _build_demo_story_bible() -> dict[str, Any]:
    return {
        "schema_version": 2,
        "source_lang": "zh",
        "target_lang": "en",
        "world_profile": {
            "genre": "Xianxia Cultivation",
            "tone": "Crisp, atmospheric, literary adventure",
            "naming_rules": "Keep personal names in Pinyin (Lin Xiao, Su Qingxue); localize sect/realm titles naturally.",
            "discovered_topics": ["sect", "location", "cultivation"],
        },
        "characters": [
            {
                "zh": "林霄",
                "en": "Lin Xiao",
                "gender": "male",
                "role": "Protagonist, newly inducted outer disciple",
                "aliases": ["林师弟", "林师兄"],
                "speech_style": "Polite yet quietly resolute, concise under pressure",
                "address_notes": "Addresses Elder Mo as 'Elder Mo'; calls senior peers 'Senior Brother/Sister'",
                "pronunciation": "Lin Sh-yow",
                "first_appearance_chapter": 1,
                "evolution_notes": [
                    {"chapter": 1, "note": "Awakens an azure resonance at the Spirit-Testing Stele."},
                    {"chapter": 2, "note": "Stands firm against a Foundation Establishment opponent on the Sword-Testing Terrace."},
                ],
            },
            {
                "zh": "墨渊",
                "en": "Elder Mo Yuan",
                "gender": "male",
                "role": "White-bearded Outer Sect Elder",
                "aliases": ["墨长老", "墨渊长老"],
                "speech_style": "Measured, authoritative, laconic",
                "address_notes": "Addressed as 'Elder Mo' by disciples",
                "pronunciation": "Moh Yoo-ahn",
                "first_appearance_chapter": 1,
                "evolution_notes": [
                    {"chapter": 1, "note": "Presides over the Azure Spire entry trial."},
                    {"chapter": 2, "note": "Privately predicts Lin Xiao may one day reach the Golden Core realm."},
                ],
            },
            {
                "zh": "苏清雪",
                "en": "Su Qingxue",
                "gender": "female",
                "role": "Observant senior outer disciple",
                "aliases": ["清雪"],
                "speech_style": "Warm, teasing, incisive",
                "address_notes": "Calls Lin Xiao 'Senior Brother' playfully or by name",
                "pronunciation": "Soo Ching-shweh",
                "first_appearance_chapter": 1,
                "evolution_notes": [
                    {"chapter": 1, "note": "Notices Lin Xiao is already near Qi Condensation Stage 3."},
                ],
            },
            {
                "zh": "赵铁山",
                "en": "Zhao Tieshan",
                "gender": "male",
                "role": "Proud outer-sect rival in early Foundation Establishment",
                "aliases": ["赵师兄"],
                "speech_style": "Booming, boastful, direct",
                "address_notes": "Calls Lin Xiao 'Junior Brother Lin'",
                "pronunciation": "Jow Tyeh-shahn",
                "first_appearance_chapter": 2,
                "evolution_notes": [
                    {"chapter": 2, "note": "Challenges Lin Xiao at the Sword-Testing Terrace."},
                ],
            },
        ],
        "hierarchies": [
            {
                "name": "Cultivation Realms",
                "tiers": [
                    {"order": 1, "zh": "炼气", "en": "Qi Condensation"},
                    {"order": 2, "zh": "筑基", "en": "Foundation Establishment"},
                    {"order": 3, "zh": "金丹", "en": "Golden Core"},
                    {"order": 4, "zh": "元婴", "en": "Nascent Soul"},
                ],
            }
        ],
        "lore_entries": [
            {
                "topic": "sect",
                "zh": "青霄宗",
                "en": "Azure Spire Sect",
                "usage_note": "Mountain cultivation sect built around the soaring Azure Spire.",
                "strict": True,
                "first_appearance_chapter": 1,
                "pronunciation": "Ching-sh-yow",
            },
            {
                "topic": "location",
                "zh": "青霄塔",
                "en": "Azure Spire",
                "usage_note": "Ancient stone pagoda pulsing with spiritual Qi at the sect summit.",
                "strict": True,
                "first_appearance_chapter": 1,
                "pronunciation": "Azure Spire",
            },
            {
                "topic": "cultivation",
                "zh": "丹田",
                "en": "dantian",
                "usage_note": "Lower spiritual energy sea inside a cultivator's body.",
                "strict": True,
                "first_appearance_chapter": 1,
                "pronunciation": "Dahn-tyen",
            },
            {
                "topic": "location",
                "zh": "试剑坪",
                "en": "Sword-Testing Terrace",
                "usage_note": "Open stone arena where outer disciples hold formal sparring bouts.",
                "strict": True,
                "first_appearance_chapter": 2,
                "pronunciation": "Sword-Testing Terrace",
            },
        ],
        "relationships": [
            {
                "source": "林霄",
                "target": "墨渊",
                "relation": "disciple_to_elder",
                "address_form": "Elder Mo",
                "register": "formal, respectful",
                "chapter": 1,
            },
            {
                "source": "苏清雪",
                "target": "林霄",
                "relation": "fellow_disciple_ally",
                "address_form": "Senior Brother / Lin Xiao",
                "register": "warm, teasing",
                "chapter": 1,
            },
            {
                "source": "赵铁山",
                "target": "林霄",
                "relation": "sect_rival",
                "address_form": "Junior Brother Lin",
                "register": "haughty, challenging",
                "chapter": 2,
            },
        ],
        "chapter_recaps": [
            {
                "index": 1,
                "recap": "Lin Xiao passes the Spirit-Testing Stele trial at the Azure Spire Sect before Elder Mo Yuan, drawing Su Qingxue's notice.",
            },
            {
                "index": 2,
                "recap": "At the Sword-Testing Terrace, Lin Xiao withstands Zhao Tieshan's Foundation Establishment aura, impressing Elder Mo Yuan.",
            },
        ],
    }


def _build_demo_translated() -> dict[str, Any]:
    ch1_en = (
        "## Chapter 1: Entering the Azure Spire\n\n"
        "Lin Xiao stood before the mountain gate of the Azure Spire Sect and drew in a deep breath. "
        "At the summit of the stone steps, the Azure Spire pierced the clouds, faint streams of spiritual Qi shimmering along its ancient walls.\n\n"
        "\"New disciple Lin Xiao, step forward for the spirit test,\" Elder Mo Yuan commanded, hands clasped behind his back, his white beard stirring in the mountain wind. "
        "\"If you can draw Qi into your meridians, you may enter the outer sect.\"\n\n"
        "Lin Xiao cupped his hands in salute. \"As you command, Elder Mo.\" "
        "The moment his palm met the Spirit-Testing Stele, his dantian hummed and a pillar of clear azure light shot skyward.\n\n"
        "From the watching crowd, Su Qingxue let out a soft laugh. "
        "\"That display looks like someone who has already touched the threshold of Qi Condensation Stage Three.\""
    )
    ch2_en = (
        "## Chapter 2: Tempest on the Sword-Testing Terrace\n\n"
        "By dawn the next morning, outer disciples crowded the edges of the Sword-Testing Terrace. "
        "Lin Xiao gripped his green-steel blade and quietly studied Zhao Tieshan across the flagstones.\n\n"
        "\"Junior Brother Lin, don't blame me for not holding back!\" Zhao Tieshan barked, unleashing the crushing aura of early Foundation Establishment.\n\n"
        "Up on the stone dais, Elder Mo Yuan gave a faint nod and murmured to Su Qingxue beside him, "
        "\"The boy's composure runs deep. In time, even the Golden Core path may not be beyond his reach.\"\n\n"
        "Lin Xiao raised his sword across his chest as true Qi surged through his dantian. "
        "Standing steady beneath the pressure, he offered a calm smile. \"Senior Brother Zhao, please enlighten me.\""
    )
    return {
        "metadata": {
            "slug": DEMO_SLUG,
            "source_lang": "zh",
            "target_lang": "en",
            "provider": "sample",
            "model": "pre-translated-demo",
        },
        "chapters": [
            {
                "index": 1,
                "source_title": "第一章 青霄入门",
                "en_title": "Entering the Azure Spire",
                "translation": ch1_en,
                "qa_status": "passed_first_try",
                "qa_issues": [],
                "english_word_count": 152,
                "completeness_ratio": 0.78,
                "source_lang": "zh",
                "target_lang": "en",
            },
            {
                "index": 2,
                "source_title": "第二章 试剑坪风波",
                "en_title": "Tempest on the Sword-Testing Terrace",
                "translation": ch2_en,
                "qa_status": "passed_first_try",
                "qa_issues": [],
                "english_word_count": 135,
                "completeness_ratio": 0.68,
                "source_lang": "zh",
                "target_lang": "en",
            },
        ],
    }


def install_demo_book(
    root_dir: Path | str,
    *,
    workspace_id: str = DEFAULT_WORKSPACE_ID,
    overwrite: bool = True,
) -> dict[str, Any]:
    """Install the pre-translated 2-chapter sample book so new users can explore with zero API key."""
    root = Path(root_dir).resolve()
    store = WorkspaceStore(root)
    raw_dir = store.raw_book_dir(DEMO_SLUG)
    work_dir = store.work_book_dir(DEMO_SLUG)
    raw_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)

    chapters = _build_demo_chapters()
    bible = _build_demo_story_bible()
    translated = _build_demo_translated()

    raw_txt = "\n\n".join(str(ch["text"]) for ch in chapters) + "\n"
    atomic_write_text(resolve_contained_path(raw_dir, f"{DEMO_SLUG}.txt"), raw_txt, backup=False)
    atomic_write_json(resolve_contained_path(work_dir, "chapters.json"), chapters, backup=False)
    atomic_write_json(resolve_contained_path(work_dir, "story_bible.json"), bible, backup=False)
    atomic_write_json(resolve_contained_path(work_dir, "translated.json"), translated, backup=False)

    md_text = "\n\n---\n\n".join(str(ch["translation"]) for ch in translated["chapters"]) + "\n"
    atomic_write_text(resolve_contained_path(work_dir, "translated.md"), md_text, backup=False)

    # Seed pronunciation lexicon from the sample Story Bible
    pron_entries = [
        {"term": "Lin Xiao", "phonetic": "Lin Sh-yow", "ipa": "", "source": "林霄", "notes": "Protagonist", "enabled": True},
        {"term": "Elder Mo Yuan", "phonetic": "Elder Moh Yoo-ahn", "ipa": "", "source": "墨渊", "notes": "Outer Sect Elder", "enabled": True},
        {"term": "Su Qingxue", "phonetic": "Soo Ching-shweh", "ipa": "", "source": "苏清雪", "notes": "Senior disciple", "enabled": True},
        {"term": "Zhao Tieshan", "phonetic": "Jow Tyeh-shahn", "ipa": "", "source": "赵铁山", "notes": "Rival", "enabled": True},
        {"term": "dantian", "phonetic": "dahn-tyen", "ipa": "", "source": "丹田", "notes": "Energy sea", "enabled": True},
        {"term": "Qi", "phonetic": "Chee", "ipa": "", "source": "气", "notes": "Spiritual energy", "enabled": True},
    ]
    atomic_write_json(
        resolve_contained_path(work_dir, "pronunciation.json"),
        {"version": 1, "entries": pron_entries},
        backup=False,
    )

    # Generate procedural cover if cover_generator is available
    try:
        import cover_generator

        cover_out = resolve_contained_path(work_dir, "cover.png")
        if overwrite or not cover_out.is_file():
            cover_generator.generate_cover_png(
                cover_out,
                title=DEMO_TITLE,
                author=DEMO_AUTHOR,
                genre=DEMO_GENRE,
                zh_title=DEMO_ZH_TITLE,
            )
    except Exception:
        pass

    catalog_entry = {
        "slug": DEMO_SLUG,
        "zh_title": DEMO_ZH_TITLE,
        "en_title": DEMO_TITLE,
        "author": DEMO_AUTHOR,
        "genre": DEMO_GENRE,
        "source_lang": "zh",
        "target_lang": "en",
        "workspace_id": workspace_id or DEFAULT_WORKSPACE_ID,
    }
    existing_slugs = {e["slug"] for e in store.list_catalog()}
    if DEMO_SLUG in existing_slugs:
        if overwrite:
            store.update_catalog_entry(DEMO_SLUG, catalog_entry)
    else:
        store.add_catalog_entry(catalog_entry)

    return {
        "ok": True,
        "slug": DEMO_SLUG,
        "title": DEMO_TITLE,
        "chapters": len(chapters),
        "workspace_id": catalog_entry["workspace_id"],
    }
