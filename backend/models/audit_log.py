from sqlalchemy import Column, Integer, String, DateTime, Enum, ForeignKey, JSON
from sqlalchemy.sql import func
from backend.models.base import Base


class AuditLog(Base):
    __tablename__ = "audit_log"

    id        = Column(Integer, primary_key=True, index=True)
    user_id   = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    action    = Column(Enum("CREATE", "READ", "UPDATE", "DELETE", "LOGIN", "LOGOUT"), nullable=False)
    entity    = Column(String(50))
    entity_id = Column(Integer)
    details   = Column(JSON)
    timestamp = Column(DateTime, server_default=func.now())
