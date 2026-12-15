# K5-Track2-DAY28 · ittaketwo · Trợ lý dữ liệu nội bộ

Capstone Day 28: nền tảng "trợ lý dữ liệu nội bộ" chạy bằng Docker Compose trên laptop. Đặc tả gốc lấy từ repo mẫu
(`docs/`, `guides/`, `pseudocode/`, `tests/ACCEPTANCE.md`, `RUBRIC.md`). Repo này là **bộ khung** (backend + frontend + hạ tầng)
để nhóm hoàn thiện theo 7 chặng trong [guides/PHASES.md](guides/PHASES.md).

## Chạy nhanh

**Chỉ backend + frontend, không cần Docker** (agent giả lập `AGENT_MODE=stub`, để phát triển giao diện):

```bash
python -m venv .venv && .venv/Scripts/pip install -r services/agent-api/requirements.txt -e services/common   # Linux/macOS: .venv/bin/pip
python scripts/init_env.py                    # sinh .env (mật khẩu analyst/viewer nằm ở đây)
make dev-backend                              # agent-api ở http://127.0.0.1:28101  (docs: /docs)
make dev-frontend                             # http://localhost:5173 (proxy /api -> 28101)
```

**Toàn hệ thống** (cần Docker Desktop >= 12 GiB RAM):

```bash
make init-env          # .env + .secrets/ ; tự tạo .llm.env (LLM_MODEL, LLM_API_KEY), chmod 600
make models            # tải mô hình embedding 384 chiều vào ./models/embed (một lần)
make up                # build + khởi động + chờ sẵn sàng
make seed              # sinh dữ liệu xác định và nạp Postgres
make litellm-keys      # virtual key có ngân sách -> .env, rồi `make up` lại
make test              # bộ chấp nhận 10 case
```

Đặt `AGENT_MODE=langgraph` trong `.env` để dùng agent thật (LangChain `create_agent` + LangGraph checkpoint Postgres).

## Cấu trúc

```
services/
  common/day28common/   JWT HS256, ma trận quyền TOOL_ROLES, /health, /metrics (dùng chung mọi service)
  agent-api/            FastAPI 28101: /auth/login, /chat, /chat/resume, /threads/{id}, /tools/call, /sandbox/probe
    app/engine/stub.py             agent giả lập (dev frontend, unit test)
    app/engine/langgraph_engine.py agent thật: tool + HITL interrupt + idempotency key  [TODO hoàn thiện]
  mcp-data/             MCP 28112: describe_dataset, read_crm, read_erp, query_gold, get_lineage
  mcp-knowledge/        MCP 28113: search_documents, get_document (Qdrant, lọc min_role trong truy vấn)
  mcp-actions/          MCP 28114: create_credit_request (idempotent, R-<số> suy từ key)
  pipeline/             FastAPI 28116: /steps/{bronze..docs_embed}, /publication, /facts/{id}...  [TODO: các bước]
  sandbox-runner/       chạy Python trong container tạm: không mạng, read-only, cap_drop ALL, user 65534
  research-agent/       A2A 28111: agent card công khai + JSON-RPC message/send (bearer A2A_TOKEN)
frontend/               React + Vite + TS: đăng nhập, chat, chip tool/denied, thẻ duyệt yêu cầu (nginx 28110)
infra/                  postgres init (vai trò, schema, publication), litellm, prometheus + SLO, grafana, debezium
airflow/dags/           day28_lakehouse (mỗi phút), day28_documents (mỗi 10 phút); 422 -> fail không retry
contracts/              data contract YAML (18 check Silver + 6 check tài liệu)
data/generator/         bộ sinh dữ liệu xác định (cùng seed -> cùng checksum) ; data/documents/ tài liệu mẫu
scripts/                init_env.py, litellm_keys.py, wait_ready.py
tests/unit/             unit test khung (`make unit`) ; tests/acceptance/ bộ chấp nhận [TODO]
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

## Đã có / còn phải làm

| Phần | Khung đã có | Việc còn lại (chủ sở hữu) |
|---|---|---|
| Platform | compose 26 service (gồm job một lần), mạng, mem_limit, healthcheck, Makefile, init-env | `make up` tự seed + tạo virtual key + restart; `make verify` |
| Data | schema + vai trò + publication, connector Debezium, DAG, contract YAML, generator, lineage | các bước Bronze/Silver/contract/Gold/publish, docs -> Qdrant, 40+ tài liệu |
| Gateway/Tools | JWT 2 lớp, 3 MCP server chạy được, LiteLLM config, A2A | đọc tool qua LiteLLM `/mcp`, tổng hợp research bằng LLM, kiểm thử |
| Agent | API đúng hợp đồng, stub engine, LangGraph engine (tool, HITL, idempotency), sandbox | Langfuse trace, prompt, 10 case |
| Observability | metrics bắt buộc, SLO rule, dashboard 15 panel | kiểm dữ liệu panel, bộ test chấp nhận |
| Frontend | login, nhiều thread, chip tool, thẻ duyệt, responsive, dark mode | xem chi tiết thread/trace (tùy chọn) |

## Quy tắc

Không commit `.env`, `.llm.env`, `.secrets/` (đã gitignore). Mỗi vai một nhánh, PR review chéo. Điền [TEAM.md](TEAM.md).
