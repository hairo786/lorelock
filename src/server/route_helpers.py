"""Shared helper functions and constants for LoreLockServer route mixins."""

from __future__ import annotations

import importlib
import inspect
import re
import sys
from pathlib import Path
from typing import Any

try:
    from .._version import __version__
except ImportError:
    try:
        from _version import __version__
    except ImportError:
        _src_dir = str(Path(__file__).resolve().parent.parent)
        if _src_dir not in sys.path:
            sys.path.insert(0, _src_dir)
        from _version import __version__

SERVER_VERSION = __version__
HANZI_CHAR_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
WORD_COUNT_RE = re.compile(r"\b[A-Za-z0-9]+(?:['’-][A-Za-z0-9]+)*\b")


def _bind_and_call(fn: Any, candidates: dict[str, Any]) -> Any:
    """Bind matching keyword arguments from `candidates` to `fn` and call it."""
    sig = inspect.signature(fn)
    has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
    if has_var_kw:
        kwargs = {k: v for k, v in candidates.items() if v is not None}
    else:
        kwargs = {
            k: v
            for k, v in candidates.items()
            if k in sig.parameters and v is not None
        }
    return fn(**kwargs)


def _try_delegate(
    module_name: str,
    fn_names: tuple[str, ...],
    candidates: dict[str, Any],
) -> tuple[bool, Any]:
    """Try invoking the first available function from `module_name`."""
    try:
        mod = importlib.import_module(module_name)
    except ImportError:
        return False, None

    for name in fn_names:
        fn = getattr(mod, name, None)
        if callable(fn):
            return True, _bind_and_call(fn, candidates)
    return False, None


def _rebuild_translated_md(chapters: list[dict[str, Any]]) -> str:
    """Render combined `translated.md` from translated chapter records."""
    sorted_chapters = sorted(chapters, key=lambda c: int(c.get("index", 0)))
    blocks = [
        str(ch.get("translation", "")).strip()
        for ch in sorted_chapters
        if str(ch.get("translation", "")).strip()
    ]
    return ("\n\n".join(blocks) + "\n") if blocks else ""
