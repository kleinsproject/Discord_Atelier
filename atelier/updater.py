"""Prepare a GitHub release in isolation, then install it after the GUI exits."""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

META = "atelier-build.json"
ASSET = "Discord-Atelier.zip"
LIMIT = 64 * 1024 * 1024
HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
ROOT_FILES = {"Atelier.cmd", "atelier_gui.pyw", "bot.py", "tray.py", "requirements.txt",
              "README.md", "install-startup.ps1", ".env.example", "share.example.md", "file_access.example.json"}


def update_lock(root):
    """An installation-local byte lock is released by Windows even if the helper exits early."""
    import msvcrt
    folder = root / "data"
    folder.mkdir(exist_ok=True)
    lock = (folder / "update.lock").open("a+b")
    lock.seek(0)
    try:
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        lock.close()
        return None
    return lock


def managed(name):
    return name in ROOT_FILES or bool(re.fullmatch(
        r"(?:atelier|cogs)/[A-Za-z_][A-Za-z0-9_]*\.py|prompts/[A-Za-z0-9_-]+\.md|assets/[A-Za-z0-9_-]+\.ico", name))


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def unpack(archive, target, version):
    with zipfile.ZipFile(archive) as package:
        names = package.namelist()
        if (len(set(n.casefold() for n in names)) != len(names) or META not in names
                or any(n != META and not managed(n) for n in names)
                or sum(i.file_size for i in package.infolist()) > LIMIT):
            raise ValueError("配布ZIPのファイル構成を確認できません。")
        info = json.loads(package.read(META))
        hashes = info["files"]
        if (info["version"] != version or set(hashes) != set(names) - {META}
                or not ROOT_FILES.issubset(hashes)):
            raise ValueError("配布ZIPのバージョンまたは内容が一致しません。")
        package.extractall(target)
        if any(digest(target / n) != h for n, h in hashes.items()):
            raise ValueError("配布ファイルの検証に失敗しました。")


def prepare(root, tag):
    from atelier.version import REPO, VERSION, release_info, zip_version
    current = zip_version(root)
    if not current or not re.fullmatch("v" + VERSION, tag) or tuple(map(int, tag[1:].split("."))) <= tuple(map(int,current.split("."))):
        raise ValueError("この版には更新できません。")
    info = release_info("tags/" + tag)
    asset = next((a for a in info["assets"] if a["name"] == ASSET), None)
    if (info["tag_name"] != tag or info.get("draft") or info.get("prerelease") or not asset
            or not re.fullmatch(r"sha256:[0-9a-f]{64}", asset.get("digest") or "")
            or not 0 < asset["size"] <= LIMIT):
        raise ValueError("リリースに検証可能なアプリ本体ZIPがありません。")
    stage = Path(tempfile.mkdtemp(prefix=".atelier-update-", dir=root))
    try:
        archive = stage / ASSET
        url = f"https://github.com/{REPO}/releases/download/{tag}/{ASSET}"
        try:
            with urlopen(Request(url, headers={"User-Agent":"Discord-Atelier"}), timeout=30) as src, archive.open("wb") as dst:
                while chunk := src.read(128 * 1024):
                    dst.write(chunk)
                    if dst.tell() > asset["size"]:
                        raise ValueError("配布ZIPのサイズが一致しません。")
        except HTTPError as exc:
            gh = shutil.which("gh.exe")
            if not gh or exc.code not in (403, 404):
                raise
            subprocess.run([gh, "release", "download", tag, "--repo", "github.com/" + REPO, "--pattern", ASSET,
                            "--dir", stage, "--clobber"], check=True, timeout=120, creationflags=HIDDEN)
        if archive.stat().st_size != asset["size"] or "sha256:" + digest(archive) != asset["digest"]:
            raise ValueError("GitHubの配布ZIPとチェックサムが一致しません。")
        new = stage / "new"
        unpack(archive, new, tag[1:])
        if digest(root / "requirements.txt") != digest(new / "requirements.txt"):
            subprocess.run([sys.executable, "-m", "pip", "download", "--only-binary=:all:", "-d", stage/"wheels",
                            "-r", new/"requirements.txt"], check=True, timeout=600, creationflags=HIDDEN)
        shutil.copyfile(Path(__file__), stage / "apply.py")
        return stage
    except Exception:
        shutil.rmtree(stage)
        raise


def apply(root, stage, start_bot):
    """Only replace manifest-owned files. Keep old files and environment until restart succeeds."""
    new = stage / "new"
    old = stage / "old"
    old.mkdir()
    previous = json.loads((root/META).read_text(encoding="utf-8-sig"))["files"]
    incoming = json.loads((new/META).read_text(encoding="utf-8-sig"))["files"]
    changed = []
    env = root / ".venv"
    try:
        for name in sorted(set(previous) | set(incoming)) + [META]:
            if name != META and not managed(name):
                raise ValueError("配布対象外のパスです。")
            dest = root / name
            if dest.resolve() != dest or (dest.exists() and not dest.is_file()):
                raise ValueError("更新先のパスを確認してください。")
            if name.startswith("prompts/") and dest.exists() and digest(dest) != previous.get(name):
                continue
            if name not in previous and name != META and dest.exists():
                raise ValueError(f"追加ファイルの名前が使用されています: {name}")
            if name in incoming and dest.is_file() and digest(dest) == incoming[name]:
                continue
            if dest.exists():
                (old/name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(dest, old/name)
            if (new/name).is_file():
                dest.parent.mkdir(parents=True, exist_ok=True)
                os.replace(new/name, dest)
            else:
                dest.unlink(missing_ok=True)
            changed.append(name)
        if (stage/"wheels").exists():
            env.rename(old/"venv")
            subprocess.run([sys.executable, "-m", "venv", env], check=True, timeout=180, creationflags=HIDDEN)
            subprocess.run([env/"Scripts/python.exe", "-m", "pip", "install", "--no-index", "--find-links", stage/"wheels",
                            "-r", root/"requirements.txt"], check=True, timeout=600, creationflags=HIDDEN)
        subprocess.run([env/"Scripts/python.exe", "-c",
                        "import bot, tray, runpy; runpy.run_path('atelier_gui.pyw')"],
                       cwd=root, check=True, timeout=60, creationflags=HIDDEN)
        if start_bot:
            control(root, "Start")
    except Exception:
        if (old/"venv").exists():
            if env.exists():
                env.rename(stage/"failed-venv")
            (old/"venv").rename(env)
        for name in reversed(changed):
            if (old/name).exists():
                os.replace(old/name, root/name)
            else:
                (root/name).unlink(missing_ok=True)
        raise


def control(root, action):
    return subprocess.check_output(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                                    root/"install-startup.ps1", "-Action", action], timeout=30,
                                   creationflags=HIDDEN, text=True).strip()


def wait_exit(pid):
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = wintypes.HANDLE
    handle = kernel.OpenProcess(0x100000, False, pid)
    if not handle:
        if ctypes.get_last_error() == 87:  # process already exited
            return
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if kernel.WaitForSingleObject(wintypes.HANDLE(handle), 30000) != 0:
            raise RuntimeError("設定画面またはトレイを終了できませんでした。")
    finally:
        kernel.CloseHandle(wintypes.HANDLE(handle))


def finish():
    import ctypes
    stage = Path(__file__).resolve().parent
    root = stage.parent
    lock = update_lock(root)
    if lock is None:
        return
    stopped = False
    try:
        for arg in sys.argv[1:]:
            wait_exit(int(arg))
        stopped = control(root, "Status") == "running"
        if stopped:
            control(root, "Stop")
        apply(root, stage, stopped)
    except Exception as exc:
        ctypes.windll.user32.MessageBoxW(0, f"更新できませんでした。\n{exc}\n作業フォルダー: {stage}", "Discord Atelier", 16)
        if stopped:
            control(root, "Start")
        return
    finally:
        lock.close()
        subprocess.Popen([root/".venv/Scripts/pythonw.exe", root/"atelier_gui.pyw"], cwd=root)
    shutil.rmtree(stage, ignore_errors=True)


if __name__ == "__main__":
    finish()
