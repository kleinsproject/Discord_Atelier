import json
import asyncio
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock, patch

import discord
import httpx
from openai import APIStatusError
import bot as entry
from cogs.chat import ChatCog, generate
from atelier.core import Quota
from atelier.history import History, source_for
from atelier.sessions import Sessions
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
        self.bot.files_by_guild = {1: SharedFiles(self.path)}
        self.bot.application.team = None
        self.bot.application.owner = NS(id=3)
        self.cog = ChatCog(self.bot)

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

    async def test_server_route_and_files_are_paired(self):
        self.bot.routes[8] = {90}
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
        call = NS(type="function_call", name="search_history", arguments='{"channel":"企画"}', call_id="x")
        self.bot.ai.responses.create.side_effect = [NS(output=[call]), NS(output=[], output_text="限定回答")]
        self.msg.content = "<@55> 企画の会話を探して"
        await self.cog.on_message(self.msg)
        self.msg.channel.send.assert_awaited_once_with("限定回答")
        self.msg.author.send.assert_not_awaited()
        self.assertEqual(len(self.bot.sessions.read(2)), 2)

    async def test_function_loop(self):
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
        self.bot.is_ready = lambda: True
        self.cog.last_activity -= 1000
        self.bot.ai.responses.create.return_value = NS(output_text="小さな冒険の種", status="completed")
        await self.cog.idle_note()
        await self.cog.idle_note()
        self.bot.ai.responses.create.assert_awaited_once()
        saved, = root.glob("創作ノート-*.md")
        self.assertEqual(saved.read_text(encoding="utf8"), "小さな冒険の種")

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

    def test_server_notes_scoped_to_guild(self):
        root = self.path / "shared_files"
        (root / "glossary").mkdir()
        (root / "README.md").write_text("glossary/", encoding="utf8")
        (root / "glossary/server.md").write_text("このサーバーの紹介", encoding="utf8")
        (self.path / "file_access.json").write_text(json.dumps({
            "Atelier": dict(path="shared_files", read=True, edit=True, sandbox=True, guild_id="1")
        }), encoding="utf8")
        self.assertIn("このサーバーの紹介", SharedFiles(self.path, 1).guides()["Atelier"])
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
        (self.path / "file_access.json").write_text(json.dumps({
            "Atelier": dict(path="shared_files", read=True, edit=True, sandbox=True)
        }), encoding="utf8")
        self.bot.files_by_guild = {1: SharedFiles(self.path)}
        self.msg.mentions = []
        self.msg.content = "私はドット絵担当だよ"
        self.bot.ai.responses.create.return_value = decision_response("SKIP", "A：ドット絵担当")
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
        self.msg.add_reaction.assert_awaited_once_with("💸")
        self.msg.channel.send.assert_not_awaited()

    async def test_model_error_reactions(self):
        for status, code, headers, emoji in [
            (503, None, {}, "💀"), (408, None, {}, "♾️"), (429, None, {}, "🚫"),
            (429, "rate_limit_exceeded", {}, "⏳"), (429, None, {"Retry-After": "2"}, "⏳"),
            (429, "insufficient_quota", {"Retry-After": "2"}, "💸")
        ]:
            with self.subTest(status=status, code=code):
                response = httpx.Response(status, headers=headers, request=httpx.Request("POST", "https://example.invalid"))
                self.bot.ai.responses.create.side_effect = APIStatusError("error", response=response, body={"code": code})
                await self.cog.on_message(self.msg)
                self.msg.add_reaction.assert_awaited_once_with(emoji)
                self.msg.add_reaction.reset_mock()
        self.msg.channel.send.assert_not_awaited()

    async def test_expired_key_startup_reaction_and_recovery(self):
        response = httpx.Response(401, request=httpx.Request("GET", "https://example.invalid"))
        error = APIStatusError("Unauthorized", response=response, body={
            "code": "invalid_api_key", "message": "The API key has expired."})
        self.bot.ai.models = NS(retrieve=AsyncMock(side_effect=error))
        await check_key(self.bot)
        self.assertIn("有効期限が切れました", key_notice(self.path))
        self.bot.ai.responses.create.side_effect = error
        await self.cog.on_message(self.msg)
        self.msg.add_reaction.assert_awaited_once_with("🔑")
        self.bot.ai.responses.create.side_effect = None
        self.bot.ai.responses.create.return_value = NS(output=[], output_text="復帰")
        await self.cog.on_message(self.msg)
        self.assertEqual(key_notice(self.path), "")

    async def test_invalid_decision_and_timeout(self):
        self.msg.mentions = []
        self.bot.ai.responses.create.side_effect = [decision_response("unknown"), TimeoutError(), decision_response("SKIP")]
        for emoji in ("🚫", "♾️", None):
            await self.cog.on_message(self.msg)
            if emoji:
                self.msg.add_reaction.assert_awaited_once_with(emoji)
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




