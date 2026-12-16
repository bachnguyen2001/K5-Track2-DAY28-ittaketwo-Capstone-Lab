"""Đọc sự kiện Debezium từ Kafka bắt đầu từ offset đã xử lý + 1 (offset lấy từ chính lakehouse)."""

from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass
from typing import Any

BOOTSTRAP = os.environ.get("KAFKA_BOOTSTRAP", "kafka:9092")
TOPICS = {
    "vin.crm.accounts": ("accounts", "C"),
    "vin.erp.orders": ("orders", "O"),
    "vin.erp.credit_requests": ("credit_requests", "R"),
}
VALID_OPS = {"c", "u", "d", "r"}
MAX_EVENTS = int(os.environ.get("BRONZE_MAX_EVENTS", "100000"))
MAX_SECONDS = float(os.environ.get("BRONZE_MAX_SECONDS", "45"))


@dataclass
class Event:
    topic: str
    offset_id: int
    key_id: str | None
    op: str
    after_json: str | None
    source_ms: int | None


@dataclass
class Rejected:
    topic: str
    offset_id: int
    reason: str
    raw: str


def parse(topic: str, offset: int, key: bytes | None, value: bytes | None) -> Event | Rejected:
    """Kiểm envelope. Tombstone (value rỗng sau delete) -> op='t' (Silver bỏ qua)."""
    _, prefix = TOPICS[topic]
    raw = (value or b"")[:2000].decode(errors="replace")
    try:
        key_obj = json.loads(key) if key else None
    except json.JSONDecodeError:
        return Rejected(topic, offset, "khóa không phải JSON", raw)
    key_id = key_obj.get("id") if isinstance(key_obj, dict) else None
    if not isinstance(key_id, str) or not re.fullmatch(rf"{prefix}-\d+", key_id):
        return Rejected(topic, offset, f"khóa không hợp lệ: {key_obj!r}", raw)
    if value is None:
        return Event(topic, offset, key_id, "t", None, None)
    try:
        env = json.loads(value)
    except json.JSONDecodeError:
        return Rejected(topic, offset, "value không phải JSON", raw)
    op = env.get("op") if isinstance(env, dict) else None
    if op not in VALID_OPS:
        return Rejected(topic, offset, f"op không hợp lệ: {op!r}", raw)
    after = env.get("after")
    if op != "d" and not isinstance(after, dict):
        return Rejected(topic, offset, "thiếu after", raw)
    if op != "d" and after.get("id") != key_id:
        return Rejected(topic, offset, "after.id khác khóa", raw)
    source_ms = (env.get("source") or {}).get("ts_ms") or env.get("ts_ms")
    return Event(topic, offset, key_id, op, json.dumps(after, ensure_ascii=False) if after else None,
                 int(source_ms) if source_ms else None)


def consume(start_offsets: dict[str, int]) -> list[Event | Rejected]:
    """Đọc từ start_offsets[topic] tới high watermark hiện tại (một partition mỗi topic)."""
    from confluent_kafka import Consumer, TopicPartition

    consumer = Consumer({
        "bootstrap.servers": BOOTSTRAP,
        "group.id": "day28-pipeline",          # không commit offset: nguồn sự thật là bronze
        "enable.auto.commit": False,
        "auto.offset.reset": "earliest",
    })
    out: list[Event | Rejected] = []
    try:
        meta = consumer.list_topics(timeout=10).topics
        targets: dict[str, int] = {}
        assignments = []
        for topic in TOPICS:
            if topic not in meta:
                continue
            low, high = consumer.get_watermark_offsets(TopicPartition(topic, 0), timeout=10)
            start = max(start_offsets.get(topic, 0), low)
            if start < high:
                targets[topic] = high
                assignments.append(TopicPartition(topic, 0, start))
        if not assignments:
            return out
        consumer.assign(assignments)
        done: set[str] = set()
        deadline = time.monotonic() + MAX_SECONDS
        while len(done) < len(targets) and len(out) < MAX_EVENTS and time.monotonic() < deadline:
            msg = consumer.poll(1.0)
            if msg is None:
                continue
            if msg.error():
                continue
            topic = msg.topic()
            out.append(parse(topic, msg.offset(), msg.key(), msg.value()))
            if msg.offset() >= targets[topic] - 1:
                done.add(topic)
                consumer.pause([TopicPartition(topic, 0)])
    finally:
        consumer.close()
    return out


def typed_row(table: str, after: dict[str, Any]) -> dict[str, Any]:
    """after_json (Debezium JSON, schemas.enable=false) -> dòng có kiểu cho Silver."""
    if table == "accounts":
        return {"id": after["id"], "display_name": after.get("display_name"), "region": after.get("region"),
                "segment": after.get("segment"), "status": after.get("status"),
                "credit_vnd": _int(after.get("credit_vnd")), "updated_at": after.get("updated_at")}
    if table == "orders":
        return {"id": after["id"], "account_id": after.get("account_id"), "amount_vnd": _int(after.get("amount_vnd")),
                "status": after.get("status"), "updated_at": after.get("updated_at")}
    return {"id": after["id"], "account_id": after.get("account_id"), "requested_vnd": _int(after.get("requested_vnd")),
            "reason": after.get("reason"), "status": after.get("status"),
            "idempotency_key": after.get("idempotency_key"), "updated_at": after.get("updated_at")}


def _int(v: Any) -> int | None:
    return None if v is None else int(v)
