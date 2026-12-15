"""Tạo virtual key LiteLLM có ngân sách cho từng service rồi ghi vào .env (chạy khi LiteLLM đã healthy).

    python scripts/litellm_keys.py
Idempotent: biến đã có giá trị thì bỏ qua.
"""

from __future__ import annotations

import json
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENV = ROOT / ".env"
LITELLM = "http://127.0.0.1:28108"
KEYS = {  # biến -> (alias, ngân sách USD, model được dùng)
    "AGENT_LITELLM_KEY": ("agent-api", 1.0, ["llm", "embed"]),
    "RESEARCH_LITELLM_KEY": ("research-agent", 0.5, ["llm", "embed"]),
    "KNOWLEDGE_LITELLM_KEY": ("mcp-knowledge", 0.1, ["embed"]),
    "PIPELINE_LITELLM_KEY": ("pipeline", 0.1, ["embed"]),
}


def main() -> None:
    lines = ENV.read_text(encoding="utf-8").splitlines()
    env = dict(l.split("=", 1) for l in lines if "=" in l and not l.startswith("#"))
    master = env["LITELLM_MASTER_KEY"]
    for var, (alias, budget, models) in KEYS.items():
        if env.get(var):
            print(f"{var}: exists, skip")
            continue
        req = urllib.request.Request(
            f"{LITELLM}/key/generate",
            data=json.dumps({"key_alias": alias, "max_budget": budget, "models": models}).encode(),
            headers={"Authorization": f"Bearer {master}", "Content-Type": "application/json"},
        )
        env[var] = json.load(urllib.request.urlopen(req))["key"]
        print(f"{var}: created ({alias}, {budget} USD)")
    out = [f"{l.split('=', 1)[0]}={env[l.split('=', 1)[0]]}" if "=" in l and not l.startswith("#") else l for l in lines]
    ENV.write_text("\n".join(out) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
