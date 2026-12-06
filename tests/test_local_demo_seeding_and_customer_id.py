import hashlib
import os
import re
import sys
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

os.environ["SECRET_KEY"] = "test_only_super_strong_jwt_secret_key_64_chars_minimum_abcdef123456"
os.environ["CORS_ORIGINS"] = "http://localhost:5500,http://127.0.0.1:5500"
os.environ["ENVIRONMENT"] = "development"
os.environ["DATABASE_URL"] = "sqlite:///:memory:"

import database  # noqa: E402

TEST_ENGINE = create_engine(
    "sqlite:///:memory:",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=TEST_ENGINE)
database.engine = TEST_ENGINE
database.SessionLocal = TestingSessionLocal

import main  # noqa: E402
import seed_local_demo_data as seeder  # noqa: E402
from backend.auth.jwt_handler import hash_password  # noqa: E402
from backend.model_config import FROZEN_MODEL_SHA256, REQUIRED_SKLEARN_VERSION, THRESHOLD  # noqa: E402
from backend.models.application import Application  # noqa: E402
from backend.models.audit_log import AuditLog  # noqa: E402
from backend.models.prediction import Prediction  # noqa: E402
from backend.models.user import User  # noqa: E402


def override_get_db():
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()


@pytest.fixture(autouse=True)
def reset_db():
    prev_override = main.app.dependency_overrides.get(database.get_db)
    main.app.dependency_overrides[database.get_db] = override_get_db
    database.Base.metadata.drop_all(bind=TEST_ENGINE)
    database.Base.metadata.create_all(bind=TEST_ENGINE)
    db = TestingSessionLocal()
    try:
        advisor = User(
            username="demo_phase_advisor",
            full_name="Demo Phase Advisor",
            email="demo_phase_advisor@example.com",
            hashed_pw=hash_password("StrongAdvisor!1"),
            role="analyst",
            is_active=True,
            token_version=1,
        )
        db.add(advisor)
        db.flush()
        db.add(
            Application(
                customer_ref="CUST-EXISTING-01",
                ext_source_2=0.55,
                amt_credit=500000,
                amt_income_total=300000,
                status="review",
                is_active=True,
                created_by=advisor.id,
            )
        )
        db.commit()
    finally:
        db.close()
    try:
        client.cookies.clear()
        yield
    finally:
        client.cookies.clear()
        if prev_override is not None:
            main.app.dependency_overrides[database.get_db] = prev_override
        else:
            main.app.dependency_overrides.pop(database.get_db, None)


client = TestClient(main.app)


def _auth_header() -> dict:
    client.cookies.clear()
    res = client.post(
        "/auth/login",
        data={"username": "demo_phase_advisor", "password": "StrongAdvisor!1"},
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Origin": "http://localhost:5500",
        },
    )
    assert res.status_code == 200
    return {"X-CSRF-Token": res.json()["csrf_token"]}


def _valid_payload(**overrides) -> dict:
    base = {
        "EXT_SOURCE_2": 0.55,
        "EXT_SOURCE_3": 0.60,
        "AMT_CREDIT": 500000,
        "AMT_ANNUITY": 24000,
        "AMT_INCOME_TOTAL": 300000,
        "DAYS_BIRTH": -12000,
        "DAYS_EMPLOYED": -2000,
        "DAYS_ID_PUBLISH": -1500,
        "REGION_RATING_CLIENT": 2,
        "CNT_FAM_MEMBERS": 3,
        "CODE_GENDER": "F",
        "NAME_EDUCATION_TYPE": "Higher education",
        "application_id": None,
    }
    base.update(overrides)
    return base


class _DeterministicModel:
    def predict_proba(self, data):
        ext2 = float(data["EXT_SOURCE_2"].iloc[0])
        prob = 0.25 if ext2 < 0.35 else 0.05
        return [[1.0 - prob, prob]]


def test_seeder_creates_six_month_status_mix_is_idempotent_and_labels_synthetic():
    ref_now = datetime(2026, 12, 5, 10, 30, 0)
    db = TestingSessionLocal()
    try:
        first = seeder.seed_demo_records(
            db,
            model_obj=_DeterministicModel(),
            model_sha256=FROZEN_MODEL_SHA256,
            reference_now=ref_now,
        )
        assert first["created_applications"] == 120
        assert first["created_predictions"] == 120
        assert first["skipped_existing"] == 0
        assert first["months"] == ["2026-07", "2026-08", "2026-09", "2026-10", "2026-11", "2026-12"]

        # Second run is strictly idempotent
        second = seeder.seed_demo_records(
            db,
            model_obj=_DeterministicModel(),
            model_sha256=FROZEN_MODEL_SHA256,
            reference_now=ref_now,
        )
        assert second["created_applications"] == 0
        assert second["created_predictions"] == 0
        assert second["skipped_existing"] == 120

        demo_apps = db.query(Application).filter(Application.customer_ref.like("DEMO-%")).all()
        assert len(demo_apps) == 120
        for bucket in first["months"]:
            in_bucket = [a for a in demo_apps if a.created_at.strftime("%Y-%m") == bucket]
            assert len(in_bucket) == 20
            statuses = {s: sum(1 for a in in_bucket if a.status == s) for s in ("pending", "approved", "rejected", "review")}
            assert statuses == {"pending": 5, "approved": 5, "rejected": 5, "review": 5}

        demo_preds = (
            db.query(Prediction)
            .filter(Prediction.application_id.in_([a.id for a in demo_apps]))
            .all()
        )
        assert len(demo_preds) == 120
        assert all(p.cost_at_threshold is None for p in demo_preds)
        assert all(p.threshold_used == THRESHOLD for p in demo_preds)

        # Audit records carry synthetic markers and are attributed to local_demo_analyst (non-admin)
        demo_user = db.query(User).filter(User.username == "local_demo_analyst").one()
        assert demo_user.role == "analyst"
        app_logs = db.query(AuditLog).filter(AuditLog.entity == "applications", AuditLog.user_id == demo_user.id).all()
        pred_logs = db.query(AuditLog).filter(AuditLog.entity == "predictions", AuditLog.user_id == demo_user.id).all()
        assert len(app_logs) == 120
        assert len(pred_logs) == 120
        assert all(log.details.get("synthetic_demo") is True for log in app_logs + pred_logs)
        assert all(log.details.get("source") == "seed_local_demo_data" for log in app_logs + pred_logs)
    finally:
        db.close()


def test_seeder_refuses_without_confirmation_or_wrong_env_or_wrong_database(monkeypatch):
    # Refuses without --confirm-seed-local-demo
    assert seeder.main([]) == 2

    # Refuses in production mode
    with pytest.raises(RuntimeError, match="development"):
        seeder.verify_seed_environment("mysql+pymysql://credit_risk_phase13:pw@localhost:3306/credit_risk_phase13_test", "production")

    # Refuses non-loopback host
    with pytest.raises(RuntimeError, match="localhost"):
        seeder.verify_seed_environment("mysql+pymysql://credit_risk_phase13:pw@db.example.com:3306/credit_risk_phase13_test", "development")

    # Refuses non-matching live DB identity (mocked connection returning credit_risk_db instead of credit_risk_phase13_test)
    class FakeResult:
        def __init__(self, row=None, rows=None):
            self._row = row
            self._rows = rows or []

        def fetchone(self):
            return self._row

        def fetchall(self):
            return self._rows

    class FakeConn:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def execute(self, stmt):
            sql = str(stmt)
            if "SELECT DATABASE()" in sql:
                return FakeResult(row=("credit_risk_db", "credit_risk_phase13@localhost", "8.0.43"))
            return FakeResult(rows=[])

    class FakeEngine:
        def connect(self):
            return FakeConn()

        def dispose(self):
            pass

    monkeypatch.setattr(seeder, "create_engine", lambda *a, **kw: FakeEngine())
    with pytest.raises(RuntimeError, match="Database mismatch"):
        seeder.verify_seed_environment("mysql+pymysql://credit_risk_phase13:pw@localhost:3306/credit_risk_db", "development")


def test_new_customer_prediction_generates_unique_cus_id_and_pending_app():
    if not main._is_model_available():
        pytest.skip(f"Requires scikit-learn=={REQUIRED_SKLEARN_VERSION}")

    headers = _auth_header()
    res1 = client.post("/predict", json=_valid_payload(), headers=headers)
    res2 = client.post("/predict", json=_valid_payload(EXT_SOURCE_2=0.12), headers=headers)
    assert res1.status_code == 200
    assert res2.status_code == 200
    b1, b2 = res1.json(), res2.json()

    assert re.fullmatch(r"CUS-[A-F0-9]{12}", b1["customer_ref"])
    assert re.fullmatch(r"CUS-[A-F0-9]{12}", b2["customer_ref"])
    assert b1["customer_ref"] != b2["customer_ref"]
    assert b1["application_id"] != b2["application_id"]
    assert b1["threshold"] == 0.11
    assert b1["model_sha256"] == FROZEN_MODEL_SHA256
    assert b1["estimated_cost"] is None

    db = TestingSessionLocal()
    try:
        app1 = db.query(Application).filter(Application.id == b1["application_id"]).one()
        app2 = db.query(Application).filter(Application.id == b2["application_id"]).one()
        assert app1.customer_ref == b1["customer_ref"]
        assert app2.customer_ref == b2["customer_ref"]
        assert app1.status == "pending"
        assert app2.status == "pending"
    finally:
        db.close()


def test_existing_application_prediction_reuses_customer_id_and_keeps_status():
    if not main._is_model_available():
        pytest.skip(f"Requires scikit-learn=={REQUIRED_SKLEARN_VERSION}")

    headers = _auth_header()
    db = TestingSessionLocal()
    try:
        existing = db.query(Application).filter(Application.customer_ref == "CUST-EXISTING-01").one()
        existing_id = existing.id
        app_count_before = db.query(Application).count()
    finally:
        db.close()

    res = client.post("/predict", json=_valid_payload(EXT_SOURCE_2=0.05, application_id=existing_id), headers=headers)
    assert res.status_code == 200
    body = res.json()
    assert body["application_id"] == existing_id
    assert body["customer_ref"] == "CUST-EXISTING-01"

    db = TestingSessionLocal()
    try:
        assert db.query(Application).count() == app_count_before
        after = db.query(Application).filter(Application.id == existing_id).one()
        assert after.status == "review"
    finally:
        db.close()


def test_applications_search_finds_cus_and_demo_customer_ids():
    db = TestingSessionLocal()
    try:
        seeder.seed_demo_records(
            db,
            model_obj=_DeterministicModel(),
            model_sha256=FROZEN_MODEL_SHA256,
            reference_now=datetime(2026, 12, 5, 10, 30, 0),
        )
        db.add(Application(customer_ref="CUS-ABC123456789", amt_credit=400000, amt_income_total=250000, ext_source_2=0.5, status="pending", is_active=True))
        db.commit()
    finally:
        db.close()

    headers = _auth_header()
    r_cus = client.get("/applications?search=CUS-ABC123456789", headers=headers)
    assert r_cus.status_code == 200
    assert r_cus.json()["total"] == 1
    assert r_cus.json()["items"][0]["customer_ref"] == "CUS-ABC123456789"
    assert "no-store" in r_cus.headers.get("cache-control", "").lower()

    r_demo = client.get("/applications?search=DEMO-202612-01", headers=headers)
    assert r_demo.status_code == 200
    assert r_demo.json()["total"] == 1
    assert r_demo.json()["items"][0]["customer_ref"] == "DEMO-202612-01"

    apps_html = (PROJECT_ROOT / "frontend/index.html").read_text(encoding="utf-8")
    assert "Search by Customer ID" in apps_html


def test_live_monthly_analytics_update_on_save_while_offline_benchmarks_stay_fixed():
    if not main._is_model_available():
        pytest.skip(f"Requires scikit-learn=={REQUIRED_SKLEARN_VERSION}")

    headers = _auth_header()
    db = TestingSessionLocal()
    try:
        seeder.seed_demo_records(
            db,
            model_obj=main.model,
            model_sha256=main.MODEL_SHA256,
            reference_now=datetime(2026, 12, 5, 10, 30, 0),
        )
    finally:
        db.close()

    # Baseline offline artifacts SHA-256 before adding live prediction
    offline_files = [
        PROJECT_ROOT / "classifier_comparison_summary.csv",
        PROJECT_ROOT / "classifier_comparison_holdout_summary.csv",
        PROJECT_ROOT / "classifier_comparison_subgroup_metrics.csv",
        PROJECT_ROOT / "phase3_exposure_cost_results_all_scenarios.csv",
    ]
    before_hashes = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in offline_files}

    summary_before = client.get("/analytics/summary", headers=headers).json()
    monthly_before = client.get("/analytics/monthly-predictions", headers=headers).json()
    assert summary_before["has_synthetic_demo"] is True
    assert summary_before["synthetic_application_count"] == 120
    assert summary_before["synthetic_prediction_count"] == 120
    assert summary_before["outcomes_available"] is False
    assert len(monthly_before["monthly"]) == 6
    assert monthly_before["has_synthetic_demo"] is True

    # Save a new live prediction -> live summary & monthly counts increment, offline artifacts untouched
    pred_res = client.post("/predict", json=_valid_payload(), headers=headers)
    assert pred_res.status_code == 200

    summary_after = client.get("/analytics/summary", headers=headers).json()
    monthly_after = client.get("/analytics/monthly-predictions", headers=headers).json()
    assert summary_after["total_applications"] == summary_before["total_applications"] + 1
    assert summary_after["total_predictions"] == summary_before["total_predictions"] + 1
    assert sum(m["total"] for m in monthly_after["monthly"]) == sum(m["total"] for m in monthly_before["monthly"]) + 1
    assert summary_after["outcomes_available"] is False

    after_hashes = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in offline_files}
    assert after_hashes == before_hashes
