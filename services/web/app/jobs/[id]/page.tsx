"use client";
import { useEffect, useState } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { Eye, Pause, Play, RefreshCw, RotateCcw, Trash2, XCircle } from "lucide-react";
import { Breadcrumbs } from "@/components/Breadcrumbs";
import { ConfirmDialog } from "@/components/ConfirmDialog";
import { CodeEditor } from "@/components/CodeEditor";
import { ResourceActions } from "@/components/ResourceActions";
import { ScheduleField } from "@/components/ScheduleField";
import { JobTimelineGraph, type TimelineData } from "@/components/JobTimeline";
import { api } from "@/lib/api";
import { docsHref } from "@/lib/docs";
import { countLabel, formatDateTime } from "@/lib/format";
import { useMinLoading } from "@/lib/useMinLoading";
import { EmptyState, SkeletonDetail } from "@/components/State";

type Baseline = { workflow: string; channels: number[]; proxySession: string };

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

function sameNumbers(a: number[], b: number[]): boolean {
  return a.length === b.length && [...a].sort((x, y) => x - y).every((value, index) => value === [...b].sort((x, y) => x - y)[index]);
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
  const [baseline, setBaseline] = useState<Baseline | null>(null);
  const [selectedRunId, setSelectedRunId] = useState<number | null>(null);
  const [selectedRun, setSelectedRun] = useState<any>(null);
  const [error, setError] = useState("");
  const [status, setStatus] = useState("");
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [deleteOpen, setDeleteOpen] = useState(false);

  const load = (options: { preserveDraft?: boolean } = {}) => Promise.all([
    api<any>(`/api/v1/jobs/${id}`),
    api<any>("/api/v1/channels"),
    api<any>(`/api/v1/jobs/${id}/timeline?days=84`),
  ])
    .then(([d, c, t]) => {
      setDetail(d.job);
      setTimeline(t);
      setChannels(c.channels || []);
      if (!options.preserveDraft) {
        const savedChannels = [...(d.job.channel_ids || [])];
        const savedProxy = d.job.proxy_session || "rotate";
        setWorkflow(d.job.workflow);
        setSelectedChannels(savedChannels);
        setProxySession(savedProxy);
        setBaseline({ workflow: d.job.workflow, channels: savedChannels, proxySession: savedProxy });
      }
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
      await load({ preserveDraft: true });
      if (selectedRunId) {
        try { const d = await api<any>(`/api/v1/runs/${selectedRunId}`); setSelectedRun(d.run); } catch { /* keep polling */ }
      }
    }, 3500);
    return () => clearInterval(timer);
  }, [hasRunning, selectedRunId]);

  const workflowDirty = Boolean(baseline && workflow !== baseline.workflow);
  const channelsDirty = Boolean(baseline && !sameNumbers(selectedChannels, baseline.channels));
  const proxyDirty = Boolean(baseline && proxySession !== baseline.proxySession);
  const dirty = workflowDirty || channelsDirty || proxyDirty;

  useEffect(() => {
    if (!dirty) return;
    const warn = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = ""; };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  const showLoading = useMinLoading(loading);
  if (showLoading || !detail) {
    return error && !detail ? <div className="error" role="alert">{error}</div> : <SkeletonDetail label="Loading job…" />;
  }

  const savedVersion = detail.revisions?.[0]?.revision ?? 1;

  const reload = () => {
    if (dirty && !window.confirm("Discard your unsaved job changes?")) return;
    setError(""); setStatus("");
    load();
  };

  const toggleEnabled = async () => {
    setBusy(true); setError(""); setStatus("");
    try {
      const next = !detail.enabled;
      await api(`/api/v1/jobs/${id}`, { method: "PATCH", body: JSON.stringify({ enabled: next }) });
      setDetail((current: any) => ({ ...current, enabled: next }));
      setStatus(next ? "Job enabled and schedule active." : "Job paused. Existing results and delivery history are unchanged.");
    } catch (e) { setError(String(e)); } finally { setBusy(false); }
  };

  const saveWorkflow = async () => {
    setBusy(true); setError(""); setStatus("");
    try {
      await api(`/api/v1/jobs/${id}`, { method: "PATCH", body: JSON.stringify({ workflow }) });
      await load({ preserveDraft: true });
      setBaseline((current) => current ? { ...current, workflow } : current);
      setStatus("Workflow saved as a new revision.");
    } catch (e) { setError(String(e)); } finally { setBusy(false); }
  };

  const previewDraft = async () => {
    setBusy(true); setError(""); setStatus("Previewing draft against cached samples…");
    try {
      const data = await api<any>(`/api/v1/jobs/${id}/preview`, { method: "POST", body: JSON.stringify({ workflow }) });
      setPreview(data);
      setStatus(`Draft preview: ${data.count} final items (uses your draft workflow, not the saved revision).`);
    } catch (e) { setError(String(e)); setStatus(""); } finally { setBusy(false); }
  };

  const runJob = async () => {
    setBusy(true); setError(""); setStatus("");
    try {
      await api(`/api/v1/jobs/${id}/run`, { method: "POST" });
      setStatus(`Run queued using saved v${savedVersion}. Check Runs for progress.`);
      await load({ preserveDraft: true });
    } catch (e) { setError(String(e)); } finally { setBusy(false); }
  };

  const saveChannels = async () => {
    setBusy(true); setError(""); setStatus("");
    try {
      await api(`/api/v1/jobs/${id}`, { method: "PATCH", body: JSON.stringify({ channel_ids: selectedChannels }) });
      setDetail((current: any) => ({ ...current, channel_ids: selectedChannels }));
      setBaseline((current) => current ? { ...current, channels: [...selectedChannels] } : current);
      setStatus("Delivery channels saved.");
    } catch (e) { setError(String(e)); } finally { setBusy(false); }
  };

  const saveProxy = async () => {
    setBusy(true); setError(""); setStatus("");
    try {
      await api(`/api/v1/jobs/${id}`, { method: "PATCH", body: JSON.stringify({ proxy_session: proxySession }) });
      setDetail((current: any) => ({ ...current, proxy_session: proxySession }));
      setBaseline((current) => current ? { ...current, proxySession } : current);
      setStatus("Proxy session saved.");
    } catch (e) { setError(String(e)); } finally { setBusy(false); }
  };

  const deleteJob = async () => {
    setBusy(true); setError("");
    try {
      await api(`/api/v1/jobs/${id}`, { method: "DELETE" });
      router.push("/jobs");
    } catch (e) { setError(String(e)); setBusy(false); setDeleteOpen(false); }
  };

  const runAction = async (runId: number, action: "retry" | "cancel") => {
    setBusy(true); setError(""); setStatus("");
    try {
      await api(`/api/v1/runs/${runId}/${action}`, { method: "POST" });
      setStatus(action === "retry" ? "Run queued." : "Run cancelled.");
      await load({ preserveDraft: true });
    } catch (e) { setError(String(e)); } finally { setBusy(false); }
  };

  const dispatchLabel = detail.dispatch_mode === "digest" ? "One digest per run" : detail.dispatch_mode === "per_item" ? "One delivery per item" : "Uses each channel's default routing";

  return (
    <>
      <Breadcrumbs items={[{ label: "Jobs", href: "/jobs" }, { label: detail.name }]} />
      <header className="page-head">
        <div>
          <h1>{detail.name}</h1>
          <p>{detail.description || "A repeatable collection workflow."}</p>
          <div className="row" style={{ marginTop: ".6rem" }}>
            <span className={`badge ${detail.enabled ? "green" : ""}`}>{detail.enabled ? "enabled" : "paused"}</span>
            <span className="meta-text">{countLabel(detail.source_ids.length, "source")} · {countLabel(detail.channel_ids.length, "channel")} · {detail.interval_minutes > 0 ? `every ${detail.interval_minutes} min` : "manual"}</span>
            {dirty && <span className="badge amber">unsaved changes</span>}
          </div>
        </div>
        <div className="row" style={{ flexWrap: "wrap" }}>
          <ResourceActions kind="jobs" id={id} name={detail.name} redirectAfterDuplicate="/jobs" redirectAfterTransfer="/jobs" />
          <Link className="btn" href={`/results/${id}`}>Results</Link>
          <button className="btn" type="button" onClick={reload}><RefreshCw size={14} strokeWidth={2} aria-hidden="true" />Reload</button>
          <button className={`btn ${detail.enabled ? "" : "primary"}`} type="button" onClick={toggleEnabled} disabled={busy}>{detail.enabled ? <Pause size={14} aria-hidden="true" /> : <Play size={14} aria-hidden="true" />}{detail.enabled ? "Pause job" : "Enable job"}</button>
          <button className="btn" type="button" onClick={previewDraft} disabled={busy}><Eye size={14} strokeWidth={2} aria-hidden="true" />Preview draft</button>
          <button className={`btn ${detail.enabled ? "primary" : ""}`} type="button" title={`Runs the saved workflow v${savedVersion}, not unsaved edits`} onClick={runJob} disabled={busy}><Play size={14} strokeWidth={2} aria-hidden="true" />Run now</button>
        </div>
      </header>
      {error && <div className="error" role="alert">{error}</div>}
      {status && <div className="success" role="status" aria-live="polite">{status}</div>}
      {timeline && <JobTimelineGraph data={timeline} />}
      <div className="workspace">
        <div className="stack">
          <section className="panel">
            <div className="panel-head"><h2>Workflow source</h2><span className="panel-note">{workflowDirty ? "Unsaved draft — preview uses this draft; Run now uses saved version" : `Saved · version ${savedVersion}`}</span></div>
            <div className="docs-links" style={{ marginBottom: ".6rem" }}><a href={docsHref("workflow-language")} target="_blank" rel="noreferrer">Workflow reference</a><a href={docsHref("entities")} target="_blank" rel="noreferrer">Runs &amp; data model</a></div>
            <details className="context-help">
              <summary>How workflows and previews work</summary>
              <ul>
                <li><strong>Steps:</strong> <code>filter</code> keeps items by condition, <code>set</code> reshapes fields, <code>dedupe</code> removes duplicates, <code>sort</code>/<code>limit</code> order and cap output, <code>condition</code> branches, and <code>python</code> runs sandboxed <code>transform(item, ctx)</code>.</li>
                <li><strong>Expressions:</strong> Jinja templates can read <code>item.title</code>, <code>item.fields.*</code> and <code>inputs.*</code>. No imports, network or file access are allowed.</li>
                <li><strong>Preview draft</strong> evaluates your unsaved editor text against cached samples. <strong>Run now</strong> executes the saved workflow revision. Save when the draft is ready.</li>
                <li><strong>Delivery</strong> sends selected results to the checked channels after the run. Results are stored even without a channel; exports live on the results page.</li>
              </ul>
            </details>
            <div className="code-wrap"><CodeEditor value={workflow} onChange={setWorkflow} language="workflow" height="460px" ariaLabel={`Workflow YAML editor for ${detail.name}`} /></div>
            <div className="row" style={{ marginTop: ".8rem" }}>
              <button className="btn" type="button" onClick={saveWorkflow} disabled={busy || !workflowDirty}>{busy ? "Saving…" : workflowDirty ? "Save workflow" : "Saved"}</button>
              {workflowDirty && <span className="hint">Save creates a new revision. Run now uses saved v{savedVersion} until you save.</span>}
            </div>
          </section>
          {preview && <section className="panel"><div className="panel-head"><h2>Draft preview</h2><span className="panel-note">{preview.count} final items</span></div>
            {preview.sample_freshness && <p className="hint" style={{ marginBottom: ".5rem" }}>Samples: {Object.entries(preview.sample_freshness).map(([sourceId, info]: [string, any]) => `source ${sourceId}: ${info.item_count} items${info.created_at ? ` (${formatDateTime(info.created_at)})` : ""}`).join(" · ")}</p>}
            <div className="stack">{preview.steps?.map((step: any) => <StepView step={step} key={step.id} />)}</div>{preview.warnings?.map((warning: string, i: number) => <p className="hint" key={i}>{warning}</p>)}</section>}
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
              <table className="table responsive-table">
                <thead><tr><th>Title</th><th>Fields</th></tr></thead>
                <tbody>
                  {results.map((item: any, index: number) => (
                    <tr key={item.url || index}>
                      <td data-label="Title"><a href={item.url} target="_blank" rel="noreferrer">{item.title || item.url}</a></td>
                      <td data-label="Fields" className="small">{Object.keys(item.fields || {}).length ? <div className="sample-fields">{Object.entries(item.fields || {}).map(([key, value]) => <span className="field-chip" key={key}><span className="field-key">{key}</span> {String(value)}</span>)}</div> : <span className="muted">—</span>}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </section>;
          })()}
          <section className="panel">
            <div className="panel-head"><h2>Runs</h2><span className="panel-note">{hasRunning ? "Running… refreshing automatically" : "Select a run to inspect its selected results"}</span></div>
            {detail.runs?.length ? (
              <table className="table responsive-table">
                <thead><tr><th>Run</th><th>Status</th><th>Found</th><th>Selected</th><th>Started</th><th>Actions</th></tr></thead>
                <tbody>
                  {detail.runs.map((run: any) => (
                    <tr key={run.id} style={selectedRunId === run.id ? { background: "rgba(62,217,198,.07)" } : undefined}>
                      <td data-label="Run" className="mono"><button className="link-button" type="button" onClick={() => setSelectedRunId(run.id)} disabled={selectedRunId === run.id}>#{run.id}</button></td>
                      <td data-label="Status"><span className={`badge ${run.status === "success" ? "green" : run.status === "error" ? "red" : run.status === "cancelled" ? "" : "amber"}`}>{run.status}</span></td>
                      <td data-label="Found">{run.items_found}</td><td data-label="Selected">{run.items_selected}</td>
                      <td data-label="Started" className="muted small">{formatDateTime(run.started_at)}</td>
                      <td data-label="Actions"><div className="row" style={{ gap: ".3rem" }}><button className="btn btn-small" type="button" onClick={() => runAction(run.id, "retry")} disabled={busy || run.status === "running"} title="Rerun this job — reprocesses existing items"><RotateCcw size={12} strokeWidth={2} aria-hidden="true" />Retry</button>{run.status === "running" && <button className="btn btn-small danger" type="button" onClick={() => runAction(run.id, "cancel")} disabled={busy}><XCircle size={12} strokeWidth={2} aria-hidden="true" />Cancel</button>}</div></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : <EmptyState icon="chart-color" title={detail.enabled ? "No runs yet" : "Job is paused"} compact>{detail.enabled ? "The first run will show its counts and status here." : "Enable this job to resume its schedule, or run it once manually."}</EmptyState>}
            {selectedRun?.egress_metrics?.totals && (() => {
              const m = selectedRun.egress_metrics.totals;
              return <p className="hint" style={{ marginTop: ".6rem" }}>Egress for run #{selectedRun.id}: {m.requests ?? 0} requests · block rate {Math.round((m.block_rate || 0) * 100)}% · challenge rate {Math.round((m.challenge_rate || 0) * 100)}% · {m.tor_renews ?? 0} Tor renewals</p>;
            })()}
          </section>
        </div>
        <aside className="stack">
          <section className="panel"><div className="panel-head"><h2>Schedule</h2></div>
            <ScheduleField value={Number(detail.interval_minutes || 0)} onChange={async (minutes) => {
              setBusy(true); setError(""); setStatus("");
              try {
                await api(`/api/v1/jobs/${id}`, { method: "PATCH", body: JSON.stringify({ interval_minutes: minutes }) });
                setDetail((current: any) => ({ ...current, interval_minutes: minutes }));
                setStatus("Schedule updated.");
              } catch (e) { setError(String(e)); } finally { setBusy(false); }
            }} />
          </section>
          <section className="panel">
            <div className="panel-head"><h2>Revisions</h2><span className="panel-note">{detail.revisions?.length || 0} saved</span></div>
            {detail.revisions?.map((rev: any) => (
              <div className="revision revision-row" key={rev.revision}>
                <span><strong>v{rev.revision}</strong> · {rev.note}<span className="muted small revision-date">{rev.author} · {formatDateTime(rev.created_at)}</span></span>
                <button
                  className="btn btn-small"
                  type="button"
                  disabled={busy || rev.workflow === workflow}
                  onClick={() => {
                    if (dirty && !window.confirm(`Replace your unsaved job changes with workflow v${rev.revision}?`)) return;
                    setWorkflow(rev.workflow || "");
                    setPreview(null);
                    setStatus(`Loaded v${rev.revision} into the editor. Save to create a new revision.`);
                  }}
                >
                  {rev.workflow === workflow ? "Loaded" : "Load"}
                </button>
              </div>
            ))}
          </section>
          <section className="panel">
            <div className="panel-head"><h2>Delivery channels</h2><span className="panel-note">{countLabel(selectedChannels.length, "channel")}</span></div>
            {channels.length === 0 ? <p className="muted small">No channels. <a href="/channels">Create one.</a></p> : channels.map((channel) => <label key={channel.id} className="check-row"><input type="checkbox" checked={selectedChannels.includes(channel.id)} onChange={(e) => setSelectedChannels(e.target.checked ? [...selectedChannels, channel.id] : selectedChannels.filter((cid) => cid !== channel.id))} /><span>{channel.name} <span className="small muted">({channel.type})</span></span></label>)}
            <button className="btn btn-small" style={{ marginTop: ".5rem" }} type="button" onClick={saveChannels} disabled={busy || !channelsDirty}>{channelsDirty ? "Save channels" : "Channels saved"}</button>
            <p className="muted small" style={{ marginTop: ".5rem" }}>Delivery timing: {dispatchLabel}.</p>
          </section>
          <section className="panel"><div className="panel-head"><h2>Proxy session</h2></div>
            <label>For sources using the proxy pool
              <select value={proxySession} onChange={(e) => setProxySession(e.target.value)}>
                <option value="rotate">Rotate per request</option>
                <option value="sticky">Sticky — one proxy per job run</option>
              </select>
            </label>
            <p className="muted small" style={{ marginTop: ".5rem" }}>Sticky holds one health-weighted proxy for the run; rotate picks a new proxy per request. Per-source selectors and cool-downs still apply.</p>
            <button className="btn btn-small" style={{ marginTop: ".5rem" }} type="button" onClick={saveProxy} disabled={busy || !proxyDirty}>{proxyDirty ? "Save proxy session" : "Proxy session saved"}</button>
          </section>
          <section className="panel"><div className="panel-head"><h2>Danger zone</h2></div><p className="small muted">Deleting removes the job, its revisions and its run history ({countLabel(detail.runs?.length || 0, "run")} shown).</p><button className="btn danger" type="button" onClick={() => setDeleteOpen(true)}><Trash2 size={14} strokeWidth={2} aria-hidden="true" />Delete job</button></section>
        </aside>
      </div>
      <ConfirmDialog open={deleteOpen} title={`Delete ${detail.name}?`} confirmLabel="Delete job" danger busy={busy} onCancel={() => setDeleteOpen(false)} onConfirm={deleteJob}>
        This permanently removes the job, its workflow revisions and its run history ({countLabel(detail.runs?.length || 0, "run")}). Existing source items remain stored. This cannot be undone.
      </ConfirmDialog>
    </>
  );
}
