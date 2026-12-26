"use client";
import Link from "next/link";
import { Download, Search } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Tabs } from "@/components/Tabs";
import { api } from "@/lib/api";
import { countLabel, formatDateTime } from "@/lib/format";
import { docsHref } from "@/lib/docs";
import { useMinLoading } from "@/lib/useMinLoading";
import { EmptyState, SkeletonTable } from "@/components/State";

export default function RunsPage() {
  const [runs, setRuns] = useState<any[]>([]);
  const [jobs, setJobs] = useState<any[]>([]);
  const [sources, setSources] = useState<any[]>([]);
  const [query, setQuery] = useState("");
  const [statusFilter, setStatusFilter] = useState("all");
  const [scopeFilter, setScopeFilter] = useState("all");
  const [page, setPage] = useState(1);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  useEffect(() => {
    Promise.all([api<any>("/api/v1/runs?limit=200"), api<any>("/api/v1/jobs"), api<any>("/api/v1/sources")])
      .then(([r, j, s]) => { setRuns(r.runs || []); setJobs(j.jobs || []); setSources(s.sources || []); })
      .catch((e) => setError(String(e)))
      .finally(() => setLoading(false));
  }, []);
  const showLoading = useMinLoading(loading);
  const jobName = (id?: number | null) => jobs.find((job) => job.id === id)?.name || `Job #${id}`;
  const sourceName = (id?: number | null) => sources.find((source) => source.id === id)?.name || `Source #${id}`;
  const filtered = useMemo(() => runs.filter((run) => {
    if (statusFilter !== "all" && run.status !== statusFilter) return false;
    if (scopeFilter === "jobs" && !run.job_id) return false;
    if (scopeFilter === "sources" && !run.source_id) return false;
    const needle = query.trim().toLowerCase();
    if (needle) {
      const haystack = `${run.id} ${run.job_id ? jobName(run.job_id) : ""} ${run.source_id ? sourceName(run.source_id) : ""} ${run.status}`.toLowerCase();
      if (!haystack.includes(needle)) return false;
    }
    return true;
  }), [runs, jobs, sources, query, statusFilter, scopeFilter]);
  const pageSize = 25;
  const pageCount = Math.max(1, Math.ceil(filtered.length / pageSize));
  const currentPage = Math.min(page, pageCount);
  const pageRows = filtered.slice((currentPage - 1) * pageSize, currentPage * pageSize);
  const filtering = Boolean(query.trim() || statusFilter !== "all" || scopeFilter !== "all");
  const clearFilters = () => { setQuery(""); setStatusFilter("all"); setScopeFilter("all"); setPage(1); };
  const exportQuery = (format: string) => {
    const params = new URLSearchParams({ format });
    if (scopeFilter === "jobs") params.set("job_id", String(runs.find((run) => run.job_id)?.job_id || ""));
    return params.toString();
  };
  return (
    <>
      <header className="page-head"><div><h1>Runs</h1><p>Run history for source refreshes and jobs. Inspect status and counts, or export runs for offline analysis.</p><div className="docs-links"><a href={docsHref("entities")} target="_blank" rel="noreferrer">Runs &amp; data model</a><a href={docsHref("workflow-language")} target="_blank" rel="noreferrer">Workflows</a></div>
          <details className="context-help"><summary>How runs are recorded</summary><ul><li>Source runs record a refresh or sample capture; job runs evaluate a workflow and may deliver selected results.</li><li>Found counts every item seen, selected counts workflow output, and delivered counts successful channel deliveries.</li><li>Retrying or rerunning creates or reuses history; use the Results tab for stored rows and exports.</li></ul></details></div>
        <div className="row">
          <a className="btn" href={`/api/v1/runs/export?format=csv`}><Download size={14} strokeWidth={2} aria-hidden="true" />Export CSV</a>
          <a className="btn" href={`/api/v1/runs/export?format=json`}><Download size={14} strokeWidth={2} aria-hidden="true" />Export JSON</a>
        </div>
      </header>
      {error && <div className="error" role="alert">{error}</div>}
      <Tabs active="Runs" tabs={[{ href: "/results", label: "Results" }, { href: "/runs", label: "Runs" }]} />
      <section className="panel">
        <div className="panel-head"><h2>Runs</h2><span className="panel-note">{filtering ? `${filtered.length} of ${runs.length}` : `latest ${runs.length}`}</span></div>
        {runs.length > 0 && (
          <div className="row data-filters">
            <label className="search-field" style={{ flex: "1 1 220px" }}>
              <Search size={14} strokeWidth={2} aria-hidden="true" />
              <input value={query} onChange={(e) => { setQuery(e.target.value); setPage(1); }} placeholder="Search runs by job, source or id…" aria-label="Search runs" />
            </label>
            <select className="results-filter-select" value={statusFilter} onChange={(e) => { setStatusFilter(e.target.value); setPage(1); }} aria-label="Filter runs by status">
              <option value="all">All statuses</option><option value="success">Success</option><option value="partial">Partial</option><option value="error">Error</option><option value="running">Running</option><option value="cancelled">Cancelled</option>
            </select>
            <select className="results-filter-select" value={scopeFilter} onChange={(e) => { setScopeFilter(e.target.value); setPage(1); }} aria-label="Filter runs by scope">
              <option value="all">Jobs and sources</option><option value="jobs">Jobs only</option><option value="sources">Sources only</option>
            </select>
            {filtering && <button className="btn btn-small" type="button" onClick={clearFilters}>Clear</button>}
          </div>
        )}
        {showLoading ? <SkeletonTable label="Loading runs…" rows={7} cols={7} /> : runs.length === 0 ? (
          <EmptyState icon="chart-color" title="No runs yet">
            The first source refresh or job run will be recorded here with its counts and status.
          </EmptyState>
        ) : filtered.length === 0 ? (
          <EmptyState icon="chart-color" title="No runs match this view" compact>Adjust the search or filters to see more runs.</EmptyState>
        ) : (
          <table className="table responsive-table">
            <thead><tr><th>Run</th><th>Scope</th><th>Status</th><th>Found</th><th>Selected</th><th>Delivered</th><th>Started</th><th>Actions</th></tr></thead>
            <tbody>{pageRows.map((run) => (
              <tr key={run.id}>
                <td data-label="Run" className="mono">#{run.id}</td>
                <td data-label="Scope" className="small">{run.job_id ? <Link href={`/jobs/${run.job_id}`}>{jobName(run.job_id)}</Link> : run.source_id ? <Link href={`/sources/${run.source_id}`}>{sourceName(run.source_id)}</Link> : run.kind === "job" ? <span className="muted">Removed job</span> : run.kind === "source" ? <span className="muted">Removed source</span> : run.kind}</td>
                <td data-label="Status"><span className={`badge ${run.status === "success" ? "green" : run.status === "error" ? "red" : "amber"}`}>{run.status}</span></td>
                <td data-label="Found">{run.items_found}</td><td data-label="Selected">{run.items_selected}</td><td data-label="Delivered">{run.items_delivered}</td>
                <td data-label="Started" className="muted small cell-nowrap">{formatDateTime(run.started_at)}</td>
                <td data-label="Actions">{run.job_id ? <Link className="btn btn-small" href={`/results/${run.job_id}`}>Results</Link> : <span className="muted small">—</span>}</td>
              </tr>
            ))}</tbody>
          </table>
        )}
        {filtered.length > pageSize && (
          <div className="results-pagination">
            <span className="small muted">Showing {(currentPage - 1) * pageSize + 1}–{Math.min(currentPage * pageSize, filtered.length)} of {countLabel(filtered.length, "run")}</span>
            <div className="row">
              <button className="btn btn-small" type="button" onClick={() => setPage((value) => Math.max(1, value - 1))} disabled={currentPage <= 1}>Previous</button>
              <button className="btn btn-small" type="button" onClick={() => setPage((value) => Math.min(pageCount, value + 1))} disabled={currentPage >= pageCount}>Next</button>
            </div>
          </div>
        )}
      </section>
    </>
  );
}
