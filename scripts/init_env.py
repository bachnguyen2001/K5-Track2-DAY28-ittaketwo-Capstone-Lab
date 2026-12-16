"""Sinh .env từ .env.example: mỗi biến bí mật rỗng -> giá trị ngẫu nhiên. Không ghi đè .env đã có.

    python scripts/init_env.py           # tạo .env và .secrets/
    python scripts/init_env.py --force   # sinh lại (mất dữ liệu nếu volume đã khởi tạo bằng mật khẩu cũ!)
"""

from __future__ import annotations

import base64
import os
import secrets
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXAMPLE, ENV, SECRETS = ROOT / ".env.example", ROOT / ".env", ROOT / ".secrets"

# Biến điền sau (virtual key LiteLLM) hoặc có định dạng riêng
SKIP = {"AGENT_LITELLM_KEY", "RESEARCH_LITELLM_KEY", "KNOWLEDGE_LITELLM_KEY", "PIPELINE_LITELLM_KEY", "SANDBOX_RUNTIME",
        "LLM_MODEL", "LLM_API_KEY"}
SPECIAL = {
    "LANGFUSE_ENCRYPTION_KEY": lambda: secrets.token_hex(32),  # 64 hex
    "AIRFLOW_FERNET_KEY": lambda: base64.urlsafe_b64encode(os.urandom(32)).decode(),
    "LANGFUSE_PUBLIC_KEY": lambda: "pk-lf-" + secrets.token_hex(16),
    "LANGFUSE_SECRET_KEY": lambda: "sk-lf-" + secrets.token_hex(16),
    "LITELLM_MASTER_KEY": lambda: "sk-" + secrets.token_hex(24),
}


def _fill(line: str) -> str:
    if "=" in line and not line.lstrip().startswith("#"):
        key, val = line.split("=", 1)
        if not val and key not in SKIP:
            val = SPECIAL.get(key, lambda: secrets.token_hex(16))()
        line = f"{key}={val}"
    return line


def _parse(text: str) -> dict[str, str]:
    return dict(l.split("=", 1) for l in text.splitlines() if "=" in l and not l.lstrip().startswith("#"))


def main() -> None:
    example = EXAMPLE.read_text(encoding="utf-8").splitlines()
    if ENV.exists() and "--force" not in sys.argv:
        # Giữ nguyên giá trị cũ; chỉ nối thêm biến mới xuất hiện trong .env.example (vd LLM_MODEL, LLM_API_KEY).
        text = ENV.read_text(encoding="utf-8")
        have = _parse(text)
        new = [_fill(l) for l in example if "=" in l and not l.lstrip().startswith("#") and l.split("=", 1)[0] not in have]
        if new:
            ENV.write_text(text.rstrip("\n") + "\n\n" + "\n".join(new) + "\n", encoding="utf-8", newline="\n")
            print("added to .env: " + ", ".join(l.split("=", 1)[0] for l in new))
        else:
            print(".env already exists - keep it (use --force to regenerate)")
    else:
        ENV.write_text("\n".join(_fill(l) for l in example) + "\n", encoding="utf-8", newline="\n")
        print("wrote .env (mode 600)")
    os.chmod(ENV, 0o600)

    env = _parse(ENV.read_text(encoding="utf-8"))
    SECRETS.mkdir(exist_ok=True)
    (SECRETS / "qdrant_api_key").write_text(env["QDRANT_API_KEY"], encoding="utf-8", newline="\n")
    print("wrote .secrets/qdrant_api_key")
    if not (env.get("LLM_MODEL") and env.get("LLM_API_KEY")):
        print("WARNING: LLM_MODEL / LLM_API_KEY in .env are empty - fill them in yourself")


if __name__ == "__main__":
    main()
