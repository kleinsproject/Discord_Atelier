"""Share the last authentication result for each provider with the settings and tray."""
import logging
import re

from openai import OpenAIError
from atelier.providers import PROVIDERS


LABELS = {
    "expired": " APIキーの有効期限が切れました",
    "invalid": " APIキーが無効です（期限切れ・失効・入力誤りなど）",
    "unauthorized": "の認証に失敗しました。接続設定を確認してください",
}


def key_failure(error):
    body = getattr(error, "body", None)
    body = body.get("error", body) if isinstance(body, dict) else {}
    body = body if isinstance(body, dict) else {}
    code = str(body.get("code") or getattr(error, "code", "")).lower()
    message = str(body.get("message", "")).lower()
    if getattr(error, "status_code", None) != 401:
        if getattr(error, "status_code", None) in (400, 403):
            reasons = {d.get("reason") for d in body.get("details") or [] if isinstance(d, dict)}
            if "API_KEY_INVALID" in reasons:
                return "expired" if "expired" in message else "invalid"
        return ""
    if ("key" in code and "expired" in code or
            re.search(r"\b(?:api[ _-]?)?key\b[^.!?\n]{0,100}\bexpired\b|\bexpired (?:api )?key\b", message)):
        return "expired"
    if code == "invalid_api_key" or "incorrect api key" in message:
        return "invalid"
    return "unauthorized"


def key_notice(directory, provider="openai"):
    if provider not in PROVIDERS:
        return ""
    try:
        status = (directory / (provider + "-key-status")).read_text(encoding="ascii")
        return PROVIDERS[provider].label + LABELS[status] if status in LABELS else ""
    except OSError:
        return ""


def save_status(directory, status, provider="openai"):
    path = directory / (provider + "-key-status")
    try:
        if status:
            temp = path.with_suffix(".tmp")
            temp.write_text(status, encoding="ascii")
            temp.replace(path)
        elif path.exists():
            path.unlink()
    except OSError:
        logging.warning("Could not update local %s authentication status", provider)


async def check_key(bot):
    provider = getattr(bot, "provider", "openai")
    try:
        if provider == "openai":
            await bot.ai.models.retrieve(bot.model, timeout=6)
        else:
            await bot.ai.request("GET", "models", timeout=6)
    except OpenAIError as error:
        status = key_failure(error)
        if status:
            save_status(bot.sessions.path.parent, status, provider)
        logging.warning("%s startup check: %s", provider, status or type(error).__name__)
    else:
        save_status(bot.sessions.path.parent, "", provider)
        logging.info("%s startup authentication succeeded", provider)
