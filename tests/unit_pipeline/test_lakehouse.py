"""Bất biến lakehouse không cần Kafka/MinIO: giả lập sự kiện CDC rồi chạy silver -> contract -> gold."""
import json

import pytest

from app import cdc, lake, steps

N = 0


def ev(topic, key, op, after=None):
    global N
    N += 1
    return cdc.Event(topic, N, key, op, json.dumps(after) if after else None, 1_700_000_000_000 + N)


def acc(i, segment="sme", credit=100_000_000, region="Hà Nội"):
    return {"id": f"C-{i}", "display_name": f"Công ty {i}", "region": region, "segment": segment,
            "status": "active", "credit_vnd": credit, "updated_at": "2026-01-01T00:00:00Z"}


def order(i, account, amount, status):
    return {"id": f"O-{i}", "account_id": account, "amount_vnd": amount, "status": status,
            "updated_at": "2026-01-01T00:00:00Z"}


def feed(events, monkeypatch):
    monkeypatch.setattr(cdc, "consume", lambda offsets: [e for e in events if e.offset_id >= offsets.get(e.topic, 0)])
    return steps.bronze("t")


def test_end_to_end(monkeypatch):
    A, O = "vin.crm.accounts", "vin.erp.orders"
    events = [
        ev(A, "C-1", "r", acc(1)), ev(A, "C-2", "r", acc(2, "mid", 1_000_000_000, "Đà Nẵng")),
        ev(O, "O-1", "r", order(1, "C-1", 5_000_000, "confirmed")),
        ev(O, "O-2", "r", order(2, "C-1", 7_000_000, "paid")),
        ev(O, "O-3", "r", order(3, "C-1", 9_000_000, "draft")),
        ev(A, "C-1", "u", acc(1, credit=200_000_000)),
    ]
    assert feed(events, monkeypatch)["rows"] == 6
    # replay: không có sự kiện mới -> không ghi thêm; nhưng chưa publish nên DAG vẫn chạy tiếp (pending)
    assert feed(events, monkeypatch) == {"changed": True, "rows": 0, "quarantined": 0, "pending": True}
    lake.put_json("manifests/latest.json", {"bronze_version": lake.table_version("bronze/cdc")})
    assert feed(events, monkeypatch)["changed"] is False  # đã publish tới Bronze hiện tại -> short-circuit
    assert lake.read_table("bronze/cdc").num_rows == 6

    steps.silver("t"); steps.contract("t"); g = steps.gold("t")
    facts = {r["account_id"]: r for r in lake.read_table("gold/account_facts").to_pylist()}
    assert facts["C-1"]["credit_vnd"] == 200_000_000
    assert facts["C-1"]["confirmed_orders"] == 2 and facts["C-1"]["confirmed_total_vnd"] == 12_000_000
    assert facts["C-2"]["confirmed_orders"] == 0

    # vượt trần phân khúc -> 422, Gold giữ nguyên
    events.append(ev(A, "C-1", "u", acc(1, credit=900_000_000)))
    feed(events, monkeypatch); steps.silver("t")
    with pytest.raises(steps.ContractViolation) as exc:
        steps.contract("t")
    assert exc.value.failed[0]["id"] == "accounts_credit_segment_cap"
    assert lake.table_version("gold/account_facts") == g["gold_version"]
    assert lake.list_keys("quarantine/silver/")

    # sửa lại + xóa C-2 (delete + tombstone)
    events += [ev(A, "C-1", "u", acc(1, credit=300_000_000)), ev(A, "C-2", "d"), ev(A, "C-2", "t")]
    feed(events, monkeypatch); steps.silver("t"); steps.contract("t"); g2 = steps.gold("t")
    assert g2["gold_version"] > g["gold_version"]
    facts = {r["account_id"]: r for r in lake.read_table("gold/account_facts").to_pylist()}
    assert set(facts) == {"C-1"} and facts["C-1"]["credit_vnd"] == 300_000_000


def test_envelope_rejected():
    bad = cdc.parse("vin.crm.accounts", 1, b'{"id":"X-1"}', b'{"op":"c","after":{"id":"X-1"}}')
    assert isinstance(bad, cdc.Rejected)
    tomb = cdc.parse("vin.crm.accounts", 2, b'{"id":"C-1"}', None)
    assert isinstance(tomb, cdc.Event) and tomb.op == "t"
    ok = cdc.parse("vin.erp.orders", 3, b'{"id":"O-9"}',
                   b'{"op":"u","after":{"id":"O-9"},"source":{"ts_ms":5}}')
    assert isinstance(ok, cdc.Event) and ok.source_ms == 5
