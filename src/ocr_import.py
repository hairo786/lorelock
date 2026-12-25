"""Vision LLM and local Tesseract OCR importer for novel page images and CBZ/ZIP manga archives."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import random
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

from google import genai
from google.genai import errors as genai_errors
from google.genai import types
from openai import OpenAI

_SRC_DIR = Path(__file__).resolve().parent
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

import acquirer  # noqa: E402
import app_paths  # noqa: E402
import lang_profiles  # noqa: E402
import llm_client  # noqa: E402
from server.store import (  # noqa: E402
    atomic_write_json,
    atomic_write_text,
    resolve_contained_path,
    validate_slug,
)

OCR_PROVIDERS: tuple[str, ...] = (
    "gemini",
    "anthropic",
    "openai",
    "deepseek",
    "local",
    "tesseract",
)
OCR_MODES: tuple[str, ...] = ("novel_page", "manga_panel")
MAX_OCR_RETRY_ATTEMPTS = 5
DEFAULT_OCR_WORKERS = 3
_ANTHROPIC_SUPPORTED_MIMES = frozenset(
    {"image/png", "image/jpeg", "image/gif", "image/webp"}
)
_CONVERTIBLE_LEGACY_MIMES = frozenset({"image/bmp", "image/tiff"})

IMAGE_MIME_BY_EXT: dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".bmp": "image/bmp",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
}

_EXT_BY_MIME: dict[str, str] = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/webp": ".webp",
    "image/bmp": ".bmp",
    "image/tiff": ".tiff",
}

_TESSERACT_LANG_MAP: dict[str, str] = {
    "auto": "eng+chi_sim+jpn+kor",
    "zh": "chi_sim+chi_tra",
    "ja": "jpn",
    "ko": "kor",
    "en": "eng",
    "es": "spa",
    "fr": "fra",
    "de": "deu",
    "pt": "por",
    "it": "ita",
    "ru": "rus",
    "ar": "ara",
    "id": "ind",
    "vi": "vie",
}


def _build_ocr_prompt(mode: str, source_lang: str) -> str:
    """Build Vision LLM prompt for novel page prose or manga/comic panel extraction."""
    lang_hint = (
        ""
        if source_lang == "auto"
        else f" The source language is {lang_profiles.get_language_profile(source_lang).name}."
    )
    if mode == "manga_panel":
        return (
            "Extract all text from this comic/manga page in accurate reading order."
            f"{lang_hint} Format each panel sequentially starting with `[Panel N]` "
            "(e.g., `[Panel 1]`), include speaker labels when clear (e.g., `Speaker: \"...\"`), "
            "and tag sound effects as `[SFX: ...]`. "
            "Output ONLY the transcribed original-language text with zero translation or commentary."
        )
    return (
        "Transcribe all printed prose text from this novel page image in accurate reading order "
        "(handling vertical or horizontal text naturally)."
        f"{lang_hint} Preserve chapter titles, paragraph breaks, and quotation punctuation cleanly. "
        "Output ONLY the transcribed original-language text with zero translation, headers, or commentary."
    )


def _resolve_tesseract_lang(source_lang: str) -> str:
    """Map normalized source language code to a Tesseract `-l` language argument."""
    return _TESSERACT_LANG_MAP.get(source_lang, "eng")


def _extract_gemini_text_and_usage(response: Any) -> tuple[str, dict[str, int]]:
    """Extract text and token counts from a google-genai GenerateContentResponse."""
    text = str(getattr(response, "text", None) or "").strip()
    usage = llm_client.extract_gemini_usage(response)
    return text, usage


def _is_retryable_ocr_error(exc: Exception) -> bool:
    """Return True for transient HTTP 429/5xx/529 or network/timeout errors across OCR providers."""
    if isinstance(exc, (ValueError, FileNotFoundError, llm_client.AnthropicRefusalError)):
        return False
    if llm_client._is_retryable_openai_error(exc) or llm_client._is_retryable_anthropic_error(exc):
        return True
    retry_codes = (429, 500, 502, 503, 504, 529)
    if isinstance(exc, genai_errors.APIError):
        code = getattr(exc, "code", None)
        status = str(getattr(exc, "status", "") or "").upper()
        msg = str(exc).upper()
        if code in retry_codes:
            return True
        if (
            any(str(c) in msg for c in retry_codes)
            or "RESOURCE_EXHAUSTED" in status
            or "UNAVAILABLE" in status
            or "INTERNAL" in status
            or "DEADLINE_EXCEEDED" in status
            or "OVERLOADED" in status
        ):
            return True
        return False
    status_code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    if isinstance(status_code, int) and (status_code == 429 or status_code == 529 or status_code >= 500):
        return True
    return isinstance(exc, (TimeoutError, ConnectionError, OSError))


def _call_ocr_with_backoff(
    fn: Any,
    *,
    provider: str,
    max_attempts: int = MAX_OCR_RETRY_ATTEMPTS,
) -> Any:
    """Invoke a vision OCR API call with exponential backoff + jitter on transient 429/5xx errors."""
    for attempt in range(max_attempts + 1):
        llm_client.wait_for_provider_cooldown(provider)
        try:
            return fn()
        except Exception as exc:
            if attempt >= max_attempts or not _is_retryable_ocr_error(exc):
                raise
            delay = min(30.0, (2 ** attempt) + random.uniform(0.0, 1.0))
            retry_after = llm_client._extract_retry_after_seconds(exc)
            if retry_after is not None:
                delay = max(delay, retry_after)
            if llm_client._is_rate_limit_exception(exc) or getattr(exc, "code", None) == 429:
                llm_client.note_provider_rate_limit(provider, delay)
            time.sleep(delay)
    raise RuntimeError("Exhausted OCR API backoff attempts.")


def _prepare_image_for_provider(
    image_bytes: bytes,
    mime_type: str,
    provider: str,
) -> tuple[bytes, str]:
    """Convert BMP/TIFF images cleanly to PNG via PIL when needed (required before Anthropic)."""
    clean_mime = (mime_type or "image/png").strip().lower()
    needs_conversion = (
        (provider == "anthropic" and clean_mime not in _ANTHROPIC_SUPPORTED_MIMES)
        or (provider != "tesseract" and clean_mime in _CONVERTIBLE_LEGACY_MIMES)
    )
    if not needs_conversion:
        return image_bytes, clean_mime

    try:
        from PIL import Image  # type: ignore[import-not-found]
    except ImportError as exc:
        if provider == "anthropic":
            raise ValueError(
                f"Anthropic OCR does not support {clean_mime!r} images directly and Pillow (PIL) "
                "is not installed to convert BMP/TIFF to PNG. Install Pillow (`pip install Pillow`) "
                "or convert the image to PNG/JPEG/WebP before uploading."
            ) from exc
        return image_bytes, clean_mime

    try:
        with Image.open(io.BytesIO(image_bytes)) as img:
            if img.mode not in ("RGB", "RGBA", "L"):
                img = img.convert("RGB")
            buf = io.BytesIO()
            img.save(buf, format="PNG")
            return buf.getvalue(), "image/png"
    except Exception as exc:
        if provider == "anthropic":
            raise ValueError(
                f"Failed to convert {clean_mime!r} image to PNG for Anthropic OCR: {exc}"
            ) from exc
        return image_bytes, clean_mime


def ocr_image_bytes(
    image_bytes: bytes,
    *,
    mime_type: str = "image/png",
    source_lang: str = "auto",
    provider: str = "gemini",
    model: str | None = None,
    mode: str = "novel_page",
    client_override: Any = None,
) -> dict[str, Any]:
    """Run OCR on raw image bytes via Gemini, Anthropic, OpenAI/DeepSeek/local Vision, or Tesseract CLI."""
    if not image_bytes:
        raise ValueError("Image bytes cannot be empty.")
    norm_provider = str(provider or "").strip().lower()
    if norm_provider not in OCR_PROVIDERS:
        raise ValueError(
            f"Unsupported OCR provider {provider!r}. Expected one of: {', '.join(OCR_PROVIDERS)}."
        )
    norm_mode = str(mode or "").strip().lower()
    if norm_mode not in OCR_MODES:
        raise ValueError(
            f"Unsupported OCR mode {mode!r}. Expected one of: {', '.join(OCR_MODES)}."
        )
    norm_lang = lang_profiles.normalize_source_lang(source_lang)
    prepared_bytes, clean_mime = _prepare_image_for_provider(
        image_bytes, mime_type or "image/png", norm_provider
    )
    prompt = _build_ocr_prompt(norm_mode, norm_lang)

    usage: dict[str, int] = {"input": 0, "output": 0, "thought": 0}
    resolved_model = ""
    extracted_text = ""

    if norm_provider == "gemini":
        resolved_model = llm_client.resolve_model("gemini", model)
        client = client_override if client_override is not None else genai.Client()
        part = types.Part.from_bytes(data=prepared_bytes, mime_type=clean_mime)
        response = _call_ocr_with_backoff(
            lambda: client.models.generate_content(
                model=resolved_model,
                contents=[part, prompt],
            ),
            provider="gemini",
        )
        extracted_text, usage = _extract_gemini_text_and_usage(response)
    elif norm_provider == "anthropic":
        resolved_model = llm_client.resolve_model("anthropic", model)
        client = (
            client_override
            if client_override is not None
            else llm_client.get_anthropic_client()
        )
        b64_data = base64.b64encode(prepared_bytes).decode("ascii")
        response = _call_ocr_with_backoff(
            lambda: client.messages.create(
                model=resolved_model,
                max_tokens=4096,
                thinking={"type": "disabled"},
                messages=[
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "image",
                                "source": {
                                    "type": "base64",
                                    "media_type": clean_mime,
                                    "data": b64_data,
                                },
                            },
                            {"type": "text", "text": prompt},
                        ],
                    }
                ],
            ),
            provider="anthropic",
        )
        extracted_text = llm_client.extract_anthropic_text(response).strip()
        usage = llm_client.extract_anthropic_usage(response)
    elif norm_provider in ("openai", "deepseek", "local"):
        if norm_provider == "openai":
            resolved_model = model.strip() if model and model.strip() else "gpt-4o-mini"
            client = (
                client_override
                if client_override is not None
                else llm_client.get_openai_client("openai")
            )
        elif norm_provider == "deepseek":
            resolved_model = llm_client.resolve_model("deepseek", model)
            client = (
                client_override
                if client_override is not None
                else llm_client.get_openai_client("deepseek")
            )
        else:
            resolved_model = llm_client.resolve_model("local", model)
            client = (
                client_override
                if client_override is not None
                else llm_client.get_openai_client("local")
            )
        b64_data = base64.b64encode(prepared_bytes).decode("ascii")
        data_uri = f"data:{clean_mime};base64,{b64_data}"
        response = _call_ocr_with_backoff(
            lambda: client.chat.completions.create(
                model=resolved_model,
                messages=[
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": prompt},
                            {"type": "image_url", "image_url": {"url": data_uri}},
                        ],
                    }
                ],
            ),
            provider=norm_provider,
        )
        extracted_text = llm_client.strip_thinking_and_fences(
            llm_client._extract_choice_text(response)
        )
        usage = llm_client.extract_openai_usage(response)
    else:
        resolved_model = "tesseract"
        tess_lang = _resolve_tesseract_lang(norm_lang)
        ext = _EXT_BY_MIME.get(clean_mime, ".png")
        with tempfile.TemporaryDirectory() as tmpdir:
            img_file = Path(tmpdir) / f"page{ext}"
            img_file.write_bytes(prepared_bytes)
            cmd = ["tesseract", str(img_file), "stdout", "-l", tess_lang]
            try:
                proc = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    check=False,
                    **app_paths.subprocess_no_window_kwargs(),
                )
            except FileNotFoundError as exc:
                raise RuntimeError(
                    "Tesseract OCR CLI ('tesseract') is not installed or not on PATH."
                ) from exc
            if proc.returncode != 0:
                raise RuntimeError(
                    f"Tesseract OCR failed (rc={proc.returncode}): {proc.stderr.strip()}"
                )
            extracted_text = (proc.stdout or "").strip()

    detected_lang = (
        norm_lang
        if norm_lang != "auto"
        else lang_profiles.detect_source_language(extracted_text)
    )
    return {
        "text": extracted_text,
        "provider": norm_provider,
        "model": resolved_model,
        "mode": norm_mode,
        "source_lang": detected_lang,
        "tokens": usage,
    }


def _collect_input_pages(input_path: Path) -> list[tuple[str, bytes, str, str]]:
    """Collect (orig_name, bytes, mime_type, ext) tuples in natural sort order."""
    if not input_path.exists():
        raise FileNotFoundError(f"OCR input path not found: {input_path}")

    pages: list[tuple[str, bytes, str, str]] = []
    if input_path.is_file():
        ext = input_path.suffix.lower()
        if ext in (".cbz", ".zip"):
            with zipfile.ZipFile(input_path, "r") as zf:
                lookup = acquirer._validate_zip_archive(zf)
                member_names = sorted(
                    (
                        name
                        for name in lookup
                        if not acquirer._is_ignored_archive_path(name)
                        and Path(name).suffix.lower() in IMAGE_MIME_BY_EXT
                    ),
                    key=acquirer._natural_sort_key,
                )
                for member in member_names:
                    m_ext = Path(member).suffix.lower()
                    data = acquirer._read_zip_member_bytes(zf, lookup, member)
                    if data is not None:
                        pages.append(
                            (member, data, IMAGE_MIME_BY_EXT[m_ext], m_ext)
                        )
        elif ext in IMAGE_MIME_BY_EXT:
            pages.append(
                (
                    input_path.name,
                    input_path.read_bytes(),
                    IMAGE_MIME_BY_EXT[ext],
                    ext,
                )
            )
        else:
            raise ValueError(
                f"Unsupported OCR input file {input_path.name!r}; expected image or .cbz/.zip archive."
            )
    elif input_path.is_dir():
        candidates: list[Path] = []
        for item in input_path.rglob("*"):
            if not item.is_file():
                continue
            rel = item.relative_to(input_path).as_posix()
            if acquirer._is_ignored_archive_path(rel):
                continue
            if item.suffix.lower() in IMAGE_MIME_BY_EXT:
                candidates.append(item)
        candidates.sort(
            key=lambda p: acquirer._natural_sort_key(p.relative_to(input_path).as_posix())
        )
        for item in candidates:
            ext = item.suffix.lower()
            pages.append(
                (
                    item.relative_to(input_path).as_posix(),
                    item.read_bytes(),
                    IMAGE_MIME_BY_EXT[ext],
                    ext,
                )
            )
    else:
        raise ValueError(f"Unsupported OCR input path: {input_path}")

    if not pages:
        raise ValueError(f"No readable image pages found in: {input_path}")
    return pages


def _load_ocr_checkpoint(checkpoint_path: Path) -> dict[int, dict[str, Any]]:
    """Load completed per-page OCR records from ocr_checkpoint.jsonl, ignoring corrupt tail lines."""
    if not checkpoint_path.is_file():
        return {}
    records: dict[int, dict[str, Any]] = {}
    try:
        raw_lines = checkpoint_path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return {}
    for line in raw_lines:
        stripped = line.strip()
        if not stripped:
            continue
        try:
            obj = json.loads(stripped)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and "page" in obj:
            try:
                page_num = int(obj["page"])
            except (TypeError, ValueError):
                continue
            if page_num >= 1:
                records[page_num] = obj
    return records


def _append_ocr_checkpoint_line(
    checkpoint_path: Path,
    record: dict[str, Any],
    lock: threading.Lock,
) -> None:
    """Thread-safely append one completed OCR page record to ocr_checkpoint.jsonl."""
    line = json.dumps(record, ensure_ascii=False) + "\n"
    with lock:
        checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
        with checkpoint_path.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(line)
            fh.flush()


def ocr_archive_to_book(
    input_path: Path,
    root_dir: Path,
    *,
    slug: str,
    source_lang: str = "auto",
    provider: str = "gemini",
    model: str | None = None,
    mode: str = "novel_page",
    save_illustrations: bool = True,
    en_title: str = "",
    zh_title: str = "",
    author: str = "Unknown",
    genre: str = "",
    register_catalog: bool = True,
    workspace_id: str | None = None,
    client_override: Any = None,
    resume: bool = True,
    workers: int = DEFAULT_OCR_WORKERS,
) -> dict[str, Any]:
    """OCR a single image, folder of images, or CBZ/ZIP archive into raw/<slug>/<slug>.txt + illustrations."""
    resolved_slug = validate_slug(slug)
    root_path = Path(root_dir).resolve()
    pages = _collect_input_pages(Path(input_path))
    norm_provider = str(provider or "").strip().lower()
    norm_mode = str(mode or "").strip().lower()

    work_root = resolve_contained_path(root_path, "work")
    book_work_dir = resolve_contained_path(work_root, resolved_slug)
    book_work_dir.mkdir(parents=True, exist_ok=True)
    checkpoint_path = resolve_contained_path(book_work_dir, "ocr_checkpoint.jsonl")

    illustrations_dir: Path | None = None
    manifest_path: Path | None = None
    if save_illustrations:
        illustrations_dir = resolve_contained_path(book_work_dir, "illustrations")
        illustrations_dir.mkdir(parents=True, exist_ok=True)
        manifest_path = resolve_contained_path(
            illustrations_dir, "illustrations_manifest.json"
        )

    if not resume and checkpoint_path.exists():
        try:
            checkpoint_path.unlink()
        except OSError:
            pass
    prior_pages = _load_ocr_checkpoint(checkpoint_path) if resume else {}

    page_results: dict[int, dict[str, Any]] = {}
    pending_tasks: list[tuple[int, str, bytes, str, str, str]] = []
    resumed_pages = 0

    for page_num, (orig_name, img_bytes, mime_type, ext) in enumerate(pages, start=1):
        sha256_hex = hashlib.sha256(img_bytes).hexdigest()
        cached = prior_pages.get(page_num)
        if (
            cached is not None
            and (not cached.get("source_name") or cached.get("source_name") == orig_name)
            and (not cached.get("sha256") or cached.get("sha256") == sha256_hex)
            and (not cached.get("mode") or cached.get("mode") == norm_mode)
        ):
            page_results[page_num] = {
                "text": str(cached.get("text") or "").strip(),
                "tokens": dict(cached.get("tokens") or {}),
            }
            resumed_pages += 1
        else:
            pending_tasks.append((page_num, orig_name, img_bytes, mime_type, ext, sha256_hex))

    ckpt_lock = threading.Lock()

    def _run_page(task: tuple[int, str, bytes, str, str, str]) -> tuple[int, dict[str, Any]]:
        p_num, o_name, i_bytes, m_type, _ext, sha_hex = task
        ocr_res = ocr_image_bytes(
            i_bytes,
            mime_type=m_type,
            source_lang=source_lang,
            provider=provider,
            model=model,
            mode=mode,
            client_override=client_override,
        )
        txt = str(ocr_res.get("text") or "").strip()
        toks = dict(ocr_res.get("tokens") or {})
        rec = {
            "page": p_num,
            "source_name": o_name,
            "sha256": sha_hex,
            "provider": norm_provider,
            "mode": norm_mode,
            "text": txt,
            "tokens": toks,
        }
        _append_ocr_checkpoint_line(checkpoint_path, rec, ckpt_lock)
        return p_num, {"text": txt, "tokens": toks}

    effective_workers = max(1, int(workers or 1))
    if pending_tasks:
        if effective_workers == 1 or len(pending_tasks) == 1:
            for task in pending_tasks:
                p_num, res_item = _run_page(task)
                page_results[p_num] = res_item
        else:
            with ThreadPoolExecutor(
                max_workers=min(effective_workers, len(pending_tasks))
            ) as executor:
                future_map = {
                    executor.submit(_run_page, task): task[0] for task in pending_tasks
                }
                for future in as_completed(future_map):
                    p_num, res_item = future.result()
                    page_results[p_num] = res_item

    page_texts: list[str] = []
    manifest_pages: list[dict[str, Any]] = []
    total_tokens: dict[str, int] = {"input": 0, "output": 0, "thought": 0}
    total_cached = 0

    for page_num, (orig_name, img_bytes, mime_type, ext) in enumerate(pages, start=1):
        res_item = page_results[page_num]
        txt = str(res_item.get("text") or "").strip()
        if txt:
            page_texts.append(txt)
        toks = res_item.get("tokens") or {}
        total_tokens["input"] += int(toks.get("input", 0))
        total_tokens["output"] += int(toks.get("output", 0))
        total_tokens["thought"] += int(toks.get("thought", 0))
        total_cached += int(toks.get("cached_input", 0))

        if save_illustrations and illustrations_dir is not None:
            img_filename = f"page_{page_num:04d}{ext}"
            img_dest = resolve_contained_path(illustrations_dir, img_filename)
            tmp_img = img_dest.with_suffix(img_dest.suffix + ".tmp")
            tmp_img.write_bytes(img_bytes)
            tmp_img.replace(img_dest)
            manifest_pages.append(
                {
                    "page": page_num,
                    "chapter_index": 1,
                    "filename": img_filename,
                    "source_name": orig_name,
                    "mime_type": mime_type,
                    "caption": f"Page {page_num}",
                }
            )

    if total_cached > 0:
        total_tokens["cached_input"] = total_cached

    combined_text = "\n\n".join(page_texts).strip()
    norm_source = lang_profiles.normalize_source_lang(source_lang)
    resolved_lang = (
        norm_source
        if norm_source != "auto"
        else lang_profiles.detect_source_language(combined_text)
    )

    if save_illustrations and manifest_path is not None:
        atomic_write_json(
            manifest_path,
            {
                "version": 1,
                "slug": resolved_slug,
                "provider": norm_provider,
                "mode": norm_mode,
                "source_lang": resolved_lang,
                "illustrations": list(manifest_pages),
                "pages": list(manifest_pages),
            },
        )

    raw_root = resolve_contained_path(root_path, "raw")
    book_raw_dir = resolve_contained_path(raw_root, resolved_slug)
    raw_path = resolve_contained_path(book_raw_dir, f"{resolved_slug}.txt")
    book_raw_dir.mkdir(parents=True, exist_ok=True)
    atomic_write_text(raw_path, combined_text, backup=raw_path.exists())

    catalog_entry: dict[str, str] | None = None
    if register_catalog:
        catalog_path = resolve_contained_path(root_path, "catalog.json")
        upsert_kwargs: dict[str, Any] = {
            "slug": resolved_slug,
            "zh_title": zh_title.strip() or en_title.strip() or resolved_slug,
            "en_title": en_title.strip() or zh_title.strip() or resolved_slug,
            "author": author.strip() or "Unknown",
            "genre": genre.strip(),
            "source_lang": resolved_lang,
        }
        if workspace_id:
            upsert_kwargs["workspace_id"] = str(workspace_id).strip().lower()
        catalog_entry = acquirer._upsert_catalog_entry(
            catalog_path,
            **upsert_kwargs,
        )

    return {
        "slug": resolved_slug,
        "raw_path": str(raw_path),
        "illustrations_dir": str(illustrations_dir) if illustrations_dir else None,
        "manifest_path": str(manifest_path) if manifest_path else None,
        "checkpoint_path": str(checkpoint_path),
        "page_count": len(pages),
        "resumed_pages": resumed_pages,
        "source_lang": resolved_lang,
        "provider": norm_provider,
        "mode": norm_mode,
        "total_chars": len(combined_text),
        "tokens": total_tokens,
        "catalog_entry": catalog_entry,
    }
