"use client";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { Breadcrumbs } from "@/components/Breadcrumbs";
import { CodeEditor } from "@/components/CodeEditor";
import { ScheduleField } from "@/components/ScheduleField";
import { DEFAULT_RECIPE } from "@/lib/defaults";
import { api } from "@/lib/api";
import { docsHref } from "@/lib/docs";
import { egressInfo } from "@/lib/format";

export default function NewSource() {
  const router = useRouter();
  const [name, setName] = useState("");
  const [baseUrl, setBaseUrl] = useState("");
  const [engine, setEngine] = useState("http");
  const [egressMode, setEgressMode] = useState("tor");
  const [proxySelector, setProxySelector] = useState("");
  const [interval, setInterval] = useState(0);
  const [recipe, setRecipe] = useState(DEFAULT_RECIPE);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const egress = egressInfo(egressMode);
  return (
    <>
      <Breadcrumbs items={[{ label: "Sources", href: "/sources" }, { label: "New source" }]} />
      <header className="page-head"><div><h1>New source</h1><p>A source is a recipe plus a schedule. Draft it here manually, or let your MCP agent create it.</p><div className="docs-links"><a href={docsHref("extracting-fields")} target="_blank" rel="noreferrer">Extracting fields guide</a><a href={docsHref("mcp")} target="_blank" rel="noreferrer">MCP setup</a></div></div><button className="btn" type="button" onClick={() => history.back()}>Cancel</button></header>
      <form className="workspace" onSubmit={async (event) => {
        event.preventDefault(); setBusy(true); setError("");
        try { const data = await api<any>("/api/v1/sources", { method: "POST", body: JSON.stringify({ name, base_url: baseUrl, engine, egress_mode: egressMode, proxy_selector: egressMode === "proxies" ? proxySelector : "", interval_minutes: Number(interval), recipe }) }); router.push(`/sources/${data.source.id}`); }
        catch (e) { setError(String(e)); setBusy(false); }
      }}>
        <div className="stack">
          <section className="panel"><div className="panel-head"><h2>Identity</h2></div><div className="field-grid">
            <label className="full">Name<input name="name" autoComplete="off" value={name} onChange={(e) => setName(e.target.value)} required /></label>
            <label className="full">Base URL<input name="base_url" type="url" inputMode="url" spellCheck={false} value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)} placeholder="https://example.com" required /></label>
            <label>Engine<select name="engine" value={engine} onChange={(e) => setEngine(e.target.value)}><option value="http">HTTP</option><option value="browser">Browser (JavaScript pages)</option></select></label>
            <ScheduleField value={interval} onChange={setInterval} />
            <label className="full">Network egress
              <select name="egress_mode" value={egressMode} onChange={(e) => setEgressMode(e.target.value)} aria-describedby="new-source-egress-hint">
                <option value="tor">Tor — anonymous (default)</option><option value="proxies">Vetted proxy pool</option><option value="direct">Direct — no anonymity</option>
              </select>
              <span id="new-source-egress-hint" className="field-hint">{egress.detail}</span>
            </label>
          </div>
          {egressMode === "direct" && <div className="egress-warning">Direct mode bypasses anonymous egress. Target sites see this server&apos;s address. Use only for public or trusted targets.</div>}
          {egressMode === "proxies" && <><p className="small muted">Uses enabled proxy endpoints configured in Settings → Proxy pool. The run fails if no matching proxy is available; it does not silently fall back to Tor or direct.</p><label>Proxy selector (optional)<input name="proxy_selector" value={proxySelector} onChange={(e) => setProxySelector(e.target.value)} placeholder="provider, tag, country, ASN or proxy name — blank uses all" /></label></>}
          </section>
          <section className="panel"><div className="panel-head"><h2>Recipe</h2><span className="panel-note">YAML or JSON</span></div><div className="code-wrap"><CodeEditor value={recipe} onChange={setRecipe} language={recipe.trimStart().startsWith("{") ? "json" : "yaml"} height="420px" ariaLabel="Source recipe YAML editor" /></div></section>
          {error && <div className="error" role="alert">{error}</div>}
          <div className="row"><button className="btn primary" type="submit" disabled={busy}>{busy ? "Creating…" : "Create source"}</button></div>
        </div>
        <aside className="panel"><div className="panel-head"><h2>Recipe notes</h2></div><p className="muted small">Use an item selector and fields for title, url, content and date. The worker stores core fields plus arbitrary extra fields in <code>fields</code>.</p><div className="docs-links"><a href={docsHref("extracting-fields")} target="_blank" rel="noreferrer">Extracting fields</a><a href={docsHref("team-and-access")} target="_blank" rel="noreferrer">Egress &amp; proxies</a></div></aside>
      </form>
    </>
  );
}
