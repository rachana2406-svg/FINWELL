"""
evaluate_classifier_comparison.py — Offline evaluation-only benchmark for
Logistic Regression, SVM, Decision Tree, and Random Forest.

Recreates the exact stratified train/validation split, 17-feature pipeline,
preprocessing, 99-threshold sweep, and 9 exposure-based hypothetical cost
scenarios from 12_Exposure_Based_Cost_Sensitive_Analysis.ipynb.

Trains temporary evaluation-only candidates in memory on training rows only,
verifies parity with the existing saved Random Forest CSVs without modifying
them, and writes only aggregate evaluation outputs (never serialized models
and never row-level customer data). Does not modify credit_default_model.pkl.
"""
import json
import platform
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import sklearn
from sklearn.calibration import CalibratedClassifierCV
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import RandomForestClassifier
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    accuracy_score,
    average_precision_score,
    confusion_matrix,
    f1_score,
    precision_score,
    recall_score,
    roc_auc_score,
)
from sklearn.model_selection import StratifiedKFold, train_test_split
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler
from sklearn.svm import LinearSVC
from sklearn.tree import DecisionTreeClassifier

PROJECT_ROOT = Path(__file__).resolve().parent
DATA_PATH = PROJECT_ROOT / "application_train.csv"

RANDOM_STATE = 42
TARGET = "TARGET"
DAYS_EMPLOYED_SENTINEL = 365243
PRIMARY_SCENARIO = "LGD 40% / Profit 5%"
THRESHOLDS = np.linspace(0.01, 0.99, 99)
LGD_SCENARIOS = [0.20, 0.40, 0.60]
PROFIT_MARGIN_SCENARIOS = [0.02, 0.05, 0.10]

ORIGINAL_FEATURES = [
    "EXT_SOURCE_2",
    "EXT_SOURCE_3",
    "AMT_CREDIT",
    "AMT_ANNUITY",
    "AMT_INCOME_TOTAL",
    "DAYS_BIRTH",
    "DAYS_EMPLOYED",
    "DAYS_ID_PUBLISH",
    "REGION_RATING_CLIENT",
    "CNT_FAM_MEMBERS",
    "CODE_GENDER",
    "NAME_EDUCATION_TYPE",
]

ENGINEERED_FEATURES = [
    "CREDIT_INCOME_RATIO",
    "ANNUITY_INCOME_RATIO",
    "CREDIT_ANNUITY_RATIO",
    "EMPLOYMENT_AGE_RATIO",
    "INCOME_PER_FAMILY_MEMBER",
]

ALL_FEATURES = ORIGINAL_FEATURES + ENGINEERED_FEATURES
NUMERIC_FEATURES = ORIGINAL_FEATURES[:10] + ENGINEERED_FEATURES
CATEGORICAL_FEATURES = ORIGINAL_FEATURES[10:]


def safe_ratio(numerator: pd.Series, denominator: pd.Series) -> pd.Series:
    den = denominator.astype(float).replace(0, np.nan)
    ratio = numerator.astype(float) / den
    return ratio.replace([np.inf, -np.inf], np.nan)


def add_engineered_features(frame: pd.DataFrame) -> pd.DataFrame:
    engineered = frame[ORIGINAL_FEATURES].copy()
    engineered["CREDIT_INCOME_RATIO"] = safe_ratio(
        engineered["AMT_CREDIT"], engineered["AMT_INCOME_TOTAL"]
    )
    engineered["ANNUITY_INCOME_RATIO"] = safe_ratio(
        engineered["AMT_ANNUITY"], engineered["AMT_INCOME_TOTAL"]
    )
    engineered["CREDIT_ANNUITY_RATIO"] = safe_ratio(
        engineered["AMT_CREDIT"], engineered["AMT_ANNUITY"]
    )
    employment_days_for_ratio = engineered["DAYS_EMPLOYED"].replace(
        DAYS_EMPLOYED_SENTINEL, np.nan
    )
    engineered["EMPLOYMENT_AGE_RATIO"] = safe_ratio(
        employment_days_for_ratio.abs(), engineered["DAYS_BIRTH"].abs()
    )
    engineered["INCOME_PER_FAMILY_MEMBER"] = safe_ratio(
        engineered["AMT_INCOME_TOTAL"], engineered["CNT_FAM_MEMBERS"]
    )
    return engineered[ALL_FEATURES]


def make_preprocessor() -> ColumnTransformer:
    return ColumnTransformer(
        transformers=[
            (
                "numeric",
                Pipeline(
                    steps=[
                        ("imputer", SimpleImputer(strategy="median")),
                        ("scaler", StandardScaler()),
                    ]
                ),
                NUMERIC_FEATURES,
            ),
            (
                "categorical",
                Pipeline(
                    steps=[
                        ("imputer", SimpleImputer(strategy="most_frequent")),
                        ("one_hot", OneHotEncoder(handle_unknown="ignore")),
                    ]
                ),
                CATEGORICAL_FEATURES,
            ),
        ],
        sparse_threshold=0,
    )


def make_pipeline(classifier) -> Pipeline:
    return Pipeline(
        steps=[
            ("preprocessing", make_preprocessor()),
            ("classifier", classifier),
        ]
    )


def calculate_applicant_costs(
    y_true: np.ndarray,
    y_pred: np.ndarray,
    credit_amounts: np.ndarray,
    lgd: float,
    profit_margin: float,
) -> tuple[float, float, float]:
    y_true_arr = np.asarray(y_true)
    y_pred_arr = np.asarray(y_pred)
    credit_arr = np.asarray(credit_amounts)

    false_negatives = (y_true_arr == 1) & (y_pred_arr == 0)
    false_positives = (y_true_arr == 0) & (y_pred_arr == 1)

    fn_cost = float(credit_arr[false_negatives].sum() * lgd)
    fp_cost = float(credit_arr[false_positives].sum() * profit_margin)
    return fn_cost, fp_cost, fn_cost + fp_cost


def evaluate_cost_scenario(
    y_true: np.ndarray,
    probabilities: np.ndarray,
    credit_amounts: np.ndarray,
    lgd: float,
    profit_margin: float,
) -> tuple[pd.DataFrame, pd.Series]:
    curve_rows = []
    y_true_arr = np.asarray(y_true)

    for threshold in THRESHOLDS:
        predictions = (probabilities >= threshold).astype(int)
        fn_cost, fp_cost, total_cost = calculate_applicant_costs(
            y_true_arr, predictions, credit_amounts, lgd, profit_margin
        )
        tn, fp, fn, tp = confusion_matrix(
            y_true_arr, predictions, labels=[0, 1]
        ).ravel()

        curve_rows.append(
            {
                "Threshold": float(threshold),
                "FN Cost": fn_cost,
                "FP Cost": fp_cost,
                "Total Cost": total_cost,
                "TN": int(tn),
                "FP": int(fp),
                "FN": int(fn),
                "TP": int(tp),
                "Recall": float(recall_score(y_true_arr, predictions, zero_division=0)),
                "Precision": float(
                    precision_score(y_true_arr, predictions, zero_division=0)
                ),
                "F1-score": float(f1_score(y_true_arr, predictions, zero_division=0)),
                "Accuracy": float(accuracy_score(y_true_arr, predictions)),
            }
        )

    curve_table = pd.DataFrame(curve_rows)
    best_row = curve_table.loc[curve_table["Total Cost"].idxmin()].copy()
    return curve_table, best_row


def build_candidate_specs() -> list[dict]:
    svm_cv = StratifiedKFold(n_splits=3, shuffle=True, random_state=RANDOM_STATE)
    return [
        {
            "classifier": "Logistic Regression",
            "model": "Logistic Regression",
            "variant": "L2 regularized (solver=lbfgs, C=1.0, max_iter=1000, class_weight=None)",
            "scoring_method": "predict_proba (logistic sigmoid)",
            "calibration": "Native logistic regression probabilities (no post-hoc calibration)",
            "hyperparameters": {
                "penalty": "l2",
                "C": 1.0,
                "solver": "lbfgs",
                "max_iter": 1000,
                "class_weight": None,
                "random_state": RANDOM_STATE,
            },
            "pipeline": make_pipeline(
                LogisticRegression(
                    max_iter=1000,
                    solver="lbfgs",
                    C=1.0,
                    class_weight=None,
                    random_state=RANDOM_STATE,
                )
            ),
        },
        {
            "classifier": "SVM",
            "model": "SVM - LinearSVC (Sigmoid Calibrated)",
            "variant": "LinearSVC (C=1.0, max_iter=5000) with 3-fold stratified sigmoid calibration on train split",
            "scoring_method": "LinearSVC decision_function calibrated via CalibratedClassifierCV(method='sigmoid', cv=3)",
            "calibration": "3-fold StratifiedKFold Platt/sigmoid scaling fitted strictly on X_train, y_train",
            "hyperparameters": {
                "base_estimator": "LinearSVC",
                "C": 1.0,
                "max_iter": 5000,
                "calibration_method": "sigmoid",
                "calibration_cv": "StratifiedKFold(n_splits=3, shuffle=True, random_state=42)",
                "random_state": RANDOM_STATE,
            },
            "pipeline": make_pipeline(
                CalibratedClassifierCV(
                    estimator=LinearSVC(
                        C=1.0,
                        max_iter=5000,
                        random_state=RANDOM_STATE,
                    ),
                    method="sigmoid",
                    cv=svm_cv,
                )
            ),
        },
        {
            "classifier": "Decision Tree",
            "model": "Decision Tree",
            "variant": "CART Gini (max_depth=12, min_samples_leaf=50, class_weight=None)",
            "scoring_method": "predict_proba (leaf class proportions)",
            "calibration": "None (raw leaf proportions)",
            "hyperparameters": {
                "criterion": "gini",
                "max_depth": 12,
                "min_samples_leaf": 50,
                "class_weight": None,
                "random_state": RANDOM_STATE,
            },
            "pipeline": make_pipeline(
                DecisionTreeClassifier(
                    max_depth=12,
                    min_samples_leaf=50,
                    class_weight=None,
                    random_state=RANDOM_STATE,
                )
            ),
        },
        {
            "classifier": "Random Forest",
            "model": "Random Forest - balanced_subsample",
            "variant": "200 trees, max_depth=12, min_samples_leaf=50, class_weight='balanced_subsample' (matches notebook)",
            "scoring_method": "predict_proba (mean tree class proportions)",
            "calibration": "None (class_weight='balanced_subsample' shifts score scale upward)",
            "hyperparameters": {
                "n_estimators": 200,
                "max_depth": 12,
                "min_samples_leaf": 50,
                "class_weight": "balanced_subsample",
                "n_jobs": -1,
                "random_state": RANDOM_STATE,
            },
            "pipeline": make_pipeline(
                RandomForestClassifier(
                    n_estimators=200,
                    max_depth=12,
                    min_samples_leaf=50,
                    class_weight="balanced_subsample",
                    n_jobs=-1,
                    random_state=RANDOM_STATE,
                )
            ),
        },
        {
            "classifier": "Random Forest",
            "model": "Random Forest - no class weighting",
            "variant": "200 trees, max_depth=12, min_samples_leaf=50, class_weight=None (matches notebook)",
            "scoring_method": "predict_proba (mean tree class proportions)",
            "calibration": "None (unweighted ensemble probabilities)",
            "hyperparameters": {
                "n_estimators": 200,
                "max_depth": 12,
                "min_samples_leaf": 50,
                "class_weight": None,
                "n_jobs": -1,
                "random_state": RANDOM_STATE,
            },
            "pipeline": make_pipeline(
                RandomForestClassifier(
                    n_estimators=200,
                    max_depth=12,
                    min_samples_leaf=50,
                    class_weight=None,
                    n_jobs=-1,
                    random_state=RANDOM_STATE,
                )
            ),
        },
    ]


def verify_rf_parity_against_saved_csvs(
    scenario_df: pd.DataFrame, curve_df: pd.DataFrame
) -> None:
    """Confirm recreated Random Forest metrics match existing saved Phase 3 CSVs."""
    saved_all = pd.read_csv(PROJECT_ROOT / "phase3_exposure_cost_results_all_scenarios.csv")
    saved_curves = pd.read_csv(PROJECT_ROOT / "phase3_exposure_primary_threshold_curves.csv")

    for rf_model in ("Random Forest - balanced_subsample", "Random Forest - no class weighting"):
        got_s = scenario_df[scenario_df["Model"] == rf_model].sort_values("Scenario")
        exp_s = saved_all[saved_all["Model"] == rf_model].sort_values("Scenario")
        assert len(got_s) == len(exp_s) == 9
        for col in ("Threshold", "FN Cost", "FP Cost", "Total Cost", "Recall", "Precision"):
            max_diff = float(np.max(np.abs(got_s[col].to_numpy() - exp_s[col].to_numpy())))
            assert max_diff < 1e-6, f"Parity mismatch for {rf_model} {col}: {max_diff}"

        got_c = curve_df[curve_df["Model"] == rf_model].sort_values("Threshold")
        exp_c = saved_curves[saved_curves["Model"] == rf_model].sort_values("Threshold")
        assert len(got_c) == len(exp_c) == 99
        for col in ("Threshold", "FN Cost", "FP Cost", "Total Cost", "Recall", "Precision"):
            max_diff = float(np.max(np.abs(got_c[col].to_numpy() - exp_c[col].to_numpy())))
            assert max_diff < 1e-6, f"Curve parity mismatch for {rf_model} {col}: {max_diff}"


def run_benchmark() -> None:
    if not DATA_PATH.is_file():
        raise FileNotFoundError(f"Missing dataset at {DATA_PATH}")

    target_all = pd.read_csv(DATA_PATH, usecols=[TARGET])[TARGET].astype(int)
    total_rows = len(target_all)
    row_ids = np.arange(total_rows)

    train_validation_row_ids, held_aside_row_ids = train_test_split(
        row_ids,
        test_size=0.20,
        random_state=RANDOM_STATE,
        stratify=target_all,
    )
    held_aside_rows = len(held_aside_row_ids)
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

    X_train = add_engineered_features(X_train_orig)
    X_validation = add_engineered_features(X_validation_orig)
    validation_credit_amounts = X_validation_orig["AMT_CREDIT"].astype(float).to_numpy()
    del X_train_orig, X_validation_orig

    cost_scenarios = [
        {
            "LGD": lgd,
            "Profit Margin": pm,
            "Scenario": f"LGD {lgd:.0%} / Profit {pm:.0%}",
        }
        for lgd in LGD_SCENARIOS
        for pm in PROFIT_MARGIN_SCENARIOS
    ]

    specs = build_candidate_specs()
    all_scenario_rows = []
    primary_curve_tables = []
    summary_rows = []

    for spec in specs:
        pipe = spec["pipeline"]
        pipe.fit(X_train, y_train)
        probabilities = pipe.predict_proba(X_validation)[:, 1]
        roc_auc = float(roc_auc_score(y_validation, probabilities))
        avg_precision = float(average_precision_score(y_validation, probabilities))

        primary_best = None
        for sc in cost_scenarios:
            curve_table, best_row = evaluate_cost_scenario(
                y_validation.to_numpy(),
                probabilities,
                validation_credit_amounts,
                sc["LGD"],
                sc["Profit Margin"],
            )
            if sc["Scenario"] == PRIMARY_SCENARIO:
                curve_export = curve_table.copy()
                curve_export["Classifier"] = spec["classifier"]
                curve_export["Model"] = spec["model"]
                curve_export["Variant"] = spec["variant"]
                primary_curve_tables.append(curve_export)
                primary_best = best_row

            row_dict = best_row.to_dict()
            row_dict["Classifier"] = spec["classifier"]
            row_dict["Model"] = spec["model"]
            row_dict["Variant"] = spec["variant"]
            row_dict["Scenario"] = sc["Scenario"]
            row_dict["LGD"] = sc["LGD"]
            row_dict["Profit Margin"] = sc["Profit Margin"]
            all_scenario_rows.append(row_dict)

        summary_rows.append(
            {
                "Classifier": spec["classifier"],
                "Model": spec["model"],
                "Variant": spec["variant"],
                "Dataset": "application_train.csv",
                "Split": "Validation split (46,127 rows; 199,881 train rows; 20% held-aside discarded)",
                "Validation Rows": int(len(y_validation)),
                "Positive Rate": float(y_validation.mean()),
                "Primary Scenario": PRIMARY_SCENARIO,
                "Threshold": float(primary_best["Threshold"]),
                "Total Cost": float(primary_best["Total Cost"]),
                "FN Cost": float(primary_best["FN Cost"]),
                "FP Cost": float(primary_best["FP Cost"]),
                "Recall": float(primary_best["Recall"]),
                "Precision": float(primary_best["Precision"]),
                "F1-score": float(primary_best["F1-score"]),
                "Accuracy": float(primary_best["Accuracy"]),
                "TN": int(primary_best["TN"]),
                "FP": int(primary_best["FP"]),
                "FN": int(primary_best["FN"]),
                "TP": int(primary_best["TP"]),
                "ROC-AUC": roc_auc,
                "Average Precision": avg_precision,
            }
        )
        print(
            f"Evaluated {spec['model']}: ROC-AUC={roc_auc:.6f}, "
            f"AP={avg_precision:.6f}, Primary Min Threshold={primary_best['Threshold']:.2f}, "
            f"Total Cost={primary_best['Total Cost']:.2f}"
        )

    scenario_df = pd.DataFrame(all_scenario_rows)
    curve_df = pd.concat(primary_curve_tables, ignore_index=True)
    summary_df = pd.DataFrame(summary_rows)

    verify_rf_parity_against_saved_csvs(scenario_df, curve_df)
    print("Verified exact parity with existing Random Forest CSV exports.")

    summary_df.to_csv(PROJECT_ROOT / "classifier_comparison_summary.csv", index=False)
    scenario_df.to_csv(PROJECT_ROOT / "classifier_comparison_all_scenarios.csv", index=False)
    curve_df.to_csv(PROJECT_ROOT / "classifier_comparison_threshold_curves.csv", index=False)

    metadata = {
        "purpose": "Offline evaluation-only 4-classifier comparison benchmark",
        "distinction_from_live_model": (
            "These results evaluate temporary offline comparison candidates on the "
            "validation split only. They do NOT represent the frozen live production "
            "LightGBM model (credit_default_model.pkl, threshold 0.11), and no "
            "candidate model was serialized or wired into FastAPI."
        ),
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "environment": {
            "python_version": platform.python_version(),
            "pandas_version": pd.__version__,
            "numpy_version": np.__version__,
            "scikit_learn_version": sklearn.__version__,
        },
        "dataset": {
            "source_file": "application_train.csv",
            "total_rows": int(total_rows),
            "held_aside_rows_discarded": int(held_aside_rows),
            "train_rows": int(len(y_train)),
            "train_positive_count": int((y_train == 1).sum()),
            "train_negative_count": int((y_train == 0).sum()),
            "train_positive_rate": round(float(y_train.mean()), 6),
            "validation_rows": int(len(y_validation)),
            "validation_positive_count": int((y_validation == 1).sum()),
            "validation_negative_count": int((y_validation == 0).sum()),
            "validation_positive_rate": round(float(y_validation.mean()), 6),
            "positive_class_definition": "TARGET == 1 (payment difficulties)",
            "negative_class_definition": "TARGET == 0 (no payment difficulties)",
            "random_seed": RANDOM_STATE,
            "split_procedure": (
                "Stratified 80/20 split (random_state=42) discarding 20% held-aside rows, "
                "followed by stratified 18.75% validation split on remaining rows (65% train / 15% val / 20% discarded)."
            ),
        },
        "features": {
            "original_features": ORIGINAL_FEATURES,
            "engineered_features": ENGINEERED_FEATURES,
            "days_employed_sentinel": DAYS_EMPLOYED_SENTINEL,
            "preprocessing": (
                "ColumnTransformer fitted strictly on X_train inside each Pipeline: "
                "numeric (15) -> SimpleImputer(median) + StandardScaler(); "
                "categorical (2) -> SimpleImputer(most_frequent) + OneHotEncoder(handle_unknown='ignore')."
            ),
        },
        "cost_assumptions": {
            "primary_scenario": PRIMARY_SCENARIO,
            "hypothetical": True,
            "stakeholder_approved": False,
            "lgd_values": LGD_SCENARIOS,
            "profit_margin_values": PROFIT_MARGIN_SCENARIOS,
            "fn_rule": "sum(AMT_CREDIT for false negatives) * LGD",
            "fp_rule": "sum(AMT_CREDIT for false positives) * Profit Margin",
            "total_cost_formula": "Total Cost = FN Cost + FP Cost",
            "tp_tn_cost": 0,
            "units": "source-dataset units (currency denomination not established)",
            "thresholds_evaluated": [round(float(t), 4) for t in THRESHOLDS],
        },
        "candidates": [
            {
                "classifier": spec["classifier"],
                "model": spec["model"],
                "variant": spec["variant"],
                "scoring_method": spec["scoring_method"],
                "calibration": spec["calibration"],
                "hyperparameters": spec["hyperparameters"],
            }
            for spec in specs
        ],
    }

    (PROJECT_ROOT / "classifier_comparison_metadata.json").write_text(
        json.dumps(metadata, indent=2) + "\n", encoding="utf-8"
    )

    note_lines = [
        "# Offline Classifier Comparison Methodology Note",
        "",
        "## Purpose & Distinction from Live Production Model",
        "- This document describes **temporary, evaluation-only offline candidate benchmarks** across Logistic Regression, SVM, Decision Tree, and Random Forest.",
        "- These candidates are **not** loaded into FastAPI, were **never serialized to disk**, and are distinct from the frozen live production LightGBM artifact (`credit_default_model.pkl`, live threshold `0.11`).",
        "- Existing Phase 3 CSV exports (`phase3_exposure_*.csv`) were preserved untouched and verified for exact parity on both Random Forest variants.",
        "",
        "## Dataset, Split & Preprocessing (No Validation Leakage)",
        f"- **Source dataset**: `application_train.csv` ({total_rows:,} rows).",
        f"- **Split (`random_state={RANDOM_STATE}`)**: 20% held-aside split ({held_aside_rows:,} rows) discarded immediately; remaining rows split into **{len(y_train):,} training rows** (`TARGET=1`: {int((y_train == 1).sum()):,}, rate `{y_train.mean():.6f}`) and **{len(y_validation):,} validation rows** (`TARGET=1`: {int((y_validation == 1).sum()):,}, rate `{y_validation.mean():.6f}`).",
        "- **Positive class**: `TARGET = 1` (applicant experienced payment difficulties); **Negative class**: `TARGET = 0`.",
        "- **Features (17)**: 12 raw inputs + 5 engineered ratios (`DAYS_EMPLOYED == 365243` masked to `NaN` only for `EMPLOYMENT_AGE_RATIO`).",
        "- **Preprocessing**: Fitted strictly on `X_train` inside each scikit-learn `Pipeline` (`SimpleImputer(strategy='median')` + `StandardScaler()` for 15 numeric features; `SimpleImputer(strategy='most_frequent')` + `OneHotEncoder(handle_unknown='ignore')` for 2 categorical features).",
        "",
        "## Candidate Configurations & Calibration",
        "- **Logistic Regression**: `LogisticRegression(penalty='l2', C=1.0, solver='lbfgs', max_iter=1000, class_weight=None, random_state=42)`.",
        "- **SVM**: `LinearSVC(C=1.0, max_iter=5000, random_state=42)` wrapped in `CalibratedClassifierCV(method='sigmoid', cv=StratifiedKFold(n_splits=3, shuffle=True, random_state=42))` fitted strictly on `(X_train, y_train)` to map margin scores into calibrated probabilities for precision–recall and cost-threshold sweeps.",
        "- **Decision Tree**: `DecisionTreeClassifier(criterion='gini', max_depth=12, min_samples_leaf=50, class_weight=None, random_state=42)`.",
        "- **Random Forest (two separate notebook variants, unmerged)**:",
        "  - `Random Forest - balanced_subsample`: `RandomForestClassifier(n_estimators=200, max_depth=12, min_samples_leaf=50, class_weight='balanced_subsample', random_state=42)`.",
        "  - `Random Forest - no class weighting`: `RandomForestClassifier(n_estimators=200, max_depth=12, min_samples_leaf=50, class_weight=None, random_state=42)`.",
        "",
        "## Generated Aggregate Outputs",
        "- `classifier_comparison_summary.csv` — Primary scenario (`LGD 40% / Profit 5%`) summary, optimal threshold, confusion counts, `ROC-AUC`, and `Average Precision`.",
        "- `classifier_comparison_all_scenarios.csv` — Cost-minimizing validation metrics across all 9 hypothetical scenarios (`LGD` 20%/40%/60% × `Profit Margin` 2%/5%/10%; not stakeholder-approved).",
        "- `classifier_comparison_threshold_curves.csv` — 99 sampled thresholds (`0.01` to `0.99`, step `0.01`) per model under the primary scenario (`Recall`, `Precision`, `F1-score`, `Accuracy`, `FN Cost`, `FP Cost`, `Total Cost`).",
        "- `classifier_comparison_metadata.json` — Machine-readable evaluation context and hyperparameters.",
    ]
    (PROJECT_ROOT / "CLASSIFIER_COMPARISON_NOTE.md").write_text(
        "\n".join(note_lines) + "\n", encoding="utf-8"
    )
    print("Wrote aggregate classifier comparison outputs successfully.")


if __name__ == "__main__":
    run_benchmark()
