"""sandbox-runner (nội bộ): chạy Python lạ trong container tạm, cứng hóa (pseudocode/05-sandbox-a2a.md).

Người gọi KHÔNG chọn được image, mount, mạng. Rủi ro đã biết: runner mount docker.sock (ghi vào báo cáo).
"""

from __future__ import annotations

import os
import time
from contextlib import asynccontextmanager
from functools import lru_cache

import docker
from docker.errors import ImageNotFound
from fastapi import Depends, FastAPI
from prometheus_client import Counter
from pydantic import BaseModel, Field

from day28common.web import add_health_and_metrics, static_token

IMAGE = os.environ.get("SANDBOX_IMAGE", "python:3.12-alpine")
RUNTIME = os.environ.get("SANDBOX_RUNTIME", "")  # "runsc" nếu có gVisor (Linux); rỗng -> mặc định runc
TIMEOUT = float(os.environ.get("SANDBOX_TIMEOUT", "10"))

RUNS = Counter("day28_sandbox_runs_total", "Số lần chạy sandbox", ["outcome"])



@lru_cache(maxsize=1)
def docker_client() -> docker.DockerClient:
    return docker.from_env()


@asynccontextmanager
async def lifespan(_: FastAPI):
    # Kéo trước image cố định để lần chạy đầu không bị timeout.
    try:
        docker_client().images.get(IMAGE)
    except ImageNotFound:
        docker_client().images.pull(IMAGE)
    yield


app = FastAPI(title="Day28 sandbox-runner", version="0.1.0", lifespan=lifespan)
add_health_and_metrics(app)
auth = static_token("SANDBOX_TOKEN")


class RunRequest(BaseModel):
    code: str = Field(min_length=1, max_length=8000)


def _runtime() -> str | None:
    if RUNTIME and RUNTIME in docker_client().info().get("Runtimes", {}):
        return RUNTIME
    return None


@app.post("/run", dependencies=[Depends(auth)])
def run(body: RunRequest) -> dict:
    start = time.monotonic()
    container = docker_client().containers.create(
        IMAGE,
        command=["python", "-I", "-c", body.code],
        network_mode="none",
        read_only=True,
        cap_drop=["ALL"],
        security_opt=["no-new-privileges"],
        user="65534:65534",
        pids_limit=64,
        mem_limit="128m",
        memswap_limit="128m",
        nano_cpus=500_000_000,
        tmpfs={"/tmp": "rw,noexec,nosuid,size=16m"},
        runtime=_runtime(),
        detach=True,
    )
    timed_out = False
    try:
        container.start()
        try:
            exit_code = container.wait(timeout=TIMEOUT)["StatusCode"]
        except Exception:  # requests timeout
            timed_out = True
            container.kill()
            exit_code = 137
        container.reload()
        stdout = container.logs(stdout=True, stderr=False).decode(errors="replace")[:4000]
        stderr = container.logs(stdout=False, stderr=True).decode(errors="replace")[-2000:]  # giữ phần CUỐI: dòng lỗi ở cuối traceback
        oom = bool(container.attrs["State"].get("OOMKilled"))
        runtime = container.attrs["HostConfig"].get("Runtime") or "runc"
    finally:
        container.remove(force=True)

    outcome = "timeout" if timed_out else ("ok" if exit_code == 0 else "error")
    RUNS.labels(outcome).inc()
    return {
        "exit_code": exit_code, "timed_out": timed_out, "stdout": stdout, "stderr": stderr,
        "oom_killed": oom, "runtime": runtime, "seconds": round(time.monotonic() - start, 3),
    }


@app.get("/probe", dependencies=[Depends(auth)])
def probe() -> dict:
    info = docker_client().info()
    return {"kernel": info.get("KernelVersion"), "runtime": _runtime() or info.get("DefaultRuntime", "runc")}
