import os
import sys
from typing import Dict, List, Optional

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status as http_status
from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from backend.auth.jwt_handler import get_current_user, require_advisor_or_admin
from backend.models.application import Application
from backend.models.audit_log import AuditLog
from backend.models.prediction import Prediction
from backend.schemas.application import (
    ApplicationCreate,
    ApplicationListOut,
    ApplicationOut,
    ApplicationStatus,
    ApplicationUpdate,
    LatestPredictionSummary,
)
from database import get_db

router = APIRouter(prefix="/applications", tags=["Applications"])


def _fetch_latest_predictions(db: Session, app_ids: List[int]) -> Dict[int, LatestPredictionSummary]:
    """Fetch the latest stored prediction per application in a single query."""
    if not app_ids:
        return {}

    ranked = (
        db.query(
            Prediction.id.label("id"),
            Prediction.application_id.label("application_id"),
            Prediction.default_probability.label("default_probability"),
            Prediction.threshold_used.label("threshold_used"),
            Prediction.prediction.label("prediction"),
            Prediction.result_text.label("result_text"),
            Prediction.predicted_at.label("predicted_at"),
            func.row_number()
            .over(
                partition_by=Prediction.application_id,
                order_by=(Prediction.predicted_at.desc(), Prediction.id.desc()),
            )
            .label("rn"),
        )
        .filter(
            Prediction.application_id.in_(app_ids),
            or_(
                Prediction.result_text.is_(None),
                ~Prediction.result_text.like("[SYNTHETIC DEMO]%"),
            ),
        )
        .subquery()
    )

    rows = db.query(ranked).filter(ranked.c.rn == 1).all()
    return {
        row.application_id: LatestPredictionSummary(
            id=row.id,
            default_probability=row.default_probability,
            threshold_used=row.threshold_used,
            prediction=row.prediction,
            result_text=row.result_text,
            predicted_at=row.predicted_at,
        )
        for row in rows
    }


def _to_application_out(app: Application, latest: Optional[LatestPredictionSummary] = None) -> ApplicationOut:
    out = ApplicationOut.model_validate(app)
    out.latest_prediction = latest
    return out


@router.get("", response_model=ApplicationListOut)
def list_applications(
    response:     Response,
    page:         int = Query(1, ge=1),
    limit:        int = Query(20, ge=1, le=100),
    status:       Optional[ApplicationStatus] = None,
    search:       Optional[str] = None,
    customer_ref: Optional[str] = None,
    db:           Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    response.headers["Cache-Control"] = "no-store"
    query = db.query(Application).filter(Application.is_active == True)
    if status is not None:
        query = query.filter(Application.status == status)
    if customer_ref is not None:
        query = query.filter(Application.customer_ref == customer_ref.strip())
    elif search and search.strip():
        query = query.filter(Application.customer_ref.ilike(f"%{search.strip()}%"))

    total = query.count()
    apps = (
        query.order_by(Application.created_at.desc(), Application.id.desc())
        .offset((page - 1) * limit)
        .limit(limit)
        .all()
    )

    latest_map = _fetch_latest_predictions(db, [a.id for a in apps])
    items = [_to_application_out(a, latest_map.get(a.id)) for a in apps]

    return ApplicationListOut(
        items=items,
        total=total,
        page=page,
        page_size=limit,
    )


@router.post("", response_model=ApplicationOut, status_code=201)
def create_application(
    data: ApplicationCreate,
    db:   Session = Depends(get_db),
    current_user: dict = Depends(require_advisor_or_admin),
):
    existing = db.query(Application).filter(Application.customer_ref == data.customer_ref).first()
    if existing:
        raise HTTPException(
            status_code=http_status.HTTP_409_CONFLICT,
            detail="Customer reference already exists",
        )

    try:
        app = Application(**data.model_dump(), created_by=current_user.get("user_id"))
        db.add(app)
        db.flush()
        response = _to_application_out(app, None)
        db.add(
            AuditLog(
                user_id=current_user.get("user_id"),
                action="CREATE",
                entity="applications",
                entity_id=response.id,
                details={"customer_ref": data.customer_ref, "status": data.status},
            )
        )
        db.commit()
    except IntegrityError as exc:
        try:
            db.rollback()
        except SQLAlchemyError:
            pass
        raise HTTPException(
            status_code=http_status.HTTP_409_CONFLICT,
            detail="Customer reference already exists",
        ) from exc
    except SQLAlchemyError as exc:
        try:
            db.rollback()
        except SQLAlchemyError:
            pass
        raise HTTPException(
            status_code=http_status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=(
                "Could not confirm whether the application was saved due to a database error. "
                "Please check existing applications before retrying."
            ),
        ) from exc

    return response


@router.get("/{app_id}", response_model=ApplicationOut)
def get_application(
    app_id: int,
    db:     Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    app = db.query(Application).filter(Application.id == app_id, Application.is_active == True).first()
    if not app:
        raise HTTPException(status_code=404, detail="Application not found")
    latest_map = _fetch_latest_predictions(db, [app.id])
    return _to_application_out(app, latest_map.get(app.id))


@router.put("/{app_id}", response_model=ApplicationOut)
def update_application(
    app_id: int,
    data:   ApplicationUpdate,
    db:     Session = Depends(get_db),
    current_user: dict = Depends(require_advisor_or_admin),
):
    app = db.query(Application).filter(Application.id == app_id, Application.is_active == True).first()
    if not app:
        raise HTTPException(status_code=404, detail="Application not found")

    update_data = data.model_dump(exclude_unset=True)
    status_reason = update_data.pop("status_reason", None)
    if "customer_ref" in update_data and update_data["customer_ref"] != app.customer_ref:
        conflict = (
            db.query(Application)
            .filter(Application.customer_ref == update_data["customer_ref"], Application.id != app_id)
            .first()
        )
        if conflict:
            raise HTTPException(
                status_code=http_status.HTTP_409_CONFLICT,
                detail="Customer reference already exists",
            )

    changed_fields = [key for key, val in update_data.items() if getattr(app, key) != val]
    if "status" in changed_fields and not status_reason:
        raise HTTPException(
            status_code=http_status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="A valid status_reason code is required when changing application status.",
        )

    if not changed_fields:
        latest_map = _fetch_latest_predictions(db, [app.id])
        return _to_application_out(app, latest_map.get(app.id))

    for key in changed_fields:
        setattr(app, key, update_data[key])

    audit_details = {"changed_fields": changed_fields}
    if "status" in changed_fields:
        audit_details["status_reason"] = status_reason

    try:
        db.flush()
        latest_map = _fetch_latest_predictions(db, [app_id])
        response = _to_application_out(app, latest_map.get(app_id))
        db.add(
            AuditLog(
                user_id=current_user.get("user_id"),
                action="UPDATE",
                entity="applications",
                entity_id=app_id,
                details=audit_details,
            )
        )
        db.commit()
    except IntegrityError as exc:
        try:
            db.rollback()
        except SQLAlchemyError:
            pass
        raise HTTPException(
            status_code=http_status.HTTP_409_CONFLICT,
            detail="Customer reference already exists",
        ) from exc
    except SQLAlchemyError as exc:
        try:
            db.rollback()
        except SQLAlchemyError:
            pass
        raise HTTPException(
            status_code=http_status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=(
                "Could not confirm whether the application update was saved due to a database error. "
                "Please check the application record before retrying."
            ),
        ) from exc

    return response


@router.delete("/{app_id}")
def delete_application(
    app_id: int,
    db:     Session = Depends(get_db),
    current_user: dict = Depends(require_advisor_or_admin),
):
    app = db.query(Application).filter(Application.id == app_id, Application.is_active == True).first()
    if not app:
        raise HTTPException(status_code=404, detail="Application not found")

    deleted_id = int(app_id)
    deleted_ref = app.customer_ref
    try:
        app.is_active = False   # soft delete
        db.add(
            AuditLog(
                user_id=current_user.get("user_id"),
                action="DELETE",
                entity="applications",
                entity_id=deleted_id,
                details={"customer_ref": deleted_ref},
            )
        )
        db.commit()
    except SQLAlchemyError as exc:
        try:
            db.rollback()
        except SQLAlchemyError:
            pass
        raise HTTPException(
            status_code=http_status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=(
                "Could not confirm whether the application deletion was saved due to a database error. "
                "Please check the application record before retrying."
            ),
        ) from exc
    return {"message": f"Application {deleted_id} deleted"}


@router.get("/{app_id}/predictions")
def get_predictions_for_application(
    app_id: int,
    db:     Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    preds = (
        db.query(Prediction)
        .filter(Prediction.application_id == app_id)
        .order_by(Prediction.predicted_at.desc(), Prediction.id.desc())
        .all()
    )
    return preds
