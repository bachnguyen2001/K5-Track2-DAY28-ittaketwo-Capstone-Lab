"""Tiện ích dùng chung cho verify/acceptance (chỉ thư viện chuẩn)."""

from __future__ import annotations

import base64
import json
import os
import subprocess
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
PROFILES = os.environ.get("PROFILES", "core data agents observability ui").split()
COMPOSE = ["docker", "compose", *[a for p in PROFILES for a in ("--profile", p)]]

AGENT = "http://127.0.0.1:28101"
PIPELINE = "http://127.0.0.1:28116"
QDRANT = "http://127.0.0.1:28107"
LITELLM = "http://127.0.0.1:28108"
LANGFUSE = "http://127.0.0.1:28109"
PROM = "http://127.0.0.1:28106"
GRAFANA = "http://127.0.0.1:28105"
CONNECT = "http://127.0.0.1:28115"
A2A = "http://127.0.0.1:28111"
MCP = {"data": "http://127.0.0.1:28112/mcp", "knowledge": "http://127.0.0.1:28113/mcp",
       "actions": "http://127.0.0.1:28114/mcp"}


def env() -> dict[str, str]:
    return dict(l.split("=", 1) for l in (ROOT / ".env").read_text(encoding="utf-8").splitlines()
                if "=" in l and not l.startswith("#"))


def http(method: str, url: str, body: Any = None, token: str | None = None,
         headers: dict[str, str] | None = None, timeout: float = 240, raw: bool = False) -> tuple[int, Any]:
    h = {"Content-Type": "application/json", **(headers or {})}
    if token:
        h["Authorization"] = f"Bearer {token}"
    data = (body if isinstance(body, bytes) else json.dumps(body).encode()) if body is not None else None
    req = urllib.request.Request(url, method=method, data=data, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            status, payload = r.status, r.read()
    except urllib.error.HTTPError as e:
        status, payload = e.code, e.read()
    except (urllib.error.URLError, OSError) as e:  # đang khởi động/restart: reset, refused, timeout -> status 0
        return 0, f"{type(e).__name__}: {e}"
    if raw:
        return status, payload.decode(errors="replace")
    try:
        return status, json.loads(payload or b"null")
    except json.JSONDecodeError:
        return status, payload.decode(errors="replace")


def basic(user: str, password: str) -> dict[str, str]:
    return {"Authorization": "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()}


def compose(*args: str, capture: bool = True, check: bool = True, input: str | None = None) -> str:
    res = subprocess.run([*COMPOSE, *args], cwd=ROOT, text=True, input=input, check=check,
                         stdout=subprocess.PIPE if capture else None, stderr=subprocess.STDOUT if capture else None)
    return (res.stdout or "").strip()


def psql(sql: str, db: str = "capstone") -> str:
    return compose("exec", "-T", "postgres", "psql", "-U", "postgres", "-d", db, "-At", "-F", "|", "-c", sql)


def login(user: str) -> str:
    status, body = http("POST", f"{AGENT}/auth/login",
                        {"username": user, "password": env()[f"{user.upper()}_PASSWORD"]})
    assert status == 200, f"login {user} -> {status} {body}"
    return body["access_token"]


class Mcp:
    """Client MCP streamable HTTP tối giản (JSON-RPC qua POST, đọc JSON hoặc SSE)."""

    def __init__(self, url: str, token: str | None, headers: dict[str, str] | None = None):
        self.url, self.token, self.session, self._id = url, token, None, 0
        self.headers = headers or {}

    def _post(self, payload: dict) -> tuple[int, Any]:
        h = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json", **self.headers}
        if self.token:
            h["Authorization"] = f"Bearer {self.token}"
        if self.session:
            h["mcp-session-id"] = self.session
        req = urllib.request.Request(self.url, method="POST", data=json.dumps(payload).encode(), headers=h)
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                self.session = r.headers.get("mcp-session-id") or self.session
                text = r.read().decode()
                status = r.status
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode(errors="replace")
        if not text:
            return status, None
        if text.lstrip().startswith("{"):
            return status, json.loads(text)
        data = [l[5:].strip() for l in text.splitlines() if l.startswith("data:")]
        return status, json.loads(data[-1]) if data else None

    def call(self, method: str, params: dict | None = None) -> tuple[int, Any]:
        if self.session is None and method != "initialize":
            self.call("initialize", {"protocolVersion": "2025-03-26", "capabilities": {},
                                     "clientInfo": {"name": "day28-verify", "version": "1"}})
            self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})
        self._id += 1
        return self._post({"jsonrpc": "2.0", "id": self._id, "method": method, "params": params or {}})
