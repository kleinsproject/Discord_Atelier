"""Per-server public web references kept outside Bot-editable documents."""
import json
import logging
import os
import re
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path

from atelier.servers import discord_id
from atelier.shared_urls import message_urls
from atelier.webpage import expand_url

COMMON = "common"
SLOT = re.compile(r"\{([a-zA-Z_][a-zA-Z_0-9]*)\}")


@dataclass(frozen=True)
class Page:
    note: str
    url: str


def validate_page(note, url):
    if not note.strip() or re.search(r"https?://", note, re.I):
        raise ValueError("説明を記入し、URLは下の欄に入れてください。")
    if (not url.startswith("https://") or message_urls(url) != [url] or "\\" in url
            or re.search(r"[\s\x00-\x1f]|%(?![\da-fA-F]{2})|https?://", url[8:], re.I)):
        raise ValueError("公開HTTPSのURLを1つ入力してください。空白や不正な % 表記は使えません。")
    variables = set(SLOT.findall(url))
    if re.search(r"[{}｛｝]", SLOT.sub("", url + " " + note)):
        raise ValueError("変数は {term} のように半角英字か _ で始め、半角英数字と _ を使ってください。")
    unused = set(SLOT.findall(note)) - variables
    if unused:
        raise ValueError("説明にある変数がURLにありません：" + "、".join(sorted(unused)))
    if "{" in url.split("/", 3)[2].split("?")[0]:
        raise ValueError("サイト名には変数を使えません。")
    expand_url(url, {key: "example" for key in variables})


class WebsiteBook:
    def __init__(self, data, gid):
        scope = COMMON if gid == COMMON else discord_id(gid)
        self.path = data / "websites" / f"{scope}.json"
        self.original = self.snapshot()
        rows = json.loads(self.original) if self.original is not None else []
        if not isinstance(rows, list):
            raise ValueError("ページ一覧の形式を確認してください。")
        self.pages = []
        for row in rows:
            if not isinstance(row, dict) or not all(isinstance(row.get(k), str) for k in ("note", "url")):
                raise ValueError("説明とURLの形式を確認してください。")
            validate_page(row["note"], row["url"])
            self.pages.append(Page(row["note"], row["url"]))

    def snapshot(self):
        try:
            return self.path.read_bytes()
        except FileNotFoundError:
            return None

    def save(self, page, note=None, url=None):
        updated = self.pages.copy()
        if url is None:
            updated.remove(page)
        else:
            note, url = note.strip(), url.strip()
            validate_page(note, url)
            if any(p != page and p.url == url for p in updated):
                raise ValueError("このURLは登録済みです。")
            if page is None:
                updated.append(Page(note, url))
            else:
                updated[updated.index(page)] = Page(note, url)
        raw = json.dumps([asdict(p) for p in updated], ensure_ascii=False, indent=2).encode()
        if len(raw) > 16000:
            raise ValueError("毎回AIに渡すため、登録先ごとに合計16,000バイトまでです。")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=self.path.parent, delete=False) as stream:
            tmp = Path(stream.name)
        try:
            tmp.write_bytes(raw)
            if self.snapshot() != self.original:
                raise ValueError("ページ一覧が変更されました。再読み込みしてください。")
            os.replace(tmp, self.path)
            self.original, self.pages = raw, updated
        finally:
            tmp.unlink(missing_ok=True)


def site_directory(data, gid):
    try:
        gid = discord_id(gid)
    except ValueError:
        return {}
    sites = {}
    for scope in (COMMON, gid):
        try:
            sites.update((p.url, p.note) for p in WebsiteBook(data, scope).pages)
        except (ValueError, OSError):
            logging.warning("Invalid website settings for scope %s", scope)
    return sites
