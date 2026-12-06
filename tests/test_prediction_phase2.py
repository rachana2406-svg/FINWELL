import math
import os
import re
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.exc import SQLAlchemyError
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
    prev_override = main.app.dependency_overrides.get(database.get_db)
    main.app.dependency_overrides[database.get_db] = override_get_db
    database.Base.metadata.drop_all(bind=TEST_ENGINE)
    database.Base.metadata.create_all(bind=TEST_ENGINE)
    db = TestingSessionLocal()
    try:
        advisor = User(
            username="phase2_advisor",
            full_name="Phase 2 Advisor",
            email="phase2@example.com",
            hashed_pw=hash_password("StrongAdvisor!1"),
            role="analyst",
            is_active=True,
            token_version=1,
        )
        db.add(advisor)
        db.flush()
        active_app = Application(
            customer_ref="CUST-10",
            amt_credit=500000,
            amt_income_total=300000,
            ext_source_2=0.55,
            is_active=True,
            created_by=advisor.id,
        )
        inactive_app = Application(
            customer_ref="CUST-INACTIVE",
            amt_credit=400000,
            amt_income_total=250000,
            ext_source_2=0.50,
            is_active=False,
            created_by=advisor.id,
        )
        db.add_all([active_app, inactive_app])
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
        data={"username": "phase2_advisor", "password": "StrongAdvisor!1"},
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Origin": "http://localhost:5500",
        },
    )
    assert res.status_code == 200
    body = res.json()
    assert "access_token" not in body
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


def _prediction_count() -> int:
    db = TestingSessionLocal()
    try:
        return db.query(Prediction).count()
    finally:
        db.close()


@pytest.fixture
def deterministic_model_runtime():
    if main._is_model_available():
        yield
        return

    class DeterministicFakeModel:
        def predict_proba(self, data):
            ext2 = float(data["EXT_SOURCE_2"].iloc[0])
            prob = 0.25 if ext2 < 0.3 else 0.05
            return [[1.0 - prob, prob]]

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(main.sklearn, "__version__", REQUIRED_SKLEARN_VERSION)
        mp.setattr(main, "model", DeterministicFakeModel())
        mp.setattr(main, "MODEL_SHA256", FROZEN_MODEL_SHA256)
        mp.setattr(main, "MODEL_INTEGRITY_VERIFIED", True)
        mp.setattr(main, "MODEL_SKLEARN_VERSION_VERIFIED", True)
        yield


def test_threshold_preserved_and_cost_is_null(deterministic_model_runtime):
    assert main.THRESHOLD == 0.11
    headers = _auth_header()

    res = client.post("/predict", json=_valid_payload(), headers=headers)
    assert res.status_code == 200
    body = res.json()
    assert body["threshold"] == 0.11
    assert body["model_sha256"] == main.MODEL_SHA256
    assert body["model_sha256"] == "f8a456c3e17106f3bf738151af92f6c43e3b7a6d7108e1ccb25699b4f5e2ad58"
    assert 0.0 <= body["default_probability"] <= 1.0
    assert body["prediction"] in (0, 1)
    assert body["estimated_cost"] is None
    assert "human review" in body["result"].lower() or "review threshold" in body["result"].lower()

    assert body["application_id"] is not None
    assert isinstance(body["customer_ref"], str) and body["customer_ref"].startswith("CUS-")

    db = TestingSessionLocal()
    try:
        row = db.query(Prediction).filter(Prediction.id == body["prediction_id"]).first()
        assert row is not None
        assert row.cost_at_threshold is None
        assert row.threshold_used == 0.11
        assert row.application_id == body["application_id"]
        created_app = db.query(Application).filter(Application.id == body["application_id"]).first()
        assert created_app is not None
        assert created_app.customer_ref == body["customer_ref"]
        assert created_app.status == "pending"
    finally:
        db.close()


def test_optional_features_allowed_and_sentinel_days_employed_accepted(deterministic_model_runtime):
    headers = _auth_header()
    minimal_payload = {
        "EXT_SOURCE_2": 0.45,
        "AMT_CREDIT": 300000,
        "AMT_INCOME_TOTAL": 180000,
    }
    res = client.post("/predict", json=minimal_payload, headers=headers)
    assert res.status_code == 200

    sentinel_payload = _valid_payload(DAYS_EMPLOYED=365243, CODE_GENDER="XNA")
    res_sent = client.post("/predict", json=sentinel_payload, headers=headers)
    assert res_sent.status_code == 200


@pytest.mark.parametrize("missing_key", ["EXT_SOURCE_2", "AMT_CREDIT", "AMT_INCOME_TOTAL"])
def test_missing_required_features_rejected_without_db_write(missing_key):
    headers = _auth_header()
    payload = _valid_payload()
    payload.pop(missing_key)
    res = client.post("/predict", json=payload, headers=headers)
    assert res.status_code == 422
    assert _prediction_count() == 0


@pytest.mark.parametrize(
    "bad_fields",
    [
        {"EXT_SOURCE_2": -0.01},
        {"EXT_SOURCE_2": 1.01},
        {"EXT_SOURCE_3": -0.1},
        {"EXT_SOURCE_3": 1.5},
        {"AMT_CREDIT": 0},
        {"AMT_CREDIT": -50000},
        {"AMT_ANNUITY": 0},
        {"AMT_ANNUITY": -100},
        {"AMT_INCOME_TOTAL": 0},
        {"AMT_INCOME_TOTAL": -10},
        {"DAYS_BIRTH": 0},
        {"DAYS_BIRTH": 100},
        {"DAYS_EMPLOYED": 1},
        {"DAYS_EMPLOYED": 500},
        {"DAYS_ID_PUBLISH": 1},
        {"REGION_RATING_CLIENT": 0},
        {"REGION_RATING_CLIENT": 4},
        {"CNT_FAM_MEMBERS": 0},
        {"CNT_FAM_MEMBERS": 21},
        {"CNT_FAM_MEMBERS": 2.5},
        {"CODE_GENDER": "INVALID"},
        {"CODE_GENDER": ""},
        {"NAME_EDUCATION_TYPE": "Doctorate"},
        {"AMT_CREDIT": True},
        {"application_id": 0},
    ],
)
def test_invalid_inputs_rejected_before_inference_or_db_write(bad_fields):
    headers = _auth_header()
    res = client.post("/predict", json=_valid_payload(**bad_fields), headers=headers)
    assert res.status_code == 422
    assert _prediction_count() == 0


def test_non_finite_float_rejected():
    with pytest.raises(ValueError):
        main.CustomerData(**_valid_payload(EXT_SOURCE_2=math.nan))
    with pytest.raises(ValueError):
        main.CustomerData(**_valid_payload(AMT_CREDIT=math.inf))


def test_direct_path_rejects_booleans_and_non_finite_http_before_inference_and_db(monkeypatch):
    headers = _auth_header()

    class ForbidInferenceModel:
        def predict_proba(self, _data):
            raise AssertionError("predict_proba must not be called for invalid inputs")

    monkeypatch.setattr(main, "model", ForbidInferenceModel())

    # Booleans on numeric fields
    for bool_patch in (
        {"EXT_SOURCE_2": True},
        {"AMT_CREDIT": False},
        {"REGION_RATING_CLIENT": True},
        {"CNT_FAM_MEMBERS": False},
        {"DAYS_EMPLOYED": True},
        {"application_id": True},
    ):
        res = client.post("/predict", json=_valid_payload(**bool_patch), headers=headers)
        assert res.status_code == 422
        assert _prediction_count() == 0

    # Non-finite floats in raw HTTP JSON body
    for raw_json in (
        '{"EXT_SOURCE_2": NaN, "AMT_CREDIT": 500000, "AMT_INCOME_TOTAL": 300000}',
        '{"EXT_SOURCE_2": 0.5, "AMT_CREDIT": Infinity, "AMT_INCOME_TOTAL": 300000}',
        '{"EXT_SOURCE_2": 0.5, "AMT_CREDIT": 500000, "AMT_INCOME_TOTAL": -Infinity}',
    ):
        res = client.post(
            "/predict",
            content=raw_json,
            headers={**headers, "Content-Type": "application/json"},
        )
        assert res.status_code == 422
        assert _prediction_count() == 0

    # No AuditLog rows created
    db = TestingSessionLocal()
    try:
        assert db.query(AuditLog).filter(AuditLog.entity == "predictions").count() == 0
    finally:
        db.close()


def test_linked_application_path_validates_stored_and_resolved_features(monkeypatch, deterministic_model_runtime):
    headers = _auth_header()

    # 1. Linked application with valid documented values including sentinel 365243 succeeds with {"application_id": id}
    db = TestingSessionLocal()
    try:
        advisor_id = db.query(User).filter(User.username == "phase2_advisor").first().id
        sentinel_app = Application(
            customer_ref="CUST-LINKED-SENTINEL",
            ext_source_2=0.55,
            amt_credit=500000,
            amt_income_total=300000,
            days_employed=365243,
            code_gender="XNA",
            is_active=True,
            created_by=advisor_id,
        )
        incomplete_app = Application(
            customer_ref="CUST-LINKED-INCOMPLETE",
            amt_credit=500000,
            amt_income_total=300000,
            ext_source_2=None,
            is_active=True,
            created_by=advisor_id,
        )
        db.add_all([sentinel_app, incomplete_app])
        db.commit()
        sentinel_app_id = sentinel_app.id
        incomplete_app_id = incomplete_app.id
    finally:
        db.close()

    ok_linked = client.post("/predict", json={"application_id": sentinel_app_id}, headers=headers)
    assert ok_linked.status_code == 200
    assert ok_linked.json()["application_id"] == sentinel_app_id
    assert ok_linked.json()["threshold"] == 0.11

    # 2. Explicit null on required field cannot bypass validation via linked application fallback
    before_preds = _prediction_count()
    null_override = client.post(
        "/predict",
        json={"EXT_SOURCE_2": None, "AMT_CREDIT": 500000, "AMT_INCOME_TOTAL": 300000, "application_id": sentinel_app_id},
        headers=headers,
    )
    assert null_override.status_code == 422
    assert _prediction_count() == before_preds

    # 3. Linked application missing required prediction fields fails with 422 before inference/DB write
    class ForbidInferenceModel:
        def predict_proba(self, _data):
            raise AssertionError("predict_proba must not be called when linked validation fails")

    monkeypatch.setattr(main, "model", ForbidInferenceModel())

    missing_req = client.post("/predict", json={"application_id": incomplete_app_id}, headers=headers)
    assert missing_req.status_code == 422
    assert _prediction_count() == before_preds

    # 4. Linked applications with invalid stored DB values fail with 422 before inference/DB write
    bad_db_cases = [
        {"ext_source_2": 1.5},
        {"ext_source_3": -0.2},
        {"amt_credit": 0},
        {"amt_income_total": -100},
        {"days_birth": 10},
        {"days_employed": 500},
        {"days_id_publish": 1},
        {"region_rating": 4},
        {"cnt_fam_members": 21},
        {"code_gender": "INVALID"},
        {"education_type": "Unknown"},
    ]
    for idx, bad_kwargs in enumerate(bad_db_cases):
        db = TestingSessionLocal()
        try:
            bad_app = Application(
                customer_ref=f"CUST-BAD-DB-{idx}",
                ext_source_2=0.55,
                amt_credit=500000,
                amt_income_total=300000,
                is_active=True,
                created_by=advisor_id,
            )
            for k, v in bad_kwargs.items():
                setattr(bad_app, k, v)
            db.add(bad_app)
            db.commit()
            bad_id = bad_app.id
        finally:
            db.close()

        r1 = client.post("/predict", json={"application_id": bad_id}, headers=headers)
        assert r1.status_code == 422, f"Expected 422 for DB-only bad_kwargs={bad_kwargs}, got {r1.status_code}"
        r2 = client.post("/predict", json=_valid_payload(application_id=bad_id), headers=headers)
        assert r2.status_code == 422, f"Expected 422 for payload+bad DB bad_kwargs={bad_kwargs}, got {r2.status_code}"

    # SQLite stores IEEE NaN as NULL, so verify non-finite ORM values directly as well
    with pytest.raises(ValueError):
        main.ApplicationFeatureSnapshot.model_validate(
            Application(
                customer_ref="CUST-NAN-ORM",
                ext_source_2=float("nan"),
                amt_credit=500000,
                amt_income_total=300000,
                is_active=True,
            )
        )

    assert _prediction_count() == before_preds
    db = TestingSessionLocal()
    try:
        assert db.query(AuditLog).filter(AuditLog.entity == "predictions").count() == 1
    finally:
        db.close()


def test_application_linking_exact_active_rejected_if_missing_or_inactive(deterministic_model_runtime):
    headers = _auth_header()

    # Exact lookup on /applications?customer_ref=... must not match substring "CUST-1" -> "CUST-10"
    partial = client.get("/applications?customer_ref=CUST-1", headers=headers)
    assert partial.status_code == 200
    assert partial.json()["items"] == []
    assert partial.json()["total"] == 0

    exact = client.get("/applications?customer_ref=CUST-10", headers=headers)
    assert exact.status_code == 200
    assert exact.json()["total"] == 1
    assert len(exact.json()["items"]) == 1
    active_id = exact.json()["items"][0]["id"]

    # Valid active application_id links cleanly
    ok = client.post("/predict", json=_valid_payload(application_id=active_id), headers=headers)
    assert ok.status_code == 200
    assert ok.json()["application_id"] == active_id

    # Missing application_id rejected cleanly with 404 and no prediction created
    before = _prediction_count()
    missing = client.post("/predict", json=_valid_payload(application_id=99999), headers=headers)
    assert missing.status_code == 404
    assert _prediction_count() == before

    # Inactive application_id rejected cleanly with 404 and no prediction created
    db = TestingSessionLocal()
    try:
        inactive_id = db.query(Application).filter(Application.customer_ref == "CUST-INACTIVE").first().id
    finally:
        db.close()
    inactive = client.post("/predict", json=_valid_payload(application_id=inactive_id), headers=headers)
    assert inactive.status_code == 404
    assert _prediction_count() == before


def test_persistence_failure_rolls_back_and_returns_controlled_error(monkeypatch, deterministic_model_runtime):
    headers = _auth_header()

    db = TestingSessionLocal()
    try:
        session_cls = type(db)
    finally:
        db.close()

    # 1. Failure during commit
    def fail_commit(self):
        raise SQLAlchemyError("simulated commit failure")

    monkeypatch.setattr(session_cls, "commit", fail_commit)
    res = client.post("/predict", json=_valid_payload(), headers=headers)
    assert res.status_code == 500
    detail = res.json()["detail"].lower()
    assert "could not confirm" in detail
    assert "check existing prediction records" in detail
    assert "no prediction was recorded" not in detail

    monkeypatch.undo()
    db = TestingSessionLocal()
    try:
        assert db.query(Prediction).count() == 0
        assert db.query(AuditLog).filter(AuditLog.entity == "predictions").count() == 0
    finally:
        db.close()

    # 2. Failure before commit (during AuditLog flush inside commit)
    orig_flush = session_cls.flush
    flush_calls = {"count": 0}

    def fail_on_audit_flush(self, objects=None):
        flush_calls["count"] += 1
        if any(isinstance(obj, AuditLog) for obj in self.new):
            raise SQLAlchemyError("simulated audit_log flush failure")
        return orig_flush(self, objects)

    monkeypatch.setattr(session_cls, "flush", fail_on_audit_flush)
    res2 = client.post("/predict", json=_valid_payload(), headers=headers)
    assert res2.status_code == 500
    assert flush_calls["count"] >= 2

    monkeypatch.undo()
    db = TestingSessionLocal()
    try:
        assert db.query(Prediction).count() == 0
        assert db.query(AuditLog).filter(AuditLog.entity == "predictions").count() == 0
    finally:
        db.close()


def test_predict_uses_pre_commit_id_without_post_commit_refresh_or_read(monkeypatch, deterministic_model_runtime):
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
    committed_ids = []
    queries_after_commit = []
    committed_flag = {"done": False}

    def spy_commit(self):
        # Record the flushed Prediction ID present before commit expires ORM attributes
        for obj in list(self.identity_map.values()):
            if isinstance(obj, Prediction):
                committed_ids.append(int(obj.id))
        result = orig_commit(self)
        committed_flag["done"] = True
        return result

    from sqlalchemy import event

    def after_commit_sql_guard(conn, cursor, statement, parameters, context, executemany):
        if committed_flag["done"]:
            queries_after_commit.append(statement)

    monkeypatch.setattr(session_cls, "commit", spy_commit)
    event.listen(TEST_ENGINE, "before_cursor_execute", after_commit_sql_guard)
    try:
        res = client.post("/predict", json=_valid_payload(), headers=headers)
    finally:
        event.remove(TEST_ENGINE, "before_cursor_execute", after_commit_sql_guard)

    assert res.status_code == 200
    assert len(committed_ids) == 1
    assert res.json()["prediction_id"] == committed_ids[0]
    assert queries_after_commit == []


def test_predict_does_not_change_application_status(deterministic_model_runtime):
    headers = _auth_header()

    db = TestingSessionLocal()
    try:
        app_row = db.query(Application).filter(Application.id == 1).first()
        assert app_row is not None
        assert app_row.status == "pending"
    finally:
        db.close()

    # Run both elevated-risk and lower-risk predictions linked to Application #1
    for ext_source_2 in (0.05, 0.95):
        res = client.post(
            "/predict",
            json=_valid_payload(EXT_SOURCE_2=ext_source_2, application_id=1),
            headers=headers,
        )
        assert res.status_code == 200
        assert res.json()["application_id"] == 1

    db = TestingSessionLocal()
    try:
        app_after = db.query(Application).filter(Application.id == 1).first()
        assert app_after.status == "pending"
        assert db.query(Prediction).filter(Prediction.application_id == 1).count() == 2
        app_audits = db.query(AuditLog).filter(AuditLog.entity == "applications").count()
        pred_audits = (
            db.query(AuditLog)
            .filter(AuditLog.entity == "predictions", AuditLog.action == "CREATE")
            .count()
        )
        assert app_audits == 0
        assert pred_audits == 2
    finally:
        db.close()


def test_prediction_audit_records_model_sha256_and_threshold_without_inputs(monkeypatch, deterministic_model_runtime):
    expected_sha256 = "f8a456c3e17106f3bf738151af92f6c43e3b7a6d7108e1ccb25699b4f5e2ad58"
    freeze_doc = (PROJECT_ROOT / "MODEL_FREEZE.md").read_text(encoding="utf-8")
    assert expected_sha256 in freeze_doc
    assert main.MODEL_SHA256 == expected_sha256
    assert main.THRESHOLD == 0.11

    def forbid_rehash(_path):
        raise AssertionError("Model SHA-256 must be computed once at startup, not per prediction request")

    monkeypatch.setattr(main, "_compute_file_sha256", forbid_rehash)

    headers = _auth_header()
    res = client.post(
        "/predict",
        json=_valid_payload(
            EXT_SOURCE_2=0.55,
            AMT_CREDIT=654321,
            AMT_INCOME_TOTAL=345678,
            DAYS_BIRTH=-12345,
            application_id=1,
        ),
        headers=headers,
    )
    assert res.status_code == 200
    pred_id = res.json()["prediction_id"]

    db = TestingSessionLocal()
    try:
        log_row = (
            db.query(AuditLog)
            .filter(
                AuditLog.entity == "predictions",
                AuditLog.entity_id == pred_id,
                AuditLog.action == "CREATE",
            )
            .one()
        )
        assert set(log_row.details.keys()) == {
            "application_id",
            "prediction",
            "model_sha256",
            "threshold_used",
        }
        assert log_row.details["application_id"] == 1
        assert log_row.details["prediction"] == res.json()["prediction"]
        assert log_row.details["model_sha256"] == expected_sha256
        assert log_row.details["threshold_used"] == 0.11

        serialized = str(log_row.details)
        for forbidden_val in (
            "CUST-10",
            "654321",
            "345678",
            "0.55",
            "-12345",
            "EXT_SOURCE_2",
            "AMT_CREDIT",
            "AMT_INCOME_TOTAL",
            "password",
            "token",
        ):
            assert forbidden_val not in serialized
    finally:
        db.close()


def test_frontend_predict_safety_and_contract():
    html = (PROJECT_ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
    js = (PROJECT_ROOT / "frontend" / "js" / "predict.js").read_text(encoding="utf-8")
    api_js = (PROJECT_ROOT / "frontend" / "js" / "api.js").read_text(encoding="utf-8")

    assert "0.11" not in html
    assert "0.11" not in js
    assert "Model recommendation (advisory)" in html
    assert "does not set, approve, reject, or change the application's final status" in html
    assert "/applications?search=" not in js
    assert "customer_ref=" in js
    assert "Unavailable until actual outcome is known" in js
    assert "Array.isArray(data.detail)" in api_js

    forbidden = re.compile(
        r"innerHTML|insertAdjacentHTML|document\.write|onclick=|onchange=|onsubmit=",
        re.IGNORECASE,
    )
    assert not forbidden.findall(html)
    assert not forbidden.findall(js)

    frozen_sha = "f8a456c3e17106f3bf738151af92f6c43e3b7a6d7108e1ccb25699b4f5e2ad58"
    assert frozen_sha not in html
    assert frozen_sha not in js
    for elem_id in (
        "modelProvenanceCard",
        "rProvenanceThreshold",
        "rModelFingerprint",
        "rProvenanceDetails",
        "rModelShaFull",
    ):
        assert elem_id in html
    assert "Model provenance" in html


def test_frontend_predict_renders_response_provenance_and_clears_on_failure(deterministic_model_runtime):
    import json
    import shutil
    import subprocess
    import tempfile

    node = shutil.which("node")
    assert node is not None, "Node.js is required"

    headers = _auth_header()
    live_res = client.post("/predict", json=_valid_payload(), headers=headers)
    assert live_res.status_code == 200
    live_body = live_res.json()
    assert live_body["model_sha256"] == "f8a456c3e17106f3bf738151af92f6c43e3b7a6d7108e1ccb25699b4f5e2ad58"
    assert live_body["threshold"] == 0.11

    harness = """
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');

const livePayload = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const jsCode = fs.readFileSync(process.argv[3], 'utf8');

function makeNode(tag) {
  const classes = new Set();
  return {
    tagName: String(tag).toUpperCase(),
    textContent: '',
    value: '',
    disabled: false,
    open: false,
    style: {},
    children: [],
    listeners: {},
    classList: {
      add: (c) => classes.add(c),
      remove: (c) => classes.delete(c),
      toggle: (c, force) => {
        if (force === undefined) {
          if (classes.has(c)) classes.delete(c); else classes.add(c);
        } else if (force) classes.add(c); else classes.delete(c);
      },
      contains: (c) => classes.has(c),
    },
    set className(val) {
      classes.clear();
      String(val).split(/\\s+/).filter(Boolean).forEach(c => classes.add(c));
    },
    get className() { return Array.from(classes).join(' '); },
    appendChild(c) { this.children.push(c); return c; },
    replaceChildren(...items) { this.children = items.slice(); },
    addEventListener(ev, fn) { (this.listeners[ev] = this.listeners[ev] || []).push(fn); },
    reset() {},
  };
}

const byId = {};
[
  'predictForm', 'clearFormBtn', 'p_app_ref', 'p_ext2', 'p_ext3', 'p_credit',
  'p_annuity', 'p_income', 'p_fam', 'p_birth', 'p_employed', 'p_id_pub',
  'p_region', 'p_gender', 'p_education', 'predictBtn', 'predictSpinner',
  'predictBtnText', 'predictAlert', 'predictAlertMsg', 'appLinkHint',
  'gaugeValue', 'gaugeRing', 'gaugeStatus', 'resultCard', 'resultTitle',
  'rProb', 'rThreshold', 'rDecision', 'rCost', 'rId', 'rCustomerRef',
  'modelProvenanceCard', 'rProvenanceThreshold', 'rModelFingerprint',
  'rProvenanceDetails', 'rModelShaFull'
].forEach(id => { byId[id] = makeNode('div'); });
byId.resultCard.classList.add('hidden');
byId.modelProvenanceCard.classList.add('hidden');
byId.predictAlert.classList.add('hidden');

let nextApiHandler = async () => livePayload;
const sandbox = {
  apiFetch: async (path, opts) => nextApiHandler(path, opts),
  showToast: () => {},
  fmtCurrency: (v) => String(v),
  document: {
    getElementById: (id) => byId[id] || null,
    createElement: (tag) => makeNode(tag),
  },
  window: { location: { search: '' } },
  URLSearchParams,
  Number,
  Math,
  String,
  encodeURIComponent,
  setInterval: () => 1,
  clearInterval: () => {},
  console,
};

vm.createContext(sandbox);
vm.runInContext(jsCode, sandbox);
sandbox.initPredict();

(async () => {
  byId.p_ext2.value = '0.55';
  byId.p_credit.value = '500000';
  byId.p_income.value = '300000';

  // 1. Live response provenance rendering
  await sandbox.handlePredict({ preventDefault: () => {} });
  assert(!byId.resultCard.classList.contains('hidden'));
  assert(!byId.modelProvenanceCard.classList.contains('hidden'));
  assert.strictEqual(byId.rProvenanceThreshold.textContent, '0.11 (applied by API)');
  assert.strictEqual(byId.rModelFingerprint.textContent, 'f8a456c3e171…');
  assert.strictEqual(byId.rModelShaFull.textContent, livePayload.model_sha256);
  assert.strictEqual(byId.rCustomerRef.textContent, livePayload.customer_ref);
  assert.strictEqual(byId.rProvenanceDetails.open, false);

  // 2. Non-hardcoded check with synthetic response metadata
  const altSha = '0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef';
  nextApiHandler = async () => ({
    ...livePayload,
    threshold: 0.27,
    model_sha256: altSha,
  });
  await sandbox.handlePredict({ preventDefault: () => {} });
  assert.strictEqual(byId.rProvenanceThreshold.textContent, '0.27 (applied by API)');
  assert.strictEqual(byId.rModelFingerprint.textContent, '0123456789ab…');
  assert.strictEqual(byId.rModelShaFull.textContent, altSha);

  // 3. Failed prediction clears stale provenance immediately
  nextApiHandler = async () => ({ error: 'Prediction service is currently unavailable.' });
  await sandbox.handlePredict({ preventDefault: () => {} });
  assert(byId.resultCard.classList.contains('hidden'));
  assert(byId.modelProvenanceCard.classList.contains('hidden'));
  assert.strictEqual(byId.rProvenanceThreshold.textContent, '—');
  assert.strictEqual(byId.rModelFingerprint.textContent, '—');
  assert.strictEqual(byId.rModelShaFull.textContent, '—');
  assert.strictEqual(byId.rCustomerRef.textContent, '—');

  // 4. Re-populate then fail app-ref lookup: stale provenance also cleared
  nextApiHandler = async () => livePayload;
  await sandbox.handlePredict({ preventDefault: () => {} });
  assert(!byId.modelProvenanceCard.classList.contains('hidden'));

  byId.p_app_ref.value = 'NONEXISTENT-REF';
  nextApiHandler = async () => ({ items: [] });
  await sandbox.handlePredict({ preventDefault: () => {} });
  assert(byId.modelProvenanceCard.classList.contains('hidden'));
  assert.strictEqual(byId.rModelFingerprint.textContent, '—');
  assert.strictEqual(byId.rModelShaFull.textContent, '—');
  assert.strictEqual(byId.rCustomerRef.textContent, '—');
})().catch(err => {
  console.error(err);
  process.exit(1);
});
"""

    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as pf:
        json.dump(live_body, pf)
        payload_path = pf.name
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as hf:
        hf.write(harness)
        harness_path = hf.name

    try:
        proc = subprocess.run(
            [node, harness_path, payload_path, str(PROJECT_ROOT / "frontend/js/predict.js")],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, f"Predict frontend harness failed:\nSTDOUT:{proc.stdout}\nSTDERR:{proc.stderr}"
    finally:
        Path(payload_path).unlink(missing_ok=True)
        Path(harness_path).unlink(missing_ok=True)

