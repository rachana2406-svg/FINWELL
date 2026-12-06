"""
evaluate_classifier_subgroups.py — Exploratory offline subgroup diagnostics
by CODE_GENDER for the 4-classifier comparison benchmark.

Reuses the exact split, feature pipeline, candidate configurations, and
saved primary-scenario thresholds from evaluate_classifier_comparison.py
and classifier_comparison_summary.csv without modifying any existing files.

Generates ONLY:
- classifier_comparison_subgroup_metrics.csv
- classifier_comparison_subgroup_metadata.json
"""
import csv
import json
import platform
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import sklearn
from sklearn.metrics import confusion_matrix
from sklearn.model_selection import train_test_split

from evaluate_classifier_comparison import (
    DATA_PATH,
    ORIGINAL_FEATURES,
    PRIMARY_SCENARIO,
    PROJECT_ROOT,
    RANDOM_STATE,
    TARGET,
    add_engineered_features,
    build_candidate_specs,
)

SUBGROUP_FIELD = "CODE_GENDER"
MIN_GROUP_SUPPORT = 100
METRICS_CSV_PATH = PROJECT_ROOT / "classifier_comparison_subgroup_metrics.csv"
METADATA_JSON_PATH = PROJECT_ROOT / "classifier_comparison_subgroup_metadata.json"


def _load_saved_summary_thresholds() -> dict[str, dict]:
    summary_path = PROJECT_ROOT / "classifier_comparison_summary.csv"
    by_model = {}
    with summary_path.open(newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            by_model[row["Model"]] = {
                "classifier": row["Classifier"],
                "variant": row["Variant"],
                "threshold": float(row["Threshold"]),
                "tn": int(float(row["TN"])),
                "fp": int(float(row["FP"])),
                "fn": int(float(row["FN"])),
                "tp": int(float(row["TP"])),
            }
    return by_model


def generate_subgroup_diagnostics() -> None:
    saved_summary = _load_saved_summary_thresholds()
    base_meta = json.loads(
        (PROJECT_ROOT / "classifier_comparison_metadata.json").read_text(encoding="utf-8")
    )

    target_all = pd.read_csv(DATA_PATH, usecols=[TARGET])[TARGET].astype(int)
    row_ids = np.arange(len(target_all))

    train_validation_row_ids, held_aside_row_ids = train_test_split(
        row_ids,
        test_size=0.20,
        random_state=RANDOM_STATE,
        stratify=target_all,
    )
    del held_aside_row_ids

    train_row_ids, validation_row_ids = train_test_split(
        train_validation_row_ids,
        test_size=0.1875,
        random_state=RANDOM_STATE,
        stratify=target_all.iloc[train_validation_row_ids],
    )

    y_train = target_all.iloc[train_row_ids].copy()
    y_validation = target_all.iloc[validation_row_ids].copy()
    del target_all

    selected_row_ids = np.sort(np.concatenate([train_row_ids, validation_row_ids]))
    selected_row_id_set = set(int(r) for r in selected_row_ids)
    selected_features = pd.read_csv(
        DATA_PATH,
        usecols=ORIGINAL_FEATURES,
        skiprows=lambda line_number: (
            line_number > 0 and (line_number - 1) not in selected_row_id_set
        ),
        low_memory=False,
    )
    selected_features.index = selected_row_ids
    selected_features = selected_features.loc[
        np.concatenate([train_row_ids, validation_row_ids])
    ]

    X_train_orig = selected_features.loc[train_row_ids, ORIGINAL_FEATURES].copy()
    X_validation_orig = selected_features.loc[
        validation_row_ids, ORIGINAL_FEATURES
    ].copy()
    del selected_features

    val_groups_series = (
        X_validation_orig[SUBGROUP_FIELD]
        .fillna("MISSING")
        .astype(str)
        .reset_index(drop=True)
    )
    X_train = add_engineered_features(X_train_orig)
    X_validation = add_engineered_features(X_validation_orig)
    del X_train_orig, X_validation_orig

    # Order categories deterministically by descending validation sample count
    group_counts = val_groups_series.value_counts()
    ordered_groups = sorted(
        group_counts.index.tolist(),
        key=lambda g: (-int(group_counts[g]), g),
    )

    y_val_arr = y_validation.to_numpy()
    specs = build_candidate_specs()
    rows = []

    for spec in specs:
        model_name = spec["model"]
        assert model_name in saved_summary, f"Missing saved summary row for {model_name}"
        saved = saved_summary[model_name]
        threshold = saved["threshold"]

        pipe = spec["pipeline"]
        pipe.fit(X_train, y_train)
        probabilities = pipe.predict_proba(X_validation)[:, 1]
        predictions = (probabilities >= threshold).astype(int)

        tn_all, fp_all, fn_all, tp_all = confusion_matrix(
            y_val_arr, predictions, labels=[0, 1]
        ).ravel()
        assert (int(tn_all), int(fp_all), int(fn_all), int(tp_all)) == (
            saved["tn"],
            saved["fp"],
            saved["fn"],
            saved["tp"],
        ), f"Confusion matrix mismatch vs summary CSV for {model_name}"

        for group_val in ordered_groups:
            mask = (val_groups_series == group_val).to_numpy()
            n_cases = int(mask.sum())
            suppressed = n_cases < MIN_GROUP_SUPPORT

            if suppressed:
                rows.append(
                    {
                        "Classifier": spec["classifier"],
                        "Model": model_name,
                        "Variant": spec["variant"],
                        "Primary Scenario": PRIMARY_SCENARIO,
                        "Threshold": threshold,
                        "Subgroup Field": SUBGROUP_FIELD,
                        "Subgroup Value": group_val,
                        "Suppressed": True,
                        "Suppression Reason": f"Fewer than {MIN_GROUP_SUPPORT} validation cases",
                        "Validation Cases": n_cases,
                        "Positive Outcomes": "",
                        "Negative Outcomes": "",
                        "Positive Prediction Rate": "",
                        "Recall (TPR)": "",
                        "False Negative Rate": "",
                        "False Positive Rate": "",
                        "Precision": "",
                        "TP": "",
                        "TN": "",
                        "FP": "",
                        "FN": "",
                    }
                )
                continue

            g_y = y_val_arr[mask]
            g_pred = predictions[mask]
            tn, fp, fn, tp = confusion_matrix(g_y, g_pred, labels=[0, 1]).ravel()
            tn_i, fp_i, fn_i, tp_i = int(tn), int(fp), int(fn), int(tp)
            pos_outcomes = tp_i + fn_i
            neg_outcomes = tn_i + fp_i
            pos_pred_rate = (tp_i + fp_i) / n_cases
            recall_tpr = tp_i / pos_outcomes if pos_outcomes > 0 else 0.0
            fnr = fn_i / pos_outcomes if pos_outcomes > 0 else 0.0
            fpr = fp_i / neg_outcomes if neg_outcomes > 0 else 0.0
            precision = tp_i / (tp_i + fp_i) if (tp_i + fp_i) > 0 else 0.0

            rows.append(
                {
                    "Classifier": spec["classifier"],
                    "Model": model_name,
                    "Variant": spec["variant"],
                    "Primary Scenario": PRIMARY_SCENARIO,
                    "Threshold": threshold,
                    "Subgroup Field": SUBGROUP_FIELD,
                    "Subgroup Value": group_val,
                    "Suppressed": False,
                    "Suppression Reason": "",
                    "Validation Cases": n_cases,
                    "Positive Outcomes": pos_outcomes,
                    "Negative Outcomes": neg_outcomes,
                    "Positive Prediction Rate": pos_pred_rate,
                    "Recall (TPR)": recall_tpr,
                    "False Negative Rate": fnr,
                    "False Positive Rate": fpr,
                    "Precision": precision,
                    "TP": tp_i,
                    "TN": tn_i,
                    "FP": fp_i,
                    "FN": fn_i,
                }
            )

        print(f"Computed {SUBGROUP_FIELD} diagnostics for {model_name} at threshold {threshold:.2f}")

    fieldnames = list(rows[0].keys())
    with METRICS_CSV_PATH.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)

    reported_groups = {}
    suppressed_groups = []
    for group_val in ordered_groups:
        mask = (val_groups_series == group_val).to_numpy()
        n_cases = int(mask.sum())
        if n_cases < MIN_GROUP_SUPPORT:
            suppressed_groups.append(
                {
                    "group": group_val,
                    "validation_cases": n_cases,
                    "suppressed": True,
                    "reason": f"Fewer than {MIN_GROUP_SUPPORT} validation cases",
                }
            )
        else:
            pos_outcomes = int(y_val_arr[mask].sum())
            reported_groups[group_val] = {
                "validation_cases": n_cases,
                "positive_outcomes": pos_outcomes,
                "negative_outcomes": n_cases - pos_outcomes,
                "positive_rate": round(pos_outcomes / n_cases, 6),
                "suppressed": False,
            }

    metadata = {
        "purpose": "Exploratory offline subgroup diagnostics by CODE_GENDER on validation split",
        "diagnostic_classification": (
            "Exploratory offline diagnostic only; NOT an independent fairness certification. "
            "Does not label any model fair or unfair, sets no pass/fail rule, does not "
            "recommend individual decisions, and does not alter the frozen live model "
            "(credit_default_model.pkl, threshold 0.11)."
        ),
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "environment": {
            "python_version": platform.python_version(),
            "pandas_version": pd.__version__,
            "numpy_version": np.__version__,
            "scikit_learn_version": sklearn.__version__,
        },
        "dataset": base_meta["dataset"],
        "subgroup": {
            "field": SUBGROUP_FIELD,
            "minimum_group_support": MIN_GROUP_SUPPORT,
            "categories_observed": ordered_groups,
            "reported_groups": reported_groups,
            "suppressed_groups": suppressed_groups,
            "suppression_policy": (
                f"Any subgroup with fewer than {MIN_GROUP_SUPPORT} validation cases has its "
                "outcome counts, confusion counts, and error/precision metrics suppressed "
                "to avoid small-group disclosure."
            ),
        },
        "primary_cost_scenario": {
            "scenario": PRIMARY_SCENARIO,
            "hypothetical": True,
            "stakeholder_approved": False,
            "threshold_selection_note": (
                "Each model's threshold is its saved cost-minimizing threshold selected on "
                "this same 46,127-row validation split under LGD 40% / Profit 5%."
            ),
        },
        "thresholds_by_model": {
            spec["model"]: saved_summary[spec["model"]]["threshold"] for spec in specs
        },
        "candidates": base_meta["candidates"],
        "limitations": [
            "Operating thresholds were selected on the same 46,127-row validation split used for these subgroup metrics.",
            "Validation rows were reused across earlier notebook experiments; held-aside rows remain excluded.",
            "Categories with fewer than 100 validation cases (XNA: 1 case) are suppressed.",
            "Aggregate diagnostics only; does not evaluate individual records or causal fairness.",
        ],
    }
    METADATA_JSON_PATH.write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    print("Wrote subgroup diagnostic CSV and metadata JSON.")


if __name__ == "__main__":
    generate_subgroup_diagnostics()
