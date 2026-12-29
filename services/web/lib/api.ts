export type WorkspaceOption = {
  id: number;
  name: string;
  slug: string;
  role?: string;
  archived?: boolean;
};

export type Session = {
  user: string;
  uid?: number;
  role?: string;
  instance_role?: string;
  display_name?: string;
  csrf: string;
  workspace_id?: number;
  workspace_slug?: string;
  workspace_name?: string;
  workspaces?: WorkspaceOption[];
};

const CSRF_KEY = "wraith-csrf";
const WORKSPACE_KEY = "wraith-workspace";
const WORKSPACE_COOKIE = "wraith_workspace";

export function getCsrf(): string {
  if (typeof window === "undefined") return "";
  return sessionStorage.getItem(CSRF_KEY) || "";
}

export function setCsrf(token: string) {
  if (typeof window !== "undefined") sessionStorage.setItem(CSRF_KEY, token);
}

export function clearCsrf() {
  if (typeof window !== "undefined") sessionStorage.removeItem(CSRF_KEY);
}

function readCookie(name: string): string {
  if (typeof document === "undefined") return "";
  for (const part of document.cookie.split(";")) {
    const [key, ...rest] = part.trim().split("=");
    if (key === name) return decodeURIComponent(rest.join("="));
  }
  return "";
}

/** Cookie wins so /w/:workspace redirects from the server take effect immediately. */
export function getActiveWorkspace(): string {
  if (typeof window === "undefined") return "";
  return readCookie(WORKSPACE_COOKIE) || window.localStorage.getItem(WORKSPACE_KEY) || "";
}

export function setActiveWorkspace(workspace: string | number | null) {
  if (typeof window === "undefined") return;
  const value = workspace === null || workspace === undefined ? "" : String(workspace).trim();
  if (!value) {
    window.localStorage.removeItem(WORKSPACE_KEY);
    document.cookie = `${WORKSPACE_COOKIE}=; Path=/; Max-Age=0; SameSite=Lax`;
    return;
  }
  window.localStorage.setItem(WORKSPACE_KEY, value);
  document.cookie = `${WORKSPACE_COOKIE}=${encodeURIComponent(value)}; Path=/; Max-Age=31536000; SameSite=Lax`;
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers || {});
  if (!headers.has("Content-Type") && init.body) headers.set("Content-Type", "application/json");
  if (init.method && !["GET", "HEAD"].includes(init.method.toUpperCase())) {
    headers.set("X-CSRF-Token", getCsrf());
  }
  const workspace = getActiveWorkspace();
  if (workspace && !headers.has("X-Wraith-Workspace")) headers.set("X-Wraith-Workspace", workspace);
  const response = await fetch(path, { ...init, headers, credentials: "same-origin" });
  const text = await response.text();
  let data: any = null;
  try { data = text ? JSON.parse(text) : null; } catch { data = text; }
  if (!response.ok) {
    const detail = data?.detail ?? data?.error ?? data ?? `HTTP ${response.status}`;
    const message = typeof detail === "object" ? JSON.stringify(detail) : String(detail);
    throw new Error(message);
  }
  return data as T;
}

async function fetchSession(workspace: string): Promise<Response> {
  const headers: HeadersInit = workspace ? { "X-Wraith-Workspace": workspace } : {};
  return fetch("/api/v1/auth/session", { credentials: "same-origin", headers });
}

export async function loadSession(): Promise<Session | null> {
  const workspace = getActiveWorkspace();
  let response = await fetchSession(workspace);
  if (!response.ok && workspace) {
    // A stored workspace may have been archived or removed: fall back to the
    // default workspace and forget the stale selection.
    setActiveWorkspace(null);
    response = await fetchSession("");
  }
  if (!response.ok) return null;
  const data = await response.json();
  setCsrf(data.csrf);
  return data;
}

export async function login(username: string, password: string): Promise<Session> {
  const response = await fetch("/api/v1/auth/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    credentials: "same-origin",
    body: JSON.stringify({ username, password }),
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.detail || "Sign in failed");
  setCsrf(data.csrf);
  return data;
}

export async function logout() {
  await fetch("/api/v1/auth/logout", { method: "POST", credentials: "same-origin" });
  clearCsrf();
  setActiveWorkspace(null);
}
