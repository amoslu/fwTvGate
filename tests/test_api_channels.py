from __future__ import annotations

from app import db
from tests.helpers import (
    insert_channel,
    insert_country,
    insert_stream,
    login,
    make_client,
)


def _seed_three_channels(tmp_path):
    conn = db.connect(tmp_path / "fwtvgate.db")
    try:
        insert_country(conn, "cn", name_en="China", name_zh="中国", enabled=1)
        insert_country(conn, "us", name_en="United States", name_zh="美国", enabled=1)

        cctv = insert_channel(
            conn,
            nanoid="n-cctv",
            country="cn",
            name_en="CCTV-1",
            name_zh="央视一套",
            translation_source="dict",
            languages=["zho"],
        )
        s_ok = insert_stream(
            conn,
            "http://s/cctv-1.m3u8",
            channel_id=cctv,
            status="ok",
            ever_ok=1,
            last_checked_at="2026-01-01T01:00:00+00:00",
            last_ok_at="2026-01-01T01:00:00+00:00",
            latency_ms=42,
        )
        s_backup = insert_stream(
            conn,
            "http://s/cctv-1-backup.m3u8",
            channel_id=cctv,
            disabled=1,
            status="unknown",
        )

        alpha = insert_channel(
            conn,
            nanoid="n-alpha",
            country="cn",
            name_en="Alpha TV",
            name_zh="阿尔法频道",
            name_zh_manual="手动名",
            translation_source="manual",
            is_geo_blocked=1,
        )
        s_failed = insert_stream(
            conn,
            "http://s/alpha.m3u8",
            channel_id=alpha,
            status="failed",
            consecutive_failures=2,
            ever_ok=0,
            last_error="timeout",
        )
        s_shared = insert_stream(
            conn, "http://s/shared.m3u8", channel_id=alpha, status="unknown"
        )

        beta = insert_channel(
            conn,
            nanoid="n-beta",
            country="cn",
            name_en="Beta TV",
            name_zh="贝塔台",
            disabled=1,
        )
        s_beta = insert_stream(
            conn, "http://s/beta.m3u8", channel_id=beta, status="ok", ever_ok=1
        )
        conn.execute(
            "INSERT INTO channel_streams(channel_id, stream_id) VALUES (?, ?)",
            (beta, s_shared),
        )
        conn.commit()

        removed = insert_channel(
            conn,
            nanoid="n-ghost",
            country="cn",
            name_en="Ghost TV",
            name_zh="幽灵台",
            removed_at="2026-01-02T00:00:00+00:00",
        )
        insert_stream(
            conn, "http://s/ghost.m3u8", channel_id=removed, status="ok", ever_ok=1
        )

        cnn = insert_channel(
            conn, nanoid="n-cnn", country="us", name_en="CNN", name_zh="美国有线"
        )
        insert_stream(conn, "http://s/cnn.m3u8", channel_id=cnn, status="unknown")

        return {
            "cctv": cctv,
            "alpha": alpha,
            "beta": beta,
            "removed": removed,
            "cnn": cnn,
            "s_ok": s_ok,
            "s_backup": s_backup,
            "s_failed": s_failed,
            "s_beta": s_beta,
            "s_shared": s_shared,
        }
    finally:
        conn.close()


def _channel_ids(client, params=None):
    resp = client.get("/api/channels", params=params)
    assert resp.status_code == 200, resp.text
    return [channel["id"] for channel in resp.json()]


def test_list_filters_and_shape(tmp_path):
    with make_client(tmp_path) as (client, _manager):
        ids = _seed_three_channels(tmp_path)

        assert client.get("/api/channels").status_code == 401
        login(client)

        resp = client.get("/api/channels")
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert [c["id"] for c in data] == [
            ids["alpha"],
            ids["beta"],
            ids["cctv"],
            ids["cnn"],
        ]
        assert ids["removed"] not in [c["id"] for c in data]

        cctv = next(c for c in data if c["id"] == ids["cctv"])
        assert cctv == {
            "id": ids["cctv"],
            "nanoid": "n-cctv",
            "country": "cn",
            "name_en": "CCTV-1",
            "name_zh": "央视一套",
            "name_zh_manual": None,
            "translation_source": "dict",
            "languages": ["zho"],
            "is_geo_blocked": False,
            "disabled": False,
            "source": "famelack",
            "group_title": None,
            "status": "ok",
            "streams": [
                {
                    "id": ids["s_ok"],
                    "url": "http://s/cctv-1.m3u8",
                    "disabled": False,
                    "status": "ok",
                    "consecutive_failures": 0,
                    "ever_ok": True,
                    "last_checked_at": "2026-01-01T01:00:00+00:00",
                    "last_ok_at": "2026-01-01T01:00:00+00:00",
                    "latency_ms": 42,
                    "last_error": None,
                },
                {
                    "id": ids["s_backup"],
                    "url": "http://s/cctv-1-backup.m3u8",
                    "disabled": True,
                    "status": "unknown",
                    "consecutive_failures": 0,
                    "ever_ok": False,
                    "last_checked_at": None,
                    "last_ok_at": None,
                    "latency_ms": None,
                    "last_error": None,
                },
            ],
        }

        by_id = {c["id"]: c for c in data}
        assert by_id[ids["alpha"]]["status"] == "failed"
        assert by_id[ids["beta"]]["status"] == "disabled"
        assert by_id[ids["cnn"]]["status"] == "unknown"
        assert by_id[ids["alpha"]]["is_geo_blocked"] is True
        assert by_id[ids["cnn"]]["languages"] == []
        assert [s["id"] for s in by_id[ids["alpha"]]["streams"]] == [
            ids["s_failed"],
            ids["s_shared"],
        ]
        assert [s["id"] for s in by_id[ids["beta"]]["streams"]] == [
            ids["s_shared"],
            ids["s_beta"],
        ]

        assert _channel_ids(client, {"country": "CN"}) == [
            ids["alpha"],
            ids["beta"],
            ids["cctv"],
        ]
        assert _channel_ids(client, {"country": "us"}) == [ids["cnn"]]
        assert _channel_ids(client, {"status": "ok"}) == [ids["cctv"]]
        assert _channel_ids(client, {"status": "failed"}) == [ids["alpha"]]
        assert _channel_ids(client, {"status": "unknown"}) == [ids["cnn"]]
        assert _channel_ids(client, {"status": "disabled"}) == [ids["beta"]]
        assert _channel_ids(client, {"q": "cctv"}) == [ids["cctv"]]
        assert _channel_ids(client, {"q": "ALPHA"}) == [ids["alpha"]]
        assert _channel_ids(client, {"q": "阿尔法"}) == [ids["alpha"]]
        assert _channel_ids(client, {"q": "手动名"}) == [ids["alpha"]]
        assert _channel_ids(client, {"q": "zzz"}) == []
        assert _channel_ids(client, {"geo_blocked": "true"}) == [ids["alpha"]]
        assert _channel_ids(client, {"geo_blocked": "false"}) == [
            ids["beta"],
            ids["cctv"],
            ids["cnn"],
        ]
        assert _channel_ids(client, {"country": "cn", "status": "ok"}) == [ids["cctv"]]
        assert _channel_ids(client, {"country": "cn", "geo_blocked": "true"}) == [
            ids["alpha"]
        ]
        assert client.get("/api/channels", params={"status": "bogus"}).status_code == 400


def test_list_returns_each_channels_streams_including_empty(tmp_path):
    with make_client(tmp_path) as (client, _manager):
        login(client)
        conn = db.connect(tmp_path / "fwtvgate.db")
        try:
            insert_country(conn, "cn", name_en="China", name_zh="中国", enabled=1)
            ch_a = insert_channel(conn, nanoid="a", country="cn", name_en="A TV")
            ch_b = insert_channel(conn, nanoid="b", country="cn", name_en="B TV")
            ch_empty = insert_channel(conn, nanoid="e", country="cn", name_en="Empty TV")
            s_shared = insert_stream(
                conn, "http://s/shared.m3u8", channel_id=ch_a, status="ok", ever_ok=1
            )
            s_a = insert_stream(conn, "http://s/a-only.m3u8", channel_id=ch_a)
            s_b = insert_stream(
                conn, "http://s/b-only.m3u8", channel_id=ch_b, status="failed"
            )
            conn.execute(
                "INSERT INTO channel_streams(channel_id, stream_id) VALUES (?, ?)",
                (ch_b, s_shared),
            )
            conn.commit()
        finally:
            conn.close()

        resp = client.get("/api/channels")
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert [c["id"] for c in data] == [ch_a, ch_b, ch_empty]
        by_id = {c["id"]: c for c in data}
        assert [s["id"] for s in by_id[ch_a]["streams"]] == [s_shared, s_a]
        assert [s["id"] for s in by_id[ch_b]["streams"]] == [s_shared, s_b]
        assert by_id[ch_b]["status"] == "ok"
        assert by_id[ch_empty]["streams"] == []
        assert by_id[ch_empty]["status"] == "unknown"

        # q 过滤后仍返回完整 streams
        filtered = client.get("/api/channels", params={"q": "b tv"}).json()
        assert [c["id"] for c in filtered] == [ch_b]
        assert [s["id"] for s in filtered[0]["streams"]] == [s_shared, s_b]


def test_patch_single_channel_translation_regenerates_playlist(tmp_path):
    with make_client(tmp_path) as (client, manager):
        login(client)
        conn = db.connect(tmp_path / "fwtvgate.db")
        try:
            insert_country(conn, "cn", name_en="China", name_zh="中国", enabled=1)
            target = insert_channel(
                conn,
                nanoid="a1",
                country="cn",
                name_en="CCTV-1",
                name_zh="央视一套",
                translation_source="dict",
            )
            other = insert_channel(
                conn,
                nanoid="a2",
                country="cn",
                name_en="CCTV-1",
                name_zh="央视一套",
                translation_source="dict",
            )
            insert_stream(
                conn, "http://s/target.m3u8", channel_id=target, status="ok", ever_ok=1
            )
            insert_stream(
                conn, "http://s/other.m3u8", channel_id=other, status="ok", ever_ok=1
            )
        finally:
            conn.close()

        resp = client.patch(f"/api/channels/{target}", json={"name_zh": "我的台"})
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["id"] == target
        assert body["name_zh"] == "我的台"
        assert body["name_zh_manual"] == "我的台"
        assert body["translation_source"] == "manual"
        assert body["status"] == "ok"
        assert len(body["streams"]) == 1
        assert manager.requests == []

        conn = db.connect(tmp_path / "fwtvgate.db")
        try:
            other_row = conn.execute(
                "SELECT name_zh, name_zh_manual, translation_source FROM channels WHERE id = ?",
                (other,),
            ).fetchone()
            assert tuple(other_row) == ("央视一套", None, "dict")
            manual_row = conn.execute(
                "SELECT 1 FROM translations WHERE name_key = 'cctv-1' AND source = 'manual'"
            ).fetchone()
            assert manual_row is None
        finally:
            conn.close()

        lines = (tmp_path / "playlist.m3u").read_text(encoding="utf-8").splitlines()
        target_line = next(line for line in lines if 'tvg-id="a1"' in line)
        other_line = next(line for line in lines if 'tvg-id="a2"' in line)
        assert "我的台" in target_line
        assert "央视一套" in other_line


def test_patch_apply_to_same_name_updates_global_translation(tmp_path):
    with make_client(tmp_path) as (client, _manager):
        login(client)
        conn = db.connect(tmp_path / "fwtvgate.db")
        try:
            insert_country(conn, "cn", name_en="China", name_zh="中国", enabled=1)
            target = insert_channel(
                conn,
                nanoid="g1",
                country="cn",
                name_en="Same TV",
                name_zh="本地旧名",
                name_zh_manual="本地旧名",
                translation_source="manual",
            )
            other = insert_channel(
                conn,
                nanoid="g2",
                country="cn",
                name_en="Same TV",
                name_zh="Same TV",
                translation_source="none",
            )
            insert_stream(
                conn, "http://s/same.m3u8", channel_id=target, status="ok", ever_ok=1
            )
        finally:
            conn.close()

        resp = client.patch(
            f"/api/channels/{target}",
            json={"name_zh": "同名台", "apply_to_same_name": True},
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["name_zh"] == "同名台"
        assert body["name_zh_manual"] is None
        assert body["translation_source"] == "manual"

        conn = db.connect(tmp_path / "fwtvgate.db")
        try:
            rows = conn.execute(
                "SELECT name_key, name_en, name_zh, source, fail_count, last_attempt_at "
                "FROM translations WHERE name_key = 'same tv'"
            ).fetchall()
            assert len(rows) == 1
            row = rows[0]
            assert row["name_key"] == "same tv"
            assert row["name_en"] == "Same TV"
            assert row["name_zh"] == "同名台"
            assert row["source"] == "manual"
            assert row["fail_count"] == 0
            assert row["last_attempt_at"] is None

            for channel_id in (target, other):
                channel_row = conn.execute(
                    "SELECT name_zh, name_zh_manual, translation_source FROM channels WHERE id = ?",
                    (channel_id,),
                ).fetchone()
                assert channel_row["name_zh"] == "同名台"
                assert channel_row["name_zh_manual"] is None
                assert channel_row["translation_source"] == "manual"
        finally:
            conn.close()

        playlist = (tmp_path / "playlist.m3u").read_text(encoding="utf-8")
        assert "同名台" in playlist


def test_clearing_manual_restores_dictionary_name(tmp_path):
    with make_client(tmp_path) as (client, _manager):
        login(client)
        conn = db.connect(tmp_path / "fwtvgate.db")
        try:
            insert_country(conn, "cn", name_en="China", name_zh="中国", enabled=1)
            cid = insert_channel(
                conn,
                nanoid="d1",
                country="cn",
                name_en="CCTV-1",
                name_zh="央视一套",
                translation_source="dict",
            )
            insert_stream(
                conn, "http://s/cctv1.m3u8", channel_id=cid, status="ok", ever_ok=1
            )
        finally:
            conn.close()

        set_resp = client.patch(
            f"/api/channels/{cid}",
            json={"name_zh": "手工台", "apply_to_same_name": True},
        )
        assert set_resp.status_code == 200, set_resp.text
        assert set_resp.json()["name_zh"] == "手工台"
        assert set_resp.json()["translation_source"] == "manual"

        cleared = client.patch(
            f"/api/channels/{cid}",
            json={"name_zh": "", "apply_to_same_name": True},
        )
        assert cleared.status_code == 200, cleared.text
        body = cleared.json()
        assert body["name_zh"] == "央视一套"
        assert body["name_zh_manual"] is None
        assert body["translation_source"] == "dict"

        conn = db.connect(tmp_path / "fwtvgate.db")
        try:
            translation_row = conn.execute(
                "SELECT name_zh, source FROM translations WHERE name_key = 'cctv-1'"
            ).fetchone()
            assert tuple(translation_row) == ("央视一套", "dict")
        finally:
            conn.close()

        playlist = (tmp_path / "playlist.m3u").read_text(encoding="utf-8")
        assert "央视一套" in playlist
        assert "手工台" not in playlist

        # Local-only manual name cleared with JSON null restores the dictionary name too.
        local = client.patch(f"/api/channels/{cid}", json={"name_zh": "  临时台  "})
        assert local.status_code == 200, local.text
        assert local.json()["name_zh"] == "临时台"
        assert local.json()["name_zh_manual"] == "临时台"
        assert local.json()["translation_source"] == "manual"
        cleared_local = client.patch(f"/api/channels/{cid}", json={"name_zh": None})
        assert cleared_local.status_code == 200, cleared_local.text
        assert cleared_local.json()["name_zh"] == "央视一套"
        assert cleared_local.json()["name_zh_manual"] is None
        assert cleared_local.json()["translation_source"] == "dict"


def test_patch_disabled_and_errors(tmp_path):
    with make_client(tmp_path) as (client, _manager):
        conn = db.connect(tmp_path / "fwtvgate.db")
        try:
            insert_country(conn, "cn", name_en="China", name_zh="中国", enabled=1)
            cid = insert_channel(
                conn,
                nanoid="x1",
                country="cn",
                name_en="CCTV-1",
                name_zh="央视一套",
                translation_source="dict",
            )
            insert_stream(
                conn, "http://s/cctv1.m3u8", channel_id=cid, status="ok", ever_ok=1
            )
            removed = insert_channel(
                conn,
                nanoid="x2",
                country="cn",
                name_en="Gone TV",
                name_zh="已删台",
                removed_at="2026-01-02T00:00:00+00:00",
            )
        finally:
            conn.close()

        assert (
            client.patch(f"/api/channels/{cid}", json={"disabled": True}).status_code
            == 401
        )
        login(client)

        enabled = client.patch(f"/api/channels/{cid}", json={"disabled": False})
        assert enabled.status_code == 200, enabled.text
        assert enabled.json()["disabled"] is False
        assert enabled.json()["status"] == "ok"
        assert "http://s/cctv1.m3u8" in (tmp_path / "playlist.m3u").read_text(
            encoding="utf-8"
        )

        disabled = client.patch(f"/api/channels/{cid}", json={"disabled": True})
        assert disabled.status_code == 200, disabled.text
        body = disabled.json()
        assert body["disabled"] is True
        assert body["status"] == "disabled"
        playlist = (tmp_path / "playlist.m3u").read_text(encoding="utf-8")
        assert "http://s/cctv1.m3u8" not in playlist
        assert "央视一套" not in playlist

        conn = db.connect(tmp_path / "fwtvgate.db")
        try:
            row = conn.execute(
                "SELECT disabled FROM channels WHERE id = ?", (cid,)
            ).fetchone()
            assert row["disabled"] == 1
        finally:
            conn.close()

        assert (
            client.patch("/api/channels/999999", json={"disabled": True}).status_code
            == 404
        )
        assert (
            client.patch(f"/api/channels/{removed}", json={"disabled": True}).status_code
            == 404
        )
        assert client.patch(f"/api/channels/{cid}", json={}).status_code == 400
        assert (
            client.patch(
                f"/api/channels/{cid}", json={"apply_to_same_name": True}
            ).status_code
            == 400
        )

        after_failed_patches = client.get("/api/channels").json()
        assert len(after_failed_patches) == 1
        assert after_failed_patches[0]["disabled"] is True


def test_channels_m3u_fields_filters_and_groups_endpoint(tmp_path):
    with make_client(tmp_path) as (client, manager):
        login(client)
        dbp = tmp_path / "fwtvgate.db"
        conn = db.connect(dbp)
        insert_country(conn, "cn", name_en="China", name_zh="中国", enabled=1)
        fam = insert_channel(conn, nanoid="f1", country="cn", name_en="CCTV-1", name_zh="央视一套", languages=["zho"])
        insert_stream(conn, "http://f/1.m3u8", channel_id=fam, status="ok", ever_ok=1, latency_ms=10)
        c1 = insert_channel(conn, nanoid="m3u:1", country="m3u", name_en="B台", name_zh="B台", source="m3u", canonical_key="b", group_title="央视频道")
        sid = insert_stream(conn, "http://m/1.m3u8", channel_id=c1, status="ok", ever_ok=1, latency_ms=5)
        conn.execute("INSERT INTO channel_streams(channel_id, stream_id, source) VALUES (?,?,'collect')", (c1, sid))
        conn.commit(); conn.close()
        all_ch = client.get("/api/channels").json()
        by_id = {c["id"]: c for c in all_ch}
        assert by_id[c1]["source"] == "m3u" and by_id[c1]["group_title"] == "央视频道"
        assert by_id[fam]["source"] == "famelack" and by_id[fam]["group_title"] is None
        assert len(by_id[c1]["streams"]) == 1  # 两条来源链接只返回一条流
        assert client.get("/api/channels", params={"source": "m3u"}).json()[0]["id"] == c1
        assert client.get("/api/channels", params={"source": "famelack"}).json()[0]["id"] == fam
        assert client.get("/api/channels", params={"group": "央视频道"}).json()[0]["id"] == c1
        assert client.get("/api/channels", params={"source": "bad"}).status_code == 400
        assert client.get("/api/channels", params={"country": "m3u"}).json() == []
        groups = client.get("/api/channel-groups").json()
        assert groups == [{"title": "央视频道", "channel_count": 1}]
        client.post("/api/auth/logout")
        assert client.get("/api/channel-groups").status_code == 401
