from __future__ import annotations

from .base import AgentEngine


def build_engine(mode: str) -> AgentEngine:
    if mode == "langgraph":
        from .langgraph_engine import LangGraphEngine

        return LangGraphEngine()
    from .stub import StubEngine

    return StubEngine()
