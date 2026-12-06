// ================================================================
// api.js — Fetch wrapper with cookie credentials, CSRF + safe DOM/toast helpers
// ================================================================

let _csrfToken = null;
let _currentUser = null;
let _authFailureToastShown = false;

function getCsrfToken() {
  return _csrfToken;
}

function setCsrfToken(token) {
  _csrfToken = typeof token === 'string' && token ? token : null;
}

function getSessionUser() {
  return _currentUser ? { ..._currentUser } : null;
}

function setSessionState(userData, csrfToken = undefined) {
  if (userData && userData.user_id !== undefined && userData.user_id !== null) {
    _currentUser = {
      user_id:                  Number(userData.user_id),
      username:                 userData.username,
      full_name:                userData.full_name || userData.username,
      role:                     userData.role,
      local_demo_mode:          Boolean(userData.local_demo_mode),
      public_demo_mode:         Boolean(userData.public_demo_mode),
      admin_elevated:           Boolean(userData.admin_elevated),
      admin_user_id:            userData.admin_user_id !== undefined && userData.admin_user_id !== null ? Number(userData.admin_user_id) : null,
      admin_elevation_username: userData.admin_elevation_username || null
    };
  } else {
    _currentUser = null;
  }
  if (_currentUser) _authFailureToastShown = false;
  if (csrfToken !== undefined) {
    setCsrfToken(csrfToken);
  }
}

function clearSessionState() {
  _currentUser = null;
  _csrfToken = null;
}

async function apiFetch(endpoint, options = {}) {
  if (window.API_CONFIG_ERROR || window.BASE_URL === null || window.BASE_URL === undefined) {
    return {
      error: window.API_CONFIG_ERROR || 'API base URL is not configured.',
      configError: true
    };
  }

  const method = String(options.method || 'GET').toUpperCase();
  const headers = {
    'Content-Type': 'application/json',
    ...(options.headers || {})
  };

  if (method === 'POST' || method === 'PUT' || method === 'DELETE' || method === 'PATCH') {
    if (!_csrfToken && typeof refreshCsrfToken === 'function') {
      await refreshCsrfToken();
    }
    if (_csrfToken) {
      headers['X-CSRF-Token'] = _csrfToken;
    }
  }

  const config = { cache: 'no-store', ...options, method, headers, credentials: 'include' };

  try {
    const res = await fetch(`${window.BASE_URL}${endpoint}`, config);

    // Cookie expired, invalid, or revoked — clear the session without showing a sign-in form.
    if (res.status === 401) {
      const wasLocalDemo = Boolean(_currentUser && _currentUser.local_demo_mode);
      clearSessionState();
      if (!_authFailureToastShown && typeof showToast === 'function') {
        showToast(wasLocalDemo
          ? 'The demo session expired. Refresh the page to start a new Advisor session.'
          : 'This session is no longer active. Refresh the page to continue.', 'error');
        _authFailureToastShown = true;
      }
      return { error: 'Authentication required', status: 401, unauthorized: true };
    }

    if (res.status === 204) return { ok: true };

    let data = {};
    try {
      data = await res.json();
    } catch {
      data = {};
    }

    if (res.status === 403) {
      return { error: data.detail || 'Access denied: insufficient permissions.', status: 403 };
    }

    if (!res.ok) {
      let errMsg = `Error ${res.status}`;
      if (typeof data.detail === 'string') {
        errMsg = data.detail;
      } else if (Array.isArray(data.detail)) {
        errMsg = data.detail
          .map(d => {
            const loc = Array.isArray(d.loc) ? d.loc.slice(1).join('.') : '';
            return loc ? `${loc}: ${d.msg}` : (d.msg || JSON.stringify(d));
          })
          .join('; ');
      }
      return { error: errMsg, status: res.status };
    }
    return data;
  } catch (err) {
    return { error: 'Network error. Unable to reach the API server.' };
  }
}

// ── Safe DOM helpers ─────────────────────────────────────────────
function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

// ── Toast notifications (XSS-safe) ───────────────────────────────
function showToast(message, type = 'info', duration = 3500) {
  const container = document.getElementById('toastContainer');
  if (!container) return;
  const icons = { success: '✅', error: '❌', warning: '⚠️', info: 'ℹ️' };
  const toast = document.createElement('div');
  toast.className = `toast ${type}`;

  const iconSpan = document.createElement('span');
  iconSpan.textContent = icons[type] || 'ℹ️';
  toast.appendChild(iconSpan);
  toast.appendChild(document.createTextNode(' ' + String(message)));

  container.appendChild(toast);
  setTimeout(() => {
    toast.style.opacity = '0';
    toast.style.transform = 'translateX(30px)';
    toast.style.transition = '0.3s';
    setTimeout(() => toast.remove(), 300);
  }, duration);
}

// ── Format helpers ───────────────────────────────────────────────
function fmtCurrency(val) {
  if (val == null || val === '') return '—';
  return '₹' + Number(val).toLocaleString('en-IN');
}

function fmtDate(iso) {
  if (!iso) return '—';
  return new Date(iso).toLocaleDateString('en-IN', { day: '2-digit', month: 'short', year: 'numeric' });
}

function fmtDateTime(iso) {
  if (!iso) return '—';
  return new Date(iso).toLocaleString('en-IN', { day: '2-digit', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' });
}

function fmtProb(val) {
  if (val == null) return '—';
  return (Number(val) * 100).toFixed(1) + '%';
}
