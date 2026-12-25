from __future__ import annotations

import hmac

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel

from app.auth import SESSION_COOKIE_NAME, SESSION_TTL_SECONDS, create_session_token

router = APIRouter(prefix="/api/auth")


class LoginPayload(BaseModel):
    password: str


@router.post("/login")
async def login(
    payload: LoginPayload, request: Request, response: Response
) -> dict[str, bool]:
    expected = request.app.state.config.admin_password
    if not hmac.compare_digest(
        payload.password.encode("utf-8"), expected.encode("utf-8")
    ):
        raise HTTPException(status_code=401, detail="invalid password")
    token = create_session_token(request.app.state.config.secret)
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        max_age=SESSION_TTL_SECONDS,
        httponly=True,
        samesite="lax",
        path="/",
    )
    return {"ok": True}


@router.post("/logout")
async def logout(response: Response) -> dict[str, bool]:
    response.delete_cookie(SESSION_COOKIE_NAME, path="/")
    return {"ok": True}
