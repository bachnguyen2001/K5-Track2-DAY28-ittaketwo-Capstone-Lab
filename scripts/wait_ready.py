"""Chờ các endpoint trên host sẵn sàng (thay cho `docker compose up --wait`, vốn treo vì service chạy một lần).

    python scripts/wait_ready.py            # chờ tối đa 10 phút
    PROFILES="core agents" python scripts/wait_ready.py   # chỉ chờ service của các profile này
"""

from __future__ import annotations

import sys
import time
import urllib.error
import urllib.request

CHECKS = {
    "agent-api": "http://127.0.0.1:28101/health",
    "airflow": "http://127.0.0.1:28102/health",
    "minio": "http://127.0.0.1:28103/minio/health/live",
    "grafana": "http://127.0.0.1:28105/api/health",
    "prometheus": "http://127.0.0.1:28106/-/ready",
    "litellm": "http://127.0.0.1:28108/health/liveliness",
    "langfuse": "http://127.0.0.1:28109/api/public/health",
    "frontend": "http://127.0.0.1:28110/",
    "research-agent": "http://127.0.0.1:28111/.well-known/agent-card.json",
    "mcp-data": "http://127.0.0.1:28112/health",
    "mcp-knowledge": "http://127.0.0.1:28113/health",
    "mcp-actions": "http://127.0.0.1:28114/health",
    "connect": "http://127.0.0.1:28115/connectors",
    "pipeline": "http://127.0.0.1:28116/health",
}


def ok(url: str) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=3) as r:
            return r.status < 400
    except (urllib.error.URLError, OSError):
        return False


PROFILE_OF = {
    "agent-api": "agents", "airflow": "data", "minio": "core", "grafana": "observability",
    "prometheus": "observability", "litellm": "core", "langfuse": "observability", "frontend": "ui",
    "research-agent": "agents", "mcp-data": "agents", "mcp-knowledge": "agents", "mcp-actions": "agents",
    "connect": "data", "pipeline": "data",
}


def main(timeout: float = 600) -> int:
    import os

    profiles = set(os.environ.get("PROFILES", "core data agents observability ui").split())
    pending = {k: v for k, v in CHECKS.items() if PROFILE_OF[k] in profiles}
    deadline = time.monotonic() + timeout
    while pending and time.monotonic() < deadline:
        for name, url in list(pending.items()):
            if ok(url):
                print(f"  ready  {name}")
                pending.pop(name)
        if pending:
            time.sleep(3)
    for name in pending:
        print(f"  NOT READY  {name}  ({CHECKS[name]})")
    return 1 if pending else 0


if __name__ == "__main__":
    sys.exit(main())
