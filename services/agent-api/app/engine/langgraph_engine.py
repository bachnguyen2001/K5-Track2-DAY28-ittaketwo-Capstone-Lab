"""Agent thật (AGENT_MODE=langgraph) — KHUNG, cần hoàn thiện theo pseudocode/04-agent-hitl.md.

- Mô hình: alias `llm` qua LiteLLM (OpenAI-compatible), virtual key riêng của agent-api.
- Checkpoint hội thoại: Postgres db `agent` (restart vẫn nhớ).
- Duyệt người: create_credit_request bọc bằng `interrupt()`; /chat/resume gửi Command(resume=...).
- Tool bị cấm theo vai trò: thay bằng bản trả "TỪ CHỐI: ..." (mô hình biết lý do, không crash).

TODO(agent):
  [ ] lấy danh sách tool + docstring từ LiteLLM /mcp (langchain-mcp-adapters) thay vì khai báo tay bên dưới
  [ ] gắn Langfuse callback: trace "agent-chat", session_id = "<sub>:<thread_id>", span cho từng tool
  [ ] xử lý câu trả lời rỗng (nhắc mô hình tổng hợp 1 lần)
  [ ] hoàn thiện system prompt (prompts.py) và kiểm 10 case trong tests/ACCEPTANCE.md
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from day28common.auth import TOOL_ROLES, Claims

from .. import tools as T
from ..config import settings
from ..metrics import TOOL_DENIED
from ..prompts import SYSTEM_PROMPT
from ..schemas import ChatResponse, Interrupt, ThreadInfo
from .base import thread_key


class LangGraphEngine:
    def __init__(self) -> None:
        self._pool = None
        self._checkpointer = None
        self._model = None

    async def startup(self) -> None:
        from langchain_openai import ChatOpenAI
        from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
        from psycopg_pool import AsyncConnectionPool

        self._pool = AsyncConnectionPool(
            settings.agent_db_dsn, max_size=10, open=False, kwargs={"autocommit": True, "prepare_threshold": 0}
        )
        await self._pool.open()
        self._checkpointer = AsyncPostgresSaver(self._pool)
        await self._checkpointer.setup()
        self._model = ChatOpenAI(
            base_url=f"{settings.litellm_url}/v1",
            api_key=settings.litellm_key,
            model=settings.llm_alias,
            temperature=0,
            max_tokens=4096,  # đủ lớn: tránh content rỗng khi mô hình suy luận ẩn
        )

    async def shutdown(self) -> None:
        if self._pool is not None:
            await self._pool.close()

    # ------------------------------------------------------------------ tools
    def _build_tools(self, claims: Claims, key: str) -> list:
        from langchain_core.tools import StructuredTool
        from langgraph.types import interrupt

        def make(name: str, description: str, fn):
            if claims.role not in TOOL_ROLES[name]:
                async def denied(**_: Any) -> str:
                    TOOL_DENIED.labels(name, claims.role).inc()
                    return f"TỪ CHỐI: vai trò {claims.role} không được dùng {name}."
                return StructuredTool.from_function(coroutine=denied, name=name, description=description)
            return StructuredTool.from_function(coroutine=fn, name=name, description=description)

        async def mcp(name: str, **args: Any) -> str:
            try:
                return json.dumps(await T.call_tool(claims, name, args), ensure_ascii=False, default=str)
            except Exception as exc:  # báo lỗi thật cho mô hình, không bịa
                return f"LỖI CÔNG CỤ {name}: {exc}"

        async def read_crm(account_id: str | None = None, region: str | None = None,
                           segment: str | None = None, limit: int = 20) -> str:
            return await mcp("read_crm", **_clean(account_id=account_id, region=region, segment=segment, limit=limit))

        async def read_erp(account_id: str | None = None, kind: str = "orders",
                           status: str | None = None, limit: int = 20) -> str:
            return await mcp("read_erp", **_clean(account_id=account_id, kind=kind, status=status, limit=limit))

        async def query_gold(view: str = "account_facts", account_id: str | None = None) -> str:
            return await mcp("query_gold", **_clean(view=view, account_id=account_id))

        async def get_lineage(limit: int = 5) -> str:
            return await mcp("get_lineage", limit=limit)

        async def describe_dataset(name: str | None = None) -> str:
            return await mcp("describe_dataset", **_clean(name=name))

        async def search_documents(query: str, top_k: int = 4, category: str | None = None) -> str:
            return await mcp("search_documents", **_clean(query=query, top_k=top_k, category=category))

        async def get_document(doc_id: str) -> str:
            return await mcp("get_document", doc_id=doc_id)

        async def run_python(code: str) -> str:
            return await mcp("run_python", code=code)

        async def ask_research_agent(question: str) -> str:
            return await mcp("ask_research_agent", question=question)

        async def create_credit_request(account_id: str, requested_vnd: int, reason: str) -> str:
            # Kiểm tham số TRƯỚC khi hỏi người (pseudocode/04).
            if not account_id.startswith("C-") or not account_id[2:].isdigit():
                return "THAM SỐ KHÔNG HỢP LỆ: account_id phải dạng C-<số>"
            if requested_vnd <= 0 or requested_vnd > 5_000_000_000:
                return "THAM SỐ KHÔNG HỢP LỆ: 0 < requested_vnd <= 5.000.000.000"
            if not reason.strip():
                return "THAM SỐ KHÔNG HỢP LỆ: thiếu lý do"
            decision = interrupt({
                "action": "create_credit_request", "account_id": account_id, "requested_vnd": requested_vnd,
                "reason": reason, "message": f"Cần duyệt: nâng hạn mức {requested_vnd:,} VND cho {account_id}",
            })
            if not decision.get("approved"):
                return "Người duyệt đã từ chối, không ghi gì vào ERP."
            # Ổn định theo Ý ĐỊNH, không theo lần gọi -> gửi lại cùng yêu cầu ra cùng mã R-...
            idem = hashlib.sha256(f"{key}|{account_id}|{requested_vnd}|{reason}".encode()).hexdigest()[:40]
            return await mcp("create_credit_request", account_id=account_id, requested_vnd=requested_vnd,
                             reason=reason, idempotency_key=idem)

        return [
            make("describe_dataset", "Mô tả dataset có sẵn (CRM, ERP, Gold).", describe_dataset),
            make("read_crm", "Đọc khách hàng CRM: tên, vùng, phân khúc, hạn mức.", read_crm),
            make("read_erp", "Đọc ERP: đơn hàng (kind=orders) hoặc yêu cầu hạn mức (kind=credit_requests).", read_erp),
            make("query_gold", "Số liệu Gold đã công bố (account_facts|region_summary), kèm gold_version.", query_gold),
            make("get_lineage", "Lịch sử chạy pipeline (OpenLineage) để nêu nguồn/phiên bản dữ liệu.", get_lineage),
            make("search_documents", "Tìm tài liệu chính sách nội bộ theo ngữ nghĩa.", search_documents),
            make("get_document", "Lấy toàn văn tài liệu theo mã DOC-...", get_document),
            make("run_python", "Chạy Python trong sandbox không mạng để tính toán.", run_python),
            make("ask_research_agent", "Nhờ research agent (A2A) nghiên cứu chính sách. Không tạo hành động ghi.", ask_research_agent),
            make("create_credit_request",
                 "Tạo yêu cầu nâng hạn mức. CHỈ gọi khi người dùng nêu rõ C-xxxx, số tiền VND và lý do. Cần người duyệt.",
                 create_credit_request),
        ]

    # ------------------------------------------------------------------ run
    def _agent(self, claims: Claims, key: str):
        from langchain.agents import create_agent

        return create_agent(
            model=self._model,
            tools=self._build_tools(claims, key),
            system_prompt=SYSTEM_PROMPT,
            checkpointer=self._checkpointer,
        )

    async def _invoke(self, claims: Claims, thread_id: str, payload: Any) -> ChatResponse:
        key = thread_key(claims, thread_id)
        config = {"configurable": {"thread_id": key}}
        agent = self._agent(claims, key)
        before = len((await agent.aget_state(config)).values.get("messages", []))
        result = await agent.ainvoke(payload, config=config)
        messages = result.get("messages", [])[before:]

        tool_calls, denied = [], []
        for m in messages:
            for tc in getattr(m, "tool_calls", None) or []:
                tool_calls.append(tc["name"].split("-")[-1])  # tên ngắn
            if getattr(m, "type", "") == "tool" and str(m.content).startswith("TỪ CHỐI"):
                denied.append(m.name)

        interrupts = result.get("__interrupt__") or []
        if interrupts:
            intr = Interrupt(**interrupts[0].value)
            return ChatResponse(thread_id=thread_id, status="approval_required", answer=intr.message,
                                tool_calls=_uniq(tool_calls), denied_tools=_uniq(denied), interrupt=intr)
        answer = str(result["messages"][-1].content) if result.get("messages") else ""
        return ChatResponse(thread_id=thread_id, status="done", answer=answer,
                            tool_calls=_uniq(tool_calls), denied_tools=_uniq(denied))

    async def chat(self, claims: Claims, thread_id: str, message: str) -> ChatResponse:
        return await self._invoke(claims, thread_id, {"messages": [{"role": "user", "content": message}]})

    async def resume(self, claims: Claims, thread_id: str, approve: bool) -> ChatResponse:
        from langgraph.types import Command

        return await self._invoke(claims, thread_id, Command(resume={"approved": approve, "by": claims.sub}))

    async def thread(self, claims: Claims, thread_id: str) -> ThreadInfo | None:
        config = {"configurable": {"thread_id": thread_key(claims, thread_id)}}
        tup = await self._checkpointer.aget_tuple(config)
        if tup is None:
            return None
        msgs = tup.checkpoint["channel_values"].get("messages", [])
        last = [{"role": getattr(m, "type", "?"), "content": str(m.content)[:500]} for m in msgs[-4:]]
        return ThreadInfo(thread_id=thread_id, messages=len(msgs),
                          checkpoint_id=tup.config["configurable"].get("checkpoint_id"), last=last)


def _clean(**kw: Any) -> dict[str, Any]:
    return {k: v for k, v in kw.items() if v is not None}


def _uniq(items: list[str]) -> list[str]:
    return list(dict.fromkeys(items))
