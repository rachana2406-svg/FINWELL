// ================================================================
// config.js — Explicit runtime API configuration (vanilla JS)
// ================================================================
// Local development (localhost / loopback): defaults to http://localhost:8000
// when apiBaseUrl is left empty.
// Production (non-local host): requires the frontend page itself to be served
// over HTTPS, and requires apiBaseUrl to be either a valid same-origin path
// (e.g. "/api" when mapped by a reverse proxy, or "/") or an explicit
// non-local "https://" API URL without credentials, query, or fragment.
// Never store secrets or credentials in this file.

window.APP_CONFIG = Object.assign(
  {
    apiBaseUrl: ''
  },
  window.APP_CONFIG || {}
);

function isLoopbackHost(hostname) {
  const host = String(hostname || '').trim().toLowerCase().replace(/^\[|\]$/g, '');
  if (!host) return false;
  if (host === 'localhost' || host.endsWith('.localhost')) return true;
  if (host === '::1' || host === '0:0:0:0:0:0:0:1') return true;

  const ipv4Match = /^127\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/.exec(host);
  if (ipv4Match) {
    return ipv4Match.slice(1).every(oct => Number(oct) <= 255);
  }

  const mappedDotted = /^::ffff:127\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/.exec(host);
  if (mappedDotted) {
    return mappedDotted.slice(1).every(oct => Number(oct) <= 255);
  }

  // WHATWG URL normalizes ::ffff:127.x.y.z to ::ffff:7fxx:yyzz
  if (/^::ffff:7f[0-9a-f]{2}:[0-9a-f]{1,4}$/.test(host)) {
    return true;
  }

  return false;
}

function hasValidPortSyntax(rawUrl) {
  const withoutScheme = rawUrl.replace(/^[a-zA-Z][a-zA-Z0-9+.-]*:\/\//, '');
  const authority = withoutScheme.split(/[/?#]/)[0];
  if (authority.includes('@')) {
    // Reject credentials cleanly in caller; check hostport part here
  }
  const hostPort = authority.includes('@') ? authority.split('@').pop() : authority;
  if (!hostPort) return false;

  let portPart = null;
  if (hostPort.startsWith('[')) {
    const closeIdx = hostPort.indexOf(']');
    if (closeIdx === -1) return false;
    const rest = hostPort.slice(closeIdx + 1);
    if (rest) {
      if (!rest.startsWith(':')) return false;
      portPart = rest.slice(1);
    }
  } else if (hostPort.includes(':')) {
    const parts = hostPort.split(':');
    if (parts.length !== 2) return false;
    portPart = parts[1];
  }

  if (portPart === null) return true;
  if (!/^\d+$/.test(portPart)) return false;
  const portNum = Number(portPart);
  return portNum >= 1 && portNum <= 65535;
}

function validateSameOriginPath(raw) {
  if (raw.startsWith('//') || raw.includes('//')) {
    return { baseUrl: null, error: 'API configuration error: malformed or protocol-relative apiBaseUrl path is not permitted.' };
  }
  if (raw.includes('?') || raw.includes('#') || raw.includes('\\') || /\s/.test(raw)) {
    return { baseUrl: null, error: 'API configuration error: same-origin apiBaseUrl path must not contain query strings, fragments, backslashes, or whitespace.' };
  }
  const segments = raw.split('/').filter(Boolean);
  if (segments.some(seg => seg === '.' || seg === '..')) {
    return { baseUrl: null, error: 'API configuration error: dot-segments are not permitted in apiBaseUrl path.' };
  }
  let parsedRel;
  try {
    parsedRel = new URL(raw, 'https://origin.invalid');
  } catch {
    return { baseUrl: null, error: 'API configuration error: malformed same-origin apiBaseUrl path.' };
  }
  if (parsedRel.origin !== 'https://origin.invalid' || parsedRel.search || parsedRel.hash) {
    return { baseUrl: null, error: 'API configuration error: invalid same-origin apiBaseUrl path.' };
  }
  const normalizedPath = raw === '/' ? '' : raw.replace(/\/+$/, '');
  return { baseUrl: normalizedPath, error: null };
}

function resolveApiConfig(appConfig, locationObj) {
  const hostname = locationObj && locationObj.hostname ? locationObj.hostname : '';
  const protocol = locationObj && locationObj.protocol ? String(locationObj.protocol).toLowerCase() : '';
  const isLocal = isLoopbackHost(hostname);

  if (!isLocal && protocol !== 'https:') {
    return {
      baseUrl: null,
      error: 'API configuration error: non-local frontend pages must be loaded over HTTPS.'
    };
  }

  const raw = appConfig && typeof appConfig.apiBaseUrl === 'string'
    ? appConfig.apiBaseUrl.trim()
    : '';

  if (!raw) {
    if (isLocal) {
      return { baseUrl: 'http://localhost:8000', error: null };
    }
    // The production Docker deployment serves the SPA and API from one HTTPS origin.
    // A blank base URL therefore means same-origin requests; deployments with a
    // separate API can still set an explicit HTTPS apiBaseUrl above.
    return { baseUrl: '', error: null };
  }

  if (/\s/.test(raw)) {
    return { baseUrl: null, error: 'API configuration error: apiBaseUrl must not contain whitespace.' };
  }

  if (raw.startsWith('/')) {
    return validateSameOriginPath(raw);
  }

  if (!hasValidPortSyntax(raw)) {
    return { baseUrl: null, error: 'API configuration error: apiBaseUrl contains a malformed or out-of-range port.' };
  }

  let parsed;
  try {
    parsed = new URL(raw);
  } catch {
    return { baseUrl: null, error: 'API configuration error: apiBaseUrl must be a valid URL or same-origin path.' };
  }

  if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
    return { baseUrl: null, error: 'API configuration error: apiBaseUrl must use http: or https:.' };
  }
  if (parsed.username || parsed.password) {
    return { baseUrl: null, error: 'API configuration error: apiBaseUrl must not contain URL credentials.' };
  }
  if (parsed.search || parsed.hash) {
    return { baseUrl: null, error: 'API configuration error: apiBaseUrl must not contain query strings or fragments.' };
  }

  if (!isLocal) {
    if (isLoopbackHost(parsed.hostname)) {
      return {
        baseUrl: null,
        error: 'API configuration error: localhost or loopback apiBaseUrl is not permitted in production.'
      };
    }
    if (parsed.protocol !== 'https:') {
      return {
        baseUrl: null,
        error: 'API configuration error: production apiBaseUrl must use https:// or a same-origin path.'
      };
    }
  }

  return { baseUrl: raw.replace(/\/+$/, ''), error: null };
}

const _resolvedApiConfig = resolveApiConfig(
  window.APP_CONFIG,
  typeof window !== 'undefined' ? window.location : null
);

window.BASE_URL = _resolvedApiConfig.baseUrl;
window.API_CONFIG_ERROR = _resolvedApiConfig.error;
const BASE_URL = window.BASE_URL;
