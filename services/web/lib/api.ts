export type Session = { user: string; uid?: number; role?: string; display_name?: string; csrf: string };

const CSRF_KEY = "wraith-csrf";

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

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers || {});
  if (!headers.has("Content-Type") && init.body) headers.set("Content-Type", "application/json");
  if (init.method && !["GET", "HEAD"].includes(init.method.toUpperCase())) {
    headers.set("X-CSRF-Token", getCsrf());
  }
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

export async function loadSession(): Promise<Session | null> {
  const response = await fetch("/api/v1/auth/session", { credentials: "same-origin" });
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
}
