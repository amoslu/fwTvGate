import hashlib
import json
from contextlib import contextmanager

from fastapi.testclient import TestClient

from app.config import Config
from app.main import create_app


class RecordingManager:
    def __init__(self):
        self.requests = []
        self.running = False
        self.pending = False
        self.current_trigger = None
        self.current_started_at = None

    def request(self, trigger):
        self.requests.append(trigger)
        return "started"

    async def wait_idle(self):
        pass


def login(client, password="pw"):
    response = client.post("/api/auth/login", json={"password": password})
    assert response.status_code == 200, response.text
    return response


@contextmanager
def make_client(tmp_path, *, manager=None, fetch_transport=None, probe_transport=None,
                llm_transport=None):
    config = Config(
        admin_password="pw",
        data_dir=tmp_path,
        secret="test-secret",
        web_dir=tmp_path / "no-web",
    )
    active_manager = manager if manager is not None else RecordingManager()
    app = create_app(
        config,
        fetch_transport=fetch_transport,
        probe_transport=probe_transport,
        llm_transport=llm_transport,
        start_scheduler=False,
        manager=active_manager,
    )
    with TestClient(app) as client:
        yield client, active_manager


def insert_country(conn, code, *, name_en="", name_zh="", enabled=1):
    conn.execute(
        "INSERT INTO countries(code, name_en, name_zh, enabled) VALUES (?,?,?,?) "
        "ON CONFLICT(code) DO UPDATE SET name_en=excluded.name_en, name_zh=excluded.name_zh, enabled=excluded.enabled",
        (code, name_en, name_zh, enabled),
    )
    conn.commit()


def insert_channel(conn, *, nanoid, country, name_en, name_zh=None, name_zh_manual=None,
                   disabled=0, is_geo_blocked=0, languages=None, removed_at=None,
                   translation_source="none", source="famelack", group_title=None,
                   canonical_key=None) -> int:
    cur = conn.execute(
        "INSERT INTO channels(nanoid, country, name_en, name_zh, name_zh_manual, translation_source, "
        "languages, is_geo_blocked, disabled, first_seen_at, last_seen_at, removed_at, "
        "source, group_title, canonical_key) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (nanoid, country, name_en, name_zh or name_en, name_zh_manual, translation_source,
         json.dumps(languages or []), is_geo_blocked, disabled,
         "2026-01-01T00:00:00+00:00", "2026-01-01T00:00:00+00:00", removed_at,
         source, group_title, canonical_key),
    )
    conn.commit()
    return cur.lastrowid


def insert_stream(conn, url, *, channel_id=None, disabled=0, status="unknown",
                  consecutive_failures=0, ever_ok=0, last_checked_at=None, last_ok_at=None,
                  latency_ms=None, last_error=None, source="famelack") -> int:
    h = hashlib.sha256(url.encode()).hexdigest()
    cur = conn.execute(
        "INSERT INTO streams(url, url_hash, disabled, status, consecutive_failures, ever_ok, "
        "last_checked_at, last_ok_at, latency_ms, last_error) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (url, h, disabled, status, consecutive_failures, ever_ok,
         last_checked_at, last_ok_at, latency_ms, last_error),
    )
    sid = cur.lastrowid
    if channel_id is not None:
        conn.execute(
            "INSERT OR IGNORE INTO channel_streams(channel_id, stream_id, source) VALUES (?,?,?)",
            (channel_id, sid, source),
        )
    conn.commit()
    return sid
