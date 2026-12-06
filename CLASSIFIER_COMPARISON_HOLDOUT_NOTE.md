# Held-Out Evaluation Note — Offline Classifier Comparison Candidates

## Scope & Distinction from Frozen Live Production Model
- This document records an **independent held-out evaluation of the five offline comparison candidates** (`Logistic Regression`, `SVM - LinearSVC (Sigmoid Calibrated)`, `Decision Tree`, `Random Forest - balanced_subsample`, and `Random Forest - no class weighting`).
- These candidates are **not** loaded into FastAPI, were **never serialized to disk**, and are distinct from the frozen live production LightGBM artifact (`credit_default_model.pkl`, live threshold `0.11`).
- No prior validation, subgroup, or cost-analysis files were modified.

## Reconstructed Split & Zero-Leakage Protocol (`random_state=42`)
- **Source dataset**: `application_train.csv` (307,511 total rows; positive class `TARGET = 1`, payment difficulties).
- **Held-out 20% split (`test_size=0.20, random_state=42`)**: **61,503 held-out rows** (`TARGET = 1`: 4,965, `TARGET = 0`: 56,538, positive rate `0.080728`).
- **Training 80%×81.25% split (`test_size=0.1875, random_state=42`)**: **199,881 training rows** (`TARGET = 1`: 16,136, positive rate `0.080728`).
- **Validation split (used earlier only to choose operating thresholds)**: **46,127 validation rows** (`TARGET = 1`: 3,724, positive rate `0.080734`).
- **Disjointness verified**: Pairwise intersections between training, validation, and held-out index sets are empty (`0` shared rows), and their union equals all `307,511` rows.
- **Leakage prevention**: All imputation, scaling, one-hot encoding, model fitting, and SVM 3-fold stratified sigmoid calibration (`CalibratedClassifierCV`) were fitted strictly on the `199,881` training rows. Held-out rows were never used to fit preprocessors/calibrators, choose configurations, or select thresholds.

## Thresholds & Hypothetical Cost Scenario
- Each candidate was evaluated at its saved validation-selected minimum-cost threshold from `classifier_comparison_summary.csv` under `LGD 40% / Profit 5%`: Logistic Regression (`0.12`), SVM (`0.11`), Decision Tree (`0.11`), Random Forest - balanced_subsample (`0.52`), and Random Forest - no class weighting (`0.11`).
- Cost assumptions (`LGD = 40%`, `Profit Margin = 5%`, `FN Cost = sum(AMT_CREDIT for FN) * 0.40`, `FP Cost = sum(AMT_CREDIT for FP) * 0.05`, `Total Cost = FN Cost + FP Cost` in aggregated source-dataset units) are **hypothetical and not stakeholder-approved**.

## `CODE_GENDER` Subgroup Breakdown & Suppression Policy
- `F`: 40,561 held-out cases (2,836 `TARGET = 1`, 37,725 `TARGET = 0`, positive rate `0.069919`)
- `M`: 20,940 held-out cases (2,129 `TARGET = 1`, 18,811 `TARGET = 0`, positive rate `0.101671`)
- Suppressed group(s) below `100` held-out cases: `XNA` (exact counts and all outcome/confusion/rate metrics suppressed).
- These subgroup metrics are exploratory offline diagnostics only and are **not** a fairness certification; they make no fairness judgment, no pass/fail rule, and no individual decision recommendation.

## Environment & Limitations
- Executed under Python `3.13.9`, scikit-learn `1.6.1`, pandas `2.3.3`, numpy `2.3.5`.
- Both Random Forest variants (`balanced_subsample` and `no class weighting`) are kept as distinct configurations and never merged.
