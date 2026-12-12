"""Provider settings and a Chat Completions adapter for Atelier's conversation loop."""
import json
from dataclasses import dataclass
from types import SimpleNamespace
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
from openai import APIConnectionError, APIStatusError, APITimeoutError, OpenAIError


class InvalidModelResponse(OpenAIError):
    code = "format"


@dataclass(frozen=True)
class Provider:
    label: str
    base: str
    keys: str
    usage: str


PROVIDERS = {
    "openai": Provider("OpenAI", "", "https://platform.openai.com/api-keys", "https://platform.openai.com/usage"),
    "gemini": Provider("Google Gemini", "https://generativelanguage.googleapis.com/v1beta/openai/",
                       "https://aistudio.google.com/apikey", "https://aistudio.google.com/usage"),
    "anthropic": Provider("Anthropic Claude", "https://api.anthropic.com/v1/",
                          "https://platform.claude.com/settings/keys", "https://platform.claude.com/usage"),
    "deepseek": Provider("DeepSeek", "https://api.deepseek.com/",
                         "https://platform.deepseek.com/api_keys", "https://platform.deepseek.com/usage"),
    "xai": Provider("Grok (xAI)", "https://api.x.ai/v1/",
                    "https://console.x.ai/team/default/api-keys", "https://console.x.ai/team/default/usage"),
    "local": Provider("Ollama", "http://127.0.0.1:11434/v1/", "", ""),
    "lmstudio": Provider("LM Studio", "http://127.0.0.1:1234/v1/", "", ""),
}


def memory_settings(values, provider):
    prefix = provider.upper()
    return {prefix + "_CHAT_MEMORY": values.get(prefix + "_CHAT_MEMORY", "0") == "1",
            prefix + "_WORKSHOP_MEMORY": values.get(prefix + "_WORKSHOP_MEMORY",
                                                       "1" if provider == "openai" else "0") == "1"}


def settings(values):
    provider = values.get("AI_PROVIDER", "openai")
    if provider not in PROVIDERS:
        raise ValueError("回答サービスを選択してください。")
    prefix = provider.upper()
    model = values.get(prefix + "_MODEL", "gpt-6-luna" if provider == "openai" else "").strip()
    key = values.get(prefix + "_API_KEY", "").strip()
    base = PROVIDERS[provider].base
    if not PROVIDERS[provider].usage:
        base = values.get(prefix + "_BASE_URL", base).strip()
        parts = urlsplit(base)
        if parts.scheme not in ("https", "http") or not parts.hostname or parts.username or parts.password or parts.query or parts.fragment:
            raise ValueError("ローカル LLM の接続先には API のベース URL を入力してください。")
    elif not key:
        raise ValueError(PROVIDERS[provider].label + " の API キーを入力してください。")
    if not model:
        raise ValueError("回答モデルの ID を入力してください。")
    return provider, model, key, base


class ChatClient:
    def __init__(self, base, key, provider, *, transport=None):
        self.provider = provider
        headers = {"Authorization": "Bearer " + key} if key else {}
        if provider == "anthropic":
            headers.update({"x-api-key": key, "anthropic-version": "2023-06-01"})
        self.http = httpx.AsyncClient(base_url=base.rstrip("/") + "/", timeout=45, transport=transport,
                                      headers=headers)

    async def close(self):
        await self.http.aclose()

    async def request(self, method, path, **kwargs):
        try:
            response = await self.http.request(method, path, **kwargs)
        except httpx.TimeoutException as exc:
            raise APITimeoutError(request=exc.request) from exc
        except httpx.RequestError as exc:
            raise APIConnectionError(request=exc.request) from exc
        if not response.is_success:
            try:
                body = response.json()
            except ValueError:
                body = {}
            detail = body.get("error", body) if isinstance(body, dict) else {}
            raise APIStatusError(f"HTTP {response.status_code}", response=response,
                                 body={"message": detail} if isinstance(detail, str) else detail)
        return response

    async def answer(self, *, model, input, instructions, max_output_tokens, tools=(), tool_choice=None,
                     text=None, **unused):
        body = {"model": model, "max_tokens": max_output_tokens}
        if self.provider == "local":
            body["reasoning_effort"] = "none"
        elif self.provider == "deepseek":
            body["thinking"] = {"type": "disabled"}
        if text:
            fmt = text["format"]
            instructions += "\nJSON オブジェクトだけで回答してください。"
            if "schema" in fmt and fmt.get("name") != "workshop_action":
                instructions += "\n" + json.dumps(fmt["schema"], ensure_ascii=False)
            if self.provider in ("local", "lmstudio") and "schema" in fmt:
                body["response_format"] = {"type": "json_schema", "json_schema": {
                    "name": fmt["name"], "strict": True, "schema": fmt["schema"]}}
                if fmt["name"] == "chat_summary":
                    body["temperature"] = 0
                elif fmt["name"] == "workshop_action":
                    body["temperature"] = 0.4
            elif self.provider not in ("anthropic", "lmstudio"):
                body["response_format"] = {"type": "json_object"}
        messages = [{"role": "system", "content": instructions}]
        for item in ([{"role": "user", "content": input}] if isinstance(input, str) else input):
            if isinstance(item, dict):
                if item.get("type") == "function_call_output":
                    messages.append({"role": "tool", "tool_call_id": item["call_id"], "content": item["output"]})
                else:
                    messages.append(item)
            elif item.type == "chat_message":
                messages.append(item.message)
        body["messages"] = messages
        if tools and tool_choice != "none":
            body["tools"] = [{"type": "function", "function": {k: tool[k] for k in ("name", "description", "parameters")}}
                             for tool in tools]
            if self.provider == "gemini":
                # An arbitrary-key object cannot be expressed in Gemini function declarations.
                for entry in body["tools"]:
                    fn = entry["function"]
                    params = fn["parameters"]
                    props = params["properties"]
                    if fn["name"] == "read_webpage":
                        props = {**props, "values": {"type": "string", "description": "変数名と置換値のJSONオブジェクト文字列"}}
                    fn["parameters"] = {"type": "object", "properties": props}
        response = await self.request("POST", "chat/completions", json=body)
        try:
            choice = response.json()["choices"][0]
            message = choice["message"]
            finish = choice["finish_reason"]
            if message.get("refusal"):
                finish = "refusal"
            content = message.get("content") or ""
            if not isinstance(content, str):
                raise ValueError
            if text and content.strip().startswith("```") and content.strip().endswith("```"):
                content = content.strip()[3:-3].removeprefix("json").strip()
            output = [SimpleNamespace(type="chat_message", message=message)]
            for call in message.get("tool_calls") or []:
                call["id"] = call.get("id") or uuid4().hex
                fn = call["function"]
                arguments = fn["arguments"]
                if self.provider == "gemini" and fn["name"] == "read_webpage":
                    args = json.loads(arguments)
                    if isinstance(args.get("values"), str):
                        args["values"] = json.loads(args["values"])
                    arguments = json.dumps(args)
                output.append(SimpleNamespace(type="function_call", name=fn["name"], arguments=arguments,
                                              call_id=call["id"]))
        except (ValueError, TypeError, KeyError, IndexError, AttributeError) as exc:
            raise InvalidModelResponse("回答サービスの応答形式を読み取れません。") from exc
        return SimpleNamespace(status="completed" if finish in ("stop", "tool_calls") else "incomplete",
                               incomplete_details=SimpleNamespace(reason="max_output_tokens" if finish == "length" else finish),
                               output_text=content, output=output)
