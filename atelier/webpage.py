"""Read bounded public HTTPS pages without cookies or a browser."""
import asyncio
import ipaddress
import re
import socket
from html.parser import HTMLParser
from urllib.parse import quote

import aiohttp
from aiohttp.resolver import ThreadedResolver
from yarl import URL


class PublicResolver(ThreadedResolver):
    async def resolve(self, host, port=0, family=socket.AF_INET):
        addresses = await super().resolve(host, port, family)
        for entry in addresses:
            ip = ipaddress.ip_address(entry["host"])
            if not ip.is_global or ip.is_multicast or ip.version != 4:
                raise ValueError("公開サイトのみ参照できます。")
        return addresses


class PageText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "nav", "noscript", "svg"):
            self.hidden += 1
        if tag in ("p", "div", "li", "br", "h1", "h2", "h3", "title"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "nav", "noscript", "svg"):
            self.hidden = max(0, self.hidden - 1)
        if tag in ("p", "div", "li", "title"):
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def public_url(url):
    host = url.raw_host or ""
    if (url.scheme != "https" or url.user is not None or url.password is not None or url.port != 443
            or not re.fullmatch(r"(?:[a-z0-9-]+\.)+[a-z][a-z0-9-]*", host, re.I)):
        raise ValueError("公開HTTPSサイトのURLを指定してください。")
    return url


def expand_url(template, term):
    if not isinstance(template, str) or len(template) > 2048 or not isinstance(term, str) or len(term) > 160:
        raise ValueError("URLまたは記事名を確認してください。")
    base = public_url(URL(template))
    if "{term}" in template:
        if not term or term in (".", "..") or "{term}" in template.split("/", 3)[2]:
            raise ValueError("記事名をパスまたはクエリに指定してください。")
        return public_url(URL(template.replace("{term}", quote(term, safe=""))))
    return base


async def read_page(url):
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
                    if response.content_type != "text/plain":
                        parser = PageText()
                        parser.feed(body)
                        body = "\n".join(line.strip() for line in "".join(parser.parts).splitlines() if line.strip())
                    return {"url": str(url), "text": body[:8000], "truncated": len(raw) >= 512000 or len(body) > 8000}
    raise ValueError("転送回数の上限です。")
