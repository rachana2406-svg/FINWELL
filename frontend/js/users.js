// ================================================================
// users.js — Full CRUD for bank employees (admin only)
// ================================================================

let pendingToggleId = null;
let allUsers = [];

let _usersEventsBound = false;

function bindUsersEventsOnce() {
  if (_usersEventsBound) return;
  _usersEventsBound = true;

  document.getElementById('addUserBtn')?.addEventListener('click', () => openUserModal());
  document.getElementById('closeUserModal')?.addEventListener('click', closeUserModal);
  document.getElementById('cancelUserModal')?.addEventListener('click', closeUserModal);
  document.getElementById('userModal')?.addEventListener('click', e => { if (e.target === e.currentTarget) closeUserModal(); });
  document.getElementById('saveUserBtn')?.addEventListener('click', saveUser);
  document.getElementById('refreshUsersBtn')?.addEventListener('click', loadUsers);

  // Search filter (client-side)
  document.getElementById('userSearch')?.addEventListener('input', e => {
    const q = e.target.value.toLowerCase();
    renderUsers(allUsers.filter(u => u.full_name?.toLowerCase().includes(q) || u.username.toLowerCase().includes(q) || u.email?.toLowerCase().includes(q)));
  });

  // Confirm
  const confirmEl = document.getElementById('userConfirmOverlay') || document.getElementById('confirmOverlay');
  document.getElementById('userConfirmCancel')?.addEventListener('click', () => {
    if (confirmEl) confirmEl.classList.remove('open');
    pendingToggleId = null;
  });
  document.getElementById('userConfirmOk')?.addEventListener('click', async () => {
    if (confirmEl) confirmEl.classList.remove('open');
    if (pendingToggleId) await doToggle(pendingToggleId);
  });
}

function initUsers() {
  bindUsersEventsOnce();
  loadUsers();
}

function renderUsersSpinner(tbody) {
  const tr = document.createElement('tr');
  const td = document.createElement('td');
  td.colSpan = 8;
  td.className = 'text-center';
  td.style.padding = '32px';
  const spinner = document.createElement('div');
  spinner.className = 'spinner';
  spinner.style.cssText = 'border-top-color:var(--navy);border-color:var(--border);margin:0 auto;';
  td.appendChild(spinner);
  tr.appendChild(td);
  tbody.replaceChildren(tr);
}

async function apiFetchAdmin(endpoint, options = {}) {
  let res = await apiFetch(endpoint, options);
  const u = typeof getUser === 'function' ? getUser() : null;
  if (res?.status === 403 && u?.local_demo_mode) {
    showToast('Switch to System Administrator from the profile menu to manage users.', 'info');
    if (typeof window !== 'undefined' && typeof window.spaNavigate === 'function') {
      window.spaNavigate('dashboard', { replace: true });
    }
  }
  return res;
}

async function loadUsers() {
  const tbody = document.getElementById('usersTable');
  renderUsersSpinner(tbody);
  const data = await apiFetchAdmin('/users');
  if (!data || data.error) {
    const tr = document.createElement('tr');
    const td = document.createElement('td');
    td.colSpan = 8;
    td.className = 'text-center text-muted';
    td.style.padding = '24px';
    td.textContent = `⚠️ ${data?.error || 'Failed to load users'}`;
    tr.appendChild(td);
    tbody.replaceChildren(tr);
    return;
  }
  allUsers = Array.isArray(data) ? data : [];
  renderUsers(allUsers);
}

function renderUsers(users) {
  const tbody = document.getElementById('usersTable');
  const me    = getUser();
  const selfId = (me?.admin_elevated && me?.admin_user_id) ? me.admin_user_id : me?.user_id;

  if (!users.length) {
    const tr = document.createElement('tr');
    const td = document.createElement('td');
    td.colSpan = 8;
    td.className = 'text-center';
    td.style.padding = '32px';
    const empty = el('div', 'empty-state');
    empty.appendChild(el('div', 'empty-icon', '👥'));
    empty.appendChild(el('h3', '', 'No employees found'));
    td.appendChild(empty);
    tr.appendChild(td);
    tbody.replaceChildren(tr);
    return;
  }

  const rows = users.map(u => {
    const tr = document.createElement('tr');
    if (!u.is_active) tr.style.opacity = '0.55';

    const tdId = el('td', 'text-muted text-sm', String(u.id));

    const tdName = document.createElement('td');
    const nameWrap = document.createElement('div');
    nameWrap.style.cssText = 'display:flex;align-items:center;gap:10px;';
    const displayName = u.full_name || u.username || '?';
    const initials = displayName.split(' ').filter(Boolean).map(w => w[0]).slice(0, 2).join('').toUpperCase() || '?';
    const avatar = el('div', 'user-avatar', initials);
    avatar.style.cssText = `width:30px;height:30px;font-size:0.75rem;background:${u.role === 'admin' ? 'var(--gold)' : 'var(--navy)'};color:${u.role === 'admin' ? 'var(--navy)' : 'white'};`;
    const strongName = el('strong', '', u.full_name || '—');
    nameWrap.append(avatar, strongName);
    tdName.appendChild(nameWrap);

    const tdUser  = el('td', 'text-sm', u.username || '');
    const tdEmail = el('td', 'text-sm text-muted', u.email || '');

    const tdRole = document.createElement('td');
    const safeRole = u.role === 'admin' ? 'admin' : 'analyst';
    const roleLabel = typeof formatRoleLabel === 'function' ? formatRoleLabel(u.role) : u.role;
    tdRole.appendChild(el('span', `badge badge-${safeRole}`, roleLabel));

    const tdStatus = document.createElement('td');
    tdStatus.appendChild(el('span', `badge ${u.is_active ? 'badge-approved' : 'badge-rejected'}`, u.is_active ? 'Active' : 'Inactive'));

    const tdDate = el('td', 'text-sm text-muted', fmtDate(u.created_at));

    const tdActions = document.createElement('td');
    const btnGroup = document.createElement('div');
    btnGroup.style.cssText = 'display:flex;gap:5px;';

    const editBtn = el('button', 'btn btn-sm btn-navy', '✏️');
    editBtn.type = 'button';
    editBtn.title = 'Edit';
    editBtn.addEventListener('click', () => openEditUserModal(u.id));
    btnGroup.appendChild(editBtn);

    if (u.id !== selfId) {
      const toggleBtn = el('button', `btn btn-sm ${u.is_active ? 'btn-danger' : 'btn-secondary'}`, u.is_active ? '🔒' : '🔓');
      toggleBtn.type = 'button';
      toggleBtn.title = u.is_active ? 'Deactivate' : 'Activate';
      toggleBtn.addEventListener('click', () => confirmToggle(u.id, u.full_name || u.username, u.is_active));
      btnGroup.appendChild(toggleBtn);
    } else {
      btnGroup.appendChild(el('span', 'text-xs text-muted', '(you)'));
    }

    tdActions.appendChild(btnGroup);
    tr.append(tdId, tdName, tdUser, tdEmail, tdRole, tdStatus, tdDate, tdActions);
    return tr;
  });

  tbody.replaceChildren(...rows);
}

function openUserModal() {
  document.getElementById('userModalTitle').textContent = 'Add Employee';
  document.getElementById('u_edit_id').value = '';
  document.getElementById('userForm').reset();
  document.getElementById('pwHint').classList.add('hidden');
  document.getElementById('pwRequired').classList.remove('hidden');
  document.getElementById('u_username').disabled = false;
  document.getElementById('userModalAlert').classList.add('hidden');
  document.getElementById('userModal').classList.add('open');
}

async function openEditUserModal(id) {
  document.getElementById('userModalTitle').textContent = 'Edit Employee';
  document.getElementById('u_edit_id').value = id;
  document.getElementById('userModalAlert').classList.add('hidden');
  document.getElementById('pwHint').classList.remove('hidden');
  document.getElementById('pwRequired').classList.add('hidden');

  const data = await apiFetchAdmin(`/users/${id}`);
  if (!data || data.error) { showToast('Failed to load user', 'error'); return; }

  document.getElementById('u_full_name').value  = data.full_name || '';
  document.getElementById('u_username').value   = data.username;
  document.getElementById('u_username').disabled = true;
  document.getElementById('u_email').value      = data.email;
  document.getElementById('u_role').value       = data.role;
  document.getElementById('u_password').value   = '';
  document.getElementById('userModal').classList.add('open');
}

function closeUserModal() {
  document.getElementById('userModal').classList.remove('open');
}

async function saveUser() {
  const alertEl = document.getElementById('userModalAlert');
  alertEl.classList.add('hidden');
  const btn = document.getElementById('saveUserBtn');
  btn.disabled = true; btn.textContent = 'Saving…';

  const editId = document.getElementById('u_edit_id').value;
  const isEdit = !!editId;

  const payload = {
    full_name: document.getElementById('u_full_name').value.trim() || null,
    email:     document.getElementById('u_email').value.trim(),
    role:      document.getElementById('u_role').value,
  };
  const pw = document.getElementById('u_password').value;
  if (pw) payload.password = pw;

  let res;
  if (isEdit) {
    res = await apiFetchAdmin(`/users/${editId}`, { method: 'PUT', body: JSON.stringify(payload) });
  } else {
    payload.username = document.getElementById('u_username').value.trim();
    if (!payload.password) { showUserAlert(alertEl, 'Password is required for new employees'); btn.disabled = false; btn.textContent = '💾 Save Employee'; return; }
    res = await apiFetchAdmin('/users', { method: 'POST', body: JSON.stringify(payload) });
  }

  btn.disabled = false; btn.textContent = '💾 Save Employee';
  if (res?.error) { showUserAlert(alertEl, res.error); return; }

  closeUserModal();
  showToast(isEdit ? 'Employee updated ✓' : 'Employee created ✓', 'success');
  loadUsers();
}

function showUserAlert(el, msg) {
  el.classList.remove('hidden');
  el.querySelector('span:last-child').textContent = msg;
}

function confirmToggle(id, name, isActive) {
  pendingToggleId = id;
  const titleEl = document.getElementById('userConfirmTitle') || document.getElementById('confirmTitle');
  const msgEl = document.getElementById('userConfirmMsg') || document.getElementById('confirmMsg');
  const okEl = document.getElementById('userConfirmOk') || document.getElementById('confirmOk');
  const overlayEl = document.getElementById('userConfirmOverlay') || document.getElementById('confirmOverlay');
  if (titleEl) titleEl.textContent = isActive ? '🔒 Deactivate User?' : '🔓 Activate User?';
  if (msgEl) msgEl.textContent = `${isActive ? 'Deactivate' : 'Activate'} account for "${name}"?`;
  if (okEl) {
    okEl.className = isActive ? 'btn btn-danger' : 'btn btn-navy';
    okEl.textContent = isActive ? 'Deactivate' : 'Activate';
  }
  if (overlayEl) overlayEl.classList.add('open');
}

async function doToggle(id) {
  const res = await apiFetchAdmin(`/users/${id}`, { method: 'DELETE' });
  if (res?.error) { showToast('Failed: ' + res.error, 'error'); return; }
  showToast(`User ${res.is_active ? 'activated' : 'deactivated'} ✓`, 'success');
  pendingToggleId = null;
  loadUsers();
}
