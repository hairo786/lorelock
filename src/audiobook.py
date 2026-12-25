"""Neural Audiobook Exporter for LoreLock Studio (MP3 ZIP & M4B with chapters and cover art)."""

from __future__ import annotations

import argparse
import asyncio
from concurrent.futures import ThreadPoolExecutor
import hashlib
import importlib.util
import inspect
import ipaddress
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import wave
import zipfile
from pathlib import Path
from typing import Any, Callable

try:
    import app_paths
except ImportError:
    from src import app_paths

try:
    import pronunciation
except ImportError:
    from src import pronunciation

try:
    import secret_store
except ImportError:
    from src import secret_store

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
VALID_FORMATS = ("m4b", "mp3_zip", "both")
LOUDNORM_FILTER = "loudnorm=I=-16:TP=-1.5:LRA=11"
_PIPER_VOICE_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_PITCH_RE = re.compile(r"^[+-]?\d+(?:\.\d+)?(?:Hz|%|st)$", re.IGNORECASE)
_SAPI_PITCH_KEYWORDS = frozenset({"x-low", "low", "medium", "high", "x-high", "default"})
_SAPI_XML_LANG_MAP: dict[str, str] = {
    "en": "en-US",
    "zh": "zh-CN",
    "ja": "ja-JP",
    "ko": "ko-KR",
    "es": "es-ES",
    "fr": "fr-FR",
    "de": "de-DE",
    "pt": "pt-BR",
    "it": "it-IT",
    "ru": "ru-RU",
    "ar": "ar-SA",
}
_KOKORO_LANG_MAP: dict[str, str] = {
    "en": "en-us",
    "zh": "cmn",
    "ja": "ja",
    "ko": "ko",
    "es": "es",
    "fr": "fr-fr",
    "de": "de",
    "pt": "pt-br",
    "it": "it",
    "ru": "ru",
    "ar": "ar",
}
_BCP47_RE = re.compile(r"^[a-z]{2,3}(?:-[a-z0-9]{2,4})*$")

_COVER_EXTENSIONS = (".png", ".jpg", ".jpeg")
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
_STANDALONE_BRACKET_RE = re.compile(r"^\s*\[([^\[\]]+)\]\s*$")
_INLINE_BRACKET_RE = re.compile(r"\[([^\[\]]+)\]")
_SENTENCE_SPLIT_RE = re.compile(
    r"(?<=[.!?…])\s+|(?<=[.!?…][\"'”’\)\]])\s+"
)
_TIMING_ABBREV_RE = re.compile(
    r"\b(?:Mr|Mrs|Ms|Dr|Prof|Sr|Jr|St|vs|No|Vol|Ch|Lv)\.$",
    re.IGNORECASE,
)
_TIMING_SENTENCE_SPLIT_RE = re.compile(
    r'(?<=[.!?…])(?:["\'”’\)\]]+)?\s+|(?<=[。！？])(?:[”’」』）\)\]]+)?\s*(?=\S)'
)
_FILENAME_UNSAFE_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')
_RATE_PCT_RE = re.compile(r"^([+-]?\d+(?:\.\d+)?)%$")

BACKEND_SPECS: dict[str, dict[str, Any]] = {
    "edge": {
        "id": "edge",
        "label": "Microsoft Edge Neural TTS",
        "free": True,
        "offline": False,
        "requires_api_key": False,
        "env_key": None,
        "requires_ffmpeg": False,
        "default_voice": "en-US-AndrewMultilingualNeural",
        "voices": [
            "en-US-AndrewMultilingualNeural",
            "en-US-AriaNeural",
            "en-US-GuyNeural",
            "en-GB-RyanNeural",
            "en-GB-SoniaNeural",
        ],
    },
    "openai": {
        "id": "openai",
        "label": "OpenAI TTS (gpt-4o-mini-tts / tts-1)",
        "free": False,
        "offline": False,
        "requires_api_key": True,
        "env_key": "OPENAI_API_KEY",
        "requires_ffmpeg": False,
        "default_model": "gpt-4o-mini-tts",
        "models": ["gpt-4o-mini-tts", "tts-1", "tts-1-hd"],
        "default_voice": "onyx",
        "voices": [
            "onyx",
            "alloy",
            "ash",
            "coral",
            "echo",
            "fable",
            "nova",
            "sage",
            "shimmer",
        ],
    },
    "gemini": {
        "id": "gemini",
        "label": "Gemini Neural TTS (google-genai)",
        "free": False,
        "offline": False,
        "requires_api_key": True,
        "env_key": "GEMINI_API_KEY",
        "requires_ffmpeg": True,
        "default_model": "gemini-2.5-flash-preview-tts",
        "models": ["gemini-2.5-flash-preview-tts", "gemini-2.5-pro-preview-tts"],
        "default_voice": "Charon",
        "voices": ["Charon", "Kore", "Puck", "Fenrir", "Aoede"],
    },
    "sapi": {
        "id": "sapi",
        "label": "Offline Windows SAPI (SpeechSynthesizer)",
        "free": True,
        "offline": True,
        "requires_api_key": False,
        "env_key": None,
        "requires_ffmpeg": True,
        "default_voice": "default",
        "voices": ["default"],
    },
    "silent": {
        "id": "silent",
        "label": "Deterministic Offline Silent Audio",
        "free": True,
        "offline": True,
        "requires_api_key": False,
        "env_key": None,
        "requires_ffmpeg": False,
        "default_voice": "silent",
        "voices": ["silent"],
    },
    "piper": {
        "id": "piper",
        "label": "Piper Local Offline Neural TTS",
        "free": True,
        "offline": True,
        "requires_api_key": False,
        "env_key": None,
        "requires_ffmpeg": True,
        "default_voice": "en_US-lessac-medium",
        "voices": [
            "en_US-lessac-medium",
            "en_US-amy-medium",
            "en_US-ryan-high",
            "en_GB-alan-medium",
            "en_GB-alba-medium",
        ],
    },
    "kokoro": {
        "id": "kokoro",
        "label": "Kokoro Local Offline Neural TTS",
        "free": True,
        "offline": True,
        "requires_api_key": False,
        "env_key": None,
        "requires_ffmpeg": True,
        "default_voice": "af_heart",
        "voices": [
            "af_heart",
            "af_bella",
            "af_sarah",
            "am_adam",
            "am_michael",
            "bf_emma",
            "bm_george",
        ],
    },
    "elevenlabs": {
        "id": "elevenlabs",
        "label": "ElevenLabs Expressive & Cloned Voices",
        "free": False,
        "offline": False,
        "requires_api_key": True,
        "env_key": "ELEVENLABS_API_KEY",
        "requires_ffmpeg": False,
        "default_model": "eleven_multilingual_v2",
        "models": ["eleven_multilingual_v2", "eleven_flash_v2_5", "eleven_turbo_v2_5"],
        "default_voice": "pNInz6obpgDQGcFmaJgB",
        "voices": [
            "pNInz6obpgDQGcFmaJgB",
            "21m00Tcm4TlvDq8ikWAM",
            "EXAVITQu4vr4xnSDxMaL",
            "TxGEqnHWrfWFTfGW9XjX",
            "VR6AewLTigWG4xSOukaG",
            "MF3mGyEYCl7XYWbV9V6O",
        ],
    },
    "openai_compat": {
        "id": "openai_compat",
        "label": "Custom / Self-Hosted Voice-Clone TTS (OpenAI-Compatible)",
        "free": True,
        "offline": False,
        "requires_api_key": False,
        "env_key": "CUSTOM_TTS_API_KEY",
        "requires_ffmpeg": False,
        "default_model": "tts-1",
        "models": ["tts-1", "kokoro", "fish-speech", "xtts-v2", "chatterbox"],
        "default_voice": "alloy",
        "voices": [
            "alloy",
            "echo",
            "fable",
            "onyx",
            "nova",
            "shimmer",
        ],
    },
    "qwen3_tts": {
        "id": "qwen3_tts",
        "label": "Qwen3-TTS Local Neural Voice Design (Apache 2.0)",
        "free": True,
        "offline": True,
        "requires_api_key": False,
        "env_key": None,
        "base_url_env": "QWEN3_TTS_BASE_URL",
        "default_base_url": "http://127.0.0.1:8890/v1",
        "requires_ffmpeg": False,
        "default_model": "Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign",
        "models": [
            "Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign",
            "Qwen/Qwen3-TTS-12Hz-0.6B-Base",
            "Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice",
        ],
        "default_voice": "warm, articulate audiobook narrator",
        "voices": [
            "warm, articulate audiobook narrator",
            "calm, resonant male narrator",
            "crisp, expressive female narrator",
            "raspy, wise elderly martial sect elder",
            "energetic young protagonist",
        ],
    },
    "chatterbox": {
        "id": "chatterbox",
        "label": "Chatterbox Local Zero-Shot Voice Cloning (MIT)",
        "free": True,
        "offline": True,
        "requires_api_key": False,
        "env_key": None,
        "base_url_env": "CHATTERBOX_BASE_URL",
        "default_base_url": "http://127.0.0.1:8004",
        "requires_ffmpeg": False,
        "default_model": "chatterbox",
        "models": ["chatterbox", "chatterbox-turbo", "chatterbox-multilingual"],
        "default_voice": "narrator",
        "voices": [
            "narrator",
            "male_lead",
            "female_lead",
            "elder",
            "system",
        ],
    },
}

SUPPORTED_BACKENDS: tuple[str, ...] = tuple(BACKEND_SPECS.keys())
DEFAULT_VOICES: dict[str, str] = {
    key: str(spec["default_voice"]) for key, spec in BACKEND_SPECS.items()
}

_FALLBACK_METADATA_HOSTS: frozenset[str] = frozenset(
    {
        "169.254.169.254",
        "169.254.170.2",
        "metadata.google.internal",
        "metadata.goog",
        "fd00:ec2::254",
    }
)


def _validate_tts_base_url(url: str) -> str:
    """Validate an outbound TTS base URL against SSRF (metadata IPs, bad schemes, credentials)."""
    validator: Callable[..., str] | None = None
    try:
        from server.security import validate_outbound_base_url as validator
    except ImportError:
        try:
            from src.server.security import validate_outbound_base_url as validator
        except ImportError:
            validator = None
    if callable(validator):
        return validator(url, allow_private=True)

    cleaned = str(url or "").strip()
    if not cleaned:
        raise ValueError("Base URL cannot be empty.")
    parsed = urllib.parse.urlsplit(cleaned)
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https"):
        raise ValueError(
            f"Unsupported URL scheme {scheme!r}; only http and https are allowed."
        )
    host = (parsed.hostname or "").strip().lower().strip("[]")
    if not host:
        raise ValueError("Base URL must include a valid hostname.")
    if parsed.username or parsed.password:
        raise ValueError("Embedded credentials in base URL are not allowed.")
    if host in _FALLBACK_METADATA_HOSTS:
        raise ValueError(f"Blocked cloud metadata host in URL: {host!r}.")
    try:
        ip_obj = ipaddress.ip_address(host)
    except ValueError:
        ip_obj = None
    if ip_obj is not None and (
        ip_obj.is_link_local or ip_obj.is_multicast or ip_obj.is_unspecified
    ):
        raise ValueError(f"Blocked restricted IP address in URL: {host!r}.")
    return cleaned


def _validate_slug(slug: str) -> str:
    """Validate and normalize a book slug."""
    cleaned = str(slug or "").strip()
    if not SLUG_RE.fullmatch(cleaned):
        raise ValueError(
            f"Invalid slug {slug!r}: must match ^[a-z0-9][a-z0-9_-]{{0,63}}$."
        )
    return cleaned


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    """Atomically write bytes to `path` using a temp file and retry-safe replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp.{os.getpid()}.{threading.get_ident()}")
    try:
        with tmp.open("wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        app_paths.replace_file_with_retry(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def _atomic_write_json(path: Path, payload: Any) -> None:
    """Atomically write pretty UTF-8 JSON to `path`."""
    serialized = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    _atomic_write_bytes(path, serialized.encode("utf-8"))


def _atomic_replace_file(src_tmp: Path, dest: Path) -> None:
    """Move `src_tmp` onto `dest` atomically, creating parent directories."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    app_paths.replace_file_with_retry(src_tmp, dest)


class _TransientTTSError(RuntimeError):
    """Transient cloud/HTTP TTS failure eligible for retry with backoff."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.retry_after = retry_after


def _parse_retry_after(headers: Any) -> float | None:
    """Extract numeric Retry-After seconds from an HTTP headers mapping if present."""
    if not headers or not hasattr(headers, "get"):
        return None
    raw = headers.get("Retry-After") or headers.get("retry-after")
    if raw is None:
        return None
    try:
        val = float(str(raw).strip())
        return val if val > 0 else None
    except ValueError:
        return None


def _is_transient_tts_error(exc: BaseException) -> bool:
    """Return True if `exc` represents a transient network/rate-limit/5xx TTS failure."""
    if isinstance(exc, _TransientTTSError):
        return True

    status_code = getattr(exc, "status_code", None)
    if status_code is None:
        resp = getattr(exc, "response", None)
        if resp is not None:
            status_code = getattr(resp, "status_code", None)
    if status_code is None:
        code_attr = getattr(exc, "code", None)
        if isinstance(code_attr, int):
            status_code = code_attr
    if isinstance(status_code, int):
        return status_code in (408, 429) or 500 <= status_code < 600

    if isinstance(exc, (TimeoutError, ConnectionError)):
        return True
    if isinstance(exc, OSError) and not isinstance(
        exc, (FileNotFoundError, IsADirectoryError, NotADirectoryError)
    ):
        return True

    try:
        import requests

        if isinstance(exc, requests.RequestException):
            return True
    except ImportError:
        pass

    cls_name = type(exc).__name__
    if cls_name in {
        "RateLimitError",
        "APITimeoutError",
        "APIConnectionError",
        "InternalServerError",
        "ServiceUnavailable",
        "TooManyRequests",
        "ClientError",
        "ServerDisconnectedError",
        "WSServerHandshakeError",
        "NoAudioReceived",
    }:
        return True

    msg = str(exc).lower()
    if any(
        token in msg
        for token in (
            "429",
            "rate limit",
            "too many requests",
            "500",
            "502",
            "503",
            "504",
            "temporarily unavailable",
            "service unavailable",
            "timed out",
            "timeout",
            "connection reset",
            "connection aborted",
        )
    ):
        return True
    return False


def _call_with_tts_retry(
    fn: Callable[[], Any],
    max_retries: int = 4,
    *,
    base_delay: float = 1.0,
    max_delay: float = 30.0,
) -> Any:
    """Execute `fn` with exponential backoff + jitter for transient cloud TTS errors."""
    total_attempts = max(0, int(max_retries)) + 1
    for attempt in range(total_attempts):
        try:
            return fn()
        except Exception as exc:
            if attempt + 1 >= total_attempts or not _is_transient_tts_error(exc):
                raise
            exp_delay = min(float(max_delay), float(base_delay) * (2 ** attempt))
            retry_after = getattr(exc, "retry_after", None)
            if isinstance(retry_after, (int, float)) and retry_after > 0:
                exp_delay = max(exp_delay, min(float(max_delay), float(retry_after)))
            jitter = random.uniform(0.0, exp_delay * 0.25)
            time.sleep(exp_delay + jitter)
    raise RuntimeError("Unreachable TTS retry exit")


def _validate_piper_voice(voice: str) -> str:
    """Validate Piper voice identifier against safe filename characters (block path traversal)."""
    cleaned = str(voice or "").strip()
    if not cleaned or not _PIPER_VOICE_RE.fullmatch(cleaned) or ".." in cleaned or cleaned == ".":
        raise ValueError(
            f"Invalid Piper voice name {voice!r}: must match ^[A-Za-z0-9._-]+$ without path traversal."
        )
    return cleaned


def _normalize_pitch(pitch: str | None) -> str:
    """Normalize and validate an optional TTS pitch offset (default '+0Hz')."""
    cleaned = str(pitch or "").strip()
    if not cleaned:
        return "+0Hz"
    if _PITCH_RE.fullmatch(cleaned) or cleaned.lower() in _SAPI_PITCH_KEYWORDS:
        return cleaned
    return "+0Hz"


def _is_default_pitch(pitch: str) -> bool:
    """Return True if `pitch` represents zero pitch shift."""
    low = (pitch or "").strip().lower()
    return low in ("", "default", "+0hz", "-0hz", "0hz", "+0%", "-0%", "0%", "+0st", "-0st", "0st")


def _resolve_sapi_xml_lang(target_lang: str | None) -> str:
    """Map target language code to a valid Windows SAPI SSML `xml:lang` locale."""
    raw = str(target_lang or "").strip().lower().replace("_", "-")
    if not raw:
        return "en-US"
    parts = [p for p in raw.split("-") if p]
    if len(parts) >= 2 and _BCP47_RE.fullmatch(raw):
        return f"{parts[0]}-{parts[1].upper()}"
    primary = parts[0] if parts else "en"
    if primary in _SAPI_XML_LANG_MAP:
        return _SAPI_XML_LANG_MAP[primary]
    return raw if _BCP47_RE.fullmatch(raw) else "en-US"


def _resolve_kokoro_lang(target_lang: str | None) -> str:
    """Map target language code to a Kokoro / espeak language identifier."""
    raw = str(target_lang or "").strip().lower().replace("_", "-")
    if not raw:
        return "en-us"
    parts = [p for p in raw.split("-") if p]
    primary = parts[0] if parts else "en"
    if primary == "zh":
        return _KOKORO_LANG_MAP["zh"]
    if len(parts) >= 2 and _BCP47_RE.fullmatch(raw):
        return raw
    if primary in _KOKORO_LANG_MAP:
        return _KOKORO_LANG_MAP[primary]
    return raw if _BCP47_RE.fullmatch(raw) else "en-us"


def _find_binary(name: str, env_override: str) -> str | None:
    """Locate an executable on PATH, env override, or common Windows install paths."""
    override = os.getenv(env_override, "").strip()
    if override and Path(override).is_file():
        return str(Path(override).resolve())

    on_path = shutil.which(name)
    if on_path:
        return str(Path(on_path).resolve())

    exe_name = f"{name}.exe" if sys.platform == "win32" else name
    repo_root = Path(__file__).resolve().parent.parent
    data_dir = app_paths.get_data_dir()
    candidates: list[Path] = [
        data_dir / "tools" / exe_name,
        data_dir / "tools" / "ffmpeg" / "bin" / exe_name,
        repo_root / "tools" / exe_name,
        repo_root / "tools" / "ffmpeg" / "bin" / exe_name,
    ]

    if sys.platform == "win32":
        local_app = os.environ.get("LOCALAPPDATA", "").strip()
        if local_app:
            winget_root = Path(local_app) / "Microsoft" / "WinGet"
            candidates.append(winget_root / "Links" / exe_name)
            pkg_dir = winget_root / "Packages"
            if pkg_dir.is_dir():
                for match in sorted(pkg_dir.glob(f"Gyan.FFmpeg*/*/bin/{exe_name}")):
                    candidates.append(match)
        for root_str in ("C:/Program Files/ffmpeg/bin", "C:/ffmpeg/bin"):
            candidates.append(Path(root_str) / exe_name)

    for cand in candidates:
        if cand.is_file():
            return str(cand.resolve())
    return None


def find_ffmpeg() -> str | None:
    """Locate the `ffmpeg` binary if installed."""
    return _find_binary("ffmpeg", "FFMPEG_PATH")


def find_ffprobe() -> str | None:
    """Locate the `ffprobe` binary if installed."""
    direct = _find_binary("ffprobe", "FFPROBE_PATH")
    if direct:
        return direct
    ffmpeg_path = find_ffmpeg()
    if ffmpeg_path:
        exe_name = "ffprobe.exe" if sys.platform == "win32" else "ffprobe"
        sibling = Path(ffmpeg_path).with_name(exe_name)
        if sibling.is_file():
            return str(sibling.resolve())
    return None


def list_sapi_voices() -> list[str]:
    """Query installed Windows SAPI voices via PowerShell, falling back safely to `['default']`."""
    if sys.platform != "win32":
        return ["default"]
    ps_script = (
        "Add-Type -AssemblyName System.Speech; "
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
        "try { $s.GetInstalledVoices() | ForEach-Object { $_.VoiceInfo.Name } } "
        "finally { $s.Dispose() }"
    )
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", ps_script],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            check=False,
            **app_paths.subprocess_no_window_kwargs(),
        )
        if proc.returncode == 0:
            voices = [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip()]
            if voices:
                return voices
    except (OSError, subprocess.TimeoutExpired):
        pass
    return ["default"]


def list_backends() -> dict[str, Any]:
    """Return FFmpeg discovery status and metadata for all TTS backends."""
    ffmpeg_path = find_ffmpeg()
    ffprobe_path = find_ffprobe()
    ffmpeg_available = bool(ffmpeg_path)
    ffprobe_available = bool(ffprobe_path)

    edge_installed = importlib.util.find_spec("edge_tts") is not None
    openai_installed = importlib.util.find_spec("openai") is not None
    gemini_installed = importlib.util.find_spec("google.genai") is not None
    requests_installed = importlib.util.find_spec("requests") is not None
    piper_installed = bool(_find_binary("piper", "PIPER_PATH")) or (
        not app_paths.is_frozen() and importlib.util.find_spec("piper") is not None
    )
    piper_model_path = os.getenv("PIPER_MODEL_PATH", "").strip()
    piper_model_exists = bool(piper_model_path) and Path(piper_model_path).exists()
    kokoro_installed = importlib.util.find_spec("kokoro_onnx") is not None
    kokoro_base_url = os.getenv("KOKORO_BASE_URL", "").strip()
    custom_tts_base_url = os.getenv("CUSTOM_TTS_BASE_URL", "").strip()
    qwen3_tts_base_url = os.getenv("QWEN3_TTS_BASE_URL", "").strip()
    chatterbox_base_url = os.getenv("CHATTERBOX_BASE_URL", "").strip()

    backends: dict[str, dict[str, Any]] = {}
    for key, spec in BACKEND_SPECS.items():
        entry = dict(spec)
        entry["voices"] = list(spec["voices"])
        if "models" in spec:
            entry["models"] = list(spec["models"])

        env_key = spec.get("env_key")
        api_key_set = True if not env_key else bool(os.getenv(env_key, "").strip())
        entry["api_key_set"] = api_key_set

        if key == "edge":
            entry["available"] = edge_installed
        elif key == "openai":
            entry["available"] = openai_installed and api_key_set
        elif key == "gemini":
            entry["available"] = gemini_installed and api_key_set and ffmpeg_available
        elif key == "sapi":
            entry["voices"] = list_sapi_voices()
            entry["available"] = (sys.platform == "win32") and ffmpeg_available
        elif key == "silent":
            entry["available"] = True
        elif key == "piper":
            entry["available"] = piper_installed and piper_model_exists and ffmpeg_available
        elif key == "kokoro":
            entry["available"] = (kokoro_installed or bool(kokoro_base_url)) and ffmpeg_available
        elif key == "elevenlabs":
            entry["available"] = requests_installed and api_key_set
        elif key == "openai_compat":
            entry["base_url_set"] = bool(custom_tts_base_url)
            entry["available"] = bool(custom_tts_base_url) and (
                requests_installed or openai_installed
            )
        elif key == "qwen3_tts":
            entry["base_url"] = qwen3_tts_base_url or str(
                spec.get("default_base_url") or "http://127.0.0.1:8890/v1"
            )
            entry["base_url_set"] = bool(qwen3_tts_base_url)
            entry["available"] = requests_installed
        elif key == "chatterbox":
            entry["base_url"] = chatterbox_base_url or str(
                spec.get("default_base_url") or "http://127.0.0.1:8004"
            )
            entry["base_url_set"] = bool(chatterbox_base_url)
            entry["available"] = requests_installed
        backends[key] = entry

    return {
        "ffmpeg_available": ffmpeg_available,
        "ffmpeg_path": ffmpeg_path,
        "ffprobe_available": ffprobe_available,
        "ffprobe_path": ffprobe_path,
        "backends": backends,
    }


def _strip_inline_markdown(text: str) -> str:
    """Remove inline markdown markers while preserving plain readable text."""
    cleaned = _INLINE_TL_RE.sub("", text)
    cleaned = _MD_LINK_RE.sub(r"\1", cleaned)
    cleaned = _BOLD_STAR_RE.sub(r"\1", cleaned)
    cleaned = _BOLD_UNDER_RE.sub(r"\1", cleaned)
    cleaned = _ITALIC_STAR_RE.sub(r"\1", cleaned)
    cleaned = _ITALIC_UNDER_RE.sub(r"\1", cleaned)
    cleaned = _CODE_SPAN_RE.sub(r"\1", cleaned)
    # Remove any stray unmatched emphasis markers.
    cleaned = cleaned.replace("**", "").replace("__", "")
    cleaned = re.sub(r"(?<!\w)\*(?!\w)|(?<=\s)\*|\*(?=\s)", "", cleaned)
    cleaned = cleaned.replace("`", "")
    return cleaned


def prepare_chapter_for_tts(
    translation_md: str,
    chapter_index: int = 1,
    title: str = "",
) -> tuple[str, str]:
    """Clean translated chapter Markdown into `(clean_chapter_title, spoken_text)`."""
    normalized = (translation_md or "").replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")

    extracted_title = ""
    body_start_idx = 0
    for idx, line in enumerate(lines):
        if not line.strip():
            continue
        heading_match = _HEADING_RE.match(line)
        if heading_match:
            extracted_title = heading_match.group(1).strip()
            body_start_idx = idx + 1
        break

    raw_title = extracted_title or (title or "").strip() or f"Chapter {chapter_index}"
    clean_title = _strip_inline_markdown(raw_title)
    clean_title = re.sub(r"\s+", " ", clean_title).strip()
    if not clean_title:
        clean_title = f"Chapter {chapter_index}"

    body_lines = lines[body_start_idx:] if extracted_title else lines
    processed_lines: list[str] = []

    for raw_line in body_lines:
        stripped = raw_line.strip()
        if not stripped:
            processed_lines.append("")
            continue
        if _SCENE_BREAK_LINE_RE.match(stripped):
            processed_lines.append("")
            continue

        # Strip inline [TL: ...] notes and markdown links before checking brackets.
        line = _INLINE_TL_RE.sub("", stripped)
        line = _MD_LINK_RE.sub(r"\1", line)
        line = re.sub(r"\s+([,.;:!?])", r"\1", line).strip()
        if not line:
            continue

        # Strip markdown subheadings inside chapter body.
        sub_heading = _HEADING_RE.match(line)
        if sub_heading:
            line = sub_heading.group(1).strip()

        # Strip blockquote prefixes.
        line = re.sub(r"^>\s*", "", line).strip()
        if not line:
            continue

        # Convert standalone [System ...] bracket boxes into paused spoken sentences.
        standalone = _STANDALONE_BRACKET_RE.match(line)
        if standalone:
            inner = _strip_inline_markdown(standalone.group(1)).strip()
            inner = re.sub(r"\s+", " ", inner)
            if inner:
                if inner[-1] not in ".!?…":
                    inner += "."
                processed_lines.append("")
                processed_lines.append(inner)
                processed_lines.append("")
            continue

        # Convert inline [System] / bracketed tags cleanly for TTS.
        def _replace_inline_bracket(match: re.Match[str]) -> str:
            inner = match.group(1).strip()
            if not inner:
                return ""
            if inner[-1] not in ".!?…,;:":
                return f"{inner}."
            return inner

        line = _INLINE_BRACKET_RE.sub(_replace_inline_bracket, line)
        line = _strip_inline_markdown(line)
        line = re.sub(r"[ \t]+", " ", line)
        line = re.sub(r"\s+([,.;:!?])", r"\1", line).strip()
        if line:
            processed_lines.append(line)

    body_text = "\n".join(processed_lines)
    body_text = re.sub(r"\n{2,}", "\n\n", body_text).strip()

    title_lead = clean_title if clean_title[-1] in ".!?…" else f"{clean_title}."
    spoken_text = f"{title_lead}\n\n{body_text}" if body_text else title_lead
    return clean_title, spoken_text


def _split_long_sentence(sentence: str, max_chars: int) -> list[str]:
    """Split an oversized sentence along word boundaries (or hard slice if one token > max_chars)."""
    words = sentence.split()
    if not words:
        return []
    chunks: list[str] = []
    current = ""
    for word in words:
        if len(word) > max_chars:
            if current:
                chunks.append(current)
                current = ""
            for start in range(0, len(word), max_chars):
                chunks.append(word[start : start + max_chars])
            continue
        candidate = word if not current else f"{current} {word}"
        if len(candidate) <= max_chars:
            current = candidate
        else:
            if current:
                chunks.append(current)
            current = word
    if current:
        chunks.append(current)
    return chunks


def chunk_text(text: str, max_chars: int = 3000) -> list[str]:
    """Split text cleanly on paragraph, sentence, and word boundaries up to `max_chars`."""
    if max_chars < 1:
        raise ValueError("max_chars must be >= 1.")
    cleaned = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not cleaned:
        return []

    paragraphs = [p.strip() for p in re.split(r"\n\s*\n+", cleaned) if p.strip()]
    chunks: list[str] = []
    current = ""

    def _flush() -> None:
        nonlocal current
        if current:
            chunks.append(current)
            current = ""

    for para in paragraphs:
        if len(para) <= max_chars:
            candidate = para if not current else f"{current}\n\n{para}"
            if len(candidate) <= max_chars:
                current = candidate
            else:
                _flush()
                current = para
            continue

        _flush()
        sentences = [s.strip() for s in _SENTENCE_SPLIT_RE.split(para) if s.strip()]
        if not sentences:
            sentences = [para]

        sent_buf = ""
        for sent in sentences:
            if len(sent) > max_chars:
                if sent_buf:
                    chunks.append(sent_buf)
                    sent_buf = ""
                chunks.extend(_split_long_sentence(sent, max_chars))
                continue
            candidate = sent if not sent_buf else f"{sent_buf} {sent}"
            if len(candidate) <= max_chars:
                sent_buf = candidate
            else:
                if sent_buf:
                    chunks.append(sent_buf)
                sent_buf = sent
        if sent_buf:
            chunks.append(sent_buf)

    _flush()
    return chunks


def _run_coro(coro: Any) -> Any:
    """Run an async coroutine safely whether or not an event loop is already running."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


def _parse_rate_multiplier(rate: str) -> float:
    """Convert a percentage rate string like '+20%' or '-10%' into a float multiplier."""
    m = _RATE_PCT_RE.match((rate or "+0%").strip())
    if not m:
        return 1.0
    pct = float(m.group(1))
    return max(0.25, min(4.0, 1.0 + pct / 100.0))


def _rate_to_sapi_int(rate: str) -> int:
    """Convert '+20%' style rate string into Windows SAPI integer range [-10, 10]."""
    m = _RATE_PCT_RE.match((rate or "+0%").strip())
    if not m:
        return 0
    pct = float(m.group(1))
    return max(-10, min(10, int(round(pct / 10.0))))


def _write_silence_wav(wav_path: Path, duration_sec: float = 0.3, sample_rate: int = 22050) -> None:
    """Write a deterministic silent mono 16-bit PCM WAV file using stdlib `wave`."""
    frame_count = max(1, int(round(duration_sec * sample_rate)))
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b"\x00\x00" * frame_count)


def _wrap_pcm_as_wav(pcm_bytes: bytes, wav_path: Path, sample_rate: int = 24000) -> None:
    """Wrap raw 16-bit mono PCM bytes in a WAV container."""
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_bytes)


def _run_ffmpeg(
    args: list[str],
    *,
    error_context: str,
    timeout: int | float = 300,
) -> None:
    """Execute ffmpeg with captured output and timeout, raising RuntimeError on failure."""
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise RuntimeError(f"ffmpeg is required for {error_context}, but was not found on PATH.")
    try:
        proc = subprocess.run(
            [ffmpeg, "-y", *args],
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
            f"ffmpeg timed out after {timeout}s during {error_context}."
        ) from exc
    if proc.returncode != 0:
        stderr_tail = (proc.stderr or proc.stdout or "").strip()[-800:]
        raise RuntimeError(f"ffmpeg failed during {error_context} (exit {proc.returncode}): {stderr_tail}")


def _is_loudnorm_lame_silence_crash(exc: Exception) -> bool:
    """Return True when FFmpeg's loudnorm+libmp3lame aborts on pure digital silence."""
    msg = str(exc).lower()
    return any(
        marker in msg
        for marker in (
            "psymodel",
            "assertion failed",
            "3221226505",
            "exit -6",
            "exit 134",
            "loudnorm",
        )
    )


def _transcode_to_mp3(
    input_audio: Path,
    out_mp3: Path,
    *,
    bitrate: str = "128k",
    loudnorm: bool = False,
) -> None:
    """Transcode any audio input (e.g. WAV) to MP3 via ffmpeg, optionally applying loudnorm."""
    def _build_args(use_loudnorm: bool) -> list[str]:
        args: list[str] = ["-i", str(input_audio), "-vn"]
        if use_loudnorm:
            args.extend(["-af", LOUDNORM_FILTER, "-ar", "44100", "-ac", "2"])
        elif loudnorm:
            args.extend(["-ar", "44100", "-ac", "2"])
        args.extend(
            [
                "-c:a",
                "libmp3lame",
                "-b:a",
                bitrate,
                "-f",
                "mp3",
                str(out_mp3),
            ]
        )
        return args

    try:
        _run_ffmpeg(_build_args(loudnorm), error_context=f"MP3 transcode ({input_audio.name})")
    except RuntimeError as exc:
        if loudnorm and _is_loudnorm_lame_silence_crash(exc):
            _run_ffmpeg(_build_args(False), error_context=f"MP3 transcode ({input_audio.name})")
            return
        raise


def _escape_concat_path(path: Path) -> str:
    """Format a path safely for FFmpeg's concat demuxer file list (rejecting newlines)."""
    raw = str(path)
    if "\r" in raw or "\n" in raw:
        raise ValueError(f"Unsafe newline character in FFmpeg concat path: {raw!r}")
    posix = path.resolve().as_posix()
    if "\r" in posix or "\n" in posix:
        raise ValueError(f"Unsafe newline character in FFmpeg concat path: {posix!r}")
    return posix.replace("'", r"'\''")


def _concat_mp3_chunks(
    chunk_files: list[Path],
    tmp_out: Path,
    *,
    loudnorm: bool = False,
    reencode: bool = False,
    bitrate: str = "128k",
) -> None:
    """Concatenate one or more audio chunk files into `tmp_out` (with optional loudnorm/re-encode)."""
    if not chunk_files:
        raise ValueError("No audio chunks to concatenate.")

    ffmpeg = find_ffmpeg()
    if len(chunk_files) == 1:
        if ffmpeg and (loudnorm or reencode):
            def _single_args(use_loudnorm: bool) -> list[str]:
                args: list[str] = ["-i", str(chunk_files[0]), "-vn"]
                if use_loudnorm:
                    args.extend(["-af", LOUDNORM_FILTER])
                args.extend(
                    [
                        "-ar",
                        "44100",
                        "-ac",
                        "2",
                        "-c:a",
                        "libmp3lame",
                        "-b:a",
                        bitrate,
                        "-f",
                        "mp3",
                        str(tmp_out),
                    ]
                )
                return args

            try:
                _run_ffmpeg(_single_args(loudnorm), error_context="MP3 audio mastering")
            except RuntimeError as exc:
                if loudnorm and _is_loudnorm_lame_silence_crash(exc):
                    _run_ffmpeg(_single_args(False), error_context="MP3 audio mastering")
                    return
                raise
            return
        shutil.copy2(chunk_files[0], tmp_out)
        return

    if ffmpeg:
        concat_list = tmp_out.with_suffix(".concat.txt")
        lines = [f"file '{_escape_concat_path(p)}'" for p in chunk_files]
        concat_list.write_text("\n".join(lines) + "\n", encoding="utf-8")
        try:
            def _concat_args(use_loudnorm: bool) -> list[str]:
                if use_loudnorm or reencode:
                    cmd: list[str] = [
                        "-f",
                        "concat",
                        "-safe",
                        "0",
                        "-i",
                        str(concat_list),
                    ]
                    if use_loudnorm:
                        cmd.extend(["-af", LOUDNORM_FILTER])
                    cmd.extend(
                        [
                            "-ar",
                            "44100",
                            "-ac",
                            "2",
                            "-c:a",
                            "libmp3lame",
                            "-b:a",
                            bitrate,
                            "-f",
                            "mp3",
                            str(tmp_out),
                        ]
                    )
                    return cmd
                return [
                    "-f",
                    "concat",
                    "-safe",
                    "0",
                    "-i",
                    str(concat_list),
                    "-c",
                    "copy",
                    "-f",
                    "mp3",
                    str(tmp_out),
                ]

            try:
                _run_ffmpeg(_concat_args(loudnorm), error_context="MP3 chunk concatenation")
            except RuntimeError as exc:
                if loudnorm and _is_loudnorm_lame_silence_crash(exc):
                    _run_ffmpeg(_concat_args(False), error_context="MP3 chunk concatenation")
                    return
                raise
            return
        finally:
            if concat_list.exists():
                concat_list.unlink()

    with tmp_out.open("wb") as out_fh:
        for chunk in chunk_files:
            out_fh.write(chunk.read_bytes())


def _concat_wav_files(wav_files: list[Path], out_wav: Path) -> None:
    """Concatenate PCM WAV files cleanly in pure Python using stdlib `wave`."""
    if not wav_files:
        raise ValueError("No WAV segments to concatenate.")
    if len(wav_files) == 1:
        shutil.copy2(wav_files[0], out_wav)
        return

    with wave.open(str(wav_files[0]), "rb") as first:
        params = first.getparams()
        frames_list = [first.readframes(first.getnframes())]

    for path in wav_files[1:]:
        with wave.open(str(path), "rb") as wf:
            if (
                wf.getnchannels() != params.nchannels
                or wf.getsampwidth() != params.sampwidth
                or wf.getframerate() != params.framerate
            ):
                # Fallback to ffmpeg if sample parameters differ across speakers.
                if find_ffmpeg():
                    concat_list = out_wav.with_suffix(".wav.concat.txt")
                    lines = [f"file '{_escape_concat_path(p)}'" for p in wav_files]
                    concat_list.write_text("\n".join(lines) + "\n", encoding="utf-8")
                    try:
                        _run_ffmpeg(
                            [
                                "-f",
                                "concat",
                                "-safe",
                                "0",
                                "-i",
                                str(concat_list),
                                "-c:a",
                                "pcm_s16le",
                                "-f",
                                "wav",
                                str(out_wav),
                            ],
                            error_context="WAV segment concatenation",
                        )
                        return
                    finally:
                        if concat_list.exists():
                            concat_list.unlink()
                raise RuntimeError("Incompatible WAV parameters across segments without ffmpeg.")
            frames_list.append(wf.readframes(wf.getnframes()))

    with wave.open(str(out_wav), "wb") as out_wf:
        out_wf.setnchannels(params.nchannels)
        out_wf.setsampwidth(params.sampwidth)
        out_wf.setframerate(params.framerate)
        for chunk in frames_list:
            out_wf.writeframes(chunk)


def _concat_audio_segments(
    segment_files: list[Path],
    out_path: Path,
    *,
    loudnorm: bool = True,
    bitrate: str = "128k",
) -> None:
    """Concatenate multi-voice chapter segments cleanly with uniform mastering or WAV fallback."""
    if not segment_files:
        raise ValueError("No audio segments to concatenate.")
    if find_ffmpeg():
        _concat_mp3_chunks(
            segment_files,
            out_path,
            loudnorm=loudnorm,
            reencode=True,
            bitrate=bitrate,
        )
        return
    if len(segment_files) == 1:
        shutil.copy2(segment_files[0], out_path)
        return
    all_wav = all(p.read_bytes()[:4] == b"RIFF" for p in segment_files)
    if all_wav:
        _concat_wav_files(segment_files, out_path)
        return
    _concat_mp3_chunks(segment_files, out_path, loudnorm=False, reencode=False, bitrate=bitrate)


def _resolve_backend_voice(backend: str, voice: str | None) -> str:
    """Validate backend name and resolve default voice if omitted."""
    if backend not in BACKEND_SPECS:
        supported = ", ".join(sorted(BACKEND_SPECS))
        raise ValueError(f"Unknown TTS backend {backend!r}. Supported: {supported}")
    cleaned = (voice or "").strip()
    resolved = cleaned or str(BACKEND_SPECS[backend]["default_voice"])
    if backend == "piper":
        return _validate_piper_voice(resolved)
    return resolved


def _build_qwen3_voice_instructions(
    voice: str,
    *,
    instructions: str | None = None,
    speech_style: str | None = None,
    character: dict[str, Any] | None = None,
) -> str:
    """Resolve natural-language Voice Design instructions for Qwen3-TTS."""
    explicit = (instructions or "").strip()
    if explicit:
        return explicit

    style = (speech_style or "").strip()
    if isinstance(character, dict):
        parts: list[str] = []
        c_style = style or str(character.get("speech_style") or "").strip()
        c_gender = str(character.get("gender") or "").strip().lower()
        c_role = str(character.get("role") or "").strip()
        if c_style:
            parts.append(c_style)
        if c_gender in ("male", "female"):
            parts.append(f"{c_gender} voice")
        if c_role:
            parts.append(c_role)
        if parts:
            return ", ".join(parts)

    if style:
        return style
    return (voice or "").strip() or str(BACKEND_SPECS["qwen3_tts"]["default_voice"])


def _build_qwen3_voice_cast(
    story_bible: dict[str, Any] | None,
    *,
    narrator_voice: str | None = None,
) -> dict[str, Any]:
    """Build a natural-language Qwen3-TTS Voice Design cast map from Story Bible profiles."""
    resolved_narrator = (narrator_voice or "").strip() or str(
        BACKEND_SPECS["qwen3_tts"]["default_voice"]
    )
    system_voice = "crisp, neutral synthetic system announcement voice"
    male_presets = [
        "calm, resonant male narrator",
        "energetic young protagonist",
        "raspy, wise elderly martial sect elder",
    ]
    female_presets = [
        "crisp, expressive female narrator",
        "warm, poised young woman voice",
        "cool, authoritative noblewoman voice",
    ]
    neutral_presets = [
        "warm, articulate audiobook narrator",
        "clear, calm storyteller voice",
    ]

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
                choices = female_presets
            elif raw_gender == "male":
                bucket = "male"
                choices = male_presets
            else:
                bucket = "neutral"
                choices = neutral_presets
                raw_gender = "unknown" if raw_gender not in ("neutral", "unknown") else raw_gender

            fallback_preset = choices[counters[bucket] % len(choices)]
            counters[bucket] += 1
            speech_style = str(entry.get("speech_style") or "").strip()
            if speech_style:
                voice_desc = _build_qwen3_voice_instructions(
                    fallback_preset,
                    speech_style=speech_style,
                    character=entry,
                )
            else:
                voice_desc = fallback_preset

            cast_characters[name] = {
                "voice": voice_desc,
                "instructions": voice_desc,
                "speech_style": speech_style,
                "gender": raw_gender,
                "rate": "+0%",
                "pitch": "+0Hz",
            }

    return {
        "backend": "qwen3_tts",
        "target_lang": "en",
        "narrator": {
            "voice": resolved_narrator,
            "instructions": resolved_narrator,
            "rate": "+0%",
            "pitch": "+0Hz",
        },
        "system": {
            "voice": system_voice,
            "instructions": system_voice,
            "rate": "+5%",
            "pitch": "-2Hz",
        },
        "characters": cast_characters,
    }


def _synthesize_qwen3_tts_mp3(
    chunks: list[str],
    tmp_dir: Path,
    tmp_final: Path,
    *,
    voice: str,
    model: str | None = None,
    rate: str = "+0%",
    bitrate: str = "128k",
    loudnorm: bool = False,
    instructions: str | None = None,
    speech_style: str | None = None,
    base_url: str | None = None,
) -> Path:
    """Synthesize chunks via local Qwen3-TTS OpenAI-compatible `/audio/speech` endpoint."""
    import requests

    spec = BACKEND_SPECS["qwen3_tts"]
    raw_base = (
        (base_url or "").strip()
        or os.getenv(str(spec.get("base_url_env") or "QWEN3_TTS_BASE_URL"), "").strip()
        or str(spec.get("default_base_url") or "http://127.0.0.1:8890/v1")
    )
    base = _validate_tts_base_url(raw_base).rstrip("/")
    endpoint = (
        base
        if base.endswith("/audio/speech")
        else (f"{base}/audio/speech" if base.endswith("/v1") else f"{base}/v1/audio/speech")
    )

    api_key = os.getenv("QWEN3_TTS_API_KEY", "").strip()
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    resolved_model = (model or "").strip() or str(spec["default_model"])
    resolved_voice = (voice or "").strip() or str(spec["default_voice"])
    resolved_instructions = _build_qwen3_voice_instructions(
        resolved_voice,
        instructions=instructions,
        speech_style=speech_style,
    )
    speed = _parse_rate_multiplier(rate)

    chunk_files: list[Path] = []
    for idx, chunk in enumerate(chunks):
        part_mp3 = tmp_dir / f"chunk_{idx:04d}.mp3"

        def _do_qwen3_chunk(c: str = chunk) -> bytes:
            resp = requests.post(
                endpoint,
                headers=headers,
                json={
                    "model": resolved_model,
                    "voice": resolved_voice,
                    "input": c,
                    "instructions": resolved_instructions,
                    "speed": speed,
                    "response_format": "mp3",
                },
                timeout=180,
            )
            if resp.status_code == 429 or 500 <= resp.status_code < 600:
                raise _TransientTTSError(
                    f"Qwen3-TTS transient error {resp.status_code}: {resp.text[:300]}",
                    status_code=resp.status_code,
                    retry_after=_parse_retry_after(getattr(resp, "headers", None)),
                )
            if resp.status_code >= 400:
                raise RuntimeError(
                    f"Qwen3-TTS endpoint error {resp.status_code}: {resp.text[:300]}"
                )
            return bytes(resp.content)

        part_mp3.write_bytes(_call_with_tts_retry(_do_qwen3_chunk))
        chunk_files.append(part_mp3)

    _concat_mp3_chunks(chunk_files, tmp_final, loudnorm=loudnorm, bitrate=bitrate)
    return tmp_final


def _parse_float_env(name: str, default: float, *, low: float = 0.0, high: float = 2.0) -> float:
    """Parse a bounded float environment variable with safe default fallback."""
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        val = float(raw)
    except ValueError:
        return default
    return max(low, min(high, val))


def _synthesize_chatterbox_mp3(
    chunks: list[str],
    tmp_dir: Path,
    tmp_final: Path,
    *,
    voice: str,
    model: str | None = None,
    rate: str = "+0%",
    bitrate: str = "128k",
    loudnorm: bool = False,
    base_url: str | None = None,
    exaggeration: float | None = None,
    cfg_weight: float | None = None,
) -> Path:
    """Synthesize chunks via local Chatterbox TTS server (`/v1/audio/speech` with `/tts` fallback)."""
    import requests

    spec = BACKEND_SPECS["chatterbox"]
    raw_base = (
        (base_url or "").strip()
        or os.getenv(str(spec.get("base_url_env") or "CHATTERBOX_BASE_URL"), "").strip()
        or str(spec.get("default_base_url") or "http://127.0.0.1:8004")
    )
    validated_base = _validate_tts_base_url(raw_base).rstrip("/")

    if validated_base.endswith("/v1/audio/speech"):
        openai_endpoint = validated_base
        tts_endpoint: str | None = f"{validated_base[:-len('/v1/audio/speech')]}/tts"
    elif validated_base.endswith("/audio/speech"):
        openai_endpoint = validated_base
        tts_endpoint = f"{validated_base[:-len('/audio/speech')]}/tts"
    elif validated_base.endswith("/tts"):
        openai_endpoint = validated_base
        tts_endpoint = None
    elif validated_base.endswith("/v1"):
        openai_endpoint = f"{validated_base}/audio/speech"
        tts_endpoint = f"{validated_base[:-3]}/tts"
    else:
        openai_endpoint = f"{validated_base}/v1/audio/speech"
        tts_endpoint = f"{validated_base}/tts"

    api_key = os.getenv("CHATTERBOX_API_KEY", "").strip()
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    resolved_model = (model or "").strip() or str(spec["default_model"])
    resolved_voice = (voice or "").strip() or str(spec["default_voice"])
    speed = _parse_rate_multiplier(rate)
    resolved_exag = (
        max(0.0, min(2.0, float(exaggeration)))
        if exaggeration is not None
        else _parse_float_env("CHATTERBOX_EXAGGERATION", 0.5, low=0.0, high=2.0)
    )
    resolved_cfg = (
        max(0.0, min(2.0, float(cfg_weight)))
        if cfg_weight is not None
        else _parse_float_env("CHATTERBOX_CFG_WEIGHT", 0.5, low=0.0, high=2.0)
    )

    use_tts_fallback = tts_endpoint is None and openai_endpoint.endswith("/tts")
    chunk_files: list[Path] = []

    for idx, chunk in enumerate(chunks):
        part_mp3 = tmp_dir / f"chunk_{idx:04d}.mp3"

        def _do_chatterbox_chunk(c: str = chunk) -> bytes:
            nonlocal use_tts_fallback
            is_clone_file = resolved_voice.lower().endswith((".wav", ".mp3", ".flac", ".ogg"))
            tts_payload = {
                "text": c,
                "voice": resolved_voice,
                "voice_mode": "clone" if is_clone_file else "predefined",
                "predefined_voice_id": resolved_voice,
                "reference_audio_filename": resolved_voice,
                "exaggeration": resolved_exag,
                "cfg_weight": resolved_cfg,
                "speed_factor": speed,
                "output_format": "mp3",
            }
            if use_tts_fallback:
                target_url = tts_endpoint or openai_endpoint
                resp = requests.post(
                    target_url,
                    headers=headers,
                    json=tts_payload,
                    timeout=180,
                )
            else:
                openai_payload = {
                    "model": resolved_model,
                    "voice": resolved_voice,
                    "input": c,
                    "response_format": "mp3",
                    "speed": speed,
                    "exaggeration": resolved_exag,
                    "cfg_weight": resolved_cfg,
                }
                resp = requests.post(
                    openai_endpoint,
                    headers=headers,
                    json=openai_payload,
                    timeout=180,
                )
                if resp.status_code in (404, 405) and tts_endpoint:
                    use_tts_fallback = True
                    resp = requests.post(
                        tts_endpoint,
                        headers=headers,
                        json=tts_payload,
                        timeout=180,
                    )

            if resp.status_code == 429 or 500 <= resp.status_code < 600:
                raise _TransientTTSError(
                    f"Chatterbox TTS transient error {resp.status_code}: {resp.text[:300]}",
                    status_code=resp.status_code,
                    retry_after=_parse_retry_after(getattr(resp, "headers", None)),
                )
            if resp.status_code >= 400:
                raise RuntimeError(
                    f"Chatterbox TTS endpoint error {resp.status_code}: {resp.text[:300]}"
                )
            return bytes(resp.content)

        audio_bytes = _call_with_tts_retry(_do_chatterbox_chunk)
        if audio_bytes[:4] == b"RIFF" and find_ffmpeg():
            part_wav = tmp_dir / f"chunk_{idx:04d}.wav"
            part_wav.write_bytes(audio_bytes)
            _transcode_to_mp3(part_wav, part_mp3, bitrate=bitrate)
        else:
            part_mp3.write_bytes(audio_bytes)
        chunk_files.append(part_mp3)

    _concat_mp3_chunks(chunk_files, tmp_final, loudnorm=loudnorm, bitrate=bitrate)
    return tmp_final


def synthesize_chapter_mp3(
    text: str,
    out_mp3: Path,
    *,
    backend: str = "edge",
    voice: str | None = None,
    model: str | None = None,
    rate: str = "+0%",
    pitch: str = "+0Hz",
    bitrate: str = "128k",
    loudnorm: bool = False,
    instructions: str | None = None,
    speech_style: str | None = None,
    pronunciation_entries: list[dict[str, Any]] | None = None,
    book_dir: Path | None = None,
    use_ssml: bool = False,
    target_lang: str | None = None,
    exaggeration: float | None = None,
    cfg_weight: float | None = None,
) -> Path:
    """Synthesize spoken `text` into an MP3 file at `out_mp3` using the chosen backend."""
    resolved_voice = _resolve_backend_voice(backend, voice)
    resolved_pitch = _normalize_pitch(pitch)

    active_pron = pronunciation_entries
    if active_pron is None and book_dir is not None:
        book_path = Path(book_dir)
        if (book_path / pronunciation.PRONUNCIATION_FILENAME).is_file():
            active_pron = pronunciation.load_pronunciation_lexicon(book_path).get("entries", [])
    if active_pron:
        text = pronunciation.apply_pronunciation_lexicon(
            text, active_pron, use_ssml=use_ssml
        )

    chunks = chunk_text(text, max_chars=3000)
    if not chunks:
        raise ValueError("Cannot synthesize empty chapter text.")

    out_mp3 = Path(out_mp3)
    out_mp3.parent.mkdir(parents=True, exist_ok=True)
    tmp_final = out_mp3.with_name(f"{out_mp3.name}.tmp.{os.getpid()}.{threading.get_ident()}")

    try:
        with tempfile.TemporaryDirectory(prefix="lorelock_tts_") as tmp_dir_str:
            tmp_dir = Path(tmp_dir_str)

            if backend == "silent":
                wav_path = tmp_dir / "silent.wav"
                _write_silence_wav(wav_path, duration_sec=0.3, sample_rate=22050)
                if find_ffmpeg():
                    _transcode_to_mp3(wav_path, tmp_final, bitrate="64k", loudnorm=loudnorm)
                else:
                    shutil.copy2(wav_path, tmp_final)

            elif backend == "edge":
                import edge_tts

                chunk_files: list[Path] = []
                for idx, chunk in enumerate(chunks):
                    part_path = tmp_dir / f"chunk_{idx:04d}.mp3"

                    def _do_edge_chunk(c: str = chunk, p: Path = part_path) -> Path:
                        async def _run_edge() -> None:
                            comm = edge_tts.Communicate(
                                c,
                                voice=resolved_voice,
                                rate=rate,
                                pitch=resolved_pitch,
                            )
                            await comm.save(str(p))

                        _run_coro(_run_edge())
                        return p

                    _call_with_tts_retry(_do_edge_chunk)
                    chunk_files.append(part_path)
                _concat_mp3_chunks(chunk_files, tmp_final, loudnorm=loudnorm, bitrate=bitrate)

            elif backend == "openai":
                from openai import OpenAI

                api_key = os.getenv("OPENAI_API_KEY", "").strip()
                if not api_key:
                    raise RuntimeError("OPENAI_API_KEY is required for the 'openai' TTS backend.")
                client = OpenAI(api_key=api_key)
                resolved_model = (model or "").strip() or str(
                    BACKEND_SPECS["openai"]["default_model"]
                )
                speed = _parse_rate_multiplier(rate)
                chunk_files = []
                for idx, chunk in enumerate(chunks):
                    part_path = tmp_dir / f"chunk_{idx:04d}.mp3"

                    def _do_openai_chunk(c: str = chunk) -> Any:
                        return client.audio.speech.create(
                            model=resolved_model,
                            voice=resolved_voice,
                            input=c,
                            response_format="mp3",
                            speed=speed,
                        )

                    resp = _call_with_tts_retry(_do_openai_chunk)
                    if hasattr(resp, "content") and isinstance(resp.content, (bytes, bytearray)):
                        part_path.write_bytes(bytes(resp.content))
                    elif hasattr(resp, "read"):
                        part_path.write_bytes(resp.read())
                    elif hasattr(resp, "write_to_file"):
                        resp.write_to_file(str(part_path))
                    else:
                        raise RuntimeError("Unexpected OpenAI speech response format.")
                    chunk_files.append(part_path)
                _concat_mp3_chunks(chunk_files, tmp_final, loudnorm=loudnorm, bitrate=bitrate)

            elif backend == "gemini":
                if not find_ffmpeg():
                    raise RuntimeError("ffmpeg is required for the 'gemini' TTS backend.")
                from google import genai
                from google.genai import types

                api_key = os.getenv("GEMINI_API_KEY", "").strip()
                if not api_key:
                    raise RuntimeError("GEMINI_API_KEY is required for the 'gemini' TTS backend.")
                client = genai.Client(api_key=api_key)
                resolved_model = (model or "").strip() or str(
                    BACKEND_SPECS["gemini"]["default_model"]
                )
                chunk_files = []
                for idx, chunk in enumerate(chunks):
                    def _do_gemini_chunk(c: str = chunk) -> Any:
                        return client.models.generate_content(
                            model=resolved_model,
                            contents=c,
                            config=types.GenerateContentConfig(
                                response_modalities=["AUDIO"],
                                speech_config=types.SpeechConfig(
                                    voice_config=types.VoiceConfig(
                                        prebuilt_voice_config=types.PrebuiltVoiceConfig(
                                            voice_name=resolved_voice
                                        )
                                    )
                                ),
                            ),
                        )

                    resp = _call_with_tts_retry(_do_gemini_chunk)
                    audio_bytes = b""
                    mime_type = ""
                    candidates = getattr(resp, "candidates", None) or []
                    for cand in candidates:
                        content = getattr(cand, "content", None)
                        for part in getattr(content, "parts", None) or []:
                            inline = getattr(part, "inline_data", None)
                            if inline and getattr(inline, "data", None):
                                audio_bytes = bytes(inline.data)
                                mime_type = str(getattr(inline, "mime_type", "") or "")
                                break
                        if audio_bytes:
                            break
                    if not audio_bytes:
                        raise RuntimeError("Gemini TTS response did not contain audio data.")

                    part_mp3 = tmp_dir / f"chunk_{idx:04d}.mp3"
                    if "mp3" in mime_type.lower() or "mpeg" in mime_type.lower():
                        part_mp3.write_bytes(audio_bytes)
                    else:
                        part_wav = tmp_dir / f"chunk_{idx:04d}.wav"
                        if audio_bytes[:4] == b"RIFF":
                            part_wav.write_bytes(audio_bytes)
                        else:
                            rate_match = re.search(r"rate=(\d+)", mime_type)
                            sample_rate = int(rate_match.group(1)) if rate_match else 24000
                            _wrap_pcm_as_wav(audio_bytes, part_wav, sample_rate=sample_rate)
                        _transcode_to_mp3(part_wav, part_mp3, bitrate=bitrate)
                    chunk_files.append(part_mp3)
                _concat_mp3_chunks(chunk_files, tmp_final, loudnorm=loudnorm, bitrate=bitrate)

            elif backend == "sapi":
                if sys.platform != "win32":
                    raise RuntimeError("The 'sapi' TTS backend is only supported on Windows.")
                if not find_ffmpeg():
                    raise RuntimeError("ffmpeg is required for the 'sapi' TTS backend.")
                in_txt = tmp_dir / "sapi_input.txt"
                out_wav = tmp_dir / "sapi_output.wav"
                in_txt.write_text(text, encoding="utf-8")

                env = os.environ.copy()
                env["LORELOCK_SAPI_IN"] = str(in_txt)
                env["LORELOCK_SAPI_OUT"] = str(out_wav)
                env["LORELOCK_SAPI_RATE"] = str(_rate_to_sapi_int(rate))
                env["LORELOCK_SAPI_VOICE"] = "" if resolved_voice == "default" else resolved_voice
                env["LORELOCK_SAPI_PITCH"] = (
                    "" if _is_default_pitch(resolved_pitch) else resolved_pitch
                )
                env["LORELOCK_SAPI_LANG"] = _resolve_sapi_xml_lang(target_lang)

                ps_script = (
                    "Add-Type -AssemblyName System.Speech; "
                    "$synth = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
                    "$synth.Rate = [int]$env:LORELOCK_SAPI_RATE; "
                    "if ($env:LORELOCK_SAPI_VOICE) { $synth.SelectVoice($env:LORELOCK_SAPI_VOICE) }; "
                    "$synth.SetOutputToWaveFile($env:LORELOCK_SAPI_OUT); "
                    "$txt = Get-Content -LiteralPath $env:LORELOCK_SAPI_IN -Raw -Encoding UTF8; "
                    "if ($env:LORELOCK_SAPI_PITCH) { "
                    "  $esc = [System.Security.SecurityElement]::Escape($txt); "
                    "  $p = [System.Security.SecurityElement]::Escape($env:LORELOCK_SAPI_PITCH); "
                    "  $lang = [System.Security.SecurityElement]::Escape($env:LORELOCK_SAPI_LANG); "
                    "  $ssml = \"<speak version='1.0' xmlns='http://www.w3.org/2001/10/synthesis' xml:lang='$lang'><prosody pitch='$p'>$esc</prosody></speak>\"; "
                    "  try { $synth.SpeakSsml($ssml) } catch { $synth.Speak($txt) } "
                    "} else { $synth.Speak($txt) }; "
                    "$synth.Dispose()"
                )
                try:
                    proc = subprocess.run(
                        ["powershell", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", ps_script],
                        env=env,
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        timeout=300,
                        check=False,
                        **app_paths.subprocess_no_window_kwargs(),
                    )
                except subprocess.TimeoutExpired as exc:
                    raise RuntimeError("Windows SAPI synthesis timed out after 300s.") from exc
                if proc.returncode != 0 or not out_wav.is_file():
                    err = (proc.stderr or proc.stdout or "").strip()[-600:]
                    raise RuntimeError(f"Windows SAPI synthesis failed: {err}")
                _transcode_to_mp3(out_wav, tmp_final, bitrate=bitrate, loudnorm=loudnorm)

            elif backend == "piper":
                safe_piper_voice = _validate_piper_voice(resolved_voice)
                if not find_ffmpeg():
                    raise RuntimeError("ffmpeg is required for the 'piper' TTS backend.")
                piper_bin = _find_binary("piper", "PIPER_PATH")
                if not piper_bin:
                    if app_paths.is_frozen():
                        raise RuntimeError(
                            "The standalone 'piper' executable was not found. In the desktop app, "
                            "place 'piper.exe' on PATH, copy it into "
                            f"'{app_paths.get_data_dir() / 'tools'}', or set the PIPER_PATH environment variable."
                        )
                    piper_mod = importlib.util.find_spec("piper") is not None
                    if not piper_mod:
                        raise RuntimeError(
                            "piper CLI or python 'piper' package is required for the 'piper' backend."
                        )
                raw_model_path = (model or "").strip() or os.getenv("PIPER_MODEL_PATH", "").strip()
                if not raw_model_path:
                    raise RuntimeError(
                        "PIPER_MODEL_PATH (or --model) is required for the 'piper' TTS backend."
                    )
                model_path = Path(raw_model_path)
                if model_path.is_dir():
                    model_dir_resolved = model_path.resolve()
                    candidate_onnx = (model_dir_resolved / f"{safe_piper_voice}.onnx").resolve()
                    if not candidate_onnx.is_relative_to(model_dir_resolved):
                        raise ValueError(
                            f"Path traversal detected for Piper voice model: {safe_piper_voice!r}"
                        )
                    if candidate_onnx.is_file():
                        model_path = candidate_onnx
                    else:
                        onnx_files = sorted(model_dir_resolved.glob("*.onnx"))
                        if onnx_files:
                            model_path = onnx_files[0]
                if not model_path.is_file():
                    raise RuntimeError(f"Piper voice model not found: {model_path}")

                out_wav = tmp_dir / "piper_output.wav"
                cmd = (
                    [piper_bin]
                    if piper_bin
                    else [sys.executable, "-m", "piper"]
                )
                cmd.extend(["--model", str(model_path), "--output_file", str(out_wav)])
                speed = _parse_rate_multiplier(rate)
                if speed != 1.0:
                    length_scale = max(0.25, min(4.0, 1.0 / speed))
                    cmd.extend(["--length_scale", f"{length_scale:.3f}"])
                try:
                    proc = subprocess.run(
                        cmd,
                        input=text,
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        timeout=300,
                        check=False,
                        **app_paths.subprocess_no_window_kwargs(),
                    )
                except subprocess.TimeoutExpired as exc:
                    raise RuntimeError("Piper TTS synthesis timed out after 300s.") from exc
                if proc.returncode != 0 or not out_wav.is_file():
                    err = (proc.stderr or proc.stdout or "").strip()[-600:]
                    raise RuntimeError(f"Piper TTS synthesis failed: {err}")
                _transcode_to_mp3(out_wav, tmp_final, bitrate=bitrate, loudnorm=loudnorm)

            elif backend == "kokoro":
                if not find_ffmpeg():
                    raise RuntimeError("ffmpeg is required for the 'kokoro' TTS backend.")
                kokoro_url = os.getenv("KOKORO_BASE_URL", "").strip()
                speed = _parse_rate_multiplier(rate)
                if kokoro_url:
                    import requests

                    base = _validate_tts_base_url(kokoro_url).rstrip("/")
                    endpoint = base if base.endswith("/audio/speech") else (
                        f"{base}/audio/speech" if base.endswith("/v1") else f"{base}/v1/audio/speech"
                    )
                    chunk_files = []
                    for idx, chunk in enumerate(chunks):
                        part_mp3 = tmp_dir / f"chunk_{idx:04d}.mp3"

                        def _do_kokoro_chunk(c: str = chunk) -> bytes:
                            resp = requests.post(
                                endpoint,
                                json={
                                    "model": (model or "").strip() or "kokoro",
                                    "input": c,
                                    "voice": resolved_voice,
                                    "response_format": "mp3",
                                    "speed": speed,
                                },
                                timeout=120,
                            )
                            if resp.status_code == 429 or 500 <= resp.status_code < 600:
                                raise _TransientTTSError(
                                    f"Kokoro TTS transient HTTP error {resp.status_code}: {resp.text[:300]}",
                                    status_code=resp.status_code,
                                    retry_after=_parse_retry_after(getattr(resp, "headers", None)),
                                )
                            if resp.status_code >= 400:
                                raise RuntimeError(
                                    f"Kokoro TTS HTTP error {resp.status_code}: {resp.text[:300]}"
                                )
                            return bytes(resp.content)

                        part_mp3.write_bytes(_call_with_tts_retry(_do_kokoro_chunk))
                        chunk_files.append(part_mp3)
                    _concat_mp3_chunks(chunk_files, tmp_final, loudnorm=loudnorm, bitrate=bitrate)
                else:
                    from kokoro_onnx import Kokoro
                    import struct

                    kokoro_model = (model or "").strip() or os.getenv("KOKORO_MODEL_PATH", "").strip()
                    kokoro_voices = os.getenv("KOKORO_VOICES_PATH", "").strip()
                    if not kokoro_model or not kokoro_voices:
                        raise RuntimeError(
                            "KOKORO_MODEL_PATH and KOKORO_VOICES_PATH (or KOKORO_BASE_URL) are required for 'kokoro'."
                        )
                    kokoro = Kokoro(kokoro_model, kokoro_voices)
                    kokoro_lang = _resolve_kokoro_lang(target_lang)
                    chunk_files = []
                    for idx, chunk in enumerate(chunks):
                        samples, sample_rate = kokoro.create(
                            chunk, voice=resolved_voice, speed=speed, lang=kokoro_lang
                        )
                        pcm_bytes = b"".join(
                            struct.pack("<h", max(-32768, min(32767, int(float(s) * 32767.0))))
                            for s in samples
                        )
                        part_wav = tmp_dir / f"chunk_{idx:04d}.wav"
                        part_mp3 = tmp_dir / f"chunk_{idx:04d}.mp3"
                        _wrap_pcm_as_wav(pcm_bytes, part_wav, sample_rate=int(sample_rate))
                        _transcode_to_mp3(part_wav, part_mp3, bitrate=bitrate)
                        chunk_files.append(part_mp3)
                    _concat_mp3_chunks(chunk_files, tmp_final, loudnorm=loudnorm, bitrate=bitrate)

            elif backend == "elevenlabs":
                import requests

                api_key = os.getenv("ELEVENLABS_API_KEY", "").strip()
                if not api_key:
                    raise RuntimeError(
                        "ELEVENLABS_API_KEY is required for the 'elevenlabs' TTS backend."
                    )
                resolved_model = (model or "").strip() or str(
                    BACKEND_SPECS["elevenlabs"]["default_model"]
                )
                encoded_voice = urllib.parse.quote(resolved_voice, safe="")
                url = f"https://api.elevenlabs.io/v1/text-to-speech/{encoded_voice}"
                headers = {
                    "xi-api-key": api_key,
                    "Content-Type": "application/json",
                    "Accept": "audio/mpeg",
                }
                chunk_files = []
                for idx, chunk in enumerate(chunks):
                    part_mp3 = tmp_dir / f"chunk_{idx:04d}.mp3"

                    def _do_elevenlabs_chunk(c: str = chunk) -> bytes:
                        resp = requests.post(
                            url,
                            headers=headers,
                            json={
                                "text": c,
                                "model_id": resolved_model,
                                "voice_settings": {"stability": 0.5, "similarity_boost": 0.75},
                            },
                            timeout=120,
                        )
                        if resp.status_code == 429 or 500 <= resp.status_code < 600:
                            raise _TransientTTSError(
                                f"ElevenLabs TTS transient error {resp.status_code}: {resp.text[:300]}",
                                status_code=resp.status_code,
                                retry_after=_parse_retry_after(getattr(resp, "headers", None)),
                            )
                        if resp.status_code >= 400:
                            raise RuntimeError(
                                f"ElevenLabs TTS error {resp.status_code}: {resp.text[:300]}"
                            )
                        return bytes(resp.content)

                    part_mp3.write_bytes(_call_with_tts_retry(_do_elevenlabs_chunk))
                    chunk_files.append(part_mp3)
                _concat_mp3_chunks(chunk_files, tmp_final, loudnorm=loudnorm, bitrate=bitrate)

            elif backend == "openai_compat":
                import requests

                base_url = os.getenv("CUSTOM_TTS_BASE_URL", "").strip()
                if not base_url:
                    raise RuntimeError(
                        "CUSTOM_TTS_BASE_URL is required for the 'openai_compat' TTS backend."
                    )
                base = _validate_tts_base_url(base_url).rstrip("/")
                endpoint = base if base.endswith("/audio/speech") else (
                    f"{base}/audio/speech" if base.endswith("/v1") else f"{base}/v1/audio/speech"
                )
                api_key = os.getenv("CUSTOM_TTS_API_KEY", "").strip()
                headers = {"Content-Type": "application/json"}
                if api_key:
                    headers["Authorization"] = f"Bearer {api_key}"
                resolved_model = (model or "").strip() or str(
                    BACKEND_SPECS["openai_compat"]["default_model"]
                )
                speed = _parse_rate_multiplier(rate)
                chunk_files = []
                for idx, chunk in enumerate(chunks):
                    part_mp3 = tmp_dir / f"chunk_{idx:04d}.mp3"

                    def _do_compat_chunk(c: str = chunk) -> bytes:
                        resp = requests.post(
                            endpoint,
                            headers=headers,
                            json={
                                "model": resolved_model,
                                "input": c,
                                "voice": resolved_voice,
                                "response_format": "mp3",
                                "speed": speed,
                            },
                            timeout=120,
                        )
                        if resp.status_code == 429 or 500 <= resp.status_code < 600:
                            raise _TransientTTSError(
                                f"Custom TTS transient error {resp.status_code}: {resp.text[:300]}",
                                status_code=resp.status_code,
                                retry_after=_parse_retry_after(getattr(resp, "headers", None)),
                            )
                        if resp.status_code >= 400:
                            raise RuntimeError(
                                f"Custom TTS endpoint error {resp.status_code}: {resp.text[:300]}"
                            )
                        return bytes(resp.content)

                    part_mp3.write_bytes(_call_with_tts_retry(_do_compat_chunk))
                    chunk_files.append(part_mp3)
                _concat_mp3_chunks(chunk_files, tmp_final, loudnorm=loudnorm, bitrate=bitrate)

            elif backend == "qwen3_tts":
                _synthesize_qwen3_tts_mp3(
                    chunks,
                    tmp_dir,
                    tmp_final,
                    voice=resolved_voice,
                    model=model,
                    rate=rate,
                    bitrate=bitrate,
                    loudnorm=loudnorm,
                    instructions=instructions,
                    speech_style=speech_style,
                )

            elif backend == "chatterbox":
                _synthesize_chatterbox_mp3(
                    chunks,
                    tmp_dir,
                    tmp_final,
                    voice=resolved_voice,
                    model=model,
                    rate=rate,
                    bitrate=bitrate,
                    loudnorm=loudnorm,
                    exaggeration=exaggeration,
                    cfg_weight=cfg_weight,
                )

        _atomic_replace_file(tmp_final, out_mp3)
        return out_mp3
    finally:
        if tmp_final.exists():
            try:
                tmp_final.unlink()
            except OSError:
                pass


def probe_duration_ms(audio_path: Path) -> int:
    """Return audio duration in milliseconds via `ffprobe`, with WAV/size fallback."""
    audio_path = Path(audio_path)
    if not audio_path.is_file():
        raise FileNotFoundError(f"Audio file not found: {audio_path}")

    ffprobe = find_ffprobe()
    if ffprobe:
        try:
            proc = subprocess.run(
                [
                    ffprobe,
                    "-v",
                    "error",
                    "-show_entries",
                    "format=duration",
                    "-of",
                    "default=noprint_wrappers=1:nokey=1",
                    str(audio_path),
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
                check=False,
                **app_paths.subprocess_no_window_kwargs(),
            )
            if proc.returncode == 0:
                raw = (proc.stdout or "").strip()
                try:
                    seconds = float(raw)
                    if seconds > 0:
                        return max(1, int(round(seconds * 1000.0)))
                except ValueError:
                    pass
        except (OSError, subprocess.TimeoutExpired):
            pass

    header = audio_path.read_bytes()[:4]
    if header == b"RIFF":
        try:
            with wave.open(str(audio_path), "rb") as wf:
                frames = wf.getnframes()
                fps = wf.getframerate()
                if fps > 0:
                    return max(1, int(round((frames / float(fps)) * 1000.0)))
        except wave.Error:
            pass

    size_bytes = audio_path.stat().st_size
    if size_bytes <= 0:
        return 0
    # Fallback estimate assuming 128 kbps MP3 (~16,000 bytes/sec).
    return max(300, int(round((size_bytes * 8.0) / 128.0)))


def _escape_ffmetadata_value(value: str) -> str:
    """Escape `=`, `;`, `#`, `\\`, and newlines according to FFmpeg FFMETADATA1 rules."""
    cleaned = (value or "").replace("\r\n", "\n").replace("\r", "\n")
    out: list[str] = []
    for ch in cleaned:
        if ch in ("\\", "=", ";", "#"):
            out.append("\\" + ch)
        elif ch == "\n":
            out.append("\\\n")
        else:
            out.append(ch)
    return "".join(out)


def build_ffmetadata(
    chapters_info: list[dict[str, Any]],
    *,
    title: str,
    author: str = "Unknown",
    genre: str = "",
) -> str:
    """Generate a valid `;FFMETADATA1` document with global tags and millisecond chapter markers."""
    resolved_title = (title or "").strip() or "Untitled Audiobook"
    resolved_author = (author or "").strip() or "Unknown"
    resolved_genre = (genre or "").strip()

    lines: list[str] = [
        ";FFMETADATA1",
        f"title={_escape_ffmetadata_value(resolved_title)}",
        f"artist={_escape_ffmetadata_value(resolved_author)}",
        f"album={_escape_ffmetadata_value(resolved_title)}",
    ]
    if resolved_genre:
        lines.append(f"genre={_escape_ffmetadata_value(resolved_genre)}")

    cursor_ms = 0
    for pos, ch in enumerate(chapters_info, start=1):
        duration_ms = max(0, int(ch.get("duration_ms") or 0))
        start_ms = cursor_ms
        end_ms = start_ms + duration_ms
        ch_title = str(ch.get("title") or f"Chapter {pos}").strip() or f"Chapter {pos}"
        lines.extend(
            [
                "",
                "[CHAPTER]",
                "TIMEBASE=1/1000",
                f"START={start_ms}",
                f"END={end_ms}",
                f"title={_escape_ffmetadata_value(ch_title)}",
            ]
        )
        cursor_ms = end_ms

    return "\n".join(lines) + "\n"


def mux_m4b(
    chapter_files: list[Path],
    metadata_text: str,
    out_m4b: Path,
    *,
    cover_path: Path | None = None,
    bitrate: str = "96k",
    library_dir: Path | None = None,
    slug: str | None = None,
) -> Path:
    """Concatenate chapter audio files, embed FFMETADATA1 chapters & cover art, and write an M4B."""
    if not chapter_files:
        raise ValueError("Cannot mux M4B with zero chapter audio files.")
    if not find_ffmpeg():
        raise RuntimeError("ffmpeg is required to mux M4B audiobooks, but was not found.")

    out_m4b = Path(out_m4b)
    out_m4b.parent.mkdir(parents=True, exist_ok=True)
    tmp_m4b = out_m4b.with_name(f"{out_m4b.name}.tmp.{os.getpid()}.{threading.get_ident()}")

    try:
        with tempfile.TemporaryDirectory(prefix="lorelock_m4b_") as tmp_dir_str:
            tmp_dir = Path(tmp_dir_str)
            concat_path = tmp_dir / "concat.txt"
            meta_path = tmp_dir / "ffmetadata.txt"

            concat_lines = [f"file '{_escape_concat_path(Path(p))}'" for p in chapter_files]
            concat_path.write_text("\n".join(concat_lines) + "\n", encoding="utf-8")
            meta_path.write_text(metadata_text, encoding="utf-8")

            cmd = [
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(concat_path),
                "-i",
                str(meta_path),
            ]
            has_cover = cover_path is not None and Path(cover_path).is_file()
            if has_cover and cover_path is not None:
                cov = Path(cover_path)
                cmd.extend(["-i", str(cov)])
                v_codec = "copy" if cov.suffix.lower() in _COVER_EXTENSIONS else "mjpeg"
                cmd.extend(
                    [
                        "-map",
                        "0:a:0",
                        "-map",
                        "2:v:0",
                        "-map_metadata",
                        "1",
                        "-map_chapters",
                        "1",
                        "-c:a",
                        "aac",
                        "-b:a",
                        bitrate,
                        "-c:v",
                        v_codec,
                        "-disposition:v:0",
                        "attached_pic",
                    ]
                )
            else:
                cmd.extend(
                    [
                        "-map",
                        "0:a:0",
                        "-map_metadata",
                        "1",
                        "-map_chapters",
                        "1",
                        "-c:a",
                        "aac",
                        "-b:a",
                        bitrate,
                        "-vn",
                    ]
                )

            cmd.extend(["-movflags", "+faststart", "-f", "mp4", str(tmp_m4b)])
            _run_ffmpeg(cmd, error_context="M4B muxing")

        _atomic_replace_file(tmp_m4b, out_m4b)

        if library_dir is not None:
            lib_dir = Path(library_dir)
            lib_dir.mkdir(parents=True, exist_ok=True)
            target_slug = _validate_slug(slug) if slug else out_m4b.stem
            lib_m4b = (lib_dir / f"{target_slug}.m4b").resolve()
            if not lib_m4b.is_relative_to(lib_dir.resolve()):
                raise ValueError(f"Path traversal detected for library M4B: {target_slug!r}")
            tmp_lib = lib_m4b.with_name(f"{lib_m4b.name}.tmp.{os.getpid()}.{threading.get_ident()}")
            try:
                shutil.copy2(out_m4b, tmp_lib)
                _atomic_replace_file(tmp_lib, lib_m4b)
            finally:
                if tmp_lib.exists():
                    try:
                        tmp_lib.unlink()
                    except OSError:
                        pass

        return out_m4b
    finally:
        if tmp_m4b.exists():
            try:
                tmp_m4b.unlink()
            except OSError:
                pass


def _sanitize_zip_title(title: str, fallback: str) -> str:
    """Sanitize chapter title for safe ZIP member filenames."""
    cleaned = _FILENAME_UNSAFE_RE.sub(" ", (title or "").strip())
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    if not cleaned:
        cleaned = fallback
    if len(cleaned) > 80:
        cleaned = cleaned[:80].rstrip(" .")
    return cleaned


def package_mp3_zip(
    chapter_records: list[dict[str, Any]],
    out_zip: Path,
    *,
    book_title: str = "",
) -> Path:
    """Create an MP3 ZIP archive atomically with `0001 - <Sanitized Title>.mp3` entries."""
    out_zip = Path(out_zip)
    out_zip.parent.mkdir(parents=True, exist_ok=True)
    tmp_zip = out_zip.with_name(f"{out_zip.name}.tmp.{os.getpid()}.{threading.get_ident()}")

    try:
        with zipfile.ZipFile(tmp_zip, mode="w", compression=zipfile.ZIP_STORED) as zf:
            if book_title.strip():
                zf.comment = book_title.strip().encode("utf-8", errors="ignore")
            used_names: set[str] = set()
            for pos, rec in enumerate(chapter_records, start=1):
                idx = int(rec.get("index", pos))
                src_raw = rec.get("path") or rec.get("file")
                if not src_raw:
                    raise ValueError(f"Chapter record {idx} missing audio path.")
                src_path = Path(src_raw)
                if not src_path.is_file():
                    raise FileNotFoundError(f"Chapter audio file not found: {src_path}")
                safe_title = _sanitize_zip_title(str(rec.get("title") or ""), f"Chapter {idx}")
                arcname = f"{idx:04d} - {safe_title}.mp3"
                if arcname in used_names:
                    arcname = f"{idx:04d}_{pos} - {safe_title}.mp3"
                used_names.add(arcname)
                zf.write(src_path, arcname=arcname)
        _atomic_replace_file(tmp_zip, out_zip)
        return out_zip
    finally:
        if tmp_zip.exists():
            try:
                tmp_zip.unlink()
            except OSError:
                pass


def _parse_chapters_spec(spec: str, available_indices: list[int]) -> set[int]:
    """Parse `'all'` or `'1-5,10'` into matching integer chapter indices."""
    stripped = (spec or "all").strip()
    if not stripped:
        raise ValueError("chapters_spec cannot be empty.")
    if stripped.lower() == "all":
        return set(available_indices)

    selected: set[int] = set()
    available_set = set(available_indices)
    for raw_token in stripped.split(","):
        token = raw_token.strip()
        if not token:
            raise ValueError(f"Empty token in chapters_spec: {spec!r}")
        if "-" in token:
            parts = token.split("-")
            if len(parts) != 2 or not parts[0].strip().isdigit() or not parts[1].strip().isdigit():
                raise ValueError(f"Invalid range token in chapters_spec: {token!r}")
            start = int(parts[0].strip())
            end = int(parts[1].strip())
            if start < 1 or start > end:
                raise ValueError(f"Invalid range bounds in chapters_spec: {token!r}")
            for idx in available_set:
                if start <= idx <= end:
                    selected.add(idx)
        else:
            if not token.isdigit():
                raise ValueError(f"Invalid chapter index token in chapters_spec: {token!r}")
            idx = int(token)
            if idx < 1:
                raise ValueError(f"Chapter index must be >= 1: {token!r}")
            if idx in available_set:
                selected.add(idx)
    return selected


def _load_book_metadata(root_dir: Path, work_book_dir: Path, slug: str, translated_raw: Any) -> dict[str, str]:
    """Resolve book title, author, and genre from catalog.json, meta.json, factory_state, or translated.json."""
    meta: dict[str, str] = {"title": slug, "author": "Unknown", "genre": ""}

    def _merge(source: Any) -> None:
        if not isinstance(source, dict):
            return
        cand_title = str(
            source.get("en_title") or source.get("title") or source.get("book_title") or ""
        ).strip()
        if cand_title:
            meta["title"] = cand_title
        cand_author = str(source.get("author") or "").strip()
        if cand_author:
            meta["author"] = cand_author
        cand_genre = str(source.get("genre") or "").strip()
        if cand_genre:
            meta["genre"] = cand_genre

    if isinstance(translated_raw, dict):
        _merge(translated_raw.get("metadata"))

    factory_state_path = root_dir / "work" / "factory_state.json"
    if factory_state_path.is_file():
        try:
            fs_data = json.loads(factory_state_path.read_text(encoding="utf-8"))
            if isinstance(fs_data, dict) and isinstance(fs_data.get("books"), dict):
                entry = fs_data["books"].get(slug)
                if isinstance(entry, dict):
                    _merge(entry)
                    if isinstance(entry.get("meta"), dict):
                        _merge(entry["meta"])
        except (OSError, json.JSONDecodeError):
            pass

    meta_json_path = work_book_dir / "meta.json"
    if meta_json_path.is_file():
        try:
            _merge(json.loads(meta_json_path.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError):
            pass

    catalog_path = root_dir / "catalog.json"
    if catalog_path.is_file():
        try:
            cat_raw = json.loads(catalog_path.read_text(encoding="utf-8"))
            items = cat_raw.get("books", []) if isinstance(cat_raw, dict) else cat_raw
            if isinstance(items, list):
                for entry in items:
                    if isinstance(entry, dict) and str(entry.get("slug", "")).strip() == slug:
                        _merge(entry)
                        break
        except (OSError, json.JSONDecodeError):
            pass

    return meta


def _find_cover_path(work_book_dir: Path) -> Path | None:
    """Return existing `cover.png`, `cover.jpg`, or `cover.jpeg` in `work/<slug>/` if present."""
    for ext in _COVER_EXTENSIONS:
        candidate = work_book_dir / f"cover{ext}"
        if candidate.is_file():
            return candidate
    return None


def _load_translated_chapters(translated_path: Path) -> tuple[list[dict[str, Any]], Any]:
    """Load and index-sort chapters from `translated.json`."""
    if not translated_path.is_file():
        raise FileNotFoundError(f"Translated JSON not found: {translated_path}")
    raw = json.loads(translated_path.read_text(encoding="utf-8"))
    if isinstance(raw, dict):
        chapters = raw.get("chapters", [])
    elif isinstance(raw, list):
        chapters = raw
    else:
        raise ValueError(f"Unsupported translated JSON structure: {translated_path}")
    if not isinstance(chapters, list):
        raise ValueError(f"Expected chapters list in: {translated_path}")
    sorted_chapters = sorted(
        (ch for ch in chapters if isinstance(ch, dict)),
        key=lambda ch: int(ch.get("index", 0)),
    )
    return sorted_chapters, raw


def _split_paragraph_sentences(paragraph: str) -> list[str]:
    """Split a paragraph into clean sentences without breaking common abbreviations."""
    normalized = re.sub(r"\s+", " ", (paragraph or "").strip())
    if not normalized:
        return []
    raw_parts = [p.strip() for p in _TIMING_SENTENCE_SPLIT_RE.split(normalized) if p.strip()]
    if not raw_parts:
        return [normalized]

    merged: list[str] = []
    for part in raw_parts:
        if merged and _TIMING_ABBREV_RE.search(merged[-1]):
            merged[-1] = f"{merged[-1]} {part}"
        else:
            merged.append(part)
    return merged


def build_chapter_timing_manifest(
    chapter_index: int,
    text: str,
    total_duration_sec: float,
    *,
    segments: list[dict[str, Any]] | None = None,
    intro_offset_sec: float = 0.0,
) -> dict[str, Any]:
    """Build per-sentence and per-paragraph timestamps (`s1`, `s2`, ...) matching chapter audio."""
    total_dur = max(0.0, float(total_duration_sec or 0.0))
    intro_offset = max(0.0, float(intro_offset_sec or 0.0))
    if total_dur > 0.0:
        intro_offset = min(intro_offset, total_dur)

    def _char_weight(sentence: str) -> int:
        return max(1, len(re.sub(r"\s+", "", sentence)))

    sentences_out: list[dict[str, Any]] = []
    timing_mode = "proportional"

    usable_segments: list[dict[str, Any]] = []
    if segments:
        for seg in segments:
            if not isinstance(seg, dict):
                continue
            seg_text = str(seg.get("text") or "").strip()
            if not seg_text:
                continue
            raw_dur = 0.0
            if seg.get("duration_sec") is not None:
                try:
                    raw_dur = max(0.0, float(seg["duration_sec"]))
                except (TypeError, ValueError):
                    raw_dur = 0.0
            elif seg.get("duration_ms") is not None:
                try:
                    raw_dur = max(0.0, float(seg["duration_ms"]) / 1000.0)
                except (TypeError, ValueError):
                    raw_dur = 0.0
            usable_segments.append(
                {
                    "text": seg_text,
                    "duration_sec": raw_dur,
                    "speaker": str(seg.get("speaker") or "narrator"),
                    "kind": str(seg.get("kind") or "narration"),
                }
            )

    seg_raw_total = sum(s["duration_sec"] for s in usable_segments)
    if usable_segments and seg_raw_total > 0.0:
        timing_mode = "segments"
        resolved_total = total_dur if total_dur > 0.0 else (seg_raw_total + intro_offset)
        speech_dur = max(0.0, resolved_total - intro_offset)
        scale = speech_dur / seg_raw_total
        total_rounded = round(resolved_total, 3)

        sent_counter = 0
        cursor_exact = intro_offset
        prev_end = round(intro_offset, 3)
        for p_idx, seg in enumerate(usable_segments, start=1):
            p_id = f"p{p_idx}"
            seg_dur = seg["duration_sec"] * scale
            seg_sents = _split_paragraph_sentences(seg["text"])
            if not seg_sents:
                continue
            weights = [_char_weight(s) for s in seg_sents]
            w_sum = sum(weights) or 1
            for s_text, w in zip(seg_sents, weights):
                sent_counter += 1
                s_dur = seg_dur * (w / w_sum)
                cursor_exact += s_dur
                end_val = min(total_rounded, max(prev_end, round(cursor_exact, 3)))
                sentences_out.append(
                    {
                        "id": f"s{sent_counter}",
                        "paragraph_id": p_id,
                        "text": s_text,
                        "start_sec": prev_end,
                        "end_sec": end_val,
                        "speaker": seg["speaker"],
                        "kind": seg["kind"],
                    }
                )
                prev_end = end_val

        if sentences_out:
            sentences_out[-1]["end_sec"] = total_rounded
    else:
        resolved_total = total_dur
        total_rounded = round(resolved_total, 3)
        speech_dur = max(0.0, resolved_total - intro_offset)
        normalized = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
        raw_paragraphs = [
            p.strip() for p in re.split(r"\n\s*\n+", normalized) if p.strip()
        ]
        flat_items: list[tuple[str, str]] = []
        for p_idx, para in enumerate(raw_paragraphs, start=1):
            p_id = f"p{p_idx}"
            for sent in _split_paragraph_sentences(para):
                flat_items.append((p_id, sent))

        if flat_items:
            weights = [_char_weight(s) for _, s in flat_items]
            w_sum = sum(weights) or 1
            cursor_exact = intro_offset
            prev_end = round(intro_offset, 3)
            for s_idx, ((p_id, s_text), w) in enumerate(zip(flat_items, weights), start=1):
                s_dur = speech_dur * (w / w_sum)
                cursor_exact += s_dur
                if s_idx == len(flat_items):
                    end_val = total_rounded
                else:
                    end_val = min(total_rounded, max(prev_end, round(cursor_exact, 3)))
                sentences_out.append(
                    {
                        "id": f"s{s_idx}",
                        "paragraph_id": p_id,
                        "text": s_text,
                        "start_sec": prev_end,
                        "end_sec": end_val,
                    }
                )
                prev_end = end_val

    paragraphs_map: dict[str, dict[str, Any]] = {}
    para_order: list[str] = []
    for item in sentences_out:
        p_id = str(item["paragraph_id"])
        if p_id not in paragraphs_map:
            para_order.append(p_id)
            paragraphs_map[p_id] = {
                "id": p_id,
                "start_sec": item["start_sec"],
                "end_sec": item["end_sec"],
                "sentence_ids": [item["id"]],
            }
        else:
            paragraphs_map[p_id]["end_sec"] = item["end_sec"]
            paragraphs_map[p_id]["sentence_ids"].append(item["id"])

    return {
        "version": 1,
        "chapter_index": int(chapter_index),
        "duration_sec": round(resolved_total, 3),
        "timing_mode": timing_mode,
        "sentences": sentences_out,
        "paragraphs": [paragraphs_map[pid] for pid in para_order],
    }


def _compute_chapter_hash(
    backend: str,
    voice: str,
    rate: str,
    spoken_text: str,
    *,
    model: str | None = None,
    bitrate: str | None = None,
    ambient_mtime_ns: int | None = None,
    pronunciation_hash: str | None = None,
    extra: Any = None,
) -> str:
    """Compute SHA-256 cache key for chapter TTS settings, text, model, bitrate, ambient mtime, and lexicon."""
    items: list[Any] = [backend, voice, rate, spoken_text]
    if model is not None or bitrate is not None or ambient_mtime_ns is not None:
        items.append(
            {
                "model": model or "",
                "bitrate": bitrate or "",
                "ambient_mtime_ns": ambient_mtime_ns,
            }
        )
    if pronunciation_hash:
        items.append({"pronunciation_hash": str(pronunciation_hash)})
    if extra is not None:
        items.append(extra)
    payload = json.dumps(
        items,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _load_story_bible_for_book(work_book_dir: Path) -> dict[str, Any] | None:
    """Load `story_bible.json` from `work_book_dir` if present and valid."""
    sb_path = work_book_dir / "story_bible.json"
    if not sb_path.is_file():
        return None
    try:
        data = json.loads(sb_path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    except (OSError, json.JSONDecodeError):
        return None
    return None


def _compute_segment_hash(
    backend: str,
    voice: str,
    rate: str,
    pitch: str,
    model: str | None,
    bitrate: str,
    text: str,
    *,
    instructions: str | None = None,
) -> str:
    """Compute a deterministic short SHA-256 hash for a cached multi-voice segment."""
    items: list[Any] = [backend, voice, rate, pitch, model or "", bitrate, text]
    if instructions:
        items.append(str(instructions))
    payload = json.dumps(
        items,
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()[:16]


def _callable_accepts_kwarg(fn: Any, kwarg: str) -> bool:
    """Return True if `fn` (or a mock's `side_effect` function) accepts `kwarg`."""
    target = getattr(fn, "side_effect", None)
    if callable(target):
        fn = target
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False
    return kwarg in params or any(
        p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
    )


def _synthesize_multivoice_chapter(
    raw_md: str,
    clean_title: str,
    out_audio: Path,
    *,
    backend: str,
    fallback_voice: str,
    fallback_rate: str,
    model: str | None,
    cast: dict[str, Any],
    characters: list[dict[str, Any]],
    llm_dialogue_tagger: bool = False,
    tagger_provider: str = "anthropic",
    tagger_model: str | None = None,
    script_cache_path: Path | None = None,
    chapter_index: int | None = None,
    segment_cache_dir: Path | None = None,
    force: bool = False,
    bitrate: str = "128k",
    loudnorm: bool = True,
    pronunciation_entries: list[dict[str, Any]] | None = None,
    target_lang: str | None = None,
) -> list[dict[str, Any]]:
    """Split chapter into attributed speaker segments, cache each segment, and master-concat."""
    import audiobook_cast

    segments = audiobook_cast.parse_chapter_script_smart(
        raw_md,
        characters=characters,
        use_llm_tagger=bool(llm_dialogue_tagger),
        llm_provider=tagger_provider,
        llm_model=tagger_model,
        cache_path=script_cache_path,
    )
    if not segments:
        segments = [{"speaker": "narrator", "kind": "narration", "text": clean_title}]
    elif clean_title and not raw_md.lstrip().startswith("#"):
        segments.insert(0, {"speaker": "narrator", "kind": "narration", "text": clean_title})

    narrator_cfg = cast.get("narrator") if isinstance(cast.get("narrator"), dict) else {}
    system_cfg = cast.get("system") if isinstance(cast.get("system"), dict) else {}
    chars_cfg = cast.get("characters") if isinstance(cast.get("characters"), dict) else {}

    char_by_name: dict[str, dict[str, Any]] = {}
    for ch_entry in characters or []:
        if not isinstance(ch_entry, dict):
            continue
        en_name = str(ch_entry.get("en") or "").strip()
        zh_name = str(ch_entry.get("zh") or "").strip()
        if en_name:
            char_by_name[en_name] = ch_entry
        if zh_name:
            char_by_name[zh_name] = ch_entry

    out_audio = Path(out_audio)
    out_audio.parent.mkdir(parents=True, exist_ok=True)
    tmp_final = out_audio.with_name(
        f"{out_audio.name}.tmp.{os.getpid()}.{threading.get_ident()}"
    )

    if segment_cache_dir is not None:
        seg_dir = Path(segment_cache_dir)
    elif chapter_index is not None:
        seg_dir = out_audio.parent / "segments" / f"ch_{int(chapter_index):04d}"
    else:
        seg_dir = out_audio.parent / "segments" / out_audio.stem

    if force and seg_dir.is_dir():
        shutil.rmtree(seg_dir, ignore_errors=True)
    seg_dir.mkdir(parents=True, exist_ok=True)

    accepts_pitch = _callable_accepts_kwarg(synthesize_chapter_mp3, "pitch")
    accepts_instructions = _callable_accepts_kwarg(synthesize_chapter_mp3, "instructions")
    accepts_target_lang = _callable_accepts_kwarg(synthesize_chapter_mp3, "target_lang")

    try:
        segment_files: list[Path] = []
        segment_timings: list[dict[str, Any]] = []
        for seg in segments:
            orig_seg_text = str(seg.get("text") or "").strip()
            if not orig_seg_text:
                continue
            speaker = str(seg.get("speaker") or "narrator")
            kind = str(seg.get("kind") or "narration")

            if kind == "system" or speaker == "system":
                cfg = system_cfg
            elif speaker in chars_cfg and isinstance(chars_cfg[speaker], dict):
                cfg = chars_cfg[speaker]
            else:
                cfg = narrator_cfg

            seg_voice = str(cfg.get("voice") or fallback_voice).strip() or fallback_voice
            seg_rate = str(cfg.get("rate") or fallback_rate).strip() or fallback_rate
            seg_pitch = _normalize_pitch(str(cfg.get("pitch") or "+0Hz"))
            seg_instructions: str | None = None
            if backend == "qwen3_tts":
                seg_instructions = _build_qwen3_voice_instructions(
                    seg_voice,
                    instructions=str(cfg.get("instructions") or "").strip() or None,
                    speech_style=str(cfg.get("speech_style") or "").strip() or None,
                    character=char_by_name.get(speaker),
                )

            tts_seg_text = (
                pronunciation.apply_pronunciation_lexicon(orig_seg_text, pronunciation_entries)
                if pronunciation_entries
                else orig_seg_text
            )
            seg_hash = _compute_segment_hash(
                backend,
                seg_voice,
                seg_rate,
                seg_pitch,
                model,
                bitrate,
                tts_seg_text,
                instructions=seg_instructions,
            )
            seg_path = seg_dir / f"seg_{seg_hash}.mp3"

            if force or not (seg_path.is_file() and seg_path.stat().st_size > 0):
                synth_kwargs: dict[str, Any] = {
                    "backend": backend,
                    "voice": seg_voice,
                    "model": model,
                    "rate": seg_rate,
                    "bitrate": bitrate,
                }
                if accepts_pitch:
                    synth_kwargs["pitch"] = seg_pitch
                if seg_instructions and accepts_instructions:
                    synth_kwargs["instructions"] = seg_instructions
                if target_lang and accepts_target_lang:
                    synth_kwargs["target_lang"] = target_lang
                synthesize_chapter_mp3(tts_seg_text, seg_path, **synth_kwargs)
            segment_files.append(seg_path)
            seg_dur_ms = probe_duration_ms(seg_path)
            segment_timings.append(
                {
                    "speaker": speaker,
                    "kind": kind,
                    "text": orig_seg_text,
                    "duration_sec": round(seg_dur_ms / 1000.0, 3),
                }
            )

        if not segment_files:
            raise ValueError("No spoken segments produced for multi-voice chapter.")
        _concat_audio_segments(
            segment_files,
            tmp_final,
            loudnorm=loudnorm,
            bitrate=bitrate,
        )
        _atomic_replace_file(tmp_final, out_audio)
        return segment_timings
    finally:
        if tmp_final.exists():
            try:
                tmp_final.unlink()
            except OSError:
                pass


def _load_manifest(manifest_path: Path) -> dict[str, Any]:
    """Load existing audio manifest safely or return a fresh empty manifest."""
    if manifest_path.is_file():
        try:
            data = json.loads(manifest_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("chapters"), dict):
                return data
        except (OSError, json.JSONDecodeError):
            pass
    return {"version": 1, "backend": "", "voice": "", "rate": "+0%", "chapters": {}}


def export_audiobook(
    *,
    root_dir: Path,
    slug: str,
    backend: str = "edge",
    voice: str | None = None,
    model: str | None = None,
    fmt: str = "both",
    chapters_spec: str = "all",
    rate: str = "+0%",
    bitrate: str = "96k",
    force: bool = False,
    multi_voice: bool = False,
    voice_cast: dict[str, Any] | None = None,
    llm_dialogue_tagger: bool = False,
    tagger_provider: str = "anthropic",
    tagger_model: str | None = None,
    ambient_audio: Path | None = None,
    ambient_volume: float = 0.12,
    intro_chime: bool = False,
    loudnorm: bool = True,
    pronunciation_entries: list[dict[str, Any]] | None = None,
    instructions: str | None = None,
    target_lang: str | None = None,
    workers: int = 1,
) -> dict[str, Any]:
    """Export translated chapters for `slug` to cached MP3s, MP3 ZIP, and/or chaptered M4B."""
    valid_slug = _validate_slug(slug)
    if fmt not in VALID_FORMATS:
        raise ValueError(f"Invalid format {fmt!r}. Expected one of: {', '.join(VALID_FORMATS)}")
    resolved_voice = _resolve_backend_voice(backend, voice)
    resolved_workers = max(1, min(8, int(workers or 1)))

    root_path = Path(root_dir).resolve()
    work_book_dir = (root_path / "work" / valid_slug).resolve()
    if not work_book_dir.is_relative_to(root_path):
        raise ValueError(f"Path traversal detected for slug: {valid_slug!r}")
    library_dir = root_path / "library"

    translated_path = work_book_dir / "translated.json"
    all_chapters, translated_raw = _load_translated_chapters(translated_path)
    if not all_chapters:
        raise ValueError(f"No chapters found in {translated_path}")

    indexed_chapters: list[tuple[int, dict[str, Any]]] = []
    for pos, ch in enumerate(all_chapters, start=1):
        idx = int(ch.get("index") or pos)
        indexed_chapters.append((idx, ch))

    selected_set = _parse_chapters_spec(chapters_spec, [idx for idx, _ in indexed_chapters])
    selected = [(idx, ch) for idx, ch in indexed_chapters if idx in selected_set]
    if not selected:
        raise ValueError(f"No chapters matched chapters_spec={chapters_spec!r}.")

    book_meta = _load_book_metadata(root_path, work_book_dir, valid_slug, translated_raw)
    cover_path = _find_cover_path(work_book_dir)
    resolved_target_lang: str | None = (target_lang or "").strip() or None
    if resolved_target_lang is None and isinstance(translated_raw, dict):
        tr_meta = translated_raw.get("metadata")
        if isinstance(tr_meta, dict):
            cand_lang = str(tr_meta.get("target_lang") or "").strip()
            if cand_lang:
                resolved_target_lang = cand_lang

    active_pronunciation_entries: list[dict[str, Any]] = []
    if pronunciation_entries is not None:
        active_pronunciation_entries = list(pronunciation_entries)
    elif (work_book_dir / pronunciation.PRONUNCIATION_FILENAME).is_file():
        active_pronunciation_entries = list(
            pronunciation.load_pronunciation_lexicon(work_book_dir).get("entries", [])
        )
    lexicon_hash = pronunciation.lexicon_fingerprint(active_pronunciation_entries)

    active_cast: dict[str, Any] | None = None
    story_bible_chars: list[dict[str, Any]] = []
    if multi_voice:
        import audiobook_cast

        story_bible = _load_story_bible_for_book(work_book_dir)
        raw_chars = story_bible.get("characters", []) if isinstance(story_bible, dict) else []
        if isinstance(raw_chars, list):
            story_bible_chars = [c for c in raw_chars if isinstance(c, dict)]
        loaded_cast = voice_cast or audiobook_cast.load_voice_cast(work_book_dir)
        if loaded_cast is not None:
            active_cast = loaded_cast
        elif backend == "qwen3_tts":
            active_cast = _build_qwen3_voice_cast(
                story_bible, narrator_voice=resolved_voice
            )
        else:
            active_cast = audiobook_cast.build_default_voice_cast(
                story_bible,
                backend=backend,
                target_lang=resolved_target_lang or "en",
                narrator_voice=resolved_voice,
            )

    ambient_path = Path(ambient_audio) if ambient_audio is not None else None
    ambient_mtime_ns: int | None = None
    if ambient_path is not None:
        try:
            ambient_mtime_ns = ambient_path.stat().st_mtime_ns
        except OSError:
            ambient_mtime_ns = None
    has_mix = ambient_path is not None or bool(intro_chime)
    resolved_model_name = (model or "").strip() or BACKEND_SPECS[backend].get("default_model")
    resolved_instructions = (instructions or "").strip() or None
    mix_extra: dict[str, Any] | None = None
    if multi_voice or has_mix or not loudnorm or resolved_instructions:
        mix_extra = {
            "multi_voice": bool(multi_voice),
            "voice_cast": active_cast if multi_voice else None,
            "llm_dialogue_tagger": bool(llm_dialogue_tagger) if multi_voice else False,
            "tagger_provider": tagger_provider if (multi_voice and llm_dialogue_tagger) else None,
            "tagger_model": tagger_model if (multi_voice and llm_dialogue_tagger) else None,
            "ambient_audio": str(ambient_path.resolve()) if ambient_path else None,
            "ambient_volume": float(ambient_volume) if ambient_path else None,
            "ambient_mtime_ns": ambient_mtime_ns,
            "intro_chime": bool(intro_chime),
            "loudnorm": bool(loudnorm),
        }
        if resolved_instructions:
            mix_extra["instructions"] = resolved_instructions

    audio_dir = work_book_dir / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)
    timings_dir = audio_dir / "timings"
    manifest_path = audio_dir / "manifest.json"
    manifest = _load_manifest(manifest_path)
    manifest["version"] = 1
    manifest["backend"] = backend
    manifest["voice"] = resolved_voice
    manifest["rate"] = rate
    if model:
        manifest["model"] = model
    manifest_chapters: dict[str, dict[str, Any]] = manifest.setdefault("chapters", {})

    synthesized_count = 0
    cached_count = 0
    total_duration_ms = 0
    total_selected = len(selected)
    accepts_instructions = _callable_accepts_kwarg(synthesize_chapter_mp3, "instructions")
    accepts_target_lang = _callable_accepts_kwarg(synthesize_chapter_mp3, "target_lang")
    manifest_lock = threading.Lock()

    print(
        f"[audiobook] Exporting '{book_meta['title']}' ({valid_slug}) "
        f"— {total_selected} chapter(s), backend={backend}, voice={resolved_voice}, "
        f"format={fmt}, workers={resolved_workers}",
        flush=True,
    )

    prepared_items: list[dict[str, Any]] = []
    for step_idx, (ch_idx, ch) in enumerate(selected, start=1):
        raw_md = str(ch.get("translation") or ch.get("text") or "")
        fallback_title = str(ch.get("title") or ch.get("en_title") or f"Chapter {ch_idx}")
        clean_title, spoken_text = prepare_chapter_for_tts(
            raw_md, chapter_index=ch_idx, title=fallback_title
        )
        content_hash = _compute_chapter_hash(
            backend,
            resolved_voice,
            rate,
            spoken_text,
            model=str(resolved_model_name or ""),
            bitrate="128k",
            ambient_mtime_ns=ambient_mtime_ns,
            pronunciation_hash=lexicon_hash or None,
            extra=mix_extra,
        )

        filename = f"ch_{ch_idx:04d}.mp3"
        out_mp3 = audio_dir / filename
        timing_path = timings_dir / f"ch_{ch_idx:04d}.json"
        cached_entry = manifest_chapters.get(str(ch_idx))

        cache_hit = (
            not force
            and isinstance(cached_entry, dict)
            and cached_entry.get("hash") == content_hash
            and cached_entry.get("file") == filename
            and out_mp3.is_file()
            and out_mp3.stat().st_size > 0
        )
        prepared_items.append(
            {
                "slot": step_idx - 1,
                "step_idx": step_idx,
                "ch_idx": ch_idx,
                "raw_md": raw_md,
                "clean_title": clean_title,
                "spoken_text": spoken_text,
                "content_hash": content_hash,
                "filename": filename,
                "out_mp3": out_mp3,
                "timing_path": timing_path,
                "cached_entry": cached_entry,
                "cache_hit": cache_hit,
            }
        )

    def _process_chapter_item(item: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        step_idx = item["step_idx"]
        ch_idx = item["ch_idx"]
        raw_md = item["raw_md"]
        clean_title = item["clean_title"]
        spoken_text = item["spoken_text"]
        content_hash = item["content_hash"]
        filename = item["filename"]
        out_mp3 = item["out_mp3"]
        timing_path = item["timing_path"]
        cached_entry = item["cached_entry"]
        cache_hit = item["cache_hit"]

        if cache_hit:
            duration_ms = int(cached_entry.get("duration_ms") or 0)
            if duration_ms <= 0:
                duration_ms = probe_duration_ms(out_mp3)
            if not timing_path.is_file():
                timing_manifest = build_chapter_timing_manifest(
                    ch_idx,
                    spoken_text,
                    duration_ms / 1000.0,
                    intro_offset_sec=0.35 if intro_chime else 0.0,
                )
                _atomic_write_json(timing_path, timing_manifest)
            print(
                f"[audiobook] [{step_idx}/{total_selected}] Cached Chapter {ch_idx}: "
                f"{clean_title} ({duration_ms} ms)",
                flush=True,
            )
            was_synthesized = False
        else:
            print(
                f"[audiobook] [{step_idx}/{total_selected}] Synthesizing Chapter {ch_idx}: "
                f"{clean_title}...",
                flush=True,
            )
            seg_timings: list[dict[str, Any]] | None = None
            if multi_voice and active_cast is not None:
                seg_timings = _synthesize_multivoice_chapter(
                    raw_md,
                    clean_title,
                    out_mp3,
                    backend=backend,
                    fallback_voice=resolved_voice,
                    fallback_rate=rate,
                    model=model,
                    cast=active_cast,
                    characters=story_bible_chars,
                    llm_dialogue_tagger=bool(llm_dialogue_tagger),
                    tagger_provider=tagger_provider,
                    tagger_model=tagger_model,
                    script_cache_path=audio_dir / "scripts" / f"ch_{ch_idx:04d}_llm.json",
                    chapter_index=ch_idx,
                    segment_cache_dir=audio_dir / "segments" / f"ch_{ch_idx:04d}",
                    force=force,
                    bitrate="128k",
                    loudnorm=loudnorm,
                    pronunciation_entries=active_pronunciation_entries or None,
                    target_lang=resolved_target_lang,
                )
            else:
                tts_text = (
                    pronunciation.apply_pronunciation_lexicon(
                        spoken_text, active_pronunciation_entries
                    )
                    if active_pronunciation_entries
                    else spoken_text
                )
                synth_kwargs: dict[str, Any] = {
                    "backend": backend,
                    "voice": resolved_voice,
                    "model": model,
                    "rate": rate,
                    "bitrate": "128k",
                    "loudnorm": loudnorm,
                }
                if resolved_instructions and accepts_instructions:
                    synth_kwargs["instructions"] = resolved_instructions
                if resolved_target_lang and accepts_target_lang:
                    synth_kwargs["target_lang"] = resolved_target_lang
                synthesize_chapter_mp3(tts_text, out_mp3, **synth_kwargs)
            if has_mix:
                import audiobook_cast

                audiobook_cast.mix_ambient_audio(
                    out_mp3,
                    out_mp3,
                    ambient_audio=ambient_path,
                    ambient_volume=ambient_volume,
                    intro_chime=intro_chime,
                )
            duration_ms = probe_duration_ms(out_mp3)
            timing_manifest = build_chapter_timing_manifest(
                ch_idx,
                spoken_text,
                duration_ms / 1000.0,
                segments=seg_timings,
                intro_offset_sec=0.35 if intro_chime else 0.0,
            )
            _atomic_write_json(timing_path, timing_manifest)
            was_synthesized = True

        with manifest_lock:
            manifest_chapters[str(ch_idx)] = {
                "hash": content_hash,
                "title": clean_title,
                "duration_ms": duration_ms,
                "file": filename,
            }
            _atomic_write_json(manifest_path, manifest)

        record = {
            "index": ch_idx,
            "title": clean_title,
            "duration_ms": duration_ms,
            "file": filename,
            "path": out_mp3,
        }
        return record, was_synthesized

    records_slots: list[dict[str, Any] | None] = [None] * total_selected
    uncached_items = [item for item in prepared_items if not item["cache_hit"]]

    if resolved_workers > 1 and len(uncached_items) > 1:
        for item in prepared_items:
            if item["cache_hit"]:
                rec, _ = _process_chapter_item(item)
                records_slots[item["slot"]] = rec
                cached_count += 1
        max_pool_workers = min(resolved_workers, len(uncached_items))
        with ThreadPoolExecutor(max_workers=max_pool_workers) as pool:
            futures = [
                (item["slot"], pool.submit(_process_chapter_item, item))
                for item in uncached_items
            ]
            for slot, fut in futures:
                rec, was_synth = fut.result()
                records_slots[slot] = rec
                if was_synth:
                    synthesized_count += 1
                else:
                    cached_count += 1
    else:
        for item in prepared_items:
            rec, was_synth = _process_chapter_item(item)
            records_slots[item["slot"]] = rec
            if was_synth:
                synthesized_count += 1
            else:
                cached_count += 1

    chapter_records: list[dict[str, Any]] = [
        rec for rec in records_slots if rec is not None
    ]
    total_duration_ms = sum(int(rec["duration_ms"]) for rec in chapter_records)

    mp3_zip_path: Path | None = None
    if fmt in ("mp3_zip", "both"):
        mp3_zip_target = work_book_dir / f"{valid_slug}_mp3.zip"
        mp3_zip_path = package_mp3_zip(
            chapter_records, mp3_zip_target, book_title=book_meta["title"]
        )
        print(f"[audiobook] Packaged MP3 ZIP: {mp3_zip_path}", flush=True)

    work_m4b_path: Path | None = None
    lib_m4b_path: Path | None = None
    if fmt in ("m4b", "both"):
        if not find_ffmpeg():
            if fmt == "m4b":
                raise RuntimeError("ffmpeg is required for format='m4b', but was not found.")
            print(
                "[audiobook] Warning: ffmpeg not found; skipping M4B muxing (MP3 ZIP completed).",
                flush=True,
            )
        else:
            ffmetadata = build_ffmetadata(
                chapter_records,
                title=book_meta["title"],
                author=book_meta["author"],
                genre=book_meta["genre"],
            )
            work_m4b_target = work_book_dir / f"{valid_slug}.m4b"
            work_m4b_path = mux_m4b(
                [rec["path"] for rec in chapter_records],
                ffmetadata,
                work_m4b_target,
                cover_path=cover_path,
                bitrate=bitrate,
                library_dir=library_dir,
                slug=valid_slug,
            )
            lib_m4b_path = library_dir / f"{valid_slug}.m4b"
            print(
                f"[audiobook] Muxed M4B with {len(chapter_records)} chapters: "
                f"{work_m4b_path} (library copy: {lib_m4b_path})",
                flush=True,
            )

    return {
        "slug": valid_slug,
        "title": book_meta["title"],
        "author": book_meta["author"],
        "genre": book_meta["genre"],
        "backend": backend,
        "voice": resolved_voice,
        "model": model or BACKEND_SPECS[backend].get("default_model"),
        "format": fmt,
        "multi_voice": bool(multi_voice),
        "llm_dialogue_tagger": bool(llm_dialogue_tagger),
        "loudnorm": bool(loudnorm),
        "workers": resolved_workers,
        "chapters_total": total_selected,
        "synthesized": synthesized_count,
        "cached": cached_count,
        "total_duration_ms": total_duration_ms,
        "m4b_path": str(work_m4b_path) if work_m4b_path else None,
        "library_m4b_path": str(lib_m4b_path) if lib_m4b_path else None,
        "mp3_zip_path": str(mp3_zip_path) if mp3_zip_path else None,
        "cover_path": str(cover_path) if cover_path else None,
        "audio_dir": str(audio_dir),
        "timings_dir": str(timings_dir),
        "manifest_path": str(manifest_path),
        "pronunciation_count": sum(
            1 for e in active_pronunciation_entries if isinstance(e, dict) and e.get("enabled", True)
        ),
    }


def get_audiobook_status(root_dir: Path, slug: str) -> dict[str, Any]:
    """Return cached chapter audio status and exported M4B/MP3 ZIP availability for `slug`."""
    valid_slug = _validate_slug(slug)
    root_path = Path(root_dir).resolve()
    work_book_dir = (root_path / "work" / valid_slug).resolve()
    if not work_book_dir.is_relative_to(root_path):
        raise ValueError(f"Path traversal detected for slug: {valid_slug!r}")

    audio_dir = work_book_dir / "audio"
    manifest_path = audio_dir / "manifest.json"
    manifest_exists = manifest_path.is_file()
    manifest = _load_manifest(manifest_path)

    translated_path = work_book_dir / "translated.json"
    total_chapters = 0
    if translated_path.is_file():
        try:
            chapters, _ = _load_translated_chapters(translated_path)
            total_chapters = len(chapters)
        except (OSError, ValueError, json.JSONDecodeError):
            total_chapters = 0

    cached_chapters: list[dict[str, Any]] = []
    total_duration_ms = 0
    raw_chapters = manifest.get("chapters")
    if isinstance(raw_chapters, dict):
        for key in sorted(raw_chapters.keys(), key=lambda k: int(k) if str(k).isdigit() else 0):
            entry = raw_chapters[key]
            if not isinstance(entry, dict):
                continue
            fname = str(entry.get("file") or "")
            file_exists = bool(fname) and (audio_dir / fname).is_file()
            dur = int(entry.get("duration_ms") or 0)
            if file_exists:
                total_duration_ms += dur
            cached_chapters.append(
                {
                    "index": int(key) if str(key).isdigit() else key,
                    "title": str(entry.get("title") or ""),
                    "duration_ms": dur,
                    "file": fname,
                    "exists": file_exists,
                }
            )

    work_m4b = work_book_dir / f"{valid_slug}.m4b"
    lib_m4b = root_path / "library" / f"{valid_slug}.m4b"
    active_m4b = lib_m4b if lib_m4b.is_file() else (work_m4b if work_m4b.is_file() else None)
    mp3_zip = work_book_dir / f"{valid_slug}_mp3.zip"

    return {
        "slug": valid_slug,
        "ffmpeg_available": bool(find_ffmpeg()),
        "ffprobe_available": bool(find_ffprobe()),
        "manifest_exists": manifest_exists,
        "backend": str(manifest.get("backend") or ""),
        "voice": str(manifest.get("voice") or ""),
        "rate": str(manifest.get("rate") or "+0%"),
        "total_chapters": total_chapters,
        "cached_chapters": sum(1 for item in cached_chapters if item["exists"]),
        "total_duration_ms": total_duration_ms,
        "has_m4b": active_m4b is not None,
        "m4b_path": str(work_m4b) if work_m4b.is_file() else None,
        "library_m4b_path": str(lib_m4b) if lib_m4b.is_file() else None,
        "m4b_size_bytes": active_m4b.stat().st_size if active_m4b is not None else 0,
        "has_mp3_zip": mp3_zip.is_file(),
        "mp3_zip_path": str(mp3_zip) if mp3_zip.is_file() else None,
        "mp3_zip_size_bytes": mp3_zip.stat().st_size if mp3_zip.is_file() else 0,
        "chapters": cached_chapters,
    }


def build_parser() -> argparse.ArgumentParser:
    """Create and return the CLI argument parser for `src/audiobook.py`."""
    parser = argparse.ArgumentParser(
        description="Export translated LoreLock chapters into MP3 ZIP and chaptered M4B audiobooks."
    )
    parser.add_argument(
        "--slug",
        type=str,
        default="",
        help="Book slug under work/<slug>/ (required unless --list-backends is set).",
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=Path("."),
        help="Workspace root directory (default: current directory).",
    )
    parser.add_argument(
        "--backend",
        type=str,
        choices=sorted(BACKEND_SPECS),
        default="edge",
        help="TTS backend (default: edge).",
    )
    parser.add_argument(
        "--voice",
        type=str,
        default=None,
        help="Voice identifier for the selected TTS backend.",
    )
    parser.add_argument(
        "--model",
        type=str,
        default=None,
        help="Optional TTS model override (openai / gemini).",
    )
    parser.add_argument(
        "--format",
        dest="fmt",
        type=str,
        choices=list(VALID_FORMATS),
        default="both",
        help="Output package format: m4b, mp3_zip, or both (default: both).",
    )
    parser.add_argument(
        "--chapters",
        type=str,
        default="all",
        help="Chapter selection ('all' or range/list like '1-5,10').",
    )
    parser.add_argument(
        "--rate",
        type=str,
        default="+0%",
        help="Speech rate adjustment such as '+10%%' or '-5%%' (default: '+0%%').",
    )
    parser.add_argument(
        "--bitrate",
        type=str,
        default="96k",
        help="AAC audio bitrate for M4B output (default: '96k').",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Re-synthesize chapters even when matching cached MP3s exist.",
    )
    parser.add_argument(
        "--multi-voice",
        action="store_true",
        help="Enable multi-voice character casting using Story Bible and dialogue attribution.",
    )
    parser.add_argument(
        "--llm-dialogue-tagger",
        action="store_true",
        help="Refine multi-voice dialogue speaker attribution with a fast LLM pass.",
    )
    parser.add_argument(
        "--tagger-provider",
        type=str,
        default="anthropic",
        help="LLM provider for dialogue tagging (anthropic, gemini, deepseek, local).",
    )
    parser.add_argument(
        "--tagger-model",
        type=str,
        default=None,
        help="Optional LLM model override for dialogue tagging.",
    )
    parser.add_argument(
        "--ambient-audio",
        type=Path,
        default=None,
        help="Optional looping ambient background audio file to mix beneath chapters.",
    )
    parser.add_argument(
        "--ambient-volume",
        type=float,
        default=0.12,
        help="Ambient audio volume multiplier (default: 0.12).",
    )
    parser.add_argument(
        "--intro-chime",
        action="store_true",
        help="Prepend a gentle 0.35s 528Hz chapter intro chime via FFmpeg.",
    )
    parser.add_argument(
        "--no-loudnorm",
        action="store_true",
        help="Disable FFmpeg EBU R128 loudness normalization (loudnorm) during mastering.",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=1,
        help="Number of concurrent chapter synthesis workers (1-8, default: 1).",
    )
    parser.add_argument(
        "--list-backends",
        action="store_true",
        help="Print available TTS backends, voices, and FFmpeg status as JSON and exit.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for Neural Audiobook Export."""
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.list_backends:
        print(json.dumps(list_backends(), ensure_ascii=False, indent=2), flush=True)
        return 0

    if not args.slug.strip():
        parser.error("--slug is required unless --list-backends is specified.")

    try:
        from dotenv import load_dotenv

        load_dotenv(dotenv_path=Path(args.root) / ".env", override=False)
    except Exception:
        pass
    try:
        secret_store.load_secrets_into_env(app_paths.get_data_dir(), override=False)
    except Exception:
        pass

    result = export_audiobook(
        root_dir=args.root,
        slug=args.slug.strip(),
        backend=args.backend,
        voice=args.voice,
        model=args.model,
        fmt=args.fmt,
        chapters_spec=args.chapters,
        rate=args.rate,
        bitrate=args.bitrate,
        force=args.force,
        multi_voice=args.multi_voice,
        llm_dialogue_tagger=args.llm_dialogue_tagger,
        tagger_provider=args.tagger_provider,
        tagger_model=args.tagger_model,
        ambient_audio=args.ambient_audio,
        ambient_volume=args.ambient_volume,
        intro_chime=args.intro_chime,
        loudnorm=not args.no_loudnorm,
        workers=args.workers,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
