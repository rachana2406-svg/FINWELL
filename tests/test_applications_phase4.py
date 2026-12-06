import os
import re
import sys
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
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

import main  # noqa: E402
from backend.auth.jwt_handler import hash_password  # noqa: E402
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
        advisor = User(
            username="phase4_advisor",
            full_name="Phase 4 Advisor",
            email="phase4@example.com",
            hashed_pw=hash_password("StrongAdvisor!1"),
            role="analyst",
            is_active=True,
            token_version=1,
        )
        db.add(advisor)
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
        data={"username": "phase4_advisor", "password": "StrongAdvisor!1"},
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Origin": "http://localhost:5500",
        },
    )
    assert res.status_code == 200
    body = res.json()
    assert "access_token" not in body
    return {"X-CSRF-Token": body["csrf_token"]}


def test_pagination_metadata_filtering_and_latest_prediction_single_query():
    db = TestingSessionLocal()
    try:
        apps = [
            Application(
                customer_ref=f"CUST-P4-{i:02d}",
                amt_credit=100000 + i * 1000,
                amt_income_total=200000,
                status="approved" if i % 2 == 0 else "pending",
                is_active=True,
                created_at=datetime(2026, 4, 1, 10, i, 0),
            )
            for i in range(1, 6)
        ]
        # Inactive application should not appear in listing or totals
        apps.append(
            Application(
                customer_ref="CUST-P4-DELETED",
                amt_credit=100000,
                amt_income_total=200000,
                status="pending",
                is_active=False,
            )
        )
        db.add_all(apps)
        db.flush()

        # Add two predictions to CUST-P4-05 (newest should win) and none to others
        app5 = apps[4]
        db.add_all([
            Prediction(
                application_id=app5.id,
                default_probability=0.05,
                threshold_used=0.11,
                prediction=0,
                result_text="Lower risk — below review threshold",
                predicted_at=datetime(2026, 4, 2, 9, 0, 0),
            ),
            Prediction(
                application_id=app5.id,
                default_probability=0.31,
                threshold_used=0.11,
                prediction=1,
                result_text="Elevated risk — flagged for human review",
                predicted_at=datetime(2026, 4, 2, 10, 0, 0),
            ),
        ])
        db.commit()
    finally:
        db.close()

    headers = _auth_header()

    # Count SQL statements executed during GET /applications to ensure no N+1 per row
    sql_statements = []

    def count_sql(conn, cursor, statement, parameters, context, executemany):
        sql_statements.append(statement)

    event.listen(TEST_ENGINE, "before_cursor_execute", count_sql)
    try:
        p1 = client.get("/applications?page=1&limit=3", headers=headers)
    finally:
        event.remove(TEST_ENGINE, "before_cursor_execute", count_sql)

    assert p1.status_code == 200
    body1 = p1.json()
    assert body1["total"] == 5
    assert body1["page"] == 1
    assert body1["page_size"] == 3
    assert len(body1["items"]) == 3
    # Auth query + count + list + single latest-prediction batch query (bounded, no N+1)
    assert len(sql_statements) <= 5

    # Newest app (CUST-P4-05) has latest_prediction=0.31; others have None
    assert body1["items"][0]["customer_ref"] == "CUST-P4-05"
    assert body1["items"][0]["latest_prediction"]["default_probability"] == 0.31
    assert body1["items"][0]["latest_prediction"]["prediction"] == 1
    assert body1["items"][1]["latest_prediction"] is None

    # Page 2 returns remaining 2 items
    p2 = client.get("/applications?page=2&limit=3", headers=headers).json()
    assert p2["total"] == 5
    assert p2["page"] == 2
    assert p2["page_size"] == 3
    assert len(p2["items"]) == 2

    # Out-of-range page returns empty items with accurate total
    p3 = client.get("/applications?page=3&limit=3", headers=headers).json()
    assert p3["total"] == 5
    assert p3["items"] == []

    # Status filter + search filter
    approved = client.get("/applications?status=approved", headers=headers).json()
    assert approved["total"] == 2
    assert all(a["status"] == "approved" for a in approved["items"])

    searched = client.get("/applications?search=P4-03", headers=headers).json()
    assert searched["total"] == 1
    assert searched["items"][0]["customer_ref"] == "CUST-P4-03"


def test_application_validation_and_invalid_status_filter():
    headers = _auth_header()

    # Invalid status query parameter rejected with 422
    assert client.get("/applications?status=bogus", headers=headers).status_code == 422

    # Empty, whitespace, and >50 char customer_ref rejected
    for bad_ref in ["", "   ", "X" * 51]:
        r = client.post("/applications", json={"customer_ref": bad_ref}, headers=headers)
        assert r.status_code == 422

    # Invalid status and out-of-range fields rejected
    bad_payloads = [
        {"customer_ref": "CUST-BAD-1", "status": "unknown_status"},
        {"customer_ref": "CUST-BAD-2", "ext_source_2": 1.5},
        {"customer_ref": "CUST-BAD-3", "amt_credit": -100},
        {"customer_ref": "CUST-BAD-4", "amt_income_total": 0},
        {"customer_ref": "CUST-BAD-5", "days_birth": 10},
        {"customer_ref": "CUST-BAD-6", "days_employed": 100},
        {"customer_ref": "CUST-BAD-7", "days_id_publish": 1},
        {"customer_ref": "CUST-BAD-8", "region_rating": 5},
        {"customer_ref": "CUST-BAD-9", "cnt_fam_members": 25},
        {"customer_ref": "CUST-BAD-10", "code_gender": "OTHER"},
        {"customer_ref": "CUST-BAD-11", "education_type": "PhD"},
        {"customer_ref": "CUST-BAD-12", "amt_credit": True},
    ]
    for bad in bad_payloads:
        assert client.post("/applications", json=bad, headers=headers).status_code == 422

    # Documented sentinel days_employed=365243 and code_gender=XNA accepted
    ok = client.post(
        "/applications",
        json={
            "customer_ref": "  CUST-SENTINEL  ",
            "days_employed": 365243,
            "code_gender": "XNA",
            "amt_credit": 45000,
        },
        headers=headers,
    )
    assert ok.status_code == 201
    assert ok.json()["customer_ref"] == "CUST-SENTINEL"


def test_update_distinguishes_omitted_from_explicit_null_and_audits_field_names_only():
    headers = _auth_header()
    created = client.post(
        "/applications",
        json={
            "customer_ref": "CUST-UPD-1",
            "amt_credit": 500000,
            "amt_annuity": 25000,
            "amt_income_total": 300000,
            "code_gender": "F",
            "status": "pending",
        },
        headers=headers,
    )
    assert created.status_code == 201
    app_id = created.json()["id"]

    # Explicit null clears nullable amt_annuity and code_gender; omitted amt_credit/amt_income_total stay intact
    upd = client.put(
        f"/applications/{app_id}",
        json={"amt_annuity": None, "code_gender": None, "status": "review", "status_reason": "manual_review"},
        headers=headers,
    )
    assert upd.status_code == 200
    body = upd.json()
    assert body["amt_annuity"] is None
    assert body["code_gender"] is None
    assert body["amt_credit"] == 500000
    assert body["amt_income_total"] == 300000
    assert body["status"] == "review"

    # Explicit null on required fields rejected
    assert client.put(f"/applications/{app_id}", json={"status": None}, headers=headers).status_code == 422
    assert client.put(f"/applications/{app_id}", json={"customer_ref": None}, headers=headers).status_code == 422

    # Audit log details only list changed field names and status_reason (no raw financial numbers)
    db = TestingSessionLocal()
    try:
        log_row = (
            db.query(AuditLog)
            .filter(AuditLog.entity == "applications", AuditLog.entity_id == app_id, AuditLog.action == "UPDATE")
            .first()
        )
        assert log_row is not None
        assert set(log_row.details.keys()) == {"changed_fields", "status_reason"}
        assert set(log_row.details["changed_fields"]) == {"amt_annuity", "code_gender", "status"}
        assert log_row.details["status_reason"] == "manual_review"
    finally:
        db.close()


def test_duplicate_reference_conflict_and_race_rollback(monkeypatch):
    headers = _auth_header()
    r1 = client.post("/applications", json={"customer_ref": "CUST-DUP-1", "amt_credit": 100000}, headers=headers)
    assert r1.status_code == 201

    # Standard duplicate pre-check returns 409
    r2 = client.post("/applications", json={"customer_ref": "CUST-DUP-1", "amt_credit": 200000}, headers=headers)
    assert r2.status_code == 409

    # Simulated simultaneous-request IntegrityError on commit rolls back cleanly with no orphan rows
    db = TestingSessionLocal()
    try:
        session_cls = type(db)
    finally:
        db.close()

    def raise_integrity(self):
        raise IntegrityError("INSERT", {}, Exception("UNIQUE constraint failed"))

    monkeypatch.setattr(session_cls, "commit", raise_integrity)
    r3 = client.post("/applications", json={"customer_ref": "CUST-RACE-1", "amt_credit": 250000}, headers=headers)
    assert r3.status_code == 409

    monkeypatch.undo()
    db = TestingSessionLocal()
    try:
        assert db.query(Application).filter(Application.customer_ref == "CUST-RACE-1").first() is None
        assert db.query(Application).count() == 1
        assert db.query(AuditLog).filter(AuditLog.entity == "applications", AuditLog.action == "CREATE").count() == 1
    finally:
        db.close()


def test_frontend_applications_callers_and_safety():
    apps_html = (PROJECT_ROOT / "frontend/index.html").read_text(encoding="utf-8")
    apps_legacy = (PROJECT_ROOT / "frontend/applications.html").read_text(encoding="utf-8")
    apps_js = (PROJECT_ROOT / "frontend/js/applications.js").read_text(encoding="utf-8")
    dash_js = (PROJECT_ROOT / "frontend/js/dashboard.js").read_text(encoding="utf-8")
    predict_js = (PROJECT_ROOT / "frontend/js/predict.js").read_text(encoding="utf-8")

    assert "index.html#/applications" in apps_legacy
    assert "data.items" in apps_js
    assert "data.total" in apps_js
    assert "latestRequestId" in apps_js
    assert "No prediction" in apps_js
    assert "latest_prediction" in apps_js
    assert "data.items" in dash_js
    assert "apps.items" in predict_js
    assert "statusReasonGroup" in apps_html
    assert "f_status_reason" in apps_html
    assert "syncStatusReasonVisibility" in apps_js
    assert "status_reason" in apps_js
    for code in ("manual_review", "additional_information", "data_correction", "policy_exception", "other"):
        assert code in apps_html

    forbidden = re.compile(r"innerHTML|insertAdjacentHTML|document\.write|onclick=|onchange=|onsubmit=", re.IGNORECASE)
    for rel, txt in [
        ("frontend/index.html", apps_html),
        ("frontend/applications.html", apps_legacy),
        ("frontend/js/applications.js", apps_js),
        ("frontend/js/dashboard.js", dash_js),
        ("frontend/js/predict.js", predict_js),
    ]:
        assert not forbidden.findall(txt), f"Unsafe DOM pattern in {rel}"


def test_create_and_update_do_not_refresh_or_read_after_commit(monkeypatch):
    headers = _auth_header()

    db = TestingSessionLocal()
    try:
        session_cls = type(db)
    finally:
        db.close()

    def forbid_refresh(self, instance, attribute_names=None, with_for_update=None):
        raise AssertionError("db.refresh must not be called after commit")

    monkeypatch.setattr(session_cls, "refresh", forbid_refresh)

    orig_commit = session_cls.commit
    committed_flag = {"done": False}
    queries_after_commit = []

    def spy_commit(self):
        res = orig_commit(self)
        committed_flag["done"] = True
        return res

    def after_commit_sql_guard(conn, cursor, statement, parameters, context, executemany):
        if committed_flag["done"]:
            queries_after_commit.append(statement)

    monkeypatch.setattr(session_cls, "commit", spy_commit)

    # 1. Create must not call refresh or read DB after commit
    event.listen(TEST_ENGINE, "before_cursor_execute", after_commit_sql_guard)
    try:
        create_res = client.post(
            "/applications",
            json={"customer_ref": "CUST-NOCOMMITREAD-1", "amt_credit": 120000, "status": "pending"},
            headers=headers,
        )
    finally:
        event.remove(TEST_ENGINE, "before_cursor_execute", after_commit_sql_guard)

    assert create_res.status_code == 201
    created = create_res.json()
    assert created["customer_ref"] == "CUST-NOCOMMITREAD-1"
    assert created["latest_prediction"] is None
    assert queries_after_commit == []
    app_id = created["id"]

    # Attach a prediction so update also exercises latest_prediction inside the transaction
    db = TestingSessionLocal()
    try:
        db.add(
            Prediction(
                application_id=app_id,
                default_probability=0.22,
                threshold_used=0.11,
                prediction=1,
                result_text="Elevated risk — flagged for human review",
            )
        )
        orig_commit(db)
    finally:
        db.close()

    # 2. Update must not call refresh or read DB after commit
    committed_flag["done"] = False
    queries_after_commit.clear()
    event.listen(TEST_ENGINE, "before_cursor_execute", after_commit_sql_guard)
    try:
        upd_res = client.put(
            f"/applications/{app_id}",
            json={"status": "review", "status_reason": "manual_review", "amt_credit": 150000},
            headers=headers,
        )
    finally:
        event.remove(TEST_ENGINE, "before_cursor_execute", after_commit_sql_guard)

    assert upd_res.status_code == 200
    updated = upd_res.json()
    assert updated["status"] == "review"
    assert updated["amt_credit"] == 150000
    assert updated["latest_prediction"]["default_probability"] == 0.22
    assert queries_after_commit == []


def test_pre_commit_failure_rolls_back_and_uncertain_commit_error_wording(monkeypatch):
    headers = _auth_header()

    db = TestingSessionLocal()
    try:
        session_cls = type(db)
    finally:
        db.close()

    # 1. Pre-commit failure during CREATE (AuditLog flush fails inside commit) rolls back Application
    orig_flush = session_cls.flush

    def fail_on_audit_flush(self, objects=None):
        if any(isinstance(obj, AuditLog) for obj in self.new):
            raise SQLAlchemyError("simulated pre-commit audit flush error")
        return orig_flush(self, objects)

    monkeypatch.setattr(session_cls, "flush", fail_on_audit_flush)
    r_pre_create = client.post(
        "/applications",
        json={"customer_ref": "CUST-ROLLBACK-1", "amt_credit": 100000},
        headers=headers,
    )
    assert r_pre_create.status_code == 500
    monkeypatch.undo()

    db = TestingSessionLocal()
    try:
        assert db.query(Application).filter(Application.customer_ref == "CUST-ROLLBACK-1").first() is None
        assert db.query(AuditLog).filter(AuditLog.entity == "applications").count() == 0
    finally:
        db.close()

    # Seed one valid application for update & delete tests
    ok = client.post(
        "/applications",
        json={"customer_ref": "CUST-UNCERTAIN-1", "amt_credit": 100000, "status": "pending"},
        headers=headers,
    )
    assert ok.status_code == 201
    app_id = ok.json()["id"]

    # 2. Pre-commit failure during UPDATE rolls back Application change
    monkeypatch.setattr(session_cls, "flush", fail_on_audit_flush)
    r_pre_upd = client.put(
        f"/applications/{app_id}",
        json={"status": "approved", "status_reason": "manual_review"},
        headers=headers,
    )
    assert r_pre_upd.status_code == 500
    monkeypatch.undo()

    db = TestingSessionLocal()
    try:
        refetched = db.query(Application).filter(Application.id == app_id).first()
        assert refetched.status == "pending"
    finally:
        db.close()

    # 3. Uncertain commit errors on CREATE, UPDATE, and DELETE warn to check record before retrying
    def fail_commit(self):
        raise SQLAlchemyError("simulated commit outcome unknown")

    monkeypatch.setattr(session_cls, "commit", fail_commit)

    r_c = client.post("/applications", json={"customer_ref": "CUST-UNCERTAIN-2"}, headers=headers)
    assert r_c.status_code == 500
    assert "could not confirm" in r_c.json()["detail"].lower()
    assert "before retrying" in r_c.json()["detail"].lower()

    r_u = client.put(f"/applications/{app_id}", json={"status": "review", "status_reason": "manual_review"}, headers=headers)
    assert r_u.status_code == 500
    assert "could not confirm" in r_u.json()["detail"].lower()
    assert "before retrying" in r_u.json()["detail"].lower()

    r_d = client.delete(f"/applications/{app_id}", headers=headers)
    assert r_d.status_code == 500
    assert "could not confirm" in r_d.json()["detail"].lower()
    assert "before retrying" in r_d.json()["detail"].lower()


def test_status_change_reason_required_validated_and_audited():
    headers = _auth_header()
    created = client.post(
        "/applications",
        json={
            "customer_ref": "CUST-REASON-01",
            "amt_credit": 750000,
            "amt_income_total": 420000,
            "status": "pending",
        },
        headers=headers,
    )
    assert created.status_code == 201
    app_id = created.json()["id"]

    # 1. Status change without a reason is rejected (422) and changes neither application nor audit log
    missing_reason = client.put(
        f"/applications/{app_id}",
        json={"status": "approved"},
        headers=headers,
    )
    assert missing_reason.status_code == 422

    null_reason = client.put(
        f"/applications/{app_id}",
        json={"status": "approved", "status_reason": None},
        headers=headers,
    )
    assert null_reason.status_code == 422

    # 2. Invalid reason codes (unknown string, empty string, free-text) rejected (422)
    for bad_reason in ("", "bogus_code", "Customer seemed nice in person"):
        bad_res = client.put(
            f"/applications/{app_id}",
            json={"status": "approved", "status_reason": bad_reason},
            headers=headers,
        )
        assert bad_res.status_code == 422

    db = TestingSessionLocal()
    try:
        app_row = db.query(Application).filter(Application.id == app_id).first()
        assert app_row.status == "pending"
        assert (
            db.query(AuditLog)
            .filter(AuditLog.entity == "applications", AuditLog.entity_id == app_id, AuditLog.action == "UPDATE")
            .count()
            == 0
        )
    finally:
        db.close()

    # 3. Unrelated application edit (omitting status OR keeping same status) does NOT require reason
    non_status_edit = client.put(
        f"/applications/{app_id}",
        json={"amt_credit": 800000, "status": "pending"},
        headers=headers,
    )
    assert non_status_edit.status_code == 200
    assert non_status_edit.json()["amt_credit"] == 800000
    assert non_status_edit.json()["status"] == "pending"

    db = TestingSessionLocal()
    try:
        first_upd_log = (
            db.query(AuditLog)
            .filter(AuditLog.entity == "applications", AuditLog.entity_id == app_id, AuditLog.action == "UPDATE")
            .one()
        )
        assert first_upd_log.details == {"changed_fields": ["amt_credit"]}
    finally:
        db.close()

    # 4. Status change with valid reason succeeds and audits reason, actor, timestamp, and changed_fields
    valid_change = client.put(
        f"/applications/{app_id}",
        json={"status": "approved", "status_reason": "policy_exception"},
        headers=headers,
    )
    assert valid_change.status_code == 200
    assert valid_change.json()["status"] == "approved"
    assert "status_reason" not in valid_change.json()

    db = TestingSessionLocal()
    try:
        logs = (
            db.query(AuditLog)
            .filter(AuditLog.entity == "applications", AuditLog.entity_id == app_id, AuditLog.action == "UPDATE")
            .order_by(AuditLog.id.asc())
            .all()
        )
        assert len(logs) == 2
        status_log = logs[1]
        assert status_log.user_id is not None
        assert status_log.timestamp is not None
        assert status_log.details == {
            "changed_fields": ["status"],
            "status_reason": "policy_exception",
        }
        serialized = str(status_log.details)
        assert "750000" not in serialized
        assert "800000" not in serialized
        assert "420000" not in serialized
        assert "CUST-REASON-01" not in serialized
    finally:
        db.close()
