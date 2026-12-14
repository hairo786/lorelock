"""Bundle vs. user-data path resolution and frozen subprocess helpers for LoreLock Studio."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

_CALQUES_FILES: tuple[str, ...] = ("calques.json", "calques_ja.json", "calques_ko.json")


def is_frozen() -> bool:
    """Return True when running inside a PyInstaller/frozen executable bundle."""
    return bool(getattr(sys, "frozen", False))


def get_bundle_dir() -> Path:
    """Return the read-only bundle directory containing code and static assets."""
    if is_frozen():
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            return Path(meipass).resolve()
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def get_data_dir() -> Path:
    """Return the writable user-data directory (`%LOCALAPPDATA%\\LoreLock` when frozen)."""
    override = os.environ.get("LORELOCK_DATA_DIR", "").strip()
    if override:
        return Path(override).expanduser().resolve()

    if is_frozen():
        if os.name == "nt":
            base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
            return (base / "LoreLock").resolve()
        if sys.platform == "darwin":
            return (Path.home() / "Library" / "Application Support" / "LoreLock").resolve()
        xdg = os.environ.get("XDG_DATA_HOME", "").strip()
        base = Path(xdg).expanduser() if xdg else (Path.home() / ".local" / "share")
        return (base / "LoreLock").resolve()

    return get_bundle_dir()


def get_src_dir(root_dir: Path | str | None = None) -> Path:
    """Return `src/` from `root_dir` if present, otherwise from the bundled application."""
    if root_dir is not None:
        candidate = Path(root_dir).resolve() / "src"
        if candidate.is_dir():
            return candidate
    return (get_bundle_dir() / "src").resolve()


def get_web_dir(root_dir: Path | str | None = None) -> Path:
    """Return `web/` from `root_dir` if `index.html` exists there, otherwise from bundle."""
    if root_dir is not None:
        candidate = Path(root_dir).resolve() / "web"
        if (candidate / "index.html").is_file():
            return candidate
    return (get_bundle_dir() / "web").resolve()


def ensure_data_dir(
    data_dir: Path | str | None = None,
    bundle_dir: Path | str | None = None,
) -> Path:
    """Create standard workspace directories and starter dictionaries in `data_dir`."""
    target = Path(data_dir).resolve() if data_dir is not None else get_data_dir()
    bundle = Path(bundle_dir).resolve() if bundle_dir is not None else get_bundle_dir()

    target.mkdir(parents=True, exist_ok=True)
    (target / "raw").mkdir(parents=True, exist_ok=True)
    (target / "raw" / "_inbox").mkdir(parents=True, exist_ok=True)
    (target / "work").mkdir(parents=True, exist_ok=True)
    (target / "library").mkdir(parents=True, exist_ok=True)

    catalog_path = target / "catalog.json"
    if not catalog_path.exists():
        catalog_path.write_text("[]\n", encoding="utf-8")

    for filename in _CALQUES_FILES:
        dest = target / filename
        src = bundle / filename
        if not dest.is_file() and src.is_file():
            shutil.copy2(src, dest)

    return target


def resolve_calques_file(
    filename: str,
    data_dir: Path | str | None = None,
) -> Path:
    """Return user-overridden calques file if present, otherwise bundled calques file."""
    target_dir = Path(data_dir).resolve() if data_dir is not None else get_data_dir()
    candidate = target_dir / filename
    if candidate.is_file():
        return candidate
    return (get_bundle_dir() / filename).resolve()


def build_python_script_cmd(
    script_name: str,
    args: list[str] | tuple[str, ...] = (),
    *,
    src_dir: Path | str | None = None,
) -> list[str]:
    """Build subprocess argv for running a pipeline script in source or frozen mode."""
    name = Path(script_name).name
    str_args = [str(a) for a in args]
    if is_frozen():
        return [sys.executable, "--internal-script", name, *str_args]
    base_src = Path(src_dir).resolve() if src_dir is not None else get_src_dir()
    return [sys.executable, str(base_src / name), *str_args]


def build_cli_cmd(cli_args: list[str] | tuple[str, ...] = ()) -> list[str]:
    """Build subprocess argv for running the unified LoreLock CLI in source or frozen mode."""
    str_args = [str(a) for a in cli_args]
    if is_frozen():
        return [sys.executable, "--internal-cli", *str_args]
    return [sys.executable, "-m", "src.cli", *str_args]


def subprocess_no_window_kwargs() -> dict[str, Any]:
    """Return kwargs suppressing Windows console popups for child processes."""
    if os.name != "nt":
        return {}
    kwargs: dict[str, Any] = {}
    if hasattr(subprocess, "CREATE_NO_WINDOW"):
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    startupinfo_cls = getattr(subprocess, "STARTUPINFO", None)
    startf_use_show = getattr(subprocess, "STARTF_USESHOWWINDOW", None)
    sw_hide = getattr(subprocess, "SW_HIDE", None)
    if startupinfo_cls is not None and startf_use_show is not None and sw_hide is not None:
        si = startupinfo_cls()
        si.dwFlags |= startf_use_show
        si.wShowWindow = sw_hide
        kwargs["startupinfo"] = si
    return kwargs


def replace_file_with_retry(
    src: Path | str,
    dst: Path | str,
    *,
    attempts: int = 10,
    base_delay: float = 0.05,
) -> None:
    """Replace `dst` with `src`, retrying transient Windows sharing/AV locks (`WinError 5`/`32`)."""
    total = max(1, int(attempts))
    for attempt in range(total):
        try:
            os.replace(src, dst)
            return
        except OSError as exc:
            winerr = getattr(exc, "winerror", None)
            transient = isinstance(exc, PermissionError) or winerr in (5, 32, 33)
            if transient and attempt + 1 < total:
                time.sleep(min(0.4, float(base_delay) * (attempt + 1)))
                continue
            raise
