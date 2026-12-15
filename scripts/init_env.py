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
SKIP = {"AGENT_LITELLM_KEY", "RESEARCH_LITELLM_KEY", "KNOWLEDGE_LITELLM_KEY", "PIPELINE_LITELLM_KEY", "SANDBOX_RUNTIME"}
SPECIAL = {
    "LANGFUSE_ENCRYPTION_KEY": lambda: secrets.token_hex(32),  # 64 hex
    "AIRFLOW_FERNET_KEY": lambda: base64.urlsafe_b64encode(os.urandom(32)).decode(),
    "LANGFUSE_PUBLIC_KEY": lambda: "pk-lf-" + secrets.token_hex(16),
    "LANGFUSE_SECRET_KEY": lambda: "sk-lf-" + secrets.token_hex(16),
    "LITELLM_MASTER_KEY": lambda: "sk-" + secrets.token_hex(24),
}


def main() -> None:
    if ENV.exists() and "--force" not in sys.argv:
        print(".env already exists - keep it (use --force to regenerate)")
    else:
        out = []
        for line in EXAMPLE.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                key, val = line.split("=", 1)
                if not val and key not in SKIP:
                    val = SPECIAL.get(key, lambda: secrets.token_hex(16))()
                line = f"{key}={val}"
            out.append(line)
        ENV.write_text("\n".join(out) + "\n", encoding="utf-8")
        os.chmod(ENV, 0o600)
        print("wrote .env (mode 600)")

    env = dict(l.split("=", 1) for l in ENV.read_text(encoding="utf-8").splitlines() if "=" in l and not l.startswith("#"))
    SECRETS.mkdir(exist_ok=True)
    (SECRETS / "qdrant_api_key").write_text(env["QDRANT_API_KEY"], encoding="utf-8")
    print("wrote .secrets/qdrant_api_key")
    if not (ROOT / ".llm.env").exists():
        print("WARNING: missing .llm.env (LLM_MODEL, LLM_API_KEY) - create it yourself, chmod 600")


if __name__ == "__main__":
    main()
