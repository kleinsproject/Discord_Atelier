"""Discord error reactions and the matching guide in Settings."""
from enum import Enum

from openai import APIConnectionError, APITimeoutError

from atelier.key_status import key_failure

WARNING = "⚠️"


class Failure(Enum):
    DECISION = ("🤯", "返信するかの判定中に出力上限に達した")
    ANSWER = ("🗯️", "回答を作る途中で出力上限に達した")
    CONTEXT = ("📚", "履歴や資料がモデルの入力上限を超えた")
    BILLING = ("💸", "APIの残高不足、または支出上限に達した")
    RATE = ("⏳", "リクエスト頻度または利用回数の制限に達した")
    TIMEOUT = ("♾️", "時間内に応答が返らなかった")
    OFFLINE = ("🔌", "接続先に到達できなかった")
    KEY = ("🔑", "APIキーの認証に失敗した")
    MODEL = ("🔧", "モデルIDやモデルの対応機能を確認する必要がある")
    SERVICE = ("💀", "サービス側の障害・過負荷で処理できなかった")
    FORMAT = ("🧩", "モデルの応答が空、または形式を読み取れなかった")
    DENIED = ("🚫", "権限・入力条件・サービスの制約で受け付けられなかった")
    UNKNOWN = ("❓", "原因を特定できなかった")

    def __init__(self, emoji, label):
        self.emoji = emoji
        self.label = label


def classify(error, stage):
    body = getattr(error, "body", None)
    body = body if isinstance(body, dict) else {}
    code = str(getattr(error, "code", None) or body.get("type") or body.get("status") or "").lower()
    status = getattr(error, "status_code", None) or getattr(error, "status", None)
    if key_failure(error):
        return Failure.KEY
    if code == "max_output_tokens":
        return Failure.DECISION if stage == "decision" else Failure.ANSWER
    if code in {"context_length_exceeded", "prompt_too_long", "input_too_long"} or status == 413:
        return Failure.CONTEXT
    if status == 402 or code in {"credit_balance_exhausted", "insufficient_quota", "organization_usage_limit_exceeded",
                                 "organization_spend_limit_exceeded", "project_spend_limit_exceeded", "billing_error"}:
        return Failure.BILLING
    if isinstance(error, (TimeoutError, APITimeoutError)) or status in (408, 504) or code in {"timeout", "request_timeout"}:
        return Failure.TIMEOUT
    if isinstance(error, (APIConnectionError, ConnectionError)):
        return Failure.OFFLINE
    if status is not None and 500 <= status <= 599 or code == "server_error":
        return Failure.SERVICE
    headers = getattr(getattr(error, "response", None), "headers", {})
    if code in {"rate_limit_exceeded", "rate_limit_error", "local_limit"} or (
            status == 429 and ("retry-after" in headers or "retry-after-ms" in headers)):
        return Failure.RATE
    if code in {"model_not_found", "unsupported_parameter", "unsupported_value", "model_not_supported"} or (
            status == 404 and "model" in str(body.get("message", "")).lower()):
        return Failure.MODEL
    if status == 403 or isinstance(error, PermissionError) or code in {"content_filter", "refusal", "permission_denied", "invalid_input"}:
        return Failure.DENIED
    if code in {"format", "empty"}:
        return Failure.FORMAT
    return Failure.UNKNOWN
