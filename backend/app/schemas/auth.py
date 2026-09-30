from datetime import datetime
from typing import Optional

from pydantic import BaseModel, ConfigDict, EmailStr, Field


class UserCreate(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8)
    full_name: Optional[str] = None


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
