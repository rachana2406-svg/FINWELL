import csv
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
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
            username="comparison_advisor",
            full_name="Comparison Advisor",
            email="comparison@example.com",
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
        data={"username": "comparison_advisor", "password": "StrongAdvisor!1"},
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Origin": "http://localhost:5500",
        },
    )
    assert res.status_code == 200
    return {"X-CSRF-Token": res.json()["csrf_token"]}

SUMMARY_CSV = PROJECT_ROOT / "classifier_comparison_summary.csv"
SCENARIOS_CSV = PROJECT_ROOT / "classifier_comparison_all_scenarios.csv"
CURVES_CSV = PROJECT_ROOT / "classifier_comparison_threshold_curves.csv"
METADATA_JSON = PROJECT_ROOT / "classifier_comparison_metadata.json"
NOTE_MD = PROJECT_ROOT / "CLASSIFIER_COMPARISON_NOTE.md"

EXPECTED_CLASSIFIERS = {
    "Logistic Regression",
    "SVM",
    "Decision Tree",
    "Random Forest",
}

EXPECTED_MODELS = {
    "Logistic Regression",
    "SVM - LinearSVC (Sigmoid Calibrated)",
    "Decision Tree",
    "Random Forest - balanced_subsample",
    "Random Forest - no class weighting",
}


def _read_csv_rows(path: Path) -> list[dict[str, str]]:
    assert path.is_file(), f"Missing generated file: {path}"
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _assert_finite(value_str: str, field_name: str) -> float:
    val = float(value_str)
    assert math.isfinite(val), f"Non-finite value for {field_name}: {value_str}"
    return val


def test_generated_outputs_exist_and_include_all_four_classifiers():
    summary_rows = _read_csv_rows(SUMMARY_CSV)
    scenario_rows = _read_csv_rows(SCENARIOS_CSV)
    curve_rows = _read_csv_rows(CURVES_CSV)
    metadata = json.loads(METADATA_JSON.read_text(encoding="utf-8"))
    note_text = NOTE_MD.read_text(encoding="utf-8")

    assert {r["Classifier"] for r in summary_rows} == EXPECTED_CLASSIFIERS
    assert {r["Classifier"] for r in scenario_rows} == EXPECTED_CLASSIFIERS
    assert {r["Classifier"] for r in curve_rows} == EXPECTED_CLASSIFIERS

    assert {r["Model"] for r in summary_rows} == EXPECTED_MODELS
    assert {r["Model"] for r in scenario_rows} == EXPECTED_MODELS
    assert {r["Model"] for r in curve_rows} == EXPECTED_MODELS
    assert len(summary_rows) == 5
    assert len(scenario_rows) == 45  # 5 models x 9 scenarios
    assert len(curve_rows) == 495   # 5 models x 99 thresholds

    assert {c["classifier"] for c in metadata["candidates"]} == EXPECTED_CLASSIFIERS
    for clf in EXPECTED_CLASSIFIERS:
        assert clf in note_text


def test_all_results_share_same_documented_validation_split():
    summary_rows = _read_csv_rows(SUMMARY_CSV)
    scenario_rows = _read_csv_rows(SCENARIOS_CSV)
    curve_rows = _read_csv_rows(CURVES_CSV)
    metadata = json.loads(METADATA_JSON.read_text(encoding="utf-8"))

    ds = metadata["dataset"]
    assert ds["source_file"] == "application_train.csv"
    assert ds["total_rows"] == 307511
    assert ds["train_rows"] == 199881
    assert ds["validation_rows"] == 46127
    assert ds["validation_positive_count"] == 3724
    assert ds["validation_negative_count"] == 42403
    assert ds["random_seed"] == 42
    assert ds["positive_class_definition"] == "TARGET == 1 (payment difficulties)"

    for row in summary_rows:
        assert row["Dataset"] == "application_train.csv"
        assert int(row["Validation Rows"]) == 46127
        assert _assert_finite(row["Positive Rate"], "Positive Rate") == pytest.approx(3724 / 46127, rel=1e-9)

    for row in summary_rows + scenario_rows + curve_rows:
        tn = int(float(row["TN"]))
        fp = int(float(row["FP"]))
        fn = int(float(row["FN"]))
        tp = int(float(row["TP"]))
        assert tn + fp == 42403
        assert tp + fn == 3724
        assert tn + fp + fn + tp == 46127


def test_metrics_curves_and_cost_totals_are_finite_and_reconcile():
    summary_rows = _read_csv_rows(SUMMARY_CSV)
    scenario_rows = _read_csv_rows(SCENARIOS_CSV)
    curve_rows = _read_csv_rows(CURVES_CSV)

    for row in summary_rows:
        roc_auc = _assert_finite(row["ROC-AUC"], "ROC-AUC")
        ap = _assert_finite(row["Average Precision"], "Average Precision")
        assert 0.0 <= roc_auc <= 1.0
        assert 0.0 <= ap <= 1.0

    for row in summary_rows + scenario_rows + curve_rows:
        threshold = _assert_finite(row["Threshold"], "Threshold")
        fn_cost = _assert_finite(row["FN Cost"], "FN Cost")
        fp_cost = _assert_finite(row["FP Cost"], "FP Cost")
        total_cost = _assert_finite(row["Total Cost"], "Total Cost")
        recall = _assert_finite(row["Recall"], "Recall")
        precision = _assert_finite(row["Precision"], "Precision")
        f1 = _assert_finite(row["F1-score"], "F1-score")
        accuracy = _assert_finite(row["Accuracy"], "Accuracy")

        assert 0.01 <= threshold <= 0.99
        assert fn_cost >= 0.0
        assert fp_cost >= 0.0
        assert fn_cost + fp_cost == pytest.approx(total_cost, rel=1e-9, abs=1e-6)

        tn = int(float(row["TN"]))
        fp = int(float(row["FP"]))
        fn = int(float(row["FN"]))
        tp = int(float(row["TP"]))
        assert recall == pytest.approx(tp / (tp + fn), rel=1e-9)
        expected_prec = tp / (tp + fp) if (tp + fp) > 0 else 0.0
        assert precision == pytest.approx(expected_prec, rel=1e-9)
        expected_f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0
        assert f1 == pytest.approx(expected_f1, rel=1e-9)
        assert accuracy == pytest.approx((tp + tn) / 46127, rel=1e-9)

    # Confirm primary summary matches the cost-minimizing primary curve row for each model
    curves_by_model = {}
    for row in curve_rows:
        curves_by_model.setdefault(row["Model"], []).append(row)

    for s_row in summary_rows:
        m = s_row["Model"]
        pts = curves_by_model[m]
        assert len(pts) == 99
        min_pt = min(pts, key=lambda p: float(p["Total Cost"]))
        assert float(s_row["Threshold"]) == pytest.approx(float(min_pt["Threshold"]), abs=1e-9)
        assert float(s_row["Total Cost"]) == pytest.approx(float(min_pt["Total Cost"]), rel=1e-9)


def test_random_forest_parity_and_safety_constraints():
    # 1. Parity with preserved Phase 3 RF CSV exports
    saved_all = _read_csv_rows(PROJECT_ROOT / "phase3_exposure_cost_results_all_scenarios.csv")
    new_all = _read_csv_rows(SCENARIOS_CSV)
    saved_map = {(r["Scenario"], r["Model"]): r for r in saved_all}
    new_map = {(r["Scenario"], r["Model"]): r for r in new_all}

    for sc_name, model_name in saved_map:
        if model_name.startswith("Random Forest"):
            old_r = saved_map[(sc_name, model_name)]
            new_r = new_map[(sc_name, model_name)]
            assert float(new_r["Total Cost"]) == pytest.approx(float(old_r["Total Cost"]), rel=1e-9)
            assert float(new_r["Threshold"]) == pytest.approx(float(old_r["Threshold"]), abs=1e-6)

    # 2. No serialized candidate models & frozen production model untouched
    pkl_files = [p.name for p in PROJECT_ROOT.glob("*.pkl")] + [p.name for p in PROJECT_ROOT.glob("*.joblib")]
    assert pkl_files == ["credit_default_model.pkl"]
    digest = hashlib.sha256((PROJECT_ROOT / "credit_default_model.pkl").read_bytes()).hexdigest()
    assert digest == "f8a456c3e17106f3bf738151af92f6c43e3b7a6d7108e1ccb25699b4f5e2ad58"
    assert digest in (PROJECT_ROOT / "MODEL_FREEZE.md").read_text(encoding="utf-8")

    # 3. No row-level customer identifiers in generated aggregate files
    for artifact in (SUMMARY_CSV, SCENARIOS_CSV, CURVES_CSV, METADATA_JSON, NOTE_MD):
        text = artifact.read_text(encoding="utf-8")
        assert "SK_ID_CURR" not in text

    # 4. Methodology note & metadata clearly distinguish offline candidates from frozen live model
    metadata = json.loads(METADATA_JSON.read_text(encoding="utf-8"))
    note_text = NOTE_MD.read_text(encoding="utf-8")
    assert metadata["cost_assumptions"]["hypothetical"] is True
    assert metadata["cost_assumptions"]["stakeholder_approved"] is False
    assert "credit_default_model.pkl" in metadata["distinction_from_live_model"]
    assert "0.11" in metadata["distinction_from_live_model"]
    assert "credit_default_model.pkl" in note_text
    assert "0.11" in note_text


def test_classifier_comparison_endpoint_matches_saved_artifacts_and_requires_auth(monkeypatch, tmp_path):
    unauth = client.get("/analytics/classifier-comparison")
    assert unauth.status_code == 401

    headers = _auth_header()
    res = client.get("/analytics/classifier-comparison", headers=headers)
    assert res.status_code == 200
    body = res.json()

    assert body["is_offline_validation"] is True
    assert body["describes_app_model"] is False
    assert body["is_evaluation_only"] is True
    assert body["app_model_threshold"] == 0.11
    assert body["units"] == "source-dataset units"
    assert body["classifier_families"] == [
        "Logistic Regression",
        "SVM",
        "Decision Tree",
        "Random Forest",
    ]

    metadata = json.loads(METADATA_JSON.read_text(encoding="utf-8"))
    assert body["dataset"] == metadata["dataset"]
    assert body["features"] == metadata["features"]
    assert body["cost_assumptions"] == metadata["cost_assumptions"]
    assert body["candidates"] == metadata["candidates"]
    assert body["distinction_from_live_model"] == metadata["distinction_from_live_model"]

    summary_csv = _read_csv_rows(SUMMARY_CSV)
    assert len(body["summary"]) == len(summary_csv) == 5
    for got, exp in zip(body["summary"], summary_csv):
        assert got["classifier"] == exp["Classifier"]
        assert got["model"] == exp["Model"]
        assert got["variant"] == exp["Variant"]
        assert got["validation_rows"] == int(float(exp["Validation Rows"])) == 46127
        assert got["threshold"] == pytest.approx(float(exp["Threshold"]), abs=1e-4)
        assert got["total_cost"] == pytest.approx(float(exp["Total Cost"]), rel=1e-9)
        assert got["roc_auc"] == pytest.approx(float(exp["ROC-AUC"]), rel=1e-9)
        assert got["average_precision"] == pytest.approx(float(exp["Average Precision"]), rel=1e-9)

    rf_items = [item for item in body["summary"] if item["classifier"] == "Random Forest"]
    assert [item["model"] for item in rf_items] == [
        "Random Forest - balanced_subsample",
        "Random Forest - no class weighting",
    ]

    curve_csv = _read_csv_rows(CURVES_CSV)
    by_model = {}
    for row in curve_csv:
        by_model.setdefault(row["Model"], []).append(row)
    assert [m["model"] for m in body["models"]] == list(by_model.keys())
    for m_entry in body["models"]:
        exp_pts = sorted(by_model[m_entry["model"]], key=lambda r: float(r["Threshold"]))
        assert m_entry["sample_count"] == len(exp_pts) == 99
        assert len(m_entry["points"]) == 99
        for got_p, exp_p in zip(m_entry["points"], exp_pts):
            assert got_p["threshold"] == pytest.approx(float(exp_p["Threshold"]), abs=1e-4)
            assert got_p["recall"] == pytest.approx(float(exp_p["Recall"]), rel=1e-9)
            assert got_p["precision"] == pytest.approx(float(exp_p["Precision"]), rel=1e-9)
            assert got_p["total_cost"] == pytest.approx(float(exp_p["Total Cost"]), rel=1e-9)

    all_sc_csv = _read_csv_rows(SCENARIOS_CSV)
    assert len(body["scenario_results"]) == len(all_sc_csv) == 45
    assert len(body["scenarios"]) == 9

    assert "SK_ID_CURR" not in res.text

    # Sanitized unavailable response if any artifact is missing
    broken_paths = dict(analytics_router.COMPARISON_ARTIFACT_PATHS)
    broken_paths["summary"] = tmp_path / "missing_secret_path.csv"
    monkeypatch.setattr(analytics_router, "COMPARISON_ARTIFACT_PATHS", broken_paths)
    missing_res = client.get("/analytics/classifier-comparison", headers=headers)
    assert missing_res.status_code == 200
    missing_body = missing_res.json()
    assert missing_body["error"] == "Classifier comparison data unavailable"
    assert missing_body["summary"] == []
    assert str(tmp_path) not in missing_res.text
    assert "missing_secret_path.csv" not in missing_res.text


def test_frontend_classifier_comparison_renders_distinction_variants_and_curves():
    index_html = (PROJECT_ROOT / "frontend/index.html").read_text(encoding="utf-8")
    html = index_html.split('id="view-analytics"', 1)[1].split('</section>', 1)[0]
    js = (PROJECT_ROOT / "frontend/js/analytics.js").read_text(encoding="utf-8")

    for elem_id in (
        "classifierComparisonCard",
        "ccSectionSubtitle",
        "ccContextBanner",
        "ccFamilySummaryNote",
        "ccSummaryTable",
        "ccModelSelect",
        "ccPrModelSelect",
        "ccPrLegend",
        "ccPrChartContainer",
        "ccPrSummaryBox",
        "ccCostSubtitle",
        "ccCostModelSelect",
        "ccCostLegend",
        "ccCostChartContainer",
        "ccCostSummaryBox",
        "ccScenarioSelect",
        "ccAllScenariosTable",
    ):
        assert elem_id in html

    assert "/analytics/classifier-comparison" in js
    assert "0.11" not in html
    assert "0.11" not in js
    assert "INR" not in html
    assert "INR" not in js
    assert "₹" not in html
    assert "₹" not in js
    assert "historical" not in html.lower()
    assert "historical" not in js.lower()
    assert "Observed" not in js
    forbidden = re.compile(r"innerHTML|insertAdjacentHTML|document\.write|onclick=|onchange=|onsubmit=", re.IGNORECASE)
    assert not forbidden.findall(html)
    assert not forbidden.findall(js)

    node = shutil.which("node")
    assert node is not None, "Node.js is required to run frontend behavior check"

    headers = _auth_header()
    payload = client.get("/analytics/classifier-comparison", headers=headers).json()

    harness = """
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');

const payload = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const jsCode = fs.readFileSync(process.argv[3], 'utf8');

function makeNode(tag, className = '', text = '') {
  const node = {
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
  return node;
}

function collectText(node) {
  if (!node) return '';
  if (typeof node === 'string') return node;
  if (node.text !== undefined && !node.tagName) return node.text;
  let out = node.textContent || '';
  if (Array.isArray(node.children)) {
    out += node.children.map(collectText).join(' ');
  }
  return out;
}

function countTags(node, tagName) {
  if (!node || typeof node !== 'object') return 0;
  let n = node.tagName === tagName.toUpperCase() ? 1 : 0;
  if (Array.isArray(node.children)) {
    for (const c of node.children) n += countTags(c, tagName);
  }
  return n;
}

const byId = {};
const ids = [
  'liveThresholdValue', 'ccSectionSubtitle', 'ccContextBanner', 'ccFamilySummaryNote',
  'ccSummaryTable', 'ccPrModelSelect', 'ccPrLegend', 'ccPrChartContainer', 'ccPrSummaryBox',
  'ccCostSubtitle', 'ccCostModelSelect', 'ccCostLegend', 'ccCostChartContainer', 'ccCostSummaryBox',
  'ccScenarioSelect', 'ccAllScenariosTable'
];
ids.forEach(id => { byId[id] = makeNode('div'); byId[id].id = id; });

const sandbox = {
  el: (tag, cls, text) => makeNode(tag, cls, text),
  apiFetch: async (path) => (path === '/analytics/classifier-comparison' ? payload : null),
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
  await sandbox.loadClassifierComparison();

  // 1. Live vs offline distinction & dataset metadata
  assert(byId.liveThresholdValue.textContent.includes('0.11'));
  const bannerText = collectText(byId.ccContextBanner);
  assert(bannerText.includes('not used for live predictions'));
  assert(bannerText.includes('0.11'));
  assert(bannerText.includes('application_train.csv'));
  assert(bannerText.includes('199,881'));
  assert(bannerText.includes('46,127'));
  assert(bannerText.includes('TARGET == 1'));
  assert(bannerText.includes('random_state=42'));
  assert(bannerText.includes('Hypothetical assumption'));
  assert(bannerText.includes('Not stakeholder-approved'));
  assert(bannerText.includes('source-dataset units'));

  // 2. Four classifier families & two separate Random Forest configurations
  assert(byId.ccFamilySummaryNote.textContent.includes('(4)'));
  assert(byId.ccFamilySummaryNote.textContent.includes('single Random Forest classifier family'));
  assert.strictEqual(byId.ccSummaryTable.children.length, 5);
  const tableText = collectText(byId.ccSummaryTable);
  for (const name of [
    'Logistic Regression',
    'SVM - LinearSVC (Sigmoid Calibrated)',
    'Decision Tree',
    'Random Forest - balanced_subsample',
    'Random Forest - no class weighting',
  ]) {
    assert(tableText.includes(name), 'Missing summary entry: ' + name);
  }

  // 3. Single-model Precision-Recall and Cost SVG charts + accessible text summaries + model selector switching
  const prSvg = byId.ccPrChartContainer.children[0];
  assert.strictEqual(prSvg.tagName, 'SVG');
  assert.strictEqual(countTags(prSvg, 'polyline'), 1);
  assert(byId.ccPrSummaryBox.textContent.includes('AP 0.2003'));

  const costSvg = byId.ccCostChartContainer.children[0];
  assert.strictEqual(costSvg.tagName, 'SVG');
  assert.strictEqual(countTags(costSvg, 'polyline'), 3);
  assert(collectText(costSvg).includes('App threshold (0.11)'));
  assert(byId.ccCostSummaryBox.textContent.includes('LGD 40% / Profit 5%'));
  assert(byId.ccCostSummaryBox.textContent.includes('Hypothetical assumption'));

  // Switching selector to Random Forest - no class weighting updates single-model charts
  byId.ccPrModelSelect.value = '4';
  byId.ccPrModelSelect.listeners.change.forEach(fn => fn());
  const prSvgRf = byId.ccPrChartContainer.children[0];
  assert.strictEqual(countTags(prSvgRf, 'polyline'), 1);
  assert(byId.ccPrSummaryBox.textContent.includes('Random Forest - no class weighting'));

  byId.ccCostModelSelect.value = '4';
  byId.ccCostModelSelect.listeners.change.forEach(fn => fn());
  const costSvgRf = byId.ccCostChartContainer.children[0];
  assert.strictEqual(countTags(costSvgRf, 'polyline'), 3);
  assert(byId.ccCostSummaryBox.textContent.includes('Random Forest - no class weighting'));

  // 4. Scenario filter defaults to primary & switches cleanly to non-primary scenario
  assert.strictEqual(byId.ccScenarioSelect.value, 'LGD 40% / Profit 5%');
  assert.strictEqual(byId.ccAllScenariosTable.children.length, 5);
  assert(collectText(byId.ccAllScenariosTable).includes('Primary — Hypothetical assumption; Not stakeholder-approved'));

  byId.ccScenarioSelect.value = 'LGD 60% / Profit 10%';
  byId.ccScenarioSelect.listeners.change.forEach(fn => fn());
  assert.strictEqual(byId.ccAllScenariosTable.children.length, 5);
  assert(collectText(byId.ccAllScenariosTable).includes('Non-primary — Hypothetical assumption; Not stakeholder-approved'));

  // 5. Missing curve/metric reports Unavailable rather than fabricating values
  const partialPayload = JSON.parse(JSON.stringify(payload));
  partialPayload.summary[0].roc_auc = null;
  partialPayload.models = partialPayload.models.map(m => ({ ...m, points: [] }));
  sandbox.apiFetch = async () => partialPayload;
  await sandbox.loadClassifierComparison();
  assert(collectText(byId.ccSummaryTable).includes('Unavailable'));
  assert(collectText(byId.ccPrChartContainer).includes('unavailable'));
  assert(collectText(byId.ccCostChartContainer).includes('unavailable'));
})().catch(err => {
  console.error(err);
  process.exit(1);
});
"""

    import tempfile
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as pf:
        json.dump(payload, pf)
        payload_path = pf.name
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as hf:
        hf.write(harness)
        harness_path = hf.name

    try:
        proc = subprocess.run(
            [
                node,
                harness_path,
                payload_path,
                str(PROJECT_ROOT / "frontend/js/analytics.js"),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, f"Frontend harness failed:\nSTDOUT:{proc.stdout}\nSTDERR:{proc.stderr}"
    finally:
        Path(payload_path).unlink(missing_ok=True)
        Path(harness_path).unlink(missing_ok=True)

