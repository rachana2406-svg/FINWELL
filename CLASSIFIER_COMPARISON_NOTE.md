# Offline Classifier Comparison Methodology Note

## Purpose & Distinction from Live Production Model
- This document describes **temporary, evaluation-only offline candidate benchmarks** across Logistic Regression, SVM, Decision Tree, and Random Forest.
- These candidates are **not** loaded into FastAPI, were **never serialized to disk**, and are distinct from the frozen live production LightGBM artifact (`credit_default_model.pkl`, live threshold `0.11`).
- Existing Phase 3 CSV exports (`phase3_exposure_*.csv`) were preserved untouched and verified for exact parity on both Random Forest variants.

## Dataset, Split & Preprocessing (No Validation Leakage)
- **Source dataset**: `application_train.csv` (307,511 rows).
- **Split (`random_state=42`)**: 20% held-aside split (61,503 rows) discarded immediately; remaining rows split into **199,881 training rows** (`TARGET=1`: 16,136, rate `0.080728`) and **46,127 validation rows** (`TARGET=1`: 3,724, rate `0.080734`).
- **Positive class**: `TARGET = 1` (applicant experienced payment difficulties); **Negative class**: `TARGET = 0`.
- **Features (17)**: 12 raw inputs + 5 engineered ratios (`DAYS_EMPLOYED == 365243` masked to `NaN` only for `EMPLOYMENT_AGE_RATIO`).
- **Preprocessing**: Fitted strictly on `X_train` inside each scikit-learn `Pipeline` (`SimpleImputer(strategy='median')` + `StandardScaler()` for 15 numeric features; `SimpleImputer(strategy='most_frequent')` + `OneHotEncoder(handle_unknown='ignore')` for 2 categorical features).

## Candidate Configurations & Calibration
- **Logistic Regression**: `LogisticRegression(penalty='l2', C=1.0, solver='lbfgs', max_iter=1000, class_weight=None, random_state=42)`.
- **SVM**: `LinearSVC(C=1.0, max_iter=5000, random_state=42)` wrapped in `CalibratedClassifierCV(method='sigmoid', cv=StratifiedKFold(n_splits=3, shuffle=True, random_state=42))` fitted strictly on `(X_train, y_train)` to map margin scores into calibrated probabilities for precision–recall and cost-threshold sweeps.
- **Decision Tree**: `DecisionTreeClassifier(criterion='gini', max_depth=12, min_samples_leaf=50, class_weight=None, random_state=42)`.
- **Random Forest (two separate notebook variants, unmerged)**:
  - `Random Forest - balanced_subsample`: `RandomForestClassifier(n_estimators=200, max_depth=12, min_samples_leaf=50, class_weight='balanced_subsample', random_state=42)`.
  - `Random Forest - no class weighting`: `RandomForestClassifier(n_estimators=200, max_depth=12, min_samples_leaf=50, class_weight=None, random_state=42)`.

## Generated Aggregate Outputs
- `classifier_comparison_summary.csv` — Primary scenario (`LGD 40% / Profit 5%`) summary, optimal threshold, confusion counts, `ROC-AUC`, and `Average Precision`.
- `classifier_comparison_all_scenarios.csv` — Cost-minimizing validation metrics across all 9 hypothetical scenarios (`LGD` 20%/40%/60% × `Profit Margin` 2%/5%/10%; not stakeholder-approved).
- `classifier_comparison_threshold_curves.csv` — 99 sampled thresholds (`0.01` to `0.99`, step `0.01`) per model under the primary scenario (`Recall`, `Precision`, `F1-score`, `Accuracy`, `FN Cost`, `FP Cost`, `Total Cost`).
- `classifier_comparison_metadata.json` — Machine-readable evaluation context and hyperparameters.
