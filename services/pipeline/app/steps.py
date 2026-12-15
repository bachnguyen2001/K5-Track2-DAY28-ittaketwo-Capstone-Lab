"""Các bước pipeline — KHUNG. Mỗi hàm nhận airflow_run_id, trả dict có `changed: bool`.

TODO(data): hiện thực theo pseudocode/01-pipeline.md và 02-documents-qdrant.md. Bất biến phải giữ:
  - replay -> bronze không trùng dòng, Gold không đổi
  - Silver vi phạm contract -> ném ContractViolation (HTTP 422), Gold giữ nguyên phiên bản đã công bố
  - xóa dòng nguồn -> biến mất khỏi Silver/Gold
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from . import lake

CONTRACTS_DIR = Path(__file__).resolve().parent.parent / "contracts"
TOPICS = ("vin.crm.accounts", "vin.erp.orders", "vin.erp.credit_requests")


class ContractViolation(Exception):
    def __init__(self, message: str, failed: list[dict]):
        super().__init__(message)
        self.failed = failed


# --------------------------------------------------------------------------- CDC -> lakehouse
def bronze(run_id: str) -> dict:
    """Đọc Kafka từ offset đã xử lý + 1 (lấy từ chính bronze/cdc), kiểm envelope, append vào bronze/cdc.
    Sai envelope -> quarantine. Không có sự kiện mới -> {changed: False} (DAG dừng sớm)."""
    # TODO(data): confluent_kafka Consumer, assign partition + offset ; write_deltalake(mode="append")
    return {"changed": False, "rows": 0, "todo": "bronze chưa hiện thực"}


def silver(run_id: str) -> dict:
    """Bản mới nhất theo khóa (ROW_NUMBER() OVER (PARTITION BY key_id ORDER BY offset_id DESC)); bỏ op='d'."""
    # TODO(data): DuckDB đọc delta_scan('s3://lake/bronze/cdc') -> ghi silver/<bảng> mode="overwrite"
    return {"changed": False, "todo": "silver chưa hiện thực"}


def contract(run_id: str) -> dict:
    """Chạy từng check SQL trong contracts/*.yaml trên view Silver; n > 0 = vi phạm.
    Ghi báo cáo vào contracts/, vi phạm -> quarantine + ContractViolation."""
    # TODO(data): yaml.safe_load ; duckdb.execute(check.sql).fetchone()[0]
    return {"ok": True, "checks": 0, "changed": False, "todo": "contract chưa hiện thực"}


def gold(run_id: str) -> dict:
    """account_facts = accounts LEFT JOIN tổng hợp orders LEFT JOIN đếm yêu cầu mở ; region_summary GROUP BY region."""
    # TODO(data): DuckDB -> write_deltalake gold/account_facts, gold/region_summary ; trả version mới
    return {"changed": False, "todo": "gold chưa hiện thực"}


def publish(run_id: str) -> dict:
    """MỘT transaction Postgres upsert serving.account_features (kèm gold_version) ; ghi manifests/latest.json ;
    cập nhật gauge GOLD_VERSION, PUBLISHED_SECONDS, CDC_DELAY."""
    # TODO(data)
    return {"changed": False, "todo": "publish chưa hiện thực"}


# --------------------------------------------------------------------------- tài liệu -> Qdrant
def docs_bronze(run_id: str) -> dict:
    """Đọc data/documents/*.json ; revision (hash nội dung) mới -> append bronze/documents."""
    return {"changed": False, "todo": "docs_bronze chưa hiện thực"}


def docs_silver(run_id: str) -> dict:
    return {"changed": False, "todo": "docs_silver chưa hiện thực"}


def docs_contract(run_id: str) -> dict:
    return {"ok": True, "changed": False, "todo": "docs_contract chưa hiện thực"}


def docs_embed(run_id: str) -> dict:
    """Collection `docs` 384 chiều cosine, payload index doc_id/category/min_role ; embed theo lô 16 qua
    LiteLLM alias `embed` ; upsert point id xác định từ doc_id, payload gồm doc_id + toàn bộ trường ;
    xóa point của tài liệu không còn trong Silver."""
    return {"changed": False, "todo": "docs_embed chưa hiện thực"}


STEPS: dict[str, Callable[[str], dict]] = {
    f.__name__: f
    for f in (bronze, silver, contract, gold, publish, docs_bronze, docs_silver, docs_contract, docs_embed)
}


# --------------------------------------------------------------------------- đọc
def read_manifest() -> dict:
    return lake.get_json("manifests/latest.json") or {"gold_version": None, "published_at": None}


def read_account_fact(account_id: str) -> dict[str, Any] | None:
    """Đọc gold/account_facts TẠI gold_version đã công bố (không phải bản mới nhất chưa publish)."""
    # TODO(data): DeltaTable(uri, version=manifest.gold_version) -> lọc account_id ; kèm gold_version
    return None


def read_region_summary() -> dict:
    # TODO(data)
    return {"gold_version": read_manifest()["gold_version"], "rows": []}


def describe_tables() -> list[dict]:
    # TODO(data): với mỗi bảng Delta: DeltaTable(uri).version(), số dòng
    return []


def read_lineage(limit: int) -> list[dict]:
    keys = sorted(lake.list_keys("lineage/"), reverse=True)[:limit]
    return [lake.get_json(k) for k in keys]
