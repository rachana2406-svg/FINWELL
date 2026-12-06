import csv
import os
import re
import sys
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

os.environ["SECRET_KEY"] = "test_only_super_strong_jwt_secret_key_64_chars_minimum_abcdef123456"
os.environ["CORS_ORIGINS"] = "http://localhost:5500,http://127.0.0.1:5500"
os.environ["ENVIRONMENT"] = "development"
os.environ["DATABASE_URL"] = "sqlite:///:memory:"

import database  # noqa: E402

TEST_ENGINE = create_engine(
    "sqlite:///:memory:",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=TEST_ENGINE)

import main  # noqa: E402
from backend.auth.jwt_handler import hash_password  # noqa: E402
from backend.models.user import User  # noqa: E402
from backend.models.application import Application  # noqa: E402
from backend.models.prediction import Prediction  # noqa: E402


def override_get_db():
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()


main.app.dependency_overrides[database.get_db] = override_get_db


@pytest.fixture(autouse=True)
def reset_db():
    prev_override = main.app.dependency_overrides.get(database.get_db)
    main.app.dependency_overrides[database.get_db] = override_get_db
    database.Base.metadata.drop_all(bind=TEST_ENGINE)
    database.Base.metadata.create_all(bind=TEST_ENGINE)
    db = TestingSessionLocal()
    try:
        advisor = User(
            username="phase3_advisor",
            full_name="Phase 3 Advisor",
            email="phase3@example.com",
            hashed_pw=hash_password("StrongAdvisor!1"),
            role="analyst",
            is_active=True,
            token_version=1,
        )
        db.add(advisor)
        db.commit()
    finally:
        db.close()
    try:
        client.cookies.clear()
        yield
    finally:
        client.cookies.clear()
        if prev_override is not None:
            main.app.dependency_overrides[database.get_db] = prev_override
        else:
            main.app.dependency_overrides.pop(database.get_db, None)


client = TestClient(main.app)


def _auth_header() -> dict:
    client.cookies.clear()
    res = client.post(
        "/auth/login",
        data={"username": "phase3_advisor", "password": "StrongAdvisor!1"},
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Origin": "http://localhost:5500",
        },
    )
    assert res.status_code == 200
    body = res.json()
    assert "access_token" not in body
    return {"X-CSRF-Token": body["csrf_token"]}


def test_empty_predictions_produce_empty_state_no_demo_or_proxies():
    headers = _auth_header()

    summary = client.get("/analytics/summary", headers=headers)
    assert summary.status_code == 200
    sbody = summary.json()
    assert sbody["total_predictions"] == 0
    assert sbody["flagged_predictions"] == 0
    assert sbody["flagged_share_pct"] is None
    assert sbody["avg_model_probability"] is None
    assert sbody["threshold"] == 0.11
    assert sbody["outcomes_available"] is False
    assert "default_rate" not in sbody
    assert "avg_cost" not in sbody

    monthly = client.get("/analytics/monthly-predictions", headers=headers)
    assert monthly.status_code == 200
    mbody = monthly.json()
    assert mbody["has_data"] is False
    assert mbody["monthly"] == []
    assert mbody["outcomes_available"] is False
    assert "recommendation" not in mbody
    assert "is_demo" not in mbody


def test_live_summary_and_monthly_use_real_predictions_only_and_exclude_synthetic():
    db = TestingSessionLocal()
    try:
        app_real = Application(customer_ref="CUST-REAL-1", amt_credit=500000, amt_income_total=300000, is_active=True)
        app_synth = Application(customer_ref="SYNTH-M1-01", amt_credit=500000, amt_income_total=300000, is_active=True)
        db.add_all([app_real, app_synth])
        db.flush()

        db.add_all([
            Prediction(
                application_id=app_real.id,
                default_probability=0.20,
                threshold_used=0.11,
                prediction=1,
                result_text="Elevated risk — flagged for human review",
                cost_at_threshold=None,
                predicted_at=datetime(2026, 3, 10, 10, 0, 0),
            ),
            Prediction(
                application_id=app_real.id,
                default_probability=0.04,
                threshold_used=0.11,
                prediction=0,
                result_text="Lower risk — below review threshold",
                cost_at_threshold=None,
                predicted_at=datetime(2026, 3, 12, 11, 0, 0),
            ),
            # Synthetic demo rows must be ignored in live KPIs/monthly/recent feeds
            Prediction(
                application_id=app_synth.id,
                default_probability=0.90,
                threshold_used=0.11,
                prediction=1,
                result_text="[SYNTHETIC DEMO] Elevated risk — flagged for human review",
                cost_at_threshold=None,
                predicted_at=datetime(2026, 2, 10, 10, 0, 0),
            ),
        ])
        db.commit()
    finally:
        db.close()

    headers = _auth_header()
    sbody = client.get("/analytics/summary", headers=headers).json()
    assert sbody["total_applications"] == 1
    assert sbody["total_predictions"] == 2
    assert sbody["flagged_predictions"] == 1
    assert sbody["flagged_share_pct"] == 50.0
    assert sbody["avg_model_probability"] == 0.12
    assert "default_rate" not in sbody
    assert "avg_cost" not in sbody

    mbody = client.get("/analytics/monthly-predictions", headers=headers).json()
    assert mbody["has_data"] is True
    assert "recommendation" not in mbody
    assert len(mbody["monthly"]) == 1
    row = mbody["monthly"][0]
    assert row["month"] == "Mar 2026"
    assert row["total"] == 2
    assert row["flagged"] == 1
    assert row["below_threshold"] == 1
    assert row["flagged_share_pct"] == 50.0
    assert row["avg_prob"] == 0.12
    assert "fp_proxy" not in row
    assert "fn_proxy" not in row
    assert "total_cost" not in row

    recent = client.get("/analytics/recent-predictions", headers=headers).json()
    assert len(recent) == 2
    assert all("[SYNTHETIC DEMO]" not in (r["result_text"] or "") for r in recent)


def test_offline_threshold_curves_grouped_by_model_matches_csv():
    headers = _auth_header()
    res = client.get("/analytics/threshold-curves", headers=headers)
    assert res.status_code == 200
    body = res.json()

    assert body["is_offline_validation"] is True
    assert body["describes_app_model"] is False
    assert body["app_model_threshold"] == 0.11
    assert body["scenario"] == "LGD 40% / Profit 5%"
    assert body["assumptions"]["lgd"] == 0.40
    assert body["assumptions"]["profit_margin"] == 0.05
    assert body["assumptions"]["hypothetical"] is True
    assert body["assumptions"]["stakeholder_approved"] is False
    assert body["units"] == "source-dataset units"
    assert set(body["omitted_models"]) == {"Logistic Regression", "SVM", "Decision Tree", "LightGBM"}

    with open(PROJECT_ROOT / "phase3_exposure_primary_threshold_curves.csv", newline="", encoding="utf-8") as f:
        csv_rows = list(csv.DictReader(f))
    expected_by_model = {}
    for r in csv_rows:
        expected_by_model.setdefault(r["Model"], []).append(r)

    returned_models = {m["model"]: m for m in body["models"]}
    assert list(returned_models.keys()) == list(expected_by_model.keys())
    for model_name, rows in expected_by_model.items():
        m = returned_models[model_name]
        assert len(m["points"]) == len(rows)
        min_csv = min(rows, key=lambda r: float(r["Total Cost"]))
        assert m["minimum"]["threshold"] == pytest.approx(float(min_csv["Threshold"]), abs=1e-4)
        assert m["minimum"]["total_cost"] == pytest.approx(float(min_csv["Total Cost"]), rel=1e-9)
        assert m["minimum"]["fn_cost"] == pytest.approx(float(min_csv["FN Cost"]), rel=1e-9)
        assert m["minimum"]["fp_cost"] == pytest.approx(float(min_csv["FP Cost"]), rel=1e-9)


def test_offline_cost_scenarios_parsed_by_scenario_and_model_matches_csv():
    headers = _auth_header()
    res = client.get("/analytics/cost-scenarios", headers=headers)
    assert res.status_code == 200
    body = res.json()

    assert body["is_offline_validation"] is True
    assert body["describes_app_model"] is False
    assert body["app_model_threshold"] == 0.11
    assert body["units"] == "source-dataset units"
    assert body["hypothetical"] is True
    assert body["stakeholder_approved"] is False

    with open(PROJECT_ROOT / "phase3_exposure_cost_results_all_scenarios.csv", newline="", encoding="utf-8") as f:
        csv_rows = list(csv.DictReader(f))

    assert len(body["results"]) == len(csv_rows) == 36
    assert len(body["scenarios"]) == 9
    assert len(body["models"]) == 4

    by_key = {(r["scenario"], r["model"]): r for r in body["results"]}
    for r in csv_rows:
        entry = by_key[(r["Scenario"], r["Model"])]
        assert entry["total_cost"] == pytest.approx(float(r["Total Cost"]), rel=1e-9)
        assert entry["threshold"] == pytest.approx(float(r["Threshold"]), abs=1e-4)
        assert entry["fn_cost"] + entry["fp_cost"] == pytest.approx(entry["total_cost"], rel=1e-9)

    # Cost assumptions metadata matches CSV values and authoritative notebook formula
    ca = body["cost_assumptions"]
    assert ca["primary_scenario"] == "LGD 40% / Profit 5%"
    assert ca["fn_rule"] == "sum(AMT_CREDIT for false negatives) * LGD"
    assert ca["fp_rule"] == "sum(AMT_CREDIT for false positives) * Profit Margin"
    assert ca["tp_tn_cost"] == 0
    assert ca["total_cost_formula"] == "Total Cost = FN Cost + FP Cost"
    assert ca["exposure_field"] == "AMT_CREDIT"
    assert ca["lgd_values"] == sorted({float(r["LGD"]) for r in csv_rows})
    assert ca["profit_margin_values"] == sorted({float(r["Profit Margin"]) for r in csv_rows})
    assert ca["dataset"] == "application_train.csv (validation split)"
    assert ca["validation_row_count"] == (
        int(float(csv_rows[0]["TN"]))
        + int(float(csv_rows[0]["FP"]))
        + int(float(csv_rows[0]["FN"]))
        + int(float(csv_rows[0]["TP"]))
    )
    assert ca["candidate_models"] == body["models"]
    assert ca["hypothetical"] is True
    assert ca["stakeholder_approved"] is False
    assert "source-dataset units" in ca["cost_units"]


def test_frontend_has_no_chartjs_no_inr_on_offline_charts_and_no_unsafe_dom():
    for rel in ["frontend/index.html", "frontend/dashboard.html", "frontend/analytics.html", "frontend/js/dashboard.js", "frontend/js/analytics.js", "frontend/js/spa.js"]:
        text = (PROJECT_ROOT / rel).read_text(encoding="utf-8")
        assert "chart.js" not in text.lower()
        assert "new chart(" not in text.lower()
        forbidden = re.compile(r"innerHTML|insertAdjacentHTML|document\.write|onclick=|onchange=|onsubmit=", re.IGNORECASE)
        assert not forbidden.findall(text), f"Unsafe DOM pattern in {rel}"

    index_html = (PROJECT_ROOT / "frontend/index.html").read_text(encoding="utf-8")
    analytics_html = index_html.split('id="view-analytics"', 1)[1].split('</section>', 1)[0]
    analytics_js = (PROJECT_ROOT / "frontend/js/analytics.js").read_text(encoding="utf-8")
    assert "₹" not in analytics_html
    assert "₹" not in analytics_js
    assert "INR" not in analytics_html
    assert "INR" not in analytics_js
    assert "Optimal (0.11)" not in analytics_js
    assert "source-dataset units" in analytics_html
    assert "source-dataset units" in analytics_js
    assert "historical" not in analytics_html.lower()
    assert "historical" not in analytics_js.lower()
    assert "liveThresholdNotice" not in analytics_html
    assert "liveThresholdValue" not in analytics_html
    assert "live portfolio vs. saved offline evaluation" not in analytics_html.lower()
    assert "renderLiveThresholdLabel" in analytics_js
    assert "costAssumptionsCard" in analytics_html
    assert "costAssumptionsContent" in analytics_html
    assert "Cost assumptions" in analytics_html
    assert "renderCostAssumptions" in analytics_js
    assert "res.cost_assumptions" in analytics_js
    assert "describeScenarioApproval" in analytics_js
    assert "primaryScenarioStatusNotice" in analytics_js
    assert "thresholdPrimarySubtitle" in analytics_html
    assert "meta.hypothetical" in analytics_js
    assert "assumptions.stakeholder_approved" in analytics_js
    assert "Not marked hypothetical" in analytics_js
    assert "Observed" not in analytics_js
    assert "0.11" not in analytics_html
    assert "0.11" not in analytics_js

    assert "index.html#/analytics" in (PROJECT_ROOT / "frontend/analytics.html").read_text(encoding="utf-8")
    assert "index.html#/dashboard" in (PROJECT_ROOT / "frontend/dashboard.html").read_text(encoding="utf-8")

    import backend.routers.analytics as analytics_router
    assert main.THRESHOLD == 0.11
    assert analytics_router.CURRENT_THRESHOLD == main.THRESHOLD
    main_src = (PROJECT_ROOT / "main.py").read_text(encoding="utf-8")
    analytics_src = (PROJECT_ROOT / "backend/routers/analytics.py").read_text(encoding="utf-8")
    assert "= 0.11" not in main_src
    assert "= 0.11" not in analytics_src

    dash_html = index_html.split('id="view-dashboard"', 1)[1].split('id="view-applications"', 1)[0]
    dash_js = (PROJECT_ROOT / "frontend/js/dashboard.js").read_text(encoding="utf-8")
    assert "Default Rate" not in dash_html
    assert "FP Proxy" not in dash_html
    assert "fp_proxy" not in dash_js
    assert "fn_proxy" not in dash_js

    # Ensure seed_monthly_data is never invoked by main.py or batch startup scripts
    for startup in ["main.py", "START_APP.bat", "run.bat"]:
        assert "seed_monthly_data" not in (PROJECT_ROOT / startup).read_text(encoding="utf-8")


def test_scenario_approval_wording_across_all_metadata_cases():
    import shutil
    import subprocess

    node = shutil.which("node")
    assert node is not None, "Node.js is required to test frontend/js/analytics.js metadata combinations"

    script = r"""
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');

function makeNode(tag) {
  return {
    tagName: tag,
    id: '',
    textContent: '',
    children: [],
    style: { cssText: '' },
    append(...nodes) { this.children.push(...nodes); },
    appendChild(n) { this.children.push(n); },
    replaceChildren(...nodes) { this.children = [...nodes]; },
    flatText() {
      return (this.textContent || '') + this.children.map(c => typeof c.flatText === 'function' ? c.flatText() : (c.textContent || '')).join('');
    }
  };
}

const costContainer = makeNode('div');
const ctx = {
  document: {
    getElementById: (id) => (id === 'costAssumptionsContent' ? costContainer : null),
    createElement: (tag) => makeNode(tag),
    createTextNode: (txt) => ({ textContent: String(txt) }),
  },
  el: (tag, cls, txt) => Object.assign(makeNode(tag), { textContent: txt || '' }),
};
vm.createContext(ctx);
vm.runInContext(fs.readFileSync('frontend/js/analytics.js', 'utf8'), ctx, { filename: 'analytics.js' });

function baseAssumptions(overrides) {
  return Object.assign({
    primary_scenario: 'LGD 40% / Profit 5%',
    fn_rule: 'sum(AMT_CREDIT for false negatives) * LGD',
    fp_rule: 'sum(AMT_CREDIT for false positives) * Profit Margin',
    tp_tn_cost: 0,
    total_cost_formula: 'Total Cost = FN Cost + FP Cost',
    exposure_field: 'AMT_CREDIT',
    lgd_values: [0.2, 0.4, 0.6],
    profit_margin_values: [0.02, 0.05, 0.1],
    cost_units: 'aggregated source-dataset units',
    rate_units: 'dimensionless proportion',
    dataset: 'application_train.csv (validation split)',
    validation_row_count: 46127,
    candidate_models: ['GradientBoostingClassifier'],
  }, overrides);
}

// 1. hypothetical: true, stakeholder_approved: false
assert.deepStrictEqual(
  JSON.parse(JSON.stringify(ctx.describeScenarioApproval({ hypothetical: true, stakeholder_approved: false }))),
  { hypText: 'Hypothetical assumption', apprText: 'Not stakeholder-approved' }
);
ctx.renderCostAssumptions(baseAssumptions({ hypothetical: true, stakeholder_approved: false }));
let txt = costContainer.flatText();
assert(txt.includes('Hypothetical assumption; Not stakeholder-approved.'));
assert(txt.includes('Has not been approved by the stakeholder.'));
assert(!txt.includes('Observed'));

// 2. hypothetical: true, stakeholder_approved: true
assert.deepStrictEqual(
  JSON.parse(JSON.stringify(ctx.describeScenarioApproval({ hypothetical: true, stakeholder_approved: true }))),
  { hypText: 'Hypothetical assumption', apprText: 'Stakeholder-approved' }
);
ctx.renderCostAssumptions(baseAssumptions({ hypothetical: true, stakeholder_approved: true }));
txt = costContainer.flatText();
assert(txt.includes('Hypothetical assumption; Stakeholder-approved.'));
assert(txt.includes('Marked stakeholder-approved in the scenario metadata.'));
assert(!txt.includes('Observed'));

// 3. hypothetical: false, stakeholder_approved: false
assert.deepStrictEqual(
  JSON.parse(JSON.stringify(ctx.describeScenarioApproval({ hypothetical: false, stakeholder_approved: false }))),
  { hypText: 'Not marked hypothetical', apprText: 'Not stakeholder-approved' }
);
ctx.renderCostAssumptions(baseAssumptions({ hypothetical: false, stakeholder_approved: false }));
txt = costContainer.flatText();
assert(txt.includes('Not marked hypothetical; Not stakeholder-approved.'));
assert(txt.includes('Has not been approved by the stakeholder.'));
assert(!txt.includes('Observed'));

// 4. hypothetical: false, stakeholder_approved: true
assert.deepStrictEqual(
  JSON.parse(JSON.stringify(ctx.describeScenarioApproval({ hypothetical: false, stakeholder_approved: true }))),
  { hypText: 'Not marked hypothetical', apprText: 'Stakeholder-approved' }
);
ctx.renderCostAssumptions(baseAssumptions({ hypothetical: false, stakeholder_approved: true }));
txt = costContainer.flatText();
assert(txt.includes('Not marked hypothetical; Stakeholder-approved.'));
assert(txt.includes('Marked stakeholder-approved in the scenario metadata.'));
assert(!txt.includes('Observed'));

// 5. Missing / invalid metadata -> neutral unavailable messages (no approval or observation claims)
for (const invalidMeta of [null, undefined, {}, { hypothetical: 'false', stakeholder_approved: 'true' }, { hypothetical: 0, stakeholder_approved: 1 }]) {
  const res = JSON.parse(JSON.stringify(ctx.describeScenarioApproval(invalidMeta)));
  assert.strictEqual(res.hypText, 'Hypothetical status unavailable');
  assert.strictEqual(res.apprText, 'Stakeholder approval status unavailable');
}

ctx.renderCostAssumptions(baseAssumptions({ hypothetical: 'yes', stakeholder_approved: null }));
txt = costContainer.flatText();
assert(txt.includes('Hypothetical status unavailable; Stakeholder approval status unavailable.'));
assert(txt.includes('Stakeholder approval status unavailable.'));
assert(!txt.includes('Observed'));
assert(!txt.includes('Stakeholder-approved'));

for (const badObj of [null, undefined, 'invalid', []]) {
  ctx.renderCostAssumptions(badObj);
  assert.strictEqual(costContainer.textContent, 'Cost assumption metadata unavailable.');
}
console.log('ALL_SCENARIO_APPROVAL_CASES_OK');
"""
    res = subprocess.run([node, "-e", script], cwd=PROJECT_ROOT, capture_output=True, text=True)
    assert res.returncode == 0, res.stderr
    assert "ALL_SCENARIO_APPROVAL_CASES_OK" in res.stdout
