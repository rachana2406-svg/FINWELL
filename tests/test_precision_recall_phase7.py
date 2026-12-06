import csv
import os
import re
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

import main  # noqa: E402
from backend.auth.jwt_handler import hash_password  # noqa: E402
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
            username="phase7_advisor",
            full_name="Phase 7 Advisor",
            email="phase7@example.com",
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
        data={"username": "phase7_advisor", "password": "StrongAdvisor!1"},
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Origin": "http://localhost:5500",
        },
    )
    assert res.status_code == 200
    body = res.json()
    assert "access_token" not in body
    return {"X-CSRF-Token": body["csrf_token"]}


def test_precision_recall_endpoint_requires_auth_and_matches_csv_exactly():
    unauth = client.get("/analytics/precision-recall")
    assert unauth.status_code == 401

    headers = _auth_header()
    res = client.get("/analytics/precision-recall", headers=headers)
    assert res.status_code == 200
    body = res.json()

    assert body["is_offline_validation"] is True
    assert body["describes_app_model"] is False
    assert body["app_model_threshold"] == 0.11
    assert body["independent_test_result"] is False
    assert body["units"] == "dimensionless proportion (0.0 to 1.0)"
    assert set(body["omitted_models"]) == {
        "Logistic Regression",
        "SVM",
        "Decision Tree",
        "LightGBM",
    }

    with open(PROJECT_ROOT / "phase3_exposure_primary_threshold_curves.csv", newline="", encoding="utf-8") as f:
        csv_rows = list(csv.DictReader(f))

    expected_by_model = {}
    for row in csv_rows:
        expected_by_model.setdefault(row["Model"], []).append(
            {
                "threshold": round(float(row["Threshold"]), 4),
                "recall": float(row["Recall"]),
                "precision": float(row["Precision"]),
            }
        )

    returned_models = [m["model"] for m in body["models"]]
    assert returned_models == list(expected_by_model.keys())
    for omitted in ("LightGBM", "Logistic Regression", "SVM", "Decision Tree"):
        assert omitted not in returned_models

    for model_entry in body["models"]:
        m_name = model_entry["model"]
        expected_pts = sorted(expected_by_model[m_name], key=lambda p: p["threshold"])
        assert model_entry["sample_count"] == len(expected_pts)
        assert len(model_entry["points"]) == len(expected_pts)
        for got, exp in zip(model_entry["points"], expected_pts):
            assert set(got.keys()) == {"threshold", "recall", "precision"}
            assert got["threshold"] == exp["threshold"]
            assert got["recall"] == pytest.approx(exp["recall"], rel=1e-12)
            assert got["precision"] == pytest.approx(exp["precision"], rel=1e-12)


def test_precision_recall_frontend_has_no_chart_library_and_keeps_disclosures():
    index_html = (PROJECT_ROOT / "frontend/index.html").read_text(encoding="utf-8")
    html = index_html.split('id="view-analytics"', 1)[1].split('</section>', 1)[0]
    js = (PROJECT_ROOT / "frontend/js/analytics.js").read_text(encoding="utf-8")

    assert "chart.js" not in html.lower()
    assert "chart.js" not in js.lower()
    assert "prChartContainer" in html
    assert "prTable" in html
    assert "prModelSelect" in html
    assert "/analytics/precision-recall" in js
    assert "Recall (proportion)" in js
    assert "Precision (proportion)" in js
    assert "₹" not in html
    assert "₹" not in js
    assert "INR" not in html
    assert "INR" not in js

    forbidden = re.compile(r"innerHTML|insertAdjacentHTML|document\.write|onclick=|onchange=|onsubmit=", re.IGNORECASE)
    assert not forbidden.findall(html)
    assert not forbidden.findall(js)
