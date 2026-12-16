"""Engine LangGraph với mô hình giả theo kịch bản: HITL interrupt/resume, idempotency, tool bị từ chối."""
import asyncio
from typing import Any

import pytest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langgraph.checkpoint.memory import InMemorySaver

from app import tools as T
from app.engine import langgraph_engine as E
from day28common.auth import issue_token, verify_token


class ScriptedModel(BaseChatModel):
    script: list = []

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools, **kw):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kw):
        return ChatResult(generations=[ChatGeneration(message=self.script.pop(0))])


SPECS = [{"name": n, "description": f"tool {n}", "schema": {"type": "object", "properties": {}}, "server": "x"}
         for n in ("read_crm", "read_erp", "query_gold", "get_lineage", "describe_dataset",
                   "search_documents", "get_document", "create_credit_request")]


@pytest.fixture
def engine(monkeypatch):
    calls: list = []

    async def fake_list(claims):
        return SPECS

    async def fake_call(claims, name, args, headers=None):
        T.check_permission(claims, name)
        calls.append((name, args))
        return {"request_id": "R-1", "status": "submitted"} if name == "create_credit_request" else {"ok": True}

    monkeypatch.setattr(T, "list_tools", fake_list)
    monkeypatch.setattr(T, "call_tool", fake_call)
    eng = E.LangGraphEngine()
    eng._checkpointer = InMemorySaver()
    model = ScriptedModel()
    monkeypatch.setattr(eng, "_model", lambda c, k: model)
    return eng, model, calls


def tc(name, args, i="1"):
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": f"call_{name}_{i}"}])


def test_hitl_and_idempotency(engine):
    eng, model, calls = engine
    analyst = verify_token(issue_token("analyst", "analyst"))
    args = {"account_id": "C-1001", "requested_vnd": 200_000_000, "reason": "mở rộng"}
    model.script = [tc("create_credit_request", args), AIMessage(content="Đã tạo R-1")]
    r = asyncio.run(eng.chat(analyst, "t1", "tạo yêu cầu"))
    assert r.status == "approval_required" and r.interrupt.requested_vnd == 200_000_000
    assert calls == []  # chưa ghi gì trước khi duyệt
    r = asyncio.run(eng.resume(analyst, "t1", True))
    assert r.status == "done" and "create_credit_request" in r.tool_calls
    key1 = calls[0][1]["idempotency_key"]

    # gửi lại cùng yêu cầu (lý do diễn đạt khác) -> cùng idempotency_key
    model.script = [tc("create_credit_request", {**args, "reason": "Mở rộng kinh doanh"}, "2"), AIMessage(content="ok")]
    asyncio.run(eng.chat(analyst, "t1", "gửi lại"))
    asyncio.run(eng.resume(analyst, "t1", True))
    assert calls[1][1]["idempotency_key"] == key1

    # từ chối -> không ghi
    model.script = [tc("create_credit_request", args, "3"), AIMessage(content="đã hủy")]
    asyncio.run(eng.chat(analyst, "t2", "tạo"))
    r = asyncio.run(eng.resume(analyst, "t2", False))
    assert len(calls) == 2 and r.status == "done"
    # resume khi không có gì chờ
    assert "Không có" in asyncio.run(eng.resume(analyst, "t2", True)).answer


def test_viewer_denied(engine):
    eng, model, calls = engine
    viewer = verify_token(issue_token("viewer", "viewer"))
    model.script = [tc("read_erp", {"account_id": "C-1"}), tc("read_crm", {"account_id": "C-1"}, "2"),
                    AIMessage(content="Bạn không có quyền xem đơn hàng.")]
    r = asyncio.run(eng.chat(viewer, "v1", "đơn hàng C-1"))
    assert r.denied_tools == ["read_erp"] and r.tool_calls == ["read_erp", "read_crm"]
    assert [c[0] for c in calls] == ["read_crm"]
    info = asyncio.run(eng.thread(viewer, "v1"))
    assert info.messages >= 5


def test_empty_answer_retry(engine):
    eng, model, calls = engine
    a = verify_token(issue_token("analyst", "analyst"))
    model.script = [AIMessage(content=""), AIMessage(content="Câu trả lời")]
    assert asyncio.run(eng.chat(a, "e1", "hỏi")).answer == "Câu trả lời"
