"""Read one bounded Discord channel, subject to the caller's actual permissions."""
import json
import re
from datetime import date, datetime, timezone

import discord
from atelier.servers import resolve_channel


def function(name, description, properties):
    return dict(type="function", name=name, description=description, strict=False,
                parameters=dict(type="object", properties=properties, additionalProperties=False))


def string(description):
    return dict(type="string", description=description)


TOOLS = [
    function("search_history", "質問より前の投稿を新しい順に最大50件調べる。空のqueryは最近の会話。"
             "同じ質問で続けて探すには次ページのbeforeを使用。",
             dict(channel=string("サーバー情報から選んだチャンネルID。省略時は現在の参照先。"),
                  query=string("本文の部分一致。空欄可"), before=string("投稿IDまたはUTCの日付 YYYY-MM-DD"),
                  mine=dict(type="boolean", description="依頼者本人の投稿に限定"))),
    function("read_context", "検索で見つけた投稿の前後を読む。",
             dict(message_id=string("この検索で得たDiscord投稿ID"))),
]


def source_for(msg, question):
    ids = set(re.findall(r"<#([0-9]{1,20})>", question))
    if len(ids) > 1:
        raise ValueError("一度に参照するチャンネルは1つ選んでください。")
    if not ids:
        return msg.channel
    source = msg.guild.get_channel(int(ids.pop()))
    if not isinstance(source, discord.TextChannel):
        raise ValueError("同じサーバーのテキストチャンネルを選んでください。")
    return source


def readable(channel, msg):
    return all(member and (p := channel.permissions_for(member)).view_channel
               and p.read_message_history for member in (msg.author, msg.guild.me))


def shareable(source, msg):
    if source.id == msg.channel.id:
        return True
    if not isinstance(msg.channel, discord.TextChannel):
        return False
    if msg.guild.chunked:
        return all(not msg.channel.permissions_for(m).view_channel or
                   (source.permissions_for(m).view_channel and source.permissions_for(m).read_message_history)
                   for m in msg.guild.members)
    # Without a full member list, prove access from role defaults and channel overrides.
    overrides = source.overwrites
    everyone = msg.guild.default_role
    base = source.permissions_for(everyone)
    if not base.read_message_history or any(o.read_message_history is False for o in overrides.values()):
        return False
    if base.view_channel and all(o.view_channel is not False for o in overrides.values()):
        return True
    def visibility(channel):
        return {target.id: o.view_channel for target, o in channel.overwrites.items() if o.view_channel is not None}
    return visibility(source) == visibility(msg.channel)


class History:
    def __init__(self, source, message, enabled, directory=None):
        self.source = source
        self.initial = source
        self.message = message
        self.enabled = enabled
        self.directory = directory
        self.links = {}
        self.reply_targets = set()
        self.scanned = 0
        self.remaining = 6000

    async def call(self, name, raw_args):
        if not readable(self.source, self.message) or not shareable(self.source, self.message):
            return {"error": "この履歴を読む権限がありません。"}
        if not self.enabled:
            return {"error": "一般投稿の履歴にはDeveloper PortalのMessage Content Intentを有効にしてください。"}
        if self.remaining <= 0 or self.scanned >= 150:
            return {"error": "この質問の履歴上限に達しました。"}
        try:
            args = json.loads(raw_args)
            if not isinstance(args, dict):
                raise ValueError
            requested = args.get("channel", "").strip().strip("<#>")
            if requested:
                entries = self.directory["channels"] if self.directory else {str(self.source.id): dict(name=self.source.name, label="")}
                requested = resolve_channel(requested, entries)
                if requested is None:
                    return {"error": "サーバー情報にあるチャンネルIDを指定してください。"}
            if requested and requested != str(self.source.id):
                if self.source.id != self.message.channel.id or self.initial.id != self.message.channel.id:
                    return {"error": "別チャンネルの参照は1依頼につき1か所です。"}
                channels = [c for c in self.message.guild.text_channels
                            if requested == str(c.id) and readable(c, self.message)]
                if len(channels) != 1:
                    return {"error": "参照先を特定できません。チャンネルをメンションして指定してください。"}
                if not shareable(channels[0], self.message):
                    return {"error": "このチャンネル全員への公開を確認できません。参照先で直接質問してください。"}
                self.source = channels[0]
                self.links.clear()
                self.reply_targets.clear()
            if name == "read_context":
                post_id = int(args["message_id"])
                if str(post_id) not in self.links and str(post_id) not in self.reply_targets:
                    raise ValueError
                iterator = self.source.history(limit=min(9, 150-self.scanned),
                                               around=discord.Object(post_id))
                query, mine = "", False
            elif name == "search_history":
                before = self.message.id
                cursor = args.get("before")
                if cursor:
                    if not isinstance(cursor, str):
                        raise ValueError
                    if re.fullmatch(r"[0-9]{1,20}", cursor):
                        before = min(before, int(cursor))
                    else:
                        day = date.fromisoformat(cursor)
                        before = min(before, discord.utils.time_snowflake(
                            datetime(day.year, day.month, day.day, tzinfo=timezone.utc)))
                query = args.get("query", "").casefold()
                mine = args.get("mine", False)
                iterator = self.source.history(limit=min(50, 150-self.scanned),
                                               before=discord.Object(before), oldest_first=False)
            else:
                raise ValueError
            rows = []
            oldest = None
            scanned = 0
            async for post in iterator:
                self.scanned += 1
                scanned += 1
                oldest = min(oldest or post.id, post.id)
                if (post.id >= self.message.id or post.webhook_id or not post.content
                        or (name == "search_history" and args.get("author_id") and str(post.author.id) != args["author_id"])
                        or (mine and post.author.id != self.message.author.id)
                        or query not in post.content.casefold()):
                    continue
                text = post.content[:min(1500, self.remaining)]
                self.remaining -= len(text)
                self.links[str(post.id)] = post.jump_url
                row = dict(id=str(post.id), author=post.author.display_name, author_id=str(post.author.id),
                           date=post.created_at.isoformat(), text=text, url=post.jump_url)
                ref = getattr(post, "reference", None)
                if ref and ref.channel_id == self.source.id and ref.message_id:
                    row["reply_to"] = str(ref.message_id)
                    self.reply_targets.add(row["reply_to"])
                rows.append(row)
                if len(rows) >= 10 or self.remaining == 0:
                    break
            return dict(scanned=scanned, before=str(oldest) if oldest else None, messages=rows)
        except (ValueError, TypeError, AttributeError, KeyError, OverflowError):
            return {"error": "検索引数が不正です。"}
        except discord.HTTPException:
            return {"error": "Discordから履歴を取得できませんでした。"}
