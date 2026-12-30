from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from app import db
from app.api import auth as auth_api
from app.api import channels as channels_api
from app.api import countries as countries_api
from app.api import playlist as playlist_api
from app.api import streams as streams_api
from app.api import system as system_api
from app.config import Config, load_or_create_secret
from app.fetcher import Fetcher
from app.pipeline import RefreshManager, has_successful_run, run_refresh_pipeline
from app.scheduler import RefreshScheduler
from app.settings import get_settings
from app.translator import LlmClient


def create_app(
    config: Config | None = None,
    *,
    fetch_transport: httpx.AsyncBaseTransport | None = None,
    probe_transport: httpx.AsyncBaseTransport | None = None,
    llm_transport: httpx.AsyncBaseTransport | None = None,
    start_scheduler: bool = True,
    manager: Any | None = None,
) -> FastAPI:
    if config is None:
        config = Config.from_env()

    def _get_interval_hours() -> float:
        conn = db.connect(config.db_path)
        try:
            return get_settings(conn).refresh_interval_hours
        finally:
            conn.close()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        config.data_dir.mkdir(parents=True, exist_ok=True)
        secret = load_or_create_secret(config)
        app.state.config = replace(config, secret=secret)
        app.state.secret = secret
        app.state.db_path = config.db_path

        conn = db.connect(config.db_path)
        try:
            db.init_db(conn)
        finally:
            conn.close()

        fetch_client = httpx.AsyncClient(transport=fetch_transport)
        probe_client = httpx.AsyncClient(
            transport=probe_transport, follow_redirects=True
        )
        llm_http_client: httpx.AsyncClient | None = None
        llm_client: LlmClient | None = None
        if config.llm_enabled:
            llm_http_client = httpx.AsyncClient(transport=llm_transport)
            llm_client = LlmClient.from_config(config, llm_http_client)
        fetcher = Fetcher(config.upstream_bases, fetch_client)

        app.state.fetch_client = fetch_client
        app.state.probe_client = probe_client
        app.state.llm_client = llm_client
        app.state.fetcher = fetcher
        app.state.llm_configured = config.llm_enabled

        if manager is None:

            async def _run(trigger: str) -> dict[str, Any]:
                return await run_refresh_pipeline(
                    db_path=config.db_path,
                    data_dir=config.data_dir,
                    fetcher=fetcher,
                    llm=llm_client,
                    probe_client=probe_client,
                    trigger=trigger,
                )

            active_manager: Any = RefreshManager(_run)
        else:
            active_manager = manager

        scheduler: RefreshScheduler | None = None
        if start_scheduler:
            scheduler = RefreshScheduler(active_manager, _get_interval_hours)
            scheduler.start()

        app.state.manager = active_manager
        app.state.scheduler = scheduler

        if start_scheduler:
            conn = db.connect(config.db_path)
            try:
                has_run = has_successful_run(conn)
            finally:
                conn.close()
            if not has_run:
                active_manager.request("startup")

        try:
            yield
        finally:
            try:
                if scheduler is not None:
                    scheduler.shutdown()
                    # AsyncIOScheduler.shutdown is dispatched onto the loop.
                    await asyncio.sleep(0)
                wait_idle = getattr(active_manager, "wait_idle", None)
                if wait_idle is not None:
                    await wait_idle()
            finally:
                await fetch_client.aclose()
                await probe_client.aclose()
                if llm_http_client is not None:
                    await llm_http_client.aclose()

    app = FastAPI(title="fwTvGate", lifespan=lifespan)

    app.include_router(auth_api.router)
    app.include_router(countries_api.router)
    app.include_router(channels_api.router)
    app.include_router(channels_api.groups_router)
    app.include_router(streams_api.router)
    app.include_router(playlist_api.router)
    app.include_router(system_api.router)

    # Static admin web must stay last so it never shadows API routes.
    web_dir = (
        config.web_dir
        or Path(__file__).resolve().parent.parent / "admin-web" / "dist"
    )
    if web_dir.is_dir():
        app.mount("/", StaticFiles(directory=str(web_dir), html=True), name="admin")
    else:

        @app.get("/", include_in_schema=False)
        async def _root() -> JSONResponse:
            return JSONResponse({"detail": "admin web not built"})

    return app
