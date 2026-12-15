import time

import jwt
import pytest

from day28common.auth import (
    ISSUER,
    AuthError,
    Forbidden,
    allowed_doc_roles,
    issue_token,
    require_tool,
    verify_token,
)


def test_roundtrip():
    c = verify_token(issue_token("analyst", "analyst"))
    assert (c.sub, c.role) == ("analyst", "analyst")


def test_rejects_none_alg():
    token = jwt.encode({"iss": ISSUER, "sub": "x", "role": "admin", "iat": 0, "exp": 2**31}, key="", algorithm="none")
    with pytest.raises(AuthError):
        verify_token(token)


def test_rejects_expired_and_wrong_issuer():
    import os
    secret = os.environ["JWT_SECRET"]
    now = int(time.time())
    expired = jwt.encode({"iss": ISSUER, "sub": "x", "role": "viewer", "iat": now - 20, "exp": now - 10}, secret, "HS256")
    other = jwt.encode({"iss": "evil", "sub": "x", "role": "viewer", "iat": now, "exp": now + 60}, secret, "HS256")
    missing_role = jwt.encode({"iss": ISSUER, "sub": "x", "iat": now, "exp": now + 60}, secret, "HS256")
    for t in (expired, other, missing_role):
        with pytest.raises(AuthError):
            verify_token(t)


def test_unknown_role_forbidden():
    import os
    now = int(time.time())
    t = jwt.encode({"iss": ISSUER, "sub": "x", "role": "root", "iat": now, "exp": now + 60}, os.environ["JWT_SECRET"], "HS256")
    with pytest.raises(Forbidden):
        verify_token(t)


@pytest.mark.parametrize("role,tool,allowed", [
    ("viewer", "read_crm", True),
    ("viewer", "read_erp", False),
    ("viewer", "create_credit_request", False),
    ("viewer", "ask_research_agent", False),
    ("analyst", "create_credit_request", True),
    ("research", "search_documents", True),
    ("research", "read_crm", False),
])
def test_matrix(role, tool, allowed):
    claims = verify_token(issue_token("u", role))
    if allowed:
        require_tool(claims, tool)
    else:
        with pytest.raises(Forbidden):
            require_tool(claims, tool)


def test_doc_roles():
    assert allowed_doc_roles("viewer") == ["viewer"]
    assert allowed_doc_roles("analyst") == ["viewer", "analyst"]
    assert allowed_doc_roles("research") == ["viewer"]
