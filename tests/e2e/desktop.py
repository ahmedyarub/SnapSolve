"""The desktop around an e2e run (Windows).

- ``InputGuard`` stops the run as soon as someone uses the mouse or keyboard.
- Notifications are switched off for the run, so no banner covers the app.
- The windows open at the start are minimized, and restored at the end.

A run that is killed cannot clean up after itself, so what has to be put back
is also written to ``STATE_FILE``; the next run puts it back first
(``recover``).
"""

import _thread
import collections
import ctypes
import json
import math
import os
import shutil
import tempfile
import threading
import time
import uuid
from ctypes import wintypes

from config import WORKING_DIR

STATE_FILE = os.path.join(tempfile.gettempdir(), "snapsolve-e2e-state.json")

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
dwmapi = ctypes.WinDLL("dwmapi")

LRESULT = ctypes.c_ssize_t
HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
user32.SetWindowsHookExW.restype = wintypes.HHOOK
user32.SetWindowsHookExW.argtypes = [
    ctypes.c_int,
    HOOKPROC,
    wintypes.HINSTANCE,
    wintypes.DWORD,
]
user32.CallNextHookEx.restype = LRESULT
user32.CallNextHookEx.argtypes = [
    wintypes.HHOOK,
    ctypes.c_int,
    wintypes.WPARAM,
    wintypes.LPARAM,
]
user32.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
user32.GetWindow.restype = wintypes.HWND
user32.GetWindow.argtypes = [wintypes.HWND, ctypes.c_uint]
kernel32.GetModuleHandleW.restype = wintypes.HMODULE


# --- State a killed run leaves behind -------------------------------------


def _load_state() -> dict:
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {}


def _remember(key: str, value) -> None:
    state = _load_state()
    state[key] = value
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f)


def forget_state() -> None:
    """The run cleaned up after itself: nothing for the next run to recover."""
    if os.path.exists(STATE_FILE):
        os.remove(STATE_FILE)


def recover() -> list[str]:
    """Put back what a killed run left changed; returns what was put back."""
    state = _load_state()
    done = []
    if "notifications" in state:
        _set_quiet_hours(state["notifications"])
        done.append("Do not disturb put back")
    if "windows" in state:
        restore_windows(state["windows"])
        done.append("its minimized windows restored")
    if os.path.isdir(state.get("settings_backup", "")):
        done += [
            f"{rel} put back" for rel in restore_settings(state["settings_backup"])
        ]
    forget_state()
    return done


def back_up_settings(files: tuple[str, ...]) -> str:
    """Copy the user's settings files to a backup folder; returns the folder."""
    backup = os.path.join(tempfile.gettempdir(), "snapsolve-e2e-backup")
    os.makedirs(backup, exist_ok=True)
    for rel in files:
        path = os.path.join(WORKING_DIR, rel)
        if os.path.exists(path):
            shutil.copy2(path, os.path.join(backup, rel.replace("/", "__")))
    _remember("settings_backup", backup)
    return backup


def restore_settings(backup: str) -> list[str]:
    """Put back the backed-up files the run changed; returns those files."""
    changed = []
    for name in os.listdir(backup):
        rel = name.replace("__", "/")
        path = os.path.join(WORKING_DIR, rel)
        with open(os.path.join(backup, name), "rb") as f:
            saved = f.read()
        if os.path.exists(path):
            with open(path, "rb") as f:
                if f.read() == saved:
                    continue
        with open(path, "wb") as f:
            f.write(saved)
        changed.append(rel)
    # The copies include config.json and its API key: don't leave them behind.
    shutil.rmtree(backup)
    return changed


# --- Notifications ----------------------------------------------------------

# Do not disturb, through the shell's quiet-hours settings: the object the
# Settings switch uses. Its registry values do not stop toasts by themselves.
_ALARMS_ONLY = "Microsoft.QuietHoursProfile.AlarmsOnly"
_CLSID_QUIET_HOURS = uuid.UUID("{F53321FA-34F8-4B7F-B9A3-361877CB94CF}")
_IID_QUIET_HOURS = uuid.UUID("{6BFF4732-81EC-4FFB-AE67-B6C1BC29631F}")
_ole32 = ctypes.WinDLL("ole32")
_ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
_GetProfile = ctypes.WINFUNCTYPE(
    ctypes.HRESULT, ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)
)
_PutProfile = ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p, wintypes.LPCWSTR)


def _quiet_hours() -> tuple[ctypes.c_void_p, ctypes.Array]:
    """The IQuietHoursSettings object and its method table."""
    _ole32.CoInitializeEx(None, 2)  # COINIT_APARTMENTTHREADED
    clsid = (ctypes.c_byte * 16).from_buffer_copy(_CLSID_QUIET_HOURS.bytes_le)
    iid = (ctypes.c_byte * 16).from_buffer_copy(_IID_QUIET_HOURS.bytes_le)
    obj = ctypes.c_void_p()
    hr = _ole32.CoCreateInstance(clsid, None, 4, iid, ctypes.byref(obj))
    if hr:
        raise OSError(f"Quiet-hours settings unavailable (0x{hr & 0xFFFFFFFF:08X})")
    methods = ctypes.cast(
        ctypes.cast(obj, ctypes.POINTER(ctypes.c_void_p))[0],
        ctypes.POINTER(ctypes.c_void_p * 5),
    ).contents
    return obj, methods


def _get_quiet_hours() -> str:
    obj, methods = _quiet_hours()
    out = wintypes.LPWSTR()
    _GetProfile(methods[3])(obj, ctypes.byref(out))
    profile = out.value or ""
    _ole32.CoTaskMemFree(ctypes.cast(out, ctypes.c_void_p))
    return profile


def _set_quiet_hours(profile: str) -> None:
    obj, methods = _quiet_hours()
    _PutProfile(methods[4])(obj, profile)


def mute_notifications() -> str:
    """Turn Do not disturb on (alarms only); returns the profile to put back."""
    before = _get_quiet_hours()
    _remember("notifications", before)
    _set_quiet_hours(_ALARMS_ONLY)
    print(f"Do not disturb on (was {before.rsplit('.', 1)[-1]}).")
    return before


def unmute_notifications(before: str) -> None:
    _set_quiet_hours(before)
    print(f"Do not disturb restored ({before.rsplit('.', 1)[-1]}).")


# --- Windows ------------------------------------------------------------------

_GW_OWNER = 4
_GWL_EXSTYLE = -20
_WS_EX_TOOLWINDOW = 0x80
_DWMWA_CLOAKED = 14
_SW_RESTORE = 9
_SW_SHOWMINNOACTIVE = 7
_SHELL_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"}


def _open_windows() -> list[int]:
    """Visible, not minimized app windows, top of the z-order first."""
    found: list[int] = []

    def visit(hwnd, _):
        if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
            return True
        if user32.GetWindow(hwnd, _GW_OWNER) or not user32.GetWindowTextLengthW(hwnd):
            return True
        if user32.GetWindowLongW(hwnd, _GWL_EXSTYLE) & _WS_EX_TOOLWINDOW:
            return True
        cloaked = wintypes.DWORD()
        dwmapi.DwmGetWindowAttribute(
            wintypes.HWND(hwnd),
            _DWMWA_CLOAKED,
            ctypes.byref(cloaked),
            ctypes.sizeof(cloaked),
        )
        if cloaked.value:  # hidden by the shell (other desktops, suspended apps)
            return True
        name = ctypes.create_unicode_buffer(64)
        user32.GetClassNameW(hwnd, name, 64)
        if name.value not in _SHELL_CLASSES:
            found.append(hwnd)
        return True

    user32.EnumWindows(WNDENUMPROC(visit), 0)
    return found


def minimize_windows() -> list[int]:
    """Minimize every open app window; returns them for ``restore_windows``."""
    windows = _open_windows()
    _remember("windows", windows)
    for hwnd in windows:
        user32.ShowWindow(hwnd, _SW_SHOWMINNOACTIVE)
    time.sleep(0.5)
    still_open = sum(1 for hwnd in windows if not user32.IsIconic(hwnd))
    print(f"Minimized {len(windows) - still_open} of {len(windows)} windows.")
    return windows


def restore_windows(windows: list[int]) -> None:
    """Un-minimize the windows, bottom first, so the z-order comes back too."""
    for hwnd in reversed(windows):
        if user32.IsWindow(hwnd) and user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, _SW_RESTORE)
    left = sum(1 for hwnd in windows if user32.IsWindow(hwnd) and user32.IsIconic(hwnd))
    print(f"Restored {len(windows) - left} of {len(windows)} windows.")


# --- Stopping the run on the user's input -----------------------------------


class _MouseHook(ctypes.Structure):
    _fields_ = [
        ("pt", wintypes.POINT),
        ("mouseData", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _KeyHook(ctypes.Structure):
    _fields_ = [
        ("vkCode", wintypes.DWORD),
        ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


_WH_KEYBOARD_LL, _WH_MOUSE_LL = 13, 14
_WM_QUIT = 0x0012
_WM_MOUSEMOVE = 0x0200
_WM_KEYDOWN, _WM_SYSKEYDOWN = 0x0100, 0x0104
_LLMHF_INJECTED, _LLKHF_INJECTED = 0x01, 0x10


class InputGuard:
    """Stops the run when the user types, clicks, scrolls or moves the mouse.

    The run's own input is synthetic: its keys and clicks reach the hooks
    flagged as injected, and pyautogui moves the pointer with SetCursorPos,
    which the hooks never see. Any other event is the user. A nudged mouse
    is tolerated: the run stops once the pointer has travelled more than
    ``MOUSE_TOLERANCE`` pixels within ``MOUSE_WINDOW`` seconds.

    Stopping raises KeyboardInterrupt in the main thread, so the run's
    ``finally`` blocks clean up as they do for Ctrl+C.
    """

    MOUSE_TOLERANCE = 40  # pixels
    MOUSE_WINDOW = 1.0  # seconds

    def __init__(self):
        self.reason = ""
        self._moves: collections.deque[tuple[float, float]] = collections.deque()
        self._thread_id = 0
        self._ready = threading.Event()
        self._thread: threading.Thread | None = None
        # Kept referenced: Windows calls them for as long as the hooks exist.
        self._mouse_proc = HOOKPROC(self._on_mouse)
        self._key_proc = HOOKPROC(self._on_key)

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        self._ready.wait(5)

    def stop(self) -> None:
        if self._thread_id:
            user32.PostThreadMessageW(self._thread_id, _WM_QUIT, 0, 0)
        if self._thread:
            self._thread.join(2)

    def _run(self) -> None:
        self._thread_id = kernel32.GetCurrentThreadId()
        module = kernel32.GetModuleHandleW(None)
        hooks = [
            user32.SetWindowsHookExW(_WH_MOUSE_LL, self._mouse_proc, module, 0),
            user32.SetWindowsHookExW(_WH_KEYBOARD_LL, self._key_proc, module, 0),
        ]
        self._ready.set()
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            pass
        for hook in hooks:
            user32.UnhookWindowsHookEx(hook)

    def _stop_run(self, reason: str) -> None:
        if not self.reason:
            self.reason = reason
            _thread.interrupt_main()

    def _on_mouse(self, code, wparam, lparam):
        if code == 0:
            event = ctypes.cast(lparam, ctypes.POINTER(_MouseHook)).contents
            if not event.flags & _LLMHF_INJECTED:
                if wparam == _WM_MOUSEMOVE:
                    self._moved(event.pt.x, event.pt.y)
                else:
                    self._stop_run("the mouse was clicked or scrolled")
        return user32.CallNextHookEx(None, code, wparam, lparam)

    def _moved(self, x: int, y: int) -> None:
        now = time.monotonic()
        here = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(here))  # where the pointer was before
        self._moves.append((now, math.hypot(x - here.x, y - here.y)))
        while self._moves and now - self._moves[0][0] > self.MOUSE_WINDOW:
            self._moves.popleft()
        if sum(d for _, d in self._moves) > self.MOUSE_TOLERANCE:
            self._stop_run("the mouse was moved")

    def _on_key(self, code, wparam, lparam):
        if code == 0 and wparam in (_WM_KEYDOWN, _WM_SYSKEYDOWN):
            event = ctypes.cast(lparam, ctypes.POINTER(_KeyHook)).contents
            if not event.flags & _LLKHF_INJECTED:
                self._stop_run("a key was pressed")
        return user32.CallNextHookEx(None, code, wparam, lparam)
