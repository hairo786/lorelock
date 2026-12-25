"""Unified CLI entrypoint for LoreLock Studio (`python -m src.cli <subcommand>`)."""

from __future__ import annotations

import argparse
import importlib
import importlib.metadata
import importlib.util
import inspect
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path
from typing import Any

_BOOT_BUNDLE_DIR = Path(
    getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent)
).resolve()
_BOOT_SRC_DIR = (
    _BOOT_BUNDLE_DIR / "src"
    if (_BOOT_BUNDLE_DIR / "src").is_dir()
    else Path(__file__).resolve().parent
)

if str(_BOOT_BUNDLE_DIR) not in sys.path:
    sys.path.insert(0, str(_BOOT_BUNDLE_DIR))
if str(_BOOT_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_BOOT_SRC_DIR))

import app_paths

BUNDLE_ROOT = app_paths.get_bundle_dir()
REPO_ROOT = app_paths.get_data_dir()
SRC_DIR = app_paths.get_src_dir()

try:
    from dotenv import load_dotenv
except ImportError:
    load_dotenv = None

import lang_profiles
import llm_client
import secret_store

SCRIPT_MAP: dict[str, str] = {
    "ingest": "01_ingest.py",
    "bible": "02_story_bible.py",
    "translate": "03_translate.py",
    "audit": "05_audit.py",
    "factory": "06_factory.py",
}

COVER_THEMES = (
    "auto",
    "xianxia",
    "urban",
    "horror",
    "romance",
    "scifi",
    "historical",
    "obsidian",
)

EXPORT_FORMATS = (
    "epub",
    "html",
    "bilingual_html",
    "bilingual_md",
    "bilingual_epub",
    "read_along_epub",
    "anki",
    "all",
)
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")

HANZI_RE = re.compile(r"[\u4e00-\u9fff]")


def _load_env() -> None:
    """Load `.env` and encrypted API secrets from the data directory."""
    env_path = REPO_ROOT / ".env"
    if load_dotenv is not None and env_path.is_file():
        load_dotenv(dotenv_path=env_path, override=False)
    secret_store.load_secrets_into_env(REPO_ROOT, override=False)


def _utf8_env() -> dict[str, str]:
    """Return a subprocess environment with UTF-8 encoding forced."""
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _load_catalog(catalog_path: Path) -> list[dict[str, str]]:
    """Load catalog.json using 06_factory.load_catalog."""
    factory_mod = importlib.import_module("06_factory")
    return factory_mod.load_catalog(catalog_path)


def _save_catalog(catalog_path: Path, entries: list[dict[str, str]]) -> None:
    """Atomically save catalog.json with UTF-8 encoding."""
    catalog_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = catalog_path.with_name(
        f"{catalog_path.name}.tmp.{os.getpid()}.{threading.get_ident()}"
    )
    content = json.dumps(entries, ensure_ascii=False, indent=2) + "\n"
    try:
        with tmp_path.open("wb") as fh:
            fh.write(content.encode("utf-8"))
            fh.flush()
            os.fsync(fh.fileno())
        app_paths.replace_file_with_retry(tmp_path, catalog_path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def _lookup_book_meta(slug: str, catalog_path: Path, state_file: Path) -> dict[str, str]:
    """Resolve book metadata from catalog.json and work/factory_state.json."""
    for entry in _load_catalog(catalog_path):
        if entry.get("slug") == slug:
            return entry

    if state_file.is_file():
        try:
            state = json.loads(state_file.read_text(encoding="utf-8"))
            rec = state.get("books", {}).get(slug, {})
            meta = rec.get("meta")
            if isinstance(meta, dict) and meta:
                return {
                    "slug": slug,
                    "zh_title": str(meta.get("zh_title") or slug),
                    "en_title": str(meta.get("en_title") or slug),
                    "author": str(meta.get("author") or "Unknown"),
                    "genre": str(meta.get("genre") or "Unknown"),
                    "book_id": str(meta.get("book_id") or ""),
                }
        except (OSError, json.JSONDecodeError):
            pass

    return {
        "slug": slug,
        "zh_title": slug,
        "en_title": slug,
        "author": "Unknown",
        "genre": "Unknown",
        "book_id": "",
    }


def _call_adaptive(fn: Any, candidates: dict[str, Any]) -> Any:
    """Invoke a callable by matching its accepted parameter names from candidates."""
    sig = inspect.signature(fn)
    accepts_varkw = any(
        p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
    )
    if accepts_varkw:
        return fn(**candidates)
    kwargs = {
        pname: candidates[pname]
        for pname in sig.parameters
        if pname in candidates
    }
    return fn(**kwargs)


def _mask_secret(value: str | None) -> str:
    """Mask an API key for diagnostic output without revealing secrets."""
    if not value or not value.strip() or value.strip() == "your_key_here":
        return "MISSING"
    cleaned = value.strip()
    if len(cleaned) <= 8:
        return "SET (****)"
    return f"SET ({cleaned[:4]}...{cleaned[-4:]})"


def _print_table(headers: list[str], rows: list[list[str]]) -> None:
    """Print a clean plain-text table aligned to column widths."""
    widths = [len(h) for h in headers]
    for row in rows:
        for idx, cell in enumerate(row):
            widths[idx] = max(widths[idx], len(cell))

    def _fmt(cells: list[str]) -> str:
        return " | ".join(cell.ljust(widths[i]) for i, cell in enumerate(cells))

    sep = "-+-".join("-" * w for w in widths)
    print(_fmt(headers))
    print(sep)
    for row in rows:
        print(_fmt(row))


def _get_lan_ip() -> str:
    """Resolve the local LAN IPv4 address using server.opds or a fallback socket lookup."""
    try:
        opds_mod = importlib.import_module("server.opds")
        fn = getattr(opds_mod, "get_lan_ip", None)
        if callable(fn):
            return str(fn())
    except Exception:
        pass
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("8.8.8.8", 80))
            return sock.getsockname()[0]
    except OSError:
        return "127.0.0.1"


def _find_app_browser_executable() -> str | None:
    """Locate Microsoft Edge or Google Chrome for `--app=` standalone desktop window mode."""
    for name in ("msedge", "msedge.exe", "chrome", "chrome.exe", "google-chrome", "chromium"):
        found = shutil.which(name)
        if found:
            return found

    candidates = [
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
        / "Microsoft"
        / "Edge"
        / "Application"
        / "msedge.exe",
        Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
        / "Microsoft"
        / "Edge"
        / "Application"
        / "msedge.exe",
        Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
        / "Google"
        / "Chrome"
        / "Application"
        / "chrome.exe",
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
        / "Google"
        / "Chrome"
        / "Application"
        / "chrome.exe",
        Path(os.environ.get("LOCALAPPDATA", ""))
        / "Google"
        / "Chrome"
        / "Application"
        / "chrome.exe",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return None


def _ensure_stdio_for_windowless() -> None:
    """Redirect None stdout/stderr (e.g. Windows pythonw.exe) to a log file safely."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    log_path = REPO_ROOT / "work" / "_desktop_app.log"
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        fh = log_path.open("a", encoding="utf-8", buffering=1)
    except OSError:
        fh = open(os.devnull, "w", encoding="utf-8")
    if sys.stdout is None:
        sys.stdout = fh
    if sys.stderr is None:
        sys.stderr = fh


def _is_server_already_running(url: str, timeout: float = 0.6) -> bool:
    """Return True if a LoreLock server at `url` already responds HTTP 200 on `/api/health`."""
    health_url = f"{url.rstrip('/')}/api/health"
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(health_url, timeout=timeout) as resp:
            return int(getattr(resp, "status", 0)) == 200
    except Exception:
        return False


def _launch_browser_url(url: str, *, app_mode: bool = False) -> None:
    """Open `url` in standalone app window mode (Edge/Chrome) or default web browser."""
    if app_mode:
        exe = _find_app_browser_executable()
        if exe:
            try:
                subprocess.Popen([exe, f"--app={url}"])
                return
            except OSError:
                pass
    webbrowser.open(url)


def _cmd_serve(args: argparse.Namespace) -> int:
    """Launch the LoreLock Studio local web server."""
    _ensure_stdio_for_windowless()
    app_paths.ensure_data_dir(REPO_ROOT, BUNDLE_ROOT)

    bind_host = "0.0.0.0" if getattr(args, "lan", False) else args.host
    require_auth = bool(getattr(args, "require_auth", False))
    bind_norm = str(bind_host or "").strip().lower().strip("[]")
    lan_mode = bool(getattr(args, "lan", False)) or bind_norm not in ("127.0.0.1", "localhost", "::1")
    use_tls = bool(getattr(args, "tls", False))
    app_mode = bool(getattr(args, "app", False))

    if (args.open or app_mode) and not lan_mode and not use_tls:
        browse_host = "127.0.0.1" if bind_host in ("0.0.0.0", "::", "") else bind_host
        probe_url = f"http://{browse_host}:{args.port}"
        if _is_server_already_running(probe_url):
            _launch_browser_url(probe_url, app_mode=app_mode)
            return 0

    server_mod = None
    last_exc: Exception | None = None
    for mod_name in ("server.app", "src.server.app"):
        try:
            server_mod = importlib.import_module(mod_name)
            break
        except ModuleNotFoundError as exc:
            last_exc = exc
    if server_mod is None:
        print(
            f"FAIL: Could not import server.app ({last_exc}). "
            "Ensure the web server package is present under src/server/.",
            file=sys.stderr,
        )
        return 1

    server_cls = getattr(server_mod, "LoreLockServer", None)
    if server_cls is None:
        print("FAIL: src.server.app.LoreLockServer was not found.", file=sys.stderr)
        return 1

    server = _call_adaptive(
        server_cls,
        {
            "root_dir": REPO_ROOT,
            "host": bind_host,
            "port": args.port,
            "require_auth": require_auth,
            "lan_mode": lan_mode,
            "tls": use_tls,
            "tls_cert": getattr(args, "tls_cert", None),
            "tls_key": getattr(args, "tls_key", None),
            "trust_proxy": bool(getattr(args, "trust_proxy", False)),
            "rate_limit_rpm": int(getattr(args, "rate_limit_rpm", 0) or 0),
            "repo_root": REPO_ROOT,
            "root": REPO_ROOT,
            "base_dir": REPO_ROOT,
            "workspace": REPO_ROOT,
        },
    )

    scheme = str(getattr(server, "scheme", "https" if use_tls else "http"))
    actual_port = int(getattr(server, "port", args.port))
    browse_host = "127.0.0.1" if bind_host in ("0.0.0.0", "::", "") else bind_host
    url = f"{scheme}://{browse_host}:{actual_port}"
    print(f"LoreLock Studio running at {url}")
    if lan_mode:
        lan_ip = _get_lan_ip()
        print(f"LAN URL        : {scheme}://{lan_ip}:{actual_port}")
        print(f"OPDS Catalog   : {scheme}://{lan_ip}:{actual_port}/opds")
        auth_obj = getattr(server, "auth", None)
        auth_active = bool(auth_obj.is_enabled()) if auth_obj and hasattr(auth_obj, "is_enabled") else require_auth
        if not auth_active and not bool(getattr(args, "allow_insecure_lan", False)):
            print(
                "FAIL: Refusing to expose LoreLock Studio on LAN without authentication. "
                "Run 'auth init' or pass '--require-auth' (or pass '--allow-insecure-lan' to override).",
                file=sys.stderr,
            )
            if hasattr(server, "shutdown"):
                server.shutdown()
            if hasattr(server, "server_close"):
                server.server_close()
            return 2
        if not auth_active:
            print(
                "Security Warning: LAN mode is running WITHOUT authentication (--allow-insecure-lan)."
            )
    print("Press Ctrl+C to stop.")

    timer: threading.Timer | None = None
    tray_icon: Any = None
    app_mode = bool(getattr(args, "app", False))
    if app_mode and os.name == "nt":
        try:
            tray_mod = None
            for mod_name in ("windows_tray", "src.windows_tray"):
                try:
                    tray_mod = importlib.import_module(mod_name)
                    break
                except ModuleNotFoundError:
                    pass
            if tray_mod is not None and tray_mod.is_supported():
                icon_candidate = BUNDLE_ROOT / "web" / "icon.ico"
                if not icon_candidate.is_file():
                    icon_candidate = REPO_ROOT / "web" / "icon.ico"

                def _tray_open_folder() -> None:
                    lib_dir = REPO_ROOT / "library"
                    lib_dir.mkdir(parents=True, exist_ok=True)
                    startfile = getattr(os, "startfile", None)
                    if callable(startfile):
                        startfile(str(lib_dir))

                def _tray_quit() -> None:
                    threading.Thread(
                        target=lambda: server.shutdown() if hasattr(server, "shutdown") else None,
                        daemon=True,
                    ).start()

                tray_icon = tray_mod.WindowsTrayIcon(
                    url=url,
                    icon_path=icon_candidate if icon_candidate.is_file() else None,
                    on_open=lambda: _launch_browser_url(url, app_mode=True),
                    on_open_folder=_tray_open_folder,
                    on_quit=_tray_quit,
                )
                tray_icon.start()
        except Exception:
            tray_icon = None

    if args.open or app_mode:
        timer = threading.Timer(
            0.4, lambda: _launch_browser_url(url, app_mode=app_mode)
        )
        timer.daemon = True
        timer.start()

    try:
        if hasattr(server, "serve_forever"):
            server.serve_forever()
        elif hasattr(server, "run"):
            server.run()
        elif hasattr(server, "start"):
            server.start()
        else:
            print(
                "FAIL: LoreLockServer has no serve_forever/run/start method.",
                file=sys.stderr,
            )
            return 1
    except KeyboardInterrupt:
        print("\nLoreLock Studio stopped cleanly.")
    finally:
        if timer is not None:
            timer.cancel()
        if tray_icon is not None and hasattr(tray_icon, "stop"):
            try:
                tray_icon.stop()
            except Exception:
                pass
        for close_name in ("shutdown", "server_close", "close", "stop"):
            close_fn = getattr(server, close_name, None)
            if callable(close_fn):
                try:
                    close_fn()
                except Exception:
                    pass
    return 0


def _cmd_doctor(_args: argparse.Namespace) -> int:
    """Run pure-Python environment and workspace diagnostic checks."""
    _load_env()
    print("=== LoreLock Studio Doctor ===")

    py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    py_ok = sys.version_info >= (3, 11)
    print(f"Python version : {py_ver} ({'OK' if py_ok else 'FAIL: requires >= 3.11'})")
    print(f"Interpreter    : {sys.executable}")

    venv_dir = REPO_ROOT / ".venv"
    venv_py = venv_dir / "Scripts" / "python.exe"
    in_venv = str(venv_dir).lower() in str(Path(sys.executable).resolve()).lower()
    print(
        f".venv          : {'OK' if venv_py.is_file() else 'MISSING'} "
        f"(active={'yes' if in_venv else 'no'})"
    )

    required_pkgs = [
        ("google-genai", "google.genai"),
        ("pydantic", "pydantic"),
        ("python-dotenv", "dotenv"),
        ("openai", "openai"),
        ("anthropic", "anthropic"),
        ("beautifulsoup4", "bs4"),
        ("requests", "requests"),
        ("pypdf", "pypdf"),
        ("defusedxml", "defusedxml"),
        ("cryptography", "cryptography"),
        ("edge-tts", "edge_tts"),
    ]
    missing_pkgs: list[str] = []
    print("\nPackages:")
    for dist_name, mod_name in required_pkgs:
        spec = importlib.util.find_spec(mod_name)
        if spec is None:
            missing_pkgs.append(dist_name)
            print(f"  - {dist_name:<15}: MISSING")
        else:
            try:
                ver = importlib.metadata.version(dist_name)
            except importlib.metadata.PackageNotFoundError:
                ver = "installed"
            print(f"  - {dist_name:<15}: OK ({ver})")

    pil_spec = importlib.util.find_spec("PIL")
    print(f"  - {'Pillow (rec)':<15}: {'OK' if pil_spec is not None else 'not installed'}")
    ffmpeg_path = shutil.which("ffmpeg")
    if not ffmpeg_path:
        try:
            ab_mod = importlib.import_module("audiobook")
            ffmpeg_path = ab_mod.find_ffmpeg()
        except Exception:
            ffmpeg_path = None
    print(f"  - {'ffmpeg (opt)':<15}: {'OK' if ffmpeg_path else 'not found'}")

    env_file = REPO_ROOT / ".env"
    print(f"\nEnvironment (.env: {'found' if env_file.is_file() else 'MISSING'}):")
    for key_name in ("GEMINI_API_KEY", "DEEPSEEK_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY"):
        suffix = " (TTS opt)" if key_name == "OPENAI_API_KEY" else ""
        print(f"  - {key_name:<18}: {_mask_secret(os.getenv(key_name))}{suffix}")

    catalog_path = REPO_ROOT / "catalog.json"
    calques_path = REPO_ROOT / "calques.json"
    calques_ja_path = REPO_ROOT / "calques_ja.json"
    calques_ko_path = REPO_ROOT / "calques_ko.json"
    catalog_count = 0
    calques_count = 0
    calques_ja_count = 0
    calques_ko_count = 0
    if catalog_path.is_file():
        try:
            catalog_count = len(_load_catalog(catalog_path))
        except Exception:
            catalog_count = -1
    for cpath, target_var in (
        (calques_path, "zh"),
        (calques_ja_path, "ja"),
        (calques_ko_path, "ko"),
    ):
        cnt = 0
        if cpath.is_file():
            try:
                cdata = json.loads(cpath.read_text(encoding="utf-8"))
                cnt = len(cdata) if isinstance(cdata, dict) else 0
            except Exception:
                cnt = -1
        if target_var == "zh":
            calques_count = cnt
        elif target_var == "ja":
            calques_ja_count = cnt
        else:
            calques_ko_count = cnt

    raw_dir = REPO_ROOT / "raw"
    inbox_dir = raw_dir / "_inbox"
    inbox_txt_count = (
        len([p for p in inbox_dir.iterdir() if p.is_file() and p.suffix.lower() == ".txt"])
        if inbox_dir.is_dir()
        else 0
    )
    raw_book_count = (
        len(
            [
                p
                for p in raw_dir.iterdir()
                if p.is_dir() and not p.name.startswith("_") and not p.name.startswith(".")
            ]
        )
        if raw_dir.is_dir()
        else 0
    )

    work_dir = REPO_ROOT / "work"
    work_book_count = (
        len([p for p in work_dir.iterdir() if p.is_dir() and not p.name.startswith(".")])
        if work_dir.is_dir()
        else 0
    )
    state_exists = (work_dir / "factory_state.json").is_file()

    library_dir = REPO_ROOT / "library"
    epub_count = (
        len([p for p in library_dir.iterdir() if p.is_file() and p.suffix.lower() == ".epub"])
        if library_dir.is_dir()
        else 0
    )
    m4b_count = (
        len([p for p in library_dir.iterdir() if p.is_file() and p.suffix.lower() == ".m4b"])
        if library_dir.is_dir()
        else 0
    )

    auth_summary = "disabled (0 users)"
    try:
        auth_mod = importlib.import_module("server.auth")
        auth_store = auth_mod.AuthStore(REPO_ROOT)
        u_count = len(auth_store.list_users())
        auth_summary = f"{'enabled' if auth_store.is_enabled() else 'disabled'} ({u_count} user(s))"
    except Exception:
        pass

    web_dir = app_paths.get_web_dir(REPO_ROOT)
    web_index = web_dir / "index.html"

    print("\nWorkspace:")
    print(f"  - catalog.json   : {catalog_count} book(s)")
    print(f"  - calques (zh/ja/ko): {calques_count} / {calques_ja_count} / {calques_ko_count} rule(s)")
    print(f"  - raw/           : {raw_book_count} staged book(s), {inbox_txt_count} inbox .txt file(s)")
    print(f"  - work/          : {work_book_count} work dir(s) (factory_state.json={'yes' if state_exists else 'no'})")
    print(f"  - library/       : {epub_count} EPUB(s), {m4b_count} M4B audiobook(s)")
    print(f"  - auth/RBAC      : {auth_summary}")
    print(f"  - web/           : {'OK' if web_dir.is_dir() else 'MISSING'} (index.html={'yes' if web_index.is_file() else 'no'})")

    healthy = py_ok and not missing_pkgs
    print(f"\nOverall status : {'HEALTHY' if healthy else 'NEEDS ATTENTION'}")
    return 0 if healthy else 1


def _cmd_status(args: argparse.Namespace) -> int:
    """Print formatted factory and catalog status dashboard."""
    factory_mod = importlib.import_module("06_factory")
    state_file: Path = args.state_file
    catalog_path: Path = args.catalog

    catalog = _load_catalog(catalog_path)
    default_cap = factory_mod.DEFAULT_BUDGET_CAP_USD
    state = factory_mod.load_factory_state(state_file, budget_cap=default_cap)
    books_state: dict[str, Any] = state.get("books", {})

    cumulative = float(state.get("cumulative_spend_usd", 0.0) or 0.0)
    budget_cap = float(state.get("budget_cap_usd", default_cap) or default_cap)
    remaining = max(0.0, budget_cap - cumulative)

    print("=== LoreLock Studio Status ===")
    print(
        f"Tracked: {len(books_state)} | Catalog: {len(catalog)} | "
        f"Spend: ${cumulative:.4f} / ${budget_cap:.2f} USD (Remaining: ${remaining:.4f})"
    )
    print("")

    rows: list[list[str]] = []
    seen_slugs: set[str] = set()
    for slug in sorted(books_state.keys()):
        seen_slugs.add(slug)
        rec = books_state[slug]
        meta = rec.get("meta", {})
        title = str(meta.get("en_title") or meta.get("zh_title") or slug)
        if len(title) > 36:
            title = title[:33] + "..."
        status = str(rec.get("status", "UNKNOWN"))
        chapters = str(int(rec.get("chapters_count", 0) or 0))
        p2 = rec.get("pass2_qa") or {}
        pass_rate = p2.get("pass_rate_pct")
        pass_str = f"{float(pass_rate):.1f}%" if pass_rate is not None and p2 else "-"
        audit_status = str((rec.get("audit") or {}).get("status", "-"))
        tot_usd = float((rec.get("costs") or {}).get("total_usd", 0.0) or 0.0)
        rows.append([slug, title, status, chapters, pass_str, audit_status, f"${tot_usd:.4f}"])

    if args.all or not rows:
        for entry in catalog:
            slug = entry.get("slug", "")
            if not slug or slug in seen_slugs:
                continue
            title = entry.get("en_title") or entry.get("zh_title") or slug
            if len(title) > 36:
                title = title[:33] + "..."
            rows.append([slug, title, "CATALOG", "-", "-", "-", "$0.0000"])

    if not rows:
        print("No books tracked in work/factory_state.json or catalog.json.")
        return 0

    _print_table(
        ["Slug", "Title", "Status", "Chapters", "Pass Rate", "Audit", "Total USD"],
        rows,
    )
    return 0


def _cmd_catalog(args: argparse.Namespace) -> int:
    """List, add, or remove entries in catalog.json."""
    catalog_path: Path = args.catalog
    entries = _load_catalog(catalog_path)

    if args.catalog_action == "list":
        if not entries:
            print("Catalog is empty.")
            return 0
        rows = []
        for entry in entries:
            slug = entry["slug"]
            en_title = entry["en_title"]
            if len(en_title) > 38:
                en_title = en_title[:35] + "..."
            has_epub = "yes" if (REPO_ROOT / "library" / f"{slug}.epub").is_file() else "no"
            rows.append(
                [
                    slug,
                    entry["zh_title"],
                    en_title,
                    entry["author"],
                    entry["genre"],
                    has_epub,
                ]
            )
        _print_table(["Slug", "Chinese Title", "English Title", "Author", "Genre", "EPUB"], rows)
        return 0

    if args.catalog_action == "add":
        slug = args.slug.strip()
        if not slug or not SLUG_RE.fullmatch(slug):
            print(
                f"FAIL: Invalid --slug {slug!r}; must match ^[a-z0-9][a-z0-9_-]*$.",
                file=sys.stderr,
            )
            return 1
        if any(e.get("slug") == slug for e in entries):
            print(f"FAIL: Slug '{slug}' already exists in {catalog_path}.", file=sys.stderr)
            return 1
        new_entry = {
            "slug": slug,
            "zh_title": args.zh_title.strip(),
            "en_title": args.en_title.strip(),
            "author": args.author.strip() or "Unknown",
            "genre": args.genre.strip() or "Unknown",
            "book_id": args.book_id.strip(),
        }
        entries.append(new_entry)
        _save_catalog(catalog_path, entries)
        print(f"Added '{slug}' ({new_entry['en_title']}) to {catalog_path}.")
        return 0

    if args.catalog_action == "remove":
        slug = args.slug.strip()
        filtered = [e for e in entries if e.get("slug") != slug]
        if len(filtered) == len(entries):
            print(f"FAIL: Slug '{slug}' not found in {catalog_path}.", file=sys.stderr)
            return 1
        _save_catalog(catalog_path, filtered)
        print(f"Removed '{slug}' from {catalog_path}.")
        return 0

    return 1


def _resolve_estimate_counts(args: argparse.Namespace) -> tuple[int, int]:
    """Resolve chapter count and Hanzi count from --slug or explicit arguments."""
    if args.chapters is not None and args.hanzi is not None:
        return int(args.chapters), int(args.hanzi)

    if args.slug:
        slug = args.slug.strip()
        if not re.match(r"^[a-z0-9][a-z0-9_-]{0,63}$", slug):
            raise ValueError(f"Invalid slug {slug!r}; must match ^[a-z0-9][a-z0-9_-]{{0,63}}$.")
        chapters_json = (REPO_ROOT / "work" / slug / "chapters.json").resolve()
        if not chapters_json.is_relative_to((REPO_ROOT / "work").resolve()):
            raise ValueError(f"Slug {slug!r} resolves outside work directory.")
        if chapters_json.is_file():
            data = json.loads(chapters_json.read_text(encoding="utf-8"))
            total_ch = len(data)
            total_hanzi = sum(
                int(ch.get("hanzi_count") or len(HANZI_RE.findall(str(ch.get("text", "")))))
                for ch in data
            )
            return total_ch, total_hanzi

        raw_dir = REPO_ROOT / "raw" / slug
        if raw_dir.is_dir():
            txt_files = sorted(
                (p for p in raw_dir.iterdir() if p.is_file() and p.suffix.lower() == ".txt"),
                key=lambda p: p.name.lower(),
            )
            if txt_files:
                ingest_mod = importlib.import_module("01_ingest")
                raw_text = txt_files[0].read_text(encoding="utf-8", errors="replace")
                sliced = ingest_mod.split_chapters(raw_text) if hasattr(ingest_mod, "split_chapters") else []
                total_ch = max(1, len(sliced)) if sliced else 1
                total_hanzi = len(HANZI_RE.findall(raw_text))
                return total_ch, total_hanzi

        raise FileNotFoundError(
            f"No chapters.json or raw .txt found for slug '{slug}'."
        )

    raise ValueError("Provide either --slug <slug> or both --chapters N and --hanzi M.")


def _cmd_estimate(args: argparse.Namespace) -> int:
    """Estimate translation cost for a book or compare provider profiles."""
    try:
        chapters, hanzi = _resolve_estimate_counts(args)
    except (FileNotFoundError, ValueError) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1

    try:
        est_mod = importlib.import_module("cost_estimator")
    except ModuleNotFoundError as exc:
        print(
            f"FAIL: Could not import cost_estimator ({exc}).",
            file=sys.stderr,
        )
        return 1

    if args.compare:
        fn = getattr(est_mod, "estimate_all_profiles", None)
        if not callable(fn):
            print("FAIL: cost_estimator.estimate_all_profiles not found.", file=sys.stderr)
            return 1
        profiles = _call_adaptive(
            fn,
            {
                "chapters": chapters,
                "chapter_count": chapters,
                "chapters_count": chapters,
                "num_chapters": chapters,
                "hanzi": hanzi,
                "total_hanzi": hanzi,
                "hanzi_count": hanzi,
                "subtext_scout": args.subtext_scout,
                "literary_escalation": args.literary_escalation,
            },
        )
        print(f"=== Cost Comparison ({chapters} chapters, {hanzi:,} Hanzi) ===")
        if isinstance(profiles, dict):
            items = [{"name": k, **(v if isinstance(v, dict) else {"total_usd": v})} for k, v in profiles.items()]
        elif isinstance(profiles, list):
            items = [p if isinstance(p, dict) else vars(p) for p in profiles]
        else:
            print(profiles)
            return 0

        rows: list[list[str]] = []
        for item in items:
            name = str(item.get("profile") or item.get("name") or item.get("label") or item.get("provider") or "Profile")
            provider = str(item.get("provider", "-"))
            models_dict = item.get("models") if isinstance(item.get("models"), dict) else {}
            model = str(item.get("model") or models_dict.get("pass2") or "-")
            costs_dict = item.get("costs_usd") if isinstance(item.get("costs_usd"), dict) else {}
            p1 = float(item.get("pass1_usd") or costs_dict.get("pass1") or 0.0)
            p2 = float(item.get("pass2_usd") or costs_dict.get("pass2") or 0.0)
            tot = float(item.get("total_usd") or costs_dict.get("total") or (p1 + p2))
            rows.append([name, provider, model, f"${p1:.4f}", f"${p2:.4f}", f"${tot:.4f}"])
        _print_table(["Profile", "Provider", "Model", "Pass 1 USD", "Pass 2 USD", "Total USD"], rows)
        return 0

    est_fn = (
        getattr(est_mod, "estimate_cost", None)
        or getattr(est_mod, "estimate_translation_cost", None)
        or getattr(est_mod, "estimate_pipeline_cost", None)
        or getattr(est_mod, "estimate", None)
    )
    if not callable(est_fn):
        print("FAIL: No estimate function found in cost_estimator.", file=sys.stderr)
        return 1

    res = _call_adaptive(
        est_fn,
        {
            "chapters": chapters,
            "chapter_count": chapters,
            "num_chapters": chapters,
            "chapters_count": chapters,
            "hanzi": hanzi,
            "total_hanzi": hanzi,
            "hanzi_count": hanzi,
            "provider": args.provider,
            "pass2_provider": args.provider,
            "batch": args.batch,
            "use_batch": args.batch,
            "service_tier": args.service_tier,
            "subtext_scout": args.subtext_scout,
            "literary_escalation": args.literary_escalation,
        },
    )
    print(f"=== Cost Estimate ({chapters} chapters, {hanzi:,} Hanzi) ===")
    if isinstance(res, dict):
        if "costs_usd" in res and isinstance(res["costs_usd"], dict):
            models = res.get("models", {})
            tokens = res.get("tokens", {})
            costs = res["costs_usd"]
            print(f"  Provider       : {res.get('provider')} (batch={res.get('batch')}, tier={res.get('service_tier')})")
            if models:
                print(
                    f"  Models         : anchor={models.get('pass1_anchor')}, "
                    f"worker={models.get('pass1_worker')}, pass2={models.get('pass2')}"
                )
            if tokens:
                print(
                    f"  Pass 1 Tokens  : in={tokens.get('pass1_input', 0):,}, "
                    f"out={tokens.get('pass1_output', 0):,}"
                )
                print(
                    f"  Pass 2 Tokens  : in={tokens.get('pass2_input', 0):,}, "
                    f"out={tokens.get('pass2_output', 0):,}"
                )
            print(f"  Pass 1 USD     : ${float(costs.get('pass1', 0.0)):.4f}")
            print(f"  Pass 2 USD     : ${float(costs.get('pass2', 0.0)):.4f}")
            if float(costs.get("subtext_scout", 0.0) or 0.0) > 0:
                print(f"  Subtext Scout  : ${float(costs.get('subtext_scout', 0.0)):.4f}")
            if float(costs.get("literary_escalation", 0.0) or 0.0) > 0:
                print(f"  Escalation     : ${float(costs.get('literary_escalation', 0.0)):.4f}")
            print(f"  Total Est. USD : ${float(costs.get('total', 0.0)):.4f}")
        else:
            for k, v in res.items():
                if isinstance(v, float):
                    print(f"  {k}: ${v:.4f}" if "usd" in k.lower() or "cost" in k.lower() else f"  {k}: {v:.4f}")
                else:
                    print(f"  {k}: {v}")
    else:
        print(res)
    return 0


def _cmd_forward_script(script_name: str, extra_args: list[str]) -> int:
    """Forward subcommand arguments to a digit-prefixed script with UTF-8 env."""
    script_path = SRC_DIR / script_name
    if not app_paths.is_frozen() and not script_path.is_file():
        print(f"FAIL: Script not found: {script_path}", file=sys.stderr)
        return 1
    cmd = app_paths.build_python_script_cmd(script_name, extra_args, src_dir=SRC_DIR)
    proc = subprocess.run(
        cmd,
        cwd=str(REPO_ROOT),
        env=_utf8_env(),
        **app_paths.subprocess_no_window_kwargs(),
    )
    return int(proc.returncode)


def _cmd_repair(extra_args: list[str]) -> int:
    """Repair critical defects via FactoryCoordinator.repair_book or 03_translate.py --repair-critical."""
    _load_env()
    # Support both `lorelock repair --slug <slug>` / `lorelock repair <slug>`
    # and raw `03_translate.py` flag forwarding (including --help).
    if any(a in ("-h", "--help") for a in extra_args) or "--out-json" in extra_args:
        forwarded = list(extra_args)
        if "--repair-critical" not in forwarded and not any(
            a in ("-h", "--help") for a in forwarded
        ):
            forwarded.append("--repair-critical")
        return _cmd_forward_script("03_translate.py", forwarded)

    parser = argparse.ArgumentParser(prog="lorelock repair")
    parser.add_argument("positional_slug", nargs="?", default=None)
    parser.add_argument("--slug", type=str, default=None)
    parser.add_argument("--provider", type=str, default=None)
    parser.add_argument("--model", type=str, default=None)
    parser.add_argument("--service-tier", type=str, choices=["standard", "flex"], default=None)
    parser.add_argument("--auto-cover", action="store_true", default=False)
    parsed, unknown = parser.parse_known_args(extra_args)

    slug = parsed.slug or parsed.positional_slug
    if not slug or unknown:
        forwarded = list(extra_args)
        if "--repair-critical" not in forwarded:
            forwarded.append("--repair-critical")
        return _cmd_forward_script("03_translate.py", forwarded)

    factory_mod = importlib.import_module("06_factory")
    catalog = _load_catalog(REPO_ROOT / "catalog.json")
    coordinator = factory_mod.FactoryCoordinator(
        catalog=catalog,
        inbox_dir=REPO_ROOT / "raw" / "_inbox",
        raw_dir=REPO_ROOT / "raw",
        work_dir=REPO_ROOT / "work",
        library_dir=REPO_ROOT / "library",
        state_file=REPO_ROOT / "work" / "factory_state.json",
        budget_cap=factory_mod.DEFAULT_BUDGET_CAP_USD,
        max_pass2_workers=1,
        auto_cover=parsed.auto_cover,
    )
    effective_provider = parsed.provider
    if not effective_provider:
        settings_path = REPO_ROOT / "work" / "_studio_settings.json"
        if settings_path.is_file():
            try:
                studio_cfg = json.loads(settings_path.read_text(encoding="utf-8"))
                cand = str(studio_cfg.get("default_provider") or "").strip().lower()
                if cand in llm_client.PROVIDERS:
                    effective_provider = cand
            except (OSError, json.JSONDecodeError):
                pass

    res = coordinator.repair_book(
        slug,
        provider=effective_provider,
        model=parsed.model,
        service_tier=parsed.service_tier,
    )
    if res.get("ok"):
        audit_status = (res.get("audit") or {}).get("status", "UNKNOWN")
        print(f"Repaired '{slug}': status={res.get('status')}, audit={audit_status}")
        print(f"EPUB: {res.get('epub_path')}")
        print(f"Report: {res.get('report_path')}")
        return 0
    print(f"FAIL: Repair failed for '{slug}': {res.get('error')}", file=sys.stderr)
    return 1


def _maybe_generate_cover(
    slug: str,
    meta: dict[str, str],
    out_path: Path,
    theme: str = "auto",
) -> Path | None:
    """Generate a cover PNG via cover_generator."""
    try:
        cover_mod = importlib.import_module("cover_generator")
    except ModuleNotFoundError as exc:
        print(f"FAIL: Could not import cover_generator ({exc}).", file=sys.stderr)
        return None

    fn = getattr(cover_mod, "generate_cover_png", None)
    if not callable(fn):
        print("FAIL: cover_generator.generate_cover_png not found.", file=sys.stderr)
        return None

    out_path.parent.mkdir(parents=True, exist_ok=True)
    result = _call_adaptive(
        fn,
        {
            "out_path": out_path,
            "output_path": out_path,
            "path": out_path,
            "out": out_path,
            "title": meta.get("en_title") or meta.get("zh_title") or slug,
            "en_title": meta.get("en_title") or meta.get("zh_title") or slug,
            "zh_title": meta.get("zh_title") or "",
            "author": meta.get("author") or "Unknown",
            "genre": meta.get("genre") or "",
            "slug": slug,
            "theme": theme,
        },
    )
    if not out_path.is_file() and isinstance(result, (str, Path)):
        candidate = Path(result)
        if candidate.is_file():
            return candidate
    return out_path if out_path.is_file() else None


def _cmd_cover(args: argparse.Namespace) -> int:
    """Generate cover PNG for a book slug."""
    meta = _lookup_book_meta(
        args.slug, REPO_ROOT / "catalog.json", REPO_ROOT / "work" / "factory_state.json"
    )
    out_path = args.out or (REPO_ROOT / "work" / args.slug / "cover.png")
    saved = _maybe_generate_cover(args.slug, meta, out_path, theme=args.theme)
    if saved is None:
        return 1
    print(f"Saved cover: {saved}")
    return 0


def _cmd_export(args: argparse.Namespace) -> int:
    """Export a translated book in epub, html, bilingual, read-along SMIL, anki, or all formats."""
    slug = args.slug.strip()
    work_book_dir = REPO_ROOT / "work" / slug
    translated_json = work_book_dir / "translated.json"
    chapters_json = work_book_dir / "chapters.json"
    bible_json = work_book_dir / "story_bible.json"

    if args.format != "anki" and not translated_json.is_file():
        print(f"FAIL: Translated JSON not found: {translated_json}", file=sys.stderr)
        return 1

    meta = _lookup_book_meta(
        slug, REPO_ROOT / "catalog.json", REPO_ROOT / "work" / "factory_state.json"
    )
    cover_path = work_book_dir / "cover.png"
    if args.auto_cover and not cover_path.is_file():
        generated = _maybe_generate_cover(slug, meta, cover_path, theme="auto")
        if generated is not None:
            cover_path = generated

    resolved_cover = cover_path if cover_path.is_file() else None

    def _export_extended_format(fmt_name: str) -> bool:
        if fmt_name == "bilingual_epub":
            bi_mod = importlib.import_module("bilingual_epub")
            out_bi_epub = work_book_dir / f"{slug}_bilingual.epub"
            res = bi_mod.export_bilingual_epub(
                work_book_dir,
                out_bi_epub,
                title=meta.get("en_title") or slug,
                author=meta.get("author") or "Unknown",
                target_lang=getattr(args, "target_lang", None),
                cover_path=resolved_cover,
            )
            print(f"Exported bilingual_epub: {res.get('out') or out_bi_epub}")
            return True
        if fmt_name == "read_along_epub":
            smil_mod = importlib.import_module("smil_epub")
            out_smil = work_book_dir / f"{slug}_read_along.epub"
            res = smil_mod.export_read_along_epub(
                work_book_dir,
                out_smil,
                title=meta.get("en_title") or slug,
                author=meta.get("author") or "Unknown",
                target_lang=getattr(args, "target_lang", None) or "en",
                cover_path=resolved_cover,
            )
            print(f"Exported read_along_epub: {res.get('out') or out_smil}")
            return True
        if fmt_name == "anki":
            bi_mod = importlib.import_module("bilingual_epub")
            lib_state: dict[str, Any] | None = None
            lib_state_path = REPO_ROOT / "work" / "_library_state.json"
            if lib_state_path.is_file():
                try:
                    loaded = json.loads(lib_state_path.read_text(encoding="utf-8"))
                    if isinstance(loaded, dict):
                        lib_state = loaded
                except (OSError, json.JSONDecodeError):
                    lib_state = None
            tsv_text = bi_mod.export_anki_tsv(
                work_book_dir,
                book_title=meta.get("en_title") or slug,
                library_state=lib_state,
            )
            out_tsv = work_book_dir / f"{slug}_anki.tsv"
            out_tsv.parent.mkdir(parents=True, exist_ok=True)
            tmp_tsv = out_tsv.with_name(
                f"{out_tsv.name}.tmp.{os.getpid()}.{threading.get_ident()}"
            )
            try:
                tmp_tsv.write_text(tsv_text, encoding="utf-8")
                app_paths.replace_file_with_retry(tmp_tsv, out_tsv)
            finally:
                if tmp_tsv.exists():
                    try:
                        tmp_tsv.unlink()
                    except OSError:
                        pass
            print(f"Exported anki: {out_tsv}")
            return True
        return False

    if args.format in ("bilingual_epub", "read_along_epub", "anki"):
        _export_extended_format(args.format)
        return 0

    exporters_mod: Any = None
    try:
        exporters_mod = importlib.import_module("exporters")
    except ModuleNotFoundError:
        if args.format != "epub":
            print(
                f"FAIL: Could not import exporters for format '{args.format}'.",
                file=sys.stderr,
            )
            return 1

    if exporters_mod is not None:
        formats_to_run = (
            [
                "epub",
                "html",
                "bilingual_html",
                "bilingual_md",
                "bilingual_epub",
                "read_along_epub",
                "anki",
            ]
            if args.format == "all"
            else [args.format]
        )
        unified_fn = (
            getattr(exporters_mod, "export_all", None)
            if args.format == "all"
            else None
        ) or getattr(exporters_mod, "export_book", None)

        common_kwargs: dict[str, Any] = {
            "slug": slug,
            "meta": meta,
            "in_json": translated_json,
            "translated_json": translated_json,
            "translated_json_path": translated_json,
            "translated_path": translated_json,
            "chapters_json": chapters_json if chapters_json.is_file() else None,
            "chapters_json_path": chapters_json if chapters_json.is_file() else None,
            "chapters_path": chapters_json if chapters_json.is_file() else None,
            "bible_json": bible_json if bible_json.is_file() else None,
            "bible_path": bible_json if bible_json.is_file() else None,
            "work_dir": work_book_dir,
            "work_book_dir": work_book_dir,
            "out_dir": work_book_dir,
            "output_dir": work_book_dir,
            "library_dir": REPO_ROOT / "library",
            "title": meta.get("en_title") or slug,
            "en_title": meta.get("en_title") or slug,
            "zh_title": meta.get("zh_title") or slug,
            "author": meta.get("author") or "Unknown",
            "genre": meta.get("genre") or "",
            "tags": meta.get("genre") or "",
            "cover": resolved_cover,
            "cover_path": resolved_cover,
            "auto_cover": args.auto_cover,
            "format": args.format,
            "fmt": args.format,
            "formats": formats_to_run,
            "target_lang": getattr(args, "target_lang", None),
            "illustrations_dir": (work_book_dir / "illustrations") if (work_book_dir / "illustrations").is_dir() else None,
        }

        if callable(unified_fn):
            res = _call_adaptive(unified_fn, common_kwargs)
            print(f"Exported '{slug}' ({args.format}): {res}")
            return 0

        fn_map: dict[str, tuple[tuple[str, ...], Path, str]] = {
            "epub": (
                ("export_epub_for_book", "export_epub"),
                work_book_dir / f"{slug}.epub",
                "out",
            ),
            "html": (
                ("export_standalone_html", "export_html"),
                work_book_dir / f"{slug}.html",
                "out_html_path",
            ),
            "bilingual_html": (
                ("export_bilingual_html",),
                work_book_dir / f"{slug}_bilingual.html",
                "out_html_path",
            ),
            "bilingual_md": (
                ("export_bilingual_md",),
                work_book_dir / f"{slug}_bilingual.md",
                "out_md_path",
            ),
        }
        any_ran = False
        for fmt in formats_to_run:
            if fmt in ("bilingual_epub", "read_along_epub", "anki"):
                if _export_extended_format(fmt):
                    any_ran = True
                continue
            fn_names, default_out, primary_out_key = fn_map[fmt]
            fn = None
            for candidate_name in fn_names:
                fn = getattr(exporters_mod, candidate_name, None)
                if callable(fn):
                    break
            if fmt in ("bilingual_html", "bilingual_md") and not chapters_json.is_file():
                print(
                    f"FAIL: {fmt} requires {chapters_json} (not found).",
                    file=sys.stderr,
                )
                return 1
            if callable(fn):
                any_ran = True
                fmt_kwargs = {
                    **common_kwargs,
                    primary_out_key: default_out,
                    "out": default_out,
                    "out_path": default_out,
                    "output_path": default_out,
                }
                res = _call_adaptive(fn, fmt_kwargs)
                print(f"Exported {fmt}: {res or default_out}")
            elif fmt == "epub":
                any_ran = True
                epub_mod = importlib.import_module("04_export_epub")
                out_epub = work_book_dir / f"{slug}.epub"
                epub_mod.export_epub(
                    in_json=translated_json,
                    out_epub=out_epub,
                    title=meta.get("en_title") or slug,
                    author=meta.get("author") or "Unknown",
                    cover=resolved_cover,
                    tags=meta.get("genre") or None,
                )
                print(f"Exported epub: {out_epub}")
        if any_ran:
            return 0

    if args.format in ("epub", "all"):
        epub_mod = importlib.import_module("04_export_epub")
        out_epub = work_book_dir / f"{slug}.epub"
        epub_mod.export_epub(
            in_json=translated_json,
            out_epub=out_epub,
            title=meta.get("en_title") or slug,
            author=meta.get("author") or "Unknown",
            cover=resolved_cover,
            tags=meta.get("genre") or None,
        )
        print(f"Exported epub: {out_epub}")
        return 0

    print(f"FAIL: Could not export format '{args.format}'.", file=sys.stderr)
    return 1


def _cmd_import(args: argparse.Namespace) -> int:
    """Import a local novel file (.txt/.md/.epub) via src/acquirer.py."""
    src_path = Path(args.path).expanduser().resolve()
    if not src_path.is_file():
        print(f"FAIL: Source file not found: {src_path}", file=sys.stderr)
        return 1
    try:
        acq_mod = importlib.import_module("acquirer")
    except ModuleNotFoundError as exc:
        print(f"FAIL: Could not import acquirer ({exc}).", file=sys.stderr)
        return 1

    fn = (
        getattr(acq_mod, "import_novel_source", None)
        or getattr(acq_mod, "import_source", None)
        or getattr(acq_mod, "acquire_import", None)
    )
    if not callable(fn):
        print("FAIL: No import function found in src/acquirer.py.", file=sys.stderr)
        return 1

    raw_bytes = src_path.read_bytes()
    res = _call_adaptive(
        fn,
        {
            "root_dir": REPO_ROOT,
            "path": src_path,
            "file_path": src_path,
            "filename": src_path.name,
            "raw_bytes": raw_bytes,
            "data_bytes": raw_bytes,
            "content_bytes": raw_bytes,
            "slug": args.slug,
            "en_title": (args.en_title or "").strip(),
            "zh_title": (args.zh_title or "").strip(),
            "author": (args.author or "").strip() or "Unknown",
            "genre": (args.genre or "").strip(),
            "source_lang": getattr(args, "source_lang", "auto") or "auto",
            "register_catalog": not args.no_register,
            "overwrite": True,
        },
    )
    if isinstance(res, dict):
        slug = res.get("slug") or args.slug or src_path.stem
        raw_out = res.get("raw_path") or res.get("path") or ""
        print(f"Imported '{slug}' -> {raw_out}")
        if res.get("source_lang"):
            print(f"  Language : {res['source_lang']}")
        if res.get("encoding"):
            print(f"  Encoding : {res['encoding']}")
        ch_detected = res.get("chapters_detected") if res.get("chapters_detected") is not None else res.get("chapter_count")
        if ch_detected is not None:
            print(f"  Chapters : {ch_detected}")
    else:
        print(res)
    return 0


def _cmd_auth(args: argparse.Namespace) -> int:
    """Manage multi-user RBAC accounts and auth enforcement."""
    auth_mod = importlib.import_module("server.auth")
    store = auth_mod.AuthStore(REPO_ROOT)
    action = args.auth_action

    if action == "init":
        user = store.setup_initial_admin(
            args.username,
            args.password,
            display_name=args.display_name or "",
            enable_auth=not args.no_enable,
        )
        print(f"Initialized admin user '{user['username']}' (auth_enabled={store.is_enabled()}).")
        return 0
    if action == "add-user":
        user = store.create_user(
            args.username,
            args.password,
            role=args.role,
            display_name=args.display_name or "",
        )
        print(f"Created user '{user['username']}' with role '{user['role']}'.")
        return 0
    if action == "list-users":
        users = store.list_users()
        print(f"Auth enabled: {store.is_enabled()} | Users: {len(users)}")
        if users:
            rows = [
                [
                    u["username"],
                    u["display_name"],
                    u["role"],
                    "yes" if u["active"] else "no",
                    u.get("last_login_at") or "-",
                ]
                for u in users
            ]
            _print_table(["Username", "Display Name", "Role", "Active", "Last Login"], rows)
        return 0
    if action == "enable":
        res = store.set_enabled(True)
        print(f"Authentication enabled: {res['auth_enabled']}")
        return 0
    if action == "disable":
        res = store.set_enabled(False)
        print(f"Authentication enabled: {res['auth_enabled']}")
        return 0
    if action == "reset-token":
        info = store.create_password_reset_token(
            args.username,
            ttl_minutes=int(getattr(args, "ttl", 30) or 30),
        )
        print(json.dumps(info, ensure_ascii=False, indent=2))
        return 0
    if action == "reset-password":
        user = store.redeem_password_reset_token(args.token, args.password)
        print(f"Password reset for user '{user['username']}'.")
        return 0
    return 1


def _cmd_audiobook(args: argparse.Namespace) -> int:
    """Export translated chapters to MP3 ZIP and chaptered M4B audiobooks."""
    ab_mod = importlib.import_module("audiobook")
    if args.list_backends:
        print(json.dumps(ab_mod.list_backends(), ensure_ascii=False, indent=2))
        return 0
    if not args.slug:
        print("FAIL: --slug is required unless --list-backends is set.", file=sys.stderr)
        return 1
    res = ab_mod.export_audiobook(
        root_dir=REPO_ROOT,
        slug=args.slug.strip(),
        backend=args.backend,
        voice=args.voice,
        model=args.model,
        fmt=args.fmt,
        chapters_spec=args.chapters,
        rate=args.rate,
        bitrate=args.bitrate,
        force=bool(args.force),
        multi_voice=bool(getattr(args, "multi_voice", False)),
        llm_dialogue_tagger=bool(getattr(args, "llm_dialogue_tagger", False)),
        tagger_provider=str(getattr(args, "tagger_provider", "anthropic") or "anthropic"),
        tagger_model=getattr(args, "tagger_model", None),
        ambient_audio=getattr(args, "ambient_audio", None),
        ambient_volume=float(getattr(args, "ambient_volume", 0.12)),
        intro_chime=bool(getattr(args, "intro_chime", False)),
        loudnorm=not bool(getattr(args, "no_loudnorm", False)),
        instructions=getattr(args, "instructions", None),
        workers=int(getattr(args, "workers", 1) or 1),
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


def _cmd_analytics(args: argparse.Namespace) -> int:
    """Display factory or per-book analytics, or export CSV."""
    try:
        mod = importlib.import_module("analytics")
    except ModuleNotFoundError as exc:
        print(f"FAIL: Could not import analytics ({exc}).", file=sys.stderr)
        return 1

    if args.csv:
        fn = (
            getattr(mod, "export_analytics_csv", None)
            or getattr(mod, "render_analytics_csv", None)
            or getattr(mod, "analytics_to_csv", None)
        )
        if not callable(fn):
            print("FAIL: CSV export function not found in analytics.", file=sys.stderr)
            return 1
        csv_data = _call_adaptive(
            fn,
            {"root_dir": REPO_ROOT, "work_dir": REPO_ROOT / "work"},
        )
        out_path = Path(args.csv)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        text = csv_data.decode("utf-8") if isinstance(csv_data, (bytes, bytearray)) else str(csv_data)
        out_path.write_text(text, encoding="utf-8")
        print(f"Exported analytics CSV: {out_path}")
        return 0

    if args.slug:
        fn = (
            getattr(mod, "get_book_character_analytics", None)
            or getattr(mod, "compute_book_analytics", None)
            or getattr(mod, "get_book_analytics", None)
            or getattr(mod, "book_analytics", None)
            or getattr(mod, "character_analytics", None)
        )
        if not callable(fn):
            print("FAIL: Book analytics function not found in analytics.", file=sys.stderr)
            return 1
        data = _call_adaptive(
            fn,
            {"root_dir": REPO_ROOT, "work_dir": REPO_ROOT / "work", "slug": args.slug},
        )
        print(f"=== Book Analytics: {args.slug} ===")
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0

    fn = (
        getattr(mod, "compute_factory_analytics", None)
        or getattr(mod, "get_factory_analytics", None)
        or getattr(mod, "get_analytics", None)
        or getattr(mod, "build_analytics", None)
    )
    if not callable(fn):
        print("FAIL: Factory analytics function not found in analytics.", file=sys.stderr)
        return 1
    data = _call_adaptive(fn, {"root_dir": REPO_ROOT, "work_dir": REPO_ROOT / "work"})
    print("=== LoreLock Factory Analytics ===")
    print(json.dumps(data, ensure_ascii=False, indent=2))
    return 0


def _cmd_search(args: argparse.Namespace) -> int:
    """Search across Story Bibles, translated chapters, and raw sources."""
    try:
        mod = importlib.import_module("analytics")
    except ModuleNotFoundError as exc:
        print(f"FAIL: Could not import analytics ({exc}).", file=sys.stderr)
        return 1

    fn = (
        getattr(mod, "global_search", None)
        or getattr(mod, "search_workspace", None)
        or getattr(mod, "search", None)
    )
    if not callable(fn):
        print("FAIL: Search function not found in analytics.", file=sys.stderr)
        return 1

    res = _call_adaptive(
        fn,
        {
            "root_dir": REPO_ROOT,
            "work_dir": REPO_ROOT / "work",
            "query": args.query,
            "q": args.query,
            "scope": args.scope,
            "slug": args.slug,
            "limit": args.limit,
        },
    )
    hits = res.get("results", res.get("hits", [])) if isinstance(res, dict) else res
    if not hits:
        print(f"No matches found for {args.query!r}.")
        return 0
    print(f"=== Search Results for {args.query!r} ({len(hits)}) ===")
    for item in hits:
        if isinstance(item, dict):
            slug = item.get("slug", "-")
            kind = item.get("kind") or item.get("type") or item.get("scope") or item.get("source") or "-"
            ch_num = item.get("chapter_index") if item.get("chapter_index") is not None else item.get("chapter")
            loc = item.get("location") or (
                f"Ch.{ch_num}" if ch_num is not None else ""
            )
            label = str(item.get("label") or "").strip()
            snippet = str(item.get("snippet") or item.get("text") or item.get("title") or "").strip()
            prefix = f"{label}: " if label else ""
            print(f"[{slug}] ({kind}{' ' + str(loc) if loc else ''}) {prefix}{snippet}")
        else:
            print(item)
    return 0


def _cmd_sync(args: argparse.Namespace) -> int:
    """Sync exported EPUB/HTML files to an external folder (e.g. OneDrive, Calibre, Kobo)."""
    try:
        lib_mod = importlib.import_module("server.library_api")
    except ModuleNotFoundError as exc:
        print(f"FAIL: Could not import server.library_api ({exc}).", file=sys.stderr)
        return 1

    fn = (
        getattr(lib_mod, "sync_library_to_folder", None)
        or getattr(lib_mod, "sync_library_folder", None)
        or getattr(lib_mod, "sync_to_folder", None)
        or getattr(lib_mod, "sync_library", None)
    )
    if not callable(fn):
        print("FAIL: Sync function not found in server.library_api.", file=sys.stderr)
        return 1

    formats = [f.strip() for f in str(args.formats).split(",") if f.strip()]
    slugs = [args.slug] if args.slug else None
    target = Path(args.target).expanduser().resolve()
    res = _call_adaptive(
        fn,
        {
            "root_dir": REPO_ROOT,
            "work_dir": REPO_ROOT / "work",
            "target_dir": str(target),
            "target": str(target),
            "dest_dir": str(target),
            "slugs": slugs,
            "slug": args.slug,
            "formats": formats,
        },
    )
    print(f"Synced to {target}: {json.dumps(res, ensure_ascii=False)}")
    return 0


def _cmd_bundle(args: argparse.Namespace) -> int:
    """Export or import a portable `.lorelock.zip` project bundle."""
    try:
        lib_mod = importlib.import_module("server.library_api")
    except ModuleNotFoundError as exc:
        print(f"FAIL: Could not import server.library_api ({exc}).", file=sys.stderr)
        return 1

    if args.bundle_action == "export":
        fn = getattr(lib_mod, "export_project_bundle", None)
        if not callable(fn):
            print("FAIL: export_project_bundle not found in server.library_api.", file=sys.stderr)
            return 1
        out_path = Path(args.out or f"{args.slug}.lorelock.zip").expanduser().resolve()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        res = _call_adaptive(
            fn,
            {
                "root_dir": REPO_ROOT,
                "work_dir": REPO_ROOT / "work",
                "slug": args.slug,
                "out_zip_path": out_path,
                "out_path": out_path,
                "output_path": out_path,
                "dest_path": out_path,
                "zip_path": out_path,
            },
        )
        print(f"Exported bundle: {res if isinstance(res, (str, Path)) else out_path}")
        return 0

    if args.bundle_action == "import":
        fn = getattr(lib_mod, "import_project_bundle", None)
        if not callable(fn):
            print("FAIL: import_project_bundle not found in server.library_api.", file=sys.stderr)
            return 1
        in_path = Path(args.path).expanduser().resolve()
        if not in_path.is_file():
            print(f"FAIL: Bundle file not found: {in_path}", file=sys.stderr)
            return 1
        zip_bytes = in_path.read_bytes()
        res = _call_adaptive(
            fn,
            {
                "root_dir": REPO_ROOT,
                "work_dir": REPO_ROOT / "work",
                "zip_bytes": zip_bytes,
                "zip_path": in_path,
                "bundle_path": in_path,
                "in_path": in_path,
                "path": in_path,
                "overwrite": bool(args.overwrite),
            },
        )
        print(f"Imported bundle: {json.dumps(res, ensure_ascii=False)}")
        return 0

    return 1


def _cmd_opds_info(args: argparse.Namespace) -> int:
    """Print LAN IP, OPDS catalog URLs, and connection info for mobile e-readers."""
    lan_ip = _get_lan_ip()
    port = int(args.port)
    lan_url = f"http://{lan_ip}:{port}"
    opds_url = f"{lan_url}/opds"
    print("=== LoreLock Mobile & OPDS Sharing ===")
    print(f"LAN IP         : {lan_ip}")
    print(f"Studio LAN URL : {lan_url}")
    print(f"OPDS Root Feed : {opds_url}")
    print(f"OPDS All Books : {lan_url}/opds/all")
    print(f"OpenSearch XML : {lan_url}/opds/search.xml")
    print("Tip: Run '.\\lorelock.ps1 -Lan' so your phone/e-reader on the same Wi-Fi can connect.")
    return 0


def _cmd_tls(args: argparse.Namespace) -> int:
    """Inspect or generate self-signed HTTPS/TLS certificates."""
    tls_mod = importlib.import_module("server.tls")
    work_dir = REPO_ROOT / "work"
    cert_path = args.cert or (work_dir / "_tls" / "server.crt")
    key_path = args.key or (work_dir / "_tls" / "server.key")

    if args.tls_action == "status":
        if not Path(cert_path).is_file():
            print(json.dumps({"cert_exists": False, "cert_path": str(cert_path)}, indent=2))
            return 0
        info = tls_mod.inspect_certificate(cert_path)
        print(json.dumps({"cert_exists": True, "certificate": info}, indent=2))
        return 0

    if args.tls_action == "generate":
        hostnames = [h.strip() for h in str(args.hostnames or "").split(",") if h.strip()] or None
        ips = [ip.strip() for ip in str(args.ips or "").split(",") if ip.strip()] or None
        info = tls_mod.generate_self_signed_cert(
            cert_path,
            key_path,
            hostnames=hostnames,
            ip_addresses=ips,
            days=int(args.days or 365),
        )
        print(json.dumps({"generated": True, "certificate": info}, indent=2))
        return 0
    return 1


def _cmd_scheduler(args: argparse.Namespace) -> int:
    """Manage native Windows Task Scheduler jobs for LoreLock."""
    ws_mod = importlib.import_module("windows_scheduler")
    action = args.scheduler_action
    if action == "status":
        print(json.dumps(ws_mod.get_scheduler_overview(REPO_ROOT), indent=2))
        return 0
    if action == "install":
        if args.target == "server":
            res = ws_mod.install_logon_server_task(
                REPO_ROOT,
                host=args.host,
                port=args.port,
                tls=bool(args.tls),
                require_auth=bool(args.require_auth),
                lan=bool(args.lan),
                dry_run=bool(args.dry_run),
            )
        else:
            res = ws_mod.install_tracker_task(
                REPO_ROOT,
                interval_minutes=int(args.interval),
                dry_run=bool(args.dry_run),
            )
        print(json.dumps(res, indent=2))
        return 0 if res.get("ok", True) else 1
    if action == "remove":
        res = (
            ws_mod.remove_logon_server_task(dry_run=bool(args.dry_run))
            if args.target == "server"
            else ws_mod.remove_tracker_task(dry_run=bool(args.dry_run))
        )
        print(json.dumps(res, indent=2))
        return 0 if res.get("ok", True) else 1
    if action == "run-now":
        name = ws_mod.TASK_NAME_SERVER if args.target == "server" else ws_mod.TASK_NAME_TRACKER
        res = ws_mod.run_task_now(name)
        print(json.dumps(res, indent=2))
        return 0 if res.get("ok", True) else 1
    return 1


def _cmd_db(args: argparse.Namespace) -> int:
    """Manage SQLite WAL index, workspace sync, and FTS5 full-text search."""
    db_mod = importlib.import_module("server.db")
    db = db_mod.LoreLockDB(REPO_ROOT)
    action = args.db_action
    if action == "status":
        print(json.dumps(db.status(), ensure_ascii=False, indent=2))
        return 0
    if action == "sync":
        summary = db.sync_from_workspace(REPO_ROOT)
        print(json.dumps({"synced": True, "summary": summary, "status": db.status()}, ensure_ascii=False, indent=2))
        return 0
    if action == "search":
        hits = db.fts_search(args.query, slug=args.slug, limit=int(args.limit))
        print(json.dumps({"query": args.query, "hits": hits, "count": len(hits)}, ensure_ascii=False, indent=2))
        return 0
    return 1


def _cmd_ocr(args: argparse.Namespace) -> int:
    """Import scanned novel pages, manga/manhwa panels, or CBZ/ZIP archives via OCR."""
    ocr_mod = importlib.import_module("ocr_import")
    in_path = Path(args.path).expanduser().resolve()
    if not in_path.exists():
        print(f"FAIL: Path not found: {in_path}", file=sys.stderr)
        return 1
    slug = (args.slug or re.sub(r"[^a-z0-9_-]+", "_", in_path.stem.lower()).strip("_-") or "ocr_book")[:48]
    res = ocr_mod.ocr_archive_to_book(
        in_path,
        REPO_ROOT,
        slug=slug,
        source_lang=args.source_lang,
        provider=args.provider,
        model=args.model,
        mode=args.mode,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


def _cmd_install_shortcut(_args: argparse.Namespace) -> int:
    """Create a Windows Desktop shortcut (`LoreLock Studio.lnk`) launching Desktop App mode silently."""
    if os.name != "nt":
        print("FAIL: Desktop .lnk shortcuts are only supported on Windows.", file=sys.stderr)
        return 1

    ps1_path = BUNDLE_ROOT / "lorelock.ps1"
    pythonw_path = BUNDLE_ROOT / ".venv" / "Scripts" / "pythonw.exe"
    icon_path = app_paths.get_web_dir(REPO_ROOT) / "icon.ico"

    if app_paths.is_frozen():
        exe_path = Path(sys.executable).resolve()
        target_path = str(exe_path)
        arguments = ""
        work_dir = str(exe_path.parent)
        icon_source = f"{exe_path},0"
    elif pythonw_path.is_file():
        target_path = str(pythonw_path)
        arguments = "-m src.cli serve --app"
        work_dir = str(REPO_ROOT)
        icon_source = f"{icon_path},0" if icon_path.is_file() else ""
    elif ps1_path.is_file():
        target_path = "powershell.exe"
        arguments = f'-WindowStyle Hidden -ExecutionPolicy Bypass -NoProfile -File "{ps1_path}" -App'
        work_dir = str(REPO_ROOT)
        icon_source = f"{icon_path},0" if icon_path.is_file() else ""
    else:
        print(f"FAIL: Neither {pythonw_path} nor {ps1_path} was found.", file=sys.stderr)
        return 1

    escaped_target = target_path.replace("'", "''")
    escaped_workdir = work_dir.replace("'", "''")
    escaped_icon = icon_source.replace("'", "''")
    icon_line = f"$sc.IconLocation = '{escaped_icon}'; " if icon_source else ""
    escaped_args = arguments.replace("'", "''")

    ps_script = (
        "$desktop = [Environment]::GetFolderPath('Desktop'); "
        "$lnkPath = Join-Path $desktop 'LoreLock Studio.lnk'; "
        "$shell = New-Object -ComObject WScript.Shell; "
        "$sc = $shell.CreateShortcut($lnkPath); "
        f"$sc.TargetPath = '{escaped_target}'; "
        f"$sc.Arguments = '{escaped_args}'; "
        f"$sc.WorkingDirectory = '{escaped_workdir}'; "
        "$sc.Description = 'LoreLock Studio Desktop App'; "
        f"{icon_line}"
        "$sc.Save(); "
        "Write-Output $lnkPath"
    )
    proc = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", ps_script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        **app_paths.subprocess_no_window_kwargs(),
    )
    if proc.returncode != 0:
        err_msg = (proc.stderr or proc.stdout or "Unknown PowerShell error").strip()
        print(f"FAIL: Could not create desktop shortcut: {err_msg}", file=sys.stderr)
        return 1

    created = (proc.stdout or "").strip()
    print(f"Created Desktop shortcut: {created}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    """Build the unified LoreLock CLI parser."""
    try:
        from _version import __version__ as _cli_version
    except ImportError:
        _cli_version = "1.6.0"
    parser = argparse.ArgumentParser(
        prog="lorelock",
        description=f"LoreLock Studio v{_cli_version} — Local-First BYO Multi-Language Novel Translation & Reader Suite",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # serve
    p_serve = sub.add_parser("serve", help="Launch the LoreLock Studio local web UI.")
    p_serve.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1).")
    p_serve.add_argument("--port", type=int, default=8765, help="Bind port (default: 8765).")
    p_serve.add_argument("--open", action="store_true", default=False, help="Open browser automatically.")
    p_serve.add_argument(
        "--app",
        action="store_true",
        default=False,
        help="Launch in standalone desktop app window mode (Edge/Chrome --app).",
    )
    p_serve.add_argument(
        "--lan",
        action="store_true",
        default=False,
        help="Bind to 0.0.0.0 and print LAN + OPDS catalog URLs for mobile devices.",
    )
    p_serve.add_argument(
        "--require-auth",
        action="store_true",
        default=False,
        help="Enforce multi-user RBAC authentication on all non-public routes.",
    )
    p_serve.add_argument(
        "--allow-insecure-lan",
        action="store_true",
        default=False,
        help="Allow LAN mode without RBAC authentication (not recommended).",
    )
    p_serve.add_argument("--tls", action="store_true", default=False, help="Serve over HTTPS/TLS (auto-generates self-signed cert if missing).")
    p_serve.add_argument("--tls-cert", type=Path, default=None, help="Path to custom TLS certificate PEM.")
    p_serve.add_argument("--tls-key", type=Path, default=None, help="Path to custom TLS private key PEM.")
    p_serve.add_argument("--trust-proxy", action="store_true", default=False, help="Trust X-Forwarded-For / X-Forwarded-Proto and SSO proxy headers.")
    p_serve.add_argument("--rate-limit-rpm", type=int, default=0, help="Optional per-IP API rate limit (req/min, 0 = disabled).")

    # doctor
    sub.add_parser("doctor", help="Check Python environment, API keys, and workspace files.")

    # status
    p_status = sub.add_parser("status", help="Show formatted status dashboard from factory_state.json.")
    p_status.add_argument(
        "--state-file",
        type=Path,
        default=REPO_ROOT / "work" / "factory_state.json",
        help="Path to factory_state.json.",
    )
    p_status.add_argument(
        "--catalog",
        type=Path,
        default=REPO_ROOT / "catalog.json",
        help="Path to catalog.json.",
    )
    p_status.add_argument(
        "--all",
        action="store_true",
        default=False,
        help="Also include unstarted books from catalog.json.",
    )

    # catalog
    p_catalog = sub.add_parser("catalog", help="Manage books in catalog.json.")
    p_catalog.add_argument(
        "--catalog",
        type=Path,
        default=REPO_ROOT / "catalog.json",
        help="Path to catalog.json.",
    )
    cat_sub = p_catalog.add_subparsers(dest="catalog_action", required=True)
    cat_sub.add_parser("list", help="List all books in catalog.json.")
    p_cat_add = cat_sub.add_parser("add", help="Add a book entry to catalog.json.")
    p_cat_add.add_argument("--slug", required=True, help="ASCII slug identifier.")
    p_cat_add.add_argument("--zh-title", required=True, help="Original Chinese title.")
    p_cat_add.add_argument("--en-title", required=True, help="English title.")
    p_cat_add.add_argument("--author", default="Unknown", help="Author name.")
    p_cat_add.add_argument("--genre", default="Unknown", help="Genre / tags.")
    p_cat_add.add_argument("--book-id", default="", help="Optional source book ID.")
    p_cat_rm = cat_sub.add_parser("remove", help="Remove a book entry from catalog.json.")
    p_cat_rm.add_argument("slug", help="Slug to remove.")

    # estimate
    p_est = sub.add_parser("estimate", help="Estimate translation token & USD cost.")
    p_est.add_argument("--slug", type=str, default=None, help="Book slug in work/ or raw/.")
    p_est.add_argument("--chapters", type=int, default=None, help="Chapter count.")
    p_est.add_argument("--hanzi", type=int, default=None, help="Total Hanzi characters.")
    p_est.add_argument(
        "--provider",
        type=str,
        choices=list(llm_client.PROVIDERS),
        default="anthropic",
        help='Pass 2 provider (default: "anthropic").',
    )
    p_est.add_argument(
        "--batch",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Include 50%% batch discount where supported (default: True).",
    )
    p_est.add_argument(
        "--service-tier",
        type=str,
        choices=["standard", "flex"],
        default="standard",
        help="Service tier for synchronous calls.",
    )
    p_est.add_argument("--subtext-scout", action="store_true", default=False)
    p_est.add_argument("--literary-escalation", action="store_true", default=False)
    p_est.add_argument(
        "--compare",
        action="store_true",
        default=False,
        help="Print a comparison table across provider profiles.",
    )

    # export
    p_export = sub.add_parser("export", help="Export translated book to EPUB, HTML, or bilingual formats.")
    p_export.add_argument("--slug", required=True, help="Book slug in work/<slug>/.")
    p_export.add_argument(
        "--format",
        choices=list(EXPORT_FORMATS),
        default="all",
        help="Export format (default: all).",
    )
    p_export.add_argument(
        "--auto-cover",
        action="store_true",
        default=False,
        help="Auto-generate cover.png if missing.",
    )
    p_export.add_argument(
        "--target-lang",
        choices=list(lang_profiles.SUPPORTED_TARGET_LANGS),
        default=None,
        help="Optional target language code (controls RTL & localization).",
    )

    # cover
    p_cover = sub.add_parser("cover", help="Generate a PNG cover image for a book.")
    p_cover.add_argument("--slug", required=True, help="Book slug.")
    p_cover.add_argument(
        "--theme",
        choices=list(COVER_THEMES),
        default="auto",
        help="Cover visual theme (default: auto).",
    )
    p_cover.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Optional output PNG path (default: work/<slug>/cover.png).",
    )

    # import
    p_import = sub.add_parser("import", help="Import a local novel file (.txt/.md/.epub/.zip) into raw/ and catalog.")
    p_import.add_argument("path", help="Path to local novel file.")
    p_import.add_argument("--slug", type=str, default=None, help="Target book slug.")
    p_import.add_argument("--en-title", type=str, default=None, help="English title.")
    p_import.add_argument("--zh-title", type=str, default=None, help="Original title.")
    p_import.add_argument("--author", type=str, default=None, help="Author name.")
    p_import.add_argument("--genre", type=str, default=None, help="Genre / tags.")
    p_import.add_argument(
        "--source-lang",
        choices=["auto", *lang_profiles.SUPPORTED_SOURCE_LANGS],
        default="auto",
        help="Source language (default: auto).",
    )
    p_import.add_argument("--no-register", action="store_true", default=False, help="Do not add to catalog.json.")

    # auth
    p_auth = sub.add_parser("auth", help="Manage multi-user authentication and RBAC roles.")
    auth_sub = p_auth.add_subparsers(dest="auth_action", required=True)
    p_auth_init = auth_sub.add_parser("init", help="Create the initial admin account.")
    p_auth_init.add_argument("--username", required=True, help="Admin username.")
    p_auth_init.add_argument("--password", required=True, help="Admin password (min 6 chars).")
    p_auth_init.add_argument("--display-name", default="", help="Optional display name.")
    p_auth_init.add_argument("--no-enable", action="store_true", default=False, help="Create admin without immediately enforcing auth.")
    p_auth_add = auth_sub.add_parser("add-user", help="Add a user account.")
    p_auth_add.add_argument("--username", required=True, help="Username.")
    p_auth_add.add_argument("--password", required=True, help="Password (min 6 chars).")
    p_auth_add.add_argument("--role", choices=["reader", "editor", "admin"], default="reader", help="RBAC role (default: reader).")
    p_auth_add.add_argument("--display-name", default="", help="Optional display name.")
    auth_sub.add_parser("list-users", help="List configured users.")
    auth_sub.add_parser("enable", help="Enable authentication enforcement.")
    auth_sub.add_parser("disable", help="Disable authentication enforcement.")
    p_auth_rt = auth_sub.add_parser("reset-token", help="Create a one-time password reset token for a user.")
    p_auth_rt.add_argument("--username", required=True, help="Target username.")
    p_auth_rt.add_argument("--ttl", type=int, default=30, help="Token TTL in minutes (default: 30).")
    p_auth_rp = auth_sub.add_parser("reset-password", help="Redeem a one-time password reset token.")
    p_auth_rp.add_argument("--token", required=True, help="One-time reset token.")
    p_auth_rp.add_argument("--password", required=True, help="New password (min 6 chars).")

    # audiobook
    p_ab = sub.add_parser("audiobook", help="Synthesize and package MP3 ZIP and chaptered M4B audiobooks.")
    p_ab.add_argument("--slug", default="", help="Book slug in work/<slug>/.")
    p_ab.add_argument(
        "--backend",
        choices=["edge", "openai", "gemini", "sapi", "silent", "piper", "kokoro", "elevenlabs", "openai_compat", "qwen3_tts", "chatterbox"],
        default="edge",
        help="TTS backend (default: edge).",
    )
    p_ab.add_argument("--voice", default=None, help="TTS voice identifier.")
    p_ab.add_argument("--model", default=None, help="Optional TTS model override.")
    p_ab.add_argument("--format", dest="fmt", choices=["m4b", "mp3_zip", "both"], default="both", help="Output package format (default: both).")
    p_ab.add_argument("--chapters", default="all", help="Chapter selection ('all' or slice like '1-5').")
    p_ab.add_argument("--rate", default="+0%", help="Speech rate adjustment (e.g. +10%%).")
    p_ab.add_argument("--bitrate", default="96k", help="M4B AAC bitrate (default: 96k).")
    p_ab.add_argument("--force", action="store_true", default=False, help="Re-synthesize cached chapter MP3s.")
    p_ab.add_argument("--multi-voice", action="store_true", default=False, help="Enable multi-voice character casting.")
    p_ab.add_argument("--llm-dialogue-tagger", action="store_true", default=False, help="Refine multi-voice dialogue attribution with a fast LLM pass.")
    p_ab.add_argument("--tagger-provider", default="anthropic", help="LLM provider for dialogue tagging (anthropic, gemini, deepseek, local, openai).")
    p_ab.add_argument("--tagger-model", default=None, help="Optional LLM model override for dialogue tagging.")
    p_ab.add_argument("--ambient-audio", type=Path, default=None, help="Optional ambient background audio track.")
    p_ab.add_argument("--ambient-volume", type=float, default=0.12, help="Ambient mix volume (default: 0.12).")
    p_ab.add_argument("--intro-chime", action="store_true", default=False, help="Prepend subtle chapter intro chime.")
    p_ab.add_argument("--no-loudnorm", action="store_true", default=False, help="Disable FFmpeg EBU R128 loudness normalization during mastering.")
    p_ab.add_argument("--instructions", default=None, help="Optional voice design / style instructions (e.g. for Qwen3-TTS).")
    p_ab.add_argument("--workers", type=int, default=1, help="Parallel chapter synthesis workers (1-8, default: 1).")
    p_ab.add_argument("--list-backends", action="store_true", default=False, help="Print available TTS backends and voices.")

    # analytics
    p_analytics = sub.add_parser("analytics", help="Show factory or book analytics, or export CSV.")
    p_analytics.add_argument("--slug", type=str, default=None, help="Optional book slug for character/book analytics.")
    p_analytics.add_argument("--csv", type=Path, default=None, help="Write factory analytics CSV to file.")

    # search
    p_search = sub.add_parser("search", help="Search across Story Bibles, translated chapters, and raw sources.")
    p_search.add_argument("query", help="Search query string.")
    p_search.add_argument(
        "--scope",
        choices=["all", "bible", "translations", "raw"],
        default="all",
        help="Search scope (default: all).",
    )
    p_search.add_argument("--slug", type=str, default=None, help="Restrict search to a single book slug.")
    p_search.add_argument("--limit", type=int, default=50, help="Max results (default: 50).")

    # sync
    p_sync = sub.add_parser("sync", help="Sync exported books to an external folder (e.g. OneDrive, e-reader).")
    p_sync.add_argument("--target", required=True, help="Destination directory path.")
    p_sync.add_argument("--slug", type=str, default=None, help="Optional single book slug to sync.")
    p_sync.add_argument(
        "--formats",
        type=str,
        default="epub",
        help="Comma-separated formats to sync (e.g. epub,html; default: epub).",
    )

    # bundle
    p_bundle = sub.add_parser("bundle", help="Export or import portable .lorelock.zip project bundles.")
    bundle_sub = p_bundle.add_subparsers(dest="bundle_action", required=True)
    p_b_exp = bundle_sub.add_parser("export", help="Export a book project to a .lorelock.zip archive.")
    p_b_exp.add_argument("--slug", required=True, help="Book slug to export.")
    p_b_exp.add_argument("--out", type=Path, default=None, help="Output .lorelock.zip path.")
    p_b_imp = bundle_sub.add_parser("import", help="Import a .lorelock.zip archive into the workspace.")
    p_b_imp.add_argument("path", help="Path to .lorelock.zip bundle.")
    p_b_imp.add_argument("--overwrite", action="store_true", default=False, help="Overwrite existing files.")

    # opds-info
    p_opds = sub.add_parser("opds-info", help="Print LAN URL and OPDS catalog URLs for mobile readers.")
    p_opds.add_argument("--port", type=int, default=8765, help="Studio port (default: 8765).")

    # install-shortcut
    sub.add_parser("install-shortcut", help="Create a Windows Desktop shortcut for LoreLock Studio.")

    # tls
    p_tls = sub.add_parser("tls", help="Inspect or generate self-signed HTTPS/TLS certificates.")
    tls_sub = p_tls.add_subparsers(dest="tls_action", required=True)
    p_tls_st = tls_sub.add_parser("status", help="Inspect current TLS certificate status.")
    p_tls_st.add_argument("--cert", type=Path, default=None, help="Optional certificate PEM path.")
    p_tls_st.add_argument("--key", type=Path, default=None, help="Optional private key PEM path.")
    p_tls_gen = tls_sub.add_parser("generate", help="Generate a self-signed TLS certificate.")
    p_tls_gen.add_argument("--cert", type=Path, default=None, help="Output certificate PEM path.")
    p_tls_gen.add_argument("--key", type=Path, default=None, help="Output private key PEM path.")
    p_tls_gen.add_argument("--hostnames", default="", help="Comma-separated extra SAN hostnames.")
    p_tls_gen.add_argument("--ips", default="", help="Comma-separated extra SAN IP addresses.")
    p_tls_gen.add_argument("--days", type=int, default=365, help="Validity period in days (default: 365).")

    # scheduler
    p_sched = sub.add_parser("scheduler", help="Manage native Windows Task Scheduler jobs.")
    sched_sub = p_sched.add_subparsers(dest="scheduler_action", required=True)
    sched_sub.add_parser("status", help="Show status of LoreLock Windows scheduled tasks.")
    p_sch_inst = sched_sub.add_parser("install", help="Register tracker or server logon task in Windows Task Scheduler.")
    p_sch_inst.add_argument("--target", choices=["tracker", "server"], default="tracker")
    p_sch_inst.add_argument("--interval", type=int, default=60, help="Tracker interval in minutes (default: 60).")
    p_sch_inst.add_argument("--host", default="127.0.0.1")
    p_sch_inst.add_argument("--port", type=int, default=8765)
    p_sch_inst.add_argument("--tls", action="store_true", default=False)
    p_sch_inst.add_argument("--require-auth", action="store_true", default=False)
    p_sch_inst.add_argument("--lan", action="store_true", default=False)
    p_sch_inst.add_argument("--dry-run", action="store_true", default=False)
    p_sch_rm = sched_sub.add_parser("remove", help="Remove a LoreLock scheduled task.")
    p_sch_rm.add_argument("--target", choices=["tracker", "server"], default="tracker")
    p_sch_rm.add_argument("--dry-run", action="store_true", default=False)
    p_sch_run = sched_sub.add_parser("run-now", help="Trigger a LoreLock scheduled task immediately.")
    p_sch_run.add_argument("--target", choices=["tracker", "server"], default="tracker")

    # db
    p_db = sub.add_parser("db", help="Manage SQLite WAL database and FTS5 search.")
    db_sub = p_db.add_subparsers(dest="db_action", required=True)
    db_sub.add_parser("status", help="Show SQLite WAL database status and row counts.")
    db_sub.add_parser("sync", help="Synchronize catalog and translated chapters into SQLite FTS5.")
    p_db_search = db_sub.add_parser("search", help="Run FTS5 full-text search across translated chapters.")
    p_db_search.add_argument("query", help="Search query string.")
    p_db_search.add_argument("--slug", default=None, help="Optional book slug filter.")
    p_db_search.add_argument("--limit", type=int, default=20, help="Max results (default: 20).")

    # ocr
    p_ocr = sub.add_parser("ocr", help="OCR scanned pages, manga/manhwa panels, or CBZ archives into a novel.")
    p_ocr.add_argument("path", help="Image file, folder of images, or .cbz/.zip archive.")
    p_ocr.add_argument("--slug", default=None, help="Target book slug.")
    p_ocr.add_argument("--source-lang", choices=["auto", *lang_profiles.SUPPORTED_SOURCE_LANGS], default="auto")
    p_ocr.add_argument("--provider", choices=["gemini", "anthropic", "openai", "deepseek", "local", "tesseract"], default="gemini")
    p_ocr.add_argument("--model", default=None, help="Optional Vision model override.")
    p_ocr.add_argument("--mode", choices=["novel_page", "manga_panel"], default="novel_page")

    # Thin pass-through wrappers (add_help=False so --help forwards cleanly)
    for name, help_text in (
        ("ingest", "Run 01_ingest.py to slice a raw Chinese .txt novel."),
        ("bible", "Run 02_story_bible.py to build/resume a Story Bible."),
        ("translate", "Run 03_translate.py to translate chapters."),
        ("repair", "Repair critical defects (--slug <slug> or 03_translate.py flags)."),
        ("audit", "Run 05_audit.py post-translation quality audit."),
        ("factory", "Run 06_factory.py multi-novel orchestrator."),
    ):
        p_wrap = sub.add_parser(name, add_help=False, help=help_text)
        p_wrap.add_argument("rest", nargs=argparse.REMAINDER)

    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for LoreLock Studio."""
    _ensure_stdio_for_windowless()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8")

    _load_env()
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if raw_argv:
        if raw_argv[0] == "repair":
            return _cmd_repair(raw_argv[1:])
        if raw_argv[0] in SCRIPT_MAP:
            return _cmd_forward_script(SCRIPT_MAP[raw_argv[0]], raw_argv[1:])

    parser = build_parser()
    args = parser.parse_args(argv)

    cmd = args.command
    if cmd == "serve":
        return _cmd_serve(args)
    if cmd == "doctor":
        return _cmd_doctor(args)
    if cmd == "status":
        return _cmd_status(args)
    if cmd == "catalog":
        return _cmd_catalog(args)
    if cmd == "estimate":
        return _cmd_estimate(args)
    if cmd == "export":
        return _cmd_export(args)
    if cmd == "cover":
        return _cmd_cover(args)
    if cmd == "import":
        return _cmd_import(args)
    if cmd == "auth":
        return _cmd_auth(args)
    if cmd == "audiobook":
        return _cmd_audiobook(args)
    if cmd == "analytics":
        return _cmd_analytics(args)
    if cmd == "search":
        return _cmd_search(args)
    if cmd == "sync":
        return _cmd_sync(args)
    if cmd == "bundle":
        return _cmd_bundle(args)
    if cmd == "opds-info":
        return _cmd_opds_info(args)
    if cmd == "install-shortcut":
        return _cmd_install_shortcut(args)
    if cmd == "tls":
        return _cmd_tls(args)
    if cmd == "scheduler":
        return _cmd_scheduler(args)
    if cmd == "db":
        return _cmd_db(args)
    if cmd == "ocr":
        return _cmd_ocr(args)

    parser.print_help()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
