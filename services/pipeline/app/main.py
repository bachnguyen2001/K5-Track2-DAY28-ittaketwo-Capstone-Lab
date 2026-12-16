"""pipeline (28116, bearer PIPELINE_TOKEN) — Bronze -> Silver -> contract -> Gold -> publish.

Mỗi bước là một lời gọi HTTP idempotent do Airflow kích hoạt; dữ liệu không đi qua Airflow.
Trạng thái chỉ nằm trong Delta trên MinIO (bucket `lake`). Xem pseudocode/01-pipeline.md, 02-documents-qdrant.md.
"""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from day28common.web import add_health_and_metrics, static_token

from . import steps
from .lineage import lineage_run
from .metrics import STEPS



@asynccontextmanager
async def lifespan(_: FastAPI):
    steps.init_gauges()  # gauge lấy lại từ manifest sau khi restart
    yield


app = FastAPI(title="Day28 pipeline", version="1.0.0", lifespan=lifespan)
add_health_and_metrics(app)
auth = static_token("PIPELINE_TOKEN")


class StepRequest(BaseModel):
    airflow_run_id: str


@app.post("/steps/{step}", dependencies=[Depends(auth)])
def run_step(step: str, body: StepRequest):  # sync -> chạy trong threadpool, không chặn /health
    fn = steps.STEPS.get(step)
    if fn is None:
        raise HTTPException(status_code=404, detail=f"bước lạ: {step}")
    try:
        with lineage_run(step, body.airflow_run_id) as run:
            result = fn(body.airflow_run_id)
            run.output_rows = result.get("rows")
    except steps.ContractViolation as exc:
        STEPS.labels(step, "contract_failed").inc()
        # 422 -> Airflow KHÔNG retry; Gold giữ nguyên phiên bản đã công bố.
        return JSONResponse({"message": str(exc), "failed": exc.failed}, status_code=422)
    except Exception:
        STEPS.labels(step, "error").inc()
        raise
    STEPS.labels(step, "ok").inc()
    return result


@app.get("/publication", dependencies=[Depends(auth)])
def publication() -> dict:
    return steps.read_manifest()


@app.get("/facts/{account_id}", dependencies=[Depends(auth)])
def facts(account_id: str) -> dict:
    row = steps.read_account_fact(account_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"không có {account_id} trong Gold đã công bố")
    return row


@app.get("/gold/region_summary", dependencies=[Depends(auth)])
def region_summary() -> dict:
    return steps.read_region_summary()


@app.get("/tables", dependencies=[Depends(auth)])
def tables() -> list[dict]:
    return steps.describe_tables()


@app.get("/lineage/events", dependencies=[Depends(auth)])
def lineage_events(limit: int = 20) -> list[dict]:
    return steps.read_lineage(max(1, min(limit, 200)))
