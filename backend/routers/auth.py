import os
import secrets
import sys
import threading
import time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.security import OAuth2PasswordRequestForm
from pydantic import BaseModel, Field
from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from database import get_db
from backend.models.user import User
from backend.models.audit_log import AuditLog
from backend.auth.jwt_handler import (
    clear_admin_elevation_cookie,
    clear_auth_cookie,
    create_access_token,
    create_admin_elevation_token,
    create_csrf_token,
    get_current_user,
    hash_password,
    resolve_admin_elevation,
    set_admin_elevation_cookie,
    set_auth_cookie,
    verify_password,
)
from backend.auth.security_config import (
    ADMIN_ELEVATION_TTL_SECONDS,
    LOCAL_DEMO_ANALYST_EMAIL,
    LOCAL_DEMO_ANALYST_FULL_NAME,
    LOCAL_DEMO_ANALYST_USERNAME,
    PUBLIC_DEMO_ANALYST_MODE,
    IS_PRODUCTION,
    is_allowed_origin,
    is_demo_analyst_mode_active,
    is_local_demo_mode_active,
)

router = APIRouter(prefix="/auth", tags=["Authentication"])


def _require_trusted_origin(request: Request, *, require_origin_header: bool) -> None:
    origin = request.headers.get("origin")
    if origin is not None:
        if not is_allowed_origin(origin):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Disallowed Origin for authentication request",
            )
        return
    if require_origin_header:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Missing Origin header for login request",
        )
    if request.headers.get("sec-fetch-site", "").strip().lower() == "cross-site":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cross-site request without allowed Origin is forbidden",
        )


@router.post("/login")
def login(
    request: Request,
    response: Response,
    form_data: OAuth2PasswordRequestForm = Depends(),
    db: Session = Depends(get_db),
):
    if is_demo_analyst_mode_active(request):
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail="Password sign-in is disabled in the single-user local workspace.",
        )
    _require_trusted_origin(request, require_origin_header=True)

    user = db.query(User).filter(User.username == form_data.username, User.is_active == True).first()
    if not user or not verify_password(form_data.password, user.hashed_pw):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")

    if user.role not in ("admin", "analyst"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Account role is not permitted")

    token_version = user.token_version or 1
    jti = secrets.token_urlsafe(16)
    token = create_access_token({
        "sub":           user.username,
        "user_id":       user.id,
        "role":          user.role,
        "full_name":     user.full_name,
        "token_version": token_version,
        "jti":           jti,
    })

    db.add(AuditLog(
        user_id=user.id, action="LOGIN", entity="users", entity_id=user.id,
        details={"username": user.username}
    ))
    db.commit()

    set_auth_cookie(response, token)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Vary"] = "Origin"

    return {
        "user_id":    user.id,
        "username":   user.username,
        "full_name":  user.full_name,
        "role":       user.role,
        "csrf_token": create_csrf_token(user.id, token_version, jti),
    }


@router.get("/csrf")
def get_csrf_token(
    request: Request,
    response: Response,
    current_user: dict = Depends(get_current_user),
):
    _require_trusted_origin(request, require_origin_header=False)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Vary"] = "Origin"
    return {
        "csrf_token": create_csrf_token(
            current_user["user_id"],
            current_user["token_version"],
            current_user["jti"],
        )
    }


@router.post("/logout")
def logout(
    response: Response,
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    user = db.query(User).filter(User.id == current_user.get("user_id")).first()
    if user:
        user.token_version = (user.token_version or 1) + 1

    db.add(AuditLog(
        user_id=current_user.get("user_id"),
        action="LOGOUT",
        entity="users",
        entity_id=current_user.get("user_id"),
        details={"username": current_user.get("sub")}
    ))
    db.commit()
    clear_auth_cookie(response)
    clear_admin_elevation_cookie(response)
    response.headers["Cache-Control"] = "no-store"
    return {"message": "Logged out successfully"}


ADMIN_VERIFY_MAX_FAILURES = 5
ADMIN_VERIFY_WINDOW_SECONDS = 300
_admin_verify_lock = threading.Lock()
_admin_verify_failures: dict[str, list[float]] = {}


class AdminVerifyRequest(BaseModel):
    identifier: str = Field(..., min_length=1, max_length=100)
    password: str = Field(..., min_length=1, max_length=200)


def _clear_admin_verify_rate_limits() -> None:
    with _admin_verify_lock:
        _admin_verify_failures.clear()


def _rate_limit_keys(request: Request, user_id: int | None) -> tuple[str, str]:
    client_host = getattr(getattr(request, "client", None), "host", None) or "unknown"
    return (f"ip:{client_host}", f"user:{user_id}:ip:{client_host}")


def _check_admin_verify_rate_limit(request: Request, user_id: int | None, now: float | None = None) -> None:
    ts = time.monotonic() if now is None else now
    cutoff = ts - ADMIN_VERIFY_WINDOW_SECONDS
    with _admin_verify_lock:
        for key in _rate_limit_keys(request, user_id):
            recent = [t for t in _admin_verify_failures.get(key, []) if t > cutoff]
            if recent:
                _admin_verify_failures[key] = recent
            else:
                _admin_verify_failures.pop(key, None)
            if len(recent) >= ADMIN_VERIFY_MAX_FAILURES:
                retry_after = max(1, int(ADMIN_VERIFY_WINDOW_SECONDS - (ts - recent[0])))
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="Too many failed administrator verification attempts. Please wait and try again.",
                    headers={"Retry-After": str(retry_after)},
                )


def _record_admin_verify_failure(request: Request, user_id: int | None, now: float | None = None) -> None:
    ts = time.monotonic() if now is None else now
    cutoff = ts - ADMIN_VERIFY_WINDOW_SECONDS
    with _admin_verify_lock:
        for key in _rate_limit_keys(request, user_id):
            recent = [t for t in _admin_verify_failures.get(key, []) if t > cutoff]
            recent.append(ts)
            _admin_verify_failures[key] = recent


def _reset_admin_verify_failures(request: Request, user_id: int | None) -> None:
    with _admin_verify_lock:
        for key in _rate_limit_keys(request, user_id):
            _admin_verify_failures.pop(key, None)


def _get_or_create_local_demo_analyst(db: Session) -> User:
    demo_user = db.query(User).filter(User.username == LOCAL_DEMO_ANALYST_USERNAME).first()
    if demo_user is not None:
        if demo_user.role != "analyst" or not demo_user.is_active:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Local demo user is unavailable.",
            )
        if demo_user.full_name != LOCAL_DEMO_ANALYST_FULL_NAME:
            demo_user.full_name = LOCAL_DEMO_ANALYST_FULL_NAME
        return demo_user

    email_conflict = db.query(User).filter(User.email == LOCAL_DEMO_ANALYST_EMAIL).first()
    if email_conflict is not None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Local demo user is unavailable.",
        )

    demo_user = User(
        username=LOCAL_DEMO_ANALYST_USERNAME,
        full_name=LOCAL_DEMO_ANALYST_FULL_NAME,
        email=LOCAL_DEMO_ANALYST_EMAIL,
        hashed_pw=hash_password(secrets.token_urlsafe(48)),
        role="analyst",
        is_active=True,
        token_version=1,
    )
    db.add(demo_user)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        demo_user = db.query(User).filter(User.username == LOCAL_DEMO_ANALYST_USERNAME).first()
        if demo_user is None or demo_user.role != "analyst" or not demo_user.is_active:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Local demo user is unavailable.",
            ) from exc
    return demo_user


@router.post("/demo-session")
def start_local_demo_session(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
):
    if not is_demo_analyst_mode_active(request):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Risk Advisor demo session is disabled for this deployment.",
        )
    _require_trusted_origin(request, require_origin_header=True)

    user = _get_or_create_local_demo_analyst(db)
    token_version = user.token_version or 1
    jti = secrets.token_urlsafe(16)
    token = create_access_token({
        "typ": "access",
        "sub": user.username,
        "user_id": user.id,
        "role": "analyst",
        "full_name": user.full_name,
        "token_version": token_version,
        "jti": jti,
    })

    db.add(AuditLog(
        user_id=user.id,
        action="LOGIN",
        entity="users",
        entity_id=user.id,
        details={
            "username": user.username,
            "mode": "public_demo" if (IS_PRODUCTION and PUBLIC_DEMO_ANALYST_MODE) else "local_demo",
        },
    ))
    db.commit()

    set_auth_cookie(response, token)
    clear_admin_elevation_cookie(response)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Vary"] = "Origin"

    return {
        "user_id": user.id,
        "username": user.username,
        "full_name": user.full_name,
        "role": "analyst",
        "csrf_token": create_csrf_token(user.id, token_version, jti),
        "local_demo_mode": is_local_demo_mode_active(request),
        "public_demo_mode": bool(IS_PRODUCTION and PUBLIC_DEMO_ANALYST_MODE),
        "admin_elevated": False,
    }


@router.post("/demo-switch")
def switch_local_demo_user(
    request: Request,
):
    """Role switching is disabled: the local application has one Risk Advisor."""
    raise HTTPException(
        status_code=status.HTTP_410_GONE,
        detail="User switching is disabled in the single-user workspace.",
    )


@router.post("/admin-verify")
def verify_admin_elevation(
    request: Request,
    response: Response,
    payload: AdminVerifyRequest,
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if is_demo_analyst_mode_active(request):
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail="Administrator sign-in is disabled in the single-user local workspace.",
        )
    if not is_demo_analyst_mode_active(request):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrator re-authentication is unavailable in this mode.",
        )
    _require_trusted_origin(request, require_origin_header=True)
    _check_admin_verify_rate_limit(request, current_user.get("user_id"))

    ident = payload.identifier.strip()
    admin_user = (
        db.query(User)
        .filter(or_(User.username == ident, User.email == ident))
        .first()
    )
    if not admin_user or not admin_user.is_active or not verify_password(payload.password, admin_user.hashed_pw):
        _record_admin_verify_failure(request, current_user.get("user_id"))
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid administrator credentials",
        )
    if admin_user.role != "admin":
        _record_admin_verify_failure(request, current_user.get("user_id"))
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="System Administrator account is required",
        )

    _reset_admin_verify_failures(request, current_user.get("user_id"))
    elevation_token = create_admin_elevation_token(admin_user, current_user)
    set_admin_elevation_cookie(response, elevation_token)

    db.add(AuditLog(
        user_id=admin_user.id,
        action="LOGIN",
        entity="users",
        entity_id=admin_user.id,
        details={
            "username": admin_user.username,
            "admin_elevation": True,
            "session_user_id": current_user.get("user_id"),
        },
    ))
    db.commit()

    response.headers["Cache-Control"] = "no-store"
    response.headers["Vary"] = "Origin"
    return {
        "verified": True,
        "admin_user_id": admin_user.id,
        "admin_username": admin_user.username,
        "expires_in": ADMIN_ELEVATION_TTL_SECONDS,
    }


@router.post("/admin-elevation/clear")
def clear_admin_elevation(
    request: Request,
    response: Response,
    current_user: dict = Depends(get_current_user),
):
    _require_trusted_origin(request, require_origin_header=True)
    clear_admin_elevation_cookie(response)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Vary"] = "Origin"
    return {"admin_elevated": False}


@router.get("/me")
def me(
    request: Request,
    response: Response,
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    local_demo = is_local_demo_mode_active(request)
    public_demo = bool(IS_PRODUCTION and PUBLIC_DEMO_ANALYST_MODE)
    elevated = (
        resolve_admin_elevation(request, current_user, db)
        if local_demo and current_user.get("role") == "analyst"
        else None
    )
    response.headers["Cache-Control"] = "no-store"
    response.headers["Vary"] = "Origin"
    return {
        "user_id":                  current_user["user_id"],
        "username":                 current_user["username"],
        "full_name":                current_user["full_name"],
        "email":                    current_user["email"],
        "role":                     current_user["role"],
        "is_active":                current_user["is_active"],
        "local_demo_mode":          local_demo,
        "public_demo_mode":         public_demo,
        "admin_elevated":           bool(current_user["role"] == "admin" or elevated is not None),
        "admin_user_id":            elevated["user_id"] if elevated else None,
        "admin_elevation_username": elevated["username"] if elevated else None,
    }
