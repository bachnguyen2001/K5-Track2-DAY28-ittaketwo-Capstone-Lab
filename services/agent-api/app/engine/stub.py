"""Agent giả lập (AGENT_MODE=stub): không gọi LLM, nhớ trong RAM.

Mục đích: frontend và bộ test khung chạy được trước khi có LiteLLM/MCP.
Mô phỏng đúng shape của hợp đồng: tool_calls, denied_tools, approval_required -> resume.
KHÔNG dùng để chấm: không có dữ liệu thật.
"""

from __future__ import annotations

import hashlib
import re
import uuid

from day28common.auth import TOOL_ROLES, Claims

from ..schemas import ChatResponse, Interrupt, ThreadInfo
from .base import thread_key

ACCOUNT_RE = re.compile(r"\bC-\d{4,}\b")
AMOUNT_RE = re.compile(r"(\d[\d.,]*)\s*(tỷ|triệu|VND|đ)?", re.IGNORECASE)


def _parse_amount(text: str) -> int | None:
    for num, unit in AMOUNT_RE.findall(text):
        digits = num.replace(".", "").replace(",", "")
        if not digits.isdigit() or len(digits) < 1:
            continue
        value = int(digits)
        unit = (unit or "").lower()
        if unit == "tỷ":
            value *= 1_000_000_000
        elif unit == "triệu":
            value *= 1_000_000
        if value >= 1_000_000:
            return value
    return None


class StubEngine:
    def __init__(self) -> None:
        self._threads: dict[str, list[dict]] = {}
        self._pending: dict[str, Interrupt] = {}

    async def startup(self) -> None: ...

    async def shutdown(self) -> None: ...

    def _allowed(self, claims: Claims, tool: str) -> bool:
        return claims.role in TOOL_ROLES[tool]

    async def chat(self, claims: Claims, thread_id: str, message: str) -> ChatResponse:
        key = thread_key(claims, thread_id)
        msgs = self._threads.setdefault(key, [])
        msgs.append({"role": "user", "content": message})

        account = ACCOUNT_RE.search(message)
        wants_request = "tạo yêu cầu" in message.lower() or "nâng hạn mức" in message.lower()
        amount = _parse_amount(message)

        if wants_request and account and amount:
            if not self._allowed(claims, "create_credit_request"):
                answer = "[stub] Bạn không có quyền tạo yêu cầu nâng hạn mức (create_credit_request bị từ chối)."
                return self._done(key, thread_id, answer, [], ["create_credit_request"])
            intr = Interrupt(
                action="create_credit_request",
                account_id=account.group(0),
                requested_vnd=amount,
                reason=message,
                message=f"Cần duyệt: nâng hạn mức {amount:,} VND cho {account.group(0)}",
            )
            self._pending[key] = intr
            msgs.append({"role": "assistant", "content": intr.message})
            return ChatResponse(
                thread_id=thread_id, status="approval_required", answer=intr.message,
                tool_calls=["create_credit_request"], interrupt=intr,
            )

        tools = ["read_crm"] if account else ["search_documents"]
        answer = (
            f"[stub] Đã nhận câu hỏi: «{message}». Agent thật (AGENT_MODE=langgraph) sẽ gọi "
            f"{', '.join(tools)} qua MCP và trả lời bằng dữ liệu thật."
        )
        return self._done(key, thread_id, answer, tools, [])

    async def resume(self, claims: Claims, thread_id: str, approve: bool) -> ChatResponse:
        key = thread_key(claims, thread_id)
        intr = self._pending.pop(key, None)
        if intr is None:
            return self._done(key, thread_id, "[stub] Không có yêu cầu nào đang chờ duyệt.", [], [])
        if not approve:
            return self._done(key, thread_id, "[stub] Người duyệt đã từ chối, không ghi gì vào ERP.", [], [])
        digest = hashlib.sha256(f"{key}|{intr.account_id}|{intr.requested_vnd}".encode()).hexdigest()
        fake_id = f"R-{int(digest[:12], 16) % 10**8}"
        answer = f"[stub] Đã duyệt. Yêu cầu {fake_id} ({intr.requested_vnd:,} VND cho {intr.account_id}) — submitted."
        return self._done(key, thread_id, answer, ["create_credit_request"], [])

    async def thread(self, claims: Claims, thread_id: str) -> ThreadInfo | None:
        key = thread_key(claims, thread_id)
        msgs = self._threads.get(key)
        if msgs is None:
            return None
        return ThreadInfo(thread_id=thread_id, messages=len(msgs), checkpoint_id=str(uuid.uuid5(uuid.NAMESPACE_URL, f"{key}:{len(msgs)}")), last=msgs[-4:])

    def _done(self, key: str, thread_id: str, answer: str, tools: list[str], denied: list[str]) -> ChatResponse:
        self._threads.setdefault(key, []).append({"role": "assistant", "content": answer})
        return ChatResponse(thread_id=thread_id, status="done", answer=answer, tool_calls=tools, denied_tools=denied)
