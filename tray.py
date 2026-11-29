"""Windows notification icon and process controls."""
import json
import os
import subprocess
import sys
from datetime import date
from pathlib import Path

from dotenv import dotenv_values
from atelier.version import running_version

ROOT = Path(__file__).resolve().parent
PYTHONW = ROOT / ".venv/Scripts/pythonw.exe"


def start_tray():
    subprocess.Popen([PYTHONW, __file__, "--tray"], cwd=ROOT, creationflags=subprocess.CREATE_NO_WINDOW)


def snapshot(running=None):
    from atelier.key_status import key_notice
    from atelier.sessions import Sessions, battery_cycle
    from atelier.version import installed_version

    env = dotenv_values(ROOT / ".env")
    budget = float(env.get("BATTERY_MONTHLY_USD", "99"))
    renewal = int(env.get("BATTERY_RENEWAL_DAY", "1"))
    if budget <= 0 or not 1 <= renewal <= 31:
        raise ValueError("Invalid budget settings")
    cycle = battery_cycle(date.today(), renewal)
    spent = Sessions(ROOT / "data/sessions.sqlite3").battery_spend(cycle)
    supported = env.get("OPENAI_MODEL", "gpt-6-luna") == "gpt-6-luna"
    return dict(budget=budget, spent=spent, percent=max(0, 100*(1-spent/budget)),
                          key_notice=key_notice(ROOT / "data"), renewal=renewal, supported=supported,
                          installed=installed_version(), running=running_version() if running is None else running)


def status_lines(running):
    from atelier.key_status import key_notice
    from atelier.version import installed_version

    lines = [f"アプリ {installed_version()}　／　稼働版 {running}"]
    notice = key_notice(ROOT / "data")
    if notice:
        lines.append(notice)
    return lines


def run_tray():
    import win32api
    import win32con as wc
    import win32gui as gui
    from atelier.windows_instance import INSTANCE, activate_settings, claim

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

    def open_menu(hwnd, _, icon_id, event):
        if event not in (wc.WM_LBUTTONUP, wc.WM_RBUTTONUP):
            return 0
        menu = gui.CreatePopupMenu()
        try:
            gui.SetForegroundWindow(hwnd)
            running = running_version()
            stopped = running == "停止中"
            for line in status_lines(running):
                gui.AppendMenu(menu, wc.MF_GRAYED, 0, line)
            gui.AppendMenu(menu, wc.MF_SEPARATOR, 0, "")
            actions = ((7 if stopped else 1, "Botを起動" if stopped else "Botを再起動"),
                       (2, "Botは停止中" if stopped else "Botを停止"),
                       (3, "設定アプリを開く"), (4, "Discord Developer Portal を開く"),
                       (5, "OpenAI API Keys を開く"), (6, "システムトレイから非表示にする"))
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
            elif command in (4, 5):
                os.startfile({4: "https://discord.com/developers/applications",
                              5: "https://platform.openai.com/api-keys"}[command])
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
    else:
        print(json.dumps(snapshot()))
