"""Encrypted API key storage (Windows DPAPI vault), `.env` migration, and log redaction."""

from __future__ import annotations

import base64
import ctypes
import json
import os
import re
import threading
import uuid
from collections.abc import Iterable
from ctypes import wintypes
from pathlib import Path
from typing import Any

try:
    from dotenv import dotenv_values
except ImportError:
    dotenv_values = None  # type: ignore[assignment]

VAULT_FILENAME = "_secrets.vault.json"
API_SECRET_KEYS: tuple[str, ...] = (
    "GEMINI_API_KEY",
    "ANTHROPIC_API_KEY",
    "DEEPSEEK_API_KEY",
    "OPENROUTER_API_KEY",
    "OPENAI_API_KEY",
    "LOCAL_API_KEY",
    "ELEVENLABS_API_KEY",
    "CUSTOM_TTS_API_KEY",
)
_API_SECRET_KEY_SET: frozenset[str] = frozenset(API_SECRET_KEYS)
_DPAPI_ENTROPY = b"LoreLockStudio.SecretVault.v1"
_CRYPTPROTECT_UI_FORBIDDEN = 0x01
_ENV_LINE_RE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$")

_VAULT_LOCK = threading.RLock()


class _DataBlob(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_char)),
    ]


def _make_blob(data: bytes) -> tuple[_DataBlob, Any]:
    """Create a Windows DATA_BLOB backed by a mutable buffer kept alive by the caller."""
    if not data:
        return _DataBlob(0, None), None
    buf = ctypes.create_string_buffer(data, len(data))
    blob = _DataBlob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    return blob, buf


def _dpapi_encrypt(plaintext: bytes) -> str:
    """Encrypt bytes using the current Windows user's DPAPI key and return base64 text."""
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32

    crypt32.CryptProtectData.argtypes = [
        ctypes.POINTER(_DataBlob),
        wintypes.LPCWSTR,
        ctypes.POINTER(_DataBlob),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_DataBlob),
    ]
    crypt32.CryptProtectData.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p

    in_blob, _in_buf = _make_blob(plaintext)
    ent_blob, _ent_buf = _make_blob(_DPAPI_ENTROPY)
    out_blob = _DataBlob()

    ok = crypt32.CryptProtectData(
        ctypes.byref(in_blob),
        "LoreLockStudio",
        ctypes.byref(ent_blob),
        None,
        None,
        _CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out_blob),
    )
    if not ok:
        raise ctypes.WinError()
    try:
        encrypted = ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        if out_blob.pbData:
            kernel32.LocalFree(out_blob.pbData)
    return base64.b64encode(encrypted).decode("ascii")


def _dpapi_decrypt(token_b64: str) -> bytes:
    """Decrypt a base64 Windows DPAPI payload protected for the current Windows user."""
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32

    crypt32.CryptUnprotectData.argtypes = [
        ctypes.POINTER(_DataBlob),
        ctypes.c_void_p,
        ctypes.POINTER(_DataBlob),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_DataBlob),
    ]
    crypt32.CryptUnprotectData.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p

    raw = base64.b64decode(token_b64.encode("ascii"))
    in_blob, _in_buf = _make_blob(raw)
    ent_blob, _ent_buf = _make_blob(_DPAPI_ENTROPY)
    out_blob = _DataBlob()

    ok = crypt32.CryptUnprotectData(
        ctypes.byref(in_blob),
        None,
        ctypes.byref(ent_blob),
        None,
        None,
        _CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out_blob),
    )
    if not ok:
        raise ctypes.WinError()
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        if out_blob.pbData:
            kernel32.LocalFree(out_blob.pbData)


def vault_path_for(root_dir: Path | str) -> Path:
    """Return `<root_dir>/work/_secrets.vault.json`."""
    return Path(root_dir).resolve() / "work" / VAULT_FILENAME


def get_backend_name() -> str:
    """Return the active secret storage backend identifier."""
    return "windows_dpapi" if os.name == "nt" else "file_0600"


def is_encrypted_backend() -> bool:
    """Return True when secrets are encrypted at rest with OS-level cryptography."""
    return os.name == "nt"


def _atomic_write_text_no_backup(path: Path, content: str, *, mode: int | None = None) -> None:
    """Atomically write UTF-8 text without creating any `.bak` copy."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp.{uuid.uuid4().hex[:8]}")
    if mode is not None and os.name != "nt":
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(content)
        except BaseException:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            raise
    else:
        tmp.write_text(content, encoding="utf-8")
    os.replace(tmp, path)
    if mode is not None and os.name != "nt":
        try:
            os.chmod(path, mode)
        except OSError:
            pass


def _read_vault_unlocked(root_dir: Path) -> dict[str, str]:
    """Read and decrypt API secrets from `work/_secrets.vault.json`."""
    vpath = vault_path_for(root_dir)
    if not vpath.is_file():
        return {}
    try:
        doc = json.loads(vpath.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(doc, dict):
        return {}

    backend = str(doc.get("backend") or "")
    payload_b64 = doc.get("payload")
    if not isinstance(payload_b64, str) or not payload_b64.strip():
        return {}

    try:
        if backend == "windows_dpapi":
            if os.name != "nt":
                return {}
            raw_bytes = _dpapi_decrypt(payload_b64)
        elif backend == "file_0600":
            raw_bytes = base64.b64decode(payload_b64.encode("ascii"))
        else:
            return {}
        parsed = json.loads(raw_bytes.decode("utf-8"))
    except Exception:
        return {}

    if not isinstance(parsed, dict):
        return {}
    out: dict[str, str] = {}
    for key in API_SECRET_KEYS:
        val = parsed.get(key)
        if isinstance(val, str) and val.strip():
            out[key] = val.strip()
    return out


def _write_vault_unlocked(root_dir: Path, secrets_map: dict[str, str]) -> None:
    """Encrypt and atomically write API secrets to `work/_secrets.vault.json`."""
    clean: dict[str, str] = {
        k: v.strip()
        for k, v in secrets_map.items()
        if k in _API_SECRET_KEY_SET and isinstance(v, str) and v.strip()
    }
    raw_json = json.dumps(clean, ensure_ascii=False, sort_keys=True).encode("utf-8")
    backend = get_backend_name()
    if backend == "windows_dpapi":
        payload_b64 = _dpapi_encrypt(raw_json)
    else:
        payload_b64 = base64.b64encode(raw_json).decode("ascii")

    envelope = {
        "version": 1,
        "backend": backend,
        "payload": payload_b64,
    }
    _atomic_write_text_no_backup(
        vault_path_for(root_dir),
        json.dumps(envelope, indent=2) + "\n",
        mode=0o600,
    )


def _parse_env_file_raw(env_path: Path) -> dict[str, str]:
    """Read key=value pairs from `.env` using python-dotenv or a simple line parser."""
    if not env_path.is_file():
        return {}
    if dotenv_values is not None:
        try:
            vals = dotenv_values(env_path)
            return {
                str(k): str(v)
                for k, v in (vals or {}).items()
                if k and v is not None
            }
        except Exception:
            pass
    parsed: dict[str, str] = {}
    try:
        for line in env_path.read_text(encoding="utf-8").splitlines():
            m = _ENV_LINE_RE.match(line)
            if not m:
                continue
            key = m.group(1).strip()
            raw_val = m.group(2).strip()
            if len(raw_val) >= 2 and raw_val[0] == raw_val[-1] and raw_val[0] in ('"', "'"):
                raw_val = raw_val[1:-1]
            parsed[key] = raw_val
    except OSError:
        pass
    return parsed


def _scrub_secrets_from_env_files_unlocked(
    root_dir: Path, keys_to_scrub: Iterable[str] = API_SECRET_KEYS
) -> None:
    """Remove secret keys from `.env` while keeping comments/non-secrets, and remove `.env.bak`."""
    scrub_set = {k for k in keys_to_scrub if k in _API_SECRET_KEY_SET}
    env_path = root_dir / ".env"
    bak_path = root_dir / ".env.bak"

    if env_path.is_file() and scrub_set:
        try:
            lines = env_path.read_text(encoding="utf-8").splitlines()
        except OSError:
            lines = []
        kept: list[str] = []
        removed_any = False
        for line in lines:
            m = _ENV_LINE_RE.match(line)
            if m and m.group(1).strip() in scrub_set:
                removed_any = True
                continue
            kept.append(line)
        if removed_any:
            content = "\n".join(kept).rstrip("\n")
            new_text = f"{content}\n" if content else ""
            _atomic_write_text_no_backup(env_path, new_text)

    if bak_path.is_file():
        try:
            bak_path.unlink()
        except OSError:
            pass


def migrate_plaintext_env_secrets(root_dir: Path | str) -> int:
    """Move plaintext API keys from `<root_dir>/.env` into the encrypted vault and scrub `.env`."""
    root = Path(root_dir).resolve()
    env_path = root / ".env"
    with _VAULT_LOCK:
        env_vals = _parse_env_file_raw(env_path)
        vault = _read_vault_unlocked(root)
        migrated = 0
        changed = False
        for key in API_SECRET_KEYS:
            val = str(env_vals.get(key) or "").strip()
            if val:
                if not vault.get(key):
                    vault[key] = val
                    changed = True
                migrated += 1
        if changed:
            _write_vault_unlocked(root, vault)
        _scrub_secrets_from_env_files_unlocked(root, API_SECRET_KEYS)
        return migrated


def load_secrets(root_dir: Path | str, *, auto_migrate: bool = True) -> dict[str, str]:
    """Return decrypted API keys for `root_dir`, migrating plaintext `.env` keys first if enabled."""
    root = Path(root_dir).resolve()
    with _VAULT_LOCK:
        if auto_migrate:
            migrate_plaintext_env_secrets(root)
        return _read_vault_unlocked(root)


def set_secrets(root_dir: Path | str, updates: dict[str, str | None]) -> dict[str, str]:
    """Encrypt and store updated API keys in the vault and ensure `.env` has no plaintext copy."""
    root = Path(root_dir).resolve()
    with _VAULT_LOCK:
        migrate_plaintext_env_secrets(root)
        vault = _read_vault_unlocked(root)
        for key, raw_val in updates.items():
            if key not in _API_SECRET_KEY_SET:
                continue
            val = "" if raw_val is None else str(raw_val).strip()
            if val:
                vault[key] = val
            else:
                vault.pop(key, None)
        _write_vault_unlocked(root, vault)
        _scrub_secrets_from_env_files_unlocked(root, API_SECRET_KEYS)
        return dict(vault)


def delete_secret(root_dir: Path | str, env_key: str) -> bool:
    """Delete one API secret key from the vault and `.env`; return True if it existed."""
    if env_key not in _API_SECRET_KEY_SET:
        return False
    root = Path(root_dir).resolve()
    with _VAULT_LOCK:
        migrate_plaintext_env_secrets(root)
        vault = _read_vault_unlocked(root)
        existed = env_key in vault
        if existed:
            vault.pop(env_key, None)
            _write_vault_unlocked(root, vault)
        _scrub_secrets_from_env_files_unlocked(root, (env_key,))
        return existed


def load_secrets_into_env(root_dir: Path | str, *, override: bool = False) -> dict[str, str]:
    """Load decrypted API secrets into `os.environ` (skipping non-empty env vars unless `override`)."""
    secrets = load_secrets(root_dir, auto_migrate=True)
    for key, val in secrets.items():
        if override or not os.environ.get(key, "").strip():
            os.environ[key] = val
    return secrets


def redact_secrets(text: str, secrets: Iterable[str]) -> str:
    """Replace any non-empty secret string (length >= 8) in `text` with `[REDACTED]`."""
    if not text:
        return text
    unique = sorted(
        {str(s).strip() for s in secrets if s and len(str(s).strip()) >= 8},
        key=len,
        reverse=True,
    )
    out = text
    for secret in unique:
        if secret in out:
            out = out.replace(secret, "[REDACTED]")
    return out
