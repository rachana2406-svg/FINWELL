"""Declarative SQLAlchemy base shared by ORM models without DB engine side effects."""

from sqlalchemy.orm import declarative_base

Base = declarative_base()
