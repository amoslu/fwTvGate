from __future__ import annotations

import asyncio
import sqlite3
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi import Depends
from fastapi.testclient import TestClient

from app import db
from app.api.deps import get_conn, require_auth
from app.auth import (
    SESSION_COOKIE_NAME,
    SESSION_TTL_SECONDS,
    create_session_token,
    verify_session_token,
)
from app.config import Config
from app.main import create_app

FIXED = datetime(2026, 1, 1, 0, 0, 0, tzinfo=timezone.utc)


def _config(tmp_path, **overrides) -> Config:
    base = dict(
        admin_password="pw",
        data_dir=tmp_path,
        secret="test-secret",
        web_dir=tmp_path / "no-web",
    )
    base.update(overrides)
    return Config(**base)


def _add_protected_route(app) -> None:
    @app.get("/api/protected")
    def _protected(_: None = Depends(require_auth)):
        return {"ok": True}

    # Keep the test route ahead of the catch-all static mount.
    app.router.routes.insert(0, app.router.routes.pop())


class _FakeManager:
    def __init__(self) -> None:
        self.requests: list[str] = []

    def request(self, trigger: str) -> str:
        self.requests.append(trigger)
        return "started"

    async def wait_idle(self) -> None:
        pass


def test_token_roundtrip_tamper_expiry():
    tok = create_session_token("s", now=FIXED)
    parts = tok.split(":")
    assert len(parts) == 3 and parts[0] == "admin"
    assert int(parts[1]) == int(FIXED.timestamp()) + SESSION_TTL_SECONDS

    assert verify_session_token("s", tok, now=FIXED)
    assert not verify_session_token("other", tok, now=FIXED)
    tampered = tok[:-1] + ("1" if tok[-1] != "1" else "0")
    assert tampered != tok
    assert not verify_session_token("s", tampered, now=FIXED)
    assert not verify_session_token(
        "s", tok, now=FIXED + timedelta(seconds=SESSION_TTL_SECONDS + 1)
    )
    assert not verify_session_token("s", "garbage", now=FIXED)
    assert not verify_session_token("s", "", now=FIXED)
    assert not verify_session_token("s", "admin:notanint:deadbeef", now=FIXED)
    assert not verify_session_token("s", tok.replace("admin:", "user:"), now=FIXED)


def test_login_logout_and_protection(tmp_path):
    app = create_app(
        Config(admin_password="pw", data_dir=tmp_path, secret="test-secret"),
        start_scheduler=False,
    )
    with TestClient(app) as client:
        assert (tmp_path / "fwtvgate.db").exists()
        assert client.post("/api/auth/login", json={"password": "bad"}).status_code == 401
        assert SESSION_COOKIE_NAME not in client.cookies

        resp = client.post("/api/auth/login", json={"password": "pw"})
        assert resp.status_code == 200
        assert resp.json() == {"ok": True}
        assert SESSION_COOKIE_NAME in client.cookies
        set_cookie = resp.headers["set-cookie"].lower()
        assert "httponly" in set_cookie
        assert "samesite=lax" in set_cookie
        assert f"max-age={SESSION_TTL_SECONDS}" in set_cookie
        assert "path=/" in set_cookie
        assert verify_session_token("test-secret", client.cookies.get(SESSION_COOKIE_NAME))

        logout = client.post("/api/auth/logout")
        assert logout.status_code == 200
        assert logout.json() == {"ok": True}
        assert SESSION_COOKIE_NAME not in client.cookies


def test_require_auth_rejects_missing_cookie(tmp_path):
    app = create_app(_config(tmp_path), start_scheduler=False)
    _add_protected_route(app)

    with TestClient(app) as client:
        missing = client.get("/api/protected")
        assert missing.status_code == 401
        assert missing.json() == {"detail": "not authenticated"}

        assert client.post("/api/auth/login", json={"password": "pw"}).status_code == 200
        assert client.get("/api/protected").status_code == 200

        cookie_attrs = {"domain": "testserver.local", "path": "/"}
        client.cookies.set(SESSION_COOKIE_NAME, "garbage", **cookie_attrs)
        assert client.get("/api/protected").status_code == 401

        client.cookies.set(
            SESSION_COOKIE_NAME, create_session_token("wrong-secret"), **cookie_attrs
        )
        assert client.get("/api/protected").status_code == 401

        client.cookies.set(
            SESSION_COOKIE_NAME, create_session_token("test-secret"), **cookie_attrs
        )
        assert client.get("/api/protected").status_code == 200

        assert client.post("/api/auth/logout").status_code == 200
        assert client.get("/api/protected").status_code == 401


def test_lifespan_exposes_state_and_closes_clients(tmp_path):
    app = create_app(_config(tmp_path), start_scheduler=False)
    with TestClient(app) as client:
        state = app.state
        assert state.config.admin_password == "pw"
        assert state.config.secret == "test-secret"
        assert state.secret == "test-secret"
        assert state.db_path == tmp_path / "fwtvgate.db"
        assert state.db_path.exists()
        assert state.llm_configured is False
        assert state.llm_client is None
        assert state.scheduler is None
        assert state.manager is not None
        assert state.fetch_client is not None
        assert state.probe_client is not None
        assert state.fetcher is not None

        root = client.get("/")
        assert root.status_code == 200
        assert root.json() == {"detail": "admin web not built"}

        assert not state.fetch_client.is_closed
        assert not state.probe_client.is_closed

    assert app.state.fetch_client.is_closed
    assert app.state.probe_client.is_closed


def test_get_conn_dependency_opens_and_closes_connection(tmp_path):
    app = create_app(_config(tmp_path), start_scheduler=False)
    captured = []

    @app.get("/api/db-check")
    def _db_check(conn=Depends(get_conn)):
        captured.append(conn)
        return {"countries": conn.execute("SELECT COUNT(*) FROM countries").fetchone()[0]}

    app.router.routes.insert(0, app.router.routes.pop())

    with TestClient(app) as client:
        resp = client.get("/api/db-check")
        assert resp.status_code == 200
        assert resp.json() == {"countries": 3}

    assert len(captured) == 1
    with pytest.raises(sqlite3.ProgrammingError):
        captured[0].execute("SELECT 1")


async def test_get_conn_works_in_async_routes_and_concurrent_requests(tmp_path):
    app = create_app(_config(tmp_path), start_scheduler=False)

    @app.get("/api/db-async")
    async def _db_async(conn=Depends(get_conn)):
        return {"countries": conn.execute("SELECT COUNT(*) FROM countries").fetchone()[0]}

    @app.get("/api/db-sync")
    def _db_sync(conn=Depends(get_conn)):
        return {"countries": conn.execute("SELECT COUNT(*) FROM countries").fetchone()[0]}

    # Keep test routes ahead of the catch-all static mount.
    app.router.routes.insert(0, app.router.routes.pop())
    app.router.routes.insert(0, app.router.routes.pop())

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver"
        ) as client:
            # An async endpoint runs on the event loop, not on the thread that
            # opened the dependency's sqlite3 connection.
            resp = await client.get("/api/db-async")
            assert resp.status_code == 200
            assert resp.json() == {"countries": 3}

            async def call(path: str):
                r = await client.get(path)
                return r.status_code, r.json()

            paths = ["/api/db-async", "/api/db-sync"] * 6
            results = await asyncio.gather(*(call(path) for path in paths))

    assert results == [(200, {"countries": 3})] * len(paths)


def test_llm_enabled_creates_client_and_closes_it(tmp_path):
    cfg = _config(
        tmp_path,
        llm_base_url="http://llm.test/v1",
        llm_api_key="key",
        llm_model="model",
    )
    app = create_app(
        cfg,
        llm_transport=httpx.MockTransport(lambda request: httpx.Response(200)),
        start_scheduler=False,
    )
    with TestClient(app):
        state = app.state
        assert state.llm_configured is True
        assert state.llm_client is not None
        assert state.llm_client.client is not None
        assert not state.llm_client.client.is_closed

    assert state.llm_client.client.is_closed


def test_generated_secret_is_persisted_and_used(tmp_path):
    app = create_app(_config(tmp_path, secret=""), start_scheduler=False)
    _add_protected_route(app)

    with TestClient(app) as client:
        secret = app.state.secret
        assert secret
        assert (tmp_path / "secret_key").read_text(encoding="utf-8").strip() == secret
        assert app.state.config.secret == secret
        assert client.post("/api/auth/login", json={"password": "pw"}).status_code == 200
        assert verify_session_token(secret, client.cookies.get(SESSION_COOKIE_NAME))
        assert client.get("/api/protected").status_code == 200


def test_static_mount_does_not_shadow_api(tmp_path):
    web_dir = tmp_path / "dist"
    web_dir.mkdir()
    (web_dir / "index.html").write_text("<html><body>admin web</body></html>", encoding="utf-8")

    app = create_app(_config(tmp_path, web_dir=web_dir), start_scheduler=False)
    with TestClient(app) as client:
        root = client.get("/")
        assert root.status_code == 200
        assert "admin web" in root.text
        assert client.post("/api/auth/login", json={"password": "pw"}).status_code == 200


def test_start_scheduler_requests_startup_only_without_successful_run(tmp_path):
    manager = _FakeManager()
    app = create_app(
        _config(tmp_path / "fresh", data_dir=tmp_path / "fresh"),
        start_scheduler=True,
        manager=manager,
    )
    with TestClient(app):
        assert manager.requests == ["startup"]
        assert app.state.scheduler is not None

    data_dir = tmp_path / "existing"
    data_dir.mkdir()
    conn = db.connect(data_dir / "fwtvgate.db")
    try:
        db.init_db(conn)
        conn.execute(
            "INSERT INTO refresh_runs(trigger, started_at, status) VALUES ('startup', ?, 'success')",
            ("2026-01-01T00:00:00+00:00",),
        )
        conn.commit()
    finally:
        conn.close()

    manager2 = _FakeManager()
    app2 = create_app(
        _config(data_dir, data_dir=data_dir),
        start_scheduler=True,
        manager=manager2,
    )
    with TestClient(app2):
        assert manager2.requests == []
        assert app2.state.scheduler is not None
