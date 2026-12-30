import pytest
from app.matching import channel_keys, normalize_channel_name


@pytest.mark.parametrize("raw, expected", [
    ("CCTV-1", "cctv1"),
    ("CCTV1", "cctv1"),
    ("[BD]cctv1", "cctv1"),
    ("CCTV1 综合", "cctv1综合"),
    ("CCTV-1 综合", "cctv1综合"),
    ("TVB翡翠台 1080P", "tvb翡翠台"),
    ("翡翠台4K", "翡翠台"),
    ("翡翠台 HD", "翡翠台"),
    ("翡翠台高清", "翡翠台"),
    ("高清 翡翠台", "翡翠台"),
    ("藍光 翡翠台", "翡翠台"),
    ("翡翠台標清", "翡翠台"),
    ("鳳凰資訊 PhoenixTVNews", "凤凰资讯phoenixtvnews"),
    ("浙江新闻", "浙江新闻"),
    ("CCTV5+", "cctv5+"),
    ("CCTV+ 1", "cctv+1"),
    # 画质标记后跟空格/标点
    ("翡翠台 HD ", "翡翠台"),
    ("CCTV1 HD  ", "cctv1"),
    ("翡翠台 HD。", "翡翠台"),
    ("翡翠台HD.", "翡翠台"),
    ("TVB 高清 ", "tvb"),
    ("翡翠台 4K ", "翡翠台"),
    ("CCTV1 HD, 1080P", "cctv1"),
    # 超高清
    ("广东卫视超高清", "广东卫视"),
    ("超高清 翡翠台", "翡翠台"),
    # 保留 &
    ("A&B", "a&b"),
    ("  ", None),
    ("🔴", None),
    ("---", None),
    ("", None),
])
def test_normalize_channel_name(raw, expected):
    assert normalize_channel_name(raw) == expected


@pytest.mark.parametrize("raw", [
    "翡翠台 HD ",
    "翡翠台 HD。",
    "翡翠台HD.",
    "CCTV1 HD, 1080P",
    "TVB 高清 ",
    "超高清 翡翠台",
    "[BD][HD]CCTV1 1080P",
    "鳳凰資訊 PhoenixTVNews",
    "CCTV+ 1",
    "A&B",
    "🔴",
    "",
])
def test_normalize_channel_name_is_idempotent(raw):
    once = normalize_channel_name(raw)
    assert normalize_channel_name(once or "") == once


def test_channel_keys_combines_and_dedupes():
    assert channel_keys(None, "", "CCTV-1", "央视一套", "CCTV1", "  ") == {"cctv1", "央视一套"}


def test_channel_keys_empty_when_all_invalid():
    assert channel_keys(None, "", "🔴") == set()
