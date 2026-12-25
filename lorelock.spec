# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for building the standalone Windows LoreLock Studio bundle."""

import importlib.util
import sys
from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = Path(SPECPATH).resolve()
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

SRC_MODULES = [
    "00_smoke_test",
    "01_ingest",
    "02_story_bible",
    "03_translate",
    "04_export_epub",
    "05_audit",
    "06_factory",
    "_version",
    "acquirer",
    "analytics",
    "app_paths",
    "audiobook",
    "audiobook_cast",
    "bilingual_epub",
    "cli",
    "cost_estimator",
    "cover_generator",
    "demo_book",
    "desktop_main",
    "exporters",
    "glossary_packs",
    "importers",
    "lang_profiles",
    "llm_client",
    "llm_judge",
    "ocr_import",
    "prompt_profiles",
    "pronunciation",
    "qa_utils",
    "qrcode_svg",
    "secret_store",
    "series_tm",
    "smil_epub",
    "windows_scheduler",
    "windows_tray",
]

hidden_imports = list(SRC_MODULES)
for pkg in ("server", "translate", "google.genai", "anthropic", "openai", "pydantic", "defusedxml", "cryptography", "edge_tts", "aiohttp"):
    hidden_imports.extend(collect_submodules(pkg))
if importlib.util.find_spec("PIL") is not None:
    hidden_imports.extend(collect_submodules("PIL"))
hidden_imports.extend(["dotenv", "bs4", "pypdf", "requests", "sqlite3", "ssl"])
# Deduplicate while preserving order
hidden_imports = list(dict.fromkeys(hidden_imports))

datas = [
    (str(ROOT / "web"), "web"),
    (str(ROOT / "calques.json"), "."),
    (str(ROOT / "calques_ja.json"), "."),
    (str(ROOT / "calques_ko.json"), "."),
]
for py_file in sorted((ROOT / "src").rglob("*.py")):
    if "__pycache__" in py_file.parts:
        continue
    datas.append((str(py_file), str(py_file.relative_to(ROOT).parent)))
datas.extend(collect_data_files("certifi"))

a = Analysis(
    [str(ROOT / "src" / "desktop_main.py")],
    pathex=[str(ROOT), str(ROOT / "src")],
    binaries=[],
    datas=datas,
    hiddenimports=hidden_imports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["pytest", "tkinter", "matplotlib", "numpy", "pandas"],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="LoreLockStudio",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=True,
    icon=str(ROOT / "web" / "icon.ico"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="LoreLockStudio",
)
