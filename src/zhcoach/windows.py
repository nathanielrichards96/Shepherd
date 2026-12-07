import ctypes
from ctypes import wintypes
from pathlib import PureWindowsPath

# Generals Online 2026.12.2 (7 Dec 2026) renamed its client: genonline_zerohour.exe, started via the
# EasyAntiCheat bootstrapper genonline_zerohour_protected.exe, from %LOCALAPPDATA%\genonline\zerohour.
GAME_EXECUTABLES={'generalsonlinezh.exe','generalsonlinezh_60.exe','generals.exe','game.dat',
                  'genonline_zerohour.exe','genonline_zerohour_protected.exe'}
# Retail/old clients title the window '... Generals Zero Hour ...'; the executable check is the real gate.
TITLE_MARKERS=('Generals Zero Hour','Generals Online','Zero Hour','Generals')


def process_image(pid):
    """OS executable identity only; no PROCESS_VM_READ or game-memory access."""
    kernel=ctypes.windll.kernel32
    kernel.OpenProcess.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD]
    kernel.OpenProcess.restype=wintypes.HANDLE
    kernel.QueryFullProcessImageNameW.argtypes=[wintypes.HANDLE,wintypes.DWORD,wintypes.LPWSTR,ctypes.POINTER(wintypes.DWORD)]
    kernel.QueryFullProcessImageNameW.restype=wintypes.BOOL
    kernel.CloseHandle.argtypes=[wintypes.HANDLE]
    handle=kernel.OpenProcess(0x1000,False,pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:return None
    try:
        size=wintypes.DWORD(32768);buffer=ctypes.create_unicode_buffer(size.value)
        return buffer.value if kernel.QueryFullProcessImageNameW(handle,0,buffer,ctypes.byref(size)) else None
    finally:kernel.CloseHandle(handle)


def is_game_window(hwnd):
    import win32gui,win32process
    if not hwnd:return False
    title=win32gui.GetWindowText(hwnd)
    if not any(marker in title for marker in TITLE_MARKERS):return False
    try:
        _,pid=win32process.GetWindowThreadProcessId(hwnd)
        image=process_image(pid)
        return bool(image and PureWindowsPath(image).name.casefold() in GAME_EXECUTABLES)
    except Exception:return False


def find_game_window():
    import win32gui
    windows=[]
    win32gui.EnumWindows(lambda h,_:windows.append(h) if win32gui.IsWindowVisible(h) and is_game_window(h) else None,None)
    foreground=win32gui.GetForegroundWindow()
    if foreground in windows:return foreground
    return windows[0] if len(windows)==1 else None


def click_through(window, enabled):
    user = ctypes.windll.user32
    user.GetParent.argtypes = [wintypes.HWND]
    user.GetParent.restype = wintypes.HWND
    user.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    user.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
    hwnd = user.GetParent(window.winfo_id()) or window.winfo_id()
    style = user.GetWindowLongW(hwnd, -20)
    flags = 0x20 | 0x80000 | 0x08000000  # Transparent, layered, NOACTIVATE.
    user.SetWindowLongW(hwnd, -20, style | flags if enabled else style & ~0x20)
    return bool(user.GetWindowLongW(hwnd, -20) & 0x20)


def prevent_activation(window,enabled=True):
    user=ctypes.windll.user32
    user.GetParent.argtypes=[wintypes.HWND];user.GetParent.restype=wintypes.HWND
    user.GetWindowLongW.argtypes=[wintypes.HWND,ctypes.c_int]
    user.SetWindowLongW.argtypes=[wintypes.HWND,ctypes.c_int,ctypes.c_long]
    hwnd=user.GetParent(window.winfo_id()) or window.winfo_id()
    style=user.GetWindowLongW(hwnd,-20);flag=0x08000000
    updated=style|flag if enabled else style&~flag
    if style!=updated:user.SetWindowLongW(hwnd,-20,updated)


def game_foreground():
    import win32gui
    return is_game_window(win32gui.GetForegroundWindow())


def key_held(key):
    virtual = {f'F{i}': 0x6f+i for i in range(1, 13)}.get(key)
    return bool(virtual and ctypes.windll.user32.GetAsyncKeyState(virtual) & 0x8000)
