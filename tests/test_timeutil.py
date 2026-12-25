from app import timeutil


def test_now_iso_format_is_utc_seconds():
    assert timeutil.now_iso().endswith("+00:00")
    assert len(timeutil.now_iso()) == 25  # 2026-12-25T05:00:00+00:00


def test_parse_iso_roundtrip():
    iso = timeutil.to_iso(timeutil.utcnow())
    assert timeutil.to_iso(timeutil.parse_iso(iso)) == iso
