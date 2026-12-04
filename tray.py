"""Windows notification icon and process controls."""
import os
import subprocess
import sys
from pathlib import Path
from dotenv import dotenv_values

from atelier.providers import PROVIDERS
from atelier.version import running_version

ROOT = Path(__file__).resolve().parent
PYTHONW = ROOT / ".venv/Scripts/pythonw.exe"


def start_tray():
    subprocess.Popen([PYTHONW, __file__, "--tray"], cwd=ROOT, creationflags=subprocess.CREATE_NO_WINDOW)


def status_lines(running, provider="openai"):
    from atelier.key_status import key_notice
    from atelier.version import installed_version, zip_version

    lines = [] if zip_version() else [f"アプリ {installed_version()}　／　稼働版 {running}"]
    notice = key_notice(ROOT / "data", provider)
    if notice:
        lines.append(notice)
    return lines


def run_tray():
    import win32api
    import win32con as wc
    import win32gui as gui
    from atelier.windows_instance import INSTANCE, activate_settings, claim, selected_provider

    instance = claim("Tray")
    if instance is None:
        return
    callback = wc.WM_APP + 1
    icon = gui.LoadImage(0, str(ROOT / "assets/atelier.ico"), wc.IMAGE_ICON, 0, 0,
                         wc.LR_LOADFROMFILE | wc.LR_DEFAULTSIZE)

    def add_icon(hwnd, *_):
        flags = gui.NIF_ICON | gui.NIF_MESSAGE | gui.NIF_TIP
        try:
            gui.Shell_NotifyIcon(gui.NIM_ADD, (hwnd, 1, flags, callback, icon, "Discord Atelier"))
        except gui.error:
            pass  # Explorer broadcasts TaskbarCreated when its notification area is ready.
        return 0

    def destroy(hwnd, *_):
        try:
            gui.Shell_NotifyIcon(gui.NIM_DELETE, (hwnd, 1))
        finally:
            gui.PostQuitMessage(0)
        return 0

    urls = {4: "https://discord.com/developers/applications"}

    def open_menu(hwnd, _, icon_id, event):
        if event not in (wc.WM_LBUTTONUP, wc.WM_RBUTTONUP):
            return 0
        menu = gui.CreatePopupMenu()
        try:
            gui.SetForegroundWindow(hwnd)
            running = running_version()
            stopped = running == "停止中"
            provider = dotenv_values(ROOT / ".env", interpolate=False).get("AI_PROVIDER", "openai")
            service = PROVIDERS.get(provider)
            menu_service = PROVIDERS.get(selected_provider()) or service
            lines = status_lines(running, provider) if service else []
            for line in lines:
                gui.AppendMenu(menu, wc.MF_GRAYED, 0, line)
            if lines:
                gui.AppendMenu(menu, wc.MF_SEPARATOR, 0, "")
            actions = ((7 if stopped else 1, "Botを起動" if stopped else "Botを再起動"),
                       (2, "Botは停止中" if stopped else "Botを停止"),
                       (3, "設定アプリを開く"), (4, "Discord Developer Portal を開く"))
            if menu_service and menu_service.usage:
                urls[5], urls[8] = menu_service.keys, menu_service.usage
                actions += ((5, menu_service.label + " の API キーを開く"), (8, menu_service.label + " の使用量を開く"))
            actions += ((6, "システムトレイから非表示にする"),)
            for command, label in actions:
                if command == 6:
                    gui.AppendMenu(menu, wc.MF_SEPARATOR, 0, "")
                flags = wc.MF_GRAYED if stopped and command == 2 else wc.MF_STRING
                gui.AppendMenu(menu, flags, command, label)
            x, y = gui.GetCursorPos()
            gui.TrackPopupMenu(menu, wc.TPM_RIGHTBUTTON, x, y, 0, hwnd, None)
        finally:
            gui.PostMessage(hwnd, wc.WM_NULL, 0, 0)
            gui.DestroyMenu(menu)
        return 0

    def choose(hwnd, _, command, unused):
        try:
            if command in (1, 2, 7):
                subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                                ROOT / "install-startup.ps1", "-Action", {1: "Restart", 2: "Stop", 7: "Start"}[command]],
                               creationflags=subprocess.CREATE_NO_WINDOW, check=True)
            elif command == 3 and not activate_settings():
                subprocess.Popen([PYTHONW, ROOT / "atelier_gui.pyw"], cwd=ROOT)
            elif command in urls:
                os.startfile(urls[command])
            elif command == 6:
                gui.DestroyWindow(hwnd)
        except (OSError, subprocess.SubprocessError) as exc:
            gui.MessageBox(hwnd, str(exc), "Discord Atelier", wc.MB_ICONERROR)
        return 0

    cls = gui.WNDCLASS()
    cls.hInstance = win32api.GetModuleHandle(None)
    cls.lpszClassName = INSTANCE + ".Tray"
    cls.lpfnWndProc = {callback: open_menu, wc.WM_COMMAND: choose, wc.WM_DESTROY: destroy,
                       gui.RegisterWindowMessage("TaskbarCreated"): add_icon}
    atom = gui.RegisterClass(cls)
    hwnd = gui.CreateWindowEx(wc.WS_EX_TOOLWINDOW, atom, "Discord Atelier Tray", wc.WS_POPUP,
                              0, 0, 0, 0, 0, 0, cls.hInstance, None)
    try:
        add_icon(hwnd)
        gui.PumpMessages()
    finally:
        gui.DestroyIcon(icon)
        instance.Close()


if __name__ == "__main__":
    if "--tray" in sys.argv:
        run_tray()
