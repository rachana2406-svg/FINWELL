import hashlib
import os
import pickle
import sys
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
            username="integrity_advisor",
            full_name="Integrity Advisor",
            email="integrity_advisor@example.com",
            hashed_pw=hash_password("StrongAdvisor!1"),
            role="analyst",
            is_active=True,
            token_version=1,
        )
        db.add(advisor)
        db.flush()
        db.add(
            Application(
                customer_ref="CUST-INT-1",
                amt_credit=500000,
                amt_income_total=300000,
                ext_source_2=0.55,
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
        data={"username": "integrity_advisor", "password": "StrongAdvisor!1"},
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Origin": "http://localhost:5500",
        },
    )
    assert res.status_code == 200
    body = res.json()
    return {"X-CSRF-Token": body["csrf_token"]}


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


def test_frozen_artifact_hash_passes():
    expected_sha256 = "f8a456c3e17106f3bf738151af92f6c43e3b7a6d7108e1ccb25699b4f5e2ad58"
    freeze_doc = (PROJECT_ROOT / "MODEL_FREEZE.md").read_text(encoding="utf-8")

    assert FROZEN_MODEL_SHA256 == expected_sha256
    assert THRESHOLD == 0.11
    assert REQUIRED_SKLEARN_VERSION == "1.9.1"
    assert expected_sha256 in freeze_doc
    assert main.MODEL_INTEGRITY_VERIFIED is True
    assert main.MODEL_SHA256 == expected_sha256


@pytest.mark.skipif(
    main._get_runtime_sklearn_version() != REQUIRED_SKLEARN_VERSION,
    reason=(
        f"Real frozen artifact loading requires scikit-learn=={REQUIRED_SKLEARN_VERSION}; "
        f"active runtime is {main._get_runtime_sklearn_version()}."
    ),
)
def test_frozen_artifact_loads_under_required_runtime():
    assert main.MODEL_INTEGRITY_VERIFIED is True
    assert main.MODEL_SKLEARN_VERSION_VERIFIED is True
    assert main._get_runtime_sklearn_version() == REQUIRED_SKLEARN_VERSION
    assert main.model is not None
    assert callable(getattr(main.model, "predict_proba", None))
    assert main._is_model_available() is True

    ready = client.get("/health/ready")
    assert ready.status_code == 200
    assert ready.json() == {
        "status": "ready",
        "checks": {"database": "ready", "model": "ready"},
    }


def test_mismatched_hash_prevents_deserialization(tmp_path, monkeypatch):
    tampered_path = tmp_path / "tampered_model.pkl"
    tampered_path.write_bytes(pickle.dumps({"tampered": True}))

    deserialization_calls = []

    def forbid_joblib_load(*args, **kwargs):
        deserialization_calls.append(("joblib.load", args, kwargs))
        raise AssertionError("joblib.load must not be called when SHA-256 verification fails")

    def forbid_pickle_load(*args, **kwargs):
        deserialization_calls.append(("pickle.load", args, kwargs))
        raise AssertionError("pickle.load must not be called when SHA-256 verification fails")

    def forbid_pickle_loads(*args, **kwargs):
        deserialization_calls.append(("pickle.loads", args, kwargs))
        raise AssertionError("pickle.loads must not be called when SHA-256 verification fails")

    monkeypatch.setattr(main.joblib, "load", forbid_joblib_load)
    monkeypatch.setattr(pickle, "load", forbid_pickle_load)
    monkeypatch.setattr(pickle, "loads", forbid_pickle_loads)

    # Mismatched file contents
    loaded, actual_sha, verified = main._load_verified_model(tampered_path)
    assert (loaded, actual_sha, verified) == (None, None, False)
    assert deserialization_calls == []

    # Missing file
    missing_path = tmp_path / "missing_model.pkl"
    assert main._load_verified_model(missing_path) == (None, None, False)
    assert deserialization_calls == []

    # Invalid expected hash config
    assert main._load_verified_model(main.model_path, expected_sha256="bad-hash") == (None, None, False)
    assert deserialization_calls == []


def test_verification_hash_is_computed_before_deserialization(tmp_path, monkeypatch):
    valid_dummy_path = tmp_path / "verified_dummy.pkl"
    payload = b"dummy-verified-bytes"
    valid_dummy_path.write_bytes(payload)
    dummy_sha = hashlib.sha256(payload).hexdigest()

    events = []
    orig_hash = main._compute_file_sha256

    class DummyEstimator:
        def predict_proba(self, _data):
            return [[0.9, 0.1]]

    def spy_hash(path):
        events.append(("hash", path))
        return orig_hash(path)

    def spy_load(path):
        events.append(("load", path))
        return DummyEstimator()

    monkeypatch.setattr(main, "_compute_file_sha256", spy_hash)
    monkeypatch.setattr(main.sklearn, "__version__", REQUIRED_SKLEARN_VERSION)
    monkeypatch.setattr(main.joblib, "load", spy_load)

    loaded, actual_sha, verified = main._load_verified_model(valid_dummy_path, expected_sha256=dummy_sha)
    assert verified is True
    assert actual_sha == dummy_sha
    assert loaded is not None
    assert events == [("hash", valid_dummy_path), ("load", valid_dummy_path)]


def test_readiness_reports_model_unavailable_without_exposing_internal_details(tmp_path, monkeypatch):
    tampered_path = tmp_path / "tampered_secret_model.pkl"
    tampered_bytes = b"corrupted-model-payload"
    tampered_path.write_bytes(tampered_bytes)
    tampered_sha = hashlib.sha256(tampered_bytes).hexdigest()

    loaded, sha, verified = main._load_verified_model(tampered_path)
    assert (loaded, sha, verified) == (None, None, False)

    monkeypatch.setattr(main, "model", loaded)
    monkeypatch.setattr(main, "MODEL_SHA256", sha)
    monkeypatch.setattr(main, "MODEL_INTEGRITY_VERIFIED", verified)

    res = client.get("/health/ready")
    assert res.status_code == 503
    assert res.json() == {
        "status": "not_ready",
        "checks": {"database": "ready", "model": "unavailable"},
    }
    assert "no-store" in res.headers.get("cache-control", "").lower()

    for secret_detail in (
        FROZEN_MODEL_SHA256,
        tampered_sha,
        "credit_default_model.pkl",
        "tampered_secret_model.pkl",
        str(tmp_path),
        "sha256",
        "joblib",
        "pickle",
        "Traceback",
        "Exception",
    ):
        assert secret_detail not in res.text

    # Even if a model object exists in memory, failed integrity status still marks model unavailable
    class FakeModel:
        def predict_proba(self, _data):
            return [[0.5, 0.5]]

    monkeypatch.setattr(main, "model", FakeModel())
    monkeypatch.setattr(main, "MODEL_INTEGRITY_VERIFIED", False)
    res_unverified = client.get("/health/ready")
    assert res_unverified.status_code == 503
    assert res_unverified.json() == {
        "status": "not_ready",
        "checks": {"database": "ready", "model": "unavailable"},
    }


def test_predict_fails_safely_before_writing_prediction_or_audit(tmp_path, monkeypatch):
    tampered_path = tmp_path / "tampered_predict_model.pkl"
    tampered_bytes = b"corrupted-predict-payload"
    tampered_path.write_bytes(tampered_bytes)
    tampered_sha = hashlib.sha256(tampered_bytes).hexdigest()

    loaded, sha, verified = main._load_verified_model(tampered_path)
    assert (loaded, sha, verified) == (None, None, False)

    monkeypatch.setattr(main, "model", loaded)
    monkeypatch.setattr(main, "MODEL_SHA256", sha)
    monkeypatch.setattr(main, "MODEL_INTEGRITY_VERIFIED", verified)

    headers = _auth_header()
    for app_id in (None, 1):
        res = client.post("/predict", json=_valid_payload(application_id=app_id), headers=headers)
        assert res.status_code == 503
        assert res.json() == {"detail": "Prediction service is currently unavailable."}
        for leaked in (
            FROZEN_MODEL_SHA256,
            tampered_sha,
            "credit_default_model.pkl",
            "tampered_predict_model.pkl",
            str(tmp_path),
            "sha256",
            "joblib",
            "pickle",
            "Traceback",
        ):
            assert leaked not in res.text

    db = TestingSessionLocal()
    try:
        assert db.query(Prediction).count() == 0
        assert db.query(AuditLog).filter(AuditLog.entity == "predictions").count() == 0
        assert db.query(AuditLog).filter(AuditLog.entity == "applications").count() == 0
    finally:
        db.close()

    # Even if main.model were non-None, mismatched MODEL_SHA256 must block predict_proba & writes
    called_predict = []

    class SpyModel:
        def predict_proba(self, _data):
            called_predict.append(True)
            return [[0.5, 0.5]]

    monkeypatch.setattr(main, "model", SpyModel())
    monkeypatch.setattr(main, "MODEL_SHA256", "0" * 64)
    monkeypatch.setattr(main, "MODEL_INTEGRITY_VERIFIED", True)

    res_bad_hash = client.post("/predict", json=_valid_payload(application_id=1), headers=headers)
    assert res_bad_hash.status_code == 503
    assert called_predict == []

    db = TestingSessionLocal()
    try:
        assert db.query(Prediction).count() == 0
        assert db.query(AuditLog).filter(AuditLog.entity == "predictions").count() == 0
    finally:
        db.close()


def test_liveness_remains_available_when_model_unavailable(monkeypatch):
    monkeypatch.setattr(main, "model", None)
    monkeypatch.setattr(main, "MODEL_SHA256", None)
    monkeypatch.setattr(main, "MODEL_INTEGRITY_VERIFIED", False)

    live = client.get("/health/live")
    assert live.status_code == 200
    assert live.json() == {"status": "alive"}
    assert "no-store" in live.headers.get("cache-control", "").lower()

    alias = client.get("/health")
    assert alias.status_code == 200
    assert alias.json() == {"status": "healthy", "check": "liveness"}


def test_matching_runtime_sklearn_version_allows_verified_loader_path(tmp_path, monkeypatch):
    req_txt = (PROJECT_ROOT / "requirements.txt").read_text(encoding="utf-8")
    assert "scikit-learn==1.9.1" in req_txt
    assert REQUIRED_SKLEARN_VERSION == "1.9.1"
    assert THRESHOLD == 0.11

    dummy_path = tmp_path / "matching_version_dummy.pkl"
    payload = b"dummy-matching-version-bytes"
    dummy_path.write_bytes(payload)
    dummy_sha = hashlib.sha256(payload).hexdigest()

    events = []
    orig_hash = main._verify_artifact_hash
    orig_ver = main._verify_sklearn_version

    class DummyEstimator:
        def predict_proba(self, _data):
            return [[0.9, 0.1]]

    dummy_estimator = DummyEstimator()

    def spy_hash(path, expected_sha256=FROZEN_MODEL_SHA256):
        events.append(("hash", path))
        return orig_hash(path, expected_sha256=expected_sha256)

    def spy_version(expected_sklearn_version=REQUIRED_SKLEARN_VERSION):
        events.append(("version", expected_sklearn_version))
        return orig_ver(expected_sklearn_version=expected_sklearn_version)

    def spy_load(path):
        events.append(("load", path))
        return dummy_estimator

    monkeypatch.setattr(main.sklearn, "__version__", REQUIRED_SKLEARN_VERSION)
    monkeypatch.setattr(main, "_verify_artifact_hash", spy_hash)
    monkeypatch.setattr(main, "_verify_sklearn_version", spy_version)
    monkeypatch.setattr(main.joblib, "load", spy_load)

    loaded, actual_sha, verified = main._load_verified_model(dummy_path, expected_sha256=dummy_sha)
    assert (loaded, actual_sha, verified) == (dummy_estimator, dummy_sha, True)
    assert events == [
        ("hash", dummy_path),
        ("version", REQUIRED_SKLEARN_VERSION),
        ("load", dummy_path),
    ]

    init_model, init_sha, hash_ok, ver_ok = main._initialize_model_state(
        dummy_path,
        expected_sha256=dummy_sha,
        expected_sklearn_version=REQUIRED_SKLEARN_VERSION,
    )
    assert (init_model, init_sha, hash_ok, ver_ok) == (dummy_estimator, dummy_sha, True, True)


def test_mismatched_runtime_sklearn_version_prevents_deserialization(monkeypatch):
    deserialization_calls = []
    logged_errors = []
    orig_logger_error = main.logger.error

    def forbid_joblib_load(*args, **kwargs):
        deserialization_calls.append(("joblib.load", args, kwargs))
        raise AssertionError("joblib.load must not be called on scikit-learn version mismatch")

    def forbid_pickle_load(*args, **kwargs):
        deserialization_calls.append(("pickle.load", args, kwargs))
        raise AssertionError("pickle.load must not be called on scikit-learn version mismatch")

    def forbid_pickle_loads(*args, **kwargs):
        deserialization_calls.append(("pickle.loads", args, kwargs))
        raise AssertionError("pickle.loads must not be called on scikit-learn version mismatch")

    def spy_logger_error(msg, *args, **kwargs):
        formatted = msg % args if args else str(msg)
        logged_errors.append(formatted)
        return orig_logger_error(msg, *args, **kwargs)

    monkeypatch.setattr(main.joblib, "load", forbid_joblib_load)
    monkeypatch.setattr(pickle, "load", forbid_pickle_load)
    monkeypatch.setattr(pickle, "loads", forbid_pickle_loads)
    monkeypatch.setattr(main.logger, "error", spy_logger_error)

    for bad_version in ("1.6.1", "1.8.0", ""):
        logged_errors.clear()
        monkeypatch.setattr(main.sklearn, "__version__", bad_version)

        loaded, sha, verified = main._load_verified_model(main.model_path)
        assert (loaded, sha, verified) == (None, None, False)

        init_model, init_sha, hash_ok, ver_ok = main._initialize_model_state(main.model_path)
        assert (init_model, init_sha, hash_ok, ver_ok) == (None, FROZEN_MODEL_SHA256, True, False)

        assert deserialization_calls == []
        joined = "\n".join(logged_errors)
        assert "scikit-learn version mismatch" in joined
        assert "SHA-256 verification failed" not in joined


def test_readiness_reports_model_unavailable_on_sklearn_version_mismatch_without_exposing_details(monkeypatch):
    monkeypatch.setattr(main.sklearn, "__version__", "1.6.1")
    monkeypatch.setattr(main, "model", None)
    monkeypatch.setattr(main, "MODEL_SHA256", FROZEN_MODEL_SHA256)
    monkeypatch.setattr(main, "MODEL_INTEGRITY_VERIFIED", True)
    monkeypatch.setattr(main, "MODEL_SKLEARN_VERSION_VERIFIED", False)

    res = client.get("/health/ready")
    assert res.status_code == 503
    assert res.json() == {
        "status": "not_ready",
        "checks": {"database": "ready", "model": "unavailable"},
    }
    assert "no-store" in res.headers.get("cache-control", "").lower()

    for secret_detail in (
        REQUIRED_SKLEARN_VERSION,
        "1.6.1",
        "sklearn",
        "scikit-learn",
        FROZEN_MODEL_SHA256,
        "credit_default_model.pkl",
        "joblib",
        "pickle",
        "Traceback",
        "Exception",
    ):
        assert secret_detail not in res.text

    class FakeModel:
        def predict_proba(self, _data):
            return [[0.5, 0.5]]

    # Even if a model object and startup flags are set, runtime version mismatch still marks model unavailable
    monkeypatch.setattr(main, "model", FakeModel())
    monkeypatch.setattr(main, "MODEL_SKLEARN_VERSION_VERIFIED", True)
    res_runtime_mismatch = client.get("/health/ready")
    assert res_runtime_mismatch.status_code == 503
    assert res_runtime_mismatch.json() == {
        "status": "not_ready",
        "checks": {"database": "ready", "model": "unavailable"},
    }


def test_predict_returns_503_before_inference_or_db_writes_on_sklearn_version_mismatch(monkeypatch):
    called_predict = []
    queried_models = []

    class SpyModel:
        def predict_proba(self, _data):
            called_predict.append(True)
            return [[0.5, 0.5]]

    def spy_override_get_db():
        db = TestingSessionLocal()
        orig_query = db.query

        def tracked_query(*entities, **kwargs):
            queried_models.extend(getattr(e, "__name__", str(e)) for e in entities)
            return orig_query(*entities, **kwargs)

        monkeypatch.setattr(db, "query", tracked_query)
        try:
            yield db
        finally:
            db.close()

    main.app.dependency_overrides[database.get_db] = spy_override_get_db
    headers = _auth_header()
    queried_models.clear()

    monkeypatch.setattr(main.sklearn, "__version__", "1.6.1")
    monkeypatch.setattr(main, "model", SpyModel())
    monkeypatch.setattr(main, "MODEL_SHA256", FROZEN_MODEL_SHA256)
    monkeypatch.setattr(main, "MODEL_INTEGRITY_VERIFIED", True)
    monkeypatch.setattr(main, "MODEL_SKLEARN_VERSION_VERIFIED", False)

    for app_id in (None, 1):
        res = client.post("/predict", json=_valid_payload(application_id=app_id), headers=headers)
        assert res.status_code == 503
        assert res.json() == {"detail": "Prediction service is currently unavailable."}
        for leaked in (
            REQUIRED_SKLEARN_VERSION,
            "1.6.1",
            "sklearn",
            "scikit-learn",
            FROZEN_MODEL_SHA256,
            "credit_default_model.pkl",
            "joblib",
            "pickle",
            "Traceback",
        ):
            assert leaked not in res.text

    assert called_predict == []
    assert "Application" not in queried_models

    db = TestingSessionLocal()
    try:
        assert db.query(Prediction).count() == 0
        assert db.query(AuditLog).filter(AuditLog.entity == "predictions").count() == 0
        assert db.query(AuditLog).filter(AuditLog.entity == "applications").count() == 0
    finally:
        db.close()


def test_liveness_remains_available_on_sklearn_version_mismatch(monkeypatch):
    monkeypatch.setattr(main.sklearn, "__version__", "1.6.1")
    monkeypatch.setattr(main, "model", None)
    monkeypatch.setattr(main, "MODEL_SHA256", FROZEN_MODEL_SHA256)
    monkeypatch.setattr(main, "MODEL_INTEGRITY_VERIFIED", True)
    monkeypatch.setattr(main, "MODEL_SKLEARN_VERSION_VERIFIED", False)

    live = client.get("/health/live")
    assert live.status_code == 200
    assert live.json() == {"status": "alive"}
    assert "no-store" in live.headers.get("cache-control", "").lower()

    alias = client.get("/health")
    assert alias.status_code == 200
    assert alias.json() == {"status": "healthy", "check": "liveness"}
