import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import httpx
from openai import BadRequestError

from atelier.creative import revisit
from atelier.servers import Server
from atelier.sessions import Sessions
from atelier.shared_files import SharedFiles
from atelier.workshop_thread import WorkshopThread
from cogs.chat import ChatCog


def answer(**action):
    text = json.dumps(action, ensure_ascii=False)
    return NS(status="completed", output_text=text, output=[
        NS(type="reasoning", encrypted_content="ciphertext"),
        NS(type="message", text=text)])


class WorkshopMemoryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.sessions = Sessions(self.root / "sessions.db")
        self.files = SharedFiles(self.root, rules={"机": dict(path=".", read=True, edit=True, sandbox=True)})
        self.note = self.root / "README.md"
        self.note.write_text("自由に創作", encoding="utf8")
        (self.root / "作品.md").write_text("渡り鳥", encoding="utf8")

    async def run_idle(self, provider, replies, *, enabled=None):
        create = AsyncMock(side_effect=replies)
        bot = NS(provider=provider, model="test", ai=NS(responses=NS(create=create), answer=create),
                 is_ready=lambda: True, get_guild=lambda gid: None, note=self.note, sessions=self.sessions,
                 servers={1:Server("", {}, {})}, files_by_guild={1:self.files},
                 workshop_memory=provider=="openai" if enabled is None else enabled, workshop_limit=len(replies),
                 workshop_files=False, workshop_web=False, workshop_web_limit=10, workshop_history=False)
        cog = NS(bot=bot, last_activity=monotonic()-1000, blocked=False)
        await ChatCog.idle_note.coro(cog)
        return [c.kwargs for c in create.await_args_list]

    async def test_thread_and_handoff(self):
        calls = await self.run_idle("openai", [
            answer(action="read", files=["作品.md"]), answer(action="draft", text="北へ"),
            answer(action="skip", handoff="鳥の向かう先を考えた。")])
        self.assertFalse(calls[0]["store"])
        self.assertEqual(len(calls[0]["input"]), 1)
        self.assertEqual(calls[1]["input"][1].encrypted_content, "ciphertext")
        self.assertIn("渡り鳥", calls[1]["input"][-1]["content"])
        self.assertNotIn("README", calls[1]["input"][-1]["content"])
        self.assertIn("北へ", calls[2]["input"][-2].text)
        self.assertNotIn("渡り鳥", calls[2]["input"][-1]["content"])
        for gid, enabled in ((2, True), (1, True), (1, False)):
            model = AsyncMock(return_value={"action":"skip"})
            await revisit(self.files, "机", gid, {}, Sessions(self.sessions.path), model,
                          budget=3, continuity=enabled)
            previous = model.await_args.args[0]["previous"]
            self.assertEqual("handoff" in previous, enabled and gid == 1)
            self.assertNotIn("ciphertext", str(previous))

    async def test_other_provider(self):
        calls = await self.run_idle("gemini", [answer(action="read", files=["作品.md"]), answer(action="skip")])
        self.assertNotIn("context_management", calls[0])
        self.assertNotIn("include", calls[0])
        self.assertIn("渡り鳥", json.loads(calls[1]["input"])["results"][0]["documents"]["作品.md"])
        self.assertNotIn("handoff", calls[1]["instructions"])

    async def test_opt_in_chat_provider_and_separate_handoff(self):
        calls = await self.run_idle("gemini", [
            answer(action="read", files=["作品.md"], progress="旅の準備"),
            answer(action="skip", handoff={"次回":"帰り道"})], enabled=True)
        self.assertIn("progress", calls[0]["instructions"])
        self.assertNotIn("context_management", calls[1])
        self.assertIn("渡り鳥", calls[1]["input"][-1]["content"])
        self.assertEqual(calls[1]["input"][-2]["role"], "assistant")
        for provider in ("anthropic", "openai", "gemini"):
            model = AsyncMock(return_value={"action":"skip"})
            await revisit(self.files, "机", 1, {}, self.sessions, model,
                          budget=3, continuity=True, provider=provider)
            self.assertEqual("帰り道" in str(model.await_args.args[0]["previous"]), provider == "gemini")

    async def test_unsupported_model_spends_one_retry_from_budget(self):
        error = BadRequestError("unsupported", response=httpx.Response(400,
            request=httpx.Request("POST","https://example.org")), body={"param":"context_management"})
        calls = await self.run_idle("openai", [error, answer(action="skip")])
        self.assertIn("context_management", calls[0])
        self.assertNotIn("context_management", calls[1])
        final = json.loads(calls[1]["input"])
        self.assertEqual(final["remaining"], 1)
        self.assertNotIn("read", final["allowed_actions"])
        self.assertEqual(self.sessions.workshop_remaining(datetime.now(timezone.utc).date().isoformat(), 2), 0)

    async def test_local_format_tracks_authorized_actions(self):
        calls = await self.run_idle("local", [answer(action="read", files=["作品.md"]),
                                             answer(action="skip", handoff={"次回":"春"})], enabled=True)
        def actions(call):
            return {item["properties"]["action"]["enum"][0]:item["required"]
                    for item in call["text"]["format"]["schema"]["anyOf"]}
        self.assertEqual(set(actions(calls[0])), {"write","next","skip","draft","read"})
        self.assertEqual(set(actions(calls[1])), {"write","next","skip"})
        self.assertIn("progress", actions(calls[0])["read"])
        self.assertIn("handoff", actions(calls[1])["write"])

    def test_compact_and_restore(self):
        thread = WorkshopThread()
        old = NS(type="compaction")
        latest = NS(type="compaction")
        message = NS(type="message")
        thread.accept(["discard"], NS(output=[old, latest, message]), "read")
        inputs = thread.request({"turn":5, "README":"案内", "draft":"鳥", "results":["古い", "最新"]})["input"]
        self.assertEqual(inputs[:-1], [latest, message])
        restored = json.loads(inputs[-1]["content"])
        self.assertEqual(restored["results"], ["最新"])
        self.assertEqual(restored["draft"], "鳥")
        self.assertEqual(restored["README"], "案内")
        self.assertFalse(WorkshopThread().items)
