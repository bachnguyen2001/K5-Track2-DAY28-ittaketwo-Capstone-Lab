"""Các bước pipeline (pseudocode/01-pipeline.md, 02-documents-qdrant.md).

Bất biến:
  - replay -> bronze không trùng dòng (offset đọc từ chính bronze), Gold không đổi
  - Silver vi phạm contract -> ContractViolation (HTTP 422), Gold giữ nguyên phiên bản đã công bố
  - xóa dòng nguồn -> biến mất khỏi Silver/Gold

Định nghĩa (docs/DEFINITIONS.md): đơn "xác nhận" = status IN ('confirmed','paid');
yêu cầu "mở" = status = 'submitted'.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Callable

import duckdb
import pyarrow as pa
import yaml

from . import cdc, embed, lake
from .metrics import CDC_DELAY, CONTRACT_FAILURES, GOLD_VERSION, PUBLISHED_SECONDS, QUARANTINED

CONTRACTS_DIR = Path(os.environ.get("CONTRACTS_DIR", Path(__file__).resolve().parent.parent / "contracts"))
DOCUMENTS_DIR = Path(os.environ.get("DOCUMENTS_DIR", "/data/documents"))
INGEST_DB_DSN = os.environ.get("INGEST_DB_DSN", "")

_lock = threading.Lock()  # mọi bước chạy tuần tự trong một tiến trình (DAG max_active_runs=1)


class ContractViolation(Exception):
    def __init__(self, message: str, failed: list[dict]):
        super().__init__(message)
        self.failed = failed


def _now_ms() -> int:
    return int(time.time() * 1000)


def _ts() -> str:
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")


# --------------------------------------------------------------------------- schemas
BRONZE_CDC = pa.schema([
    ("topic", pa.string()), ("offset_id", pa.int64()), ("key_id", pa.string()), ("op", pa.string()),
    ("after_json", pa.string()), ("source_ms", pa.int64()), ("ingested_ms", pa.int64()), ("airflow_run_id", pa.string()),
])
QUARANTINE_CDC = pa.schema([
    ("topic", pa.string()), ("offset_id", pa.int64()), ("reason", pa.string()), ("raw", pa.string()),
    ("ingested_ms", pa.int64()),
])
SILVER = {
    "accounts": pa.schema([("id", pa.string()), ("display_name", pa.string()), ("region", pa.string()),
                           ("segment", pa.string()), ("status", pa.string()), ("credit_vnd", pa.int64()),
                           ("updated_at", pa.string())]),
    "orders": pa.schema([("id", pa.string()), ("account_id", pa.string()), ("amount_vnd", pa.int64()),
                         ("status", pa.string()), ("updated_at", pa.string())]),
    "credit_requests": pa.schema([("id", pa.string()), ("account_id", pa.string()), ("requested_vnd", pa.int64()),
                                  ("reason", pa.string()), ("status", pa.string()), ("idempotency_key", pa.string()),
                                  ("updated_at", pa.string())]),
}
BRONZE_DOCS = pa.schema([("doc_id", pa.string()), ("revision", pa.string()), ("op", pa.string()),
                         ("payload_json", pa.string()), ("ingested_ms", pa.int64())])
SILVER_DOCS = pa.schema([("id", pa.string()), ("title", pa.string()), ("category", pa.string()),
                         ("min_role", pa.string()), ("content", pa.string()), ("revision", pa.string())])


def _con(tables: dict[str, pa.Table]) -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    for name, tbl in tables.items():
        con.register(name, tbl)
    return con


def _silver_tables() -> dict[str, pa.Table]:
    out = {}
    for name, schema in SILVER.items():
        out[name] = lake.read_table(f"silver/{name}") or schema.empty_table()
    return out


# --------------------------------------------------------------------------- CDC -> lakehouse
def _processed_offsets() -> dict[str, int]:
    """Offset kế tiếp cần đọc cho từng topic = max(offset trong bronze, offset đã quarantine) + 1."""
    offsets: dict[str, int] = {}
    for name in ("bronze/cdc", "quarantine/cdc"):
        tbl = lake.read_table(name)
        if tbl is None or tbl.num_rows == 0:
            continue
        for topic, mx in _con({"t": tbl}).execute("SELECT topic, max(offset_id) FROM t GROUP BY topic").fetchall():
            offsets[topic] = max(offsets.get(topic, 0), mx + 1)
    return offsets


def bronze(run_id: str) -> dict:
    with _lock:
        records = cdc.consume(_processed_offsets())
        now = _now_ms()
        events = [r for r in records if isinstance(r, cdc.Event)]
        rejected = [r for r in records if isinstance(r, cdc.Rejected)]
        if rejected:
            lake.write_table("quarantine/cdc", pa.Table.from_pylist(
                [{"topic": r.topic, "offset_id": r.offset_id, "reason": r.reason, "raw": r.raw, "ingested_ms": now}
                 for r in rejected], schema=QUARANTINE_CDC), "append")
            QUARANTINED.labels("bronze").inc(len(rejected))
            CONTRACT_FAILURES.labels("envelope").inc(len(rejected))
        if not events:
            # Không có sự kiện mới, nhưng vẫn chạy tiếp nếu lần trước dừng giữa chừng (Bronze chưa được publish).
            pending = lake.table_version("bronze/cdc") != read_manifest().get("bronze_version")
            return {"changed": pending, "rows": 0, "quarantined": len(rejected), "pending": pending}
        version = lake.write_table("bronze/cdc", pa.Table.from_pylist(
            [{"topic": e.topic, "offset_id": e.offset_id, "key_id": e.key_id, "op": e.op, "after_json": e.after_json,
              "source_ms": e.source_ms, "ingested_ms": now, "airflow_run_id": run_id} for e in events],
            schema=BRONZE_CDC), "append")
        return {"changed": True, "rows": len(events), "quarantined": len(rejected), "bronze_version": version}


def silver(run_id: str) -> dict:
    with _lock:
        bronze_tbl = lake.read_table("bronze/cdc")
        if bronze_tbl is None:
            return {"changed": False, "rows": 0}
        con = _con({"bronze": bronze_tbl})
        result: dict[str, Any] = {"changed": True}
        total = 0
        for topic, (table, _) in cdc.TOPICS.items():
            latest = con.execute(
                """SELECT key_id, op, after_json FROM (
                     SELECT *, ROW_NUMBER() OVER (PARTITION BY key_id ORDER BY offset_id DESC) AS rn
                     FROM bronze WHERE topic = ? AND op <> 't')
                   WHERE rn = 1 AND op <> 'd' ORDER BY key_id""",
                [topic],
            ).fetchall()
            rows = [cdc.typed_row(table, json.loads(after)) for _, _, after in latest]
            version = lake.write_table(f"silver/{table}", pa.Table.from_pylist(rows, schema=SILVER[table]), "overwrite")
            result[table] = {"rows": len(rows), "version": version}
            total += len(rows)
        result["rows"] = total
        return result


def _run_contract(path: Path, tables: dict[str, pa.Table], scope: str, run_id: str) -> dict:
    spec = yaml.safe_load(path.read_text(encoding="utf-8"))
    con = _con(tables)
    results, failed = [], []
    for check in spec["checks"]:
        n = int(con.execute(check["sql"]).fetchone()[0])
        item = {"id": check["id"], "dataset": check["dataset"], "violations": n}
        results.append(item)
        if n > 0:
            failed.append(item)
    report = {"contract": spec["id"], "version": spec.get("version"), "airflow_run_id": run_id,
              "checked_at": datetime.now(UTC).isoformat(), "ok": not failed, "checks": results}
    ts = _ts()
    lake.put_json(f"contracts/{scope}/{ts}.json", report)
    if failed:
        CONTRACT_FAILURES.labels(scope).inc(len(failed))
        samples = _violation_samples(con, failed)
        lake.put_json(f"quarantine/{scope}/{ts}.json", {**report, "samples": samples})
        QUARANTINED.labels(scope).inc()
        raise ContractViolation(f"{len(failed)} kiểm tra hợp đồng {spec['id']} không đạt", failed)
    return {"ok": True, "checks": len(results), "changed": True}


def _violation_samples(con: duckdb.DuckDBPyConnection, failed: list[dict]) -> dict[str, list]:
    """Mẫu dòng vi phạm cho các check phổ biến (để người vận hành sửa nguồn)."""
    samples: dict[str, list] = {}
    if any(f["id"] == "accounts_credit_segment_cap" for f in failed):
        samples["accounts_credit_segment_cap"] = [dict(zip(("id", "segment", "credit_vnd"), r)) for r in con.execute(
            """SELECT id, segment, credit_vnd FROM accounts WHERE (segment='sme' AND credit_vnd>400000000)
               OR (segment='mid' AND credit_vnd>2000000000) OR (segment='enterprise' AND credit_vnd>10000000000)
               LIMIT 20""").fetchall()]
    return samples


def contract(run_id: str) -> dict:
    with _lock:
        return _run_contract(CONTRACTS_DIR / "silver.yaml", _silver_tables(), "silver", run_id)


GOLD_FACTS_SQL = """
SELECT a.id AS account_id, a.display_name, a.region, a.segment, a.status, a.credit_vnd,
       coalesce(o.confirmed_orders, 0)::BIGINT     AS confirmed_orders,
       coalesce(o.confirmed_total_vnd, 0)::BIGINT  AS confirmed_total_vnd,
       coalesce(o.paid_orders, 0)::BIGINT          AS paid_orders,
       coalesce(o.total_orders, 0)::BIGINT         AS total_orders,
       coalesce(r.open_requests, 0)::BIGINT        AS open_requests
FROM accounts a
LEFT JOIN (
  SELECT account_id,
         count(*) FILTER (WHERE status IN ('confirmed','paid'))           AS confirmed_orders,
         sum(amount_vnd) FILTER (WHERE status IN ('confirmed','paid'))    AS confirmed_total_vnd,
         count(*) FILTER (WHERE status = 'paid')                          AS paid_orders,
         count(*)                                                         AS total_orders
  FROM orders GROUP BY account_id) o ON o.account_id = a.id
LEFT JOIN (
  SELECT account_id, count(*) FILTER (WHERE status = 'submitted') AS open_requests
  FROM credit_requests GROUP BY account_id) r ON r.account_id = a.id
ORDER BY a.id
"""
GOLD_REGION_SQL = """
SELECT region, count(*)::BIGINT AS accounts, sum(credit_vnd)::BIGINT AS total_credit_vnd,
       sum(confirmed_orders)::BIGINT AS confirmed_orders, sum(confirmed_total_vnd)::BIGINT AS confirmed_total_vnd,
       sum(open_requests)::BIGINT AS open_requests
FROM facts GROUP BY region ORDER BY region
"""


def gold(run_id: str) -> dict:
    with _lock:
        con = _con(_silver_tables())
        facts = con.execute(GOLD_FACTS_SQL).to_arrow_table()
        con.register("facts", facts)
        region = con.execute(GOLD_REGION_SQL).to_arrow_table()
        v_facts = lake.write_table("gold/account_facts", facts, "overwrite")
        v_region = lake.write_table("gold/region_summary", region, "overwrite")
        return {"changed": True, "rows": facts.num_rows, "gold_version": v_facts, "region_version": v_region}


def publish(run_id: str) -> dict:
    import psycopg

    with _lock:
        v = lake.table_version("gold/account_facts")
        if v is None:
            return {"changed": False, "rows": 0}
        facts = lake.read_table("gold/account_facts", v).to_pylist()
        cols = ("account_id", "display_name", "region", "segment", "credit_vnd", "confirmed_orders",
                "confirmed_total_vnd", "open_requests")
        with psycopg.connect(INGEST_DB_DSN) as conn, conn.transaction():  # MỘT transaction
            conn.execute("CREATE TEMP TABLE incoming (LIKE serving.account_features INCLUDING DEFAULTS) ON COMMIT DROP")
            with conn.cursor().copy(
                f"COPY incoming ({', '.join(cols)}, gold_version) FROM STDIN"
            ) as copy:
                for r in facts:
                    copy.write_row([r[c] for c in cols] + [v])
            conn.execute("DELETE FROM serving.account_features f WHERE NOT EXISTS "
                         "(SELECT 1 FROM incoming i WHERE i.account_id = f.account_id)")
            conn.execute(
                f"""INSERT INTO serving.account_features ({', '.join(cols)}, gold_version, published_at)
                    SELECT {', '.join(cols)}, gold_version, now() FROM incoming
                    ON CONFLICT (account_id) DO UPDATE SET
                    {', '.join(f'{c} = EXCLUDED.{c}' for c in cols[1:])},
                    gold_version = EXCLUDED.gold_version, published_at = EXCLUDED.published_at"""
            )
        bronze_tbl = lake.read_table("bronze/cdc")
        last_source = _con({"b": bronze_tbl}).execute("SELECT max(source_ms) FROM b").fetchone()[0] if bronze_tbl else None
        now = time.time()
        delay = round(now - last_source / 1000, 3) if last_source else None
        manifest = {
            "gold_version": v,
            "region_summary_version": lake.table_version("gold/region_summary"),
            "published_at": datetime.fromtimestamp(now, UTC).isoformat(),
            "published_unix": now,
            "cdc_delay_seconds": delay,
            "airflow_run_id": run_id,
            "rows": len(facts),
            "bronze_version": lake.table_version("bronze/cdc"),
        }
        lake.put_json("manifests/latest.json", manifest)
        lake.put_json(f"manifests/history/{_ts()}.json", manifest)
        _set_gauges(manifest)
        _facts_cache.clear()
        return {"changed": True, "rows": len(facts), "gold_version": v, "cdc_delay_seconds": delay}


def _set_gauges(manifest: dict) -> None:
    if manifest.get("gold_version") is not None:
        GOLD_VERSION.set(manifest["gold_version"])
    if manifest.get("published_unix"):
        PUBLISHED_SECONDS.set(manifest["published_unix"])
    if manifest.get("cdc_delay_seconds") is not None:
        CDC_DELAY.set(manifest["cdc_delay_seconds"])


def init_gauges() -> None:
    try:
        _set_gauges(read_manifest())
    except Exception:  # lake chưa sẵn sàng lúc khởi động
        pass


# --------------------------------------------------------------------------- tài liệu -> Qdrant
def _revision(doc: dict) -> str:
    return hashlib.sha256(json.dumps(doc, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]


def _latest_docs_bronze(tbl: pa.Table | None) -> dict[str, tuple[str, str, str]]:
    """doc_id -> (op, revision, payload_json) mới nhất."""
    if tbl is None or tbl.num_rows == 0:
        return {}
    rows = _con({"b": tbl}).execute(
        """SELECT doc_id, op, revision, payload_json FROM (
             SELECT *, ROW_NUMBER() OVER (PARTITION BY doc_id ORDER BY ingested_ms DESC, revision) AS rn FROM b)
           WHERE rn = 1""").fetchall()
    return {d: (op, rev, payload) for d, op, rev, payload in rows}


def docs_bronze(run_id: str) -> dict:
    with _lock:
        latest = _latest_docs_bronze(lake.read_table("bronze/documents"))
        now = _now_ms()
        new_rows, seen = [], set()
        for path in sorted(DOCUMENTS_DIR.glob("*.json")):
            doc = json.loads(path.read_text(encoding="utf-8"))
            doc_id = str(doc.get("id") or path.stem)
            seen.add(doc_id)
            rev = _revision(doc)
            if latest.get(doc_id, ("", "", ""))[:2] != ("u", rev):
                new_rows.append({"doc_id": doc_id, "revision": rev, "op": "u",
                                 "payload_json": json.dumps(doc, ensure_ascii=False), "ingested_ms": now})
        for doc_id, (op, _, _) in latest.items():  # file đã bị xóa -> sự kiện xóa
            if doc_id not in seen and op != "d":
                new_rows.append({"doc_id": doc_id, "revision": "deleted", "op": "d", "payload_json": None,
                                 "ingested_ms": now})
        if not new_rows:
            marker = lake.get_json("manifests/documents.json") or {}
            pending = lake.table_version("bronze/documents") != marker.get("bronze_version")
            return {"changed": pending, "rows": 0, "pending": pending}
        lake.write_table("bronze/documents", pa.Table.from_pylist(new_rows, schema=BRONZE_DOCS), "append")
        return {"changed": True, "rows": len(new_rows)}


def docs_silver(run_id: str) -> dict:
    with _lock:
        latest = _latest_docs_bronze(lake.read_table("bronze/documents"))
        rows = []
        for doc_id, (op, rev, payload) in sorted(latest.items()):
            if op == "d":
                continue
            d = json.loads(payload)
            rows.append({"id": doc_id, "title": d.get("title"), "category": d.get("category"),
                         "min_role": d.get("min_role"), "content": d.get("content"), "revision": rev})
        version = lake.write_table("silver/documents", pa.Table.from_pylist(rows, schema=SILVER_DOCS), "overwrite")
        return {"changed": True, "rows": len(rows), "version": version}


def docs_contract(run_id: str) -> dict:
    with _lock:
        docs = lake.read_table("silver/documents") or SILVER_DOCS.empty_table()
        return _run_contract(CONTRACTS_DIR / "documents.yaml", {"documents": docs}, "documents", run_id)


def docs_embed(run_id: str) -> dict:
    with _lock:
        docs = (lake.read_table("silver/documents") or SILVER_DOCS.empty_table()).to_pylist()
        result = embed.sync_documents(docs)
        lake.put_json("manifests/documents.json", {"bronze_version": lake.table_version("bronze/documents"),
                                                   "synced_at": datetime.now(UTC).isoformat(), **result})
        return result


STEPS: dict[str, Callable[[str], dict]] = {
    f.__name__: f
    for f in (bronze, silver, contract, gold, publish, docs_bronze, docs_silver, docs_contract, docs_embed)
}


# --------------------------------------------------------------------------- đọc (API)
def read_manifest() -> dict:
    return lake.get_json("manifests/latest.json") or {"gold_version": None, "published_at": None}


_facts_cache: dict[int, dict[str, dict]] = {}


def _published_facts() -> tuple[dict, dict[str, dict]]:
    m = read_manifest()
    v = m.get("gold_version")
    if v is None:
        return m, {}
    if v not in _facts_cache:
        _facts_cache.clear()
        tbl = lake.read_table("gold/account_facts", v)
        _facts_cache[v] = {r["account_id"]: r for r in tbl.to_pylist()}
    return m, _facts_cache[v]


def read_account_fact(account_id: str) -> dict[str, Any] | None:
    """Đọc gold/account_facts TẠI gold_version đã công bố (không phải bản mới nhất chưa publish)."""
    m, facts = _published_facts()
    row = facts.get(account_id)
    if row is None:
        return None
    return {**row, "gold_version": m["gold_version"], "published_at": m.get("published_at")}


def read_region_summary() -> dict:
    m = read_manifest()
    v = m.get("region_summary_version")
    rows = lake.read_table("gold/region_summary", v).to_pylist() if v is not None else []
    return {"gold_version": m.get("gold_version"), "published_at": m.get("published_at"), "rows": rows}


def describe_tables() -> list[dict]:
    names = ["bronze/cdc", "quarantine/cdc", "silver/accounts", "silver/orders", "silver/credit_requests",
             "gold/account_facts", "gold/region_summary", "bronze/documents", "silver/documents"]
    out = []
    for n in names:
        dt = lake.open_table(n)
        if dt is None:
            out.append({"table": n, "version": None, "rows": 0})
            continue
        out.append({"table": n, "version": dt.version(), "rows": dt.to_pyarrow_dataset().count_rows()})
    return out


def read_lineage(limit: int) -> list[dict]:
    """Sự kiện mới nhất trước; chỉ quét thư mục ngày hôm nay và hôm qua."""
    from datetime import timedelta

    today = datetime.now(UTC)
    keys: list[str] = []
    for day in (today, today - timedelta(days=1)):
        keys += lake.list_keys(f"lineage/{day:%Y%m%d}/")
    keys = sorted(keys, key=lambda k: k.rsplit("/", 1)[-1], reverse=True)[:limit]
    return [lake.get_json(k) for k in keys]
