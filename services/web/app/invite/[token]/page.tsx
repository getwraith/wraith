"use client";
import { useEffect, useState } from "react";
import { useParams, useRouter } from "next/navigation";
import { api } from "@/lib/api";
import { LogoLoader } from "@/components/State";

export default function InvitePage() {
  const params = useParams<{ token: string }>();
  const router = useRouter();
  const token = String(params?.token || "");
  const [info, setInfo] = useState<any>(null);
  const [loading, setLoading] = useState(true);
  const [username, setUsername] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!token) return;
    fetch(`/api/v1/invites/${encodeURIComponent(token)}`)
      .then(async (r) => {
        const data = await r.json();
        if (!r.ok) throw new Error(data?.detail || "This invitation is invalid or has expired.");
        return data;
      })
      .then(setInfo)
      .catch((e) => setError(String(e?.message || e)))
      .finally(() => setLoading(false));
  }, [token]);

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    setError("");
    if (password.length < 8) { setError("Password must be at least 8 characters."); return; }
    if (password !== confirm) { setError("Passwords do not match."); return; }
    setBusy(true);
    try {
      await api(`/api/v1/invites/${encodeURIComponent(token)}/accept`, {
        method: "POST",
        body: JSON.stringify({ username, display_name: displayName, password }),
      });
      router.replace("/");
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="login-page">
      <div className="login-card setup-invite-card">
        <div className="login-brand">
          <img className="login-mark" src="/brand/logo-wraith.webp" alt="" width="62" height="62" />
          <div>
            <h1 className="login-title">WRAITH</h1>
            <p className="login-kicker">{info?.workspace_name || "Workspace invitation"}</p>
          </div>
        </div>
        {loading ? (
          <div className="setup-loading"><LogoLoader size={56} /><p className="muted small">Checking invitation…</p></div>
        ) : !info ? (
          <>
            <div className="error" role="alert">{error || "This invitation is invalid or has expired."}</div>
            <p className="small muted"><a href="/login">Go to sign in</a></p>
          </>
        ) : (
          <>
            <p className="small">You have been invited as <strong>{info.invite.role}</strong>{info.invite.email ? <> for <strong>{info.invite.email}</strong></> : null}.</p>
            {error && <div className="error" role="alert">{error}</div>}
            <form className="stack" onSubmit={submit}>
              <label>Username<input value={username} onChange={(e) => setUsername(e.target.value)} autoComplete="username" required maxLength={80} /></label>
              <label>Display name<input value={displayName} onChange={(e) => setDisplayName(e.target.value)} placeholder="Your name" /></label>
              <label>Password<input type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="new-password" required minLength={8} /></label>
              <label>Confirm password<input type="password" value={confirm} onChange={(e) => setConfirm(e.target.value)} autoComplete="new-password" required minLength={8} /></label>
              <button className="btn primary" disabled={busy}>{busy ? "Joining workspace…" : "Accept invitation"}</button>
            </form>
            {info.sso_enabled && (
              <div className="sso-block">
                <p className="muted small">
                  Or sign in with {info.sso_button_label || "SSO"} using {info.invite.email ? "the invited email" : "your organization account"} to receive the invited role automatically.
                </p>
                <a className="btn" href="/api/v1/auth/oidc/login?next=/">{info.sso_button_label || "Sign in with SSO"}</a>
              </div>
            )}
            <p className="small muted" style={{ marginTop: ".8rem" }}>Already have an account? <a href="/login">Sign in</a></p>
          </>
        )}
      </div>
    </div>
  );
}
