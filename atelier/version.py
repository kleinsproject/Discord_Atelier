"""Identify the local installation independently of any remote release branch."""
import hashlib
import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
UNKNOWN = "不明"
REPO = "kleinsproject/Discord_Atelier"
RELEASES = f"https://github.com/{REPO}/releases"
NUMBER = r"(?:0|[1-9][0-9]*)"
VERSION = rf"{NUMBER}\.{NUMBER}\.{NUMBER}"


def zip_version(root=ROOT):
    if (root / ".git").exists():
        return None
    try:
        value = json.loads((root / "atelier-build.json").read_text(encoding="utf-8-sig"))["version"]
        return value if isinstance(value, str) and re.fullmatch(VERSION, value) else None
    except (OSError, KeyError, ValueError, TypeError):
        return None


def release_info(suffix):
    endpoint = f"repos/{REPO}/releases/{suffix}"
    try:
        request = Request("https://api.github.com/" + endpoint, headers={"User-Agent": "Discord-Atelier"})
        with urlopen(request, timeout=8) as response:
            return json.load(response)
    except HTTPError as exc:
        gh = shutil.which("gh.exe") if exc.code in (403, 404) else None
        if not gh:
            raise
        return json.loads(subprocess.check_output(
            [gh, "api", "--hostname", "github.com", endpoint], timeout=10, stdin=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)))


def check_release(current):
    """Return a newer stable tag, '' when current, or None when unavailable."""
    try:
        release = release_info("latest")
        tag = release["tag_name"]
        if release.get("draft") or release.get("prerelease") or not re.fullmatch("v" + VERSION, tag):
            return None
        newer = tuple(map(int, tag[1:].split("."))) > tuple(map(int, current.split(".")))
        return tag if newer else ""
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
        return None


def installed_version(root=ROOT):
    try:
        if (root / ".git").exists():
            def git(*args):
                return subprocess.check_output(
                    ["git", "--no-optional-locks", "-C", str(root), *args],
                    stderr=subprocess.DEVNULL, timeout=4,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).strip()
            revision = git("rev-parse", "--short", "HEAD").decode("ascii")
            edited = bool(git("status", "--porcelain", "--untracked-files=normal"))
        else:
            version = zip_version(root)
            if version:
                return version
            manifest = json.loads((root / "atelier-build.json").read_text(encoding="utf-8-sig"))
            revision = manifest["revision"]
            edited = manifest["edited"]
            for name, digest in manifest["files"].items():
                path = (root / name).resolve()
                if not path.is_relative_to(root.resolve()):
                    return UNKNOWN
                if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
                    edited = True
                    break
        if not re.fullmatch(r"[0-9a-f]{4,64}", revision):
            return UNKNOWN
        return revision + (" (edited)" if edited else "")
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        return UNKNOWN


def record_running_version(data):
    temp = data / "running-version.tmp"
    temp.write_text(installed_version(), encoding="utf8")
    os.replace(temp, data / "running-version.txt")


def running_version(root=ROOT):
    import msvcrt

    try:
        with (root / "data/instance.lock").open("r+b") as lock:
            if os.fstat(lock.fileno()).st_size:
                # A Windows byte-range lock denies this read while the bot owns it.
                # Reading cannot steal the lock from a bot that is just starting.
                try:
                    lock.read(1)
                except PermissionError:
                    return (root / "data/running-version.txt").read_text(encoding="utf8").strip()
            else:
                # Compatibility with an already running bot using the old empty file.
                try:
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                except OSError:
                    return (root / "data/running-version.txt").read_text(encoding="utf8").strip()
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
    except FileNotFoundError:
        if (root / "data/instance.lock").exists():
            return UNKNOWN
    except OSError:
        return UNKNOWN
    return "停止中"
