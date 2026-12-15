import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def _token(client, user):
    r = client.post("/auth/login", json={"username": user, "password": f"{user}-pw"})
    assert r.status_code == 200
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_health(client):
    assert client.get("/health").json() == {"status": "ok"}


def test_login_wrong_password(client):
    assert client.post("/auth/login", json={"username": "analyst", "password": "nope"}).status_code == 401


def test_chat_requires_token(client):
    assert client.post("/chat", json={"message": "xin chào"}).status_code == 401


def test_approval_flow(client):
    analyst, viewer = _token(client, "analyst"), _token(client, "viewer")
    r = client.post("/chat", headers=analyst,
                    json={"message": "Tạo yêu cầu nâng hạn mức 500 triệu cho C-1001, lý do mở rộng", "thread_id": "t1"})
    body = r.json()
    assert body["status"] == "approval_required"
    assert body["interrupt"]["account_id"] == "C-1001"
    assert body["interrupt"]["requested_vnd"] == 500_000_000

    # viewer không được duyệt
    assert client.post("/chat/resume", headers=viewer, json={"thread_id": "t1", "approve": True}).status_code == 403

    r = client.post("/chat/resume", headers=analyst, json={"thread_id": "t1", "approve": True})
    assert r.json()["status"] == "done"
    assert "R-" in r.json()["answer"]


def test_viewer_denied_create(client):
    viewer = _token(client, "viewer")
    r = client.post("/chat", headers=viewer, json={"message": "Tạo yêu cầu nâng hạn mức 1 tỷ cho C-1002"})
    assert r.json()["denied_tools"] == ["create_credit_request"]


def test_threads_isolated(client):
    analyst, viewer = _token(client, "analyst"), _token(client, "viewer")
    client.post("/chat", headers=analyst, json={"message": "Hạn mức của C-1003?", "thread_id": "secret"})
    assert client.get("/threads/secret", headers=analyst).json()["messages"] >= 2
    assert client.get("/threads/secret", headers=viewer).status_code == 404


def test_tools_call_rbac(client):
    viewer = _token(client, "viewer")
    assert client.post("/tools/call", headers=viewer, json={"tool": "read_erp", "args": {}}).status_code == 403
    assert client.post("/tools/call", headers=viewer, json={"tool": "nope", "args": {}}).status_code == 404


def test_metrics_names(client):
    text = client.get("/metrics").text
    for name in ("day28_agent_chats_total", "day28_agent_chat_seconds", "day28_agent_tool_denied_total"):
        assert name in text
