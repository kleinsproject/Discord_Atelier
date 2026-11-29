"""Windows tray launcher and the local budget snapshot used by the tray menu."""
import json
import subprocess
from datetime import date
from pathlib import Path

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parent


def start_tray():
    subprocess.Popen(["powershell.exe", "-NoProfile", "-STA", "-WindowStyle", "Hidden", "-ExecutionPolicy", "Bypass",
                      "-File", str(ROOT / "tray.ps1")], cwd=ROOT, creationflags=subprocess.CREATE_NO_WINDOW)


if __name__ == "__main__":
    from atelier.key_status import key_notice
    from atelier.sessions import Sessions, battery_cycle
    from atelier.version import installed_version, running_version

    env = dotenv_values(ROOT / ".env")
    budget = float(env.get("BATTERY_MONTHLY_USD", "99"))
    renewal = int(env.get("BATTERY_RENEWAL_DAY", "1"))
    if budget <= 0 or not 1 <= renewal <= 31:
        raise ValueError("Invalid budget settings")
    cycle = battery_cycle(date.today(), renewal)
    spent = Sessions(ROOT / "data/sessions.sqlite3").battery_spend(cycle)
    supported = env.get("OPENAI_MODEL", "gpt-6-luna") == "gpt-6-luna"
    print(json.dumps(dict(budget=budget, spent=spent, percent=max(0, 100*(1-spent/budget)),
                          key_notice=key_notice(ROOT / "data"), renewal=renewal, supported=supported,
                          installed=installed_version(), running=running_version())))
