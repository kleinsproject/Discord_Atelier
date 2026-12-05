import json
import unittest
from unittest.mock import AsyncMock, patch

from atelier.shared_urls import attachment_inputs, shared_pages
from atelier.xpost import post_text, shared_post
from atelier.webpage import extract_html, PAGE_LIMIT
from yarl import URL


class SharedPostTests(unittest.IsolatedAsyncioTestCase):
    def test_page_metadata_fits_without_shortening_body(self):
        html = '<html><head><title>T</title><meta property="og:description" content="D"></head><body>text</body></html>'
        prefix = "タイトル: T\nページ説明: D\n\n"
        for size, complete, include in [(PAGE_LIMIT - len(prefix), True, True),
                                        (PAGE_LIMIT - len(prefix) + 1, True, False), (12, False, False)]:
            body = "a" * size
            with patch("atelier.webpage.trafilatura.extract", return_value=body):
                text, _ = extract_html(html, URL("https://example.org"), False, complete=complete)
            self.assertEqual(text, prefix + body if include else body)

    async def test_single_shared_status(self):
        url = "https://twitter.com/atelier/status/1234567890"
        with patch("atelier.shared_urls.read_post", new_callable=AsyncMock, return_value={"text": "投稿本文"}) as fetch:
            context = attachment_inputs(await shared_pages(f"これ見て <{url}?s=20#test>"))
            fetch.assert_awaited_once_with("1234567890")
            data, = json.loads(context[0]["content"].split("\n", 1)[1])
            self.assertEqual(data, {"url": url, "text": "投稿本文"})
        for invalid in (url + "/photo/1", url.replace(".com", ".com.example.org"), url + " " + url[:-1]):
            self.assertIsNone(shared_post(invalid))

    def test_provider_shapes_and_id_check(self):
        cases = [("FxEmbed", {"tweet": {"id": "123", "text": "投稿", "article":
                 {"content": {"blocks": [{"text": "記事本文"}]}}}}, "投稿\n\n記事本文"),
                 ("vxTwitter", {"tweetID": "123", "text": "投稿"}, "投稿"),
                 ("X syndication", {"id_str": "123", "text": "投稿"}, "投稿")]
        for provider, payload, expected in cases:
            self.assertEqual(post_text(provider, payload, "123"), expected)
            self.assertEqual(post_text(provider, payload, "456"), "")
