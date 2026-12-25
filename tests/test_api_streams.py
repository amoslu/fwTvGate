from __future__ import annotations

import httpx

from app import db
from app.timeutil import now_iso
from tests.helpers import (
    insert_channel,
    insert_stream,
    login,
    make_client,
)


def _add_channel(conn, *, nanoid, name_en, name_zh):
    return insert_channel(
        conn,
        nanoid=nanoid,
        country="cn",
        name_en=name_en,
        name_zh=name_zh,
        languages=["zho"],
    )


def test_patch_stream_disabled_shared_url_affects_both_channels(tmp_path):
    shared_url = "http://s/shared.m3u8"
    with make_client(tmp_path) as (client, _):
        conn = db.connect(tmp_path / "fwtvgate.db")
        try:
            channel_a = _add_channel(
                conn, nanoid="n-a", name_en="Channel A", name_zh="频道A"
            )
            channel_b = _add_channel(
                conn, nanoid="n-b", name_en="Channel B", name_zh="频道B"
            )
            stream_id = insert_stream(
                conn,
                shared_url,
                channel_id=channel_a,
                status="ok",
                ever_ok=1,
                latency_ms=15,
            )
            conn.execute(
                "INSERT INTO channel_streams(channel_id, stream_id) VALUES (?, ?)",
                (channel_b, stream_id),
            )
            conn.commit()
        finally:
            conn.close()

        login(client)
        playlist = client.get("/playlist.m3u")
        assert playlist.status_code == 200
        assert playlist.text.count(shared_url) == 2

        response = client.patch(
            f"/api/streams/{stream_id}", json={"disabled": True}
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["id"] == stream_id
        assert body["url"] == shared_url
        assert body["disabled"] is True
        assert body["ever_ok"] is True
        assert set(body) == {
            "id",
            "url",
            "disabled",
            "status",
            "consecutive_failures",
            "ever_ok",
            "last_checked_at",
            "last_ok_at",
            "latency_ms",
            "last_error",
        }

        after_disable = client.get("/playlist.m3u")
        assert shared_url not in after_disable.text
        assert shared_url not in (tmp_path / "playlist.m3u").read_text(encoding="utf-8")

        channels = client.get("/api/channels").json()
        assert len(channels) == 2
        for channel in channels:
            assert len(channel["streams"]) == 1
            assert channel["streams"][0]["id"] == stream_id
            assert channel["streams"][0]["disabled"] is True

        reenabled = client.patch(
            f"/api/streams/{stream_id}", json={"disabled": False}
        )
        assert reenabled.status_code == 200
        assert reenabled.json()["disabled"] is False
        restored = client.get("/playlist.m3u")
        assert restored.text.count(shared_url) == 2


def test_probe_endpoint_probes_and_regenerates(tmp_path):
    stream_url = "http://s/1.m3u8"
    probed_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        probed_urls.append(str(request.url))
        return httpx.Response(200, text="#EXTM3U\n")

    with make_client(
        tmp_path, probe_transport=httpx.MockTransport(handler)
    ) as (client, _):
        conn = db.connect(tmp_path / "fwtvgate.db")
        try:
            channel_id = _add_channel(
                conn, nanoid="n-one", name_en="One", name_zh="一台"
            )
            # A fresh last_checked_at would make TTL-based selection skip it;
            # the manual probe endpoint must ignore TTL.
            stream_id = insert_stream(
                conn,
                stream_url,
                channel_id=channel_id,
                status="unknown",
                last_checked_at=now_iso(),
            )
        finally:
            conn.close()

        login(client)
        assert client.get("/playlist.m3u").text.count(stream_url) == 0

        response = client.post(f"/api/streams/{stream_id}/probe")
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["id"] == stream_id
        assert body["status"] == "ok"
        assert body["ever_ok"] is True
        assert body["disabled"] is False
        assert body["latency_ms"] is not None
        assert body["last_ok_at"] is not None
        assert body["last_error"] is None
        assert probed_urls == [stream_url]

        playlist = client.get("/playlist.m3u")
        assert stream_url in playlist.text

        channels = client.get("/api/channels").json()
        assert len(channels) == 1
        listed = channels[0]["streams"][0]
        keys = (
            "id",
            "url",
            "disabled",
            "status",
            "ever_ok",
            "latency_ms",
            "last_ok_at",
            "last_error",
        )
        for key in keys:
            assert listed[key] == body[key], key


def test_stream_endpoints_404_and_auth(tmp_path):
    with make_client(tmp_path) as (client, _):
        # No session: both endpoints reject with 401.
        assert (
            client.patch("/api/streams/1", json={"disabled": True}).status_code
            == 401
        )
        assert client.post("/api/streams/1/probe").status_code == 401

        # Public playlist needs no session while channel API does.
        assert client.get("/playlist.m3u").status_code == 200
        assert client.get("/api/channels").status_code == 401

        login(client)
        assert (
            client.patch("/api/streams/999", json={"disabled": True}).status_code
            == 404
        )
        assert client.post("/api/streams/999/probe").status_code == 404
