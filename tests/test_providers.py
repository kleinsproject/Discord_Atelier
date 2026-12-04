import json
import unittest

import httpx

from atelier.providers import ChatClient, PROVIDERS, settings


class ProvidersTest(unittest.IsolatedAsyncioTestCase):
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
