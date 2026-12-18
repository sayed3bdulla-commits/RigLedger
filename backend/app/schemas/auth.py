from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.common import Role

USERNAME_MAX = 64  # the column's size


def clean_username(value: str) -> str:
    """Any name the owner likes, in any language and of any length up to the column's: only blank
    names and invisible control characters are refused. Stored lower-case (see users.py)."""
    name = value.strip()
    if not name:
        raise ValueError("username is empty")
    if len(name) > USERNAME_MAX:
        raise ValueError(f"username is longer than {USERNAME_MAX} characters")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in name):
        raise ValueError("username has a control character")
    return name


class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)
    remember: bool = False


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    username: str
    display_name: str
    role: Role
    is_active: bool
    is_owner: bool
    partner_id: int | None
    last_login_at: datetime | None
    created_at: datetime


class MeOut(BaseModel):
    user: UserOut
    permissions: list[str]
    csrf_token: str
    session_expires_at: datetime


class ChangePasswordIn(BaseModel):
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=1, max_length=256)


class UserCreateIn(BaseModel):
    username: str = Field(min_length=1, max_length=256)
    display_name: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=256)
    role: Role
    partner_id: int | None = None

    @field_validator("username")
    @classmethod
    def _username(cls, value: str) -> str:
        return clean_username(value)


class UserUpdateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    display_name: str | None = Field(default=None, min_length=1, max_length=128)
    role: Role | None = None
    is_active: bool | None = None
    partner_id: int | None = None


class PasswordResetIn(BaseModel):
    new_password: str = Field(min_length=1, max_length=256)
