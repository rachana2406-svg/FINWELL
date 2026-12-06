// ================================================================
// dashboard.js — Live prediction KPIs and recent activity
// ================================================================

const EARTH = {
  terra:  'var(--gold)',
  sage:   '#58816B',
  red:    '#A95D5B',
  dusty:  'var(--gold-light)',
  border: 'var(--chart-grid)'
};

async function initDashboard() {
  await Promise.all([
    loadKPIs(),
    loadRecentApps(),
    loadRecentPredictions()
  ]);
}

// ── KPI summary ──────────────────────────────────────────────────
async function loadKPIs() {
  const data = await apiFetch('/analytics/summary');
  if (!data || data.error) { showToast('Could not load summary stats', 'error'); return; }

  document.getElementById('kpiTotal').textContent = Number(data.total_applications || 0).toLocaleString();
  document.getElementById('kpiTotalPreds').textContent = Number(data.total_predictions || 0).toLocaleString();
  document.getElementById('kpiFlaggedShare').textContent =
    data.flagged_share_pct == null ? '—' : `${Number(data.flagged_share_pct).toFixed(1)}%`;
  document.getElementById('kpiAvgProb').textContent =
    data.avg_model_probability == null ? '—' : `${(Number(data.avg_model_probability) * 100).toFixed(1)}%`;

  const sb = data.status_breakdown || {};
  const statuses = ['pending', 'approved', 'rejected', 'review'];
  const statusLabels = {
    pending:  'Pending Review',
    approved: 'Approved (Workflow)',
    rejected: 'Rejected (Workflow)',
    review:   'Under Review',
  };
  const colors   = { pending: EARTH.terra, approved: EARTH.sage, rejected: EARTH.red, review: EARTH.dusty };
  const sbContainer = document.getElementById('statusBreakdown');
  const sbRows = statuses.map(s => {
    const row = document.createElement('div');
    row.style.cssText = `display:flex;align-items:center;justify-content:space-between;padding:10px 0;border-bottom:1px solid ${EARTH.border};`;

    const left = document.createElement('div');
    left.style.cssText = 'display:flex;align-items:center;gap:10px;';
    const marker = document.createElement('span');
    marker.className = `status-marker status-${s}`;
    marker.setAttribute('aria-hidden', 'true');
    const labelSpan = document.createElement('span');
    labelSpan.style.cssText = 'font-weight:600;font-size:0.85rem;';
    labelSpan.textContent = statusLabels[s] || s;
    left.append(marker, labelSpan);

    const right = document.createElement('div');
    right.style.cssText = 'display:flex;align-items:center;gap:10px;';
    const barTrack = document.createElement('div');
    barTrack.style.cssText = `width:80px;height:6px;background:${EARTH.border};border-radius:3px;overflow:hidden;`;
    const barFill = document.createElement('div');
    const pct = data.total_applications ? Math.round((sb[s] || 0) / data.total_applications * 100) : 0;
    barFill.style.cssText = `width:${pct}%;height:100%;background:${colors[s]};border-radius:3px;`;
    barTrack.appendChild(barFill);

    const badge = document.createElement('span');
    badge.className = `badge badge-${s}`;
    badge.style.cssText = 'min-width:40px;justify-content:center;';
    badge.textContent = String(sb[s] || 0);

    right.append(barTrack, badge);
    row.append(left, right);
    return row;
  });
  sbContainer.replaceChildren(...sbRows);
}

function makeTableMessageRow(colspan, message) {
  const tr = document.createElement('tr');
  const td = document.createElement('td');
  td.colSpan = colspan;
  td.className = 'text-center text-muted';
  td.style.padding = '20px';
  td.textContent = message;
  tr.appendChild(td);
  return tr;
}

// ── Recent applications ──────────────────────────────────────────
async function loadRecentApps() {
  const data = await apiFetch('/applications?page=1&limit=10');
  const tbody = document.getElementById('recentAppsTable');
  if (!data || data.error || !Array.isArray(data.items)) {
    tbody.replaceChildren(makeTableMessageRow(6, 'Could not load applications'));
    return;
  }
  const apps = data.items;
  if (!apps.length) {
    const tr = document.createElement('tr');
    const td = document.createElement('td');
    td.colSpan = 6;
    td.className = 'text-center text-muted';
    td.style.padding = '24px';
    td.appendChild(document.createTextNode('No applications yet — '));
    const link = document.createElement('a');
    link.href = '#/applications';
    link.setAttribute('data-route', 'applications');
    link.textContent = 'add one';
    td.appendChild(link);
    tr.appendChild(td);
    tbody.replaceChildren(tr);
    return;
  }
  const rows = apps.map(a => {
    const tr = document.createElement('tr');
    const tdRef = document.createElement('td');
    tdRef.appendChild(el('strong', '', a.customer_ref || ''));

    const tdCredit = el('td', '', fmtCurrency(a.amt_credit));
    const tdIncome = el('td', '', fmtCurrency(a.amt_income_total));
    const tdGender = el('td', '', a.code_gender || '—');

    const tdStatus = document.createElement('td');
    const allowedStatuses = ['pending', 'approved', 'rejected', 'review'];
    const safeStatus = allowedStatuses.includes(a.status) ? a.status : 'pending';
    tdStatus.appendChild(el('span', `badge badge-${safeStatus}`, a.status || 'pending'));

    const tdDate = el('td', 'text-muted text-sm', fmtDate(a.created_at));
    tr.append(tdRef, tdCredit, tdIncome, tdGender, tdStatus, tdDate);
    return tr;
  });
  tbody.replaceChildren(...rows);
}

// ── Recent predictions feed ──────────────────────────────────────
async function loadRecentPredictions() {
  const data = await apiFetch('/analytics/recent-predictions?limit=8');
  const container = document.getElementById('recentPredictions');
  if (!data || data.error || !Array.isArray(data)) {
    const empty = el('div', 'empty-state');
    empty.appendChild(el('p', '', 'Could not load predictions'));
    container.replaceChildren(empty);
    return;
  }
  if (!data.length) {
    const empty = el('div', 'empty-state');
    empty.appendChild(el('p', '', 'No predictions logged yet'));
    container.replaceChildren(empty);
    return;
  }
  const items = data.map(p => {
    const isRisk = p.prediction === 1;
    const row = document.createElement('div');
    row.style.cssText = `display:flex;align-items:center;justify-content:space-between;padding:9px 0;border-bottom:1px solid ${EARTH.border};`;

    const left = document.createElement('div');
    left.style.cssText = 'display:flex;align-items:center;gap:10px;';
    const dot = el('span', `status-marker ${isRisk ? 'status-review' : 'status-approved'}`, '');
    dot.setAttribute('aria-hidden', 'true');

    const textWrap = document.createElement('div');
    const title = el('div', '', p.result_text || (isRisk ? 'Flagged for review' : 'Below review threshold'));
    title.style.cssText = 'font-size:0.82rem;font-weight:600;';
    const refLabel = p.customer_ref ? `${p.customer_ref} (App #${p.application_id})` : `App #${p.application_id || 'Standalone'}`;
    const demoTag = p.is_synthetic_demo ? ' [Synthetic Demo]' : '';
    const meta = el('div', '', `${refLabel}${demoTag} · ${fmtDateTime(p.predicted_at)}`);
    meta.style.cssText = `font-size:0.72rem;color:${EARTH.muted};`;
    textWrap.append(title, meta);
    left.append(dot, textWrap);

    const badge = el('span', `badge ${isRisk ? 'badge-default-risk' : 'badge-safe'}`, `${(p.default_probability * 100).toFixed(1)}%`);
    row.append(left, badge);
    return row;
  });
  container.replaceChildren(...items);
}
