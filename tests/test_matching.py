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
    ("  ", None),
    ("🔴", None),
    ("---", None),
    ("", None),
])
def test_normalize_channel_name(raw, expected):
    assert normalize_channel_name(raw) == expected


def test_channel_keys_combines_and_dedupes():
    assert channel_keys(None, "", "CCTV-1", "央视一套", "CCTV1", "  ") == {"cctv1", "央视一套"}


def test_channel_keys_empty_when_all_invalid():
    assert channel_keys(None, "", "🔴") == set()
