"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { api, setActiveWorkspace } from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import { useMinLoading } from "@/lib/useMinLoading";
import { SkeletonSettings } from "@/components/State";

const ROLES = ["viewer", "operator", "admin"];

type Workspace = { id: number; name: string; slug: string; role?: string; archived?: boolean; archived_at?: string; created_at?: string };
type Member = { user_id: number; username: string; display_name?: string; role: string; permissions?: string[] | null; effective_permissions?: string[]; enabled?: boolean; created_at?: string };

export default function WorkspacesPage() {
  const [session, setSession] = useState<any>(null);
  const [workspaces, setWorkspaces] = useState<Workspace[]>([]);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [members, setMembers] = useState<Member[]>([]);
  const [newName, setNewName] = useState("");
  const [newSlug, setNewSlug] = useState("");
  const [rename, setRename] = useState("");
  const [renameSlug, setRenameSlug] = useState("");
  const [memberUsername, setMemberUsername] = useState("");
  const [memberRole, setMemberRole] = useState("viewer");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);

  const load = async (preferredId?: number | null) => {
    const s = await api<any>("/api/v1/auth/session");
    setSession(s);
    const payload = await api<any>("/api/v1/workspaces?include_archived=1", { headers: { "X-Wraith-Workspace": "" } });
    const rows: Workspace[] = payload.workspaces || [];
    setWorkspaces(rows);
    const nextId = preferredId ?? selectedId ?? s.workspace_id ?? rows.find((item) => !item.archived)?.id ?? null;
    setSelectedId(nextId);
    const selected = rows.find((item) => item.id === nextId);
    if (selected) {
      setRename(selected.name);
      setRenameSlug(selected.slug);
      if (selected.id === s.workspace_id && !selected.archived) {
        const memberPayload = await api<any>(`/api/v1/workspaces/${selected.id}/members`).catch(() => ({ members: [] }));
        setMembers(memberPayload.members || []);
      } else {
        setMembers([]);
      }
    } else {
      setMembers([]);
    }
  };

  useEffect(() => {
    load().catch((e) => setError(String(e))).finally(() => setLoading(false));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const showLoading = useMinLoading(loading, 500);
  const selected = workspaces.find((item) => item.id === selectedId) || null;
  const isActive = Boolean(session && selected && selected.id === session.workspace_id);
  const isAdmin = selected?.role === "admin" || session?.instance_role === "admin";

  const run = async (action: () => Promise<void>, done = "", preferredId?: number | null) => {
    setBusy(true); setError(""); setNotice("");
    try { await action(); if (done) setNotice(done); await load(preferredId); }
    catch (e) { setError(String(e)); }
    finally { setBusy(false); }
  };

  return (
    <>
      <header className="page-head">
        <div>
          <h1>Workspaces</h1>
          <p>Create workspaces, switch between them, and manage membership and per-workspace roles. Sources, jobs, runs, items, channels, delivery logs, invites, tokens and audit events are isolated per workspace.</p>
          <div className="docs-links">
            <Link href="/settings">Account &amp; team settings</Link>
            <Link href="/settings?panel=channels">Delivery settings</Link>
          </div>
        </div>
      </header>
      {error && <div className="error" role="alert">{error}</div>}
      {notice && <div className="success" role="status">{notice}</div>}
      {showLoading ? (
        <SkeletonSettings label="Loading workspaces…" />
      ) : (
        <div className="settings-grid">
          <section className="panel">
            <div className="panel-head"><h2>Your workspaces</h2><span className="panel-note">{workspaces.filter((item) => !item.archived).length} active</span></div>
            <table className="table">
              <thead><tr><th>Workspace</th><th>Slug</th><th>Role</th><th>Status</th><th></th></tr></thead>
              <tbody>
                {workspaces.map((workspace) => (
                  <tr key={workspace.id}>
                    <td>{workspace.name}{session?.workspace_id === workspace.id ? <span className="badge green" style={{ marginLeft: ".4rem" }}>active</span> : null}</td>
                    <td className="mono small">{workspace.slug}</td>
                    <td className="small">{workspace.role || "member"}</td>
                    <td><span className={`badge ${workspace.archived ? "red" : "green"}`}>{workspace.archived ? "archived" : "active"}</span></td>
                    <td>
                      <div className="row" style={{ flexWrap: "wrap", gap: ".35rem" }}>
                        <button className="btn btn-small" disabled={busy || Boolean(workspace.archived)} onClick={() => run(async () => { setActiveWorkspace(workspace.id); window.location.assign("/"); }, "", workspace.id)}>Switch</button>
                        <Link className="btn btn-small" href={`/w/${workspace.slug}`}>Open /w/{workspace.slug}</Link>
                        <button className="btn btn-small" disabled={busy} onClick={() => { setSelectedId(workspace.id); setRename(workspace.name); setRenameSlug(workspace.slug); }}>Details</button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            <div className="inline-form" style={{ marginTop: ".8rem" }}>
              <label>New workspace name<input value={newName} onChange={(e) => setNewName(e.target.value)} placeholder="Research team" /></label>
              <label>Slug (optional)<input value={newSlug} onChange={(e) => setNewSlug(e.target.value)} placeholder="research-team" /></label>
              <button className="btn primary" disabled={busy || !newName.trim()} onClick={() => run(async () => {
                const data = await api<any>("/api/v1/workspaces", { method: "POST", headers: { "X-Wraith-Workspace": "" }, body: JSON.stringify({ name: newName, slug: newSlug || null }) });
                setNewName(""); setNewSlug("");
                await load(data.workspace?.id || null);
              }, "Workspace created.")}>Create workspace</button>
            </div>
          </section>

          {selected && (
            <section className="panel">
              <div className="panel-head">
                <h2>{selected.name}</h2>
                <span className="panel-note">{selected.archived ? "archived" : isActive ? "current workspace" : selected.id === session?.workspace_id ? "current" : "select to manage"}</span>
              </div>
              {!isActive && selected.id !== session?.workspace_id ? (
                <p className="muted small">Switch to this workspace first to load its member list and audit-scoped actions.</p>
              ) : null}
              {isAdmin && !selected.archived && selected.id === session?.workspace_id && (
                <>
                  <div className="inline-form">
                    <label>Name<input value={rename} onChange={(e) => setRename(e.target.value)} /></label>
                    <label>Slug<input value={renameSlug} onChange={(e) => setRenameSlug(e.target.value)} /></label>
                    <button className="btn primary" disabled={busy || !rename.trim()} onClick={() => run(async () => {
                      await api(`/api/v1/workspaces/${selected.id}`, { method: "PATCH", body: JSON.stringify({ name: rename, slug: renameSlug }) });
                    }, "Workspace updated.")}>Save workspace</button>
                  </div>
                  <div className="row" style={{ marginTop: ".7rem", flexWrap: "wrap", gap: ".4rem" }}>
                    <button className="btn btn-small danger" disabled={busy} onClick={() => {
                      if (!confirm(`Archive ${selected.name}? Its data stays stored and can be restored.`)) return;
                      run(async () => {
                        await api(`/api/v1/workspaces/${selected.id}`, { method: "DELETE" });
                        setActiveWorkspace(null);
                      }, "Workspace archived.", null);
                    }}>Archive workspace</button>
                    <button className="btn btn-small danger" disabled={busy || session?.instance_role !== "admin"} title="Instance admins only" onClick={() => {
                      if (!confirm(`Permanently delete ${selected.name} and all of its sources, jobs, runs, items, channels and logs? This cannot be undone.`)) return;
                      run(async () => {
                        await api(`/api/v1/workspaces/${selected.id}?permanent=true`, { method: "DELETE" });
                        setActiveWorkspace(null);
                      }, "Workspace permanently deleted.", null);
                    }}>Permanently delete</button>
                  </div>

                  <div className="panel-head" style={{ marginTop: "1.4rem" }}><h3>Members</h3><span className="panel-note">{members.length} member{members.length === 1 ? "" : "s"}</span></div>
                  <p className="muted small">Workspace admins can add existing users by username and give them a different role here than in other workspaces. At least one workspace admin is always required.</p>
                  <table className="table">
                    <thead><tr><th>User</th><th>Role</th><th>Effective permissions</th><th></th></tr></thead>
                    <tbody>
                      {members.map((member) => (
                        <tr key={member.user_id}>
                          <td>{member.display_name || member.username}<div className="small muted mono">{member.username}</div></td>
                          <td>
                            <select aria-label={`Role for ${member.username}`} value={member.role} disabled={busy} onChange={(event) => run(async () => {
                              await api(`/api/v1/workspaces/${selected.id}/members/${member.user_id}`, { method: "PATCH", body: JSON.stringify({ role: event.target.value }) });
                            }, "Member role updated.")}>
                              {ROLES.map((role) => <option key={role} value={role}>{role}</option>)}
                            </select>
                          </td>
                          <td className="small muted">{(member.effective_permissions || []).join(", ")}</td>
                          <td>
                            <button className="btn btn-small" disabled={busy} onClick={() => {
                              if (!confirm(`Remove ${member.username} from ${selected.name}? Their resources in this workspace stay, but they lose access.`)) return;
                              run(async () => { await api(`/api/v1/workspaces/${selected.id}/members/${member.user_id}`, { method: "DELETE" }); }, "Member removed.");
                            }}>Remove</button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                  <div className="inline-form">
                    <label>Username<input value={memberUsername} onChange={(e) => setMemberUsername(e.target.value)} placeholder="teammate" /></label>
                    <label>Role<select value={memberRole} onChange={(e) => setMemberRole(e.target.value)}>{ROLES.map((role) => <option key={role} value={role}>{role}</option>)}</select></label>
                    <button className="btn primary" disabled={busy || !memberUsername.trim()} onClick={() => run(async () => {
                      await api(`/api/v1/workspaces/${selected.id}/members`, { method: "POST", body: JSON.stringify({ username: memberUsername.trim(), role: memberRole }) });
                      setMemberUsername("");
                    }, "Member added.")}>Add member</button>
                  </div>
                </>
              )}
              {selected.archived && (
                <div>
                  <p className="muted small">Archived {selected.archived_at ? formatDateTime(selected.archived_at) : "workspace"}. Membership and data are preserved but hidden from normal switching until restored.</p>
                  <button className="btn primary" disabled={busy} onClick={() => run(async () => {
                    await api(`/api/v1/workspaces/${selected.id}/restore`, { method: "POST", headers: { "X-Wraith-Workspace": "" } });
                  }, "Workspace restored.")}>Restore workspace</button>
                </div>
              )}
            </section>
          )}
        </div>
      )}
    </>
  );
}
