"use client";
import Link from "next/link";
import { useEffect, useState } from "react";
import { Check, Copy } from "lucide-react";
import { api } from "@/lib/api";
import { docsHref } from "@/lib/docs";
import { countLabel, formatDateTime } from "@/lib/format";
import { useMinLoading } from "@/lib/useMinLoading";
import { ConfirmDialog } from "@/components/ConfirmDialog";
import { SkeletonSettings } from "@/components/State";

const PERMISSION_OPTIONS = [
  { id: "workspace:read", label: "View workspace & export" },
  { id: "pages:inspect", label: "Inspect pages & preview" },
  { id: "sources:write", label: "Manage sources" },
  { id: "jobs:write", label: "Manage jobs & runs" },
  { id: "channels:write", label: "Manage channels" },
  { id: "proxies:manage", label: "Manage proxy pool" },
  { id: "users:manage", label: "Manage users & roles" },
  { id: "audit:view", label: "View audit log" },
];
const PERMISSION_LABELS: Record<string, string> = Object.fromEntries(PERMISSION_OPTIONS.map((item) => [item.id, item.label]));
const TABS = [
  ["account", "Account"],
  ["tokens", "Agents & tokens"],
  ["team", "Team"],
  ["proxies", "Proxy pool"],
  ["audit", "Audit log"],
] as const;
type Panel = typeof TABS[number][0];

function CopyTokenButton({ value }: { value: string }) {
  const [state, setState] = useState<"idle" | "copied" | "failed">("idle");
  return (
    <button
      className="btn btn-small"
      type="button"
      onClick={async () => {
        try { await navigator.clipboard.writeText(value); setState("copied"); }
        catch { setState("failed"); }
        setTimeout(() => setState("idle"), 1800);
      }}
    >
      {state === "copied" ? <Check size={13} aria-hidden="true" /> : <Copy size={13} aria-hidden="true" />}
      {state === "copied" ? "Copied" : state === "failed" ? "Copy failed — select text" : "Copy token"}
    </button>
  );
}

export default function SettingsPage() {
  const [session, setSession] = useState<any>(null);
  const [panel, setPanel] = useState<Panel>("account");
  const [mcp, setMcp] = useState<any>(null);
  const [providers, setProviders] = useState<any>(null);
  const [users, setUsers] = useState<any[]>([]);
  const [invites, setInvites] = useState<any[]>([]);
  const [inviteEmail, setInviteEmail] = useState("");
  const [inviteRole, setInviteRole] = useState("operator");
  const [newInvite, setNewInvite] = useState<any>(null);
  const [permissionDrafts, setPermissionDrafts] = useState<Record<number, string[]>>({});
  const [proxies, setProxies] = useState<any[]>([]);
  const [proxySummary, setProxySummary] = useState<any>(null);
  const [tokens, setTokens] = useState<any[]>([]);
  const [audit, setAudit] = useState<any[]>([]);
  const [auditQuery, setAuditQuery] = useState("");
  const [newToken, setNewToken] = useState("");
  const [tokenLabel, setTokenLabel] = useState("Agent token");
  const [tokenRole, setTokenRole] = useState("");
  const [tokenWorkspace, setTokenWorkspace] = useState("");
  const [userForm, setUserForm] = useState({ username: "", display_name: "", password: "", role: "viewer" });
  const [userFormError, setUserFormError] = useState("");
  const [proxyForm, setProxyForm] = useState({ name: "", protocol: "http", host: "", port: "", username: "", password: "", provider: "", tags: "", country: "", asn: "" });
  const [proxyFormError, setProxyFormError] = useState("");
  const [orphans, setOrphans] = useState<any>(null);
  const [dialogUser, setDialogUser] = useState<{ user: any; type: "delete" | "deprovision" } | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);

  const load = async () => {
    const [s, m, p] = await Promise.all([
      api<any>("/api/v1/auth/session"),
      api<any>("/api/mcp/status").catch(() => null),
      api<any>("/api/v1/auth/providers").catch(() => null),
    ]);
    setSession(s); setMcp(m); setProviders(p);
    const t = await api<any>("/api/v1/tokens").catch(() => ({ tokens: [] }));
    setTokens(t.tokens || []);
    const a = await api<any>("/api/v1/audit?limit=200").catch(() => ({ events: [] }));
    setAudit(a.events || []);
    if (s?.instance_role === "admin") {
      const [u, px, inv, orph] = await Promise.all([
        api<any>("/api/v1/users").catch(() => ({ users: [] })),
        api<any>("/api/v1/proxies").catch(() => ({ proxies: [], summary: null })),
        api<any>("/api/v1/invites").catch(() => ({ invites: [] })),
        api<any>("/api/v1/users/orphans").catch(() => null),
      ]);
      setUsers(u.users || []);
      setInvites(inv.invites || []);
      setPermissionDrafts(Object.fromEntries((u.users || []).map((user: any) => [user.id, user.effective_permissions || []])));
      setProxies(px.proxies || []); setProxySummary(px.summary || null); setOrphans(orph);
    }
  };

  useEffect(() => {
    const requested = new URLSearchParams(window.location.search).get("panel");
    if (requested && TABS.some(([id]) => id === requested)) setPanel(requested as Panel);
    else if (requested === "team") setPanel("team");
    load().catch((e) => setError(String(e))).finally(() => setLoading(false));
  }, []);
  const showLoading = useMinLoading(loading);
  const ready = Boolean(mcp?.reachable && mcp?.configured);
  const isInstanceAdmin = session?.instance_role === "admin";
  const canOperate = session?.role === "admin" || session?.role === "operator";
  const tokenPanelOpen = newToken;

  const selectPanel = (next: Panel) => {
    setPanel(next);
    const url = new URL(window.location.href);
    url.searchParams.set("panel", next);
    window.history.replaceState(null, "", url.toString());
  };

  const run = async (action: () => Promise<void>, done = "") => {
    setBusy(true); setError(""); setNotice("");
    try { await action(); if (done) setNotice(done); await load(); }
    catch (e) { setError(String(e)); }
    finally { setBusy(false); }
  };

  const createUser = () => {
    setUserFormError("");
    if (!userForm.username.trim()) { setUserFormError("Username is required."); return; }
    if (userForm.password.length < 8) { setUserFormError("Password must be at least 8 characters."); return; }
    run(async () => {
      await api("/api/v1/users", { method: "POST", body: JSON.stringify(userForm) });
      setUserForm({ username: "", display_name: "", password: "", role: "viewer" });
    }, "User created.");
  };

  const createProxy = () => {
    setProxyFormError("");
    if (!proxyForm.name.trim()) { setProxyFormError("Name is required."); return; }
    if (!proxyForm.host.trim()) { setProxyFormError("Host is required."); return; }
    if (!proxyForm.port) { setProxyFormError("Port is required."); return; }
    const tags = proxyForm.tags.split(",").map((tag) => tag.trim()).filter(Boolean);
    const { tags: _tags, ...rest } = proxyForm;
    run(async () => {
      await api("/api/v1/proxies", { method: "POST", body: JSON.stringify({ ...rest, tags, port: Number(proxyForm.port) }) });
      setProxyForm({ name: "", protocol: "http", host: "", port: "", username: "", password: "", provider: "", tags: "", country: "", asn: "" });
    }, "Proxy endpoint added.");
  };

  const filteredAudit = audit.filter((event) => {
    const needle = auditQuery.trim().toLowerCase();
    if (!needle) return true;
    return `${event.actor} ${event.action} ${event.entity_type} ${event.entity_id || ""}`.toLowerCase().includes(needle);
  });

  const renderUserRows = (user: any) => {
    const custom = Array.isArray(user.permissions);
    const draft = permissionDrafts[user.id] || user.effective_permissions || [];
    const owned = user.owned || {};
    const ownedTotal = (owned.sources || 0) + (owned.jobs || 0) + (owned.channels || 0);
    return (
      <div className="team-member-card" key={user.id}>
        <div className="team-member-main">
          <div>
            <strong>{user.display_name || user.username}</strong> <span className="small muted mono">@{user.username}</span>
            {user.email && <div className="small muted">{user.email}</div>}
            {ownedTotal > 0 && <div className="small muted">Owns {countLabel(owned.sources || 0, "source")} · {countLabel(owned.jobs || 0, "job")} · {countLabel(owned.channels || 0, "channel")}</div>}
          </div>
          <div className="team-member-badges">
            <span className={`badge ${user.enabled ? "green" : "red"}`}>{user.enabled ? "active" : "disabled"}</span>
            <span className="small muted">{user.auth_source}</span>
          </div>
        </div>
        <div className="row" style={{ marginTop: ".55rem", alignItems: "flex-end" }}>
          <label>Role
            <select aria-label={`Role for ${user.username}`} value={user.role} disabled={busy || user.id === session?.uid} onChange={(e) => run(async () => { await api(`/api/v1/users/${user.id}`, { method: "PATCH", body: JSON.stringify({ role: e.target.value }) }); }, "User role updated.")}>
              <option value="viewer">viewer</option><option value="operator">operator</option><option value="admin">admin</option>
            </select>
          </label>
          {user.id !== session?.uid && (
            <div className="row" style={{ gap: ".35rem" }}>
              <button className="btn btn-small" type="button" disabled={busy} onClick={() => run(async () => { await api(`/api/v1/users/${user.id}`, { method: "PATCH", body: JSON.stringify({ enabled: !user.enabled }) }); }, user.enabled ? "User disabled." : "User enabled.")}>{user.enabled ? "Disable" : "Enable"}</button>
              {user.enabled && ownedTotal > 0 && <button className="btn btn-small" type="button" disabled={busy} onClick={() => run(async () => { const result = await api<any>(`/api/v1/users/${user.id}/handover`, { method: "POST", body: JSON.stringify({}) }); setNotice(`Transferred ${countLabel(result.transferred?.sources || 0, "source")}, ${countLabel(result.transferred?.jobs || 0, "job")}, ${countLabel(result.transferred?.channels || 0, "channel")} to ${result.to_user}.`); }, "")}>Transfer to me</button>}
              {user.enabled && <button className="btn btn-small" type="button" disabled={busy} onClick={() => setDialogUser({ user, type: "deprovision" })}>Deprovision</button>}
              <button className="btn btn-small danger" type="button" disabled={busy} onClick={() => setDialogUser({ user, type: "delete" })}>Delete</button>
            </div>
          )}
        </div>
        <details className="permission-details">
          <summary className="small">Permissions ({custom ? "custom" : "role defaults"}) · {(user.effective_permissions || []).length} granted</summary>
          <div className="permission-grid">
            {PERMISSION_OPTIONS.map((permission) => (
              <label key={permission.id} className="permission-option">
                <input type="checkbox" checked={draft.includes(permission.id)} disabled={busy} onChange={() => setPermissionDrafts((current) => {
                  const selected = current[user.id] || user.effective_permissions || [];
                  const next = selected.includes(permission.id) ? selected.filter((item: string) => item !== permission.id) : [...selected, permission.id];
                  return { ...current, [user.id]: next };
                })} />
                <span>{permission.label}<span className="small muted mono"> {permission.id}</span></span>
              </label>
            ))}
          </div>
          <div className="row" style={{ marginTop: ".65rem" }}>
            <button className="btn primary btn-small" type="button" disabled={busy} onClick={() => run(async () => { await api(`/api/v1/users/${user.id}`, { method: "PATCH", body: JSON.stringify({ permissions: draft }) }); }, "User permissions updated.")}>Save permissions</button>
            <button className="btn btn-small" type="button" disabled={busy || !custom} onClick={() => run(async () => { await api(`/api/v1/users/${user.id}`, { method: "PATCH", body: JSON.stringify({ permissions: null }) }); }, "User permissions reset to role defaults.")}>Reset to role defaults</button>
          </div>
        </details>
      </div>
    );
  };

  return (
    <>
      <header className="page-head">
        <div>
          <h1>Settings</h1>
          <p>Account, agents, team access, proxy endpoints and audit history for this workspace.</p>
          <div className="docs-links">
            <Link href="/settings/workspaces">Workspaces &amp; members</Link>
            <a href={docsHref("mcp")} target="_blank" rel="noreferrer">Connect an agent</a>
            <a href={docsHref("team-and-access")} target="_blank" rel="noreferrer">Team, SSO &amp; egress</a>
          </div>
        </div>
      </header>
      {error && <div className="error" role="alert">{error}</div>}
      {notice && <div className="success" role="status" aria-live="polite">{notice}</div>}
      {showLoading ? (
        <SkeletonSettings label="Loading account, team and egress settings…" />
      ) : (
        <>
          <nav className="settings-tabs" aria-label="Settings sections">
            {TABS.map(([id, label]) => (
              <button key={id} type="button" className={panel === id ? "active" : ""} aria-current={panel === id ? "page" : undefined} onClick={() => selectPanel(id)}>{label}</button>
            ))}
          </nav>

          {panel === "account" && (
            <div className="settings-grid">
              <section className="panel">
                <div className="panel-head"><h2>Account</h2></div>
                <p className="small">Signed in as <strong>{session?.display_name || session?.user}</strong> <span className="muted">(@{session?.user})</span></p>
                <p className="small muted">Active workspace: <strong>{session?.workspace_name || "Wraith"}</strong> <span className="mono">({session?.workspace_slug || "default"})</span></p>
                <p className="muted small">Role in this workspace: <span className="role-tag">{session?.role}</span>{isInstanceAdmin ? " · instance admin" : ""}. Sources, jobs, runs, items, channels, delivery logs, tokens, invites and audit events are isolated per workspace. <Link href="/settings/workspaces">Manage workspaces</Link>.</p>
                <div className="permission-tags">
                  {(session?.permissions || []).map((permission: string) => <span className="permission-chip" key={permission}>{PERMISSION_LABELS[permission] || permission}</span>)}
                </div>
              </section>
              <section className="panel">
                <div className="panel-head"><h2>MCP endpoint</h2><Link href="/connect">Connect an agent</Link></div>
                <p className="mono small mcp-endpoint">{mcp?.url || "…"}</p>
                <p className="small muted">
                  {ready ? "Connected and accepting agent requests with OAuth or personal tokens." : "Your agents can't reach Wraith yet. Open Connect to test the connection and follow the setup guide."}
                </p>
                <p className="muted small">MCP is the primary interface. OAuth-capable clients can sign in through Wraith (including SSO); static-header clients use personal tokens. Use this UI for verification, exports and manual edits.</p>
              </section>
            </div>
          )}

          {panel === "tokens" && (
            <div className="settings-grid">
              <section className="panel">
                <div className="panel-head"><h2>Your MCP access tokens</h2><span className="panel-note">{tokens.filter((t: any) => !t.revoked_at).length} active</span></div>
                <p className="muted small">Every MCP client authenticates with a personal account token; there is no shared server token. Tokens inherit your role in the selected workspace, can be narrowed, and can be revoked here. The value is shown once.</p>
                <div className="inline-form">
                  <label>Label<input value={tokenLabel} onChange={(e) => setTokenLabel(e.target.value)} placeholder="Laptop / agent" /></label>
                  <label>Role<select value={tokenRole} onChange={(e) => setTokenRole(e.target.value)}>
                    <option value="">Inherit my role</option><option value="viewer">viewer</option>{canOperate && <option value="operator">operator</option>}{canOperate && <option value="admin">admin</option>}
                  </select></label>
                  <label>Workspace<select value={tokenWorkspace} onChange={(e) => setTokenWorkspace(e.target.value)}>
                    <option value="">This workspace ({session?.workspace_name || "active"})</option><option value="all">All my workspaces</option>
                  </select></label>
                  <button className="btn primary" type="button" disabled={busy} onClick={() => run(async () => {
                    const data = await api<any>("/api/v1/tokens", { method: "POST", body: JSON.stringify({ label: tokenLabel, role_override: tokenRole || null, all_workspaces: tokenWorkspace === "all" }) });
                    setNewToken(data.token);
                  }, "MCP token created.")}>Create token</button>
                </div>
                {newToken && (
                  <div className="token-created-panel" role="status" aria-live="polite">
                    <div className="row" style={{ justifyContent: "space-between", alignItems: "center" }}>
                      <strong>Copy this token now — it will not be shown again</strong>
                      <div className="row">
                        <CopyTokenButton value={newToken} />
                        <button className="btn btn-small" type="button" onClick={() => setNewToken("")}>Dismiss</button>
                      </div>
                    </div>
                    <div className="token-created mono">{newToken}</div>
                  </div>
                )}
                {tokens.length > 0 ? (
                  <table className="table responsive-table" style={{ marginTop: ".9rem" }}>
                    <thead><tr><th>Label</th><th>Prefix</th><th>Role</th><th>Workspace</th><th>Last used</th><th>Actions</th></tr></thead>
                    <tbody>
                      {tokens.map((token: any) => (
                        <tr key={token.id}>
                          <td data-label="Label">{token.label} {token.revoked_at && <span className="badge red">revoked</span>}</td>
                          <td data-label="Prefix" className="mono small">{token.prefix}</td>
                          <td data-label="Role" className="small">{token.role_override || "inherit"}{token.expires_at ? <div className="small muted">expires {formatDateTime(token.expires_at)}</div> : null}</td>
                          <td data-label="Workspace" className="small">{token.workspace_id ? `#${token.workspace_id}` : "All workspaces"}</td>
                          <td data-label="Last used" className="muted small">{token.last_used_at ? formatDateTime(token.last_used_at) : "never"}</td>
                          <td data-label="Actions">{!token.revoked_at && <button className="btn btn-small" type="button" disabled={busy} onClick={() => run(async () => { await api(`/api/v1/tokens/${token.id}`, { method: "DELETE" }); }, "Token revoked.")}>Revoke</button>}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                ) : <p className="muted small" style={{ marginTop: ".9rem" }}>No personal tokens yet. Create one to connect an agent.</p>}
              </section>
            </div>
          )}

          {panel === "team" && (
            <div className="settings-grid">
              {isInstanceAdmin && (
                <section className="panel">
                  <div className="panel-head"><h2>Team users &amp; permissions</h2><span className="panel-note">{countLabel(users.length, "user")}</span></div>
                  <p className="muted small">Local and SSO accounts share this workspace. Each user has a role baseline and optional custom permissions; tokens and MCP OAuth inherit effective permissions. {providers?.sso_enabled ? `SSO is enabled (${providers.button_label}) and syncs roles from IdP groups.` : "SSO isn't configured yet — ask your instance operator to connect an identity provider."}</p>
                  <div className="team-list">{users.map(renderUserRows)}</div>
                  <div className="inline-form">
                    <label>Username<input value={userForm.username} onChange={(e) => setUserForm({ ...userForm, username: e.target.value })} autoComplete="off" /></label>
                    <label>Display name<input value={userForm.display_name} onChange={(e) => setUserForm({ ...userForm, display_name: e.target.value })} /></label>
                    <label>Password<input type="password" value={userForm.password} onChange={(e) => setUserForm({ ...userForm, password: e.target.value })} autoComplete="new-password" aria-describedby="new-user-password-hint" /><span id="new-user-password-hint" className="field-hint">At least 8 characters.</span></label>
                    <label>Role<select value={userForm.role} onChange={(e) => setUserForm({ ...userForm, role: e.target.value })}><option value="viewer">viewer</option><option value="operator">operator</option><option value="admin">admin</option></select></label>
                    <button className="btn primary" type="button" disabled={busy} onClick={createUser}>Add user</button>
                  </div>
                  {userFormError && <div className="field-error" role="alert" style={{ marginTop: ".45rem" }}>{userFormError}</div>}
                </section>
              )}

              {isInstanceAdmin && (
                <section className="panel">
                  <div className="panel-head"><h2>Team invitations</h2><span className="panel-note">{invites.filter((i: any) => i.active).length} active</span></div>
                  <p className="muted small">Invite links can be accepted locally or matched by verified email when teammates sign in with SSO. {providers?.sso_enabled ? "SSO is enabled; invited emails receive their invited role on first SSO sign-in." : "SSO isn't configured; invitees create a local account with the invited role."}</p>
                  <div className="inline-form">
                    <label>Email (optional)<input type="email" value={inviteEmail} onChange={(e) => setInviteEmail(e.target.value)} placeholder="teammate@example.com" /></label>
                    <label>Role<select value={inviteRole} onChange={(e) => setInviteRole(e.target.value)}><option value="viewer">viewer</option><option value="operator">operator</option><option value="admin">admin</option></select></label>
                    <button className="btn primary" type="button" disabled={busy} onClick={() => run(async () => { const data = await api<any>("/api/v1/invites", { method: "POST", body: JSON.stringify({ email: inviteEmail || null, role: inviteRole }) }); setNewInvite(data); setInviteEmail(""); }, "Invitation created.")}>Create invite link</button>
                  </div>
                  {newInvite && (
                    <div className="secret-panel token-created-panel" style={{ marginTop: ".7rem" }}>
                      <div className="row" style={{ justifyContent: "space-between", alignItems: "center", gap: ".6rem", flexWrap: "wrap" }}>
                        <span className="small">Copy this one-time invite link now:</span>
                        <button className="btn btn-small" type="button" onClick={() => { navigator.clipboard?.writeText(newInvite.url); }}>Copy link</button>
                      </div>
                      <div className="mono small" style={{ marginTop: ".4rem", overflowWrap: "anywhere" }}>{newInvite.url}</div>
                    </div>
                  )}
                  {invites.length > 0 && (
                    <table className="table responsive-table" style={{ marginTop: ".8rem" }}>
                      <thead><tr><th>Invite</th><th>Role</th><th>Status</th><th>Expires</th><th>Actions</th></tr></thead>
                      <tbody>
                        {invites.map((invite: any) => (
                          <tr key={invite.id}>
                            <td data-label="Invite">{invite.email || "Open link"}{invite.accepted_by && <div className="small muted">accepted by {invite.accepted_by}</div>}</td>
                            <td data-label="Role" className="small">{invite.role}</td>
                            <td data-label="Status"><span className={`badge ${invite.active ? "green" : ""}`}>{invite.used_at ? "used" : invite.active ? "active" : "expired"}</span></td>
                            <td data-label="Expires" className="small muted">{formatDateTime(invite.expires_at)}</td>
                            <td data-label="Actions">{invite.active && <button className="btn btn-small" type="button" disabled={busy} onClick={() => run(async () => { await api(`/api/v1/invites/${invite.id}`, { method: "DELETE" }); if (newInvite?.invite?.id === invite.id) setNewInvite(null); }, "Invitation revoked.")}>Revoke</button>}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  )}
                </section>
              )}

              {isInstanceAdmin && (
                <section className="panel">
                  <div className="panel-head"><h2>Offboarding &amp; orphaned resources</h2><span className="panel-note">{orphans?.total || 0} orphaned</span></div>
                  <p className="muted small">Disabled users keep owned resources until they are handed over. Use Transfer on a user row, or Deprovision to disable the account, remove workspace memberships and hand resources to each workspace owner. Historical runs and results are kept intact across handover.</p>
                  {orphans && orphans.total > 0 ? (
                    <>
                      <p className="small">Sources: {orphans.counts?.sources || 0} · Jobs: {orphans.counts?.jobs || 0} · Channels: {orphans.counts?.channels || 0}</p>
                      <table className="table responsive-table">
                        <thead><tr><th>Type</th><th>Resource</th><th>Owner</th></tr></thead>
                        <tbody>
                          {(["sources", "jobs", "channels"] as const).flatMap((kind) => (orphans.orphaned?.[kind] || []).map((row: any) => (
                            <tr key={`${kind}-${row.id}`}>
                              <td data-label="Type" className="small">{kind.slice(0, -1)}</td>
                              <td data-label="Resource">{row.name} <span className="small muted">workspace #{row.workspace_id}</span></td>
                              <td data-label="Owner" className="small muted">{row.owner_exists ? `user #${row.owner_id} (disabled)` : "missing owner"}</td>
                            </tr>
                          )))}
                        </tbody>
                      </table>
                    </>
                  ) : <p className="muted small">No resources are owned by disabled users.</p>}
                </section>
              )}
            </div>
          )}

          {panel === "proxies" && isInstanceAdmin && (
            <div className="settings-grid">
              <section className="panel">
                <div className="panel-head"><h2>Proxy pool</h2><span className="panel-note">{proxies.length} endpoints{proxySummary ? ` · ${proxySummary.healthy} healthy · avg health ${proxySummary.avg_health}` : ""}</span></div>
                <p className="muted small">Only add vetted proxies you are authorised to use. Wraith ships no free proxy lists and never bundles public/free proxies. Check the provider&apos;s IP provenance/consent, terms, data logging, geography and applicable law before enabling a proxy. Sources set to <strong>Vetted proxy pool</strong> rotate through health-scored endpoints (respecting cool-downs), can filter by provider/tag/country/ASN, fail closed, and never silently fall back to Tor or direct.</p>
                {proxies.length === 0 ? <p className="muted small">No proxy endpoints configured.</p> : (
                  <table className="table responsive-table">
                    <thead><tr><th>Name / provider</th><th>Endpoint</th><th>Geo / ASN</th><th>Health</th><th>Status / checked</th><th>Actions</th></tr></thead>
                    <tbody>
                      {proxies.map((proxy) => (
                        <tr key={proxy.id}>
                          <td data-label="Name / provider">{proxy.name}<div className="small muted">{proxy.provider || "provider not set"}{proxy.tags?.length ? ` · ${proxy.tags.join(", ")}` : ""}</div><div className="small muted">{proxy.username ? `${proxy.username}@` : ""}{proxy.protocol}</div></td>
                          <td data-label="Endpoint" className="mono small">{proxy.host}:{proxy.port}</td>
                          <td data-label="Geo / ASN" className="small">{proxy.country || "—"}<div className="small muted">{proxy.asn || "ASN not set"}</div></td>
                          <td data-label="Health" className="small"><span className={`badge ${proxy.health_score >= 70 ? "green" : proxy.health_score < 30 ? "red" : "amber"}`}>{proxy.health_score}/100</span><div className="small muted">{proxy.success_rate != null ? `${Math.round(proxy.success_rate * 100)}% success` : "no samples"}{proxy.cooldown_active ? " · cooling down" : ""}</div></td>
                          <td data-label="Status / checked"><span className={`badge ${proxy.last_status === "ok" ? "green" : proxy.last_status === "error" ? "red" : ""}`}>{proxy.last_status}</span>{proxy.last_latency_ms != null && <span className="small muted"> {proxy.last_latency_ms} ms</span>}{proxy.last_error && <div className="small muted">{proxy.last_error}</div>}<div className="small muted">{proxy.last_checked_at ? formatDateTime(proxy.last_checked_at) : "never checked"}{proxy.cooldown_until && proxy.cooldown_active ? ` · cooldown until ${formatDateTime(proxy.cooldown_until)}` : ""}</div></td>
                          <td data-label="Actions"><div className="row" style={{ gap: ".3rem" }}><button className="btn btn-small" type="button" disabled={busy} onClick={() => run(async () => { const r = await api<any>(`/api/v1/proxies/${proxy.id}/test`, { method: "POST" }); if (r.proxy?.last_status !== "ok") throw new Error(r.proxy?.last_error || "Proxy test failed."); }, "Proxy is reachable.")}>Test</button><button className="btn btn-small danger" type="button" disabled={busy} onClick={() => run(async () => { await api(`/api/v1/proxies/${proxy.id}`, { method: "DELETE" }); }, "Proxy removed.")}>Delete</button></div></td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
                <details className="advanced-fields" style={{ marginTop: ".8rem" }}>
                  <summary>Add a proxy endpoint</summary>
                  <div className="inline-form">
                    <label>Name<input value={proxyForm.name} onChange={(e) => setProxyForm({ ...proxyForm, name: e.target.value })} placeholder="Vetted EU 1" /></label>
                    <label>Provider<input value={proxyForm.provider} onChange={(e) => setProxyForm({ ...proxyForm, provider: e.target.value })} placeholder="Bright Data / internal" /></label>
                    <label>Tags<input value={proxyForm.tags} onChange={(e) => setProxyForm({ ...proxyForm, tags: e.target.value })} placeholder="eu, residential, sticky" /></label>
                    <label>Country<input value={proxyForm.country} onChange={(e) => setProxyForm({ ...proxyForm, country: e.target.value })} placeholder="DE" maxLength={3} /></label>
                    <label>ASN<input value={proxyForm.asn} onChange={(e) => setProxyForm({ ...proxyForm, asn: e.target.value })} placeholder="AS3320 Deutsche Telekom" /></label>
                    <label>Protocol<select value={proxyForm.protocol} onChange={(e) => setProxyForm({ ...proxyForm, protocol: e.target.value })}><option value="http">http</option><option value="https">https</option><option value="socks5">socks5</option></select></label>
                    <label>Host<input value={proxyForm.host} onChange={(e) => setProxyForm({ ...proxyForm, host: e.target.value })} placeholder="proxy.example.com" /></label>
                    <label>Port<input type="number" value={proxyForm.port} onChange={(e) => setProxyForm({ ...proxyForm, port: e.target.value })} placeholder="3128" /></label>
                    <label>Username<input value={proxyForm.username} onChange={(e) => setProxyForm({ ...proxyForm, username: e.target.value })} autoComplete="off" /></label>
                    <label>Password<input type="password" value={proxyForm.password} onChange={(e) => setProxyForm({ ...proxyForm, password: e.target.value })} autoComplete="new-password" /></label>
                    <button className="btn primary" type="button" disabled={busy} onClick={createProxy}>Add proxy</button>
                  </div>
                  {proxyFormError && <div className="field-error" role="alert" style={{ marginTop: ".45rem" }}>{proxyFormError}</div>}
                </details>
              </section>
            </div>
          )}

          {panel === "audit" && (
            <div className="settings-grid">
              <section className="panel">
                <div className="panel-head"><h2>Audit log</h2><span className="panel-note">{filteredAudit.length} of {audit.length}</span></div>
                <div className="row data-filters">
                  <label className="search-field" style={{ flex: "1 1 260px" }}>
                    <input value={auditQuery} onChange={(e) => setAuditQuery(e.target.value)} placeholder="Filter by actor, action, entity…" aria-label="Filter audit log" />
                  </label>
                </div>
                {filteredAudit.length === 0 ? <p className="muted small">No audit events match this filter.</p> : (
                  <table className="table responsive-table">
                    <thead><tr><th>When</th><th>Actor</th><th>Action</th><th>Entity</th></tr></thead>
                    <tbody>
                      {filteredAudit.map((event: any) => (
                        <tr key={event.id}>
                          <td data-label="When" className="muted small">{event.created_at ? formatDateTime(event.created_at) : "—"}</td>
                          <td data-label="Actor" className="small">{event.actor}</td>
                          <td data-label="Action" className="mono small">{event.action}</td>
                          <td data-label="Entity" className="small muted">{event.entity_type}{event.entity_id ? ` #${event.entity_id}` : ""}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </section>
            </div>
          )}
        </>
      )}

      <ConfirmDialog
        open={Boolean(dialogUser)}
        title={dialogUser?.type === "delete" ? `Delete ${dialogUser.user.username}?` : `Deprovision ${dialogUser?.user?.username || "user"}?`}
        confirmLabel={dialogUser?.type === "delete" ? "Delete user" : "Deprovision user"}
        danger
        busy={busy}
        onCancel={() => setDialogUser(null)}
        onConfirm={() => {
          if (!dialogUser) return;
          const { user, type } = dialogUser;
          run(async () => {
            if (type === "delete") {
              const result = await api<any>(`/api/v1/users/${user.id}`, { method: "DELETE" });
              const t = result.transferred || {};
              setDialogUser(null);
              setNotice(result.to_user ? `User deleted. Transferred ${countLabel(t.sources || 0, "source")}, ${countLabel(t.jobs || 0, "job")}, ${countLabel(t.channels || 0, "channel")} to ${result.to_user}.` : "User deleted.");
            } else {
              const result = await api<any>(`/api/v1/users/${user.id}/deprovision`, { method: "POST", body: JSON.stringify({ reason: "admin_offboarding" }) });
              setDialogUser(null);
              setNotice(`User deprovisioned. Handed over resources in ${Object.keys(result.transferred || {}).length} workspace(s).`);
            }
          }, "");
        }}
      >
        {dialogUser?.type === "delete"
          ? `This deletes the account and hands its ${countLabel((dialogUser.user.owned?.sources || 0), "source")}, ${countLabel((dialogUser.user.owned?.jobs || 0), "job")} and ${countLabel((dialogUser.user.owned?.channels || 0), "channel")} to you. Historical runs and results remain intact.`
          : "This disables the account, removes its workspace memberships and hands owned resources to each workspace owner. You can re-enable the user later."}
      </ConfirmDialog>
    </>
  );
}
