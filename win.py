"""The Windows calls Write Anywhere needs: global hotkey, typing, window info."""
import ctypes
import time
from ctypes import wintypes as w

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)

WM_HOTKEY = 0x0312
MOD_NOREPEAT = 0x4000
MODIFIERS = {"alt": 1, "ctrl": 2, "shift": 4, "win": 8}
KEYS = {"space": 0x20, "tab": 0x09, "enter": 0x0D, "pause": 0x13, "capslock": 0x14,
        "insert": 0x2D, "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22,
        **{f"f{n}": 0x6F + n for n in range(1, 25)}}
VK_ESCAPE = 0x1B
HELD_MODIFIERS = (0x10, 0x11, 0x12, 0x5B, 0x5C)  # shift, ctrl, alt, left win, right win


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", w.WORD), ("wScan", w.WORD), ("dwFlags", w.DWORD),
                ("time", w.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class MOUSEINPUT(ctypes.Structure):  # only here so INPUT gets its real size
    _fields_ = [("dx", w.LONG), ("dy", w.LONG), ("mouseData", w.DWORD),
                ("dwFlags", w.DWORD), ("time", w.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", w.DWORD), ("u", _INPUTUNION)]


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", w.DWORD), ("rcMonitor", w.RECT), ("rcWork", w.RECT), ("dwFlags", w.DWORD)]


user32.SendInput.argtypes = [w.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.SendInput.restype = w.UINT
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.GetForegroundWindow.restype = w.HWND
user32.GetWindowThreadProcessId.argtypes = [w.HWND, ctypes.POINTER(w.DWORD)]
user32.RegisterHotKey.argtypes = [w.HWND, ctypes.c_int, w.UINT, w.UINT]
user32.UnregisterHotKey.argtypes = [w.HWND, ctypes.c_int]
user32.GetMessageW.argtypes = [ctypes.POINTER(w.MSG), w.HWND, w.UINT, w.UINT]
user32.PeekMessageW.argtypes = [ctypes.POINTER(w.MSG), w.HWND, w.UINT, w.UINT, w.UINT]
user32.MonitorFromWindow.argtypes = [w.HWND, w.DWORD]
user32.MonitorFromWindow.restype = w.HMONITOR
user32.GetMonitorInfoW.argtypes = [w.HMONITOR, ctypes.POINTER(MONITORINFO)]
user32.GetClassNameW.argtypes = [w.HWND, w.LPWSTR, ctypes.c_int]
user32.GetWindowRect.argtypes = [w.HWND, ctypes.POINTER(w.RECT)]
user32.FindWindowW.argtypes = [w.LPCWSTR, w.LPCWSTR]
user32.FindWindowW.restype = w.HWND
user32.IsWindowVisible.argtypes = [w.HWND]
kernel32.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
kernel32.OpenProcess.restype = w.HANDLE
kernel32.GetCurrentProcess.restype = w.HANDLE
kernel32.CloseHandle.argtypes = [w.HANDLE]
kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, w.BOOL, w.LPCWSTR]
kernel32.CreateMutexW.restype = w.HANDLE
advapi32.OpenProcessToken.argtypes = [w.HANDLE, w.DWORD, ctypes.POINTER(w.HANDLE)]
advapi32.GetTokenInformation.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD,
                                         ctypes.POINTER(w.DWORD)]


def parse_hotkey(text):
    """'ctrl+shift+space' -> (modifier flags, virtual key)."""
    *mods, key = [part.strip().lower() for part in text.split("+")]
    if key in KEYS:
        vk = KEYS[key]
    elif len(key) == 1 and key.isascii() and key.isalnum():
        vk = ord(key.upper())
    else:
        raise ValueError(f"Unknown key {key!r} in hotkey {text!r}")
    flags = 0
    for mod in mods:
        if mod not in MODIFIERS:
            raise ValueError(f"Unknown modifier {mod!r} in hotkey {text!r}")
        flags |= MODIFIERS[mod]
    return flags, vk


def key_down(vk):
    return bool(user32.GetAsyncKeyState(vk) & 0x8000)


def wait_for_modifiers_up(timeout):
    """Typing while Ctrl is held would fire shortcuts, so wait for the keys to come up."""
    deadline = time.monotonic() + timeout
    while any(key_down(vk) for vk in HELD_MODIFIERS):
        if time.monotonic() > deadline:
            return False
        time.sleep(0.01)
    return True


def foreground():
    return user32.GetForegroundWindow()


def _elevated(process):
    token = w.HANDLE()
    if not advapi32.OpenProcessToken(process, 0x0008, ctypes.byref(token)):
        return None
    try:
        value, size = w.DWORD(), w.DWORD()
        ok = advapi32.GetTokenInformation(token, 20, ctypes.byref(value), 4, ctypes.byref(size))
        return bool(value.value) if ok else None
    finally:
        kernel32.CloseHandle(token)


def blocks_typing(hwnd):
    """Windows silently drops input sent to a program running as administrator."""
    if _elevated(kernel32.GetCurrentProcess()):
        return False
    pid = w.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    process = kernel32.OpenProcess(0x1000, False, pid.value)
    if not process:
        return False
    try:
        return _elevated(process) is not False
    finally:
        kernel32.CloseHandle(process)


def type_text(text, hwnd):
    """Type into the focused field. False if focus left `hwnd` before the end."""
    units = memoryview(text.encode("utf-16-le")).cast("H")
    for start in range(0, len(units), 32):
        if foreground() != hwnd:
            return False
        chunk = units[start:start + 32]
        events = (INPUT * (2 * len(chunk)))()
        for i, unit in enumerate(chunk):
            for up in (0, 1):
                events[2 * i + up].type = 1
                events[2 * i + up].u.ki = KEYBDINPUT(0, unit, 0x0004 | (0x0002 if up else 0), 0, 0)
        if user32.SendInput(len(events), events, ctypes.sizeof(INPUT)) != len(events):
            raise ctypes.WinError(ctypes.get_last_error())
        time.sleep(0.004)
    return True


def work_area(hwnd):
    """Usable rectangle and scale of the monitor that shows `hwnd`."""
    monitor = user32.MonitorFromWindow(hwnd, 1)
    info = MONITORINFO(cbSize=ctypes.sizeof(MONITORINFO))
    user32.GetMonitorInfoW(monitor, ctypes.byref(info))
    dx, dy = w.UINT(96), w.UINT(96)
    ctypes.windll.shcore.GetDpiForMonitor(w.HMONITOR(monitor), 0, ctypes.byref(dx), ctypes.byref(dy))
    r = info.rcWork
    return (r.left, r.top, r.right, r.bottom), dx.value / 96


def bubble_place():
    """Where the bubble goes: the monitor in use, its scale, and what is in the way."""
    hwnd = foreground()
    area, scale = work_area(hwnd)
    wispr = user32.FindWindowW("Chrome_WidgetWin_1", "Status")  # Wispr Flow uses the same spot
    return area, scale, covers_monitor(hwnd), bool(wispr and user32.IsWindowVisible(wispr))


def covers_monitor(hwnd):
    """True for full-screen video and games, false for the desktop itself."""
    name = ctypes.create_unicode_buffer(32)
    user32.GetClassNameW(hwnd, name, 32)
    if not hwnd or name.value in ("Progman", "WorkerW"):
        return False
    info = MONITORINFO(cbSize=ctypes.sizeof(MONITORINFO))
    user32.GetMonitorInfoW(user32.MonitorFromWindow(hwnd, 1), ctypes.byref(info))
    r, m = w.RECT(), info.rcMonitor
    user32.GetWindowRect(hwnd, ctypes.byref(r))
    # A maximized window also reaches the edges, but leaves the taskbar's strip free.
    return (r.left, r.top, r.right, r.bottom) == (m.left, m.top, m.right, m.bottom)


def claim_single_instance(name):
    kernel32.CreateMutexW(None, False, name)
    return ctypes.get_last_error() != 183


def use_real_pixels():
    user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
