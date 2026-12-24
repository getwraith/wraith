"use client";
import { useEffect, useMemo, useState } from "react";
import { api } from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import { Check, Copy, KeyRound, Pencil, Plus, RotateCw, ShieldCheck, Trash2, X } from "lucide-react";
import { useMinLoading } from "@/lib/useMinLoading";
import { EmptyState, SkeletonTable } from "@/components/State";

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

const TYPE_LABELS: Record<string, string> = { webhook: "Webhook", slack: "Slack", discord: "Discord" };
const TYPE_COPY: Record<string, string> = {
  webhook: "Signed JSON POST to your HTTPS endpoint.",
  slack: "Incoming webhook for a Slack channel.",
  discord: "Incoming webhook for a Discord channel.",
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

function CopyValue({ value }: { value: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <button
      className="btn btn-small"
      type="button"
      onClick={async () => {
        try {
          await navigator.clipboard.writeText(value);
          setCopied(true);
          setTimeout(() => setCopied(false), 1400);
        } catch {
          setCopied(false);
        }
      }}
    >
      {copied ? <Check size={13} aria-hidden="true" /> : <Copy size={13} aria-hidden="true" />}
      {copied ? "Copied" : "Copy"}
    </button>
  );
}

export default function ChannelsPage() {
  const [channels, setChannels] = useState<Channel[]>([]);
  const [deliveries, setDeliveries] = useState<Delivery[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [status, setStatus] = useState("");
  const [busy, setBusy] = useState(false);
  const [deliveryFilter, setDeliveryFilter] = useState("all");

  const [editingId, setEditingId] = useState<number | null>(null);
  const [name, setName] = useState("");
  const [url, setUrl] = useState("");
  const [type, setType] = useState("webhook");
  const [mode, setMode] = useState("digest");
  const [enabled, setEnabled] = useState(true);
  const [secretReveal, setSecretReveal] = useState<{ name: string; secret: string; label: string } | null>(null);

  const load = async () => {
    try {
      const [c, d] = await Promise.all([api<any>("/api/v1/channels"), api<any>("/api/v1/deliveries?limit=60")]);
      setChannels(c.channels || []);
      setDeliveries(d.deliveries || []);
    } catch (e) {
      setError(String(e));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => { load(); }, []);
  const showLoading = useMinLoading(loading);
  const filteredDeliveries = useMemo(
    () => deliveries.filter((delivery) => deliveryFilter === "all" || delivery.status === deliveryFilter),
    [deliveries, deliveryFilter]
  );
  const unhealthy = channels.filter((channel) => channel.last_status === "error").length;
  const active = channels.filter((channel) => channel.enabled).length;

  const resetForm = () => {
    setEditingId(null);
    setName("");
    setUrl("");
    setType("webhook");
    setMode("digest");
    setEnabled(true);
    setError("");
  };

  const startEdit = (channel: Channel) => {
    setEditingId(channel.id);
    setName(channel.name);
    setUrl("");
    setType(channel.type);
    setMode(channel.mode);
    setEnabled(channel.enabled);
    setStatus("");
    setError("");
  };

  const run = async (action: () => Promise<void>, done = "") => {
    setBusy(true);
    setError("");
    setStatus("");
    try {
      await action();
      if (done) setStatus(done);
      await load();
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  };

  const saveChannel = async () => {
    setBusy(true);
    setError("");
    setStatus("");
    try {
      const payload: any = { name, type, mode, enabled };
      if (url.trim() || editingId === null) payload.url = url.trim();
      const response = editingId === null
        ? await api<any>("/api/v1/channels", { method: "POST", body: JSON.stringify(payload) })
        : await api<any>(`/api/v1/channels/${editingId}`, { method: "PATCH", body: JSON.stringify(payload) });
      if (response.signing_secret) {
        setSecretReveal({
          name: response.channel?.name || name,
          secret: response.signing_secret,
          label: editingId === null ? "Signing secret created" : "Signing secret created for webhook",
        });
      }
      setStatus(editingId === null ? "Channel created." : "Channel updated.");
      resetForm();
      await load();
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <header className="page-head">
        <div>
          <h1>Delivery</h1>
          <p>Secure destinations for job results, with signed webhooks, health checks and delivery history.</p>
        </div>
        <button className="btn" onClick={load}><RotateCw size={14} strokeWidth={2} aria-hidden="true" />Refresh</button>
      </header>
      {error && <div className="error" role="alert">{error}</div>}
      {status && <div className="success" role="status">{status}</div>}

      <div className="channel-overview">
        <div className="channel-stat"><span className="eyebrow">Destinations</span><strong>{channels.length}</strong><span className="small muted">{active} enabled</span></div>
        <div className="channel-stat"><span className="eyebrow">Needs attention</span><strong className={unhealthy ? "tone-red" : ""}>{unhealthy}</strong><span className="small muted">last delivery failed</span></div>
        <div className="channel-stat"><span className="eyebrow">Delivery safety</span><strong className="stat-icon"><ShieldCheck size={22} strokeWidth={1.8} aria-hidden="true" /></strong><span className="small muted">HTTPS only · secrets encrypted · HMAC signatures</span></div>
      </div>

      <div className="workspace channel-workspace">
        <div className="stack">
          <section className="panel">
            <div className="panel-head"><h2>Destinations</h2><span className="panel-note">{channels.length} configured</span></div>
            {showLoading ? <SkeletonTable label="Loading destinations…" rows={4} cols={5} /> : channels.length === 0 ? (
              <EmptyState icon="link-color" title="No destinations yet">
                Add a signed webhook, Slack webhook or Discord webhook to send job output somewhere durable.
              </EmptyState>
            ) : (
              <div className="channel-list">
                {channels.map((channel) => (
                  <article key={channel.id} className={`channel-card ${!channel.enabled ? "is-disabled" : ""}`}>
                    <div className="channel-main">
                      <div className="channel-title-row">
                        <h3>{channel.name}</h3>
                        <span className="type-pill">{TYPE_LABELS[channel.type] || channel.type}</span>
                        <span className="mode-pill">{channel.mode}</span>
                        {!channel.enabled && <span className="badge">paused</span>}
                      </div>
                      <div className="channel-url mono small">{channel.url_masked}</div>
                      <div className="channel-meta small muted">
                        {channel.job_count ? `${channel.job_count} job${channel.job_count === 1 ? "" : "s"}` : "Not attached to a job"}
                        {channel.type === "webhook" && channel.has_signing_secret ? " · signed with X-Wraith-Signature" : ""}
                      </div>
                      <div className="channel-health small">
                        {channel.last_status ? (
                          <span>Last delivery: {statusBadge(channel.last_status)} <span className="muted">{formatDateTime(channel.last_delivery_at)}</span></span>
                        ) : (
                          <span className="muted">No deliveries yet</span>
                        )}
                        {channel.last_test_at && (
                          <span className="muted"> · test {channel.last_test_ok ? "passed" : "failed"} {formatDateTime(channel.last_test_at)}</span>
                        )}
                        {channel.last_status === "error" && channel.last_error && <div className="channel-error">{channel.last_error}</div>}
                      </div>
                    </div>
                    <div className="channel-actions">
                      <button className="btn btn-small" disabled={busy} onClick={() => run(async () => {
                        const result = await api<any>(`/api/v1/channels/${channel.id}/test`, { method: "POST" });
                        if (!result.ok) throw new Error(result.error || `Test failed with HTTP ${result.http_status || "error"}.`);
                      }, `Test message sent to ${channel.name}.`)}><RotateCw size={13} aria-hidden="true" />Test</button>
                      <button className="btn btn-small" disabled={busy} onClick={() => startEdit(channel)}><Pencil size={13} aria-hidden="true" />Edit</button>
                      <button className="btn btn-small" disabled={busy} onClick={() => run(async () => {
                        await api(`/api/v1/channels/${channel.id}`, { method: "PATCH", body: JSON.stringify({ enabled: !channel.enabled }) });
                      }, channel.enabled ? "Channel paused." : "Channel enabled.")}>{channel.enabled ? "Pause" : "Enable"}</button>
                      {channel.type === "webhook" && (
                        <button className="btn btn-small" title="Rotate signing secret" disabled={busy} onClick={() => run(async () => {
                          const result = await api<any>(`/api/v1/channels/${channel.id}/rotate-secret`, { method: "POST" });
                          setSecretReveal({ name: channel.name, secret: result.signing_secret, label: "New signing secret" });
                        }, "Signing secret rotated.")}><KeyRound size={13} aria-hidden="true" />Rotate key</button>
                      )}
                      <button className="btn btn-small danger" disabled={busy} onClick={() => {
                        if (!confirm(`Delete ${channel.name}? Its delivery history will also be removed.`)) return;
                        run(async () => { await api(`/api/v1/channels/${channel.id}`, { method: "DELETE" }); }, "Channel deleted.");
                      }}><Trash2 size={13} aria-hidden="true" />Delete</button>
                    </div>
                  </article>
                ))}
              </div>
            )}
          </section>

          <section className="panel">
            <div className="panel-head">
              <h2>Delivery log</h2>
              <div className="delivery-log-tools">
                <select aria-label="Filter delivery status" value={deliveryFilter} onChange={(e) => setDeliveryFilter(e.target.value)}>
                  <option value="all">All statuses</option>
                  <option value="ok">Delivered</option>
                  <option value="error">Failed</option>
                  <option value="pending">Pending</option>
                  <option value="skipped">Skipped</option>
                </select>
                <span className="panel-note">{filteredDeliveries.length} shown</span>
              </div>
            </div>
            {showLoading ? <SkeletonTable label="Loading delivery log…" rows={5} cols={5} /> : filteredDeliveries.length === 0 ? (
              <EmptyState icon="file-text-color" title={deliveries.length ? "No deliveries match this filter" : "Nothing delivered yet"} compact>
                When a job with a channel runs, each attempt is recorded here with timing, payload size, response code and retry state.
              </EmptyState>
            ) : (
              <div className="table-scroll">
                <table className="table delivery-table">
                  <thead><tr><th>Status</th><th>Channel</th><th>Job / run</th><th>Items</th><th>Transfer</th><th>When</th><th></th></tr></thead>
                  <tbody>
                    {filteredDeliveries.map((delivery) => (
                      <tr key={delivery.id}>
                        <td>{statusBadge(delivery.status)} {delivery.http_status ? <span className="small muted">HTTP {delivery.http_status}</span> : null}</td>
                        <td>{delivery.channel_name || `Channel #${delivery.channel_id}`}</td>
                        <td className="small">{(delivery.job_name || "—")}{delivery.run_id ? <div className="muted">run #{delivery.run_id}</div> : null}</td>
                        <td>{delivery.items}</td>
                        <td className="small muted">{formatBytes(delivery.bytes_sent)} · {delivery.duration_ms != null ? `${delivery.duration_ms} ms` : "—"}{delivery.attempts ? ` · ${delivery.attempts} attempt${delivery.attempts === 1 ? "" : "s"}` : ""}</td>
                        <td className="muted small">{formatDateTime(delivery.updated_at || delivery.created_at)}</td>
                        <td>
                          {delivery.status !== "ok" && delivery.job_id && delivery.run_id && (
                            <button className="btn btn-small" disabled={busy} onClick={() => run(async () => {
                              await api(`/api/v1/deliveries/${delivery.id}/retry`, { method: "POST" });
                            }, "Delivery queued for retry.")}>Retry</button>
                          )}
                          {delivery.error && <div className="delivery-error small" title={delivery.error}>{delivery.error}</div>}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        </div>

        <aside className="stack">
          <section className="panel channel-form-panel">
            <div className="panel-head">
              <h2>{editingId === null ? "Add channel" : "Edit channel"}</h2>
              {editingId !== null && <button className="btn btn-small" onClick={resetForm}><X size={13} aria-hidden="true" />Cancel</button>}
            </div>
            <form className="stack channel-form" onSubmit={(event) => { event.preventDefault(); saveChannel(); }}>
              <label>Name<input name="channel_name" autoComplete="off" value={name} onChange={(e) => setName(e.target.value)} placeholder="Team alerts" required maxLength={80} /></label>
              <label>Type
                <select name="channel_type" value={type} onChange={(e) => setType(e.target.value)}>
                  <option value="webhook">Webhook</option>
                  <option value="slack">Slack</option>
                  <option value="discord">Discord</option>
                </select>
                <span className="field-hint">{TYPE_COPY[type]}</span>
              </label>
              <label>{editingId === null ? "Webhook URL" : "Replace webhook URL (optional)"}
                <input name="channel_url" type="url" inputMode="url" spellCheck={false} value={url} onChange={(e) => setUrl(e.target.value)} placeholder={editingId === null ? "https://hooks.example.com/…" : "Leave blank to keep current URL"} required={editingId === null} />
                <span className="field-hint">HTTPS only. Stored encrypted; never shown in full or sent to agents.</span>
              </label>
              <label>Delivery mode
                <select name="channel_mode" value={mode} onChange={(e) => setMode(e.target.value)}>
                  <option value="digest">Digest — one batch per run</option>
                  <option value="per_item">Per item — one request per result</option>
                </select>
                <span className="field-hint">{MODE_COPY[mode]}</span>
              </label>
              <label className="checkbox-row"><input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} /><span>Enabled</span></label>
              <button className="btn primary" disabled={busy || !name.trim() || (editingId === null && !url.trim())}><Plus size={14} strokeWidth={2} aria-hidden="true" />{busy ? "Saving…" : editingId === null ? "Add channel" : "Save changes"}</button>
            </form>
          </section>

          {secretReveal && (
            <section className="panel secret-panel">
              <div className="panel-head"><h2>{secretReveal.label}</h2><button className="btn btn-small" onClick={() => setSecretReveal(null)}><X size={13} aria-hidden="true" />Dismiss</button></div>
              <p className="small muted">Copy this secret now — it will not be shown again. {secretReveal.name} signs every webhook with <code>X-Wraith-Signature: t=&lt;timestamp&gt;,v1=&lt;hmac&gt;</code> over <code>timestamp.body</code>.</p>
              <div className="secret-value mono">{secretReveal.secret}</div>
              <div className="row" style={{ marginTop: ".55rem" }}><CopyValue value={secretReveal.secret} /></div>
            </section>
          )}

          <section className="panel">
            <div className="panel-head"><h2>How transfers stay safe</h2></div>
            <ul className="safety-list small muted">
              <li><strong>HTTPS only</strong> — private, loopback and credentialed URLs are rejected by default.</li>
              <li><strong>Encrypted at rest</strong> — webhook URLs and signing secrets are stored encrypted and masked in the UI/API.</li>
              <li><strong>Signed webhooks</strong> — verify <code>X-Wraith-Signature</code> and timestamp before trusting a payload.</li>
              <li><strong>Idempotent retries</strong> — <code>X-Wraith-Delivery</code> stays stable across retries; verify and dedupe on your side.</li>
              <li><strong>Test before wiring jobs</strong> — send a test message, then attach the channel to a job.</li>
            </ul>
          </section>
        </aside>
      </div>
    </>
  );
}
