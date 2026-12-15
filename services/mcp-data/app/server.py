"""mcp-data (28112): công cụ CHỈ ĐỌC trên CRM/ERP (Postgres) và Gold (qua API pipeline).

Docstring mỗi tool là hợp đồng với mô hình: khi nào dùng, tham số, quyền.
TODO(gateway): kiểm thử với bộ test, thêm validate chặt hơn nếu cần.
"""

from __future__ import annotations

import os
from typing import Any

import httpx
import psycopg
from mcp.server.fastmcp import Context, FastMCP
from psycopg.rows import dict_row
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from day28common.mcp_auth import authorize

SERVER = "data"
DB_DSN = os.environ.get("APP_DB_DSN", "")  # vai trò agent_app: chỉ đọc CRM/ERP/serving
PIPELINE_URL = os.environ.get("PIPELINE_URL", "http://pipeline:8000")
PIPELINE_TOKEN = os.environ.get("PIPELINE_TOKEN", "")
MAX_LIMIT = 100

mcp = FastMCP("mcp-data", host="0.0.0.0", port=8000, stateless_http=True)

DATASETS = {
    "crm.accounts": "Khách hàng: id (C-...), display_name, region, segment(sme|mid|enterprise), status, credit_vnd.",
    "erp.orders": "Đơn hàng: id (O-...), account_id, amount_vnd, status(draft|confirmed|paid).",
    "erp.credit_requests": "Yêu cầu nâng hạn mức: id (R-...), account_id, requested_vnd, reason, status.",
    "gold.account_facts": "Mỗi khách: hạn mức, số đơn xác nhận, tổng giá trị xác nhận, số yêu cầu mở; có gold_version.",
    "gold.region_summary": "Tổng hợp theo vùng; có gold_version.",
}


def _query(sql: str, params: list[Any]) -> list[dict]:
    with psycopg.connect(DB_DSN, row_factory=dict_row) as conn:
        return conn.execute(sql, params).fetchall()


def _pipeline(path: str, params: dict | None = None) -> Any:
    r = httpx.get(f"{PIPELINE_URL}{path}", params=params, timeout=15,
                  headers={"Authorization": f"Bearer {PIPELINE_TOKEN}"})
    r.raise_for_status()
    return r.json()


def _limit(n: int | None) -> int:
    return max(1, min(int(n or 20), MAX_LIMIT))


@mcp.tool()
def describe_dataset(ctx: Context, name: str | None = None) -> dict:
    """Mô tả các dataset có thể truy vấn (CRM, ERP, Gold). Dùng khi chưa rõ dữ liệu nằm ở đâu.
    Tham số: name (tùy chọn) — tên dataset, vd "crm.accounts". Quyền: mọi vai trò."""
    authorize(ctx, SERVER, "describe_dataset")
    if name:
        if name not in DATASETS:
            raise ValueError(f"không có dataset {name}; có: {', '.join(DATASETS)}")
        return {name: DATASETS[name]}
    return DATASETS


@mcp.tool()
def read_crm(ctx: Context, account_id: str | None = None, region: str | None = None,
             segment: str | None = None, limit: int = 20) -> list[dict]:
    """Đọc khách hàng từ CRM (tên, vùng, phân khúc, trạng thái, hạn mức credit_vnd).
    Dùng khi hỏi thông tin/hạn mức của một khách (account_id dạng C-1001) hoặc lọc theo vùng/phân khúc.
    Quyền: viewer, analyst, admin."""
    authorize(ctx, SERVER, "read_crm")
    where, params = [], []
    if account_id:
        where.append("id = %s"); params.append(account_id)
    if region:
        where.append("region = %s"); params.append(region)
    if segment:
        where.append("segment = %s"); params.append(segment)
    sql = "SELECT id, display_name, region, segment, status, credit_vnd, updated_at FROM crm.accounts"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY id LIMIT %s"
    return _query(sql, [*params, _limit(limit)])


@mcp.tool()
def read_erp(ctx: Context, account_id: str | None = None, kind: str = "orders",
             status: str | None = None, limit: int = 20) -> list[dict]:
    """Đọc ERP: kind="orders" (đơn hàng) hoặc kind="credit_requests" (yêu cầu nâng hạn mức).
    Lọc theo account_id, status. Quyền: analyst, admin (viewer bị từ chối)."""
    authorize(ctx, SERVER, "read_erp")
    tables = {
        "orders": "SELECT id, account_id, amount_vnd, status, updated_at FROM erp.orders",
        "credit_requests": "SELECT id, account_id, requested_vnd, reason, status, updated_at FROM erp.credit_requests",
    }
    if kind not in tables:
        raise ValueError("kind phải là orders hoặc credit_requests")
    where, params = [], []
    if account_id:
        where.append("account_id = %s"); params.append(account_id)
    if status:
        where.append("status = %s"); params.append(status)
    sql = tables[kind] + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY id LIMIT %s"
    return _query(sql, [*params, _limit(limit)])


@mcp.tool()
def query_gold(ctx: Context, view: str = "account_facts", account_id: str | None = None) -> dict:
    """Số liệu Gold ĐÃ CÔNG BỐ: view="account_facts" (theo khách, cần account_id) hoặc "region_summary".
    Kết quả luôn kèm gold_version — nêu phiên bản này khi trả lời. Quyền: viewer, analyst, admin."""
    authorize(ctx, SERVER, "query_gold")
    if view == "account_facts":
        if not account_id:
            raise ValueError("account_facts cần account_id")
        return _pipeline(f"/facts/{account_id}")
    if view == "region_summary":
        return _pipeline("/gold/region_summary")
    raise ValueError("view phải là account_facts hoặc region_summary")


@mcp.tool()
def get_lineage(ctx: Context, limit: int = 5) -> dict:
    """Lịch sử chạy pipeline (OpenLineage) và phiên bản Gold đã công bố — dùng để nêu nguồn dữ liệu.
    Quyền: viewer, analyst, admin."""
    authorize(ctx, SERVER, "get_lineage")
    return {
        "publication": _pipeline("/publication"),
        "events": _pipeline("/lineage/events", {"limit": _limit(limit)}),
    }


@mcp.custom_route("/health", methods=["GET"])
async def health(_: Request) -> JSONResponse:
    return JSONResponse({"status": "ok"})


@mcp.custom_route("/metrics", methods=["GET"])
async def metrics(_: Request) -> Response:
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


if __name__ == "__main__":
    mcp.run(transport="streamable-http")
