import os
import re
import sys
import time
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
from backend.auth import jwt_handler, security_config  # noqa: E402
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


@pytest.fixture(autouse=True)
def reset_db():
    prev_override = main.app.dependency_overrides.get(database.get_db)
    main.app.dependency_overrides[database.get_db] = override_get_db
    database.Base.metadata.drop_all(bind=TEST_ENGINE)
    database.Base.metadata.create_all(bind=TEST_ENGINE)
    db = TestingSessionLocal()
    try:
        admin = User(
            username="p9_admin",
            full_name="Phase 9 Admin",
            email="p9_admin@example.com",
            hashed_pw=jwt_handler.hash_password("StrongAdmin!1"),
            role="admin",
            is_active=True,
            token_version=1,
        )
        advisor = User(
            username="p9_advisor",
            full_name="Phase 9 Advisor",
            email="p9_advisor@example.com",
            hashed_pw=jwt_handler.hash_password("StrongAdvisor!1"),
            role="analyst",
            is_active=True,
            token_version=1,
        )
        db.add_all([admin, advisor])
        db.flush()
        db.add(
            Application(
                customer_ref="CUST-P9-01",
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
        yield
    finally:
        if prev_override is not None:
            main.app.dependency_overrides[database.get_db] = prev_override
        else:
            main.app.dependency_overrides.pop(database.get_db, None)


def _login_session(username: str, password: str, origin: str = "http://localhost:5500"):
    s = TestClient(main.app)
    res = s.post(
        "/auth/login",
        data={"username": username, "password": password},
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Origin": origin,
        },
    )
    return s, res


def test_login_sets_httponly_cookie_attributes_dev_and_prod_and_omits_jwt_from_json(monkeypatch):
    # Development mode cookie attributes
    s_dev, res_dev = _login_session("p9_advisor", "StrongAdvisor!1")
    assert res_dev.status_code == 200
    body = res_dev.json()
    assert "access_token" not in body
    assert "token_type" not in body
    assert body["username"] == "p9_advisor"
    assert isinstance(body["csrf_token"], str) and len(body["csrf_token"]) > 20
    assert "no-store" in res_dev.headers.get("cache-control", "").lower()

    set_cookie_dev = res_dev.headers.get("set-cookie", "")
    assert "access_token=" in set_cookie_dev
    assert "HttpOnly" in set_cookie_dev
    assert "Path=/" in set_cookie_dev
    assert "Max-Age=28800" in set_cookie_dev
    assert "Domain=" not in set_cookie_dev
    assert "samesite=lax" in set_cookie_dev.lower()
    assert "; Secure" not in set_cookie_dev

    # Production mode cookie attributes
    prod_settings = security_config.get_cookie_settings(is_production=True)
    assert prod_settings == {
        "httponly": True,
        "path": "/",
        "secure": True,
        "samesite": "none",
        "max_age": 480 * 60,
    }
    monkeypatch.setattr(security_config, "IS_PRODUCTION", True)
    monkeypatch.setattr(security_config, "CORS_ORIGINS", ["https://app.example.com"])
    _, res_prod = _login_session("p9_advisor", "StrongAdvisor!1", origin="https://app.example.com")
    assert res_prod.status_code == 200
    set_cookie_prod = res_prod.headers.get("set-cookie", "")
    assert "access_token=" in set_cookie_prod
    assert "HttpOnly" in set_cookie_prod
    assert "Path=/" in set_cookie_prod
    assert "Max-Age=28800" in set_cookie_prod
    assert "Domain=" not in set_cookie_prod
    assert "samesite=none" in set_cookie_prod.lower()
    assert "Secure" in set_cookie_prod


def test_bearer_header_only_rejected_and_cookie_auth_required():
    raw_jwt = jwt_handler.create_access_token(
        {"sub": "p9_advisor", "user_id": 2, "role": "analyst", "token_version": 1}
    )
    anon = TestClient(main.app)
    bearer_only = anon.get("/auth/me", headers={"Authorization": f"Bearer {raw_jwt}"})
    assert bearer_only.status_code == 401

    valid_cookie = anon.get("/auth/me", headers={"Cookie": f"access_token={raw_jwt}"})
    assert valid_cookie.status_code == 200
    assert valid_cookie.json()["username"] == "p9_advisor"

    expired_jwt = jwt_handler.create_access_token(
        {"sub": "p9_advisor", "user_id": 2, "role": "analyst", "token_version": 1},
        expires_delta=timedelta(seconds=-5),
    )
    assert anon.get("/auth/me", headers={"Cookie": f"access_token={expired_jwt}"}).status_code == 401
    assert anon.get("/auth/me", headers={"Cookie": "access_token=tampered.jwt.val"}).status_code == 401


def test_logout_clears_cookie_and_revokes_session():
    session, login_res = _login_session("p9_advisor", "StrongAdvisor!1")
    csrf = login_res.json()["csrf_token"]
    old_cookie = login_res.cookies["access_token"]

    # Missing CSRF on logout is rejected
    assert session.post("/auth/logout").status_code == 403

    out = session.post("/auth/logout", headers={"X-CSRF-Token": csrf})
    assert out.status_code == 200
    clear_hdr = out.headers.get("set-cookie", "")
    assert "access_token=" in clear_hdr
    assert "Max-Age=0" in clear_hdr or "expires=" in clear_hdr.lower()
    assert "Path=/" in clear_hdr

    # Subsequent session call & replayed cookie must both return 401
    assert session.get("/auth/me").status_code == 401
    replay = TestClient(main.app)
    assert replay.get("/auth/me", headers={"Cookie": f"access_token={old_cookie}"}).status_code == 401
    assert replay.get("/auth/csrf", headers={"Cookie": f"access_token={old_cookie}"}).status_code == 401


def test_csrf_enforced_across_all_state_changing_endpoints():
    adv_session, adv_login = _login_session("p9_advisor", "StrongAdvisor!1")
    adv_csrf = adv_login.json()["csrf_token"]

    adv_session2, adv_login2 = _login_session("p9_advisor", "StrongAdvisor!1")
    adv_csrf2 = adv_login2.json()["csrf_token"]

    admin_session, admin_login = _login_session("p9_admin", "StrongAdmin!1")
    admin_csrf = admin_login.json()["csrf_token"]

    pred_payload = {
        "EXT_SOURCE_2": 0.55,
        "AMT_CREDIT": 500000,
        "AMT_INCOME_TOTAL": 300000,
    }
    app_payload = {
        "customer_ref": "CUST-P9-NEW",
        "amt_credit": 500000,
        "amt_income_total": 300000,
    }

    # 1. Missing X-CSRF-Token -> 403 across POST, PUT, DELETE
    assert adv_session.post("/predict", json=pred_payload).status_code == 403
    assert adv_session.post("/applications", json=app_payload).status_code == 403
    assert adv_session.put("/applications/1", json={"status": "review"}).status_code == 403
    assert adv_session.delete("/applications/1").status_code == 403
    # User administration is intentionally not mounted in the single-advisor app.
    assert admin_session.get("/users").status_code == 404
    assert admin_session.post("/users", json={}).status_code in (404, 405)

    # 2. Tampered / malformed / empty CSRF token -> 403
    for bad_csrf in ("", "invalid", "a.b.c", adv_csrf[:-4] + "0000"):
        assert adv_session.post(
            "/applications",
            json=app_payload,
            headers={"X-CSRF-Token": bad_csrf},
        ).status_code == 403

    # 3. Cross-user CSRF token (admin CSRF with advisor cookie) -> 403
    assert adv_session.post(
        "/applications",
        json=app_payload,
        headers={"X-CSRF-Token": admin_csrf},
    ).status_code == 403

    # 4. Same-user cross-session CSRF token (session 2 CSRF with session 1 cookie) -> 403
    assert adv_session.post(
        "/applications",
        json=app_payload,
        headers={"X-CSRF-Token": adv_csrf2},
    ).status_code == 403

    # 5. Disallowed Origin even with valid CSRF token -> 403
    assert adv_session.post(
        "/applications",
        json=app_payload,
        headers={"X-CSRF-Token": adv_csrf, "Origin": "https://evil.example"},
    ).status_code == 403

    # 6. Valid CSRF token + allowed Origin succeeds
    ok = adv_session.post(
        "/applications",
        json=app_payload,
        headers={"X-CSRF-Token": adv_csrf, "Origin": "http://localhost:5500"},
    )
    assert ok.status_code == 201


def test_csrf_refresh_endpoint_and_untrusted_origin_protection():
    anon = TestClient(main.app)
    assert anon.get("/auth/csrf").status_code == 401

    adv_session, login_res = _login_session("p9_advisor", "StrongAdvisor!1")
    cookie_jwt = login_res.cookies["access_token"]

    refreshed = adv_session.get("/auth/csrf", headers={"Origin": "http://localhost:5500"})
    assert refreshed.status_code == 200
    assert "no-store" in refreshed.headers.get("cache-control", "").lower()
    assert refreshed.headers.get("access-control-allow-origin") == "http://localhost:5500"
    new_csrf = refreshed.json()["csrf_token"]
    assert new_csrf
    assert cookie_jwt not in refreshed.text

    # Refreshed token works on mutation
    put_res = adv_session.put(
        "/applications/1",
        json={"status": "review", "status_reason": "manual_review"},
        headers={"X-CSRF-Token": new_csrf, "Origin": "http://localhost:5500"},
    )
    assert put_res.status_code == 200

    # Untrusted Origin cannot read /auth/csrf
    evil_csrf = adv_session.get("/auth/csrf", headers={"Origin": "https://evil.example"})
    assert evil_csrf.status_code == 403
    assert evil_csrf.headers.get("access-control-allow-origin") is None

    # Cross-site fetch metadata without allowed Origin rejected
    cross_site = adv_session.get("/auth/csrf", headers={"Sec-Fetch-Site": "cross-site"})
    assert cross_site.status_code == 403


def test_login_csrf_rejects_disallowed_or_missing_origin_and_cors_headers():
    anon = TestClient(main.app)
    for bad_headers in (
        {"Content-Type": "application/x-www-form-urlencoded"},
        {"Content-Type": "application/x-www-form-urlencoded", "Origin": "null"},
        {"Content-Type": "application/x-www-form-urlencoded", "Origin": "https://evil.example"},
    ):
        res = anon.post(
            "/auth/login",
            data={"username": "p9_advisor", "password": "StrongAdvisor!1"},
            headers=bad_headers,
        )
        assert res.status_code == 403
        assert "access_token" not in res.cookies

    preflight_ok = anon.options(
        "/predict",
        headers={
            "Origin": "http://localhost:5500",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "X-CSRF-Token, Content-Type",
        },
    )
    assert preflight_ok.status_code == 200
    assert preflight_ok.headers.get("access-control-allow-origin") == "http://localhost:5500"
    assert preflight_ok.headers.get("access-control-allow-credentials") == "true"
    allow_hdrs = preflight_ok.headers.get("access-control-allow-headers", "").lower()
    assert "x-csrf-token" in allow_hdrs
    assert "authorization" not in allow_hdrs


def test_frontend_has_no_local_storage_or_bearer_tokens_and_uses_cookies_and_csrf():
    frontend_files = list((PROJECT_ROOT / "frontend").glob("*.html")) + list(
        (PROJECT_ROOT / "frontend" / "js").glob("*.js")
    )
    forbidden = re.compile(
        r"sessionStorage|Authorization|Bearer\s+|access_token",
        re.IGNORECASE,
    )
    for path in frontend_files:
        txt = path.read_text(encoding="utf-8")
        matches = forbidden.findall(txt)
        assert not matches, f"Forbidden token/storage reference {matches} found in {path.name}"
    shell_html = (PROJECT_ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
    assert "localStorage.getItem('finwell.theme')" in shell_html
    assert "finwell.theme" in shell_html
    assert "themeToggleBtn" in shell_html

    api_js = (PROJECT_ROOT / "frontend" / "js" / "api.js").read_text(encoding="utf-8")
    auth_js = (PROJECT_ROOT / "frontend" / "js" / "auth.js").read_text(encoding="utf-8")
    assert "credentials: 'include'" in api_js
    assert "X-CSRF-Token" in api_js
    assert "clearSessionState()" in api_js
    assert "credentials: 'include'" in auth_js
    assert "/auth/csrf" in auth_js
    assert "/auth/me" in auth_js
    assert "X-CSRF-Token" in auth_js
