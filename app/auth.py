from __future__ import annotations

import hashlib
import hmac
from datetime import datetime, timezone

SESSION_COOKIE_NAME = "fwtvgate_session"
SESSION_TTL_SECONDS = 7 * 24 * 3600


def _sign(secret: str, payload: str) -> str:
    return hmac.new(
        secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256
    ).hexdigest()


def create_session_token(secret: str, *, now: datetime | None = None) -> str:
    if now is None:
        now = datetime.now(timezone.utc)
    exp = int(now.timestamp()) + SESSION_TTL_SECONDS
    payload = f"admin:{exp}"
    return f"{payload}:{_sign(secret, payload)}"


def verify_session_token(
    secret: str, token: str, *, now: datetime | None = None
) -> bool:
    if not isinstance(token, str):
        return False
    parts = token.split(":")
    if len(parts) != 3:
        return False
    user, exp_raw, sig = parts
    if user != "admin":
        return False
    try:
        exp = int(exp_raw)
    except ValueError:
        return False
    expected = _sign(secret, f"{user}:{exp_raw}")
    if not hmac.compare_digest(expected.encode("utf-8"), sig.encode("utf-8")):
        return False
    if now is None:
        now = datetime.now(timezone.utc)
    return exp > int(now.timestamp())
