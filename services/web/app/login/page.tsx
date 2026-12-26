"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { login } from "@/lib/api";

export default function LoginPage() {
  const router = useRouter();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [sso, setSso] = useState<{ sso_enabled: boolean; button_label: string } | null>(null);
  const [ssoError, setSsoError] = useState(false);
  const [nextPath, setNextPath] = useState("/");
  useEffect(() => {
    fetch("/api/v1/auth/providers").then((r) => r.json()).then(setSso).catch(() => setSso(null));
    fetch("/api/v1/setup/status")
      .then((r) => r.json())
      .then((status) => { if (status?.needs_setup) router.replace("/setup"); })
      .catch(() => {});
    const params = new URLSearchParams(window.location.search);
    setSsoError(params.has("sso_error"));
    const next = params.get("next") || "/";
    setNextPath(next.startsWith("/") && !next.startsWith("//") && !next.includes("\\") ? next : "/");
  }, [router]);
  return (
    <div className="login-page">
      <div className="login-card">
        <div className="login-brand">
          <img className="login-mark" src="/brand/logo-wraith.webp" alt="" width="66" height="66" />
          <div>
            <h1 className="login-title">WRAITH</h1>
            <p className="login-kicker">Anonymous collection studio</p>
          </div>
        </div>
        <p className="muted">See without a trace. Sign in to continue.</p>
        <form onSubmit={async (event) => {
          event.preventDefault();
          setBusy(true); setError("");
          try { await login(username, password); router.replace(nextPath); }
          catch (err) { setError(String(err)); setBusy(false); }
        }}>
          <label>Username<input name="username" value={username} onChange={(e) => setUsername(e.target.value)} autoComplete="username" spellCheck={false} /></label>
          <label>Password<input name="password" type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="current-password" autoFocus /></label>
          {error && <div className="error" role="alert">{error}</div>}
          <button className="btn primary" type="submit" disabled={busy}>{busy ? "Signing in…" : "Sign in"}</button>
        </form>
        {sso?.sso_enabled && (
          <div className="sso-block">
            <p className="muted small">Or use your organization identity provider.</p>
            <a className="btn primary" href={`/api/v1/auth/oidc/login${nextPath !== "/" ? `?next=${encodeURIComponent(nextPath)}` : ""}`}>{sso.button_label || "Sign in with SSO"}</a>
          </div>
        )}
        {ssoError && <div className="error" role="alert">Single sign-on could not be completed. Try again or contact an administrator.</div>}
      </div>
    </div>
  );
}
