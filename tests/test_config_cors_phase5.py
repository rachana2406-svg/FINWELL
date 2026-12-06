import os
import re
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

os.environ["SECRET_KEY"] = "test_only_super_strong_jwt_secret_key_64_chars_minimum_abcdef123456"
os.environ["CORS_ORIGINS"] = "http://localhost:5500,http://127.0.0.1:5500"
os.environ["ENVIRONMENT"] = "development"
os.environ["DATABASE_URL"] = "sqlite:///:memory:"

import main  # noqa: E402


def test_cors_development_defaults_and_custom():
    assert main.parse_cors_origins(None, "development") == [
        "http://localhost:5500",
        "http://127.0.0.1:5500",
    ]
    assert main.parse_cors_origins("http://localhost:5500/", "development") == [
        "http://localhost:5500"
    ]
    with pytest.raises(RuntimeError):
        main.parse_cors_origins("", "development")


@pytest.mark.parametrize("raw", [None, "", "   ", ","])
def test_cors_production_requires_explicit_origins(raw):
    with pytest.raises(RuntimeError, match="CORS_ORIGINS"):
        main.parse_cors_origins(raw, "production")


@pytest.mark.parametrize(
    "bad_origin",
    [
        "http://app.example.com",
        "https://app.example.com,http://other.example.com",
        "https://localhost:5500",
        "https://sub.localhost:5500",
        "https://127.0.0.1:5500",
        "https://127.0.0.2",
        "https://127.255.255.254:8443",
        "https://127.1",
        "https://[::1]",
        "https://[::1]:8443",
        "https://[0:0:0:0:0:0:0:1]",
        "https://[::ffff:127.0.0.1]",
        "https://[::ffff:127.0.0.2]:8443",
        "https://0.0.0.0",
        "https://user:pass@app.example.com",
        "https://user@app.example.com",
        "https://app.example.com:0",
        "https://app.example.com:65536",
        "https://app.example.com:abc",
        "https://app.example.com:",
        "https://app.example.com/subpath",
        "https://app.example.com//",
        "https://app.example.com?foo=bar",
        "https://app.example.com#frag",
        "https://app..example.com",
        "https://-bad.example.com",
        "https://.example.com",
        "not-a-url",
        "ftp://files.example.com",
    ],
)
def test_cors_production_rejects_non_https_or_invalid_origins(bad_origin):
    with pytest.raises(RuntimeError):
        main.parse_cors_origins(bad_origin, "production")


@pytest.mark.parametrize("env_name", ["development", "production"])
@pytest.mark.parametrize(
    "wildcard_raw",
    ["*", "https://*.example.com", "https://app.example.com,*"],
)
def test_cors_rejects_wildcards_in_all_environments(env_name, wildcard_raw):
    with pytest.raises(RuntimeError, match="Wildcard"):
        main.parse_cors_origins(wildcard_raw, env_name)


def test_cors_production_accepts_valid_https_origins():
    origins = main.parse_cors_origins(
        "https://App.Example.com/, https://admin.example.com:8443, https://[2001:db8::1]:9443",
        "production",
    )
    assert origins == [
        "https://app.example.com",
        "https://admin.example.com:8443",
        "https://[2001:db8::1]:9443",
    ]


def test_every_html_page_loads_config_before_api_and_auth():
    shell_html = (PROJECT_ROOT / "frontend/index.html").read_text(encoding="utf-8")
    idx_cfg = shell_html.find('<script src="js/config.js"></script>')
    idx_api = shell_html.find('<script src="js/api.js"></script>')
    idx_auth = shell_html.find('src="js/auth.js')
    idx_spa = shell_html.find('src="js/spa.js')
    assert idx_cfg != -1, "Missing config.js script in frontend/index.html"
    assert idx_api != -1, "Missing api.js script in frontend/index.html"
    assert idx_auth != -1, "Missing auth.js script in frontend/index.html"
    assert idx_spa != -1, "Missing spa.js script in frontend/index.html"
    assert idx_cfg < idx_api < idx_auth < idx_spa, "Wrong script order in frontend/index.html"

    legacy_pages = {
        "frontend/dashboard.html": "dashboard",
        "frontend/applications.html": "applications",
        "frontend/predict.html": "predict",
        "frontend/analytics.html": "analytics",
    }
    for rel, route in legacy_pages.items():
        html = (PROJECT_ROOT / rel).read_text(encoding="utf-8")
        assert f'index.html#/{route}' in html, f"Legacy route redirect missing in {rel}"
        assert f'data-route="{route}"' in html, f"Legacy data-route missing in {rel}"
    users_legacy = (PROJECT_ROOT / "frontend/users.html").read_text(encoding="utf-8")
    assert "index.html#/dashboard" in users_legacy, "Removed Users page should redirect to Home"


def test_frontend_has_no_unconditional_localhost_fallback_or_unsafe_dom():
    api_js = (PROJECT_ROOT / "frontend/js/api.js").read_text(encoding="utf-8")
    auth_js = (PROJECT_ROOT / "frontend/js/auth.js").read_text(encoding="utf-8")
    config_js = (PROJECT_ROOT / "frontend/js/config.js").read_text(encoding="utf-8")

    assert "http://localhost:8000" not in api_js
    assert "http://localhost:8000" not in auth_js
    assert "port 8000" not in api_js.lower()
    assert "port 8000" not in auth_js.lower()
    assert "API_CONFIG_ERROR" in api_js
    assert "API_CONFIG_ERROR" in auth_js
    assert "if (isLocal)" in config_js
    assert "same-origin requests" in config_js

    forbidden = re.compile(
        r"innerHTML|insertAdjacentHTML|document\.write|onclick=|onchange=|onsubmit=|DATABASE_URL|SECRET_KEY",
        re.IGNORECASE,
    )
    for rel, txt in [
        ("frontend/js/config.js", config_js),
        ("frontend/js/api.js", api_js),
        ("frontend/js/auth.js", auth_js),
    ]:
        assert not forbidden.findall(txt), f"Forbidden pattern in {rel}"


def test_env_example_remains_placeholders_only():
    text = (PROJECT_ROOT / ".env.example").read_text(encoding="utf-8")
    assert "DB_USER:DB_PASSWORD" in text
    assert "CHANGE_ME_TO_A_RANDOM_64_CHAR_SECRET" in text
    assert "ENVIRONMENT=development" in text
    assert "ENVIRONMENT=production" in text
