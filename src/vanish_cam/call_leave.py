"""Opt-in call-leave helper for Windows (Teams, Zoom, Google Meet).

On macOS, call leaving is performed natively inside VanishCam.app via AXUIElement + CGEvent
so Accessibility permission is cleanly attributed to VanishCam.app.
On Windows, this module uses pure ctypes Win32 APIs (zero third-party dependencies) to
locate an active call window, verify foreground ownership, and send the app's native
leave-call shortcut safely (never blindly hitting Enter on Zoom host dialogs).
"""

from __future__ import annotations

import ctypes
import logging
import sys
import time

LOG = logging.getLogger(__name__)

_TEAMS_EXES = frozenset({"ms-teams.exe", "teams.exe"})
_ZOOM_EXES = frozenset({"zoom.exe"})
_BROWSER_EXES = frozenset({"chrome.exe", "msedge.exe", "brave.exe", "firefox.exe", "arc.exe"})

# Win32 SendInput structs (explicit full union so sizeof(INPUT) == 40 on 64-bit Windows)
_ULONG_PTR = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_int32),
        ("dy", ctypes.c_int32),
        ("mouseData", ctypes.c_uint32),
        ("dwFlags", ctypes.c_uint32),
        ("time", ctypes.c_uint32),
        ("dwExtraInfo", _ULONG_PTR),
    ]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", ctypes.c_uint16),
        ("wScan", ctypes.c_uint16),
        ("dwFlags", ctypes.c_uint32),
        ("time", ctypes.c_uint32),
        ("dwExtraInfo", _ULONG_PTR),
    ]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", ctypes.c_uint32),
        ("wParamL", ctypes.c_uint16),
        ("wParamH", ctypes.c_uint16),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT), ("hi", _HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", ctypes.c_uint32), ("union", _INPUT_UNION)]


def match_call_window(exe_name: str, title: str) -> str | None:
    """Return 'teams' | 'zoom' | 'meet' if (exe_name, title) represents an active call."""
    exe = (exe_name or "").strip().lower()
    t = (title or "").strip()
    tl = t.lower()
    if not exe or not t:
        return None
    if exe in _TEAMS_EXES:
        return "teams"
    if exe in _ZOOM_EXES:
        if "zoom meeting" in tl or "zoom webinar" in tl:
            return "zoom"
        return None
    if exe in _BROWSER_EXES:
        if tl.startswith("meet -") or tl.startswith("meet –") or "google meet" in tl:
            return "meet"
    return None


def leave_active_call_windows() -> tuple[bool, str]:
    """Attempt to leave an active Teams, Zoom, or Google Meet call on Windows."""
    if sys.platform != "win32":
        return False, "Windows call-leave only runs on Windows."

    user32 = ctypes.windll.user32  # type: ignore[attr-defined]
    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    psapi = ctypes.windll.psapi  # type: ignore[attr-defined]

    matches: list[tuple[int, int, str]] = []  # (priority, hwnd, app_kind)
    priority_map = {"teams": 0, "zoom": 1, "meet": 2}
    fg_hwnd = int(user32.GetForegroundWindow())

    def _exe_for_hwnd(hwnd: int) -> str:
        pid = ctypes.c_uint32(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if not pid.value:
            return ""
        hproc = kernel32.OpenProcess(0x1000 | 0x0400, False, pid.value)
        if not hproc:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(260)
            if psapi.GetModuleBaseNameW(hproc, None, buf, 260):
                return buf.value
            return ""
        finally:
            kernel32.CloseHandle(hproc)

    def _title_for_hwnd(hwnd: int) -> str:
        length = int(user32.GetWindowTextLengthW(hwnd))
        if length <= 0:
            return ""
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        return buf.value

    enum_cb_type = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def _cb(hwnd_ptr: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd_ptr):
            return True
        title = _title_for_hwnd(hwnd_ptr)
        if not title:
            return True
        kind = match_call_window(_exe_for_hwnd(hwnd_ptr), title)
        if kind is not None:
            prio = -1 if int(hwnd_ptr) == fg_hwnd else priority_map[kind]
            matches.append((prio, int(hwnd_ptr), kind))
        return True

    user32.EnumWindows(enum_cb_type(_cb), 0)
    if not matches:
        return False, "No active Teams, Zoom, or Meet call found."

    matches.sort(key=lambda x: x[0])
    _, target_hwnd, kind = matches[0]
    user32.SetForegroundWindow(target_hwnd)
    time.sleep(0.12)
    if int(user32.GetForegroundWindow()) != target_hwnd:
        return False, f"Could not focus {kind} window safely."

    VK_CONTROL, VK_SHIFT, VK_MENU = 0x11, 0x10, 0x12
    VK_H, VK_Q, VK_W = 0x48, 0x51, 0x57
    KEYEVENTF_KEYUP = 0x0002

    def _send_chord(vks: list[int]) -> None:
        events: list[INPUT] = []
        for vk in vks:
            inp = INPUT(type=1)
            inp.union.ki = _KEYBDINPUT(wVk=vk, wScan=0, dwFlags=0, time=0, dwExtraInfo=0)
            events.append(inp)
        for vk in reversed(vks):
            inp = INPUT(type=1)
            inp.union.ki = _KEYBDINPUT(wVk=vk, wScan=0, dwFlags=KEYEVENTF_KEYUP, time=0, dwExtraInfo=0)
            events.append(inp)
        arr = (INPUT * len(events))(*events)
        user32.SendInput(len(events), arr, ctypes.sizeof(INPUT))

    if kind == "teams":
        _send_chord([VK_CONTROL, VK_SHIFT, VK_H])
        return True, "Left Microsoft Teams call."
    if kind == "zoom":
        _send_chord([VK_MENU, VK_Q])
        return True, "Opened Zoom Leave dialog (Alt+Q)."
    _send_chord([VK_CONTROL, VK_W])
    return True, "Closed Google Meet tab."
