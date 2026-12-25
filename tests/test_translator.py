from app.translator import (normalize_name_key, load_builtin_dict, ensure_dict_translations,
                            lookup_translation, resolve_channel_name, refresh_channel_names)
from tests.helpers import insert_channel


def test_normalize():
    assert normalize_name_key("  CCTV-1  ") == "cctv-1"
    assert normalize_name_key("BBC   News\n") == "bbc news"


def test_dict_lookup_and_priority(conn):
    ensure_dict_translations(conn)
    assert lookup_translation(conn, "cctv-1") == ("央视一套", "dict")
    # LLM 行不能盖过词典
    conn.execute("INSERT OR REPLACE INTO translations VALUES ('cctv-1','CCTV-1','央视一台','llm','2026-01-01T00:00:00+00:00',0,NULL)")
    assert lookup_translation(conn, "cctv-1") == ("央视一套", "dict")


def test_manual_overrides_dict_then_clear_restores_dict(conn):
    ensure_dict_translations(conn)
    conn.execute("UPDATE translations SET name_zh='华视', source='manual' WHERE name_key='cctv-1'")
    assert lookup_translation(conn, "cctv-1") == ("华视", "manual")
    conn.execute("DELETE FROM translations WHERE name_key='cctv-1'")
    ensure_dict_translations(conn)  # 清空人工译文后恢复词典
    assert lookup_translation(conn, "cctv-1") == ("央视一套", "dict")


def test_channel_manual_beats_global_and_fallback_english(conn):
    ensure_dict_translations(conn)
    assert resolve_channel_name(conn, "CCTV-1", None) == ("央视一套", "dict")
    assert resolve_channel_name(conn, "CCTV-1", "我的台") == ("我的台", "manual")
    assert resolve_channel_name(conn, "Unknown Channel", None) == ("Unknown Channel", "none")


def test_failed_llm_row_with_null_zh_does_not_match(conn):
    conn.execute("INSERT INTO translations VALUES ('x channel','X Channel',NULL,'llm','2026-01-01T00:00:00+00:00',1,NULL)")
    assert lookup_translation(conn, "x channel") is None


def test_refresh_channel_names_updates_rows(conn):
    ensure_dict_translations(conn)
    cid = insert_channel(conn, nanoid="n1", country="cn", name_en="CCTV-1")
    assert refresh_channel_names(conn) == 1
    row = conn.execute("SELECT name_zh, translation_source FROM channels WHERE id=?", (cid,)).fetchone()
    assert (row["name_zh"], row["translation_source"]) == ("央视一套", "dict")
    assert refresh_channel_names(conn) == 0  # 无变化不重复计


def test_builtin_dict_loaded_with_normalized_keys():
    d = load_builtin_dict()
    assert d["cctv-1"] == "央视一套"
    assert d["cgtn français"] == "中国国际电视台法语频道"
    assert load_builtin_dict() is d  # 结果缓存


def test_ensure_dict_translations_inserts_once(conn):
    assert ensure_dict_translations(conn) == len(load_builtin_dict())
    assert ensure_dict_translations(conn) == 0
    row = conn.execute(
        "SELECT name_key, name_en, name_zh, source FROM translations WHERE name_key='cctv-1'"
    ).fetchone()
    assert tuple(row) == ("cctv-1", "cctv-1", "央视一套", "dict")


def test_llm_translation_used_when_no_manual_or_dict(conn):
    conn.execute("INSERT INTO translations VALUES ('x channel','X Channel','未知频道','llm','2026-01-01T00:00:00+00:00',0,NULL)")
    assert lookup_translation(conn, "x channel") == ("未知频道", "llm")
    assert resolve_channel_name(conn, "  X   Channel ", None) == ("未知频道", "llm")


def test_empty_manual_zh_does_not_shadow_dict(conn):
    ensure_dict_translations(conn)
    conn.execute("UPDATE translations SET name_zh='', source='manual' WHERE name_key='cctv-1'")
    assert lookup_translation(conn, "cctv-1") == ("央视一套", "dict")


def test_refresh_channel_names_limited_to_channel_id(conn):
    ensure_dict_translations(conn)
    c1 = insert_channel(conn, nanoid="n1", country="cn", name_en="CCTV-1")
    c2 = insert_channel(conn, nanoid="n2", country="cn", name_en="Unknown Channel")
    assert refresh_channel_names(conn, channel_id=c1) == 1
    rows = conn.execute("SELECT id, name_zh, translation_source FROM channels ORDER BY id").fetchall()
    assert (rows[0]["name_zh"], rows[0]["translation_source"]) == ("央视一套", "dict")
    assert (rows[1]["name_zh"], rows[1]["translation_source"]) == ("Unknown Channel", "none")
    assert refresh_channel_names(conn, channel_id=c2) == 0
