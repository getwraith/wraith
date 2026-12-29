"use client";
import { useEffect, useMemo, useState } from "react";
import { api } from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import { docsHref } from "@/lib/docs";
import { Check, Copy, Pencil, Plus, RotateCw, Trash2, X } from "lucide-react";
import { useMinLoading } from "@/lib/useMinLoading";
import { ConfirmDialog } from "@/components/ConfirmDialog";
import { EmptyState, SkeletonTable } from "@/components/State";
import { ResourceActions } from "@/components/ResourceActions";

type Channel = {
  id: number;
  name: string;
  type: string;
  mode: string;
  enabled: boolean;
  url_masked: string;
  has_signing_secret: boolean;
  last_status?: string | null;
  last_error?: string | null;
  last_delivery_at?: string | null;
  last_success_at?: string | null;
  last_failure_at?: string | null;
  last_test_at?: string | null;
  last_test_ok?: boolean | null;
  job_count?: number;
  header_names?: string[];
  template?: string;
  digest_window_start?: number | null;
  digest_window_end?: number | null;
  batch_window_minutes?: number;
  rate_limit_per_minute?: number;
  signing_secret_expires_at?: string | null;
  previous_secret_expires_at?: string | null;
  has_previous_signing_secret?: boolean;
  secret_expiring_soon?: boolean;
  secret_expired?: boolean;
};

type Delivery = {
  id: number;
  channel_id: number;
  channel_name?: string | null;
  job_id?: number | null;
  job_name?: string | null;
  run_id?: number | null;
  status: string;
  http_status?: number | null;
  items: number;
  attempts?: number;
  duration_ms?: number | null;
  bytes_sent?: number | null;
  error?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
};

const TYPE_COPY: Record<string, string> = {
  webhook: "Signed JSON POST to your HTTPS endpoint.",
  slack: "Incoming webhook for a Slack channel.",
  discord: "Incoming webhook for a Discord channel.",
  sftp: "Upload JSON result files to a directory on an SFTP server.",
  local: "Write JSON result files to a folder on the attached delivery volume.",
  apprise: "Send notifications through Apprise service URLs (Telegram, email, chat, webhooks and more).",
};
const DESTINATION_FIELD: Record<string, { label: string; placeholder: string; hint: string }> = {
  webhook: { label: "Webhook URL", placeholder: "https://hooks.example.com/…", hint: "HTTPS only. Stored encrypted; never shown in full or sent to agents." },
  slack: { label: "Slack webhook URL", placeholder: "https://hooks.slack.com/services/…", hint: "HTTPS only. Stored encrypted; never shown in full or sent to agents." },
  discord: { label: "Discord webhook URL", placeholder: "https://discord.com/api/webhooks/…", hint: "HTTPS only. Stored encrypted; never shown in full or sent to agents." },
  sftp: { label: "SFTP destination URL", placeholder: "sftp://user:password@host:22/exports/drop", hint: "Stored encrypted and masked. Use ?key=/path/to/key, ?known_hosts=/path or ?host_key=SHA256:… for key verification; ?insecure=true explicitly trusts unknown hosts." },
  local: { label: "Local destination", placeholder: "local://exports/weekly", hint: "Resolved inside the attached delivery volume (WRAITH_LOCAL_DELIVERY_DIR). Paths outside that directory are rejected." },
  apprise: { label: "Apprise service URL(s)", placeholder: "json://hooks.example.com/… or tgram://…", hint: "One or more comma-separated Apprise URLs. Stored encrypted and never shown in full." },
};
const MODE_COPY: Record<string, string> = {
  digest: "One batched message per run — fastest and easiest to read.",
  per_item: "One request per selected item — useful for per-record consumers.",
};

function formatBytes(value?: number | null) {
  if (value == null) return "—";
  if (value < 1024) return `${value} B`;
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KB`;
  return `${(value / (1024 * 1024)).toFixed(2)} MB`;
}

function statusBadge(status: string) {
  const cls = status === "ok" ? "green" : status === "error" ? "red" : status === "pending" ? "amber" : "";
  return <span className={`badge ${cls}`}>{status}</span>;
}

function minutesToTime(value?: number | null): string {
  if (value == null) return "";
  const hours = Math.floor(Number(value) / 60).toString().padStart(2, "0");
  const mins = (Number(value) % 60).toString().padStart(2, "0");
  return `${hours}:${mins}`;
}

function timeToMinutes(value: string): number | null {
  if (!value) return null;
  const match = /^(\d{1,2}):(\d{2})$/.exec(value);
  if (!match) return null;
  const hours = Number(match[1]); const mins = Number(match[2]);
  if (hours > 23 || mins > 59) return null;
  return hours * 60 + mins;
}

function CopyValue({ value }: { value: string }) {
  const [state, setState] = useState<"idle" | "copied" | "failed">("idle");
  return (
    <button
      className="btn btn-small"
      type="button"
      onClick={async () => {
        try {
          await navigator.clipboard.writeText(value);
          setState("copied");
        } catch {
          setState("failed");
        }
        setTimeout(() => setState("idle"), 1800);
      }}
    >
      {state === "copied" ? <Check size={13} aria-hidden="true" /> : <Copy size={13} aria-hidden="true" />}
      {state === "copied" ? "Copied" : state === "failed" ? "Copy failed — select text" : "Copy"}
    </button>
  );
}

function sortDeliveries(rows: Delivery[]): Delivery[] {
  return [...rows].sort((a, b) => String(b.created_at || b.updated_at || "").localeCompare(String(a.created_at || a.updated_at || "")) || b.id - a.id);
}

export default function ChannelsPage() {
  const [channels, setChannels] = useState<Channel[]>([]);
  const [deliveries, setDeliveries] = useState<Delivery[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [status, setStatus] = useState("");
  const [busy, setBusy] = useState(false);
  const [deliveryFilter, setDeliveryFilter] = useState("all");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [deliveryQuery, setDeliveryQuery] = useState("");
  const [editingId, setEditingId] = useState<number | null>(null);
  const [name, setName] = useState("");
  const [url, setUrl] = useState("");
  const [type, setType] = useState("webhook");
  const [mode, setMode] = useState("digest");
  const [enabled, setEnabled] = useState(true);
  const [headersText, setHeadersText] = useState("");
  const [template, setTemplate] = useState("");
  const [digestStart, setDigestStart] = useState("");
  const [digestEnd, setDigestEnd] = useState("");
  const [batchMinutes, setBatchMinutes] = useState("0");
  const [rateLimit, setRateLimit] = useState("0");
  const [secretReveal, setSecretReveal] = useState<{ name: string; secret: string; label: string } | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<Channel | null>(null);

  const load = async () => {
    try {
      const [c, d] = await Promise.all([api<any>("/api/v1/channels"), api<any>("/api/v1/deliveries?limit=200")]);
      setChannels(c.channels || []);
      setDeliveries(sortDeliveries(d.deliveries || []));
    } catch (e) { setError(String(e)); } finally { setLoading(false); }
  };

  useEffect(() => { load(); }, []);
  const showLoading = useMinLoading(loading);

  const sortedDeliveries = useMemo(() => sortDeliveries(deliveries), [deliveries]);
  const latestByChannel = useMemo(() => {
    const map: Record<number, Delivery> = {};
    for (const delivery of sortedDeliveries) {
      if (!(delivery.channel_id in map)) map[delivery.channel_id] = delivery;
    }
    return map;
  }, [sortedDeliveries]);

  const filteredDeliveries = useMemo(() => {
    const needle = deliveryQuery.trim().toLowerCase();
    return sortedDeliveries.filter((delivery) => {
      if (deliveryFilter !== "all" && delivery.status !== deliveryFilter) return false;
      const created = (delivery.created_at || "").slice(0, 10);
      if (dateFrom && created && created < dateFrom) return false;
      if (dateTo && created && created > dateTo) return false;
      if (needle) {
        const haystack = `${delivery.channel_name || ""} ${delivery.job_name || ""} ${delivery.status} ${delivery.error || ""}`.toLowerCase();
        if (!haystack.includes(needle)) return false;
      }
      return true;
    });
  }, [sortedDeliveries, deliveryFilter, dateFrom, dateTo, deliveryQuery]);

  const exportQuery = useMemo(() => {
    const params = new URLSearchParams({ format: "csv", limit: "5000" });
    if (deliveryFilter !== "all") params.set("status", deliveryFilter);
    if (dateFrom) params.set("date_from", dateFrom);
    if (dateTo) params.set("date_to", dateTo);
    if (deliveryQuery.trim()) params.set("q", deliveryQuery.trim());
    return params.toString();
  }, [deliveryFilter, dateFrom, dateTo, deliveryQuery]);

  const unhealthy = sortedDeliveries.filter((delivery) => delivery.status === "error").length;
  const active = channels.filter((channel) => channel.enabled).length;

  const resetForm = () => {
    setEditingId(null); setName(""); setUrl(""); setType("webhook"); setMode("digest"); setEnabled(true);
    setHeadersText(""); setTemplate(""); setDigestStart(""); setDigestEnd(""); setBatchMinutes("0"); setRateLimit("0");
    setError("");
  };

  const startEdit = (channel: Channel) => {
    setEditingId(channel.id); setName(channel.name); setUrl(""); setType(channel.type); setMode(channel.mode); setEnabled(channel.enabled);
    setHeadersText(""); setTemplate(channel.template || "");
    setDigestStart(minutesToTime(channel.digest_window_start)); setDigestEnd(minutesToTime(channel.digest_window_end));
    setBatchMinutes(String(channel.batch_window_minutes || 0)); setRateLimit(String(channel.rate_limit_per_minute || 0));
    setStatus(""); setError("");
  };

  const run = async (action: () => Promise<void>, done = "") => {
    setBusy(true); setError(""); setStatus("");
    try { await action(); if (done) setStatus(done); await load(); }
    catch (e) { setError(String(e)); } finally { setBusy(false); }
  };

  const saveChannel = async () => {
    setBusy(true); setError(""); setStatus("");
    try {
      const customHeaders: Record<string, string> = {};
      for (const line of headersText.split("\n")) {
        const trimmed = line.trim();
        if (!trimmed) continue;
        const sep = trimmed.indexOf(":");
        if (sep < 1) throw new Error("Custom headers use one Name: value pair per line.");
        customHeaders[trimmed.slice(0, sep).trim()] = trimmed.slice(sep + 1).trim();
      }
      const startMinutes = timeToMinutes(digestStart);
      const endMinutes = timeToMinutes(digestEnd);
      if ((digestStart && startMinutes === null) || (digestEnd && endMinutes === null)) throw new Error("Digest window times must use 24-hour HH:MM (UTC).");
      if ((startMinutes === null) !== (endMinutes === null)) throw new Error("Set both digest window start and end, or leave both blank.");
      const payload: any = {
        name, type, mode, enabled,
        batch_window_minutes: Number(batchMinutes || 0),
        rate_limit_per_minute: Number(rateLimit || 0),
        digest_window_start: startMinutes,
        digest_window_end: endMinutes,
      };
      if (Object.keys(customHeaders).length > 0 || editingId === null) payload.headers = customHeaders;
      if (template.trim() || editingId === null) payload.template = template.trim() || null;
      if (url.trim() || editingId === null) payload.url = url.trim();
      const response = editingId === null
        ? await api<any>("/api/v1/channels", { method: "POST", body: JSON.stringify(payload) })
        : await api<any>(`/api/v1/channels/${editingId}`, { method: "PATCH", body: JSON.stringify(payload) });
      if (response.signing_secret) {
        setSecretReveal({ name: response.channel?.name || name, secret: response.signing_secret, label: editingId === null ? "Signing secret created" : "Signing secret created for webhook" });
      }
      setStatus(editingId === null ? "Channel created." : "Channel updated.");
      resetForm();
      await load();
    } catch (e) { setError(String(e)); } finally { setBusy(false); }
  };

  const enableChannel = async (channelId: number) => {
    await api(`/api/v1/channels/${channelId}`, { method: "PATCH", body: JSON.stringify({ enabled: true }) });
  };

  const confirmDelete = async () => {
    if (!deleteTarget) return;
    setBusy(true); setError("");
    try {
      await api(`/api/v1/channels/${deleteTarget.id}`, { method: "DELETE" });
      setStatus(`${deleteTarget.name} deleted.`);
      setDeleteTarget(null);
      await load();
    } catch (e) { setError(String(e)); } finally { setBusy(false); }
  };

  return (
    <>
      <header className="page-head">
        <div><h1>Delivery</h1><p>Secure destinations for job results, with signed webhooks, health checks and delivery history.</p><div className="docs-links"><a href={docsHref("delivery")} target="_blank" rel="noreferrer">Channels &amp; delivery guide</a><a href={docsHref("mcp")} target="_blank" rel="noreferrer">Delivery via MCP</a></div></div>
        <button className="btn" type="button" onClick={load}><RotateCw size={14} strokeWidth={2} aria-hidden="true" />Refresh</button>
      </header>
      {error && <div className="error" role="alert">{error}</div>}
      {status && <div className="success" role="status" aria-live="polite">{status}</div>}

      <div className="channel-overview">
        <div className="channel-stat"><span className="stat-label">Channels</span><strong>{channels.length}</strong><span className="small muted">{active} enabled</span></div>
        <div className="channel-stat"><span className="stat-label">Needs attention</span><strong className={unhealthy ? "tone-red" : ""}>{unhealthy}</strong><span className="small muted">failed deliveries in recent history</span></div>
        <div className="channel-stat"><span className="stat-label">Delivery safety</span><strong className="stat-icon">Encrypted at rest</strong><span className="small muted">scoped local volume · HTTPS/SFTP/Apprise validation</span></div>
      </div>

      <div className="workspace channel-workspace">
        <div className="stack">
          <section className="panel">
            <div className="panel-head"><h2>Delivery channels</h2><span className="panel-note">{channels.length} configured</span></div>
            {showLoading ? <SkeletonTable label="Loading destinations…" rows={4} cols={5} /> : channels.length === 0 ? (
              <EmptyState icon="inbox-color" title="No delivery channels yet" compact>
                Add a signed webhook, Slack, Discord, SFTP, Apprise or local-folder destination. Results are still stored and exportable without a channel.
              </EmptyState>
            ) : (
              <div className="channel-list">
                {channels.map((channel) => {
                  const latest = latestByChannel[channel.id];
                  const latestStatus = latest?.status || channel.last_status;
                  return (
                    <article key={channel.id} className={`channel-card ${!channel.enabled ? "is-disabled" : ""}`}>
                      <div className="channel-main">
                        <div className="channel-title-row">
                          <h3>{channel.name}</h3>
                          <span className="type-pill">{channel.type}</span>
                          <span className="mode-pill">{channel.mode}</span>
                          {!channel.enabled && <span className="badge">paused</span>}
                        </div>
                        <div className="channel-url mono small">{channel.url_masked}</div>
                        <div className="channel-meta small muted">
                          {channel.job_count ? `${channel.job_count} job${channel.job_count === 1 ? "" : "s"}` : "Not attached to a job"}
                          {channel.type === "webhook" && channel.has_signing_secret ? " · signed with X-Wraith-Signature" : ""}
                          {channel.secret_expired ? " · signing secret expired" : channel.secret_expiring_soon ? ` · signing secret expires ${formatDateTime(channel.signing_secret_expires_at)}` : ""}
                          {channel.has_previous_signing_secret ? ` · previous key accepted until ${formatDateTime(channel.previous_secret_expires_at)}` : ""}
                        </div>
                        {(channel.batch_window_minutes || channel.rate_limit_per_minute || channel.digest_window_start != null) && (
                          <div className="channel-meta small muted">
                            {channel.batch_window_minutes ? `batch ${channel.batch_window_minutes} min` : ""}
                            {channel.rate_limit_per_minute ? ` · rate limit ${channel.rate_limit_per_minute}/min` : ""}
                            {channel.digest_window_start != null && channel.digest_window_end != null ? ` · window ${minutesToTime(channel.digest_window_start)}–${minutesToTime(channel.digest_window_end)} UTC` : ""}
                            {channel.header_names?.length ? ` · headers: ${channel.header_names.join(", ")}` : ""}
                          </div>
                        )}
                        <div className="channel-health small">
                          {latest ? (
                            <span>
                              Last delivery: {statusBadge(latest.status)}{latest.http_status ? ` HTTP ${latest.http_status}` : ""} · {latest.items} item{latest.items === 1 ? "" : "s"} · {formatBytes(latest.bytes_sent)} · {latest.duration_ms != null ? `${latest.duration_ms} ms` : "—"} · {formatDateTime(latest.created_at)}
                            </span>
                          ) : latestStatus ? (
                            <span>Last known status: {statusBadge(latestStatus)} {formatDateTime(channel.last_delivery_at)}</span>
                          ) : (
                            <span className="muted">No deliveries yet</span>
                          )}
                          {channel.last_test_at && <span className="muted"> · test {channel.last_test_ok ? "passed" : "failed"} {formatDateTime(channel.last_test_at)}</span>}
                          {latest?.error && <div className="channel-error">{latest.error}</div>}
                        </div>
                      </div>
                      <div className="channel-actions">
                        <button className="btn btn-small" type="button" disabled={busy} onClick={() => run(async () => { const result = await api<any>(`/api/v1/channels/${channel.id}/test`, { method: "POST" }); if (!result.ok) throw new Error(result.error || "Test delivery failed."); }, `Test message sent to ${channel.name}.`)}><RotateCw size={13} aria-hidden="true" />Test</button>
                        <button className="btn btn-small" type="button" disabled={busy} onClick={() => startEdit(channel)}><Pencil size={13} aria-hidden="true" />Edit</button>
                        <button className="btn btn-small" type="button" disabled={busy} onClick={() => run(async () => { await api(`/api/v1/channels/${channel.id}`, { method: "PATCH", body: JSON.stringify({ enabled: !channel.enabled }) }); }, channel.enabled ? "Channel paused." : "Channel enabled.")}>{channel.enabled ? "Pause" : "Enable"}</button>
                        <details className="action-menu">
                          <summary className="btn btn-small">More</summary>
                          <div className="action-menu-panel">
                            <ResourceActions kind="channels" id={channel.id} name={channel.name} onChanged={load} />
                            {channel.type === "webhook" && (
                              <button className="btn btn-small" type="button" disabled={busy} onClick={() => run(async () => { const result = await api<any>(`/api/v1/channels/${channel.id}/rotate-secret`, { method: "POST", body: JSON.stringify({ overlap_hours: 24 }) }); setSecretReveal({ name: channel.name, secret: result.signing_secret, label: "New signing secret (previous key remains valid for 24 h)" }); }, "Signing secret rotated.")}>Rotate signing key</button>
                            )}
                            <button className="btn btn-small danger" type="button" disabled={busy} onClick={() => setDeleteTarget(channel)}><Trash2 size={13} aria-hidden="true" />Delete channel</button>
                          </div>
                        </details>
                      </div>
                    </article>
                  );
                })}
              </div>
            )}
          </section>

          <section className="panel">
            <div className="panel-head">
              <h2>Delivery log</h2>
              <div className="delivery-log-tools">
                <label className="search-field delivery-search">
                  <span className="sr-only">Search deliveries</span>
                  <input aria-label="Search deliveries" type="search" placeholder="Search channel, job, error…" value={deliveryQuery} onChange={(e) => setDeliveryQuery(e.target.value)} />
                </label>
                <select aria-label="Filter delivery status" value={deliveryFilter} onChange={(e) => setDeliveryFilter(e.target.value)}>
                  <option value="all">All statuses</option><option value="ok">Delivered</option><option value="error">Failed</option><option value="pending">Pending</option><option value="skipped">Skipped</option>
                </select>
                <input aria-label="From date" type="date" value={dateFrom} onChange={(e) => setDateFrom(e.target.value)} />
                <input aria-label="To date" type="date" value={dateTo} onChange={(e) => setDateTo(e.target.value)} />
                <a className="btn btn-small" href={`/api/v1/deliveries/export?${exportQuery}`}>Export CSV</a>
                <span className="panel-note">{filteredDeliveries.length} shown</span>
              </div>
            </div>
            {showLoading ? <SkeletonTable label="Loading delivery log…" rows={5} cols={5} /> : filteredDeliveries.length === 0 ? (
              <EmptyState icon="file-text-color" title={deliveries.length ? "No deliveries match this filter" : "Nothing delivered yet"} compact>
                When a job with a channel runs, each attempt is recorded here with timing, payload size, response code and retry state.
              </EmptyState>
            ) : (
              <table className="table delivery-table responsive-table">
                <thead><tr><th>Status</th><th>Channel</th><th>Job / run</th><th>Items</th><th>Transfer</th><th>When</th><th>Actions</th></tr></thead>
                <tbody>
                  {filteredDeliveries.map((delivery) => {
                    const relatedChannel = channels.find((channel) => channel.id === delivery.channel_id);
                    return (
                      <tr key={delivery.id}>
                        <td data-label="Status">{statusBadge(delivery.status)}{delivery.http_status ? <span className="small muted"> HTTP {delivery.http_status}</span> : null}</td>
                        <td data-label="Channel">{delivery.channel_name || `Channel #${delivery.channel_id}`}</td>
                        <td data-label="Job / run" className="small">{delivery.job_name || "—"}{delivery.run_id ? <div className="muted">run #{delivery.run_id}</div> : null}</td>
                        <td data-label="Items">{delivery.items}</td>
                        <td data-label="Transfer" className="small muted">{formatBytes(delivery.bytes_sent)} · {delivery.duration_ms != null ? `${delivery.duration_ms} ms` : "—"}{delivery.attempts ? ` · ${delivery.attempts} attempt${delivery.attempts === 1 ? "" : "s"}` : ""}</td>
                        <td data-label="When" className="muted small">{formatDateTime(delivery.created_at || delivery.updated_at)}</td>
                        <td data-label="Actions">
                          {delivery.status === "error" && delivery.job_id && delivery.run_id && (
                            <button className="btn btn-small" type="button" disabled={busy} onClick={() => run(async () => { await api(`/api/v1/deliveries/${delivery.id}/retry`, { method: "POST" }); }, "Delivery queued for retry.")}>Retry</button>
                          )}
                          {delivery.status === "skipped" && relatedChannel && !relatedChannel.enabled && (
                            <button className="btn btn-small" type="button" disabled={busy} onClick={() => run(() => enableChannel(relatedChannel.id), "Channel enabled. Failed or skipped deliveries are not retried automatically.")}>Enable channel</button>
                          )}
                          {delivery.error && <div className="delivery-error small" title={delivery.error}>{delivery.error}</div>}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            )}
          </section>
        </div>

        <aside className="stack">
          <section className="panel channel-form-panel">
            <div className="panel-head">
              <h2>{editingId === null ? "Add channel" : "Edit channel"}</h2>
              {editingId !== null && <button className="btn btn-small" type="button" onClick={resetForm}><X size={13} aria-hidden="true" />Cancel</button>}
            </div>
            <form className="stack channel-form" onSubmit={(event) => { event.preventDefault(); saveChannel(); }}>
              <label>Name<input name="channel_name" autoComplete="off" value={name} onChange={(e) => setName(e.target.value)} placeholder="Team alerts" required maxLength={80} /></label>
              <label>Type
                <select name="channel_type" value={type} onChange={(e) => setType(e.target.value)}>
                  <option value="webhook">Webhook</option><option value="slack">Slack</option><option value="discord">Discord</option><option value="sftp">SFTP</option><option value="local">Local folder</option><option value="apprise">Apprise</option>
                </select>
                <span className="field-hint">{TYPE_COPY[type]}</span>
              </label>
              <label>{editingId === null ? DESTINATION_FIELD[type].label : `Replace ${DESTINATION_FIELD[type].label.toLowerCase()} (optional)`}
                <input name="channel_url" type="text" inputMode="url" spellCheck={false} value={url} onChange={(e) => setUrl(e.target.value)} placeholder={editingId === null ? DESTINATION_FIELD[type].placeholder : "Leave blank to keep current destination"} required={editingId === null} />
                <span className="field-hint">{DESTINATION_FIELD[type].hint}</span>
              </label>
              <label>Delivery mode
                <select name="channel_mode" value={mode} onChange={(e) => setMode(e.target.value)}>
                  <option value="digest">Digest — one batch per run</option><option value="per_item">Per item — one request per result</option>
                </select>
                <span className="field-hint">{MODE_COPY[mode]}</span>
              </label>
              <label className="checkbox-row"><input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} /><span>Enabled</span></label>
              <details className="advanced-fields">
                <summary>Advanced delivery options</summary>
                <div className="stack">
                  {type === "webhook" && (
                    <>
                      <label>Custom headers (one <code>Name: value</code> per line)
                        <textarea rows={2} value={headersText} onChange={(e) => setHeadersText(e.target.value)} placeholder={"X-Team: research\nAuthorization: Bearer …"} spellCheck={false} />
                        <span className="field-hint">Encrypted at rest and never returned in clear text.{editingId !== null ? " Leave blank to keep saved headers." : ""}</span>
                      </label>
                      <label>Webhook body template (optional Jinja)
                        <textarea rows={3} value={template} onChange={(e) => setTemplate(e.target.value)} placeholder={'{"event": "{{ event }}", "items": {{ items | tojson }}}'} spellCheck={false} />
                        <span className="field-hint">Rendered in a sandbox with the event payload. Leave blank for the default JSON payload.</span>
                      </label>
                    </>
                  )}
                  <div className="field-grid">
                    <label>Digest window start (UTC)<input type="time" value={digestStart} onChange={(e) => setDigestStart(e.target.value)} /></label>
                    <label>Digest window end (UTC)<input type="time" value={digestEnd} onChange={(e) => setDigestEnd(e.target.value)} /></label>
                  </div>
                  <div className="field-grid">
                    <label>Batch window (minutes)<input type="number" min={0} max={1440} value={batchMinutes} onChange={(e) => setBatchMinutes(e.target.value)} /></label>
                    <label>Rate limit (per minute)<input type="number" min={0} max={10000} value={rateLimit} onChange={(e) => setRateLimit(e.target.value)} /></label>
                  </div>
                </div>
              </details>
              <button className="btn primary" type="submit" disabled={busy || !name.trim() || (editingId === null && !url.trim())}>{busy ? "Saving…" : editingId === null ? <><Plus size={14} strokeWidth={2} aria-hidden="true" />Add channel</> : "Save changes"}</button>
            </form>
          </section>

          {secretReveal && (
            <section className="panel secret-panel">
              <div className="panel-head"><h2>{secretReveal.label}</h2><button className="btn btn-small" type="button" onClick={() => setSecretReveal(null)}><X size={13} aria-hidden="true" />Dismiss</button></div>
              <p className="small muted">Copy this secret now — it will not be shown again. {secretReveal.name} signs every webhook with <code>X-Wraith-Signature: t=&lt;timestamp&gt;,v1=&lt;hmac&gt;</code> over <code>timestamp.body</code>.</p>
              <div className="secret-value mono">{secretReveal.secret}</div>
              <div className="row" style={{ marginTop: ".55rem" }}><CopyValue value={secretReveal.secret} /></div>
            </section>
          )}

          <section className="panel">
            <div className="panel-head"><h2>How transfers stay safe</h2></div>
            <ul className="safety-list small muted">
              <li><strong>Destination-aware validation</strong> — webhooks require HTTPS and reject private/credentialed URLs by default; SFTP credentials, host-key checks and Apprise URLs are validated.</li>
              <li><strong>Scoped local storage</strong> — local channels only write inside the configured delivery volume; traversal and outside paths are rejected.</li>
              <li><strong>Encrypted at rest</strong> — destination URLs (including SFTP credentials and Apprise tokens), custom headers and signing secrets are stored encrypted and masked in the UI/API.</li>
              <li><strong>Signed webhooks</strong> — verify <code>X-Wraith-Signature</code> and timestamp before trusting a payload. During rotation, the previous key stays valid for the overlap window.</li>
              <li><strong>Idempotent retries</strong> — <code>X-Wraith-Delivery</code> stays stable across retries; verify and dedupe on your side.</li>
              <li><strong>Test before wiring jobs</strong> — send a test message, then attach the channel to a job.</li>
            </ul>
          </section>
        </aside>
      </div>

      <ConfirmDialog open={Boolean(deleteTarget)} title={deleteTarget ? `Delete ${deleteTarget.name}?` : "Delete channel"} confirmLabel="Delete channel" danger busy={busy} onCancel={() => setDeleteTarget(null)} onConfirm={confirmDelete}>
        This removes the channel and its delivery history. Jobs using it will no longer deliver to it. This cannot be undone.
      </ConfirmDialog>
    </>
  );
}
