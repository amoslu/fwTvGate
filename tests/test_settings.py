import pytest
from app.settings import Settings, get_settings, put_settings

def test_defaults(conn):
    assert get_settings(conn) == Settings()

def test_partial_update_and_persist(conn):
    put_settings(conn, {"probe_concurrency": 4, "exclude_geo_blocked": False})
    s = get_settings(conn)
    assert s.probe_concurrency == 4 and s.exclude_geo_blocked is False
    assert s.failure_threshold == 3

def test_invalid_updates_rejected_atomically(conn):
    with pytest.raises(ValueError):
        put_settings(conn, {"probe_concurrency": 5, "unknown": 1})
    with pytest.raises(ValueError):
        put_settings(conn, {"failure_threshold": 0})
    with pytest.raises(ValueError):
        put_settings(conn, {"refresh_interval_hours": True})
    with pytest.raises(ValueError):
        put_settings(conn, {"user_agent": "  "})
    assert get_settings(conn) == Settings()

def test_float_coercion(conn):
    put_settings(conn, {"refresh_interval_hours": 2})
    assert get_settings(conn).refresh_interval_hours == 2.0

def test_float_overflow_rejected_on_write(conn):
    with pytest.raises(ValueError):
        put_settings(conn, {"refresh_interval_hours": 10**400})
    assert get_settings(conn) == Settings()

def test_stored_float_overflow_falls_back_to_default(conn):
    conn.execute(
        "INSERT INTO settings(key, value) VALUES ('refresh_interval_hours', ?)",
        (str(10**400),),
    )
    conn.commit()
    assert get_settings(conn) == Settings()
