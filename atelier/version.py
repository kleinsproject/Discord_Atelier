"""Identify the local installation independently of any remote release branch."""
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UNKNOWN = "不明"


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
