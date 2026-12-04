import hashlib
import io
import json
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from atelier import updater


def release_zip(version, changes):
    contents = dict.fromkeys(updater.ROOT_FILES, b"fixture")
    contents.update({"prompts/server.md": b"initial", **changes})
    manifest = {"version": version, "files": {
        name: hashlib.sha256(data).hexdigest() for name, data in contents.items()}}
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as z:
        for name, data in contents.items():
            z.writestr(name, data)
        z.writestr(updater.META, json.dumps(manifest))
    return stream.getvalue()


class UpdateTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        updater.unpack(io.BytesIO(release_zip("0.1.0", {"atelier/removed.py": b"old"})), self.root, "0.1.0")
        (self.root/".env").write_text("private")
        (self.root/"prompts/server.md").write_text("custom")
        self.data = release_zip("0.2.0", {"bot.py": b"updated", "prompts/server.md": b"new"})
        self.info = {"tag_name": "v0.2.0", "assets": [{"name": "Discord-Atelier.zip", "size":len(self.data),
                     "digest": "sha256:" + hashlib.sha256(self.data).hexdigest()}]}

    def prepare(self):
        with patch("atelier.version.release_info", return_value=self.info), patch(
                "atelier.updater.urlopen", return_value=io.BytesIO(self.data)):
            return updater.prepare(self.root, "v0.2.0")

    def test_update_preserves_settings_and_modified_prompts(self):
        stage = self.prepare()
        with patch("atelier.updater.subprocess.run"), patch("atelier.updater.control") as bot:
            updater.apply(self.root, stage, False)
            bot.assert_not_called()
        self.assertEqual((self.root/"bot.py").read_bytes(), b"updated")
        self.assertFalse((self.root/"atelier/removed.py").exists())
        self.assertEqual((self.root/".env").read_text(), "private")
        self.assertEqual((self.root/"prompts/server.md").read_text(), "custom")

    def test_restore_after_smoke_check_failure(self):
        stage = self.prepare()
        with patch("atelier.updater.subprocess.run", side_effect=subprocess.CalledProcessError(1, "smoke")):
            with self.assertRaises(subprocess.CalledProcessError):
                updater.apply(self.root, stage, True)
        self.assertEqual((self.root/"bot.py").read_bytes(), b"fixture")
        self.assertEqual((self.root/"atelier/removed.py").read_bytes(), b"old")
        self.assertEqual(json.loads((self.root/updater.META).read_text())["version"], "0.1.0")

    def test_reject_wrong_digest_and_unmanaged_paths(self):
        self.info["assets"][0]["digest"] = "sha256:" + "0"*64
        with self.assertRaises(ValueError):
            self.prepare()
        for name in ("../outside", ".env", "data/sessions.sqlite3"):
            with self.assertRaises(ValueError):
                updater.unpack(io.BytesIO(release_zip("0.2.0", {name:b"bad"})), self.root/"scratch", "0.2.0")
        self.assertEqual((self.root/".env").read_text(), "private")

    @unittest.skipUnless(updater.os.name == "nt", "Windows installation lock")
    def test_update_lock_releases(self):
        with updater.update_lock(self.root):
            self.assertIsNone(updater.update_lock(self.root))
        with updater.update_lock(self.root) as lock:
            self.assertFalse(lock.closed)

    def test_dependency_failure_restores_environment(self):
        stage = self.prepare()
        (stage/"wheels").mkdir()
        env = self.root/".venv"
        env.mkdir()
        (env/"marker").write_bytes(b"original")
        with patch("atelier.updater.subprocess.run", side_effect=subprocess.CalledProcessError(1, "venv")):
            with self.assertRaises(subprocess.CalledProcessError):
                updater.apply(self.root, stage, True)
        self.assertEqual((env/"marker").read_bytes(), b"original")
        self.assertEqual((self.root/"bot.py").read_bytes(), b"fixture")
