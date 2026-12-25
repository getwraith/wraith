"use client";
import Link from "next/link";
import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { docsHref } from "@/lib/docs";
import { formatDateTime } from "@/lib/format";
import { useMinLoading } from "@/lib/useMinLoading";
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

export default function SettingsPage() {
  const [session, setSession] = useState<any>(null);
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
  const [orphans, setOrphans] = useState<any>(null);
  const [newToken, setNewToken] = useState("");
  const [tokenLabel, setTokenLabel] = useState("Agent token");
  const [tokenRole, setTokenRole] = useState("");
  const [tokenWorkspace, setTokenWorkspace] = useState("");
  const [userForm, setUserForm] = useState({ username: "", display_name: "", password: "", role: "viewer" });
  const [proxyForm, setProxyForm] = useState({ name: "", protocol: "http", host: "", port: "", username: "", password: "", provider: "", tags: "", country: "", asn: "" });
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
    if (s?.instance_role === "admin") {
      const [u, px, a, inv, orph] = await Promise.all([
        api<any>("/api/v1/users").catch(() => ({ users: [] })),
        api<any>("/api/v1/proxies").catch(() => ({ proxies: [], summary: null })),
        api<any>("/api/v1/audit?limit=30").catch(() => ({ events: [] })),
        api<any>("/api/v1/invites").catch(() => ({ invites: [] })),
        api<any>("/api/v1/users/orphans").catch(() => null),
      ]);
      setUsers(u.users || []); setOrphans(orph);
      setInvites(inv.invites || []);
      setPermissionDrafts(Object.fromEntries((u.users || []).map((user: any) => [user.id, user.effective_permissions || []])));
      setProxies(px.proxies || []); setProxySummary(px.summary || null); setAudit(a.events || []);
    }
  };

  useEffect(() => {
    load().catch((e) => setError(String(e))).finally(() => setLoading(false));
  }, []);
  const showLoading = useMinLoading(loading, 500);
  const ready = Boolean(mcp?.reachable && mcp?.configured);
  const isAdmin = session?.instance_role === "admin";
  const canOperate = session?.role === "admin" || session?.role === "operator";

  const run = async (action: () => Promise<void>, done = "") => {
    setBusy(true); setError(""); setNotice("");
    try { await action(); if (done) setNotice(done); await load(); }
    catch (e) { setError(String(e)); }
    finally { setBusy(false); }
  };

  return (
    <>
      <header className="page-head">
        <div>
          <h1>Settings</h1>
          <p>Account, team access, MCP tokens, proxy endpoints and audit history.</p>
          <div className="docs-links">
            <a href={docsHref()} target="_blank" rel="noreferrer">Quick start</a>
            <a href={docsHref("mcp")} target="_blank" rel="noreferrer">Connect an agent</a>
            <a href={docsHref("team-and-access")} target="_blank" rel="noreferrer">Team, SSO &amp; egress</a>
            <Link href="/settings/workspaces">Workspaces &amp; members</Link>
          </div>
        </div>
      </header>
      {error && <div className="error" role="alert">{error}</div>}
      {notice && <div className="success" role="status">{notice}</div>}
      {showLoading ? (
        <SkeletonSettings label="Loading account, team and egress settings…" />
      ) : (
        <div className="settings-grid">
          <div className="grid">
            <section className="panel">
              <div className="panel-head"><h2>Account</h2></div>
              <p className="small">Signed in as <strong>{session?.display_name || session?.user}</strong> <span className="muted">({session?.user})</span></p>
              <p className="small muted">Active workspace: <strong>{session?.workspace_name || "Wraith"}</strong> <span className="mono">({session?.workspace_slug || "default"})</span></p>
              <p className="muted small">Role in this workspace: <span className="role-tag">{session?.role}</span>{isAdmin ? " · instance admin" : ""}. Sources, jobs, runs, items, channels, delivery logs, tokens, invites and audit events are isolated per workspace. <Link href="/settings/workspaces">Manage workspaces</Link>.</p>
              {Array.isArray(session?.permissions) && (
                <div className="permission-tags">
                  {session.permissions.map((permission: string) => <span className="badge" key={permission}>{permission}</span>)}
                </div>
              )}
            </section>
            <section className="panel">
              <div className="panel-head"><h2>MCP</h2><Link href="/connect">Connect an agent</Link></div>
              <p className="mono small mcp-endpoint">{mcp?.url || "…"}</p>
              <p className="small muted">
                {ready ? "Connected and accepting agent requests with OAuth or personal tokens." : "MCP service is not reachable."}
              </p>
              <p className="muted small">MCP is the primary interface. OAuth-capable clients can sign in through Wraith (including SSO); static-header clients use personal tokens. The web UI is for checking state, exports and manual edits.</p>
            </section>
          </div>

          <section className="panel">
            <div className="panel-head"><h2>Your MCP access tokens</h2><span className="panel-note">{tokens.filter((t) => !t.revoked_at).length} active</span></div>
            <p className="muted small">Every MCP client authenticates with a personal account token; there is no shared server token. Tokens inherit the owner&apos;s RBAC role (viewer tokens are read-only), are scoped to one workspace unless you allow all your workspaces, can optionally be narrowed, and can be revoked here. The value is shown once.</p>
            <div className="inline-form">
              <label>Label<input value={tokenLabel} onChange={(e) => setTokenLabel(e.target.value)} placeholder="Laptop / agent" /></label>
              <label>Role<select value={tokenRole} onChange={(e) => setTokenRole(e.target.value)}>
                <option value="">Inherit my role</option>
                <option value="viewer">viewer</option>
                {canOperate && <option value="operator">operator</option>}
                {isAdmin && <option value="admin">admin</option>}
              </select></label>
              <label>Workspace<select value={tokenWorkspace} onChange={(e) => setTokenWorkspace(e.target.value)}>
                <option value="">This workspace ({session?.workspace_name || "active"})</option>
                <option value="all">All my workspaces</option>
              </select></label>
              <button className="btn primary" disabled={busy} onClick={() => run(async () => {
                const data = await api<any>("/api/v1/tokens", { method: "POST", body: JSON.stringify({ label: tokenLabel, role_override: tokenRole || null, all_workspaces: tokenWorkspace === "all" }) });
                setNewToken(data.token);
              }, "MCP token created.")}>Create token</button>
            </div>
            {newToken && <div className="token-created">Copy now — it will not be shown again:<br />{newToken}</div>}
            {tokens.length > 0 && (
              <table className="table" style={{ marginTop: ".9rem" }}>
                <thead><tr><th>Label</th><th>Prefix</th><th>Role</th><th>Last used</th><th></th></tr></thead>
                <tbody>
                  {tokens.map((token) => (
                    <tr key={token.id}>
                      <td>{token.label} {token.revoked_at && <span className="badge red">revoked</span>}</td>
                      <td className="mono small">{token.prefix}</td>
                      <td className="small">{token.role_override || "inherit"}{token.expires_at ? <div className="small muted">expires {formatDateTime(token.expires_at)}</div> : null}</td>
                      <td className="muted small">{token.last_used_at ? formatDateTime(token.last_used_at) : "never"}</td>
                      <td>{!token.revoked_at && <button className="btn btn-small" disabled={busy} onClick={() => run(async () => { await api(`/api/v1/tokens/${token.id}`, { method: "DELETE" }); }, "Token revoked.")}>Revoke</button>}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </section>

          {isAdmin && (
            <>
              <section className="panel">
                <div className="panel-head"><h2>Team users &amp; permissions</h2><span className="panel-note">{users.length} users</span></div>
                <p className="muted small">Local and SSO accounts share one workspace. Each user has a role baseline and optional custom permissions; tokens and MCP OAuth inherit the user&apos;s effective permissions. SSO {providers?.sso_enabled ? `is enabled (${providers.button_label}) and syncs roles from IdP groups.` : "is not configured; set OIDC_* variables to enable it."}</p>
                <table className="table">
                  <thead><tr><th>User</th><th>Role</th><th>Source</th><th>Status</th><th></th></tr></thead>
                  <tbody>
                    {users.map((user) => (
                      <UserRows
                        key={user.id}
                        user={user}
                        busy={busy}
                        isSelf={user.id === session?.uid}
                        draft={permissionDrafts[user.id] || user.effective_permissions || []}
                        onToggle={(permission) => setPermissionDrafts((current) => {
                          const selected = current[user.id] || user.effective_permissions || [];
                          const next = selected.includes(permission) ? selected.filter((item: string) => item !== permission) : [...selected, permission];
                          return { ...current, [user.id]: next };
                        })}
                        onSave={() => run(async () => {
                          await api(`/api/v1/users/${user.id}`, { method: "PATCH", body: JSON.stringify({ permissions: permissionDrafts[user.id] || [] }) });
                        }, "User permissions updated.")}
                        onReset={() => run(async () => {
                          await api(`/api/v1/users/${user.id}`, { method: "PATCH", body: JSON.stringify({ permissions: null }) });
                        }, "User permissions reset to role defaults.")}
                        onRole={(role) => run(async () => { await api(`/api/v1/users/${user.id}`, { method: "PATCH", body: JSON.stringify({ role }) }); }, "User role updated.")}
                        onToggleEnabled={() => run(async () => { await api(`/api/v1/users/${user.id}`, { method: "PATCH", body: JSON.stringify({ enabled: !user.enabled }) }); }, user.enabled ? "User disabled." : "User enabled.")}
                        users={users}
                        onHandover={(targetId) => run(async () => {
                          const result = await api<any>(`/api/v1/users/${user.id}/handover`, { method: "POST", body: JSON.stringify({ to_user_id: targetId }) });
                          const t = result.transferred || {};
                          setNotice(`Transferred ${t.sources || 0} source(s), ${t.jobs || 0} job(s), ${t.channels || 0} channel(s) to ${result.to_user}.`);
                        })}
                        onDeprovision={() => run(async () => {
                          if (!confirm(`Deprovision ${user.username}? They will be disabled, removed from workspaces and their resources handed to each workspace owner.`)) return;
                          const result = await api<any>(`/api/v1/users/${user.id}/deprovision`, { method: "POST", body: JSON.stringify({ reason: "admin_offboarding" }) });
                          setNotice(`User deprovisioned. Handed over resources in ${Object.keys(result.transferred || {}).length} workspace(s).`);
                        })}
                        onDelete={() => {
                          const owned = user.owned || {};
                          const total = (owned.sources || 0) + (owned.jobs || 0) + (owned.channels || 0);
                          if (!confirm(`Delete ${user.username}?${total ? ` Their ${total} owned resource(s) will be handed over to you.` : ""}`)) return;
                          run(async () => {
                            const result = await api<any>(`/api/v1/users/${user.id}`, { method: "DELETE" });
                            const t = result.transferred || {};
                            if (result.to_user) setNotice(`User deleted. Transferred ${t.sources || 0} source(s), ${t.jobs || 0} job(s), ${t.channels || 0} channel(s) to ${result.to_user}.`);
                          }, user.enabled ? "User deleted and resources handed over." : "User deleted and resources handed over.");
                        }}
                      />
                    ))}
                  </tbody>
                </table>
                <div className="inline-form">
                  <label>Username<input value={userForm.username} onChange={(e) => setUserForm({ ...userForm, username: e.target.value })} autoComplete="off" /></label>
                  <label>Display name<input value={userForm.display_name} onChange={(e) => setUserForm({ ...userForm, display_name: e.target.value })} /></label>
                  <label>Password<input type="password" value={userForm.password} onChange={(e) => setUserForm({ ...userForm, password: e.target.value })} autoComplete="new-password" /></label>
                  <label>Role<select value={userForm.role} onChange={(e) => setUserForm({ ...userForm, role: e.target.value })}><option value="viewer">viewer</option><option value="operator">operator</option><option value="admin">admin</option></select></label>
                  <button className="btn primary" disabled={busy || !userForm.username || userForm.password.length < 8} onClick={() => run(async () => {
                    await api("/api/v1/users", { method: "POST", body: JSON.stringify(userForm) });
                    setUserForm({ username: "", display_name: "", password: "", role: "viewer" });
                  }, "User created.")}>Add user</button>
                </div>
              </section>

              <section className="panel">
                <div className="panel-head"><h2>Team invitations</h2><span className="panel-note">{invites.filter((i) => i.active).length} active</span></div>
                <p className="muted small">Invite links can be accepted locally or matched by verified email when teammates sign in with SSO. {providers?.sso_enabled ? "SSO is enabled; invited emails receive their invited role on first SSO sign-in." : "SSO is not configured; invitees create a local account with the invited role."}</p>
                <div className="inline-form">
                  <label>Email (optional)<input type="email" value={inviteEmail} onChange={(e) => setInviteEmail(e.target.value)} placeholder="teammate@example.com" /></label>
                  <label>Role<select value={inviteRole} onChange={(e) => setInviteRole(e.target.value)}><option value="viewer">viewer</option><option value="operator">operator</option><option value="admin">admin</option></select></label>
                  <button className="btn primary" disabled={busy} onClick={() => run(async () => {
                    const data = await api<any>("/api/v1/invites", { method: "POST", body: JSON.stringify({ email: inviteEmail || null, role: inviteRole }) });
                    setNewInvite(data); setInviteEmail("");
                  }, "Invitation created.")}>Create invite link</button>
                </div>
                {newInvite && (
                  <div className="secret-panel" style={{ marginTop: ".7rem", padding: ".65rem .75rem", border: "1px solid rgba(231,179,90,.35)", borderRadius: 8 }}>
                    <div className="row" style={{ justifyContent: "space-between", alignItems: "center", gap: ".6rem", flexWrap: "wrap" }}>
                      <span className="small">Copy this one-time invite link now:</span>
                      <button className="btn btn-small" onClick={() => { navigator.clipboard?.writeText(newInvite.url); }}>Copy link</button>
                    </div>
                    <div className="mono small" style={{ marginTop: ".4rem", overflowWrap: "anywhere" }}>{newInvite.url}</div>
                  </div>
                )}
                {invites.length > 0 && (
                  <table className="table" style={{ marginTop: ".8rem" }}>
                    <thead><tr><th>Invite</th><th>Role</th><th>Status</th><th>Expires</th><th></th></tr></thead>
                    <tbody>
                      {invites.map((invite) => (
                        <tr key={invite.id}>
                          <td>{invite.email || <span className="muted">Open link</span>}{invite.accepted_by && <div className="small muted">accepted by {invite.accepted_by}</div>}</td>
                          <td className="small">{invite.role}</td>
                          <td><span className={`badge ${invite.active ? "green" : ""}`}>{invite.used_at ? "used" : invite.active ? "active" : "expired"}</span></td>
                          <td className="small muted">{formatDateTime(invite.expires_at)}</td>
                          <td>{invite.active && <button className="btn btn-small" disabled={busy} onClick={() => run(async () => { await api(`/api/v1/invites/${invite.id}`, { method: "DELETE" }); if (newInvite?.invite?.id === invite.id) setNewInvite(null); }, "Invitation revoked.")}>Revoke</button>}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </section>

              <section className="panel">
                <div className="panel-head"><h2>Proxy pool</h2><span className="panel-note">{proxies.length} endpoints{proxySummary ? ` · ${proxySummary.healthy} healthy · avg health ${proxySummary.avg_health}` : ""}</span></div>
                <p className="muted small">Only add vetted proxies you are authorised to use. Wraith ships no free proxy lists and never bundles public/free proxies. Check the provider&apos;s IP provenance/consent, terms, data logging, geography and applicable law before enabling a proxy. Sources set to <strong>Vetted proxy pool</strong> rotate through health-scored endpoints (respecting cool-downs), can filter by provider/tag/country/ASN, fail closed, and never silently fall back to Tor or direct.</p>
                {proxies.length === 0 ? <p className="muted small">No proxy endpoints configured.</p> : (
                  <table className="table">
                    <thead><tr><th>Name / provider</th><th>Endpoint</th><th>Geo / ASN</th><th>Health</th><th>Status / checked</th><th></th></tr></thead>
                    <tbody>
                      {proxies.map((proxy) => (
                        <tr key={proxy.id}>
                          <td>{proxy.name}<div className="small muted">{proxy.provider || "provider not set"}{proxy.tags?.length ? ` · ${proxy.tags.join(", ")}` : ""}</div><div className="small muted">{proxy.username ? `${proxy.username}@` : ""}{proxy.protocol}</div></td>
                          <td className="mono small">{proxy.host}:{proxy.port}</td>
                          <td className="small">{proxy.country || "—"}<div className="small muted">{proxy.asn || "ASN not set"}</div></td>
                          <td className="small"><span className={`badge ${proxy.health_score >= 70 ? "green" : proxy.health_score < 30 ? "red" : "amber"}`}>{proxy.health_score}/100</span><div className="small muted">{proxy.success_rate != null ? `${Math.round(proxy.success_rate * 100)}% success` : "no samples"}{proxy.cooldown_active ? " · cooling down" : ""}</div></td>
                          <td><span className={`badge ${proxy.last_status === "ok" ? "green" : proxy.last_status === "error" ? "red" : ""}`}>{proxy.last_status}</span>{proxy.last_latency_ms != null && <span className="small muted"> {proxy.last_latency_ms} ms</span>}{proxy.last_error && <div className="small muted">{proxy.last_error}</div>}<div className="small muted">{proxy.last_checked_at ? formatDateTime(proxy.last_checked_at) : "never checked"}{proxy.cooldown_until && proxy.cooldown_active ? ` · cooldown until ${formatDateTime(proxy.cooldown_until)}` : ""}</div></td>
                          <td className="row">
                            <button className="btn btn-small" disabled={busy} onClick={() => run(async () => { const r = await api<any>(`/api/v1/proxies/${proxy.id}/test`, { method: "POST" }); if (r.proxy?.last_status !== "ok") throw new Error(r.proxy?.last_error || "Proxy test failed."); }, "Proxy is reachable.")}>Test</button>
                            <button className="btn btn-small" disabled={busy} onClick={() => run(async () => { await api(`/api/v1/proxies/${proxy.id}`, { method: "DELETE" }); }, "Proxy removed.")}>Delete</button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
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
                  <button className="btn primary" disabled={busy || !proxyForm.name || !proxyForm.host || !proxyForm.port} onClick={() => run(async () => {
                    const tags = proxyForm.tags.split(",").map((tag) => tag.trim()).filter(Boolean);
                    const { tags: _tags, ...rest } = proxyForm;
                    await api("/api/v1/proxies", { method: "POST", body: JSON.stringify({ ...rest, tags, port: Number(proxyForm.port) }) });
                    setProxyForm({ name: "", protocol: "http", host: "", port: "", username: "", password: "", provider: "", tags: "", country: "", asn: "" });
                  }, "Proxy endpoint added.")}>Add proxy</button>
                </div>
              </section>

              <section className="panel">
                <div className="panel-head"><h2>Offboarding &amp; orphaned resources</h2><span className="panel-note">{orphans?.total || 0} orphaned</span></div>
                <p className="muted small">Disabled users keep owned resources until they are handed over. Use the transfer picker on a user row to choose any active target, or deprovision the account to disable it and hand resources to each workspace owner. Historical runs and results are kept intact across handover.</p>
                {orphans && orphans.total > 0 ? (
                  <>
                    <p className="small">Sources: {orphans.counts?.sources || 0} · Jobs: {orphans.counts?.jobs || 0} · Channels: {orphans.counts?.channels || 0}</p>
                    <table className="table">
                      <thead><tr><th>Type</th><th>Resource</th><th>Owner</th></tr></thead>
                      <tbody>
                        {(["sources", "jobs", "channels"] as const).flatMap((kind) => (orphans.orphaned?.[kind] || []).map((row: any) => (
                          <tr key={`${kind}-${row.id}`}>
                            <td className="small">{kind.slice(0, -1)}</td>
                            <td>{row.name} <span className="small muted">workspace #{row.workspace_id}</span></td>
                            <td className="small muted">{row.owner_exists ? `user #${row.owner_id} (disabled)` : "missing owner"}</td>
                          </tr>
                        )))}
                      </tbody>
                    </table>
                  </>
                ) : <p className="muted small">No resources are owned by disabled users.</p>}
              </section>

              <section className="panel">
                <div className="panel-head"><h2>Audit log</h2><span className="panel-note">latest {audit.length}</span></div>
                <table className="table">
                  <thead><tr><th>When</th><th>Actor</th><th>Action</th><th>Entity</th></tr></thead>
                  <tbody>
                    {audit.map((event) => (
                      <tr key={event.id}>
                        <td className="muted small">{event.created_at ? formatDateTime(event.created_at) : "—"}</td>
                        <td className="small">{event.actor}</td>
                        <td className="mono small">{event.action}</td>
                        <td className="small muted">{event.entity_type}{event.entity_id ? ` #${event.entity_id}` : ""}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </section>
            </>
          )}
        </div>
      )}
    </>
  );
}

function UserRows({
  user,
  busy,
  isSelf,
  draft,
  onToggle,
  onSave,
  onReset,
  onRole,
  onToggleEnabled,
  onHandover,
  onDeprovision,
  onDelete,
  users,
}: {
  user: any;
  busy: boolean;
  isSelf: boolean;
  draft: string[];
  onToggle: (permission: string) => void;
  onSave: () => void;
  onReset: () => void;
  onRole: (role: string) => void;
  onToggleEnabled: () => void;
  onHandover: (targetId: number | null) => void;
  onDeprovision: () => void;
  onDelete: () => void;
  users: any[];
}) {
  const [handoverTarget, setHandoverTarget] = useState("");
  const custom = Array.isArray(user.permissions);
  const owned = user.owned || {};
  const ownedTotal = (owned.sources || 0) + (owned.jobs || 0) + (owned.channels || 0);
  const targets = users.filter((candidate) => candidate.id !== user.id && candidate.enabled);
  return (
    <>
      <tr>
        <td>
          {user.display_name || user.username}
          <div className="small muted mono">{user.username}{user.email ? ` · ${user.email}` : ""}</div>
          {user.group_names?.length > 0 && <div className="small muted">SSO groups: {user.group_names.join(", ")}</div>}
          {ownedTotal > 0 && <div className="small muted">Owns {owned.sources || 0} source{owned.sources === 1 ? "" : "s"} · {owned.jobs || 0} job{owned.jobs === 1 ? "" : "s"} · {owned.channels || 0} channel{owned.channels === 1 ? "" : "s"}</div>}
        </td>
        <td>
          <select aria-label={`Role for ${user.username}`} value={user.role} disabled={busy || isSelf} onChange={(e) => onRole(e.target.value)}>
            <option value="viewer">viewer</option><option value="operator">operator</option><option value="admin">admin</option>
          </select>
          {custom && <div className="small muted">custom permissions</div>}
        </td>
        <td className="small muted">{user.auth_source}</td>
        <td><span className={`badge ${user.enabled ? "green" : ""}`}>{user.enabled ? "active" : "disabled"}</span></td>
        <td>
          {!isSelf && (
            <div className="row" style={{ flexWrap: "wrap", gap: ".35rem" }}>
              <button className="btn btn-small" disabled={busy} onClick={onToggleEnabled}>{user.enabled ? "Disable" : "Enable"}</button>
              {ownedTotal > 0 && (
                <>
                  <select aria-label={`Transfer target for ${user.username}`} value={handoverTarget} disabled={busy} onChange={(event) => setHandoverTarget(event.target.value)}>
                    <option value="">To me</option>
                    {targets.map((target) => <option key={target.id} value={String(target.id)}>{target.username}</option>)}
                  </select>
                  <button className="btn btn-small" disabled={busy} onClick={() => onHandover(handoverTarget ? Number(handoverTarget) : null)} title="Transfer this user's sources, jobs and channels">Transfer</button>
                </>
              )}
              {!isSelf && user.enabled && <button className="btn btn-small" disabled={busy} onClick={onDeprovision} title="Disable, remove workspace memberships and hand resources to workspace owners">Deprovision</button>}
              <button className="btn btn-small danger" disabled={busy} onClick={onDelete}>Delete</button>
            </div>
          )}
        </td>
      </tr>
      <tr className="permission-row">
        <td colSpan={5}>
          <details>
            <summary className="small">
              Permissions ({custom ? "custom" : "role defaults"}) · {(user.effective_permissions || []).length} granted
            </summary>
            <div className="permission-grid">
              {PERMISSION_OPTIONS.map((permission) => (
                <label key={permission.id} className="permission-option">
                  <input
                    type="checkbox"
                    checked={draft.includes(permission.id)}
                    disabled={busy}
                    onChange={() => onToggle(permission.id)}
                  />
                  <span>{permission.label}<span className="small muted mono"> {permission.id}</span></span>
                </label>
              ))}
            </div>
            <div className="row" style={{ marginTop: ".65rem" }}>
              <button className="btn primary btn-small" disabled={busy} onClick={onSave}>Save permissions</button>
              <button className="btn btn-small" disabled={busy || !custom} onClick={onReset}>Reset to role defaults</button>
            </div>
          </details>
        </td>
      </tr>
    </>
  );
}
