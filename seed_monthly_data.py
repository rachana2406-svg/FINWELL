"""
seed_monthly_data.py — OPTIONAL classroom-demo utility only.

Populates MySQL with clearly labeled SYNTHETIC applications (SYNTH-M*) and
SYNTHETIC prediction rows ([SYNTHETIC DEMO]) for offline classroom demos.
Never invoked automatically at startup, and explicitly excluded from live
analytics KPIs, monthly summaries, and recent-prediction feeds.

Safe to re-run: skips customer_ref records that already exist.
"""
import os
import sys
import random
from datetime import datetime, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "backend"))

from database import SessionLocal
from backend.models.user import User
from backend.models.application import Application
from backend.models.prediction import Prediction

THRESHOLD = 0.11

def seed():
    db = SessionLocal()
    try:
        admin = db.query(User).filter(User.username == "admin").first()
        admin_id = admin.id if admin else None

        # Check if synthetic demo seed records already exist
        existing = db.query(Application).filter(Application.customer_ref.like("SYNTH-M%")).count()
        if existing >= 30:
            print(f"Already have {existing} synthetic demo applications. Skipping.")
            return

        random.seed(2026)
        now = datetime.now()

        # 6 months of data (5 months ago up to current month)
        # Last month intentionally has slightly more borderline FP or FN cases
        # so the threshold recommendation engine gives a clear actionable signal.
        monthly_profiles = [
            # (months_ago, count, prob_profile)
            (5, 8,  [0.04, 0.06, 0.09, 0.14, 0.22, 0.35, 0.08, 0.19]),
            (4, 10, [0.03, 0.07, 0.10, 0.13, 0.16, 0.28, 0.41, 0.05, 0.09, 0.24]),
            (3, 9,  [0.05, 0.08, 0.09, 0.15, 0.21, 0.33, 0.04, 0.12, 0.29]),
            (2, 11, [0.03, 0.06, 0.08, 0.10, 0.14, 0.18, 0.25, 0.38, 0.07, 0.13, 0.31]),
            (1, 12, [0.04, 0.07, 0.08, 0.09, 0.10, 0.06, 0.09, 0.15, 0.22, 0.34, 0.08, 0.09]),
            (0, 10, [0.03, 0.06, 0.07, 0.09, 0.10, 0.08, 0.14, 0.19, 0.27, 0.09]),
        ]

        genders = ["M", "F"]
        educations = [
            "Higher education",
            "Secondary / secondary special",
            "Incomplete higher",
            "Lower secondary"
        ]
        statuses = ["pending", "approved", "rejected", "review"]

        created_apps = 0
        created_preds = 0

        for months_ago, count, probs in monthly_profiles:
            base_date = (now.replace(day=15, hour=10, minute=30, second=0, microsecond=0)
                         - timedelta(days=30 * months_ago))
            for idx in range(count):
                day_offset = random.randint(-10, 10)
                dt = min(now - timedelta(hours=1), base_date + timedelta(days=day_offset))
                ref = f"SYNTH-M{5 - months_ago + 1}-{idx + 1:02d}"

                if db.query(Application).filter(Application.customer_ref == ref).first():
                    continue

                prob = probs[idx % len(probs)]
                pred_val = 1 if prob >= THRESHOLD else 0
                amt_credit = round(random.choice([250000, 350000, 450000, 600000, 750000, 900000]), -3)
                amt_income = round(amt_credit * random.uniform(0.25, 0.55), -3)
                amt_annuity = round(amt_credit * random.uniform(0.04, 0.08), -2)

                if pred_val == 1:
                    status = random.choice(["rejected", "review"])
                    result_text = "[SYNTHETIC DEMO] Elevated risk — flagged for human review"
                else:
                    status = random.choice(["approved", "pending"])
                    result_text = "[SYNTHETIC DEMO] Lower risk — below review threshold"

                app = Application(
                    customer_ref=ref,
                    ext_source_2=round(max(0.05, min(0.95, 0.75 - prob)), 3),
                    ext_source_3=round(max(0.05, min(0.95, 0.70 - prob * 0.8)), 3),
                    amt_credit=amt_credit,
                    amt_annuity=amt_annuity,
                    amt_income_total=amt_income,
                    days_birth=random.randint(-21000, -8500),
                    days_employed=random.randint(-5000, -300),
                    days_id_publish=random.randint(-4500, -200),
                    region_rating=random.choice([1, 2, 2, 3]),
                    cnt_fam_members=random.choice([1, 2, 3, 4]),
                    code_gender=random.choice(genders),
                    education_type=random.choice(educations),
                    status=status,
                    is_active=True,
                    created_by=admin_id,
                    created_at=dt,
                    updated_at=dt,
                )
                db.add(app)
                db.flush()
                created_apps += 1

                prediction = Prediction(
                    application_id=app.id,
                    default_probability=round(prob, 4),
                    threshold_used=THRESHOLD,
                    prediction=pred_val,
                    result_text=result_text,
                    cost_at_threshold=None,
                    predicted_by=admin_id,
                    predicted_at=dt + timedelta(minutes=5),
                )
                db.add(prediction)
                created_preds += 1

        db.commit()
        print(f"Seeded {created_apps} SYNTHETIC applications and {created_preds} SYNTHETIC demo predictions (excluded from live KPIs).")
    finally:
        db.close()


if __name__ == "__main__":
    seed()
