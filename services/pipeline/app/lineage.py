"""OpenLineage RunEvent START/COMPLETE/FAIL cho mỗi bước -> lineage/YYYYMMDD/*.json trong bucket lake."""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime

from . import lake

PRODUCER = "https://github.com/vin-day28/pipeline"
NAMESPACE = "vin-day28"


@dataclass
class Run:
    step: str
    airflow_run_id: str
    run_id: str
    output_rows: int | None = None


def _emit(run: Run, event_type: str, error: str | None = None) -> None:
    now = datetime.now(UTC)
    event = {
        "eventType": event_type,
        "eventTime": now.isoformat(),
        "producer": PRODUCER,
        "schemaURL": "https://openlineage.io/spec/2-0-2/OpenLineage.json#/$defs/RunEvent",
        "run": {"runId": run.run_id, "facets": {"airflow": {"runId": run.airflow_run_id}}},
        "job": {"namespace": NAMESPACE, "name": run.step},
        "outputs": [],
    }
    if run.output_rows is not None:
        event["outputs"] = [{"namespace": NAMESPACE, "name": run.step,
                             "outputFacets": {"outputStatistics": {"rowCount": run.output_rows}}}]
    if error:
        event["run"]["facets"]["errorMessage"] = {"message": error[:500]}
    key = f"lineage/{now:%Y%m%d}/{now:%H%M%S%f}-{run.step}-{event_type}.json"
    lake.put_json(key, event)


@contextmanager
def lineage_run(step: str, airflow_run_id: str):
    run = Run(step=step, airflow_run_id=airflow_run_id, run_id=str(uuid.uuid4()))
    _emit(run, "START")
    try:
        yield run
    except Exception as exc:
        _emit(run, "FAIL", str(exc))
        raise
    _emit(run, "COMPLETE")
