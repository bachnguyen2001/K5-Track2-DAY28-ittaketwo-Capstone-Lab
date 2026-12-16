"""Gọi công cụ: MCP server (data/knowledge/actions), sandbox-runner, research-agent (A2A).

Dùng chung cho `/tools/call` (bộ test đối chiếu sự thật) và cho agent.
JWT của người dùng luôn được chuyển tiếp — MCP server tự kiểm lại (lớp phân quyền thứ hai).

MCP_TRANSPORT=litellm (mặc định trong compose): đi qua MỘT endpoint LiteLLM `/mcp/`, chọn server bằng
`x-mcp-servers`, JWT người dùng đi trong `x-mcp-<server>-authorization`. MCP_TRANSPORT=direct: gọi thẳng server.
"""

from __future__ import annotations

import json
import os
import time
import uuid
from contextlib import asynccontextmanager
from typing import Any

import httpx

from day28common.auth import Claims, Forbidden, require_tool

from .config import TOOL_SERVER, settings
from .metrics import TOOL_CALLS, TOOL_DENIED

MCP_TRANSPORT = os.environ.get("MCP_TRANSPORT", "direct")
INTERNAL_TOOLS = {"run_python", "ask_research_agent"}


class ToolError(RuntimeError):
    pass


def check_permission(claims: Claims, tool: str) -> None:
    """Lớp phân quyền thứ nhất (backend). KeyError -> tool lạ (404), Forbidden -> 403."""
    try:
        require_tool(claims, tool)
    except Forbidden:
        TOOL_DENIED.labels(tool, claims.role).inc()
        raise


async def call_tool(claims: Claims, tool: str, args: dict[str, Any], headers: dict[str, str] | None = None) -> Any:
    check_permission(claims, tool)
    try:
        if tool == "run_python":
            result = await run_python(str(args.get("code", "")))
        elif tool == "ask_research_agent":
            result = await ask_research_agent(str(args.get("question", "")))
        else:
            result = await call_mcp(TOOL_SERVER[tool], tool, args, claims.raw, headers)
    except Exception:
        TOOL_CALLS.labels(tool, "error").inc()
        raise
    TOOL_CALLS.labels(tool, "ok").inc()
    return result


# --------------------------------------------------------------------------- MCP
def _mcp_endpoint(server: str, user_jwt: str) -> tuple[str, dict[str, str], str]:
    """(url, headers, tiền tố tên tool)."""
    if MCP_TRANSPORT == "litellm":
        return (
            f"{settings.litellm_url}/mcp/",
            {
                "x-litellm-api-key": f"Bearer {settings.litellm_key}",
                "x-mcp-servers": server,
                f"x-mcp-{server}-authorization": f"Bearer {user_jwt}",
            },
            f"{server}-",
        )
    return settings.mcp_urls[server], {"Authorization": f"Bearer {user_jwt}"}, ""


@asynccontextmanager
async def mcp_session(server: str, user_jwt: str, extra_headers: dict[str, str] | None = None):
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client

    url, headers, prefix = _mcp_endpoint(server, user_jwt)
    async with streamablehttp_client(url, headers={**headers, **(extra_headers or {})}) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            yield session, prefix


def _short(name: str) -> str:
    """`data-read_crm` / `mcp_data-read_crm` -> `read_crm`."""
    return name.split("-", 1)[1] if "-" in name else name


async def call_mcp(server: str, tool: str, args: dict[str, Any], user_jwt: str,
                   headers: dict[str, str] | None = None) -> Any:
    async with mcp_session(server, user_jwt, headers) as (session, prefix):
        res = await session.call_tool(f"{prefix}{tool}", args)
    if res.isError:
        text = " ".join(getattr(c, "text", "") for c in res.content)
        raise ToolError(text or f"{tool} lỗi")
    if res.structuredContent is not None:
        return res.structuredContent.get("result", res.structuredContent)
    texts = [getattr(c, "text", "") for c in res.content]
    try:
        return json.loads(texts[0]) if len(texts) == 1 else texts
    except (json.JSONDecodeError, IndexError):
        return texts


_tool_cache: dict[str, tuple[float, list[dict[str, Any]]]] = {}
TOOL_CACHE_TTL = 300.0


async def list_tools(claims: Claims) -> list[dict[str, Any]]:
    """Danh sách tool MCP (tên ngắn, mô tả, inputSchema) — cache theo vai trò, TTL 5 phút."""
    hit = _tool_cache.get(claims.role)
    if hit and hit[0] > time.monotonic():
        return hit[1]
    tools: list[dict[str, Any]] = []
    for server in ("data", "knowledge", "actions"):
        async with mcp_session(server, claims.raw) as (session, _):
            listed = await session.list_tools()
        for t in listed.tools:
            tools.append({"name": _short(t.name), "description": t.description or "", "schema": t.inputSchema,
                          "server": server})
    _tool_cache[claims.role] = (time.monotonic() + TOOL_CACHE_TTL, tools)
    return tools


# --------------------------------------------------------------------------- sandbox / A2A
async def run_python(code: str) -> dict[str, Any]:
    async with httpx.AsyncClient(timeout=60) as client:
        r = await client.post(f"{settings.sandbox_url}/run", json={"code": code},
                              headers={"Authorization": f"Bearer {settings.sandbox_token}"})
        if r.status_code == 422:
            raise ToolError(f"code không hợp lệ: {r.text[:300]}")
        r.raise_for_status()
        return r.json()


async def sandbox_probe() -> dict[str, Any]:
    async with httpx.AsyncClient(timeout=10) as client:
        r = await client.get(f"{settings.sandbox_url}/probe",
                             headers={"Authorization": f"Bearer {settings.sandbox_token}"})
        r.raise_for_status()
        return r.json()


async def ask_research_agent(question: str) -> dict[str, Any]:
    """Gửi tác vụ A2A (JSON-RPC `message/send`) tới research-agent, trả answer + sources."""
    if not question.strip():
        raise ToolError("câu hỏi rỗng")
    payload = {
        "jsonrpc": "2.0",
        "id": str(uuid.uuid4()),
        "method": "message/send",
        "params": {"message": {"role": "user", "messageId": str(uuid.uuid4()), "kind": "message",
                               "parts": [{"kind": "text", "text": question}]}},
    }
    async with httpx.AsyncClient(timeout=120) as client:
        r = await client.post(f"{settings.research_url}/", json=payload,
                              headers={"Authorization": f"Bearer {settings.a2a_token}"})
        r.raise_for_status()
        body = r.json()
    if "error" in body:
        raise ToolError(body["error"].get("message", "A2A lỗi"))
    task = body["result"]
    out: dict[str, Any] = {"state": task["status"]["state"]}
    if out["state"] == "failed":
        msg = task["status"].get("message", {}).get("parts", [{}])[0].get("text", "")
        raise ToolError(f"research agent thất bại: {msg}")
    for art in task.get("artifacts", []):
        part = art["parts"][0]
        out[art["name"]] = part.get("text", part.get("data"))
    return out
