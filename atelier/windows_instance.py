"""Identify settings windows and singleton processes within one installation."""
import ctypes
from ctypes import wintypes
import hashlib
import os
from pathlib import Path
from time import sleep

import win32api
import win32con
import win32event
import win32gui
import winerror

ROOT = Path(__file__).resolve().parents[1]
INSTANCE = "DiscordAtelier." + hashlib.sha256(os.path.normcase(str(ROOT)).encode()).hexdigest()
PROPERTY = INSTANCE + ".Settings"
user = ctypes.windll.user32
user.GetPropW.argtypes = [wintypes.HWND, wintypes.LPCWSTR]
user.GetPropW.restype = wintypes.HANDLE
user.RemovePropW.argtypes = [wintypes.HWND, wintypes.LPCWSTR]
user.RemovePropW.restype = wintypes.HANDLE
user.SetPropW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.HANDLE]
user.GetLastActivePopup.argtypes = [wintypes.HWND]
user.GetLastActivePopup.restype = wintypes.HWND


def tray_visible():
    return bool(win32gui.FindWindow(INSTANCE + ".Tray", None))


def tray_process():
    import win32process
    hwnd = win32gui.FindWindow(INSTANCE + ".Tray", None)
    return (hwnd, win32process.GetWindowThreadProcessId(hwnd)[1]) if hwnd else (0, 0)


def claim(role):
    handle = win32event.CreateMutex(None, False, "Local\\" + INSTANCE + "." + role)
    if win32api.GetLastError() == winerror.ERROR_ALREADY_EXISTS:
        handle.Close()
        return None
    return handle


def mark_settings(hwnd):
    if not user.SetPropW(hwnd, PROPERTY, 1):
        raise ctypes.WinError()


def preview_provider(hwnd, provider=None):
    from atelier.providers import PROVIDERS
    for ident in PROVIDERS:
        name = PROPERTY + ".Provider." + ident
        if ident == provider:
            if not user.SetPropW(hwnd, name, 1):
                raise ctypes.WinError()
        elif user.GetPropW(hwnd, name):
            user.RemovePropW(hwnd, name)


def selected_provider():
    from atelier.providers import PROVIDERS
    selected = []
    def collect(hwnd, _):
        if user.GetPropW(hwnd, PROPERTY):
            selected.extend(ident for ident in PROVIDERS if user.GetPropW(hwnd, PROPERTY + ".Provider." + ident))
        return True
    win32gui.EnumWindows(collect, None)
    return next(iter(selected), None)


def activate_settings():
    matches = []
    def collect(hwnd, _):
        if user.GetPropW(hwnd, PROPERTY):
            matches.append(hwnd)
        return True
    win32gui.EnumWindows(collect, None)
    if not matches:
        return False
    hwnd = matches[0]
    if win32gui.IsIconic(hwnd):
        win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
    popup = user.GetLastActivePopup(hwnd)
    target = popup if popup and win32gui.IsWindowVisible(popup) else hwnd
    try:
        win32gui.SetForegroundWindow(target)
    except win32gui.error:
        win32gui.FlashWindow(target, True)
    return True


def claim_settings():
    if activate_settings():
        return None
    handle = claim("Settings")
    if handle is None:
        # Another launch may still be constructing the first window.
        for _ in range(100):
            if activate_settings():
                break
            sleep(0.05)
    return handle
