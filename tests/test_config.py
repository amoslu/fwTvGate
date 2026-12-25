from pathlib import Path
import pytest
from app.config import Config, DEFAULT_UPSTREAM_BASES, load_or_create_secret


def test_from_env_requires_admin_password():
    with pytest.raises(ValueError):
        Config.from_env({})


def test_from_env_defaults():
    cfg = Config.from_env({"FWTGATE_ADMIN_PASSWORD": "pw"})
    assert cfg.data_dir == Path("/data") and cfg.port == 8080
    assert cfg.llm_enabled is False
    assert cfg.upstream_bases == DEFAULT_UPSTREAM_BASES
    assert cfg.db_path == Path("/data/fwtvgate.db")


def test_llm_enabled_needs_all_three():
    base = {"FWTGATE_ADMIN_PASSWORD": "pw", "LLM_BASE_URL": "http://x", "LLM_API_KEY": "k"}
    assert Config.from_env(base).llm_enabled is False
    assert Config.from_env({**base, "LLM_MODEL": "m"}).llm_enabled is True


def test_llm_bases_and_secret():
    cfg = Config.from_env({"FWTGATE_ADMIN_PASSWORD": "pw", "FWTGATE_UPSTREAM_BASES": "http://a/, http://b"})
    assert cfg.upstream_bases == ("http://a/", "http://b")


def test_secret_generated_once_and_persisted(tmp_path):
    cfg = Config(admin_password="pw", data_dir=tmp_path)
    s1 = load_or_create_secret(cfg)
    s2 = load_or_create_secret(cfg)
    assert s1 and s1 == s2 and (tmp_path / "secret_key").exists()


def test_secret_from_config_wins(tmp_path):
    cfg = Config(admin_password="pw", data_dir=tmp_path, secret="given")
    assert load_or_create_secret(cfg) == "given"
