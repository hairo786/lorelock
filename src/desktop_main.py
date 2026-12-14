"""Frozen desktop and internal-worker entrypoint for LoreLock Studio."""

from __future__ import annotations

import errno
import importlib
import os
import sys
import traceback
from pathlib import Path

_BUNDLE_DIR = Path(
    getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent)
).resolve()
_SRC_DIR = (
    _BUNDLE_DIR / "src"
    if (_BUNDLE_DIR / "src").is_dir()
    else Path(__file__).resolve().parent
)

if str(_BUNDLE_DIR) not in sys.path:
    sys.path.insert(0, str(_BUNDLE_DIR))
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

import app_paths  # noqa: E402
import secret_store  # noqa: E402

_ALLOWED_INTERNAL_SCRIPTS: frozenset[str] = frozenset(
    {
        "00_smoke_test",
        "01_ingest",
        "02_story_bible",
        "03_translate",
        "04_export_epub",
        "05_audit",
        "06_factory",
        "audiobook",
    }
)


def _load_data_dotenv() -> None:
    """Load `<data_dir>/.env` and encrypted API secrets into `os.environ`."""
    data_dir = app_paths.get_data_dir()
    try:
        from dotenv import load_dotenv
    except ImportError:
        load_dotenv = None
    env_file = data_dir / ".env"
    if load_dotenv is not None and env_file.is_file():
        load_dotenv(dotenv_path=env_file, override=False)
    secret_store.load_secrets_into_env(data_dir, override=False)


def _safe_print_stderr(msg: str) -> None:
    """Print an error message to stderr without failing if the parent pipe is closed."""
    try:
        print(msg, file=sys.stderr, flush=True)
    except OSError:
        pass


def _is_closed_pipe_error(exc: BaseException) -> bool:
    """Return True for BrokenPipeError / Windows EINVAL (errno 22) when stdout/stderr closes."""
    if isinstance(exc, BrokenPipeError):
        return True
    if isinstance(exc, OSError):
        return getattr(exc, "errno", None) in (errno.EINVAL, errno.EPIPE, 22, 32)
    return False


def _run_internal_script(script_name: str, rest: list[str]) -> int:
    """Execute one bundled pipeline script module with forwarded CLI arguments."""
    _load_data_dotenv()
    mod_name = Path(script_name).stem
    if mod_name not in _ALLOWED_INTERNAL_SCRIPTS:
        _safe_print_stderr(f"FAIL: Unsupported internal script: {script_name}")
        return 2

    prev_argv = list(sys.argv)
    sys.argv = [script_name, *rest]
    try:
        mod = importlib.import_module(mod_name)
        main_fn = getattr(mod, "main")
        try:
            rc = main_fn(rest)
        except TypeError:
            rc = main_fn()
        return int(rc) if rc is not None else 0
    except SystemExit as exc:
        code = exc.code
        if code is None:
            return 0
        if isinstance(code, int):
            return code
        _safe_print_stderr(str(code))
        return 1
    except OSError as exc:
        if _is_closed_pipe_error(exc):
            return 1
        _safe_print_stderr(traceback.format_exc())
        return 1
    except Exception:
        _safe_print_stderr(traceback.format_exc())
        return 1
    finally:
        sys.argv = prev_argv


def main(argv: list[str] | None = None) -> int:
    """Dispatch frozen desktop app launch, internal worker script, or CLI subcommand."""
    args = list(sys.argv[1:] if argv is None else argv)

    if len(args) >= 2 and args[0] == "--internal-script":
        return _run_internal_script(args[1], args[2:])

    if len(args) >= 1 and args[0] == "--internal-cli":
        import cli

        _load_data_dotenv()
        prev_argv = list(sys.argv)
        sys.argv = ["lorelock", *args[1:]]
        try:
            rc = cli.main(args[1:])
            return int(rc) if rc is not None else 0
        except SystemExit as exc:
            return int(exc.code) if isinstance(exc.code, int) else (0 if exc.code is None else 1)
        except OSError as exc:
            if _is_closed_pipe_error(exc):
                return 1
            _safe_print_stderr(traceback.format_exc())
            return 1
        except Exception:
            _safe_print_stderr(traceback.format_exc())
            return 1
        finally:
            sys.argv = prev_argv

    data_dir = app_paths.ensure_data_dir()
    os.environ["LORELOCK_DATA_DIR"] = str(data_dir)
    _load_data_dotenv()

    import cli

    cli._ensure_stdio_for_windowless()
    cli_args = ["serve", "--app"] if not args else args
    prev_argv = list(sys.argv)
    sys.argv = ["lorelock", *cli_args]
    try:
        rc = cli.main(cli_args)
        return int(rc) if rc is not None else 0
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else (0 if exc.code is None else 1)
    finally:
        sys.argv = prev_argv


if __name__ == "__main__":
    raise SystemExit(main())
