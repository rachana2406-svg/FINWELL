// ================================================================
// dashboard.js — Live prediction KPIs and vanilla SVG monthly chart
// ================================================================

const DASH_SVG_NS = 'http://www.w3.org/2000/svg';

const EARTH = {
  brown:  'var(--navy)',
  terra:  'var(--gold)',
  sage:   '#58816B',
  muted:  'var(--text-muted)',
  cream:  'var(--light-bg)',
  red:    '#A95D5B',
  dusty:  'var(--gold-light)',
  border: 'var(--chart-grid)'
};

function dashSvgEl(tag, attrs = {}, text = null) {
  const node = document.createElementNS(DASH_SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) {
    node.setAttribute(k, String(v));
  }
  if (text !== null && text !== undefined) {
    node.textContent = String(text);
  }
  return node;
}

let _lastDashboardMonths = null;
let _dashResizeTimer = null;

function getDashChartWidth(container, fallbackW = 760) {
  const measured = container && Number.isFinite(container.clientWidth) ? container.clientWidth : 0;
  return Math.max(480, Math.round(measured > 0 ? measured : fallbackW));
}

if (typeof window !== 'undefined' && typeof window.addEventListener === 'function') {
  window.addEventListener('resize', () => {
    if (!_lastDashboardMonths) return;
    if (_dashResizeTimer !== null) clearTimeout(_dashResizeTimer);
    _dashResizeTimer = setTimeout(() => {
      const viewEl = typeof document !== 'undefined' ? document.getElementById('view-dashboard') : null;
      if (!viewEl || !viewEl.classList.contains('hidden')) {
        renderMonthlyChart(_lastDashboardMonths);
      }
    }, 120);
  });
}

async function initDashboard() {
  await Promise.all([
    loadKPIs(),
    loadMonthly(),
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

  if (data.threshold != null) {
    document.getElementById('dashThreshold').textContent = Number(data.threshold).toFixed(2);
  }

  const sb = data.status_breakdown || {};
  const statuses = ['pending', 'approved', 'rejected', 'review'];
  const statusLabels = {
    pending:  'Pending Review',
    approved: 'Approved (Workflow)',
    rejected: 'Rejected (Workflow)',
    review:   'Under Review',
  };
  const colors   = { pending: EARTH.terra, approved: EARTH.sage, rejected: EARTH.red, review: EARTH.dusty };
  const icons    = { pending: '⏳', approved: '✅', rejected: '❌', review: '🔍' };
  const sbContainer = document.getElementById('statusBreakdown');
  const sbRows = statuses.map(s => {
    const row = document.createElement('div');
    row.style.cssText = `display:flex;align-items:center;justify-content:space-between;padding:10px 0;border-bottom:1px solid ${EARTH.border};`;

    const left = document.createElement('div');
    left.style.cssText = 'display:flex;align-items:center;gap:10px;';
    const iconSpan = document.createElement('span');
    iconSpan.textContent = icons[s];
    const labelSpan = document.createElement('span');
    labelSpan.style.cssText = 'font-weight:600;font-size:0.85rem;';
    labelSpan.textContent = statusLabels[s] || s;
    left.append(iconSpan, labelSpan);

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

// ── Monthly logged predictions (native SVG + accessible table) ─────
async function loadMonthly() {
  const res = await apiFetch('/analytics/monthly-predictions');
  if (!res || res.error) {
    renderMonthlyEmpty('Could not load monthly prediction records.');
    return;
  }
  if (res.threshold != null) {
    document.getElementById('dashThreshold').textContent = Number(res.threshold).toFixed(2);
  }

  const months = Array.isArray(res.monthly) ? res.monthly : [];
  if (!res.has_data || !months.length) {
    renderMonthlyEmpty('No logged predictions yet. Run a prediction to view real monthly activity.');
    renderMonthlyTable([]);
    return;
  }

  renderMonthlyChart(months);
  renderMonthlyTable(months);
}

function renderMonthlyEmpty(message) {
  document.getElementById('monthlyChartLegend').replaceChildren();
  const container = document.getElementById('monthlyChartContainer');
  const empty = el('div', 'empty-state');
  empty.appendChild(el('div', 'empty-icon', '📭'));
  empty.appendChild(el('h3', '', 'No Logged Predictions'));
  empty.appendChild(el('p', '', message));
  container.replaceChildren(empty);
}

function addLegendSwatch(parent, color, label, isLine = false) {
  const item = el('span', 'legend-item');
  const sw = el('span', 'legend-swatch');
  sw.style.background = color;
  if (isLine) {
    sw.style.height = '3px';
    sw.style.borderRadius = '2px';
  }
  item.append(sw, document.createTextNode(label));
  parent.appendChild(item);
}

function renderMonthlyChart(months) {
  _lastDashboardMonths = months;
  const container = document.getElementById('monthlyChartContainer');
  if (!container) return;

  const legend = document.getElementById('monthlyChartLegend');
  legend.replaceChildren();
  addLegendSwatch(legend, EARTH.red, 'Flagged for Review (count)');
  addLegendSwatch(legend, EARTH.sage, 'Below Threshold (count)');
  addLegendSwatch(legend, EARTH.terra, 'Avg Model Probability (%)', true);

  const W = getDashChartWidth(container, 760), H = 290;
  const pad = { top: 22, right: 64, bottom: 50, left: 60 };
  const plotW = W - pad.left - pad.right;
  const plotH = H - pad.top - pad.bottom;

  const maxCount = Math.max(1, ...months.map(m => Math.max(m.flagged || 0, m.below_threshold || 0)));
  const maxProbPct = Math.max(20, Math.ceil(Math.max(...months.map(m => (m.avg_prob || 0) * 100)) / 10) * 10);

  const svg = dashSvgEl('svg', {
    viewBox: `0 0 ${W} ${H}`,
    class: 'chart-svg',
    role: 'img',
    'aria-label': 'Monthly logged predictions grouped by flagged and below-threshold counts with average model probability'
  });

  // Horizontal grid & left/right axis ticks (5 steps)
  for (let i = 0; i <= 4; i++) {
    const frac = i / 4;
    const y = pad.top + plotH * (1 - frac);
    svg.appendChild(dashSvgEl('line', {
      x1: pad.left, y1: y, x2: pad.left + plotW, y2: y,
      stroke: EARTH.border, 'stroke-width': 1
    }));
    const countVal = Math.round(maxCount * frac);
    svg.appendChild(dashSvgEl('text', {
      x: pad.left - 8, y: y + 4, 'text-anchor': 'end',
      fill: EARTH.muted, 'font-size': 11
    }, countVal));
    const probVal = Math.round(maxProbPct * frac);
    svg.appendChild(dashSvgEl('text', {
      x: pad.left + plotW + 8, y: y + 4, 'text-anchor': 'start',
      fill: EARTH.terra, 'font-size': 11
    }, `${probVal}%`));
  }

  // Axes
  svg.appendChild(dashSvgEl('line', { x1: pad.left, y1: pad.top, x2: pad.left, y2: pad.top + plotH, stroke: EARTH.brown, 'stroke-width': 1.2 }));
  svg.appendChild(dashSvgEl('line', { x1: pad.left, y1: pad.top + plotH, x2: pad.left + plotW, y2: pad.top + plotH, stroke: EARTH.brown, 'stroke-width': 1.2 }));
  svg.appendChild(dashSvgEl('line', { x1: pad.left + plotW, y1: pad.top, x2: pad.left + plotW, y2: pad.top + plotH, stroke: EARTH.terra, 'stroke-width': 1.2 }));

  // Axis titles
  svg.appendChild(dashSvgEl('text', {
    x: 16, y: pad.top + plotH / 2,
    transform: `rotate(-90 16 ${pad.top + plotH / 2})`,
    'text-anchor': 'middle', fill: EARTH.muted, 'font-size': 11.5
  }, 'Prediction Count'));

  svg.appendChild(dashSvgEl('text', {
    x: W - 14, y: pad.top + plotH / 2,
    transform: `rotate(90 ${W - 14} ${pad.top + plotH / 2})`,
    'text-anchor': 'middle', fill: EARTH.terra, 'font-size': 11.5
  }, 'Avg Model Prob (%)'));

  svg.appendChild(dashSvgEl('text', {
    x: pad.left + plotW / 2, y: H - 6,
    'text-anchor': 'middle', fill: EARTH.muted, 'font-size': 11.5
  }, 'Month'));

  const slotW = plotW / months.length;
  const barW = Math.min(28, Math.max(8, slotW * 0.28));
  const linePoints = [];

  months.forEach((m, idx) => {
    const cx = pad.left + slotW * (idx + 0.5);
    const flaggedH = ((m.flagged || 0) / maxCount) * plotH;
    const belowH = ((m.below_threshold || 0) / maxCount) * plotH;

    const r1 = dashSvgEl('rect', {
      x: cx - barW - 2, y: pad.top + plotH - flaggedH,
      width: barW, height: Math.max(0, flaggedH),
      fill: EARTH.red, rx: 3
    });
    r1.appendChild(dashSvgEl('title', {}, `${m.month}: Flagged = ${m.flagged}`));
    svg.appendChild(r1);

    const r2 = dashSvgEl('rect', {
      x: cx + 2, y: pad.top + plotH - belowH,
      width: barW, height: Math.max(0, belowH),
      fill: EARTH.sage, rx: 3
    });
    r2.appendChild(dashSvgEl('title', {}, `${m.month}: Below threshold = ${m.below_threshold}`));
    svg.appendChild(r2);

    const probPct = (m.avg_prob || 0) * 100;
    const py = pad.top + plotH - (probPct / maxProbPct) * plotH;
    linePoints.push(`${cx.toFixed(1)},${py.toFixed(1)}`);

    svg.appendChild(dashSvgEl('text', {
      x: cx, y: pad.top + plotH + 18,
      'text-anchor': 'middle', fill: EARTH.brown, 'font-size': 11.5
    }, m.month));
  });

  if (linePoints.length > 1) {
    svg.appendChild(dashSvgEl('polyline', {
      points: linePoints.join(' '),
      fill: 'none', stroke: EARTH.terra, 'stroke-width': 2.5
    }));
  }

  months.forEach((m, idx) => {
    const cx = pad.left + slotW * (idx + 0.5);
    const probPct = (m.avg_prob || 0) * 100;
    const py = pad.top + plotH - (probPct / maxProbPct) * plotH;
    const dot = dashSvgEl('circle', {
      cx, cy: py, r: 4.5, fill: EARTH.terra, stroke: '#FFFFFF', 'stroke-width': 1.5
    });
    dot.appendChild(dashSvgEl('title', {}, `${m.month}: Avg model prob = ${probPct.toFixed(1)}%`));
    svg.appendChild(dot);
  });

  container.replaceChildren(svg);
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

function renderMonthlyTable(months) {
  const tbody = document.getElementById('monthlyTable');
  if (!months.length) {
    tbody.replaceChildren(makeTableMessageRow(6, 'No logged predictions yet'));
    return;
  }
  const rows = months.map((m, i) => {
    const isLast = i === months.length - 1;
    const tr = document.createElement('tr');
    if (isLast) tr.classList.add('latest-month-row');

    const tdMonth = document.createElement('td');
    tdMonth.textContent = String(m.month || '');
    if (isLast) {
      const latest = document.createElement('span');
      latest.style.cssText = 'font-size:0.7rem;color:var(--gold);';
      latest.textContent = ' (latest)';
      tdMonth.appendChild(latest);
    }

    const tdTotal = el('td', '', m.total);
    const tdFlagged = el('td', '', m.flagged);
    tdFlagged.classList.add('monthly-flagged-count');
    const tdBelow = el('td', '', m.below_threshold);
    tdBelow.classList.add('monthly-below-threshold');
    const tdShare = el('td', '', `${Number(m.flagged_share_pct).toFixed(1)}%`);
    const tdProb = el('td', '', `${(Number(m.avg_prob) * 100).toFixed(1)}%`);

    tr.append(tdMonth, tdTotal, tdFlagged, tdBelow, tdShare, tdProb);
    return tr;
  });
  tbody.replaceChildren(...rows);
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
    empty.appendChild(el('div', 'empty-icon', '🔮'));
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
    const dot = el('span', '', isRisk ? '⚠️' : '✅');
    dot.style.fontSize = '1.1rem';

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
