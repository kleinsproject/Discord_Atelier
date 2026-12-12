import json
import io
import base64
import asyncio
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import call, AsyncMock, MagicMock, patch

import discord
from PIL import Image
import httpx
from openai import APIStatusError
import bot as entry
from cogs.chat import ChatCog, generate
from atelier.core import Quota
from atelier.creative import revisit
from atelier.websites import WebsiteBook
from atelier.history import History, source_for
from atelier.sessions import Sessions
from atelier.servers import Server, dump_servers, load_servers, resolve_channel
from atelier.key_status import check_key, key_notice
from atelier.shared_files import SharedFiles



def decision_response(decision, note="", reaction=""):
    return NS(output_text=json.dumps(dict(decision=decision, note=note, reaction=reaction)), status="completed",
              incomplete_details=None, output=[])


def channel(cid, posts=()):
    obj = MagicMock(spec=discord.TextChannel)
    obj.id, obj.name = cid, "企画"
    obj.permissions_for.return_value = discord.Permissions.all()
    async def each(**kwargs):
        for post in posts:
            yield post
    obj.history.side_effect = each
    return obj


def post(i, text):
    return NS(id=i, webhook_id=None, content=text, author=NS(id=3, display_name="A", bot=False),
              jump_url=f"https://discord.com/channels/1/2/{i}", created_at=datetime.now(timezone.utc))


class ChatTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.source = channel(2, [post(96, "りんご")])
        self.other = channel(4, [post(90, "共有先限定")])
        me = NS(id=55, display_name="アトリエ")
        self.msg = NS(channel=self.source, guild=NS(id=1, me=me, chunked=False, default_role=NS(id=1), self_role=None, get_channel=lambda _: self.other),
                      author=NS(id=3, bot=False, display_name="A", send=AsyncMock()), webhook_id=None,
                      id=100, created_at=datetime.now(timezone.utc), mentions=[me], role_mentions=[], content="<@55> 質問", reference=None, reply=AsyncMock(),
                      add_reaction=AsyncMock(), mention_everyone=False)
        self.bot = NS(ambient_limit=80, user=me, routes={1: {2}}, dm_enabled=True, allowed_users={3}, alias="", quota=Quota(cooldown=0),
                      intents=NS(members=False), sessions=Sessions(self.path / "state.db"), application=NS(flags=NS(gateway_message_content=True)),
                      note=self.path / "note", ai=NS(responses=NS(create=AsyncMock())), model="mock")
        self.bot.note.write_text("共有メモ", encoding="utf8")
        self.msg.guild.text_channels = [self.source, self.other]
        self.msg.guild.members = [me, self.msg.author]
        self.bot.servers = {1: Server("仲間", {2: "居間"}, {4: "制作"})}
        self.bot.files_by_guild = {1: SharedFiles(self.path)}
        self.bot.application.team = None
        self.bot.application.owner = NS(id=3)
        self.cog = ChatCog(self.bot)

    def test_server_settings_migration_and_resolution(self):
        migrated = load_servers({"DISCORD_SERVER_CHANNELS": "1=2,4;8=90"})
        self.assertEqual(migrated[1], Server("", {2: "", 4: ""}, {}))
        migrated[1] = Server("仲間", {2: "居間"}, {4: "制作"})
        self.assertEqual(load_servers({"DISCORD_SERVER_CHANNELS": dump_servers(migrated)}), migrated)
        entries = migrated[1].directory(1, [self.source, self.other])["channels"]
        self.assertIsNone(resolve_channel("企画", entries))
        self.assertEqual(resolve_channel("制作", entries), "4")
        self.assertEqual(resolve_channel("<#2>", entries), "2")

    async def test_unregistered_history_and_read_only_posting(self):
        self.bot.servers[1].read.clear()
        self.msg.content = "<@55> <#4> の発言を教えて"
        await self.cog.on_message(self.msg)
        self.bot.ai.responses.create.assert_not_awaited()
        self.other.history.assert_not_called()
        self.bot.servers[1].read[4] = "制作"
        self.msg.channel = self.other
        await self.cog.on_message(self.msg)
        self.other.send.assert_not_awaited()
        self.bot.ai.responses.create.assert_not_awaited()

    async def test_real_client_setup(self):
        (self.path / "share.md").write_text("メモ", encoding="utf8")
        env = dict(DISCORD_USER_IDS="3", DISCORD_GUILD_ID="1", DISCORD_CHANNEL_IDS="2", OPENAI_API_KEY="test")
        with patch.dict(entry.os.environ, env), patch.object(entry, "HERE", self.path):
            async with entry.PixolBot(True) as client:
                with patch.object(client.ai.models, "retrieve", new_callable=AsyncMock) as probe:
                    await client.setup_hook()
                    probe.assert_awaited_once_with(client.model, timeout=6)
                self.assertIsInstance(client.get_cog("ChatCog"), ChatCog)

    async def test_only_an_intervening_speaker_in_this_channel_triggers_reply(self):
        async def observe(message_id, author_id, target):
            message = NS(**vars(self.msg))
            message.id, message.channel = message_id, target
            message.author = NS(id=author_id, bot=False)
            message.content = ""
            message.mentions = []
            await self.cog.on_message(message)

        self.bot.routes[1].add(self.other.id)
        await observe(101, 8, self.other)
        await observe(102, self.msg.author.id, self.source)
        await self.cog.send_text(self.msg, "通常投稿")
        self.source.send.assert_awaited_once_with("通常投稿")

        await observe(103, 8, self.source)
        await observe(104, self.msg.author.id, self.source)
        self.msg.to_reference = MagicMock(return_value="original")
        await self.cog.send_text(self.msg, "あ" * 2001)
        self.msg.to_reference.assert_called_once_with(fail_if_not_exists=False)
        self.assertEqual(self.source.send.await_args_list[-2].kwargs,
                         dict(reference="original", mention_author=False))
        self.source.send.assert_awaited_with("あ")

    async def test_extended_chat_summary_and_restart(self):
        self.bot.chat_memory = True
        api = self.bot.ai.responses.create
        api.return_value = NS(output_text="打合せは月曜", output=[])
        for i in range(18):
            await self.cog.remember(2, self.bot.sessions.read(2), f"質問{i}", f"回答{i}")
        api.assert_awaited_once()
        self.assertFalse(api.await_args.kwargs["store"])
        materials = json.loads(api.await_args.kwargs["input"])
        self.assertEqual(len(materials["conversation"]), 24)
        self.assertEqual(materials["conversation"][-1]["content"], "回答11")
        self.bot.sessions = Sessions(self.path / "state.db")
        self.assertEqual(self.bot.sessions.archive(2), ("打合せは月曜", []))
        self.assertEqual(len(self.bot.sessions.read(2)), 12)
        self.assertEqual(self.cog.chat_memory(4), [])
        self.assertEqual(self.cog.chat_memory("dm:2:3"), [])
        api.return_value = NS(output_text="週明けだね", output=[])
        await self.cog.on_message(self.msg)
        context = api.await_args.kwargs["input"]
        self.assertIn("打合せは月曜", str(context))
        self.assertIn("質問12", str(context))
        self.assertNotIn("質問11", str(context))
        self.bot.chat_memory = False
        self.assertEqual(self.cog.chat_memory(2), [])
        await self.cog.remember(2, self.bot.sessions.read(2), "質問", "回答")
        self.assertEqual(self.bot.sessions.archive(2), ("", []))

    async def test_summary_failure_keeps_delivered_turns(self):
        self.bot.chat_memory = True
        self.bot.ai.responses.create.side_effect = TimeoutError()
        for i in range(18):
            await self.cog.remember(2, self.bot.sessions.read(2), str(i), "応答")
        self.assertEqual(len(self.cog.chat_memory(2)), 24)
        self.assertEqual(self.bot.sessions.read(2)[-2]["content"], "17")
        self.msg.add_reaction.assert_not_awaited()

    async def test_extended_dm_context(self):
        self.bot.chat_memory = True
        for key in ("dm:81:3", "dm:82:9", 2):
            for i in range(7):
                await self.cog.remember(key, self.bot.sessions.read(key), f"昔の質問{key}/{i}", "応答")
        channel = MagicMock(spec=discord.DMChannel)
        channel.id = 81
        msg = NS(guild=None, webhook_id=None, author=NS(id=3, bot=False), channel=channel,
                 id=81, content="今の質問", reply=AsyncMock(), add_reaction=AsyncMock())
        self.bot.ai.responses.create.return_value = NS(output_text="返信")
        await self.cog.on_message(msg)
        inputs = self.bot.ai.responses.create.await_args.kwargs["input"]
        self.assertEqual(inputs[0]["content"], "昔の質問dm:81:3/0")
        self.assertNotIn("昔の質問dm:82", str(inputs))
        self.assertNotIn("昔の質問2/", str(inputs))

    async def test_chat_archive_per_service(self):
        self.bot.chat_memory = True
        self.bot.provider = "gemini"
        self.bot.ai.answer = AsyncMock(return_value=NS(output_text='{"summary":"前回のメモ"}'))
        for i in range(18):
            await self.cog.remember(2, self.bot.sessions.read(2), str(i), "応答")
        self.bot.ai.answer.assert_awaited_once()
        self.assertIn("前回のメモ", str(self.cog.chat_memory(2)))
        for provider in ("openai", "local", "anthropic"):
            self.bot.provider = provider
            self.assertEqual(self.cog.chat_memory(2), [])

    async def test_concurrent_dm_contexts(self):
        self.bot.allowed_users = None
        self.bot.sessions.append(2, [], "サーバー専用", "内部情報")
        self.bot.sessions.append("dm:81:3", [], "Aの前のDM", "了解")
        self.bot.ai.responses.create.return_value = NS(output_text="返信")
        def dm(user, channel_id):
            channel = MagicMock(spec=discord.DMChannel)
            channel.id = channel_id
            return NS(guild=None, webhook_id=None, author=NS(id=user, bot=False), channel=channel,
                      id=channel_id, content=f"質問{user}", reply=AsyncMock(), add_reaction=AsyncMock())
        a, b = dm(3, 81), dm(9, 82)
        await asyncio.gather(self.cog.on_message(a), self.cog.on_message(b))
        calls = {call.kwargs["input"][-1]["content"]: call.kwargs for call in self.bot.ai.responses.create.await_args_list}
        self.assertEqual(len(calls["質問3"]["input"]), 3)
        self.assertEqual(calls["質問9"]["input"], [dict(role="user", content="質問9")])
        for kwargs in calls.values():
            self.assertNotIn("tools", kwargs)
            self.assertNotIn("内部情報", str(kwargs))
        for msg in (a, b):
            msg.channel.send.assert_awaited_once_with("返信")
        self.bot.dm_enabled = False
        await self.cog.on_message(a)
        self.assertEqual(self.bot.ai.responses.create.await_count, 2)

    async def test_image_is_read_only_after_join_and_is_not_stored(self):
        data = io.BytesIO()
        Image.new("RGB", (1800, 800)).save(data, "PNG")
        attachment = NS(content_type="image/png", filename="screen.png", size=data.tell(),
                        read=AsyncMock(return_value=data.getvalue()))
        self.msg.attachments = [attachment, attachment]
        self.msg.mentions = []
        self.msg.content = "この文字を読んで"
        self.bot.ai.responses.create.return_value = decision_response("SKIP")
        await self.cog.on_message(self.msg)
        attachment.read.assert_not_awaited()
        self.msg.mentions = [self.bot.user]
        self.bot.ai.responses.create.return_value = NS(output=[], output_text="読みました")
        await self.cog.on_message(self.msg)
        attachment.read.assert_awaited_once()
        image = self.bot.ai.responses.create.await_args.kwargs["input"][-1]["content"][1]
        self.assertEqual((image["type"], image["detail"]), ("input_image", "high"))
        self.assertNotIn("base64", str(self.bot.sessions.read(self.msg.channel.id)))

        from atelier.providers import PROVIDERS
        from atelier.vision import user_turn
        self.msg.content = "何の画面？"
        for provider in PROVIDERS.keys() - {"openai"}:
            turn = await user_turn(self.msg, self.msg.content, provider)
            image = turn["content"][1]["image_url"]["url"]
            with Image.open(io.BytesIO(base64.b64decode(image.split(",", 1)[1]))) as resized:
                self.assertEqual(resized.width, 768)

    async def test_server_route_and_files_are_paired(self):
        self.bot.routes[8] = {90}
        self.bot.servers[8] = Server("別サーバー", {90: ""}, {})
        self.bot.files_by_guild[8] = SharedFiles(self.path, 8, allow_unbound=False)
        self.msg.guild.id = 8
        await self.cog.on_message(self.msg)
        self.bot.ai.responses.create.assert_not_awaited()
        self.msg.channel = channel(90)
        self.bot.sessions.append(2, [], "元のサーバー", "内部情報")
        self.bot.ai.responses.create.return_value = NS(output=[], output_text="別のサーバーです")
        await self.cog.on_message(self.msg)
        kwargs = self.bot.ai.responses.create.await_args.kwargs
        self.assertNotIn("内部情報", str(kwargs))
        self.assertIn("登録場所:\n[]", kwargs["instructions"])
        self.assertEqual(self.bot.sessions.read(90)[-1]["content"], "別のサーバーです")

    async def test_model_selected_channel_replies_here(self):
        self.msg.guild.text_channels = [self.source, self.other]
        self.source.name, self.other.name = "雑談", "企画"
        call = NS(type="function_call", name="search_history", arguments='{"channel":"制作"}', call_id="x")
        self.bot.ai.responses.create.side_effect = [NS(output=[call]), NS(output=[], output_text="限定回答")]
        self.msg.content = "<@55> 企画の会話を探して"
        await self.cog.on_message(self.msg)
        self.msg.channel.send.assert_awaited_once_with("限定回答")
        self.other.history.assert_called_once()
        self.msg.author.send.assert_not_awaited()
        self.assertEqual(len(self.bot.sessions.read(2)), 2)

    async def test_function_loop(self):
        call = NS(type="function_call", name="search_history", arguments='{"query":"りんご"}', call_id="x")
        self.source.get_partial_message.return_value.forward = AsyncMock()
        self.bot.ai.responses.create.side_effect = [NS(output=[call]), NS(output=[], output_text="これだよ。\n[[転送:96]]")]
        await self.cog.on_message(self.msg)
        self.source.get_partial_message.assert_called_once_with(96)
        self.source.get_partial_message.return_value.forward.assert_awaited_once_with(self.msg.channel)
        self.msg.channel.send.assert_awaited_once_with("これだよ。")
        h = History(self.source, self.msg, True)
        self.assertEqual(await self.cog.forward_quote(self.msg, "確認中。[[転送:999]]", h), "確認中。")
        self.source.get_partial_message.assert_called_once()

    async def test_generation_uses_history_result(self):
        call = NS(type="function_call", name="search_history", arguments='{"query":"りんご"}', call_id="x")
        self.bot.ai.responses.create.side_effect = [NS(output=[call]), NS(output=[], output_text="回答")]
        h = History(self.source, self.msg, True)
        self.assertEqual(await generate(self.bot, [], "何を話した？", h), "回答")
        args = self.bot.ai.responses.create.await_args.kwargs
        result = json.loads(args["input"][-1]["output"])
        self.assertEqual(result["messages"][0]["text"], "りんご")
        self.assertFalse(args["store"])
        self.source.history.assert_called_once()
        self.assertEqual(self.source.history.call_args.kwargs["before"].id, 100)

    async def test_reread_post_from_previous_user_turn(self):
        url = "https://x.com/example/status/123"
        turns = [dict(role="user", content=url), dict(role="assistant", content="以前の感想")]
        call = NS(type="function_call", name="read_webpage", arguments=json.dumps({"url": url}), call_id="x")
        self.bot.ai.responses.create.side_effect = [NS(output=[call]), NS(output=[], output_text="感想")]
        with patch("cogs.chat.shared_pages", side_effect=[{}, {url: {"url": url, "text": "以前の本文"}}]) as fetch:
            await generate(self.bot, turns, "この投稿の続き", History(self.source, self.msg, True))
        fetch.assert_awaited_with(url, keep_links=False)
        result = self.bot.ai.responses.create.await_args.kwargs["input"][-1]
        self.assertEqual(json.loads(result["output"])["text"], "以前の本文")

    async def test_public_restart_and_cross_channel(self):
        with patch("cogs.chat.generate", new_callable=AsyncMock, return_value="回答") as model:
            await self.cog.on_message(self.msg)
            self.bot.sessions = Sessions(self.path / "state.db")
            await self.cog.on_message(self.msg)
            self.assertEqual(len(model.await_args.args[1]), 2)
            self.msg.content = "<@55> <#4> で何があった？"
            await self.cog.on_message(self.msg)
            self.assertEqual(len(model.await_args.args[1]), 4)
            self.msg.author.send.assert_not_awaited()
            self.assertEqual(len(self.bot.sessions.read(2)), 6)
            self.other.permissions_for.return_value = discord.Permissions.none()
            await self.cog.on_message(self.msg)
            self.assertEqual(model.await_count, 3)

    async def test_shared_document_owner_and_reader(self):
        self.msg.content = "<@55> 共有資料「共有/予定.md」を「土曜日」で作成して"
        await self.cog.on_message(self.msg)
        self.assertEqual(self.bot.files_by_guild[1].read("共有/予定.md"), "土曜日")
        self.bot.allowed_users.add(9)
        self.msg.author.id = 9
        self.msg.content = "<@55> 共有資料「共有/予定.md」の「土」を「日」に変更して"
        await self.cog.on_message(self.msg)
        self.assertEqual(self.bot.files_by_guild[1].read("共有/予定.md"), "土曜日")
        self.bot.ai.responses.create.assert_not_awaited()
        self.msg.content = "<@55> 共有資料の予定を教えて"
        call = NS(type="function_call", name="read_document", arguments='{"name":"共有/予定.md"}', call_id="x")
        self.bot.ai.responses.create.side_effect = [NS(output=[call]), NS(output=[], output_text="土曜日です")]
        await self.cog.on_message(self.msg)
        doc = json.loads(self.bot.ai.responses.create.await_args.kwargs["input"][-1]["output"])
        self.assertEqual(doc["text"], "土曜日")
        self.msg.channel.send.assert_awaited_with("土曜日です")

    async def test_multiroot_access(self):
        root = self.path / "shared_files"
        for d in ("メモ", "非公開"):
            (root / d).mkdir()
            (root / d / "資料.txt").write_text("こんにちは", encoding="utf8")
        (self.path / "file_access.json").write_text(json.dumps({
            "資料": dict(path="shared_files", read=True, edit=False),
            "編集": dict(path="shared_files/メモ", read=True, edit=True),
            "秘密": dict(path="shared_files/非公開", read=False, edit=False),
        }), encoding="utf8")
        fs = SharedFiles(self.path)
        self.assertEqual(fs.names(), ["編集/資料.txt"])
        self.assertEqual(fs.search_tree("資料", query="こんにちは")["matches"], [])
        for name in ("資料/非公開/資料.txt", "秘密/資料.txt", "編集/../非公開/資料.txt", "資料/C:/foo.txt"):
            with self.assertRaises(ValueError):
                fs.read(name)
        with self.assertRaises(ValueError):
            fs.edit("共有資料「資料/新規.md」を「本文」で作成して", owner=True)
        fs.edit("共有資料「編集/資料.txt」の「こんにちは」を「こんばんは」に変更して", owner=True)
        self.assertEqual(fs.read("資料/メモ/資料.txt"), "こんばんは")

    async def test_sandbox_boundary_and_discovery(self):
        root = self.path / "shared_files"
        (root / "製品").mkdir()
        (root / "製品" / "進捗.md").write_text("開発中", encoding="utf8")
        (self.path / "file_access.json").write_text(json.dumps({
            "作業場": dict(path="shared_files", read=True, edit=True, sandbox=True),
            "mods": dict(path="shared_files/製品", read=True, edit=True, keywords=["スレスパ2"],
                         description="modの進捗資料"),
        }), encoding="utf8")
        self.bot.files_by_guild = {1: SharedFiles(self.path)}
        self.assertEqual(self.bot.files_by_guild[1].browse("mods")["documents"], ["mods/進捗.md"])
        self.assertIn("スレスパ2", self.bot.files_by_guild[1].catalog()[1]["keywords"])
        with self.assertRaises(ValueError):
            self.bot.files_by_guild[1].sandbox_note("作業場/製品/進捗.md", "完了", "開発中")
        seed = "創作ノート-2026-11-28.md"
        (root / seed).write_text("眠った時計", encoding="utf8")
        (root / "雑記").mkdir()
        (root / "README.md").write_text("物語は 雑記/ に。人物の呼び名は 雑記/呼称.md に。", encoding="utf8")
        (root / "雑記/呼称.md").write_text("# 呼称", encoding="utf8")
        files = self.bot.files_by_guild[1]
        self.source.guild = self.msg.guild
        self.source.overwrites = {}
        write = AsyncMock(side_effect=[
            {"action": "read", "files": [seed], "channel": "2", "topic": "時計"},
            {"action": "search", "channel": "2", "topic": "時計", "files": [seed]},
            {"action": "write", "mode": "create", "path": "雑記/朝.md", "text": "目覚めた時計",
             "reflection": "止まった時間も誰かを待てる", "next": "誰が起こした？"}])
        await revisit(files, "作業場", 1, {"2": self.source}, self.bot.sessions, write, budget=3)
        self.assertEqual(write.await_count, 3)
        self.assertEqual(write.await_args_list[2].args[0]["allowed_actions"], ["write", "next", "skip"])
        first = write.await_args_list[0].args[0]
        self.assertEqual(first["conversation"]["messages"][0]["text"], "りんご")
        self.assertIn("雑記/呼称.md", first["README"])
        self.assertNotIn("製品/進捗.md", first["files"])
        self.assertIn("眠った時計", str(write.await_args_list[1].args[0]["results"]))
        pages = write.await_args_list[2].args[0]["results"]
        self.assertEqual([set(page) for page in pages], [{"documents"}, {"history"}])
        self.assertEqual((root / "雑記/朝.md").read_text(encoding="utf8"), "目覚めた時計")
        self.assertEqual((root / seed).read_text(encoding="utf8"), "眠った時計")
        bookmark = AsyncMock(return_value={"action": "next", "content": "もっと前の時計の話"})
        await revisit(files, "作業場", 1, {}, self.bot.sessions, bookmark, budget=3)
        bookmark.assert_awaited_once()
        resumed = bookmark.await_args.args[0]
        self.assertNotIn("conversation", resumed)
        self.assertEqual(resumed["last_excerpt"], "目覚めた時計")
        self.assertEqual(resumed["previous"]["next"], "誰が起こした？")
        self.assertEqual(resumed["previous"]["reflections"], ["止まった時間も誰かを待てる"])
        follow = AsyncMock(side_effect=[{"action":"search", "channel":"2", "topic":"時計"},
                                        {"action":"skip"}])
        await revisit(files, "作業場", 1, {"2": self.source}, self.bot.sessions, follow, budget=3)
        self.assertEqual(follow.await_args_list[0].args[0]["previous"]["next"], "もっと前の時計の話")
        self.assertNotIn("conversation", follow.await_args_list[0].args[0])
        self.assertEqual(self.source.history.call_args.kwargs["before"].id, 96)
        create = AsyncMock(return_value={"action": "write", "mode": "create", "path": "雑記/夜.md", "text": "夜"})
        await revisit(files, "作業場", 1, {}, self.bot.sessions, create, budget=3)
        self.assertNotIn("next", create.await_args.args[0]["previous"])
        self.assertEqual((root / "雑記/夜.md").read_text(encoding="utf8"), "夜")
        reject = AsyncMock(side_effect=[{"action":"read","files":[seed]},
                                        {"action":"write","mode":"append","path":"雑記/呼称.md",
                                         "text":"未読資料への追記"}])
        await revisit(files, "作業場", 1, {}, self.bot.sessions, reject, budget=3)
        self.assertEqual((root/"雑記/呼称.md").read_text(encoding="utf8"), "# 呼称")

    async def test_workshop_permissions(self):
        root = self.path / "shared_files"
        (root / "外").mkdir()
        (root / "外/本.md").write_text("海辺の時計", encoding="utf8")
        (root / "README.md").write_text("サイトは一覧.md", encoding="utf8")
        url = "https://example.org/{title}"
        (root / "一覧.md").write_text("https://other.example/", encoding="utf8")
        WebsiteBook(self.path, 1).save(None, "時刻", url)
        files = SharedFiles(self.path, rules={
            "机": dict(path="shared_files", read=True, edit=True, sandbox=True),
            "資料": dict(path="shared_files/外", read=True, edit=True)})
        async def run(*actions, **options):
            model = AsyncMock(side_effect=[*actions, {"action":"skip"}])
            await revisit(files, "机", 1, {}, self.bot.sessions, model, budget=5, **options)
            return [call.args[0] for call in model.await_args_list]

        read = {"action":"read", "files":["一覧.md"]}
        web = {"action":"web", "url":url, "values":{"title":"time"}}
        ref = {"action":"reference", "path":"資料/本.md"}
        with patch("atelier.creative.read_page") as fetch, patch.object(files, "read_lines") as lines:
            for action in (web, ref, {"action":"search"}):
                calls = await run(read, action)
                self.assertEqual(len(calls), 2)
                self.assertNotIn("references", calls[-1])
                self.assertNotIn("websites", calls[-1])
                self.assertFalse({"search", "web", "reference"} & set(calls[-1]["allowed_actions"]))
            lines.assert_not_called()
            fetch.assert_not_called()
        calls = await run({"action":"reference", "folder":"資料", "query":"時計"}, ref,
                          {"action":"reference", "path":"机/README.md"}, allow_files=True)
        results = calls[-1]["results"]
        self.assertIn("本.md", str(results[0]))
        self.assertEqual(results[1]["reference"]["text"], "海辺の時計")
        self.assertIn("error", results[2]["reference"])
        link = "https://example.org/article"
        with patch("atelier.creative.read_page", return_value={"text":"記事", "links":{link:"続き"}}) as fetch:
            calls = await run(read, web, {"action":"web", "url":link}, allow_web=True, web_limit=2)
            self.assertEqual([str(c.args[0]) for c in fetch.await_args_list], ["https://example.org/time", link])
            self.assertNotIn("web", calls[-1]["allowed_actions"])
            self.assertNotIn("reference", calls[1]["allowed_actions"])
            fetch.reset_mock()
            await run(read, {"action":"web", "url":"https://other.example/"}, allow_web=True)
            fetch.assert_not_called()

    async def test_workshop_daily_pages(self):
        files = SharedFiles(self.path, rules={"机": dict(path="shared_files", read=True, edit=True, sandbox=True)})
        (self.path / "shared_files/README.md").write_text("自由に創作", encoding="utf8")
        url = "https://example.org/"
        WebsiteBook(self.path, 1).save(None, "掲示板", url)
        links = {url + str(i): f"話題{i}" for i in range(10)}
        actions = [{"action":"web", "url":target} for target in [url, *links]]
        model = AsyncMock(side_effect=actions)
        with patch("atelier.creative.read_page", side_effect=[
                {"links":links}, *[{"text":str(i)} for i in range(9)]]) as fetch:
            await revisit(files, "机", 1, {}, self.bot.sessions, model, allow_web=True)
            self.assertEqual(fetch.await_count, 10)
            turns = [c.args[0] for c in model.await_args_list]
            self.assertEqual(turns[0]["remaining"], 50)
            self.assertEqual(turns[0]["web_remaining"], 10)
            self.assertEqual(turns[4]["first_links"], links)
            self.assertNotIn("web", turns[-1]["allowed_actions"])
            for limit in (10, 0):
                retry = AsyncMock(return_value={"action":"skip"})
                await revisit(files, "机", 1, {}, Sessions(self.bot.sessions.path), retry,
                              allow_web=True, web_limit=limit)
                self.assertNotIn("web", retry.await_args.args[0]["allowed_actions"])
            self.assertEqual(self.bot.sessions.workshop_remaining("tomorrow", 10, web=True), 10)

    async def test_glossary_from_readme(self):
        root = self.path / "shared_files"
        (root / "glossary").mkdir()
        people = root / "glossary" / "people.md"
        people.touch()
        (root / "README.md").write_text("glossary/ は用語メモ", encoding="utf8")
        (self.path / "file_access.json").write_text(json.dumps({
            "アトリエ": dict(path="shared_files", read=True, edit=True, sandbox=True)
        }), encoding="utf8")
        self.bot.files_by_guild = {1: SharedFiles(self.path)}
        name = "アトリエ/glossary/people.md"
        call = NS(type="function_call", name="save_sandbox_note", call_id="1",
                  arguments=json.dumps(dict(name=name, text="リノ：架空の案内人", append=True)))
        self.bot.ai.responses.create.side_effect = [NS(output=[call]), NS(output=[], output_text="記録しました")]
        await generate(self.bot, [], "リノという案内人がいるよ", History(self.source, self.msg, True))
        inputs = self.bot.ai.responses.create.await_args.kwargs["input"]
        self.assertIn("glossary/", inputs[0]["content"])
        self.bot.files_by_guild[1].sandbox_note(name, "リノ：架空の案内人", append=True)
        self.bot.files_by_guild[1].sandbox_note(name, "ミナ：架空の整備士", append=True)
        self.assertEqual(self.bot.files_by_guild[1].read(name).splitlines(), ["リノ：架空の案内人", "ミナ：架空の整備士"])

    async def test_idle_activity_uses_readme_and_excludes_private_history(self):
        self.bot.workshop_limit = 3
        self.bot.workshop_memory = False
        self.bot.workshop_web_limit = 10
        self.bot.workshop_history = True
        self.bot.workshop_files = self.bot.workshop_web = False
        files = SharedFiles(self.path, rules={"机": dict(path="shared_files", read=True, edit=True, sandbox=True)})
        root = self.path / "shared_files"
        (root / "README.md").write_text("呼び名は名鑑.txtへ", encoding="utf8")
        (root / "名鑑.txt").write_text("旧友", encoding="utf8")
        self.bot.files_by_guild = {1: files}
        self.bot.intents.message_content = True
        self.msg.guild.text_channels = [self.source, self.other]
        self.source.guild = self.other.guild = self.msg.guild
        self.source.overwrites = {}
        self.other.overwrites = {1: discord.PermissionOverwrite(view_channel=False)}
        self.bot.routes[1].add(self.other.id)
        self.bot.routes[1].discard(self.source.id)
        self.bot.servers[1] = Server("仲間", {4: "制作"}, {2: "居間"})
        self.bot.get_guild = lambda gid: self.msg.guild
        self.bot.is_ready = lambda: True
        self.cog.last_activity -= 1000
        self.bot.ai.responses.create.side_effect = [
            NS(status="completed", output_text=json.dumps({"action":"read", "files":["名鑑.txt"]})),
            NS(status="completed", output_text=json.dumps({"action":"search", "channel":"#企画"})),
            NS(status="completed", output_text=json.dumps({"action":"write", "mode":"append", "path":"名鑑.txt",
                "text":"Aの話題はりんご。"}))]
        await self.cog.idle_note()
        await self.cog.idle_note()
        calls = self.bot.ai.responses.create.await_args_list
        self.assertEqual(len(calls), 3)
        first = json.loads(calls[0].kwargs["input"])
        self.assertEqual(first["response_format"], "JSON")
        self.assertEqual(first["server"]["channels"], {"2": {"name":"企画", "label":"居間", "access":"読み取り"}})
        self.assertIn("名鑑", first["README"])
        self.assertEqual(files.read("机/名鑑.txt").splitlines(), ["旧友", "Aの話題はりんご。"])
        self.other.history.assert_not_called()
        self.bot.workshop_history = False
        self.source.history.reset_mock()
        self.bot.sessions = Sessions(self.path / "no-history.sqlite3")
        self.bot.ai.responses.create.side_effect = [
            NS(status="completed", output_text=json.dumps({"action":"search", "channel":"2"}))]
        await self.cog.idle_note()
        inputs = json.loads(self.bot.ai.responses.create.await_args.kwargs["input"])
        self.assertNotIn("conversation", inputs)
        self.assertNotIn("search", inputs["allowed_actions"])
        self.assertEqual(inputs["server"]["channels"], {})
        self.source.history.assert_not_called()

    async def test_workshop_budget_and_draft(self):
        sessions = self.bot.sessions
        self.assertFalse(sessions.take_workshop_call("day", 0))
        self.assertTrue(sessions.take_workshop_call("day", 1))
        self.assertFalse(Sessions(sessions.path).take_workshop_call("day", 1))
        self.assertEqual(sessions.workshop_remaining("tomorrow", 4), 4)
        files = SharedFiles(self.path, rules={"机": dict(path="shared_files", read=True, edit=True, sandbox=True)})
        (self.path / "shared_files/README.md").write_text("自由帳", encoding="utf8")
        self.source.guild = self.msg.guild
        self.source.overwrites = {}
        compose = AsyncMock(side_effect=[{"idea":"果物で遊ぶ"}, {"action":"draft","text":"初稿"},
                                         {"action":"draft","text":"改稿"}, {"action":"next","content":"試遊する"}])
        await revisit(files, "机", 1, {"2":self.source}, sessions, compose, budget=4)
        calls = compose.await_args_list
        self.assertNotIn("files", calls[0].args[0])
        self.assertEqual(calls[1].args[0]["idea"], "果物で遊ぶ")
        self.assertEqual(calls[-1].args[0]["draft"], "改稿")
        self.assertEqual(calls[-1].args[0]["remaining"], 1)
        self.assertNotIn("draft", calls[-1].args[0]["allowed_actions"])

    def test_named_url_template(self):
        from atelier.webpage import expand_url
        template = "https://example.org/{author}/page/{page}/?by={author}"
        url = expand_url(template, {"author": "a&b", "page": "2"})
        self.assertEqual(url.path, "/a&b/page/2/")
        self.assertEqual(dict(url.query), {"by": "a&b"})
        for invalid in ({"author":"a"}, {"author":"a","page":".."}, {"author":"a","page":"2","extra":"x"}):
            with self.assertRaises(ValueError):
                expand_url(template, invalid)
        with self.assertRaises(ValueError):
            expand_url("https://{host}.example.org/", {"host":"x"})

    async def test_follow_only_a_listed_article_once(self):
        from atelier.webpage import PageText
        from yarl import URL
        index = "https://example.org/archive/"
        article = "https://example.org/post/"
        parser = PageText(URL(index))
        parser.feed('<aside><a href="/old/">古い記事</a></aside><a href="../post/"><b>新着</b>記事</a>')
        self.assertEqual(parser.links, {article: "新着記事"})
        def visit(url, **options):
            return NS(output=[NS(type="function_call", name="read_webpage", arguments=json.dumps({"url":url, **options}), call_id=url)])
        self.msg.content = index
        self.bot.ai.responses.create.side_effect = [
            visit(index, include_links=True), visit("https://example.org/unlisted"), visit(article), visit(index), NS(output=[], output_text="感想")]
        with patch("atelier.shared_urls.read_page", new_callable=AsyncMock, return_value={
                "url":index, "text":"一覧", "links":parser.links}) as preload, patch(
                "cogs.chat.read_page", new_callable=AsyncMock, return_value={"url":article,"text":"記事本文"}) as fetch:
            await generate(self.bot, [], self.msg.content, History(self.source,self.msg,True))
            preload.assert_awaited_once()
            self.assertEqual([str(call.args[0]) for call in fetch.await_args_list], [article])
            self.assertFalse(fetch.await_args.kwargs["include_links"])

    async def test_server_websites_without_reading_files(self):
        root = self.path / "shared_files"
        files = SharedFiles(self.path, rules={"机": dict(path="shared_files", read=True, edit=True, sandbox=True)})
        self.bot.files_by_guild[1] = files
        (root / "README.md").write_text("https://other.example/ " + "あ"*900, encoding="utf8")
        template = "https://ja.wikipedia.org/wiki/{term}"
        WebsiteBook(self.path, 1).save(None, "用語辞典", template)
        WebsiteBook(self.path, 2).save(None, "別のサーバー", "https://other.example/")
        self.msg.content = "俳句について調べて"
        def request(name, args):
            return NS(output=[NS(type="function_call", name=name, arguments=json.dumps(args), call_id=name)])
        self.bot.ai.responses.create.side_effect = [
            request("read_webpage", {"url":"https://other.example/"}),
            request("read_webpage", {"url":template, "values":{"term":"俳句"}}), NS(output=[], output_text="回答")]
        with patch("cogs.chat.read_page", new_callable=AsyncMock, return_value={"text":"本文"}) as fetch:
            await generate(self.bot, [], self.msg.content, History(self.source,self.msg,True))
            fetch.assert_awaited_once()
            self.assertEqual(fetch.await_args.args[0].path, "/wiki/俳句")
            instructions = self.bot.ai.responses.create.await_args_list[0].kwargs["instructions"]
            self.assertIn(template, instructions)
            self.assertNotIn("別のサーバー", instructions)
        self.assertLessEqual(len(files.guides()["机"].encode()), 2048)
        for call in self.bot.ai.responses.create.await_args_list:
            self.assertIn("現在日時", call.kwargs["instructions"])

    def test_server_notes_scoped_to_guild(self):
        root = self.path / "shared_files"
        (root / "glossary").mkdir()
        (root / "README.md").write_text("glossary/", encoding="utf8")
        (root / "glossary/server.md").write_text("このサーバーの紹介", encoding="utf8")
        (self.path / "file_access.json").write_text(json.dumps({
            "Atelier": dict(path="shared_files", read=True, edit=True, sandbox=True, guild_id="1")
        }), encoding="utf8")
        self.assertEqual(SharedFiles(self.path, 1).guides()["Atelier"], "glossary/")
        for guild in (None, 2):
            files = SharedFiles(self.path, guild)
            self.assertFalse(files.guides())
            self.assertFalse(files.catalog())
            with self.assertRaises(ValueError):
                files.read("Atelier/glossary/server.md")
            with self.assertRaises(ValueError):
                files.sandbox_note("Atelier/glossary/server.md", "追加", append=True)

    async def test_silent_people_note_reuses_judgment_and_throttles(self):
        root = self.path / "shared_files"
        (root / "glossary").mkdir()
        people = root / "glossary" / "people.md"
        people.touch()
        (root / "README.md").write_text("呼び名は glossary/people.md に記録", encoding="utf8")
        (self.path / "file_access.json").write_text(json.dumps({
            "Atelier": dict(path="shared_files", read=True, edit=True, sandbox=True)
        }), encoding="utf8")
        self.bot.files_by_guild = {1: SharedFiles(self.path)}
        self.msg.mentions = []
        self.msg.content = "私はドット絵担当だよ"
        self.source.guild = self.msg.guild
        result = decision_response("SKIP", "A：ドット絵担当")
        result.output_text = json.dumps(dict(json.loads(result.output_text), target="Atelier/glossary/people.md"))
        self.bot.ai.responses.create.return_value = result
        await self.cog.on_message(self.msg)
        self.assertEqual(people.read_text(encoding="utf8").strip(), "A：ドット絵担当")
        self.bot.ai.responses.create.return_value = decision_response("SKIP", "A：別の担当")
        await self.cog.on_message(self.msg)
        self.assertEqual(people.read_text(encoding="utf8").strip(), "A：ドット絵担当")
        self.assertEqual(self.bot.ai.responses.create.await_count, 2)
        self.msg.channel.send.assert_not_awaited()

    async def test_bot_role_trigger(self):
        role = NS(mention="<@&77>")
        self.msg.guild.self_role = role
        self.msg.mentions = []
        self.msg.role_mentions = [NS(mention="<@&78>")]
        self.msg.content = "<@&78> 質問"
        with patch("cogs.chat.generate", new_callable=AsyncMock, return_value="回答") as model:
            await self.cog.on_message(self.msg)
            model.assert_not_awaited()
            self.msg.content = "<@&77> 質問"
            self.msg.role_mentions = [role]
            await self.cog.on_message(self.msg)
            model.assert_awaited_once()
            self.assertTrue(model.await_args.args[2].endswith("質問: 質問"))

    async def test_ambient_uses_current_name_and_recent_context(self):
        self.msg.mentions = []
        self.msg.guild.me.display_name = "ゆら"
        self.bot.ai.responses.create.side_effect = [decision_response("SKIP"), decision_response("JOIN")]
        with patch("cogs.chat.generate", new_callable=AsyncMock, return_value="ひらがなかな") as model:
            self.msg.content = "名前を考えよう"
            await self.cog.on_message(self.msg)
            model.assert_not_awaited()
            self.msg.content = "じゃあ、ゆらはどれがいい？"
            await self.cog.on_message(self.msg)
            model.assert_awaited_once()
            self.assertIn("名前を考えよう", model.await_args.args[2])
            self.assertIn("現在のBot表示名: ゆら", model.await_args.args[2])
            self.assertEqual(self.bot.quota.used, 1)

    async def test_ambient_reaction_only(self):
        self.msg.mentions = []
        self.msg.content = "やっとゲーム完成した！"
        self.bot.ai.responses.create.return_value = decision_response("REACT", reaction="🎉")
        await self.cog.on_message(self.msg)
        self.bot.ai.responses.create.assert_awaited_once()
        self.msg.add_reaction.assert_awaited_once_with("🎉")
        self.msg.channel.send.assert_not_awaited()
        self.msg.channel.typing.assert_not_called()
        self.assertEqual(self.bot.quota.used, 0)

    async def test_restart_recovers_naming_exchange(self):
        last = post(95, "ゆらと呼んで")
        last.author.id = self.bot.user.id
        last.created_at = self.msg.created_at - timedelta(minutes=5)
        self.msg.channel = channel(2, [last])
        self.msg.content = "名前を変えたよ。どう？"
        self.msg.mentions = []
        self.bot.ai.responses.create.return_value = decision_response("SKIP")
        await self.cog.on_message(self.msg)
        decision = json.loads(self.bot.ai.responses.create.await_args.kwargs["input"])
        self.assertIn("ゆらと呼んで", decision["recent"][0])
        self.msg.channel.send.assert_not_awaited()

    async def test_incomplete_decision_reacts_in_channel(self):
        self.msg.mentions = []
        self.bot.ai.responses.create.return_value = NS(status="incomplete", incomplete_details=NS(reason="max_output_tokens"),
                                                       output_text="", output=[])
        await self.cog.on_message(self.msg)
        self.assertEqual(self.msg.add_reaction.await_args_list, [call("⚠️"), call("🤯")])
        self.msg.channel.send.assert_not_awaited()
        self.bot.sessions = Sessions(self.path / "state.db")
        self.assertEqual(self.bot.sessions.recent_failures("dm:2:3", self.msg.id + 1), [])
        self.assertEqual(self.bot.sessions.recent_failures(2, self.msg.id), [])
        self.msg.id += 1
        self.msg.content = "もう一度お願い"
        self.bot.ai.responses.create.return_value = decision_response("SKIP")
        await self.cog.on_message(self.msg)
        context = json.loads(self.bot.ai.responses.create.await_args.kwargs["input"])["recent"]
        self.assertIn("返信するかの判定中に出力上限", context[-1])
        self.assertIn("⚠️ 🤯を付けた", context[-1])
        with patch("atelier.sessions.time", return_value=10**10):
            self.assertEqual(self.bot.sessions.recent_failures(2, self.msg.id), [])

    async def test_model_error_reactions(self):
        for status, code, headers, emoji in [
            (400, "context_length_exceeded", {}, "📚"), (404, "model_not_found", {}, "🔧"),
            (403, None, {}, "🚫"), (402, None, {}, "💸"),
            (503, None, {}, "💀"), (408, None, {}, "♾️"), (429, None, {}, "❓"),
            (429, "rate_limit_exceeded", {}, "⏳"), (429, None, {"Retry-After": "2"}, "⏳"),
            (429, "insufficient_quota", {"Retry-After": "2"}, "💸")
        ]:
            with self.subTest(status=status, code=code):
                response = httpx.Response(status, headers=headers, request=httpx.Request("POST", "https://example.invalid"))
                self.bot.ai.responses.create.side_effect = APIStatusError("error", response=response, body={"code": code})
                await self.cog.on_message(self.msg)
                self.assertEqual(self.msg.add_reaction.await_args_list, [call("⚠️"), call(emoji)])
                self.msg.add_reaction.reset_mock()
                self.cog.blocked = False
        self.msg.channel.send.assert_not_awaited()

    async def test_output_limit_during_answer(self):
        self.bot.ai.responses.create.return_value = NS(status="incomplete", incomplete_details=NS(reason="max_output_tokens"))
        await self.cog.on_message(self.msg)
        self.assertEqual(self.msg.add_reaction.await_args_list, [call("⚠️"), call("🗯️")])

    async def test_expired_key_startup_reaction_and_recovery(self):
        response = httpx.Response(401, request=httpx.Request("GET", "https://example.invalid"))
        error = APIStatusError("Unauthorized", response=response, body={
            "code": "invalid_api_key", "message": "The API key has expired."})
        self.bot.ai.models = NS(retrieve=AsyncMock(side_effect=error))
        await check_key(self.bot)
        self.assertIn("有効期限が切れました", key_notice(self.path))
        self.bot.ai.responses.create.side_effect = error
        await self.cog.on_message(self.msg)
        self.assertEqual(self.msg.add_reaction.await_args_list, [call("⚠️"), call("🔑")])
        self.bot.ai.responses.create.side_effect = None
        self.bot.ai.responses.create.return_value = NS(output=[], output_text="復帰")
        await self.cog.on_message(self.msg)
        self.assertEqual(key_notice(self.path), "")

    async def test_invalid_decision_and_timeout(self):
        self.msg.mentions = []
        self.bot.ai.responses.create.side_effect = [decision_response("unknown"), TimeoutError(), decision_response("SKIP")]
        for emoji in ("🧩", "♾️", None):
            await self.cog.on_message(self.msg)
            if emoji:
                self.assertEqual(self.msg.add_reaction.await_args_list, [call("⚠️"), call(emoji)])
            else:
                self.msg.add_reaction.assert_not_awaited()
            self.msg.add_reaction.reset_mock()
        self.msg.channel.send.assert_not_awaited()

    def test_search_large_loadmap(self):
        folder = self.path / "shared_files" / "Mod" / ".claude"
        folder.mkdir(parents=True)
        (folder / "loadmap.md").write_text("abc\n" * 5000 + "### 自虐\n案1", encoding="utf8")
        result = self.bot.files_by_guild[1].excerpt("共有/Mod/.claude/loadmap.md", "自虐")
        self.assertEqual(result["line"], 5001)
        self.assertIn("案1", result["text"])
        (folder / "別案.md").write_text("脚注：試作\n" * 15 + "### 試作\n案1\n懸念あり\n### 次案\n別の効果", encoding="utf8")
        hit = self.bot.files_by_guild[1].search_tree("共有/Mod", query="試作")["matches"][0]
        self.assertEqual(hit["excerpt"], "### 試作\n案1\n懸念あり")
        self.assertEqual(hit["through_line"], 18)
        for name in ("../.claude/loadmap.md", "Mod/.claude/secret.env", "Mod/.git/loadmap.md"):
            with self.assertRaises(ValueError):
                self.bot.files_by_guild[1].excerpt("共有/" + name, "自虐")

    def test_find_and_tail_arbitrary_nested_document(self):
        folder = self.path / "shared_files" / "別mod" / ".設計" / "カード [v2]"
        folder.mkdir(parents=True)
        (folder / "挙動.log").write_text("開始\n案B\n完了", encoding="utf8")
        matches = self.bot.files_by_guild[1].search_tree("共有/別mod", "*.log", "案B")["matches"]
        hit, = matches
        self.assertEqual(hit["line"], 2)
        self.assertEqual(self.bot.files_by_guild[1].search_tree("共有/別mod", "挙動.*")["matches"], [{"name": hit["name"]}])
        self.assertEqual(self.bot.files_by_guild[1].read_lines(hit["name"], hit["line"], 1)["text"], "案B")
        self.assertEqual(self.bot.files_by_guild[1].read_lines(hit["name"], -2)["text"], "案B\n完了")

    async def test_private_source_is_blocked_before_read(self):
        self.other.overwrites = {discord.Object(id=1): discord.PermissionOverwrite(view_channel=False)}
        self.other.permissions_for.side_effect = lambda m: (
            discord.Permissions.none() if m is self.msg.guild.default_role else discord.Permissions.all())
        self.msg.content = "<@55> <#4> の履歴は？"
        await self.cog.on_message(self.msg)
        self.other.history.assert_not_called()
        self.bot.ai.responses.create.assert_not_awaited()
        self.msg.author.send.assert_not_awaited()

    async def test_role_recipient_union(self):
        self.msg.mentions = []
        me = self.msg.guild.me
        first = NS(mention="<@&70>", members=[me])
        second = NS(mention="<@&71>", members=[me])
        self.msg.content = "<@&70> <@&71> 質問"
        self.msg.role_mentions = [first, second]
        self.bot.intents.members = True
        self.msg.guild.chunked = False
        with patch("cogs.chat.generate", new_callable=AsyncMock, return_value="回答") as model:
            await self.cog.on_message(self.msg)
            self.msg.guild.chunked = True
            second.members = [NS(id=42)]
            await self.cog.on_message(self.msg)
            second.members = [me]
            self.msg.mention_everyone = True
            await self.cog.on_message(self.msg)
            model.assert_not_awaited()
            self.msg.mention_everyone = False
            await self.cog.on_message(self.msg)
            model.assert_awaited_once()
            self.assertTrue(model.await_args.args[2].endswith("質問: 質問"))

    async def test_quote_and_name(self):
        self.msg.mentions = []
        self.msg.content = "アトリエ、一個前に送信したメッセージをそのまま送信して"
        await self.cog.on_message(self.msg)
        self.msg.channel.send.assert_awaited_once_with("りんご")
        self.bot.ai.responses.create.assert_not_awaited()

    async def test_budget_and_permissions(self):
        self.source = channel(2, [post(i, "x"*2000) for i in range(95, 60, -1)])
        h = History(self.source, self.msg, True)
        rows = (await h.call("search_history", "{}"))["messages"]
        self.assertEqual(sum(len(p["text"]) for p in rows), 6000)
        self.assertIn("error", await h.call("read_context", '{"message_id":"95"}'))
        denied = History(self.source, self.msg, False)
        self.assertIn("error", await denied.call("search_history", "{}"))
        with self.assertRaises(ValueError):
            source_for(self.msg, "<#4> <#5>")

    async def test_ignores_other_users(self):
        self.msg.author.id = 9
        await self.cog.on_message(self.msg)
        self.msg.channel.send.assert_not_awaited()
        self.bot.ai.responses.create.assert_not_awaited()




