import asyncio
import os
import socket
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import FastAPI, Request, status
from fastapi.responses import FileResponse, JSONResponse
from prometheus_fastapi_instrumentator import Instrumentator
from pydantic import AnyHttpUrl, BaseModel, Field
from redis.asyncio import Redis
from redis.exceptions import RedisError

APP_NAME = "kube-pulse"
REQUEST_TIMEOUT_SECONDS = 3.0
REDIS_TIMEOUT_SECONDS = 1.5
STATIC_DIR = Path(__file__).resolve().parent / "static"


class TargetCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=64)
    url: AnyHttpUrl


def _build_redis_client() -> Redis | None:
    redis_url = os.getenv("REDIS_URL")
    if not redis_url:
        return None
    return Redis.from_url(
        redis_url,
        socket_connect_timeout=REDIS_TIMEOUT_SECONDS,
        socket_timeout=REDIS_TIMEOUT_SECONDS,
        decode_responses=True,
    )


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    app.state.targets = {}
    app.state.redis = _build_redis_client()
    try:
        yield
    finally:
        if app.state.redis is not None:
            await app.state.redis.aclose()


async def _probe_target(client: httpx.AsyncClient, name: str, url: str) -> dict:
    start = time.perf_counter()
    try:
        response = await client.get(url)
        latency_ms = round((time.perf_counter() - start) * 1000, 2)
        return {
            "name": name,
            "url": url,
            "ok": 200 <= response.status_code < 400,
            "status_code": response.status_code,
            "latency_ms": latency_ms,
            "error": None,
        }
    except httpx.RequestError as exc:
        latency_ms = round((time.perf_counter() - start) * 1000, 2)
        return {
            "name": name,
            "url": url,
            "ok": False,
            "status_code": None,
            "latency_ms": latency_ms,
            "error": type(exc).__name__,
        }


def create_app() -> FastAPI:
    application = FastAPI(title=APP_NAME, lifespan=lifespan)
    application.state.targets = {}
    application.state.redis = None

    Instrumentator(excluded_handlers=["/metrics"]).instrument(application).expose(
        application,
        endpoint="/metrics",
    )

    @application.get("/")
    async def root() -> dict[str, str]:
        return {
            "service": APP_NAME,
            "version": os.getenv("APP_VERSION", "v1"),
            "instance": socket.gethostname(),
        }

    @application.get("/dashboard")
    async def dashboard() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    @application.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "alive"}

    @application.get("/readyz")
    async def readyz(request: Request) -> JSONResponse:
        redis_client: Redis | None = request.app.state.redis
        if redis_client is None:
            return JSONResponse(
                status_code=status.HTTP_200_OK,
                content={"status": "ready", "redis": "not_configured"},
            )
        try:
            await redis_client.ping()
        except (RedisError, OSError):
            return JSONResponse(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                content={"status": "not_ready", "redis": "unavailable"},
            )
        return JSONResponse(
            status_code=status.HTTP_200_OK,
            content={"status": "ready", "redis": "connected"},
        )

    @application.post("/targets", status_code=status.HTTP_201_CREATED)
    async def add_target(target: TargetCreate, request: Request) -> dict[str, str]:
        url = str(target.url)
        request.app.state.targets[target.name] = url
        return {"name": target.name, "url": url}

    @application.get("/checks")
    async def run_checks(request: Request) -> dict[str, object]:
        targets: dict[str, str] = request.app.state.targets
        if not targets:
            return {"count": 0, "results": []}
        async with httpx.AsyncClient(
            timeout=REQUEST_TIMEOUT_SECONDS,
            follow_redirects=False,
        ) as client:
            results = await asyncio.gather(
                *[_probe_target(client, name, url) for name, url in targets.items()]
            )
        return {"count": len(results), "results": list(results)}

    return application


app = create_app()
