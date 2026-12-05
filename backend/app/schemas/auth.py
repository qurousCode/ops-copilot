"""Authentication request and public identity schemas."""
from __future__ import annotations

from pydantic import BaseModel, Field

from app.models.enums import UserRole


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=200)
    password: str = Field(min_length=1, max_length=1024)


class CurrentUserResponse(BaseModel):
    id: str
    username: str
    name: str
    role: UserRole
    rider_id: str | None = None
