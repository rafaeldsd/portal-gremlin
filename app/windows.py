"""Tudo o que fala com o Windows e com a janela do jogo.

As regras da GGG no início de app.py valem também aqui: é este ficheiro que envia o atalho de copiar.
"""
import ctypes
import re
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


class MOUSEINPUT(ctypes.Structure):  # só aqui para a união ter o tamanho certo
    _fields_ = [("dx", w.LONG), ("dy", w.LONG), ("mouseData", w.DWORD), ("dwFlags", w.DWORD), ("time", w.DWORD),
                ("dwExtraInfo", ctypes.c_size_t)]


class _U(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", w.DWORD), ("u", _U)]


u32.SendInput.argtypes = [w.UINT, ctypes.POINTER(INPUT), ctypes.c_int]


def so_eu():
    """Só uma cópia pode ouvir os botões: com duas abertas, um clique mandava duas ações para o jogo."""
    k32.CreateMutexW.argtypes, k32.CreateMutexW.restype = [ctypes.c_void_p, w.BOOL, w.LPCWSTR], w.HANDLE
    trava = k32.CreateMutexW(None, False, "Local\\PortalGremlinTeclas")  # o Windows larga-a quando o programa acaba
    if ctypes.get_last_error() == 183:  # já existe
        k32.CloseHandle(trava)
        return False
    return bool(trava)


def premida(vk):
    return bool(vk) and u32.GetAsyncKeyState(vk) < 0


def tecla(scan, solta=False):
    i = INPUT(1, _U(ki=KEYBDINPUT(0, scan, 0x8 | (0x2 if solta else 0), 0, 0)))
    u32.SendInput(1, ctypes.byref(i), ctypes.sizeof(INPUT))


def copiar_item():
    """Ctrl+Alt+C: o atalho do próprio jogo que copia o item com os tiers."""
    ctrl, alt, c = 0x1D, 0x38, 0x2E
    try:
        for s in (ctrl, alt, c):
            tecla(s)
            time.sleep(.015)
    finally:  # nunca deixar Ctrl ou Alt presos
        for s in (c, alt, ctrl):
            tecla(s, True)


def jogo_a_frente():
    """(janela, programa) do jogo, se for ele que está à frente; senão None."""
    pid, janela = w.DWORD(), u32.GetForegroundWindow()
    u32.GetWindowThreadProcessId(janela, ctypes.byref(pid))
    h = k32.OpenProcess(0x1000, False, pid.value)
    if not h:
        return None
    try:
        buf, tam = ctypes.create_unicode_buffer(520), w.DWORD(520)
        ok = k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(tam))
        return (janela, Path(buf.value)) if ok and Path(buf.value).name.lower().startswith("pathofexile") else None
    finally:
        k32.CloseHandle(h)


def area(janela):
    """(x, y, largura, altura) do jogo no ecrã, ou None se estiver minimizado ou fechado."""
    r, p = w.RECT(), w.POINT(0, 0)
    if not (janela and u32.GetClientRect(janela, ctypes.byref(r)) and u32.ClientToScreen(janela, ctypes.byref(p))) or r.bottom < 300:
        return None
    return p.x, p.y, r.right, r.bottom


def ler_clipboard():
    for _ in range(10):  # outra aplicação pode tê-la aberta por instantes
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


def achar_log():
    raizes = []
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as k:
            steam = Path(winreg.QueryValueEx(k, "SteamPath")[0])
        raizes.append(steam)
        vdf = steam / "steamapps/libraryfolders.vdf"
        if vdf.exists():
            raizes += [Path(p.replace("\\\\", "\\")) for p in
                       re.findall(r'"path"\s+"([^"]+)"', vdf.read_text(encoding="utf-8", errors="replace"))]
    except OSError:
        pass
    locais = [r / "steamapps/common/Path of Exile 2/logs/Client.txt" for r in raizes]
    locais.append(Path(r"C:\Program Files (x86)\Grinding Gear Games\Path of Exile 2\logs\Client.txt"))
    return next((p for p in locais if p.exists()), locais[-1])
