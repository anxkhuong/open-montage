const TOKEN_KEY = "om.studio.auth.token";
const USER_KEY = "om.studio.auth.user";
const IMP_KEY = "om.studio.impersonation";

export function isAdminConsole() {
  return typeof document !== "undefined" && Boolean(document.querySelector('meta[name="om-admin-console"]'));
}

export function impersonationInfo() {
  try {
    const raw = sessionStorage.getItem(IMP_KEY);
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}

/** The admin console and "view as user" tabs keep their session per tab (sessionStorage), never in the shared localStorage. */
function store() {
  try {
    if (isAdminConsole() || sessionStorage.getItem(IMP_KEY)) return sessionStorage;
  } catch {
    /* ignore */
  }
  return localStorage;
}

/** Called once at startup: a tab opened by the admin console carries the session in the URL fragment. */
export function bootImpersonation() {
  try {
    const m = /^#om-imp=(.+)$/.exec(window.location.hash || "");
    if (!m) return;
    const data = JSON.parse(decodeURIComponent(escape(atob(m[1].replace(/-/g, "+").replace(/_/g, "/")))));
    sessionStorage.setItem(IMP_KEY, JSON.stringify({ by: data.by || "", email: data.user?.email || "" }));
    sessionStorage.setItem(TOKEN_KEY, data.token);
    sessionStorage.setItem(USER_KEY, JSON.stringify(data.user || {}));
    window.history.replaceState(null, "", window.location.pathname + window.location.search);
  } catch {
    /* malformed fragment: ignore */
  }
}

export function endImpersonation() {
  try {
    sessionStorage.removeItem(IMP_KEY);
    sessionStorage.removeItem(TOKEN_KEY);
    sessionStorage.removeItem(USER_KEY);
  } catch {
    /* ignore */
  }
}

export function getToken() {
  try {
    return store().getItem(TOKEN_KEY) || "";
  } catch {
    return "";
  }
}

export function getStoredUser() {
  try {
    const raw = store().getItem(USER_KEY);
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}

export function setSession({ token, user }) {
  try {
    const st = store();
    if (token) st.setItem(TOKEN_KEY, token);
    if (user) st.setItem(USER_KEY, JSON.stringify(user));
  } catch {
    /* ignore quota */
  }
}

export function clearSession() {
  try {
    const st = store();
    st.removeItem(TOKEN_KEY);
    st.removeItem(USER_KEY);
  } catch {
    /* ignore */
  }
}

export function authHeaders(extra = {}) {
  const token = getToken();
  const headers = { ...extra };
  if (token) headers.Authorization = `Bearer ${token}`;
  return headers;
}
