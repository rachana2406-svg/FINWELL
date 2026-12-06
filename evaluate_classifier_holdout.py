"""
evaluate_classifier_holdout.py — Independent held-out evaluation for the
five offline classifier-comparison configurations.

Reconstructs the exact stratified two-stage split from application_train.csv
(random_state=42):
- 20% held-out split: 61,503 rows
- Remaining 80% split: 199,881 training rows / 46,127 validation rows

Refits all five offline candidate pipelines strictly on the 199,881 training rows
(including preprocessing and SVM 3-fold stratified sigmoid calibration), applies
each configuration's saved validation-selected primary-scenario threshold from
classifier_comparison_summary.csv (without tuning on holdout), and writes ONLY:
- classifier_comparison_holdout_summary.csv
- classifier_comparison_holdout_subgroup_metrics.csv
- CLASSIFIER_COMPARISON_HOLDOUT_NOTE.md
"""
import csv
import platform
from pathlib import Path

import numpy as np
import pandas as pd
import sklearn
from sklearn.metrics import (
    accuracy_score,
    average_precision_score,
    confusion_matrix,
    f1_score,
    precision_score,
    recall_score,
    roc_auc_score,
)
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
    calculate_applicant_costs,
)

PRIMARY_LGD = 0.40
PRIMARY_PROFIT_MARGIN = 0.05
SUBGROUP_FIELD = "CODE_GENDER"
MIN_GROUP_SUPPORT = 100

SUMMARY_OUT = PROJECT_ROOT / "classifier_comparison_holdout_summary.csv"
SUBGROUP_OUT = PROJECT_ROOT / "classifier_comparison_holdout_subgroup_metrics.csv"
NOTE_OUT = PROJECT_ROOT / "CLASSIFIER_COMPARISON_HOLDOUT_NOTE.md"


def reconstruct_documented_split(target_all: pd.Series) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Reproduce the exact disjoint train (199,881), val (46,127), and holdout (61,503) IDs."""
    row_ids = np.arange(len(target_all))
    train_val_ids, holdout_ids = train_test_split(
        row_ids,
        test_size=0.20,
        random_state=RANDOM_STATE,
        stratify=target_all,
    )
    train_ids, val_ids = train_test_split(
        train_val_ids,
        test_size=0.1875,
        random_state=RANDOM_STATE,
        stratify=target_all.iloc[train_val_ids],
    )

    s_train, s_val, s_holdout = set(map(int, train_ids)), set(map(int, val_ids)), set(map(int, holdout_ids))
    assert not (s_train & s_val)
    assert not (s_train & s_holdout)
    assert not (s_val & s_holdout)
    assert len(s_train | s_val | s_holdout) == len(target_all)
    assert (len(train_ids), len(val_ids), len(holdout_ids)) == (199881, 46127, 61503)
    return train_ids, val_ids, holdout_ids


def _load_validation_thresholds() -> dict[str, dict]:
    path = PROJECT_ROOT / "classifier_comparison_summary.csv"
    result = {}
    with path.open(newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            result[row["Model"]] = {
                "classifier": row["Classifier"],
                "variant": row["Variant"],
                "threshold": float(row["Threshold"]),
                "primary_scenario": row["Primary Scenario"],
            }
    return result


def run_holdout_evaluation() -> None:
    if not DATA_PATH.is_file():
        raise FileNotFoundError(f"Missing dataset at {DATA_PATH}")

    saved_thresholds = _load_validation_thresholds()
    target_all = pd.read_csv(DATA_PATH, usecols=[TARGET])[TARGET].astype(int)
    total_rows = len(target_all)
    train_ids, val_ids, holdout_ids = reconstruct_documented_split(target_all)

    y_train = target_all.iloc[train_ids].copy()
    y_val = target_all.iloc[val_ids].copy()
    y_holdout = target_all.iloc[holdout_ids].copy()
    del target_all

    # Load predictor values ONLY for training and held-out rows
    selected_row_ids = np.sort(np.concatenate([train_ids, holdout_ids]))
    selected_set = set(int(r) for r in selected_row_ids)
    selected_features = pd.read_csv(
        DATA_PATH,
        usecols=ORIGINAL_FEATURES,
        skiprows=lambda line_number: (
            line_number > 0 and (line_number - 1) not in selected_set
        ),
        low_memory=False,
    )
    selected_features.index = selected_row_ids
    selected_features = selected_features.loc[np.concatenate([train_ids, holdout_ids])]

    X_train_orig = selected_features.loc[train_ids, ORIGINAL_FEATURES].copy()
    X_holdout_orig = selected_features.loc[holdout_ids, ORIGINAL_FEATURES].copy()
    del selected_features

    holdout_credit_amounts = X_holdout_orig["AMT_CREDIT"].astype(float).to_numpy()
    holdout_groups_series = (
        X_holdout_orig[SUBGROUP_FIELD]
        .fillna("MISSING")
        .astype(str)
        .reset_index(drop=True)
    )

    X_train = add_engineered_features(X_train_orig)
    X_holdout = add_engineered_features(X_holdout_orig)
    del X_train_orig, X_holdout_orig

    group_counts = holdout_groups_series.value_counts()
    ordered_groups = sorted(
        group_counts.index.tolist(),
        key=lambda g: (-int(group_counts[g]), g),
    )

    y_ho_arr = y_holdout.to_numpy()
    specs = build_candidate_specs()

    summary_rows = []
    subgroup_rows = []

    for spec in specs:
        model_name = spec["model"]
        assert model_name in saved_thresholds, f"Missing saved threshold for {model_name}"
        saved = saved_thresholds[model_name]
        threshold = saved["threshold"]
        assert saved["primary_scenario"] == PRIMARY_SCENARIO

        pipe = spec["pipeline"]
        pipe.fit(X_train, y_train)
        probabilities = pipe.predict_proba(X_holdout)[:, 1]
        predictions = (probabilities >= threshold).astype(int)

        roc_auc = float(roc_auc_score(y_ho_arr, probabilities))
        avg_precision = float(average_precision_score(y_ho_arr, probabilities))
        fn_cost, fp_cost, total_cost = calculate_applicant_costs(
            y_ho_arr,
            predictions,
            holdout_credit_amounts,
            PRIMARY_LGD,
            PRIMARY_PROFIT_MARGIN,
        )
        tn, fp, fn, tp = confusion_matrix(y_ho_arr, predictions, labels=[0, 1]).ravel()

        summary_rows.append(
            {
                "Classifier": spec["classifier"],
                "Model": model_name,
                "Variant": spec["variant"],
                "Dataset": "application_train.csv",
                "Split": "Independent 20% holdout split (61,503 rows; fitted on 199,881 train rows; threshold from 46,127 validation rows)",
                "Holdout Rows": int(len(y_ho_arr)),
                "Positive Rate": float(y_ho_arr.mean()),
                "Primary Scenario": PRIMARY_SCENARIO,
                "Threshold": threshold,
                "Threshold Source": "Validation-selected minimum-cost threshold (classifier_comparison_summary.csv)",
                "Total Cost": total_cost,
                "FN Cost": fn_cost,
                "FP Cost": fp_cost,
                "Recall": float(recall_score(y_ho_arr, predictions, zero_division=0)),
                "Precision": float(precision_score(y_ho_arr, predictions, zero_division=0)),
                "F1-score": float(f1_score(y_ho_arr, predictions, zero_division=0)),
                "Accuracy": float(accuracy_score(y_ho_arr, predictions)),
                "TN": int(tn),
                "FP": int(fp),
                "FN": int(fn),
                "TP": int(tp),
                "ROC-AUC": roc_auc,
                "Average Precision": avg_precision,
            }
        )

        for group_val in ordered_groups:
            mask = (holdout_groups_series == group_val).to_numpy()
            n_cases = int(mask.sum())
            if n_cases < MIN_GROUP_SUPPORT:
                # Suppress exact counts AND all outcome/confusion/rate metrics for small groups
                subgroup_rows.append(
                    {
                        "Classifier": spec["classifier"],
                        "Model": model_name,
                        "Variant": spec["variant"],
                        "Primary Scenario": PRIMARY_SCENARIO,
                        "Threshold": threshold,
                        "Subgroup Field": SUBGROUP_FIELD,
                        "Subgroup Value": group_val,
                        "Suppressed": True,
                        "Support Status": f"Suppressed (< {MIN_GROUP_SUPPORT} cases)",
                        "Suppression Reason": f"Fewer than {MIN_GROUP_SUPPORT} held-out cases",
                        "Holdout Cases": "",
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

            g_y = y_ho_arr[mask]
            g_pred = predictions[mask]
            g_tn, g_fp, g_fn, g_tp = confusion_matrix(g_y, g_pred, labels=[0, 1]).ravel()
            g_tn_i, g_fp_i, g_fn_i, g_tp_i = int(g_tn), int(g_fp), int(g_fn), int(g_tp)
            g_pos = g_tp_i + g_fn_i
            g_neg = g_tn_i + g_fp_i

            subgroup_rows.append(
                {
                    "Classifier": spec["classifier"],
                    "Model": model_name,
                    "Variant": spec["variant"],
                    "Primary Scenario": PRIMARY_SCENARIO,
                    "Threshold": threshold,
                    "Subgroup Field": SUBGROUP_FIELD,
                    "Subgroup Value": group_val,
                    "Suppressed": False,
                    "Support Status": f"Reported (>= {MIN_GROUP_SUPPORT} cases)",
                    "Suppression Reason": "",
                    "Holdout Cases": n_cases,
                    "Positive Outcomes": g_pos,
                    "Negative Outcomes": g_neg,
                    "Positive Prediction Rate": (g_tp_i + g_fp_i) / n_cases,
                    "Recall (TPR)": g_tp_i / g_pos if g_pos > 0 else 0.0,
                    "False Negative Rate": g_fn_i / g_pos if g_pos > 0 else 0.0,
                    "False Positive Rate": g_fp_i / g_neg if g_neg > 0 else 0.0,
                    "Precision": g_tp_i / (g_tp_i + g_fp_i) if (g_tp_i + g_fp_i) > 0 else 0.0,
                    "TP": g_tp_i,
                    "TN": g_tn_i,
                    "FP": g_fp_i,
                    "FN": g_fn_i,
                }
            )

        print(
            f"Holdout evaluated {model_name} (thr={threshold:.2f}): "
            f"ROC-AUC={roc_auc:.6f}, AP={avg_precision:.6f}, Total Cost={total_cost:.2f}"
        )

    with SUMMARY_OUT.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(summary_rows[0].keys()))
        writer.writeheader()
        writer.writerows(summary_rows)

    with SUBGROUP_OUT.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(subgroup_rows[0].keys()))
        writer.writeheader()
        writer.writerows(subgroup_rows)

    reported_summary = []
    suppressed_names = []
    for g in ordered_groups:
        cnt = int(group_counts[g])
        if cnt < MIN_GROUP_SUPPORT:
            suppressed_names.append(g)
        else:
            g_pos = int(y_ho_arr[(holdout_groups_series == g).to_numpy()].sum())
            reported_summary.append(
                f"- `{g}`: {cnt:,} held-out cases ({g_pos:,} `TARGET = 1`, {cnt - g_pos:,} `TARGET = 0`, positive rate `{g_pos / cnt:.6f}`)"
            )

    note_lines = [
        "# Held-Out Evaluation Note — Offline Classifier Comparison Candidates",
        "",
        "## Scope & Distinction from Frozen Live Production Model",
        "- This document records an **independent held-out evaluation of the five offline comparison candidates** (`Logistic Regression`, `SVM - LinearSVC (Sigmoid Calibrated)`, `Decision Tree`, `Random Forest - balanced_subsample`, and `Random Forest - no class weighting`).",
        "- These candidates are **not** loaded into FastAPI, were **never serialized to disk**, and are distinct from the frozen live production LightGBM artifact (`credit_default_model.pkl`, live threshold `0.11`).",
        "- No prior validation, subgroup, or cost-analysis files were modified.",
        "",
        "## Reconstructed Split & Zero-Leakage Protocol (`random_state=42`)",
        f"- **Source dataset**: `application_train.csv` ({total_rows:,} total rows; positive class `TARGET = 1`, payment difficulties).",
        f"- **Held-out 20% split (`test_size=0.20, random_state=42`)**: **{len(y_holdout):,} held-out rows** (`TARGET = 1`: {int(y_holdout.sum()):,}, `TARGET = 0`: {int((y_holdout == 0).sum()):,}, positive rate `{y_holdout.mean():.6f}`).",
        f"- **Training 80%×81.25% split (`test_size=0.1875, random_state=42`)**: **{len(y_train):,} training rows** (`TARGET = 1`: {int(y_train.sum()):,}, positive rate `{y_train.mean():.6f}`).",
        f"- **Validation split (used earlier only to choose operating thresholds)**: **{len(y_val):,} validation rows** (`TARGET = 1`: {int(y_val.sum()):,}, positive rate `{y_val.mean():.6f}`).",
        "- **Disjointness verified**: Pairwise intersections between training, validation, and held-out index sets are empty (`0` shared rows), and their union equals all `307,511` rows.",
        "- **Leakage prevention**: All imputation, scaling, one-hot encoding, model fitting, and SVM 3-fold stratified sigmoid calibration (`CalibratedClassifierCV`) were fitted strictly on the `199,881` training rows. Held-out rows were never used to fit preprocessors/calibrators, choose configurations, or select thresholds.",
        "",
        "## Thresholds & Hypothetical Cost Scenario",
        f"- Each candidate was evaluated at its saved validation-selected minimum-cost threshold from `classifier_comparison_summary.csv` under `{PRIMARY_SCENARIO}`: Logistic Regression (`0.12`), SVM (`0.11`), Decision Tree (`0.11`), Random Forest - balanced_subsample (`0.52`), and Random Forest - no class weighting (`0.11`).",
        "- Cost assumptions (`LGD = 40%`, `Profit Margin = 5%`, `FN Cost = sum(AMT_CREDIT for FN) * 0.40`, `FP Cost = sum(AMT_CREDIT for FP) * 0.05`, `Total Cost = FN Cost + FP Cost` in aggregated source-dataset units) are **hypothetical and not stakeholder-approved**.",
        "",
        "## `CODE_GENDER` Subgroup Breakdown & Suppression Policy",
        *reported_summary,
        f"- Suppressed group(s) below `{MIN_GROUP_SUPPORT}` held-out cases: `{', '.join(suppressed_names) if suppressed_names else 'None'}` (exact counts and all outcome/confusion/rate metrics suppressed).",
        "- These subgroup metrics are exploratory offline diagnostics only and are **not** a fairness certification; they make no fairness judgment, no pass/fail rule, and no individual decision recommendation.",
        "",
        "## Environment & Limitations",
        f"- Executed under Python `{platform.python_version()}`, scikit-learn `{sklearn.__version__}`, pandas `{pd.__version__}`, numpy `{np.__version__}`.",
        "- Both Random Forest variants (`balanced_subsample` and `no class weighting`) are kept as distinct configurations and never merged.",
    ]
    NOTE_OUT.write_text("\n".join(note_lines) + "\n", encoding="utf-8")
    print("Wrote held-out evaluation outputs successfully.")


if __name__ == "__main__":
    run_holdout_evaluation()
