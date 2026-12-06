import hashlib
import hmac
import inspect
import json
import logging
import math
import sys, os
import uuid
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "backend"))

import joblib
import numpy as np
import pandas as pd
import sklearn
from pathlib import Path
from fastapi import FastAPI, Depends, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from dotenv import load_dotenv
from database import get_db
from backend.models import user, application, prediction, audit_log   # import all to register models
from backend.auth.jwt_handler import require_advisor_or_admin
from backend.model_config import FROZEN_MODEL_SHA256, REQUIRED_SKLEARN_VERSION, THRESHOLD
from backend.auth.security_config import (
    CORS_ORIGINS,
    CSRF_HEADER_NAME,
    ENVIRONMENT,
    IS_PRODUCTION,
    parse_cors_origins,
)
from backend.models.application import Application
from backend.models.prediction import Prediction as PredictionModel
from backend.models.audit_log import AuditLog
from backend.schemas.application import (
    ApplicationFeatureSnapshot,
    DAYS_EMPLOYED_SENTINEL,
    EducationType,
    FEATURE_CONSTRAINTS,
    GenderType,
    MODEL_TO_APPLICATION_FIELD,
    PredictionFeatureSet,
    reject_boolean_value,
    require_finite_float_value,
    validate_days_employed_value,
)
from backend.routers.auth         import router as auth_router
from backend.routers.applications import router as apps_router
from backend.routers.analytics    import router as analytics_router

logger = logging.getLogger(__name__)
FRONTEND_DIR = Path(__file__).resolve().parent / "frontend"

load_dotenv()

# Schema is managed via explicit Alembic migrations (`alembic upgrade head`),
# never created or mutated during module import or startup.

# ── Load the trained model ──────────────────────────────────────────
def _compute_file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _is_valid_sha256_hex(value: object) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 64
        and all(ch in "0123456789abcdef" for ch in value.lower())
    )


def _verify_artifact_hash(
    path: Path,
    expected_sha256: str = FROZEN_MODEL_SHA256,
) -> tuple[str | None, bool]:
    """Verify the model artifact against its expected SHA-256 without deserializing it."""
    if not _is_valid_sha256_hex(expected_sha256):
        logger.error("Expected frozen model SHA-256 is invalid; refusing to load model.")
        return None, False

    try:
        actual_sha256 = _compute_file_sha256(path)
    except OSError:
        logger.error("Model artifact could not be read; predictions are disabled.")
        return None, False

    if not hmac.compare_digest(actual_sha256.lower(), expected_sha256.lower()):
        logger.error("Model artifact SHA-256 verification failed; refusing to deserialize model.")
        return None, False

    return actual_sha256.lower(), True


def _get_runtime_sklearn_version() -> str | None:
    """Return the active runtime scikit-learn version string if available."""
    version = getattr(sklearn, "__version__", None)
    if not isinstance(version, str) or not version.strip():
        return None
    return version.strip()


def _verify_sklearn_version(expected_sklearn_version: str = REQUIRED_SKLEARN_VERSION) -> bool:
    """Verify runtime scikit-learn matches the required version before deserializing."""
    if not isinstance(expected_sklearn_version, str) or not expected_sklearn_version.strip():
        logger.error("Expected scikit-learn version is invalid; refusing to deserialize model.")
        return False

    runtime_version = _get_runtime_sklearn_version()
    if runtime_version != expected_sklearn_version.strip():
        logger.error(
            "Runtime scikit-learn version mismatch (installed=%s, required=%s); refusing to deserialize model.",
            runtime_version or "unknown",
            expected_sklearn_version.strip(),
        )
        return False

    return True


def _deserialize_model(path: Path) -> object | None:
    """Load an already-verified model artifact and confirm predict_proba is callable."""
    try:
        loaded_model = joblib.load(path)
    except Exception:
        logger.exception("Verified model artifact failed to load; predictions are disabled.")
        return None

    if loaded_model is None or not callable(getattr(loaded_model, "predict_proba", None)):
        logger.error("Loaded model artifact does not provide predict_proba; predictions are disabled.")
        return None

    return loaded_model


def _initialize_model_state(
    path: Path,
    expected_sha256: str = FROZEN_MODEL_SHA256,
    expected_sklearn_version: str = REQUIRED_SKLEARN_VERSION,
) -> tuple[object | None, str | None, bool, bool]:
    """Verify artifact hash and runtime scikit-learn version separately before loading."""
    verified_sha256, hash_verified = _verify_artifact_hash(path, expected_sha256=expected_sha256)
    if not hash_verified:
        return None, None, False, False

    version_verified = _verify_sklearn_version(expected_sklearn_version=expected_sklearn_version)
    if not version_verified:
        return None, verified_sha256, True, False

    loaded_model = _deserialize_model(path)
    return loaded_model, verified_sha256, True, True


def _load_verified_model(
    path: Path,
    expected_sha256: str = FROZEN_MODEL_SHA256,
    expected_sklearn_version: str = REQUIRED_SKLEARN_VERSION,
) -> tuple[object | None, str | None, bool]:
    """Verify artifact SHA-256 and runtime scikit-learn version before deserialization."""
    loaded_model, verified_sha256, hash_verified, version_verified = _initialize_model_state(
        path,
        expected_sha256=expected_sha256,
        expected_sklearn_version=expected_sklearn_version,
    )
    if not hash_verified or not version_verified or loaded_model is None:
        return None, None, False
    return loaded_model, verified_sha256, True


def _is_model_available() -> bool:
    return (
        MODEL_INTEGRITY_VERIFIED is True
        and MODEL_SKLEARN_VERSION_VERIFIED is True
        and _get_runtime_sklearn_version() == REQUIRED_SKLEARN_VERSION
        and _is_valid_sha256_hex(MODEL_SHA256)
        and _is_valid_sha256_hex(FROZEN_MODEL_SHA256)
        and hmac.compare_digest(MODEL_SHA256.lower(), FROZEN_MODEL_SHA256.lower())
        and model is not None
        and callable(getattr(model, "predict_proba", None))
    )


model_path = Path(__file__).parent / "credit_default_model.pkl"
model, MODEL_SHA256, MODEL_INTEGRITY_VERIFIED, MODEL_SKLEARN_VERSION_VERIFIED = _initialize_model_state(model_path)

app = FastAPI(
    title="Credit Default Risk Prediction API",
    description="Full-stack credit risk management system for bank employees",
    version="2.0.0",
    docs_url=None if IS_PRODUCTION else "/docs",
    redoc_url=None if IS_PRODUCTION else "/redoc",
    openapi_url=None if IS_PRODUCTION else "/openapi.json",
)


def _sanitize_validation_errors(value):
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if isinstance(value, dict):
        return {k: _sanitize_validation_errors(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_sanitize_validation_errors(v) for v in value]
    return value


@app.exception_handler(RequestValidationError)
async def request_validation_exception_handler(_request: Request, exc: RequestValidationError):
    """Ensure validation errors (including NaN/Infinity inputs) serialize cleanly as HTTP 422."""
    safe_errors = _sanitize_validation_errors(
        jsonable_encoder(
            exc.errors(),
            custom_encoder={float: lambda v: str(v) if not math.isfinite(v) else v},
        )
    )
    return JSONResponse(status_code=422, content={"detail": safe_errors})

# ── CORS (explicitly configured origins only) ───────────────────────
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", CSRF_HEADER_NAME],
)

# ── Include routers ──────────────────────────────────────────────────
app.include_router(auth_router)
app.include_router(apps_router)
app.include_router(analytics_router)


# ── Input schema (reuses shared rules from backend/schemas/application.py) ─
class CustomerData(BaseModel):
    EXT_SOURCE_2:         float | None = Field(default=None, **FEATURE_CONSTRAINTS["ext_source_2"])
    EXT_SOURCE_3:         float | None = Field(default=None, **FEATURE_CONSTRAINTS["ext_source_3"])
    AMT_CREDIT:           float | None = Field(default=None, **FEATURE_CONSTRAINTS["amt_credit"])
    AMT_ANNUITY:          float | None = Field(default=None, **FEATURE_CONSTRAINTS["amt_annuity"])
    AMT_INCOME_TOTAL:     float | None = Field(default=None, **FEATURE_CONSTRAINTS["amt_income_total"])
    DAYS_BIRTH:           float | None = Field(default=None, **FEATURE_CONSTRAINTS["days_birth"])
    DAYS_EMPLOYED:        float | None = Field(default=None, **FEATURE_CONSTRAINTS["days_employed"])
    DAYS_ID_PUBLISH:      float | None = Field(default=None, **FEATURE_CONSTRAINTS["days_id_publish"])
    REGION_RATING_CLIENT: int   | None = Field(default=None, **FEATURE_CONSTRAINTS["region_rating"])
    CNT_FAM_MEMBERS:      int   | None = Field(default=None, **FEATURE_CONSTRAINTS["cnt_fam_members"])
    CODE_GENDER:          GenderType    | None = None
    NAME_EDUCATION_TYPE:  EducationType | None = None
    application_id:       int   | None = Field(default=None, ge=1)   # optional link to DB record

    @field_validator(
        "EXT_SOURCE_2", "EXT_SOURCE_3", "AMT_CREDIT", "AMT_ANNUITY",
        "AMT_INCOME_TOTAL", "DAYS_BIRTH", "DAYS_EMPLOYED", "DAYS_ID_PUBLISH",
        "REGION_RATING_CLIENT", "CNT_FAM_MEMBERS", "application_id",
        mode="before",
    )
    @classmethod
    def reject_booleans(cls, value):
        return reject_boolean_value(value)

    @field_validator(
        "EXT_SOURCE_2", "EXT_SOURCE_3", "AMT_CREDIT", "AMT_ANNUITY",
        "AMT_INCOME_TOTAL", "DAYS_BIRTH", "DAYS_EMPLOYED", "DAYS_ID_PUBLISH",
    )
    @classmethod
    def require_finite_float(cls, value: float | None) -> float | None:
        return require_finite_float_value(value)

    @field_validator("DAYS_EMPLOYED")
    @classmethod
    def validate_days_employed(cls, value: float | None) -> float | None:
        return validate_days_employed_value(value)

    @model_validator(mode="after")
    def require_direct_prediction_fields(self):
        required = ("EXT_SOURCE_2", "AMT_CREDIT", "AMT_INCOME_TOTAL")
        for field_name in required:
            val = getattr(self, field_name)
            if self.application_id is None and val is None:
                raise ValueError(f"{field_name} is required for direct predictions.")
            if field_name in self.model_fields_set and val is None:
                raise ValueError(f"{field_name} cannot be null.")
        return self


def safe_ratio(numerator, denominator):
    num = pd.to_numeric(numerator, errors="coerce")
    den = pd.to_numeric(denominator, errors="coerce").replace(0, np.nan)
    result = num / den
    return result.replace([np.inf, -np.inf], np.nan)


# ── Home ──────────────────────────────────────────────────────────────
@app.get("/")
def home():
    return FileResponse(FRONTEND_DIR / "index.html")


@app.get("/health/live")
def health_live():
    """Lightweight liveness probe confirming the API process is responding (no DB access)."""
    return JSONResponse(
        status_code=200,
        headers={"Cache-Control": "no-store"},
        content={"status": "alive"},
    )


@app.get("/health")
def health():
    """Compatibility liveness alias (process alive only; does not verify DB readiness)."""
    return JSONResponse(
        status_code=200,
        headers={"Cache-Control": "no-store"},
        content={"status": "healthy", "check": "liveness"},
    )


@app.get("/health/ready")
def health_ready(request: Request):
    """Readiness probe verifying DB connectivity (SELECT 1) and loaded ML model."""
    db_ready = False
    db_dep = request.app.dependency_overrides.get(get_db, get_db)
    gen = None
    try:
        dep_result = db_dep()
        if inspect.isgenerator(dep_result):
            gen = dep_result
            db = next(gen)
        else:
            db = dep_result
        db.execute(text("SELECT 1"))
        db_ready = True
    except Exception:
        logger.warning("Readiness database check failed")
        db_ready = False
    finally:
        if gen is not None:
            try:
                gen.close()
            except Exception:
                pass

    model_ready = _is_model_available()
    is_ready = db_ready and model_ready
    status_code = 200 if is_ready else 503
    return JSONResponse(
        status_code=status_code,
        headers={"Cache-Control": "no-store"},
        content={
            "status": "ready" if is_ready else "not_ready",
            "checks": {
                "database": "ready" if db_ready else "unavailable",
                "model": "ready" if model_ready else "unavailable",
            },
        },
    )


def _generate_unique_customer_ref(db: Session) -> str:
    """Generate a collision-resistant server-side Customer ID (CUS- prefix + UUID)."""
    for _ in range(5):
        candidate = f"CUS-{uuid.uuid4().hex[:12].upper()}"
        exists = db.query(Application.id).filter(Application.customer_ref == candidate).first()
        if exists is None:
            return candidate
    return f"CUS-{uuid.uuid4().hex.upper()}"[:50]


# ── Predict endpoint (saves to DB) ────────────────────────────────────
@app.post("/predict")
def predict(
    customer: CustomerData,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_advisor_or_admin)
):
    if not _is_model_available():
        raise HTTPException(
            status_code=503,
            detail="Prediction service is currently unavailable.",
        )

    app_snapshot = None
    linked_app = None
    if customer.application_id is not None:
        linked_app = (
            db.query(Application)
            .filter(Application.id == customer.application_id, Application.is_active == True)
            .first()
        )
        if not linked_app:
            raise HTTPException(
                status_code=404,
                detail=f"Active application with id {customer.application_id} not found.",
            )
        try:
            app_snapshot = ApplicationFeatureSnapshot.model_validate(linked_app)
        except ValidationError as exc:
            raise HTTPException(
                status_code=422,
                detail=json.loads(exc.json(include_url=False)),
            ) from exc

    raw = customer.model_dump(exclude={"application_id"})
    resolved_snake = {}
    for model_field, app_field in MODEL_TO_APPLICATION_FIELD.items():
        if model_field in customer.model_fields_set or app_snapshot is None:
            resolved_snake[app_field] = raw.get(model_field)
        else:
            resolved_snake[app_field] = getattr(app_snapshot, app_field)

    try:
        validated_features = PredictionFeatureSet(**resolved_snake)
    except ValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail=json.loads(exc.json(include_url=False)),
        ) from exc

    data = pd.DataFrame([{
        model_field: getattr(validated_features, app_field)
        for model_field, app_field in MODEL_TO_APPLICATION_FIELD.items()
    }])

    # Ensure missing numeric values are NaN (matching training/preprocessing contract)
    for col in (
        "EXT_SOURCE_2", "EXT_SOURCE_3", "AMT_CREDIT", "AMT_ANNUITY",
        "AMT_INCOME_TOTAL", "DAYS_BIRTH", "DAYS_EMPLOYED", "DAYS_ID_PUBLISH",
        "REGION_RATING_CLIENT", "CNT_FAM_MEMBERS",
    ):
        data[col] = pd.to_numeric(data[col], errors="coerce")

    # Feature engineering
    days_employed                    = data["DAYS_EMPLOYED"].replace(365243, np.nan)
    data["CREDIT_INCOME_RATIO"]      = safe_ratio(data["AMT_CREDIT"],    data["AMT_INCOME_TOTAL"])
    data["ANNUITY_INCOME_RATIO"]     = safe_ratio(data["AMT_ANNUITY"],   data["AMT_INCOME_TOTAL"])
    data["CREDIT_ANNUITY_RATIO"]     = safe_ratio(data["AMT_CREDIT"],    data["AMT_ANNUITY"])
    data["EMPLOYMENT_AGE_RATIO"]     = safe_ratio(days_employed.abs(),   data["DAYS_BIRTH"].abs())
    data["INCOME_PER_FAMILY_MEMBER"] = safe_ratio(data["AMT_INCOME_TOTAL"], data["CNT_FAM_MEMBERS"])

    probability = model.predict_proba(data)[0][1]
    prediction  = int(probability >= THRESHOLD)
    result_text = (
        "Elevated risk — flagged for human review"
        if prediction == 1
        else "Lower risk — below review threshold"
    )

    # Save to DB (realized cost is unavailable until an actual outcome is known)
    try:
        if linked_app is not None:
            resolved_app_id = int(linked_app.id)
            resolved_customer_ref = linked_app.customer_ref
        else:
            resolved_customer_ref = _generate_unique_customer_ref(db)
            new_app = Application(
                customer_ref=resolved_customer_ref,
                ext_source_2=validated_features.ext_source_2,
                ext_source_3=validated_features.ext_source_3,
                amt_credit=validated_features.amt_credit,
                amt_annuity=validated_features.amt_annuity,
                amt_income_total=validated_features.amt_income_total,
                days_birth=validated_features.days_birth,
                days_employed=validated_features.days_employed,
                days_id_publish=validated_features.days_id_publish,
                region_rating=validated_features.region_rating,
                cnt_fam_members=validated_features.cnt_fam_members,
                code_gender=validated_features.code_gender,
                education_type=validated_features.education_type,
                status="pending",
                is_active=True,
                created_by=current_user.get("user_id"),
            )
            db.add(new_app)
            db.flush()
            resolved_app_id = int(new_app.id)

            db.add(AuditLog(
                user_id=current_user.get("user_id"),
                action="CREATE",
                entity="applications",
                entity_id=resolved_app_id,
                details={
                    "customer_ref": resolved_customer_ref,
                    "status": "pending",
                    "created_from": "predict",
                },
            ))

        pred_record = PredictionModel(
            application_id      = resolved_app_id,
            default_probability = round(float(probability), 4),
            threshold_used      = THRESHOLD,
            prediction          = prediction,
            result_text         = result_text,
            cost_at_threshold   = None,
            predicted_by        = current_user.get("user_id")
        )
        db.add(pred_record)
        db.flush()
        prediction_id = int(pred_record.id)

        db.add(AuditLog(
            user_id=current_user.get("user_id"), action="CREATE",
            entity="predictions", entity_id=prediction_id,
            details={
                "application_id": resolved_app_id,
                "prediction": prediction,
                "model_sha256": MODEL_SHA256,
                "threshold_used": THRESHOLD,
            }
        ))
        db.commit()
    except SQLAlchemyError as exc:
        try:
            db.rollback()
        except SQLAlchemyError:
            logger.exception("Rollback failed after prediction persistence error")
        logger.exception("Failed to persist prediction or audit log")
        raise HTTPException(
            status_code=500,
            detail=(
                "Could not confirm whether the prediction was saved due to a database error. "
                "Please check existing prediction records before retrying."
            ),
        ) from exc

    return {
        "prediction_id":       prediction_id,
        "default_probability": round(float(probability), 4),
        "threshold":           THRESHOLD,
        "model_sha256":        MODEL_SHA256,
        "prediction":          prediction,
        "result":              result_text,
        "estimated_cost":      None,
        "application_id":      resolved_app_id,
        "customer_ref":        resolved_customer_ref,
        "note":                "Academic demonstration only. Risk score and review flag only; not a lending decision or confirmed default."
    }


# Serve the vanilla-JS SPA from the same HTTPS origin as the API in a single-service
# deployment. Keep this catch-all mount last so health, API, and documentation routes
# above continue to take precedence.
app.mount("/", StaticFiles(directory=FRONTEND_DIR, html=True), name="frontend")
