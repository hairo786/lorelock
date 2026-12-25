"""Bilingual EPUB 3 exporter with Ruby/Pinyin/Furigana, spoiler-safe tooltips, and Anki TSV export."""

from __future__ import annotations

import html
import importlib
import json
import math
import os
import re
import sys
import threading
import uuid
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timezone
from itertools import zip_longest
from pathlib import Path
from typing import Any

_SRC_DIR = str(Path(__file__).resolve().parent)
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

try:
    import app_paths
except ImportError:
    from src import app_paths
import lang_profiles
import qa_utils

XML_ILLEGAL_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_RTL_LANG_CODES = frozenset({"ar", "he", "iw", "fa", "ur", "ps", "sd", "yi", "ug"})
_COVER_MEDIA_TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
}

_HAN_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
_KANA_RE = re.compile(r"[\u3040-\u30ff]")
_LATIN_OR_PINYIN_RE = re.compile(r"[A-Za-z\u00C0-\u024F\u0100-\u017F\u1E00-\u1EFF]")
_BOUNDARY_SCRIPT_RE = re.compile(r"^[A-Za-z0-9\u00C0-\u024F\u0400-\u04FF\u0600-\u06FF'’\- ]+$")
_ROMANIZED_NAME_RE = re.compile(r"^[A-Za-z\u00C0-\u024F\u0100-\u017F'’\- ]{2,40}$")
_ENGLISH_TITLE_STOPWORDS = frozenset(
    {
        "the",
        "of",
        "and",
        "elder",
        "master",
        "grandmaster",
        "lord",
        "lady",
        "king",
        "queen",
        "emperor",
        "empress",
        "prince",
        "princess",
        "duke",
        "duchess",
        "marquis",
        "count",
        "general",
        "captain",
        "sect",
        "brother",
        "sister",
        "senior",
        "junior",
        "old",
        "little",
        "young",
        "big",
        "small",
        "saint",
        "demon",
        "god",
        "goddess",
        "dragon",
        "sword",
        "immortal",
        "sovereign",
        "patriarch",
        "matriarch",
        "madam",
        "madame",
        "sir",
        "mr",
        "ms",
        "mrs",
        "miss",
        "aunt",
        "uncle",
        "father",
        "mother",
        "grandfather",
        "grandmother",
        "disciple",
        "guard",
        "servant",
        "shopkeeper",
        "boss",
    }
)

# Existing ruby notations tokenized before plain-text escaping/annotation:
# 1) HTML <ruby>...</ruby>
# 2) Aozora/Narou explicit base separator: ｜base《reading》 or |base《reading》
# 3) Aozora/Narou Kanji run + 《reading》
# 4) Parenthetical Kanji + (kana) / （kana） furigana
_RUBY_TOKEN_RE = re.compile(
    r"(?P<html><ruby\b[^>]*>.*?</ruby>)"
    r"|(?P<aozora_bar>[|｜]([^|｜《》\n]{1,30})《([^《》\n]{1,40})》)"
    r"|(?P<aozora_kanji>([\u3400-\u4dbf\u4e00-\u9fff々ヶ〆〇]+)《([^《》\n]{1,40})》)"
    r"|(?P<paren_kana>([\u3400-\u4dbf\u4e00-\u9fff々ヶ〆〇]+)[(（]([\u3040-\u30ffー・]+)[)）])",
    re.IGNORECASE | re.DOTALL,
)
_RUBY_INNER_PAIR_RE = re.compile(
    r"([^<]+)<rt\b[^>]*>([^<]*)</rt>",
    re.IGNORECASE | re.DOTALL,
)
_HTML_TAG_SPLIT_RE = re.compile(r"(<[^>]+>)")

# Built-in tone-marked Pinyin dictionary for high-frequency Mandarin & cultivation web-novel terms
PINYIN_COMPOUNDS: dict[str, str] = {
    "灵气": "líng qì",
    "真气": "zhēn qì",
    "元气": "yuán qì",
    "仙气": "xiān qì",
    "魔气": "mó qì",
    "妖气": "yāo qì",
    "杀气": "shā qì",
    "剑气": "jiàn qì",
    "剑意": "jiàn yì",
    "刀意": "dāo yì",
    "炼气": "liàn qì",
    "筑基": "zhù jī",
    "金丹": "jīn dān",
    "元婴": "yuán yīng",
    "化神": "huà shén",
    "合体": "hé tǐ",
    "大乘": "dà chéng",
    "渡劫": "dù jié",
    "飞升": "fēi shēng",
    "丹田": "dān tián",
    "经脉": "jīng mài",
    "气海": "qì hǎi",
    "识海": "shí hǎi",
    "神识": "shén shí",
    "神念": "shén niàn",
    "神国": "shén guó",
    "神明": "shén míng",
    "半神": "bàn shén",
    "宗门": "zōng mén",
    "长老": "zhǎng lǎo",
    "掌门": "zhǎng mén",
    "宗主": "zōng zhǔ",
    "门主": "mén zhǔ",
    "阁主": "gé zhǔ",
    "殿主": "diàn zhǔ",
    "弟子": "dì zǐ",
    "师父": "shī fu",
    "师尊": "shī zūn",
    "师兄": "shī xiōng",
    "师姐": "shī jiě",
    "师弟": "shī dì",
    "师妹": "shī mèi",
    "前辈": "qián bèi",
    "晚辈": "wǎn bèi",
    "道友": "dào yǒu",
    "陛下": "bì xià",
    "殿下": "diàn xià",
    "公子": "gōng zǐ",
    "小姐": "xiǎo jiě",
    "大人": "dà rén",
    "功法": "gōng fǎ",
    "心法": "xīn fǎ",
    "法宝": "fǎ bǎo",
    "灵宝": "líng bǎo",
    "灵石": "líng shí",
    "丹药": "dān yào",
    "灵药": "líng yào",
    "秘境": "mì jìng",
    "境界": "jìng jiè",
    "突破": "tū pò",
    "修炼": "xiū liàn",
    "修行": "xiū xíng",
    "闭关": "bì guān",
    "洞府": "dòng fǔ",
    "圣地": "shèng dì",
    "仙界": "xiān jiè",
    "天道": "tiān dào",
    "大道": "dà dào",
    "魔道": "mó dào",
    "妖兽": "yāo shòu",
    "灵兽": "líng shòu",
    "阵法": "zhèn fǎ",
    "符箓": "fú lù",
    "血脉": "xuè mài",
    "天赋": "tiān fù",
    "系统": "xì tǒng",
    "任务": "rèn wù",
    "属性": "shǔ xìng",
    "面板": "miàn bǎn",
    "江湖": "jiāng hú",
    "武林": "wǔ lín",
    "内力": "nèi lì",
    "轻功": "qīng gōng",
    "凡人": "fán rén",
    "修士": "xiū shì",
    "强者": "qiáng zhě",
    "至尊": "zhì zūn",
    "大帝": "dà dì",
    "天下": "tiān xià",
    "世界": "shì jiè",
}

PINYIN_CHARS: dict[str, str] = {
    # Pronouns, particles & high-frequency grammar
    "我": "wǒ",
    "你": "nǐ",
    "您": "nín",
    "他": "tā",
    "她": "tā",
    "它": "tā",
    "们": "men",
    "的": "de",
    "了": "le",
    "是": "shì",
    "在": "zài",
    "有": "yǒu",
    "不": "bù",
    "这": "zhè",
    "那": "nà",
    "就": "jiù",
    "也": "yě",
    "都": "dōu",
    "和": "hé",
    "与": "yǔ",
    "而": "ér",
    "但": "dàn",
    "却": "què",
    "已": "yǐ",
    "将": "jiāng",
    "把": "bǎ",
    "被": "bèi",
    "从": "cóng",
    "向": "xiàng",
    "对": "duì",
    "到": "dào",
    "于": "yú",
    "以": "yǐ",
    "为": "wéi",
    "之": "zhī",
    "其": "qí",
    "此": "cǐ",
    "何": "hé",
    "无": "wú",
    "非": "fēi",
    "若": "ruò",
    "如": "rú",
    "则": "zé",
    "乃": "nǎi",
    "甚": "shèn",
    "更": "gèng",
    "最": "zuì",
    "很": "hěn",
    "太": "tài",
    "只": "zhǐ",
    "才": "cái",
    "又": "yòu",
    "再": "zài",
    "还": "hái",
    "正": "zhèng",
    "忽": "hū",
    "然": "rán",
    "竟": "jìng",
    "便": "biàn",
    "遂": "suì",
    "即": "jí",
    # Numbers, chapters & progression ranks
    "一": "yī",
    "二": "èr",
    "三": "sān",
    "四": "sì",
    "五": "wǔ",
    "六": "liù",
    "七": "qī",
    "八": "bā",
    "九": "jiǔ",
    "十": "shí",
    "百": "bǎi",
    "千": "qiān",
    "万": "wàn",
    "亿": "yì",
    "两": "liǎng",
    "第": "dì",
    "章": "zhāng",
    "回": "huí",
    "卷": "juǎn",
    "个": "gè",
    "位": "wèi",
    "名": "míng",
    "层": "céng",
    "重": "chóng",
    "阶": "jiē",
    "级": "jí",
    "品": "pǐn",
    "境": "jìng",
    # Cultivation, realms, cosmology & elements
    "气": "qì",
    "灵": "líng",
    "道": "dào",
    "仙": "xiān",
    "神": "shén",
    "魔": "mó",
    "妖": "yāo",
    "鬼": "guǐ",
    "佛": "fó",
    "圣": "shèng",
    "尊": "zūn",
    "帝": "dì",
    "皇": "huáng",
    "王": "wáng",
    "侯": "hóu",
    "宗": "zōng",
    "派": "pài",
    "门": "mén",
    "阁": "gé",
    "殿": "diàn",
    "宫": "gōng",
    "楼": "lóu",
    "塔": "tǎ",
    "城": "chéng",
    "国": "guó",
    "界": "jiè",
    "域": "yù",
    "州": "zhōu",
    "天": "tiān",
    "地": "dì",
    "玄": "xuán",
    "黄": "huáng",
    "宇": "yǔ",
    "宙": "zhòu",
    "洪": "hóng",
    "荒": "huāng",
    "星": "xīng",
    "辰": "chén",
    "日": "rì",
    "月": "yuè",
    "风": "fēng",
    "云": "yún",
    "雷": "léi",
    "电": "diàn",
    "雨": "yǔ",
    "雪": "xuě",
    "霜": "shuāng",
    "冰": "bīng",
    "火": "huǒ",
    "炎": "yán",
    "水": "shuǐ",
    "木": "mù",
    "金": "jīn",
    "土": "tǔ",
    "光": "guāng",
    "暗": "àn",
    "影": "yǐng",
    "阴": "yīn",
    "阳": "yáng",
    "虚": "xū",
    "空": "kōng",
    "时": "shí",
    "山": "shān",
    "海": "hǎi",
    "江": "jiāng",
    "河": "hé",
    "林": "lín",
    "森": "sēn",
    "石": "shí",
    "玉": "yù",
    "青": "qīng",
    "红": "hóng",
    "赤": "chì",
    "白": "bái",
    "黑": "hēi",
    "紫": "zǐ",
    "蓝": "lán",
    "绿": "lǜ",
    "灰": "huī",
    "银": "yín",
    "龙": "lóng",
    "凤": "fèng",
    "虎": "hǔ",
    "狼": "láng",
    "蛇": "shé",
    "兽": "shòu",
    # Weapons, skills, artifacts & combat
    "剑": "jiàn",
    "刀": "dāo",
    "枪": "qiāng",
    "弓": "gōng",
    "箭": "jiàn",
    "盾": "dùn",
    "甲": "jiǎ",
    "宝": "bǎo",
    "器": "qì",
    "丹": "dān",
    "药": "yào",
    "符": "fú",
    "阵": "zhèn",
    "印": "yìn",
    "鼎": "dǐng",
    "钟": "zhōng",
    "拳": "quán",
    "掌": "zhǎng",
    "指": "zhǐ",
    "步": "bù",
    "法": "fǎ",
    "术": "shù",
    "诀": "jué",
    "经": "jīng",
    "功": "gōng",
    "技": "jì",
    "艺": "yì",
    "战": "zhàn",
    "斗": "dòu",
    "杀": "shā",
    "斩": "zhǎn",
    "破": "pò",
    "灭": "miè",
    "镇": "zhèn",
    "封": "fēng",
    "护": "hù",
    "守": "shǒu",
    "攻": "gōng",
    "防": "fáng",
    "退": "tuì",
    "进": "jìn",
    "飞": "fēi",
    "落": "luò",
    "起": "qǐ",
    "立": "lì",
    "行": "xíng",
    "走": "zǒu",
    "来": "lái",
    "去": "qù",
    "出": "chū",
    "入": "rù",
    "上": "shàng",
    "下": "xià",
    "前": "qián",
    "后": "hòu",
    "左": "zuǒ",
    "右": "yòu",
    "中": "zhōng",
    "内": "nèi",
    "外": "wài",
    # Descriptors, body, mind, characters & verbs
    "大": "dà",
    "小": "xiǎo",
    "高": "gāo",
    "低": "dī",
    "长": "cháng",
    "短": "duǎn",
    "强": "qiáng",
    "弱": "ruò",
    "生": "shēng",
    "死": "sǐ",
    "命": "mìng",
    "魂": "hún",
    "魄": "pò",
    "心": "xīn",
    "意": "yì",
    "念": "niàn",
    "血": "xuè",
    "骨": "gǔ",
    "肉": "ròu",
    "身": "shēn",
    "体": "tǐ",
    "手": "shǒu",
    "眼": "yǎn",
    "目": "mù",
    "眉": "méi",
    "口": "kǒu",
    "声": "shēng",
    "音": "yīn",
    "笑": "xiào",
    "怒": "nù",
    "惊": "jīng",
    "冷": "lěng",
    "寒": "hán",
    "暖": "nuǎn",
    "热": "rè",
    "静": "jìng",
    "动": "dòng",
    "明": "míng",
    "清": "qīng",
    "深": "shēn",
    "远": "yuǎn",
    "近": "jìn",
    "古": "gǔ",
    "今": "jīn",
    "新": "xīn",
    "老": "lǎo",
    "少": "shào",
    "人": "rén",
    "者": "zhě",
    "师": "shī",
    "徒": "tú",
    "主": "zhǔ",
    "仆": "pú",
    "友": "yǒu",
    "敌": "dí",
    "父": "fù",
    "母": "mǔ",
    "子": "zǐ",
    "女": "nǚ",
    "兄": "xiōng",
    "弟": "dì",
    "姐": "jiě",
    "妹": "mèi",
    "说": "shuō",
    "问": "wèn",
    "答": "dá",
    "看": "kàn",
    "见": "jiàn",
    "听": "tīng",
    "闻": "wén",
    "知": "zhī",
    "觉": "jué",
    "想": "xiǎng",
    "思": "sī",
    "望": "wàng",
    "视": "shì",
    "炼": "liàn",
    "修": "xiū",
    "悟": "wù",
    "成": "chéng",
    "败": "bài",
    "胜": "shèng",
    "负": "fù",
    "得": "dé",
    "失": "shī",
    "开": "kāi",
    "合": "hé",
    "聚": "jù",
    "散": "sàn",
    "化": "huà",
    "变": "biàn",
    "引": "yǐn",
    "控": "kòng",
    "握": "wò",
    "拔": "bá",
    "挥": "huī",
    "压": "yā",
    "震": "zhèn",
    "裂": "liè",
    "碎": "suì",
    "燃": "rán",
    "涌": "yǒng",
    "流": "liú",
    "转": "zhuǎn",
    "凝": "níng",
    "结": "jié",
    "升": "shēng",
    "降": "jiàng",
    "极": "jí",
    "巅": "diān",
    "峰": "fēng",
    "渊": "yuān",
    "谷": "gǔ",
    "脉": "mài",
    "源": "yuán",
    "核": "hé",
    "晶": "jīng",
    "髓": "suǐ",
    "纹": "wén",
    "力": "lì",
    "威": "wēi",
    "势": "shì",
    "能": "néng",
    "量": "liàng",
    "真": "zhēn",
    "假": "jiǎ",
    "邪": "xié",
    "善": "shàn",
    "恶": "è",
    "凡": "fán",
    "尘": "chén",
    "世": "shì",
    "间": "jiān",
    "年": "nián",
    "岁": "suì",
    "夜": "yè",
    "晨": "chén",
    "梦": "mèng",
    "缘": "yuán",
    "劫": "jié",
    "难": "nán",
    "灾": "zāi",
    "厄": "è",
    "秘": "mì",
    "奇": "qí",
    "异": "yì",
    "绝": "jué",
    "独": "dú",
    "傲": "ào",
    "霸": "bà",
    "狂": "kuáng",
    "幽": "yōu",
    "冥": "míng",
    "苍": "cāng",
    "穹": "qióng",
    "霄": "xiāo",
    "鸿": "hóng",
    "蒙": "méng",
    "混": "hùn",
    "沌": "dùn",
    "初": "chū",
    "始": "shǐ",
    "终": "zhōng",
    "永": "yǒng",
    "恒": "héng",
    "轮": "lún",
    "墨": "mò",
    "苏": "sū",
    "瑶": "yáo",
    "杨": "yáng",
    "陈": "chén",
    "李": "lǐ",
    "张": "zhāng",
    "赵": "zhào",
    "叶": "yè",
    "楚": "chǔ",
    "萧": "xiāo",
    "秦": "qín",
    "周": "zhōu",
    "陆": "lù",
    "沈": "shěn",
    "顾": "gù",
    # Additional common surnames, materials, places, and web-novel characters
    "刘": "liú",
    "吴": "wú",
    "徐": "xú",
    "孙": "sūn",
    "马": "mǎ",
    "朱": "zhū",
    "胡": "hú",
    "郭": "guō",
    "罗": "luó",
    "郑": "zhèng",
    "梁": "liáng",
    "谢": "xiè",
    "宋": "sòng",
    "唐": "táng",
    "许": "xǔ",
    "韩": "hán",
    "冯": "féng",
    "邓": "dèng",
    "曹": "cáo",
    "彭": "péng",
    "曾": "zēng",
    "肖": "xiào",
    "田": "tián",
    "董": "dǒng",
    "袁": "yuán",
    "潘": "pān",
    "蒋": "jiǎng",
    "蔡": "cài",
    "余": "yú",
    "杜": "dù",
    "程": "chéng",
    "魏": "wèi",
    "吕": "lǚ",
    "丁": "dīng",
    "任": "rèn",
    "姚": "yáo",
    "卢": "lú",
    "姜": "jiāng",
    "崔": "cuī",
    "谭": "tán",
    "汪": "wāng",
    "范": "fàn",
    "廖": "liào",
    "贾": "jiǎ",
    "夏": "xià",
    "韦": "wéi",
    "付": "fù",
    "方": "fāng",
    "邹": "zōu",
    "孟": "mèng",
    "熊": "xióng",
    "邱": "qiū",
    "尹": "yǐn",
    "薛": "xuē",
    "闫": "yán",
    "段": "duàn",
    "史": "shǐ",
    "陶": "táo",
    "黎": "lí",
    "贺": "hè",
    "毛": "máo",
    "郝": "hǎo",
    "龚": "gōng",
    "邵": "shào",
    "钱": "qián",
    "严": "yán",
    "武": "wǔ",
    "戴": "dài",
    "莫": "mò",
    "孔": "kǒng",
    "汤": "tāng",
    "宁": "níng",
    "傅": "fù",
    "欧": "ōu",
    "司": "sī",
    "慕": "mù",
    "容": "róng",
    "南": "nán",
    "北": "běi",
    "东": "dōng",
    "西": "xī",
    "轩": "xuān",
    "辕": "yuán",
    "诸": "zhū",
    "葛": "gě",
    "颜": "yán",
    "柳": "liǔ",
    "梅": "méi",
    "兰": "lán",
    "竹": "zhú",
    "菊": "jú",
    "莲": "lián",
    "花": "huā",
    "草": "cǎo",
    "树": "shù",
    "松": "sōng",
    "枫": "fēng",
    "铁": "tiě",
    "铜": "tóng",
    "钢": "gāng",
    "锡": "xī",
    "羽": "yǔ",
    "翼": "yì",
    "现": "xiàn",
    "幻": "huàn",
    "实": "shí",
    "残": "cán",
    "断": "duàn",
    "禁": "jìn",
    "锁": "suǒ",
    "噬": "shì",
    "吞": "tūn",
    "铸": "zhù",
    "锻": "duàn",
    "炉": "lú",
    "珠": "zhū",
    "镜": "jìng",
    "戒": "jiè",
    "袍": "páo",
    "衣": "yī",
    "冠": "guān",
    "舟": "zhōu",
    "船": "chuán",
    "旗": "qí",
    "碑": "bēi",
    "墓": "mù",
    "堂": "táng",
    "院": "yuàn",
    "府": "fǔ",
    "家": "jiā",
    "族": "zú",
    "氏": "shì",
    "村": "cūn",
    "岛": "dǎo",
    "崖": "yá",
    "岭": "lǐng",
    "湖": "hú",
    "池": "chí",
    "潭": "tán",
    "泉": "quán",
    "溪": "xī",
    "关": "guān",
    "桥": "qiáo",
    "路": "lù",
    "毒": "dú",
    "医": "yī",
    "酒": "jiǔ",
    "茶": "chá",
    "焰": "yàn",
    "烟": "yān",
    "雾": "wù",
    "霞": "xiá",
    "辉": "huī",
    "耀": "yào",
    "芒": "máng",
    "煞": "shà",
    "怨": "yuàn",
    "仇": "chóu",
    "恩": "ēn",
    "情": "qíng",
    "爱": "ài",
    "恨": "hèn",
    "书": "shū",
    "图": "tú",
    "录": "lù",
    "传": "chuán",
    "记": "jì",
    "琴": "qín",
    "棋": "qí",
    "画": "huà",
    "笔": "bǐ",
    "扇": "shàn",
    "灯": "dēng",
    "铃": "líng",
    "笛": "dí",
    "鼓": "gǔ",
    "斧": "fǔ",
    "锤": "chuí",
    "鞭": "biān",
    "戟": "jǐ",
    "矛": "máo",
    "棍": "gùn",
    "杖": "zhàng",
    "鹤": "hè",
    "鹰": "yīng",
    "狐": "hú",
    "猿": "yuán",
    "龟": "guī",
    "鲲": "kūn",
    "鹏": "péng",
    "麟": "lín",
    "凰": "huáng",
    "虫": "chóng",
    "鸟": "niǎo",
    "鱼": "yú",
    "筑": "zhù",
    "基": "jī",
    "婴": "yīng",
    "渡": "dù",
    "乘": "chéng",
    "识": "shí",
    "归": "guī",
    "隐": "yǐn",
    "显": "xiǎn",
    "藏": "cáng",
    "春": "chūn",
    "秋": "qiū",
    "冬": "dōng",
    "凌": "líng",
    "逸": "yì",
    "昊": "hào",
    "泽": "zé",
    "宸": "chén",
    "汐": "xī",
    "璃": "lí",
    "曦": "xī",
}

BILINGUAL_CSS = """body {
  font-family: Georgia, "Times New Roman", serif;
  line-height: 1.68;
  margin: 1.2em auto;
  padding: 0 0.85em;
  max-width: 40em;
  color: inherit;
}

h1.chapter-title, h1.toc-title {
  font-size: 1.45em;
  line-height: 1.3;
  margin: 0.4em 0 0.45em;
  padding-bottom: 0.35em;
  border-bottom: 1px solid #d0d7de;
}

p.chapter-source-title {
  font-size: 0.96em;
  opacity: 0.78;
  margin: 0 0 1.2em;
  font-family: "Noto Serif SC", "Noto Serif JP", "Noto Serif KR", Georgia, serif;
}

.bi-pair {
  margin: 0 0 1.15em;
  padding-bottom: 0.55em;
  border-bottom: 1px solid rgba(127, 127, 127, 0.16);
}

.bi-orig {
  margin: 0 0 0.45em;
  padding: 0.45em 0.7em;
  border-left: 3px solid rgba(74, 111, 165, 0.55);
  background-color: rgba(127, 127, 127, 0.08);
  font-family: "Noto Serif SC", "Noto Serif JP", "Noto Serif KR", "Microsoft YaHei", serif;
  font-size: 0.95em;
  line-height: 1.95;
  color: inherit;
  opacity: 0.9;
}

.bi-trans {
  margin: 0 0 0.35em;
  text-indent: 0;
  color: inherit;
}

details.bi-orig-toggle {
  margin: 0.2em 0 0.4em;
  font-size: 0.9em;
  color: inherit;
}

details.bi-orig-toggle summary {
  cursor: pointer;
  opacity: 0.72;
  font-family: system-ui, -apple-system, sans-serif;
  font-size: 0.85em;
  letter-spacing: 0.03em;
  margin-bottom: 0.35em;
}

ruby {
  ruby-position: over;
}

rt {
  font-size: 0.58em;
  font-family: system-ui, -apple-system, sans-serif;
  opacity: 0.82;
}

a.lore-ref {
  color: inherit;
  text-decoration: none;
  border-bottom: 1px dotted #4a6fa5;
}

a.tl-ref {
  font-size: 0.78em;
  vertical-align: super;
  text-decoration: none;
  color: #1f4e8c;
  margin-left: 0.12em;
}

hr.scene-break {
  border: none;
  border-top: 1px solid #8c959f;
  width: 35%;
  margin: 1.5em auto;
}

.system-box {
  background-color: rgba(127, 127, 127, 0.12);
  border-left: 3px solid #4a6fa5;
  padding: 0.65em 0.9em;
  margin: 0.95em 0;
  font-family: "Courier New", Consolas, monospace;
  font-size: 0.92em;
  line-height: 1.45;
  border-radius: 2px;
  color: inherit;
}

section.tl-notes, section.lore-notes {
  margin-top: 1.8em;
  padding-top: 0.75em;
  border-top: 1px solid #d0d7de;
  font-size: 0.88em;
  color: inherit;
  opacity: 0.9;
}

aside.tl-note, aside.lore-note {
  margin: 0.45em 0;
}

aside.tl-note p, aside.lore-note p {
  margin: 0;
}

nav#toc ol, nav#landmarks ol {
  padding-left: 1.4em;
  line-height: 1.8;
}

nav#toc a, nav#landmarks a {
  text-decoration: none;
  color: #1f4e8c;
}

@media (prefers-color-scheme: dark) {
  body {
    color: inherit;
    background-color: transparent;
  }

  h1.chapter-title, h1.toc-title, section.tl-notes, section.lore-notes {
    border-color: rgba(255, 255, 255, 0.24);
  }

  .bi-orig {
    background-color: rgba(255, 255, 255, 0.07);
    border-left-color: #7aa7e0;
  }

  a.lore-ref {
    border-bottom-color: #7cb7ff;
  }

  nav#toc a, nav#landmarks a, a.tl-ref {
    color: #7cb7ff;
  }
}
"""

BILINGUAL_RTL_CSS = """
html[dir="rtl"], body[dir="rtl"] {
  direction: rtl;
  text-align: right;
}

[dir="rtl"] {
  direction: rtl;
  text-align: right;
}

[dir="ltr"] {
  direction: ltr;
  text-align: left;
}

.bi-orig[dir="rtl"], .system-box[dir="rtl"], body[dir="rtl"] .system-box {
  border-left: none;
  border-right: 3px solid #4a6fa5;
}

body[dir="rtl"] nav#toc ol, body[dir="rtl"] nav#landmarks ol {
  padding-left: 0;
  padding-right: 1.4em;
}
"""


def _get_story_bible_mod() -> Any:
    return importlib.import_module("02_story_bible")


def _get_export_epub_mod() -> Any:
    return importlib.import_module("04_export_epub")


def strip_xml_control_chars(text: Any) -> str:
    """Strip XML 1.0 illegal control characters from any text value."""
    if text is None:
        return ""
    return XML_ILLEGAL_CTRL_RE.sub("", str(text))


_ALIGN_DP_MAX_PARAS = 400
_ALIGN_MERGE_PENALTY = 0.15
_ALIGN_SKIP_PENALTY = 0.45


def align_paragraphs(
    src_paras: list[str],
    tgt_paras: list[str],
) -> list[tuple[str, str]]:
    """Align source and target paragraphs using Gale-Church-style length-weighted DP.

    Fast-paths to direct 1:1 pairing when counts match, either list is empty,
    or either chapter exceeds 400 paragraphs. Otherwise aligns via DP over
    1-1, 2-1, 1-2, 1-0, and 0-1 moves using normalized relative character lengths
    so merged or split paragraphs stay synchronized instead of drifting off-by-one.
    """
    n = len(src_paras)
    m = len(tgt_paras)
    if n == 0 or m == 0 or n == m or n > _ALIGN_DP_MAX_PARAS or m > _ALIGN_DP_MAX_PARAS:
        return list(zip_longest(src_paras, tgt_paras, fillvalue=""))

    src_lens = [max(1, len(p.strip())) for p in src_paras]
    tgt_lens = [max(1, len(p.strip())) for p in tgt_paras]
    total_src = float(sum(src_lens))
    total_tgt = float(sum(tgt_lens))
    scale = 0.5 * (n + m)
    s_w = [(length / total_src) * scale for length in src_lens]
    t_w = [(length / total_tgt) * scale for length in tgt_lens]

    def _pair_cost(sw: float, tw: float) -> float:
        mean = max(0.05, 0.5 * (sw + tw))
        return abs(sw - tw) / math.sqrt(mean)

    inf = float("inf")
    dp: list[list[float]] = [[inf] * (m + 1) for _ in range(n + 1)]
    back: list[list[tuple[int, int] | None]] = [[None] * (m + 1) for _ in range(n + 1)]
    dp[0][0] = 0.0

    for i in range(n + 1):
        row = dp[i]
        for j in range(m + 1):
            cur = row[j]
            if cur == inf:
                continue

            # 1-1 alignment
            if i < n and j < m:
                cost = cur + _pair_cost(s_w[i], t_w[j])
                if cost < dp[i + 1][j + 1]:
                    dp[i + 1][j + 1] = cost
                    back[i + 1][j + 1] = (1, 1)

            # 2-1 alignment (two source paragraphs merged into one target paragraph)
            if i + 2 <= n and j < m:
                cost = cur + _pair_cost(s_w[i] + s_w[i + 1], t_w[j]) + _ALIGN_MERGE_PENALTY
                if cost < dp[i + 2][j + 1]:
                    dp[i + 2][j + 1] = cost
                    back[i + 2][j + 1] = (2, 1)

            # 1-2 alignment (one source paragraph split into two target paragraphs)
            if i < n and j + 2 <= m:
                cost = cur + _pair_cost(s_w[i], t_w[j] + t_w[j + 1]) + _ALIGN_MERGE_PENALTY
                if cost < dp[i + 1][j + 2]:
                    dp[i + 1][j + 2] = cost
                    back[i + 1][j + 2] = (1, 2)

            # 1-0 alignment (unmatched source paragraph)
            if i < n:
                cost = cur + (s_w[i] / math.sqrt(max(0.05, 0.5 * s_w[i]))) + _ALIGN_SKIP_PENALTY
                if cost < dp[i + 1][j]:
                    dp[i + 1][j] = cost
                    back[i + 1][j] = (1, 0)

            # 0-1 alignment (unmatched target paragraph)
            if j < m:
                cost = cur + (t_w[j] / math.sqrt(max(0.05, 0.5 * t_w[j]))) + _ALIGN_SKIP_PENALTY
                if cost < dp[i][j + 1]:
                    dp[i][j + 1] = cost
                    back[i][j + 1] = (0, 1)

    aligned_rev: list[tuple[str, str]] = []
    i, j = n, m
    while i > 0 or j > 0:
        step = back[i][j]
        if step is None:
            return list(zip_longest(src_paras, tgt_paras, fillvalue=""))
        ds, dt = step
        src_chunk = "\n\n".join(src_paras[i - ds : i]) if ds else ""
        tgt_chunk = "\n\n".join(tgt_paras[j - dt : j]) if dt else ""
        aligned_rev.append((src_chunk, tgt_chunk))
        i -= ds
        j -= dt

    aligned_rev.reverse()
    return aligned_rev


def _verify_xhtml_well_formed(xhtml: str, *, label: str = "chapter") -> None:
    """Validate that a generated XHTML document parses as well-formed XML."""
    try:
        ET.fromstring(xhtml.encode("utf-8"))
    except ET.ParseError as exc:
        raise ValueError(f"Generated malformed XHTML for {label}: {exc}") from exc


def _normalize_lang_code(raw: Any, *, default: str, for_source: bool = False) -> str:
    """Normalize language codes cleanly while tolerating extended RTL codes (he, fa, ur)."""
    text = str(raw or "").strip()
    if not text:
        return default
    try:
        if for_source:
            norm = lang_profiles.normalize_source_lang(text)
            if norm and norm != "auto":
                return norm
        else:
            return lang_profiles.normalize_target_lang(text)
    except ValueError:
        pass
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "", text).lower().replace("_", "-")
    if not cleaned or cleaned == "auto":
        return default
    return cleaned


def _is_rtl_lang(lang_code: str) -> bool:
    """Return True for RTL languages including Arabic, Hebrew, Persian, and Urdu."""
    primary = (lang_code or "").strip().lower().replace("_", "-").split("-")[0]
    if primary in _RTL_LANG_CODES:
        return True
    try:
        return bool(lang_profiles.get_target_language_profile(primary).rtl)
    except ValueError:
        return False


def _safe_profile_target_lang(lang_code: str) -> str:
    """Return a target_lang accepted by lang_profiles (defaulting to 'en' for extended codes)."""
    try:
        return lang_profiles.normalize_target_lang(lang_code)
    except ValueError:
        return "en"


def _as_bible_dict(bible: Any) -> dict[str, Any]:
    if hasattr(bible, "model_dump"):
        return bible.model_dump()
    return bible if isinstance(bible, dict) else {}


def _looks_like_romanized_name(zh: str, en: str) -> bool:
    """Return True if a character's English name looks like a clean romanization (e.g. 'Lin Fan')."""
    if not zh or not en or not _HAN_RE.search(zh):
        return False
    cleaned = en.strip()
    if not _ROMANIZED_NAME_RE.fullmatch(cleaned):
        return False
    words = [w.strip("'-’") for w in cleaned.split() if w.strip("'-’")]
    if not words or len(words) > 4:
        return False
    if any(w.lower() in _ENGLISH_TITLE_STOPWORDS for w in words):
        return False
    return True


def _build_bible_ruby_map(
    bible: dict[str, Any] | None,
    *,
    is_chinese: bool,
) -> dict[str, str]:
    """Build source-term -> reading map from Story Bible pronunciations/romanizations."""
    data = _as_bible_dict(bible)
    if not data:
        return {}
    mapping: dict[str, str] = {}

    for char in data.get("characters") or []:
        if not isinstance(char, dict):
            continue
        zh = strip_xml_control_chars(char.get("zh") or "").strip()
        if not zh:
            continue
        pron = strip_xml_control_chars(char.get("pronunciation") or "").strip()
        en = strip_xml_control_chars(char.get("en") or "").strip()
        if pron:
            mapping[zh] = pron
        elif is_chinese and _looks_like_romanized_name(zh, en):
            mapping[zh] = en

    for entry in data.get("lore_entries") or []:
        if not isinstance(entry, dict):
            continue
        zh = strip_xml_control_chars(entry.get("zh") or "").strip()
        pron = strip_xml_control_chars(entry.get("pronunciation") or "").strip()
        if zh and pron and zh not in mapping:
            mapping[zh] = pron

    for ladder in data.get("hierarchies") or []:
        if not isinstance(ladder, dict):
            continue
        for tier in ladder.get("tiers") or []:
            if not isinstance(tier, dict):
                continue
            zh = strip_xml_control_chars(tier.get("zh") or "").strip()
            pron = strip_xml_control_chars(tier.get("pronunciation") or "").strip()
            if zh and pron and zh not in mapping:
                mapping[zh] = pron

    return mapping


def _sanitize_existing_ruby_tag(raw_ruby: str) -> str:
    """Validate and XML-escape an existing <ruby>...</ruby> element."""
    inner_match = re.match(r"^<ruby\b[^>]*>(.*)</ruby>$", raw_ruby, re.IGNORECASE | re.DOTALL)
    if not inner_match:
        return html.escape(raw_ruby, quote=False)
    inner = inner_match.group(1)
    # Remove optional <rp>...</rp> fallbacks and <rb> wrappers cleanly
    cleaned = re.sub(r"<rp\b[^>]*>.*?</rp>", "", inner, flags=re.IGNORECASE | re.DOTALL)
    cleaned = re.sub(r"</?rb\b[^>]*>", "", cleaned, flags=re.IGNORECASE)

    pairs = list(_RUBY_INNER_PAIR_RE.finditer(cleaned))
    if not pairs:
        return html.escape(raw_ruby, quote=False)

    rebuilt: list[str] = ["<ruby>"]
    cursor = 0
    for m in pairs:
        leading = cleaned[cursor : m.start()]
        if leading:
            rebuilt.append(html.escape(re.sub(r"<[^>]+>", "", leading), quote=False))
        base = html.escape(m.group(1), quote=False)
        rt = html.escape(m.group(2), quote=False)
        rebuilt.append(f"{base}<rt>{rt}</rt>")
        cursor = m.end()
    trailing = cleaned[cursor:]
    if trailing:
        rebuilt.append(html.escape(re.sub(r"<[^>]+>", "", trailing), quote=False))
    rebuilt.append("</ruby>")
    return "".join(rebuilt)


def _render_ruby_pair(base: str, reading: str) -> str:
    """Emit a strictly XML-escaped <ruby>base<rt>reading</rt></ruby> element."""
    esc_base = html.escape(strip_xml_control_chars(base), quote=False)
    esc_rt = html.escape(strip_xml_control_chars(reading), quote=False)
    return f"<ruby>{esc_base}<rt>{esc_rt}</rt></ruby>"


def _annotate_plain_segment(
    segment: str,
    lookup: dict[str, str],
    max_term_len: int,
) -> str:
    """Annotate plain text using longest-match-first lookup while strictly XML-escaping all text."""
    if not segment:
        return ""
    if not lookup or max_term_len <= 0:
        return html.escape(segment, quote=False)

    out: list[str] = []
    n = len(segment)
    i = 0
    while i < n:
        matched = False
        upper = min(max_term_len, n - i)
        for length in range(upper, 0, -1):
            cand = segment[i : i + length]
            reading = lookup.get(cand)
            if reading is not None:
                out.append(_render_ruby_pair(cand, reading))
                i += length
                matched = True
                break
        if not matched:
            out.append(html.escape(segment[i], quote=False))
            i += 1
    return "".join(out)


def annotate_ruby_html(
    text: str,
    *,
    source_lang: str = "zh",
    bible: dict[str, Any] | None = None,
) -> str:
    """Convert/annotate Ruby (Furigana / Pinyin) into strictly valid XHTML <ruby>base<rt>reading</rt></ruby>."""
    cleaned = strip_xml_control_chars(text)
    if not cleaned:
        return ""

    norm_lang = _normalize_lang_code(source_lang, default="zh", for_source=True)
    is_ja = norm_lang == "ja"
    is_zh = norm_lang == "zh"

    # Build lookup dictionary for plain-text annotation
    lookup: dict[str, str] = {}
    if is_zh:
        lookup.update(PINYIN_CHARS)
        lookup.update(PINYIN_COMPOUNDS)
    bible_map = _build_bible_ruby_map(bible, is_chinese=is_zh)
    lookup.update(bible_map)
    max_term_len = max((len(k) for k in lookup), default=0)

    out: list[str] = []
    pos = 0
    for match in _RUBY_TOKEN_RE.finditer(cleaned):
        start, end = match.span()
        if start > pos:
            out.append(_annotate_plain_segment(cleaned[pos:start], lookup, max_term_len))

        if match.group("html") is not None:
            out.append(_sanitize_existing_ruby_tag(match.group("html")))
        elif match.group("aozora_bar") is not None:
            base = match.group(3)
            reading = match.group(4)
            out.append(_render_ruby_pair(base, reading))
        elif match.group("aozora_kanji") is not None:
            base = match.group(6)
            reading = match.group(7)
            # Treat Kanji《reading》 as ruby in Japanese mode or when reading uses kana/Latin;
            # avoid corrupting Chinese book titles like 修炼《九阳神功》 in zh mode.
            if is_ja or _KANA_RE.search(reading) or _LATIN_OR_PINYIN_RE.search(reading):
                out.append(_render_ruby_pair(base, reading))
            else:
                out.append(_annotate_plain_segment(match.group("aozora_kanji"), lookup, max_term_len))
        elif match.group("paren_kana") is not None:
            base = match.group(9)
            reading = match.group(10)
            out.append(_render_ruby_pair(base, reading))

        pos = end

    if pos < len(cleaned):
        out.append(_annotate_plain_segment(cleaned[pos:], lookup, max_term_len))

    return "".join(out)


def _format_lore_aside_html(item: dict[str, Any], lore_id: str) -> str:
    """Render a single spoiler-safe Story Bible <aside epub:type='footnote'> block."""
    term = html.escape(strip_xml_control_chars(item.get("term") or ""), quote=False)
    source = strip_xml_control_chars(item.get("source") or "").strip()
    pron = strip_xml_control_chars(item.get("pronunciation") or "").strip()
    category = strip_xml_control_chars(item.get("category") or "lore").strip()
    summary = strip_xml_control_chars(item.get("summary") or "").strip()
    gender = strip_xml_control_chars(item.get("gender") or "").strip()
    speech_style = strip_xml_control_chars(item.get("speech_style") or "").strip()

    head_parts = [f"<strong>{term}</strong>"]
    if source and source.lower() != str(item.get("term") or "").strip().lower():
        head_parts.append(f" ({html.escape(source, quote=False)})")
    if pron:
        head_parts.append(f" [{html.escape(pron, quote=False)}]")
    head_parts.append(f" — <em>{html.escape(category, quote=False)}</em>")

    detail_parts: list[str] = []
    if summary:
        detail_parts.append(html.escape(summary, quote=False))
    if gender and gender != "unknown":
        detail_parts.append(f"Gender: {html.escape(gender, quote=False)}")
    if speech_style:
        detail_parts.append(f"Voice: {html.escape(speech_style, quote=False)}")

    rels = item.get("relationships") or []
    if isinstance(rels, list) and rels:
        rel_snippets: list[str] = []
        for r in rels[:4]:
            if not isinstance(r, dict):
                continue
            src = strip_xml_control_chars(r.get("source") or "").strip()
            tgt = strip_xml_control_chars(r.get("target") or "").strip()
            rel_name = strip_xml_control_chars(r.get("relation") or "").strip()
            addr = strip_xml_control_chars(r.get("address_form") or "").strip()
            if src and tgt:
                frag = f"{html.escape(src, quote=False)} -&gt; {html.escape(tgt, quote=False)}"
                if rel_name:
                    frag += f" ({html.escape(rel_name, quote=False)})"
                if addr:
                    frag += f": {html.escape(addr, quote=False)}"
                rel_snippets.append(frag)
        if rel_snippets:
            detail_parts.append("Relations: " + "; ".join(rel_snippets))

    evolutions = item.get("evolution") or []
    if isinstance(evolutions, list) and evolutions:
        ev_snippets = [
            f"Ch.{int(ev.get('chapter', 1))}: {html.escape(strip_xml_control_chars(ev.get('note') or ''), quote=False)}"
            for ev in evolutions
            if isinstance(ev, dict) and str(ev.get("note") or "").strip()
        ]
        if ev_snippets:
            detail_parts.append("Arc: " + "; ".join(ev_snippets))

    body_text = ". ".join(detail_parts)
    full_p = "".join(head_parts) + (f". {body_text}" if body_text else "")
    esc_id = html.escape(lore_id, quote=True)
    return f'      <aside epub:type="footnote" id="{esc_id}" class="lore-note"><p>{full_p}</p></aside>'


def _inject_tooltip_links_in_html(
    inline_html: str,
    *,
    chapter_index: int,
    candidates: list[tuple[str, re.Pattern[str], dict[str, Any]]],
    linked_keys: set[str],
    chapter_lore_notes: list[tuple[str, dict[str, Any]]],
) -> str:
    """Link the FIRST occurrence of each spoiler-safe term in inline XHTML without nesting <a> tags."""
    if not inline_html or not candidates:
        return inline_html

    tokens = _HTML_TAG_SPLIT_RE.split(inline_html)
    anchor_depth = 0

    for tok_idx, tok in enumerate(tokens):
        if not tok:
            continue
        if tok_idx % 2 == 1:
            lower_tag = tok.lower()
            if lower_tag.startswith("<a ") or lower_tag == "<a>":
                anchor_depth += 1
            elif lower_tag.startswith("</a"):
                anchor_depth = max(0, anchor_depth - 1)
            continue

        if anchor_depth > 0:
            continue

        # Process plain text node; if a match is wrapped in <a>, split further so
        # remaining text in the same node can still match other distinct terms without nesting <a>.
        segments: list[tuple[bool, str]] = [(False, tok)]  # (is_locked_html, text)
        for key, pattern, item in candidates:
            if key in linked_keys:
                continue
            replaced_here = False
            new_segments: list[tuple[bool, str]] = []
            for is_locked, seg_text in segments:
                if is_locked or replaced_here:
                    new_segments.append((is_locked, seg_text))
                    continue
                m = pattern.search(seg_text)
                if not m:
                    new_segments.append((False, seg_text))
                    continue
                lore_id = f"lore-{chapter_index}-{len(chapter_lore_notes) + 1}"
                linked_keys.add(key)
                chapter_lore_notes.append((lore_id, item))
                before = seg_text[: m.start()]
                matched_text = m.group(0)
                after = seg_text[m.end() :]
                if before:
                    new_segments.append((False, before))
                new_segments.append(
                    (
                        True,
                        f'<a epub:type="noteref" href="#{html.escape(lore_id, quote=True)}" class="lore-ref">{matched_text}</a>',
                    )
                )
                if after:
                    new_segments.append((False, after))
                replaced_here = True
            segments = new_segments
        tokens[tok_idx] = "".join(seg for _locked, seg in segments)

    return "".join(tokens)


def _compile_tooltip_candidates(
    terms: list[dict[str, Any]],
) -> list[tuple[str, re.Pattern[str], dict[str, Any]]]:
    """Compile longest-first search patterns for eligible spoiler-safe tooltip terms."""
    ordered = sorted(
        [t for t in terms if isinstance(t, dict) and str(t.get("term") or "").strip()],
        key=lambda t: (-len(str(t.get("term") or "").strip()), str(t.get("term") or "")),
    )
    compiled: list[tuple[str, re.Pattern[str], dict[str, Any]]] = []
    seen_keys: set[str] = set()
    for item in ordered:
        raw_term = strip_xml_control_chars(item.get("term") or "").strip()
        if len(raw_term) < 2:
            continue
        key = raw_term.lower()
        if key in seen_keys:
            continue
        seen_keys.add(key)
        esc_term = html.escape(raw_term, quote=False)
        if _BOUNDARY_SCRIPT_RE.fullmatch(raw_term):
            flags = re.UNICODE if len(raw_term) <= 3 else (re.IGNORECASE | re.UNICODE)
            pat = re.compile(r"(?<!\w)" + re.escape(esc_term) + r"(?!\w)", flags)
        else:
            pat = re.compile(re.escape(esc_term))
        compiled.append((key, pat, item))
    return compiled


def _load_json_optional(path: Path) -> Any:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _resolve_target_lang_from_payload(raw_payload: Any, explicit: str) -> str:
    if explicit and explicit.strip():
        return _normalize_lang_code(explicit, default="en")
    if isinstance(raw_payload, dict):
        meta = raw_payload.get("metadata")
        if isinstance(meta, dict) and str(meta.get("target_lang") or "").strip():
            return _normalize_lang_code(meta.get("target_lang"), default="en")
        chapters = raw_payload.get("chapters")
        if isinstance(chapters, list):
            for ch in chapters:
                if isinstance(ch, dict) and str(ch.get("target_lang") or "").strip():
                    return _normalize_lang_code(ch.get("target_lang"), default="en")
    elif isinstance(raw_payload, list):
        for ch in raw_payload:
            if isinstance(ch, dict) and str(ch.get("target_lang") or "").strip():
                return _normalize_lang_code(ch.get("target_lang"), default="en")
    return "en"


def _resolve_source_lang_from_payload(
    raw_translated: Any,
    raw_chapters: Any,
    explicit: str,
    sample_text: str,
) -> str:
    if explicit and explicit.strip() and explicit.strip().lower() != "auto":
        return _normalize_lang_code(explicit, default="zh", for_source=True)
    for payload in (raw_translated, raw_chapters):
        if isinstance(payload, dict):
            meta = payload.get("metadata")
            if isinstance(meta, dict):
                val = str(meta.get("source_lang") or "").strip()
                if val and val.lower() != "auto":
                    return _normalize_lang_code(val, default="zh", for_source=True)
            items = payload.get("chapters")
        elif isinstance(payload, list):
            items = payload
        else:
            items = None
        if isinstance(items, list):
            for ch in items:
                if isinstance(ch, dict):
                    val = str(ch.get("source_lang") or "").strip()
                    if val and val.lower() != "auto":
                        return _normalize_lang_code(val, default="zh", for_source=True)
    if sample_text and sample_text.strip():
        try:
            detected = lang_profiles.detect_source_language(sample_text)
            if detected:
                return detected
        except Exception:
            pass
    return "zh"


def _build_bilingual_nav_xhtml(
    title: str,
    chapter_entries: list[dict[str, str]],
    *,
    target_lang: str,
    target_rtl: bool,
    has_cover: bool,
) -> str:
    """Build OEBPS/nav.xhtml with EPUB 3 Table of Contents and Landmarks."""
    dir_attr = ' dir="rtl"' if target_rtl else ""
    esc_lang = html.escape(target_lang, quote=True)
    escaped_title = html.escape(strip_xml_control_chars(title), quote=False)
    items = "\n".join(
        f'        <li><a href="{html.escape(entry["href"], quote=True)}">'
        f'{html.escape(strip_xml_control_chars(entry["title"]), quote=False)}</a></li>'
        for entry in chapter_entries
    )
    landmark_items: list[str] = []
    if has_cover:
        landmark_items.append('        <li><a epub:type="cover" href="cover.xhtml">Cover</a></li>')
    landmark_items.append('        <li><a epub:type="toc" href="nav.xhtml">Table of Contents</a></li>')
    if chapter_entries:
        first_href = html.escape(chapter_entries[0]["href"], quote=True)
        landmark_items.append(
            f'        <li><a epub:type="bodymatter" href="{first_href}">Start Reading</a></li>'
        )
    landmarks_block = "\n".join(landmark_items)
    return f"""<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="{esc_lang}" lang="{esc_lang}"{dir_attr}>
  <head>
    <meta charset="utf-8" />
    <title>{escaped_title} - Table of Contents</title>
    <link rel="stylesheet" type="text/css" href="styles/book.css" />
  </head>
  <body{dir_attr}>
    <nav epub:type="toc" id="toc">
      <h1 class="toc-title">{escaped_title}</h1>
      <ol>
{items}
      </ol>
    </nav>
    <nav epub:type="landmarks" id="landmarks" hidden="hidden">
      <h2>Guide</h2>
      <ol>
{landmarks_block}
      </ol>
    </nav>
  </body>
</html>
"""


def _build_bilingual_content_opf(
    book_id: str,
    title: str,
    author: str,
    modified_iso: str,
    chapter_entries: list[dict[str, str]],
    *,
    source_lang: str,
    target_lang: str,
    target_rtl: bool,
    cover_href: str | None = None,
    cover_media_type: str | None = None,
) -> str:
    """Build OEBPS/content.opf package document for Bilingual EPUB 3."""
    esc_target = html.escape(target_lang, quote=False)
    esc_target_attr = html.escape(target_lang, quote=True)
    esc_source = html.escape(source_lang, quote=False)
    escaped_title = html.escape(strip_xml_control_chars(title), quote=False)
    escaped_author = html.escape(strip_xml_control_chars(author), quote=False)
    clean_book_id = strip_xml_control_chars(book_id)

    metadata_lines = [
        f'    <dc:identifier id="bookid">{html.escape(clean_book_id, quote=False)}</dc:identifier>',
        f"    <dc:title>{escaped_title}</dc:title>",
        f"    <dc:creator>{escaped_author}</dc:creator>",
        f"    <dc:language>{esc_target}</dc:language>",
    ]
    if source_lang and source_lang.lower() != target_lang.lower():
        metadata_lines.append(f"    <dc:language>{esc_source}</dc:language>")
    metadata_lines.append(f'    <meta property="dcterms:modified">{modified_iso}</meta>')
    if cover_href:
        metadata_lines.append('    <meta name="cover" content="cover-image" />')
    metadata_block = "\n".join(metadata_lines)

    manifest_items = [
        '    <item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav" />',
        '    <item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml" />',
        '    <item id="css" href="styles/book.css" media-type="text/css" />',
    ]
    if cover_href and cover_media_type:
        manifest_items.append(
            '    <item id="cover-page" href="cover.xhtml" media-type="application/xhtml+xml" properties="svg" />'
        )
        manifest_items.append(
            f'    <item id="cover-image" href="{html.escape(cover_href, quote=True)}" '
            f'media-type="{html.escape(cover_media_type, quote=True)}" properties="cover-image" />'
        )
    spine_items = (
        ['    <itemref idref="cover-page" />', '    <itemref idref="nav" />']
        if (cover_href and cover_media_type)
        else ['    <itemref idref="nav" />']
    )

    for entry in chapter_entries:
        item_id = html.escape(entry["id"], quote=True)
        href = html.escape(entry["href"], quote=True)
        manifest_items.append(
            f'    <item id="{item_id}" href="{href}" media-type="application/xhtml+xml" />'
        )
        spine_items.append(f'    <itemref idref="{item_id}" />')

    manifest_block = "\n".join(manifest_items)
    spine_block = "\n".join(spine_items)
    spine_dir_attr = ' page-progression-direction="rtl"' if target_rtl else ""

    return f"""<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="bookid" xml:lang="{esc_target_attr}">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
{metadata_block}
  </metadata>
  <manifest>
{manifest_block}
  </manifest>
  <spine toc="ncx"{spine_dir_attr}>
{spine_block}
  </spine>
</package>
"""


def _render_bilingual_chapter_xhtml(
    chapter: dict[str, Any],
    raw_chapter: dict[str, Any] | None,
    *,
    source_lang: str,
    target_lang: str,
    source_rtl: bool,
    target_rtl: bool,
    mode: str,
    include_ruby: bool,
    include_tooltips: bool,
    bible: dict[str, Any] | None,
    raw_chapters_list: list[dict[str, Any]] | None,
) -> tuple[str, str, int]:
    """Render one bilingual chapter into a valid EPUB 3 XHTML document."""
    epub_mod = _get_export_epub_mod()
    sb_mod = _get_story_bible_mod()

    profile_target = _safe_profile_target_lang(target_lang)
    heading, tgt_body = epub_mod._extract_heading_and_body(
        chapter, target_lang=profile_target
    )
    body_with_refs, tl_footnotes = epub_mod._prepare_chapter_footnotes(
        tgt_body, chapter.get("tl_notes")
    )

    ch_idx = int(chapter.get("index", 1))
    src_title = strip_xml_control_chars(
        (raw_chapter or {}).get("title") or chapter.get("source_title") or ""
    ).strip()
    src_text = strip_xml_control_chars((raw_chapter or {}).get("text") or "")
    src_paras = qa_utils.split_paragraphs(src_text)
    tgt_paras = [
        blk.strip()
        for blk in re.split(r"\n\s*\n+", body_with_refs.strip())
        if blk.strip()
    ]

    tooltip_candidates: list[tuple[str, re.Pattern[str], dict[str, Any]]] = []
    if include_tooltips and bible:
        safe_payload = sb_mod.build_spoiler_safe_tooltips(
            bible, ch_idx, chapters=raw_chapters_list
        )
        tooltip_candidates = _compile_tooltip_candidates(safe_payload.get("terms") or [])

    linked_keys: set[str] = set()
    chapter_lore_notes: list[tuple[str, dict[str, Any]]] = []

    esc_src_lang = html.escape(source_lang, quote=True)
    esc_tgt_lang = html.escape(target_lang, quote=True)
    src_dir = "rtl" if source_rtl else "ltr"
    tgt_dir = "rtl" if target_rtl else "ltr"
    html_dir_attr = ' dir="rtl"' if target_rtl else ""

    pair_blocks: list[str] = []
    for src_p, tgt_p in align_paragraphs(src_paras, tgt_paras):
        src_html = ""
        if src_p:
            src_parts = [part.strip() for part in src_p.split("\n\n") if part.strip()]
            if include_ruby:
                src_html = "<br />\n        ".join(
                    annotate_ruby_html(part, source_lang=source_lang, bible=bible)
                    for part in src_parts
                )
            else:
                src_html = "<br />\n        ".join(
                    html.escape(strip_xml_control_chars(part), quote=False)
                    for part in src_parts
                )

        tgt_html = ""
        is_scene_break = False
        is_system_block = False
        if tgt_p:
            tgt_lines = [ln.strip() for ln in tgt_p.split("\n") if ln.strip()]
            if len(tgt_lines) == 1 and epub_mod.SCENE_BREAK_RE.match(tgt_lines[0]):
                is_scene_break = True
            elif tgt_lines and all(epub_mod._is_system_line(ln) for ln in tgt_lines):
                is_system_block = True
                sys_ps = []
                for ln in tgt_lines:
                    formatted = epub_mod._format_inline_markup(ln, tl_footnotes)
                    formatted = _inject_tooltip_links_in_html(
                        formatted,
                        chapter_index=ch_idx,
                        candidates=tooltip_candidates,
                        linked_keys=linked_keys,
                        chapter_lore_notes=chapter_lore_notes,
                    )
                    sys_ps.append(f"        <p>{formatted}</p>")
                tgt_html = "\n".join(sys_ps)
            else:
                formatted_lines = []
                for ln in tgt_lines:
                    formatted = epub_mod._format_inline_markup(ln, tl_footnotes)
                    formatted = _inject_tooltip_links_in_html(
                        formatted,
                        chapter_index=ch_idx,
                        candidates=tooltip_candidates,
                        linked_keys=linked_keys,
                        chapter_lore_notes=chapter_lore_notes,
                    )
                    formatted_lines.append(formatted)
                tgt_html = "<br />\n        ".join(formatted_lines)

        if is_scene_break and not src_html:
            pair_blocks.append('    <hr class="scene-break" />')
            continue

        if mode == "reveal":
            inner_parts: list[str] = []
            if is_scene_break:
                inner_parts.append('      <hr class="scene-break" />')
            elif is_system_block:
                inner_parts.append(
                    f'      <div class="system-box" lang="{esc_tgt_lang}" dir="{tgt_dir}">\n{tgt_html}\n      </div>'
                )
            elif tgt_html:
                inner_parts.append(
                    f'      <p class="bi-trans" lang="{esc_tgt_lang}" dir="{tgt_dir}">{tgt_html}</p>'
                )
            if src_html:
                inner_parts.append(
                    '      <details class="bi-orig-toggle">\n'
                    "        <summary>Original</summary>\n"
                    f'        <p class="bi-orig" lang="{esc_src_lang}" dir="{src_dir}">{src_html}</p>\n'
                    "      </details>"
                )
            if inner_parts:
                pair_blocks.append(
                    '    <div class="bi-pair bi-reveal">\n'
                    + "\n".join(inner_parts)
                    + "\n    </div>"
                )
        else:
            inner_parts = []
            if src_html:
                inner_parts.append(
                    f'      <p class="bi-orig" lang="{esc_src_lang}" dir="{src_dir}">{src_html}</p>'
                )
            if is_scene_break:
                inner_parts.append('      <hr class="scene-break" />')
            elif is_system_block:
                inner_parts.append(
                    f'      <div class="system-box" lang="{esc_tgt_lang}" dir="{tgt_dir}">\n{tgt_html}\n      </div>'
                )
            elif tgt_html:
                inner_parts.append(
                    f'      <p class="bi-trans" lang="{esc_tgt_lang}" dir="{tgt_dir}">{tgt_html}</p>'
                )
            if inner_parts:
                pair_blocks.append(
                    '    <div class="bi-pair">\n'
                    + "\n".join(inner_parts)
                    + "\n    </div>"
                )

    if not pair_blocks:
        pair_blocks.append("    <p></p>")

    src_title_block = ""
    if src_title:
        src_title_html = (
            annotate_ruby_html(src_title, source_lang=source_lang, bible=bible)
            if include_ruby
            else html.escape(src_title, quote=False)
        )
        src_title_block = (
            f'    <p class="chapter-source-title" lang="{esc_src_lang}" dir="{src_dir}">'
            f"{src_title_html}</p>\n"
        )

    tl_notes_html = epub_mod._render_footnotes_section(tl_footnotes)
    tl_notes_block = f"\n{tl_notes_html}" if tl_notes_html else ""

    lore_notes_block = ""
    if chapter_lore_notes:
        aside_lines = [
            _format_lore_aside_html(item, lore_id)
            for lore_id, item in chapter_lore_notes
        ]
        lore_notes_block = (
            '\n    <section class="lore-notes" epub:type="footnotes">\n'
            + "\n".join(aside_lines)
            + "\n    </section>"
        )

    escaped_heading = html.escape(strip_xml_control_chars(heading), quote=False)
    body_html = "\n".join(pair_blocks)

    xhtml = f"""<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="{esc_tgt_lang}" lang="{esc_tgt_lang}"{html_dir_attr}>
  <head>
    <meta charset="utf-8" />
    <title>{escaped_heading}</title>
    <link rel="stylesheet" type="text/css" href="../styles/book.css" />
  </head>
  <body{html_dir_attr}>
    <h1 class="chapter-title">{escaped_heading}</h1>
{src_title_block}{body_html}{tl_notes_block}{lore_notes_block}
  </body>
</html>
"""
    _verify_xhtml_well_formed(xhtml, label=f"bilingual chapter {ch_idx}")
    return heading, xhtml, len(chapter_lore_notes)


def export_bilingual_epub(
    work_book_dir: Path,
    out_epub: Path,
    *,
    title: str = "",
    author: str = "Unknown",
    source_lang: str = "",
    target_lang: str = "",
    mode: str = "interleaved",
    include_ruby: bool = True,
    include_tooltips: bool = True,
    cover_path: Path | None = None,
) -> dict[str, Any]:
    """Export a Bilingual EPUB 3 archive with optional Ruby/Pinyin/Furigana and spoiler-safe footnotes."""
    epub_mod = _get_export_epub_mod()

    resolved_mode = str(mode or "interleaved").strip().lower()
    if resolved_mode not in ("interleaved", "reveal"):
        raise ValueError(
            f"Unsupported bilingual mode {mode!r}; expected 'interleaved' or 'reveal'."
        )

    book_dir = Path(work_book_dir)
    translated_path = book_dir / "translated.json"
    if not translated_path.is_file():
        raise FileNotFoundError(f"Translated JSON file not found: {translated_path}")

    raw_translated = json.loads(translated_path.read_text(encoding="utf-8"))
    if isinstance(raw_translated, dict):
        translated_chapters = raw_translated.get("chapters", [])
    elif isinstance(raw_translated, list):
        translated_chapters = raw_translated
    else:
        raise ValueError(f"Unsupported translated JSON structure: {translated_path}")

    if not isinstance(translated_chapters, list) or not translated_chapters:
        raise ValueError(f"No translated chapters found in: {translated_path}")

    chapters_path = book_dir / "chapters.json"
    raw_chapters_payload = _load_json_optional(chapters_path)
    raw_by_index: dict[int, dict[str, Any]] = {}
    raw_chapters_list: list[dict[str, Any]] = []
    if isinstance(raw_chapters_payload, dict):
        raw_items = raw_chapters_payload.get("chapters", [])
    elif isinstance(raw_chapters_payload, list):
        raw_items = raw_chapters_payload
    else:
        raw_items = []
    if isinstance(raw_items, list):
        for item in raw_items:
            if isinstance(item, dict) and "index" in item:
                idx = int(item["index"])
                raw_by_index[idx] = item
                raw_chapters_list.append(item)

    bible_payload = _load_json_optional(book_dir / "story_bible.json")
    bible = bible_payload if isinstance(bible_payload, dict) else None

    sorted_chapters = sorted(
        (ch for ch in translated_chapters if isinstance(ch, dict)),
        key=lambda ch: int(ch.get("index", 0)),
    )
    if not sorted_chapters:
        raise ValueError(f"No valid chapter dicts found in: {translated_path}")

    sample_src_text = "\n".join(
        str(raw_by_index.get(int(ch.get("index", 0)), {}).get("text") or "")
        for ch in sorted_chapters[:3]
    )
    resolved_target = _resolve_target_lang_from_payload(raw_translated, target_lang)
    resolved_source = _resolve_source_lang_from_payload(
        raw_translated, raw_chapters_payload, source_lang, sample_src_text
    )
    target_rtl = _is_rtl_lang(resolved_target)
    source_rtl = _is_rtl_lang(resolved_source)

    cover_href: str | None = None
    cover_media_type: str | None = None
    cover_bytes: bytes | None = None
    if cover_path is not None and str(cover_path).strip():
        cpath = Path(cover_path)
        if not cpath.is_file():
            raise FileNotFoundError(f"Cover image file not found: {cpath}")
        ext = cpath.suffix.lower()
        if ext not in _COVER_MEDIA_TYPES:
            raise ValueError(
                f"Unsupported cover image format {ext!r}; expected .jpg, .jpeg, or .png"
            )
        cover_media_type = _COVER_MEDIA_TYPES[ext]
        cover_href = f"images/cover{ext}"
        cover_bytes = cpath.read_bytes()

    out_epub = Path(out_epub)
    resolved_title = strip_xml_control_chars(title).strip()
    if not resolved_title:
        stem = out_epub.stem.replace("_", " ").replace("-", " ").strip()
        resolved_title = stem.title() if stem else "Untitled Novel"
    resolved_author = strip_xml_control_chars(author).strip() or "Unknown"
    book_id = f"urn:uuid:{uuid.uuid5(uuid.NAMESPACE_DNS, f'{resolved_title}:{resolved_author}:bilingual:{resolved_mode}')}"
    modified_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    out_epub.parent.mkdir(parents=True, exist_ok=True)
    tmp_epub = out_epub.with_name(
        f"{out_epub.name}.tmp.{os.getpid()}.{threading.get_ident()}.{uuid.uuid4().hex[:8]}"
    )

    css_text = BILINGUAL_CSS + (BILINGUAL_RTL_CSS if (target_rtl or source_rtl) else "")
    chapter_entries: list[dict[str, str]] = []
    used_filenames: set[str] = set()
    total_tooltips = 0

    try:
        with zipfile.ZipFile(tmp_epub, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            # EPUB 3 requires `mimetype` as the first entry and uncompressed (ZIP_STORED)
            mimetype_info = zipfile.ZipInfo("mimetype")
            mimetype_info.compress_type = zipfile.ZIP_STORED
            zf.writestr(mimetype_info, b"application/epub+zip")

            zf.writestr("META-INF/container.xml", epub_mod._build_container_xml().encode("utf-8"))
            zf.writestr("OEBPS/styles/book.css", css_text.encode("utf-8"))

            if cover_href and cover_bytes is not None:
                zf.writestr(f"OEBPS/{cover_href}", cover_bytes)
                zf.writestr(
                    "OEBPS/cover.xhtml",
                    epub_mod._build_cover_xhtml(
                        resolved_title,
                        cover_href,
                        target_lang=_safe_profile_target_lang(resolved_target),
                        cover_bytes=cover_bytes,
                    ).encode("utf-8"),
                )

            for pos, chapter in enumerate(sorted_chapters, start=1):
                idx = int(chapter.get("index", pos))
                filename = f"chapter_{idx:04d}.xhtml"
                if filename in used_filenames:
                    filename = f"chapter_{idx:04d}_{pos:04d}.xhtml"
                used_filenames.add(filename)

                heading, xhtml, tooltip_count = _render_bilingual_chapter_xhtml(
                    chapter,
                    raw_by_index.get(idx),
                    source_lang=resolved_source,
                    target_lang=resolved_target,
                    source_rtl=source_rtl,
                    target_rtl=target_rtl,
                    mode=resolved_mode,
                    include_ruby=bool(include_ruby),
                    include_tooltips=bool(include_tooltips),
                    bible=bible,
                    raw_chapters_list=raw_chapters_list or None,
                )
                total_tooltips += tooltip_count
                zf.writestr(f"OEBPS/chapters/{filename}", xhtml.encode("utf-8"))
                chapter_entries.append(
                    {
                        "id": f"ch_{pos:04d}",
                        "href": f"chapters/{filename}",
                        "title": heading,
                    }
                )

            zf.writestr(
                "OEBPS/nav.xhtml",
                _build_bilingual_nav_xhtml(
                    resolved_title,
                    chapter_entries,
                    target_lang=resolved_target,
                    target_rtl=target_rtl,
                    has_cover=bool(cover_href),
                ).encode("utf-8"),
            )
            zf.writestr(
                "OEBPS/toc.ncx",
                epub_mod._build_toc_ncx(
                    book_id=book_id,
                    title=resolved_title,
                    author=resolved_author,
                    chapter_entries=chapter_entries,
                ).encode("utf-8"),
            )
            zf.writestr(
                "OEBPS/content.opf",
                _build_bilingual_content_opf(
                    book_id=book_id,
                    title=resolved_title,
                    author=resolved_author,
                    modified_iso=modified_iso,
                    chapter_entries=chapter_entries,
                    source_lang=resolved_source,
                    target_lang=resolved_target,
                    target_rtl=target_rtl,
                    cover_href=cover_href,
                    cover_media_type=cover_media_type,
                ).encode("utf-8"),
            )

        app_paths.replace_file_with_retry(tmp_epub, out_epub)
    finally:
        if tmp_epub.exists():
            try:
                tmp_epub.unlink()
            except OSError:
                pass

    return {
        "out": str(out_epub),
        "title": resolved_title,
        "author": resolved_author,
        "source_lang": resolved_source,
        "target_lang": resolved_target,
        "mode": resolved_mode,
        "include_ruby": bool(include_ruby),
        "include_tooltips": bool(include_tooltips),
        "chapter_count": len(chapter_entries),
        "tooltip_count": total_tooltips,
        "has_cover": bool(cover_href),
        "rtl": target_rtl,
    }


def _sanitize_tsv_field(value: Any) -> str:
    """Sanitize a field for Anki TSV so tabs, newlines, and XML control chars never break rows."""
    cleaned = strip_xml_control_chars(value)
    cleaned = cleaned.replace("\r\n", " ").replace("\r", " ").replace("\n", " ").replace("\t", " ")
    return re.sub(r"\s+", " ", cleaned).strip()


def _infer_pinyin_hint(term: str) -> str:
    """Compute a lightweight Pinyin reading hint from built-in dictionaries for Chinese terms."""
    cleaned = strip_xml_control_chars(term).strip()
    if not cleaned or not _HAN_RE.search(cleaned):
        return ""
    if cleaned in PINYIN_COMPOUNDS:
        return PINYIN_COMPOUNDS[cleaned]

    parts: list[str] = []
    matched_any = False
    n = len(cleaned)
    i = 0
    max_comp = max((len(k) for k in PINYIN_COMPOUNDS), default=2)
    while i < n:
        hit = False
        for length in range(min(max_comp, n - i), 1, -1):
            sub = cleaned[i : i + length]
            if sub in PINYIN_COMPOUNDS:
                parts.append(PINYIN_COMPOUNDS[sub])
                matched_any = True
                i += length
                hit = True
                break
        if not hit:
            ch = cleaned[i]
            py = PINYIN_CHARS.get(ch)
            if py:
                parts.append(py)
                matched_any = True
            elif _HAN_RE.match(ch):
                parts.append(ch)
            i += 1
    return " ".join(parts) if matched_any else ""


def _slugify_tag(raw: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", (raw or "").strip()).strip("_").lower()
    return slug or "book"


def export_anki_tsv(
    work_book_dir: Path,
    *,
    book_title: str = "",
    library_state: dict[str, Any] | None = None,
) -> str:
    """Export Story Bible glossary terms and saved reader highlights/bookmarks as an Anki-ready UTF-8 TSV."""
    book_dir = Path(work_book_dir)
    slug = _slugify_tag(book_dir.name or book_title or "book")
    clean_title = _sanitize_tsv_field(book_title)
    base_tag = f"lorelock::{slug}"

    lines: list[str] = [
        "#separator:tab",
        "#html:false",
        "#columns:Front\tBack\tReading\tContext\tTags",
        "#tags column:5",
    ]

    def _append_row(
        front: str,
        back: str,
        reading: str,
        context: str,
        tags: str,
    ) -> None:
        f = _sanitize_tsv_field(front)
        b = _sanitize_tsv_field(back)
        if not f and not b:
            return
        r = _sanitize_tsv_field(reading)
        c = _sanitize_tsv_field(context)
        t = _sanitize_tsv_field(tags)
        lines.append("\t".join((f, b, r, c, t)))

    bible_payload = _load_json_optional(book_dir / "story_bible.json")
    if isinstance(bible_payload, dict):
        # 1. Characters
        for char in bible_payload.get("characters") or []:
            if not isinstance(char, dict):
                continue
            zh = str(char.get("zh") or "").strip()
            en = str(char.get("en") or "").strip()
            if not zh and not en:
                continue
            role = str(char.get("role") or "").strip()
            gender = str(char.get("gender") or "").strip()
            addr = str(char.get("address_notes") or "").strip()
            speech = str(char.get("speech_style") or "").strip()
            aliases = [str(a).strip() for a in (char.get("aliases") or []) if str(a).strip()]
            first_ch = int(char.get("first_appearance_chapter") or 1)
            pron = str(char.get("pronunciation") or "").strip() or _infer_pinyin_hint(zh)

            back_parts = [en or zh]
            if role:
                back_parts.append(role)
            if gender and gender != "unknown":
                back_parts.append(f"({gender})")
            if addr:
                back_parts.append(addr)
            back_text = " — ".join(back_parts[:2])
            if len(back_parts) > 2:
                back_text += " | " + " | ".join(back_parts[2:])

            ctx_parts = [f"First appearance: Ch. {first_ch}"]
            if clean_title:
                ctx_parts.append(f"Book: {clean_title}")
            if speech:
                ctx_parts.append(f"Voice: {speech}")
            if aliases:
                ctx_parts.append(f"Aliases: {', '.join(aliases)}")

            _append_row(
                front=zh or en,
                back=back_text,
                reading=pron,
                context=" | ".join(ctx_parts),
                tags=f"{base_tag} character",
            )

        # 2. Lore entries
        for entry in bible_payload.get("lore_entries") or []:
            if not isinstance(entry, dict):
                continue
            zh = str(entry.get("zh") or "").strip()
            en = str(entry.get("en") or "").strip()
            if not zh and not en:
                continue
            topic = str(entry.get("topic") or "lore").strip()
            usage = str(entry.get("usage_note") or "").strip()
            first_ch = int(entry.get("first_appearance_chapter") or 1)
            pron = str(entry.get("pronunciation") or "").strip() or _infer_pinyin_hint(zh)

            back_text = f"{en or zh} — {usage}" if usage else (en or zh)
            ctx_parts = [f"First appearance: Ch. {first_ch}"]
            if topic:
                ctx_parts.append(f"Topic: {topic}")
            if clean_title:
                ctx_parts.append(f"Book: {clean_title}")

            topic_tag = _slugify_tag(topic) if topic else ""
            tags = f"{base_tag} lore" + (f" {topic_tag}" if topic_tag and topic_tag != "lore" else "")
            _append_row(
                front=zh or en,
                back=back_text,
                reading=pron,
                context=" | ".join(ctx_parts),
                tags=tags,
            )

        # 3. Hierarchy tiers
        for ladder in bible_payload.get("hierarchies") or []:
            if not isinstance(ladder, dict):
                continue
            ladder_name = str(ladder.get("name") or "").strip()
            for tier in sorted(
                (t for t in (ladder.get("tiers") or []) if isinstance(t, dict)),
                key=lambda t: int(t.get("order", 0)),
            ):
                zh = str(tier.get("zh") or "").strip()
                en = str(tier.get("en") or "").strip()
                if not zh and not en:
                    continue
                order = int(tier.get("order", 0))
                first_ch = int(tier.get("first_appearance_chapter") or 1)
                pron = str(tier.get("pronunciation") or "").strip() or _infer_pinyin_hint(zh)
                back_text = (
                    f"{en or zh} — {ladder_name} (Tier {order})"
                    if ladder_name
                    else f"{en or zh} — Tier {order}"
                )
                ctx_parts = [f"First appearance: Ch. {first_ch}"]
                if clean_title:
                    ctx_parts.append(f"Book: {clean_title}")
                _append_row(
                    front=zh or en,
                    back=back_text,
                    reading=pron,
                    context=" | ".join(ctx_parts),
                    tags=f"{base_tag} hierarchy",
                )

    # 4. Saved reader highlights & bookmarks from library_state (supports book record or full state wrapper)
    book_state: dict[str, Any] = {}
    if isinstance(library_state, dict):
        if isinstance(library_state.get("books"), dict):
            books_map = library_state["books"]
            cand = books_map.get(book_dir.name) or books_map.get(slug)
            if isinstance(cand, dict):
                book_state = cand
        else:
            book_state = library_state

    for hl in book_state.get("highlights") or []:
        if not isinstance(hl, dict):
            continue
        hl_text = str(hl.get("text") or hl.get("quote") or "").strip()
        hl_note = str(hl.get("note") or hl.get("translation") or "").strip()
        if not hl_text and not hl_note:
            continue
        ch_idx = hl.get("chapter_index", hl.get("chapter", 0))
        try:
            ch_num = int(ch_idx or 0)
        except (TypeError, ValueError):
            ch_num = 0
        reading = str(hl.get("reading") or "").strip() or _infer_pinyin_hint(hl_text)
        ctx_parts = [f"Highlight (Ch. {ch_num})" if ch_num > 0 else "Highlight"]
        if clean_title:
            ctx_parts.append(f"Book: {clean_title}")
        _append_row(
            front=hl_text or hl_note,
            back=hl_note or "Saved highlight",
            reading=reading,
            context=" | ".join(ctx_parts),
            tags=f"{base_tag} highlight",
        )

    for bm in book_state.get("bookmarks") or []:
        if not isinstance(bm, dict):
            continue
        label = str(bm.get("label") or bm.get("title") or "").strip()
        note = str(bm.get("note") or "").strip()
        ch_idx = bm.get("chapter_index", bm.get("chapter", 0))
        try:
            ch_num = int(ch_idx or 0)
        except (TypeError, ValueError):
            ch_num = 0
        if not label and not note and ch_num <= 0:
            continue
        ctx_parts = [f"Bookmark (Ch. {ch_num})" if ch_num > 0 else "Bookmark"]
        if clean_title:
            ctx_parts.append(f"Book: {clean_title}")
        _append_row(
            front=label or f"Chapter {ch_num} Bookmark",
            back=note or (f"Bookmark at Chapter {ch_num}" if ch_num > 0 else "Bookmark"),
            reading="",
            context=" | ".join(ctx_parts),
            tags=f"{base_tag} bookmark",
        )

    return "\n".join(lines) + "\n"
