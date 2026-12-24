"use client";
import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import { Plus } from "lucide-react";
import { useMinLoading } from "@/lib/useMinLoading";
import { EmptyState, SkeletonTable } from "@/components/State";

export default function ChannelsPage() {
  const [channels, setChannels] = useState<any[]>([]);
  const [name, setName] = useState("");
  const [url, setUrl] = useState("");
  const [type, setType] = useState("webhook");
  const [error, setError] = useState("");
  const [status, setStatus] = useState("");
  const [busy, setBusy] = useState(false);
  const [deliveries, setDeliveries] = useState<any[]>([]);
  const [loading, setLoading] = useState(true);
  const load = () => Promise.all([api<any>("/api/v1/channels"), api<any>("/api/v1/deliveries?limit=30")])
    .then(([c, d]) => { setChannels(c.channels); setDeliveries(d.deliveries); })
    .catch((e) => setError(String(e)))
    .finally(() => setLoading(false));
  useEffect(() => { load(); }, []);
  const showLoading = useMinLoading(loading);
  return (
    <>
      <header className="page-head">
        <div><h1>Delivery</h1><p>Where collected items are sent, and what has gone out.</p></div>
      </header>
      {error && <div className="error">{error}</div>}
      {status && <div className="success">{status}</div>}
      <div className="workspace">
        <div className="stack">
          <section className="panel">
            <div className="panel-head"><h2>Destinations</h2><span className="panel-note">{channels.length}</span></div>
            {showLoading ? <SkeletonTable label="Loading destinations…" rows={4} cols={4} /> : channels.length === 0 ? (
              <EmptyState icon="link-color" title="No destinations yet">
                Add a webhook, Slack or Discord channel to send job output somewhere durable.
              </EmptyState>
            ) : (
              <table className="table"><thead><tr><th>Name</th><th>Type</th><th>Mode</th><th>Status</th></tr></thead><tbody>
                {channels.map((channel) => <tr key={channel.id}><td>{channel.name}</td><td className="small muted">{channel.type}</td><td>{channel.mode}</td><td><span className={`badge ${channel.enabled ? "green" : ""}`}>{channel.enabled ? "enabled" : "off"}</span></td></tr>)}
              </tbody></table>
            )}
          </section>
          <section className="panel">
            <div className="panel-head"><h2>Delivery log</h2><span className="panel-note">{deliveries.length} recent</span></div>
            {showLoading ? <SkeletonTable label="Loading delivery log…" rows={5} cols={5} /> : deliveries.length === 0 ? (
              <EmptyState icon="file-text-color" title="Nothing delivered yet" compact>
                When a job with a channel runs, each attempt is written here with its status.
              </EmptyState>
            ) : <table className="table"><thead><tr><th>Status</th><th>Channel</th><th>Run</th><th>Items</th><th>When</th></tr></thead><tbody>{deliveries.map((d) => <tr key={d.id}><td><span className={`badge ${d.status === "ok" ? "green" : "red"}`}>{d.status}</span></td><td>{d.channel_id}</td><td>{d.run_id || "—"}</td><td>{d.items}</td><td className="muted small">{formatDateTime(d.created_at)}</td></tr>)}</tbody></table>}
          </section>
        </div>
        <aside className="panel">
          <div className="panel-head"><h2>Add channel</h2></div>
          <form className="stack" onSubmit={async (event) => {
            event.preventDefault(); setBusy(true); setError(""); setStatus("");
            try {
              await api("/api/v1/channels", { method: "POST", body: JSON.stringify({ name, type, url, mode: "digest" }) });
              setName(""); setUrl(""); setStatus("Channel created."); await load();
            } catch (e) { setError(String(e)); } finally { setBusy(false); }
          }}>
            <label>Name<input name="channel_name" autoComplete="off" value={name} onChange={(e) => setName(e.target.value)} required /></label>
            <label>Type<select name="channel_type" value={type} onChange={(e) => setType(e.target.value)}><option value="webhook">Webhook</option><option value="slack">Slack</option><option value="discord">Discord</option></select></label>
            <label>URL<input name="channel_url" type="url" inputMode="url" spellCheck={false} value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://hooks…" required /></label>
            <button className="btn primary" disabled={busy}><Plus size={14} strokeWidth={2} aria-hidden="true" />{busy ? "Adding channel…" : "Add channel"}</button>
          </form>
        </aside>
      </div>
    </>
  );
}
