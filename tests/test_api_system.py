from __future__ import annotations

import json
from dataclasses import asdict
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app import db
from app.config import Config
from app.main import create_app
from app.settings import Settings
from tests.helpers import RecordingManager, login, make_client


class FakeScheduler:
    def __init__(self, next_run_time=None):
        self.next_run_time = next_run_time
        self.reschedules = 0

    def reschedule(self):
        self.reschedules += 1


def _insert_run(
    conn,
    *,
    trigger="manual",
    started_at="2026-01-01T00:00:00+00:00",
    finished_at="2026-01-01T00:01:00+00:00",
    status="success",
    summary=None,
    error=None,
):
    if isinstance(summary, dict):
        summary = json.dumps(summary)
    cur = conn.execute(
        "INSERT INTO refresh_runs(trigger, started_at, finished_at, status, summary, error) "
        "VALUES (?,?,?,?,?,?)",
        (trigger, started_at, finished_at, status, summary, error),
    )
    conn.commit()
    return cur.lastrowid


def test_system_requires_auth(tmp_path):
    with make_client(tmp_path) as (client, manager):
        assert client.post("/api/refresh").status_code == 401
        assert client.get("/api/status").status_code == 401
        assert client.get("/api/runs").status_code == 401
        assert client.get("/api/settings").status_code == 401
        assert client.put("/api/settings", json={"probe_concurrency": 4}).status_code == 401
        assert manager.requests == []


def test_refresh_returns_409_while_running(tmp_path):
    manager = RecordingManager()
    with make_client(tmp_path, manager=manager) as (client, _manager):
        login(client)
        manager.running = True
        resp = client.post("/api/refresh")
        assert resp.status_code == 409
        assert resp.json() == {"detail": "refresh already running"}
        assert manager.requests == []

        manager.running = False
        resp = client.post("/api/refresh")
        assert resp.status_code == 200
        assert resp.json() == {"status": "started"}
        assert manager.requests == ["manual"]


def test_status_reports_manager_and_last_run(tmp_path):
    manager = RecordingManager()
    with make_client(tmp_path, manager=manager) as (client, _manager):
        login(client)
        manager.running = True
        manager.pending = True
        manager.current_trigger = "manual"
        manager.current_started_at = "2026-01-01T00:00:00+00:00"
        summary = {
            "run_id": 1,
            "status": "success",
            "countries_fetched": 3,
            "ingest": {"added": 5, "updated": 1, "removed": 0, "skipped": 0},
        }
        conn = db.connect(tmp_path / "fwtvgate.db")
        try:
            run_id = _insert_run(
                conn,
                trigger="manual",
                started_at="2026-01-01T00:00:00+00:00",
                finished_at="2026-01-01T00:01:00+00:00",
                status="success",
                summary=summary,
                error=None,
            )
        finally:
            conn.close()

        resp = client.get("/api/status")
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert set(data) == {
            "running",
            "pending",
            "current_trigger",
            "current_started_at",
            "next_run_at",
            "last_run",
        }
        assert data["running"] is True
        assert data["pending"] is True
        assert data["current_trigger"] == "manual"
        assert data["current_started_at"] == "2026-01-01T00:00:00+00:00"
        assert data["next_run_at"] is None
        assert data["last_run"] == {
            "id": run_id,
            "trigger": "manual",
            "started_at": "2026-01-01T00:00:00+00:00",
            "finished_at": "2026-01-01T00:01:00+00:00",
            "status": "success",
            "summary": summary,
            "error": None,
        }


def test_status_without_runs_and_with_scheduler_next_run_at(tmp_path):
    manager = RecordingManager()
    with make_client(tmp_path, manager=manager) as (client, _manager):
        login(client)
        resp = client.get("/api/status")
        assert resp.status_code == 200
        data = resp.json()
        assert data["running"] is False
        assert data["pending"] is False
        assert data["current_trigger"] is None
        assert data["current_started_at"] is None
        assert data["next_run_at"] is None
        assert data["last_run"] is None

        # Non-UTC tz-aware datetimes are normalized to UTC ISO strings.
        client.app.state.scheduler = FakeScheduler(
            datetime(2026, 1, 1, 8, 30, tzinfo=timezone(timedelta(hours=8)))
        )
        resp = client.get("/api/status")
        assert resp.status_code == 200
        assert resp.json()["next_run_at"] == "2026-01-01T00:30:00+00:00"


def test_runs_limit(tmp_path):
    with make_client(tmp_path) as (client, _manager):
        login(client)
        conn = db.connect(tmp_path / "fwtvgate.db")
        try:
            ids = [
                _insert_run(conn, trigger="startup", summary={"n": 1}),
                _insert_run(conn, trigger="schedule", summary={"n": 2}, status="partial"),
                _insert_run(
                    conn,
                    trigger="manual",
                    finished_at=None,
                    status="failed",
                    summary="not-json",
                    error="boom",
                ),
            ]
        finally:
            conn.close()

        resp = client.get("/api/runs?limit=2")
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert [r["id"] for r in data] == [ids[2], ids[1]]
        assert data[0]["trigger"] == "manual"
        assert data[0]["status"] == "failed"
        assert data[0]["finished_at"] is None
        assert data[0]["summary"] is None
        assert data[0]["error"] == "boom"
        assert data[1]["summary"] == {"n": 2}
        assert set(data[1]) == {
            "id",
            "trigger",
            "started_at",
            "finished_at",
            "status",
            "summary",
            "error",
        }

        all_runs = client.get("/api/runs").json()
        assert [r["id"] for r in all_runs] == [ids[2], ids[1], ids[0]]

        assert client.get("/api/runs?limit=0").status_code == 422
        assert client.get("/api/runs?limit=201").status_code == 422


def test_settings_roundtrip_llm_flag_and_invalid(tmp_path):
    manager = RecordingManager()
    with make_client(tmp_path, manager=manager) as (client, _manager):
        login(client)
        defaults = {**asdict(Settings()), "llm_configured": False}
        resp = client.get("/api/settings")
        assert resp.status_code == 200, resp.text
        assert resp.json() == defaults

        resp = client.put("/api/settings", json={"probe_concurrency": 4})
        assert resp.status_code == 200, resp.text
        expected = {**defaults, "probe_concurrency": 4}
        assert resp.json() == expected
        assert client.get("/api/settings").json() == expected
        assert manager.requests == ["config"]

        resp = client.put(
            "/api/settings", json={"refresh_interval_hours": 12, "failure_threshold": 0}
        )
        assert resp.status_code == 400
        assert client.get("/api/settings").json() == expected
        assert manager.requests == ["config"]

        resp = client.put("/api/settings", json={"unknown_field": 1})
        assert resp.status_code == 400
        assert client.get("/api/settings").json() == expected
        assert manager.requests == ["config"]


def test_put_settings_reschedules_scheduler_only_when_interval_changes(tmp_path):
    with make_client(tmp_path) as (client, manager):
        login(client)
        scheduler = FakeScheduler()
        client.app.state.scheduler = scheduler

        resp = client.put("/api/settings", json={"probe_concurrency": 4})
        assert resp.status_code == 200
        assert scheduler.reschedules == 0

        resp = client.put("/api/settings", json={"refresh_interval_hours": 12})
        assert resp.status_code == 200
        assert resp.json()["refresh_interval_hours"] == 12
        assert scheduler.reschedules == 1

        resp = client.put("/api/settings", json={"refresh_interval_hours": 0})
        assert resp.status_code == 400
        assert scheduler.reschedules == 1
        assert manager.requests == ["config", "config"]


def test_settings_llm_configured_flag_reflects_config(tmp_path):
    config = Config(
        admin_password="pw",
        data_dir=tmp_path,
        secret="test-secret",
        llm_base_url="http://llm.local/v1",
        llm_api_key="key",
        llm_model="model",
        web_dir=tmp_path / "no-web",
    )
    manager = RecordingManager()
    app = create_app(config, start_scheduler=False, manager=manager)
    with TestClient(app) as client:
        login(client)
        resp = client.get("/api/settings")
        assert resp.status_code == 200, resp.text
        assert resp.json()["llm_configured"] is True
        resp = client.put("/api/settings", json={"probe_concurrency": 2})
        assert resp.status_code == 200, resp.text
        assert resp.json()["llm_configured"] is True
        assert manager.requests == ["config"]
