from app.m3u import M3UEntry, apply_m3u_feeds
from tests.helpers import insert_channel, insert_country

T1 = "2026-03-01T00:00:00+00:00"
T2 = "2026-03-01T01:00:00+00:00"
T3 = "2026-03-01T02:00:00+00:00"


def e(name, url, group="央视频道", display=None):
    return M3UEntry(name=name, display_name=display or name, group_title=group, language="", url=url)


def test_merge_into_famelack_by_name_keys_and_create_m3u_channel(conn):
    insert_country(conn, "cn", name_en="China", name_zh="中国", enabled=1)
    fam = insert_channel(conn, nanoid="n1", country="cn", name_en="CCTV-1", name_zh="央视一套",
                         source="famelack")
    res = apply_m3u_feeds(conn, [("collect", [
        e("CCTV1", "http://a/cctv1.m3u8"),
        e("央视一套", "http://a/cctv1b.m3u8"),
        e("新台", "http://a/new.m3u8", group="港澳台频道"),
    ])], now=T1)
    assert (res.created, res.merged, res.links_added) == (1, 2, 3)
    rows = conn.execute("SELECT channel_id, source FROM channel_streams ORDER BY stream_id").fetchall()
    assert [(r["channel_id"], r["source"]) for r in rows] == [(fam, "collect"), (fam, "collect"), (rows[2]["channel_id"], "collect")]
    new = conn.execute("SELECT * FROM channels WHERE id = ?", (rows[2]["channel_id"],)).fetchone()
    assert (new["country"], new["source"], new["group_title"], new["canonical_key"]) == ("m3u", "m3u", "港澳台频道", "新台")
    assert new["name_en"] == new["name_zh"] == "新台" and new["translation_source"] == "none"
    assert new["nanoid"].startswith("m3u:") and len(new["nanoid"]) == 20
    assert conn.execute("SELECT COUNT(*) FROM channels").fetchone()[0] == 2


def test_famelack_precedence_migrates_and_retires_m3u_channel(conn):
    insert_country(conn, "cn", name_en="China", name_zh="中国", enabled=1)
    apply_m3u_feeds(conn, [("collect", [e("CCTV1", "http://a/x.m3u8")])], now=T1)
    m3u_id = conn.execute("SELECT id FROM channels WHERE source='m3u'").fetchone()["id"]
    fam = insert_channel(conn, nanoid="n1", country="cn", name_en="CCTV-1", name_zh="CCTV-1", source="famelack")
    res2 = apply_m3u_feeds(conn, [("collect", [e("CCTV1", "http://a/x.m3u8")])], now=T2)
    assert res2.merged == 1 and res2.created == 0
    assert conn.execute("SELECT removed_at FROM channels WHERE id=?", (m3u_id,)).fetchone()["removed_at"] == T2
    link = conn.execute("SELECT channel_id, source FROM channel_streams WHERE stream_id=1").fetchone()
    assert (link["channel_id"], link["source"]) == (fam, "collect")


def test_duplicate_name_across_feeds_shares_channel_and_dedupes_links(conn):
    res = apply_m3u_feeds(conn, [("collect", [e("Test TV", "http://a/t.m3u8")]),
                                 ("herbert:cn", [e("Test TV", "http://a/t.m3u8")])], now=T1)
    assert res.created == 1 and res.merged == 1
    assert conn.execute("SELECT COUNT(*) FROM streams").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM channel_streams").fetchone()[0] == 2
    pairs = conn.execute("SELECT channel_id, source FROM channel_streams ORDER BY source").fetchall()
    assert [p["source"] for p in pairs] == ["collect", "herbert:cn"]


def test_per_feed_pruning_and_soft_delete(conn):
    apply_m3u_feeds(conn, [("collect", [e("A", "http://a/a.m3u8"), e("B", "http://a/b.m3u8")]),
                           ("herbert:cn", [e("A", "http://a/extra.m3u8")])], now=T1)
    res = apply_m3u_feeds(conn, [("collect", [e("A", "http://a/a.m3u8")])], now=T2)
    assert res.removed_channels == 1
    b = conn.execute("SELECT removed_at FROM channels WHERE name_en='B'").fetchone()
    assert b["removed_at"] == T2
    assert conn.execute("SELECT removed_at FROM channels WHERE name_en='A'").fetchone()["removed_at"] is None
    urls = {r["url"] for r in conn.execute("SELECT s.url FROM channel_streams cs JOIN streams s ON s.id=cs.stream_id")}
    assert urls == {"http://a/a.m3u8", "http://a/extra.m3u8"}


def test_reappear_clears_removed_at(conn):
    apply_m3u_feeds(conn, [("collect", [e("A", "http://a/a.m3u8")])], now=T1)
    apply_m3u_feeds(conn, [("collect", [])], now=T2)
    row = conn.execute("SELECT removed_at FROM channels WHERE name_en='A'").fetchone()
    assert row["removed_at"] == T2
    apply_m3u_feeds(conn, [("collect", [e("A", "http://a/a2.m3u8", group="其它")])], now=T3)
    row = conn.execute("SELECT removed_at, group_title FROM channels WHERE name_en='A'").fetchone()
    assert row["removed_at"] is None


def test_filters_and_invalid_names(conn):
    res = apply_m3u_feeds(conn, [("collect", [
        e("春晚2024", "http://a/f.m3u8"),
        e("YT", "https://www.youtube.com/watch?v=x"),
        e("🔴", "http://a/sym.m3u8"),
    ])], now=T1)
    assert (res.entries, res.filtered_vod, res.filtered_youtube, res.filtered_invalid) == (3, 1, 1, 1)
    assert conn.execute("SELECT COUNT(*) FROM channels").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM streams").fetchone()[0] == 0
