from datetime import datetime
import re
from string import punctuation
from typing import Optional

from pydantic import BaseModel, ConfigDict, EmailStr, Field, StrictBool, field_validator


PASSWORD_REQUIREMENTS = (
    "Password must be 10–16 characters and include at least one lowercase letter, "
    "one uppercase letter, one digit, and one special character (e.g. !@#$%)."
)


class UserCreate(BaseModel):
    email: EmailStr
    full_name: Optional[str] = None


class CompleteSignup(BaseModel):
    token: str
    password: str

    @field_validator("password")
    @classmethod
    def validate_password(cls, value: str) -> str:
        if not (
            10 <= len(value) <= 16
            and re.search(r"[a-z]", value)
            and re.search(r"[A-Z]", value)
            and re.search(r"[0-9]", value)
            and any(character in punctuation for character in value)
        ):
            raise ValueError(PASSWORD_REQUIREMENTS)
        return value


class UserRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    full_name: Optional[str] = None
    created_at: datetime
    auth_provider: str
    email_verified: bool
    google_linked: bool
    password_enabled: bool


class Message(BaseModel):
    message: str


class EmailRequest(BaseModel):
    email: EmailStr


class OAuthStart(BaseModel):
    authorization_url: str


class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"


class LogoutRequest(BaseModel):
    session_id: Optional[str] = Field(default=None, min_length=1, max_length=64)
    clear_cookie: StrictBool = True
