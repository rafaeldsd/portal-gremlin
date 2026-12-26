"""Everything that talks to Windows and to the game's window.

The GGG rules at the top of app.py apply here too: this is the file that sends the copy shortcut.
"""
import ctypes
import re
import threading
import time
import winreg
from ctypes import wintypes as w
from pathlib import Path

u32 = ctypes.WinDLL("user32", use_last_error=True)
k32 = ctypes.WinDLL("kernel32", use_last_error=True)
u32.GetForegroundWindow.restype = w.HWND
u32.GetWindowThreadProcessId.argtypes = [w.HWND, ctypes.POINTER(w.DWORD)]
u32.GetAsyncKeyState.argtypes, u32.GetAsyncKeyState.restype = [ctypes.c_int], ctypes.c_short
u32.OpenClipboard.argtypes = [w.HWND]
u32.IsWindow.argtypes = [w.HWND]
u32.GetClientRect.argtypes = [w.HWND, ctypes.POINTER(w.RECT)]
u32.ClientToScreen.argtypes = [w.HWND, ctypes.POINTER(w.POINT)]
u32.MessageBoxW.argtypes = [w.HWND, w.LPCWSTR, w.LPCWSTR, w.UINT]
u32.GetClipboardData.argtypes, u32.GetClipboardData.restype = [w.UINT], w.HANDLE
u32.GetParent.argtypes, u32.GetParent.restype = [w.HWND], w.HWND
u32.GetWindowLongW.argtypes = [w.HWND, ctypes.c_int]
u32.SetWindowLongW.argtypes = [w.HWND, ctypes.c_int, ctypes.c_long]
k32.GlobalLock.argtypes, k32.GlobalLock.restype = [w.HANDLE], ctypes.c_void_p
k32.GlobalUnlock.argtypes = [w.HANDLE]
k32.OpenProcess.argtypes, k32.OpenProcess.restype = [w.DWORD, w.BOOL, w.DWORD], w.HANDLE
k32.CloseHandle.argtypes = [w.HANDLE]
k32.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", w.WORD), ("wScan", w.WORD), ("dwFlags", w.DWORD), ("time", w.DWORD),
                ("dwExtraInfo", ctypes.c_size_t)]


class MOUSEINPUT(ctypes.Structure):  # only here so the union has the right size
    _fields_ = [("dx", w.LONG), ("dy", w.LONG), ("mouseData", w.DWORD), ("dwFlags", w.DWORD), ("time", w.DWORD),
                ("dwExtraInfo", ctypes.c_size_t)]


class _U(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", w.DWORD), ("u", _U)]


u32.SendInput.argtypes = [w.UINT, ctypes.POINTER(INPUT), ctypes.c_int]


def only_me():
    """Only one copy may listen to the buttons: with two open, one click would send two actions to the game."""
    k32.CreateMutexW.argtypes, k32.CreateMutexW.restype = [ctypes.c_void_p, w.BOOL, w.LPCWSTR], w.HANDLE
    locks = k32.CreateMutexW(None, False, "Local\\PortalGremlinTeclas")  # Windows releases it when the program ends
    if ctypes.get_last_error() == 183:  # already exists
        k32.CloseHandle(locks)
        return False
    return bool(locks)


def is_pressed(vk):
    return bool(vk) and u32.GetAsyncKeyState(vk) < 0


def key_name(scan, release=False):
    i = INPUT(1, _U(ki=KEYBDINPUT(0, scan, 0x8 | (0x2 if release else 0), 0, 0)))
    u32.SendInput(1, ctypes.byref(i), ctypes.sizeof(INPUT))


copying = threading.Lock()  # closing the app waits for this, so Ctrl or Alt are never left down


def modifiers_held():
    """Shift, Ctrl or Alt held by the player: sending the shortcut would let go of their key."""
    return any(is_pressed(vk) for vk in (0x10, 0x11, 0x12))


def copy_item():
    """Ctrl+Alt+C: the game's own shortcut, which copies the item with its tiers."""
    ctrl, alt, c = 0x1D, 0x38, 0x2E
    with copying:
        try:
            for s in (ctrl, alt, c):
                key_name(s)
                time.sleep(.015)
        finally:  # never leave Ctrl or Alt stuck down
            for s in (c, alt, ctrl):
                key_name(s, True)


def is_the_game(exe):
    """Path of Exile 2. The first game has the same program names, so its usual folder is left out."""
    return exe.name.lower().startswith("pathofexile") and "path of exile" not in (x.lower() for x in exe.parts)


def game_in_front():
    """(window, program) of the game, if it's in front; otherwise None."""
    pid, window = w.DWORD(), u32.GetForegroundWindow()
    u32.GetWindowThreadProcessId(window, ctypes.byref(pid))
    h = k32.OpenProcess(0x1000, False, pid.value)
    if not h:
        return None
    try:
        buf, size_of = ctypes.create_unicode_buffer(520), w.DWORD(520)
        ok = k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size_of))
        return (window, Path(buf.value)) if ok and is_the_game(Path(buf.value)) else None
    finally:
        k32.CloseHandle(h)


def area(window):
    """(x, y, width, height) of the game on screen, or None if minimised or closed."""
    r, p = w.RECT(), w.POINT(0, 0)
    if not (window and u32.GetClientRect(window, ctypes.byref(r)) and u32.ClientToScreen(window, ctypes.byref(p))) or r.bottom < 300:
        return None
    return p.x, p.y, r.right, r.bottom


def read_clipboard():
    for _ in range(10):  # another app may hold it open for a moment
        if u32.OpenClipboard(None):
            break
        time.sleep(.01)
    else:
        return ""
    try:
        h = u32.GetClipboardData(13)
        p = k32.GlobalLock(h) if h else None
        if not p:
            return ""
        try:
            return ctypes.wstring_at(p)
        finally:
            k32.GlobalUnlock(h)
    finally:
        u32.CloseClipboard()


def find_log():
    roots = []
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as k:
            steam = Path(winreg.QueryValueEx(k, "SteamPath")[0])
        roots.append(steam)
        vdf = steam / "steamapps/libraryfolders.vdf"
        if vdf.exists():
            roots += [Path(p.replace("\\\\", "\\")) for p in
                       re.findall(r'"path"\s+"([^"]+)"', vdf.read_text(encoding="utf-8", errors="replace"))]
    except OSError:
        pass
    local_mods = [r / "steamapps/common/Path of Exile 2/logs/Client.txt" for r in roots]
    local_mods.append(Path(r"C:\Program Files (x86)\Grinding Gear Games\Path of Exile 2\logs\Client.txt"))
    return next((p for p in local_mods if p.exists()), local_mods[-1])
