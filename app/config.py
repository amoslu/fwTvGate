from __future__ import annotations

import os
import secrets
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

DEFAULT_UPSTREAM_BASES: tuple[str, ...] = (
    "https://raw.githubusercontent.com/famelack/famelack-data/main/",
    "https://cdn.jsdelivr.net/gh/famelack/famelack-data@main/",
)


@dataclass(frozen=True)
class Config:
    admin_password: str
    data_dir: Path = Path("/data")
    port: int = 8080
    secret: str = ""
    llm_base_url: str = ""
    llm_api_key: str = ""
    llm_model: str = ""
    upstream_bases: tuple[str, ...] = DEFAULT_UPSTREAM_BASES
    web_dir: Path | None = None

    @property
    def llm_enabled(self) -> bool:
        return bool(self.llm_base_url and self.llm_api_key and self.llm_model)

    @property
    def db_path(self) -> Path:
        return self.data_dir / "fwtvgate.db"

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Config:
        if env is None:
            env = os.environ
        password = env.get("FWTGATE_ADMIN_PASSWORD", "")
        if not password:
            raise ValueError("FWTGATE_ADMIN_PASSWORD is required")

        port_raw = env.get("FWTGATE_PORT", "")
        port = int(port_raw) if port_raw else 8080

        data_dir_raw = env.get("FWTGATE_DATA_DIR", "")
        data_dir = Path(data_dir_raw) if data_dir_raw else Path("/data")

        upstream_raw = env.get("FWTGATE_UPSTREAM_BASES", "")
        upstream_bases = tuple(
            base.strip() for base in upstream_raw.split(",") if base.strip()
        ) or DEFAULT_UPSTREAM_BASES

        web_dir_raw = env.get("FWTGATE_WEB_DIR", "")
        web_dir = Path(web_dir_raw) if web_dir_raw else None

        return cls(
            admin_password=password,
            data_dir=data_dir,
            port=port,
            secret=env.get("FWTGATE_SECRET", ""),
            llm_base_url=env.get("LLM_BASE_URL", ""),
            llm_api_key=env.get("LLM_API_KEY", ""),
            llm_model=env.get("LLM_MODEL", ""),
            upstream_bases=upstream_bases,
            web_dir=web_dir,
        )


def load_or_create_secret(config: Config) -> str:
    if config.secret:
        return config.secret
    path = config.data_dir / "secret_key"
    if path.exists():
        existing = path.read_text(encoding="utf-8").strip()
        if existing:
            return existing
    config.data_dir.mkdir(parents=True, exist_ok=True)
    secret = secrets.token_urlsafe(32)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fd = -1
            fh.write(secret)
    finally:
        if fd >= 0:
            os.close(fd)
    return secret
