import csv
import json
import math
import os
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi import APIRouter, Depends, Response
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from backend.auth.jwt_handler import get_current_user
from backend.model_config import THRESHOLD as CURRENT_THRESHOLD
from backend.models.application import Application
from backend.models.prediction import Prediction
from database import get_db

router = APIRouter(prefix="/analytics", tags=["Analytics"])

PROJECT_ROOT = Path(__file__).parent.parent.parent
SYNTHETIC_REF_PREFIX = "SYNTH-M%"
SYNTHETIC_RESULT_PREFIX = "[SYNTHETIC DEMO]%"
DEMO_REF_PREFIX = "DEMO-%"
OMITTED_CLASSIFIERS = ["Logistic Regression", "SVM", "Decision Tree", "LightGBM"]


def _count_demo_records(db: Session) -> tuple[int, int]:
    """Count active synthetic local-demo applications and linked predictions."""
    demo_app_ids = db.query(Application.id).filter(
        Application.is_active == True,
        Application.customer_ref.like(DEMO_REF_PREFIX),
    )
    demo_app_count = demo_app_ids.count()
    demo_pred_count = (
        db.query(Prediction)
        .filter(
            Prediction.application_id.in_(demo_app_ids),
            or_(
                Prediction.result_text.is_(None),
                ~Prediction.result_text.like(SYNTHETIC_RESULT_PREFIX),
            ),
        )
        .count()
    )
    return int(demo_app_count), int(demo_pred_count)


def _live_predictions_query(db: Session):
    """Return predictions excluding optional synthetic classroom-demo rows."""
    synth_app_ids = db.query(Application.id).filter(
        Application.customer_ref.like(SYNTHETIC_REF_PREFIX)
    )
    return db.query(Prediction).filter(
        or_(
            Prediction.result_text.is_(None),
            ~Prediction.result_text.like(SYNTHETIC_RESULT_PREFIX),
        ),
        or_(
            Prediction.application_id.is_(None),
            ~Prediction.application_id.in_(synth_app_ids),
        ),
    )


def _live_applications_query(db: Session):
    """Return active applications excluding optional synthetic classroom-demo rows."""
    return db.query(Application).filter(
        Application.is_active == True,
        ~Application.customer_ref.like(SYNTHETIC_REF_PREFIX),
    )


@router.get("/summary")
def get_summary(
    response: Response,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    response.headers["Cache-Control"] = "no-store"
    apps_q = _live_applications_query(db)
    preds_q = _live_predictions_query(db)

    total_apps = apps_q.count()
    total_preds = preds_q.count()
    demo_app_count, demo_pred_count = _count_demo_records(db)

    if total_preds > 0:
        flagged_preds = preds_q.filter(Prediction.prediction == 1).count()
        avg_prob = (
            preds_q.with_entities(func.avg(Prediction.default_probability)).scalar()
            or 0.0
        )
        flagged_share_pct = round(flagged_preds / total_preds * 100, 2)
        avg_model_prob = round(float(avg_prob), 4)
    else:
        flagged_preds = 0
        flagged_share_pct = None
        avg_model_prob = None

    status_counts = {}
    for status in ["pending", "approved", "rejected", "review"]:
        status_counts[status] = apps_q.filter(Application.status == status).count()

    return {
        "total_applications": total_apps,
        "total_predictions": total_preds,
        "flagged_predictions": flagged_preds,
        "flagged_share_pct": flagged_share_pct,
        "avg_model_probability": avg_model_prob,
        "threshold": CURRENT_THRESHOLD,
        "outcomes_available": False,
        "status_breakdown": status_counts,
        "has_synthetic_demo": bool(demo_app_count > 0 or demo_pred_count > 0),
        "synthetic_application_count": demo_app_count,
        "synthetic_prediction_count": demo_pred_count,
    }


@router.get("/monthly-predictions")
def get_monthly_predictions(
    response: Response,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """Month-wise stats from stored prediction rows (excluding legacy SYNTH-M* rows)."""
    response.headers["Cache-Control"] = "no-store"
    preds = _live_predictions_query(db).order_by(Prediction.predicted_at).all()
    if not preds:
        return {
            "monthly": [],
            "has_data": False,
            "threshold": CURRENT_THRESHOLD,
            "outcomes_available": False,
            "has_synthetic_demo": False,
            "synthetic_prediction_count": 0,
        }

    app_ids = sorted({p.application_id for p in preds if p.application_id is not None})
    app_refs = {}
    if app_ids:
        app_refs = {
            row[0]: row[1]
            for row in db.query(Application.id, Application.customer_ref)
            .filter(Application.id.in_(app_ids))
            .all()
        }

    buckets = defaultdict(list)
    for p in preds:
        key = p.predicted_at.strftime("%Y-%m") if p.predicted_at else "Unknown"
        buckets[key].append(p)

    sorted_keys = sorted(k for k in buckets if k != "Unknown")
    if "Unknown" in buckets:
        sorted_keys.append("Unknown")

    monthly = []
    total_demo_preds = 0
    for key in sorted_keys:
        ps = buckets[key]
        label = (
            "Unknown"
            if key == "Unknown"
            else datetime.strptime(key, "%Y-%m").strftime("%b %Y")
        )
        total = len(ps)
        flagged = sum(1 for p in ps if p.prediction == 1)
        below_threshold = total - flagged
        probs = [float(p.default_probability) for p in ps if p.default_probability is not None]
        avg_prob = sum(probs) / len(probs) if probs else 0.0
        synth_in_bucket = sum(
            1
            for p in ps
            if p.application_id is not None
            and str(app_refs.get(p.application_id) or "").startswith("DEMO-")
        )
        total_demo_preds += synth_in_bucket

        monthly.append({
            "month": label,
            "total": total,
            "flagged": flagged,
            "below_threshold": below_threshold,
            "flagged_share_pct": round(flagged / total * 100, 2) if total > 0 else 0.0,
            "avg_prob": round(avg_prob, 4),
            "synthetic_count": synth_in_bucket,
        })

    return {
        "monthly": monthly,
        "has_data": True,
        "threshold": CURRENT_THRESHOLD,
        "outcomes_available": False,
        "has_synthetic_demo": total_demo_preds > 0,
        "synthetic_prediction_count": total_demo_preds,
    }


@router.get("/threshold-curves")
def get_threshold_curves(current_user: dict = Depends(get_current_user)):
    """Offline validation threshold curves grouped by candidate Model."""
    csv_file = PROJECT_ROOT / "phase3_exposure_primary_threshold_curves.csv"
    base_meta = {
        "is_offline_validation": True,
        "describes_app_model": False,
        "app_model_threshold": CURRENT_THRESHOLD,
        "scenario": "LGD 40% / Profit 5%",
        "assumptions": {
            "lgd": 0.40,
            "profit_margin": 0.05,
            "hypothetical": True,
            "stakeholder_approved": False,
        },
        "units": "source-dataset units",
        "omitted_models": OMITTED_CLASSIFIERS,
    }
    if not csv_file.exists():
        return {**base_meta, "error": "Data file not found", "models": []}

    grouped = defaultdict(list)
    model_order = []
    with open(csv_file, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            model_name = (row.get("Model") or "").strip()
            if not model_name:
                continue
            if model_name not in grouped:
                model_order.append(model_name)
            grouped[model_name].append({
                "threshold": round(float(row["Threshold"]), 4),
                "fn_cost": float(row["FN Cost"]),
                "fp_cost": float(row["FP Cost"]),
                "total_cost": float(row["Total Cost"]),
                "tn": int(float(row["TN"])),
                "fp": int(float(row["FP"])),
                "fn": int(float(row["FN"])),
                "tp": int(float(row["TP"])),
                "recall": float(row["Recall"]),
                "precision": float(row["Precision"]),
                "f1_score": float(row["F1-score"]),
                "accuracy": float(row["Accuracy"]),
            })

    models_payload = []
    for model_name in model_order:
        points = sorted(grouped[model_name], key=lambda pt: pt["threshold"])
        min_pt = min(points, key=lambda pt: pt["total_cost"])
        models_payload.append({
            "model": model_name,
            "minimum": {
                "threshold": min_pt["threshold"],
                "total_cost": min_pt["total_cost"],
                "fn_cost": min_pt["fn_cost"],
                "fp_cost": min_pt["fp_cost"],
                "recall": min_pt["recall"],
                "precision": min_pt["precision"],
            },
            "points": points,
        })

    return {**base_meta, "models": models_payload}


@router.get("/precision-recall")
def get_precision_recall_curves(current_user: dict = Depends(get_current_user)):
    """Sampled offline validation precision-recall points grouped by candidate Model."""
    csv_file = PROJECT_ROOT / "phase3_exposure_primary_threshold_curves.csv"
    base_meta = {
        "is_offline_validation": True,
        "describes_app_model": False,
        "app_model_threshold": CURRENT_THRESHOLD,
        "independent_test_result": False,
        "sampling_note": "Sampled at discrete thresholds (0.01 to 0.99) from saved validation CSV rows only.",
        "units": "dimensionless proportion (0.0 to 1.0)",
        "omitted_models": OMITTED_CLASSIFIERS,
    }
    if not csv_file.exists():
        return {**base_meta, "error": "Data file not found", "models": []}

    grouped = defaultdict(list)
    model_order = []
    with open(csv_file, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            model_name = (row.get("Model") or "").strip()
            if not model_name:
                continue
            if model_name not in grouped:
                model_order.append(model_name)
            grouped[model_name].append({
                "threshold": round(float(row["Threshold"]), 4),
                "recall": float(row["Recall"]),
                "precision": float(row["Precision"]),
            })

    models_payload = []
    for model_name in model_order:
        points = sorted(grouped[model_name], key=lambda pt: pt["threshold"])
        models_payload.append({
            "model": model_name,
            "sample_count": len(points),
            "points": points,
        })

    return {**base_meta, "models": models_payload}


@router.get("/cost-scenarios")
def get_cost_scenarios(current_user: dict = Depends(get_current_user)):
    """Offline validation scenario comparison parsed by Scenario and Model."""
    csv_file = PROJECT_ROOT / "phase3_exposure_cost_results_all_scenarios.csv"
    base_meta = {
        "is_offline_validation": True,
        "describes_app_model": False,
        "app_model_threshold": CURRENT_THRESHOLD,
        "units": "source-dataset units",
        "hypothetical": True,
        "stakeholder_approved": False,
        "omitted_models": OMITTED_CLASSIFIERS,
    }
    if not csv_file.exists():
        return {**base_meta, "error": "Data file not found", "scenarios": [], "models": [], "results": []}

    results = []
    scenarios_map = {}
    models_order = []

    with open(csv_file, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            scenario_name = (row.get("Scenario") or "").strip()
            model_name = (row.get("Model") or "").strip()
            if not scenario_name or not model_name:
                continue
            lgd = float(row["LGD"])
            profit_margin = float(row["Profit Margin"])
            if scenario_name not in scenarios_map:
                scenarios_map[scenario_name] = {
                    "scenario": scenario_name,
                    "lgd": lgd,
                    "profit_margin": profit_margin,
                }
            if model_name not in models_order:
                models_order.append(model_name)
            results.append({
                "scenario": scenario_name,
                "model": model_name,
                "lgd": lgd,
                "profit_margin": profit_margin,
                "threshold": round(float(row["Threshold"]), 4),
                "fn_cost": float(row["FN Cost"]),
                "fp_cost": float(row["FP Cost"]),
                "total_cost": float(row["Total Cost"]),
                "tn": int(float(row["TN"])),
                "fp": int(float(row["FP"])),
                "fn": int(float(row["FN"])),
                "tp": int(float(row["TP"])),
                "recall": float(row["Recall"]),
                "precision": float(row["Precision"]),
                "f1_score": float(row["F1-score"]),
                "accuracy": float(row["Accuracy"]),
            })

    scenarios_sorted = sorted(
        scenarios_map.values(),
        key=lambda s: (s["lgd"], s["profit_margin"]),
    )

    sample_row = results[0] if results else None
    validation_rows = (
        sample_row["tn"] + sample_row["fp"] + sample_row["fn"] + sample_row["tp"]
        if sample_row is not None
        else None
    )
    cost_assumptions = {
        "primary_scenario": "LGD 40% / Profit 5%",
        "fn_rule": "sum(AMT_CREDIT for false negatives) * LGD",
        "fp_rule": "sum(AMT_CREDIT for false positives) * Profit Margin",
        "tp_tn_cost": 0,
        "total_cost_formula": "Total Cost = FN Cost + FP Cost",
        "exposure_field": "AMT_CREDIT",
        "lgd_values": sorted({s["lgd"] for s in scenarios_sorted}),
        "profit_margin_values": sorted({s["profit_margin"] for s in scenarios_sorted}),
        "cost_units": "aggregated source-dataset units (currency denomination not established)",
        "rate_units": "dimensionless proportion (displayed as %)",
        "dataset": "application_train.csv (validation split)",
        "validation_row_count": validation_rows,
        "candidate_models": models_order,
        "hypothetical": base_meta["hypothetical"],
        "stakeholder_approved": base_meta["stakeholder_approved"],
    }

    return {
        **base_meta,
        "scenarios": scenarios_sorted,
        "models": models_order,
        "results": results,
        "cost_assumptions": cost_assumptions,
    }


@router.get("/cost-pivot")
def get_cost_pivot(current_user: dict = Depends(get_current_user)):
    csv_file = PROJECT_ROOT / "phase3_exposure_cost_scenario_pivot.csv"
    base_meta = {
        "is_offline_validation": True,
        "describes_app_model": False,
        "app_model_threshold": CURRENT_THRESHOLD,
        "units": "source-dataset units",
        "hypothetical": True,
        "stakeholder_approved": False,
    }
    if not csv_file.exists():
        return {**base_meta, "error": "Data file not found", "data": []}
    rows = []
    with open(csv_file, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            parsed = {"Scenario": row["Scenario"]}
            for k, v in row.items():
                if k != "Scenario":
                    parsed[k] = float(v)
            rows.append(parsed)
    return {**base_meta, "data": rows}


@router.get("/recent-predictions")
def get_recent_predictions(
    response: Response,
    limit: int = 10,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    response.headers["Cache-Control"] = "no-store"
    preds = (
        _live_predictions_query(db)
        .order_by(Prediction.predicted_at.desc(), Prediction.id.desc())
        .limit(limit)
        .all()
    )
    app_ids = sorted({p.application_id for p in preds if p.application_id is not None})
    app_refs = {}
    if app_ids:
        app_refs = {
            row[0]: row[1]
            for row in db.query(Application.id, Application.customer_ref)
            .filter(Application.id.in_(app_ids))
            .all()
        }
    return [
        {
            "id": p.id,
            "application_id": p.application_id,
            "customer_ref": app_refs.get(p.application_id) if p.application_id is not None else None,
            "is_synthetic_demo": bool(
                p.application_id is not None
                and str(app_refs.get(p.application_id) or "").startswith("DEMO-")
            ),
            "default_probability": p.default_probability,
            "threshold_used": p.threshold_used,
            "prediction": p.prediction,
            "result_text": p.result_text,
            "predicted_at": p.predicted_at.isoformat() if p.predicted_at else None,
        }
        for p in preds
    ]


COMPARISON_ARTIFACT_PATHS = {
    "summary": PROJECT_ROOT / "classifier_comparison_summary.csv",
    "all_scenarios": PROJECT_ROOT / "classifier_comparison_all_scenarios.csv",
    "threshold_curves": PROJECT_ROOT / "classifier_comparison_threshold_curves.csv",
    "metadata": PROJECT_ROOT / "classifier_comparison_metadata.json",
}

SUBGROUP_ARTIFACT_PATHS = {
    "metrics": PROJECT_ROOT / "classifier_comparison_subgroup_metrics.csv",
    "metadata": PROJECT_ROOT / "classifier_comparison_subgroup_metadata.json",
}

HOLDOUT_ARTIFACT_PATHS = {
    "summary": PROJECT_ROOT / "classifier_comparison_holdout_summary.csv",
    "subgroup": PROJECT_ROOT / "classifier_comparison_holdout_subgroup_metrics.csv",
    "note": PROJECT_ROOT / "CLASSIFIER_COMPARISON_HOLDOUT_NOTE.md",
}

FORBIDDEN_ROW_LEVEL_COLUMNS = {"SK_ID_CURR", "DAYS_BIRTH", "DAYS_EMPLOYED", "AMT_CREDIT"}


def _finite_float_or_none(value) -> float | None:
    if value is None or value == "":
        return None
    parsed = float(value)
    if not math.isfinite(parsed):
        raise ValueError("Non-finite numeric value in comparison artifact")
    return parsed


@router.get("/classifier-comparison")
def get_classifier_comparison(current_user: dict = Depends(get_current_user)):
    """Offline evaluation-only 4-classifier comparison served from saved aggregate artifacts."""
    base_meta = {
        "is_offline_validation": True,
        "describes_app_model": False,
        "is_evaluation_only": True,
        "app_model_threshold": CURRENT_THRESHOLD,
        "units": "source-dataset units",
    }

    if any(not p.is_file() for p in COMPARISON_ARTIFACT_PATHS.values()):
        return {
            **base_meta,
            "error": "Classifier comparison data unavailable",
            "classifier_families": [],
            "summary": [],
            "models": [],
            "scenarios": [],
            "scenario_results": [],
        }

    try:
        metadata = json.loads(
            COMPARISON_ARTIFACT_PATHS["metadata"].read_text(encoding="utf-8")
        )
        if not isinstance(metadata, dict):
            raise ValueError("Metadata must be a JSON object")

        summary = []
        with COMPARISON_ARTIFACT_PATHS["summary"].open(newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                model_name = (row.get("Model") or "").strip()
                classifier_name = (row.get("Classifier") or "").strip()
                if not model_name or not classifier_name:
                    continue
                summary.append({
                    "classifier": classifier_name,
                    "model": model_name,
                    "variant": (row.get("Variant") or "").strip(),
                    "dataset": (row.get("Dataset") or "").strip(),
                    "split": (row.get("Split") or "").strip(),
                    "validation_rows": int(float(row["Validation Rows"])),
                    "positive_rate": _finite_float_or_none(row["Positive Rate"]),
                    "primary_scenario": (row.get("Primary Scenario") or "").strip(),
                    "threshold": round(_finite_float_or_none(row["Threshold"]), 4),
                    "total_cost": _finite_float_or_none(row["Total Cost"]),
                    "fn_cost": _finite_float_or_none(row["FN Cost"]),
                    "fp_cost": _finite_float_or_none(row["FP Cost"]),
                    "recall": _finite_float_or_none(row["Recall"]),
                    "precision": _finite_float_or_none(row["Precision"]),
                    "f1_score": _finite_float_or_none(row["F1-score"]),
                    "accuracy": _finite_float_or_none(row["Accuracy"]),
                    "tn": int(float(row["TN"])),
                    "fp": int(float(row["FP"])),
                    "fn": int(float(row["FN"])),
                    "tp": int(float(row["TP"])),
                    "roc_auc": _finite_float_or_none(row["ROC-AUC"]),
                    "average_precision": _finite_float_or_none(row["Average Precision"]),
                })

        grouped_curves = defaultdict(list)
        model_meta = {}
        model_order = []
        with COMPARISON_ARTIFACT_PATHS["threshold_curves"].open(newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                model_name = (row.get("Model") or "").strip()
                classifier_name = (row.get("Classifier") or "").strip()
                if not model_name or not classifier_name:
                    continue
                if model_name not in grouped_curves:
                    model_order.append(model_name)
                    model_meta[model_name] = {
                        "classifier": classifier_name,
                        "variant": (row.get("Variant") or "").strip(),
                    }
                grouped_curves[model_name].append({
                    "threshold": round(_finite_float_or_none(row["Threshold"]), 4),
                    "fn_cost": _finite_float_or_none(row["FN Cost"]),
                    "fp_cost": _finite_float_or_none(row["FP Cost"]),
                    "total_cost": _finite_float_or_none(row["Total Cost"]),
                    "tn": int(float(row["TN"])),
                    "fp": int(float(row["FP"])),
                    "fn": int(float(row["FN"])),
                    "tp": int(float(row["TP"])),
                    "recall": _finite_float_or_none(row["Recall"]),
                    "precision": _finite_float_or_none(row["Precision"]),
                    "f1_score": _finite_float_or_none(row["F1-score"]),
                    "accuracy": _finite_float_or_none(row["Accuracy"]),
                })

        models_payload = []
        for model_name in model_order:
            points = sorted(grouped_curves[model_name], key=lambda pt: pt["threshold"])
            min_pt = min(points, key=lambda pt: pt["total_cost"])
            models_payload.append({
                "classifier": model_meta[model_name]["classifier"],
                "model": model_name,
                "variant": model_meta[model_name]["variant"],
                "sample_count": len(points),
                "minimum": {
                    "threshold": min_pt["threshold"],
                    "total_cost": min_pt["total_cost"],
                    "fn_cost": min_pt["fn_cost"],
                    "fp_cost": min_pt["fp_cost"],
                    "recall": min_pt["recall"],
                    "precision": min_pt["precision"],
                    "f1_score": min_pt["f1_score"],
                    "accuracy": min_pt["accuracy"],
                },
                "points": points,
            })

        scenario_results = []
        scenarios_map = {}
        with COMPARISON_ARTIFACT_PATHS["all_scenarios"].open(newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                scenario_name = (row.get("Scenario") or "").strip()
                model_name = (row.get("Model") or "").strip()
                classifier_name = (row.get("Classifier") or "").strip()
                if not scenario_name or not model_name or not classifier_name:
                    continue
                lgd = _finite_float_or_none(row["LGD"])
                profit_margin = _finite_float_or_none(row["Profit Margin"])
                if scenario_name not in scenarios_map:
                    scenarios_map[scenario_name] = {
                        "scenario": scenario_name,
                        "lgd": lgd,
                        "profit_margin": profit_margin,
                    }
                scenario_results.append({
                    "scenario": scenario_name,
                    "lgd": lgd,
                    "profit_margin": profit_margin,
                    "classifier": classifier_name,
                    "model": model_name,
                    "variant": (row.get("Variant") or "").strip(),
                    "threshold": round(_finite_float_or_none(row["Threshold"]), 4),
                    "fn_cost": _finite_float_or_none(row["FN Cost"]),
                    "fp_cost": _finite_float_or_none(row["FP Cost"]),
                    "total_cost": _finite_float_or_none(row["Total Cost"]),
                    "tn": int(float(row["TN"])),
                    "fp": int(float(row["FP"])),
                    "fn": int(float(row["FN"])),
                    "tp": int(float(row["TP"])),
                    "recall": _finite_float_or_none(row["Recall"]),
                    "precision": _finite_float_or_none(row["Precision"]),
                    "f1_score": _finite_float_or_none(row["F1-score"]),
                    "accuracy": _finite_float_or_none(row["Accuracy"]),
                })

        if not summary or not models_payload or not scenario_results:
            raise ValueError("Empty classifier comparison artifact")
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
        return {
            **base_meta,
            "error": "Classifier comparison data unavailable",
            "classifier_families": [],
            "summary": [],
            "models": [],
            "scenarios": [],
            "scenario_results": [],
        }

    scenarios_sorted = sorted(
        scenarios_map.values(),
        key=lambda s: (s["lgd"], s["profit_margin"]),
    )
    classifier_families = list(dict.fromkeys(item["classifier"] for item in summary))

    return {
        **base_meta,
        "classifier_families": classifier_families,
        "distinction_from_live_model": metadata.get("distinction_from_live_model"),
        "dataset": metadata.get("dataset"),
        "features": metadata.get("features"),
        "cost_assumptions": metadata.get("cost_assumptions"),
        "candidates": metadata.get("candidates"),
        "environment": metadata.get("environment"),
        "summary": summary,
        "models": models_payload,
        "scenarios": scenarios_sorted,
        "scenario_results": scenario_results,
    }


@router.get("/subgroup-diagnostics")
def get_subgroup_diagnostics(current_user: dict = Depends(get_current_user)):
    """Offline exploratory subgroup diagnostics by CODE_GENDER from aggregate artifacts."""
    base_meta = {
        "is_offline_validation": True,
        "describes_app_model": False,
        "is_exploratory_diagnostic": True,
        "is_fairness_certification": False,
        "app_model_threshold": CURRENT_THRESHOLD,
    }

    if any(not p.is_file() for p in SUBGROUP_ARTIFACT_PATHS.values()):
        return {
            **base_meta,
            "error": "Offline subgroup diagnostics unavailable",
            "models": [],
            "rows": [],
        }

    try:
        metadata = json.loads(
            SUBGROUP_ARTIFACT_PATHS["metadata"].read_text(encoding="utf-8")
        )
        if not isinstance(metadata, dict):
            raise ValueError("Subgroup metadata must be a JSON object")

        raw_subgroup = metadata.get("subgroup")
        if not isinstance(raw_subgroup, dict):
            raise ValueError("Missing subgroup metadata")
        min_support = int(raw_subgroup.get("minimum_group_support", 100))

        sanitized_suppressed = [
            {
                "group": str(entry.get("group") or ""),
                "suppressed": True,
                "reason": str(
                    entry.get("reason")
                    or f"Insufficient support (< {min_support} validation cases)"
                ),
            }
            for entry in (raw_subgroup.get("suppressed_groups") or [])
            if isinstance(entry, dict)
        ]
        sanitized_subgroup = {
            "field": str(raw_subgroup.get("field") or "CODE_GENDER"),
            "minimum_group_support": min_support,
            "categories_observed": list(raw_subgroup.get("categories_observed") or []),
            "suppressed_groups": sanitized_suppressed,
            "suppression_policy": str(raw_subgroup.get("suppression_policy") or ""),
        }

        rows = []
        grouped_models = defaultdict(list)
        model_order = []
        model_meta = {}

        with SUBGROUP_ARTIFACT_PATHS["metrics"].open(newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            fieldnames = set(reader.fieldnames or [])
            if FORBIDDEN_ROW_LEVEL_COLUMNS.intersection(fieldnames):
                raise ValueError("Unexpected row-level column in subgroup CSV")

            for row in reader:
                classifier_name = (row.get("Classifier") or "").strip()
                model_name = (row.get("Model") or "").strip()
                group_val = (row.get("Subgroup Value") or "").strip()
                if not classifier_name or not model_name or not group_val:
                    continue

                threshold = round(_finite_float_or_none(row["Threshold"]), 4)
                primary_scenario = (row.get("Primary Scenario") or "").strip()
                variant = (row.get("Variant") or "").strip()
                subgroup_field = (row.get("Subgroup Field") or "").strip()

                raw_suppressed = str(row.get("Suppressed") or "").strip().lower() == "true"
                raw_cases_str = (row.get("Validation Cases") or "").strip()
                raw_cases = int(float(raw_cases_str)) if raw_cases_str else None
                is_suppressed = raw_suppressed or raw_cases is None or raw_cases < min_support

                if is_suppressed:
                    item = {
                        "classifier": classifier_name,
                        "model": model_name,
                        "variant": variant,
                        "primary_scenario": primary_scenario,
                        "threshold": threshold,
                        "subgroup_field": subgroup_field,
                        "subgroup_value": group_val,
                        "suppressed": True,
                        "support_status": f"Suppressed (insufficient support: < {min_support} cases)",
                        "suppression_reason": (
                            (row.get("Suppression Reason") or "").strip()
                            or f"Fewer than {min_support} validation cases"
                        ),
                        "validation_cases": None,
                        "positive_outcomes": None,
                        "negative_outcomes": None,
                        "positive_outcome_rate": None,
                        "positive_prediction_rate": None,
                        "recall": None,
                        "false_negative_rate": None,
                        "false_positive_rate": None,
                        "precision": None,
                        "tp": None,
                        "tn": None,
                        "fp": None,
                        "fn": None,
                    }
                else:
                    pos_outcomes = int(float(row["Positive Outcomes"]))
                    neg_outcomes = int(float(row["Negative Outcomes"]))
                    if pos_outcomes + neg_outcomes != raw_cases:
                        raise ValueError("Subgroup outcome counts do not reconcile")
                    item = {
                        "classifier": classifier_name,
                        "model": model_name,
                        "variant": variant,
                        "primary_scenario": primary_scenario,
                        "threshold": threshold,
                        "subgroup_field": subgroup_field,
                        "subgroup_value": group_val,
                        "suppressed": False,
                        "support_status": f"Reported ({raw_cases:,} cases)",
                        "suppression_reason": None,
                        "validation_cases": raw_cases,
                        "positive_outcomes": pos_outcomes,
                        "negative_outcomes": neg_outcomes,
                        "positive_outcome_rate": round(pos_outcomes / raw_cases, 6),
                        "positive_prediction_rate": _finite_float_or_none(
                            row["Positive Prediction Rate"]
                        ),
                        "recall": _finite_float_or_none(row["Recall (TPR)"]),
                        "false_negative_rate": _finite_float_or_none(
                            row["False Negative Rate"]
                        ),
                        "false_positive_rate": _finite_float_or_none(
                            row["False Positive Rate"]
                        ),
                        "precision": _finite_float_or_none(row["Precision"]),
                        "tp": int(float(row["TP"])),
                        "tn": int(float(row["TN"])),
                        "fp": int(float(row["FP"])),
                        "fn": int(float(row["FN"])),
                    }

                rows.append(item)
                if model_name not in grouped_models:
                    model_order.append(model_name)
                    model_meta[model_name] = {
                        "classifier": classifier_name,
                        "model": model_name,
                        "variant": variant,
                        "primary_scenario": primary_scenario,
                        "threshold": threshold,
                    }
                grouped_models[model_name].append(item)

        if not rows:
            raise ValueError("No subgroup diagnostic rows found")
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
        return {
            **base_meta,
            "error": "Offline subgroup diagnostics unavailable",
            "models": [],
            "rows": [],
        }

    models_payload = [
        {**model_meta[m_name], "groups": grouped_models[m_name]}
        for m_name in model_order
    ]

    suppressed_names = {entry["group"] for entry in sanitized_suppressed if entry.get("group")}
    sanitized_limitations = []
    for lim in (metadata.get("limitations") or []):
        lim_str = str(lim)
        if any(name in lim_str for name in suppressed_names) or "case)" in lim_str.lower():
            sanitized_limitations.append(
                f"Subgroups with fewer than {min_support} validation cases are suppressed without exposing counts or metrics."
            )
        else:
            sanitized_limitations.append(lim_str)

    return {
        **base_meta,
        "diagnostic_classification": metadata.get("diagnostic_classification"),
        "dataset": metadata.get("dataset"),
        "subgroup": sanitized_subgroup,
        "primary_cost_scenario": metadata.get("primary_cost_scenario"),
        "thresholds_by_model": metadata.get("thresholds_by_model"),
        "candidates": metadata.get("candidates"),
        "limitations": sanitized_limitations,
        "models": models_payload,
        "rows": rows,
    }


@router.get("/classifier-comparison-holdout")
def get_classifier_comparison_holdout(current_user: dict = Depends(get_current_user)):
    """Independent 20% held-out evaluation of the offline classifier candidates."""
    base_meta = {
        "is_offline_validation": False,
        "is_independent_holdout": True,
        "describes_app_model": False,
        "is_exploratory_diagnostic": True,
        "is_fairness_certification": False,
        "app_model_threshold": CURRENT_THRESHOLD,
        "units": "source-dataset units",
    }

    if any(not p.is_file() for p in HOLDOUT_ARTIFACT_PATHS.values()):
        return {
            **base_meta,
            "error": "Held-out evaluation data unavailable",
            "classifier_families": [],
            "summary": [],
            "models": [],
            "subgroup_rows": [],
        }

    try:
        note_text = HOLDOUT_ARTIFACT_PATHS["note"].read_text(encoding="utf-8")
        if "61,503" not in note_text or "random_state=42" not in note_text:
            raise ValueError("Holdout methodology note missing expected split context")

        summary = []
        with HOLDOUT_ARTIFACT_PATHS["summary"].open(newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            if FORBIDDEN_ROW_LEVEL_COLUMNS.intersection(set(reader.fieldnames or [])):
                raise ValueError("Unexpected row-level column in holdout summary CSV")
            for row in reader:
                classifier_name = (row.get("Classifier") or "").strip()
                model_name = (row.get("Model") or "").strip()
                if not classifier_name or not model_name:
                    continue
                holdout_rows = int(float(row["Holdout Rows"]))
                if holdout_rows <= 0:
                    raise ValueError("Invalid holdout row count")
                summary.append({
                    "classifier": classifier_name,
                    "model": model_name,
                    "variant": (row.get("Variant") or "").strip(),
                    "dataset": (row.get("Dataset") or "").strip(),
                    "split": (row.get("Split") or "").strip(),
                    "holdout_rows": holdout_rows,
                    "positive_rate": _finite_float_or_none(row["Positive Rate"]),
                    "primary_scenario": (row.get("Primary Scenario") or "").strip(),
                    "threshold": round(_finite_float_or_none(row["Threshold"]), 4),
                    "threshold_source": (row.get("Threshold Source") or "").strip(),
                    "total_cost": _finite_float_or_none(row["Total Cost"]),
                    "fn_cost": _finite_float_or_none(row["FN Cost"]),
                    "fp_cost": _finite_float_or_none(row["FP Cost"]),
                    "recall": _finite_float_or_none(row["Recall"]),
                    "precision": _finite_float_or_none(row["Precision"]),
                    "f1_score": _finite_float_or_none(row["F1-score"]),
                    "accuracy": _finite_float_or_none(row["Accuracy"]),
                    "tn": int(float(row["TN"])),
                    "fp": int(float(row["FP"])),
                    "fn": int(float(row["FN"])),
                    "tp": int(float(row["TP"])),
                    "roc_auc": _finite_float_or_none(row["ROC-AUC"]),
                    "average_precision": _finite_float_or_none(row["Average Precision"]),
                })

        if not summary:
            raise ValueError("Holdout summary CSV is empty")
        expected_holdout_rows = summary[0]["holdout_rows"]
        if any(item["holdout_rows"] != expected_holdout_rows for item in summary):
            raise ValueError("Inconsistent holdout row counts across models")
        if f"{expected_holdout_rows:,}" not in note_text:
            raise ValueError("Holdout summary row count does not match methodology note")

        min_support = 100
        subgroup_rows = []
        grouped_models = defaultdict(list)
        model_order = []
        model_meta = {}
        suppressed_names = []

        with HOLDOUT_ARTIFACT_PATHS["subgroup"].open(newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            if FORBIDDEN_ROW_LEVEL_COLUMNS.intersection(set(reader.fieldnames or [])):
                raise ValueError("Unexpected row-level column in holdout subgroup CSV")
            for row in reader:
                classifier_name = (row.get("Classifier") or "").strip()
                model_name = (row.get("Model") or "").strip()
                group_val = (row.get("Subgroup Value") or "").strip()
                if not classifier_name or not model_name or not group_val:
                    continue

                threshold = round(_finite_float_or_none(row["Threshold"]), 4)
                primary_scenario = (row.get("Primary Scenario") or "").strip()
                variant = (row.get("Variant") or "").strip()
                subgroup_field = (row.get("Subgroup Field") or "").strip()

                raw_suppressed = str(row.get("Suppressed") or "").strip().lower() == "true"
                raw_cases_str = (row.get("Holdout Cases") or "").strip()
                raw_cases = int(float(raw_cases_str)) if raw_cases_str else None
                is_suppressed = raw_suppressed or raw_cases is None or raw_cases < min_support

                if is_suppressed:
                    if group_val not in suppressed_names:
                        suppressed_names.append(group_val)
                    item = {
                        "classifier": classifier_name,
                        "model": model_name,
                        "variant": variant,
                        "primary_scenario": primary_scenario,
                        "threshold": threshold,
                        "subgroup_field": subgroup_field,
                        "subgroup_value": group_val,
                        "suppressed": True,
                        "support_status": (
                            (row.get("Support Status") or "").strip()
                            or f"Suppressed (< {min_support} cases)"
                        ),
                        "suppression_reason": (
                            (row.get("Suppression Reason") or "").strip()
                            or f"Fewer than {min_support} held-out cases"
                        ),
                        "holdout_cases": None,
                        "positive_outcomes": None,
                        "negative_outcomes": None,
                        "positive_outcome_rate": None,
                        "positive_prediction_rate": None,
                        "recall": None,
                        "false_negative_rate": None,
                        "false_positive_rate": None,
                        "precision": None,
                        "tp": None,
                        "tn": None,
                        "fp": None,
                        "fn": None,
                    }
                else:
                    pos_outcomes = int(float(row["Positive Outcomes"]))
                    neg_outcomes = int(float(row["Negative Outcomes"]))
                    if pos_outcomes + neg_outcomes != raw_cases:
                        raise ValueError("Holdout subgroup outcome counts do not reconcile")
                    item = {
                        "classifier": classifier_name,
                        "model": model_name,
                        "variant": variant,
                        "primary_scenario": primary_scenario,
                        "threshold": threshold,
                        "subgroup_field": subgroup_field,
                        "subgroup_value": group_val,
                        "suppressed": False,
                        "support_status": f"Reported ({raw_cases:,} cases)",
                        "suppression_reason": None,
                        "holdout_cases": raw_cases,
                        "positive_outcomes": pos_outcomes,
                        "negative_outcomes": neg_outcomes,
                        "positive_outcome_rate": round(pos_outcomes / raw_cases, 6),
                        "positive_prediction_rate": _finite_float_or_none(
                            row["Positive Prediction Rate"]
                        ),
                        "recall": _finite_float_or_none(row["Recall (TPR)"]),
                        "false_negative_rate": _finite_float_or_none(
                            row["False Negative Rate"]
                        ),
                        "false_positive_rate": _finite_float_or_none(
                            row["False Positive Rate"]
                        ),
                        "precision": _finite_float_or_none(row["Precision"]),
                        "tp": int(float(row["TP"])),
                        "tn": int(float(row["TN"])),
                        "fp": int(float(row["FP"])),
                        "fn": int(float(row["FN"])),
                    }

                subgroup_rows.append(item)
                if model_name not in grouped_models:
                    model_order.append(model_name)
                    model_meta[model_name] = {
                        "classifier": classifier_name,
                        "model": model_name,
                        "variant": variant,
                        "primary_scenario": primary_scenario,
                        "threshold": threshold,
                    }
                grouped_models[model_name].append(item)

        if not subgroup_rows:
            raise ValueError("Holdout subgroup CSV is empty")
    except (OSError, ValueError, KeyError, TypeError):
        return {
            **base_meta,
            "error": "Held-out evaluation data unavailable",
            "classifier_families": [],
            "summary": [],
            "models": [],
            "subgroup_rows": [],
        }

    models_payload = [
        {**model_meta[m_name], "groups": grouped_models[m_name]}
        for m_name in model_order
    ]
    classifier_families = list(dict.fromkeys(item["classifier"] for item in summary))
    note_lower = note_text.lower()

    return {
        **base_meta,
        "classifier_families": classifier_families,
        "dataset": {
            "source_file": summary[0]["dataset"],
            "holdout_rows": expected_holdout_rows,
            "positive_rate": summary[0]["positive_rate"],
            "positive_class_definition": "TARGET = 1 (payment difficulties)",
            "split_description": summary[0]["split"],
            "random_seed": 42,
        },
        "primary_cost_scenario": {
            "scenario": summary[0]["primary_scenario"],
            "hypothetical": "hypothetical" in note_lower,
            "stakeholder_approved": False if "not stakeholder-approved" in note_lower else None,
            "units": "source-dataset units",
        },
        "subgroup": {
            "field": subgroup_rows[0]["subgroup_field"],
            "minimum_group_support": min_support,
            "suppressed_groups": [
                {
                    "group": g,
                    "suppressed": True,
                    "reason": f"Fewer than {min_support} held-out cases",
                }
                for g in suppressed_names
            ],
        },
        "disclosures": {
            "threshold_selection": (
                "Each candidate was evaluated on the independent 20% held-out split using "
                "the primary-scenario threshold previously selected on the validation split."
            ),
            "live_model_distinction": (
                "Offline comparison candidate results only; not results from the frozen "
                "live LightGBM model."
            ),
            "subgroup_scope": (
                "Exploratory offline subgroup diagnostics on held-out data; not a fairness "
                "certification and not an individual decision recommendation."
            ),
        },
        "summary": summary,
        "models": models_payload,
        "subgroup_rows": subgroup_rows,
    }
