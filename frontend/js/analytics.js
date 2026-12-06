// ================================================================
// analytics.js — Live prediction KPIs + vanilla SVG offline analysis
// ================================================================

const SVG_NS = 'http://www.w3.org/2000/svg';

const MODEL_COLORS = [
  'var(--chart-accent)', // primary indigo
  '#977A4E', // muted amber
  '#58816B', // soft green
  '#9387A5', // muted violet
  '#B58083'  // muted rose
];

const SERIES_DASHES = ['', '8,4', '2,4', '10,4,2,4', '6,3,2,3'];
const SERIES_SHAPES = ['circle', 'square', 'diamond', 'triangle', 'ring'];

function svgEl(tag, attrs = {}, text = null) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) {
    node.setAttribute(k, String(v));
  }
  if (text !== null && text !== undefined) {
    node.textContent = String(text);
  }
  return node;
}

function renderMarkerShape(shape, x, y, r, fill, stroke = '#FFFFFF', strokeWidth = 1.6) {
  if (shape === 'square') {
    return svgEl('rect', {
      x: (x - r).toFixed(1),
      y: (y - r).toFixed(1),
      width: (r * 2).toFixed(1),
      height: (r * 2).toFixed(1),
      fill,
      stroke,
      'stroke-width': strokeWidth,
      rx: 1
    });
  }
  if (shape === 'diamond') {
    const d = r * 1.25;
    const pts = `${x.toFixed(1)},${(y - d).toFixed(1)} ${(x + d).toFixed(1)},${y.toFixed(1)} ${x.toFixed(1)},${(y + d).toFixed(1)} ${(x - d).toFixed(1)},${y.toFixed(1)}`;
    return svgEl('polygon', { points: pts, fill, stroke, 'stroke-width': strokeWidth });
  }
  if (shape === 'triangle') {
    const d = r * 1.25;
    const pts = `${x.toFixed(1)},${(y - d).toFixed(1)} ${(x + d).toFixed(1)},${(y + d * 0.85).toFixed(1)} ${(x - d).toFixed(1)},${(y + d * 0.85).toFixed(1)}`;
    return svgEl('polygon', { points: pts, fill, stroke, 'stroke-width': strokeWidth });
  }
  if (shape === 'ring') {
    return svgEl('circle', {
      cx: x.toFixed(1),
      cy: y.toFixed(1),
      r: r.toFixed(1),
      fill: '#FFFFFF',
      stroke: fill,
      'stroke-width': Math.max(2, strokeWidth + 0.6)
    });
  }
  return svgEl('circle', {
    cx: x.toFixed(1),
    cy: y.toFixed(1),
    r: r.toFixed(1),
    fill,
    stroke,
    'stroke-width': strokeWidth
  });
}

function isKeyThresholdPoint(thresholdVal, idx, totalLen) {
  if (idx === 0 || idx === totalLen - 1) return true;
  const pctInt = Math.round(Number(thresholdVal) * 100);
  return pctInt % 10 === 0;
}

function getOrCreateChartTooltip() {
  if (typeof document === 'undefined' || !document.body || typeof document.body.appendChild !== 'function') {
    return null;
  }
  let tip = document.getElementById('analyticsChartTooltip');
  if (!tip) {
    tip = document.createElement('div');
    tip.id = 'analyticsChartTooltip';
    tip.className = 'chart-tooltip hidden';
    tip.setAttribute('role', 'status');
    document.body.appendChild(tip);
  }
  return tip;
}

function hideChartTooltip() {
  const tip = typeof document !== 'undefined' ? document.getElementById('analyticsChartTooltip') : null;
  if (tip && tip.classList) tip.classList.add('hidden');
}

function showChartTooltip(clientX, clientY, titleText, lines, scopeText) {
  const tip = getOrCreateChartTooltip();
  if (!tip) return;
  const titleEl = el('div', 'chart-tooltip-title', titleText);
  const lineEls = (lines || []).map(line => el('div', '', line));
  const scopeEl = el('div', 'chart-tooltip-scope', scopeText);
  tip.replaceChildren(titleEl, ...lineEls, scopeEl);
  tip.classList.remove('hidden');

  const padPx = 14;
  const vw = typeof window !== 'undefined' && window.innerWidth ? window.innerWidth : 1200;
  const vh = typeof window !== 'undefined' && window.innerHeight ? window.innerHeight : 800;
  const rect = typeof tip.getBoundingClientRect === 'function' ? tip.getBoundingClientRect() : { width: 240, height: 90 };
  const left = clientX + rect.width + padPx + 8 > vw ? Math.max(8, clientX - rect.width - padPx) : clientX + padPx;
  const top = clientY + rect.height + padPx + 8 > vh ? Math.max(8, clientY - rect.height - padPx) : clientY + padPx;
  tip.style.left = `${Math.round(left)}px`;
  tip.style.top = `${Math.round(top)}px`;
}

function attachHoverCrosshair(svg, { W, H, pad, plotW, plotH, resolveAt }) {
  if (
    !svg ||
    typeof svg.addEventListener !== 'function' ||
    typeof svg.getBoundingClientRect !== 'function' ||
    typeof document === 'undefined' ||
    !document.body ||
    typeof document.body.appendChild !== 'function'
  ) {
    return;
  }

  const crosshair = svgEl('line', {
    x1: pad.left, y1: pad.top, x2: pad.left, y2: pad.top + plotH,
    stroke: 'var(--chart-axis)', 'stroke-width': 1.1, 'stroke-dasharray': '3,3',
    opacity: 0, 'pointer-events': 'none'
  });
  const focusDot = svgEl('circle', {
    cx: pad.left, cy: pad.top, r: 5,
    fill: 'var(--chart-accent)', stroke: '#FFFFFF', 'stroke-width': 2,
    opacity: 0, 'pointer-events': 'none'
  });
  svg.appendChild(crosshair);
  svg.appendChild(focusDot);

  svg.addEventListener('mousemove', (e) => {
    const rect = svg.getBoundingClientRect();
    if (!rect || rect.width <= 0 || rect.height <= 0) return;
    const svgX = ((e.clientX - rect.left) / rect.width) * W;
    const svgY = ((e.clientY - rect.top) / rect.height) * H;
    if (svgX < pad.left - 8 || svgX > pad.left + plotW + 8 || svgY < pad.top - 8 || svgY > pad.top + plotH + 8) {
      crosshair.setAttribute('opacity', '0');
      focusDot.setAttribute('opacity', '0');
      hideChartTooltip();
      return;
    }
    const resolved = resolveAt(svgX, svgY);
    if (!resolved) {
      crosshair.setAttribute('opacity', '0');
      focusDot.setAttribute('opacity', '0');
      hideChartTooltip();
      return;
    }
    crosshair.setAttribute('x1', String(resolved.x));
    crosshair.setAttribute('x2', String(resolved.x));
    crosshair.setAttribute('opacity', '0.65');
    if (resolved.y != null) {
      focusDot.setAttribute('cx', String(resolved.x));
      focusDot.setAttribute('cy', String(resolved.y));
      if (resolved.color) focusDot.setAttribute('fill', resolved.color);
      focusDot.setAttribute('opacity', '1');
    } else {
      focusDot.setAttribute('opacity', '0');
    }
    showChartTooltip(e.clientX, e.clientY, resolved.title, resolved.lines, resolved.scope);
  });

  svg.addEventListener('mouseleave', () => {
    crosshair.setAttribute('opacity', '0');
    focusDot.setAttribute('opacity', '0');
    hideChartTooltip();
  });
}

function fmtUnits(val) {
  if (val == null || !Number.isFinite(Number(val))) return '—';
  const n = Number(val);
  if (Math.abs(n) >= 1e9) return (n / 1e9).toFixed(2) + 'B units';
  if (Math.abs(n) >= 1e6) return (n / 1e6).toFixed(1) + 'M units';
  return n.toLocaleString('en-US', { maximumFractionDigits: 0 }) + ' units';
}

function fmtUnitsExact(val) {
  if (val == null || !Number.isFinite(Number(val))) return '—';
  return Number(val).toLocaleString('en-US', { maximumFractionDigits: 2 }) + ' units';
}

function addLegendItem(parent, color, label, opts = false) {
  const options = typeof opts === 'boolean' ? { dashed: opts } : (opts || {});
  const dashed = Boolean(options.dashed);
  const dashArray = options.dashArray || (dashed ? '5,3' : '');
  const shape = options.shape || null;
  const kind = options.kind || (dashed || dashArray ? 'line' : (shape ? 'line' : 'bar'));

  const item = el('span', options.active ? 'legend-item is-selected' : 'legend-item');
  const swSvg = svgEl('svg', { width: 26, height: 14, viewBox: '0 0 26 14', class: 'legend-swatch-svg', 'aria-hidden': 'true' });

  if (kind === 'bar') {
    swSvg.appendChild(svgEl('rect', {
      x: 2, y: 2, width: 22, height: 10, rx: 2,
      fill: color, stroke: 'var(--chart-axis)', 'stroke-width': 0.8
    }));
  } else {
    swSvg.appendChild(svgEl('line', {
      x1: 1, y1: 7, x2: 25, y2: 7,
      stroke: color, 'stroke-width': 2.4,
      ...(dashArray ? { 'stroke-dasharray': dashArray } : {})
    }));
    if (shape) {
      swSvg.appendChild(renderMarkerShape(shape, 13, 7, 3.6, color, '#FFFFFF', 1.2));
    }
  }

  item.append(swSvg, document.createTextNode(label));
  parent.appendChild(item);
}

function getChartWidth(container, fallbackW = 920) {
  const measured = container && Number.isFinite(container.clientWidth) ? container.clientWidth : 0;
  return Math.max(520, Math.round(measured > 0 ? measured : fallbackW));
}

const _chartRenderers = new Map();
let _chartResizeTimer = null;
const _selectHandlers = {};
let _detailsToggleBound = false;

function registerChartRenderer(containerId, renderFn) {
  _chartRenderers.set(containerId, renderFn);
}

function bindSelectChangeOnce(sel, key, handler) {
  if (!sel) return;
  _selectHandlers[key] = handler;
  if (!sel._spaSelectBound) {
    sel._spaSelectBound = true;
    sel.addEventListener('change', (ev) => {
      if (typeof _selectHandlers[key] === 'function') {
        _selectHandlers[key](ev);
      }
    });
  }
}

function redrawRegisteredCharts() {
  _chartRenderers.forEach(fn => fn());
}

function bindAnalyticsDetailsOnce() {
  if (_detailsToggleBound || typeof document === 'undefined') return;
  const det = document.getElementById('detailedDiagnosticsSection');
  if (!det || typeof det.addEventListener !== 'function') return;
  _detailsToggleBound = true;
  det.addEventListener('toggle', () => {
    if (det.open) redrawRegisteredCharts();
  });
}

if (typeof window !== 'undefined' && typeof window.addEventListener === 'function') {
  window.addEventListener('resize', () => {
    if (_chartResizeTimer !== null) clearTimeout(_chartResizeTimer);
    _chartResizeTimer = setTimeout(() => {
      const viewEl = typeof document !== 'undefined' ? document.getElementById('view-analytics') : null;
      if (!viewEl || !viewEl.classList || !viewEl.classList.contains('hidden')) {
        redrawRegisteredCharts();
      }
    }, 120);
  });
}

function renderEmptyBox(containerId, iconText, msgText) {
  _chartRenderers.delete(containerId);
  const container = document.getElementById(containerId);
  if (!container) return;
  const wrap = el('div', 'empty-state');
  wrap.appendChild(el('div', 'empty-icon', iconText));
  wrap.appendChild(el('p', '', msgText));
  container.replaceChildren(wrap);
}

async function initAnalytics() {
  bindAnalyticsDetailsOnce();
  await Promise.all([
    loadSummary(),
    loadAnalyticsMonthly(),
    loadThresholdCurves(),
    loadCostScenarios(),
    loadPrecisionRecall(),
    loadClassifierComparison(),
    loadHoldoutEvaluation(),
    loadSubgroupDiagnostics(),
  ]);
}

function renderLiveThresholdLabel(val) {
  const elNode = document.getElementById('liveThresholdValue');
  if (!elNode || val == null || !Number.isFinite(Number(val))) return;
  elNode.textContent = `Live prediction threshold: ${Number(val).toFixed(2)} (fixed)`;
}

function renderPortfolioStatusBreakdown(data) {
  const sbContainer = document.getElementById('aStatusBreakdown');
  if (!sbContainer) return;

  const sb = data.status_breakdown || {};
  const totalApps = Number(data.total_applications || 0);
  const items = [
    { key: 'pending',  label: 'Pending Review',       note: 'Awaiting advisor screening',                icon: '⏳', color: '#977A4E' },
    { key: 'review',   label: 'Under Review',         note: 'In active manual review',                 icon: '🔍', color: 'var(--chart-accent)' },
    { key: 'approved', label: 'Approved (Workflow)',  note: 'Workflow status; not verified repayment', icon: '✅', color: '#58816B' },
    { key: 'rejected', label: 'Rejected (Workflow)',  note: 'Workflow status; not verified repayment', icon: '❌', color: '#A95D5B' },
  ];

  const rows = items.map(st => {
    const count = Number(sb[st.key] || 0);
    const sharePct = totalApps > 0 ? Math.round((count / totalApps) * 100) : 0;

    const row = document.createElement('div');
    row.style.cssText = 'display:flex;align-items:center;justify-content:space-between;gap:12px;padding:10px 0;border-bottom:1px solid var(--chart-grid);';

    const left = document.createElement('div');
    left.style.cssText = 'display:flex;align-items:center;gap:10px;min-width:0;';
    const iconSpan = document.createElement('span');
    iconSpan.textContent = st.icon;
    const textWrap = document.createElement('div');
    const lbl = document.createElement('div');
    lbl.style.cssText = 'font-weight:600;font-size:0.86rem;color:var(--text);';
    lbl.textContent = st.label;
    const sub = document.createElement('div');
    sub.style.cssText = 'font-size:0.74rem;color:#687083;';
    sub.textContent = st.note;
    textWrap.append(lbl, sub);
    left.append(iconSpan, textWrap);

    const right = document.createElement('div');
    right.style.cssText = 'display:flex;align-items:center;gap:10px;flex-shrink:0;';
    const track = document.createElement('div');
    track.style.cssText = 'width:84px;height:6px;background:var(--chart-grid);border-radius:3px;overflow:hidden;';
    const fill = document.createElement('div');
    fill.style.cssText = `width:${sharePct}%;height:100%;background:${st.color};border-radius:3px;`;
    track.appendChild(fill);

    const badge = el('span', `badge badge-${st.key}`, `${count} (${sharePct}%)`);
    badge.style.cssText = 'min-width:68px;justify-content:center;';
    right.append(track, badge);

    row.append(left, right);
    return row;
  });

  sbContainer.replaceChildren(...rows);
}

// ── Live prediction summary & 6-month trend ──────────────────────
async function loadSummary() {
  const data = await apiFetch('/analytics/summary');
  if (!data || data.error) return;

  renderLiveThresholdLabel(data.threshold);

  const aTotal = document.getElementById('aTotal');
  const aPreds = document.getElementById('aPreds');
  const aFlagged = document.getElementById('aFlaggedShare');
  const aAvgProb = document.getElementById('aAvgProb');
  if (aTotal) aTotal.textContent = Number(data.total_applications || 0).toLocaleString();
  if (aPreds) aPreds.textContent = Number(data.total_predictions || 0).toLocaleString();
  if (aFlagged) {
    aFlagged.textContent = data.flagged_share_pct == null ? '—' : `${Number(data.flagged_share_pct).toFixed(1)}%`;
  }
  if (aAvgProb) {
    aAvgProb.textContent = data.avg_model_probability == null ? '—' : `${(Number(data.avg_model_probability) * 100).toFixed(1)}%`;
  }

  renderPortfolioStatusBreakdown(data);

  const banner = document.getElementById('analyticsSyntheticBanner');
  const bannerText = document.getElementById('analyticsSyntheticText');
  if (banner && bannerText) {
    if (data.has_synthetic_demo) {
      const appsN = Number(data.synthetic_application_count || 0).toLocaleString();
      const predsN = Number(data.synthetic_prediction_count || 0).toLocaleString();
      bannerText.textContent =
        `Generated Synthetic Demo Records Included in Section 1 Live KPIs: ${appsN} synthetic applications and ${predsN} predictions (DEMO-* Customer IDs) use generated demo dates for local testing only — not actual NBFC customer history or verified repayment outcomes. Saved offline benchmarks in Sections 2 and 3 remain fixed.`;
      banner.classList.remove('hidden');
    } else {
      banner.classList.add('hidden');
      bannerText.textContent = '';
    }
  }
}

async function loadAnalyticsMonthly() {
  const container = document.getElementById('aMonthlyChartContainer');
  if (!container) return;
  const res = await apiFetch('/analytics/monthly-predictions');
  if (!res || res.error || !res.has_data || !Array.isArray(res.monthly) || !res.monthly.length) {
    const leg = document.getElementById('aMonthlyLegend');
    if (leg) leg.replaceChildren();
    renderEmptyBox('aMonthlyChartContainer', '📅', 'No logged predictions yet. Run a prediction to view live monthly activity.');
    return;
  }
  renderAnalyticsMonthlyChart(res.monthly);
}

function renderAnalyticsMonthlyChart(months) {
  const container = document.getElementById('aMonthlyChartContainer');
  const legend = document.getElementById('aMonthlyLegend');
  if (!container) return;
  if (legend) {
    legend.replaceChildren();
    addLegendItem(legend, '#A95D5B', 'Flagged for Review (count)', { kind: 'bar' });
    addLegendItem(legend, '#58816B', 'Below Threshold (count)', { kind: 'bar' });
    addLegendItem(legend, 'var(--chart-accent)', 'Avg Risk Score (%)', { kind: 'line', shape: 'diamond', active: true });
  }

  registerChartRenderer('aMonthlyChartContainer', () => renderAnalyticsMonthlyChart(months));

  const W = getChartWidth(container, 560), H = 300;
  const pad = { top: 28, right: 72, bottom: 56, left: 64 };
  const plotW = W - pad.left - pad.right;
  const plotH = H - pad.top - pad.bottom;

  const maxCount = Math.max(1, ...months.map(m => Math.max(m.flagged || 0, m.below_threshold || 0)));
  const maxProbPct = Math.max(20, Math.ceil(Math.max(...months.map(m => (m.avg_prob || 0) * 100)) / 10) * 10);

  const svg = svgEl('svg', {
    viewBox: `0 0 ${W} ${H}`,
    class: 'chart-svg',
    role: 'img',
    'aria-label': 'Live six-month logged prediction trend showing flagged vs below-threshold counts and average risk score'
  });

  for (let i = 0; i <= 4; i++) {
    const frac = i / 4;
    const y = pad.top + plotH * (1 - frac);
    svg.appendChild(svgEl('line', { x1: pad.left, y1: y, x2: pad.left + plotW, y2: y, stroke: 'var(--chart-grid)', 'stroke-width': 1 }));
    svg.appendChild(svgEl('text', { x: pad.left - 10, y: y + 5, 'text-anchor': 'end', fill: 'var(--chart-label)', 'font-size': 14 }, Math.round(maxCount * frac)));
    svg.appendChild(svgEl('text', { x: pad.left + plotW + 10, y: y + 5, 'text-anchor': 'start', fill: 'var(--chart-label)', 'font-size': 14, 'font-weight': 600 }, `${Math.round(maxProbPct * frac)}%`));
  }

  svg.appendChild(svgEl('line', { x1: pad.left, y1: pad.top, x2: pad.left, y2: pad.top + plotH, stroke: 'var(--chart-axis)', 'stroke-width': 1.4 }));
  svg.appendChild(svgEl('line', { x1: pad.left, y1: pad.top + plotH, x2: pad.left + plotW, y2: pad.top + plotH, stroke: 'var(--chart-axis)', 'stroke-width': 1.4 }));
  svg.appendChild(svgEl('line', { x1: pad.left + plotW, y1: pad.top, x2: pad.left + plotW, y2: pad.top + plotH, stroke: 'var(--chart-accent)', 'stroke-width': 1.4 }));

  // Readable axis titles
  svg.appendChild(svgEl('text', {
    x: 18, y: pad.top + plotH / 2,
    transform: `rotate(-90 18 ${pad.top + plotH / 2})`,
    'text-anchor': 'middle', fill: 'var(--chart-label)', 'font-size': 14, 'font-weight': 600
  }, 'Prediction Count'));

  svg.appendChild(svgEl('text', {
    x: W - 16, y: pad.top + plotH / 2,
    transform: `rotate(90 ${W - 16} ${pad.top + plotH / 2})`,
    'text-anchor': 'middle', fill: 'var(--chart-label)', 'font-size': 14, 'font-weight': 600
  }, 'Avg Risk Score (%)'));

  svg.appendChild(svgEl('text', {
    x: pad.left + plotW / 2, y: H - 10,
    'text-anchor': 'middle', fill: 'var(--chart-label)', 'font-size': 14, 'font-weight': 600
  }, 'Month'));

  const slotW = plotW / months.length;
  const barW = Math.min(26, Math.max(8, slotW * 0.28));
  const linePts = [];

  months.forEach((m, idx) => {
    const cx = pad.left + slotW * (idx + 0.5);
    const flaggedH = ((m.flagged || 0) / maxCount) * plotH;
    const belowH = ((m.below_threshold || 0) / maxCount) * plotH;

    const r1 = svgEl('rect', {
      x: cx - barW - 2, y: pad.top + plotH - flaggedH, width: barW, height: Math.max(0, flaggedH),
      fill: '#A95D5B', stroke: 'var(--chart-axis)', 'stroke-width': 0.6, rx: 3
    });
    r1.appendChild(svgEl('title', {}, `${m.month}: Flagged for review = ${m.flagged}`));
    svg.appendChild(r1);

    const r2 = svgEl('rect', {
      x: cx + 2, y: pad.top + plotH - belowH, width: barW, height: Math.max(0, belowH),
      fill: '#58816B', stroke: 'var(--chart-axis)', 'stroke-width': 0.6, rx: 3
    });
    r2.appendChild(svgEl('title', {}, `${m.month}: Below threshold = ${m.below_threshold}`));
    svg.appendChild(r2);

    const probPct = (m.avg_prob || 0) * 100;
    const py = pad.top + plotH - (probPct / maxProbPct) * plotH;
    linePts.push(`${cx.toFixed(1)},${py.toFixed(1)}`);

    svg.appendChild(svgEl('text', { x: cx, y: pad.top + plotH + 21, 'text-anchor': 'middle', fill: 'var(--chart-label)', 'font-size': 13.5 }, m.month));
  });

  if (linePts.length > 1) {
    svg.appendChild(svgEl('polyline', { points: linePts.join(' '), fill: 'none', stroke: 'var(--chart-accent)', 'stroke-width': 3.2 }));
  }

  months.forEach((m, idx) => {
    const cx = pad.left + slotW * (idx + 0.5);
    const probPct = (m.avg_prob || 0) * 100;
    const py = pad.top + plotH - (probPct / maxProbPct) * plotH;
    const dot = renderMarkerShape('diamond', cx, py, 5.2, 'var(--chart-accent)', '#FFFFFF', 1.8);
    dot.appendChild(svgEl('title', {}, `${m.month}: Avg risk score = ${probPct.toFixed(1)}%`));
    svg.appendChild(dot);
  });

  attachHoverCrosshair(svg, {
    W, H, pad, plotW, plotH,
    resolveAt: (svgX) => {
      const idx = Math.max(0, Math.min(months.length - 1, Math.floor((svgX - pad.left) / slotW)));
      const m = months[idx];
      if (!m) return null;
      const cx = pad.left + slotW * (idx + 0.5);
      const probPct = (m.avg_prob || 0) * 100;
      const py = pad.top + plotH - (probPct / maxProbPct) * plotH;
      return {
        x: cx,
        y: py,
        color: 'var(--chart-accent)',
        title: `${m.month} (${m.total || 0} logged predictions)`,
        lines: [
          `Flagged for Review: ${m.flagged || 0}`,
          `Below Threshold: ${m.below_threshold || 0}`,
          `Avg Risk Score: ${probPct.toFixed(1)}%`,
        ],
        scope: 'Live database predictions (no verified repayment outcomes)'
      };
    }
  });

  container.replaceChildren(svg);
}

// ── Offline Chart 1: Threshold vs Simulated Total Cost ───────────
async function loadThresholdCurves() {
  const res = await apiFetch('/analytics/threshold-curves');
  if (!res || res.error || !Array.isArray(res.models) || !res.models.length) {
    renderEmptyBox('thresholdChartContainer', '📉', 'No offline threshold curve data available');
    return;
  }

  const models = res.models;
  const appThreshold = res.app_model_threshold;
  renderLiveThresholdLabel(appThreshold);

  const subEl = document.getElementById('thresholdPrimarySubtitle');
  if (subEl) {
    const { hypText, apprText } = describeScenarioApproval(res.assumptions);
    const scenarioName = res.scenario || 'Primary scenario';
    const unitsText = res.units || 'source-dataset units';
    subEl.textContent = `${scenarioName} — ${hypText} (${apprText}; ${unitsText})`;
  }

  const sel = document.getElementById('modelSelect');
  if (sel) {
    const options = [];
    const allOpt = document.createElement('option');
    allOpt.value = 'all';
    allOpt.textContent = 'All candidate models (Total Cost)';
    options.push(allOpt);

    models.forEach((m, idx) => {
      const opt = document.createElement('option');
      opt.value = String(idx);
      opt.textContent = `${m.model} (with FN/FP components)`;
      options.push(opt);
    });
    sel.replaceChildren(...options);

    bindSelectChangeOnce(sel, 'modelSelect', () => renderThresholdView(models, appThreshold, sel.value));
    renderThresholdView(models, appThreshold, 'all');
  }
  renderThresholdMinTable(models);
}

function renderThresholdView(models, appThreshold, selection) {
  renderThresholdViewInto({
    models,
    appThreshold,
    selection,
    containerId: 'thresholdChartContainer',
    legendId: 'thresholdChartLegend',
    summaryId: 'thresholdSummaryBox',
    scenarioLabel: 'LGD 40% / Profit 5%',
  });
}

function renderThresholdViewInto({
  models,
  appThreshold,
  selection,
  containerId,
  legendId,
  summaryId,
  scenarioLabel,
}) {
  const legend = document.getElementById(legendId);
  if (legend) legend.replaceChildren();
  const summaryBox = document.getElementById(summaryId);
  const container = document.getElementById(containerId);
  if (!container) return;

  const showAll = selection === 'all';
  const activeModels = showAll ? models : [models[parseInt(selection, 10)]].filter(Boolean);
  const validModels = activeModels.filter(m => m && Array.isArray(m.points) && m.points.length);
  if (!validModels.length) {
    renderEmptyBox(containerId, '📉', 'Threshold–cost curve unavailable');
    if (summaryBox) summaryBox.textContent = 'Threshold–cost summary unavailable.';
    return;
  }

  registerChartRenderer(containerId, () => renderThresholdViewInto({
    models,
    appThreshold,
    selection,
    containerId,
    legendId,
    summaryId,
    scenarioLabel,
  }));

  const W = getChartWidth(container, 920), H = 380;
  const pad = { top: 44, right: 32, bottom: 58, left: 126 };
  const plotW = W - pad.left - pad.right;
  const plotH = H - pad.top - pad.bottom;

  const seriesList = [];
  if (showAll) {
    validModels.forEach(m => {
      const idx = models.indexOf(m);
      const safeIdx = idx >= 0 ? idx : 0;
      const color = MODEL_COLORS[safeIdx % MODEL_COLORS.length];
      const dashArray = SERIES_DASHES[safeIdx % SERIES_DASHES.length];
      const shape = SERIES_SHAPES[safeIdx % SERIES_SHAPES.length];
      if (legend) addLegendItem(legend, color, m.model, { kind: 'line', dashArray, shape });
      seriesList.push({
        label: m.model,
        color,
        dashArray,
        shape,
        dashed: Boolean(dashArray),
      width: 3.0,
        points: m.points.map(p => ({ x: p.threshold, y: p.total_cost, raw: p })),
        minimum: m.minimum
      });
    });
  } else {
    const m = validModels[0];
    const totalColor = 'var(--chart-accent)';
    const fnColor = '#A95D5B';
    const fpColor = 'var(--chart-accent)';
    if (legend) {
      addLegendItem(legend, totalColor, `${m.model} — Simulated Total Cost`, { kind: 'line', shape: 'circle', active: true });
      addLegendItem(legend, fnColor, 'Simulated FN Cost (missed defaults, hypothetical)', { kind: 'line', dashArray: '8,4', shape: 'triangle' });
      addLegendItem(legend, fpColor, 'Simulated FP Cost (false alarms, hypothetical)', { kind: 'line', dashArray: '2,4', shape: 'square' });
    }
    seriesList.push(
      {
        label: `${m.model} — Total Cost`,
        color: totalColor,
        dashArray: '',
        shape: 'circle',
        dashed: false,
        width: 3.2,
        points: m.points.map(p => ({ x: p.threshold, y: p.total_cost, raw: p })),
        minimum: m.minimum
      },
      {
        label: 'Simulated FN Cost',
        color: fnColor,
        dashArray: '8,4',
        shape: 'triangle',
        dashed: true,
        width: 2.8,
        points: m.points.map(p => ({ x: p.threshold, y: p.fn_cost, raw: p })),
        minimum: null
      },
      {
        label: 'Simulated FP Cost',
        color: fpColor,
        dashArray: '2,4',
        shape: 'square',
        dashed: true,
        width: 2.8,
        points: m.points.map(p => ({ x: p.threshold, y: p.fp_cost, raw: p })),
        minimum: null
      }
    );
  }

  if (appThreshold != null && legend) {
    addLegendItem(legend, '#252B3B', `App threshold (${Number(appThreshold).toFixed(2)}) — live reference only`, { kind: 'line', dashArray: '6,3,2,3' });
  }

  const allPts = seriesList.flatMap(s => s.points);
  const minX = 0.0;
  const maxX = 1.0;
  const maxY = Math.max(1, ...allPts.map(p => p.y));

  const xPos = x => pad.left + ((x - minX) / (maxX - minX)) * plotW;
  const yPos = y => pad.top + plotH - (y / maxY) * plotH;

  const svg = svgEl('svg', {
    viewBox: `0 0 ${W} ${H}`,
    class: 'chart-svg',
    role: 'img',
    'aria-label': 'Offline validation threshold versus simulated total cost in source-dataset units'
  });

  // Grid & Y labels
  for (let i = 0; i <= 4; i++) {
    const frac = i / 4;
    const yVal = maxY * frac;
    const y = yPos(yVal);
    svg.appendChild(svgEl('line', {
      x1: pad.left, y1: y, x2: pad.left + plotW, y2: y,
      stroke: 'var(--chart-grid)', 'stroke-width': 1
    }));
    svg.appendChild(svgEl('text', {
      x: pad.left - 12, y: y + 4, 'text-anchor': 'end',
      fill: 'var(--chart-label)', 'font-size': 14
    }, fmtUnits(yVal)));
  }

  // X ticks
  [0.0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0].forEach(t => {
    const x = xPos(t);
    svg.appendChild(svgEl('line', {
      x1: x, y1: pad.top, x2: x, y2: pad.top + plotH,
      stroke: 'var(--chart-grid)', 'stroke-width': 1
    }));
    svg.appendChild(svgEl('text', {
      x, y: pad.top + plotH + 20, 'text-anchor': 'middle',
      fill: 'var(--chart-label)', 'font-size': 14
    }, t.toFixed(1)));
  });

  // Axes
  svg.appendChild(svgEl('line', { x1: pad.left, y1: pad.top, x2: pad.left, y2: pad.top + plotH, stroke: 'var(--chart-axis)', 'stroke-width': 1.4 }));
  svg.appendChild(svgEl('line', { x1: pad.left, y1: pad.top + plotH, x2: pad.left + plotW, y2: pad.top + plotH, stroke: 'var(--chart-axis)', 'stroke-width': 1.4 }));

  svg.appendChild(svgEl('text', {
    x: 18, y: pad.top + plotH / 2,
    transform: `rotate(-90 18 ${pad.top + plotH / 2})`,
    'text-anchor': 'middle', fill: 'var(--chart-label)', 'font-size': 14, 'font-weight': 600
  }, 'Simulated Cost (source-dataset units)'));

  svg.appendChild(svgEl('text', {
    x: pad.left + plotW / 2, y: H - 10,
    'text-anchor': 'middle', fill: 'var(--chart-label)', 'font-size': 14, 'font-weight': 600
  }, 'Probability Threshold (0.01 to 0.99, offline validation)'));

  // App reference threshold vertical marker (reference only, NOT marked optimal)
  if (appThreshold != null) {
    const rx = xPos(Number(appThreshold));
    const labelAnchor = rx > pad.left + plotW * 0.72 ? 'end' : 'start';
    const labelX = labelAnchor === 'end' ? rx - 6 : rx + 6;
    svg.appendChild(svgEl('line', {
      x1: rx, y1: pad.top - 10, x2: rx, y2: pad.top + plotH,
      stroke: '#252B3B', 'stroke-width': 2.2, 'stroke-dasharray': '6,3,2,3'
    }));
    svg.appendChild(svgEl('text', {
      x: labelX, y: pad.top - 16, 'text-anchor': labelAnchor,
      fill: '#252B3B', 'font-size': 13, 'font-weight': 700
    }, `App threshold (${Number(appThreshold).toFixed(2)})`));
  }

  // Curves (all sample points preserved), sparse decile shape markers, and cost-min callout
  seriesList.forEach(s => {
    const polyPts = s.points.map(p => `${xPos(p.x).toFixed(1)},${yPos(p.y).toFixed(1)}`).join(' ');
    svg.appendChild(svgEl('polyline', {
      points: polyPts,
      fill: 'none',
      stroke: s.color,
      'stroke-width': s.width || (s.dashed ? 2.1 : 2.6),
      ...(s.dashArray ? { 'stroke-dasharray': s.dashArray, ...(s.dashArray === '2,4' ? { 'stroke-linecap': 'round' } : {}) } : {})
    }));

    // Draw markers only at key thresholds (deciles + endpoints) to avoid overlapping marker clutter
    s.points.forEach((p, idx) => {
      if (!isKeyThresholdPoint(p.x, idx, s.points.length)) return;
      const ptShape = renderMarkerShape(s.shape || 'circle', xPos(p.x), yPos(p.y), 4, s.color, '#FFFFFF', 1.7);
      ptShape.appendChild(svgEl('title', {}, `${s.label} | threshold ${Number(p.x).toFixed(2)}: ${fmtUnitsExact(p.y)} (offline validation)`));
      svg.appendChild(ptShape);
    });

    if (s.minimum && s.minimum.threshold != null && s.minimum.total_cost != null) {
      const mx = xPos(s.minimum.threshold);
      const my = yPos(s.minimum.total_cost);
      const marker = renderMarkerShape(s.shape || 'circle', mx, my, 7, s.color, '#FFFFFF', 2.4);
      marker.appendChild(svgEl('title', {}, `${s.label} cost-minimizing threshold: ${Number(s.minimum.threshold).toFixed(2)}, cost ${fmtUnitsExact(s.minimum.total_cost)} (offline validation)`));
      svg.appendChild(marker);

      if (!showAll) {
        const minTag = `Cost-min: ${Number(s.minimum.threshold).toFixed(2)} (${fmtUnits(s.minimum.total_cost)})`;
        const tagW = Math.max(142, minTag.length * 7.5 + 18);
        const tagH = 25;
        const onRight = mx <= pad.left + plotW * 0.62;
        const boxX = onRight ? Math.min(pad.left + plotW - tagW - 4, mx + 12) : Math.max(pad.left + 4, mx - tagW - 12);
        const boxY = my < pad.top + 48 ? my + 12 : Math.max(pad.top + 6, my - 30);

        svg.appendChild(svgEl('rect', {
          x: boxX.toFixed(1), y: boxY.toFixed(1), width: tagW, height: tagH, rx: 5,
          fill: '#FFFFFF', 'fill-opacity': 0.95, stroke: s.color, 'stroke-width': 1.4
        }));
        svg.appendChild(svgEl('text', {
          x: (boxX + tagW / 2).toFixed(1), y: (boxY + 16.5).toFixed(1),
          'text-anchor': 'middle', fill: s.color, 'font-size': 13, 'font-weight': 700
        }, minTag));
      }
    }
  });

  // Interactive hover crosshair snapping to every saved threshold sample
  attachHoverCrosshair(svg, {
    W, H, pad, plotW, plotH,
    resolveAt: (svgX) => {
      const primary = seriesList[0];
      if (!primary || !primary.points.length) return null;
      const targetX = Math.max(minX, Math.min(maxX, ((svgX - pad.left) / plotW) * (maxX - minX) + minX));
      let bestIdx = 0;
      let bestDist = Infinity;
      primary.points.forEach((p, i) => {
        const d = Math.abs(Number(p.x) - targetX);
        if (d < bestDist) { bestDist = d; bestIdx = i; }
      });
      const pt = primary.points[bestIdx];
      if (!pt) return null;
      const thrStr = Number(pt.x).toFixed(2);
      const lines = seriesList.map(s => {
        const sp = s.points[bestIdx];
        return sp ? `${s.label}: ${fmtUnitsExact(sp.y)}` : null;
      }).filter(Boolean);
      if (!showAll && pt.raw && pt.raw.recall != null && pt.raw.precision != null) {
        lines.push(`Recall: ${(Number(pt.raw.recall) * 100).toFixed(1)}% | Precision: ${(Number(pt.raw.precision) * 100).toFixed(1)}%`);
      }
      return {
        x: xPos(pt.x),
        y: yPos(pt.y),
        color: primary.color,
        title: `Threshold ${thrStr}`,
        lines,
        scope: `Offline validation (${scenarioLabel}) — not live data`
      };
    }
  });

  container.replaceChildren(svg);

  if (!summaryBox) return;
  if (showAll) {
    const parts = validModels.map(m =>
      m.minimum && m.minimum.threshold != null
        ? `${m.model}: min at threshold ${Number(m.minimum.threshold).toFixed(2)} (${fmtUnits(m.minimum.total_cost)})`
        : `${m.model}: minimum unavailable`
    );
    summaryBox.textContent = `Offline validation minima (${scenarioLabel}, source-dataset units): ${parts.join('  |  ')}`;
  } else {
    const m = validModels[0];
    if (m.minimum && m.minimum.threshold != null) {
      summaryBox.textContent =
        `${m.model} minimum under ${scenarioLabel}: threshold ${Number(m.minimum.threshold).toFixed(2)} | ` +
        `Simulated Total Cost: ${fmtUnitsExact(m.minimum.total_cost)} ` +
        `(FN Cost: ${fmtUnitsExact(m.minimum.fn_cost)}, FP Cost: ${fmtUnitsExact(m.minimum.fp_cost)})`;
    } else {
      summaryBox.textContent = `${m.model}: minimum cost unavailable.`;
    }
  }
}

function renderThresholdMinTable(models) {
  const tbody = document.getElementById('thresholdMinTable');
  const rows = models.map(m => {
    const min = m.minimum;
    const tr = document.createElement('tr');
    tr.append(
      el('td', 'font-bold', m.model),
      el('td', '', Number(min.threshold).toFixed(2)),
      el('td', '', fmtUnitsExact(min.total_cost)),
      el('td', '', fmtUnitsExact(min.fn_cost)),
      el('td', '', fmtUnitsExact(min.fp_cost)),
      el('td', '', `${(Number(min.recall) * 100).toFixed(1)}%`),
      el('td', '', `${(Number(min.precision) * 100).toFixed(1)}%`)
    );
    return tr;
  });
  tbody.replaceChildren(...rows);
}

// ── Offline Chart 2: Minimum Cost by Scenario & Candidate Model ──
async function loadCostScenarios() {
  const res = await apiFetch('/analytics/cost-scenarios');
  if (!res || res.error || !Array.isArray(res.results) || !res.results.length) {
    renderEmptyBox('scenarioChartContainer', '📊', 'No offline scenario data available');
    return;
  }

  const scenarios = res.scenarios || [];
  const models = res.models || [];
  const results = res.results || [];

  renderCostAssumptions(res.cost_assumptions);
  renderScenarioChart(scenarios, models, results);
  renderScenarioTable(scenarios, models, results);
}

function describeScenarioApproval(meta) {
  const hasHyp = meta && typeof meta.hypothetical === 'boolean';
  const hasAppr = meta && typeof meta.stakeholder_approved === 'boolean';
  const hypText = hasHyp
    ? (meta.hypothetical ? 'Hypothetical assumption' : 'Not marked hypothetical')
    : 'Hypothetical status unavailable';
  const apprText = hasAppr
    ? (meta.stakeholder_approved ? 'Stakeholder-approved' : 'Not stakeholder-approved')
    : 'Stakeholder approval status unavailable';
  return { hypText, apprText };
}

function renderCostAssumptions(assumptions) {
  const container = document.getElementById('costAssumptionsContent');
  if (!container) return;
  if (!assumptions || typeof assumptions !== 'object' || Array.isArray(assumptions)) {
    container.textContent = 'Cost assumption metadata unavailable.';
    return;
  }

  const { hypText, apprText } = describeScenarioApproval(assumptions);
  const approvalDetail = assumptions.stakeholder_approved === false
    ? 'Has not been approved by the stakeholder.'
    : assumptions.stakeholder_approved === true
      ? 'Marked stakeholder-approved in the scenario metadata.'
      : 'Stakeholder approval status unavailable.';

  const notice = document.createElement('div');
  notice.id = 'primaryScenarioStatusNotice';
  notice.style.cssText = 'padding:8px 12px;margin-bottom:10px;border-radius:6px;background:var(--info-light);border:1px solid var(--border);border-left:4px solid var(--chart-accent);color:var(--text);';
  const noticeStrong = document.createElement('strong');
  noticeStrong.textContent = `Primary scenario (${assumptions.primary_scenario || 'Primary'}): `;
  notice.append(
    noticeStrong,
    document.createTextNode(`${hypText}; ${apprText}. ${approvalDetail}`)
  );

  const lgdPct = Array.isArray(assumptions.lgd_values)
    ? assumptions.lgd_values.map(v => `${(Number(v) * 100).toFixed(0)}% (${Number(v).toFixed(2)})`).join(', ')
    : '—';
  const profitPct = Array.isArray(assumptions.profit_margin_values)
    ? assumptions.profit_margin_values.map(v => `${(Number(v) * 100).toFixed(0)}% (${Number(v).toFixed(2)})`).join(', ')
    : '—';
  const rowCountText = assumptions.validation_row_count != null
    ? `${Number(assumptions.validation_row_count).toLocaleString('en-US')} validation cases`
    : 'validation split';
  const modelList = Array.isArray(assumptions.candidate_models) && assumptions.candidate_models.length
    ? assumptions.candidate_models.join(', ')
    : 'offline candidate models';

  const items = [
    ['Missed default (False Negative)', `${assumptions.fn_rule} — incorrectly approving TARGET = 1 (${assumptions.cost_units}).`],
    ['False alarm (False Positive)', `${assumptions.fp_rule} — incorrectly rejecting TARGET = 0 (${assumptions.cost_units}); TP and TN error cost = ${assumptions.tp_tn_cost}.`],
    ['Scenario exposure & weights', `Exposure: ${assumptions.exposure_field}; LGD: ${lgdPct}; Profit Margin: ${profitPct}; Primary: ${assumptions.primary_scenario}. Rates are ${assumptions.rate_units} (${hypText}; ${apprText}).`],
    ['Total cost formula & units', `${assumptions.total_cost_formula} — aggregated across the validation split in ${assumptions.cost_units} (not per-case averages).`],
    ['Evaluation dataset scope', `${assumptions.dataset} (${rowCountText}) for candidate models: ${modelList}. Applies only to offline validation exports, not the live LightGBM model or live database predictions.`],
  ];

  const list = document.createElement('ul');
  list.style.cssText = 'margin:0;padding-left:18px;display:flex;flex-direction:column;gap:6px;';
  items.forEach(([label, detail]) => {
    const li = document.createElement('li');
    const strong = document.createElement('strong');
    strong.textContent = `${label}: `;
    li.appendChild(strong);
    li.appendChild(document.createTextNode(detail));
    list.appendChild(li);
  });

  container.replaceChildren(notice, list);
}

function renderScenarioChart(scenarios, models, results) {
  const container = document.getElementById('scenarioChartContainer');
  if (!container) return;
  const legend = document.getElementById('scenarioChartLegend');
  if (legend) {
    legend.replaceChildren();
    models.forEach((m, i) => addLegendItem(legend, MODEL_COLORS[i % MODEL_COLORS.length], m, { kind: 'bar' }));
  }

  registerChartRenderer('scenarioChartContainer', () => renderScenarioChart(scenarios, models, results));

  const lookup = new Map();
  results.forEach(r => lookup.set(`${r.scenario}::${r.model}`, r));

  const W = getChartWidth(container, 920), H = 440;
  const pad = { top: 34, right: 28, bottom: 126, left: 126 };
  const plotW = W - pad.left - pad.right;
  const plotH = H - pad.top - pad.bottom;

  const maxCost = Math.max(1, ...results.map(r => Number(r.total_cost) || 0));

  const svg = svgEl('svg', {
    viewBox: `0 0 ${W} ${H}`,
    class: 'chart-svg',
    role: 'img',
    'aria-label': 'Offline validation minimum simulated total cost grouped by scenario and candidate model'
  });

  // Subtle bar stripe patterns so grouped bars do not rely solely on color
  const defs = svgEl('defs', {});
  models.forEach((_m, i) => {
    const color = MODEL_COLORS[i % MODEL_COLORS.length];
    const pat = svgEl('pattern', {
      id: `scPat-${i}`, width: 8, height: 8, patternUnits: 'userSpaceOnUse',
      ...(i % 3 === 1 ? { patternTransform: 'rotate(45)' } : i % 3 === 2 ? { patternTransform: 'rotate(-45)' } : {})
    });
    pat.appendChild(svgEl('rect', { width: 8, height: 8, fill: color }));
    if (i % 3 !== 0) {
      pat.appendChild(svgEl('line', { x1: 0, y1: 0, x2: 0, y2: 8, stroke: '#FFFFFF', 'stroke-width': 1.4, 'stroke-opacity': 0.28 }));
    }
    defs.appendChild(pat);
  });
  svg.appendChild(defs);

  for (let i = 0; i <= 4; i++) {
    const frac = i / 4;
    const yVal = maxCost * frac;
    const y = pad.top + plotH * (1 - frac);
    svg.appendChild(svgEl('line', {
      x1: pad.left, y1: y, x2: pad.left + plotW, y2: y,
      stroke: 'var(--chart-grid)', 'stroke-width': 1
    }));
    svg.appendChild(svgEl('text', {
      x: pad.left - 12, y: y + 4, 'text-anchor': 'end',
      fill: 'var(--chart-label)', 'font-size': 14
    }, fmtUnits(yVal)));
  }

  svg.appendChild(svgEl('line', { x1: pad.left, y1: pad.top, x2: pad.left, y2: pad.top + plotH, stroke: 'var(--chart-axis)', 'stroke-width': 1.4 }));
  svg.appendChild(svgEl('line', { x1: pad.left, y1: pad.top + plotH, x2: pad.left + plotW, y2: pad.top + plotH, stroke: 'var(--chart-axis)', 'stroke-width': 1.4 }));

  svg.appendChild(svgEl('text', {
    x: 18, y: pad.top + plotH / 2,
    transform: `rotate(-90 18 ${pad.top + plotH / 2})`,
    'text-anchor': 'middle', fill: 'var(--chart-label)', 'font-size': 14, 'font-weight': 600
  }, 'Min Simulated Total Cost (source-dataset units)'));

  const groupW = plotW / Math.max(1, scenarios.length);
  const innerW = groupW * 0.78;
  const barW = Math.max(6, innerW / Math.max(1, models.length) - 2);

  scenarios.forEach((sc, sIdx) => {
    const gLeft = pad.left + sIdx * groupW + (groupW - innerW) / 2;
    models.forEach((mName, mIdx) => {
      const rec = lookup.get(`${sc.scenario}::${mName}`);
      if (!rec) return;
      const barH = (Number(rec.total_cost) / maxCost) * plotH;
      const x = gLeft + mIdx * (barW + 2);
      const y = pad.top + plotH - barH;
      const rect = svgEl('rect', {
        x, y, width: barW, height: Math.max(0, barH),
        fill: `url(#scPat-${mIdx})`,
        stroke: 'var(--chart-axis)', 'stroke-width': 0.7, rx: 2
      });
      rect.appendChild(svgEl('title', {}, `${sc.scenario} | ${mName}: ${fmtUnitsExact(rec.total_cost)} (threshold ${Number(rec.threshold).toFixed(2)}, offline validation)`));
      svg.appendChild(rect);
    });

    const labelX = pad.left + (sIdx + 0.5) * groupW;
    const labelY = pad.top + plotH + 20;
    const scenarioLabel = svgEl('text', {
      x: labelX, y: labelY,
      'text-anchor': 'middle', fill: 'var(--chart-label)', 'font-size': 12.5, 'font-weight': 600
    });
    scenarioLabel.appendChild(svgEl('title', {}, sc.scenario));
    String(sc.scenario).split('/').map(part => part.trim()).forEach((part, partIndex) => {
      const readablePart = part.replace('Profit Margin', 'Profit');
      scenarioLabel.appendChild(svgEl('tspan', {
        x: labelX,
        dy: partIndex === 0 ? 0 : 16
      }, readablePart));
    });
    svg.appendChild(scenarioLabel);
  });

  attachHoverCrosshair(svg, {
    W, H, pad, plotW, plotH,
    resolveAt: (svgX) => {
      const sIdx = Math.max(0, Math.min(scenarios.length - 1, Math.floor((svgX - pad.left) / groupW)));
      const sc = scenarios[sIdx];
      if (!sc) return null;
      const lines = models.map(mName => {
        const rec = lookup.get(`${sc.scenario}::${mName}`);
        return rec ? `${mName}: ${fmtUnitsExact(rec.total_cost)} (thr ${Number(rec.threshold).toFixed(2)})` : null;
      }).filter(Boolean);
      return {
        x: pad.left + (sIdx + 0.5) * groupW,
        y: null,
        title: `${sc.scenario} (Hypothetical)`,
        lines,
        scope: 'Offline validation benchmark — not live data'
      };
    }
  });

  container.replaceChildren(svg);
}

function renderScenarioTable(scenarios, models, results) {
  const tbody = document.getElementById('scenarioTable');
  const lookup = new Map();
  results.forEach(r => lookup.set(`${r.scenario}::${r.model}`, r));

  const rows = [];
  scenarios.forEach(sc => {
    models.forEach(mName => {
      const rec = lookup.get(`${sc.scenario}::${mName}`);
      if (!rec) return;
      const tr = document.createElement('tr');
      tr.append(
        el('td', '', rec.scenario),
        el('td', '', rec.model),
        el('td', '', Number(rec.threshold).toFixed(2)),
        el('td', 'font-bold', fmtUnitsExact(rec.total_cost)),
        el('td', '', fmtUnitsExact(rec.fn_cost)),
        el('td', '', fmtUnitsExact(rec.fp_cost))
      );
      rows.push(tr);
    });
  });
  tbody.replaceChildren(...rows);
}

// ── Offline Chart 3: Sampled Precision-Recall Curves ────────────
async function loadPrecisionRecall() {
  const res = await apiFetch('/analytics/precision-recall');
  if (!res || res.error || !Array.isArray(res.models) || !res.models.length) {
    renderEmptyBox('prChartContainer', '🎯', 'No offline precision–recall data available');
    return;
  }

  const models = res.models;
  const sel = document.getElementById('prModelSelect');
  if (sel) {
    const options = [];
    const allOpt = document.createElement('option');
    allOpt.value = 'all';
    allOpt.textContent = 'All candidate models in CSV';
    options.push(allOpt);

    models.forEach((m, idx) => {
      const opt = document.createElement('option');
      opt.value = String(idx);
      opt.textContent = `${m.model} (${m.sample_count} sampled thresholds)`;
      options.push(opt);
    });
    sel.replaceChildren(...options);

    bindSelectChangeOnce(sel, 'prModelSelect', () => renderPrecisionRecallView(models, sel.value));
  }
  renderPrecisionRecallView(models, 'all');
}

function renderPrecisionRecallView(models, selection) {
  const activeModels = renderPrecisionRecallViewInto({
    models,
    selection,
    containerId: 'prChartContainer',
    legendId: 'prChartLegend',
    summaryId: 'prSummaryBox',
  });
  if (activeModels && activeModels.length) {
    renderPrecisionRecallTable(activeModels);
  }
}

function renderPrecisionRecallViewInto({
  models,
  selection,
  containerId,
  legendId,
  summaryId,
  summaryByModel = null,
}) {
  const legend = document.getElementById(legendId);
  if (legend) legend.replaceChildren();
  const summaryBox = document.getElementById(summaryId);
  const container = document.getElementById(containerId);
  if (!container) return [];

  const showAll = selection === 'all';
  const activeModels = showAll ? models : [models[parseInt(selection, 10)]].filter(Boolean);
  const validModels = activeModels.filter(m => m && Array.isArray(m.points) && m.points.length);
  if (!validModels.length) {
    renderEmptyBox(containerId, '🎯', 'Precision–recall curve unavailable');
    if (summaryBox) summaryBox.textContent = 'Precision–recall curve summary unavailable.';
    return [];
  }

  registerChartRenderer(containerId, () => renderPrecisionRecallViewInto({
    models,
    selection,
    containerId,
    legendId,
    summaryId,
    summaryByModel,
  }));

  const W = getChartWidth(container, 920), H = 380;
  const pad = { top: 34, right: 34, bottom: 58, left: 84 };
  const plotW = W - pad.left - pad.right;
  const plotH = H - pad.top - pad.bottom;

  const xPos = recall => pad.left + Math.max(0, Math.min(1, Number(recall))) * plotW;
  const yPos = prec => pad.top + plotH - Math.max(0, Math.min(1, Number(prec))) * plotH;

  const svg = svgEl('svg', {
    viewBox: `0 0 ${W} ${H}`,
    class: 'chart-svg',
    role: 'img',
    'aria-label': 'Sampled offline validation precision versus recall curves for candidate models'
  });

  // Grid & axes ticks (0.0 to 1.0 dimensionless proportions)
  [0.0, 0.2, 0.4, 0.6, 0.8, 1.0].forEach(val => {
    const y = yPos(val);
    svg.appendChild(svgEl('line', {
      x1: pad.left, y1: y, x2: pad.left + plotW, y2: y,
      stroke: 'var(--chart-grid)', 'stroke-width': 1
    }));
    svg.appendChild(svgEl('text', {
      x: pad.left - 12, y: y + 4, 'text-anchor': 'end',
      fill: 'var(--chart-label)', 'font-size': 14
    }, val.toFixed(1)));

    const x = xPos(val);
    svg.appendChild(svgEl('line', {
      x1: x, y1: pad.top, x2: x, y2: pad.top + plotH,
      stroke: 'var(--chart-grid)', 'stroke-width': 1
    }));
    svg.appendChild(svgEl('text', {
      x, y: pad.top + plotH + 20, 'text-anchor': 'middle',
      fill: 'var(--chart-label)', 'font-size': 14
    }, val.toFixed(1)));
  });

  svg.appendChild(svgEl('line', { x1: pad.left, y1: pad.top, x2: pad.left, y2: pad.top + plotH, stroke: 'var(--chart-axis)', 'stroke-width': 1.4 }));
  svg.appendChild(svgEl('line', { x1: pad.left, y1: pad.top + plotH, x2: pad.left + plotW, y2: pad.top + plotH, stroke: 'var(--chart-axis)', 'stroke-width': 1.4 }));

  svg.appendChild(svgEl('text', {
    x: 18, y: pad.top + plotH / 2,
    transform: `rotate(-90 18 ${pad.top + plotH / 2})`,
    'text-anchor': 'middle', fill: 'var(--chart-label)', 'font-size': 14, 'font-weight': 600
  }, 'Precision (proportion)'));

  svg.appendChild(svgEl('text', {
    x: pad.left + plotW / 2, y: H - 10,
    'text-anchor': 'middle', fill: 'var(--chart-label)', 'font-size': 14, 'font-weight': 600
  }, 'Recall (proportion)'));

  const hoverCandidates = [];
  let costMinDisplayed = false;

  validModels.forEach(m => {
    const modelIdx = models.indexOf(m);
    const safeIdx = modelIdx >= 0 ? modelIdx : 0;
    const color = showAll ? MODEL_COLORS[safeIdx % MODEL_COLORS.length] : 'var(--chart-accent)';
    const dashArray = showAll ? SERIES_DASHES[safeIdx % SERIES_DASHES.length] : '';
    const shape = showAll ? SERIES_SHAPES[safeIdx % SERIES_SHAPES.length] : 'circle';
    const extra = summaryByModel && summaryByModel.get(m.model);
    const minThr = (extra && extra.threshold != null)
      ? Number(extra.threshold)
      : (m.minimum && m.minimum.threshold != null ? Number(m.minimum.threshold) : null);

    if (legend) {
      addLegendItem(legend, color, `${m.model} (${m.points.length} threshold samples)`, {
        kind: 'line',
        dashArray,
        shape,
        active: !showAll
      });
    }

    // Plot strictly the CSV sample points in threshold order (no synthetic (0,1) endpoint)
    const polyPts = m.points.map(p => `${xPos(p.recall).toFixed(1)},${yPos(p.precision).toFixed(1)}`).join(' ');
    svg.appendChild(svgEl('polyline', {
      points: polyPts,
      fill: 'none',
      stroke: color,
      'stroke-width': showAll ? 2.8 : 3.4,
      ...(dashArray ? { 'stroke-dasharray': dashArray } : {})
    }));

    // Key-threshold markers only (deciles + endpoints) to keep dense curves crisp and uncluttered
    m.points.forEach((p, idx) => {
      hoverCandidates.push({ m, p, color, px: xPos(p.recall), py: yPos(p.precision) });
      if (!isKeyThresholdPoint(p.threshold, idx, m.points.length)) return;
      const dot = renderMarkerShape(shape, xPos(p.recall), yPos(p.precision), showAll ? 3.8 : 4.5, color, '#FFFFFF', 1.8);
      dot.appendChild(svgEl('title', {}, `${m.model} | threshold ${Number(p.threshold).toFixed(2)}: Recall ${Number(p.recall).toFixed(4)}, Precision ${Number(p.precision).toFixed(4)} (offline validation)`));
      svg.appendChild(dot);
    });

    // Highlight the cost-minimizing threshold operating point on single-model view
    if (!showAll && minThr != null) {
      let minPt = m.points[0];
      let bestDiff = Infinity;
      m.points.forEach(p => {
        const diff = Math.abs(Number(p.threshold) - minThr);
        if (diff < bestDiff) { bestDiff = diff; minPt = p; }
      });
      if (minPt) {
        costMinDisplayed = true;
        const mx = xPos(minPt.recall);
        const my = yPos(minPt.precision);
        const minMarker = renderMarkerShape('diamond', mx, my, 7.5, '#977A4E', '#FFFFFF', 2.5);
        minMarker.appendChild(svgEl('title', {}, `${m.model} cost-minimizing threshold (${minThr.toFixed(2)}): Recall ${(Number(minPt.recall) * 100).toFixed(1)}%, Precision ${(Number(minPt.precision) * 100).toFixed(1)}%`));
        svg.appendChild(minMarker);

        const tagText = `Cost-min thr: ${minThr.toFixed(2)}`;
        const tagW = Math.max(124, tagText.length * 7.4 + 18);
        const tagH = 25;
        const onRight = mx <= pad.left + plotW * 0.72;
        const boxX = onRight ? Math.min(pad.left + plotW - tagW - 4, mx + 12) : Math.max(pad.left + 4, mx - tagW - 12);
        const boxY = my < pad.top + 38 ? my + 12 : Math.max(pad.top + 6, my - 30);

        svg.appendChild(svgEl('rect', {
          x: boxX.toFixed(1), y: boxY.toFixed(1), width: tagW, height: tagH, rx: 5,
          fill: '#FFFFFF', 'fill-opacity': 0.95, stroke: '#977A4E', 'stroke-width': 1.4
        }));
        svg.appendChild(svgEl('text', {
          x: (boxX + tagW / 2).toFixed(1), y: (boxY + 16.5).toFixed(1),
          'text-anchor': 'middle', fill: '#8C5C35', 'font-size': 13, 'font-weight': 700
        }, tagText));
      }
    }
  });

  if (!showAll && costMinDisplayed && legend) {
    addLegendItem(legend, '#977A4E', 'Cost-minimizing operating threshold (offline primary scenario)', { kind: 'line', shape: 'diamond' });
  }

  attachHoverCrosshair(svg, {
    W, H, pad, plotW, plotH,
    resolveAt: (svgX, svgY) => {
      if (!hoverCandidates.length) return null;
      let best = null;
      let bestDist = Infinity;
      hoverCandidates.forEach(c => {
        const dx = c.px - svgX;
        const dy = c.py - svgY;
        const d2 = dx * dx + dy * dy;
        if (d2 < bestDist) { bestDist = d2; best = c; }
      });
      if (!best) return null;
      return {
        x: best.px,
        y: best.py,
        color: best.color,
        title: `${best.m.model} · Threshold ${Number(best.p.threshold).toFixed(2)}`,
        lines: [
          `Recall: ${(Number(best.p.recall) * 100).toFixed(1)}% (${Number(best.p.recall).toFixed(4)})`,
          `Precision: ${(Number(best.p.precision) * 100).toFixed(1)}% (${Number(best.p.precision).toFixed(4)})`,
        ],
        scope: 'Offline validation benchmark — not live data'
      };
    }
  });

  container.replaceChildren(svg);

  if (summaryBox) {
    const summaryParts = validModels.map(m => {
      const first = m.points[0];
      const last = m.points[m.points.length - 1];
      const extra = summaryByModel && summaryByModel.get(m.model);
      const apText = extra && extra.average_precision != null && Number.isFinite(Number(extra.average_precision))
        ? `, AP ${Number(extra.average_precision).toFixed(4)}`
        : '';
      return `${m.model}: ${m.points.length} samples (${Number(first.threshold).toFixed(2)} → ${Number(last.threshold).toFixed(2)}${apText})`;
    });
    summaryBox.textContent = `Offline sampled validation curves (no synthetic endpoints or interpolation): ${summaryParts.join('  |  ')}`;
  }

  return validModels;
}

function renderPrecisionRecallTable(activeModels) {
  const tbody = document.getElementById('prTable');
  const rows = [];
  activeModels.forEach(m => {
    m.points.forEach(p => {
      const tr = document.createElement('tr');
      tr.append(
        el('td', '', m.model),
        el('td', '', Number(p.threshold).toFixed(2)),
        el('td', '', Number(p.recall).toFixed(4)),
        el('td', '', Number(p.precision).toFixed(4))
      );
      rows.push(tr);
    });
  });
  tbody.replaceChildren(...rows);
}

// ── Offline Classifier Comparison (4 Classifier Families) ────────
function fmtMetric(val, digits = 4) {
  if (val == null || !Number.isFinite(Number(val))) return 'Unavailable';
  return Number(val).toFixed(digits);
}

function fmtPctMetric(val, digits = 1) {
  if (val == null || !Number.isFinite(Number(val))) return 'Unavailable';
  return `${(Number(val) * 100).toFixed(digits)}%`;
}

function renderDecisionSummaryForSelection(res, selectedIdx = 0) {
  const summaryList = Array.isArray(res && res.summary) ? res.summary : [];
  const item = summaryList[selectedIdx] || summaryList[0];
  if (!item) return;

  const ca = res.cost_assumptions || {};
  const primaryScenario = ca.primary_scenario || item.primary_scenario || 'LGD 40% / Profit 5%';
  const { hypText, apprText } = describeScenarioApproval(ca);
  const liveThrText = res.app_model_threshold != null
    ? Number(res.app_model_threshold).toFixed(2)
    : 'Unavailable';

  const subEl = document.getElementById('decisionSummarySubtitle');
  if (subEl) {
    subEl.textContent = `Offline primary scenario (${primaryScenario}) for ${item.classifier}: ${item.model}`;
  }

  const thrEl = document.getElementById('decThresholdVal');
  if (thrEl) {
    thrEl.textContent = item.threshold != null ? `${Number(item.threshold).toFixed(2)} (cost-min)` : 'Unavailable';
  }
  const thrExpEl = document.getElementById('decThresholdExplain');
  if (thrExpEl) {
    const thrStr = item.threshold != null ? Number(item.threshold).toFixed(2) : 'the cutoff';
    thrExpEl.textContent =
      `Scores at or above ${thrStr} are simulated as flagged/rejected; scores below ${thrStr} are approved. Live app predictions remain fixed at ${liveThrText}.`;
  }

  const costEl = document.getElementById('decTotalCostVal');
  if (costEl) {
    costEl.textContent = item.total_cost != null ? fmtUnitsExact(item.total_cost) : 'Unavailable';
  }
  const costSplitEl = document.getElementById('decCostSplitExplain');
  if (costSplitEl) {
    costSplitEl.textContent =
      `FN (missed defaults): ${fmtUnitsExact(item.fn_cost)} + FP (false alarms): ${fmtUnitsExact(item.fp_cost)}.`;
  }

  const confEl = document.getElementById('decConfusionVal');
  if (confEl) {
    confEl.textContent =
      item.tp != null && item.fp != null && item.fn != null && item.tn != null
        ? `${Number(item.tp).toLocaleString('en-US')} / ${Number(item.fp).toLocaleString('en-US')} / ${Number(item.fn).toLocaleString('en-US')} / ${Number(item.tn).toLocaleString('en-US')}`
        : 'Unavailable';
  }
  const confExpEl = document.getElementById('decConfusionExplain');
  if (confExpEl && item.tp != null) {
    confExpEl.textContent =
      `Caught defaults (TP): ${Number(item.tp).toLocaleString('en-US')} | False alarms (FP): ${Number(item.fp).toLocaleString('en-US')} | Missed defaults (FN): ${Number(item.fn).toLocaleString('en-US')} | Cleared (TN): ${Number(item.tn).toLocaleString('en-US')}.`;
  }

  const statusEl = document.getElementById('decisionScenarioStatusBox');
  if (statusEl) {
    statusEl.replaceChildren();
    const strong = document.createElement('strong');
    strong.textContent = `Scenario disclosure (${primaryScenario}): `;
    statusEl.append(
      strong,
      document.createTextNode(
        `${hypText}; ${apprText}. Simulated costs are in ${ca.units || res.units || 'source-dataset units'} under assumed LGD 40% and profit margin 5%.`
      )
    );
  }
}

async function loadClassifierComparison() {
  const res = await apiFetch('/analytics/classifier-comparison');
  if (!res || res.error || !Array.isArray(res.summary) || !res.summary.length) {
    renderEmptyBox('ccPrChartContainer', '🎯', 'Offline classifier comparison precision–recall curves unavailable');
    renderEmptyBox('ccCostChartContainer', '📉', 'Offline classifier comparison threshold–cost curves unavailable');
    const summaryTbody = document.getElementById('ccSummaryTable');
    if (summaryTbody) {
      const tr = document.createElement('tr');
      const td = el('td', 'text-center text-muted', 'Offline classifier comparison data unavailable.');
      td.colSpan = 10;
      tr.appendChild(td);
      summaryTbody.replaceChildren(tr);
    }
    const scTbody = document.getElementById('ccAllScenariosTable');
    if (scTbody) {
      const tr = document.createElement('tr');
      const td = el('td', 'text-center text-muted', 'Offline scenario comparison data unavailable.');
      td.colSpan = 9;
      tr.appendChild(td);
      scTbody.replaceChildren(tr);
    }
    return;
  }

  const appThreshold = res.app_model_threshold;
  renderLiveThresholdLabel(appThreshold);
  renderClassifierComparisonContext(res);
  renderClassifierSummaryTable(res.summary, res.classifier_families || []);

  const summaryByModel = new Map();
  res.summary.forEach(item => summaryByModel.set(item.model, item));

  const models = Array.isArray(res.models) ? res.models : [];
  const mainSel = document.getElementById('ccModelSelect');
  const prSel = document.getElementById('ccPrModelSelect');
  const costSel = document.getElementById('ccCostModelSelect');
  const ca = res.cost_assumptions || {};
  const primaryScenario = ca.primary_scenario || 'LGD 40% / Profit 5%';
  const { hypText, apprText } = describeScenarioApproval(ca);

  const costSub = document.getElementById('ccCostSubtitle');
  if (costSub) {
    costSub.textContent = `${primaryScenario} — ${hypText} (${apprText}; ${res.units || 'source-dataset units'})`;
  }

  const populateSingleModelOptions = (selEl, labelFn) => {
    if (!selEl) return;
    const opts = models.map((m, idx) => {
      const opt = document.createElement('option');
      opt.value = String(idx);
      opt.textContent = labelFn(m);
      return opt;
    });
    selEl.replaceChildren(...opts);
    if (models.length) selEl.value = '0';
  };

  populateSingleModelOptions(mainSel, m => `${m.classifier}: ${m.model}`);
  populateSingleModelOptions(prSel, m => `${m.classifier}: ${m.model} (${m.sample_count} samples)`);
  populateSingleModelOptions(costSel, m => `${m.classifier}: ${m.model} (with FN/FP breakdown)`);

  const renderPrForIndex = (val) => renderPrecisionRecallViewInto({
    models,
    selection: val,
    containerId: 'ccPrChartContainer',
    legendId: 'ccPrLegend',
    summaryId: 'ccPrSummaryBox',
    summaryByModel,
  });

  const renderCostForIndex = (val) => renderThresholdViewInto({
    models,
    appThreshold,
    selection: val,
    containerId: 'ccCostChartContainer',
    legendId: 'ccCostLegend',
    summaryId: 'ccCostSummaryBox',
    scenarioLabel: `${primaryScenario}, ${hypText}`,
  });

  const updateSelectedPill = (val) => {
    const pill = document.getElementById('ccSelectedModelPill');
    const idx = parseInt(val, 10);
    const chosen = models[idx] || models[0];
    if (pill && chosen) {
      pill.textContent = `Active: ${chosen.classifier}: ${chosen.model}`;
    }
  };

  const applySelectionEverywhere = (val) => {
    if (mainSel) mainSel.value = val;
    if (prSel) prSel.value = val;
    if (costSel) costSel.value = val;
    updateSelectedPill(val);
    renderPrForIndex(val);
    renderCostForIndex(val);
    renderDecisionSummaryForSelection(res, parseInt(val, 10) || 0);
  };

  if (mainSel) {
    bindSelectChangeOnce(mainSel, 'ccModelSelect', () => applySelectionEverywhere(mainSel.value));
  }
  if (prSel) {
    bindSelectChangeOnce(prSel, 'ccPrModelSelect', () => {
      renderPrForIndex(prSel.value);
      if (mainSel) mainSel.value = prSel.value;
      updateSelectedPill(prSel.value);
      renderDecisionSummaryForSelection(res, parseInt(prSel.value, 10) || 0);
    });
  }
  if (costSel) {
    bindSelectChangeOnce(costSel, 'ccCostModelSelect', () => {
      renderCostForIndex(costSel.value);
      if (mainSel) mainSel.value = costSel.value;
      updateSelectedPill(costSel.value);
      renderDecisionSummaryForSelection(res, parseInt(costSel.value, 10) || 0);
    });
  }

  applySelectionEverywhere('0');

  const scenarios = Array.isArray(res.scenarios) ? res.scenarios : [];
  const scenarioResults = Array.isArray(res.scenario_results) ? res.scenario_results : [];
  const scSel = document.getElementById('ccScenarioSelect');
  if (scSel) {
    const scOpts = [];
    const allSc = document.createElement('option');
    allSc.value = 'all';
    allSc.textContent = `All saved scenarios (${scenarios.length})`;
    scOpts.push(allSc);
    scenarios.forEach(sc => {
      const opt = document.createElement('option');
      opt.value = sc.scenario;
      opt.textContent = sc.scenario === primaryScenario
        ? `${sc.scenario} (Primary — ${hypText}, ${apprText})`
        : `${sc.scenario} (Other — ${hypText}, ${apprText})`;
      scOpts.push(opt);
    });
    scSel.replaceChildren(...scOpts);
    scSel.value = scenarios.some(sc => sc.scenario === primaryScenario) ? primaryScenario : 'all';
    bindSelectChangeOnce(scSel, 'ccScenarioSelect', () => renderComparisonScenariosTable(scenarioResults, primaryScenario, scSel.value, ca));
    renderComparisonScenariosTable(scenarioResults, primaryScenario, scSel.value, ca);
  } else {
    renderComparisonScenariosTable(scenarioResults, primaryScenario, 'all', ca);
  }
}

function renderClassifierComparisonContext(res) {
  const ds = res.dataset || {};
  const ca = res.cost_assumptions || {};
  const { hypText, apprText } = describeScenarioApproval(ca);
  const thresholdLabel = res.app_model_threshold != null
    ? Number(res.app_model_threshold).toFixed(2)
    : 'Unavailable';

  const sub = document.getElementById('ccSectionSubtitle');
  if (sub) {
    const valCount = ds.validation_rows != null ? Number(ds.validation_rows).toLocaleString('en-US') : 'Unavailable';
    sub.textContent =
      `Offline evaluation-only candidates on ${ds.source_file || 'saved dataset'} ` +
      `(${valCount} validation rows) — separate from live predictions`;
  }

  const banner = document.getElementById('ccContextBanner');
  if (!banner) return;

  const liveLine = document.createElement('div');
  liveLine.style.marginBottom = '6px';
  const liveStrong = document.createElement('strong');
  liveStrong.textContent = 'Offline comparison candidates only (not used for live predictions): ';
  liveLine.append(
    liveStrong,
    document.createTextNode(
      `Temporary candidates evaluated offline on saved validation splits. The frozen live LightGBM model continues to serve live predictions at its fixed threshold of ${thresholdLabel}.`
    )
  );

  const dsLine = document.createElement('div');
  dsLine.style.marginBottom = '6px';
  const dsStrong = document.createElement('strong');
  dsStrong.textContent = 'Evaluation dataset, split & positive class: ';
  const trainRowsText = ds.train_rows != null ? Number(ds.train_rows).toLocaleString('en-US') : 'Unavailable';
  const valRowsText = ds.validation_rows != null ? Number(ds.validation_rows).toLocaleString('en-US') : 'Unavailable';
  const valPosText = ds.validation_positive_count != null ? Number(ds.validation_positive_count).toLocaleString('en-US') : 'Unavailable';
  const valRateText = ds.validation_positive_rate != null ? `${(Number(ds.validation_positive_rate) * 100).toFixed(2)}%` : 'Unavailable';
  dsLine.append(
    dsStrong,
    document.createTextNode(
      `${ds.source_file || 'Unavailable'} | Train: ${trainRowsText} rows; Validation: ${valRowsText} rows ` +
      `(random_state=${ds.random_seed != null ? ds.random_seed : 'Unavailable'}; 20% held-aside discarded). ` +
      `Positive class: ${ds.positive_class_definition || 'Unavailable'} ` +
      `(${valPosText} positives in validation, ${valRateText}).`
    )
  );

  const costLine = document.createElement('div');
  const costStrong = document.createElement('strong');
  costStrong.textContent = `Primary scenario (${ca.primary_scenario || 'Primary'}): `;
  costLine.append(
    costStrong,
    document.createTextNode(
      `${hypText}; ${apprText}. Simulated costs use ${ca.units || res.units || 'source-dataset units'}.`
    )
  );

  banner.replaceChildren(liveLine, dsLine, costLine);
}

function renderClassifierSummaryTable(summary, families) {
  const familyNote = document.getElementById('ccFamilySummaryNote');
  if (familyNote) {
    const familyList = families.length ? families.join(', ') : 'Unavailable';
    familyNote.textContent =
      `Classifier families compared (${families.length}): ${familyList}. ` +
      'Both Random Forest variants (balanced_subsample and no class weighting) are displayed as distinct configurations within the single Random Forest classifier family.';
  }

  const tbody = document.getElementById('ccSummaryTable');
  if (!tbody) return;
  const rows = summary.map(item => {
    const tr = document.createElement('tr');
    const configCell = document.createElement('td');
    const modelStrong = document.createElement('div');
    modelStrong.className = 'font-bold';
    modelStrong.textContent = item.model || 'Unavailable';
    const variantSmall = document.createElement('div');
    variantSmall.className = 'text-xs text-muted';
    variantSmall.textContent = item.variant || 'Variant details unavailable';
    configCell.append(modelStrong, variantSmall);

    tr.append(
      el('td', 'font-bold', item.classifier || 'Unavailable'),
      configCell,
      el('td', '', fmtMetric(item.roc_auc, 4)),
      el('td', '', fmtMetric(item.average_precision, 4)),
      el('td', '', item.threshold != null ? Number(item.threshold).toFixed(2) : 'Unavailable'),
      el('td', 'font-bold', item.total_cost != null ? fmtUnitsExact(item.total_cost) : 'Unavailable'),
      el('td', '', fmtPctMetric(item.recall, 1)),
      el('td', '', fmtPctMetric(item.precision, 1)),
      el('td', '', fmtPctMetric(item.f1_score, 1)),
      el('td', '', fmtPctMetric(item.accuracy, 1))
    );
    return tr;
  });
  tbody.replaceChildren(...rows);
}

function renderComparisonScenariosTable(results, primaryScenario, selectedScenario, costAssumptions) {
  const tbody = document.getElementById('ccAllScenariosTable');
  if (!tbody) return;
  const { hypText, apprText } = describeScenarioApproval(costAssumptions);
  const filtered = selectedScenario === 'all'
    ? results
    : results.filter(r => r.scenario === selectedScenario);

  if (!filtered.length) {
    const tr = document.createElement('tr');
    const td = el('td', 'text-center text-muted', 'No saved scenario results available for this selection.');
    td.colSpan = 9;
    tr.appendChild(td);
    tbody.replaceChildren(tr);
    return;
  }

  const rows = filtered.map(r => {
    const isPrimary = r.scenario === primaryScenario;
    const scenarioLabel = isPrimary
      ? `${r.scenario} (Primary — ${hypText}; ${apprText})`
      : `${r.scenario} (Non-primary — ${hypText}; ${apprText})`;
    const tr = document.createElement('tr');
    tr.append(
      el('td', '', scenarioLabel),
      el('td', 'font-bold', r.classifier || 'Unavailable'),
      el('td', '', r.model || 'Unavailable'),
      el('td', '', r.threshold != null ? Number(r.threshold).toFixed(2) : 'Unavailable'),
      el('td', 'font-bold', r.total_cost != null ? fmtUnitsExact(r.total_cost) : 'Unavailable'),
      el('td', '', r.fn_cost != null ? fmtUnitsExact(r.fn_cost) : 'Unavailable'),
      el('td', '', r.fp_cost != null ? fmtUnitsExact(r.fp_cost) : 'Unavailable'),
      el('td', '', fmtPctMetric(r.recall, 1)),
      el('td', '', fmtPctMetric(r.precision, 1))
    );
    return tr;
  });
  tbody.replaceChildren(...rows);
}

// ── Offline Subgroup Diagnostics (Exploratory, Non-Certification) ─
async function loadSubgroupDiagnostics() {
  const res = await apiFetch('/analytics/subgroup-diagnostics');
  const tbody = document.getElementById('sgMetricsTable');
  const banner = document.getElementById('sgContextBanner');
  const limBox = document.getElementById('sgLimitationsBox');

  if (!res || res.error || !Array.isArray(res.models) || !res.models.length) {
    if (banner) banner.textContent = 'Offline subgroup diagnostics unavailable.';
    if (limBox) limBox.textContent = 'Methodological limitations unavailable.';
    if (tbody) {
      const tr = document.createElement('tr');
      const td = el('td', 'text-center text-muted', 'Offline subgroup diagnostics unavailable.');
      td.colSpan = 11;
      tr.appendChild(td);
      tbody.replaceChildren(tr);
    }
    return;
  }

  renderLiveThresholdLabel(res.app_model_threshold);
  renderSubgroupDiagnosticsContext(res);

  const models = res.models;
  const sel = document.getElementById('sgModelSelect');
  if (sel) {
    const opts = [];
    const allOpt = document.createElement('option');
    allOpt.value = 'all';
    allOpt.textContent = `All ${models.length} offline configurations`;
    opts.push(allOpt);
    models.forEach((m, idx) => {
      const opt = document.createElement('option');
      opt.value = String(idx);
      const thrText = m.threshold != null ? Number(m.threshold).toFixed(2) : 'Unavailable';
      opt.textContent = `${m.classifier}: ${m.model} (threshold ${thrText})`;
      opts.push(opt);
    });
    sel.replaceChildren(...opts);
    bindSelectChangeOnce(sel, 'sgModelSelect', () => renderSubgroupMetricsTable(models, sel.value));
    renderSubgroupMetricsTable(models, 'all');
  } else {
    renderSubgroupMetricsTable(models, 'all');
  }
}

function renderSubgroupDiagnosticsContext(res) {
  const ds = res.dataset || {};
  const sg = res.subgroup || {};
  const sc = res.primary_cost_scenario || {};
  const { hypText, apprText } = describeScenarioApproval(sc);
  const groupField = sg.field || 'CODE_GENDER';
  const minSupport = sg.minimum_group_support != null ? sg.minimum_group_support : 100;
  const thresholdLabel = res.app_model_threshold != null
    ? Number(res.app_model_threshold).toFixed(2)
    : 'Unavailable';

  const sub = document.getElementById('sgSectionSubtitle');
  if (sub) {
    const valCount = ds.validation_rows != null ? Number(ds.validation_rows).toLocaleString('en-US') : 'Unavailable';
    sub.textContent =
      `Offline evaluation candidates grouped by ${groupField} on ${ds.source_file || 'saved dataset'} ` +
      `(${valCount} validation rows) — exploratory only, not the frozen live LightGBM model`;
  }

  const banner = document.getElementById('sgContextBanner');
  if (banner) {
    const p1 = document.createElement('div');
    p1.style.marginBottom = '6px';
    const s1 = document.createElement('strong');
    s1.textContent = `Grouping field (${groupField}) & live model distinction: `;
    p1.append(
      s1,
      document.createTextNode(
        `These aggregate subgroup diagnostics describe the offline comparison candidates only, not the frozen live LightGBM model (which serves live predictions at fixed threshold ${thresholdLabel}). Live application records and prediction requests do not collect protected attributes from this workflow.`
      )
    );

    const p2 = document.createElement('div');
    p2.style.marginBottom = '6px';
    const s2 = document.createElement('strong');
    s2.textContent = 'Exploratory scope (not an independent fairness certification): ';
    const trainRowsText = ds.train_rows != null ? Number(ds.train_rows).toLocaleString('en-US') : 'Unavailable';
    const valRowsText = ds.validation_rows != null ? Number(ds.validation_rows).toLocaleString('en-US') : 'Unavailable';
    p2.append(
      s2,
      document.createTextNode(
        `Evaluated on ${ds.source_file || 'Unavailable'} (train: ${trainRowsText} rows; validation: ${valRowsText} rows; random_state=${ds.random_seed != null ? ds.random_seed : 'Unavailable'}; ${ds.positive_class_definition || 'TARGET == 1'}). ` +
        `Each candidate's operating threshold was selected using this same validation split under ${sc.scenario || 'the primary cost scenario'} (${hypText}; ${apprText}). ` +
        `Therefore these metrics are exploratory diagnostics only, not an independent fairness certification, and make no pass/fail claim or individual decision recommendation.`
      )
    );

    const p3 = document.createElement('div');
    const s3 = document.createElement('strong');
    s3.textContent = 'Small-group suppression rule: ';
    const suppressedList = Array.isArray(sg.suppressed_groups) && sg.suppressed_groups.length
      ? sg.suppressed_groups.map(item => item.group).filter(Boolean).join(', ')
      : 'None';
    p3.append(
      s3,
      document.createTextNode(
        `Any ${groupField} group with fewer than ${minSupport} validation cases (${suppressedList}) has its exact count, outcome counts, confusion counts, and rates suppressed for insufficient support.`
      )
    );

    banner.replaceChildren(p1, p2, p3);
  }

  const limBox = document.getElementById('sgLimitationsBox');
  if (limBox) {
    const items = Array.isArray(res.limitations) && res.limitations.length
      ? res.limitations
      : ['Exploratory offline diagnostic only; thresholds were chosen on the same validation split.'];
    const heading = document.createElement('strong');
    heading.textContent = 'Limitations & interpretation notes:';
    const ul = document.createElement('ul');
    ul.style.cssText = 'margin:6px 0 0 0;padding-left:18px;display:flex;flex-direction:column;gap:4px;';
    items.forEach(text => {
      const li = document.createElement('li');
      li.textContent = String(text);
      ul.appendChild(li);
    });
    limBox.replaceChildren(heading, ul);
  }
}

function renderSubgroupMetricsTable(models, selection) {
  renderSubgroupTableInto({
    tbodyId: 'sgMetricsTable',
    models,
    selection,
    casesKey: 'validation_cases',
    thresholdLabelPrefix: 'Threshold',
    emptyMsg: 'No subgroup diagnostic rows available.',
    suppressedSupportText: 'Suppressed (insufficient support: fewer than 100 cases)',
  });
}

function renderSubgroupTableInto({
  tbodyId,
  models,
  selection,
  casesKey,
  thresholdLabelPrefix,
  emptyMsg,
  suppressedSupportText,
}) {
  const tbody = document.getElementById(tbodyId);
  if (!tbody) return;

  const activeModels = selection === 'all'
    ? models
    : [models[parseInt(selection, 10)]].filter(Boolean);

  const rows = [];
  activeModels.forEach(m => {
    const thrLabel = m.threshold != null ? Number(m.threshold).toFixed(2) : 'Unavailable';
    const groups = Array.isArray(m.groups) ? m.groups : [];
    groups.forEach(g => {
      const groupCases = g[casesKey];
      const isSuppressed = g.suppressed === true || groupCases == null;
      const tr = document.createElement('tr');

      const configCell = document.createElement('td');
      const modelDiv = document.createElement('div');
      modelDiv.className = 'font-bold';
      modelDiv.textContent = m.model || 'Unavailable';
      const metaDiv = document.createElement('div');
      metaDiv.className = 'text-xs text-muted';
      metaDiv.textContent = `${thresholdLabelPrefix} ${thrLabel} (${m.primary_scenario || 'Primary scenario'})` +
        (m.variant ? ` — ${m.variant}` : '');
      configCell.append(modelDiv, metaDiv);

      if (isSuppressed) {
        tr.append(
          el('td', 'font-bold', m.classifier || 'Unavailable'),
          configCell,
          el('td', 'font-bold', g.subgroup_value || 'Unavailable'),
          el('td', 'text-muted', suppressedSupportText || g.support_status || 'Suppressed (insufficient support: fewer than 100 cases)'),
          el('td', 'text-muted', 'Suppressed'),
          el('td', 'text-muted', 'Suppressed'),
          el('td', 'text-muted', 'Suppressed'),
          el('td', 'text-muted', 'Suppressed'),
          el('td', 'text-muted', 'Suppressed'),
          el('td', 'text-muted', 'Suppressed'),
          el('td', 'text-muted', 'Suppressed')
        );
      } else {
        const supportText = `${Number(groupCases).toLocaleString('en-US')} cases (${Number(g.positive_outcomes).toLocaleString('en-US')} pos)`;
        const confusionText =
          `${Number(g.tp).toLocaleString('en-US')} / ` +
          `${Number(g.fp).toLocaleString('en-US')} / ` +
          `${Number(g.fn).toLocaleString('en-US')} / ` +
          `${Number(g.tn).toLocaleString('en-US')}`;
        tr.append(
          el('td', 'font-bold', m.classifier || 'Unavailable'),
          configCell,
          el('td', 'font-bold', g.subgroup_value || 'Unavailable'),
          el('td', '', supportText),
          el('td', '', fmtPctMetric(g.positive_outcome_rate, 2)),
          el('td', '', fmtPctMetric(g.positive_prediction_rate, 1)),
          el('td', '', fmtPctMetric(g.recall, 1)),
          el('td', '', fmtPctMetric(g.false_negative_rate, 1)),
          el('td', '', fmtPctMetric(g.false_positive_rate, 1)),
          el('td', '', fmtPctMetric(g.precision, 1)),
          el('td', '', confusionText)
        );
      }
      rows.push(tr);
    });
  });

  if (!rows.length) {
    const tr = document.createElement('tr');
    const td = el('td', 'text-center text-muted', emptyMsg);
    td.colSpan = 11;
    tr.appendChild(td);
    tbody.replaceChildren(tr);
    return;
  }
  tbody.replaceChildren(...rows);
}

// ── Held-Out Evaluation (Independent 20% Split) ─────────────────
async function loadHoldoutEvaluation() {
  const res = await apiFetch('/analytics/classifier-comparison-holdout');
  const banner = document.getElementById('hoContextBanner');
  const sumTbody = document.getElementById('hoSummaryTable');
  const sgTbody = document.getElementById('hoSubgroupTable');

  if (!res || res.error || !Array.isArray(res.summary) || !res.summary.length) {
    if (banner) banner.textContent = 'Held-out evaluation data unavailable.';
    if (sumTbody) {
      const tr = document.createElement('tr');
      const td = el('td', 'text-center text-muted', 'Held-out evaluation data unavailable.');
      td.colSpan = 11;
      tr.appendChild(td);
      sumTbody.replaceChildren(tr);
    }
    if (sgTbody) {
      const tr = document.createElement('tr');
      const td = el('td', 'text-center text-muted', 'Held-out subgroup data unavailable.');
      td.colSpan = 11;
      tr.appendChild(td);
      sgTbody.replaceChildren(tr);
    }
    return;
  }

  renderLiveThresholdLabel(res.app_model_threshold);
  renderHoldoutContext(res);
  renderHoldoutSummaryTable(res.summary, res.classifier_families || []);

  const models = Array.isArray(res.models) ? res.models : [];
  const sel = document.getElementById('hoSubgroupModelSelect');
  if (sel) {
    const opts = [];
    const allOpt = document.createElement('option');
    allOpt.value = 'all';
    allOpt.textContent = `All ${models.length} offline configurations`;
    opts.push(allOpt);
    models.forEach((m, idx) => {
      const opt = document.createElement('option');
      opt.value = String(idx);
      const thrText = m.threshold != null ? Number(m.threshold).toFixed(2) : 'Unavailable';
      opt.textContent = `${m.classifier}: ${m.model} (val. threshold ${thrText})`;
      opts.push(opt);
    });
    sel.replaceChildren(...opts);
    bindSelectChangeOnce(sel, 'hoSubgroupModelSelect', () => renderSubgroupTableInto({
      tbodyId: 'hoSubgroupTable',
      models,
      selection: sel.value,
      casesKey: 'holdout_cases',
      thresholdLabelPrefix: 'Validation-selected threshold',
      emptyMsg: 'No held-out subgroup rows available.',
    }));
    renderSubgroupTableInto({
      tbodyId: 'hoSubgroupTable',
      models,
      selection: 'all',
      casesKey: 'holdout_cases',
      thresholdLabelPrefix: 'Validation-selected threshold',
      emptyMsg: 'No held-out subgroup rows available.',
    });
  } else {
    renderSubgroupTableInto({
      tbodyId: 'hoSubgroupTable',
      models,
      selection: 'all',
      casesKey: 'holdout_cases',
      thresholdLabelPrefix: 'Validation-selected threshold',
      emptyMsg: 'No held-out subgroup rows available.',
    });
  }
}

function renderHoldoutContext(res) {
  const ds = res.dataset || {};
  const sc = res.primary_cost_scenario || {};
  const sg = res.subgroup || {};
  const { hypText, apprText } = describeScenarioApproval(sc);
  const thresholdLabel = res.app_model_threshold != null
    ? Number(res.app_model_threshold).toFixed(2)
    : 'Unavailable';
  const hoRowsText = ds.holdout_rows != null ? Number(ds.holdout_rows).toLocaleString('en-US') : 'Unavailable';
  const posRateText = ds.positive_rate != null ? `${(Number(ds.positive_rate) * 100).toFixed(2)}%` : 'Unavailable';

  const sub = document.getElementById('hoSectionSubtitle');
  if (sub) {
    sub.textContent =
      `Independent 20% held-out split (${hoRowsText} rows from ${ds.source_file || 'saved dataset'}) — ` +
      'distinct from validation comparison above and not from the frozen live LightGBM model';
  }

  const banner = document.getElementById('hoContextBanner');
  if (!banner) return;

  const p1 = document.createElement('div');
  p1.style.marginBottom = '6px';
  const s1 = document.createElement('strong');
  s1.textContent = 'Validation-selected thresholds & live model distinction: ';
  p1.append(
    s1,
    document.createTextNode(
      `Thresholds were selected on the validation data before the held-out evaluation (held-out rows were never used to fit preprocessors, calibrators, or thresholds). These are offline comparison candidate results only, not results from the frozen live LightGBM model (which operates at fixed threshold ${thresholdLabel}).`
    )
  );

  const p2 = document.createElement('div');
  p2.style.marginBottom = '6px';
  const s2 = document.createElement('strong');
  s2.textContent = 'Held-out dataset, split & positive class: ';
  p2.append(
    s2,
    document.createTextNode(
      `${ds.source_file || 'Unavailable'} | Held-out split: ${hoRowsText} rows (random_state=${ds.random_seed != null ? ds.random_seed : 'Unavailable'}; positive rate ${posRateText}; ${ds.positive_class_definition || 'TARGET = 1'}).`
    )
  );

  const p3 = document.createElement('div');
  const s3 = document.createElement('strong');
  s3.textContent = `Primary scenario (${sc.scenario || 'Primary'}) & exploratory subgroup notice: `;
  const suppressedGroupsText = Array.isArray(sg.suppressed_groups) && sg.suppressed_groups.length
    ? sg.suppressed_groups.map(item => item.group).filter(Boolean).join(', ')
    : 'None';
  p3.append(
    s3,
    document.createTextNode(
      `${hypText}; ${apprText}. Simulated costs use ${sc.units || res.units || 'source-dataset units'}. ` +
      `${sg.field || 'CODE_GENDER'} subgroup metrics below are exploratory diagnostics rather than a fairness certification (groups below ${sg.minimum_group_support || 100} cases, including ${suppressedGroupsText}, are suppressed without exposing counts or metrics).`
    )
  );

  banner.replaceChildren(p1, p2, p3);
}

function renderHoldoutSummaryTable(summary, families) {
  const familyNote = document.getElementById('hoFamilySummaryNote');
  if (familyNote) {
    const familyList = families.length ? families.join(', ') : 'Unavailable';
    familyNote.textContent =
      `Held-out configurations across ${families.length} classifier families (${familyList}): ` +
      'both Random Forest variants are kept as distinct configurations and never merged.';
  }

  const tbody = document.getElementById('hoSummaryTable');
  if (!tbody) return;
  const rows = summary.map(item => {
    const tr = document.createElement('tr');
    const configCell = document.createElement('td');
    const modelStrong = document.createElement('div');
    modelStrong.className = 'font-bold';
    modelStrong.textContent = item.model || 'Unavailable';
    const variantSmall = document.createElement('div');
    variantSmall.className = 'text-xs text-muted';
    variantSmall.textContent = item.variant || 'Variant details unavailable';
    configCell.append(modelStrong, variantSmall);

    const confusionText = item.tp != null && item.fp != null && item.fn != null && item.tn != null
      ? `${Number(item.tp).toLocaleString('en-US')} / ${Number(item.fp).toLocaleString('en-US')} / ${Number(item.fn).toLocaleString('en-US')} / ${Number(item.tn).toLocaleString('en-US')}`
      : 'Unavailable';

    tr.append(
      el('td', 'font-bold', item.classifier || 'Unavailable'),
      configCell,
      el('td', '', item.threshold != null ? Number(item.threshold).toFixed(2) : 'Unavailable'),
      el('td', '', fmtMetric(item.roc_auc, 4)),
      el('td', '', fmtMetric(item.average_precision, 4)),
      el('td', '', fmtPctMetric(item.recall, 1)),
      el('td', '', fmtPctMetric(item.precision, 1)),
      el('td', '', fmtPctMetric(item.f1_score, 1)),
      el('td', '', fmtPctMetric(item.accuracy, 1)),
      el('td', '', confusionText),
      el('td', 'font-bold', item.total_cost != null ? fmtUnitsExact(item.total_cost) : 'Unavailable')
    );
    return tr;
  });
  tbody.replaceChildren(...rows);
}
