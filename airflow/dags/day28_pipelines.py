"""Hai DAG điều phối pipeline. Dữ liệu KHÔNG đi qua Airflow: mỗi task là một lời gọi HTTP idempotent.

- day28_lakehouse (mỗi phút): cdc_to_bronze (ShortCircuit) -> bronze_to_silver -> contract_check -> silver_to_gold -> publish
- day28_documents (mỗi 10 phút): docs_bronze (ShortCircuit) -> docs_silver -> docs_contract -> docs_embed
HTTP 422 (vi phạm contract) -> fail NGAY, không retry.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta

import requests
from airflow import DAG
from airflow.exceptions import AirflowFailException
from airflow.operators.python import PythonOperator, ShortCircuitOperator

PIPELINE_URL = os.environ.get("PIPELINE_URL", "http://pipeline:8000")
PIPELINE_TOKEN = os.environ.get("PIPELINE_TOKEN", "")


def call_step(step: str, **context) -> dict:
    r = requests.post(
        f"{PIPELINE_URL}/steps/{step}",
        json={"airflow_run_id": context["run_id"]},
        headers={"Authorization": f"Bearer {PIPELINE_TOKEN}"},
        timeout=300,
    )
    if r.status_code == 422:
        raise AirflowFailException(f"contract vi phạm: {r.text[:1000]}")  # không retry
    r.raise_for_status()
    return r.json()


def changed(step: str, **context) -> bool:
    return bool(call_step(step, **context).get("changed"))


DEFAULTS = {"retries": 2, "retry_delay": timedelta(seconds=20)}

with DAG(
    "day28_lakehouse",
    start_date=datetime(2026, 1, 1),
    schedule="* * * * *",
    catchup=False,
    max_active_runs=1,
    default_args=DEFAULTS,
    tags=["day28"],
) as lakehouse:
    cdc_to_bronze = ShortCircuitOperator(task_id="cdc_to_bronze", python_callable=changed, op_args=["bronze"])
    bronze_to_silver = PythonOperator(task_id="bronze_to_silver", python_callable=call_step, op_args=["silver"])
    contract_check = PythonOperator(task_id="contract_check", python_callable=call_step, op_args=["contract"])
    silver_to_gold = PythonOperator(task_id="silver_to_gold", python_callable=call_step, op_args=["gold"])
    publish = PythonOperator(task_id="publish", python_callable=call_step, op_args=["publish"])
    cdc_to_bronze >> bronze_to_silver >> contract_check >> silver_to_gold >> publish

with DAG(
    "day28_documents",
    start_date=datetime(2026, 1, 1),
    schedule="*/10 * * * *",
    catchup=False,
    max_active_runs=1,
    default_args=DEFAULTS,
    tags=["day28"],
) as documents:
    docs_bronze = ShortCircuitOperator(task_id="docs_bronze", python_callable=changed, op_args=["docs_bronze"])
    docs_silver = PythonOperator(task_id="docs_silver", python_callable=call_step, op_args=["docs_silver"])
    docs_contract = PythonOperator(task_id="docs_contract", python_callable=call_step, op_args=["docs_contract"])
    docs_embed = PythonOperator(task_id="docs_embed", python_callable=call_step, op_args=["docs_embed"])
    docs_bronze >> docs_silver >> docs_contract >> docs_embed
