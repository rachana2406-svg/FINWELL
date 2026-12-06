FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# LightGBM's native runtime needs OpenMP on Debian slim images.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt ./requirements.txt
RUN python -m pip install --upgrade pip \
    && python -m pip install -r requirements.txt

COPY main.py database.py alembic.ini ./
COPY backend ./backend
COPY alembic ./alembic
COPY frontend ./frontend
COPY credit_default_model.pkl ./credit_default_model.pkl

# Offline Analytics reads these saved artifacts at runtime. The source training
# dataset and notebooks are deliberately excluded from the production image.
COPY phase3_exposure_primary_threshold_curves.csv ./
COPY phase3_exposure_cost_results_all_scenarios.csv ./
COPY phase3_exposure_cost_scenario_pivot.csv ./
COPY classifier_comparison_summary.csv ./
COPY classifier_comparison_all_scenarios.csv ./
COPY classifier_comparison_threshold_curves.csv ./
COPY classifier_comparison_metadata.json ./
COPY classifier_comparison_subgroup_metrics.csv ./
COPY classifier_comparison_subgroup_metadata.json ./
COPY classifier_comparison_holdout_summary.csv ./
COPY classifier_comparison_holdout_subgroup_metrics.csv ./
COPY CLASSIFIER_COMPARISON_HOLDOUT_NOTE.md ./

EXPOSE 8000
CMD ["sh", "-c", "exec python -m uvicorn main:app --host 0.0.0.0 --port ${PORT:-8000}"]
