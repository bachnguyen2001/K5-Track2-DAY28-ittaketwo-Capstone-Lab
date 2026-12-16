# K5-Track2-DAY28 · ittaketwo · Trợ lý dữ liệu nội bộ

Capstone Day 28: nền tảng "trợ lý dữ liệu nội bộ" chạy bằng Docker Compose trên laptop. Đặc tả gốc lấy từ repo mẫu
(`docs/`, `guides/`, `pseudocode/`, `tests/ACCEPTANCE.md`, `RUBRIC.md`). Toàn bộ 7 chặng trong [guides/PHASES.md](guides/PHASES.md)
đã hoàn thiện và chạy thật: `make verify` đạt CP1–CP7, `make test` đạt 10/10 ba lần liên tiếp
(evidence trong [evidence/](evidence/), báo cáo ở [submission/REPORT.md](submission/REPORT.md)).

## Chạy nhanh

**Chỉ backend + frontend, không cần Docker** (agent giả lập `AGENT_MODE=stub`, để phát triển giao diện):

```bash
python -m venv .venv && .venv/Scripts/pip install -r services/agent-api/requirements.txt -e services/common   # Linux/macOS: .venv/bin/pip
python scripts/init_env.py                    # sinh .env (mật khẩu analyst/viewer nằm ở đây)
make dev-backend                              # agent-api ở http://127.0.0.1:28101  (docs: /docs)
make dev-frontend                             # http://localhost:5173 (proxy /api -> 28101)
```

**Toàn hệ thống** (Docker Engine >= 11 GiB RAM, 4 CPU; đã kiểm trên Windows 11 + WSL2 Ubuntu, Docker 29.3 chạy trong WSL,
không cần Docker Desktop). Chạy các lệnh trong shell Linux/WSL tại thư mục repo:

```bash
make init-env          # sinh .env (mode 600) + .secrets/ ; mọi mật khẩu/khóa nội bộ tự sinh ngẫu nhiên
# Mở .env, điền 2 dòng duy nhất cần nhập tay (key của nhóm/giảng viên):
#   LLM_MODEL=gemini/gemini-2.5-flash        # hoặc openrouter/anthropic/claude-haiku-4.5, anthropic/..., openai/...
#   LLM_API_KEY=...
make models            # tải mô hình embedding 384 chiều vào ./models/embed (một lần, ~480 MB)
make up                # build + khởi động + chờ sẵn sàng + seed lần đầu + virtual key LiteLLM + chờ Gold công bố
make verify            # tự kiểm CP1–CP7 -> evidence/cpN-*.txt
make test              # bộ chấp nhận 10 case -> evidence/acceptance-<thời điểm>.txt
```

Đổi model/nhà cung cấp: sửa `LLM_MODEL`/`LLM_API_KEY` trong `.env` rồi `docker compose up -d litellm`
(biến môi trường chỉ được đọc khi tạo container). Gemini 2.5+ cần gửi lại `thought_signature` khi gọi tool:
agent-api đã xử lý trong `app/engine/thought_sig.py`.

MinIO không còn phát hành image trên Docker Hub nên được build từ mã nguồn (`infra/minio/Dockerfile`, `go install` bản
`RELEASE.2025-10-15T17-29-55Z`); `make up` tự build.

**Giao diện quan sát** (mật khẩu lấy trong `.env`): Langfuse 28109 (`admin@example.invalid` / `LANGFUSE_INIT_USER_PASSWORD`),
Grafana 28105 (`admin` / `GRAFANA_ADMIN_PASSWORD`), Airflow 28102 (`admin` / `AIRFLOW_ADMIN_PASSWORD`),
MinIO console 28104 (`minio` / `MINIO_ROOT_PASSWORD`), LiteLLM UI 28108/ui (`admin` / `LITELLM_MASTER_KEY`),
Prometheus 28106, frontend 28110 (`analyst` / `ANALYST_PASSWORD`, `viewer` / `VIEWER_PASSWORD`).

## Cấu trúc

```
services/
  common/day28common/   JWT HS256, ma trận quyền TOOL_ROLES, /health, /metrics (dùng chung mọi service)
  agent-api/            FastAPI 28101: /auth/login, /chat, /chat/resume, /threads/{id}, /tools/call, /sandbox/probe
    app/engine/stub.py             agent giả lập (dev frontend, unit test)
    app/engine/langgraph_engine.py agent thật: tool MCP + HITL interrupt + idempotency key + Langfuse
    app/engine/thought_sig.py      giữ thought signature của Gemini qua LiteLLM
  mcp-data/             MCP 28112: describe_dataset, read_crm, read_erp, query_gold, get_lineage
  mcp-knowledge/        MCP 28113: search_documents, get_document (Qdrant, lọc min_role trong truy vấn)
  mcp-actions/          MCP 28114: create_credit_request (idempotent, R-<số> suy từ key)
  pipeline/             FastAPI 28116: /steps/{bronze..docs_embed}, /publication, /facts/{id}; Delta trên MinIO
  sandbox-runner/       chạy Python trong container tạm: không mạng, read-only, cap_drop ALL, user 65534
  research-agent/       A2A 28111: agent card công khai + JSON-RPC message/send (bearer A2A_TOKEN), tổng hợp bằng LLM
frontend/               React + Vite + TS: đăng nhập, chat, chip tool/denied, thẻ duyệt yêu cầu (nginx 28110)
infra/                  minio (build từ nguồn), postgres init (vai trò, schema, publication), litellm, prometheus + SLO, grafana, debezium
airflow/dags/           day28_lakehouse (mỗi phút), day28_documents (mỗi 10 phút); 422 -> fail không retry
contracts/              data contract YAML (18 check Silver + 6 check tài liệu)
data/generator/         bộ sinh dữ liệu xác định (cùng seed -> cùng checksum) ; data/documents/ 43 tài liệu (có 1 tài liệu cài prompt injection)
scripts/                init_env.py, litellm_keys.py, wait_ready.py, up.py (`make up`), verify.py (`make verify`), lab.py
tests/unit/             unit test (`make unit`) ; tests/acceptance/run_acceptance.py bộ chấp nhận 10 case (`make test`)
docs/DEFINITIONS.md     định nghĩa chỉ số (doanh thu xác nhận, yêu cầu mở, gold_version, CDC delay)
evidence/               đầu ra thật của make verify / make test ; evidence/history/ các lần chạy lỗi trước khi sửa
```

## Cổng (chỉ bind 127.0.0.1)

| Cổng | Service | Cổng | Service |
|---|---|---|---|
| 28101 | agent-api | 28109 | langfuse-web |
| 28102 | airflow | 28110 | frontend |
| 28103 / 28104 | minio API / console | 28111 | research-agent (A2A) |
| 28105 | grafana | 28112 / 28113 / 28114 | mcp-data / knowledge / actions |
| 28106 | prometheus | 28115 | debezium connect |
| 28107 | qdrant | 28116 | pipeline |
| 28108 | litellm | | |

Profile compose: `core`, `data`, `agents`, `observability`, `ui` — bật một phần bằng `make up PROFILES="core agents ui"`.

## Trạng thái

| Phần | Kết quả kiểm chứng (evidence/) |
|---|---|
| Platform | 23 service chạy + 3 job một lần thoát 0; mọi service có `mem_limit`, mọi cổng bind 127.0.0.1 (CP7) |
| Data | 200/2000/300 dòng, CDC < 10 s, Gold tăng version khi nguồn đổi, contract đỏ giữ Gold + quarantine, xóa -> 404, replay không trùng, lineage (CP2, CP3) |
| Gateway/Tools | 8 tool qua 3 MCP server và qua LiteLLM `/mcp`; RBAC 2 lớp; idempotency 1 dòng; A2A completed (CP4) |
| Agent | nhớ sau restart, HITL viewer 403, sandbox không mạng/read-only; 10/10 case × 3 lần (CP5, `make test`) |
| Observability | 10/10 target, SLO rule, 15/15 panel có dữ liệu, trace agent-chat + LiteLLM trên Langfuse (CP6) |

## Quy tắc

Không commit `.env`, `.secrets/` (đã gitignore). Mỗi vai một nhánh, PR review chéo. Điền [TEAM.md](TEAM.md).
