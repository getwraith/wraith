"use client";
import { useEffect, useState } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { Breadcrumbs } from "@/components/Breadcrumbs";
import { Eye, Play, RefreshCw, RotateCcw, Trash2, XCircle } from "lucide-react";
import { CodeEditor } from "@/components/CodeEditor";
import { ResourceActions } from "@/components/ResourceActions";
import { JobTimelineGraph, type TimelineData } from "@/components/JobTimeline";
import { api } from "@/lib/api";
import { docsHref } from "@/lib/docs";
import { formatDateTime, formatInterval } from "@/lib/format";
import { useMinLoading } from "@/lib/useMinLoading";
import { EmptyState, SkeletonDetail } from "@/components/State";

function StepView({ step }: { step: any }) {
  return (
    <div className={`preview-step ${step.error ? "fail" : ""}`}>
      <h3><span>{step.id} <span className="muted">· {step.type}</span></span><span className="small muted">{step.in} → {step.out ?? "?"}</span></h3>
      <div className="small muted">{step.type === "condition" ? `${step.yes} yes / ${step.no} no` : `${step.skipped ?? step.duplicates ?? step.truncated ?? step.failed ?? 0} affected`}</div>
      {step.error && <p className="error" style={{ marginTop: ".4rem" }}>{step.error}</p>}
      {step.then?.map((child: any) => <StepView step={child} key={`t-${child.id}`} />)}
      {step.else?.map((child: any) => <StepView step={child} key={`e-${child.id}`} />)}
      {step.samples?.length > 0 && <pre>{JSON.stringify(step.samples.slice(0, 2), null, 2)}</pre>}
    </div>
  );
}

export default function JobDetail() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const [detail, setDetail] = useState<any>(null);
  const [timeline, setTimeline] = useState<TimelineData | null>(null);
  const [workflow, setWorkflow] = useState("");
  const [preview, setPreview] = useState<any>(null);
  const [channels, setChannels] = useState<any[]>([]);
  const [selectedChannels, setSelectedChannels] = useState<number[]>([]);
  const [proxySession, setProxySession] = useState("rotate");
  const [selectedRunId, setSelectedRunId] = useState<number | null>(null);
  const [selectedRun, setSelectedRun] = useState<any>(null);
  const [error, setError] = useState("");
  const [status, setStatus] = useState("");
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const load = () => Promise.all([api<any>(`/api/v1/jobs/${id}`), api<any>("/api/v1/channels"), api<any>(`/api/v1/jobs/${id}/timeline?days=84`)])
    .then(([d, c, t]) => {
      setDetail(d.job);
      setTimeline(t);
      setWorkflow(d.job.workflow);
      setChannels(c.channels);
      setSelectedChannels(d.job.channel_ids);
      setProxySession(d.job.proxy_session || "rotate");
      setSelectedRunId((current) => (current && d.job.runs?.some((run: any) => run.id === current) ? current : d.job.latest_run_id ?? null));
    })
    .catch((e) => setError(String(e)))
    .finally(() => setLoading(false));
  useEffect(() => { load(); }, [id]);
  useEffect(() => {
    if (!selectedRunId) { setSelectedRun(null); return; }
    api<any>(`/api/v1/runs/${selectedRunId}`).then((d) => setSelectedRun(d.run)).catch((e) => setError(String(e)));
  }, [selectedRunId]);
  const hasRunning = detail?.runs?.some((run: any) => run.status === "running");
  useEffect(() => {
    if (!hasRunning) return;
    const timer = setInterval(async () => {
      await load();
      if (selectedRunId) {
        try { const d = await api<any>(`/api/v1/runs/${selectedRunId}`); setSelectedRun(d.run); } catch { /* keep polling */ }
      }
    }, 3500);
    return () => clearInterval(timer);
  }, [hasRunning, selectedRunId]);
  const runAction = async (runId: number, action: "retry" | "cancel") => {
    setBusy(true); setError(""); setStatus("");
    try {
      await api(`/api/v1/runs/${runId}/${action}`, { method: "POST" });
      setStatus(action === "retry" ? "Run queued." : "Run cancelled.");
      await load();
    } catch (e) { setError(String(e)); } finally { setBusy(false); }
  };
  const showLoading = useMinLoading(loading);
  if (showLoading || !detail) {
    return error && !detail ? <div className="error">{error}</div> : (
      <SkeletonDetail label="Loading job…" />
    );
  }
  return (
    <>
      <Breadcrumbs items={[{ label: "Jobs", href: "/jobs" }, { label: detail.name }]} />
      <header className="page-head"><div><h1>{detail.name}</h1><p>{detail.description || "A repeatable collection workflow."}</p><div className="row" style={{ marginTop: ".6rem" }}><span className={`badge ${detail.enabled ? "green" : ""}`}>{detail.enabled ? "enabled" : "paused"}</span><span className="meta-text">{formatInterval(detail.interval_minutes)} · {detail.source_ids.length} source{detail.source_ids.length === 1 ? "" : "s"} · {detail.channel_ids.length} channel{detail.channel_ids.length === 1 ? "" : "s"}</span></div></div><div className="row" style={{ flexWrap: "wrap" }}><ResourceActions kind="jobs" id={id} name={detail.name} redirectAfterDuplicate="/jobs" redirectAfterTransfer="/jobs" /><Link className="btn" href={`/results/${id}`}>Job results</Link><button className="btn" onClick={load}><RefreshCw size={14} strokeWidth={2} aria-hidden="true" />Reload</button><button className="btn" onClick={async () => { setBusy(true); setError(""); setStatus("Previewing against cached samples…"); try { const data = await api<any>(`/api/v1/jobs/${id}/preview`, { method: "POST", body: JSON.stringify({ workflow }) }); setPreview(data); setStatus(`Preview: ${data.count} final items.`); } catch (e) { setError(String(e)); setStatus(""); } finally { setBusy(false); } }} disabled={busy}><Eye size={14} strokeWidth={2} aria-hidden="true" />Preview</button><button className="btn primary" title="Manual run — reprocesses existing job items" onClick={async () => { setBusy(true); setError(""); try { await api(`/api/v1/jobs/${id}/run`, { method: "POST" }); setStatus("Run queued. Check Runs for progress."); await load(); } catch (e) { setError(String(e)); } finally { setBusy(false); } }} disabled={busy}><Play size={14} strokeWidth={2} aria-hidden="true" />Run now</button></div></header>
      {error && <div className="error">{error}</div>}
      {status && <div className="success">{status}</div>}
      {timeline && <JobTimelineGraph data={timeline} />}
      <div className="workspace">
        <div className="stack">
          <section className="panel"><div className="panel-head"><h2>Workflow source</h2><span className="panel-note">YAML + embedded Python · saved v{detail.revisions?.[0]?.revision}</span></div><div className="docs-links" style={{ marginBottom: ".6rem" }}><a href={docsHref("workflow-language")} target="_blank" rel="noreferrer">Workflow reference</a><a href={docsHref("entities")} target="_blank" rel="noreferrer">Runs &amp; data model</a></div><div className="code-wrap"><CodeEditor value={workflow} onChange={setWorkflow} language="workflow" height="500px" /></div><div className="row" style={{ marginTop: ".8rem" }}><button className="btn primary" onClick={async () => { setBusy(true); setError(""); try { await api(`/api/v1/jobs/${id}`, { method: "PATCH", body: JSON.stringify({ workflow }) }); setStatus("Workflow saved as a new revision."); await load(); } catch (e) { setError(String(e)); } finally { setBusy(false); } }} disabled={busy}>Save workflow</button></div></section>
          {preview && <section className="panel"><div className="panel-head"><h2>Step preview</h2><span className="panel-note">{preview.count} final items</span></div>
            {preview.sample_freshness && <p className="hint" style={{ marginBottom: ".5rem" }}>Samples: {Object.entries(preview.sample_freshness).map(([sourceId, info]: [string, any]) => `source ${sourceId}: ${info.item_count} items${info.created_at ? ` (${formatDateTime(info.created_at)})` : ""}`).join(" · ")}</p>}
            <div className="stack">{preview.steps.map((step: any) => <StepView step={step} key={step.id} />)}</div>{preview.warnings?.map((warning: string, i: number) => <p className="hint" key={i}>{warning}</p>)}</section>}
          {(selectedRun?.selected_items?.length > 0 || detail.latest_results?.length > 0) && (() => {
            const runId = selectedRun?.id ?? detail.latest_run_id;
            const results = selectedRun?.selected_items ?? detail.latest_results ?? [];
            return <section className="panel">
              <div className="panel-head"><h2>Selected results</h2><span className="panel-note">{results.length} selected · run #{runId} · <Link href={`/results/${id}`}>Open results page</Link></span></div>
              <div className="row" style={{ marginBottom: ".6rem" }}>
                <a className="btn btn-small" href={`/api/v1/runs/${runId}/results/export?format=csv`}>Export results CSV</a>
                <a className="btn btn-small" href={`/api/v1/runs/${runId}/results/export?format=json`}>Export results JSON</a>
              </div>
              {selectedRun?.stats?.length > 0 && <p className="hint" style={{ marginBottom: ".5rem" }}>Steps: {selectedRun.stats.map((step: any) => `${step.id} ${step.in ?? "?"}→${step.out ?? "?"}`).join(" · ")}</p>}
              {selectedRun?.warnings?.length > 0 && selectedRun.warnings.map((warning: string, i: number) => <p className="hint" key={i}>{warning}</p>)}
              <table className="table">
                <thead><tr><th>Title</th><th>Fields</th></tr></thead>
                <tbody>
                  {results.map((item: any, index: number) => (
                    <tr key={item.url || index}>
                      <td><a href={item.url} target="_blank" rel="noreferrer">{item.title || item.url}</a></td>
                      <td className="small">{Object.keys(item.fields || {}).length ? <div className="sample-fields">{Object.entries(item.fields || {}).map(([key, value]) => <span className="field-chip" key={key}><span className="field-key">{key}</span> {String(value)}</span>)}</div> : <span className="muted">—</span>}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </section>;
          })()}
          <section className="panel"><div className="panel-head"><h2>Runs</h2><span className="panel-note">{hasRunning ? "Running… refreshing automatically" : "Select a run to inspect its selected results"}</span></div>
            {detail.runs?.length ? <table className="table"><thead><tr><th>Run</th><th>Status</th><th>Found</th><th>Selected</th><th>Started</th><th>Actions</th></tr></thead><tbody>{detail.runs.map((run: any) => (
              <tr key={run.id} style={selectedRunId === run.id ? { background: "rgba(62,217,198,.07)" } : undefined}>
                <td className="mono"><button className="link-button" onClick={() => setSelectedRunId(run.id)} disabled={selectedRunId === run.id}>#{run.id}</button></td>
                <td><span className={`badge ${run.status === "success" ? "green" : run.status === "error" ? "red" : run.status === "cancelled" ? "" : "amber"}`}>{run.status}</span></td>
                <td>{run.items_found}</td><td>{run.items_selected}</td><td className="muted small">{formatDateTime(run.started_at)}</td>
                <td><div className="row" style={{ gap: ".3rem" }}><button className="btn btn-small" onClick={() => runAction(run.id, "retry")} disabled={busy || run.status === "running"} title="Rerun this job — reprocesses existing items"><RotateCcw size={12} strokeWidth={2} aria-hidden="true" />Retry</button>{run.status === "running" && <button className="btn btn-small danger" onClick={() => runAction(run.id, "cancel")} disabled={busy}><XCircle size={12} strokeWidth={2} aria-hidden="true" />Cancel</button>}</div></td>
              </tr>
            ))}</tbody></table> : <EmptyState icon="chart-color" title="No runs yet" compact>The first run will show its counts and status here.</EmptyState>}
            {selectedRun?.egress_metrics?.totals && (() => {
              const m = selectedRun.egress_metrics.totals;
              return <p className="hint" style={{ marginTop: ".6rem" }}>Egress for run #{selectedRun.id}: {m.requests ?? 0} requests · block rate {Math.round((m.block_rate || 0) * 100)}% · challenge rate {Math.round((m.challenge_rate || 0) * 100)}% · {m.tor_renews ?? 0} Tor renewals</p>;
            })()}
          </section>
        </div>
        <aside className="stack">
          <section className="panel"><div className="panel-head"><h2>Revisions</h2></div>{detail.revisions?.map((rev: any) => <div className="revision" key={rev.revision}><span>v{rev.revision} · {rev.note}</span><span className="muted small">{formatDateTime(rev.created_at)}</span></div>)}</section>
          <section className="panel"><div className="panel-head"><h2>Delivery</h2><span className="panel-note">{selectedChannels.length} channels</span></div>
            {channels.length === 0 ? <p className="muted small">No channels. <a href="/channels">Create one.</a></p> : channels.map((channel) => <label key={channel.id} style={{ display: "flex", gridTemplateColumns: "auto 1fr", alignItems: "center", gap: ".5rem", padding: ".3rem 0" }}><input style={{ width: "auto" }} type="checkbox" checked={selectedChannels.includes(channel.id)} onChange={(e) => setSelectedChannels(e.target.checked ? [...selectedChannels, channel.id] : selectedChannels.filter((cid) => cid !== channel.id))} /><span>{channel.name} <span className="small muted">({channel.type})</span></span></label>)}
            <button className="btn btn-small" style={{ marginTop: ".5rem" }} onClick={async () => { setBusy(true); setError(""); try { await api(`/api/v1/jobs/${id}`, { method: "PATCH", body: JSON.stringify({ channel_ids: selectedChannels }) }); setStatus("Delivery channels saved."); await load(); } catch (e) { setError(String(e)); } finally { setBusy(false); } }} disabled={busy}>Save channels</button>
            <p className="muted small" style={{ marginTop: ".5rem" }}>Delivery: {detail.dispatch_mode}.</p>
          </section>
          <section className="panel"><div className="panel-head"><h2>Proxy session</h2></div>
            <label style={{ display: "grid", gap: ".25rem", fontSize: ".72rem", color: "var(--brand-mist)" }}>For sources using the proxy pool
              <select value={proxySession} onChange={(e) => setProxySession(e.target.value)}>
                <option value="rotate">Rotate per request</option>
                <option value="sticky">Sticky — one proxy per job run</option>
              </select>
            </label>
            <p className="muted small" style={{ marginTop: ".5rem" }}>Sticky holds one health-weighted proxy for the run; rotate picks a new proxy per request. Per-source selectors and cool-downs still apply.</p>
            <button className="btn btn-small" style={{ marginTop: ".5rem" }} onClick={async () => { setBusy(true); setError(""); try { await api(`/api/v1/jobs/${id}`, { method: "PATCH", body: JSON.stringify({ proxy_session: proxySession }) }); setStatus("Proxy session saved."); await load(); } catch (e) { setError(String(e)); } finally { setBusy(false); } }} disabled={busy}>Save proxy session</button>
          </section>
          <section className="panel"><div className="panel-head"><h2>Danger</h2></div><button className="btn danger" onClick={async () => { if (!confirm(`Delete ${detail.name}?`)) return; await api(`/api/v1/jobs/${id}`, { method: "DELETE" }); router.push("/jobs"); }}><Trash2 size={14} strokeWidth={2} aria-hidden="true" />Delete job</button></section>
        </aside>
      </div>
    </>
  );
}
