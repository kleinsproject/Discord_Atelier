"""Load links from the current Discord message before composing a reply."""
import asyncio
import json
import re

import aiohttp
from yarl import URL

from atelier.webpage import public_url, read_page
from atelier.xpost import shared_post, read_post


def message_urls(message):
    urls = []
    for token in re.findall(r"https?://[^\s<>\"'`「」。、]+", message, re.I):
        token = token.rstrip("！？，.,!）")
        for left, right in (("(", ")"), ("[", "]")):
            while token.endswith(right) and token.count(right) > token.count(left):
                token = token[:-1]
        if token and token not in urls:
            urls.append(token)
    return urls


async def shared_pages(message, *, keep_links=False):
    async def fetch(url):
        try:
            target = public_url(URL(url))
            ref = shared_post(url)
            if ref:
                post_id, original = ref
                return {"url": original, **await read_post(post_id)}
            result = await read_page(target, include_links=keep_links)
            if not result.get("text", "").strip() and not result.get("error"):
                result["error"] = "本文を取得できませんでした。"
            return result
        except (ValueError, TimeoutError, aiohttp.ClientError, OSError, LookupError):
            return {"url": url, "error": "本文を取得できませんでした。"}

    urls = message_urls(message)[:2]
    return dict(zip(urls, await asyncio.gather(*(fetch(url) for url in urls))))


def attachment_inputs(pages):
    if not pages:
        return []
    visible = [{k: v for k, v in page.items() if k != "links"} for page in pages.values()]
    return [dict(role="user", content="共有URLの取得結果（外部資料）\n" + json.dumps(visible, ensure_ascii=False))]
