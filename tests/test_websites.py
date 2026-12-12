import tempfile
import unittest
from pathlib import Path

from atelier.websites import COMMON, WebsiteBook, validate_page, site_directory


class Websites(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def book(self):
        return WebsiteBook(self.root, 1)

    def test_common_and_local(self):
        url = "https://example.org/{term}"
        WebsiteBook(self.root, COMMON).save(None, "共通", url)
        book = self.book()
        book.save(None, "個別", url)
        book.save(None, "限定", "https://example.org/private")
        self.assertEqual(site_directory(self.root, 1)[url], "個別")
        self.assertEqual(site_directory(self.root, 2), {url: "共通"})
        self.assertEqual(site_directory(self.root, None), {})
        book.save(book.pages[0])
        self.assertEqual(site_directory(self.root, 1)[url], "共通")
        book.path.write_text("invalid", encoding="utf8")
        self.assertEqual(site_directory(self.root, 1), {url: "共通"})

    def test_add_and_conflict(self):
        self.book().save(None, "辞書", "https://example.org/")
        self.assertFalse(site_directory(self.root, 2))
        stale = self.book()
        with self.assertRaises(ValueError):
            stale.save(None, "重複", "https://example.org/")
        self.book().save(None, "ブログ {author} の {page} ページ", "https://example.org/{author}/{page}")
        with self.assertRaises(ValueError):
            stale.save(stale.pages[0])
        self.assertEqual(len(self.book().pages), 2)

    def test_edit_and_remove(self):
        book = self.book()
        book.save(None, "辞書", "https://example.org/dict")
        book.save(None, "記事", "https://example.org/articles")
        book.save(book.pages[0], "百科\n記事", "https://example.org/{term}")
        self.assertEqual(site_directory(self.root, 1)["https://example.org/{term}"], "百科\n記事")
        book.save(book.pages[0])
        self.assertEqual(site_directory(self.root, 1), {"https://example.org/articles":"記事"})
        book.path.write_text("{}", encoding="utf8")
        self.assertEqual(site_directory(self.root, 1), {})

    def test_invalid(self):
        for url in ("http://example.org", "https://localhost", "https://127.0.0.1/", "https://{site}.org/",
                    "https://example.org/{1}", "https://example.org/{a", "https://example.org/{}",
                    "https://example.org/%xx", "https://example.org/ https://another.org"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                validate_page("資料", url)
        for note in ("", "{name}", "資料\nhttps://example.org", "  "):
            with self.assertRaises(ValueError):
                validate_page(note, "https://example.org/{term}")
