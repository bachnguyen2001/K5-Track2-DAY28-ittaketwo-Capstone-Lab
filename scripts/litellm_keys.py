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
KEYS = {  # biến -> (alias, ngân sách USD, model được dùng, MCP server được gọi qua gateway)
    "AGENT_LITELLM_KEY": ("agent-api", 1.0, ["llm", "embed"], ["data", "knowledge", "actions"]),
    "RESEARCH_LITELLM_KEY": ("research-agent", 0.5, ["llm", "embed"], []),
    "KNOWLEDGE_LITELLM_KEY": ("mcp-knowledge", 0.1, ["embed"], []),
    "PIPELINE_LITELLM_KEY": ("pipeline", 0.1, ["embed"], []),
}


def _post(path: str, body: dict, master: str) -> dict:
    req = urllib.request.Request(f"{LITELLM}{path}", data=json.dumps(body).encode(),
                                 headers={"Authorization": f"Bearer {master}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def _valid(key: str, master: str) -> bool:
    """Key còn trong DB LiteLLM? (sau `make down` volume mất, key trong .env thành vô hiệu)."""
    req = urllib.request.Request(f"{LITELLM}/key/info?key={key}", headers={"Authorization": f"Bearer {master}"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status == 200
    except Exception:
        return False


def main() -> bool:
    """Trả True nếu vừa tạo key mới."""
    lines = ENV.read_text(encoding="utf-8").splitlines()
    env = dict(l.split("=", 1) for l in lines if "=" in l and not l.startswith("#"))
    master = env["LITELLM_MASTER_KEY"]
    created = False
    for var, (alias, budget, models, mcp) in KEYS.items():
        spec = {"key_alias": alias, "max_budget": budget, "models": models,
                "object_permission": {"mcp_servers": mcp}}
        if env.get(var) and _valid(env[var], master):
            _post("/key/update", {"key": env[var], **spec}, master)  # đồng bộ quyền nếu cấu hình đổi
            print(f"{var}: exists, permissions synced")
            continue
        env[var] = _post("/key/generate", spec, master)["key"]
        print(f"{var}: created ({alias}, {budget} USD, mcp={mcp})")
        created = True
    out = [f"{l.split('=', 1)[0]}={env[l.split('=', 1)[0]]}" if "=" in l and not l.startswith("#") else l for l in lines]
    ENV.write_text("\n".join(out) + "\n", encoding="utf-8", newline="\n")
    return created


if __name__ == "__main__":
    main()
