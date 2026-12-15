"""Gọi công cụ: MCP server (data/knowledge/actions), sandbox-runner, research-agent (A2A).

Dùng chung cho `/tools/call` (bộ test đối chiếu sự thật) và cho agent.
JWT của người dùng luôn được chuyển tiếp — MCP server tự kiểm lại.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

import httpx

from day28common.auth import Claims, Forbidden, require_tool

from .config import TOOL_SERVER, settings
from .metrics import TOOL_CALLS, TOOL_DENIED

INTERNAL_TOOLS = {"run_python", "ask_research_agent"}


def check_permission(claims: Claims, tool: str) -> None:
    """Lớp phân quyền thứ nhất (backend). KeyError -> tool lạ (404), Forbidden -> 403."""
    try:
        require_tool(claims, tool)
    except Forbidden:
        TOOL_DENIED.labels(tool, claims.role).inc()
        raise


async def call_tool(claims: Claims, tool: str, args: dict[str, Any]) -> Any:
    check_permission(claims, tool)
    try:
        if tool == "run_python":
            result = await run_python(args.get("code", ""))
        elif tool == "ask_research_agent":
            result = await ask_research_agent(args.get("question", ""))
        else:
            result = await call_mcp(TOOL_SERVER[tool], tool, args, claims.raw)
    except Exception:
        TOOL_CALLS.labels(tool, "error").inc()
        raise
    TOOL_CALLS.labels(tool, "ok").inc()
    return result


async def call_mcp(server: str, tool: str, args: dict[str, Any], user_jwt: str) -> Any:
    # Import muộn để unit test không cần SDK MCP.
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client

    url = settings.mcp_urls[server]
    headers = {"Authorization": f"Bearer {user_jwt}"}
    async with streamablehttp_client(url, headers=headers) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            res = await session.call_tool(tool, args)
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


async def run_python(code: str) -> dict[str, Any]:
    async with httpx.AsyncClient(timeout=30) as client:
        r = await client.post(
            f"{settings.sandbox_url}/run",
            json={"code": code},
            headers={"Authorization": f"Bearer {settings.sandbox_token}"},
        )
        r.raise_for_status()
        return r.json()


async def sandbox_probe() -> dict[str, Any]:
    async with httpx.AsyncClient(timeout=10) as client:
        r = await client.get(
            f"{settings.sandbox_url}/probe", headers={"Authorization": f"Bearer {settings.sandbox_token}"}
        )
        r.raise_for_status()
        return r.json()


async def ask_research_agent(question: str) -> dict[str, Any]:
    """Gửi tác vụ A2A (JSON-RPC `message/send`) tới research-agent, trả answer + sources."""
    payload = {
        "jsonrpc": "2.0",
        "id": str(uuid.uuid4()),
        "method": "message/send",
        "params": {
            "message": {
                "role": "user",
                "messageId": str(uuid.uuid4()),
                "parts": [{"kind": "text", "text": question}],
            }
        },
    }
    async with httpx.AsyncClient(timeout=90) as client:
        r = await client.post(
            f"{settings.research_url}/", json=payload, headers={"Authorization": f"Bearer {settings.a2a_token}"}
        )
        r.raise_for_status()
        body = r.json()
    if "error" in body:
        raise ToolError(body["error"].get("message", "A2A lỗi"))
    task = body["result"]
    out: dict[str, Any] = {"state": task["status"]["state"]}
    for art in task.get("artifacts", []):
        part = art["parts"][0]
        out[art["name"]] = part.get("text", part.get("data"))
    return out


class ToolError(RuntimeError):
    pass
