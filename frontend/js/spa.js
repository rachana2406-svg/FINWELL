// ================================================================
// spa.js — Vanilla JS client-side router & view lifecycle manager
// ================================================================

(function () {
  const VALID_ROUTES = ['dashboard', 'applications', 'predict', 'analytics', 'about'];

  const ROUTE_META = {
    dashboard: {
      title: 'Home',
      docTitle: 'Home — FINWELL',
      eyebrow: 'FINWELL · CREDIT RISK WORKSPACE',
      subtitle: () => new Date().toLocaleDateString('en-IN', {
        weekday: 'long', year: 'numeric', month: 'long', day: 'numeric'
      }),
      headerButtons: [],
    },
    applications: {
      title: 'Applications',
      docTitle: 'Applications — FINWELL',
      eyebrow: 'CUSTOMER WORKFLOW',
      subtitle: () => 'Manage customer loan applications',
      headerButtons: ['addAppBtn'],
    },
    predict: {
      title: 'New Prediction',
      docTitle: 'New Prediction — FINWELL',
      eyebrow: 'ADVISORY RISK SCREENING',
      subtitle: () => 'Run ML risk screening — Threshold applied by API | Human Review Support',
      headerButtons: [],
    },
    analytics: {
      title: 'Analytics',
      docTitle: 'Analytics — FINWELL',
      eyebrow: 'LIVE PORTFOLIO & OFFLINE EVALUATION',
      subtitle: () => 'Live portfolio monitoring & guided offline model evaluation',
      headerButtons: [],
    },
    about: {
      title: 'About FINWELL',
      docTitle: 'About FINWELL',
      eyebrow: 'PURPOSE, SERVICES & DATA SCOPE',
      subtitle: () => 'Learn what this academic credit-risk prototype does—and where its limits are.',
      headerButtons: [],
    },
  };

  let _activeRoute = null;
  let _authReady = false;
  let _navSeq = 0;

  function parseRouteAndParams(rawInput) {
    let raw = String(rawInput || '').trim();
    if (!raw && typeof window !== 'undefined') {
      raw = window.location.hash || '';
      if (!raw && window.location.search) {
        const sp = new URLSearchParams(window.location.search);
        const v = sp.get('view');
        if (v) {
          sp.delete('view');
          const rest = sp.toString();
          raw = '#/' + v + (rest ? '?' + rest : '');
        }
      }
      if (!raw && window.location.pathname) {
        const base = window.location.pathname.split('/').pop() || '';
        const m = /^(dashboard|applications|predict|analytics|about)\.html$/i.exec(base);
        if (m) raw = '#/' + m[1].toLowerCase() + (window.location.search || '');
      }
    }

    let cleaned = raw.replace(/^#\/?/, '');
    const qIdx = cleaned.indexOf('?');
    let pathPart = qIdx === -1 ? cleaned : cleaned.slice(0, qIdx);
    const queryPart = qIdx === -1 ? '' : cleaned.slice(qIdx + 1);

    pathPart = pathPart.replace(/\.html$/i, '').replace(/^\/+|\/+$/g, '').toLowerCase();
    const route = VALID_ROUTES.includes(pathPart) ? pathPart : 'dashboard';

    const params = {};
    if (queryPart) {
      const sp = new URLSearchParams(queryPart);
      sp.forEach((val, key) => { params[key] = val; });
    } else if (typeof window !== 'undefined' && window.location.search && route === 'predict') {
      const sp = new URLSearchParams(window.location.search);
      sp.forEach((val, key) => {
        if (key !== 'view') params[key] = val;
      });
    }

    return { route, params };
  }

  function buildHashUrl(route, params = {}) {
    const cleanRoute = VALID_ROUTES.includes(route) ? route : 'dashboard';
    const sp = new URLSearchParams();
    Object.entries(params || {}).forEach(([k, v]) => {
      if (v !== undefined && v !== null && String(v) !== '') {
        sp.set(k, String(v));
      }
    });
    const qs = sp.toString();
    return `#/${cleanRoute}${qs ? '?' + qs : ''}`;
  }

  function closeOpenOverlays() {
    if (typeof hideChartTooltip === 'function') hideChartTooltip();
    const advisorPanel = document.getElementById('advisorInfoPanel');
    const advisorButton = document.getElementById('advisorInfoButton');
    if (advisorPanel) advisorPanel.classList.add('hidden');
    if (advisorButton) advisorButton.setAttribute('aria-expanded', 'false');
    ['appModal', 'appConfirmOverlay'].forEach(id => {
      const elNode = document.getElementById(id);
      if (elNode) elNode.classList.remove('open');
    });
  }

  function updateHeaderAndNav(route) {
    const meta = ROUTE_META[route] || ROUTE_META.dashboard;
    document.title = meta.docTitle;

    const titleEl = document.getElementById('topPageTitle');
    const subEl = document.getElementById('topPageSubtitle');
    if (titleEl) titleEl.textContent = meta.title;
    if (subEl) subEl.textContent = meta.subtitle();
    const eyebrowEl = document.getElementById('heroEyebrow');
    if (eyebrowEl) eyebrowEl.textContent = meta.eyebrow || 'FINWELL · CREDIT RISK WORKSPACE';

    document.querySelectorAll('.sidebar-nav .nav-link[data-route], .top-navigation .top-nav-link[data-route]').forEach(link => {
      const active = link.getAttribute('data-route') === route;
      link.classList.toggle('active', active);
      if (active) link.setAttribute('aria-current', 'page');
      else link.removeAttribute('aria-current');
    });

    const allHeaderBtns = ['hdrActionPredict', 'addAppBtn', 'hdrActionApps', 'hdrActionDashboard'];
    allHeaderBtns.forEach(id => {
      const btn = document.getElementById(id);
      if (btn) btn.classList.toggle('hidden', !meta.headerButtons.includes(id));
    });

    if (typeof applyRoleUI === 'function') {
      applyRoleUI();
    }

    allHeaderBtns.forEach(id => {
      const btn = document.getElementById(id);
      if (btn && !meta.headerButtons.includes(id)) {
        btn.classList.add('hidden');
      }
    });
  }

  function showViewSection(route) {
    if (_activeRoute === 'predict' && route !== 'predict' && typeof resetPredictPage === 'function') {
      resetPredictPage();
    }
    document.querySelectorAll('.spa-view[data-route]').forEach(sec => {
      sec.classList.toggle('hidden', sec.getAttribute('data-route') !== route);
    });
    _activeRoute = route;
    updateHeaderAndNav(route);
  }

  async function runRouteActivation(route, params, seq) {

    showViewSection(route);

    if (route === 'about' && params && params.section) {
      requestAnimationFrame(() => {
        const target = document.getElementById(String(params.section));
        if (target) target.scrollIntoView({ behavior: 'smooth', block: 'start' });
      });
    }

    if (route === 'dashboard' && typeof initDashboard === 'function') {
      initDashboard();
    } else if (route === 'applications' && typeof initApplications === 'function') {
      initApplications();
    } else if (route === 'predict' && typeof initPredict === 'function') {
      initPredict(params);
    } else if (route === 'analytics' && typeof initAnalytics === 'function') {
      initAnalytics();
    }
  }

  async function navigateTo(route, { params = {}, replace = false, pushHistory = true } = {}) {
    const cleanRoute = VALID_ROUTES.includes(route) ? route : 'dashboard';
    const targetHash = buildHashUrl(cleanRoute, params);
    const seq = ++_navSeq;

    closeOpenOverlays();

    if (pushHistory && typeof window !== 'undefined' && window.history) {
      const stateObj = { route: cleanRoute, params: params || {} };
      if (replace) {
        window.history.replaceState(stateObj, '', targetHash);
      } else if (window.location.hash !== targetHash) {
        window.history.pushState(stateObj, '', targetHash);
      }
    }

    if (!_authReady) return;
    await runRouteActivation(cleanRoute, params || {}, seq);
  }

  function extractRouteFromLink(anchor) {
    if (!anchor) return null;
    const explicit = anchor.getAttribute('data-route');
    const href = anchor.getAttribute('href') || '';
    if (explicit) {
      return parseRouteAndParams(href.includes('?') ? href : explicit);
    }
    const m = /^(?:#\/?|)(dashboard|applications|predict|analytics|about)(?:\.html)?(\?.*)?$/i.exec(href.trim());
    if (m) {
      return parseRouteAndParams(m[1].toLowerCase() + (m[2] || ''));
    }
    return null;
  }

  function bindGlobalRouterEvents() {
    bindShellControls();
    document.addEventListener('click', (e) => {
      if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) {
        return;
      }
      const anchor = e.target && typeof e.target.closest === 'function'
        ? e.target.closest('a[data-route], a[href]')
        : null;
      if (!anchor) return;
      const parsed = extractRouteFromLink(anchor);
      if (!parsed) return;
      e.preventDefault();
      navigateTo(parsed.route, { params: parsed.params });
    });

    window.addEventListener('popstate', () => {
      if (!_authReady) return;
      const parsed = parseRouteAndParams();
      const seq = ++_navSeq;
      closeOpenOverlays();
      runRouteActivation(parsed.route, parsed.params, seq);
    });

    window.addEventListener('hashchange', () => {
      if (!_authReady) return;
      const parsed = parseRouteAndParams();
      if (parsed.route === _activeRoute && parsed.route !== 'predict') {
        return;
      }
      const seq = ++_navSeq;
      closeOpenOverlays();
      runRouteActivation(parsed.route, parsed.params, seq);
    });
  }

  function bindShellControls() {
    const layout = document.getElementById('appLayout');
    const toggle = document.getElementById('sidebarToggle');
    const profileButton = document.getElementById('advisorInfoButton');
    const profilePanel = document.getElementById('advisorInfoPanel');
    const themeToggleButton = document.getElementById('themeToggleBtn');
    const themeToggleIcon = document.getElementById('themeToggleIcon');
    const themeToggleLabel = document.getElementById('themeToggleLabel');
    const footerYear = document.getElementById('footerYear');

    const applyTheme = (theme, persist = false) => {
      const normalizedTheme = theme === 'dark' ? 'dark' : 'light';
      const isDark = normalizedTheme === 'dark';
      document.documentElement.dataset.theme = normalizedTheme;
      if (themeToggleButton) {
        themeToggleButton.setAttribute('aria-pressed', String(isDark));
        themeToggleButton.setAttribute('aria-label', `Switch to ${isDark ? 'light' : 'dark'} mode`);
        themeToggleButton.title = `Switch to ${isDark ? 'light' : 'dark'} mode`;
      }
      if (themeToggleIcon) themeToggleIcon.textContent = isDark ? '☀️' : '🌙';
      if (themeToggleLabel) themeToggleLabel.textContent = isDark ? 'Light mode' : 'Dark mode';
      if (persist) {
        try { localStorage.setItem('finwell.theme', normalizedTheme); } catch { /* Theme remains active until this page closes. */ }
      }
    };

    let savedTheme = 'light';
    try { savedTheme = localStorage.getItem('finwell.theme') === 'dark' ? 'dark' : 'light'; } catch { /* Use the light default. */ }
    applyTheme(savedTheme);
    if (themeToggleButton) {
      themeToggleButton.addEventListener('click', () => {
        const nextTheme = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
        applyTheme(nextTheme, true);
      });
    }

    if (footerYear) footerYear.textContent = String(new Date().getFullYear());
    if (layout && toggle) {
      try {
        layout.classList.toggle('sidebar-collapsed', localStorage.getItem('finwell.sidebarCollapsed') === 'true');
      } catch { /* Storage may be unavailable; keep the default expanded layout. */ }
      const syncSidebarToggle = () => {
        const collapsed = layout.classList.contains('sidebar-collapsed');
        toggle.setAttribute('aria-expanded', String(!collapsed));
        toggle.setAttribute('aria-label', collapsed ? 'Expand sidebar' : 'Collapse sidebar');
        toggle.title = collapsed ? 'Expand navigation' : 'Collapse navigation';
      };
      syncSidebarToggle();
      toggle.addEventListener('click', () => {
        const collapsed = layout.classList.toggle('sidebar-collapsed');
        try { localStorage.setItem('finwell.sidebarCollapsed', String(collapsed)); } catch { /* Optional preference only. */ }
        syncSidebarToggle();
      });
    }

    if (profileButton && profilePanel) {
      profileButton.addEventListener('click', () => {
        const open = profilePanel.classList.contains('hidden');
        profilePanel.classList.toggle('hidden', !open);
        profileButton.setAttribute('aria-expanded', String(open));
      });
      document.addEventListener('click', (event) => {
        if (profilePanel.classList.contains('hidden')) return;
        if (profilePanel.contains(event.target) || profileButton.contains(event.target)) return;
        profilePanel.classList.add('hidden');
        profileButton.setAttribute('aria-expanded', 'false');
      });
      document.addEventListener('keydown', (event) => {
        if (event.key !== 'Escape' || profilePanel.classList.contains('hidden')) return;
        profilePanel.classList.add('hidden');
        profileButton.setAttribute('aria-expanded', 'false');
        profileButton.focus();
      });
    }
  }

  async function bootstrapSpa() {
    bindGlobalRouterEvents();
    const initial = parseRouteAndParams();
    const initialHash = buildHashUrl(initial.route, initial.params);
    if (window.history && window.location.hash !== initialHash) {
      window.history.replaceState({ route: initial.route, params: initial.params }, '', initialHash);
    }

    if (typeof guardPage === 'function') {
      const sessionReady = await guardPage();
      if (!sessionReady) {
        document.querySelectorAll('.spa-view[data-route]').forEach(view => view.classList.add('hidden'));
        _authReady = false;
        return;
      }
    }
    _authReady = true;
    if (typeof applyRoleUI === 'function') {
      applyRoleUI();
    }

    const afterAuth = parseRouteAndParams();
    const seq = ++_navSeq;
    await runRouteActivation(afterAuth.route, afterAuth.params, seq);
  }

  window.spaNavigate = navigateTo;
  window.getSpaActiveRoute = () => _activeRoute;

  if (typeof document !== 'undefined') {
    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', bootstrapSpa);
    } else {
      bootstrapSpa();
    }
  }
})();
