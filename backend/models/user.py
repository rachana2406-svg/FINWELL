from sqlalchemy import Column, Integer, String, Boolean, DateTime, Enum
from sqlalchemy.sql import func
from backend.models.base import Base


class User(Base):
    __tablename__ = "users"

    id            = Column(Integer, primary_key=True, index=True)
    username      = Column(String(50), unique=True, nullable=False, index=True)
    full_name     = Column(String(100))
    email         = Column(String(100), unique=True, nullable=False)
    hashed_pw     = Column(String(255), nullable=False)
    role          = Column(Enum("admin", "analyst"), default="analyst", nullable=False)
    is_active     = Column(Boolean, default=True)
    token_version = Column(Integer, nullable=False, default=1)
    created_at    = Column(DateTime, server_default=func.now())
    updated_at    = Column(DateTime, server_default=func.now(), onupdate=func.now())
