"""Share the last OpenAI authentication result with the local settings and tray."""
import logging
import re

from openai import OpenAIError


LABELS = {
    "expired": "OpenAI APIキーの有効期限が切れました",
    "invalid": "OpenAI APIキーが無効です（期限切れ・失効・入力誤りなど）",
    "unauthorized": "OpenAIの認証に失敗しました。接続設定を確認してください",
}


def key_failure(error):
    if getattr(error, "status_code", None) != 401:
        return ""
    body = getattr(error, "body", None)
    body = body.get("error", body) if isinstance(body, dict) else {}
    body = body if isinstance(body, dict) else {}
    code = str(body.get("code") or getattr(error, "code", "")).lower()
    message = str(body.get("message", "")).lower()
    if ("key" in code and "expired" in code or
            re.search(r"\b(?:api[ _-]?)?key\b[^.!?\n]{0,100}\bexpired\b|\bexpired (?:api )?key\b", message)):
        return "expired"
    if code == "invalid_api_key" or "incorrect api key" in message:
        return "invalid"
    return "unauthorized"


def key_notice(directory):
    try:
        return LABELS.get((directory / "openai-key-status").read_text(encoding="ascii"), "")
    except OSError:
        return ""


def save_status(directory, status):
    path = directory / "openai-key-status"
    try:
        if status:
            temp = path.with_suffix(".tmp")
            temp.write_text(status, encoding="ascii")
            temp.replace(path)
        elif path.exists():
            path.unlink()
    except OSError:
        logging.warning("Could not update local OpenAI authentication status")


async def check_key(bot):
    try:
        await bot.ai.models.retrieve(bot.model, timeout=6)
    except OpenAIError as error:
        status = key_failure(error)
        if status:
            save_status(bot.sessions.path.parent, status)
        logging.warning("OpenAI startup check: %s", status or type(error).__name__)
    else:
        save_status(bot.sessions.path.parent, "")
        logging.info("OpenAI startup authentication succeeded")
