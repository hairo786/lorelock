"""Curated built-in and custom translation prompt/execution profiles for LoreLock Studio."""

from __future__ import annotations

import copy
import json
import sys
import threading
from pathlib import Path
from typing import Any

_SRC_DIR = Path(__file__).resolve().parent
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

from server.store import (  # noqa: E402
    atomic_write_json,
    resolve_contained_path,
    validate_slug,
)

PROFILES_FILENAME = "_studio_profiles.json"
_PROFILES_LOCK = threading.Lock()

BUILTIN_PROFILES: list[dict[str, Any]] = [
    {
        "id": "balanced_hybrid",
        "name": "Balanced Hybrid (Default)",
        "description": "Sonnet-anchored Story Bible extraction paired with fast Haiku Pass 2 translation, paragraph surgery, and auto-cover generation.",
        "builtin": True,
        "provider": "anthropic",
        "pass1_anchor_model": "claude-sonnet-5-5",
        "pass1_worker_model": "claude-haiku-5-5",
        "pass2_model": "claude-haiku-5-5",
        "batch": False,
        "service_tier": "standard",
        "workers": 2,
        "max_retries": 3,
        "paragraph_surgery": True,
        "subtext_scout": False,
        "scout_provider": "deepseek",
        "literary_escalation": False,
        "escalation_provider": "anthropic",
        "tl_notes": False,
        "auto_cover": True,
        "style_guidance": (
            "Produce crisp, natural English web-novel prose with strict Story Bible consistency, "
            "clean dialogue attribution, and localized idioms."
        ),
    },
    {
        "id": "economy_flex",
        "name": "Economy Flex / Batch",
        "description": "Lowest-cost throughput profile using Anthropic flex service tier and batch Pass 2 execution without optional escalation passes.",
        "builtin": True,
        "provider": "anthropic",
        "pass1_anchor_model": "claude-sonnet-5-5",
        "pass1_worker_model": "claude-haiku-5-5",
        "pass2_model": "claude-haiku-5-5",
        "batch": True,
        "service_tier": "flex",
        "workers": 4,
        "max_retries": 2,
        "paragraph_surgery": False,
        "subtext_scout": False,
        "scout_provider": "deepseek",
        "literary_escalation": False,
        "escalation_provider": "anthropic",
        "tl_notes": False,
        "auto_cover": True,
        "style_guidance": (
            "Prioritize clean, accurate, readable English translation with strict glossary adherence "
            "and concise phrasing suitable for high-volume chapters."
        ),
    },
    {
        "id": "literary_deluxe",
        "name": "Literary Deluxe",
        "description": "Full Sonnet Pass 1 & Pass 2 with DeepSeek Subtext Scout, surgical literary transcreation, and pop-up translator notes.",
        "builtin": True,
        "provider": "anthropic",
        "pass1_anchor_model": "claude-sonnet-5-5",
        "pass1_worker_model": "claude-sonnet-5-5",
        "pass2_model": "claude-sonnet-5-5",
        "batch": False,
        "service_tier": "standard",
        "workers": 2,
        "max_retries": 4,
        "paragraph_surgery": True,
        "subtext_scout": True,
        "scout_provider": "deepseek",
        "literary_escalation": True,
        "escalation_provider": "anthropic",
        "tl_notes": True,
        "auto_cover": True,
        "style_guidance": (
            "Elevate prose cadence, subtext, and wordplay; transcreate couplets, poetry, and cultural "
            "allusions gracefully, and attach concise TL notes only where cultural context enriches reading."
        ),
    },
    {
        "id": "xianxia_classic",
        "name": "Xianxia & Wuxia Classic",
        "description": "Tuned for cultivation realms, Daoist terminology, martial sects, and classical Chinese poetry/couplets.",
        "builtin": True,
        "provider": "anthropic",
        "pass1_anchor_model": "claude-sonnet-5-5",
        "pass1_worker_model": "claude-haiku-5-5",
        "pass2_model": "claude-haiku-5-5",
        "batch": False,
        "service_tier": "standard",
        "workers": 2,
        "max_retries": 3,
        "paragraph_surgery": True,
        "subtext_scout": True,
        "scout_provider": "deepseek",
        "literary_escalation": True,
        "escalation_provider": "anthropic",
        "tl_notes": True,
        "auto_cover": True,
        "style_guidance": (
            "Adopt an evocative classical xianxia/wuxia register: preserve cultivation realm ladders, "
            "sect titles, technique names, and formal honorifics without stiff calques or modern slang."
        ),
    },
    {
        "id": "urban_punchy",
        "name": "Urban / System / Comedy",
        "description": "Fast contemporary pacing with Subtext Scout enabled to catch Chinese internet slang, memes, and banter.",
        "builtin": True,
        "provider": "anthropic",
        "pass1_anchor_model": "claude-sonnet-5-5",
        "pass1_worker_model": "claude-haiku-5-5",
        "pass2_model": "claude-haiku-5-5",
        "batch": False,
        "service_tier": "standard",
        "workers": 3,
        "max_retries": 3,
        "paragraph_surgery": True,
        "subtext_scout": True,
        "scout_provider": "deepseek",
        "literary_escalation": False,
        "escalation_provider": "anthropic",
        "tl_notes": False,
        "auto_cover": True,
        "style_guidance": (
            "Keep dialogue sharp, idiomatic, and snappy; adapt internet memes, gaming jargon, and comedic "
            "timing naturally while formatting [System] UI notifications cleanly."
        ),
    },
    {
        "id": "horror_atmospheric",
        "name": "Horror & Infinite Flow",
        "description": "Sonnet-driven atmosphere and Subtext Scout + literary escalation for rule-based horror, suspense, and death games.",
        "builtin": True,
        "provider": "anthropic",
        "pass1_anchor_model": "claude-sonnet-5-5",
        "pass1_worker_model": "claude-haiku-5-5",
        "pass2_model": "claude-sonnet-5-5",
        "batch": False,
        "service_tier": "standard",
        "workers": 2,
        "max_retries": 3,
        "paragraph_surgery": True,
        "subtext_scout": True,
        "scout_provider": "deepseek",
        "literary_escalation": True,
        "escalation_provider": "anthropic",
        "tl_notes": False,
        "auto_cover": True,
        "style_guidance": (
            "Maintain sustained dread, tight psychological tension, and crisp rule-text precision; avoid "
            "casual modern quips unless spoken by a character, and preserve uncanny sensory imagery."
        ),
    },
    {
        "id": "mtl_polish",
        "name": "English Polish & MTL Rescue",
        "description": "Same-language editorial rewrite profile for polishing rough English translations or MTL chapters with Story Bible consistency.",
        "builtin": True,
        "provider": "anthropic",
        "pass1_anchor_model": "claude-sonnet-5-5",
        "pass1_worker_model": "claude-haiku-5-5",
        "pass2_model": "claude-haiku-5-5",
        "batch": False,
        "service_tier": "standard",
        "workers": 3,
        "max_retries": 3,
        "paragraph_surgery": True,
        "subtext_scout": False,
        "scout_provider": "deepseek",
        "literary_escalation": False,
        "escalation_provider": "anthropic",
        "tl_notes": False,
        "auto_cover": True,
        "style_guidance": (
            "Polish rough English translations and MTL into fluid, idiomatic web-novel prose: unify "
            "drifting character names and realm terms to the Story Bible, repair pronoun swaps and stiff "
            "calques, tighten dialogue and pacing, and preserve every plot beat without omissions."
        ),
    },
]

_BUILTIN_IDS: frozenset[str] = frozenset(p["id"] for p in BUILTIN_PROFILES)
_DEFAULT_TEMPLATE: dict[str, Any] = copy.deepcopy(BUILTIN_PROFILES[0])


def _profiles_file(work_dir: Path) -> Path:
    """Return contained path to `work_dir / _studio_profiles.json`."""
    resolved_work = Path(work_dir).resolve()
    return resolve_contained_path(resolved_work, PROFILES_FILENAME)


def _normalize_profile_record(raw: dict[str, Any], *, builtin: bool) -> dict[str, Any]:
    """Validate and normalize a profile dict into the canonical profile schema."""
    profile_id = validate_slug(str(raw.get("id", "")).strip())
    base = copy.deepcopy(_DEFAULT_TEMPLATE)

    workers_raw = raw.get("workers", base["workers"])
    retries_raw = raw.get("max_retries", base["max_retries"])
    try:
        workers = max(1, int(workers_raw))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid 'workers' value: {workers_raw!r}") from exc
    try:
        max_retries = max(0, int(retries_raw))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid 'max_retries' value: {retries_raw!r}") from exc

    name = str(raw.get("name", "")).strip() or profile_id
    description = str(raw.get("description", "")).strip()
    provider = str(raw.get("provider", base["provider"])).strip() or base["provider"]
    pass1_anchor_model = (
        str(raw.get("pass1_anchor_model", base["pass1_anchor_model"])).strip()
        or base["pass1_anchor_model"]
    )
    pass1_worker_model = (
        str(raw.get("pass1_worker_model", base["pass1_worker_model"])).strip()
        or base["pass1_worker_model"]
    )
    pass2_model = str(raw.get("pass2_model", base["pass2_model"])).strip() or base["pass2_model"]
    service_tier = str(raw.get("service_tier", base["service_tier"])).strip() or base["service_tier"]
    scout_provider = (
        str(raw.get("scout_provider", base["scout_provider"])).strip() or base["scout_provider"]
    )
    escalation_provider = (
        str(raw.get("escalation_provider", base["escalation_provider"])).strip()
        or base["escalation_provider"]
    )
    style_guidance = str(raw.get("style_guidance", "")).strip()

    return {
        "id": profile_id,
        "name": name,
        "description": description,
        "builtin": bool(builtin),
        "provider": provider,
        "pass1_anchor_model": pass1_anchor_model,
        "pass1_worker_model": pass1_worker_model,
        "pass2_model": pass2_model,
        "batch": bool(raw.get("batch", base["batch"])),
        "service_tier": service_tier,
        "workers": workers,
        "max_retries": max_retries,
        "paragraph_surgery": bool(raw.get("paragraph_surgery", base["paragraph_surgery"])),
        "subtext_scout": bool(raw.get("subtext_scout", base["subtext_scout"])),
        "scout_provider": scout_provider,
        "literary_escalation": bool(raw.get("literary_escalation", base["literary_escalation"])),
        "escalation_provider": escalation_provider,
        "tl_notes": bool(raw.get("tl_notes", base["tl_notes"])),
        "auto_cover": bool(raw.get("auto_cover", base["auto_cover"])),
        "style_guidance": style_guidance,
    }


def _load_custom_profiles(work_dir: Path) -> list[dict[str, Any]]:
    """Load custom profiles from `work_dir / _studio_profiles.json` safely."""
    path = _profiles_file(work_dir)
    if not path.is_file():
        return []

    raw = json.loads(path.read_text(encoding="utf-8"))
    items = raw.get("profiles", []) if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        return []

    custom: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        raw_id = str(item.get("id", "")).strip()
        if not raw_id or raw_id in _BUILTIN_IDS or raw_id in seen_ids:
            continue
        try:
            normalized = _normalize_profile_record(item, builtin=False)
        except ValueError:
            continue
        seen_ids.add(normalized["id"])
        custom.append(normalized)
    return custom


def list_profiles(work_dir: Path) -> list[dict[str, Any]]:
    """Return built-in profiles merged with custom profiles from `work_dir / _studio_profiles.json`."""
    with _PROFILES_LOCK:
        builtins = [copy.deepcopy(p) for p in BUILTIN_PROFILES]
        custom = _load_custom_profiles(Path(work_dir))
    return builtins + custom


def get_profile(work_dir: Path, profile_id: str) -> dict[str, Any] | None:
    """Return a single built-in or custom profile by ID, or `None` if not found."""
    if not isinstance(profile_id, str) or not profile_id.strip():
        return None
    target = profile_id.strip()
    for profile in list_profiles(Path(work_dir)):
        if profile["id"] == target:
            return profile
    return None


def save_custom_profile(work_dir: Path, profile: dict[str, Any]) -> dict[str, Any]:
    """Validate and save a custom profile to `work_dir / _studio_profiles.json` atomically."""
    if not isinstance(profile, dict):
        raise ValueError("Profile payload must be a JSON object.")

    raw_id = str(profile.get("id", "")).strip()
    profile_id = validate_slug(raw_id)
    if profile_id in _BUILTIN_IDS:
        raise ValueError(f"Cannot overwrite built-in profile ID: {profile_id!r}.")

    normalized = _normalize_profile_record({**profile, "id": profile_id}, builtin=False)
    resolved_work = Path(work_dir).resolve()
    profiles_path = _profiles_file(resolved_work)

    with _PROFILES_LOCK:
        custom = _load_custom_profiles(resolved_work)
        idx = next((i for i, item in enumerate(custom) if item["id"] == profile_id), None)
        if idx is not None:
            custom[idx] = normalized
        else:
            custom.append(normalized)
        resolved_work.mkdir(parents=True, exist_ok=True)
        atomic_write_json(profiles_path, custom, backup=True)

    return copy.deepcopy(normalized)


def delete_custom_profile(work_dir: Path, profile_id: str) -> bool:
    """Delete a custom profile from `work_dir / _studio_profiles.json`; reject built-in IDs."""
    cleaned_id = validate_slug(str(profile_id).strip())
    if cleaned_id in _BUILTIN_IDS:
        raise ValueError(f"Cannot delete built-in profile ID: {cleaned_id!r}.")

    resolved_work = Path(work_dir).resolve()
    profiles_path = _profiles_file(resolved_work)

    with _PROFILES_LOCK:
        if not profiles_path.is_file():
            return False
        custom = _load_custom_profiles(resolved_work)
        remaining = [item for item in custom if item["id"] != cleaned_id]
        if len(remaining) == len(custom):
            return False
        atomic_write_json(profiles_path, remaining, backup=True)
        return True
