import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from atelier.version import check_release, installed_version, zip_version


class ReleaseTests(unittest.TestCase):
    def test_distribution_version_and_checkout_precedence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "atelier-build.json").write_text('{"version":"0.1.0"}')
            self.assertEqual(installed_version(root), "0.1.0")
            (root / ".git").mkdir()
            self.assertIsNone(zip_version(root))

    def test_release_comparison(self):
        for release, expected in [({"tag_name":"v0.10.0"}, "v0.10.0"),
                                  ({"tag_name":"v0.2.0"}, ""),
                                  ({"tag_name":"v0.1.9"}, ""),
                                  ({"tag_name":"nightly"}, None),
                                  ({"tag_name":"v1.0.0","prerelease":True}, None)]:
            with patch("atelier.version.urlopen", return_value=io.BytesIO(json.dumps(release).encode())):
                self.assertEqual(check_release("0.2.0"), expected)
        with patch("atelier.version.urlopen", side_effect=TimeoutError):
            self.assertIsNone(check_release("0.2.0"))
