"""
retrain_model.py — Re-trains the credit default model using the current sklearn version.
Run once: python retrain_model.py

This creates a new credit_default_model.pkl compatible with your installed sklearn.
Takes ~2-5 minutes on the full dataset.
"""
import pandas as pd
import numpy as np
import joblib
import warnings
warnings.filterwarnings('ignore')

from pathlib import Path
from sklearn.pipeline import Pipeline
from sklearn.compose import ColumnTransformer
from sklearn.preprocessing import StandardScaler, OneHotEncoder
from sklearn.impute import SimpleImputer
from lightgbm import LGBMClassifier

PROJECT_ROOT = Path(__file__).parent
DATA_PATH    = PROJECT_ROOT / "application_train.csv"
MODEL_PATH   = PROJECT_ROOT / "credit_default_model.pkl"

FEATURES = [
    "EXT_SOURCE_2", "EXT_SOURCE_3", "AMT_CREDIT", "AMT_ANNUITY",
    "AMT_INCOME_TOTAL", "DAYS_BIRTH", "DAYS_EMPLOYED", "DAYS_ID_PUBLISH",
    "REGION_RATING_CLIENT", "CNT_FAM_MEMBERS", "CODE_GENDER", "NAME_EDUCATION_TYPE"
]
TARGET = "TARGET"

print("Loading data...")
df = pd.read_csv(DATA_PATH, usecols=FEATURES + [TARGET])
print(f"  Rows: {len(df):,}  |  Default rate: {df[TARGET].mean():.3f}")

# Feature engineering (same as main.py)
df["DAYS_EMPLOYED"] = df["DAYS_EMPLOYED"].replace(365243, np.nan)
df["CREDIT_INCOME_RATIO"]   = df["AMT_CREDIT"]  / df["AMT_INCOME_TOTAL"].replace(0, np.nan)
df["ANNUITY_INCOME_RATIO"]  = df["AMT_ANNUITY"] / df["AMT_INCOME_TOTAL"].replace(0, np.nan)
df["CREDIT_ANNUITY_RATIO"]  = df["AMT_CREDIT"]  / df["AMT_ANNUITY"].replace(0, np.nan)
df["EMPLOYMENT_AGE_RATIO"]  = df["DAYS_EMPLOYED"].abs() / df["DAYS_BIRTH"].abs().replace(0, np.nan)
df["INCOME_PER_FAMILY_MEMBER"] = df["AMT_INCOME_TOTAL"] / df["CNT_FAM_MEMBERS"].replace(0, np.nan)

NUM_FEATURES = [
    "EXT_SOURCE_2", "EXT_SOURCE_3", "AMT_CREDIT", "AMT_ANNUITY",
    "AMT_INCOME_TOTAL", "DAYS_BIRTH", "DAYS_EMPLOYED", "DAYS_ID_PUBLISH",
    "REGION_RATING_CLIENT", "CNT_FAM_MEMBERS",
    "CREDIT_INCOME_RATIO", "ANNUITY_INCOME_RATIO", "CREDIT_ANNUITY_RATIO",
    "EMPLOYMENT_AGE_RATIO", "INCOME_PER_FAMILY_MEMBER"
]
CAT_FEATURES = ["CODE_GENDER", "NAME_EDUCATION_TYPE"]

X = df[NUM_FEATURES + CAT_FEATURES]
y = df[TARGET]

num_pipe = Pipeline([
    ("imputer", SimpleImputer(strategy="median")),
    ("scaler",  StandardScaler())
])
cat_pipe = Pipeline([
    ("imputer", SimpleImputer(strategy="most_frequent")),
    ("ohe",     OneHotEncoder(handle_unknown="ignore", sparse_output=False))
])
preprocessor = ColumnTransformer([
    ("num", num_pipe, NUM_FEATURES),
    ("cat", cat_pipe, CAT_FEATURES)
], remainder="drop")

model = Pipeline([
    ("prep",  preprocessor),
    ("clf",   LGBMClassifier(
        n_estimators=500, learning_rate=0.05,
        max_depth=6, num_leaves=63,
        class_weight="balanced",
        random_state=42, n_jobs=-1,
        verbose=-1
    ))
])

print("Training model (this takes 2-5 minutes)...")
model.fit(X, y)

proba = model.predict_proba(X[:1000])[:, 1]
print(f"  Sample prob range: {proba.min():.3f} – {proba.max():.3f}")

joblib.dump(model, MODEL_PATH)
print(f"\n✅ Model saved to {MODEL_PATH}")
print("   The API will use this model automatically on next start.")
