"""Hợp đồng API của agent-api (docs/API-SPEC.md). Bộ chấp nhận gọi đúng các shape này."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class LoginRequest(BaseModel):
    username: str
    password: str


class LoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    role: str


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    thread_id: str | None = None


class ResumeRequest(BaseModel):
    thread_id: str
    approve: bool


class Interrupt(BaseModel):
    action: str
    account_id: str
    requested_vnd: int
    reason: str
    message: str


class ChatResponse(BaseModel):
    thread_id: str
    status: Literal["done", "approval_required"]
    answer: str
    tool_calls: list[str] = []
    denied_tools: list[str] = []
    interrupt: Interrupt | None = None


class ThreadInfo(BaseModel):
    thread_id: str
    messages: int
    checkpoint_id: str | None
    last: list[dict[str, Any]]


class ToolCallRequest(BaseModel):
    tool: str
    args: dict[str, Any] = {}


class ToolCallResponse(BaseModel):
    tool: str
    result: Any
