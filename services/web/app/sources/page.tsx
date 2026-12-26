"use client";
import Link from "next/link";
import { Plus, Search } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { api } from "@/lib/api";
import { EgressBadge } from "@/components/EgressBadge";
import { formatDate, formatInterval } from "@/lib/format";
import { docsHref } from "@/lib/docs";
import { useMinLoading } from "@/lib/useMinLoading";
import { EmptyState, SkeletonTable } from "@/components/State";

type Source = { id: number; name: string; base_url: string; engine: string; egress_mode?: string; enabled: boolean; interval_minutes: number; updated_at: string };
export default function SourcesPage() {
  const [sources, setSources] = useState<Source[]>([]);
  const [query, setQuery] = useState("");
  const [statusFilter, setStatusFilter] = useState("all");
  const [egressFilter, setEgressFilter] = useState("all");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busyId, setBusyId] = useState<number | null>(null);
  const [loading, setLoading] = useState(true);
  const load = () => api<any>("/api/v1/sources")
    .then((d) => setSources(d.sources || []))
    .catch((e) => setError(String(e)))
    .finally(() => setLoading(false));
  useEffect(() => { load(); }, []);
  const showLoading = useMinLoading(loading);
  const filtered = useMemo(() => sources.filter((source) => {
    if (statusFilter === "enabled" && !source.enabled) return false;
    if (statusFilter === "paused" && source.enabled) return false;
    if (egressFilter !== "all" && (source.egress_mode || "tor") !== egressFilter) return false;
    const needle = query.trim().toLowerCase();
    if (needle && !`${source.name} ${source.base_url}`.toLowerCase().includes(needle)) return false;
    return true;
  }), [sources, query, statusFilter, egressFilter]);
  const filtering = Boolean(query.trim() || statusFilter !== "all" || egressFilter !== "all");
  const toggleSource = async (source: Source) => {
    setBusyId(source.id); setError(""); setNotice("");
    try {
      await api(`/api/v1/sources/${source.id}`, { method: "PATCH", body: JSON.stringify({ enabled: !source.enabled }) });
      setNotice(`${source.name} ${source.enabled ? "paused" : "enabled"}.`);
      await load();
    } catch (e) { setError(String(e)); } finally { setBusyId(null); }
  };
  const clearFilters = () => { setQuery(""); setStatusFilter("all"); setEgressFilter("all"); };
  return (
    <>
      <header className="page-head"><div><h1>Sources</h1><p>Recipes that collect items anonymously.</p><div className="docs-links"><a href={docsHref("extracting-fields")} target="_blank" rel="noreferrer">Extracting fields</a><a href={docsHref("team-and-access")} target="_blank" rel="noreferrer">Egress &amp; proxies</a></div></div><Link className="btn primary" href="/sources/new"><Plus size={14} strokeWidth={2} aria-hidden="true" />New source</Link></header>
      {error && <div className="error" role="alert">{error}</div>}
      {notice && <div className="success" role="status" aria-live="polite">{notice}</div>}
      <section className="panel">
        <div className="panel-head"><h2>Configured sources</h2><span className="panel-note">{filtering ? `${filtered.length} of ${sources.length}` : sources.length}</span></div>
        {sources.length > 0 && (
          <div className="row data-filters">
            <label className="search-field" style={{ flex: "1 1 240px" }}>
              <Search size={14} strokeWidth={2} aria-hidden="true" />
              <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search sources…" aria-label="Search sources" />
            </label>
            <select className="results-filter-select" value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)} aria-label="Filter by status">
              <option value="all">All statuses</option><option value="enabled">Enabled</option><option value="paused">Paused</option>
            </select>
            <select className="results-filter-select" value={egressFilter} onChange={(e) => setEgressFilter(e.target.value)} aria-label="Filter by egress">
              <option value="all">All egress</option><option value="tor">Tor</option><option value="proxies">Vetted proxy pool</option><option value="direct">Direct</option>
            </select>
            {filtering && <button className="btn btn-small" type="button" onClick={clearFilters}>Clear</button>}
          </div>
        )}
        {showLoading ? <SkeletonTable label="Loading sources…" rows={6} cols={5} /> : sources.length === 0 ? (
          <EmptyState
            icon="folder-color"
            title="No sources yet"
            action={<Link className="btn primary" href="/sources/new"><Plus size={14} strokeWidth={2} aria-hidden="true" />New source</Link>}
          >
            Add a recipe manually or let your MCP agent inspect a target page and create the first source.
          </EmptyState>
        ) : filtered.length === 0 ? (
          <EmptyState icon="folder-color" title="No sources match this view" compact>
            Adjust the search or filters, or <button className="link-button" type="button" onClick={clearFilters}>clear filters</button>.
          </EmptyState>
        ) : (
          <table className="table responsive-table">
            <thead><tr><th>Name</th><th>Egress</th><th>Schedule</th><th>Status</th><th>Updated</th><th>Actions</th></tr></thead>
            <tbody>
              {filtered.map((source) => (
                <tr key={source.id}>
                  <td data-label="Name"><Link href={`/sources/${source.id}`}>{source.name}</Link><div className="small muted mono">{source.base_url}</div></td>
                  <td data-label="Egress"><EgressBadge mode={source.egress_mode} /></td>
                  <td data-label="Schedule" className="small cell-nowrap">{formatInterval(source.interval_minutes)}</td>
                  <td data-label="Status"><span className={`badge ${source.enabled ? "green" : ""}`}>{source.enabled ? "enabled" : "paused"}</span></td>
                  <td data-label="Updated" className="muted small cell-nowrap">{formatDate(source.updated_at)}</td>
                  <td data-label="Actions">
                    <button className="btn btn-small" type="button" disabled={busyId === source.id} onClick={() => toggleSource(source)}>
                      {source.enabled ? "Pause" : "Enable"}
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>
    </>
  );
}
