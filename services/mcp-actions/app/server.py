"""mcp-actions (28114): hành động GHI có kiểm soát — tạo yêu cầu nâng hạn mức, idempotent.

Vai trò DB `agent_app` chỉ có INSERT trên erp.credit_requests.
"""

from __future__ import annotations

import hashlib
import os
import re

import psycopg
from mcp.server.fastmcp import Context, FastMCP
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from day28common.mcp_auth import authorize

SERVER = "actions"
DB_DSN = os.environ.get("APP_DB_DSN", "")
MAX_VND = 5_000_000_000
ACCOUNT_RE = re.compile(r"^C-\d+$")

mcp = FastMCP("mcp-actions", host="0.0.0.0", port=8000, stateless_http=True)


def request_id_from_key(key: str) -> str:
    """id `R-<số>` suy ra từ idempotency_key -> cùng key luôn ra cùng mã."""
    return f"R-{int(hashlib.sha256(key.encode()).hexdigest()[:12], 16) % 10**9}"


@mcp.tool()
def create_credit_request(ctx: Context, account_id: str, requested_vnd: int, reason: str,
                          idempotency_key: str) -> dict:
    """Tạo yêu cầu nâng hạn mức tín dụng (status=submitted) trong ERP. Idempotent theo idempotency_key:
    gọi lại cùng key trả cùng request_id, không tạo dòng mới.
    Tham số: account_id (C-<số>, phải tồn tại), 0 < requested_vnd <= 5.000.000.000, reason không rỗng,
    idempotency_key 8–80 ký tự. Quyền: analyst, admin. Chỉ gọi SAU khi người có quyền đã duyệt."""
    authorize(ctx, SERVER, "create_credit_request")
    if not ACCOUNT_RE.match(account_id):
        raise ValueError("account_id phải dạng C-<số>")
    if not (0 < int(requested_vnd) <= MAX_VND):
        raise ValueError("requested_vnd phải trong (0, 5.000.000.000]")
    if not reason.strip():
        raise ValueError("reason rỗng")
    if not (8 <= len(idempotency_key) <= 80):
        raise ValueError("idempotency_key phải 8–80 ký tự")

    rid = request_id_from_key(idempotency_key)
    with psycopg.connect(DB_DSN) as conn:
        exists = conn.execute("SELECT 1 FROM crm.accounts WHERE id = %s", [account_id]).fetchone()
        if not exists:
            raise ValueError(f"không có khách {account_id}")
        cur = conn.execute(
            """INSERT INTO erp.credit_requests (id, account_id, requested_vnd, reason, status, idempotency_key, updated_at)
               VALUES (%s, %s, %s, %s, 'submitted', %s, now())
               ON CONFLICT (idempotency_key) DO NOTHING""",
            [rid, account_id, int(requested_vnd), reason.strip(), idempotency_key],
        )
        created = cur.rowcount == 1
        row = conn.execute(
            "SELECT id, status FROM erp.credit_requests WHERE idempotency_key = %s", [idempotency_key]
        ).fetchone()
    return {"request_id": row[0], "status": row[1], "created": created, "idempotent_replay": not created}


@mcp.custom_route("/health", methods=["GET"])
async def health(_: Request) -> JSONResponse:
    return JSONResponse({"status": "ok"})


@mcp.custom_route("/metrics", methods=["GET"])
async def metrics(_: Request) -> Response:
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


if __name__ == "__main__":
    mcp.run(transport="streamable-http")
