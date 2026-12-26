"use client";
import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import { Check, Copy, Plus, Trash2 } from "lucide-react";
import { api } from "@/lib/api";
import { docsHref } from "@/lib/docs";
import { LogoLoader } from "@/components/State";

type InviteRow = { email: string; role: string };
type CreatedInvite = { id: number; email?: string | null; role: string; token: string; url: string };

function CopyButton({ value, label = "Copy link" }: { value: string; label?: string }) {
  const [state, setState] = useState<"idle" | "copied" | "failed">("idle");
  return (
    <button
      type="button"
      className="btn btn-small copy-nowrap"
      onClick={async () => {
        try {
          await navigator.clipboard.writeText(value);
          setState("copied");
          setTimeout(() => setState("idle"), 1600);
        } catch {
          setState("failed");
          setTimeout(() => setState("idle"), 2400);
        }
      }}
    >
      {state === "copied" ? <Check size={13} aria-hidden="true" /> : <Copy size={13} aria-hidden="true" />}
      {state === "copied" ? "Copied" : state === "failed" ? "Copy failed" : label}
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
  const [setupCsrf, setSetupCsrf] = useState("");
  const [agentToken, setAgentToken] = useState("");
  const [tokenBusy, setTokenBusy] = useState(false);
  const [error, setError] = useState("");
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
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

  useEffect(() => {
    if (!createdInvites.length) return;
    const warn = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = "";
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [createdInvites.length]);

  const goTeam = () => {
    const next: Record<string, string> = {};
    if (!workspaceName.trim()) next.workspace = "Workspace name is required.";
    if (!username.trim()) next.username = "Username is required.";
    if (password.length < 8) next.password = "Password must be at least 8 characters.";
    if (password !== confirm) next.confirm = "Passwords do not match.";
    if (status?.setup_token_required && !setupToken.trim()) next.setupToken = "Enter the setup token provided by your operator.";
    setFieldErrors(next);
    setError("");
    if (Object.keys(next).length) return;
    setStep(1);
  };

  const finish = async () => {
    setBusy(true);
    setError("");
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
      setSetupCsrf(data.csrf || "");
      setStep(2);
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  };

  const createAgentToken = async () => {
    setTokenBusy(true);
    setError("");
    try {
      const response = await fetch("/api/v1/tokens", {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json", "X-CSRF-Token": setupCsrf },
        body: JSON.stringify({ label: "Initial agent token" }),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data?.detail || "Could not create an agent token.");
      setAgentToken(data.token || "");
    } catch (e) {
      setError(String(e));
    } finally {
      setTokenBusy(false);
    }
  };

  const confirmLeaveWithInvites = (): boolean => {
    if (!createdInvites.length) return true;
    return window.confirm("Your one-time invite links will not be shown again after you leave this page. Copy them now if you still need them. Continue?");
  };

  const openWorkspace = () => {
    if (!confirmLeaveWithInvites()) return;
    router.push("/");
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
          <img className="login-mark" src="/brand/logo-wraith.webp" alt="" width={62} height={62} />
          <div>
            <h1 className="login-title">WRAITH</h1>
            <p className="login-kicker">First-time setup</p>
          </div>
        </div>

        <div className="setup-steps" aria-label="Setup progress">
          {["Admin account", "Invite team", "Connect agent & finish"].map((label, index) => (
            <div key={label} className={`setup-step ${index === step ? "active" : index < step ? "done" : ""}`} aria-current={index === step ? "step" : undefined}>
              <span>{index < step ? <Check size={13} strokeWidth={2.5} aria-hidden="true" /> : index + 1}</span>{label}
            </div>
          ))}
        </div>

        {error && <div className="error" role="alert">{error}</div>}

        {step === 0 && (
          <>
            <p className="muted small">Create the workspace and its first administrator. Next you can invite your team and connect your MCP agent.</p>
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
            <form className="stack setup-form" noValidate onSubmit={(event) => { event.preventDefault(); goTeam(); }}>
              <div className="field-block">
                <label>Workspace name<input value={workspaceName} onChange={(e) => setWorkspaceName(e.target.value)} placeholder="Acme Research" maxLength={80} aria-invalid={Boolean(fieldErrors.workspace)} /></label>
                {fieldErrors.workspace && <span className="field-error" role="alert">{fieldErrors.workspace}</span>}
              </div>
              <div className="setup-grid">
                <div className="field-block">
                  <label>Admin username<input name="username" value={username} onChange={(e) => setUsername(e.target.value)} autoComplete="username" maxLength={80} aria-invalid={Boolean(fieldErrors.username)} /></label>
                  {fieldErrors.username && <span className="field-error" role="alert">{fieldErrors.username}</span>}
                </div>
                <label>Display name<input name="display_name" value={displayName} onChange={(e) => setDisplayName(e.target.value)} placeholder="Ada Lovelace" /></label>
              </div>
              <label>Email (optional)<input type="email" value={email} onChange={(e) => setEmail(e.target.value)} placeholder="ada@example.com" /></label>
              <div className="setup-grid">
                <div className="field-block">
                  <label>Password<input type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="new-password" minLength={8} aria-describedby="setup-password-hint" aria-invalid={Boolean(fieldErrors.password)} /></label>
                  <span id="setup-password-hint" className="field-hint">At least 8 characters.</span>
                  {fieldErrors.password && <span className="field-error" role="alert">{fieldErrors.password}</span>}
                </div>
                <div className="field-block">
                  <label>Confirm password<input type="password" value={confirm} onChange={(e) => setConfirm(e.target.value)} autoComplete="new-password" minLength={8} aria-invalid={Boolean(fieldErrors.confirm)} /></label>
                  {fieldErrors.confirm && <span className="field-error" role="alert">{fieldErrors.confirm}</span>}
                </div>
              </div>
              {status?.setup_token_required && (
                <div className="field-block">
                  <label>Setup token<input type="password" value={setupToken} onChange={(e) => setSetupToken(e.target.value)} placeholder="Enter the setup token from your operator" aria-describedby="setup-token-hint" aria-invalid={Boolean(fieldErrors.setupToken)} /></label>
                  <span id="setup-token-hint" className="field-hint">
                    The one-time token configured when Wraith was started; it prevents anyone else from claiming this empty instance. <a href={docsHref("setup")} target="_blank" rel="noreferrer">Where to find it</a>.
                  </span>
                  {fieldErrors.setupToken && <span className="field-error" role="alert">{fieldErrors.setupToken}</span>}
                </div>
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
            <button className="link-button small" type="button" onClick={() => { setInvites([]); finish(); }} disabled={busy}>Skip invitations for now</button>
          </>
        )}

        {step === 2 && (
          <>
            <p className="small"><strong>{workspaceName}</strong> is ready. You are signed in as <strong>{username}</strong> (admin).</p>
            {createdInvites.length > 0 && (
              <div className="setup-created-invites">
                <p className="small muted">Share these one-time invite links. They will not be shown again after you leave:</p>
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

            <section className="setup-agent-panel" aria-labelledby="setup-agent-title">
              <div>
                <h2 id="setup-agent-title">Connect your agent</h2>
                <p className="small muted">
                  Wraith is driven by your MCP agent. Create a personal token for it now (shown once), copy it into your client, or continue to the Connect guide for provider-specific snippets.
                </p>
              </div>
              {agentToken ? (
                <div className="setup-token-result">
                  <div className="mono small token-created" aria-live="polite">{agentToken}</div>
                  <div className="row">
                    <CopyButton value={agentToken} label="Copy token" />
                    <Link
                      className="btn primary"
                      href="/connect"
                      onClick={(event) => { if (!confirmLeaveWithInvites()) event.preventDefault(); }}
                    >
                      Open Connect guide
                    </Link>
                  </div>
                </div>
              ) : (
                <div className="row">
                  <button className="btn primary" type="button" onClick={createAgentToken} disabled={tokenBusy}>
                    {tokenBusy ? "Creating token…" : "Create agent token"}
                  </button>
                  <Link
                    className="btn"
                    href="/connect"
                    onClick={(event) => { if (!confirmLeaveWithInvites()) event.preventDefault(); }}
                  >
                    View Connect guide
                  </Link>
                </div>
              )}
            </section>

            <div className="row setup-actions">
              <button className="btn" type="button" onClick={openWorkspace}>Open workspace</button>
              <button className="btn" type="button" onClick={() => { if (confirmLeaveWithInvites()) router.push("/settings"); }}>Team settings</button>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
