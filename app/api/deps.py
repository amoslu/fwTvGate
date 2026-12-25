from __future__ import annotations

import sqlite3
from collections.abc import Iterator

from fastapi import HTTPException, Request

from app import db
from app.auth import SESSION_COOKIE_NAME, verify_session_token


def get_conn(request: Request) -> Iterator[sqlite3.Connection]:
    conn = db.connect(request.app.state.db_path)
    try:
        yield conn
    finally:
        conn.close()


def require_auth(request: Request) -> None:
    token = request.cookies.get(SESSION_COOKIE_NAME)
    if not token or not verify_session_token(
        request.app.state.config.secret, token
    ):
        raise HTTPException(status_code=401, detail="not authenticated")
