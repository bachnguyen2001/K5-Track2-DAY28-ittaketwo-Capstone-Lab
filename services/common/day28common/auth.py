"""JWT dùng chung cho mọi service (docs/API-SPEC.md, pseudocode/03-auth-mcp.md).

Backend VÀ từng MCP server đều gọi `verify_token` — không service nào tin service khác.
"""

from __future__ import annotations

import hmac
import os
import time
from dataclasses import dataclass

import jwt

ISSUER = "vin-day28"
ALGORITHM = "HS256"

ROLES = ("viewer", "analyst", "admin", "research")
# Thứ bậc cho lọc tài liệu theo min_role (viewer < analyst < admin). `research` chỉ thấy tài liệu viewer.
ROLE_RANK = {"viewer": 0, "research": 0, "analyst": 1, "admin": 2}
DOC_ROLES = ("viewer", "analyst", "admin")

# Ma trận quyền công cụ — nguồn sự thật duy nhất, backend và MCP cùng import.
TOOL_ROLES: dict[str, frozenset[str]] = {
    "describe_dataset": frozenset({"viewer", "analyst", "admin", "research"}),
    "read_crm": frozenset({"viewer", "analyst", "admin"}),
    "read_erp": frozenset({"analyst", "admin"}),
    "query_gold": frozenset({"viewer", "analyst", "admin"}),
    "get_lineage": frozenset({"viewer", "analyst", "admin"}),
    "search_documents": frozenset({"viewer", "analyst", "admin", "research"}),
    "get_document": frozenset({"viewer", "analyst", "admin", "research"}),
    "create_credit_request": frozenset({"analyst", "admin"}),
    "run_python": frozenset({"viewer", "analyst", "admin"}),
    "ask_research_agent": frozenset({"analyst", "admin"}),
}


class AuthError(Exception):
    """Token thiếu/sai -> 401."""


class Forbidden(Exception):
    """Token hợp lệ nhưng vai trò không đủ quyền -> 403."""


@dataclass(frozen=True)
class Claims:
    sub: str
    role: str
    exp: int
    iat: int
    raw: str  # token gốc, để chuyển tiếp xuống MCP


def _secret() -> str:
    secret = os.environ.get("JWT_SECRET", "")
    if len(secret) < 24:
        raise RuntimeError("JWT_SECRET chưa đặt hoặc ngắn hơn 24 ký tự")
    return secret


def issue_token(sub: str, role: str, ttl_seconds: int = 3600) -> str:
    if role not in ROLES:
        raise ValueError(f"vai trò không hợp lệ: {role}")
    now = int(time.time())
    payload = {"iss": ISSUER, "sub": sub, "role": role, "iat": now, "exp": now + ttl_seconds}
    return jwt.encode(payload, _secret(), algorithm=ALGORITHM)


def verify_token(token: str) -> Claims:
    try:
        payload = jwt.decode(
            token,
            _secret(),
            algorithms=[ALGORITHM],  # cố định, không nhận "none"
            issuer=ISSUER,
            options={"require": ["exp", "sub", "role", "iat", "iss"]},
        )
    except jwt.PyJWTError as exc:
        raise AuthError(f"token không hợp lệ: {exc}") from exc
    role = payload.get("role")
    if role not in ROLES:
        raise Forbidden(f"vai trò không được biết: {role}")
    return Claims(sub=str(payload["sub"]), role=role, exp=payload["exp"], iat=payload["iat"], raw=token)


def bearer_from_header(header: str | None) -> str:
    if not header or not header.lower().startswith("bearer "):
        raise AuthError("thiếu Authorization: Bearer <token>")
    return header.split(" ", 1)[1].strip()


def require_tool(claims: Claims, tool: str) -> None:
    allowed = TOOL_ROLES.get(tool)
    if allowed is None:
        raise KeyError(tool)
    if claims.role not in allowed:
        raise Forbidden(f"vai trò {claims.role} không được dùng {tool}")


def allowed_doc_roles(role: str) -> list[str]:
    """Các giá trị min_role mà vai trò này được thấy — dùng trong filter Qdrant."""
    rank = ROLE_RANK[role]
    return [r for r in DOC_ROLES if ROLE_RANK[r] <= rank]


def check_static_token(header: str | None, env_name: str) -> None:
    """Bearer tĩnh cho service nội bộ (PIPELINE_TOKEN, SANDBOX_TOKEN, A2A_TOKEN), so sánh hằng thời gian."""
    expected = os.environ.get(env_name, "")
    if not expected:
        raise RuntimeError(f"{env_name} chưa đặt")
    got = bearer_from_header(header)
    if not hmac.compare_digest(got.encode(), expected.encode()):
        raise AuthError("token sai")
