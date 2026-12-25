from app import db


def test_init_db_is_idempotent_and_seeds_defaults(conn):
    db.init_db(conn)  # 再跑一次不报错
    rows = {r["code"]: r for r in conn.execute("SELECT * FROM countries")}
    assert set(rows) == {"cn", "hk", "tw"}
    assert all(r["enabled"] == 1 for r in rows.values())
    assert rows["cn"]["name_zh"] == "中国"


def test_all_tables_exist(conn):
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"countries", "channels", "streams", "channel_streams",
            "translations", "settings", "refresh_runs"} <= names
