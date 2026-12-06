// ================================================================
// applications.js — Full CRUD: list, create, update, delete
// ================================================================

const PAGE_SIZE = 20;
let currentPage     = 1;
let currentSearch   = '';
let currentStatus   = '';
let pendingDeleteId = null;
let latestRequestId = 0;
let originalEditStatus = null;
const APPLICATION_DAYS_EMPLOYED_UNAVAILABLE = 365243;
function applicationDaysToYears(value) {
  if (value === null || value === undefined || value === '') return '';
  const days = Number(value);
  if (!Number.isFinite(days)) return '';
  return (Math.abs(days) / 365.25).toFixed(6).replace(/\.?0+$/, '');
}

function applicationYearsToDays(inputId, mustBePositive = false) {
  const raw = String(document.getElementById(inputId)?.value ?? '').trim();
  if (!raw) return null;
  const value = Number(raw);
  if (!Number.isFinite(value)) return NaN;
  // Keep accepting old day-based values if an older form script supplies them.
  if (value < 0) return value;
  if (mustBePositive && value <= 0) return NaN;
  return -Math.round(value * 365.25);
}

function syncApplicationEmploymentDate() {
  const checkbox = document.getElementById('f_not_employed');
  const dateInput = document.getElementById('f_days_employed');
  if (checkbox && dateInput) dateInput.disabled = checkbox.checked;
}

let _appsEventsBound = false;

function bindApplicationsEventsOnce() {
  if (_appsEventsBound) return;
  _appsEventsBound = true;

  // Search (debounced + immediate on Enter)
  let debounce;
  const searchInputEl = document.getElementById('searchInput');
  if (searchInputEl) {
    searchInputEl.addEventListener('input', e => {
      clearTimeout(debounce);
      debounce = setTimeout(() => { currentSearch = e.target.value.trim(); currentPage = 1; loadApplications(); }, 400);
    });
    searchInputEl.addEventListener('keydown', e => {
      if (e.key === 'Enter') {
        e.preventDefault();
        clearTimeout(debounce);
        currentSearch = e.target.value.trim();
        currentPage = 1;
        loadApplications();
      }
    });
  }

  // Status filter
  document.getElementById('statusFilter')?.addEventListener('change', e => {
    currentStatus = e.target.value;
    currentPage = 1;
    loadApplications();
  });

  document.getElementById('refreshBtn')?.addEventListener('click', () => loadApplications());

  // Add button
  document.getElementById('addAppBtn')?.addEventListener('click', () => openModal());

  // Modal close
  document.getElementById('closeModal')?.addEventListener('click', closeModal);
  document.getElementById('cancelModal')?.addEventListener('click', closeModal);
  document.getElementById('appModal')?.addEventListener('click', e => { if (e.target === e.currentTarget) closeModal(); });

  // Save & status reason sync
  document.getElementById('f_status')?.addEventListener('change', syncStatusReasonVisibility);
  document.getElementById('f_not_employed')?.addEventListener('change', syncApplicationEmploymentDate);
  syncApplicationEmploymentDate();
  document.getElementById('saveAppBtn')?.addEventListener('click', saveApp);

  // Confirm delete
  const overlayEl = document.getElementById('appConfirmOverlay') || document.getElementById('confirmOverlay');
  document.getElementById('appConfirmCancel')?.addEventListener('click', () => {
    if (overlayEl) overlayEl.classList.remove('open');
    pendingDeleteId = null;
  });
  document.getElementById('appConfirmOk')?.addEventListener('click', async () => {
    if (overlayEl) overlayEl.classList.remove('open');
    if (pendingDeleteId) await doDelete(pendingDeleteId);
  });
}

function initApplications() {
  bindApplicationsEventsOnce();
  loadApplications();
}

function renderAppsSpinner(tbody) {
  const tr = document.createElement('tr');
  const td = document.createElement('td');
  td.colSpan = 9;
  td.className = 'text-center';
  td.style.padding = '32px';
  const spinner = document.createElement('div');
  spinner.className = 'spinner';
  spinner.style.cssText = 'border-top-color:var(--navy);border-color:var(--border);margin:0 auto;';
  td.appendChild(spinner);
  tr.appendChild(td);
  tbody.replaceChildren(tr);
}

async function loadApplications() {
  const reqId = ++latestRequestId;
  const tbody = document.getElementById('appsTable');
  renderAppsSpinner(tbody);

  let url = `/applications?page=${currentPage}&limit=${PAGE_SIZE}`;
  if (currentStatus) url += `&status=${encodeURIComponent(currentStatus)}`;
  if (currentSearch) url += `&search=${encodeURIComponent(currentSearch)}`;

  const data = await apiFetch(url);
  if (reqId !== latestRequestId) return;

  if (!data || data.error) {
    const tr = document.createElement('tr');
    const td = document.createElement('td');
    td.colSpan = 9;
    td.className = 'text-center text-muted';
    td.style.padding = '24px';
    td.textContent = data?.error || 'Failed to load';
    tr.appendChild(td);
    tbody.replaceChildren(tr);
    document.getElementById('paginationInfo').textContent = 'Error loading results';
    document.getElementById('paginationControls').replaceChildren();
    return;
  }

  const apps = Array.isArray(data.items) ? data.items : [];
  const total = Number(data.total ?? apps.length);
  const page = Number(data.page ?? currentPage);
  const pageSize = Number(data.page_size ?? PAGE_SIZE);
  const totalPages = Math.max(1, Math.ceil(total / pageSize));

  if (page > 1 && apps.length === 0 && total > 0) {
    currentPage = totalPages;
    await loadApplications();
    return;
  }

  if (!apps.length) {
    const tr = document.createElement('tr');
    const td = document.createElement('td');
    td.colSpan = 9;
    td.className = 'text-center';
    td.style.padding = '32px';
    const empty = el('div', 'empty-state');
    empty.appendChild(el('h3', '', 'No applications found'));
    empty.appendChild(el('p', 'text-muted text-sm', 'Try adjusting your filters or add a new application'));
    td.appendChild(empty);
    tr.appendChild(td);
    tbody.replaceChildren(tr);
    document.getElementById('paginationInfo').textContent = '0 results';
    document.getElementById('paginationControls').replaceChildren();
    return;
  }

  const user = getUser();
  const canEdit = user && (user.role === 'admin' || user.role === 'analyst');
  const allowedStatuses = ['pending', 'approved', 'rejected', 'review'];

  const rows = apps.map(a => {
    const tr = document.createElement('tr');

    const tdRef = document.createElement('td');
    tdRef.appendChild(el('strong', '', a.customer_ref || ''));

    const tdCredit = el('td', '', fmtCurrency(a.amt_credit));
    const tdIncome = el('td', '', fmtCurrency(a.amt_income_total));
    const tdGender = el('td', '', a.code_gender || '—');
    const tdEdu    = el('td', '', a.education_type ? a.education_type.substring(0, 20) : '—');

    const tdStatus = document.createElement('td');
    const safeStatus = allowedStatuses.includes(a.status) ? a.status : 'pending';
    tdStatus.appendChild(el('span', `badge badge-${safeStatus}`, a.status || 'pending'));

    const tdProb = document.createElement('td');
    if (a.latest_prediction && a.latest_prediction.default_probability != null) {
      const lp = a.latest_prediction;
      const isRisk = lp.prediction === 1;
      const probBadge = el(
        'span',
        `badge ${isRisk ? 'badge-default-risk' : 'badge-safe'}`,
        `${(Number(lp.default_probability) * 100).toFixed(1)}%`
      );
      probBadge.title = lp.result_text || (isRisk ? 'Flagged for review' : 'Below threshold');
      tdProb.appendChild(probBadge);
    } else {
      tdProb.appendChild(el('span', 'text-sm text-muted', 'No prediction'));
    }

    const tdDate = el('td', 'text-sm text-muted', fmtDate(a.created_at));

    const tdActions = document.createElement('td');
    const btnGroup = document.createElement('div');
    btnGroup.className = 'application-actions';

    const viewBtn = el('button', 'btn btn-sm btn-outline', 'View');
    viewBtn.type = 'button';
    viewBtn.title = 'View application and prediction history';
    viewBtn.setAttribute('aria-label', `View application ${a.customer_ref}`);
    viewBtn.addEventListener('click', () => viewApp(a.id));
    btnGroup.appendChild(viewBtn);

    if (canEdit) {
      const editBtn = el('button', 'btn btn-sm btn-navy', 'Edit');
      editBtn.type = 'button';
      editBtn.title = 'Edit';
      editBtn.setAttribute('aria-label', `Edit application ${a.customer_ref}`);
      editBtn.addEventListener('click', () => openEditModal(a.id));

      const delBtn = el('button', 'btn btn-sm btn-danger', 'Archive');
      delBtn.type = 'button';
      delBtn.title = 'Archive application';
      delBtn.setAttribute('aria-label', `Archive application ${a.customer_ref}`);
      delBtn.addEventListener('click', () => confirmDelete(a.id, a.customer_ref));

      const predBtn = el('button', 'btn btn-sm btn-primary', 'Assess');
      predBtn.type = 'button';
      predBtn.title = 'Run risk assessment';
      predBtn.setAttribute('aria-label', `Run risk assessment for ${a.customer_ref}`);
      predBtn.addEventListener('click', () => predictForApp(a.id));

      btnGroup.append(editBtn, delBtn, predBtn);
    }

    tdActions.appendChild(btnGroup);
    tr.append(tdRef, tdCredit, tdIncome, tdGender, tdEdu, tdStatus, tdProb, tdDate, tdActions);
    return tr;
  });

  tbody.replaceChildren(...rows);
  const startIdx = (page - 1) * pageSize + 1;
  const endIdx = startIdx + apps.length - 1;
  document.getElementById('paginationInfo').textContent =
    `Showing ${startIdx}–${endIdx} of ${total} applications (page ${page} of ${totalPages})`;
  renderPagination(page, pageSize, total);
}

function renderPagination(page, pageSize, total) {
  const totalPages = Math.max(1, Math.ceil(total / pageSize));
  const ctrl = document.getElementById('paginationControls');
  const prevBtn = el('button', 'page-btn', '‹ Prev');
  prevBtn.type = 'button';
  prevBtn.disabled = page <= 1;
  prevBtn.addEventListener('click', () => changePage(page - 1, totalPages));

  const currBtn = el('button', 'page-btn active', `${page} / ${totalPages}`);
  currBtn.type = 'button';

  const nextBtn = el('button', 'page-btn', 'Next ›');
  nextBtn.type = 'button';
  nextBtn.disabled = page * pageSize >= total;
  nextBtn.addEventListener('click', () => changePage(page + 1, totalPages));

  ctrl.replaceChildren(prevBtn, currBtn, nextBtn);
}

function changePage(p, totalPages = Infinity) {
  if (p < 1 || p > totalPages) return;
  currentPage = p;
  loadApplications();
}

function syncStatusReasonVisibility() {
  const editId = document.getElementById('editId').value;
  const group = document.getElementById('statusReasonGroup');
  const reasonSelect = document.getElementById('f_status_reason');
  if (!group || !reasonSelect) return;
  const currentStatusVal = document.getElementById('f_status').value;
  const statusChanged = !!editId && originalEditStatus !== null && currentStatusVal !== originalEditStatus;
  group.classList.toggle('hidden', !statusChanged);
  reasonSelect.required = statusChanged;
  if (!statusChanged) {
    reasonSelect.value = '';
  }
}

// ── Open add modal ────────────────────────────────────────────────
function openModal() {
  document.getElementById('modalTitle').textContent = 'New Application';
  document.getElementById('editId').value = '';
  originalEditStatus = null;
  document.getElementById('appForm').reset();
  const notEmployed = document.getElementById('f_not_employed');
  if (notEmployed) notEmployed.checked = false;
  syncApplicationEmploymentDate();
  document.getElementById('f_customer_ref').disabled = false;
  document.getElementById('f_status_reason').value = '';
  syncStatusReasonVisibility();
  document.getElementById('modalAlert').classList.add('hidden');
  document.getElementById('appModal').classList.add('open');
}

// ── Open edit modal ───────────────────────────────────────────────
async function openEditModal(id) {
  document.getElementById('modalTitle').textContent = 'Edit Application';
  document.getElementById('editId').value = id;
  document.getElementById('modalAlert').classList.add('hidden');

  const data = await apiFetch(`/applications/${id}`);
  if (!data || data.error) { showToast('Failed to load application', 'error'); return; }

  originalEditStatus = data.status ?? 'pending';
  document.getElementById('f_customer_ref').value    = data.customer_ref ?? '';
  document.getElementById('f_customer_ref').disabled = true;
  document.getElementById('f_status').value          = originalEditStatus;
  document.getElementById('f_status_reason').value   = '';
  syncStatusReasonVisibility();
  document.getElementById('f_amt_credit').value      = data.amt_credit ?? '';
  document.getElementById('f_amt_annuity').value     = data.amt_annuity ?? '';
  document.getElementById('f_amt_income_total').value= data.amt_income_total ?? '';
  document.getElementById('f_cnt_fam_members').value = data.cnt_fam_members ?? '';
  document.getElementById('f_days_birth').value      = applicationDaysToYears(data.days_birth);
  const notEmployed = Number(data.days_employed) === APPLICATION_DAYS_EMPLOYED_UNAVAILABLE;
  const employmentStatus = document.getElementById('f_not_employed');
  if (employmentStatus) employmentStatus.checked = notEmployed;
  document.getElementById('f_days_employed').value   = notEmployed ? '' : applicationDaysToYears(data.days_employed);
  document.getElementById('f_days_id_publish').value = applicationDaysToYears(data.days_id_publish);
  syncApplicationEmploymentDate();
  document.getElementById('f_region_rating').value   = data.region_rating ?? '';
  document.getElementById('f_ext_source_2').value    = data.ext_source_2 ?? '';
  document.getElementById('f_ext_source_3').value    = data.ext_source_3 ?? '';
  document.getElementById('f_code_gender').value     = data.code_gender ?? '';
  document.getElementById('f_education_type').value  = data.education_type ?? '';

  document.getElementById('appModal').classList.add('open');
}

function closeModal() {
  document.getElementById('appModal').classList.remove('open');
}

function getFloat(id) {
  const v = String(document.getElementById(id).value ?? '').trim();
  if (v === '') return null;
  const n = Number(v);
  return Number.isFinite(n) ? n : NaN;
}
function getInt(id) {
  const v = String(document.getElementById(id).value ?? '').trim();
  if (v === '') return null;
  const n = Number(v);
  return Number.isFinite(n) ? n : NaN;
}
function getStr(id) { const v = document.getElementById(id).value; return v === '' ? null : v; }

// ── Save (create or update) ───────────────────────────────────────
async function saveApp() {
  const alertEl = document.getElementById('modalAlert');
  alertEl.classList.add('hidden');
  const btn = document.getElementById('saveAppBtn');
  btn.disabled = true;
  btn.textContent = 'Saving…';

  const editId   = document.getElementById('editId').value;
  const isEdit   = !!editId;

  const daysBirth = applicationYearsToDays('f_days_birth', true);
  const daysEmployed = document.getElementById('f_not_employed')?.checked
    ? APPLICATION_DAYS_EMPLOYED_UNAVAILABLE
    : applicationYearsToDays('f_days_employed');
  const daysIdPublished = applicationYearsToDays('f_days_id_publish');
  if ([daysBirth, daysEmployed, daysIdPublished].some(value => Number.isNaN(value))) {
    showAlert(alertEl, 'Enter ages and elapsed years as non-negative numbers. Age must be greater than zero.');
    btn.disabled = false;
    btn.textContent = 'Save Application';
    return;
  }

  const payload = {
    ext_source_2:     getFloat('f_ext_source_2'),
    ext_source_3:     getFloat('f_ext_source_3'),
    amt_credit:       getFloat('f_amt_credit'),
    amt_annuity:      getFloat('f_amt_annuity'),
    amt_income_total: getFloat('f_amt_income_total'),
    days_birth:       daysBirth,
    days_employed:    daysEmployed,
    days_id_publish:  daysIdPublished,
    region_rating:    getInt('f_region_rating'),
    cnt_fam_members:  getInt('f_cnt_fam_members'),
    code_gender:      getStr('f_code_gender'),
    education_type:   getStr('f_education_type'),
    status:           getStr('f_status')
  };

  if (!isEdit) {
    const ref = String(document.getElementById('f_customer_ref').value ?? '').trim();
    if (!ref) { showAlert(alertEl, 'Customer reference is required'); btn.disabled = false; btn.textContent = 'Save Application'; return; }
    if (ref.length > 50) { showAlert(alertEl, 'Customer reference cannot exceed 50 characters'); btn.disabled = false; btn.textContent = 'Save Application'; return; }
    payload.customer_ref = ref;
  } else if (originalEditStatus !== null && payload.status !== originalEditStatus) {
    const reason = getStr('f_status_reason');
    if (!reason) {
      showAlert(alertEl, 'Please select a reason code for changing the application status.');
      btn.disabled = false;
      btn.textContent = 'Save Application';
      return;
    }
    payload.status_reason = reason;
  }

  const res = isEdit
    ? await apiFetch(`/applications/${editId}`, { method: 'PUT',  body: JSON.stringify(payload) })
    : await apiFetch(`/applications`,           { method: 'POST', body: JSON.stringify(payload) });

  btn.disabled = false;
  btn.textContent = 'Save Application';

  if (res?.error) { showAlert(alertEl, res.error); return; }

  closeModal();
  showToast(isEdit ? 'Application updated' : 'Application created', 'success');
  loadApplications();
}

function showAlert(el, msg) {
  el.classList.remove('hidden');
  el.querySelector('span:last-child').textContent = msg;
}

// ── Delete flow ───────────────────────────────────────────────────
function confirmDelete(id, ref) {
  pendingDeleteId = id;
  const msgEl = document.getElementById('appConfirmMsg') || document.getElementById('confirmMsg');
  const overlayEl = document.getElementById('appConfirmOverlay') || document.getElementById('confirmOverlay');
  if (msgEl) msgEl.textContent = `Archive application "${ref}"? It will be removed from the active list and retained as an archived record.`;
  if (overlayEl) overlayEl.classList.add('open');
}

async function doDelete(id) {
  const res = await apiFetch(`/applications/${id}`, { method: 'DELETE' });
  if (res?.error) { showToast('Archive failed: ' + res.error, 'error'); return; }
  showToast('Application archived', 'success');
  pendingDeleteId = null;
  loadApplications();
}

function viewApp(id) {
  predictForApp(id);
}

function predictForApp(id) {
  if (typeof window !== 'undefined' && typeof window.spaNavigate === 'function') {
    window.spaNavigate('predict', { params: { app_id: String(id) } });
    return;
  }
  window.location.href = `predict.html?app_id=${id}`;
}
