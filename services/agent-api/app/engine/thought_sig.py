"""Giữ thought signature của Gemini qua LiteLLM khi dùng ChatOpenAI.

Gemini 2.5+ bắt buộc gửi lại `thought_signature` của mỗi function call ở lượt sau, nếu thiếu thì trả 400.
LiteLLM (v1.111) trả chữ ký theo hai cách: nhúng vào `tool_calls[].id` (`call_<n>__thought__<sig>`) và trong
`tool_calls[].provider_specific_fields`. Nhưng khi nhận request, nó chỉ đọc `provider_specific_fields`,
mà ChatOpenAI không giữ trường này. Vì vậy ta chép chữ ký từ id sang trường đó trước khi gửi.
Không có `__thought__` trong id (Anthropic, OpenAI...) thì payload giữ nguyên.
"""

from __future__ import annotations

from typing import Any

MARK = "__thought__"


def restore_thought_signatures(payload: dict[str, Any]) -> dict[str, Any]:
    for msg in payload.get("messages") or []:
        if not isinstance(msg, dict):
            continue
        for tc in msg.get("tool_calls") or []:
            tc_id = tc.get("id") or ""
            if MARK in tc_id:
                psf = dict(tc.get("provider_specific_fields") or {})
                psf.setdefault("thought_signature", tc_id.split(MARK, 1)[1])
                tc["provider_specific_fields"] = psf
    return payload


def chat_model_class():
    """ChatOpenAI có thêm bước restore_thought_signatures (import lười để unit test không cần langchain)."""
    from langchain_openai import ChatOpenAI

    class LiteLLMChat(ChatOpenAI):
        def _get_request_payload(self, input_, *, stop=None, **kwargs):  # type: ignore[override]
            return restore_thought_signatures(super()._get_request_payload(input_, stop=stop, **kwargs))

    return LiteLLMChat
