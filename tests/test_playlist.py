from app.playlist import build_playlist, regenerate_playlist, write_playlist_file
from app.settings import Settings
from tests.helpers import insert_channel, insert_country, insert_stream

CN = {"code": "cn", "name_en": "China", "name_zh": "中国", "enabled": 1}
HK = {"code": "hk", "name_en": "Hong Kong", "name_zh": "香港", "enabled": 1}
TW = {"code": "tw", "name_en": "Taiwan", "name_zh": "台湾", "enabled": 1}


def _build(conn, *, country_code=None, exclude_geo_blocked=False, output_all_streams=False):
    return build_playlist(
        conn,
        country_code=country_code,
        exclude_geo_blocked=exclude_geo_blocked,
        output_all_streams=output_all_streams,
    )


def _ok_stream(conn, channel_id, url, *, latency_ms=100, last_ok_at="2026-01-01T00:00:00+00:00", **kwargs):
    return insert_stream(
        conn,
        url,
        channel_id=channel_id,
        status="ok",
        ever_ok=1,
        latency_ms=latency_ms,
        last_ok_at=last_ok_at,
        **kwargs,
    )


def test_basic_format_and_best_stream(conn):
    insert_country(conn, CN["code"], name_en=CN["name_en"], name_zh=CN["name_zh"], enabled=1)
    ch = insert_channel(conn, nanoid="n1", country="cn", name_en="CCTV-1", name_zh="央视一套", languages=["zho"])
    _ok_stream(conn, ch, "http://a/300.m3u8", latency_ms=300)
    _ok_stream(conn, ch, "http://a/100.m3u8", latency_ms=100)

    result = _build(conn)

    assert result == (
        "#EXTM3U\n"
        '#EXTINF:-1 tvg-id="n1" tvg-name="央视一套" tvg-language="zho" group-title="中国",央视一套\n'
        "http://a/100.m3u8\n"
    )
    assert "300.m3u8" not in result


def test_latency_tie_prefers_newer_last_ok(conn):
    insert_country(conn, CN["code"], name_en=CN["name_en"], name_zh=CN["name_zh"], enabled=1)
    ch = insert_channel(conn, nanoid="n1", country="cn", name_en="CCTV-1", name_zh="央视一套", languages=["zho"])
    _ok_stream(conn, ch, "http://a/older.m3u8", latency_ms=100, last_ok_at="2026-01-01T00:00:00+00:00")
    _ok_stream(conn, ch, "http://a/newer.m3u8", latency_ms=100, last_ok_at="2026-01-02T00:00:00+00:00")

    result = _build(conn)

    assert "http://a/newer.m3u8\n" in result
    assert "older.m3u8" not in result


def test_latency_and_last_ok_tie_breaks_by_stream_id(conn):
    insert_country(conn, CN["code"], name_en=CN["name_en"], name_zh=CN["name_zh"], enabled=1)
    ch = insert_channel(conn, nanoid="n1", country="cn", name_en="CCTV-1", name_zh="央视一套")
    _ok_stream(conn, ch, "http://a/first.m3u8", latency_ms=100)
    _ok_stream(conn, ch, "http://a/second.m3u8", latency_ms=100)

    best = _build(conn)
    assert "http://a/first.m3u8\n" in best
    assert "second.m3u8" not in best

    all_streams = _build(conn, output_all_streams=True)
    urls = [line for line in all_streams.splitlines() if not line.startswith("#")]
    assert urls == ["http://a/first.m3u8", "http://a/second.m3u8"]


def test_all_streams_mode_outputs_every_usable_stream(conn):
    insert_country(conn, CN["code"], name_en=CN["name_en"], name_zh=CN["name_zh"], enabled=1)
    ch = insert_channel(conn, nanoid="n1", country="cn", name_en="CCTV-1", name_zh="央视一套", languages=["zho"])
    _ok_stream(conn, ch, "http://a/300.m3u8", latency_ms=300)
    _ok_stream(conn, ch, "http://a/100.m3u8", latency_ms=100)
    _ok_stream(conn, ch, "http://a/200.m3u8", latency_ms=200)
    _ok_stream(conn, ch, "http://a/null.m3u8", latency_ms=None)
    insert_stream(conn, "http://a/failed.m3u8", channel_id=ch, status="failed", ever_ok=1, latency_ms=50)
    insert_stream(conn, "http://a/never.m3u8", channel_id=ch, status="ok", ever_ok=0, latency_ms=50)
    _ok_stream(conn, ch, "http://a/disabled.m3u8", latency_ms=50, disabled=1)

    result = _build(conn, output_all_streams=True)

    lines = result.splitlines()
    assert lines[0] == "#EXTM3U"
    entries = lines[1:]
    assert len(entries) == 8
    extinf = '#EXTINF:-1 tvg-id="n1" tvg-name="央视一套" tvg-language="zho" group-title="中国",央视一套'
    assert entries == [
        extinf, "http://a/100.m3u8",
        extinf, "http://a/200.m3u8",
        extinf, "http://a/300.m3u8",
        extinf, "http://a/null.m3u8",
    ]


def test_only_ok_ever_ok_enabled_streams_included(conn):
    insert_country(conn, CN["code"], name_en=CN["name_en"], name_zh=CN["name_zh"], enabled=1)
    insert_country(conn, HK["code"], name_en=HK["name_en"], name_zh=HK["name_zh"], enabled=0)

    good = insert_channel(conn, nanoid="good", country="cn", name_en="Good")
    _ok_stream(conn, good, "http://a/good.m3u8")

    ok_only = insert_channel(conn, nanoid="okonly", country="cn", name_en="OkOnly")
    insert_stream(conn, "http://a/never_ok.m3u8", channel_id=ok_only, status="ok", ever_ok=0, latency_ms=10)

    failed = insert_channel(conn, nanoid="failed", country="cn", name_en="Failed")
    insert_stream(conn, "http://a/failed.m3u8", channel_id=failed, status="failed", ever_ok=1, latency_ms=10)

    disabled_stream = insert_channel(conn, nanoid="ds", country="cn", name_en="DisabledStream")
    _ok_stream(conn, disabled_stream, "http://a/disabled.m3u8", disabled=1)

    disabled_channel = insert_channel(conn, nanoid="dc", country="cn", name_en="DisabledChannel", disabled=1)
    _ok_stream(conn, disabled_channel, "http://a/disabled_channel.m3u8")

    removed_channel = insert_channel(
        conn, nanoid="rc", country="cn", name_en="RemovedChannel", removed_at="2026-01-02T00:00:00+00:00"
    )
    _ok_stream(conn, removed_channel, "http://a/removed_channel.m3u8")

    disabled_country_channel = insert_channel(conn, nanoid="hk1", country="hk", name_en="HKChannel")
    _ok_stream(conn, disabled_country_channel, "http://a/hk.m3u8")

    result = _build(conn)

    assert result == (
        "#EXTM3U\n"
        '#EXTINF:-1 tvg-id="good" tvg-name="Good" group-title="中国",Good\n'
        "http://a/good.m3u8\n"
    )


def test_geo_blocked_filter(conn):
    insert_country(conn, CN["code"], name_en=CN["name_en"], name_zh=CN["name_zh"], enabled=1)
    geo = insert_channel(conn, nanoid="geo", country="cn", name_en="Geo", is_geo_blocked=1)
    _ok_stream(conn, geo, "http://a/geo.m3u8")
    normal = insert_channel(conn, nanoid="normal", country="cn", name_en="Normal")
    _ok_stream(conn, normal, "http://a/normal.m3u8")

    excluded = _build(conn, exclude_geo_blocked=True)
    assert "geo.m3u8" not in excluded
    assert "normal.m3u8" in excluded

    included = _build(conn, exclude_geo_blocked=False)
    assert "geo.m3u8" in included
    assert "normal.m3u8" in included


def test_country_filter(conn):
    insert_country(conn, CN["code"], name_en=CN["name_en"], name_zh=CN["name_zh"], enabled=1)
    insert_country(conn, HK["code"], name_en=HK["name_en"], name_zh=HK["name_zh"], enabled=1)
    insert_country(conn, TW["code"], name_en=TW["name_en"], name_zh=TW["name_zh"], enabled=0)
    cn_ch = insert_channel(conn, nanoid="cn1", country="cn", name_en="CN1", name_zh="央视一套")
    _ok_stream(conn, cn_ch, "http://a/cn.m3u8")
    hk_ch = insert_channel(conn, nanoid="hk1", country="hk", name_en="HK1", name_zh="翡翠台")
    _ok_stream(conn, hk_ch, "http://a/hk.m3u8")

    only_cn = _build(conn, country_code="cn")
    assert only_cn == (
        "#EXTM3U\n"
        '#EXTINF:-1 tvg-id="cn1" tvg-name="央视一套" group-title="中国",央视一套\n'
        "http://a/cn.m3u8\n"
    )
    assert "hk.m3u8" not in only_cn

    only_hk = _build(conn, country_code="hk")
    assert "hk.m3u8" in only_hk
    assert "cn.m3u8" not in only_hk

    assert _build(conn, country_code="zz") is None
    assert _build(conn, country_code="tw") is None


def test_escaping_quotes_and_newlines(conn):
    insert_country(conn, CN["code"], name_en=CN["name_en"], name_zh=CN["name_zh"], enabled=1)
    ch = insert_channel(conn, nanoid="n1", country="cn", name_en="A", name_zh='A "B"\nC')
    _ok_stream(conn, ch, "http://a/x.m3u8")

    result = _build(conn)

    lines = result.splitlines()
    assert len(lines) == 3
    assert lines[0] == "#EXTM3U"
    assert lines[1] == "#EXTINF:-1 tvg-id=\"n1\" tvg-name=\"A 'B' C\" group-title=\"中国\",A 'B' C"
    assert lines[2] == "http://a/x.m3u8"
    assert result.endswith("\n")
    assert '"B"' not in result
    assert "\r" not in result


def test_missing_languages_omits_tvg_language(conn):
    insert_country(conn, CN["code"], name_en=CN["name_en"], name_zh=CN["name_zh"], enabled=1)
    no_lang = insert_channel(conn, nanoid="n1", country="cn", name_en="NoLang", languages=[])
    _ok_stream(conn, no_lang, "http://a/nolang.m3u8")

    result = _build(conn)

    assert "tvg-language" not in result
    assert result == (
        "#EXTM3U\n"
        '#EXTINF:-1 tvg-id="n1" tvg-name="NoLang" group-title="中国",NoLang\n'
        "http://a/nolang.m3u8\n"
    )


def test_rendering_order_countries_channels_and_country_zh_fallback(conn):
    insert_country(conn, TW["code"], name_en=TW["name_en"], name_zh=TW["name_zh"], enabled=1)
    insert_country(conn, CN["code"], name_en=CN["name_en"], name_zh="", enabled=1)
    insert_country(conn, HK["code"], name_en=HK["name_en"], name_zh=HK["name_zh"], enabled=1)

    tw_ch = insert_channel(conn, nanoid="tw1", country="tw", name_en="TW1", languages=["zho", "eng"])
    _ok_stream(conn, tw_ch, "http://a/tw.m3u8")
    hk_ch = insert_channel(conn, nanoid="hk1", country="hk", name_en="HK1")
    _ok_stream(conn, hk_ch, "http://a/hk.m3u8")

    cn_b = insert_channel(conn, nanoid="b", country="cn", name_en="b")
    _ok_stream(conn, cn_b, "http://a/cn_b.m3u8")
    cn_upper_a = insert_channel(conn, nanoid="A", country="cn", name_en="A")
    _ok_stream(conn, cn_upper_a, "http://a/cn_A.m3u8")
    cn_lower_a = insert_channel(conn, nanoid="a", country="cn", name_en="a")
    _ok_stream(conn, cn_lower_a, "http://a/cn_a.m3u8")

    result = _build(conn)

    urls = [line for line in result.splitlines() if not line.startswith("#")]
    assert urls == [
        "http://a/cn_A.m3u8",
        "http://a/cn_a.m3u8",
        "http://a/cn_b.m3u8",
        "http://a/hk.m3u8",
        "http://a/tw.m3u8",
    ]
    # name_zh empty -> falls back to name_en
    assert 'group-title="China",A\n' in result
    # only the first language in the JSON array is used
    assert 'tvg-id="tw1" tvg-name="TW1" tvg-language="zho" group-title="台湾",TW1' in result
    assert "eng" not in result


def test_empty_playlist_is_just_header(conn):
    insert_country(conn, CN["code"], name_en=CN["name_en"], name_zh=CN["name_zh"], enabled=1)

    assert _build(conn) == "#EXTM3U\n"


def test_write_playlist_file_atomic_replaces(tmp_path):
    path = tmp_path / "nested" / "data" / "playlist.m3u"
    write_playlist_file(path, "old content\n")
    assert path.read_text(encoding="utf-8") == "old content\n"

    write_playlist_file(path, "new content\n")

    assert path.read_text(encoding="utf-8") == "new content\n"
    assert not (path.parent / "playlist.m3u.tmp").exists()
    assert [p.name for p in path.parent.iterdir()] == ["playlist.m3u"]


def test_regenerate_playlist_writes_file_with_settings_flags(conn, tmp_path):
    insert_country(conn, CN["code"], name_en=CN["name_en"], name_zh=CN["name_zh"], enabled=1)
    geo = insert_channel(conn, nanoid="geo", country="cn", name_en="Geo", is_geo_blocked=1)
    _ok_stream(conn, geo, "http://a/geo.m3u8")
    ch = insert_channel(conn, nanoid="n1", country="cn", name_en="CCTV-1", name_zh="央视一套", languages=["zho"])
    _ok_stream(conn, ch, "http://a/100.m3u8", latency_ms=100)
    _ok_stream(conn, ch, "http://a/200.m3u8", latency_ms=200)

    settings = Settings(exclude_geo_blocked=False, output_all_streams=True)
    result = regenerate_playlist(conn, settings, tmp_path)

    playlist_path = tmp_path / "playlist.m3u"
    assert result == playlist_path.read_text(encoding="utf-8")
    assert "geo.m3u8" in result
    lines = result.splitlines()
    assert lines[0] == "#EXTM3U"
    assert len(lines) == 7
    assert [lines[i] for i in (2, 4, 6)] == ["http://a/100.m3u8", "http://a/200.m3u8", "http://a/geo.m3u8"]
    assert all(lines[i].startswith("#EXTINF:") for i in (1, 3, 5))
    assert not (tmp_path / "playlist.m3u.tmp").exists()

    default_result = regenerate_playlist(conn, Settings(), tmp_path)
    assert "geo.m3u8" not in default_result
    assert "200.m3u8" not in default_result
    assert playlist_path.read_text(encoding="utf-8") == default_result


def test_m3u_groups_appended_after_countries_and_use_group_title(conn):
    insert_country(conn, "cn", name_en="China", name_zh="中国", enabled=1)
    fam = insert_channel(conn, nanoid="f1", country="cn", name_en="A TV", name_zh="甲台", languages=["zho"])
    insert_stream(conn, "http://f/a.m3u8", channel_id=fam, status="ok", ever_ok=1, latency_ms=10)
    c1 = insert_channel(conn, nanoid="m3u:1", country="m3u", name_en="B TV", name_zh="B TV",
                        source="m3u", canonical_key="btv", group_title="央视频道")
    insert_stream(conn, "http://m/b.m3u8", channel_id=c1, status="ok", ever_ok=1, latency_ms=5)
    c2 = insert_channel(conn, nanoid="m3u:2", country="m3u", name_en="C TV", name_zh="C TV",
                        source="m3u", canonical_key="ctv", group_title=None)
    insert_stream(conn, "http://m/c.m3u8", channel_id=c2, status="ok", ever_ok=1, latency_ms=5)
    out = build_playlist(conn, country_code=None, exclude_geo_blocked=True, output_all_streams=False)
    groups = [l.split('group-title="')[1].split('"')[0] for l in out.splitlines() if l.startswith("#EXTINF")]
    assert groups == ["中国", "其它", "央视频道"]


def test_m3u_only_accessible_via_playlist_and_country_route_returns_none(conn):
    insert_country(conn, "cn", name_en="China", name_zh="中国", enabled=1)
    c1 = insert_channel(conn, nanoid="m3u:1", country="m3u", name_en="B", name_zh="B",
                        source="m3u", canonical_key="b", group_title="央视频道")
    insert_stream(conn, "http://m/b.m3u8", channel_id=c1, status="ok", ever_ok=1, latency_ms=5)
    assert build_playlist(conn, country_code="m3u", exclude_geo_blocked=True, output_all_streams=False) is None
    assert build_playlist(conn, country_code="cn", exclude_geo_blocked=True, output_all_streams=False) == "#EXTM3U\n"


def test_shared_stream_linked_by_two_sources_emitted_once(conn):
    insert_country(conn, "cn", name_en="China", name_zh="中国", enabled=1)
    ch = insert_channel(conn, nanoid="f1", country="cn", name_en="A", name_zh="A")
    sid = insert_stream(conn, "http://a/1.m3u8", channel_id=ch, status="ok", ever_ok=1, latency_ms=10)
    conn.execute("INSERT INTO channel_streams(channel_id, stream_id, source) VALUES (?,?, 'collect')", (ch, sid))
    conn.commit()
    out = build_playlist(conn, country_code=None, exclude_geo_blocked=True, output_all_streams=True)
    assert out.count("http://a/1.m3u8") == 1


def test_merged_famelack_channel_uses_best_stream_across_sources(conn):
    insert_country(conn, "cn", name_en="China", name_zh="中国", enabled=1)
    ch = insert_channel(conn, nanoid="f1", country="cn", name_en="A", name_zh="A")
    insert_stream(conn, "http://f/slow.m3u8", channel_id=ch, status="ok", ever_ok=1, latency_ms=500)
    fast = insert_stream(conn, "http://m/fast.m3u8", status="ok", ever_ok=1, latency_ms=50)
    conn.execute("INSERT INTO channel_streams(channel_id, stream_id, source) VALUES (?,?, 'collect')", (ch, fast))
    conn.commit()
    out = build_playlist(conn, country_code=None, exclude_geo_blocked=True, output_all_streams=False)
    assert "http://m/fast.m3u8" in out and "http://f/slow.m3u8" not in out
    assert out.count("#EXTINF") == 1
