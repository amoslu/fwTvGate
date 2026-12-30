import pytest
from app.m3u import (
    DEFAULT_M3U_FEEDS, HERBERT_FEEDS, M3UEntry, M3UParseError,
    entry_match_keys, is_vod_entry, is_youtube_url, parse_m3u,
)

SAMPLE = (
    '\ufeff#EXTM3U x-tvg-url="x"\n'
    '#EXTINF:-1 tvg-name="CCTV1" group-title="央视高清" tvg-language="国语",CCTV-1 综合\n'
    'http://live.test/1.m3u8\n'
    "#EXTINF:-1 group-title='港澳台频道',TVB翡翠台 1080P\n"
    "https://live.test/2.m3u8\n"
    '#EXTINF:-1 tvg-name="No URL",X\n\n'
    "#EXTINF:-1 tvg-name=\"Bad URL\",Y\nrtmp://live.test/x\n"
    "#EXTGRP:其他频道\n"
    '#EXTINF:-1 tvg-name="Grp",Z\n'
    "http://live.test/3.m3u8\n"
)

def test_parse_m3u_fields_and_edge_cases():
    entries = parse_m3u(SAMPLE)
    assert [(e.name, e.display_name, e.group_title, e.language, e.url) for e in entries] == [
        ("CCTV1", "CCTV-1 综合", "央视高清", "国语", "http://live.test/1.m3u8"),
        ("TVB翡翠台 1080P", "TVB翡翠台 1080P", "港澳台频道", "", "https://live.test/2.m3u8"),
        ("Grp", "Z", "其他频道", "", "http://live.test/3.m3u8"),
    ]

def test_parse_m3u_requires_header():
    with pytest.raises(M3UParseError):
        parse_m3u("<html>oops</html>")

def test_youtube_hosts():
    for url in (
        "https://www.youtube.com/watch?v=x",
        "https://youtu.be/x",
        "https://youtube-nocookie.com/embed/x",
        "HTTP://YOUTUBE.COM/watch?v=x",
    ):
        assert is_youtube_url(url) is True
    assert is_youtube_url("http://[bad-ipv6]/x") is False
    assert is_youtube_url("https://example.com/youtube.com/watch") is False

def _e(name, url, group="其他频道"):
    return M3UEntry(name=name, display_name=name, group_title=group, language="", url=url)

@pytest.mark.parametrize("entry", [
    _e("1993年春晚", "http://a/1.m3u8"),
    _e("春晚2024", "http://a/2.m3u8"),
    _e("某剧合集", "http://a/3.m3u8"),
    _e("某剧 完整版", "http://a/4.m3u8"),
    _e("古代剧", "https://cdn.test/vod/clip.mp4"),
    _e("直播回放", "https://cdn.test/record/abc.m3u8"),
    _e("三国演义", "https://live.metshop.top/huya/11602081"),
    _e("狂飙", "https://live.metshop.top/yy/1355142167"),
])
def test_vod_entries(entry):
    assert is_vod_entry(entry) is True

@pytest.mark.parametrize("entry", [
    _e("环球电视", "http://utv1.hqtvzb.com:9999/hls/world.m3u8"),
    _e("CCTV5+", "http://a/cctv5plus.m3u8"),
    _e("凤凰资讯", "http://43.152.224.209/qctv.fengshows.cn/live/0701pin72.flv"),
    _e("某直播", "https://live.metshop.top/huya/11602081", group="央视频道"),
    _e("CCTV13", "http://a/cctv13.m3u8"),
])
def test_live_entries_not_vod(entry):
    assert is_vod_entry(entry) is False

def test_entry_match_keys_order_and_dedupe():
    e = M3UEntry(name="[BD]cctv1", display_name="CCTV1", group_title="", language="", url="http://x")
    assert entry_match_keys(e) == ["cctv1"]
    e2 = M3UEntry(name="", display_name="🔴", group_title="", language="", url="http://x")
    assert entry_match_keys(e2) == []

def test_feed_definitions():
    assert len(HERBERT_FEEDS) == 21
    assert [f.feed_id for f in DEFAULT_M3U_FEEDS][:2] == ["collect", "herbert:cn"]
    ids = {f.feed_id for f in DEFAULT_M3U_FEEDS}
    assert "herbert:o_all" not in ids and "herbert:all" not in ids
    collect = DEFAULT_M3U_FEEDS[0]
    assert collect.path == "best_sorted.m3u"
    assert collect.bases[0].startswith("https://raw.githubusercontent.com/zilong7728/Collect-IPTV/")
