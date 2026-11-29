"""Windows shell identity for the Tk settings window and its launcher."""
import ctypes as C
from ctypes import wintypes as W
from pathlib import Path
from subprocess import list2cmdline
from uuid import UUID

ROOT = Path(__file__).resolve().parents[1]
ICON = ROOT / "assets/atelier.ico"
APP_ID = "DiscordAtelier.Settings"
GUID = C.c_ubyte * 16
IID_STORE = GUID.from_buffer_copy(UUID("886d8eeb-8cf2-4446-8d02-cdba1dbdcf99").bytes_le)
APP_KEYS = GUID.from_buffer_copy(UUID("9f4c2855-9f79-4b39-a8d0-e1d42de1d5f3").bytes_le)


class PropertyKey(C.Structure):
    _fields_ = [("fmtid", GUID), ("pid", W.DWORD)]


class PropVariant(C.Structure):
    _fields_ = [("vt", W.WORD), ("reserved", W.WORD * 3), ("value", C.c_wchar_p),
                ("padding", C.c_void_p)]


def set_properties(store, properties, *, commit=False):
    # IPropertyStore inherits IUnknown. SetValue, Commit and Release are slots 6, 7 and 2.
    table = C.cast(store, C.POINTER(C.POINTER(C.c_void_p))).contents
    set_value = C.WINFUNCTYPE(C.HRESULT, C.c_void_p, C.POINTER(PropertyKey), C.POINTER(PropVariant))(table[6])
    try:
        for pid, text in properties:
            key = PropertyKey(APP_KEYS, pid)
            value = PropVariant(vt=31, value=text)  # VT_LPWSTR, borrowed for this call
            set_value(store, C.byref(key), C.byref(value))
        if commit:
            C.WINFUNCTYPE(C.HRESULT, C.c_void_p)(table[7])(store)
    finally:
        C.WINFUNCTYPE(W.ULONG, C.c_void_p)(table[2])(store)


def init_process():
    C.OleDLL("shell32").SetCurrentProcessExplicitAppUserModelID(APP_ID)
    C.windll.user32.SetProcessDPIAware()


def setup_window(window):
    window.iconbitmap(default=str(ICON))
    window.update_idletasks()
    hwnd = W.HWND(int(window.wm_frame(), 16))
    user = C.windll.user32
    user.LoadImageW.argtypes = (W.HINSTANCE, W.LPCWSTR, W.UINT, C.c_int, C.c_int, W.UINT)
    user.LoadImageW.restype = W.HANDLE
    user.SendMessageW.argtypes = (W.HWND, W.UINT, W.WPARAM, W.LPARAM)
    user.SendMessageW.restype = C.c_ssize_t
    dpi = user.GetDpiForWindow(hwnd)
    for role, metric in ((0, 49), (1, 11)):  # ICON_SMALL / ICON_BIG, SM_CXSMICON / SM_CXICON
        size = user.GetSystemMetricsForDpi(metric, dpi)
        handle = user.LoadImageW(None, str(ICON), 1, size, size, 0x10)  # IMAGE_ICON, LR_LOADFROMFILE
        if not handle:
            raise C.WinError()
        user.SendMessageW(hwnd, 0x80, role, handle)  # WM_SETICON; keep HICON alive for the window
    shell = C.OleDLL("shell32")
    store = C.c_void_p()
    shell.SHGetPropertyStoreForWindow(hwnd, C.byref(IID_STORE), C.byref(store))
    launcher = ROOT / ".venv/Scripts/pythonw.exe"
    command = list2cmdline([str(launcher), str(ROOT / "atelier_gui.pyw")])
    set_properties(store, [(2, command), (3, f"{ICON},0"), (4, "Discord Atelier"), (5, APP_ID)])


def stamp_shortcut(path):
    store = C.c_void_p()
    shell = C.OleDLL("shell32")
    shell.SHGetPropertyStoreFromParsingName(str(path), None, 2, C.byref(IID_STORE), C.byref(store))
    set_properties(store, [(5, APP_ID)], commit=True)


if __name__ == "__main__":
    stamp_shortcut(ROOT / "Discord Atelier.lnk")
