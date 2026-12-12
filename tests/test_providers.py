import json
import unittest

import httpx

from atelier.providers import ChatClient, PROVIDERS, settings, memory_settings
from atelier.workshop_thread import ChatWorkshopThread


class ProvidersTest(unittest.IsolatedAsyncioTestCase):
    def test_independent_memory_settings(self):
        for provider in PROVIDERS:
            prefix = provider.upper()
            chat, workshop = prefix + "_CHAT_MEMORY", prefix + "_WORKSHOP_MEMORY"
            self.assertEqual(memory_settings({}, provider), {chat:False, workshop:provider == "openai"})
            self.assertEqual(memory_settings({chat:"1", workshop:"0"}, provider), {chat:True, workshop:False})

    async def test_workshop_replay_and_rollover(self):
        for provider in PROVIDERS.keys() - {"openai"}:
            with self.subTest(provider=provider):
                bodies = []
                def respond(request):
                    bodies.append(json.loads(request.content))
                    content = '{"action":"read","files":["book.md"],"progress":"夜の場面"}'
                    if provider == "anthropic":
                        content = "```json\n" + content + "\n```"
                    msg = {"role":"assistant", "content":content, "reasoning_content":"private"}
                    if provider == "gemini":
                        msg["extra_content"] = {"google":{"thought_signature":"test"}}
                    return httpx.Response(200, json={"choices":[{"message":msg,"finish_reason":"stop"}]})
                client = ChatClient(PROVIDERS[provider].base, "test", provider, transport=httpx.MockTransport(respond))
                try:
                    thread = ChatWorkshopThread(provider)
                    for turn in range(1, 10):
                        req = thread.request({"turn":turn, "remaining":11-turn, "allowed_actions":["read"],
                                              "README":"作品集", "results":[{"text":str(turn)}]})
                        r = await client.answer(model="test", instructions="JSON", max_output_tokens=1000,
                                                text={"format":{"type":"json_object"}}, **req)
                        thread.accept(req["input"], r, "read")
                    body = bodies[1]
                    self.assertNotIn("context_management", body)
                    self.assertNotIn("private", str(body))
                    self.assertEqual([m["role"] for m in body["messages"]], ["system","user","assistant","user"])
                    self.assertEqual("extra_content" in body["messages"][2], provider == "gemini")
                    self.assertEqual("response_format" in body, provider not in ("anthropic","lmstudio"))
                    self.assertEqual(len(bodies[-1]["messages"]), 2)
                    current = json.loads(bodies[-1]["messages"][-1]["content"])
                    self.assertEqual((current["progress"], current["README"]), ("夜の場面", "作品集"))
                    self.assertEqual(current["results"], [{"text":"9"}])
                finally:
                    await client.close()

    def test_selects_only_own_credentials(self):
        values = {"OPENAI_API_KEY": "old"}
        self.assertEqual(settings(values)[:3], ("openai", "gpt-6-luna", "old"))
        for ident, provider in PROVIDERS.items():
            if ident == "openai":
                continue
            env = {**values, "AI_PROVIDER": ident, ident.upper() + "_MODEL": "model"}
            if provider.keys:
                with self.assertRaises(ValueError):
                    settings(env)
                env[ident.upper() + "_API_KEY"] = "selected"
            self.assertEqual(settings(env)[2], "selected" if provider.keys else "")

    async def test_tool_roundtrip_and_structured_response(self):
        for provider in PROVIDERS.keys() - {"openai"}:
            with self.subTest(provider=provider):
                bodies = []
                def respond(request):
                    self.assertEqual(str(request.url), PROVIDERS[provider].base + "chat/completions")
                    self.assertEqual(request.headers["Authorization"], "Bearer test-key")
                    bodies.append(json.loads(request.content))
                    if len(bodies) == 1:
                        message = {"role": "assistant", "tool_calls": [{"id": "call1", "type": "function",
                                   "extra_content": {"google": {"thought_signature": "signature"}},
                                   "function": {"name": "read_webpage", "arguments": '{"url":"https://example.org/"}'}}]}
                        finish = "tool_calls"
                    else:
                        message = {"role": "assistant", "content": '{"decision":"SKIP"}'}
                        finish = "stop"
                    return httpx.Response(200, json={"choices": [{"message": message, "finish_reason": finish}]})
                client = ChatClient(PROVIDERS[provider].base, "test-key", provider, transport=httpx.MockTransport(respond))
                try:
                    inputs = [{"role": "user", "content": "read this"}]
                    tool = dict(name="read_webpage", description="read", parameters=dict(type="object", properties={}))
                    args = dict(model="test", instructions="answer", max_output_tokens=100)
                    first = await client.answer(**args, input=inputs, tools=[tool])
                    call = first.output[1]
                    inputs.extend(first.output)
                    inputs.append(dict(type="function_call_output", call_id=call.call_id, output="page text"))
                    final = await client.answer(**args, input=inputs, tools=[tool], tool_choice="none",
                                                text={"format": {"type": "json_object"}})
                    self.assertEqual(json.loads(final.output_text)["decision"], "SKIP")
                    self.assertNotIn("tools", bodies[1])
                    self.assertEqual(bodies[1]["messages"][-1], dict(role="tool", tool_call_id="call1", content="page text"))
                    self.assertIn("extra_content", bodies[1]["messages"][-2]["tool_calls"][0])
                finally:
                    await client.close()
