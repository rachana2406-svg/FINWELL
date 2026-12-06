"""Shared environment, CORS origin validation, cookie, and CSRF configuration."""

import ipaddress
import os
import re
from urllib.parse import urlparse

from dotenv import load_dotenv

load_dotenv()

ENVIRONMENT = os.getenv("ENVIRONMENT", "development").strip().lower()
IS_PRODUCTION = ENVIRONMENT == "production"

AUTH_COOKIE_NAME = "access_token"
ADMIN_ELEVATION_COOKIE_NAME = "admin_elevation"
ADMIN_ELEVATION_TTL_SECONDS = 300
CSRF_HEADER_NAME = "X-CSRF-Token"
ACCESS_TOKEN_EXPIRE_MINUTES = 480  # 8 hours work day
LOCAL_DEMO_ANALYST_USERNAME = "local_demo_analyst"
LOCAL_DEMO_ANALYST_EMAIL = "local_demo_analyst@creditbank.example"
LOCAL_DEMO_ANALYST_FULL_NAME = "Risk Advisor"

_HOSTNAME_LABEL_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$")


def _validate_cors_host(host: str | None, origin: str, is_prod: bool) -> str:
    if not host:
        raise RuntimeError(f"Invalid CORS origin '{origin}': missing host.")
    host_lower = host.lower()
    try:
        ip_obj = ipaddress.ip_address(host_lower)
    except ValueError:
        ip_obj = None

    if ip_obj is not None:
        mapped = getattr(ip_obj, "ipv4_mapped", None)
        if is_prod and (ip_obj.is_loopback or (mapped is not None and mapped.is_loopback) or ip_obj.is_unspecified):
            raise RuntimeError(
                f"Loopback or unspecified IP origin '{origin}' is not permitted when ENVIRONMENT=production."
            )
        return f"[{ip_obj.compressed}]" if ip_obj.version == 6 else ip_obj.compressed

    if host_lower.startswith(".") or host_lower.endswith(".") or ".." in host_lower or len(host_lower) > 253:
        raise RuntimeError(f"Malformed host in CORS origin '{origin}'.")

    labels = host_lower.split(".")
    if not all(_HOSTNAME_LABEL_RE.match(lbl) for lbl in labels) or labels[-1].isdigit():
        raise RuntimeError(f"Malformed host in CORS origin '{origin}'.")

    if is_prod and (host_lower == "localhost" or host_lower.endswith(".localhost")):
        raise RuntimeError(
            f"Localhost CORS origin '{origin}' is not permitted when ENVIRONMENT=production."
        )
    return host_lower


def normalize_origin(item: str, is_prod: bool) -> str:
    """Validate and canonicalize a single origin string (`scheme://host[:port]`)."""
    if any(ch.isspace() for ch in item):
        raise RuntimeError(f"Invalid whitespace in CORS origin '{item}'.")

    parsed = urlparse(item)
    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        raise RuntimeError(f"CORS origin '{item}' must not contain credentials.")
    if not parsed.scheme or not parsed.netloc or parsed.params or parsed.query or parsed.fragment:
        raise RuntimeError(
            f"Invalid CORS origin '{item}'. Expected 'scheme://host[:port]' without query or fragment."
        )
    if parsed.path not in ("", "/"):
        raise RuntimeError(
            f"Invalid CORS origin '{item}'. Expected 'scheme://host[:port]' without a path."
        )
    if parsed.netloc.endswith(":"):
        raise RuntimeError(f"Invalid empty port in CORS origin '{item}'.")

    try:
        port = parsed.port
    except ValueError as exc:
        raise RuntimeError(f"Invalid port in CORS origin '{item}'.") from exc
    if port is not None and not (1 <= port <= 65535):
        raise RuntimeError(f"Out-of-range port in CORS origin '{item}'.")

    scheme = parsed.scheme.lower()
    if is_prod:
        if scheme != "https":
            raise RuntimeError(f"Production CORS origin '{item}' must use https://.")
    elif scheme not in ("http", "https"):
        raise RuntimeError(f"CORS origin '{item}' must use http:// or https://.")

    canonical_host = _validate_cors_host(parsed.hostname, item, is_prod)
    port_suffix = f":{port}" if port is not None else ""
    return f"{scheme}://{canonical_host}{port_suffix}"


def parse_cors_origins(raw: str | None, environment: str | None = None) -> list[str]:
    """Parse and validate configured CORS origins for development or production."""
    env = (environment if environment is not None else os.getenv("ENVIRONMENT", "development")).strip().lower()
    is_prod = env == "production"

    if raw is None:
        if is_prod:
            raise RuntimeError("CORS_ORIGINS must be explicitly set when ENVIRONMENT=production.")
        value = "http://localhost:5500,http://127.0.0.1:5500"
    else:
        value = raw.strip()

    if not value:
        if is_prod:
            raise RuntimeError("CORS_ORIGINS must be explicitly set when ENVIRONMENT=production.")
        raise RuntimeError("CORS_ORIGINS cannot be empty.")

    raw_items = [o.strip() for o in value.split(",") if o.strip()]
    if not raw_items:
        raise RuntimeError("CORS_ORIGINS cannot be empty.")
    if any("*" in o for o in raw_items):
        raise RuntimeError("Wildcard '*' is not permitted in CORS_ORIGINS.")

    return [normalize_origin(item, is_prod) for item in raw_items]


def parse_local_demo_mode(raw: str | None, environment: str | None = None) -> bool:
    """Validate whether the loopback-only local Risk Advisor session is permitted."""
    env = (environment if environment is not None else os.getenv("ENVIRONMENT", "development")).strip().lower()
    val = (raw or "").strip().lower()
    enabled = val in ("1", "true", "yes", "on")
    if not enabled:
        if val and val not in ("0", "false", "no", "off"):
            raise RuntimeError("Invalid LOCAL_DEMO_ANALYST_MODE setting.")
        return False
    if env != "development":
        raise RuntimeError(
            "LOCAL_DEMO_ANALYST_MODE is permitted only when ENVIRONMENT=development and is forbidden in production."
        )
    return True


def parse_public_demo_mode(raw: str | None, environment: str | None = None) -> bool:
    """Opt in to the shared, anonymous Risk Advisor demo on a production host.

    This mode is intentionally disabled by default. It is for isolated demo data
    only: every visitor shares one advisor account and can change shared records.
    """
    env = (environment if environment is not None else os.getenv("ENVIRONMENT", "development")).strip().lower()
    val = (raw or "").strip().lower()
    enabled = val in ("1", "true", "yes", "on")
    if not enabled:
        if val and val not in ("0", "false", "no", "off"):
            raise RuntimeError("Invalid PUBLIC_DEMO_ANALYST_MODE setting.")
        return False
    if env != "production":
        raise RuntimeError(
            "PUBLIC_DEMO_ANALYST_MODE is permitted only when ENVIRONMENT=production."
        )
    return True


CORS_ORIGINS = parse_cors_origins(os.getenv("CORS_ORIGINS"), ENVIRONMENT)
# This classroom build uses one automatic Risk Advisor identity in development.
# The request handler still restricts it to loopback clients; production never
# receives this no-login session.
if ENVIRONMENT == "development":
    # Validate any configured value, but don't let a stale `false` setting
    # restore a password-login choice in the local single-user application.
    parse_local_demo_mode(os.getenv("LOCAL_DEMO_ANALYST_MODE"), ENVIRONMENT)
    LOCAL_DEMO_ANALYST_MODE = True
else:
    LOCAL_DEMO_ANALYST_MODE = parse_local_demo_mode(
        os.getenv("LOCAL_DEMO_ANALYST_MODE"),
        ENVIRONMENT,
    )

PUBLIC_DEMO_ANALYST_MODE = parse_public_demo_mode(
    os.getenv("PUBLIC_DEMO_ANALYST_MODE"),
    ENVIRONMENT,
)


def is_loopback_host_value(host_header: str | None) -> bool:
    """Confirm an HTTP Host header names a loopback host only."""
    if not host_header:
        return False
    raw = host_header.strip().lower()
    if not raw or any(ch.isspace() for ch in raw) or "/" in raw or "@" in raw:
        return False
    if raw.startswith("["):
        end = raw.find("]")
        if end == -1:
            return False
        hostname = raw[1:end]
        rest = raw[end + 1:]
        if rest and not (rest.startswith(":") and rest[1:].isdigit()):
            return False
    else:
        if raw.count(":") > 1:
            return False
        hostname = raw.split(":", 1)[0]
    if hostname == "localhost" or hostname.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(hostname).is_loopback
    except ValueError:
        return False


def is_loopback_request(request) -> bool:
    """Confirm the direct peer and request Host are strictly loopback without proxy forwarding."""
    if request is None:
        return False
    for hdr in ("x-forwarded-for", "forwarded", "x-real-ip"):
        if request.headers.get(hdr):
            return False

    client = getattr(request, "client", None)
    client_host = getattr(client, "host", None)
    if not client_host:
        return False
    try:
        client_ip = ipaddress.ip_address(str(client_host).strip())
    except ValueError:
        return False
    mapped = getattr(client_ip, "ipv4_mapped", None)
    if not (client_ip.is_loopback or (mapped is not None and mapped.is_loopback)):
        return False

    host_header = request.headers.get("host")
    if host_header and not is_loopback_host_value(host_header):
        return False
    return True


def is_local_demo_mode_active(request=None) -> bool:
    """Return True only in development, with local demo enabled, on a loopback request."""
    if IS_PRODUCTION or str(ENVIRONMENT).strip().lower() != "development":
        return False
    if not LOCAL_DEMO_ANALYST_MODE:
        return False
    if request is not None and not is_loopback_request(request):
        return False
    return True


def is_demo_analyst_mode_active(request=None) -> bool:
    """Whether the single-user demo session is enabled for this process/request."""
    if is_local_demo_mode_active(request):
        return True
    return bool(IS_PRODUCTION and PUBLIC_DEMO_ANALYST_MODE)


def get_cookie_settings(is_production: bool | None = None) -> dict:
    """Return host-only HttpOnly cookie attributes for development or production."""
    is_prod = IS_PRODUCTION if is_production is None else bool(is_production)
    return {
        "httponly": True,
        "path": "/",
        "secure": is_prod,
        "samesite": "none" if is_prod else "lax",
        "max_age": ACCESS_TOKEN_EXPIRE_MINUTES * 60,
    }


def get_admin_elevation_cookie_settings(is_production: bool | None = None) -> dict:
    """Return short-lived HttpOnly cookie attributes for temporary admin verification."""
    settings = get_cookie_settings(is_production=is_production)
    settings["max_age"] = ADMIN_ELEVATION_TTL_SECONDS
    return settings


def is_allowed_origin(origin_header: str | None, allowed_origins: list[str] | None = None) -> bool:
    """Strictly verify an Origin header against the configured allowed origins list."""
    if not origin_header:
        return False
    stripped = origin_header.strip()
    if not stripped or stripped.lower() == "null":
        return False
    try:
        canonical = normalize_origin(stripped, IS_PRODUCTION)
    except RuntimeError:
        return False
    allowed = CORS_ORIGINS if allowed_origins is None else allowed_origins
    return canonical in allowed
