from datetime import datetime
import re
from typing import Literal, Optional
from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator


def _validate_password_strength(v: str) -> str:
    if len(v) < 8:
        raise ValueError("Password must be at least 8 characters long")
    if not re.search(r"[A-Z]", v) or not re.search(r"[a-z]", v) or not re.search(r"[0-9!@#$%^&*(),.?\":{}|<>_\-]", v):
        raise ValueError("Password must include uppercase, lowercase, and a number or special character")
    return v


class UserCreate(BaseModel):
    username:  str = Field(..., min_length=3, max_length=50, pattern=r"^[a-zA-Z0-9._-]+$")
    full_name: Optional[str] = Field(None, max_length=100)
    email:     EmailStr
    password:  str
    role:      Literal["admin", "analyst"] = "analyst"

    @field_validator("password")
    @classmethod
    def check_password(cls, v: str) -> str:
        return _validate_password_strength(v)


class UserUpdate(BaseModel):
    full_name: Optional[str] = Field(None, max_length=100)
    email:     Optional[EmailStr] = None
    password:  Optional[str] = None
    role:      Optional[Literal["admin", "analyst"]] = None
    is_active: Optional[bool] = None

    @field_validator("password")
    @classmethod
    def check_password(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        return _validate_password_strength(v)


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id:         int
    username:   str
    full_name:  Optional[str]
    email:      str
    role:       str
    is_active:  bool
    created_at: Optional[datetime]
