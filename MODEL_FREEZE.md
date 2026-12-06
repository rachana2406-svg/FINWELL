# Model Freeze Record

## Frozen Artifact
- **Filename**: `credit_default_model.pkl`
- **File Size**: `2,761,967` bytes
- **SHA-256**: `f8a456c3e17106f3bf738151af92f6c43e3b7a6d7108e1ccb25699b4f5e2ad58`
- **Verification Method**: Read-only byte-stream hash (artifact was not loaded or unpickled).

## Immutability Policy
The submitted contents of `credit_default_model.pkl` are **frozen** and must remain completely unchanged:
- Do **not** retrain, replace, overwrite, or re-save `credit_default_model.pkl` (do not run `retrain_model.py` against this artifact).
- Do **not** alter its weights, preprocessing pipeline, feature definitions, training script, or decision threshold.

## Required Runtime Compatibility
- **Required `scikit-learn` Runtime**: Exactly **`1.9.1`** (`REQUIRED_SKLEARN_VERSION = "1.9.1"` in `backend/model_config.py`, also pinned as `scikit-learn==1.9.1` in `requirements.txt`).
- **Runtime Enforcement**: Before deserializing `credit_default_model.pkl`, the backend verifies both the frozen SHA-256 and `sklearn.__version__ == "1.9.1"`. When the installed runtime version differs, the application intentionally refuses to load or predict with the model (`joblib.load` is not called).
- **Degraded Behavior on Mismatch**: Under a mismatched `scikit-learn` runtime, liveness probes (`GET /health/live`, `GET /health`) remain available (`200`), readiness (`GET /health/ready`) reports the model unavailable (`503` with sanitized status), and `POST /predict` returns HTTP `503` before inference or prediction database writes.
- **Test Verification Scope**: A test run executed under a mismatched local environment (such as `scikit-learn` `1.6.1`) verifies mismatch safeguards and route behavior with test fixtures only; it does **not** verify successful frozen model loading under `1.9.1`. Real artifact loading is verified only when executed with an actual `scikit-learn==1.9.1` interpreter.

## Documented Decision Threshold
As documented in `README.md`, `main.py` (`THRESHOLD = 0.11`), and `backend/routers/analytics.py` (`CURRENT_THRESHOLD = 0.11`):
- **Decision Threshold**: `0.11`
- **Classification Rule**: `prediction = int(probability >= 0.11)` (`1` = `"Potential payment difficulties"`, `0` = `"No payment difficulties predicted"`).

## Documented Feature Contract
As documented in `main.py` (`CustomerData` and `predict`), `retrain_model.py`, `README.md`, and `12_Exposure_Based_Cost_Sensitive_Analysis.ipynb`:

### 1. Raw Input Features (12)
Numeric inputs (10):
1. `EXT_SOURCE_2`
2. `EXT_SOURCE_3`
3. `AMT_CREDIT`
4. `AMT_ANNUITY`
5. `AMT_INCOME_TOTAL`
6. `DAYS_BIRTH`
7. `DAYS_EMPLOYED`
8. `DAYS_ID_PUBLISH`
9. `REGION_RATING_CLIENT`
10. `CNT_FAM_MEMBERS`

Categorical inputs (2):
11. `CODE_GENDER`
12. `NAME_EDUCATION_TYPE`

### 2. Engineered Ratio Features (5)
Computed prior to `model.predict_proba(data)` in `main.py` (with zero denominators and `±inf` converted to `NaN`, and `DAYS_EMPLOYED == 365243` masked to `NaN` for `EMPLOYMENT_AGE_RATIO` while preserving the raw `DAYS_EMPLOYED` column):
13. `CREDIT_INCOME_RATIO` = `AMT_CREDIT / AMT_INCOME_TOTAL`
14. `ANNUITY_INCOME_RATIO` = `AMT_ANNUITY / AMT_INCOME_TOTAL`
15. `CREDIT_ANNUITY_RATIO` = `AMT_CREDIT / AMT_ANNUITY`
16. `EMPLOYMENT_AGE_RATIO` = `abs(days_employed) / abs(DAYS_BIRTH)`
17. `INCOME_PER_FAMILY_MEMBER` = `AMT_INCOME_TOTAL / CNT_FAM_MEMBERS`
