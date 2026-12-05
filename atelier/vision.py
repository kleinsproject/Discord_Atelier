"""Prepare the first Discord image attachment for the selected answering model."""
import asyncio
import base64
import io
import re
from pathlib import Path

import discord
from PIL import Image, ImageOps

FORMATS = {"image/jpeg", "image/png", "image/webp", "image/gif"}
EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
MAX_BYTES = 12 * 1024 * 1024
DEFAULT_QUESTION = "添付画像を見て、写っているものを簡潔に教えて。"
DETAIL = re.compile(r"文字|読み取|読みと|読んで|読め|書いてあ|書かれて|小さ[いな]|細か|細部|高精細|高詳細|"
                    r"エラー文|型番|品番|受付番号|拡大|ocr|transcrib|fine print|small text|read the text", re.I)


def first_image(msg):
    for item in getattr(msg, "attachments", ()):
        mime = (item.content_type or "").partition(";")[0].lower()
        if mime in FORMATS or (mime in ("", "application/octet-stream") and Path(item.filename).suffix.lower() in EXTENSIONS):
            return item
    return None


def encode_image(data, detail):
    with Image.open(io.BytesIO(data), formats=("PNG", "JPEG", "WEBP", "GIF")) as image:
        if image.width * image.height > 24_000_000:
            raise ValueError("画像が大きすぎます。読みたい部分を切り抜いて送ってください。")
        limit = 2048 if detail == "high" else 768
        image.thumbnail((limit, limit), Image.Resampling.LANCZOS)
        oriented = ImageOps.exif_transpose(image).convert("RGBA")
        background = Image.new("RGB", oriented.size, "white")
        background.paste(oriented, mask=oriented.getchannel("A"))
        output = io.BytesIO()
        background.save(output, "JPEG", quality=90)
    return "data:image/jpeg;base64," + base64.b64encode(output.getvalue()).decode("ascii")


async def user_turn(msg, text, provider):
    attachment = first_image(msg)
    if attachment is None:
        return {"role": "user", "content": text}
    if attachment.size > MAX_BYTES:
        raise ValueError("添付画像は12 MiB以内で送ってください。")
    detail = "high" if DETAIL.search(msg.content) else "low"
    try:
        data = await asyncio.wait_for(attachment.read(), timeout=12)
        if len(data) > MAX_BYTES:
            raise ValueError("添付画像は12 MiB以内で送ってください。")
        url = await asyncio.to_thread(encode_image, data, detail)
    except (discord.HTTPException, OSError, Image.DecompressionBombError) as exc:
        raise ValueError("添付画像を読めませんでした。PNG・JPEG・WebP・GIFで送り直してください。") from exc
    if provider == "openai":
        parts = [{"type": "input_text", "text": text}, {"type": "input_image", "image_url": url, "detail": detail}]
    else:
        image_url = {"url": url}
        if provider == "xai":
            image_url["detail"] = detail
        parts = [{"type": "text", "text": text}, {"type": "image_url", "image_url": image_url}]
    return {"role": "user", "content": parts}
