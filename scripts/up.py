"""`make up`: dựng toàn hệ từ máy trống, idempotent (gọi lại trên hệ đang chạy không hỏng gì).

Thứ tự: init-env -> compose up (compose tự chờ healthcheck theo depends_on) -> chờ endpoint ->
seed (chỉ khi bảng nguồn rỗng) -> virtual key LiteLLM (chỉ khi chưa có) -> nạp lại service dùng key ->
chờ Gold được công bố lần đầu và tài liệu vào Qdrant.
Chỉ dùng thư viện chuẩn Python.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import init_env  # noqa: E402
import litellm_keys  # noqa: E402
import wait_ready  # noqa: E402

PROFILES = os.environ.get("PROFILES", "core data agents observability ui").split()
COMPOSE = ["docker", "compose", *[a for p in PROFILES for a in ("--profile", p)]]


def sh(*args: str, check: bool = True, capture: bool = False, input: str | None = None) -> str:
    res = subprocess.run([*args], cwd=ROOT, check=check, text=True, input=input,
                         stdout=subprocess.PIPE if capture else None)
    return res.stdout or ""


def psql(sql: str) -> str:
    return sh(*COMPOSE, "exec", "-T", "postgres", "psql", "-U", "postgres", "-d", "capstone", "-At", "-c", sql,
              capture=True).strip()


def env() -> dict[str, str]:
    return dict(l.split("=", 1) for l in (ROOT / ".env").read_text(encoding="utf-8").splitlines()
                if "=" in l and not l.startswith("#"))


def get(url: str, token: str | None = None) -> dict | None:
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"} if token else {})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return json.loads(r.read())
    except Exception:
        return None


def main() -> int:
    init_env.main()
    if not (ROOT / "models" / "embed" / "config.json").exists():
        print("THIẾU mô hình embedding: chạy `make models` trước.")
        return 1
    if not (env().get("LLM_MODEL") and env().get("LLM_API_KEY")):
        print("CẢNH BÁO: LLM_MODEL/LLM_API_KEY trong .env còn trống — agent sẽ không gọi được mô hình.")

    print("==> docker compose up")
    sh(*COMPOSE, "up", "-d", "--build", "--remove-orphans")
    if wait_ready.main(timeout=900) != 0:
        return 1

    if psql("SELECT count(*) FROM crm.accounts") == "0":
        print("==> seed dữ liệu (seed=%s)" % os.environ.get("SEED", "28"))
        sh(sys.executable, "data/generator/generate.py", "--seed", os.environ.get("SEED", "28"),
           "--out", "data/seed/seed.sql")
        sql = (ROOT / "data" / "seed" / "seed.sql").read_text(encoding="utf-8")
        sh(*COMPOSE, "exec", "-T", "postgres", "psql", "-q", "-U", "postgres", "-d", "capstone",
           "-v", "ON_ERROR_STOP=1", input=sql)
    else:
        print("==> dữ liệu nguồn đã có, bỏ qua seed")

    if litellm_keys.main():  # có key mới -> nạp lại các service dùng key
        print("==> nạp lại service dùng virtual key")
        sh(*COMPOSE, "up", "-d", "agent-api", "research-agent", "mcp-knowledge", "pipeline")
        if wait_ready.main(timeout=300) != 0:
            return 1
        # chạy ngay DAG tài liệu (lần chạy lúc khởi động đã thiếu key embed)
        sh(*COMPOSE, "exec", "-T", "airflow-scheduler", "airflow", "dags", "trigger", "day28_documents", check=False)

    e = env()
    print("==> chờ Gold công bố lần đầu và tài liệu vào Qdrant (DAG chạy mỗi phút / 10 phút)")
    deadline = time.monotonic() + 600
    gold = docs = None
    while time.monotonic() < deadline:
        gold = (get("http://127.0.0.1:28116/publication", e["PIPELINE_TOKEN"]) or {}).get("gold_version")
        req = urllib.request.Request("http://127.0.0.1:28107/collections/docs", headers={"api-key": e["QDRANT_API_KEY"]})
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                docs = json.loads(r.read())["result"].get("points_count")
        except Exception:
            docs = None
        if gold is not None and docs:
            break
        time.sleep(10)
    print(f"    gold_version={gold}  qdrant docs={docs}")
    if gold is None or not docs:
        print("Chưa sẵn sàng hoàn toàn: xem Airflow http://127.0.0.1:28102")
        return 1
    print("==> xong. Frontend: http://127.0.0.1:28110  Grafana: http://127.0.0.1:28105  Langfuse: http://127.0.0.1:28109")
    return 0


if __name__ == "__main__":
    sys.exit(main())
