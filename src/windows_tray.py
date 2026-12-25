"""Native Windows system tray icon using pure Python stdlib `ctypes` (no extra dependencies)."""

from __future__ import annotations

import ctypes
import os
import threading
import uuid
from ctypes import wintypes
from pathlib import Path
from typing import Any, Callable

WM_NULL = 0x0000
WM_CLOSE = 0x0010
WM_DESTROY = 0x0002
WM_APP = 0x8000
WM_TRAYICON = WM_APP + 20
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205

NIM_ADD = 0x00000000
NIM_DELETE = 0x00000002
NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004

IMAGE_ICON = 1
LR_LOADFROMFILE = 0x00000010
LR_DEFAULTSIZE = 0x00000040
IDI_APPLICATION = 32512

MF_STRING = 0x00000000
MF_SEPARATOR = 0x00000800
TPM_RETURNCMD = 0x0100
TPM_NONOTIFY = 0x0080
TPM_RIGHTALIGN = 0x0008
TPM_BOTTOMALIGN = 0x0020

MENU_OPEN = 1001
MENU_OPEN_FOLDER = 1002
MENU_QUIT = 1003


def is_supported() -> bool:
    """Return True when running on Windows where Win32 Shell_NotifyIconW is available."""
    return os.name == "nt"


if os.name == "nt":
    _LRESULT = ctypes.c_ssize_t
    _WNDPROC = ctypes.WINFUNCTYPE(
        _LRESULT,
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
    )

    class _WNDCLASSEXW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.UINT),
            ("style", wintypes.UINT),
            ("lpfnWndProc", _WNDPROC),
            ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int),
            ("hInstance", wintypes.HINSTANCE),
            ("hIcon", wintypes.HICON),
            ("hCursor", wintypes.HANDLE),
            ("hbrBackground", wintypes.HBRUSH),
            ("lpszMenuName", wintypes.LPCWSTR),
            ("lpszClassName", wintypes.LPCWSTR),
            ("hIconSm", wintypes.HICON),
        ]

    class _NOTIFYICONDATAW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("hWnd", wintypes.HWND),
            ("uID", wintypes.UINT),
            ("uFlags", wintypes.UINT),
            ("uCallbackMessage", wintypes.UINT),
            ("hIcon", wintypes.HICON),
            ("szTip", wintypes.WCHAR * 128),
            ("dwState", wintypes.DWORD),
            ("dwStateMask", wintypes.DWORD),
            ("szInfo", wintypes.WCHAR * 256),
            ("uVersion", wintypes.UINT),
            ("szInfoTitle", wintypes.WCHAR * 64),
            ("dwInfoFlags", wintypes.DWORD),
        ]

    class _POINT(ctypes.Structure):
        _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]

    class _MSG(ctypes.Structure):
        _fields_ = [
            ("hwnd", wintypes.HWND),
            ("message", wintypes.UINT),
            ("wParam", wintypes.WPARAM),
            ("lParam", wintypes.LPARAM),
            ("time", wintypes.DWORD),
            ("pt", _POINT),
        ]


class WindowsTrayIcon:
    """Background Windows notification-area (system tray) icon for LoreLock Studio."""

    def __init__(
        self,
        url: str,
        icon_path: Path | str | None = None,
        *,
        on_open: Callable[[], Any] | None = None,
        on_open_folder: Callable[[], Any] | None = None,
        on_quit: Callable[[], Any] | None = None,
        tooltip: str = "LoreLock Studio",
    ) -> None:
        self.url = url
        self.icon_path = Path(icon_path) if icon_path else None
        self.on_open = on_open
        self.on_open_folder = on_open_folder
        self.on_quit = on_quit
        self.tooltip = (tooltip or "LoreLock Studio")[:127]

        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._started_ok = False
        self._stopped = False
        self._hwnd: Any = None
        self._wndproc: Any = None
        self._nid: Any = None
        self._hicon: Any = None
        self._owns_hicon = False
        self._class_name = f"LoreLockTray_{uuid.uuid4().hex[:10]}"

    def start(self) -> bool:
        """Start the tray icon message loop in a daemon thread. Returns False on non-Windows."""
        if not is_supported():
            return False
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return self._started_ok
            self._stopped = False
            self._started_ok = False
            self._ready.clear()
            self._thread = threading.Thread(
                target=self._run_loop,
                name="lorelock-windows-tray",
                daemon=True,
            )
            self._thread.start()
        self._ready.wait(timeout=3.0)
        return self._started_ok

    def stop(self) -> None:
        """Remove the tray icon and shut down the Win32 message loop."""
        with self._lock:
            self._stopped = True
            hwnd = self._hwnd
            thread = self._thread
        if is_supported() and hwnd:
            try:
                user32 = ctypes.windll.user32
                user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
            except Exception:
                pass
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=2.0)

    def _safe_invoke(self, cb: Callable[[], Any] | None) -> None:
        if callable(cb):
            try:
                cb()
            except Exception:
                pass

    def _run_loop(self) -> None:  # pragma: no cover - Win32 GUI loop exercised on Windows
        if not is_supported():
            self._ready.set()
            return

        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        shell32 = ctypes.windll.shell32

        user32.DefWindowProcW.argtypes = [
            wintypes.HWND,
            wintypes.UINT,
            wintypes.WPARAM,
            wintypes.LPARAM,
        ]
        user32.DefWindowProcW.restype = _LRESULT
        user32.PostMessageW.argtypes = [
            wintypes.HWND,
            wintypes.UINT,
            wintypes.WPARAM,
            wintypes.LPARAM,
        ]
        user32.PostMessageW.restype = wintypes.BOOL
        user32.PostQuitMessage.argtypes = [ctypes.c_int]
        user32.PostQuitMessage.restype = None
        user32.RegisterClassExW.argtypes = [ctypes.POINTER(_WNDCLASSEXW)]
        user32.RegisterClassExW.restype = wintypes.ATOM
        user32.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
        user32.RegisterWindowMessageW.restype = wintypes.UINT
        user32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
        user32.UnregisterClassW.restype = wintypes.BOOL
        user32.CreateWindowExW.argtypes = [
            wintypes.DWORD,
            wintypes.LPCWSTR,
            wintypes.LPCWSTR,
            wintypes.DWORD,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.HWND,
            wintypes.HMENU,
            wintypes.HINSTANCE,
            ctypes.c_void_p,
        ]
        user32.CreateWindowExW.restype = wintypes.HWND
        user32.DestroyWindow.argtypes = [wintypes.HWND]
        user32.DestroyWindow.restype = wintypes.BOOL
        user32.GetMessageW.argtypes = [
            ctypes.POINTER(_MSG),
            wintypes.HWND,
            wintypes.UINT,
            wintypes.UINT,
        ]
        user32.GetMessageW.restype = wintypes.BOOL
        user32.TranslateMessage.argtypes = [ctypes.POINTER(_MSG)]
        user32.TranslateMessage.restype = wintypes.BOOL
        user32.DispatchMessageW.argtypes = [ctypes.POINTER(_MSG)]
        user32.DispatchMessageW.restype = _LRESULT
        user32.LoadImageW.argtypes = [
            wintypes.HINSTANCE,
            wintypes.LPCWSTR,
            wintypes.UINT,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.UINT,
        ]
        user32.LoadImageW.restype = wintypes.HANDLE
        user32.LoadIconW.argtypes = [wintypes.HINSTANCE, ctypes.c_void_p]
        user32.LoadIconW.restype = wintypes.HICON
        user32.DestroyIcon.argtypes = [wintypes.HICON]
        user32.DestroyIcon.restype = wintypes.BOOL
        user32.CreatePopupMenu.argtypes = []
        user32.CreatePopupMenu.restype = wintypes.HMENU
        user32.AppendMenuW.argtypes = [
            wintypes.HMENU,
            wintypes.UINT,
            ctypes.c_size_t,
            wintypes.LPCWSTR,
        ]
        user32.AppendMenuW.restype = wintypes.BOOL
        user32.TrackPopupMenu.argtypes = [
            wintypes.HMENU,
            wintypes.UINT,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.HWND,
            ctypes.c_void_p,
        ]
        user32.TrackPopupMenu.restype = ctypes.c_int
        user32.DestroyMenu.argtypes = [wintypes.HMENU]
        user32.DestroyMenu.restype = wintypes.BOOL
        user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        user32.SetForegroundWindow.restype = wintypes.BOOL
        user32.GetCursorPos.argtypes = [ctypes.POINTER(_POINT)]
        user32.GetCursorPos.restype = wintypes.BOOL
        shell32.Shell_NotifyIconW.argtypes = [
            wintypes.DWORD,
            ctypes.POINTER(_NOTIFYICONDATAW),
        ]
        shell32.Shell_NotifyIconW.restype = wintypes.BOOL
        kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        kernel32.GetModuleHandleW.restype = wintypes.HINSTANCE

        hinst = kernel32.GetModuleHandleW(None)
        WM_TASKBARCREATED = user32.RegisterWindowMessageW("TaskbarCreated")
        nid_added = False

        def _cleanup_icon() -> None:
            nonlocal nid_added
            if nid_added and self._nid is not None:
                try:
                    shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._nid))
                except Exception:
                    pass
                nid_added = False
            if self._owns_hicon and self._hicon:
                try:
                    user32.DestroyIcon(self._hicon)
                except Exception:
                    pass
                self._hicon = None
                self._owns_hicon = False

        def _show_menu(hwnd: int) -> None:
            hmenu = user32.CreatePopupMenu()
            if not hmenu:
                return
            try:
                user32.AppendMenuW(hmenu, MF_STRING, MENU_OPEN, "Open LoreLock Studio")
                if callable(self.on_open_folder):
                    user32.AppendMenuW(hmenu, MF_STRING, MENU_OPEN_FOLDER, "Open Library Folder")
                user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
                user32.AppendMenuW(hmenu, MF_STRING, MENU_QUIT, "Quit LoreLock Studio")

                pt = _POINT()
                user32.GetCursorPos(ctypes.byref(pt))
                user32.SetForegroundWindow(hwnd)
                cmd = user32.TrackPopupMenu(
                    hmenu,
                    TPM_RIGHTALIGN | TPM_BOTTOMALIGN | TPM_NONOTIFY | TPM_RETURNCMD,
                    pt.x,
                    pt.y,
                    0,
                    hwnd,
                    None,
                )
                user32.PostMessageW(hwnd, WM_NULL, 0, 0)
            finally:
                user32.DestroyMenu(hmenu)

            if cmd == MENU_OPEN:
                self._safe_invoke(self.on_open)
            elif cmd == MENU_OPEN_FOLDER:
                self._safe_invoke(self.on_open_folder)
            elif cmd == MENU_QUIT:
                _cleanup_icon()
                user32.PostQuitMessage(0)
                self._safe_invoke(self.on_quit)

        def _wnd_proc(hwnd: int, msg: int, wparam: int, lparam: int) -> int:
            nonlocal nid_added
            if msg == WM_TRAYICON:
                event = lparam & 0xFFFF
                if event == WM_LBUTTONDBLCLK:
                    self._safe_invoke(self.on_open)
                    return 0
                if event == WM_RBUTTONUP:
                    _show_menu(hwnd)
                    return 0
            elif WM_TASKBARCREATED and msg == WM_TASKBARCREATED:
                if self._nid is not None and not self._stopped:
                    try:
                        nid_added = bool(
                            shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(self._nid))
                        )
                    except Exception:
                        pass
                return 0
            elif msg == WM_CLOSE:
                _cleanup_icon()
                user32.DestroyWindow(hwnd)
                return 0
            elif msg == WM_DESTROY:
                _cleanup_icon()
                user32.PostQuitMessage(0)
                return 0
            return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

        self._wndproc = _WNDPROC(_wnd_proc)
        wc = _WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(_WNDCLASSEXW)
        wc.lpfnWndProc = self._wndproc
        wc.hInstance = hinst
        wc.lpszClassName = self._class_name

        atom = user32.RegisterClassExW(ctypes.byref(wc))
        if not atom:
            self._ready.set()
            return

        hwnd = user32.CreateWindowExW(
            0,
            self._class_name,
            "LoreLock Studio Tray",
            0,
            0,
            0,
            0,
            0,
            None,
            None,
            hinst,
            None,
        )
        if not hwnd:
            user32.UnregisterClassW(self._class_name, hinst)
            self._ready.set()
            return

        self._hwnd = hwnd

        hicon = None
        owns_hicon = False
        if self.icon_path is not None and self.icon_path.is_file():
            hicon = user32.LoadImageW(
                None,
                str(self.icon_path),
                IMAGE_ICON,
                0,
                0,
                LR_LOADFROMFILE | LR_DEFAULTSIZE,
            )
            if hicon:
                owns_hicon = True
        if not hicon:
            hicon = user32.LoadIconW(None, IDI_APPLICATION)
        self._hicon = hicon
        self._owns_hicon = owns_hicon

        nid = _NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(_NOTIFYICONDATAW)
        nid.hWnd = hwnd
        nid.uID = 1
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = WM_TRAYICON
        nid.hIcon = hicon
        nid.szTip = self.tooltip
        self._nid = nid

        nid_added = bool(shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid)))
        self._started_ok = nid_added
        self._ready.set()
        if not nid_added:
            user32.DestroyWindow(hwnd)
            user32.UnregisterClassW(self._class_name, hinst)
            self._hwnd = None
            return

        if self._stopped:
            user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)

        msg = _MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

        _cleanup_icon()
        try:
            user32.UnregisterClassW(self._class_name, hinst)
        except Exception:
            pass
        self._hwnd = None
