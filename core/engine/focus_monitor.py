"""System focus monitor: detects fullscreen games/apps and active voice/video calls."""

from __future__ import annotations

import ctypes
import sys
from dataclasses import dataclass

import psutil

CALL_PROCESS_NAMES = {
    "zoom.exe",
    "teams.exe",
    "ms-teams.exe",
    "discord.exe",
    "webex.exe",
    "skype.exe",
    "obs64.exe",
    "meet.exe",
}

IGNORED_FULLSCREEN_CLASSES = {
    "Progman",
    "WorkerW",
    "Shell_TrayWnd",
    "Windows.UI.Core.CoreWindow",
    "",
}


@dataclass
class FocusState:
    active: bool
    reason: str = ""


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


class _MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.c_ulong),
        ("rcMonitor", _RECT),
        ("rcWork", _RECT),
        ("dwFlags", ctypes.c_ulong),
    ]


def _detect_windows_fullscreen() -> str | None:
    if sys.platform != "win32":
        return None
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return None
        cls_buf = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, cls_buf, 256)
        if cls_buf.value in IGNORED_FULLSCREEN_CLASSES:
            return None
        rect = _RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return None
        hmon = user32.MonitorFromWindow(hwnd, 2)  # MONITOR_DEFAULTTONEAREST
        if not hmon:
            return None
        mi = _MONITORINFO()
        mi.cbSize = ctypes.sizeof(_MONITORINFO)
        if not user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            return None
        m = mi.rcMonitor
        is_full = (
            rect.left <= m.left
            and rect.top <= m.top
            and rect.right >= m.right
            and rect.bottom >= m.bottom
            and (m.right - m.left) >= 800
            and (m.bottom - m.top) >= 600
        )
        if is_full:
            title_buf = ctypes.create_unicode_buffer(256)
            user32.GetWindowTextW(hwnd, title_buf, 256)
            # Exclude Kestrel itself or Explorer
            title = title_buf.value or cls_buf.value
            if "kestrel" in title.lower():
                return None
            return f"Fullscreen: {title[:48]}"
    except Exception:
        return None
    return None


def probe_focus_state() -> FocusState:
    """Inspect active meetings/calls or fullscreen windows."""
    try:
        for proc in psutil.process_iter(["name"]):
            pname = (proc.info.get("name") or "").lower()
            if pname in CALL_PROCESS_NAMES:
                return FocusState(active=True, reason=f"Active call/stream app: {proc.info['name']}")
    except Exception:
        pass

    fs = _detect_windows_fullscreen()
    if fs:
        return FocusState(active=True, reason=fs)
    return FocusState(active=False, reason="")
