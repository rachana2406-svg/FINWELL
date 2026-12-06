import csv
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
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
database.engine = TEST_ENGINE
database.SessionLocal = TestingSessionLocal

import main  # noqa: E402
from backend.auth.jwt_handler import hash_password  # noqa: E402
from backend.models.user import User  # noqa: E402
import backend.routers.analytics as analytics_router  # noqa: E402


def override_get_db():
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()


@pytest.fixture(autouse=True)
def reset_db():
    prev_override = main.app.dependency_overrides.get(database.get_db)
    main.app.dependency_overrides[database.get_db] = override_get_db
    database.Base.metadata.drop_all(bind=TEST_ENGINE)
    database.Base.metadata.create_all(bind=TEST_ENGINE)
    db = TestingSessionLocal()
    try:
        advisor = User(
            username="subgroup_advisor",
            full_name="Subgroup Advisor",
            email="subgroup@example.com",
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
        data={"username": "subgroup_advisor", "password": "StrongAdvisor!1"},
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Origin": "http://localhost:5500",
        },
    )
    assert res.status_code == 200
    return {"X-CSRF-Token": res.json()["csrf_token"]}

SUBGROUP_CSV = PROJECT_ROOT / "classifier_comparison_subgroup_metrics.csv"
SUBGROUP_META = PROJECT_ROOT / "classifier_comparison_subgroup_metadata.json"
SUMMARY_CSV = PROJECT_ROOT / "classifier_comparison_summary.csv"

EXPECTED_MODELS = {
    "Logistic Regression",
    "SVM - LinearSVC (Sigmoid Calibrated)",
    "Decision Tree",
    "Random Forest - balanced_subsample",
    "Random Forest - no class weighting",
}


def _read_csv(path: Path) -> list[dict[str, str]]:
    assert path.is_file(), f"Missing file: {path}"
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _finite(val_str: str, name: str) -> float:
    val = float(val_str)
    assert math.isfinite(val), f"Non-finite value for {name}: {val_str}"
    return val


def test_every_classifier_configuration_is_represented():
    rows = _read_csv(SUBGROUP_CSV)
    meta = json.loads(SUBGROUP_META.read_text(encoding="utf-8"))

    assert {r["Model"] for r in rows} == EXPECTED_MODELS
    assert {r["Classifier"] for r in rows} == {
        "Logistic Regression",
        "SVM",
        "Decision Tree",
        "Random Forest",
    }
    assert set(meta["thresholds_by_model"].keys()) == EXPECTED_MODELS
    assert len(rows) == 15  # 5 configurations x 3 CODE_GENDER groups (F, M, XNA)


def test_group_counts_reconcile_with_validation_population_and_targets():
    rows = _read_csv(SUBGROUP_CSV)
    meta = json.loads(SUBGROUP_META.read_text(encoding="utf-8"))
    summary_rows = {r["Model"]: r for r in _read_csv(SUMMARY_CSV)}

    assert meta["dataset"]["validation_rows"] == 46127
    assert meta["dataset"]["validation_positive_count"] == 3724
    assert meta["dataset"]["validation_negative_count"] == 42403

    by_model = {}
    for row in rows:
        by_model.setdefault(row["Model"], []).append(row)

    for model_name, model_rows in by_model.items():
        saved = summary_rows[model_name]
        assert float(model_rows[0]["Threshold"]) == pytest.approx(float(saved["Threshold"]), abs=1e-6)

        total_cases = sum(int(r["Validation Cases"]) for r in model_rows)
        assert total_cases == 46127

        unsuppressed = [r for r in model_rows if r["Suppressed"] == "False"]
        suppressed = [r for r in model_rows if r["Suppressed"] == "True"]
        assert {r["Subgroup Value"] for r in unsuppressed} == {"F", "M"}
        assert {r["Subgroup Value"] for r in suppressed} == {"XNA"}

        suppressed_cases = sum(int(r["Validation Cases"]) for r in suppressed)
        unsuppressed_pos = sum(int(r["Positive Outcomes"]) for r in unsuppressed)
        unsuppressed_neg = sum(int(r["Negative Outcomes"]) for r in unsuppressed)

        assert suppressed_cases == 1
        assert unsuppressed_pos + unsuppressed_neg + suppressed_cases == 46127
        assert unsuppressed_pos <= 3724 <= unsuppressed_pos + suppressed_cases
        assert unsuppressed_neg <= 42403 <= unsuppressed_neg + suppressed_cases


def test_metrics_are_finite_and_reconcile_with_group_confusion_counts():
    rows = _read_csv(SUBGROUP_CSV)

    for row in rows:
        if row["Suppressed"] == "True":
            continue
        n_cases = int(row["Validation Cases"])
        pos = int(row["Positive Outcomes"])
        neg = int(row["Negative Outcomes"])
        tp = int(row["TP"])
        tn = int(row["TN"])
        fp = int(row["FP"])
        fn = int(row["FN"])

        assert n_cases >= 100
        assert tp + fn == pos
        assert tn + fp == neg
        assert pos + neg == n_cases

        ppr = _finite(row["Positive Prediction Rate"], "Positive Prediction Rate")
        recall = _finite(row["Recall (TPR)"], "Recall (TPR)")
        fnr = _finite(row["False Negative Rate"], "False Negative Rate")
        fpr = _finite(row["False Positive Rate"], "False Positive Rate")
        precision = _finite(row["Precision"], "Precision")

        assert ppr == pytest.approx((tp + fp) / n_cases, rel=1e-9)
        assert recall == pytest.approx(tp / pos, rel=1e-9)
        assert fnr == pytest.approx(fn / pos, rel=1e-9)
        assert recall + fnr == pytest.approx(1.0, rel=1e-9)
        assert fpr == pytest.approx(fp / neg, rel=1e-9)
        assert precision == pytest.approx(tp / (tp + fp), rel=1e-9)


def test_small_groups_below_100_are_suppressed_and_no_row_level_data_exposed():
    rows = _read_csv(SUBGROUP_CSV)
    meta = json.loads(SUBGROUP_META.read_text(encoding="utf-8"))

    assert meta["subgroup"]["minimum_group_support"] == 100
    suppressed_rows = [r for r in rows if int(r["Validation Cases"]) < 100]
    assert len(suppressed_rows) == 5  # XNA across 5 configurations
    suppressed_fields = (
        "Positive Outcomes",
        "Negative Outcomes",
        "Positive Prediction Rate",
        "Recall (TPR)",
        "False Negative Rate",
        "False Positive Rate",
        "Precision",
        "TP",
        "TN",
        "FP",
        "FN",
    )
    for r in suppressed_rows:
        assert r["Suppressed"] == "True"
        assert "100" in r["Suppression Reason"]
        for field in suppressed_fields:
            assert r[field] == ""

    for path in (SUBGROUP_CSV, SUBGROUP_META):
        text = path.read_text(encoding="utf-8")
        assert "SK_ID_CURR" not in text
        assert "DAYS_BIRTH" not in text


def test_metadata_limitations_and_model_freeze_intact():
    meta = json.loads(SUBGROUP_META.read_text(encoding="utf-8"))

    assert meta["subgroup"]["field"] == "CODE_GENDER"
    assert meta["primary_cost_scenario"]["scenario"] == "LGD 40% / Profit 5%"
    assert meta["primary_cost_scenario"]["hypothetical"] is True
    assert meta["primary_cost_scenario"]["stakeholder_approved"] is False
    assert "NOT an independent fairness certification" in meta["diagnostic_classification"]
    assert "0.11" in meta["diagnostic_classification"]
    assert "credit_default_model.pkl" in meta["diagnostic_classification"]
    assert len(meta["limitations"]) >= 3

    digest = hashlib.sha256((PROJECT_ROOT / "credit_default_model.pkl").read_bytes()).hexdigest()
    assert digest == "f8a456c3e17106f3bf738151af92f6c43e3b7a6d7108e1ccb25699b4f5e2ad58"
    assert digest in (PROJECT_ROOT / "MODEL_FREEZE.md").read_text(encoding="utf-8")


def test_subgroup_diagnostics_endpoint_auth_parity_and_suppression(monkeypatch, tmp_path):
    unauth = client.get("/analytics/subgroup-diagnostics")
    assert unauth.status_code == 401

    headers = _auth_header()
    res = client.get("/analytics/subgroup-diagnostics", headers=headers)
    assert res.status_code == 200
    body = res.json()

    assert body["is_offline_validation"] is True
    assert body["describes_app_model"] is False
    assert body["is_exploratory_diagnostic"] is True
    assert body["is_fairness_certification"] is False
    assert body["app_model_threshold"] == 0.11

    meta = json.loads(SUBGROUP_META.read_text(encoding="utf-8"))
    assert body["dataset"] == meta["dataset"]
    assert body["primary_cost_scenario"] == meta["primary_cost_scenario"]
    assert body["thresholds_by_model"] == meta["thresholds_by_model"]

    # Suppression sanitization: exact small-group counts must not be exposed
    sg = body["subgroup"]
    assert sg["field"] == "CODE_GENDER"
    assert sg["minimum_group_support"] == 100
    assert "reported_groups" not in sg
    assert len(sg["suppressed_groups"]) == 1
    assert sg["suppressed_groups"][0]["group"] == "XNA"
    assert "validation_cases" not in sg["suppressed_groups"][0]
    assert "XNA: 1 case" not in res.text

    csv_rows = _read_csv(SUBGROUP_CSV)
    assert len(body["rows"]) == len(csv_rows) == 15
    assert len(body["models"]) == 5

    for got, exp in zip(body["rows"], csv_rows):
        assert got["classifier"] == exp["Classifier"]
        assert got["model"] == exp["Model"]
        assert got["threshold"] == pytest.approx(float(exp["Threshold"]), abs=1e-4)
        assert got["subgroup_value"] == exp["Subgroup Value"]
        if exp["Suppressed"] == "True":
            assert got["suppressed"] is True
            for null_field in (
                "validation_cases",
                "positive_outcomes",
                "negative_outcomes",
                "positive_outcome_rate",
                "positive_prediction_rate",
                "recall",
                "false_negative_rate",
                "false_positive_rate",
                "precision",
                "tp",
                "tn",
                "fp",
                "fn",
            ):
                assert got[null_field] is None
        else:
            assert got["suppressed"] is False
            n_cases = int(exp["Validation Cases"])
            pos = int(exp["Positive Outcomes"])
            assert got["validation_cases"] == n_cases
            assert got["positive_outcomes"] == pos
            assert got["negative_outcomes"] == int(exp["Negative Outcomes"])
            assert got["positive_outcome_rate"] == pytest.approx(
                meta["subgroup"]["reported_groups"][got["subgroup_value"]]["positive_rate"],
                rel=1e-9,
            )
            assert got["positive_prediction_rate"] == pytest.approx(float(exp["Positive Prediction Rate"]), rel=1e-9)
            assert got["recall"] == pytest.approx(float(exp["Recall (TPR)"]), rel=1e-9)
            assert got["false_negative_rate"] == pytest.approx(float(exp["False Negative Rate"]), rel=1e-9)
            assert got["false_positive_rate"] == pytest.approx(float(exp["False Positive Rate"]), rel=1e-9)
            assert got["precision"] == pytest.approx(float(exp["Precision"]), rel=1e-9)
            assert got["tp"] == int(exp["TP"])
            assert got["tn"] == int(exp["TN"])
            assert got["fp"] == int(exp["FP"])
            assert got["fn"] == int(exp["FN"])

    # Missing file returns sanitized unavailable response
    broken_paths = dict(analytics_router.SUBGROUP_ARTIFACT_PATHS)
    broken_paths["metrics"] = tmp_path / "hidden_subgroup.csv"
    monkeypatch.setattr(analytics_router, "SUBGROUP_ARTIFACT_PATHS", broken_paths)
    err_res = client.get("/analytics/subgroup-diagnostics", headers=headers)
    assert err_res.status_code == 200
    assert err_res.json()["error"] == "Offline subgroup diagnostics unavailable"
    assert str(tmp_path) not in err_res.text
    assert "hidden_subgroup.csv" not in err_res.text


def test_frontend_subgroup_diagnostics_displays_disclosures_and_hides_suppressed_counts():
    index_html = (PROJECT_ROOT / "frontend/index.html").read_text(encoding="utf-8")
    html = index_html.split('id="view-analytics"', 1)[1].split('</section>', 1)[0]
    js = (PROJECT_ROOT / "frontend/js/analytics.js").read_text(encoding="utf-8")

    for elem_id in (
        "subgroupDiagnosticsCard",
        "sgSectionSubtitle",
        "sgModelSelect",
        "sgContextBanner",
        "sgMetricsTable",
        "sgLimitationsBox",
    ):
        assert elem_id in html

    assert "/analytics/subgroup-diagnostics" in js
    assert "0.11" not in html
    assert "0.11" not in js
    assert "unfair" not in html.lower()
    assert "unfair" not in js.lower()
    forbidden = re.compile(r"innerHTML|insertAdjacentHTML|document\.write|onclick=|onchange=|onsubmit=", re.IGNORECASE)
    assert not forbidden.findall(html)
    assert not forbidden.findall(js)

    node = shutil.which("node")
    assert node is not None, "Node.js is required"

    headers = _auth_header()
    payload = client.get("/analytics/subgroup-diagnostics", headers=headers).json()

    harness = """
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');

const payload = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const jsCode = fs.readFileSync(process.argv[3], 'utf8');

function makeNode(tag, className = '', text = '') {
  return {
    tagName: String(tag).toUpperCase(),
    className,
    textContent: text === undefined || text === null ? '' : String(text),
    children: [],
    attributes: {},
    style: {},
    listeners: {},
    value: '',
    colSpan: 1,
    setAttribute(k, v) { this.attributes[k] = String(v); },
    appendChild(c) { this.children.push(c); return c; },
    append(...items) { items.forEach(x => this.children.push(x)); },
    replaceChildren(...items) { this.children = items.slice(); },
    addEventListener(ev, fn) { (this.listeners[ev] = this.listeners[ev] || []).push(fn); },
  };
}

function collectText(node) {
  if (!node) return '';
  if (typeof node === 'string') return node;
  if (node.text !== undefined && !node.tagName) return node.text;
  let out = node.textContent || '';
  if (Array.isArray(node.children)) out += node.children.map(collectText).join(' ');
  return out;
}

const byId = {};
[
  'liveThresholdValue', 'sgSectionSubtitle', 'sgModelSelect',
  'sgContextBanner', 'sgMetricsTable', 'sgLimitationsBox'
].forEach(id => { byId[id] = makeNode('div'); byId[id].id = id; });

const sandbox = {
  el: (tag, cls, text) => makeNode(tag, cls, text),
  apiFetch: async (path) => (path === '/analytics/subgroup-diagnostics' ? payload : null),
  document: {
    getElementById: (id) => byId[id] || null,
    createElement: (tag) => makeNode(tag),
    createElementNS: (_ns, tag) => makeNode(tag),
    createTextNode: (text) => ({ text: String(text) }),
  },
  console,
  Number,
  Math,
  Array,
  Map,
  Set,
  Object,
  String,
  parseInt,
};

vm.createContext(sandbox);
vm.runInContext(jsCode, sandbox);

(async () => {
  await sandbox.loadSubgroupDiagnostics();

  const bannerText = collectText(byId.sgContextBanner);
  assert(bannerText.includes('CODE_GENDER'));
  assert(bannerText.includes('not the frozen live LightGBM model'));
  assert(bannerText.includes('0.11'));
  assert(bannerText.includes('same validation split'));
  assert(bannerText.includes('exploratory diagnostics only, not an independent fairness certification'));
  assert(bannerText.includes('LGD 40% / Profit 5%'));
  assert(bannerText.includes('Hypothetical assumption'));
  assert(bannerText.includes('Not stakeholder-approved'));
  assert(!bannerText.toLowerCase().includes('unfair'));

  const limText = collectText(byId.sgLimitationsBox);
  assert(!limText.includes('XNA: 1'));
  assert(!limText.includes('1 case'));

  // All 5 configurations x 3 groups = 15 rows
  assert.strictEqual(byId.sgMetricsTable.children.length, 15);
  const fullTableText = collectText(byId.sgMetricsTable);
  for (const expected of [
    'Logistic Regression', 'Threshold 0.12',
    'SVM - LinearSVC (Sigmoid Calibrated)', 'Threshold 0.11',
    'Decision Tree',
    'Random Forest - balanced_subsample', 'Threshold 0.52',
    'Random Forest - no class weighting',
    '30,283 cases', '15,843 cases',
  ]) {
    assert(fullTableText.includes(expected), 'Missing expected text: ' + expected);
  }

  // Suppressed XNA rows must not reveal exact count (1) or rates/counts
  const xnaRows = byId.sgMetricsTable.children.filter(tr => collectText(tr).includes('XNA'));
  assert.strictEqual(xnaRows.length, 5);
  for (const row of xnaRows) {
    const cells = row.children;
    const supportCell = collectText(cells[3]);
    assert(supportCell.includes('Suppressed (insufficient support: fewer than 100 cases)'));
    assert(!/\b1\b/.test(supportCell), 'Exact count 1 leaked in suppressed support cell: ' + supportCell);
    for (let i = 4; i < cells.length; i++) {
      assert.strictEqual(collectText(cells[i]).trim(), 'Suppressed');
    }
  }

  // Filter dropdown isolates one configuration (3 rows: F, M, XNA)
  byId.sgModelSelect.value = '3';
  byId.sgModelSelect.listeners.change.forEach(fn => fn());
  assert.strictEqual(byId.sgMetricsTable.children.length, 3);
  assert(collectText(byId.sgMetricsTable).includes('Random Forest - balanced_subsample'));
  assert(collectText(byId.sgMetricsTable).includes('Threshold 0.52'));
})().catch(err => {
  console.error(err);
  process.exit(1);
});
"""

    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as pf:
        json.dump(payload, pf)
        payload_path = pf.name
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as hf:
        hf.write(harness)
        harness_path = hf.name

    try:
        proc = subprocess.run(
            [node, harness_path, payload_path, str(PROJECT_ROOT / "frontend/js/analytics.js")],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, f"Frontend subgroup harness failed:\nSTDOUT:{proc.stdout}\nSTDERR:{proc.stderr}"
    finally:
        Path(payload_path).unlink(missing_ok=True)
        Path(harness_path).unlink(missing_ok=True)

