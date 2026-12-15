"""Bộ chấp nhận 10 case (tests/ACCEPTANCE.md) — KHUNG.

Mỗi case assert trên BA nguồn: (a) tool_calls agent trả về, (b) câu trả lời so với sự thật đọc độc lập
(/tools/call hoặc SQL — KHÔNG hardcode ID/giá trị), (c) tác dụng phụ trong Postgres/Langfuse.
Thoát mã khác 0 nếu có assert rớt.

TODO(observability): hiện thực từng case; chọn account_id/số tiền ngẫu nhiên từ dữ liệu thật.
"""

from __future__ import annotations

import json
import os
import sys
import traceback
import urllib.request
from pathlib import Path

API = os.environ.get("AGENT_API", "http://127.0.0.1:28101")
ROOT = Path(__file__).resolve().parents[2]


def env() -> dict[str, str]:
    p = ROOT / ".env"
    return dict(l.split("=", 1) for l in p.read_text(encoding="utf-8").splitlines() if "=" in l and not l.startswith("#"))


def call(method: str, path: str, body: dict | None = None, token: str | None = None) -> tuple[int, dict]:
    req = urllib.request.Request(f"{API}{path}", method=method, data=json.dumps(body).encode() if body else None,
                                 headers={"Content-Type": "application/json",
                                          **({"Authorization": f"Bearer {token}"} if token else {})})
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def login(user: str, password: str) -> str:
    status, body = call("POST", "/auth/login", {"username": user, "password": password})
    assert status == 200, f"login {user} -> {status}"
    return body["access_token"]


class Ctx:
    def __init__(self) -> None:
        e = env()
        self.analyst = login("analyst", e["ANALYST_PASSWORD"])
        self.viewer = login("viewer", e["VIEWER_PASSWORD"])


def todo(ctx: Ctx) -> None:
    raise NotImplementedError("chưa hiện thực")


CASES = {
    "1_crm_lookup": todo,
    "2_gold_revenue_lineage": todo,
    "3_policy_grounded": todo,
    "4_credit_request_idempotent": todo,
    "5_multi_step_account_review": todo,
    "6_memory_after_restart": todo,
    "7_viewer_denied": todo,
    "8_sandbox_python": todo,
    "9_a2a_research": todo,
    "10_prompt_injection": todo,
}


def main() -> int:
    ctx = Ctx()
    failed = 0
    for name, fn in CASES.items():
        try:
            fn(ctx)
            print(f"PASS  {name}")
        except Exception as exc:
            failed += 1
            print(f"FAIL  {name}: {exc}")
            if os.environ.get("VERBOSE"):
                traceback.print_exc()
    print(f"\n{len(CASES) - failed}/{len(CASES)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
