"use client";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { Breadcrumbs } from "@/components/Breadcrumbs";
import { CodeEditor } from "@/components/CodeEditor";
import { ScheduleField } from "@/components/ScheduleField";
import { DEFAULT_WORKFLOW } from "@/lib/defaults";
import { api } from "@/lib/api";
import { docsHref } from "@/lib/docs";

export default function NewJob() {
  const router = useRouter();
  const [sources, setSources] = useState<any[]>([]);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [selected, setSelected] = useState<number[]>([]);
  const [workflow, setWorkflow] = useState(DEFAULT_WORKFLOW);
  const [interval, setInterval] = useState(0);
  const [proxySession, setProxySession] = useState("rotate");
  const [preview, setPreview] = useState<any>(null);
  const [error, setError] = useState("");
  const [sourceError, setSourceError] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => { api<any>("/api/v1/sources").then((d) => setSources(d.sources || [])).catch((e) => setError(String(e))); }, []);
  const runPreview = async () => {
    setError(""); setSourceError(""); setPreview(null);
    if (!selected.length) { setSourceError("Select at least one source before previewing."); return; }
    setBusy(true);
    try {
      const data = await api<any>("/api/v1/workflows/preview", { method: "POST", body: JSON.stringify({ workflow, source_ids: selected, inputs: {}, sample_limit: 100 }) });
      setPreview(data);
    } catch (e) { setError(String(e)); } finally { setBusy(false); }
  };
  return (
    <>
      <Breadcrumbs items={[{ label: "Jobs", href: "/jobs" }, { label: "New job" }]} />
      <header className="page-head"><div><h1>New job</h1><p>Pick sources, write and preview a workflow, then attach delivery after saving.</p><div className="docs-links"><a href={docsHref("workflow-language")} target="_blank" rel="noreferrer">Workflow language</a><a href={docsHref("agent-guide")} target="_blank" rel="noreferrer">Agent guide</a></div></div><button className="btn" type="button" onClick={() => history.back()}>Cancel</button></header>
      <form className="workspace" onSubmit={async (event) => {
        event.preventDefault(); setError("");
        if (!selected.length) { setSourceError("Select at least one source for this job."); return; }
        setBusy(true);
        try { const data = await api<any>("/api/v1/jobs", { method: "POST", body: JSON.stringify({ name, description, source_ids: selected, workflow, proxy_session: proxySession, interval_minutes: Number(interval) }) }); router.push(`/jobs/${data.job.id}`); }
        catch (e) { setError(String(e)); setBusy(false); }
      }}>
        <div className="stack">
          <section className="panel"><div className="panel-head"><h2>Basics</h2></div><div className="field-grid"><label className="full">Name<input name="name" autoComplete="off" value={name} onChange={(e) => setName(e.target.value)} required /></label><label className="full">Description<input name="description" autoComplete="off" value={description} onChange={(e) => setDescription(e.target.value)} /></label><ScheduleField value={interval} onChange={setInterval} /><label>Proxy session<select name="proxy_session" value={proxySession} onChange={(e) => setProxySession(e.target.value)}><option value="rotate">Rotate per request</option><option value="sticky">Sticky — one proxy per job run</option></select></label></div><p className="muted small">Proxy session applies to sources using the vetted proxy pool. Sticky keeps one proxy for the whole job run (useful for sessions/pagination); rotate picks a health-weighted proxy per request. Cool-downs still apply after failures.</p></section>
          <section className="panel"><div className="panel-head"><h2>Sources</h2><span className="panel-note">{selected.length} selected</span></div>
            {sourceError && <div className="error" role="alert" style={{ marginBottom: ".5rem" }}>{sourceError}</div>}
            {sources.length === 0 ? <p className="muted small">No sources. <a href="/sources/new">Create one first.</a></p> : sources.map((source) => <label key={source.id} style={{ display: "flex", gridTemplateColumns: "auto 1fr", alignItems: "center", gap: ".5rem", padding: ".4rem 0", borderBottom: "1px solid var(--line)" }}><input style={{ width: "auto" }} type="checkbox" checked={selected.includes(source.id)} onChange={(e) => { setSelected(e.target.checked ? [...selected, source.id] : selected.filter((id) => id !== source.id)); if (e.target.checked) setSourceError(""); }} /><span><strong>{source.name}</strong><span className="muted small" style={{ display: "block" }}>{source.base_url}</span></span></label>)}
          </section>
          <section className="panel"><div className="panel-head"><h2>Workflow</h2><span className="panel-note">YAML + Jinja + embedded Python</span></div><div className="code-wrap"><CodeEditor value={workflow} onChange={setWorkflow} language="workflow" height="480px" ariaLabel="Job workflow YAML editor" /></div><div className="row" style={{ marginTop: ".7rem" }}><button className="btn" type="button" onClick={runPreview} disabled={busy}>Preview draft</button><span className="hint">Preview runs the draft against cached source samples; Run now later uses the saved workflow.</span></div></section>
          {preview && <section className="panel"><div className="panel-head"><h2>Draft preview</h2><span className="panel-note">{preview.count} final items</span></div><div className="stack">{preview.steps?.map((step: any) => <div className="preview-step" key={step.id}><h3><span>{step.id} <span className="muted">· {step.type}</span></span><span className="small muted">{step.in} → {step.out ?? "?"}</span></h3></div>)}</div>{preview.warnings?.map((warning: string, i: number) => <p className="hint" key={i}>{warning}</p>)}</section>}
          {error && <div className="error" role="alert">{error}</div>}
          <div className="row"><button className="btn primary" type="submit" disabled={busy}>{busy ? "Working…" : "Create job"}</button></div>
        </div>
        <aside className="panel"><div className="panel-head"><h2>Workflow language</h2></div><p className="muted small">Steps use YAML with Jinja expressions. Use <code>{"{{ item.title }}"}</code> in conditions and field values. Preview runs against the latest source samples.</p><p className="muted small" style={{ marginTop: ".7rem" }}>Step types: filter, set, dedupe, sort, limit, condition, python.</p><p className="muted small" style={{ marginTop: ".7rem" }}>Delivery channels can be attached after saving, on the job page.</p></aside>
      </form>
    </>
  );
}
