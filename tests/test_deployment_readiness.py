from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.db_url import normalize_database_url
from backend.auth.security_config import parse_public_demo_mode
from main import app


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def test_railway_mysql_url_uses_installed_pymysql_driver():
    assert normalize_database_url("mysql://demo:secret@mysql:3306/finwell") == (
        "mysql+pymysql://demo:secret@mysql:3306/finwell"
    )
    assert normalize_database_url("mysql+pymysql://demo:secret@mysql/finwell") == (
        "mysql+pymysql://demo:secret@mysql/finwell"
    )
    assert normalize_database_url("sqlite:///:memory:") == "sqlite:///:memory:"


def test_fastapi_serves_spa_and_static_assets_same_origin():
    client = TestClient(app)
    page = client.get("/")
    css = client.get("/css/style.css")
    js = client.get("/js/config.js")

    assert page.status_code == 200
    assert "FINWELL" in page.text
    assert css.status_code == 200 and "--" in css.text
    assert js.status_code == 200 and "resolveApiConfig" in js.text


def test_deployment_image_excludes_local_secrets_and_training_dataset():
    dockerfile = (PROJECT_ROOT / "Dockerfile").read_text(encoding="utf-8")
    dockerignore = (PROJECT_ROOT / ".dockerignore").read_text(encoding="utf-8")
    assert "credit_default_model.pkl" in dockerfile
    assert "classifier_comparison_holdout_summary.csv" in dockerfile
    assert "application_train.csv" in dockerignore
    assert ".env" in dockerignore


def test_public_demo_mode_is_explicit_production_only_and_off_by_default():
    assert parse_public_demo_mode(None, "production") is False
    assert parse_public_demo_mode("false", "production") is False
    assert parse_public_demo_mode("true", "production") is True
    with pytest.raises(RuntimeError):
        parse_public_demo_mode("true", "development")
    with pytest.raises(RuntimeError):
        parse_public_demo_mode("sometimes", "production")

    example = (PROJECT_ROOT / ".env.example").read_text(encoding="utf-8")
    guidance = (PROJECT_ROOT / "DEPLOYMENT_READINESS.md").read_text(encoding="utf-8")
    assert "PUBLIC_DEMO_ANALYST_MODE=false" in example
    assert "synthetic" in guidance.lower()
    assert "not authentication" in guidance.lower()
