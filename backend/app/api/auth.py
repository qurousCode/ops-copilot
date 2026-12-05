"""Login, current user, and logout endpoints."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.session import get_db
from app.models.domain import AuthSession, AuthUser, Rider
from app.models.enums import UserRole
from app.schemas.auth import CurrentUserResponse, LoginRequest
from app.services.authentication import (
    AuthIdentity,
    digest_session_token,
    get_current_identity,
    new_session_token,
    public_identity,
    session_expiry,
    verify_password,
)

router = APIRouter(prefix="/auth", tags=["Authentication"])


def _secure_cookie(request: Request) -> bool:
    forwarded_proto = request.headers.get("x-forwarded-proto", "").split(",", 1)[0].strip()
    return get_settings().ENVIRONMENT != "development" or request.url.scheme == "https" or forwarded_proto == "https"


def _response_identity(identity: AuthIdentity) -> CurrentUserResponse:
    return CurrentUserResponse(
        id=identity.id,
        username=identity.username,
        name=identity.name,
        role=identity.role,
        rider_id=identity.rider_id,
    )


@router.post("/login", response_model=CurrentUserResponse)
def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
):
    username = body.username.strip().lower()
    user = db.query(AuthUser).filter(AuthUser.username == username).first()
    if user is None or not user.is_active or not verify_password(body.password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid username or password.")

    rider = db.get(Rider, user.rider_id) if user.rider_id else None
    if user.role == UserRole.RIDER and rider is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid username or password.")

    raw_token = new_session_token()
    expires_at = session_expiry()
    db.add(AuthSession(token_hash=digest_session_token(raw_token), user_id=user.id, expires_at=expires_at))
    db.commit()

    settings = get_settings()
    response.set_cookie(
        key=settings.AUTH_COOKIE_NAME,
        value=raw_token,
        httponly=True,
        secure=_secure_cookie(request),
        samesite="lax",
        max_age=settings.AUTH_SESSION_TTL_HOURS * 60 * 60,
        path="/",
    )
    return _response_identity(public_identity(user, rider))


@router.get("/me", response_model=CurrentUserResponse)
def current_user(identity: AuthIdentity = Depends(get_current_identity)):
    return _response_identity(identity)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(request: Request, response: Response, db: Session = Depends(get_db)) -> Response:
    settings = get_settings()
    raw_token = request.cookies.get(settings.AUTH_COOKIE_NAME)
    if raw_token:
        session = db.get(AuthSession, digest_session_token(raw_token))
        if session is not None:
            db.delete(session)
            db.commit()
    response.delete_cookie(
        key=settings.AUTH_COOKIE_NAME,
        path="/",
        secure=_secure_cookie(request),
        httponly=True,
        samesite="lax",
    )
    response.status_code = status.HTTP_204_NO_CONTENT
    return response
