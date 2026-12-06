from sqlalchemy import Column, Integer, Float, String, DateTime, ForeignKey, SmallInteger
from sqlalchemy.sql import func
from backend.models.base import Base


class Prediction(Base):
    __tablename__ = "predictions"

    id                  = Column(Integer, primary_key=True, index=True)
    application_id      = Column(Integer, ForeignKey("applications.id", ondelete="CASCADE"), nullable=True)
    default_probability = Column(Float, nullable=False)
    threshold_used      = Column(Float, nullable=False)
    prediction          = Column(SmallInteger, nullable=False)
    result_text         = Column(String(255))
    cost_at_threshold   = Column(Float)
    predicted_by        = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    predicted_at        = Column(DateTime, server_default=func.now())
