"use client";
import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { api } from "@/lib/api";
import { Check, Copy, Plus, Trash2 } from "lucide-react";
import { LogoLoader } from "@/components/State";

type InviteRow = { email: string; role: string };
type CreatedInvite = { id: number; email?: string | null; role: string; token: string; url: string };

function CopyButton({ value }: { value: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <button type="button" className="btn btn-small" onClick={async () => {
      try { await navigator.clipboard.writeText(value); setCopied(true); setTimeout(() => setCopied(false), 1400); } catch { setCopied(false); }
    }}>
      {copied ? <Check size={13} aria-hidden="true" /> : <Copy size={13} aria-hidden="true" />}
      {copied ? "Copied" : "Copy link"}
    </button>
  );
}

export default function SetupPage() {
  const router = useRouter();
  const [status, setStatus] = useState<any>(null);
  const [loading, setLoading] = useState(true);
  const [step, setStep] = useState(0);
  const [workspaceName, setWorkspaceName] = useState("Wraith");
  const [username, setUsername] = useState("admin");
  const [displayName, setDisplayName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [setupToken, setSetupToken] = useState("");
  const [invites, setInvites] = useState<InviteRow[]>([]);
  const [createdInvites, setCreatedInvites] = useState<CreatedInvite[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    fetch("/api/v1/setup/status")
      .then((r) => r.json())
      .then((data) => {
        setStatus(data);
        if (data?.workspace_name) setWorkspaceName(data.workspace_name);
        if (!data?.needs_setup) router.replace("/");
      })
      .catch((e) => setError(String(e)))
      .finally(() => setLoading(false));
  }, [router]);

  const goTeam = () => {
    setError("");
    if (!workspaceName.trim()) { setError("Workspace name is required."); return; }
    if (!username.trim()) { setError("Username is required."); return; }
    if (password.length < 8) { setError("Password must be at least 8 characters."); return; }
    if (password !== confirm) { setError("Passwords do not match."); return; }
    if (status?.setup_token_required && !setupToken.trim()) { setError("Enter the setup token from your container configuration."); return; }
    setStep(1);
  };

  const finish = async () => {
    setBusy(true); setError("");
    try {
      const rows = invites.filter((row) => row.email.trim() || row.role);
      const data = await api<any>("/api/v1/setup", {
        method: "POST",
        body: JSON.stringify({
          workspace_name: workspaceName,
          username,
          display_name: displayName,
          email: email || null,
          password,
          setup_token: setupToken || null,
          invites: rows,
        }),
      });
      setCreatedInvites(data.invites || []);
      setStep(2);
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  };

  if (loading) {
    return (
      <div className="login-page">
        <div className="login-card setup-loading"><LogoLoader size={70} /><p className="muted small">Checking first-run setup…</p></div>
      </div>
    );
  }

  return (
    <div className="setup-page">
      <div className="setup-card">
        <div className="login-brand">
          <img className="login-mark" src="/brand/logo-wraith.webp" alt="" width="62" height="62" />
          <div>
            <h1 className="login-title">WRAITH</h1>
            <p className="login-kicker">First-time setup</p>
          </div>
        </div>

        <div className="setup-steps" aria-label="Setup progress">
          {["Admin account", "Team & SSO", "Ready"].map((label, index) => (
            <div key={label} className={`setup-step ${index === step ? "active" : index < step ? "done" : ""}`}>
              <span>{index < step ? <Check size={13} strokeWidth={2.5} aria-hidden="true" /> : index + 1}</span>{label}
            </div>
          ))}
        </div>

        {error && <div className="error" role="alert">{error}</div>}

        {step === 0 && (
          <>
            <p className="muted small">Create the workspace and its first administrator. You can invite your team and connect SSO next.</p>
            {status?.sso_enabled && (
              <div className="setup-sso-card">
                <div>
                  <strong>Continue with SSO</strong>
                  <p className="small muted">
                    {status.sso_bootstrap_requires_admin_group
                      ? "Your SSO provider is configured with admin groups; the first admin must sign in through a matching group."
                      : "Your SSO provider is configured; the first SSO sign-in on an empty workspace becomes the administrator."}
                  </p>
                </div>
                <a className="btn" href="/api/v1/auth/oidc/login?next=/">{status.sso_button_label || "Sign in with SSO"}</a>
              </div>
            )}
            <form className="stack setup-form" onSubmit={(event) => { event.preventDefault(); goTeam(); }}>
              <label>Workspace name<input value={workspaceName} onChange={(e) => setWorkspaceName(e.target.value)} placeholder="Acme Research" required maxLength={80} /></label>
              <div className="setup-grid">
                <label>Admin username<input name="username" value={username} onChange={(e) => setUsername(e.target.value)} autoComplete="username" required maxLength={80} /></label>
                <label>Display name<input name="display_name" value={displayName} onChange={(e) => setDisplayName(e.target.value)} placeholder="Ada Lovelace" /></label>
              </div>
              <label>Email (optional)<input type="email" value={email} onChange={(e) => setEmail(e.target.value)} placeholder="ada@example.com" /></label>
              <div className="setup-grid">
                <label>Password<input type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="new-password" required minLength={8} /></label>
                <label>Confirm password<input type="password" value={confirm} onChange={(e) => setConfirm(e.target.value)} autoComplete="new-password" required minLength={8} /></label>
              </div>
              {status?.setup_token_required && (
                <label>Setup token<input type="password" value={setupToken} onChange={(e) => setSetupToken(e.target.value)} placeholder="WRAITH_SETUP_TOKEN from your container config" required /></label>
              )}
              <button className="btn primary" type="submit">Continue</button>
            </form>
          </>
        )}

        {step === 1 && (
          <>
            <p className="muted small">
              Invite teammates now or skip and add them later in Settings. Invite links work for local accounts; SSO users receive the invited role when their verified email signs in through your provider.
            </p>
            {status?.sso_enabled && (
              <div className="setup-sso-card">
                <div>
                  <strong>SSO is configured</strong>
                  <p className="small muted">
                    Team members can sign in through {status.sso_button_label || "SSO"}; roles follow your group mapping
                    {status.sso_admin_group_count ? ` (${status.sso_admin_group_count} admin group${status.sso_admin_group_count === 1 ? "" : "s"})` : ""}.
                    Invited emails receive their invite role when they first sign in via SSO.
                  </p>
                </div>
              </div>
            )}
            <div className="setup-invites">
              {invites.map((row, index) => (
                <div className="setup-invite-row" key={index}>
                  <label>Email (optional)<input type="email" value={row.email} onChange={(e) => setInvites((rows) => rows.map((item, i) => i === index ? { ...item, email: e.target.value } : item))} placeholder="teammate@example.com" /></label>
                  <label>Role
                    <select value={row.role} onChange={(e) => setInvites((rows) => rows.map((item, i) => i === index ? { ...item, role: e.target.value } : item))}>
                      <option value="viewer">viewer</option>
                      <option value="operator">operator</option>
                      <option value="admin">admin</option>
                    </select>
                  </label>
                  <button className="btn btn-small" type="button" aria-label="Remove invitation" onClick={() => setInvites((rows) => rows.filter((_, i) => i !== index))}><Trash2 size={13} aria-hidden="true" /></button>
                </div>
              ))}
              <button className="btn btn-small" type="button" onClick={() => setInvites((rows) => [...rows, { email: "", role: "operator" }])}><Plus size={13} aria-hidden="true" />Add invitation</button>
            </div>
            <div className="row setup-actions">
              <button className="btn" type="button" onClick={() => setStep(0)} disabled={busy}>Back</button>
              <button className="btn primary" type="button" onClick={finish} disabled={busy}>{busy ? "Setting up workspace…" : "Finish setup"}</button>
            </div>
            <button className="link-button small" type="button" onClick={() => { setInvites([]); setStep(1); finish(); }} disabled={busy}>Skip invitations for now</button>
          </>
        )}

        {step === 2 && (
          <>
            <p className="small"><strong>{workspaceName}</strong> is ready. You are signed in as <strong>{username}</strong> (admin).</p>
            {createdInvites.length > 0 && (
              <div className="setup-created-invites">
                <p className="small muted">Share these one-time invite links. They will not be shown again:</p>
                {createdInvites.map((invite) => (
                  <div className="setup-link" key={invite.id}>
                    <div>
                      <strong>{invite.email || "Open invitation"}</strong> <span className="type-pill">{invite.role}</span>
                      <div className="mono small muted">{invite.url}</div>
                    </div>
                    <CopyButton value={invite.url} />
                  </div>
                ))}
              </div>
            )}
            <div className="row setup-actions">
              <button className="btn primary" type="button" onClick={() => router.push("/")}>Open workspace</button>
              <a className="btn" href="/settings">Team settings</a>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
