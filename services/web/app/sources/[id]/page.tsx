"use client";
import { useEffect, useState } from "react";
import { useParams, useRouter } from "next/navigation";
import { Pause, Play, RefreshCw, Trash2 } from "lucide-react";
import { Breadcrumbs } from "@/components/Breadcrumbs";
import { CodeEditor } from "@/components/CodeEditor";
import { ConfirmDialog } from "@/components/ConfirmDialog";
import { EgressBadge } from "@/components/EgressBadge";
import { ResourceActions } from "@/components/ResourceActions";
import { ScheduleField } from "@/components/ScheduleField";
import { api } from "@/lib/api";
import { docsHref } from "@/lib/docs";
import { countLabel, egressInfo, formatDateTime } from "@/lib/format";
import { useMinLoading } from "@/lib/useMinLoading";
import { EmptyState, SkeletonDetail } from "@/components/State";

type Detail = { source: any; revisions: any[]; sample: any };
type Baseline = { recipe: string; egressMode: string; proxySelector: string; interval: number; enabled: boolean };

export default function SourceDetail() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const [detail, setDetail] = useState<Detail | null>(null);
  const [recipe, setRecipe] = useState("");
  const [egressMode, setEgressMode] = useState("tor");
  const [proxySelector, setProxySelector] = useState("");
  const [interval, setIntervalMinutes] = useState(0);
  const [enabled, setEnabled] = useState(true);
  const [baseline, setBaseline] = useState<Baseline | null>(null);
  const [error, setError] = useState("");
  const [status, setStatus] = useState("");
  const [routeCheck, setRouteCheck] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [directOpen, setDirectOpen] = useState(false);

  const applyDetail = (d: Detail) => {
    setDetail(d);
    setRecipe(d.source.recipe);
    setEgressMode(d.source.egress_mode || "tor");
    setProxySelector(d.source.proxy_selector || "");
    setIntervalMinutes(Number(d.source.interval_minutes || 0));
    setEnabled(Boolean(d.source.enabled));
    setBaseline({
      recipe: d.source.recipe,
      egressMode: d.source.egress_mode || "tor",
      proxySelector: d.source.proxy_selector || "",
      interval: Number(d.source.interval_minutes || 0),
      enabled: Boolean(d.source.enabled),
    });
  };
  const load = () => api<any>(`/api/v1/sources/${id}`)
    .then(applyDetail)
    .catch((e) => setError(String(e)))
    .finally(() => setLoading(false));
  useEffect(() => { load(); }, [id]);

  const showLoading = useMinLoading(loading);
  const dirty = Boolean(baseline && detail && (
    recipe !== baseline.recipe ||
    egressMode !== baseline.egressMode ||
    proxySelector !== baseline.proxySelector ||
    interval !== baseline.interval ||
    enabled !== baseline.enabled
  ));
  useEffect(() => {
    if (!dirty) return;
    const warn = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = ""; };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  if (showLoading || !detail) {
    return error && !detail ? <div className="error" role="alert">{error}</div> : <SkeletonDetail label="Loading source…" />;
  }

  const sampleItems: any[] = detail.sample?.items || [];
  const fieldNames = Array.from(new Set(sampleItems.flatMap((item) => Object.keys(item.fields || {}))));
  const egress = egressInfo(egressMode);
  const savedEgress = detail.source.egress_mode || "tor";

  const reload = () => {
    if (dirty && !window.confirm("Discard your unsaved source changes?")) return;
    setError(""); setStatus("");
    load();
  };

  const saveRecipe = async () => {
    setBusy(true); setError(""); setStatus("");
    try {
      await api<any>(`/api/v1/sources/${id}`, {
        method: "PATCH",
        body: JSON.stringify({ recipe, egress_mode: egressMode, proxy_selector: egressMode === "proxies" ? proxySelector : "", interval_minutes: Number(interval), enabled }),
      });
      await load();
      setStatus("Source saved as a new revision.");
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  };

  const requestSave = () => {
    if (savedEgress !== "direct" && egressMode === "direct") {
      setDirectOpen(true);
      return;
    }
    saveRecipe();
  };

  const toggleEnabled = async () => {
    setBusy(true); setError(""); setStatus("");
    try {
      const next = !enabled;
      await api(`/api/v1/sources/${id}`, { method: "PATCH", body: JSON.stringify({ enabled: next }) });
      await load();
      setStatus(next ? "Source enabled." : "Source paused.");
    } catch (e) { setError(String(e)); } finally { setBusy(false); }
  };

  const deleteSource = async () => {
    setBusy(true); setError("");
    try {
      await api(`/api/v1/sources/${id}`, { method: "DELETE" });
      router.push("/sources");
    } catch (e) { setError(String(e)); setBusy(false); setDeleteOpen(false); }
  };

  return (
    <>
      <Breadcrumbs items={[{ label: "Sources", href: "/sources" }, { label: detail.source.name }]} />
      <header className="page-head">
        <div>
          <h1>{detail.source.name}</h1>
          <p className="mono small">{detail.source.base_url}</p>
          <div className="row" style={{ marginTop: ".6rem" }}>
            <span className={`badge ${enabled ? "green" : ""}`}>{enabled ? "enabled" : "paused"}</span>
            <span className="meta-text">{detail.source.interval_minutes > 0 ? `Every ${detail.source.interval_minutes} min` : "Manual"}</span>
            <EgressBadge mode={detail.source.egress_mode} selector={detail.source.proxy_selector} />
            {enabled !== Boolean(detail.source.enabled) && <span className="badge amber">unsaved</span>}
          </div>
          <div className="docs-links"><a href={docsHref("extracting-fields")} target="_blank" rel="noreferrer">Recipe &amp; fields</a><a href={docsHref("team-and-access")} target="_blank" rel="noreferrer">Egress &amp; proxies</a></div>
          <details className="context-help">
            <summary>How recipes and egress work</summary>
            <ul>
              <li><strong>Recipe:</strong> a YAML/JSON list of steps that opens the base URL and extracts one item per matching element. <code>title</code>, <code>url</code>, <code>content</code> and <code>published</code> are core fields; any other field key is stored under <code>fields</code>.</li>
              <li><strong>Egress:</strong> Tor is the default and fails closed. The proxy pool requires a matching enabled proxy and never falls back. Direct bypasses anonymity — confirm before saving.</li>
              <li><strong>Revisions:</strong> saving a changed recipe or workflow appends a revision. Load an older revision into the editor and save to roll forward with a new revision; history is never overwritten.</li>
              <li><strong>Samples:</strong> refresh a sample after editing the recipe so previews and the sample table use the new extraction.</li>
            </ul>
          </details>
        </div>
        <div className="row" style={{ flexWrap: "wrap" }}>
          <button className="btn" type="button" onClick={toggleEnabled} disabled={busy}>{enabled ? <Pause size={14} aria-hidden="true" /> : <Play size={14} aria-hidden="true" />}{enabled ? "Pause" : "Enable"}</button>
          <ResourceActions kind="sources" id={id} name={detail.source.name} redirectAfterDuplicate="/sources" redirectAfterTransfer="/sources" />
          <button className="btn" type="button" onClick={reload}>Reload</button>
          <button className="btn" type="button" onClick={async () => { setError(""); setRouteCheck(null); try { const data = await api<any>(`/api/v1/sources/${id}/egress/check`, { method: "POST" }); setRouteCheck(data); } catch (e) { setError(String(e)); } }}>Check route</button>
          <button
            className="btn"
            type="button"
            onClick={async () => {
              setBusy(true); setError(""); setStatus("Fetching a sample…");
              try { const data = await api<any>(`/api/v1/sources/${id}/sample/refresh`, { method: "POST" }); setStatus(`Sample refreshed: ${data.count} items.`); await load(); }
              catch (e) { setError(String(e)); setStatus(""); } finally { setBusy(false); }
            }}
            disabled={busy}
          >
            <RefreshCw size={14} strokeWidth={2} aria-hidden="true" className={busy ? "spin" : ""} />{busy ? "Running…" : "Refresh sample"}
          </button>
        </div>
      </header>
      {error && <div className="error" role="alert">{error}</div>}
      {status && <div className="success" role="status" aria-live="polite">{status}</div>}
      {routeCheck && <div className={routeCheck.ok ? "success" : "error"} role={routeCheck.ok ? "status" : "alert"}>Route check ({routeCheck.egress_mode}): {routeCheck.ok ? `available via ${routeCheck.route_kind}${routeCheck.route && routeCheck.route !== routeCheck.route_kind ? ` (${routeCheck.route})` : ""}` : routeCheck.error}</div>}
      <div className="workspace">
        <div className="stack">
          <section className="panel">
            <div className="panel-head"><h2>Recipe</h2><span className="panel-note">{dirty ? "Unsaved changes" : `Saved · version ${detail.revisions[0]?.revision ?? 1}`}</span></div>
            <div className="code-wrap"><CodeEditor value={recipe} onChange={setRecipe} language={recipe.trimStart().startsWith("{") ? "json" : "yaml"} height="420px" ariaLabel={`Recipe YAML editor for ${detail.source.name}`} /></div>
            <div className="field-grid" style={{ marginTop: ".8rem" }}>
              <ScheduleField value={interval} onChange={setIntervalMinutes} />
              <label>Network egress
                <select value={egressMode} onChange={(e) => setEgressMode(e.target.value)} name="egress_mode" aria-describedby="source-egress-hint">
                  <option value="tor">Tor — anonymous (default)</option>
                  <option value="proxies">Vetted proxy pool</option>
                  <option value="direct">Direct — no anonymity</option>
                </select>
                <span id="source-egress-hint" className="field-hint">{egress.detail}</span>
              </label>
            </div>
            {egressMode === "proxies" && <div style={{ marginTop: ".6rem" }}><label>Proxy selector (optional)<input value={proxySelector} onChange={(e) => setProxySelector(e.target.value)} placeholder="provider, tag, country, ASN or proxy name — blank uses all" /></label></div>}
            {egressMode === "direct" && <div className="egress-warning">Direct mode bypasses anonymous egress; target sites see this server&apos;s address. Use only for public or trusted targets.</div>}
            <div className="row" style={{ marginTop: ".8rem" }}>
              <button className={`btn ${dirty ? "primary" : ""}`} type="button" onClick={requestSave} disabled={busy || !dirty}>{busy ? "Saving…" : dirty ? "Save changes" : "Saved"}</button>
              {dirty && <span className="hint">Preview uses this draft; Run now uses the saved version.</span>}
            </div>
          </section>
          <section className="panel">
            <div className="panel-head"><h2>Sample output</h2><span className="panel-note">{sampleItems.length ? `${countLabel(sampleItems.length, "item")} · ${countLabel(fieldNames.length, "custom field")}` : "no sample"}</span></div>
            {sampleItems.length ? (
              <>
                <p className="small muted">Field names come from the recipe&apos;s <code>extract.fields</code>. <code>title</code>, <code>url</code>, <code>content</code> and <code>published</code> are core fields; every other key is stored as a named custom field.</p>
                {fieldNames.length > 0 && <div className="sample-fields">{fieldNames.map((name) => <span className="field-chip" key={name}><span className="field-key">{name}</span></span>)}</div>}
                <table className="table responsive-table">
                  <thead><tr><th>Title</th><th>URL</th>{fieldNames.map((name) => <th key={name}>{name}</th>)}</tr></thead>
                  <tbody>
                    {sampleItems.slice(0, 20).map((item, index) => (
                      <tr key={index}>
                        <td data-label="Title">{item.title}</td>
                        <td data-label="URL" className="mono small muted">{item.url}</td>
                        {fieldNames.map((name) => <td className="small" data-label={name} key={name}>{item.fields?.[name] === undefined ? "" : String(item.fields[name])}</td>)}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </>
            ) : (
              <EmptyState icon="bulb-color" title="No sample yet" compact>Refresh a sample to inspect extraction output, field names and values before building a workflow.</EmptyState>
            )}
          </section>
        </div>
        <aside className="stack">
          <section className="panel">
            <div className="panel-head"><h2>Revisions</h2><span className="panel-note">{detail.revisions.length} saved</span></div>
            {detail.revisions.map((rev) => (
              <div className="revision revision-row" key={rev.revision}>
                <span><strong>v{rev.revision}</strong> · {rev.note}<span className="muted small revision-date">{rev.author} · {formatDateTime(rev.created_at)}</span></span>
                <button
                  className="btn btn-small"
                  type="button"
                  disabled={busy || rev.recipe === recipe}
                  onClick={() => {
                    if (dirty && !window.confirm(`Replace your unsaved recipe with v${rev.revision}?`)) return;
                    setRecipe(rev.recipe);
                    setStatus(`Loaded v${rev.revision} into the editor. Save to create a new revision.`);
                  }}
                >
                  {rev.recipe === recipe ? "Loaded" : "Load"}
                </button>
              </div>
            ))}
          </section>
          <section className="panel"><div className="panel-head"><h2>Sample</h2></div>{detail.sample ? (<><p className="small">{countLabel(detail.sample.count, "item")}{detail.sample.route ? ` · captured via ${detail.sample.route}` : ""}</p>{detail.sample.created_at && <p className="hint">Captured {formatDateTime(detail.sample.created_at)}</p>}{detail.sample.warnings?.map((warning: string, i: number) => <p className="hint" key={i}>{warning}</p>)}</>) : <p className="muted small">No sample captured.</p>}</section>
          <section className="panel"><div className="panel-head"><h2>Danger zone</h2></div><p className="small muted">Deleting removes this source, its revisions, samples and stored items. Jobs referencing it lose the source.</p><button className="btn danger" type="button" onClick={() => setDeleteOpen(true)}><Trash2 size={14} aria-hidden="true" />Delete source</button></section>
        </aside>
      </div>

      <ConfirmDialog open={deleteOpen} title={`Delete ${detail.source.name}?`} confirmLabel="Delete source" danger busy={busy} onCancel={() => setDeleteOpen(false)} onConfirm={deleteSource}>
        This permanently removes the source, {countLabel(detail.revisions.length, "revision")}, its cached samples and stored items. This cannot be undone.
      </ConfirmDialog>
      <ConfirmDialog open={directOpen} title="Save with direct egress?" confirmLabel="Save direct egress" danger={false} busy={busy} onCancel={() => setDirectOpen(false)} onConfirm={() => { setDirectOpen(false); saveRecipe(); }}>
        Direct mode bypasses Tor and the proxy pool. Target sites will see this server&apos;s address. Use it only for public or trusted targets.
      </ConfirmDialog>
    </>
  );
}
