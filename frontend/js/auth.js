// ================================================================
// auth.js — Single Risk Advisor local session and session guards
// ================================================================

let localDemoSessionDisabled = false;

function formatRoleLabel(role) {
  if (role === 'analyst') return 'Risk Advisor';
  return 'Restricted';
}

async function tryLocalDemoSession() {
  localDemoSessionDisabled = false;
  if (window.API_CONFIG_ERROR || window.BASE_URL === null || window.BASE_URL === undefined) {
    return null;
  }
  try {
    const res = await fetch(`${window.BASE_URL}/auth/demo-session`, {
      method: 'POST',
      credentials: 'include'
    });
    if (!res.ok) {
      if (res.status === 403) {
        const error = await res.json().catch(() => ({}));
        localDemoSessionDisabled = Boolean(error.detail && String(error.detail).includes('demo session is disabled'));
      }
      return null;
    }
    const data = await res.json();
    if (!data || !data.csrf_token || !data.user_id) return null;
    setSessionState(data, data.csrf_token);
    return data;
  } catch {
    return null;
  }
}

async function refreshCsrfToken() {
  if (window.API_CONFIG_ERROR || window.BASE_URL === null || window.BASE_URL === undefined) {
    return null;
  }
  try {
    const res = await fetch(`${window.BASE_URL}/auth/csrf`, {
      credentials: 'include'
    });
    if (!res.ok) return null;
    const data = await res.json();
    if (!data || typeof data.csrf_token !== 'string' || !data.csrf_token) {
      return null;
    }
    setCsrfToken(data.csrf_token);
    return data.csrf_token;
  } catch {
    return null;
  }
}

async function logout() {
  if (!window.API_CONFIG_ERROR && window.BASE_URL !== null && window.BASE_URL !== undefined) {
    try {
      let csrf = getCsrfToken();
      if (!csrf) {
        csrf = await refreshCsrfToken();
      }
      await fetch(`${window.BASE_URL}/auth/logout`, {
        method: 'POST',
        credentials: 'include',
        headers: csrf ? { 'X-CSRF-Token': csrf } : {}
      });
    } catch {
      // Proceed with local session clear even if server is unreachable
    }
  }
  clearSessionState();
  window.location.reload();
}

function getUser() {
  return getSessionUser();
}

async function fetchCurrentSession() {
  if (window.API_CONFIG_ERROR || window.BASE_URL === null || window.BASE_URL === undefined) {
    return null;
  }
  try {
    const res = await fetch(`${window.BASE_URL}/auth/me`, {
      credentials: 'include'
    });
    if (!res.ok) {
      clearSessionState();
      return null;
    }
    const data = await res.json();
    const csrf = await refreshCsrfToken();
    if (!csrf) {
      clearSessionState();
      return null;
    }
    setSessionState(data, csrf);
    return data;
  } catch {
    clearSessionState();
    return null;
  }
}

// guardPage: blocks execution until a valid DB-verified session exists
async function guardPage() {
  if (window.API_CONFIG_ERROR || window.BASE_URL === null || window.BASE_URL === undefined) {
    const msg = window.API_CONFIG_ERROR || 'API base URL is not configured.';
    showToast(msg, 'error');
    return false;
  }

  let session = await fetchCurrentSession();
  if (!session || session.role !== 'analyst' || session.username !== 'local_demo_analyst' || session.full_name !== 'Risk Advisor') {
    const demoSession = await tryLocalDemoSession();
    if (demoSession) {
      session = await fetchCurrentSession();
    }
  }
  if (!session) {
    clearSessionState();
    if (localDemoSessionDisabled) {
      showToast('The Risk Advisor session is disabled for this deployment.', 'error');
    } else {
      showToast('Could not start the Risk Advisor session. Check that the local backend and database are running, then refresh.', 'error');
    }
    return false;
  }

  const u = getUser();
  if (!u) return;
  const name = u.full_name || u.username || 'User';
  const initials = name.split(' ').filter(Boolean).map(w => w[0]).slice(0, 2).join('').toUpperCase() || '?';
  const avatarEl = document.getElementById('sidebarAvatar');
  const nameEl   = document.getElementById('sidebarName');
  const roleEl   = document.getElementById('sidebarRole');
  if (avatarEl) avatarEl.textContent = initials;
  if (nameEl)   nameEl.textContent   = name;
  if (roleEl)   roleEl.textContent   = formatRoleLabel(u.role);

  const roleLabel = formatRoleLabel(u.role);
  const advisorAvatar = document.getElementById('advisorAvatar');
  const advisorName = document.getElementById('advisorName');
  const advisorRole = document.getElementById('advisorRole');
  const advisorPanelName = document.getElementById('advisorPanelName');
  const advisorPanelRole = document.getElementById('advisorPanelRole');
  const advisorPanelMode = document.getElementById('advisorPanelMode');
  const advisorButton = document.getElementById('advisorInfoButton');
  if (advisorAvatar) advisorAvatar.textContent = initials;
  if (advisorName) advisorName.textContent = name;
  if (advisorRole) advisorRole.textContent = roleLabel;
  if (advisorPanelName) advisorPanelName.textContent = name;
  if (advisorPanelRole) advisorPanelRole.textContent = roleLabel;
  if (advisorPanelMode) advisorPanelMode.textContent = u.public_demo_mode
    ? 'Shared public demo — synthetic data only'
    : (u.local_demo_mode ? 'Local development demo session' : 'Authenticated workspace session');
  if (advisorButton) advisorButton.setAttribute('aria-label', `Open advisor information for ${name}, ${roleLabel}`);
  return true;
}

function applyRoleUI() {
  const u = getUser();
  if (!u) return;
  const hideAdmin = u.role !== 'admin' && !u.admin_elevated;
  const hideAnalyst = u.role !== 'admin' && u.role !== 'analyst';
  document.querySelectorAll('.admin-only').forEach(node => {
    if (hideAdmin) {
      node.classList.add('hidden');
    } else if (typeof node.classList.remove === 'function') {
      node.classList.remove('hidden');
    }
  });
  document.querySelectorAll('.analyst-only').forEach(node => {
    if (hideAnalyst) {
      node.classList.add('hidden');
    } else if (typeof node.classList.remove === 'function') {
      node.classList.remove('hidden');
    }
  });
}
