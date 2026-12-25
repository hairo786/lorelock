"""Native Windows Task Scheduler integration for LoreLock Studio."""

from __future__ import annotations

import codecs
import inspect
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any, Callable
from xml.sax.saxutils import escape as xml_escape

try:
    import app_paths
except ImportError:
    from src import app_paths

TASK_NAME_TRACKER = "LoreLockOngoingTracker"
TASK_NAME_SERVER = "LoreLockStudioServer"
TASK_XML_NAMESPACE = "http://schemas.microsoft.com/windows/2004/02/mit/task"


def _is_windows() -> bool:
    """Return True when running on Windows."""
    return os.name == "nt"


def resolve_python_executable(root_dir: Path, *, windowless: bool = True) -> Path:
    """Resolve `.venv` Python (`pythonw.exe` when windowless on Windows), falling back to `sys.executable`."""
    root = Path(root_dir).resolve()
    if _is_windows():
        if windowless:
            venv_win_w = root / ".venv" / "Scripts" / "pythonw.exe"
            if venv_win_w.is_file():
                return venv_win_w
        venv_win = root / ".venv" / "Scripts" / "python.exe"
        if venv_win.is_file():
            return venv_win
        exe = Path(sys.executable).resolve()
        if windowless and exe.name.lower() == "python.exe":
            sibling_w = exe.with_name("pythonw.exe")
            if sibling_w.is_file():
                return sibling_w
        return exe
    venv_posix = root / ".venv" / "bin" / "python"
    if venv_posix.is_file():
        return venv_posix
    return Path(sys.executable).resolve()


def _escape_xml_text(value: Any) -> str:
    """Escape text safely for XML 1.0 elements."""
    return xml_escape(str(value), {'"': "&quot;", "'": "&apos;"})


def _format_cli_args(args: list[str]) -> str:
    """Join CLI arguments cleanly for Task Scheduler `<Arguments>`."""
    return subprocess.list2cmdline(args)


def _render_task_xml(
    *,
    description: str,
    trigger_xml: str,
    command: Path,
    arguments: str,
    working_dir: Path,
    execution_time_limit: str = "PT1H",
) -> str:
    """Render a valid Windows Task Scheduler 1.2 XML document."""
    esc_desc = _escape_xml_text(description)
    esc_cmd = _escape_xml_text(str(command))
    esc_args = _escape_xml_text(arguments)
    esc_cwd = _escape_xml_text(str(working_dir))
    esc_limit = _escape_xml_text(execution_time_limit)

    return (
        '<?xml version="1.0" encoding="UTF-16"?>\n'
        f'<Task version="1.2" xmlns="{TASK_XML_NAMESPACE}">\n'
        "  <RegistrationInfo>\n"
        f"    <Description>{esc_desc}</Description>\n"
        "  </RegistrationInfo>\n"
        "  <Triggers>\n"
        f"{trigger_xml}"
        "  </Triggers>\n"
        "  <Principals>\n"
        '    <Principal id="Author">\n'
        "      <LogonType>InteractiveToken</LogonType>\n"
        "      <RunLevel>LeastPrivilege</RunLevel>\n"
        "    </Principal>\n"
        "  </Principals>\n"
        "  <Settings>\n"
        "    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>\n"
        "    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>\n"
        "    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>\n"
        "    <AllowHardTerminate>true</AllowHardTerminate>\n"
        "    <StartWhenAvailable>true</StartWhenAvailable>\n"
        "    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>\n"
        "    <IdleSettings>\n"
        "      <StopOnIdleEnd>false</StopOnIdleEnd>\n"
        "      <RestartOnIdle>false</RestartOnIdle>\n"
        "    </IdleSettings>\n"
        "    <AllowStartOnDemand>true</AllowStartOnDemand>\n"
        "    <Enabled>true</Enabled>\n"
        "    <Hidden>true</Hidden>\n"
        "    <RunOnlyIfIdle>false</RunOnlyIfIdle>\n"
        "    <WakeToRun>false</WakeToRun>\n"
        f"    <ExecutionTimeLimit>{esc_limit}</ExecutionTimeLimit>\n"
        "    <Priority>7</Priority>\n"
        "  </Settings>\n"
        '  <Actions Context="Author">\n'
        "    <Exec>\n"
        f"      <Command>{esc_cmd}</Command>\n"
        f"      <Arguments>{esc_args}</Arguments>\n"
        f"      <WorkingDirectory>{esc_cwd}</WorkingDirectory>\n"
        "    </Exec>\n"
        "  </Actions>\n"
        "</Task>\n"
    )


def build_tracker_task_xml(
    root_dir: Path,
    *,
    interval_minutes: int = 60,
    python_exe: Path | None = None,
    dry_run_flag: bool = False,
) -> str:
    """Build Windows Task Scheduler 1.2 XML for `python -m src.cli factory`."""
    minutes = int(interval_minutes)
    if minutes < 1:
        raise ValueError("interval_minutes must be at least 1.")

    root = Path(root_dir).resolve()
    if app_paths.is_frozen() and python_exe is None:
        py = Path(sys.executable).resolve()
        cli_args = ["--internal-cli", "factory"]
        if dry_run_flag:
            cli_args.append("--dry-run")
    else:
        py = (
            Path(python_exe)
            if python_exe is not None
            else resolve_python_executable(root, windowless=True)
        )
        cli_args = ["-m", "src.cli", "factory"]
        if dry_run_flag:
            cli_args.append("--dry-run")

    start_boundary = datetime.now().replace(microsecond=0).isoformat()
    trigger_xml = (
        "    <TimeTrigger>\n"
        "      <Repetition>\n"
        f"        <Interval>PT{minutes}M</Interval>\n"
        "        <StopAtDurationEnd>false</StopAtDurationEnd>\n"
        "      </Repetition>\n"
        f"      <StartBoundary>{_escape_xml_text(start_boundary)}</StartBoundary>\n"
        "      <Enabled>true</Enabled>\n"
        "    </TimeTrigger>\n"
    )

    return _render_task_xml(
        description=f"LoreLock scheduled factory run (every {minutes} minutes).",
        trigger_xml=trigger_xml,
        command=py,
        arguments=_format_cli_args(cli_args),
        working_dir=root,
        execution_time_limit="PT1H",
    )


def build_logon_server_task_xml(
    root_dir: Path,
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    tls: bool = False,
    require_auth: bool = False,
    lan: bool = False,
    python_exe: Path | None = None,
) -> str:
    """Build Windows Task Scheduler 1.2 XML with `<LogonTrigger>` to start LoreLock Studio."""
    port_num = int(port)
    if not (1 <= port_num <= 65535):
        raise ValueError("port must be between 1 and 65535.")

    root = Path(root_dir).resolve()
    if app_paths.is_frozen() and python_exe is None:
        py = Path(sys.executable).resolve()
        cli_args = ["--internal-cli", "serve", "--host", str(host), "--port", str(port_num)]
    else:
        py = (
            Path(python_exe)
            if python_exe is not None
            else resolve_python_executable(root, windowless=True)
        )
        cli_args = ["-m", "src.cli", "serve", "--host", str(host), "--port", str(port_num)]
    if lan:
        cli_args.append("--lan")
    if require_auth:
        cli_args.append("--require-auth")
    if tls:
        cli_args.append("--tls")

    trigger_xml = (
        "    <LogonTrigger>\n"
        "      <Enabled>true</Enabled>\n"
        "    </LogonTrigger>\n"
    )

    return _render_task_xml(
        description="Launch LoreLock Studio background web server at Windows sign-in.",
        trigger_xml=trigger_xml,
        command=py,
        arguments=_format_cli_args(cli_args),
        working_dir=root,
        execution_time_limit="PT0S",
    )


def _run_schtasks(
    cmd: list[str],
    *,
    runner: Callable[..., Any] | None = None,
) -> tuple[int, str, str]:
    """Invoke `schtasks` via `runner` (default `subprocess.run`) cleanly."""
    fn = runner or subprocess.run
    try:
        sig = inspect.signature(fn)
        params = sig.parameters
        has_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    except (TypeError, ValueError):
        params = {}
        has_varkw = True

    kwargs: dict[str, Any] = {}
    if has_varkw or "capture_output" in params:
        kwargs["capture_output"] = True
    if has_varkw or "text" in params:
        kwargs["text"] = True
    if has_varkw or "check" in params:
        kwargs["check"] = False
    if runner is None:
        kwargs.update(app_paths.subprocess_no_window_kwargs())

    proc = fn(cmd, **kwargs) if kwargs else fn(cmd)
    returncode = int(getattr(proc, "returncode", 0))
    stdout = str(getattr(proc, "stdout", "") or "")
    stderr = str(getattr(proc, "stderr", "") or "")
    return returncode, stdout, stderr


def _write_utf16_temp_xml(xml_text: str) -> Path:
    """Write XML with UTF-16LE BOM for `schtasks /Create /XML` compatibility."""
    fd, raw_path = tempfile.mkstemp(prefix="lorelock_task_", suffix=".xml")
    tmp_path = Path(raw_path)
    try:
        payload = codecs.BOM_UTF16_LE + xml_text.encode("utf-16-le")
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return tmp_path


def _install_task_xml(
    task_name: str,
    xml_text: str,
    *,
    dry_run: bool = False,
    runner: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Create or update a scheduled task from XML, handling dry-run and temp file cleanup."""
    if dry_run:
        return {
            "ok": True,
            "installed": False,
            "dry_run": True,
            "task_name": task_name,
            "command": ["schtasks", "/Create", "/TN", task_name, "/XML", "<temp.xml>", "/F"],
            "returncode": 0,
            "stdout": "",
            "stderr": "",
            "error": None,
            "xml": xml_text,
        }

    if runner is None and sys.platform != "win32":
        return {
            "ok": False,
            "installed": False,
            "dry_run": False,
            "task_name": task_name,
            "command": [],
            "returncode": -1,
            "stdout": "",
            "stderr": "",
            "error": "Windows Task Scheduler (schtasks) is only available on Windows.",
            "xml": xml_text,
        }

    tmp_path = _write_utf16_temp_xml(xml_text)
    cmd = ["schtasks", "/Create", "/TN", task_name, "/XML", str(tmp_path), "/F"]
    try:
        returncode, stdout, stderr = _run_schtasks(cmd, runner=runner)
    finally:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass

    ok = returncode == 0
    error = None if ok else (stderr.strip() or stdout.strip() or f"schtasks exited with {returncode}")
    return {
        "ok": ok,
        "installed": ok,
        "dry_run": False,
        "task_name": task_name,
        "command": cmd,
        "returncode": returncode,
        "stdout": stdout,
        "stderr": stderr,
        "error": error,
        "xml": xml_text,
    }


def _remove_task(
    task_name: str,
    *,
    dry_run: bool = False,
    runner: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Delete a scheduled task via `schtasks /Delete`."""
    cmd = ["schtasks", "/Delete", "/TN", task_name, "/F"]
    if dry_run:
        return {
            "ok": True,
            "removed": False,
            "dry_run": True,
            "task_name": task_name,
            "command": cmd,
            "returncode": 0,
            "stdout": "",
            "stderr": "",
            "error": None,
        }

    if runner is None and sys.platform != "win32":
        return {
            "ok": False,
            "removed": False,
            "dry_run": False,
            "task_name": task_name,
            "command": cmd,
            "returncode": -1,
            "stdout": "",
            "stderr": "",
            "error": "Windows Task Scheduler (schtasks) is only available on Windows.",
        }

    returncode, stdout, stderr = _run_schtasks(cmd, runner=runner)
    ok = returncode == 0
    error = None if ok else (stderr.strip() or stdout.strip() or f"schtasks exited with {returncode}")
    return {
        "ok": ok,
        "removed": ok,
        "dry_run": False,
        "task_name": task_name,
        "command": cmd,
        "returncode": returncode,
        "stdout": stdout,
        "stderr": stderr,
        "error": error,
    }


def install_tracker_task(
    root_dir: Path,
    *,
    interval_minutes: int = 60,
    dry_run: bool = False,
    dry_run_flag: bool = False,
    python_exe: Path | None = None,
    runner: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Install or update the `LoreLockOngoingTracker` Windows scheduled task."""
    xml_text = build_tracker_task_xml(
        root_dir,
        interval_minutes=interval_minutes,
        python_exe=python_exe,
        dry_run_flag=dry_run_flag,
    )
    result = _install_task_xml(
        TASK_NAME_TRACKER,
        xml_text,
        dry_run=dry_run,
        runner=runner,
    )
    result["interval_minutes"] = int(interval_minutes)
    return result


def remove_tracker_task(
    *,
    dry_run: bool = False,
    runner: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Remove the `LoreLockOngoingTracker` Windows scheduled task."""
    return _remove_task(TASK_NAME_TRACKER, dry_run=dry_run, runner=runner)


def install_logon_server_task(
    root_dir: Path,
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    tls: bool = False,
    require_auth: bool = False,
    lan: bool = False,
    dry_run: bool = False,
    python_exe: Path | None = None,
    runner: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Install or update the `LoreLockStudioServer` Windows logon task."""
    xml_text = build_logon_server_task_xml(
        root_dir,
        host=host,
        port=port,
        tls=tls,
        require_auth=require_auth,
        lan=lan,
        python_exe=python_exe,
    )
    result = _install_task_xml(
        TASK_NAME_SERVER,
        xml_text,
        dry_run=dry_run,
        runner=runner,
    )
    result["host"] = host
    result["port"] = int(port)
    return result


def remove_logon_server_task(
    *,
    dry_run: bool = False,
    runner: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Remove the `LoreLockStudioServer` Windows logon task."""
    return _remove_task(TASK_NAME_SERVER, dry_run=dry_run, runner=runner)


def query_task_status(
    task_name: str,
    *,
    runner: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Query `schtasks /Query /TN <name> /FO LIST /V` and parse status fields."""
    if runner is None and sys.platform != "win32":
        return {
            "installed": False,
            "task_name": task_name,
            "status": None,
            "next_run_time": None,
            "last_run_time": None,
            "last_result": None,
            "task_to_run": None,
            "error": "Windows Task Scheduler (schtasks) is only available on Windows.",
        }

    cmd = ["schtasks", "/Query", "/TN", task_name, "/FO", "LIST", "/V"]
    returncode, stdout, stderr = _run_schtasks(cmd, runner=runner)

    if returncode != 0:
        return {
            "installed": False,
            "task_name": task_name,
            "status": None,
            "next_run_time": None,
            "last_run_time": None,
            "last_result": None,
            "task_to_run": None,
            "error": stderr.strip() or stdout.strip() or None,
        }

    fields: dict[str, str] = {}
    for raw_line in stdout.splitlines():
        if ":" not in raw_line:
            continue
        key, _, val = raw_line.partition(":")
        clean_key = " ".join(key.strip().lower().split())
        clean_val = val.strip()
        if clean_key and clean_key not in fields:
            fields[clean_key] = clean_val

    return {
        "installed": True,
        "task_name": task_name,
        "status": fields.get("status") or fields.get("scheduled task state") or None,
        "next_run_time": fields.get("next run time") or None,
        "last_run_time": fields.get("last run time") or None,
        "last_result": fields.get("last result") or None,
        "task_to_run": fields.get("task to run") or None,
        "error": None,
    }


def run_task_now(
    task_name: str,
    *,
    runner: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Trigger immediate execution of a Windows scheduled task via `schtasks /Run`."""
    cmd = ["schtasks", "/Run", "/TN", task_name]
    if runner is None and sys.platform != "win32":
        return {
            "ok": False,
            "started": False,
            "task_name": task_name,
            "command": cmd,
            "returncode": -1,
            "stdout": "",
            "stderr": "",
            "error": "Windows Task Scheduler (schtasks) is only available on Windows.",
        }

    returncode, stdout, stderr = _run_schtasks(cmd, runner=runner)
    ok = returncode == 0
    error = None if ok else (stderr.strip() or stdout.strip() or f"schtasks exited with {returncode}")
    return {
        "ok": ok,
        "started": ok,
        "task_name": task_name,
        "command": cmd,
        "returncode": returncode,
        "stdout": stdout,
        "stderr": stderr,
        "error": error,
    }


def get_scheduler_overview(
    root_dir: Path,
    *,
    runner: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Return Windows scheduler availability, task statuses, and cron/systemd snippets."""
    root = Path(root_dir).resolve()
    py = resolve_python_executable(root)
    windows_available = (sys.platform == "win32") and (
        runner is not None or shutil.which("schtasks") is not None
    )

    if windows_available or runner is not None:
        tracker_status = query_task_status(TASK_NAME_TRACKER, runner=runner)
        server_status = query_task_status(TASK_NAME_SERVER, runner=runner)
    else:
        tracker_status = {
            "installed": False,
            "task_name": TASK_NAME_TRACKER,
            "status": None,
            "next_run_time": None,
            "last_run_time": None,
            "last_result": None,
            "task_to_run": None,
            "error": "Windows Task Scheduler is unavailable on this platform.",
        }
        server_status = {
            "installed": False,
            "task_name": TASK_NAME_SERVER,
            "status": None,
            "next_run_time": None,
            "last_run_time": None,
            "last_result": None,
            "task_to_run": None,
            "error": "Windows Task Scheduler is unavailable on this platform.",
        }

    cron_snippet = (
        f"0 * * * * cd {root} && {py} -m src.cli factory >> {root / 'work' / 'tracker.log'} 2>&1"
    )
    systemd_snippet = (
        "[Unit]\n"
        "Description=LoreLock Scheduled Factory Runner\n\n"
        "[Service]\n"
        "Type=oneshot\n"
        f"WorkingDirectory={root}\n"
        f"ExecStart={py} -m src.cli factory\n\n"
        "[Install]\n"
        "WantedBy=default.target"
    )

    return {
        "windows_available": windows_available,
        "platform": sys.platform,
        "python_executable": str(py),
        "tracker_task": tracker_status,
        "server_task": server_status,
        "cron_snippet": cron_snippet,
        "systemd_snippet": systemd_snippet,
    }
