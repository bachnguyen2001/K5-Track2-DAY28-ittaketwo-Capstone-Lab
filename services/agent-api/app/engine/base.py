from __future__ import annotations

from typing import Protocol

from day28common.auth import Claims

from ..schemas import ChatResponse, ThreadInfo


def thread_key(claims: Claims, thread_id: str) -> str:
    """Khóa thread nội bộ `<sub>:<thread_id>` — người này không đọc được thread người kia."""
    return f"{claims.sub}:{thread_id}"


class AgentEngine(Protocol):
    async def startup(self) -> None: ...

    async def shutdown(self) -> None: ...

    async def chat(self, claims: Claims, thread_id: str, message: str) -> ChatResponse: ...

    async def resume(self, claims: Claims, thread_id: str, approve: bool) -> ChatResponse: ...

    async def thread(self, claims: Claims, thread_id: str) -> ThreadInfo | None: ...
