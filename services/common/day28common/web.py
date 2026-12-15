"""Tiện ích FastAPI dùng chung: /health, /metrics, dependency xác thực."""

from __future__ import annotations

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from .auth import AuthError, Claims, Forbidden, bearer_from_header, check_static_token, verify_token


def add_health_and_metrics(app: FastAPI) -> None:
    @app.get("/health", tags=["ops"])
    def health() -> dict:
        return {"status": "ok"}

    @app.get("/metrics", tags=["ops"], include_in_schema=False)
    def metrics() -> Response:
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    @app.exception_handler(AuthError)
    async def _auth(_: Request, exc: AuthError) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=401)

    @app.exception_handler(Forbidden)
    async def _forbidden(_: Request, exc: Forbidden) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=403)


def jwt_claims(authorization: str | None = Header(default=None)) -> Claims:
    """Dependency: verify JWT người dùng."""
    try:
        return verify_token(bearer_from_header(authorization))
    except AuthError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except Forbidden as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


def static_token(env_name: str):
    """Dependency factory: bearer tĩnh (PIPELINE_TOKEN, SANDBOX_TOKEN, A2A_TOKEN)."""

    def _dep(authorization: str | None = Header(default=None)) -> None:
        try:
            check_static_token(authorization, env_name)
        except AuthError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc

    return _dep
