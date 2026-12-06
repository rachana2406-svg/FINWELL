import json
import os
import shutil
import subprocess
import sys
import tempfile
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
from backend.models.audit_log import AuditLog  # noqa: E402
from backend.models.user import User  # noqa: E402
from backend.routers import auth as auth_router  # noqa: E402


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
    auth_router._clear_admin_verify_rate_limits()
    db = TestingSessionLocal()
    try:
        db.add_all([
            User(
                username="demo_real_admin",
                full_name="Real System Admin",
                email="real.admin@example.com",
                hashed_pw=jwt_handler.hash_password("StrongAdminPass!9"),
                role="admin",
                is_active=True,
                token_version=1,
            ),
            User(
                username="inactive_admin",
                full_name="Inactive Admin",
                email="inactive.admin@example.com",
                hashed_pw=jwt_handler.hash_password("StrongAdminPass!9"),
                role="admin",
                is_active=False,
                token_version=1,
            ),
            User(
                username="regular_analyst",
                full_name="Regular Advisor",
                email="advisor@example.com",
                hashed_pw=jwt_handler.hash_password("StrongAdvisorPass!9"),
                role="analyst",
                is_active=True,
                token_version=1,
            ),
        ])
        db.commit()
    finally:
        db.close()
    try:
        yield
    finally:
        auth_router._clear_admin_verify_rate_limits()
        if prev_override is not None:
            main.app.dependency_overrides[database.get_db] = prev_override
        else:
            main.app.dependency_overrides.pop(database.get_db, None)


@pytest.fixture
def enable_local_demo(monkeypatch):
    monkeypatch.setattr(security_config, "ENVIRONMENT", "development")
    monkeypatch.setattr(security_config, "IS_PRODUCTION", False)
    monkeypatch.setattr(security_config, "LOCAL_DEMO_ANALYST_MODE", True)


def _loopback_client() -> TestClient:
    return TestClient(
        main.app,
        base_url="http://localhost:8000",
        client=("127.0.0.1", 50000),
    )


def _start_demo_session(client: TestClient) -> tuple[dict, dict]:
    res = client.post("/auth/demo-session", headers={"Origin": "http://localhost:5500"})
    assert res.status_code == 200
    body = res.json()
    return body, {"Origin": "http://localhost:5500", "X-CSRF-Token": body["csrf_token"]}


def test_local_demo_mode_loopback_opens_least_privileged_analyst_session(enable_local_demo):
    client = _loopback_client()
    body, headers = _start_demo_session(client)

    assert body["username"] == security_config.LOCAL_DEMO_ANALYST_USERNAME
    assert body["role"] == "analyst"
    assert body["local_demo_mode"] is True
    assert body["admin_elevated"] is False
    assert "access_token" not in body
    assert security_config.AUTH_COOKIE_NAME in client.cookies

    me = client.get("/auth/me")
    assert me.status_code == 200
    me_body = me.json()
    assert me_body["username"] == security_config.LOCAL_DEMO_ANALYST_USERNAME
    assert me_body["role"] == "analyst"
    assert me_body["local_demo_mode"] is True
    assert me_body["admin_elevated"] is False

    # Must use a dedicated analyst DB user, never impersonate the real admin
    db = TestingSessionLocal()
    try:
        real_admin = db.query(User).filter(User.username == "demo_real_admin").one()
        demo_user = db.query(User).filter(User.username == security_config.LOCAL_DEMO_ANALYST_USERNAME).one()
        assert demo_user.id != real_admin.id
        assert demo_user.role == "analyst"
        assert demo_user.is_active is True
    finally:
        db.close()

    # Non-admin endpoints allowed for analyst (applications list)
    apps_res = client.get("/applications", headers=headers)
    assert apps_res.status_code == 200


@pytest.mark.skip(reason="Replaced by the single-advisor contract; user and audit routes are intentionally unmounted")
def test_analyst_cannot_access_users_or_audit_logs_without_admin_verification(enable_local_demo):
    client = _loopback_client()
    _, headers = _start_demo_session(client)

    assert client.get("/users").status_code == 403
    assert client.get("/users/1").status_code == 403
    assert client.post(
        "/users",
        json={
            "username": "unauth_new",
            "full_name": "Unauthorized New",
            "email": "unauth@example.com",
            "password": "ValidUserPass!9",
            "role": "analyst",
        },
        headers=headers,
    ).status_code == 403
    assert client.put("/users/1", json={"full_name": "Tampered"}, headers=headers).status_code == 403
    assert client.delete("/users/1", headers=headers).status_code == 403
    assert client.get("/audit-logs").status_code == 403


@pytest.mark.skip(reason="Admin elevation was removed from the single-advisor product")
def test_valid_admin_credentials_username_or_email_elevate_without_promoting_analyst_and_audit_admin_id(
    enable_local_demo,
):
    client = _loopback_client()
    demo_body, headers = _start_demo_session(client)

    # Verify with admin email first
    verify_res = client.post(
        "/auth/admin-verify",
        json={"identifier": "real.admin@example.com", "password": "StrongAdminPass!9"},
        headers=headers,
    )
    assert verify_res.status_code == 200
    v_body = verify_res.json()
    assert v_body["verified"] is True
    assert v_body["admin_username"] == "demo_real_admin"
    assert v_body["expires_in"] == security_config.ADMIN_ELEVATION_TTL_SECONDS
    assert security_config.ADMIN_ELEVATION_COOKIE_NAME in client.cookies

    # Primary session remains an analyst (not permanently promoted)
    me = client.get("/auth/me").json()
    assert me["username"] == security_config.LOCAL_DEMO_ANALYST_USERNAME
    assert me["role"] == "analyst"
    assert me["admin_elevated"] is True
    assert me["admin_elevation_username"] == "demo_real_admin"

    # Admin operations now succeed and attribute audit entries to real_admin.id
    users_res = client.get("/users")
    assert users_res.status_code == 200
    assert any(u["username"] == "demo_real_admin" for u in users_res.json())

    created_res = client.post(
        "/users",
        json={
            "username": "created_by_elevated",
            "full_name": "Created User",
            "email": "created.user@example.com",
            "password": "ValidUserPass!9",
            "role": "analyst",
        },
        headers=headers,
    )
    assert created_res.status_code == 201
    created_id = created_res.json()["id"]

    updated_res = client.put(
        f"/users/{created_id}",
        json={"full_name": "Updated Elevated User"},
        headers=headers,
    )
    assert updated_res.status_code == 200

    toggle_res = client.delete(f"/users/{created_id}", headers=headers)
    assert toggle_res.status_code == 200
    assert toggle_res.json()["is_active"] is False

    logs_res = client.get("/audit-logs?limit=20")
    assert logs_res.status_code == 200

    db = TestingSessionLocal()
    try:
        real_admin = db.query(User).filter(User.username == "demo_real_admin").one()
        demo_user = db.query(User).filter(User.username == security_config.LOCAL_DEMO_ANALYST_USERNAME).one()
        assert demo_user.role == "analyst"
        assert demo_body["user_id"] == demo_user.id

        admin_actions = (
            db.query(AuditLog)
            .filter(
                AuditLog.entity == "users",
                AuditLog.entity_id == created_id,
                AuditLog.action.in_(["CREATE", "UPDATE", "DELETE"]),
            )
            .all()
        )
        assert len(admin_actions) == 3
        for log in admin_actions:
            assert log.user_id == real_admin.id
            assert log.user_id != demo_user.id
            assert "StrongAdminPass!9" not in str(log.details)
            assert "ValidUserPass!9" not in str(log.details)
    finally:
        db.close()

    # Clear elevation and confirm admin routes immediately deny again
    clear_res = client.post("/auth/admin-elevation/clear", headers=headers)
    assert clear_res.status_code == 200
    assert client.get("/users").status_code == 403

    # Verify with username also works
    verify_user_res = client.post(
        "/auth/admin-verify",
        json={"identifier": "demo_real_admin", "password": "StrongAdminPass!9"},
        headers=headers,
    )
    assert verify_user_res.status_code == 200
    assert client.get("/users").status_code == 200


@pytest.mark.skip(reason="Admin elevation was removed from the single-advisor product")
def test_invalid_inactive_nonadmin_expired_and_replayed_elevation_denied(enable_local_demo):
    client = _loopback_client()
    _, headers = _start_demo_session(client)

    # Wrong password
    bad_pw = client.post(
        "/auth/admin-verify",
        json={"identifier": "demo_real_admin", "password": "WrongPassword!9"},
        headers=headers,
    )
    assert bad_pw.status_code == 401
    assert client.get("/users").status_code == 403

    # Inactive admin account
    inactive = client.post(
        "/auth/admin-verify",
        json={"identifier": "inactive_admin", "password": "StrongAdminPass!9"},
        headers=headers,
    )
    assert inactive.status_code == 401
    assert client.get("/users").status_code == 403

    # Non-admin analyst credentials
    non_admin = client.post(
        "/auth/admin-verify",
        json={"identifier": "regular_analyst", "password": "StrongAdvisorPass!9"},
        headers=headers,
    )
    assert non_admin.status_code == 403
    assert client.get("/users").status_code == 403

    # Verify once cleanly, then test expiry & token misuse
    ok = client.post(
        "/auth/admin-verify",
        json={"identifier": "demo_real_admin", "password": "StrongAdminPass!9"},
        headers=headers,
    )
    assert ok.status_code == 200
    elev_cookie = client.cookies.get(security_config.ADMIN_ELEVATION_COOKIE_NAME)
    assert elev_cookie

    # Admin elevation token must NEVER work as primary access_token cookie
    replay_as_access = _loopback_client()
    assert replay_as_access.get(
        "/auth/me",
        headers={"Cookie": f"{security_config.AUTH_COOKIE_NAME}={elev_cookie}"},
    ).status_code == 401

    # Admin elevation cookie bound to session 1 must NOT work on session 2
    client2 = _loopback_client()
    _start_demo_session(client2)
    client2.cookies.set(security_config.ADMIN_ELEVATION_COOKIE_NAME, elev_cookie)
    assert client2.get("/users").status_code == 403

    # Expired elevation cookie denied and user remains analyst
    db = TestingSessionLocal()
    try:
        real_admin = db.query(User).filter(User.username == "demo_real_admin").one()
        demo_user = db.query(User).filter(User.username == security_config.LOCAL_DEMO_ANALYST_USERNAME).one()
    finally:
        db.close()

    access_payload = jwt_handler.verify_token(client.cookies.get(security_config.AUTH_COOKIE_NAME))
    expired_elev = jwt_handler.create_admin_elevation_token(
        real_admin,
        {"user_id": demo_user.id, "jti": access_payload["jti"]},
        expires_delta=timedelta(seconds=-5),
    )
    client.cookies.set(security_config.ADMIN_ELEVATION_COOKIE_NAME, expired_elev)
    assert client.get("/users").status_code == 403
    assert client.get("/auth/me").json()["role"] == "analyst"


def test_production_and_non_loopback_reject_local_demo_even_if_flag_enabled(monkeypatch):
    # Startup parser must reject LOCAL_DEMO_ANALYST_MODE=true in production
    with pytest.raises(RuntimeError):
        security_config.parse_local_demo_mode("true", "production")

    # Even if accidentally flipped at runtime in production, demo endpoints fail closed
    monkeypatch.setattr(security_config, "ENVIRONMENT", "production")
    monkeypatch.setattr(security_config, "IS_PRODUCTION", True)
    monkeypatch.setattr(security_config, "LOCAL_DEMO_ANALYST_MODE", True)

    prod_client = _loopback_client()
    assert prod_client.post("/auth/demo-session", headers={"Origin": "http://localhost:5500"}).status_code == 403
    assert prod_client.get("/auth/me").status_code == 401

    # Non-loopback client IP or forwarded proxy headers also rejected in dev mode
    monkeypatch.setattr(security_config, "ENVIRONMENT", "development")
    monkeypatch.setattr(security_config, "IS_PRODUCTION", False)
    monkeypatch.setattr(security_config, "LOCAL_DEMO_ANALYST_MODE", True)

    remote_client = TestClient(
        main.app,
        base_url="http://localhost:8000",
        client=("203.0.113.10", 50000),
    )
    assert remote_client.post("/auth/demo-session", headers={"Origin": "http://localhost:5500"}).status_code == 403

    proxied_client = _loopback_client()
    assert proxied_client.post(
        "/auth/demo-session",
        headers={"Origin": "http://localhost:5500", "X-Forwarded-For": "203.0.113.10"},
    ).status_code == 403


def test_public_production_demo_is_explicit_single_advisor_session(monkeypatch):
    monkeypatch.setattr(security_config, "ENVIRONMENT", "production")
    monkeypatch.setattr(security_config, "IS_PRODUCTION", True)
    monkeypatch.setattr(security_config, "PUBLIC_DEMO_ANALYST_MODE", True)
    monkeypatch.setattr(security_config, "CORS_ORIGINS", ["https://finwell.example"])
    monkeypatch.setattr(auth_router, "IS_PRODUCTION", True)
    monkeypatch.setattr(auth_router, "PUBLIC_DEMO_ANALYST_MODE", True)

    client = TestClient(main.app, base_url="https://finwell.example")
    response = client.post("/auth/demo-session", headers={"Origin": "https://finwell.example"})
    assert response.status_code == 200
    body = response.json()
    assert body["role"] == "analyst"
    assert body["full_name"] == "Risk Advisor"
    assert body["public_demo_mode"] is True
    assert "access_token" not in body
    cookie = response.headers["set-cookie"].lower()
    assert "httponly" in cookie and "secure" in cookie
    assert client.post("/auth/admin-verify", json={"identifier": "admin", "password": "unused"}, headers={
        "Origin": "https://finwell.example",
        "X-CSRF-Token": body["csrf_token"],
    }).status_code == 410


@pytest.mark.skip(reason="Admin elevation was removed from the single-advisor product")
def test_csrf_origin_and_rate_limit_enforced_for_admin_verify(enable_local_demo):
    client = _loopback_client()
    _, headers = _start_demo_session(client)

    # Missing CSRF token -> 403
    no_csrf = client.post(
        "/auth/admin-verify",
        json={"identifier": "demo_real_admin", "password": "StrongAdminPass!9"},
        headers={"Origin": "http://localhost:5500"},
    )
    assert no_csrf.status_code == 403

    # Disallowed Origin -> 403
    bad_origin = client.post(
        "/auth/admin-verify",
        json={"identifier": "demo_real_admin", "password": "StrongAdminPass!9"},
        headers={"Origin": "http://evil.example", "X-CSRF-Token": headers["X-CSRF-Token"]},
    )
    assert bad_origin.status_code == 403

    # Rate limit after 5 failed attempts -> 6th returns 429 even with valid password
    for _ in range(auth_router.ADMIN_VERIFY_MAX_FAILURES):
        r = client.post(
            "/auth/admin-verify",
            json={"identifier": "demo_real_admin", "password": "WrongPassword!9"},
            headers=headers,
        )
        assert r.status_code == 401

    blocked = client.post(
        "/auth/admin-verify",
        json={"identifier": "demo_real_admin", "password": "StrongAdminPass!9"},
        headers=headers,
    )
    assert blocked.status_code == 429
    assert "retry-after" in blocked.headers


@pytest.mark.skip(reason="Replaced by the single-advisor frontend contract")
def test_frontend_demo_auto_analyst_and_admin_verification_modal_behavior():
    node = shutil.which("node")
    assert node is not None, "Node.js is required"

    harness = """
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');

const apiJs = fs.readFileSync(process.argv[2], 'utf8');
const authJs = fs.readFileSync(process.argv[3], 'utf8');
const usersJs = fs.readFileSync(process.argv[4], 'utf8');

function makeNode(tag) {
  const classes = new Set();
  const attrs = {};
  return {
    tagName: String(tag).toUpperCase(),
    id: '',
    textContent: '',
    value: '',
    type: '',
    placeholder: '',
    autocomplete: '',
    required: false,
    disabled: false,
    title: '',
    htmlFor: '',
    colSpan: 1,
    style: { cssText: '' },
    children: [],
    listeners: {},
    classList: {
      add: (...cs) => cs.forEach(c => classes.add(c)),
      remove: (...cs) => cs.forEach(c => classes.delete(c)),
      contains: (c) => classes.has(c),
    },
    set className(val) {
      classes.clear();
      String(val).split(/\\s+/).filter(Boolean).forEach(c => classes.add(c));
    },
    get className() { return Array.from(classes).join(' '); },
    setAttribute(k, v) { attrs[k] = String(v); },
    getAttribute(k) { return attrs[k]; },
    appendChild(c) { this.children.push(c); return c; },
    append(...items) { items.forEach(i => this.children.push(i)); },
    replaceChildren(...items) { this.children = items.slice(); },
    addEventListener(ev, fn) { (this.listeners[ev] = this.listeners[ev] || []).push(fn); },
    focus() {},
    reset() {},
    querySelector(sel) {
      if (sel === 'span:last-child') return this.children[this.children.length - 1] || makeNode('span');
      return null;
    },
  };
}

function walkIds(node, map) {
  if (!node || typeof node !== 'object') return;
  if (node.id) map[node.id] = node;
  if (Array.isArray(node.children)) node.children.forEach(ch => walkIds(ch, map));
}

function createHarness(mode) {
  const byId = {
    sidebarAvatar: makeNode('div'),
    sidebarName: makeNode('div'),
    sidebarRole: makeNode('div'),
    usersTable: makeNode('tbody'),
  };
  const footer = makeNode('div');
  footer.className = 'sidebar-footer';
  const adminNav = makeNode('a');
  adminNav.className = 'nav-link admin-only';
  const bodyNode = makeNode('body');
  const doc = {
    body: {
      appendChild(n) {
        bodyNode.appendChild(n);
        walkIds(n, byId);
        return n;
      }
    },
    getElementById(id) { return byId[id] || null; },
    createElement(tag) { return makeNode(tag); },
    querySelector(sel) { return sel === '.sidebar-footer' ? footer : null; },
    querySelectorAll(sel) {
      if (sel === '.admin-only') return [adminNav];
      if (sel === '.analyst-only') return [];
      return [];
    },
    addEventListener() {},
  };

  const calls = [];
  let cookieSession = false;
  let adminElevated = false;
  const fetchImpl = async (url, opts = {}) => {
    calls.push({ url, method: opts.method || 'GET', body: opts.body });
    if (url.endsWith('/auth/me')) {
      if (!cookieSession) return { ok: false, status: 401, json: async () => ({ detail: 'Unauthorized' }) };
      return {
        ok: true,
        status: 200,
        json: async () => ({
          user_id: 2,
          username: 'local_demo_analyst',
          full_name: 'Local Demo Analyst',
          email: 'local_demo_analyst@creditbank.example',
          role: 'analyst',
          is_active: true,
          local_demo_mode: mode === 'demo',
          admin_elevated: adminElevated,
          admin_user_id: adminElevated ? 1 : null,
          admin_elevation_username: adminElevated ? 'demo_real_admin' : null,
        }),
      };
    }
    if (url.endsWith('/auth/csrf')) {
      if (!cookieSession) return { ok: false, status: 401, json: async () => ({}) };
      return { ok: true, status: 200, json: async () => ({ csrf_token: 'csrf-tok-1' }) };
    }
    if (url.endsWith('/auth/demo-session')) {
      if (mode !== 'demo') return { ok: false, status: 403, json: async () => ({ detail: 'Disabled' }) };
      cookieSession = true;
      return {
        ok: true,
        status: 200,
        json: async () => ({
          user_id: 2,
          username: 'local_demo_analyst',
          full_name: 'Local Demo Analyst',
          role: 'analyst',
          csrf_token: 'csrf-tok-1',
          local_demo_mode: true,
          admin_elevated: false,
        }),
      };
    }
    if (url.endsWith('/auth/admin-verify')) {
      const parsed = JSON.parse(opts.body || '{}');
      if (parsed.identifier === 'demo_real_admin' && parsed.password === 'StrongAdminPass!9') {
        adminElevated = true;
        return {
          ok: true,
          status: 200,
          json: async () => ({ verified: true, admin_user_id: 1, admin_username: 'demo_real_admin', expires_in: 300 }),
        };
      }
      return { ok: false, status: 401, json: async () => ({ detail: 'Invalid administrator credentials' }) };
    }
    if (url.endsWith('/users')) {
      if (!adminElevated) return { ok: false, status: 403, json: async () => ({ detail: 'System Administrator access required' }) };
      return {
        ok: true,
        status: 200,
        json: async () => ([
          { id: 1, username: 'demo_real_admin', full_name: 'Real System Admin', email: 'real.admin@example.com', role: 'admin', is_active: true, created_at: '2026-01-01T00:00:00' },
        ]),
      };
    }
    return { ok: false, status: 404, json: async () => ({}) };
  };

  const sandbox = {
    window: {
      BASE_URL: 'http://localhost:8000',
      API_CONFIG_ERROR: null,
      location: { reload() {} },
    },
    document: doc,
    fetch: fetchImpl,
    URLSearchParams,
    JSON,
    console,
    setTimeout,
    clearTimeout,
    showToast: () => {},
    el: (tag, cls, text) => {
      const n = makeNode(tag);
      if (cls) n.className = cls;
      if (text !== undefined) n.textContent = text;
      return n;
    },
    fmtDate: (d) => String(d || ''),
  };
  vm.createContext(sandbox);
  vm.runInContext(apiJs + '\\n' + authJs + '\\n' + usersJs, sandbox);
  return { sandbox, byId, adminNav, calls };
}

(async () => {
  // 1. Demo mode auto-starts analyst session without login modal, keeps Users nav visible,
  // prompts admin verification modal before /users, and clears password immediately.
  const demo = createHarness('demo');
  await demo.sandbox.guardPage();
  demo.sandbox.applyRoleUI();
  assert(!demo.byId.authLoginModal || !demo.byId.authLoginModal.classList.contains('open'));
  assert.strictEqual(demo.sandbox.getUser().role, 'analyst');
  assert(!demo.adminNav.classList.contains('hidden'));
  assert(!demo.calls.some(c => c.url.endsWith('/users')));

  const verifyPromise = demo.sandbox.showAdminVerificationModal('Auth required');
  assert(demo.byId.adminVerifyModal.classList.contains('open'));
  demo.byId.adminVerifyIdentifier.value = 'demo_real_admin';
  demo.byId.adminVerifyPassword.value = 'StrongAdminPass!9';
  await demo.byId.adminVerifyForm.listeners.submit[0]({ preventDefault() {} });
  const verified = await verifyPromise;
  assert.strictEqual(verified, true);
  assert.strictEqual(demo.byId.adminVerifyPassword.value, '');
  assert.strictEqual(demo.sandbox.getUser().role, 'analyst');
  assert.strictEqual(demo.sandbox.getUser().admin_elevated, true);

  await demo.sandbox.loadUsers();
  assert(demo.calls.some(c => c.url.endsWith('/users')));

  // 2. Non-demo / production mode blocks demo-session and opens normal login modal.
  const prod = createHarness('prod');
  const guardPromise = prod.sandbox.guardPage();
  for (let i = 0; i < 20 && !prod.byId.authLoginModal; i++) {
    await new Promise(r => setTimeout(r, 10));
  }
  assert(prod.byId.authLoginModal && prod.byId.authLoginModal.classList.contains('open'));
  assert.strictEqual(typeof guardPromise.then, 'function');
})().catch(err => {
  console.error(err);
  process.exit(1);
});
"""

    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as hf:
        hf.write(harness)
        harness_path = hf.name

    try:
        proc = subprocess.run(
            [
                node,
                harness_path,
                str(PROJECT_ROOT / "frontend/js/api.js"),
                str(PROJECT_ROOT / "frontend/js/auth.js"),
                str(PROJECT_ROOT / "frontend/js/users.js"),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, f"Frontend harness failed:\nSTDOUT:{proc.stdout}\nSTDERR:{proc.stderr}"
    finally:
        Path(harness_path).unlink(missing_ok=True)
