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

import pandas as pd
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

from evaluate_classifier_comparison import TARGET  # noqa: E402
from evaluate_classifier_holdout import reconstruct_documented_split  # noqa: E402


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
            username="holdout_advisor",
            full_name="Holdout Advisor",
            email="holdout@example.com",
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
        data={"username": "holdout_advisor", "password": "StrongAdvisor!1"},
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Origin": "http://localhost:5500",
        },
    )
    assert res.status_code == 200
    return {"X-CSRF-Token": res.json()["csrf_token"]}

HOLDOUT_SUMMARY_CSV = PROJECT_ROOT / "classifier_comparison_holdout_summary.csv"
HOLDOUT_SUBGROUP_CSV = PROJECT_ROOT / "classifier_comparison_holdout_subgroup_metrics.csv"
HOLDOUT_NOTE_MD = PROJECT_ROOT / "CLASSIFIER_COMPARISON_HOLDOUT_NOTE.md"
VAL_SUMMARY_CSV = PROJECT_ROOT / "classifier_comparison_summary.csv"

EXPECTED_MODELS = {
    "Logistic Regression",
    "SVM - LinearSVC (Sigmoid Calibrated)",
    "Decision Tree",
    "Random Forest - balanced_subsample",
    "Random Forest - no class weighting",
}


def _read_csv(path: Path) -> list[dict[str, str]]:
    assert path.is_file(), f"Missing generated file: {path}"
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _finite(val_str: str, field: str) -> float:
    val = float(val_str)
    assert math.isfinite(val), f"Non-finite value for {field}: {val_str}"
    return val


def test_documented_split_counts_rates_and_disjointness():
    target_all = pd.read_csv(PROJECT_ROOT / "application_train.csv", usecols=[TARGET])[TARGET].astype(int)
    assert len(target_all) == 307511

    train_ids, val_ids, holdout_ids = reconstruct_documented_split(target_all)
    assert len(train_ids) == 199881
    assert len(val_ids) == 46127
    assert len(holdout_ids) == 61503

    s_tr, s_va, s_ho = set(map(int, train_ids)), set(map(int, val_ids)), set(map(int, holdout_ids))
    assert not (s_tr & s_va)
    assert not (s_tr & s_ho)
    assert not (s_va & s_ho)
    assert len(s_tr | s_va | s_ho) == 307511

    assert int(target_all.iloc[train_ids].sum()) == 16136
    assert int(target_all.iloc[val_ids].sum()) == 3724
    assert int(target_all.iloc[holdout_ids].sum()) == 4965


def test_holdout_summary_uses_validation_thresholds_and_reconciles():
    val_summary = {r["Model"]: r for r in _read_csv(VAL_SUMMARY_CSV)}
    holdout_rows = _read_csv(HOLDOUT_SUMMARY_CSV)

    assert {r["Model"] for r in holdout_rows} == EXPECTED_MODELS
    assert {r["Classifier"] for r in holdout_rows} == {
        "Logistic Regression",
        "SVM",
        "Decision Tree",
        "Random Forest",
    }
    assert len(holdout_rows) == 5

    for row in holdout_rows:
        m = row["Model"]
        assert int(row["Holdout Rows"]) == 61503
        assert row["Dataset"] == "application_train.csv"
        assert row["Primary Scenario"] == "LGD 40% / Profit 5%"
        assert _finite(row["Threshold"], "Threshold") == pytest.approx(
            float(val_summary[m]["Threshold"]), abs=1e-9
        )
        assert _finite(row["Positive Rate"], "Positive Rate") == pytest.approx(4965 / 61503, rel=1e-9)

        roc_auc = _finite(row["ROC-AUC"], "ROC-AUC")
        ap = _finite(row["Average Precision"], "Average Precision")
        recall = _finite(row["Recall"], "Recall")
        precision = _finite(row["Precision"], "Precision")
        f1 = _finite(row["F1-score"], "F1-score")
        accuracy = _finite(row["Accuracy"], "Accuracy")
        fn_cost = _finite(row["FN Cost"], "FN Cost")
        fp_cost = _finite(row["FP Cost"], "FP Cost")
        total_cost = _finite(row["Total Cost"], "Total Cost")

        assert 0.0 <= roc_auc <= 1.0
        assert 0.0 <= ap <= 1.0
        assert fn_cost >= 0.0 and fp_cost >= 0.0
        assert fn_cost + fp_cost == pytest.approx(total_cost, rel=1e-9, abs=1e-6)

        tn, fp, fn, tp = int(row["TN"]), int(row["FP"]), int(row["FN"]), int(row["TP"])
        assert tp + fn == 4965
        assert tn + fp == 56538
        assert tn + fp + fn + tp == 61503
        assert recall == pytest.approx(tp / (tp + fn), rel=1e-9)
        assert precision == pytest.approx(tp / (tp + fp), rel=1e-9)
        assert f1 == pytest.approx((2 * precision * recall) / (precision + recall), rel=1e-9)
        assert accuracy == pytest.approx((tp + tn) / 61503, rel=1e-9)


def test_holdout_subgroup_reconciles_and_fully_suppresses_small_groups():
    val_summary = {r["Model"]: r for r in _read_csv(VAL_SUMMARY_CSV)}
    sg_rows = _read_csv(HOLDOUT_SUBGROUP_CSV)

    assert {r["Model"] for r in sg_rows} == EXPECTED_MODELS
    assert len(sg_rows) == 15  # 5 models x 3 CODE_GENDER groups (F, M, XNA)

    by_model = {}
    for r in sg_rows:
        by_model.setdefault(r["Model"], []).append(r)

    suppressed_fields = (
        "Holdout Cases",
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

    for model_name, rows in by_model.items():
        expected_thr = float(val_summary[model_name]["Threshold"])
        reported = [r for r in rows if r["Suppressed"] == "False"]
        suppressed = [r for r in rows if r["Suppressed"] == "True"]
        assert {r["Subgroup Value"] for r in reported} == {"F", "M"}
        assert {r["Subgroup Value"] for r in suppressed} == {"XNA"}

        for r in suppressed:
            assert float(r["Threshold"]) == pytest.approx(expected_thr, abs=1e-9)
            assert "100" in r["Support Status"]
            for field in suppressed_fields:
                assert r[field] == ""

        reported_cases = sum(int(r["Holdout Cases"]) for r in reported)
        reported_pos = sum(int(r["Positive Outcomes"]) for r in reported)
        reported_neg = sum(int(r["Negative Outcomes"]) for r in reported)
        # Suppressed remainder must be strictly between 1 and 99 cases
        suppressed_remainder = 61503 - reported_cases
        assert 1 <= suppressed_remainder < 100
        assert reported_pos + reported_neg == reported_cases
        assert 4965 - suppressed_remainder <= reported_pos <= 4965
        assert 56538 - suppressed_remainder <= reported_neg <= 56538

        for r in reported:
            assert float(r["Threshold"]) == pytest.approx(expected_thr, abs=1e-9)
            n = int(r["Holdout Cases"])
            pos = int(r["Positive Outcomes"])
            neg = int(r["Negative Outcomes"])
            tp, tn, fp, fn = int(r["TP"]), int(r["TN"]), int(r["FP"]), int(r["FN"])
            assert n >= 100
            assert tp + fn == pos
            assert tn + fp == neg
            assert pos + neg == n
            assert _finite(r["Positive Prediction Rate"], "PPR") == pytest.approx((tp + fp) / n, rel=1e-9)
            recall = _finite(r["Recall (TPR)"], "Recall")
            fnr = _finite(r["False Negative Rate"], "FNR")
            assert recall == pytest.approx(tp / pos, rel=1e-9)
            assert fnr == pytest.approx(fn / pos, rel=1e-9)
            assert recall + fnr == pytest.approx(1.0, rel=1e-9)
            assert _finite(r["False Positive Rate"], "FPR") == pytest.approx(fp / neg, rel=1e-9)
            assert _finite(r["Precision"], "Precision") == pytest.approx(tp / (tp + fp), rel=1e-9)


def test_holdout_note_and_safety_constraints():
    note = HOLDOUT_NOTE_MD.read_text(encoding="utf-8")
    assert "61,503" in note
    assert "199,881" in note
    assert "46,127" in note
    assert "random_state=42" in note
    assert "hypothetical and not stakeholder-approved" in note
    assert "not** a fairness certification" in note
    assert "credit_default_model.pkl" in note
    assert "0.11" in note
    assert "unfair" not in note.lower()
    # Exact small-group count must not appear in note
    assert "XNA: 2" not in note and "2 held-out" not in note

    for path in (HOLDOUT_SUMMARY_CSV, HOLDOUT_SUBGROUP_CSV, HOLDOUT_NOTE_MD):
        text = path.read_text(encoding="utf-8")
        assert "SK_ID_CURR" not in text
        assert "DAYS_BIRTH" not in text

    pkl_files = [p.name for p in PROJECT_ROOT.glob("*.pkl")] + [p.name for p in PROJECT_ROOT.glob("*.joblib")]
    assert pkl_files == ["credit_default_model.pkl"]
    digest = hashlib.sha256((PROJECT_ROOT / "credit_default_model.pkl").read_bytes()).hexdigest()
    assert digest == "f8a456c3e17106f3bf738151af92f6c43e3b7a6d7108e1ccb25699b4f5e2ad58"
    assert digest in (PROJECT_ROOT / "MODEL_FREEZE.md").read_text(encoding="utf-8")


def test_holdout_endpoint_auth_parity_and_suppression(monkeypatch, tmp_path):
    unauth = client.get("/analytics/classifier-comparison-holdout")
    assert unauth.status_code == 401

    headers = _auth_header()
    res = client.get("/analytics/classifier-comparison-holdout", headers=headers)
    assert res.status_code == 200
    body = res.json()

    assert body["is_offline_validation"] is False
    assert body["is_independent_holdout"] is True
    assert body["describes_app_model"] is False
    assert body["is_exploratory_diagnostic"] is True
    assert body["is_fairness_certification"] is False
    assert body["app_model_threshold"] == 0.11
    assert body["units"] == "source-dataset units"
    assert body["classifier_families"] == [
        "Logistic Regression",
        "SVM",
        "Decision Tree",
        "Random Forest",
    ]
    assert body["dataset"]["holdout_rows"] == 61503
    assert body["primary_cost_scenario"]["scenario"] == "LGD 40% / Profit 5%"
    assert body["primary_cost_scenario"]["hypothetical"] is True
    assert body["primary_cost_scenario"]["stakeholder_approved"] is False

    csv_summary = _read_csv(HOLDOUT_SUMMARY_CSV)
    assert len(body["summary"]) == len(csv_summary) == 5
    for got, exp in zip(body["summary"], csv_summary):
        assert got["classifier"] == exp["Classifier"]
        assert got["model"] == exp["Model"]
        assert got["holdout_rows"] == int(exp["Holdout Rows"]) == 61503
        assert got["threshold"] == pytest.approx(float(exp["Threshold"]), abs=1e-4)
        assert got["roc_auc"] == pytest.approx(float(exp["ROC-AUC"]), rel=1e-9)
        assert got["average_precision"] == pytest.approx(float(exp["Average Precision"]), rel=1e-9)
        assert got["recall"] == pytest.approx(float(exp["Recall"]), rel=1e-9)
        assert got["precision"] == pytest.approx(float(exp["Precision"]), rel=1e-9)
        assert got["f1_score"] == pytest.approx(float(exp["F1-score"]), rel=1e-9)
        assert got["accuracy"] == pytest.approx(float(exp["Accuracy"]), rel=1e-9)
        assert got["total_cost"] == pytest.approx(float(exp["Total Cost"]), rel=1e-9)
        assert got["tp"] == int(exp["TP"])
        assert got["tn"] == int(exp["TN"])
        assert got["fp"] == int(exp["FP"])
        assert got["fn"] == int(exp["FN"])

    csv_sg = _read_csv(HOLDOUT_SUBGROUP_CSV)
    assert len(body["subgroup_rows"]) == len(csv_sg) == 15
    assert len(body["models"]) == 5
    for got, exp in zip(body["subgroup_rows"], csv_sg):
        assert got["model"] == exp["Model"]
        assert got["subgroup_value"] == exp["Subgroup Value"]
        if exp["Suppressed"] == "True":
            assert got["suppressed"] is True
            for null_col in (
                "holdout_cases",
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
                assert got[null_col] is None
        else:
            assert got["suppressed"] is False
            assert got["holdout_cases"] == int(exp["Holdout Cases"])
            assert got["positive_outcomes"] == int(exp["Positive Outcomes"])
            assert got["tp"] == int(exp["TP"])
            assert got["tn"] == int(exp["TN"])
            assert got["fp"] == int(exp["FP"])
            assert got["fn"] == int(exp["FN"])

    sup_groups = body["subgroup"]["suppressed_groups"]
    assert len(sup_groups) == 1
    assert sup_groups[0]["group"] == "XNA"
    assert "holdout_cases" not in sup_groups[0]
    assert "validation_cases" not in sup_groups[0]

    broken = dict(analytics_router.HOLDOUT_ARTIFACT_PATHS)
    broken["summary"] = tmp_path / "missing_holdout_secret.csv"
    monkeypatch.setattr(analytics_router, "HOLDOUT_ARTIFACT_PATHS", broken)
    err_res = client.get("/analytics/classifier-comparison-holdout", headers=headers)
    assert err_res.status_code == 200
    assert err_res.json()["error"] == "Held-out evaluation data unavailable"
    assert str(tmp_path) not in err_res.text
    assert "missing_holdout_secret.csv" not in err_res.text


def test_frontend_holdout_view_stays_distinct_and_shows_disclosures():
    index_html = (PROJECT_ROOT / "frontend/index.html").read_text(encoding="utf-8")
    html = index_html.split('id="view-analytics"', 1)[1].split('</section>', 1)[0]
    js = (PROJECT_ROOT / "frontend/js/analytics.js").read_text(encoding="utf-8")

    for elem_id in (
        "holdoutEvaluationCard",
        "hoSectionSubtitle",
        "hoContextBanner",
        "hoFamilySummaryNote",
        "hoSummaryTable",
        "hoSubgroupModelSelect",
        "hoSubgroupTable",
    ):
        assert elem_id in html

    assert "/analytics/classifier-comparison-holdout" in js
    assert "0.11" not in html
    assert "0.11" not in js
    assert "unfair" not in html.lower()
    assert "unfair" not in js.lower()
    assert "historical" not in html.lower()
    assert "historical" not in js.lower()
    assert "Observed" not in js
    forbidden = re.compile(r"innerHTML|insertAdjacentHTML|document\.write|onclick=|onchange=|onsubmit=", re.IGNORECASE)
    assert not forbidden.findall(html)
    assert not forbidden.findall(js)

    node = shutil.which("node")
    assert node is not None, "Node.js is required"

    headers = _auth_header()
    payload = client.get("/analytics/classifier-comparison-holdout", headers=headers).json()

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
  'liveThresholdValue', 'hoSectionSubtitle', 'hoContextBanner',
  'hoFamilySummaryNote', 'hoSummaryTable', 'hoSubgroupModelSelect', 'hoSubgroupTable',
  'ccSummaryTable', 'sgMetricsTable'
].forEach(id => { byId[id] = makeNode('div'); byId[id].id = id; });
byId.ccSummaryTable.textContent = 'VALIDATION_SENTINEL';
byId.sgMetricsTable.textContent = 'VALIDATION_SUBGROUP_SENTINEL';

const sandbox = {
  el: (tag, cls, text) => makeNode(tag, cls, text),
  apiFetch: async (path) => (path === '/analytics/classifier-comparison-holdout' ? payload : null),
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
  await sandbox.loadHoldoutEvaluation();

  // Existing validation tables remain completely untouched
  assert.strictEqual(byId.ccSummaryTable.textContent, 'VALIDATION_SENTINEL');
  assert.strictEqual(byId.sgMetricsTable.textContent, 'VALIDATION_SUBGROUP_SENTINEL');

  const bannerText = collectText(byId.hoContextBanner);
  assert(bannerText.includes('validation data before the held-out evaluation'));
  assert(bannerText.includes('not results from the frozen live LightGBM model'));
  assert(bannerText.includes('0.11'));
  assert(bannerText.includes('application_train.csv'));
  assert(bannerText.includes('61,503'));
  assert(bannerText.includes('TARGET = 1'));
  assert(bannerText.includes('Hypothetical assumption'));
  assert(bannerText.includes('Not stakeholder-approved'));
  assert(bannerText.includes('source-dataset units'));
  assert(bannerText.includes('exploratory diagnostics rather than a fairness certification'));

  assert(byId.hoFamilySummaryNote.textContent.includes('4 classifier families'));
  assert(byId.hoFamilySummaryNote.textContent.includes('both Random Forest variants'));

  // 5 configurations in holdout overall summary
  assert.strictEqual(byId.hoSummaryTable.children.length, 5);
  const sumText = collectText(byId.hoSummaryTable);
  for (const expected of [
    'Logistic Regression', '0.12', '0.7304',
    'SVM - LinearSVC (Sigmoid Calibrated)', '0.11', '0.7302',
    'Decision Tree', '0.6882',
    'Random Forest - balanced_subsample', '0.52', '0.7439',
    'Random Forest - no class weighting', '0.7428',
  ]) {
    assert(sumText.includes(expected), 'Missing holdout summary item: ' + expected);
  }

  // 15 rows in holdout subgroup table; XNA suppressed without revealing exact count (2)
  assert.strictEqual(byId.hoSubgroupTable.children.length, 15);
  const xnaRows = byId.hoSubgroupTable.children.filter(tr => collectText(tr).includes('XNA'));
  assert.strictEqual(xnaRows.length, 5);
  for (const row of xnaRows) {
    const cells = row.children;
    const supportCell = collectText(cells[3]);
    assert(supportCell.includes('Suppressed (< 100 cases)'));
    assert(!/\b2\b/.test(supportCell), 'Exact count 2 leaked in suppressed cell: ' + supportCell);
    for (let i = 4; i < cells.length; i++) {
      assert.strictEqual(collectText(cells[i]).trim(), 'Suppressed');
    }
  }

  // Subgroup filter works
  byId.hoSubgroupModelSelect.value = '4';
  byId.hoSubgroupModelSelect.listeners.change.forEach(fn => fn());
  assert.strictEqual(byId.hoSubgroupTable.children.length, 3);
  assert(collectText(byId.hoSubgroupTable).includes('Random Forest - no class weighting'));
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
        assert proc.returncode == 0, f"Holdout frontend harness failed:\nSTDOUT:{proc.stdout}\nSTDERR:{proc.stderr}"
    finally:
        Path(payload_path).unlink(missing_ok=True)
        Path(harness_path).unlink(missing_ok=True)

