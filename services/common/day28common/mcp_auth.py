"""Xác thực trong MCP server: đọc JWT từ header của request MCP (không từ tham số tool)."""

from __future__ import annotations

from mcp.server.fastmcp import Context
from prometheus_client import Counter

from .auth import Claims, Forbidden, bearer_from_header, require_tool, verify_token

MCP_CALLS = Counter("day28_mcp_tool_calls_total", "Số lần gọi tool MCP", ["server", "tool", "outcome"])
MCP_DENIED = Counter("day28_mcp_tool_denied_total", "Tool MCP bị từ chối", ["server", "tool", "role"])


def authorize(ctx: Context, server: str, tool: str) -> Claims:
    """Verify JWT và kiểm quyền tool. Ném Forbidden -> FastMCP trả lỗi tool cho client."""
    request = ctx.request_context.request
    headers = request.headers if request is not None else {}
    # LiteLLM chuyển tiếp JWT qua `x-mcp-<server>-authorization`; gọi trực tiếp dùng `Authorization`.
    header = headers.get(f"x-mcp-{server}-authorization") or headers.get("authorization")
    claims = verify_token(bearer_from_header(header))
    try:
        require_tool(claims, tool)
    except Forbidden:
        MCP_DENIED.labels(server, tool, claims.role).inc()
        MCP_CALLS.labels(server, tool, "denied").inc()
        raise
    MCP_CALLS.labels(server, tool, "ok").inc()
    return claims
