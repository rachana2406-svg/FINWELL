import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from typing import List

from database import get_db
from backend.models.user import User
from backend.models.audit_log import AuditLog
from backend.schemas.user import UserCreate, UserUpdate, UserOut
from backend.auth.jwt_handler import hash_password, require_admin

router = APIRouter(prefix="/users", tags=["Users"])
audit_router = APIRouter(prefix="/audit-logs", tags=["Audit Logs"])


def _ensure_other_active_admin(db: Session, target_user_id: int) -> None:
    other_admins = (
        db.query(User)
        .filter(User.role == "admin", User.is_active == True, User.id != target_user_id)
        .count()
    )
    if other_admins == 0:
        raise HTTPException(
            status_code=400,
            detail="Cannot deactivate or demote the final active System Administrator",
        )


@router.get("", response_model=List[UserOut])
def list_users(db: Session = Depends(get_db), current_user: dict = Depends(require_admin)):
    return db.query(User).all()


@router.post("", response_model=UserOut, status_code=201)
def create_user(
    data: UserCreate,
    db:   Session = Depends(get_db),
    current_user: dict = Depends(require_admin)
):
    if db.query(User).filter(User.username == data.username).first():
        raise HTTPException(status_code=400, detail="Username already exists")
    if db.query(User).filter(User.email == data.email).first():
        raise HTTPException(status_code=400, detail="Email already registered")

    user = User(
        username=data.username,
        full_name=data.full_name,
        email=data.email,
        hashed_pw=hash_password(data.password),
        role=data.role,
        token_version=1,
    )
    db.add(user)
    db.flush()
    db.add(AuditLog(
        user_id=current_user.get("user_id"), action="CREATE",
        entity="users", entity_id=user.id,
        details={"username": data.username, "role": data.role}
    ))
    db.commit()
    db.refresh(user)
    return user


@router.get("/{user_id}", response_model=UserOut)
def get_user(user_id: int, db: Session = Depends(get_db), current_user: dict = Depends(require_admin)):
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    return user


@router.put("/{user_id}", response_model=UserOut)
def update_user(
    user_id: int,
    data:    UserUpdate,
    db:      Session = Depends(get_db),
    current_user: dict = Depends(require_admin)
):
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    if data.is_active is False and user_id == current_user.get("user_id"):
        raise HTTPException(status_code=400, detail="Cannot deactivate your own account")

    if user.role == "admin" and user.is_active:
        demoting = data.role is not None and data.role != "admin"
        deactivating = data.is_active is False
        if demoting or deactivating:
            _ensure_other_active_admin(db, user_id)

    if data.email is not None and data.email != user.email:
        if db.query(User).filter(User.email == data.email, User.id != user_id).first():
            raise HTTPException(status_code=400, detail="Email already registered")

    revoke_session = False
    if data.full_name is not None:
        user.full_name = data.full_name
    if data.email is not None:
        user.email = data.email
    if data.role is not None and data.role != user.role:
        user.role = data.role
        revoke_session = True
    if data.is_active is not None and data.is_active != user.is_active:
        user.is_active = data.is_active
        if not data.is_active:
            revoke_session = True
    if data.password is not None:
        user.hashed_pw = hash_password(data.password)
        revoke_session = True

    if revoke_session:
        user.token_version = (user.token_version or 1) + 1

    updated_fields = [k for k in data.model_dump(exclude_none=True).keys() if k != "password"]
    if data.password is not None:
        updated_fields.append("password_changed")

    db.add(AuditLog(
        user_id=current_user.get("user_id"), action="UPDATE",
        entity="users", entity_id=user_id,
        details={"updated_fields": updated_fields}
    ))
    db.commit()
    db.refresh(user)
    return user


@router.delete("/{user_id}")
def deactivate_user(
    user_id: int,
    db:      Session = Depends(get_db),
    current_user: dict = Depends(require_admin)
):
    if user_id == current_user.get("user_id"):
        raise HTTPException(status_code=400, detail="Cannot deactivate your own account")
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    if user.role == "admin" and user.is_active:
        _ensure_other_active_admin(db, user_id)

    user.is_active = not user.is_active
    if not user.is_active:
        user.token_version = (user.token_version or 1) + 1

    db.add(AuditLog(
        user_id=current_user.get("user_id"), action="DELETE",
        entity="users", entity_id=user_id,
        details={"action": "toggle_active", "new_state": user.is_active}
    ))
    db.commit()
    return {"message": f"User {user_id} active state: {user.is_active}", "is_active": user.is_active}


@audit_router.get("")
def list_audit_logs(
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_admin)
):
    logs = db.query(AuditLog).order_by(AuditLog.timestamp.desc()).limit(limit).all()
    return [
        {
            "id":        log.id,
            "user_id":   log.user_id,
            "action":    log.action,
            "entity":    log.entity,
            "entity_id": log.entity_id,
            "details":   log.details,
            "timestamp": log.timestamp.isoformat() if log.timestamp else None,
        }
        for log in logs
    ]
