from __future__ import annotations

from app import db
from tests.helpers import (
    insert_channel,
    insert_country,
    insert_stream,
    make_client,
)

CN_URL = "http://s/cn.m3u8"
US_URL = "http://s/us.m3u8"


def _seed(tmp_path):
    conn = db.connect(tmp_path / "fwtvgate.db")
    try:
        cn_channel = insert_channel(
            conn,
            nanoid="n-cn",
            country="cn",
            name_en="CN News",
            name_zh="中国新闻",
            languages=["zho"],
        )
        insert_stream(
            conn,
            CN_URL,
            channel_id=cn_channel,
            status="ok",
            ever_ok=1,
            latency_ms=20,
        )

        insert_country(conn, "us", name_en="United States", name_zh="美国", enabled=0)
        us_channel = insert_channel(
            conn,
            nanoid="n-us",
            country="us",
            name_en="US News",
            name_zh="美国新闻",
            languages=["eng"],
        )
        insert_stream(
            conn,
            US_URL,
            channel_id=us_channel,
            status="ok",
            ever_ok=1,
            latency_ms=30,
        )
    finally:
        conn.close()


def test_full_playlist_public_with_headers(tmp_path):
    with make_client(tmp_path) as (client, _):
        _seed(tmp_path)

        response = client.get("/playlist.m3u")

        assert response.status_code == 200
        assert response.headers["content-type"].startswith("application/x-mpegURL")
        assert response.headers["cache-control"] == "no-cache"
        assert response.text.startswith("#EXTM3U")
        assert CN_URL in response.text
        assert US_URL not in response.text


def test_country_playlist_success_and_case_insensitive(tmp_path):
    with make_client(tmp_path) as (client, _):
        _seed(tmp_path)

        for path in ("/playlist/cn.m3u", "/playlist/CN.m3u"):
            response = client.get(path)
            assert response.status_code == 200, path
            assert response.headers["content-type"].startswith(
                "application/x-mpegURL"
            )
            assert response.headers["cache-control"] == "no-cache"
            assert CN_URL in response.text
            assert US_URL not in response.text


def test_country_playlist_disabled_or_unknown_country_404(tmp_path):
    with make_client(tmp_path) as (client, _):
        _seed(tmp_path)

        assert client.get("/playlist/us.m3u").status_code == 404
        assert client.get("/playlist/zz.m3u").status_code == 404


def test_full_playlist_includes_m3u_group_title(tmp_path):
    with make_client(tmp_path) as (client, _):
        conn = db.connect(tmp_path / "fwtvgate.db")
        try:
            cid = insert_channel(
                conn,
                nanoid="m3u:g1",
                country="m3u",
                name_en="B台",
                name_zh="B台",
                source="m3u",
                canonical_key="b",
                group_title="央视频道",
            )
            insert_stream(
                conn,
                "http://m/1.m3u8",
                channel_id=cid,
                status="ok",
                ever_ok=1,
                latency_ms=5,
            )
        finally:
            conn.close()

        response = client.get("/playlist.m3u")
        assert response.status_code == 200
        assert 'group-title="央视频道"' in response.text
        assert "http://m/1.m3u8" in response.text
        assert client.get("/playlist/m3u.m3u").status_code == 404
