import json
import tempfile
import unittest
from pathlib import Path

from atelier.core import ids, load_note, permitted, Quota, request


class CoreTests(unittest.TestCase):
    def test_scope(self):
        self.assertTrue(permitted(1, 2, 3, 1, {2}, {3}))
        for actual in [(9, 2, 3), (1, 9, 3), (1, 2, 9), (None, 2, 3)]:
            self.assertFalse(permitted(*actual, 1, {2}, {3}))

    def test_ids(self):
        self.assertEqual(ids("12, 3"), {12, 3})
        for bad in ["", "x", "１２", "0"]:
            with self.assertRaises(ValueError):
                ids(bad)

    def test_request(self):
        args = request("質問", "共有メモ", "gpt-6-luna")
        self.assertEqual(json.loads(args["input"])["shared_note"], "共有メモ")
        self.assertFalse(args["store"])
        self.assertNotIn("tools", args)
        with self.assertRaises(ValueError):
            request(" ", "", "gpt-6-luna")

    def test_note_size_and_symlink(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "share.md"
            p.write_text("設定", encoding="utf-8")
            self.assertEqual(load_note(p), "設定")
            p.write_bytes(b"x" * 12001)
            with self.assertRaises(ValueError):
                load_note(p)
            link = Path(d) / "link.md"
            try:
                link.symlink_to(p)
            except OSError:
                return
            with self.assertRaises(ValueError):
                load_note(link)

    def test_quota(self):
        q = Quota(daily=2, cooldown=12)
        self.assertTrue(q.take(3, day=1, now=0))
        self.assertFalse(q.take(3, day=1, now=11))
        self.assertTrue(q.take(4, day=1, now=11))
        self.assertFalse(q.take(3, day=1, now=12))
        self.assertTrue(q.take(3, day=2, now=12))


if __name__ == "__main__":
    unittest.main()
