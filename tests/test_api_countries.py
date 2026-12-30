from __future__ import annotations

from app import db
from tests.helpers import RecordingManager, insert_country, login, make_client


def _country_rows(tmp_path):
    conn = db.connect(tmp_path / "fwtvgate.db")
    try:
        return [
            (row["code"], row["enabled"])
            for row in conn.execute("SELECT code, enabled FROM countries WHERE code != 'm3u' ORDER BY code")
        ]
    finally:
        conn.close()


def test_countries_requires_auth(tmp_path):
    with make_client(tmp_path) as (client, _manager):
        assert client.get("/api/countries").status_code == 401
        assert client.put("/api/countries", json={"enabled": ["cn"]}).status_code == 401


def test_get_countries_defaults_cn_hk_tw_enabled(tmp_path):
    with make_client(tmp_path) as (client, _manager):
        login(client)
        resp = client.get("/api/countries")
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert [c["code"] for c in data] == ["cn", "hk", "tw"]
        for item in data:
            assert set(item) == {
                "code",
                "name_en",
                "name_zh",
                "channel_count",
                "enabled",
                "last_fetched_at",
                "fetch_status",
            }
            assert item["enabled"] is True
            assert item["name_zh"]
            assert item["channel_count"] == 0
            assert item["last_fetched_at"] is None
            assert item["fetch_status"] == "never"
        assert {c["code"]: c["name_zh"] for c in data} == {
            "cn": "中国",
            "hk": "中国香港",
            "tw": "中国台湾",
        }


def test_put_countries_replaces_enabled_set_and_requests_config(tmp_path):
    manager = RecordingManager()
    with make_client(tmp_path, manager=manager) as (client, active_manager):
        assert active_manager is manager
        login(client)
        conn = db.connect(tmp_path / "fwtvgate.db")
        try:
            insert_country(conn, "us", name_en="United States", name_zh="美国", enabled=0)
        finally:
            conn.close()

        resp = client.put("/api/countries", json={"enabled": ["US", "us"]})
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert [c["code"] for c in data] == ["cn", "hk", "tw", "us"]
        assert {c["code"]: c["enabled"] for c in data} == {
            "cn": False,
            "hk": False,
            "tw": False,
            "us": True,
        }
        assert manager.requests == ["config"]
        assert _country_rows(tmp_path) == [("cn", 0), ("hk", 0), ("tw", 0), ("us", 1)]
        assert client.get("/api/countries").json() == data

        empty = client.put("/api/countries", json={"enabled": []})
        assert empty.status_code == 200
        assert all(c["enabled"] is False for c in empty.json())
        assert _country_rows(tmp_path) == [("cn", 0), ("hk", 0), ("tw", 0), ("us", 0)]
        assert manager.requests == ["config", "config"]


def test_put_countries_unknown_code_returns_400(tmp_path):
    manager = RecordingManager()
    with make_client(tmp_path, manager=manager) as (client, _manager):
        login(client)
        resp = client.put("/api/countries", json={"enabled": ["cn", "zz"]})
        assert resp.status_code == 400
        assert manager.requests == []
        assert _country_rows(tmp_path) == [("cn", 1), ("hk", 1), ("tw", 1)]


def test_countries_hide_m3u_sentinel_and_reject_enabling_it(tmp_path):
    with make_client(tmp_path) as (client, manager):
        login(client)
        codes = [c["code"] for c in client.get("/api/countries").json()]
        assert "m3u" not in codes
        assert client.put("/api/countries", json={"enabled": ["m3u"]}).status_code == 400
