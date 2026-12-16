"""Lakehouse Delta trên MinIO (bucket `lake`). Đặt LAKE_ROOT=<thư mục> để chạy cục bộ (unit test)."""

from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path
from typing import Any

import pyarrow as pa
from deltalake import DeltaTable, write_deltalake
from deltalake.exceptions import TableNotFoundError

BUCKET = os.environ.get("LAKE_BUCKET", "lake")
LAKE_ROOT = os.environ.get("LAKE_ROOT", f"s3://{BUCKET}")
ENDPOINT = os.environ.get("MINIO_ENDPOINT", "http://minio:9000")
ACCESS_KEY = os.environ.get("MINIO_ROOT_USER", "minio")
SECRET_KEY = os.environ.get("MINIO_ROOT_PASSWORD", "")
IS_S3 = LAKE_ROOT.startswith("s3://")

STORAGE_OPTIONS = (
    {
        "AWS_ENDPOINT_URL": ENDPOINT,
        "AWS_ACCESS_KEY_ID": ACCESS_KEY,
        "AWS_SECRET_ACCESS_KEY": SECRET_KEY,
        "AWS_REGION": "us-east-1",
        "AWS_ALLOW_HTTP": "true",
        "AWS_S3_ALLOW_UNSAFE_RENAME": "true",
    }
    if IS_S3
    else None
)


def table_uri(name: str) -> str:
    return f"{LAKE_ROOT}/{name}"


# --------------------------------------------------------------------------- Delta
def open_table(name: str, version: int | None = None) -> DeltaTable | None:
    try:
        return DeltaTable(table_uri(name), version=version, storage_options=STORAGE_OPTIONS)
    except TableNotFoundError:
        return None


def read_table(name: str, version: int | None = None) -> pa.Table | None:
    dt = open_table(name, version)
    return dt.to_pyarrow_dataset().to_table() if dt is not None else None


def table_version(name: str) -> int | None:
    dt = open_table(name)
    return dt.version() if dt is not None else None


def write_table(name: str, data: pa.Table, mode: str) -> int:
    """Ghi Delta (append|overwrite) và trả version mới."""
    write_deltalake(table_uri(name), data, mode=mode, storage_options=STORAGE_OPTIONS,
                    schema_mode="overwrite" if mode == "overwrite" else None)
    return table_version(name)  # type: ignore[return-value]


# --------------------------------------------------------------------------- JSON object
@lru_cache(maxsize=1)
def _s3():
    import boto3

    return boto3.client("s3", endpoint_url=ENDPOINT, aws_access_key_id=ACCESS_KEY,
                        aws_secret_access_key=SECRET_KEY, region_name="us-east-1")


def put_json(key: str, obj: Any) -> None:
    body = json.dumps(obj, ensure_ascii=False, default=str, indent=1).encode()
    if IS_S3:
        _s3().put_object(Bucket=BUCKET, Key=key, Body=body, ContentType="application/json")
    else:
        p = Path(LAKE_ROOT) / key
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(body)


def get_json(key: str) -> Any | None:
    if IS_S3:
        try:
            return json.loads(_s3().get_object(Bucket=BUCKET, Key=key)["Body"].read())
        except _s3().exceptions.NoSuchKey:
            return None
    p = Path(LAKE_ROOT) / key
    return json.loads(p.read_bytes()) if p.exists() else None


def list_keys(prefix: str) -> list[str]:
    if IS_S3:
        keys: list[str] = []
        for page in _s3().get_paginator("list_objects_v2").paginate(Bucket=BUCKET, Prefix=prefix):
            keys += [o["Key"] for o in page.get("Contents", [])]
        return keys
    root = Path(LAKE_ROOT)
    base = root / prefix
    if not base.exists():
        return []
    return [str(p.relative_to(root)).replace("\\", "/") for p in base.rglob("*") if p.is_file()]
