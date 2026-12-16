"""Nhúng tài liệu qua LiteLLM alias `embed` và đồng bộ vào Qdrant collection `docs`."""

from __future__ import annotations

import hashlib
import os

import httpx

LITELLM_URL = os.environ.get("LITELLM_URL", "http://litellm:4000")
LITELLM_KEY = os.environ.get("PIPELINE_LITELLM_KEY", "")
QDRANT_URL = os.environ.get("QDRANT_URL", "http://qdrant:6333")
QDRANT_KEY = os.environ.get("QDRANT_API_KEY", "")
COLLECTION = "docs"
DIM = 384
BATCH = 16


def point_id(doc_id: str) -> int:
    """Số xác định từ doc_id (63 bit)."""
    return int(hashlib.sha256(doc_id.encode()).hexdigest()[:15], 16)


def embed_texts(texts: list[str]) -> list[list[float]]:
    vectors: list[list[float]] = []
    for i in range(0, len(texts), BATCH):
        r = httpx.post(f"{LITELLM_URL}/v1/embeddings", json={"model": "embed", "input": texts[i:i + BATCH]},
                       headers={"Authorization": f"Bearer {LITELLM_KEY}"}, timeout=120)
        r.raise_for_status()
        data = sorted(r.json()["data"], key=lambda d: d["index"])
        for d in data:
            if len(d["embedding"]) != DIM:
                raise RuntimeError(f"embedding sai số chiều: {len(d['embedding'])} != {DIM}")
            vectors.append(d["embedding"])
    return vectors


def _q(method: str, path: str, json: dict | None = None, ok404: bool = False) -> dict | None:
    r = httpx.request(method, f"{QDRANT_URL}{path}", json=json, headers={"api-key": QDRANT_KEY}, timeout=30)
    if ok404 and r.status_code == 404:
        return None
    r.raise_for_status()
    return r.json().get("result")


def ensure_collection() -> None:
    if _q("GET", f"/collections/{COLLECTION}", ok404=True) is None:
        _q("PUT", f"/collections/{COLLECTION}", {"vectors": {"size": DIM, "distance": "Cosine"}})
    for field in ("doc_id", "category", "min_role"):
        _q("PUT", f"/collections/{COLLECTION}/index?wait=true", {"field_name": field, "field_schema": "keyword"})


def existing_points() -> dict[str, str]:
    """doc_id -> revision của các point hiện có."""
    out: dict[str, str] = {}
    offset = None
    while True:
        body = {"limit": 256, "with_payload": ["doc_id", "revision"], "with_vector": False}
        if offset is not None:
            body["offset"] = offset
        res = _q("POST", f"/collections/{COLLECTION}/points/scroll", body)
        for p in res["points"]:
            out[p["payload"]["doc_id"]] = p["payload"].get("revision", "")
        offset = res.get("next_page_offset")
        if offset is None:
            return out


def sync_documents(docs: list[dict]) -> dict:
    ensure_collection()
    current = existing_points()
    todo = [d for d in docs if current.get(d["id"]) != d["revision"]]
    if todo:
        vectors = embed_texts([f"{d['title']}\n{d['content']}" for d in todo])
        points = [{"id": point_id(d["id"]), "vector": v, "payload": {**d, "doc_id": d["id"]}}
                  for d, v in zip(todo, vectors)]
        _q("PUT", f"/collections/{COLLECTION}/points?wait=true", {"points": points})
    gone = sorted(set(current) - {d["id"] for d in docs})
    if gone:
        _q("POST", f"/collections/{COLLECTION}/points/delete?wait=true",
           {"points": [point_id(g) for g in gone]})
    return {"changed": bool(todo or gone), "rows": len(docs), "embedded": len(todo), "deleted": len(gone)}
