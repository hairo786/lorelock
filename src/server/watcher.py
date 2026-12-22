"""Thread-safe background inbox folder watcher for LoreLock Studio."""

from __future__ import annotations

import shutil
import sys
import threading
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_SRC_DIR = Path(__file__).resolve().parent.parent
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

import acquirer  # noqa: E402
from .store import resolve_contained_path  # noqa: E402

TEMP_SUFFIXES: tuple[str, ...] = (
    ".part",
    ".tmp",
    ".crdownload",
    ".partial",
    ".download",
)
MAX_RECENT_EVENTS = 100


def _utc_now_iso() -> str:
    """Return an ISO-8601 UTC timestamp string."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _is_temp_or_hidden(path: Path) -> bool:
    """Return True if filename is hidden or carries an in-progress download/temp suffix."""
    name = path.name
    if not name or name.startswith(".") or name.startswith("~"):
        return True
    name_lower = name.lower()
    if any(name_lower.endswith(sfx) for sfx in TEMP_SUFFIXES):
        return True
    if ".tmp." in name_lower:
        return True
    return False


class InboxWatcher:
    """Polls `raw/_inbox` for incoming novel archives/files and imports them safely."""

    def __init__(
        self,
        root_dir: Path,
        job_manager: Any,
        *,
        poll_interval: float = 10.0,
    ) -> None:
        interval = float(poll_interval)
        if interval <= 0:
            raise ValueError("poll_interval must be greater than 0.")

        self.root_dir = Path(root_dir).resolve()
        self.inbox_dir = resolve_contained_path(self.root_dir, "raw", "_inbox")
        self.processed_dir = resolve_contained_path(self.inbox_dir, "_processed")
        self.job_manager = job_manager

        self.poll_interval = interval
        self.auto_launch = False

        self._lock = threading.RLock()
        self._scan_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._processed_count = 0
        self._recent_events: deque[dict[str, Any]] = deque(maxlen=MAX_RECENT_EVENTS)

    def status(self) -> dict[str, Any]:
        """Return current watcher status and recent import events."""
        with self._lock:
            running = (
                self._thread is not None
                and self._thread.is_alive()
                and not self._stop_event.is_set()
            )
            return {
                "running": running,
                "auto_launch": self.auto_launch,
                "poll_interval": self.poll_interval,
                "inbox_dir": str(self.inbox_dir),
                "processed_count": self._processed_count,
                "recent_events": list(self._recent_events),
            }

    def start(
        self,
        auto_launch: bool = False,
        poll_interval: float | None = None,
    ) -> dict[str, Any]:
        """Start the background watcher daemon thread (or update settings if already running)."""
        with self._lock:
            self.auto_launch = bool(auto_launch)
            if poll_interval is not None:
                parsed = float(poll_interval)
                if parsed <= 0:
                    raise ValueError("poll_interval must be greater than 0.")
                self.poll_interval = parsed

            self.inbox_dir.mkdir(parents=True, exist_ok=True)
            if self._thread is None or not self._thread.is_alive():
                self._stop_event.clear()
                self._thread = threading.Thread(
                    target=self._run_loop,
                    name="lorelock-inbox-watcher",
                    daemon=True,
                )
                self._thread.start()
            return self.status()

    def stop(self) -> dict[str, Any]:
        """Signal the watcher thread to stop and wait briefly for clean exit."""
        with self._lock:
            self._stop_event.set()
            thread = self._thread

        if thread is not None and thread.is_alive():
            thread.join(timeout=5.0)

        with self._lock:
            if self._thread is thread and (thread is None or not thread.is_alive()):
                self._thread = None
            return self.status()

    def _run_loop(self) -> None:
        """Background polling loop."""
        while not self._stop_event.is_set():
            try:
                self.scan_once()
            except Exception:
                pass
            with self._lock:
                interval = self.poll_interval
            self._stop_event.wait(timeout=interval)

    def _next_processed_path(self, filename: str) -> Path:
        """Return a collision-free destination path inside `raw/_inbox/_processed`."""
        clean_name = Path(filename).name
        candidate = resolve_contained_path(self.processed_dir, clean_name)
        if not candidate.exists():
            return candidate

        stem = Path(clean_name).stem
        suffix = Path(clean_name).suffix
        counter = 1
        while True:
            numbered = resolve_contained_path(self.processed_dir, f"{stem}_{counter}{suffix}")
            if not numbered.exists():
                return numbered
            counter += 1

    def scan_once(self) -> list[dict[str, Any]]:
        """Scan `raw/_inbox` once, import ready files, move to `_processed`, and optionally launch factory jobs."""
        with self._scan_lock:
            if not self.inbox_dir.is_dir():
                return []

            events: list[dict[str, Any]] = []
            candidates = sorted(self.inbox_dir.iterdir(), key=lambda p: p.name.lower())

            for candidate in candidates:
                if candidate.name == "_processed" or not candidate.is_file():
                    continue
                if _is_temp_or_hidden(candidate):
                    continue
                if candidate.suffix.lower() not in acquirer.SUPPORTED_IMPORT_EXTENSIONS:
                    continue

                try:
                    stat1 = candidate.stat()
                    if stat1.st_size <= 0:
                        continue
                    # Brief stability check to avoid ingesting files still mid-copy
                    import time as _t

                    _t.sleep(0.05)
                    stat2 = candidate.stat()
                    if stat2.st_size != stat1.st_size or stat2.st_mtime_ns != stat1.st_mtime_ns:
                        continue
                    raw_bytes = candidate.read_bytes()
                except OSError:
                    continue

                try:
                    imported = acquirer.import_novel_source(
                        root_dir=self.root_dir,
                        filename=candidate.name,
                        raw_bytes=raw_bytes,
                        register_catalog=True,
                    )
                    self.processed_dir.mkdir(parents=True, exist_ok=True)
                    dest_path = self._next_processed_path(candidate.name)
                    shutil.move(str(candidate), str(dest_path))

                    job_id: str | None = None
                    with self._lock:
                        should_launch = self.auto_launch
                    if should_launch and self.job_manager is not None:
                        job = self.job_manager.start_job(
                            "factory",
                            slug=imported["slug"],
                            options={},
                        )
                        if isinstance(job, dict) and job.get("job_id"):
                            job_id = str(job["job_id"])

                    event: dict[str, Any] = {
                        "timestamp": _utc_now_iso(),
                        "filename": candidate.name,
                        "slug": imported["slug"],
                        "status": "imported",
                        "chapters_detected": imported["chapters_detected"],
                    }
                    if job_id is not None:
                        event["job_id"] = job_id

                    with self._lock:
                        self._processed_count += 1
                        self._recent_events.append(event)
                    events.append(event)
                except Exception as exc:
                    err_event: dict[str, Any] = {
                        "timestamp": _utc_now_iso(),
                        "filename": candidate.name,
                        "slug": None,
                        "status": "error",
                        "chapters_detected": 0,
                        "error": str(exc),
                    }
                    with self._lock:
                        self._recent_events.append(err_event)
                    events.append(err_event)

            return events
