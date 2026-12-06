// ================================================================
// predict.js — Prediction form, animated gauge, result card
// ================================================================

let linkedAppId = null;
let linkedAppRef = null;
let prefillFailed = false;
let gaugeTimer = null;
let _predictRequestSeq = 0;
const PREDICT_DAYS_EMPLOYED_UNAVAILABLE = 365243;

function predictDaysToYears(value) {
  if (value === null || value === undefined || value === '') return '';
  const days = Number(value);
  if (!Number.isFinite(days)) return '';
  return (Math.abs(days) / 365.25).toFixed(6).replace(/\.?0+$/, '');
}

function predictYearsToDays(inputId, mustBePositive = false) {
  const raw = String(document.getElementById(inputId)?.value ?? '').trim();
  if (!raw) return null;
  const value = Number(raw);
  if (!Number.isFinite(value)) return NaN;
  // Keep accepting existing day-based values if an older form script supplies them.
  if (value < 0) return value;
  if (mustBePositive && value <= 0) return NaN;
  return -Math.round(value * 365.25);
}

function syncPredictEmploymentDate() {
  const checkbox = document.getElementById('p_not_employed');
  const dateInput = document.getElementById('p_employed');
  if (checkbox && dateInput) dateInput.disabled = checkbox.checked;
}

function setAppLinkHint(text) {
  const hint = document.getElementById('appLinkHint');
  if (hint) hint.textContent = text;
}

function showPredictError(msg) {
  const alertEl = document.getElementById('predictAlert');
  alertEl.classList.remove('hidden');
  document.getElementById('predictAlertMsg').textContent = msg;
}

let _predictEventsBound = false;

function bindPredictEventsOnce() {
  if (_predictEventsBound) return;
  _predictEventsBound = true;

  const form = document.getElementById('predictForm');
  if (form) form.addEventListener('submit', handlePredict);

  const employmentStatus = document.getElementById('p_not_employed');
  if (employmentStatus) employmentStatus.addEventListener('change', syncPredictEmploymentDate);
  syncPredictEmploymentDate();

  const clearBtn = document.getElementById('clearFormBtn');
  if (clearBtn) {
    clearBtn.addEventListener('click', () => {
      _predictRequestSeq += 1;
      document.getElementById('predictForm').reset();
      linkedAppId = null;
      linkedAppRef = null;
      prefillFailed = false;
      setSubmitBusy(false);
      syncPredictEmploymentDate();
      setAppLinkHint('Leave blank for a standalone prediction, or enter an exact customer reference');
      clearPredictionResult();
      document.getElementById('predictAlert').classList.add('hidden');
    });
  }

  const appRefInput = document.getElementById('p_app_ref');
  if (appRefInput) {
    appRefInput.addEventListener('input', e => {
      prefillFailed = false;
      const val = e.target.value.trim();
      if (linkedAppId !== null && val === linkedAppRef) {
        setAppLinkHint(`Exact link: Application #${linkedAppId} (${linkedAppRef})`);
      } else if (val === '') {
        setAppLinkHint('Leave blank for a standalone prediction, or enter an exact customer reference');
      } else {
        setAppLinkHint('Will resolve by exact customer reference match');
      }
    });
  }
}

function getPredictAppId(routeParams = null) {
  if (routeParams && routeParams.app_id !== undefined && routeParams.app_id !== null && routeParams.app_id !== '') {
    return routeParams.app_id;
  }
  const loc = typeof window !== 'undefined' && window.location ? window.location : null;
  if (!loc) return null;
  const hashStr = String(loc.hash || '');
  const hashQ = hashStr.indexOf('?');
  if (hashQ !== -1) {
    const hashParams = new URLSearchParams(hashStr.slice(hashQ + 1));
    const hashAppId = hashParams.get('app_id');
    if (hashAppId !== null && hashAppId !== '') return hashAppId;
  }
  const searchStr = String(loc.search || '');
  if (searchStr) {
    const params = new URLSearchParams(searchStr);
    const searchAppId = params.get('app_id');
    if (searchAppId !== null && searchAppId !== '') return searchAppId;
  }
  return null;
}

function initPredict(routeParams = null) {
  bindPredictEventsOnce();
  const alertEl = document.getElementById('predictAlert');
  if (alertEl && alertEl.classList) alertEl.classList.add('hidden');

  // If navigated with ?app_id=X, retain exact ID and pre-fill from application
  const appId = getPredictAppId(routeParams);
  if (appId !== null && appId !== '') prefillFromApp(appId);
}

function resetPredictPage() {
  _predictRequestSeq += 1;
  const form = document.getElementById('predictForm');
  if (form) form.reset();
  linkedAppId = null;
  linkedAppRef = null;
  prefillFailed = false;
  setSubmitBusy(false);
  syncPredictEmploymentDate();
  setAppLinkHint('Leave blank for a standalone prediction, or enter an exact customer reference');
  clearPredictionResult();
  const alertEl = document.getElementById('predictAlert');
  if (alertEl) alertEl.classList.add('hidden');
}

async function prefillFromApp(rawAppId) {
  const requestSeq = ++_predictRequestSeq;
  const trimmed = String(rawAppId).trim();
  if (!/^\d+$/.test(trimmed) || parseInt(trimmed, 10) < 1) {
    linkedAppId = null;
    linkedAppRef = null;
    prefillFailed = true;
    showPredictError(`Invalid application ID "${trimmed}". Click Clear to run a standalone prediction or enter a valid exact customer reference.`);
    return;
  }

  const data = await apiFetch(`/applications/${trimmed}`);
  if (requestSeq !== _predictRequestSeq) return;
  if (!data || data.error) {
    linkedAppId = null;
    linkedAppRef = null;
    prefillFailed = true;
    showPredictError(data?.error ? `Could not load application #${trimmed}: ${data.error}` : `Application #${trimmed} could not be loaded.`);
    return;
  }

  linkedAppId = data.id;
  linkedAppRef = data.customer_ref || '';
  prefillFailed = false;
  document.getElementById('p_app_ref').value  = linkedAppRef;
  document.getElementById('p_ext2').value     = data.ext_source_2  ?? '';
  document.getElementById('p_ext3').value     = data.ext_source_3  ?? '';
  document.getElementById('p_credit').value   = data.amt_credit     ?? '';
  document.getElementById('p_annuity').value  = data.amt_annuity    ?? '';
  document.getElementById('p_income').value   = data.amt_income_total ?? '';
  document.getElementById('p_fam').value      = data.cnt_fam_members ?? '';
  document.getElementById('p_birth').value    = predictDaysToYears(data.days_birth);
  const notEmployed = Number(data.days_employed) === PREDICT_DAYS_EMPLOYED_UNAVAILABLE;
  const employmentStatus = document.getElementById('p_not_employed');
  if (employmentStatus) employmentStatus.checked = notEmployed;
  document.getElementById('p_employed').value = notEmployed ? '' : predictDaysToYears(data.days_employed);
  document.getElementById('p_id_pub').value   = predictDaysToYears(data.days_id_publish);
  syncPredictEmploymentDate();
  document.getElementById('p_region').value   = data.region_rating   ?? '';
  document.getElementById('p_gender').value   = data.code_gender     ?? '';
  document.getElementById('p_education').value= data.education_type  ?? '';
  setAppLinkHint(`Exact link: Application #${linkedAppId} (${linkedAppRef})`);
  showToast(`Pre-filled from application #${linkedAppId}: ${linkedAppRef}`, 'info');
}

function getNum(id) {
  const raw = String(document.getElementById(id).value ?? '').trim();
  if (raw === '') return null;
  const num = Number(raw);
  return Number.isFinite(num) ? num : NaN;
}
function getStr(id) { const v = document.getElementById(id).value; return v === '' ? null : v; }

function setSubmitBusy(busy) {
  const btn     = document.getElementById('predictBtn');
  const spinner = document.getElementById('predictSpinner');
  const btnText = document.getElementById('predictBtnText');
  btn.disabled = busy;
  spinner.classList.toggle('hidden', !busy);
  btnText.textContent = busy ? 'Running model…' : '🔮 Run Prediction';
}

async function handlePredict(e) {
  e.preventDefault();
  const requestSeq = ++_predictRequestSeq;
  const alertEl = document.getElementById('predictAlert');
  alertEl.classList.add('hidden');

  const appRef = document.getElementById('p_app_ref').value.trim();
  if (prefillFailed && !appRef) {
    clearPredictionResult();
    showPredictError('Requested application could not be loaded. Click Clear for a standalone prediction or enter a valid customer reference.');
    return;
  }

  const ext2   = getNum('p_ext2');
  const credit = getNum('p_credit');
  const income = getNum('p_income');
  if (ext2 === null || credit === null || income === null) {
    clearPredictionResult();
    showPredictError('External Source 2, Credit Amount, and Total Income are required.');
    return;
  }

  setSubmitBusy(true);

  let appId = null;
  if (appRef) {
    if (linkedAppId !== null && appRef === linkedAppRef) {
      appId = linkedAppId;
    } else {
      linkedAppId = null;
      linkedAppRef = null;
      const apps = await apiFetch(`/applications?customer_ref=${encodeURIComponent(appRef)}&limit=5`);
      if (requestSeq !== _predictRequestSeq) return;
      if (!apps || apps.error) {
        setSubmitBusy(false);
        clearPredictionResult();
        showPredictError(apps?.error || 'Could not look up application reference.');
        return;
      }
      const appList = Array.isArray(apps.items) ? apps.items : [];
      const exactMatch = appList.find(a => a.customer_ref === appRef) || null;
      if (!exactMatch) {
        setSubmitBusy(false);
        clearPredictionResult();
        showPredictError(`No active application found with exact customer reference "${appRef}". Leave the field blank for a standalone prediction.`);
        return;
      }
      appId = exactMatch.id;
    }
  } else {
    linkedAppId = null;
    linkedAppRef = null;
  }

  const daysBirth = predictYearsToDays('p_birth', true);
  const daysEmployed = document.getElementById('p_not_employed')?.checked
    ? PREDICT_DAYS_EMPLOYED_UNAVAILABLE
    : predictYearsToDays('p_employed');
  const daysIdPublished = predictYearsToDays('p_id_pub');
  if ([daysBirth, daysEmployed, daysIdPublished].some(value => Number.isNaN(value))) {
    setSubmitBusy(false);
    clearPredictionResult();
    showPredictError('Enter ages and elapsed years as non-negative numbers. Age must be greater than zero.');
    return;
  }

  const payload = {
    EXT_SOURCE_2:         ext2,
    EXT_SOURCE_3:         getNum('p_ext3'),
    AMT_CREDIT:           credit,
    AMT_ANNUITY:          getNum('p_annuity'),
    AMT_INCOME_TOTAL:     income,
    DAYS_BIRTH:           daysBirth,
    DAYS_EMPLOYED:        daysEmployed,
    DAYS_ID_PUBLISH:      daysIdPublished,
    REGION_RATING_CLIENT: getNum('p_region'),
    CNT_FAM_MEMBERS:      getNum('p_fam'),
    CODE_GENDER:          getStr('p_gender'),
    NAME_EDUCATION_TYPE:  getStr('p_education'),
    application_id:       appId
  };

  const res = await apiFetch('/predict', { method: 'POST', body: JSON.stringify(payload) });
  if (requestSeq !== _predictRequestSeq) return;
  setSubmitBusy(false);

  if (!res || res.error || res.prediction_id == null) {
    showPredictError(res?.error || 'Prediction could not be saved.');
    clearPredictionResult();
    return;
  }

  animateGauge(res.default_probability, res.threshold, res.prediction);
  renderResultCard(res);
  showToast(
    res.customer_ref ? `Prediction saved (${res.customer_ref}) ✓` : 'Prediction saved to database ✓',
    'success'
  );
}

function resetGauge() {
  if (gaugeTimer) { clearInterval(gaugeTimer); gaugeTimer = null; }
  document.getElementById('gaugeValue').textContent = '—';
  document.getElementById('gaugeRing').style.background = `conic-gradient(var(--border) 360deg, var(--border) 360deg)`;
  const statusEl = document.getElementById('gaugeStatus');
  statusEl.textContent = 'Awaiting input…';
  statusEl.className = 'gauge-status pending';
}

function animateGauge(probability, threshold, prediction) {
  if (gaugeTimer) { clearInterval(gaugeTimer); gaugeTimer = null; }
  const pct    = Math.min(probability * 100, 100);
  const deg    = pct * 3.6;  // 0–360
  const isRisk = typeof prediction === 'number' ? prediction === 1 : probability >= threshold;
  const color  = isRisk ? 'var(--danger)' : 'var(--success)';

  // Animate the conic gradient
  let current = 0;
  const target = deg;
  const step   = target / 40;
  const ring   = document.getElementById('gaugeRing');
  const valEl  = document.getElementById('gaugeValue');

  if (target <= 0) {
    ring.style.background = `conic-gradient(${color} 0deg, var(--border) 0deg)`;
    valEl.textContent = '0.0%';
  } else {
    gaugeTimer = setInterval(() => {
      current = Math.min(current + step, target);
      ring.style.background = `conic-gradient(${color} ${current}deg, var(--border) ${current}deg)`;
      valEl.textContent = (current / 3.6).toFixed(1) + '%';
      if (current >= target) {
        clearInterval(gaugeTimer);
        gaugeTimer = null;
      }
    }, 20);
  }

  const statusEl = document.getElementById('gaugeStatus');
  statusEl.textContent = isRisk ? '⚠️ Flagged for Human Review' : '✅ Below Review Threshold';
  statusEl.className   = `gauge-status ${isRisk ? 'risk' : 'safe'}`;
}

function clearPredictionResult() {
  resetGauge();
  const card = document.getElementById('resultCard');
  if (card) card.classList.add('hidden');
  ['rProb', 'rThreshold', 'rCost', 'rId', 'rCustomerRef', 'rProvenanceThreshold', 'rModelFingerprint', 'rModelShaFull'].forEach(id => {
    const node = document.getElementById(id);
    if (node) node.textContent = '—';
  });
  const decisionEl = document.getElementById('rDecision');
  if (decisionEl) decisionEl.replaceChildren();
  const detailsEl = document.getElementById('rProvenanceDetails');
  if (detailsEl) detailsEl.open = false;
  const provCard = document.getElementById('modelProvenanceCard');
  if (provCard) provCard.classList.add('hidden');
}

function renderModelProvenance(res) {
  const provCard = document.getElementById('modelProvenanceCard');
  if (!provCard) return;

  const thrNode = document.getElementById('rProvenanceThreshold');
  if (thrNode) {
    thrNode.textContent =
      res.threshold != null && Number.isFinite(Number(res.threshold))
        ? `${Number(res.threshold).toFixed(2)} (applied by API)`
        : 'Unavailable';
  }

  const rawSha = typeof res.model_sha256 === 'string' ? res.model_sha256.trim() : '';
  const fpNode = document.getElementById('rModelFingerprint');
  if (fpNode) {
    fpNode.textContent = rawSha
      ? (rawSha.length > 12 ? `${rawSha.slice(0, 12)}…` : rawSha)
      : 'Unavailable';
  }

  const fullNode = document.getElementById('rModelShaFull');
  if (fullNode) {
    fullNode.textContent = rawSha || 'Unavailable';
  }

  const detailsEl = document.getElementById('rProvenanceDetails');
  if (detailsEl) detailsEl.open = false;

  provCard.classList.remove('hidden');
}

function renderResultCard(res) {
  const card  = document.getElementById('resultCard');
  const isRisk = res.prediction === 1;

  card.className = `result-card ${isRisk ? 'risk' : 'safe'}`;
  document.getElementById('resultTitle').textContent = isRisk
    ? '⚠️ Elevated Risk — Flagged for Review'
    : '✅ Lower Risk — Below Threshold';
  document.getElementById('rProb').textContent = (res.default_probability * 100).toFixed(2) + '%';
  document.getElementById('rThreshold').textContent =
    res.threshold != null
      ? `${Number(res.threshold).toFixed(2)} (${(Number(res.threshold) * 100).toFixed(0)}%)`
      : '—';

  const decisionEl = document.getElementById('rDecision');
  const badge = document.createElement('span');
  badge.className = `badge ${isRisk ? 'badge-default-risk' : 'badge-safe'}`;
  badge.textContent = res.result || '';
  decisionEl.replaceChildren(badge);

  document.getElementById('rCost').textContent =
    res.estimated_cost == null
      ? 'Unavailable until actual outcome is known'
      : fmtCurrency(res.estimated_cost);
  document.getElementById('rId').textContent = `#${res.prediction_id}`;
  const customerRefEl = document.getElementById('rCustomerRef');
  if (customerRefEl) {
    customerRefEl.textContent = res.customer_ref || '—';
  }

  card.classList.remove('hidden');
  renderModelProvenance(res);
}
