"""agent-api (cổng 28101) — hợp đồng trong docs/API-SPEC.md."""

from __future__ import annotations

import time
import uuid
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware

from day28common.auth import Claims, Forbidden, issue_token
from day28common.web import add_health_and_metrics, jwt_claims

from . import tools as T
from .config import settings
from .engine import build_engine
from .metrics import CHAT_SECONDS, CHATS
from .schemas import (
    ChatRequest,
    ChatResponse,
    LoginRequest,
    LoginResponse,
    ResumeRequest,
    ThreadInfo,
    ToolCallRequest,
    ToolCallResponse,
)
from .users import authenticate

engine = build_engine(settings.agent_mode)


@asynccontextmanager
async def lifespan(_: FastAPI):
    await engine.startup()
    yield
    await engine.shutdown()


app = FastAPI(title="Day28 agent-api", version="0.1.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_methods=["GET", "POST"],
    allow_headers=["Authorization", "Content-Type"],
)
add_health_and_metrics(app)


@app.post("/auth/login", response_model=LoginResponse)
def login(body: LoginRequest) -> LoginResponse:
    role = authenticate(body.username, body.password)
    if role is None:
        raise HTTPException(status_code=401, detail="sai tên đăng nhập hoặc mật khẩu")
    return LoginResponse(access_token=issue_token(body.username, role, settings.token_ttl), role=role)


@app.post("/chat", response_model=ChatResponse, response_model_exclude_none=True)
async def chat(body: ChatRequest, claims: Claims = Depends(jwt_claims)) -> ChatResponse:
    thread_id = body.thread_id or uuid.uuid4().hex[:12]
    start = time.perf_counter()
    try:
        resp = await engine.chat(claims, thread_id, body.message)
    except Exception:
        CHATS.labels("error").inc()
        raise
    finally:
        CHAT_SECONDS.observe(time.perf_counter() - start)
    CHATS.labels(resp.status).inc()
    return resp


@app.post("/chat/resume", response_model=ChatResponse, response_model_exclude_none=True)
async def chat_resume(body: ResumeRequest, claims: Claims = Depends(jwt_claims)) -> ChatResponse:
    if claims.role not in ("analyst", "admin"):
        raise HTTPException(status_code=403, detail="chỉ analyst/admin được duyệt")
    start = time.perf_counter()
    try:
        resp = await engine.resume(claims, body.thread_id, body.approve)
    except Exception:
        CHATS.labels("error").inc()
        raise
    finally:
        CHAT_SECONDS.observe(time.perf_counter() - start)
    CHATS.labels(resp.status).inc()
    return resp


@app.get("/threads/{thread_id}", response_model=ThreadInfo)
async def get_thread(thread_id: str, claims: Claims = Depends(jwt_claims)) -> ThreadInfo:
    info = await engine.thread(claims, thread_id)
    if info is None:
        raise HTTPException(status_code=404, detail="không tìm thấy thread")
    return info


@app.post("/tools/call", response_model=ToolCallResponse)
async def tools_call(body: ToolCallRequest, claims: Claims = Depends(jwt_claims)) -> ToolCallResponse:
    try:
        result = await T.call_tool(claims, body.tool, body.args)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=f"tool lạ: {body.tool}") from exc
    except Forbidden as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except T.ToolError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return ToolCallResponse(tool=body.tool, result=result)


@app.get("/sandbox/probe")
async def sandbox_probe(_: Claims = Depends(jwt_claims)) -> dict:
    return await T.sandbox_probe()
