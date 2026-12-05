"""Read bounded public HTTPS pages without cookies or a browser."""
import asyncio
import ipaddress
import re
import socket
from html.parser import HTMLParser
from urllib.parse import quote

import aiohttp
import trafilatura
from aiohttp.resolver import ThreadedResolver
from yarl import URL

PAGE_LIMIT = 8000

class PublicResolver(ThreadedResolver):
    async def resolve(self, host, port=0, family=socket.AF_INET):
        addresses = await super().resolve(host, port, family)
        for entry in addresses:
            ip = ipaddress.ip_address(entry["host"])
            if not ip.is_global or ip.is_multicast or ip.version != 4:
                raise ValueError("公開サイトのみ参照できます。")
        return addresses


class PageText(HTMLParser):
    def __init__(self, url):
        super().__init__()
        self.url = url
        self.links = {}
        self.href = None
        self.label = []
        self.parts = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "nav", "noscript", "svg", "aside", "footer"):
            self.hidden += 1
        if tag == "a" and not self.hidden:
            self.href = dict(attrs).get("href")
            self.label = []
        if tag in ("p", "div", "li", "br", "h1", "h2", "h3", "title"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag == "a" and self.href:
            label = " ".join("".join(self.label).split())[:150]
            if label and len(self.links) < 32 and len(self.href) <= 2048:
                try:
                    target = public_url(self.url.join(URL(self.href)).with_fragment(None))
                    if target != self.url.with_fragment(None) and target.origin() == self.url.origin():
                        self.links.setdefault(str(target), label)
                except ValueError:
                    pass
            self.href = None
        if tag in ("script", "style", "nav", "noscript", "svg", "aside", "footer"):
            self.hidden = max(0, self.hidden - 1)
        if tag in ("p", "div", "li", "title"):
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)
            if self.href:
                self.label.append(data)


def public_url(url):
    host = url.raw_host or ""
    if (url.scheme != "https" or url.user is not None or url.password is not None or url.port != 443
            or not re.fullmatch(r"(?:[a-z0-9-]+\.)+[a-z][a-z0-9-]*", host, re.I)):
        raise ValueError("公開HTTPSサイトのURLを指定してください。")
    return url


def expand_url(template, values):
    if not isinstance(template, str) or len(template) > 2048 or not isinstance(values, dict):
        raise ValueError("URLと置換値を確認してください。")
    public_url(URL(template))
    slot = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")
    literal = slot.sub("", template)
    if ("{" in literal or "}" in literal or "{" in template.split("/", 3)[2]
            or set(slot.findall(template)) != values.keys()):
        raise ValueError("資料のひな型と同じ名前の置換値をすべて指定してください。")
    for value in values.values():
        if not isinstance(value, str) or not 1 <= len(value) <= 160 or value in (".", ".."):
            raise ValueError("置換値は1〜160文字の文字列で指定してください。")
    return public_url(URL(slot.sub(lambda m: quote(values[m[1]], safe=""), template)))


def extract_html(html, url, include_links, *, complete=True):
    body = trafilatura.extract(html, url=str(url), output_format="markdown", include_tables=True,
                               include_links=False, include_comments=False)
    links = {}
    if include_links or not body:
        parser = PageText(url)
        parser.feed(html)
        parser.close()
        links = parser.links
        if not body:
            body = "\n".join(line.strip() for line in "".join(parser.parts).splitlines() if line.strip())
    if complete and len(body) < PAGE_LIMIT:
        tree = trafilatura.load_html(html)
        head = tree.find("head") if tree is not None else None
        if head is not None:
            meta = {}
            for tag in head.iter("meta"):
                key = (tag.get("name") or tag.get("property") or "").lower()
                if tag.get("content", "").strip():
                    meta.setdefault(key, tag.get("content"))
            title = head.findtext("title") or meta.get("og:title", "")
            description = meta.get("description") or meta.get("og:description", "")
            lines = [f"{label}: {' '.join(value.split())}" for label, value in
                     (("タイトル", title), ("ページ説明", description)) if value.strip()]
            if lines:
                combined = "\n".join(lines) + "\n\n" + body
                if len(combined) <= PAGE_LIMIT:
                    body = combined
    return body, links


async def read_page(url, *, include_links=False):
    async with asyncio.timeout(12):
        connector = aiohttp.TCPConnector(resolver=PublicResolver(), family=socket.AF_INET)
        async with aiohttp.ClientSession(connector=connector, cookie_jar=aiohttp.DummyCookieJar(),
                auto_decompress=False, headers={"User-Agent":"DiscordAtelier/1.0 (https://github.com/kleinsproject/Discord_Atelier) aiohttp",
                                               "Accept-Encoding":"identity"}) as client:
            for _ in range(4):
                async with client.get(public_url(url), allow_redirects=False) as response:
                    if response.status in (301, 302, 303, 307, 308) and response.headers.get("Location"):
                        url = url.join(URL(response.headers["Location"]))
                        continue
                    if response.status != 200:
                        return {"url": str(url), "error": f"HTTP {response.status}"}
                    if response.content_type not in ("text/html", "application/xhtml+xml", "text/plain"):
                        raise ValueError("本文を読めない形式です。")
                    if response.headers.get("Content-Encoding", "identity") != "identity":
                        raise ValueError("圧縮された応答は読み取れません。")
                    raw = bytearray()
                    async for chunk in response.content.iter_chunked(16384):
                        raw.extend(chunk)
                        if len(raw) >= 512000:
                            break
                    body = raw.decode(response.charset or "utf-8", errors="replace")
                    links = {}
                    if response.content_type != "text/plain":
                        body, links = await asyncio.to_thread(extract_html, body, url, include_links,
                                                              complete=len(raw) < 512000)
                    result = {"url": str(url), "text": body[:PAGE_LIMIT],
                              "truncated": len(raw) >= 512000 or len(body) > PAGE_LIMIT}
                    if include_links:
                        result["links"] = links
                    return result
    raise ValueError("転送回数の上限です。")
