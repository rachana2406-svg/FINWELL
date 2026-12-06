from sqlalchemy import Column, Integer, String, Float, Boolean, DateTime, Enum, ForeignKey
from sqlalchemy.sql import func
from backend.models.base import Base


class Application(Base):
    __tablename__ = "applications"

    id               = Column(Integer, primary_key=True, index=True)
    customer_ref     = Column(String(50), unique=True, nullable=False, index=True)
    ext_source_2     = Column(Float)
    ext_source_3     = Column(Float)
    amt_credit       = Column(Float)
    amt_annuity      = Column(Float)
    amt_income_total = Column(Float)
    days_birth       = Column(Float)
    days_employed    = Column(Float)
    days_id_publish  = Column(Float)
    region_rating    = Column(Integer)
    cnt_fam_members  = Column(Integer)
    code_gender      = Column(String(5))
    education_type   = Column(String(100))
    status           = Column(Enum("pending", "approved", "rejected", "review"), default="pending")
    is_active        = Column(Boolean, default=True)
    created_by       = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at       = Column(DateTime, server_default=func.now())
    updated_at       = Column(DateTime, server_default=func.now(), onupdate=func.now())
