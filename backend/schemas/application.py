import math
from datetime import datetime
from typing import List, Literal, Optional
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

ApplicationStatus = Literal["pending", "approved", "rejected", "review"]
StatusChangeReason = Literal[
    "manual_review",
    "additional_information",
    "data_correction",
    "policy_exception",
    "other",
]
GenderType = Literal["M", "F", "XNA"]
EducationType = Literal[
    "Secondary / secondary special",
    "Higher education",
    "Incomplete higher",
    "Lower secondary",
    "Academic degree",
]
DAYS_EMPLOYED_SENTINEL = 365243

FEATURE_CONSTRAINTS = {
    "ext_source_2": {"ge": 0.0, "le": 1.0, "allow_inf_nan": False},
    "ext_source_3": {"ge": 0.0, "le": 1.0, "allow_inf_nan": False},
    "amt_credit": {"gt": 0.0, "allow_inf_nan": False},
    "amt_annuity": {"gt": 0.0, "allow_inf_nan": False},
    "amt_income_total": {"gt": 0.0, "allow_inf_nan": False},
    "days_birth": {"lt": 0.0, "allow_inf_nan": False},
    "days_employed": {"allow_inf_nan": False},
    "days_id_publish": {"le": 0.0, "allow_inf_nan": False},
    "region_rating": {"ge": 1, "le": 3},
    "cnt_fam_members": {"ge": 1, "le": 20},
}

MODEL_TO_APPLICATION_FIELD = {
    "EXT_SOURCE_2": "ext_source_2",
    "EXT_SOURCE_3": "ext_source_3",
    "AMT_CREDIT": "amt_credit",
    "AMT_ANNUITY": "amt_annuity",
    "AMT_INCOME_TOTAL": "amt_income_total",
    "DAYS_BIRTH": "days_birth",
    "DAYS_EMPLOYED": "days_employed",
    "DAYS_ID_PUBLISH": "days_id_publish",
    "REGION_RATING_CLIENT": "region_rating",
    "CNT_FAM_MEMBERS": "cnt_fam_members",
    "CODE_GENDER": "code_gender",
    "NAME_EDUCATION_TYPE": "education_type",
}


def reject_boolean_value(value):
    if isinstance(value, bool):
        raise ValueError("Must be a numeric value, not a boolean.")
    return value


def require_finite_float_value(value: Optional[float]) -> Optional[float]:
    if value is not None and not math.isfinite(value):
        raise ValueError("Value must be finite (NaN and Infinity are not allowed).")
    return value


def validate_days_employed_value(value: Optional[float]) -> Optional[float]:
    if value is None:
        return None
    if value <= 0 or value == DAYS_EMPLOYED_SENTINEL:
        return value
    raise ValueError(
        f"days_employed must be <= 0 or {DAYS_EMPLOYED_SENTINEL} (documented placeholder)."
    )


class _ApplicationFieldsMixin(BaseModel):
    ext_source_2:     Optional[float] = Field(default=None, **FEATURE_CONSTRAINTS["ext_source_2"])
    ext_source_3:     Optional[float] = Field(default=None, **FEATURE_CONSTRAINTS["ext_source_3"])
    amt_credit:       Optional[float] = Field(default=None, **FEATURE_CONSTRAINTS["amt_credit"])
    amt_annuity:      Optional[float] = Field(default=None, **FEATURE_CONSTRAINTS["amt_annuity"])
    amt_income_total: Optional[float] = Field(default=None, **FEATURE_CONSTRAINTS["amt_income_total"])
    days_birth:       Optional[float] = Field(default=None, **FEATURE_CONSTRAINTS["days_birth"])
    days_employed:    Optional[float] = Field(default=None, **FEATURE_CONSTRAINTS["days_employed"])
    days_id_publish:  Optional[float] = Field(default=None, **FEATURE_CONSTRAINTS["days_id_publish"])
    region_rating:    Optional[int]   = Field(default=None, **FEATURE_CONSTRAINTS["region_rating"])
    cnt_fam_members:  Optional[int]   = Field(default=None, **FEATURE_CONSTRAINTS["cnt_fam_members"])
    code_gender:      Optional[GenderType] = None
    education_type:   Optional[EducationType] = None

    @field_validator(
        "ext_source_2", "ext_source_3", "amt_credit", "amt_annuity",
        "amt_income_total", "days_birth", "days_employed", "days_id_publish",
        "region_rating", "cnt_fam_members",
        mode="before",
    )
    @classmethod
    def reject_booleans(cls, value):
        return reject_boolean_value(value)

    @field_validator(
        "ext_source_2", "ext_source_3", "amt_credit", "amt_annuity",
        "amt_income_total", "days_birth", "days_employed", "days_id_publish",
    )
    @classmethod
    def require_finite_float(cls, value: Optional[float]) -> Optional[float]:
        return require_finite_float_value(value)

    @field_validator("days_employed")
    @classmethod
    def validate_days_employed(cls, value: Optional[float]) -> Optional[float]:
        return validate_days_employed_value(value)


class ApplicationFeatureSnapshot(_ApplicationFieldsMixin):
    """Validates feature values loaded from an Application ORM record."""

    model_config = ConfigDict(from_attributes=True)


class PredictionFeatureSet(_ApplicationFieldsMixin):
    """Validates resolved feature inputs required before running model inference."""

    @model_validator(mode="after")
    def require_prediction_fields(self):
        for req_field in ("ext_source_2", "amt_credit", "amt_income_total"):
            if getattr(self, req_field) is None:
                raise ValueError(f"{req_field} is required for prediction.")
        return self


def _normalize_customer_ref(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError("Customer reference must be a string.")
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("Customer reference cannot be empty or whitespace.")
    if len(cleaned) > 50:
        raise ValueError("Customer reference cannot exceed 50 characters.")
    return cleaned


class ApplicationCreate(_ApplicationFieldsMixin):
    customer_ref: str = Field(..., min_length=1, max_length=50)
    status:       ApplicationStatus = "pending"

    @field_validator("customer_ref")
    @classmethod
    def validate_customer_ref(cls, value: str) -> str:
        return _normalize_customer_ref(value)


class ApplicationUpdate(_ApplicationFieldsMixin):
    customer_ref:  Optional[str] = Field(default=None, min_length=1, max_length=50)
    status:        Optional[ApplicationStatus] = None
    status_reason: Optional[StatusChangeReason] = None

    @field_validator("customer_ref")
    @classmethod
    def validate_customer_ref(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        return _normalize_customer_ref(value)

    @model_validator(mode="after")
    def reject_null_required_fields(self):
        if "status" in self.model_fields_set and self.status is None:
            raise ValueError("status cannot be null.")
        if "customer_ref" in self.model_fields_set and self.customer_ref is None:
            raise ValueError("customer_ref cannot be null.")
        return self


class LatestPredictionSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id:                  int
    default_probability: float
    threshold_used:      float
    prediction:          int
    result_text:         Optional[str] = None
    predicted_at:        Optional[datetime] = None


class ApplicationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id:                int
    customer_ref:      str
    ext_source_2:      Optional[float]
    ext_source_3:      Optional[float]
    amt_credit:        Optional[float]
    amt_annuity:       Optional[float]
    amt_income_total:  Optional[float]
    days_birth:        Optional[float]
    days_employed:     Optional[float]
    days_id_publish:   Optional[float]
    region_rating:     Optional[int]
    cnt_fam_members:   Optional[int]
    code_gender:       Optional[str]
    education_type:    Optional[str]
    status:            str
    is_active:         bool
    created_by:        Optional[int]
    created_at:        Optional[datetime]
    updated_at:        Optional[datetime]
    latest_prediction: Optional[LatestPredictionSummary] = None


class ApplicationListOut(BaseModel):
    items:     List[ApplicationOut]
    total:     int
    page:      int
    page_size: int
