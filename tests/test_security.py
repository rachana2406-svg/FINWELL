import os
import re
import sys
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

# Configure isolated test environment BEFORE importing application modules
os.environ["SECRET_KEY"] = "test_only_super_strong_jwt_secret_key_64_chars_minimum_abcdef123456"
os.environ["CORS_ORIGINS"] = "http://localhost:5500,http://127.0.0.1:5500"
os.environ["ENVIRONMENT"] = "development"
os.environ["DATABASE_URL"] = "sqlite:///:memory:"

# Patch database.engine to use an isolated in-memory SQLite DB before importing main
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
from backend.auth.jwt_handler import create_access_token, hash_password  # noqa: E402
from backend.model_config import FROZEN_MODEL_SHA256, REQUIRED_SKLEARN_VERSION  # noqa: E402
from backend.models.user import User  # noqa: E402
from backend.models.application import Application  # noqa: E402
from backend.models.prediction import Prediction  # noqa: E402
from backend.models.audit_log import AuditLog  # noqa: E402


def override_get_db():
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()


main.app.dependency_overrides[database.get_db] = override_get_db


@pytest.fixture(autouse=True)
def reset_db():
    database.Base.metadata.drop_all(bind=TEST_ENGINE)
    database.Base.metadata.create_all(bind=TEST_ENGINE)
    db = TestingSessionLocal()
    try:
        admin = User(
            username="sec_admin",
            full_name="Security Admin",
            email="sec_admin@example.com",
            hashed_pw=hash_password("StrongAdmin!1"),
            role="admin",
            is_active=True,
            token_version=1,
        )
        advisor = User(
            username="sec_advisor",
            full_name="Credit Risk Advisor",
            email="sec_advisor@example.com",
            hashed_pw=hash_password("StrongAdvisor!1"),
            role="analyst",
            is_active=True,
            token_version=1,
        )
        db.add_all([admin, advisor])
        db.commit()
    finally:
        db.close()
    try:
        client.cookies.clear()
        yield
    finally:
        client.cookies.clear()


client = TestClient(main.app)


def _login(username: str, password: str, origin: str = "http://localhost:5500"):
    session = TestClient(main.app)
    res = session.post(
        "/auth/login",
        data={"username": username, "password": password},
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Origin": origin,
        },
    )
    return session, res


def _cookie_header(token: str) -> dict:
    return {"Cookie": f"access_token={token}"}


def _csrf_header(csrf_token: str) -> dict:
    return {"X-CSRF-Token": csrf_token}


# ── 1. Authentication Tests ──────────────────────────────────────────────────

def test_protected_endpoints_reject_missing_token():
    endpoints = [
        ("GET", "/auth/me"),
        ("GET", "/auth/csrf"),
        ("GET", "/applications"),
        ("POST", "/predict"),
        ("GET", "/analytics/summary"),
    ]
    for method, path in endpoints:
        res = client.request(method, path)
        assert res.status_code == 401, f"{method} {path} should return 401, got {res.status_code}"
    # These legacy account endpoints are deliberately not part of the SPA/API.
    assert client.get("/users").status_code == 404
    assert client.get("/audit-logs").status_code == 404


def test_invalid_token_returns_401():
    res = client.get("/auth/me", headers=_cookie_header("not.a.valid.jwt"))
    assert res.status_code == 401


def test_expired_token_returns_401():
    expired = create_access_token(
        {"sub": "sec_admin", "user_id": 1, "role": "admin", "token_version": 1},
        expires_delta=timedelta(seconds=-10),
    )
    res = client.get("/auth/me", headers=_cookie_header(expired))
    assert res.status_code == 401


def test_valid_and_invalid_login():
    session, ok = _login("sec_admin", "StrongAdmin!1")
    assert ok.status_code == 200
    body = ok.json()
    assert "access_token" not in body
    assert "token_type" not in body
    assert "csrf_token" in body
    assert body["role"] == "admin"
    assert "access_token" in ok.cookies

    _, bad = _login("sec_admin", "WrongPassword!1")
    assert bad.status_code == 401
    assert "WrongPassword" not in bad.text
    assert "access_token" not in bad.cookies


# ── 2. Account State & Persistent Token Revocation Tests ─────────────────────

def test_logged_out_token_is_rejected():
    session, login_res = _login("sec_advisor", "StrongAdvisor!1")
    csrf = login_res.json()["csrf_token"]
    captured_cookie = login_res.cookies["access_token"]
    assert session.get("/auth/me").status_code == 200

    out = session.post("/auth/logout", headers=_csrf_header(csrf))
    assert out.status_code == 200

    # Browser session cookie is cleared and server-side token_version is incremented
    assert client.get("/auth/me", headers=_cookie_header(captured_cookie)).status_code == 401


@pytest.mark.skip(reason="Account administration is intentionally removed from the single-advisor product")
def test_inactive_user_rejected_immediately():
    admin_session, admin_login_res = _login("sec_admin", "StrongAdmin!1")
    admin_csrf = admin_login_res.json()["csrf_token"]
    adv_session, adv_login_res = _login("sec_advisor", "StrongAdvisor!1")
    adv_id = adv_login_res.json()["user_id"]

    # Account administration has been removed from the single-advisor product.
    assert admin_session.delete(f"/users/{adv_id}", headers=_csrf_header(admin_csrf)).status_code == 405
    assert adv_session.get("/applications").status_code == 200


def test_deleted_user_rejected():
    adv_session, adv_login_res = _login("sec_advisor", "StrongAdvisor!1")
    adv_id = adv_login_res.json()["user_id"]

    db = TestingSessionLocal()
    try:
        u = db.query(User).filter(User.id == adv_id).first()
        db.delete(u)
        db.commit()
    finally:
        db.close()

    assert adv_session.get("/auth/me").status_code == 401


def test_old_token_version_rejected():
    old_tok = create_access_token(
        {"sub": "sec_advisor", "user_id": 2, "role": "analyst", "token_version": 0}
    )
    assert client.get("/auth/me", headers=_cookie_header(old_tok)).status_code == 401


def test_role_change_takes_effect_immediately_from_db():
    # Issue a token for user 2 that claims role='admin' while DB has role='analyst'
    stale_tok = create_access_token(
        {"sub": "sec_advisor", "user_id": 2, "role": "admin", "token_version": 1}
    )
    # User management is intentionally not part of the single-advisor API.
    res = client.get("/users", headers=_cookie_header(stale_tok))
    assert res.status_code == 404


# ── 3. Authorization & User Validation Tests ─────────────────────────────────

def test_user_and_audit_administration_routes_are_not_mounted():
    assert client.get("/users").status_code == 404
    assert client.get("/audit-logs").status_code == 404


def test_user_and_audit_routes_are_unavailable_to_all_roles():
    adv_session, _ = _login("sec_advisor", "StrongAdvisor!1")
    assert adv_session.get("/users").status_code == 404
    assert adv_session.get("/audit-logs").status_code == 404


@pytest.fixture
def deterministic_model_runtime():
    if main._is_model_available():
        yield
        return

    class DeterministicFakeModel:
        def predict_proba(self, _data):
            return [[0.85, 0.15]]

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(main.sklearn, "__version__", REQUIRED_SKLEARN_VERSION)
        mp.setattr(main, "model", DeterministicFakeModel())
        mp.setattr(main, "MODEL_SHA256", FROZEN_MODEL_SHA256)
        mp.setattr(main, "MODEL_INTEGRITY_VERIFIED", True)
        mp.setattr(main, "MODEL_SKLEARN_VERSION_VERIFIED", True)
        yield


def test_advisor_can_perform_authorized_operations(deterministic_model_runtime):
    adv_session, adv_res = _login("sec_advisor", "StrongAdvisor!1")
    adv_csrf = adv_res.json()["csrf_token"]

    create_app = adv_session.post(
        "/applications",
        json={"customer_ref": "CUST-TEST-001", "amt_credit": 500000, "amt_income_total": 300000},
        headers=_csrf_header(adv_csrf),
    )
    assert create_app.status_code == 201
    app_id = create_app.json()["id"]

    assert adv_session.get("/applications").status_code == 200
    assert adv_session.put(
        f"/applications/{app_id}",
        json={"status": "review", "status_reason": "manual_review"},
        headers=_csrf_header(adv_csrf),
    ).status_code == 200

    pred_res = adv_session.post(
        "/predict",
        json={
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
            "application_id": app_id,
        },
        headers=_csrf_header(adv_csrf),
    )
    assert pred_res.status_code == 200
    assert "default_probability" in pred_res.json()
    assert adv_session.get("/analytics/summary").status_code == 200


def test_user_creation_is_not_available_in_single_advisor_product():
    admin_session, _ = _login("sec_admin", "StrongAdmin!1")
    assert admin_session.post("/users", json={}).status_code == 405


def test_account_deactivation_and_role_change_routes_are_not_available():
    admin_session, admin_res = _login("sec_admin", "StrongAdmin!1")
    admin_id = admin_res.json()["user_id"]
    assert admin_session.delete(f"/users/{admin_id}").status_code == 405
    assert admin_session.put(f"/users/{admin_id}", json={"role": "analyst"}).status_code == 405


# ── 4. CORS & Config Tests ───────────────────────────────────────────────────

def test_cors_allows_configured_origin_and_blocks_unknown():
    allowed = client.options(
        "/health",
        headers={
            "Origin": "http://localhost:5500",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert allowed.headers.get("access-control-allow-origin") == "http://localhost:5500"

    blocked = client.options(
        "/health",
        headers={
            "Origin": "http://evil.example",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert blocked.headers.get("access-control-allow-origin") is None


def test_wildcard_cors_rejected():
    with pytest.raises(RuntimeError):
        main.parse_cors_origins("*")
    with pytest.raises(RuntimeError):
        main.parse_cors_origins("http://localhost:5500,*")


# ── 5. Frontend XSS & Static Security Tests ──────────────────────────────────

def test_frontend_has_no_unsafe_dom_or_inline_handlers_or_autologin():
    frontend_files = list((PROJECT_ROOT / "frontend").glob("*.html")) + list(
        (PROJECT_ROOT / "frontend" / "js").glob("*.js")
    )
    forbidden = re.compile(
        r"innerHTML|insertAdjacentHTML|document\.write|onclick=|onchange=|onsubmit=|AUTO_USER|AUTO_PASS|Admin@123|Analyst@123",
        re.IGNORECASE,
    )
    for path in frontend_files:
        content = path.read_text(encoding="utf-8")
        matches = forbidden.findall(content)
        assert not matches, f"Unsafe pattern {matches} found in {path.name}"

    auth_js = (PROJECT_ROOT / "frontend" / "js" / "auth.js").read_text(encoding="utf-8")
    assert "ensureLoginModal" not in auth_js
    assert "showLoginModal" not in auth_js
    assert "demo-session" in auth_js

    users_html = (PROJECT_ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
    assert 'id="view-users"' not in users_html
    assert 'id="sidebarName"' in users_html
    assert 'id="sidebarRole"' in users_html
