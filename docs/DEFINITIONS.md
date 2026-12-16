# Định nghĩa nghiệp vụ của nhóm

Các định nghĩa dưới đây nhất quán giữa Gold (`gold/account_facts`), `serving.account_features` và câu trả lời của agent.
Bộ chấp nhận so sánh giá trị qua `query_gold` với `serving.account_features` (case 2).

| Chỉ số | Định nghĩa |
|---|---|
| Đơn xác nhận (`confirmed_orders`) | số đơn có `status IN ('confirmed','paid')` — đơn đã thanh toán chắc chắn đã được xác nhận |
| Doanh thu xác nhận (`confirmed_total_vnd`) | tổng `amount_vnd` của các đơn xác nhận ở trên |
| Đơn đã thanh toán (`paid_orders`) | số đơn `status = 'paid'` |
| Yêu cầu mở (`open_requests`) | số `erp.credit_requests` có `status = 'submitted'` |
| `gold_version` | version Delta của `gold/account_facts` đã **công bố** (ghi trong `manifests/latest.json`) |
| Độ trễ CDC | thời điểm publish − `source.ts_ms` lớn nhất trong Bronze |

## Lakehouse

- **Bronze** `bronze/cdc`: một dòng mỗi sự kiện Debezium (`topic, offset_id, key_id, op, after_json, source_ms`),
  chỉ nối thêm. Offset đã đọc = `max(offset_id)` trong Bronze và `quarantine/cdc` → chạy lại không trùng.
  Tombstone lưu với `op='t'` (Silver bỏ qua). Envelope sai → `quarantine/cdc`, không vào Bronze.
- **Silver**: bản mới nhất theo `key_id` (`ROW_NUMBER() OVER (PARTITION BY key_id ORDER BY offset_id DESC)`),
  bỏ `op='d'`.
- **Contract**: `contracts/silver.yaml` (18 check), `contracts/documents.yaml` (6 check). Báo cáo mỗi lần chạy trong
  `lake/contracts/<scope>/`, vi phạm → `lake/quarantine/<scope>/` + HTTP 422 → Airflow fail không retry.
- **Gold**: DuckDB trên Silver, ghi Delta (overwrite → version mới). **Publish** một transaction Postgres +
  `manifests/latest.json`. API đọc `/facts/{id}` luôn đọc Gold **tại phiên bản đã công bố**.

## Idempotency của yêu cầu nâng hạn mức

`idempotency_key = "cr-" + sha256("<sub>:<thread>|<account_id>|<requested_vnd>")[:40]` — ổn định theo ý định trong
một hội thoại. Khác pseudocode: **không** đưa `reason` vào khóa vì mô hình có thể diễn đạt lại lý do giữa hai lần gửi,
làm "gửi lại cùng yêu cầu" sinh dòng mới. Mã `R-<số>` suy ra từ khóa trong mcp-actions.
