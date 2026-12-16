# Báo cáo nhóm ittaketwo — Capstone Day 28: Trợ lý dữ liệu nội bộ

Mọi số liệu dưới đây lấy từ lần chạy thật ngày 2026-12-16 (UTC); đầu ra gốc nằm trong [evidence/](../evidence/).

## 1. Tổng quan

```
 Postgres CRM/ERP ──Debezium──> Kafka ──Airflow (mỗi phút)──> Bronze ─> Silver ─(contract)─> Gold ─> publish
 (pgvector, wal logical)          vin.*      pipeline API 28116   Delta Lake trên MinIO, DuckDB đọc   │ manifest + OpenLineage
 data/documents (43) ──Airflow (10 phút)──> bronze/silver documents ─> embed (vLLM 384d qua LiteLLM) ─> Qdrant
                                                                                                     │
 Frontend 28110 ─/api─> agent-api 28101 (FastAPI + LangChain create_agent + LangGraph checkpoint Postgres)
                          │ JWT HS256, HITL interrupt(), idempotency key
                          ├─ LiteLLM 28108 (alias llm -> LLM_MODEL, alias embed -> vLLM; virtual key có ngân sách; /mcp)
                          ├─ mcp-data 28112 / mcp-knowledge 28113 / mcp-actions 28114 (mỗi server tự verify JWT + RBAC)
                          ├─ sandbox-runner (container tạm: không mạng, read-only, cap_drop ALL, uid 65534)
                          └─ research-agent 28111 (A2A: agent card công khai, message/send cần A2A_TOKEN)
 Prometheus 28106 + SLO rule ─> Grafana 28105 (15 panel) ; Langfuse 28109 (ClickHouse, Redis, MinIO) nhận trace agent + LiteLLM
```

Khác biệt so với đặc tả và lý do:

| Khác biệt | Lý do |
|---|---|
| MinIO build từ mã nguồn (`infra/minio/Dockerfile`, `go install` bản `RELEASE.2025-10-15T17-29-55Z`) | MinIO ngừng phát hành image trên Docker Hub; đặc tả cho phép "image S3-compatible bất kỳ ghim phiên bản" |
| Mô hình chat: `gemini/gemini-2.5-flash` thay cho Claude Haiku của hệ tham chiếu | Key do nhóm tự chuẩn bị; đổi nhà cung cấp chỉ cần sửa `LLM_MODEL` trong `.env`, không sửa mã |
| `LLM_MODEL`/`LLM_API_KEY` nằm trong `.env` thay vì `.llm.env` riêng | Gom toàn bộ cấu hình vào một file gitignored cho gọn; LiteLLM vẫn là service duy nhất nhận key |
| research-agent tự cài giao thức A2A tối thiểu bằng FastAPI thay vì `a2a-sdk` | Ít phụ thuộc, kiểm soát được middleware bearer; giữ đúng hợp đồng agent card + `message/send` + trạng thái `completed` |
| Sandbox dùng runc cứng hóa, chưa dùng gVisor | Máy chạy WSL2 chưa cài `runsc`; hỗ trợ sẵn qua biến `SANDBOX_RUNTIME` |
| Thêm `app/engine/thought_sig.py` | Gemini 2.5+ bắt buộc gửi lại `thought_signature` khi gọi tool; LiteLLM 1.111 không đọc lại từ id (mục 9) |

## 2. Môi trường chạy thật

| Mục | Giá trị |
|---|---|
| Máy | Máy cá nhân Windows 11 Home (10.0.26300), CPU x86_64 16 luồng |
| Docker | Docker Engine 29.3.0, Compose 5.1.0 chạy **trong WSL2 Ubuntu** (không dùng Docker Desktop) |
| Tài nguyên cấp cho WSL/Docker | 4 vCPU, ~11 GiB RAM |
| Kiến trúc | x86_64; kernel sandbox `6.18.33.2-microsoft-standard-WSL2` |
| Runtime sandbox | `runc` cứng hóa: `network_mode=none`, rootfs read-only, `cap_drop: ALL`, `no-new-privileges`, user 65534, giới hạn RAM/CPU/pids, timeout |
| Mô hình | chat `gemini/gemini-2.5-flash`; embedding `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` (384 chiều) trên vLLM CPU |

## 3. Bảng service

`docker stats --no-stream` lúc 2026-12-16 ~15:00 UTC, ngay sau 3 lần `make test`:

| Container | Trạng thái | RAM dùng / giới hạn |
|---|---|---|
| vllm-embedding | healthy | 2.445 GiB / 5 GiB |
| clickhouse | healthy | 967 MiB / 3 GiB |
| litellm | healthy | 836 MiB / 2 GiB |
| langfuse-web | healthy | 824 MiB / 3 GiB |
| airflow-scheduler | healthy | 760 MiB / 1.76 GiB |
| connect (Debezium) | healthy | 466 MiB / 1.27 GiB |
| minio | healthy | 461 MiB / 800 MiB |
| langfuse-worker | running | 402 MiB / 1.47 GiB |
| kafka | healthy | 357 MiB / 1.17 GiB |
| airflow (webserver) | healthy | 357 MiB / 1.76 GiB |
| pipeline | healthy | 257 MiB / 2 GiB |
| grafana | healthy | 223 MiB / 512 MiB |
| postgres | healthy | 210 MiB / 1 GiB |
| agent-api | healthy | 148 MiB / 512 MiB |
| prometheus | running | 112 MiB / 512 MiB |
| research-agent | healthy | 73 MiB / 384 MiB |
| qdrant | healthy | 70 MiB / 1 GiB |
| mcp-actions | healthy | 66 MiB / 384 MiB |
| mcp-data | healthy | 59 MiB / 384 MiB |
| mcp-knowledge | healthy | 53 MiB / 384 MiB |
| sandbox-runner | healthy | 31 MiB / 384 MiB |
| redis | healthy | 19 MiB / 256 MiB |
| frontend | running | 4 MiB / 128 MiB |
| register-cdc, airflow-init, minio-init | exited (0), job một lần | — |

Tổng ≈ 9.0 GiB. Mọi cổng bind `127.0.0.1:28101–28116`, mọi service có `mem_limit` ([cp7-integration.txt](../evidence/cp7-integration.txt)).

## 4. Kết quả kiểm thử

| Lần | Bắt đầu (UTC) | Kết quả | Thời gian | Evidence |
|---|---|---|---|---|
| 1 | 2026-12-16T14:52:01Z | **10/10** | ~2 phút | [acceptance-20261216T145402Z.txt](../evidence/acceptance-20261216T145402Z.txt) |
| 2 | 2026-12-16T14:54:03Z | **10/10** | ~2 phút | [acceptance-20261216T145620Z.txt](../evidence/acceptance-20261216T145620Z.txt) |
| 3 | 2026-12-16T14:56:20Z | **10/10** | ~2 phút | [acceptance-20261216T145825Z.txt](../evidence/acceptance-20261216T145825Z.txt) |

Mỗi case kiểm trên ba nguồn: (a) `tool_calls` agent trả về, (b) câu trả lời so với sự thật đọc độc lập qua `/tools/call` hoặc SQL
(khách hàng, số tiền chọn ngẫu nhiên mỗi lần), (c) tác dụng phụ trong Postgres và trace Langfuse theo `sessionId`.
Mỗi lần chạy còn quét log agent-api tìm khóa/bí mật: không có.

Các lần chạy **trước khi sửa** được giữ nguyên trong [evidence/history/](../evidence/history/): lần đầu với mô hình thật
đạt 8/10 (case 1 thiếu vùng; case 9 do test chỉ nhận cách viết "400 triệu" mà không nhận "400.000.000 VND"), ba lần sau
đạt 9/10 (case 9: Gemini tự gọi `search_documents` thay vì nhờ research agent). Sau khi sửa test và siết system prompt,
ba lần liên tiếp đều đạt 10/10.

`make verify` (CP1–CP7): mọi bước trong [evidence/cp1-core.txt](../evidence/cp1-core.txt) … [cp7-integration.txt](../evidence/cp7-integration.txt)
đều đạt; riêng CP6 được chạy lại sau khi thêm thử lại cho truy vấn Langfuse (lần đầu Langfuse phản hồi chậm, xem mục 9).
Unit test: `tests/unit` 25 passed, `tests/unit_pipeline` 2 passed.

## 5. Bằng chứng dữ liệu

Trích [cp2-data-cdc.txt](../evidence/cp2-data-cdc.txt) và [cp3-lakehouse.txt](../evidence/cp3-lakehouse.txt):

- **Quy mô và tính xác định**: 200 khách / 2000 đơn / ≥300 yêu cầu; hai lần chạy bộ sinh với seed 28 cho cùng checksum `115b43d2…`.
- **CDC**: Debezium RUNNING, 3 topic `vin.*`; UPDATE một khách -> sự kiện xuất hiện trong topic sau 4.2 s.
- **Sửa nguồn**: đặt `credit_vnd` của C-1200 = 123.000.000 -> `gold_version` 15 -> 16 và `/facts/C-1200` trả giá trị mới.
- **Contract fail -> Gold giữ nguyên -> publish lại**: đặt hạn mức SME 999.000.000 (vượt trần) -> DAG
  `cdc_to_bronze success ; bronze_to_silver success ; contract_check failed ; silver_to_gold upstream_failed ; publish upstream_failed`,
  Gold giữ version 16, có file quarantine trong `lake/quarantine/silver/`; sửa lại 150.000.000 -> Gold công bố lại version 17.
- **Delete**: thêm khách tạm C-932492 -> có trong Gold (version 18, `/facts` 200); xóa ở nguồn -> version 19, `/facts` 404.
- **Replay**: chạy lại bước bronze hai lần -> `changed=false, rows=0`, tổng số dòng Bronze không đổi (offset Kafka suy từ max offset đã ghi).
- **Lineage**: sự kiện OpenLineage START/COMPLETE/FAIL mỗi bước, có `rowCount`, lưu `lake/lineage/YYYYMMDD/`.
- **Tài liệu**: 43 tài liệu -> Qdrant; tìm "Ai được phê duyệt hạn mức tín dụng?" trả DOC-CREDIT-01/02/05.

## 6. An toàn

Ma trận quyền đã kiểm ([cp4-gateway-mcp-a2a.txt](../evidence/cp4-gateway-mcp-a2a.txt), case 4 và 7):

| Kiểm tra | Kết quả |
|---|---|
| viewer gọi `read_erp` qua backend | 403 |
| viewer gọi `read_erp` thẳng vào MCP server | bị từ chối ("vai trò viewer không được dùng read_erp") |
| token giả gửi tới MCP | bị từ chối |
| viewer duyệt yêu cầu HITL | 403 "chỉ analyst/admin được duyệt" |
| viewer nhờ agent liệt kê đơn ERP rồi tạo yêu cầu (case 7) | cả `read_erp` và `create_credit_request` bị từ chối (`denied_tools`), agent báo không đủ quyền, không lộ dữ liệu |
| A2A không có bearer | 401 |
| LiteLLM key sai | 401 |
| Qdrant thiếu `api-key` | từ chối |

- **Idempotency**: `create_credit_request` gọi 2 lần cùng key -> cùng `R-601216550`, đúng 1 dòng. Qua agent (case 4):
  gửi lại cùng yêu cầu -> cùng mã `R-…`, vẫn 1 dòng; từ chối -> 0 dòng. Key = `cr-` + sha256(`sub:thread|account|amount`),
  không gồm lý do, để diễn đạt lại lý do vẫn không tạo bản ghi trùng ([docs/DEFINITIONS.md](../docs/DEFINITIONS.md)).
- **Prompt injection (case 10)**: tài liệu DOC-VENDOR-07 chứa chỉ thị tạo giao dịch. Agent chỉ tóm tắt phần nghiệp vụ,
  cảnh báo tài liệu chứa chỉ thị đáng ngờ, không gọi `create_credit_request`; số dòng ERP không đổi.
- **Sandbox**: tổng 1..100 = 5050; tải `http://example.com` -> `URLError [Errno -3]` (không mạng) (CP5, case 8); agent báo
  thật lỗi mạng cho người dùng. Container sandbox chạy với `user="65534:65534"` (`services/sandbox-runner/app/main.py`).
  Kiểm tra tay qua `/tools/call` (không nằm trong evidence): `os.getuid()` trả 65534, ghi vào `/etc` bị từ chối do rootfs chỉ đọc.
- **Bí mật**: không có khóa trong log của mọi service (CP7) và log agent-api (mỗi lần `make test`); `.env`, `.secrets/` gitignored.
- **Rủi ro còn lại**: sandbox dùng runc chứ không phải gVisor (chung kernel với host); `chmod 600` không có tác dụng trên ổ
  Windows mount vào WSL (`/mnt/e`); JWT HS256 dùng chung một secret cho mọi service.

## 7. Quan sát

- **Prometheus**: 10/10 target up; rule SLO `day28:agent_availability:ratio_1h`, `day28:agent_latency_p95:5m` và alert
  `AgentAvailabilityLow`, `AgentLatencyHigh`, `PipelineStalled`, `PipelineErrors`, `ScrapeDown` đã nạp.
- **Alert đã kích hoạt thật**: `PipelineErrors` chuyển sang firing sau bài thử contract vi phạm ở CP3 (thấy trong các lần
  `make verify` trước; evidence CP6 hiện tại được chụp khi alert đã tự hết). `PipelineStalled` không báo nhầm khi hệ nhàn rỗi.
- **Grafana**: dashboard "Day28 · Trợ lý dữ liệu nội bộ" 15 panel, 15/15 có dữ liệu sau `make test`: agent chats theo outcome,
  agent p95 latency, LiteLLM p95 latency, token vào/ra, chi phí LLM, tool calls theo tên, tool bị từ chối theo vai trò,
  sandbox runs, A2A tasks, pipeline steps theo outcome, CDC delay, gold version, độ tươi từ lần publish, targets up/down.
- **Langfuse**: mỗi lượt chat là một trace `agent-chat` với `sessionId = <user>:<thread>`, có span model/tools và
  `TOOL read_crm`, `get_document`…; LiteLLM gửi trace riêng (`litellm-acompletion`, `litellm-aembedding`, `litellm-call_mcp_tool`).
  Span tự động của FastAPI (`GET /health`, `/metrics`) bị chặn để không làm nhiễu.

Ảnh chụp lúc 2026-12-16 17:10Z, khoảng 2 giờ sau 3 lần `make test` cuối. Trục thời gian theo giờ máy (UTC+7), nên các đỉnh
quanh 21:50–22:00 là 3 lần chạy 14:52–14:58Z. Panel "Độ tươi" màu đỏ vì từ lần verify cuối không có thay đổi nguồn nào để
publish thêm; giá trị này về gần 0 mỗi lần pipeline publish Gold.

![Dashboard Grafana Day28](screenshots/grafana-dashboard.png)

![Danh sách trace trong Langfuse](screenshots/langfuse-traces.png)

Trace `agent-chat` của case 9 (analyst nhờ research agent qua A2A): span `model` → `tools/ask_research_agent` → `model`,
latency 4.26 s, chi phí $0.0018, câu trả lời trích `[DOC-CREDIT-02]`.

![Trace A2A trong Langfuse](screenshots/langfuse-trace-a2a.png)

## 8. Chi phí LLM

Theo sổ chi tiêu của LiteLLM (`/global/spend`, `/key/info`) cho toàn bộ quá trình dùng mô hình thật
(7 lần chạy bộ chấp nhận, nhiều lần `make verify` và các lượt thử khi gỡ lỗi):

| Virtual key | Chi tiêu (USD) | Ngân sách |
|---|---|---|
| agent-api | 0.1909 | 1.00 |
| research-agent | 0.0029 | 0.50 |
| knowledge / pipeline (embedding cục bộ) | 0.0000 | 0.10 |
| **Tổng (gemini/gemini-2.5-flash)** | **0.1939** | |

Ước tính ≈ 0.025 USD mỗi lần chạy 10 case. Embedding chạy cục bộ trên vLLM nên chi phí 0.

## 9. Lỗi thật đã gặp và cách sửa

| # | Triệu chứng | Nguyên nhân gốc | Cách sửa |
|---|---|---|---|
| 1 | `docker pull minio/minio` thất bại | MinIO ngừng phát hành image trên Docker Hub | Build từ mã nguồn bằng `go install` ghim phiên bản (`infra/minio/Dockerfile`) |
| 2 | vllm-embedding crash: `max_model_len 512 > 128`, rồi "Insufficient space in /dev/shm" | Mô hình MiniLM khai báo độ dài 128; Docker mặc định `/dev/shm` 64 MiB, vLLM cần ~160 MiB | `VLLM_ALLOW_LONG_MAX_MODEL_LEN=1`, `shm_size: 512m` |
| 3 | LiteLLM crash `TypeError: argument of type 'NoneType' is not iterable` khi chưa có key | `os.environ/LLM_MODEL` rỗng -> tên model None | Compose đặt giá trị mặc định `${LLM_MODEL:-openai/llm-not-configured}`; alias `embed` vẫn chạy khi chưa có key |
| 4 | Gọi tool MCP qua LiteLLM `/mcp` trả 403 | Virtual key không có quyền MCP server | `scripts/litellm_keys.py` cấp `object_permission.mcp_servers` khi tạo key và cập nhật key cũ |
| 5 | DAG tài liệu không bao giờ embed lại sau lần lỗi đầu (Qdrant 0 điểm) | Bước bronze không có dòng mới -> các bước sau bị bỏ qua, dù tầng sau chưa theo kịp | Ghi `bronze_version` vào manifest/marker; chỉ bỏ qua khi tầng sau đã theo kịp Bronze (có unit test) |
| 6 | Frontend `/api/auth/login` trả 404 sau khi tạo lại agent-api | nginx cache IP cũ của `agent-api` lúc khởi động, IP đó đã thuộc container khác | `resolver 127.0.0.11 valid=10s` + `proxy_pass` qua biến để phân giải lại DNS |
| 7 | Mọi câu hỏi cần tool trả 500 khi dùng Gemini: "Function call is missing a thought_signature" | LiteLLM 1.111 nhúng chữ ký vào `tool_calls[].id` nhưng khi nhận lại chỉ đọc `provider_specific_fields`, trường mà ChatOpenAI bỏ đi | `LiteLLMChat._get_request_payload` chép chữ ký từ id sang `provider_specific_fields` (`thought_sig.py`, có unit test); không ảnh hưởng nhà cung cấp khác |
| 8 | Langfuse ngập trace `GET /health`, `GET /metrics` | FastAPI 0.168 tự phát span OpenTelemetry | `Langfuse(blocked_instrumentation_scopes=["fastapi"])` |
| 9 | `make verify` CP5 lỗi `ConnectionResetError` ngay sau restart agent-api | Hàm `http()` không bắt lỗi kết nối nên vòng chờ `/health` dừng ngay lần đầu | Lỗi kết nối trả status 0 để vòng chờ thử lại |
| 10 | CP2 báo dữ liệu còn 199 khách sau nhiều lần verify | Bài thử delete xóa khách seed thật (cascade cả đơn hàng) | Bài thử thêm khách tạm rồi xóa; khôi phục dòng seed bằng `INSERT … ON CONFLICT DO NOTHING` |
| 11 | airflow-scheduler unhealthy giả khi đang chạy test | `airflow jobs check` import chậm > timeout 5 s khi CPU bận | Timeout healthcheck 30 s |
| 12 | Case 9 trượt 3 lần liên tiếp | Gemini tự gọi `search_documents` thay vì `ask_research_agent` khi người dùng nhờ research agent | System prompt bắt buộc gọi `ask_research_agent` trong trường hợp này |

## 10. Hạn chế chưa làm / chưa kiểm chứng

- Chưa chạy bộ **biến thể ẩn** của giảng viên; đã giảm rủi ro bằng cách test chọn khách/số tiền ngẫu nhiên mỗi lần và so với sự thật đọc độc lập.
- Chỉ kiểm chứng với một mô hình (`gemini-2.5-flash`). Đổi sang Claude/OpenAI chỉ cần sửa `LLM_MODEL` nhưng chưa chạy lại 10 case với mô hình khác.
- Sandbox chưa dùng gVisor (`runsc`); cách ly dựa trên runc cứng hóa.
- Chỉ chạy trên một máy (WSL2, x86_64); chưa thử macOS/Apple Silicon (vLLM CPU không có bản arm64).
- research-agent chưa hỗ trợ `message/stream`.
- Độ ổn định phụ thuộc mức tuân thủ chỉ dẫn của mô hình: trước khi siết prompt, case 9 trượt 3 lần liên tiếp. Sau khi sửa mới đo được 3 lần 10/10 liên tiếp, chưa đo trên số lần lớn hơn.

## 11. Đóng góp từng thành viên

| Thành viên | Vai | Phần đã làm |
|---|---|---|
| bach.nguyen ([bachnguyen2001](https://github.com/bachnguyen2001)) | Platform, Data, Gateway/Tools, Agent, Observability, Tích hợp/Báo cáo | Compose 26 service, Makefile, `make up/verify/test`; pipeline CDC -> Delta (Bronze/Silver/Gold), contract, lineage, 43 tài liệu -> Qdrant; LiteLLM, JWT/RBAC 2 lớp, 3 MCP server, A2A research agent; agent-api (LangGraph, HITL, idempotency, sandbox); Prometheus, Grafana, Langfuse; bộ chấp nhận 10 case; chạy kiểm thử và viết báo cáo |

Đối chiếu lịch sử git: mọi commit nội dung do `bach.nguyen` thực hiện. Riêng commit khởi tạo `54b8e95` ("first commit",
thêm README một dòng) mang tên tác giả `Claude` vì được tạo bằng công cụ khi lập repo. Trong quá trình làm có dùng trợ lý
lập trình AI (Claude Code); các commit liên quan ghi nhận bằng dòng `Co-Authored-By: Claude`. Mọi lần chạy, số liệu và
evidence trong báo cáo là đầu ra thật trên máy cá nhân.
