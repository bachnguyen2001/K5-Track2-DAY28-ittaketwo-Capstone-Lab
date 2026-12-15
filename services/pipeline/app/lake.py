"""Truy cập lakehouse Delta trên MinIO (bucket `lake`)."""

from __future__ import annotations

import json
import os
from typing import Any

import boto3

BUCKET = os.environ.get("LAKE_BUCKET", "lake")
ENDPOINT = os.environ.get("MINIO_ENDPOINT", "http://minio:9000")
ACCESS_KEY = os.environ.get("MINIO_ROOT_USER", "minio")
SECRET_KEY = os.environ.get("MINIO_ROOT_PASSWORD", "")

# Dùng cho deltalake.write_deltalake / DeltaTable(storage_options=...)
STORAGE_OPTIONS = {
    "AWS_ENDPOINT_URL": ENDPOINT,
    "AWS_ACCESS_KEY_ID": ACCESS_KEY,
    "AWS_SECRET_ACCESS_KEY": SECRET_KEY,
    "AWS_REGION": "us-east-1",
    "AWS_ALLOW_HTTP": "true",
    "AWS_S3_ALLOW_UNSAFE_RENAME": "true",
}


def table_uri(name: str) -> str:
    """vd table_uri("silver/accounts") -> s3://lake/silver/accounts"""
    return f"s3://{BUCKET}/{name}"


def _s3():
    return boto3.client("s3", endpoint_url=ENDPOINT, aws_access_key_id=ACCESS_KEY,
                        aws_secret_access_key=SECRET_KEY, region_name="us-east-1")


def put_json(key: str, obj: Any) -> None:
    _s3().put_object(Bucket=BUCKET, Key=key, Body=json.dumps(obj, ensure_ascii=False, default=str).encode(),
                     ContentType="application/json")


def get_json(key: str) -> Any | None:
    try:
        body = _s3().get_object(Bucket=BUCKET, Key=key)["Body"].read()
    except _s3().exceptions.NoSuchKey:
        return None
    return json.loads(body)


def list_keys(prefix: str) -> list[str]:
    keys: list[str] = []
    for page in _s3().get_paginator("list_objects_v2").paginate(Bucket=BUCKET, Prefix=prefix):
        keys += [o["Key"] for o in page.get("Contents", [])]
    return keys
