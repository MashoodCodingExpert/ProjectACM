"""Signed bearer-token auth (the single auth implementation for the MVP).

A student starts without an email: POST /auth/session creates a private account and returns a
signed token the browser keeps. Bearer tokens are not sent automatically by the browser, so
cookie CSRF does not apply.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated

import jwt
from fastapi import Depends, Header
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.errors import ApiError
from app.models import User

ALGORITHM = "HS256"
ISSUER = "student-budget"


def issue_token(user: User) -> str:
    s = get_settings()
    now = datetime.now(UTC)
    payload = {
        "sub": str(user.id),
        "iss": ISSUER,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(days=s.auth_token_ttl_days)).timestamp()),
    }
    return jwt.encode(payload, s.auth_secret, algorithm=ALGORITHM)


def _decode(token: str) -> uuid.UUID:
    try:
        payload = jwt.decode(
            token,
            get_settings().auth_secret,
            algorithms=[ALGORITHM],
            issuer=ISSUER,
            options={"require": ["sub", "exp", "iss"]},
        )
        return uuid.UUID(payload["sub"])
    except (jwt.PyJWTError, ValueError, KeyError) as exc:
        raise ApiError(401, "unauthorized", "Your session has expired. Start again.") from exc


def current_user(
    db: Annotated[Session, Depends(get_db)],
    authorization: Annotated[str | None, Header()] = None,
) -> User:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise ApiError(401, "unauthorized", "Sign in to continue.")
    user_id = _decode(authorization.split(" ", 1)[1].strip())
    user = db.get(User, user_id)
    if user is None:
        raise ApiError(401, "unauthorized", "This account no longer exists.")
    return user


CurrentUser = Annotated[User, Depends(current_user)]
DbSession = Annotated[Session, Depends(get_db)]
