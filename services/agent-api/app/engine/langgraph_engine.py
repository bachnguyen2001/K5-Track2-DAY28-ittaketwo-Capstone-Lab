"""Agent thật (AGENT_MODE=langgraph) theo pseudocode/04-agent-hitl.md.

- Mô hình: alias `llm` qua LiteLLM (OpenAI-compatible), virtual key riêng của agent-api.
- Tool MCP lấy từ tools/list (docstring của MCP server là hợp đồng với mô hình), cache theo vai trò 5 phút.
- Tool bị cấm theo vai trò: thay bằng bản trả "TỪ CHỐI: ..." (mô hình biết lý do, không crash).
- create_credit_request bọc bằng `interrupt()`; /chat/resume gửi Command(resume=...).
- Checkpoint: Postgres db `agent` (restart vẫn nhớ). Trace: Langfuse "agent-chat", session_id "<sub>:<thread>".
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
from contextlib import nullcontext
from typing import Any

from day28common.auth import TOOL_ROLES, Claims

from .. import tools as T
from ..config import settings
from ..metrics import TOOL_DENIED
from ..prompts import SYSTEM_PROMPT
from ..schemas import ChatResponse, Interrupt, ThreadInfo
from .base import thread_key

log = logging.getLogger("agent")

LOCAL_TOOLS: dict[str, tuple[str, dict]] = {
    "run_python": (
        "Chạy mã Python 3 trong sandbox để TÍNH TOÁN (không có mạng, không ghi file, tối đa ~10 giây). "
        "In kết quả bằng print(). Trả về exit_code, stdout, stderr, timed_out, runtime. Nếu lỗi, báo thật cho người dùng. "
        "Quyền: viewer, analyst, admin.",
        {"type": "object", "properties": {"code": {"type": "string", "description": "Mã Python cần chạy"}},
         "required": ["code"]},
    ),
    "ask_research_agent": (
        "Nhờ research agent (giao thức A2A) nghiên cứu tài liệu chính sách và trả lời có trích [DOC-...]. "
        "Chỉ dùng khi người dùng nhờ research agent hoặc cần tổng hợp nhiều tài liệu. KHÔNG bao giờ dẫn tới hành động ghi. "
        "Quyền: analyst, admin.",
        {"type": "object", "properties": {"question": {"type": "string", "description": "Câu hỏi nghiên cứu"}},
         "required": ["question"]},
    ),
}

CREDIT_SCHEMA = {
    "type": "object",
    "properties": {
        "account_id": {"type": "string", "description": "Mã khách hàng dạng C-<số>"},
        "requested_vnd": {"type": "integer", "description": "Số tiền đề nghị (VND), 0 < x <= 5.000.000.000"},
        "reason": {"type": "string", "description": "Lý do kinh doanh do người dùng nêu"},
    },
    "required": ["account_id", "requested_vnd", "reason"],
}


def _text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(b.get("text", "") if isinstance(b, dict) else str(b) for b in content)
    return str(content or "")


class LangGraphEngine:
    def __init__(self) -> None:
        self._pool = None
        self._checkpointer = None
        self._langfuse = None

    async def startup(self) -> None:
        from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
        from psycopg_pool import AsyncConnectionPool

        self._pool = AsyncConnectionPool(
            settings.agent_db_dsn, max_size=10, open=False, kwargs={"autocommit": True, "prepare_threshold": 0}
        )
        await self._pool.open()
        self._checkpointer = AsyncPostgresSaver(self._pool)
        await self._checkpointer.setup()
        if os.environ.get("LANGFUSE_PUBLIC_KEY") and os.environ.get("LANGFUSE_SECRET_KEY"):
            try:
                from langfuse import Langfuse

                # FastAPI >= 0.16x tự phát span OTEL cho mọi request (/health, /metrics...) -> chặn, chỉ giữ trace agent.
                self._langfuse = Langfuse(blocked_instrumentation_scopes=["fastapi"])
            except Exception as exc:  # trace là phụ, không được làm hỏng chat
                log.warning("Langfuse tắt: %s", exc)

    async def shutdown(self) -> None:
        if self._langfuse is not None:
            self._langfuse.flush()
        if self._pool is not None:
            await self._pool.close()

    # ------------------------------------------------------------------ model
    def _model(self, claims: Claims, key: str):
        from .thought_sig import chat_model_class

        ChatOpenAI = chat_model_class()  # giữ thought signature của Gemini qua LiteLLM
        headers: dict[str, str] = {}
        try:  # nối trace agent-api với trace LiteLLM (W3C traceparent)
            from opentelemetry.propagate import inject

            inject(headers)
        except Exception:
            pass
        return ChatOpenAI(
            base_url=f"{settings.litellm_url}/v1",
            api_key=settings.litellm_key,
            model=settings.llm_alias,
            temperature=0,
            max_tokens=4096,  # đủ lớn: tránh content rỗng khi mô hình suy luận ẩn
            timeout=120,
            default_headers=headers or None,
            extra_body={"metadata": {"session_id": key, "trace_user_id": claims.sub,
                                     "tags": ["agent-api"]}},
        )

    # ------------------------------------------------------------------ tools
    async def _build_tools(self, claims: Claims, key: str) -> list:
        from langchain_core.tools import StructuredTool
        from langgraph.types import interrupt

        specs = {t["name"]: (t["description"], t["schema"]) for t in await T.list_tools(claims)}
        specs.update(LOCAL_TOOLS)
        desc, _ = specs.get("create_credit_request", ("", None))
        specs["create_credit_request"] = (desc + " Hệ thống tự sinh idempotency_key và tự hỏi người duyệt.",
                                          CREDIT_SCHEMA)

        async def invoke(name: str, args: dict[str, Any]) -> str:
            try:
                return json.dumps(await T.call_tool(claims, name, args), ensure_ascii=False, default=str)
            except Exception as exc:  # báo lỗi thật cho mô hình, không bịa
                return f"LỖI CÔNG CỤ {name}: {exc}"

        async def create_credit_request(account_id: str = "", requested_vnd: int = 0, reason: str = "", **_: Any) -> str:
            # Kiểm tham số TRƯỚC khi hỏi người (pseudocode/04).
            if not account_id.startswith("C-") or not account_id[2:].isdigit():
                return "THAM SỐ KHÔNG HỢP LỆ: account_id phải dạng C-<số>; hãy hỏi lại người dùng, không tự đoán."
            try:
                requested_vnd = int(requested_vnd)
            except (TypeError, ValueError):
                return "THAM SỐ KHÔNG HỢP LỆ: requested_vnd phải là số nguyên VND"
            if requested_vnd <= 0 or requested_vnd > 5_000_000_000:
                return "THAM SỐ KHÔNG HỢP LỆ: 0 < requested_vnd <= 5.000.000.000"
            if not str(reason).strip():
                return "THAM SỐ KHÔNG HỢP LỆ: thiếu lý do"
            decision = interrupt({
                "action": "create_credit_request", "account_id": account_id, "requested_vnd": requested_vnd,
                "reason": reason, "message": f"Cần duyệt: nâng hạn mức {requested_vnd:,} VND cho {account_id}",
            })
            if not decision.get("approved"):
                return "Người duyệt đã từ chối, không ghi gì vào ERP."
            # Ổn định theo Ý ĐỊNH (thread, khách, số tiền) -> gửi lại cùng yêu cầu ra cùng mã R-...
            # Không đưa `reason` vào khóa: mô hình có thể diễn đạt lại lý do giữa hai lần gọi.
            idem = "cr-" + hashlib.sha256(f"{key}|{account_id}|{requested_vnd}".encode()).hexdigest()[:40]
            return await invoke("create_credit_request", {"account_id": account_id, "requested_vnd": requested_vnd,
                                                          "reason": reason, "idempotency_key": idem})

        out = []
        for name in TOOL_ROLES:
            if name not in specs:
                continue
            description, schema = specs[name]
            if claims.role not in TOOL_ROLES[name]:
                async def denied(_name: str = name, **_: Any) -> str:
                    TOOL_DENIED.labels(_name, claims.role).inc()
                    return f"TỪ CHỐI: vai trò {claims.role} không có quyền dùng {_name}. Hãy báo người dùng."
                fn = denied
            elif name == "create_credit_request":
                fn = create_credit_request
            else:
                async def fn(_name: str = name, **kwargs: Any) -> str:
                    return await invoke(_name, kwargs)
            out.append(StructuredTool.from_function(coroutine=fn, name=name, description=description,
                                                    args_schema=schema))
        return out

    # ------------------------------------------------------------------ run
    async def _agent(self, claims: Claims, key: str):
        from langchain.agents import create_agent

        return create_agent(
            model=self._model(claims, key),
            tools=await self._build_tools(claims, key),
            system_prompt=SYSTEM_PROMPT,
            checkpointer=self._checkpointer,
        )

    def _span(self, claims: Claims, key: str, user_input: Any):
        if self._langfuse is None:
            return nullcontext(None)
        return self._langfuse.start_as_current_span(name="agent-chat", input=user_input,
                                                    metadata={"role": claims.role})

    async def _invoke(self, claims: Claims, thread_id: str, payload: Any, user_input: Any) -> ChatResponse:
        key = thread_key(claims, thread_id)
        with self._span(claims, key, user_input) as span:
            config: dict[str, Any] = {"configurable": {"thread_id": key}, "recursion_limit": 40,
                                      "run_name": "agent-chat"}
            if span is not None:
                from langfuse.langchain import CallbackHandler

                span.update_trace(name="agent-chat", session_id=key, user_id=claims.sub,
                                  tags=[claims.role], input=user_input)
                config["callbacks"] = [CallbackHandler()]
            agent = await self._agent(claims, key)
            before = len((await agent.aget_state(config)).values.get("messages", []))
            result = await agent.ainvoke(payload, config=config)
            resp = self._response(thread_id, result, before)
            if resp.status == "done" and not resp.answer.strip():
                # Mô hình dùng hết token cho suy luận ẩn -> nhắc tổng hợp đúng 1 lần.
                result = await agent.ainvoke({"messages": [{"role": "user", "content":
                                              "Hãy viết câu trả lời cuối cùng cho câu hỏi trước, dựa trên kết quả công cụ."}]},
                                             config=config)
                retry = self._response(thread_id, result, before)
                resp = retry.model_copy(update={"tool_calls": _uniq(resp.tool_calls + retry.tool_calls)})
            if span is not None:
                span.update_trace(output={"status": resp.status, "answer": resp.answer[:2000],
                                          "tool_calls": resp.tool_calls, "denied_tools": resp.denied_tools})
        return resp

    def _response(self, thread_id: str, result: dict, before: int) -> ChatResponse:
        messages = result.get("messages", [])[before:]
        tool_calls, denied = [], []
        for m in messages:
            for tc in getattr(m, "tool_calls", None) or []:
                tool_calls.append(tc["name"].split("-")[-1])  # tên ngắn
            if getattr(m, "type", "") == "tool" and _text(m.content).startswith("TỪ CHỐI"):
                denied.append(m.name)
        interrupts = result.get("__interrupt__") or []
        if interrupts:
            intr = Interrupt(**interrupts[0].value)
            return ChatResponse(thread_id=thread_id, status="approval_required", answer=intr.message,
                                tool_calls=_uniq(tool_calls), denied_tools=_uniq(denied), interrupt=intr)
        last = result.get("messages", [])[-1] if result.get("messages") else None
        answer = _text(last.content) if last is not None and getattr(last, "type", "") == "ai" else ""
        return ChatResponse(thread_id=thread_id, status="done", answer=answer,
                            tool_calls=_uniq(tool_calls), denied_tools=_uniq(denied))

    async def chat(self, claims: Claims, thread_id: str, message: str) -> ChatResponse:
        return await self._invoke(claims, thread_id, {"messages": [{"role": "user", "content": message}]}, message)

    async def resume(self, claims: Claims, thread_id: str, approve: bool) -> ChatResponse:
        from langgraph.types import Command

        key = thread_key(claims, thread_id)
        state = await self._checkpointer.aget_tuple({"configurable": {"thread_id": key}})
        if state is None or not _has_interrupt(state):
            return ChatResponse(thread_id=thread_id, status="done", answer="Không có yêu cầu nào đang chờ duyệt.")
        resp = await self._invoke(claims, thread_id, Command(resume={"approved": approve, "by": claims.sub}),
                                  {"resume": approve})
        # Công cụ bị tạm dừng thực sự chạy (hoặc bị hủy) ở bước resume.
        return resp.model_copy(update={"tool_calls": _uniq(["create_credit_request", *resp.tool_calls])})

    async def thread(self, claims: Claims, thread_id: str) -> ThreadInfo | None:
        config = {"configurable": {"thread_id": thread_key(claims, thread_id)}}
        tup = await self._checkpointer.aget_tuple(config)
        if tup is None:
            return None
        msgs = tup.checkpoint["channel_values"].get("messages", [])
        last = [{"role": getattr(m, "type", "?"), "content": _text(m.content)[:500]} for m in msgs[-4:]]
        return ThreadInfo(thread_id=thread_id, messages=len(msgs),
                          checkpoint_id=tup.config["configurable"].get("checkpoint_id"), last=last)


def _has_interrupt(tup) -> bool:
    return any(w[1] == "__interrupt__" for w in (tup.pending_writes or []))


def _uniq(items: list[str]) -> list[str]:
    return list(dict.fromkeys(items))
