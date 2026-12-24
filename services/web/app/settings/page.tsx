"use client";
import Link from "next/link";
import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { docsHref } from "@/lib/docs";
import { formatDateTime } from "@/lib/format";
import { useMinLoading } from "@/lib/useMinLoading";
import { SkeletonSettings } from "@/components/State";

export default function SettingsPage() {
  const [session, setSession] = useState<any>(null);
  const [mcp, setMcp] = useState<any>(null);
  const [providers, setProviders] = useState<any>(null);
  const [users, setUsers] = useState<any[]>([]);
  const [proxies, setProxies] = useState<any[]>([]);
  const [tokens, setTokens] = useState<any[]>([]);
  const [audit, setAudit] = useState<any[]>([]);
  const [newToken, setNewToken] = useState("");
  const [tokenLabel, setTokenLabel] = useState("Agent token");
  const [tokenRole, setTokenRole] = useState("");
  const [userForm, setUserForm] = useState({ username: "", display_name: "", password: "", role: "viewer" });
  const [proxyForm, setProxyForm] = useState({ name: "", protocol: "http", host: "", port: "", username: "", password: "" });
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
    if (s?.role === "admin") {
      const [u, px, a] = await Promise.all([
        api<any>("/api/v1/users").catch(() => ({ users: [] })),
        api<any>("/api/v1/proxies").catch(() => ({ proxies: [] })),
        api<any>("/api/v1/audit?limit=30").catch(() => ({ events: [] })),
      ]);
      setUsers(u.users || []); setProxies(px.proxies || []); setAudit(a.events || []);
    }
  };

  useEffect(() => {
    load().catch((e) => setError(String(e))).finally(() => setLoading(false));
  }, []);
  const showLoading = useMinLoading(loading, 500);
  const ready = Boolean(mcp?.reachable && mcp?.configured);
  const isAdmin = session?.role === "admin";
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
              <p className="muted small">Role: <span className="role-tag">{session?.role}</span> · shared team workspace, no per-user quotas or data isolation.</p>
            </section>
            <section className="panel">
              <div className="panel-head"><h2>MCP</h2><Link href="/connect">Connect an agent</Link></div>
              <p className="mono small mcp-endpoint">{mcp?.url || "…"}</p>
              <p className="small muted">
                {ready ? "Connected and accepting agent requests with personal tokens." : "MCP service is not reachable."}
              </p>
              <p className="muted small">MCP is the primary interface. The web UI is for checking state, exports and manual edits.</p>
            </section>
          </div>

          <section className="panel">
            <div className="panel-head"><h2>Your MCP access tokens</h2><span className="panel-note">{tokens.filter((t) => !t.revoked_at).length} active</span></div>
            <p className="muted small">Every MCP client authenticates with a personal account token; there is no shared server token. Tokens inherit the owner&apos;s RBAC role (viewer tokens are read-only), can optionally be narrowed, and can be revoked here. The value is shown once.</p>
            <div className="inline-form">
              <label>Label<input value={tokenLabel} onChange={(e) => setTokenLabel(e.target.value)} placeholder="Laptop / agent" /></label>
              <label>Role<select value={tokenRole} onChange={(e) => setTokenRole(e.target.value)}>
                <option value="">Inherit my role</option>
                <option value="viewer">viewer</option>
                {canOperate && <option value="operator">operator</option>}
                {isAdmin && <option value="admin">admin</option>}
              </select></label>
              <button className="btn primary" disabled={busy} onClick={() => run(async () => {
                const data = await api<any>("/api/v1/tokens", { method: "POST", body: JSON.stringify({ label: tokenLabel, role_override: tokenRole || null }) });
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
                      <td className="small">{token.role_override || "inherit"}</td>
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
                <div className="panel-head"><h2>Team users</h2><span className="panel-note">{users.length} users</span></div>
                <p className="muted small">Local accounts for operators and break-glass access. SSO {providers?.sso_enabled ? `is enabled (${providers.button_label}).` : "is not configured; set OIDC_* variables to enable it."}</p>
                <table className="table">
                  <thead><tr><th>User</th><th>Role</th><th>Source</th><th>Status</th><th></th></tr></thead>
                  <tbody>
                    {users.map((user) => (
                      <tr key={user.id}>
                        <td>{user.display_name || user.username}<div className="small muted mono">{user.username}{user.email ? ` · ${user.email}` : ""}</div></td>
                        <td>
                          <select aria-label={`Role for ${user.username}`} value={user.role} disabled={busy || user.id === session?.uid} onChange={(e) => run(async () => { await api(`/api/v1/users/${user.id}`, { method: "PATCH", body: JSON.stringify({ role: e.target.value }) }); }, "User role updated.")}>
                            <option value="viewer">viewer</option><option value="operator">operator</option><option value="admin">admin</option>
                          </select>
                        </td>
                        <td className="small muted">{user.auth_source}</td>
                        <td><span className={`badge ${user.enabled ? "green" : ""}`}>{user.enabled ? "active" : "disabled"}</span></td>
                        <td>{user.id !== session?.uid && <button className="btn btn-small" disabled={busy} onClick={() => run(async () => { await api(`/api/v1/users/${user.id}`, { method: "PATCH", body: JSON.stringify({ enabled: !user.enabled }) }); }, user.enabled ? "User disabled." : "User enabled.")}>{user.enabled ? "Disable" : "Enable"}</button>}</td>
                      </tr>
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
                <div className="panel-head"><h2>Proxy pool</h2><span className="panel-note">{proxies.length} endpoints</span></div>
                <p className="muted small">Only add proxies you trust. Wraith ships no free proxy lists. Sources set to <strong>Vetted proxy pool</strong> rotate through enabled endpoints below, fail closed, and never silently fall back to Tor or direct.</p>
                {proxies.length === 0 ? <p className="muted small">No proxy endpoints configured.</p> : (
                  <table className="table">
                    <thead><tr><th>Name</th><th>Endpoint</th><th>Status</th><th>Checked</th><th></th></tr></thead>
                    <tbody>
                      {proxies.map((proxy) => (
                        <tr key={proxy.id}>
                          <td>{proxy.name}<div className="small muted">{proxy.username ? `${proxy.username}@` : ""}{proxy.protocol}</div></td>
                          <td className="mono small">{proxy.host}:{proxy.port}</td>
                          <td><span className={`badge ${proxy.last_status === "ok" ? "green" : proxy.last_status === "error" ? "red" : ""}`}>{proxy.last_status}</span>{proxy.last_latency_ms != null && <span className="small muted"> {proxy.last_latency_ms} ms</span>}{proxy.last_error && <div className="small muted">{proxy.last_error}</div>}</td>
                          <td className="muted small">{proxy.last_checked_at ? formatDateTime(proxy.last_checked_at) : "—"}</td>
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
                  <label>Protocol<select value={proxyForm.protocol} onChange={(e) => setProxyForm({ ...proxyForm, protocol: e.target.value })}><option value="http">http</option><option value="https">https</option><option value="socks5">socks5</option></select></label>
                  <label>Host<input value={proxyForm.host} onChange={(e) => setProxyForm({ ...proxyForm, host: e.target.value })} placeholder="proxy.example.com" /></label>
                  <label>Port<input type="number" value={proxyForm.port} onChange={(e) => setProxyForm({ ...proxyForm, port: e.target.value })} placeholder="3128" /></label>
                  <label>Username<input value={proxyForm.username} onChange={(e) => setProxyForm({ ...proxyForm, username: e.target.value })} autoComplete="off" /></label>
                  <label>Password<input type="password" value={proxyForm.password} onChange={(e) => setProxyForm({ ...proxyForm, password: e.target.value })} autoComplete="new-password" /></label>
                  <button className="btn primary" disabled={busy || !proxyForm.name || !proxyForm.host || !proxyForm.port} onClick={() => run(async () => {
                    await api("/api/v1/proxies", { method: "POST", body: JSON.stringify({ ...proxyForm, port: Number(proxyForm.port) }) });
                    setProxyForm({ name: "", protocol: "http", host: "", port: "", username: "", password: "" });
                  }, "Proxy endpoint added.")}>Add proxy</button>
                </div>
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
