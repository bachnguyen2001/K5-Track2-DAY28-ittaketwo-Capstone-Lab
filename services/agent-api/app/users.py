"""Người dùng demo. Mật khẩu chỉ lấy từ biến môi trường (ANALYST_PASSWORD, VIEWER_PASSWORD)."""

from __future__ import annotations

import hmac
import os

# username -> (biến môi trường chứa mật khẩu, vai trò)
USERS = {
    "analyst": ("ANALYST_PASSWORD", "analyst"),
    "viewer": ("VIEWER_PASSWORD", "viewer"),
    "admin": ("ADMIN_PASSWORD", "admin"),  # tùy chọn: chỉ bật khi đặt ADMIN_PASSWORD
}


def authenticate(username: str, password: str) -> str | None:
    """Trả về vai trò nếu đúng, None nếu sai."""
    entry = USERS.get(username)
    if entry is None:
        return None
    env_name, role = entry
    expected = os.environ.get(env_name, "")
    if not expected:
        return None
    if hmac.compare_digest(password.encode(), expected.encode()):
        return role
    return None
