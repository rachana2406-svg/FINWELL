import hashlib
import hmac
import os
import secrets
import time
from datetime import datetime, timedelta, timezone
from jose import JWTError, jwt
from passlib.context import CryptContext
from fastapi import Depends, HTTPException, Request, Response, status
from sqlalchemy.orm import Session
from dotenv import load_dotenv

from database import get_db
from backend.models.user import User
from backend.auth.security_config import (
    ACCESS_TOKEN_EXPIRE_MINUTES,
    ADMIN_ELEVATION_COOKIE_NAME,
    ADMIN_ELEVATION_TTL_SECONDS,
    AUTH_COOKIE_NAME,
    CSRF_HEADER_NAME,
    LOCAL_DEMO_ANALYST_USERNAME,
    get_admin_elevation_cookie_settings,
    get_cookie_settings,
    is_allowed_origin,
    is_demo_analyst_mode_active,
    is_local_demo_mode_active,
)

load_dotenv()

SECRET_KEY = os.getenv("SECRET_KEY", "").strip()
if not SECRET_KEY or len(SECRET_KEY) < 16 or SECRET_KEY.startswith("CHANGE_ME"):
    raise RuntimeError(
        "SECRET_KEY environment variable is required and must be at least 16 characters. "
        "Set it in .env or the process environment."
    )

ALGORITHM = "HS256"
CSRF_SIGNING_KEY = hmac.new(
    SECRET_KEY.encode("utf-8"),
    b"credit-default-csrf-v1",
    hashlib.sha256,
).digest()
_STATE_CHANGING_METHODS = frozenset({"POST", "PUT", "DELETE", "PATCH"})

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")


# ── Password helpers ──────────────────────────────────────────────
def hash_password(plain: str) -> str:
    return pwd_context.hash(plain)


def verify_password(plain: str, hashed: str) -> bool:
    return pwd_context.verify(plain, hashed)


# ── JWT & Cookie helpers ──────────────────────────────────────────
def create_access_token(data: dict, expires_delta: timedelta = None) -> str:
    to_encode = data.copy()
    to_encode.setdefault("jti", secrets.token_urlsafe(16))
    expire = datetime.now(timezone.utc) + (expires_delta or timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES))
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)


def verify_token(token: str) -> dict | None:
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        return payload
    except JWTError:
        return None


def set_auth_cookie(response: Response, token: str) -> None:
    """Set host-only HttpOnly auth cookie aligned with environment and 8-hour token TTL."""
    settings = get_cookie_settings()
    response.set_cookie(
        key=AUTH_COOKIE_NAME,
        value=token,
        max_age=settings["max_age"],
        path=settings["path"],
        secure=settings["secure"],
        httponly=settings["httponly"],
        samesite=settings["samesite"],
    )


def clear_auth_cookie(response: Response) -> None:
    """Clear the host-only HttpOnly auth cookie using matching path and security flags."""
    settings = get_cookie_settings()
    response.delete_cookie(
        key=AUTH_COOKIE_NAME,
        path=settings["path"],
        secure=settings["secure"],
        httponly=settings["httponly"],
        samesite=settings["samesite"],
    )


def create_admin_elevation_token(
    admin_user: User,
    session_user: dict,
    expires_delta: timedelta | None = None,
) -> str:
    """Issue a short-lived admin-elevation JWT bound to the active analyst session."""
    ttl = expires_delta or timedelta(seconds=ADMIN_ELEVATION_TTL_SECONDS)
    return create_access_token(
        {
            "typ": "admin_elevation",
            "admin_user_id": admin_user.id,
            "admin_username": admin_user.username,
            "admin_token_version": admin_user.token_version or 1,
            "bound_session_jti": session_user.get("jti"),
            "bound_user_id": session_user.get("user_id"),
        },
        expires_delta=ttl,
    )


def set_admin_elevation_cookie(response: Response, token: str) -> None:
    """Set short-lived host-only HttpOnly cookie for server-verified admin elevation."""
    settings = get_admin_elevation_cookie_settings()
    response.set_cookie(
        key=ADMIN_ELEVATION_COOKIE_NAME,
        value=token,
        max_age=settings["max_age"],
        path=settings["path"],
        secure=settings["secure"],
        httponly=settings["httponly"],
        samesite=settings["samesite"],
    )


def clear_admin_elevation_cookie(response: Response) -> None:
    """Clear the short-lived admin elevation cookie."""
    settings = get_admin_elevation_cookie_settings()
    response.delete_cookie(
        key=ADMIN_ELEVATION_COOKIE_NAME,
        path=settings["path"],
        secure=settings["secure"],
        httponly=settings["httponly"],
        samesite=settings["samesite"],
    )


# ── Session-bound signed CSRF helpers ─────────────────────────────
def create_csrf_token(user_id: int, token_version: int, jti: str) -> str:
    """Issue an HMAC-SHA256 CSRF token bound to the authenticated session."""
    nonce = secrets.token_urlsafe(16)
    issued_at = str(int(time.time()))
    message = f"{user_id}:{token_version}:{jti}:{nonce}:{issued_at}".encode("utf-8")
    sig = hmac.new(CSRF_SIGNING_KEY, message, hashlib.sha256).hexdigest()
    return f"{nonce}.{issued_at}.{sig}"


def verify_csrf_token(token: str | None, user_id: int, token_version: int, jti: str) -> bool:
    """Verify signed CSRF token in constant time and bind it to the active session."""
    if not token or not isinstance(token, str) or not jti:
        return False
    parts = token.strip().split(".")
    if len(parts) != 3:
        return False
    nonce, issued_at_str, provided_sig = parts
    if not nonce or not issued_at_str or not provided_sig:
        return False
    try:
        issued_at = int(issued_at_str)
    except ValueError:
        return False

    now = int(time.time())
    max_age_sec = ACCESS_TOKEN_EXPIRE_MINUTES * 60
    if issued_at > now + 60 or (now - issued_at) > max_age_sec:
        return False

    message = f"{user_id}:{token_version}:{jti}:{nonce}:{issued_at_str}".encode("utf-8")
    expected_sig = hmac.new(CSRF_SIGNING_KEY, message, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected_sig, provided_sig)


def verify_csrf_request(request: Request, current_user: dict) -> None:
    """Enforce Origin check (when present) and X-CSRF-Token validation on mutations."""
    origin = request.headers.get("origin")
    if origin is not None and not is_allowed_origin(origin):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Disallowed Origin for state-changing request",
        )

    csrf_header = request.headers.get(CSRF_HEADER_NAME)
    if not verify_csrf_token(
        csrf_header,
        current_user["user_id"],
        current_user["token_version"],
        current_user.get("jti", ""),
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid or missing CSRF token",
        )


# ── FastAPI dependency: get current user from HttpOnly cookie + DB ──
def get_current_user(
    request: Request,
    db: Session = Depends(get_db)
) -> dict:
    credentials_exc = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid, expired, or revoked credentials",
    )
    token = request.cookies.get(AUTH_COOKIE_NAME)
    if not token:
        raise credentials_exc

    payload = verify_token(token)
    if not payload:
        raise credentials_exc
    if payload.get("typ") not in (None, "access"):
        raise credentials_exc

    user_id = payload.get("user_id")
    token_version = payload.get("token_version")
    jti = payload.get("jti")
    if user_id is None or token_version is None or not jti:
        raise credentials_exc

    user = db.query(User).filter(User.id == user_id).first()
    if not user or not user.is_active:
        raise credentials_exc

    if is_demo_analyst_mode_active(request) and (
        user.username != LOCAL_DEMO_ANALYST_USERNAME or user.role != "analyst"
    ):
        raise credentials_exc

    if (user.token_version or 1) != token_version:
        raise credentials_exc

    current_user = {
        "user_id":       user.id,
        "sub":           user.username,
        "username":      user.username,
        "full_name":     user.full_name,
        "email":         user.email,
        "role":          user.role,
        "is_active":     user.is_active,
        "token_version": user.token_version or 1,
        "jti":           jti,
    }

    if request.method.upper() in _STATE_CHANGING_METHODS:
        verify_csrf_request(request, current_user)

    return current_user


def resolve_admin_elevation(request: Request, current_user: dict, db: Session) -> dict | None:
    """Validate short-lived admin elevation cookie bound to the active local demo session."""
    if not is_local_demo_mode_active(request):
        return None
    if current_user.get("role") != "analyst":
        return None

    elevation_token = request.cookies.get(ADMIN_ELEVATION_COOKIE_NAME)
    if not elevation_token:
        return None

    payload = verify_token(elevation_token)
    if not payload or payload.get("typ") != "admin_elevation":
        return None

    if payload.get("bound_session_jti") != current_user.get("jti"):
        return None
    if payload.get("bound_user_id") != current_user.get("user_id"):
        return None

    admin_user_id = payload.get("admin_user_id")
    admin_token_version = payload.get("admin_token_version")
    if admin_user_id is None or admin_token_version is None:
        return None

    admin_user = db.query(User).filter(User.id == admin_user_id).first()
    if not admin_user or not admin_user.is_active or admin_user.role != "admin":
        return None
    if (admin_user.token_version or 1) != admin_token_version:
        return None

    return {
        "user_id": admin_user.id,
        "sub": admin_user.username,
        "username": admin_user.username,
        "full_name": admin_user.full_name,
        "email": admin_user.email,
        "role": admin_user.role,
        "is_active": admin_user.is_active,
        "token_version": admin_user.token_version or 1,
        "jti": current_user.get("jti"),
        "elevated": True,
        "session_user_id": current_user.get("user_id"),
        "session_username": current_user.get("username"),
    }


def require_admin(
    request: Request,
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    if is_demo_analyst_mode_active(request):
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail="User administration is disabled in the single-user local workspace.",
        )
    if current_user.get("role") == "admin":
        return current_user
    elevated = resolve_admin_elevation(request, current_user, db)
    if elevated is not None:
        return elevated
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="System Administrator access required"
    )


def require_advisor_or_admin(current_user: dict = Depends(get_current_user)) -> dict:
    if current_user.get("role") not in ("admin", "analyst"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Credit Risk Advisor or System Administrator access required"
        )
    return current_user


require_analyst_or_admin = require_advisor_or_admin
