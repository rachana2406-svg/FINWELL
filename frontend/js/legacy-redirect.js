// ================================================================
// legacy-redirect.js — Redirect legacy *.html bookmarks to SPA routes
// ================================================================

(function () {
  const scriptEl = typeof document !== 'undefined' ? document.currentScript : null;
  const route = scriptEl && scriptEl.dataset ? scriptEl.dataset.route : 'dashboard';
  const validRoutes = ['dashboard', 'applications', 'predict', 'analytics', 'users'];
  const cleanRoute = validRoutes.includes(route) ? route : 'dashboard';
  const search = typeof window !== 'undefined' && window.location ? (window.location.search || '') : '';
  const target = `index.html#/${cleanRoute}${search}`;
  if (typeof window !== 'undefined' && window.location && typeof window.location.replace === 'function') {
    window.location.replace(target);
  }
})();
