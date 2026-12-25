"use client";
import { useEffect, useState } from "react";
import { useParams } from "next/navigation";
import { Breadcrumbs } from "@/components/Breadcrumbs";
import { CodeEditor } from "@/components/CodeEditor";
import { ResourceActions } from "@/components/ResourceActions";
import { api } from "@/lib/api";
import { docsHref } from "@/lib/docs";
import { formatDateTime, formatInterval } from "@/lib/format";
import { RefreshCw } from "lucide-react";
import { useMinLoading } from "@/lib/useMinLoading";
import { EmptyState, SkeletonDetail } from "@/components/State";

type Detail = { source: any; revisions: any[]; sample: any };

export default function SourceDetail() {
  const { id } = useParams<{ id: string }>();
  const [detail, setDetail] = useState<Detail | null>(null);
  const [recipe, setRecipe] = useState("");
  const [egressMode, setEgressMode] = useState("tor");
  const [proxySelector, setProxySelector] = useState("");
  const [error, setError] = useState("");
  const [status, setStatus] = useState("");
  const [routeCheck, setRouteCheck] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const load = () =>
    api<any>(`/api/v1/sources/${id}`)
      .then((d) => {
        setDetail(d);
        setRecipe(d.source.recipe);
        setEgressMode(d.source.egress_mode || "tor");
        setProxySelector(d.source.proxy_selector || "");
      })
      .catch((e) => setError(String(e)))
      .finally(() => setLoading(false));
  useEffect(() => { load(); }, [id]);
  const showLoading = useMinLoading(loading);

  if (showLoading || !detail) {
    return error && !detail ? <div className="error">{error}</div> : (
      <SkeletonDetail label="Loading source…" />
    );
  }

  const sampleItems: any[] = detail.sample?.items || [];
  const fieldNames = Array.from(
    new Set(sampleItems.flatMap((item) => Object.keys(item.fields || {})))
  );

  return (
    <>
      <Breadcrumbs items={[{ label: "Sources", href: "/sources" }, { label: detail.source.name }]} />
      <header className="page-head">
        <div>
          <h1>{detail.source.name}</h1>
          <p className="mono small">{detail.source.base_url}</p>
          <div className="row" style={{ marginTop: ".6rem" }}>
            <span className="meta-text">{formatInterval(detail.source.interval_minutes)}</span>
            <span className={`badge ${detail.source.enabled ? "green" : ""}`}>{detail.source.enabled ? "enabled" : "paused"}</span>
            <span className="meta-text">egress: {(detail.source.egress_mode || "tor") === "direct" ? "direct (no anonymity)" : detail.source.egress_mode || "tor"}{detail.source.egress_mode === "proxies" && detail.source.proxy_selector ? ` (${detail.source.proxy_selector})` : ""}</span>
          </div>
          <div className="docs-links"><a href={docsHref("extracting-fields")} target="_blank" rel="noreferrer">Recipe &amp; fields</a><a href={docsHref("team-and-access")} target="_blank" rel="noreferrer">Egress &amp; proxies</a></div>
        </div>
        <div className="row" style={{ flexWrap: "wrap" }}>
          <ResourceActions kind="sources" id={id} name={detail.source.name} redirectAfterDuplicate="/sources" redirectAfterTransfer="/sources" />
          <button className="btn" onClick={load}>Reload</button>
          <button className="btn" onClick={async () => { setError(""); setRouteCheck(null); try { const data = await api<any>(`/api/v1/sources/${id}/egress/check`, { method: "POST" }); setRouteCheck(data); } catch (e) { setError(String(e)); } }}>Check route</button>
          <button
            className="btn primary"
            onClick={async () => {
              setBusy(true); setError(""); setStatus("Fetching a sample…");
              try {
                const data = await api<any>(`/api/v1/sources/${id}/sample/refresh`, { method: "POST" });
                setStatus(`Sample refreshed: ${data.count} items.`);
                await load();
              } catch (e) {
                setError(String(e)); setStatus("");
              } finally {
                setBusy(false);
              }
            }}
            disabled={busy}
          >
            <RefreshCw size={14} strokeWidth={2} aria-hidden="true" className={busy ? "spin" : ""} />{busy ? "Running…" : "Refresh sample"}
          </button>
        </div>
      </header>
      {error && <div className="error">{error}</div>}
      {status && <div className="success">{status}</div>}
      {routeCheck && <div className={routeCheck.ok ? "success" : "error"}>Route check ({routeCheck.egress_mode}): {routeCheck.ok ? `available via ${routeCheck.route_kind}${routeCheck.route && routeCheck.route !== routeCheck.route_kind ? ` (${routeCheck.route})` : ""}` : routeCheck.error}</div>}
      <div className="workspace">
        <div className="stack">
          <section className="panel">
            <div className="panel-head"><h2>Recipe</h2><span className="panel-note">version {detail.revisions[0]?.revision}</span></div>
            <div className="code-wrap"><CodeEditor value={recipe} onChange={setRecipe} language={recipe.trimStart().startsWith("{") ? "json" : "yaml"} height="460px" /></div>
            <div className="row" style={{ marginTop: ".8rem" }}>
              <label style={{ display: "grid", gap: ".25rem", fontSize: ".72rem", color: "var(--brand-mist)" }}>Egress
                <select value={egressMode} onChange={(e) => setEgressMode(e.target.value)} name="egress_mode">
                  <option value="tor">Tor — anonymous (default)</option>
                  <option value="proxies">Vetted proxy pool</option>
                  <option value="direct">Direct — no anonymity</option>
                </select>
              </label>
              <button
                className="btn primary"
                onClick={async () => {
                  setBusy(true); setError("");
                  try {
                    await api(`/api/v1/sources/${id}`, { method: "PATCH", body: JSON.stringify({ recipe, egress_mode: egressMode, proxy_selector: egressMode === "proxies" ? proxySelector : "" }) });
                    setStatus("Recipe saved as a new revision.");
                    await load();
                  } catch (e) {
                    setError(String(e));
                  } finally {
                    setBusy(false);
                  }
                }}
                disabled={busy}
              >
                Save recipe
              </button>
            </div>
            {egressMode === "proxies" && <div style={{ marginTop: ".6rem" }}><label style={{ display: "grid", gap: ".25rem", fontSize: ".72rem", color: "var(--brand-mist)" }}>Proxy selector (optional)<input value={proxySelector} onChange={(e) => setProxySelector(e.target.value)} placeholder="provider, tag, country, ASN or proxy name — blank uses all" /></label></div>}
            {egressMode === "direct" && <div className="egress-warning">Direct mode bypasses anonymous egress; target sites see this server&apos;s address.</div>}
          </section>
          <section className="panel">
            <div className="panel-head">
              <h2>Sample output</h2>
              <span className="panel-note">{sampleItems.length ? `${sampleItems.length} items · ${fieldNames.length} custom fields` : "no sample"}</span>
            </div>
            {sampleItems.length ? (
              <>
                <p className="small muted">
                  Field names come from the recipe&apos;s <code>extract.fields</code>. <code>title</code>, <code>url</code>, <code>content</code> and <code>published</code> are core fields; every other key is stored as a named custom field.
                </p>
                <div className="sample-fields">
                  {fieldNames.map((name) => <span className="field-chip" key={name}><span className="field-key">{name}</span></span>)}
                </div>
                <table className="table">
                  <thead>
                    <tr>
                      <th>Title</th>
                      <th>URL</th>
                      {fieldNames.map((name) => <th key={name}>{name}</th>)}
                    </tr>
                  </thead>
                  <tbody>
                    {sampleItems.slice(0, 20).map((item, index) => (
                      <tr key={index}>
                        <td>{item.title}</td>
                        <td className="mono small muted">{item.url}</td>
                        {fieldNames.map((name) => (
                          <td className="small" key={name}>
                            {item.fields?.[name] === undefined ? "" : String(item.fields[name])}
                          </td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </>
            ) : (
              <EmptyState icon="bulb-color" title="No sample yet" compact>
                Refresh a sample to inspect extraction output, field names and values before building a workflow.
              </EmptyState>
            )}
          </section>
        </div>
        <aside className="stack">
          <section className="panel">
            <div className="panel-head"><h2>Revisions</h2></div>
            {detail.revisions.map((rev) => (
              <div className="revision" key={rev.revision}>
                <span>v{rev.revision} · {rev.note}</span>
                <span className="muted small">{formatDateTime(rev.created_at)}</span>
              </div>
            ))}
          </section>
          <section className="panel">
            <div className="panel-head"><h2>Sample</h2></div>
            {detail.sample ? (
              <>
                <p className="small">{detail.sample.count} items{detail.sample.route ? ` · captured via ${detail.sample.route}` : ""}</p>
                {detail.sample.created_at && <p className="hint">Captured {formatDateTime(detail.sample.created_at)}</p>}
                {detail.sample.warnings?.map((warning: string, i: number) => <p className="hint" key={i}>{warning}</p>)}
              </>
            ) : (
              <p className="muted small">No sample captured.</p>
            )}
          </section>
        </aside>
      </div>
    </>
  );
}
