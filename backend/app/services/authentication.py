"""Password hashing and opaque server-side session helpers."""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.session import get_db
from app.models.domain import AuthSession, AuthUser, Rider
from app.models.enums import UserRole

_PBKDF2_ROUNDS = 310_000


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, _PBKDF2_ROUNDS)
    return "pbkdf2_sha256${}${}${}".format(
        _PBKDF2_ROUNDS,
        base64.urlsafe_b64encode(salt).decode("ascii"),
        base64.urlsafe_b64encode(digest).decode("ascii"),
    )


def verify_password(password: str, encoded: str) -> bool:
    try:
        algorithm, rounds, salt_text, digest_text = encoded.split("$", 3)
        if algorithm != "pbkdf2_sha256":
            return False
        salt = base64.urlsafe_b64decode(salt_text.encode("ascii"))
        expected = base64.urlsafe_b64decode(digest_text.encode("ascii"))
        actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, int(rounds))
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False


def new_session_token() -> str:
    return secrets.token_urlsafe(32)


def digest_session_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class AuthIdentity:
    id: str
    username: str
    role: UserRole
    rider_id: str | None
    name: str


def public_identity(user: AuthUser, rider: Rider | None = None) -> AuthIdentity:
    return AuthIdentity(
        id=user.id,
        username=user.username,
        role=user.role,
        rider_id=user.rider_id,
        name=rider.name if rider is not None else user.username,
    )


def _expired(expires_at: datetime) -> bool:
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    return expires_at <= datetime.now(timezone.utc)


def get_current_identity(
    request: Request,
    db: Session = Depends(get_db),
) -> AuthIdentity:
    settings = get_settings()
    raw_token = request.cookies.get(settings.AUTH_COOKIE_NAME)
    if not raw_token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required.")

    session = db.get(AuthSession, digest_session_token(raw_token))
    if session is None or _expired(session.expires_at):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session is invalid or expired.")
    user = db.get(AuthUser, session.user_id)
    if user is None or not user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session is invalid or expired.")
    rider = db.get(Rider, user.rider_id) if user.rider_id else None
    if user.role == UserRole.RIDER and rider is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Rider account is not linked to an active rider.")
    return public_identity(user, rider)


def require_dispatcher(identity: AuthIdentity = Depends(get_current_identity)) -> AuthIdentity:
    if identity.role != UserRole.DISPATCHER:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Dispatcher access required.")
    return identity


def require_rider(identity: AuthIdentity = Depends(get_current_identity)) -> AuthIdentity:
    if identity.role != UserRole.RIDER or not identity.rider_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Rider access required.")
    return identity


def session_expiry() -> datetime:
    return datetime.now(timezone.utc) + timedelta(hours=get_settings().AUTH_SESSION_TTL_HOURS)
