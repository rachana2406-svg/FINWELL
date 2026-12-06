import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.exc import OperationalError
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
from backend.model_config import FROZEN_MODEL_SHA256, REQUIRED_SKLEARN_VERSION  # noqa: E402


@pytest.fixture
def deterministic_model_runtime(monkeypatch):
    if main._is_model_available():
        yield
        return

    class DeterministicFakeModel:
        def predict_proba(self, _data):
            return [[0.85, 0.15]]

    monkeypatch.setattr(main.sklearn, "__version__", REQUIRED_SKLEARN_VERSION)
    monkeypatch.setattr(main, "model", DeterministicFakeModel())
    monkeypatch.setattr(main, "MODEL_SHA256", FROZEN_MODEL_SHA256)
    monkeypatch.setattr(main, "MODEL_INTEGRITY_VERIFIED", True)
    monkeypatch.setattr(main, "MODEL_SKLEARN_VERSION_VERIFIED", True)
    yield


def override_get_db():
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()


@pytest.fixture(autouse=True)
def manage_db_override():
    prev_override = main.app.dependency_overrides.get(database.get_db)
    main.app.dependency_overrides[database.get_db] = override_get_db
    try:
        yield
    finally:
        if prev_override is not None:
            main.app.dependency_overrides[database.get_db] = prev_override
        else:
            main.app.dependency_overrides.pop(database.get_db, None)


client = TestClient(main.app)


def test_liveness_endpoints_succeed_without_touching_database():
    def forbid_db():
        raise AssertionError("Liveness endpoints must not access the database")

    main.app.dependency_overrides[database.get_db] = forbid_db

    live = client.get("/health/live")
    assert live.status_code == 200
    assert live.json() == {"status": "alive"}
    assert "no-store" in live.headers.get("cache-control", "").lower()

    alias = client.get("/health")
    assert alias.status_code == 200
    assert alias.json() == {"status": "healthy", "check": "liveness"}
    assert "no-store" in alias.headers.get("cache-control", "").lower()


def test_readiness_succeeds_when_sqlite_db_and_model_are_ready(deterministic_model_runtime):
    seen_queries = []

    class SpySession:
        def __init__(self):
            self._real = TestingSessionLocal()
            self.closed = False

        def execute(self, stmt, *args, **kwargs):
            seen_queries.append(str(stmt))
            return self._real.execute(stmt, *args, **kwargs)

        def close(self):
            self.closed = True
            self._real.close()

    spy = SpySession()

    def spy_db_dep():
        try:
            yield spy
        finally:
            spy.close()

    main.app.dependency_overrides[database.get_db] = spy_db_dep

    res = client.get("/health/ready")
    assert res.status_code == 200
    assert res.json() == {
        "status": "ready",
        "checks": {"database": "ready", "model": "ready"},
    }
    assert "no-store" in res.headers.get("cache-control", "").lower()
    assert seen_queries == ["SELECT 1"]
    assert spy.closed is True


def test_readiness_returns_503_and_sanitizes_errors_when_database_fails(deterministic_model_runtime):
    sensitive_msg = (
        "mysql+pymysql://secret_user:secret_pass@db.internal:3306/credit_risk_db "
        "SELECT 1 Traceback C:\\app\\database.py"
    )

    # Case 1: failure inside get_db() setup before yielding a session
    def broken_dep_setup():
        raise OperationalError("SELECT 1", {}, Exception(sensitive_msg))

    main.app.dependency_overrides[database.get_db] = broken_dep_setup
    res1 = client.get("/health/ready")
    assert res1.status_code == 503
    assert res1.json() == {
        "status": "not_ready",
        "checks": {"database": "unavailable", "model": "ready"},
    }
    assert "no-store" in res1.headers.get("cache-control", "").lower()

    # Case 2: failure inside db.execute(SELECT 1)
    class FailingSession:
        def execute(self, *args, **kwargs):
            raise OperationalError("SELECT 1", {}, Exception(sensitive_msg))

        def close(self):
            pass

    def broken_dep_execute():
        s = FailingSession()
        try:
            yield s
        finally:
            s.close()

    main.app.dependency_overrides[database.get_db] = broken_dep_execute
    res2 = client.get("/health/ready")
    assert res2.status_code == 503
    assert res2.json() == {
        "status": "not_ready",
        "checks": {"database": "unavailable", "model": "ready"},
    }

    for body_text in (res1.text, res2.text):
        for leaked in (
            "mysql",
            "pymysql",
            "secret_user",
            "secret_pass",
            "db.internal",
            "credit_risk_db",
            "SELECT 1",
            "Traceback",
            "database.py",
            "OperationalError",
        ):
            assert leaked not in body_text


def test_readiness_returns_503_when_model_unavailable(monkeypatch):
    monkeypatch.setattr(main, "model", None)
    res = client.get("/health/ready")
    assert res.status_code == 503
    assert res.json() == {
        "status": "not_ready",
        "checks": {"database": "ready", "model": "unavailable"},
    }


def test_readme_documents_health_endpoints_without_credentials():
    readme = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")
    assert "/health/live" in readme
    assert "/health/ready" in readme
    assert "/health" in readme
    assert "SELECT 1" in readme
    assert "503" in readme
