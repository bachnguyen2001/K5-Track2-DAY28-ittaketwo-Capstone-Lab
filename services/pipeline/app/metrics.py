from prometheus_client import Counter, Gauge

STEPS = Counter("day28_pipeline_steps_total", "Số lần chạy bước pipeline", ["step", "outcome"])
GOLD_VERSION = Gauge("day28_pipeline_gold_version", "Phiên bản Gold đã công bố")
PUBLISHED_SECONDS = Gauge("day28_pipeline_published_seconds", "Unix time lần publish gần nhất")
CDC_DELAY = Gauge("day28_pipeline_cdc_delay_seconds", "Độ trễ từ sự kiện nguồn mới nhất tới lúc publish")
CONTRACT_FAILURES = Counter("day28_pipeline_contract_failures_total", "Số kiểm tra hợp đồng không đạt", ["scope"])
QUARANTINED = Counter("day28_pipeline_quarantined_total", "Số lần/bản ghi bị quarantine", ["scope"])
