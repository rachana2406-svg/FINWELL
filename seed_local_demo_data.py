"""
seed_local_demo_data.py — Explicit, idempotent local demo history seeder.

Seeds 20 synthetic applications and frozen-model predictions per month across
six monthly buckets (current month and 5 preceding months) into the verified
local MySQL test database (`credit_risk_phase13_test`).

Safeguards:
- Never invoked automatically at application startup.
- Requires `--confirm-seed-local-demo` CLI flag.
- Requires `ENVIRONMENT=development`, loopback host (`localhost` / `127.0.0.1`),
  MySQL `8.0.43`, user `credit_risk_phase13@localhost`, database
  `credit_risk_phase13_test`, and Alembic head `0001_baseline_schema`.
- Never reads, prints, or exposes `.env` credentials or `DATABASE_URL`.
- Never drops, truncates, resets, or deletes existing records.
- Uses deterministic synthetic values obeying the API feature validators and
  runs inference through the verified frozen model (`THRESHOLD = 0.11`) without
  inventing repayment/default outcomes (`cost_at_threshold = None`).
"""

from __future__ import annotations

import argparse
import os
import random
import secrets
import sys
from datetime import datetime, timedelta
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

import pandas as pd  # noqa: E402
from dotenv import load_dotenv  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.engine import make_url  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from backend.auth.jwt_handler import hash_password  # noqa: E402
from backend.auth.security_config import (  # noqa: E402
    LOCAL_DEMO_ANALYST_EMAIL,
    LOCAL_DEMO_ANALYST_FULL_NAME,
    LOCAL_DEMO_ANALYST_USERNAME,
)
from backend.model_config import FROZEN_MODEL_SHA256, REQUIRED_SKLEARN_VERSION, THRESHOLD  # noqa: E402
from backend.models.application import Application  # noqa: E402
from backend.models.audit_log import AuditLog  # noqa: E402
from backend.models.prediction import Prediction  # noqa: E402
from backend.models.user import User  # noqa: E402
from backend.schemas.application import (  # noqa: E402
    ApplicationCreate,
    DAYS_EMPLOYED_SENTINEL,
    MODEL_TO_APPLICATION_FIELD,
    PredictionFeatureSet,
)
import main as app_main  # noqa: E402

EXPECTED_DATABASE = "credit_risk_phase13_test"
EXPECTED_USER = "credit_risk_phase13@localhost"
EXPECTED_MYSQL_VERSION = "8.0.43"
EXPECTED_ALEMBIC_REVISION = "0001_baseline_schema"
REQUIRED_TABLES = frozenset({"alembic_version", "applications", "audit_log", "predictions", "users"})

STATUS_ROTATION = ("pending", "approved", "rejected", "review")
GENDERS = ("F", "M")
EDUCATIONS = (
    "Higher education",
    "Secondary / secondary special",
    "Incomplete higher",
    "Lower secondary",
    "Academic degree",
)
RECORDS_PER_MONTH = 20
MONTH_BUCKETS = 6


def _shift_month(ref_dt: datetime, months_ago: int) -> tuple[int, int]:
    """Return `(year, month)` shifted backward by `months_ago` calendar months."""
    total_months = ref_dt.year * 12 + (ref_dt.month - 1) - months_ago
    return total_months // 12, (total_months % 12) + 1


def _synthetic_timestamp(ref_dt: datetime, year: int, month: int, idx: int) -> datetime:
    """Build a deterministic synthetic timestamp strictly within `(year, month)` and <= `ref_dt`."""
    day = 1 + (idx % 25)
    hour = 9 + (idx % 8)
    minute = (idx * 7) % 60
    candidate = datetime(year, month, day, hour, minute, 0)
    if year == ref_dt.year and month == ref_dt.month and candidate >= ref_dt:
        clamped_day = max(1, min(ref_dt.day, day))
        candidate = datetime(year, month, clamped_day, max(0, ref_dt.hour - 1), minute, 0)
        if candidate >= ref_dt:
            candidate = ref_dt - timedelta(minutes=10 + idx)
            if candidate.year != year or candidate.month != month:
                candidate = datetime(year, month, 1, 0, idx % 30, 0)
    return candidate


def verify_seed_environment(db_url: str | None, environment: str | None) -> None:
    """Verify development environment, loopback host, MySQL identity, and Alembic head before writes."""
    env_clean = (environment or "").strip().lower()
    if env_clean != "development":
        raise RuntimeError(
            f"Refusing to seed demo data when ENVIRONMENT='{env_clean or 'unset'}' (requires 'development')."
        )

    if not db_url or not db_url.strip():
        raise RuntimeError("DATABASE_URL is not configured.")

    parsed = make_url(db_url)
    host = (parsed.host or "").strip().lower()
    if host not in ("localhost", "127.0.0.1"):
        raise RuntimeError("Refusing to seed demo data: DATABASE_URL host must be localhost or 127.0.0.1.")

    engine = create_engine(db_url, pool_pre_ping=True)
    try:
        with engine.connect() as conn:
            row = conn.execute(text("SELECT DATABASE(), CURRENT_USER(), VERSION()")).fetchone()
            live_db, live_user, live_ver = row[0], row[1], row[2]
            if live_db != EXPECTED_DATABASE:
                raise RuntimeError(
                    f"Database mismatch: connected to '{live_db}', expected '{EXPECTED_DATABASE}'."
                )
            if live_user != EXPECTED_USER:
                raise RuntimeError(
                    f"Database user mismatch: connected as '{live_user}', expected '{EXPECTED_USER}'."
                )
            if live_ver != EXPECTED_MYSQL_VERSION:
                raise RuntimeError(
                    f"MySQL version mismatch: connected to '{live_ver}', expected '{EXPECTED_MYSQL_VERSION}'."
                )

            tables = {r[0] for r in conn.execute(text("SHOW TABLES")).fetchall()}
            missing_tables = sorted(REQUIRED_TABLES - tables)
            if missing_tables:
                raise RuntimeError(
                    f"Missing required tables {missing_tables}; run `alembic upgrade head` first."
                )

            revisions = [r[0] for r in conn.execute(text("SELECT version_num FROM alembic_version")).fetchall()]
            if revisions != [EXPECTED_ALEMBIC_REVISION]:
                raise RuntimeError(
                    f"Unexpected Alembic revision {revisions}; expected ['{EXPECTED_ALEMBIC_REVISION}']."
                )
    finally:
        engine.dispose()


def _get_or_create_demo_analyst(db: Session) -> User:
    """Return existing least-privileged local demo analyst user or create one with no default password."""
    user = db.query(User).filter(User.username == LOCAL_DEMO_ANALYST_USERNAME).first()
    if user is not None:
        if user.role != "analyst" or not user.is_active:
            raise RuntimeError("Local demo analyst identity exists with non-analyst role or inactive state.")
        return user

    user = User(
        username=LOCAL_DEMO_ANALYST_USERNAME,
        full_name=LOCAL_DEMO_ANALYST_FULL_NAME,
        email=LOCAL_DEMO_ANALYST_EMAIL,
        hashed_pw=hash_password(secrets.token_urlsafe(48)),
        role="analyst",
        is_active=True,
        token_version=1,
    )
    db.add(user)
    db.flush()
    return user


def _build_synthetic_features(months_ago: int, idx: int) -> dict:
    """Generate deterministic synthetic feature inputs obeying all API schema constraints."""
    rng = random.Random(20261205 + months_ago * 100 + idx)

    # Spread EXT_SOURCE_2 across low/medium/high risk profiles so each month gets both classes
    ext2_band = (idx + months_ago) % 5
    if ext2_band == 0:
        ext_source_2 = round(rng.uniform(0.08, 0.22), 3)
        ext_source_3 = round(rng.uniform(0.10, 0.28), 3)
    elif ext2_band == 1:
        ext_source_2 = round(rng.uniform(0.24, 0.42), 3)
        ext_source_3 = round(rng.uniform(0.25, 0.48), 3)
    else:
        ext_source_2 = round(rng.uniform(0.48, 0.85), 3)
        ext_source_3 = round(rng.uniform(0.45, 0.86), 3)

    amt_credit = float(rng.choice([180000, 260000, 350000, 480000, 620000, 780000]))
    amt_income_total = float(round(amt_credit * rng.uniform(0.32, 0.72), -3))
    amt_annuity = float(round(amt_credit * rng.uniform(0.045, 0.085), -2))
    days_birth = float(-rng.randint(8500, 21500))
    days_employed = float(DAYS_EMPLOYED_SENTINEL if idx == 19 else -rng.randint(250, 4800))
    days_id_publish = float(-rng.randint(150, 4200))

    return {
        "ext_source_2": ext_source_2,
        "ext_source_3": ext_source_3,
        "amt_credit": amt_credit,
        "amt_annuity": amt_annuity,
        "amt_income_total": amt_income_total,
        "days_birth": days_birth,
        "days_employed": days_employed,
        "days_id_publish": days_id_publish,
        "region_rating": int(rng.choice([1, 2, 2, 3])),
        "cnt_fam_members": int(rng.choice([1, 2, 3, 4])),
        "code_gender": GENDERS[(idx + months_ago) % len(GENDERS)],
        "education_type": EDUCATIONS[(idx + months_ago) % len(EDUCATIONS)],
    }


def _score_with_model(model_obj, validated: PredictionFeatureSet) -> tuple[float, int, str]:
    """Compute engineered features matching `main.predict` and score via `model_obj.predict_proba`."""
    data = pd.DataFrame([{
        model_field: getattr(validated, app_field)
        for model_field, app_field in MODEL_TO_APPLICATION_FIELD.items()
    }])
    for col in (
        "EXT_SOURCE_2", "EXT_SOURCE_3", "AMT_CREDIT", "AMT_ANNUITY",
        "AMT_INCOME_TOTAL", "DAYS_BIRTH", "DAYS_EMPLOYED", "DAYS_ID_PUBLISH",
        "REGION_RATING_CLIENT", "CNT_FAM_MEMBERS",
    ):
        data[col] = pd.to_numeric(data[col], errors="coerce")

    days_employed = data["DAYS_EMPLOYED"].replace(DAYS_EMPLOYED_SENTINEL, float("nan"))
    data["CREDIT_INCOME_RATIO"] = app_main.safe_ratio(data["AMT_CREDIT"], data["AMT_INCOME_TOTAL"])
    data["ANNUITY_INCOME_RATIO"] = app_main.safe_ratio(data["AMT_ANNUITY"], data["AMT_INCOME_TOTAL"])
    data["CREDIT_ANNUITY_RATIO"] = app_main.safe_ratio(data["AMT_CREDIT"], data["AMT_ANNUITY"])
    data["EMPLOYMENT_AGE_RATIO"] = app_main.safe_ratio(days_employed.abs(), data["DAYS_BIRTH"].abs())
    data["INCOME_PER_FAMILY_MEMBER"] = app_main.safe_ratio(data["AMT_INCOME_TOTAL"], data["CNT_FAM_MEMBERS"])

    probability = float(model_obj.predict_proba(data)[0][1])
    prediction = int(probability >= THRESHOLD)
    result_text = (
        "Elevated risk — flagged for human review"
        if prediction == 1
        else "Lower risk — below review threshold"
    )
    return probability, prediction, result_text


def seed_demo_records(
    db: Session,
    *,
    model_obj=None,
    model_sha256: str | None = None,
    reference_now: datetime | None = None,
) -> dict:
    """Idempotently seed 20 synthetic applications & predictions per month for 6 monthly buckets."""
    if model_obj is None:
        if not app_main._is_model_available():
            raise RuntimeError(
                f"Verified frozen model is unavailable (requires SHA-256 match and scikit-learn=={REQUIRED_SKLEARN_VERSION})."
            )
        model_obj = app_main.model
        model_sha256 = app_main.MODEL_SHA256
    elif not model_sha256:
        model_sha256 = FROZEN_MODEL_SHA256

    now = (reference_now or datetime.now()).replace(microsecond=0)
    demo_user = _get_or_create_demo_analyst(db)

    created_apps = 0
    created_preds = 0
    skipped_existing = 0
    months_seeded: list[str] = []

    for months_ago in range(MONTH_BUCKETS - 1, -1, -1):
        year, month = _shift_month(now, months_ago)
        bucket_key = f"{year:04d}-{month:02d}"
        months_seeded.append(bucket_key)

        for idx in range(RECORDS_PER_MONTH):
            ref = f"DEMO-{year:04d}{month:02d}-{idx + 1:02d}"
            existing = db.query(Application.id).filter(Application.customer_ref == ref).first()
            if existing is not None:
                skipped_existing += 1
                continue

            features = _build_synthetic_features(months_ago, idx)
            status = STATUS_ROTATION[idx % len(STATUS_ROTATION)]
            app_payload = ApplicationCreate(customer_ref=ref, status=status, **features)
            pred_features = PredictionFeatureSet(**features)

            dt = _synthetic_timestamp(now, year, month, idx)
            pred_dt = dt + timedelta(minutes=2)
            probability, prediction, result_text = _score_with_model(model_obj, pred_features)

            app_row = Application(
                customer_ref=app_payload.customer_ref,
                ext_source_2=app_payload.ext_source_2,
                ext_source_3=app_payload.ext_source_3,
                amt_credit=app_payload.amt_credit,
                amt_annuity=app_payload.amt_annuity,
                amt_income_total=app_payload.amt_income_total,
                days_birth=app_payload.days_birth,
                days_employed=app_payload.days_employed,
                days_id_publish=app_payload.days_id_publish,
                region_rating=app_payload.region_rating,
                cnt_fam_members=app_payload.cnt_fam_members,
                code_gender=app_payload.code_gender,
                education_type=app_payload.education_type,
                status=app_payload.status,
                is_active=True,
                created_by=demo_user.id,
                created_at=dt,
                updated_at=dt,
            )
            db.add(app_row)
            db.flush()
            created_apps += 1

            db.add(AuditLog(
                user_id=demo_user.id,
                action="CREATE",
                entity="applications",
                entity_id=app_row.id,
                details={
                    "customer_ref": ref,
                    "status": app_payload.status,
                    "synthetic_demo": True,
                    "source": "seed_local_demo_data",
                    "month_bucket": bucket_key,
                    "synthetic_timestamp": dt.isoformat(),
                },
                timestamp=dt,
            ))

            pred_row = Prediction(
                application_id=app_row.id,
                default_probability=round(float(probability), 4),
                threshold_used=THRESHOLD,
                prediction=prediction,
                result_text=result_text,
                cost_at_threshold=None,
                predicted_by=demo_user.id,
                predicted_at=pred_dt,
            )
            db.add(pred_row)
            db.flush()
            created_preds += 1

            db.add(AuditLog(
                user_id=demo_user.id,
                action="CREATE",
                entity="predictions",
                entity_id=pred_row.id,
                details={
                    "application_id": app_row.id,
                    "customer_ref": ref,
                    "prediction": prediction,
                    "model_sha256": model_sha256,
                    "threshold_used": THRESHOLD,
                    "synthetic_demo": True,
                    "source": "seed_local_demo_data",
                    "month_bucket": bucket_key,
                    "synthetic_timestamp": pred_dt.isoformat(),
                },
                timestamp=pred_dt,
            ))

    db.commit()
    return {
        "created_applications": created_apps,
        "created_predictions": created_preds,
        "skipped_existing": skipped_existing,
        "months": months_seeded,
        "demo_user_id": demo_user.id,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Idempotently seed synthetic 6-month demo data into credit_risk_phase13_test."
    )
    parser.add_argument(
        "--confirm-seed-local-demo",
        action="store_true",
        help="Required explicit confirmation flag before writing synthetic demo records.",
    )
    args = parser.parse_args(argv)
    if not args.confirm_seed_local_demo:
        print(
            "Refusing to seed without --confirm-seed-local-demo flag.",
            file=sys.stderr,
        )
        return 2

    load_dotenv(override=False)
    db_url = os.getenv("DATABASE_URL")
    environment = os.getenv("ENVIRONMENT", "development")
    verify_seed_environment(db_url, environment)

    engine = create_engine(db_url, pool_pre_ping=True)
    try:
        with Session(bind=engine) as db:
            summary = seed_demo_records(db)
        print(
            f"Seeded {summary['created_applications']} synthetic DEMO-* applications and "
            f"{summary['created_predictions']} synthetic predictions across {summary['months'][0]}..{summary['months'][-1]} "
            f"(skipped existing: {summary['skipped_existing']})."
        )
        return 0
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
