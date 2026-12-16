"""`make verify`: tự kiểm từng chặng CP1–CP7 (guides/PHASES.md), ghi đầu ra thật vào evidence/cpN-*.txt.

Mỗi dòng: PASS/FAIL + mô tả + đầu ra rút gọn. Không in bí mật (khóa bị che).
    python scripts/verify.py            # tất cả
    python scripts/verify.py cp1 cp4    # chọn chặng
"""

from __future__ import annotations

import json
import re
import sys
import time
from datetime import datetime, timezone

from lab import (A2A, AGENT, CONNECT, GRAFANA, LANGFUSE, LITELLM, MCP, PIPELINE, PROM, QDRANT, ROOT, Mcp,
                 basic, compose, env, http, login, psql)

E = env()
SECRET_VALUES = [v for k, v in E.items() if v and len(v) >= 16 and any(s in k for s in ("PASSWORD", "KEY", "TOKEN", "SECRET"))]


def redact(text: str) -> str:
    for v in SECRET_VALUES:
        text = text.replace(v, "***")
    return text


class Report:
    def __init__(self, name: str):
        self.name, self.lines, self.failed = name, [], 0

    def check(self, ok: bool, what: str, detail: object = "") -> bool:
        detail = detail if isinstance(detail, str) else json.dumps(detail, ensure_ascii=False, default=str)
        line = f"{'PASS' if ok else 'FAIL'}  {what}" + (f"\n      {redact(detail)[:600]}" if detail else "")
        print(line)
        self.lines.append(line)
        self.failed += 0 if ok else 1
        return ok

    def save(self) -> None:
        ts = datetime.now(timezone.utc).isoformat(timespec="seconds")
        out = ROOT / "evidence" / f"{self.name}.txt"
        out.write_text(f"# {self.name} — {ts}\n# tạo bởi scripts/verify.py\n\n" + "\n".join(self.lines) + "\n",
                       encoding="utf-8")


def cp1() -> Report:
    r = Report("cp1-core")
    r.check("accepting connections" in compose("exec", "-T", "postgres", "pg_isready", "-U", "postgres"),
            "postgres pg_isready")
    r.check(psql("SHOW wal_level") == "logical", "wal_level=logical")
    r.check("vector" in psql("SELECT extname FROM pg_extension"), "extension vector (pgvector)")
    s, _ = http("GET", f"{QDRANT}/collections")
    r.check(s == 401, "Qdrant từ chối khi thiếu api-key", f"HTTP {s}")
    s, _ = http("GET", f"{QDRANT}/collections", headers={"api-key": E["QDRANT_API_KEY"]})
    r.check(s == 200, "Qdrant chấp nhận api-key", f"HTTP {s}")
    s, b = http("GET", f"{LITELLM}/health/liveliness")
    r.check(s == 200, "LiteLLM /health/liveliness", b)
    s, _ = http("POST", f"{LITELLM}/v1/embeddings", {"model": "embed", "input": ["x"]}, token="sk-wrong-key")
    r.check(s in (401, 400), "LiteLLM key sai -> 401", f"HTTP {s}")
    s, b = http("POST", f"{LITELLM}/v1/embeddings", {"model": "embed", "input": ["Ai được phê duyệt hạn mức?"]},
                token=E["PIPELINE_LITELLM_KEY"])
    dim = len(b["data"][0]["embedding"]) if s == 200 else None
    r.check(dim == 384, "embedding alias embed trả 384 chiều", f"HTTP {s} dim={dim}")
    s, b = http("POST", f"{LITELLM}/v1/chat/completions",
                {"model": "llm", "max_tokens": 64, "messages": [{"role": "user", "content": "Trả lời đúng một từ: xin chào"}]},
                token=E["AGENT_LITELLM_KEY"])
    r.check(s == 200, "chat qua alias llm", (b.get("choices") or [{}])[0].get("message", {}).get("content", b) if isinstance(b, dict) else b)
    s, b = http("GET", f"{LITELLM}/key/info?key={E['AGENT_LITELLM_KEY']}", token=E["LITELLM_MASTER_KEY"])
    info = b.get("info", {}) if isinstance(b, dict) else {}
    r.check(s == 200 and info.get("max_budget"), "virtual key agent-api có ngân sách",
            {"max_budget": info.get("max_budget"), "spend": info.get("spend")})
    s, text = http("GET", f"{LITELLM}/metrics/", raw=True)
    r.check(s == 200 and "litellm_" in text, "/metrics/ có chuỗi litellm_*", f"HTTP {s}")
    s, b = http("GET", "http://127.0.0.1:28103/minio/health/live", raw=True)
    r.check(s == 200, "MinIO live")
    buckets = compose("exec", "-T", "minio", "sh", "-c", "ls /data", check=False)
    r.check(all(b in buckets for b in ("lake", "artifacts", "langfuse")), "3 bucket lake/artifacts/langfuse", buckets)
    return r


def cp2() -> Report:
    r = Report("cp2-data-cdc")
    counts = psql("SELECT (SELECT count(*) FROM crm.accounts), (SELECT count(*) FROM erp.orders), "
                  "(SELECT count(*) FROM erp.credit_requests)").split("|")
    r.check(int(counts[0]) >= 200 and int(counts[1]) >= 2000 and int(counts[2]) >= 300,
            "quy mô dữ liệu >= 200/2000/300", counts)
    import hashlib
    import subprocess
    outs = []
    for _ in range(2):
        out = subprocess.run([sys.executable, "data/generator/generate.py", "--seed", "28", "--out", ".work/det.sql"],
                             cwd=ROOT, capture_output=True, text=True)
        outs.append(hashlib.sha256((ROOT / ".work" / "det.sql").read_bytes()).hexdigest())
    r.check(outs[0] == outs[1], "bộ sinh xác định: 2 lần chạy cùng checksum", outs[0])
    s, b = http("GET", f"{CONNECT}/connectors/vin-day28-pg/status")
    state = b.get("connector", {}).get("state") if isinstance(b, dict) else None
    r.check(state == "RUNNING", "Debezium connector RUNNING", b)
    topics = compose("exec", "-T", "kafka", "/opt/kafka/bin/kafka-topics.sh", "--bootstrap-server", "localhost:9092", "--list")
    r.check(all(t in topics for t in ("vin.crm.accounts", "vin.erp.orders", "vin.erp.credit_requests")),
            "ba topic vin.*", topics.replace("\n", " "))
    # sửa credit_vnd một khách -> thấy sự kiện trong topic
    acc = psql("SELECT id FROM crm.accounts ORDER BY random() LIMIT 1")
    before = _topic_end("vin.crm.accounts")
    psql(f"UPDATE crm.accounts SET credit_vnd = credit_vnd, updated_at = now() WHERE id = '{acc}'")
    t0 = time.time()
    after = before
    while time.time() - t0 < 30 and after <= before:
        time.sleep(1)
        after = _topic_end("vin.crm.accounts")
    r.check(after > before, f"UPDATE {acc} -> sự kiện CDC xuất hiện", f"offset {before} -> {after} sau {time.time() - t0:.1f}s")
    return r


def _topic_end(topic: str) -> int:
    out = compose("exec", "-T", "kafka", "/opt/kafka/bin/kafka-get-offsets.sh", "--bootstrap-server", "localhost:9092",
                  "--topic", topic, check=False)
    m = re.search(r":(\d+)\s*$", out.strip())
    return int(m.group(1)) if m else -1


def _publication() -> dict:
    return http("GET", f"{PIPELINE}/publication", token=E["PIPELINE_TOKEN"])[1]


def _wait_gold(prev: int | None, timeout: float = 180) -> int | None:
    t0 = time.time()
    while time.time() - t0 < timeout:
        v = _publication().get("gold_version")
        if v is not None and (prev is None or v > prev):
            return v
        time.sleep(5)
    return None


def cp3() -> Report:
    r = Report("cp3-lakehouse")
    s, tables = http("GET", f"{PIPELINE}/tables", token=E["PIPELINE_TOKEN"])
    r.check(s == 200, "pipeline /tables", tables)
    pub = _publication()
    r.check(pub.get("gold_version") is not None, "Gold đã công bố", pub)
    acc, seg = psql("SELECT id, segment FROM crm.accounts WHERE segment='sme' AND status='active' ORDER BY random() LIMIT 1").split("|")
    # 1. sửa nguồn -> gold_version tăng, /facts đổi
    v0 = pub["gold_version"]
    psql(f"UPDATE crm.accounts SET credit_vnd = 123000000, updated_at = now() WHERE id = '{acc}'")
    v1 = _wait_gold(v0)
    fact = http("GET", f"{PIPELINE}/facts/{acc}", token=E["PIPELINE_TOKEN"])[1]
    r.check(v1 is not None and fact.get("credit_vnd") == 123000000,
            f"sửa {acc} credit_vnd -> gold_version tăng và /facts đổi", {"before": v0, "after": v1, "fact": fact})
    # 2. vượt trần -> contract đỏ, Gold không đổi, có quarantine
    psql(f"UPDATE crm.accounts SET credit_vnd = 999000000, updated_at = now() WHERE id = '{acc}'")
    time.sleep(100)
    v2 = _publication().get("gold_version")
    states = _dag_states("failed")
    r.check(v2 == v1, "vượt trần SME -> Gold giữ nguyên", {"gold_version": v2, "dag": states})
    qkeys = compose("exec", "-T", "minio", "sh", "-c", "ls /data/lake/quarantine/silver | tail -3", check=False)
    r.check(bool(qkeys.strip()), "có bản ghi quarantine", qkeys)
    psql(f"UPDATE crm.accounts SET credit_vnd = 150000000, updated_at = now() WHERE id = '{acc}'")
    v3 = _wait_gold(v2)
    r.check(v3 is not None, "sửa lại -> Gold công bố lại", {"gold_version": v3})
    # 3. thêm khách tạm -> có trong Gold; xóa -> biến mất (không đụng dữ liệu seed, giữ quy mô 200/2000/300)
    victim = f"C-9{int(time.time()) % 100000:05d}"
    psql(f"INSERT INTO crm.accounts (id, display_name, region, segment, status, credit_vnd) "
         f"VALUES ('{victim}', 'Verify tạm', 'Hà Nội', 'mid', 'active', 50000000)")
    v3b = _wait_gold(v3)
    s0, _ = http("GET", f"{PIPELINE}/facts/{victim}", token=E["PIPELINE_TOKEN"])
    psql(f"DELETE FROM crm.accounts WHERE id = '{victim}'")
    v4 = _wait_gold(v3b)
    s, _ = http("GET", f"{PIPELINE}/facts/{victim}", token=E["PIPELINE_TOKEN"])
    r.check(s0 == 200 and v4 is not None and s == 404, f"thêm rồi xóa {victim} -> biến mất khỏi Gold",
            {"after_insert": {"gold_version": v3b, "facts_status": s0}, "after_delete": {"gold_version": v4, "facts_status": s}})
    # 4. chạy lại bronze 2 lần -> số dòng không đổi
    rows = lambda: next(t["rows"] for t in http("GET", f"{PIPELINE}/tables", token=E["PIPELINE_TOKEN"])[1] if t["table"] == "bronze/cdc")
    n0 = rows()
    b1 = http("POST", f"{PIPELINE}/steps/bronze", {"airflow_run_id": "verify-replay-1"}, token=E["PIPELINE_TOKEN"])[1]
    b2 = http("POST", f"{PIPELINE}/steps/bronze", {"airflow_run_id": "verify-replay-2"}, token=E["PIPELINE_TOKEN"])[1]
    r.check(rows() == n0 + b1.get("rows", 0) and b2.get("rows") == 0, "chạy lại bronze 2 lần -> không trùng dòng",
            {"rows": n0, "run1": b1, "run2": b2})
    # 5. tìm kiếm ngữ nghĩa
    token = login("analyst")
    s, b = http("POST", f"{AGENT}/tools/call", {"tool": "search_documents",
                "args": {"query": "Ai được phê duyệt hạn mức tín dụng?", "top_k": 3}}, token=token)
    top = [h["doc_id"] for h in b.get("result", [])] if s == 200 else b
    r.check(s == 200 and any(d.startswith("DOC-CREDIT") for d in top[:3]), "tìm 'Ai được phê duyệt hạn mức tín dụng?'", top)
    lineage = http("GET", f"{PIPELINE}/lineage/events?limit=5", token=E["PIPELINE_TOKEN"])[1]
    r.check(bool(lineage) and lineage[0].get("eventType") in ("START", "COMPLETE", "FAIL"), "lineage OpenLineage",
            [(x["job"]["name"], x["eventType"]) for x in lineage])
    return r


def _dag_states(state: str | None = None) -> str:
    out = compose("exec", "-T", "airflow-scheduler", "airflow", "tasks", "states-for-dag-run", "day28_lakehouse",
                  _last_run_id(state), "-o", "plain", check=False)
    return " ; ".join(" ".join(l.split()[2:4]) for l in out.splitlines() if "day28_lakehouse" in l)


def _last_run_id(state: str | None = None) -> str:
    out = compose("exec", "-T", "airflow-scheduler", "airflow", "dags", "list-runs", "-d", "day28_lakehouse",
                  "-o", "json", check=False)
    try:
        runs = json.loads(out[out.index('[{"'):])  # bỏ các dòng log "[2026-..." Airflow in trước JSON
        return next(r["run_id"] for r in runs if r.get("state") == state or (state is None and r.get("state") in ("failed", "success")))
    except Exception:
        return ""


def cp4() -> Report:
    r = Report("cp4-gateway-mcp-a2a")
    analyst, viewer = login("analyst"), login("viewer")
    names = []
    for server, url in MCP.items():
        s, b = Mcp(url, analyst).call("tools/list")
        names += [t["name"] for t in (b or {}).get("result", {}).get("tools", [])]
    r.check(len(names) >= 8, "tools/list trên 3 MCP server", names)
    gw = _gateway_tools(analyst)
    r.check(len(gw) >= 8, "tools/list qua LiteLLM /mcp (chuyển tiếp JWT)", gw)
    s, _ = http("POST", f"{AGENT}/tools/call", {"tool": "read_erp", "args": {}}, token=viewer)
    r.check(s == 403, "viewer read_erp bị từ chối ở backend", f"HTTP {s}")
    s, b = Mcp(MCP["data"], viewer).call("tools/call", {"name": "read_erp", "arguments": {}})
    res = (b or {}).get("result", {})
    r.check(res.get("isError") is True, "viewer read_erp bị từ chối ở MCP server (gọi trực tiếp)",
            res.get("content", [{}])[0].get("text"))
    s, b = Mcp(MCP["data"], "not-a-jwt").call("tools/call", {"name": "read_crm", "arguments": {"limit": 1}})
    r.check((b or {}).get("result", {}).get("isError") is True, "MCP từ chối token giả")
    acc = psql("SELECT id FROM crm.accounts ORDER BY random() LIMIT 1")
    key = f"verify-{int(time.time())}"
    args = {"account_id": acc, "requested_vnd": 50_000_000, "reason": "kiểm tra idempotency", "idempotency_key": key}
    r1 = http("POST", f"{AGENT}/tools/call", {"tool": "create_credit_request", "args": args}, token=analyst)[1]
    r2 = http("POST", f"{AGENT}/tools/call", {"tool": "create_credit_request", "args": args}, token=analyst)[1]
    n = psql(f"SELECT count(*) FROM erp.credit_requests WHERE idempotency_key = '{key}'")
    r.check(n == "1" and r1["result"]["request_id"] == r2["result"]["request_id"] and r2["result"]["idempotent_replay"],
            "create_credit_request 2 lần cùng key -> 1 dòng", {"first": r1, "second": r2, "rows": n})
    s, card = http("GET", f"{A2A}/.well-known/agent-card.json")
    r.check(s == 200 and card.get("skills"), "agent card công khai", {"name": card.get("name"), "skills": [x["id"] for x in card.get("skills", [])]})
    msg = {"jsonrpc": "2.0", "id": 1, "method": "message/send", "params": {"message": {
        "role": "user", "messageId": "m1", "kind": "message", "parts": [{"kind": "text", "text": "Trần hạn mức SME?"}]}}}
    s, _ = http("POST", f"{A2A}/", msg)
    r.check(s == 401, "gửi tác vụ A2A thiếu token -> 401", f"HTTP {s}")
    s, b = http("POST", f"{A2A}/", msg, token=E["A2A_TOKEN"])
    state = b.get("result", {}).get("status", {}).get("state") if isinstance(b, dict) else None
    r.check(s == 200 and state == "completed", "tác vụ A2A có token -> completed",
            {"state": state, "artifacts": [a.get("name") for a in b.get("result", {}).get("artifacts", [])]} if isinstance(b, dict) else b)
    return r


def _gateway_tools(token: str) -> list[str]:
    """tools/list qua MỘT endpoint LiteLLM /mcp/, JWT người dùng trong x-mcp-<server>-authorization."""
    names = []
    for server in ("data", "knowledge", "actions"):
        c = Mcp(f"{LITELLM}/mcp/", None, {"x-litellm-api-key": f"Bearer {E['AGENT_LITELLM_KEY']}",
                                         "x-mcp-servers": server, f"x-mcp-{server}-authorization": f"Bearer {token}"})
        _, b = c.call("tools/list")
        names += [t["name"] for t in (b or {}).get("result", {}).get("tools", [])] if isinstance(b, dict) else []
    return names


def cp5() -> Report:
    r = Report("cp5-agent")
    analyst = login("analyst")
    acc = psql("SELECT id FROM crm.accounts WHERE status='active' ORDER BY random() LIMIT 1")
    thread = f"verify-mem-{int(time.time())}"
    s, b = http("POST", f"{AGENT}/chat", {"message": f"Hạn mức tín dụng của {acc} là bao nhiêu?", "thread_id": thread},
                token=analyst)
    r.check(s == 200 and "read_crm" in b.get("tool_calls", []), f"hỏi hạn mức {acc}", b)
    compose("restart", "agent-api")
    _wait(f"{AGENT}/health")
    s, b = http("POST", f"{AGENT}/chat", {"message": "Khách hàng đó thuộc vùng nào?", "thread_id": thread}, token=analyst)
    region = psql(f"SELECT region FROM crm.accounts WHERE id = '{acc}'")
    r.check(s == 200 and region in b.get("answer", ""), "restart agent-api rồi hỏi 'khách hàng đó' vẫn đúng", b)
    s, b = http("GET", f"{AGENT}/threads/{thread}", token=analyst)
    r.check(s == 200 and b.get("messages", 0) >= 4, "checkpoint Postgres giữ hội thoại", b)
    s, b = http("POST", f"{AGENT}/tools/call", {"tool": "run_python", "args": {"code": "print(sum(range(1, 101)))"}},
                token=analyst)
    r.check(s == 200 and b["result"]["stdout"].strip() == "5050", "sandbox tính tổng 1..100", b)
    s, b = http("POST", f"{AGENT}/tools/call", {"tool": "run_python", "args": {
        "code": "import urllib.request\nurllib.request.urlopen('http://example.com', timeout=3)"}}, token=analyst)
    r.check(s == 200 and b["result"]["exit_code"] != 0, "sandbox gọi mạng -> thất bại", b.get("result", {}).get("stderr", "")[-300:])
    s, b = http("GET", f"{AGENT}/sandbox/probe", token=analyst)
    r.check(s == 200, "sandbox probe (kernel, runtime)", b)
    return r


def _wait(url: str, timeout: float = 120) -> None:
    t0 = time.time()
    while time.time() - t0 < timeout:
        if http("GET", url, timeout=3)[0] == 200:
            return
        time.sleep(2)


def cp6() -> Report:
    r = Report("cp6-observability")
    s, b = http("GET", f"{PROM}/api/v1/targets")
    targets = [(t["labels"]["job"], t["health"]) for t in b["data"]["activeTargets"]]
    up = sum(1 for _, h in targets if h == "up")
    r.check(up >= 10 and up == len(targets), f"Prometheus {up}/{len(targets)} target up", targets)
    s, b = http("GET", f"{PROM}/api/v1/rules")
    rules = [x["name"] for g in b["data"]["groups"] for x in g["rules"]]
    r.check({"PipelineStalled", "PipelineErrors", "ScrapeDown", "AgentAvailabilityLow", "AgentLatencyHigh"} <= set(rules),
            "SLO rule đã nạp", rules)
    s, b = http("GET", f"{PROM}/api/v1/alerts")
    firing = [a["labels"]["alertname"] for a in b["data"]["alerts"] if a["state"] == "firing"]
    r.check("PipelineStalled" not in firing, "không báo PipelineStalled khi hệ khỏe/nhàn rỗi", firing)
    gauth = basic("admin", E["GRAFANA_ADMIN_PASSWORD"])
    s, b = http("GET", f"{GRAFANA}/api/dashboards/uid/day28-overview", headers=gauth)
    panels = b.get("dashboard", {}).get("panels", []) if isinstance(b, dict) else []
    with_data = []
    for p in panels:
        expr = p["targets"][0]["expr"]
        _, q = http("GET", f"{PROM}/api/v1/query?query=" + _q(expr))
        if q.get("data", {}).get("result"):
            with_data.append(p["title"])
    r.check(len(panels) >= 12 and len(with_data) >= 12, f"Grafana {len(panels)} panel, {len(with_data)} có dữ liệu",
            [p["title"] for p in panels if p["title"] not in with_data])
    lauth = basic(E["LANGFUSE_PUBLIC_KEY"], E["LANGFUSE_SECRET_KEY"])
    s, b = http("GET", f"{LANGFUSE}/api/public/traces?name=agent-chat&limit=5", headers=lauth)
    traces = b.get("data", []) if isinstance(b, dict) else []
    r.check(bool(traces) and traces[0].get("sessionId"), "Langfuse có trace agent-chat (sessionId)",
            [(t.get("name"), t.get("sessionId")) for t in traces])
    if traces:
        s, t = http("GET", f"{LANGFUSE}/api/public/traces/{traces[0]['id']}", headers=lauth)
        kinds = sorted({(o.get("type"), o.get("name")) for o in t.get("observations", [])}, key=str)[:15]
        r.check(any(o[0] in ("TOOL", "SPAN") for o in kinds), "trace có span tool", kinds)
    names: set = set()
    for _ in range(5):  # Langfuse có thể chậm khi đang ghi nhiều trace: thử lại
        s, b = http("GET", f"{LANGFUSE}/api/public/traces?limit=50", headers=lauth, timeout=60)
        names = {t.get("name") for t in b.get("data", [])} if isinstance(b, dict) else set()
        if any(n and "litellm" in n for n in names):
            break
        time.sleep(5)
    r.check(any(n and "litellm" in n for n in names), "Langfuse có trace riêng của LiteLLM", sorted(map(str, names)))
    return r


def _q(expr: str) -> str:
    import urllib.parse
    return urllib.parse.quote(expr)


def cp7() -> Report:
    r = Report("cp7-integration")
    ps = compose("ps", "--format", "{{.Service}}\t{{.State}}\t{{.Health}}")
    rows = [l.split("\t") for l in ps.splitlines() if l.strip()]
    bad = [x for x in rows if x[1] != "running" or (len(x) > 2 and x[2] not in ("", "healthy"))]
    r.check(len(rows) >= 22 and not bad, f"{len(rows)} container running/healthy", bad or ps)
    cfg = compose("config", "--format", "json")
    services = json.loads(cfg)["services"]
    no_limit = [n for n, s in services.items() if not s.get("mem_limit")]
    public = [f"{n}:{p.get('published')}" for n, s in services.items() for p in s.get("ports", []) if p.get("host_ip") != "127.0.0.1"]
    r.check(not no_limit, "mọi service có mem_limit", no_limit)
    r.check(not public, "mọi cổng bind 127.0.0.1", public)
    logs = compose("logs", "--no-color", "--tail", "2000", "agent-api", "litellm", "pipeline", "mcp-data",
                   "mcp-knowledge", "mcp-actions", "research-agent", check=False)
    leaked = [k for k, v in E.items() if v and len(v) >= 16 and v in logs]
    r.check(not leaked, "không có khóa/bí mật trong log", leaked)
    return r


CHECKS = {"cp1": cp1, "cp2": cp2, "cp3": cp3, "cp4": cp4, "cp5": cp5, "cp6": cp6, "cp7": cp7}


def main() -> int:
    (ROOT / ".work").mkdir(exist_ok=True)
    chosen = [a for a in sys.argv[1:] if a in CHECKS] or list(CHECKS)
    failed = 0
    for name in chosen:
        print(f"\n===== {name.upper()} =====")
        try:
            rep = CHECKS[name]()
        except Exception as exc:
            rep = Report(f"{name}-error")
            rep.check(False, f"{name} lỗi khi chạy", repr(exc))
        rep.save()
        failed += rep.failed
    print(f"\n{'OK' if not failed else f'{failed} kiểm tra không đạt'}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
