from datetime import datetime
from typing import Optional
from pydantic import BaseModel


class PredictionOut(BaseModel):
    id:                  int
    application_id:      Optional[int]
    default_probability: float
    threshold_used:      float
    prediction:          int
    result_text:         Optional[str]
    cost_at_threshold:   Optional[float]
    predicted_by:        Optional[int]
    predicted_at:        Optional[datetime]

    class Config:
        from_attributes = True
