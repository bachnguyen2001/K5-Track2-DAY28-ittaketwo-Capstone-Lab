from __future__ import annotations

import os
from dataclasses import dataclass, field


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default)


@dataclass(frozen=True)
class Settings:
    # "stub": agent giả lập (không cần LLM, dùng để phát triển frontend) ; "langgraph": agent thật
    agent_mode: str = field(default_factory=lambda: _env("AGENT_MODE", "stub"))
    litellm_url: str = field(default_factory=lambda: _env("LITELLM_URL", "http://litellm:4000"))
    litellm_key: str = field(default_factory=lambda: _env("AGENT_LITELLM_KEY"))
    llm_alias: str = field(default_factory=lambda: _env("LLM_ALIAS", "llm"))
    agent_db_dsn: str = field(default_factory=lambda: _env("AGENT_DB_DSN"))
    sandbox_url: str = field(default_factory=lambda: _env("SANDBOX_URL", "http://sandbox-runner:8000"))
    sandbox_token: str = field(default_factory=lambda: _env("SANDBOX_TOKEN"))
    research_url: str = field(default_factory=lambda: _env("RESEARCH_AGENT_URL", "http://research-agent:8000"))
    a2a_token: str = field(default_factory=lambda: _env("A2A_TOKEN"))
    token_ttl: int = field(default_factory=lambda: int(_env("TOKEN_TTL_SECONDS", "3600")))
    cors_origins: list[str] = field(
        default_factory=lambda: [o for o in _env("CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:28110").split(",") if o]
    )
    # Gọi MCP trực tiếp (dev) hoặc qua LiteLLM /mcp (đúng kiến trúc). Mỗi URL là endpoint streamable HTTP.
    mcp_urls: dict[str, str] = field(
        default_factory=lambda: {
            "data": _env("MCP_DATA_URL", "http://mcp-data:8000/mcp"),
            "knowledge": _env("MCP_KNOWLEDGE_URL", "http://mcp-knowledge:8000/mcp"),
            "actions": _env("MCP_ACTIONS_URL", "http://mcp-actions:8000/mcp"),
        }
    )


# Tool -> MCP server nào phục vụ. run_python / ask_research_agent là tool nội bộ của agent-api.
TOOL_SERVER = {
    "describe_dataset": "data",
    "read_crm": "data",
    "read_erp": "data",
    "query_gold": "data",
    "get_lineage": "data",
    "search_documents": "knowledge",
    "get_document": "knowledge",
    "create_credit_request": "actions",
}

settings = Settings()
