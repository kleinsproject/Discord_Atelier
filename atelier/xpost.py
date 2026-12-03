"""Read the text of a single public X status through public JSON endpoints."""
import json
import re

import aiohttp

POST = re.compile(r"https://(?:x|twitter)\.com/[a-z0-9_]{1,20}/status/([0-9]{1,20})", re.I)


def shared_post(message):
    found = {}
    for token in re.findall(r"https?://[^\s<>「」]+", message, re.I):
        base = re.split(r"[?#]", token, maxsplit=1)[0].rstrip("。、！？，.,!)]）")
        match = POST.fullmatch(base)
        if match:
            found[match[1]] = base
    return next(iter(found.items())) if len(found) == 1 else None


def post_text(source, payload, post_id):
    if not isinstance(payload, dict):
        return ""
    if source == "FxEmbed":
        post = payload.get("tweet")
    else:
        post = payload
    if not isinstance(post, dict) or str(post.get("id_str") or post.get("id") or post.get("tweetID")) != post_id:
        return ""
    text = post.get("full_text") or post.get("text")
    parts = [text.strip()] if isinstance(text, str) and text.strip() else []
    article = post.get("article")
    if isinstance(article, dict):
        content = article.get("content")
        blocks = content.get("blocks") if isinstance(content, dict) else None
        if isinstance(blocks, list):
            for block in blocks:
                if isinstance(block, dict) and isinstance(block.get("text"), str):
                    parts.append(block["text"])
    return "\n\n".join(parts).strip()


async def read_post(post_id):
    endpoints = (
        ("FxEmbed", f"https://api.fxtwitter.com/i/status/{post_id}"),
        ("vxTwitter", f"https://api.vxtwitter.com/i/status/{post_id}"),
        ("X syndication", f"https://cdn.syndication.twimg.com/tweet-result?id={post_id}&lang=en&token=a"),
    )
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar(),
                                     timeout=aiohttp.ClientTimeout(total=4)) as client:
        for source, url in endpoints:
            try:
                async with client.get(url, allow_redirects=False) as response:
                    if response.status != 200:
                        continue
                    data = bytearray()
                    async for chunk in response.content.iter_chunked(16384):
                        data.extend(chunk)
                        if len(data) > 512000:
                            break
                    if len(data) > 512000:
                        continue
                    text = post_text(source, json.loads(data), post_id)
                    if text:
                        return dict(text=text[:8000], truncated=len(text) > 8000, source=source)
            except (aiohttp.ClientError, TimeoutError, ValueError, OSError):
                continue
    return {"error": "投稿本文を確認できませんでした。本文かスクリーンショットを共有してください。"}
