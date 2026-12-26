"use client";

import Link from "next/link";
import { Download, Search } from "lucide-react";
import { useEffect, useState } from "react";
import { Tabs } from "@/components/Tabs";
import { api } from "@/lib/api";
import { docsHref } from "@/lib/docs";
import { formatDateTime } from "@/lib/format";
import { useMinLoading } from "@/lib/useMinLoading";
import { EmptyState, SkeletonTable } from "@/components/State";

type JobSummary = { id: number; name: string; description: string; enabled: boolean; interval_minutes: number };
type SourceSummary = { id: number; name: string; count: number };
type ItemPreview = {
  id: number;
  title: string;
  url: string;
  content?: string;
  published?: string | null;
  fields?: Record<string, unknown>;
  source_name?: string;
  fetched_at?: string | null;
};
type Group = {
  job: JobSummary | null;
  count: number;
  items: ItemPreview[];
  sources: SourceSummary[];
  latest_fetched_at: string | null;
};

function ItemDetails({ item }: { item: ItemPreview }) {
  const fields = Object.entries(item.fields || {});
  if (!fields.length && !item.published) return <span className="muted">—</span>;
  return (
    <div className="data-fields">
      {fields.map(([key, value]) => (
        <span className="field-chip" key={key}>
          <span className="field-key">{key}</span>
          <span className="field-value">{typeof value === "string" ? value : JSON.stringify(value)}</span>
        </span>
      ))}
      {item.published && <span className="field-chip"><span className="field-key">published</span><span className="field-value">{item.published}</span></span>}
    </div>
  );
}

export default function ResultsPage() {
  const [groups, setGroups] = useState<Group[]>([]);
  const [sites, setSites] = useState<any[]>([]);
  const [jobs, setJobs] = useState<any[]>([]);
  const [total, setTotal] = useState(0);
  const [truncated, setTruncated] = useState(false);
  const [search, setSearch] = useState("");
  const [siteId, setSiteId] = useState("");
  const [jobId, setJobId] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [applied, setApplied] = useState({ search: "", siteId: "", jobId: "" });
  const requestKey = `${search.trim()}|${siteId}|${jobId}`;
  const [debouncedSearch, setDebouncedSearch] = useState("");
  useEffect(() => {
    const timer = window.setTimeout(() => setDebouncedSearch(search.trim()), 220);
    return () => window.clearTimeout(timer);
  }, [search]);
  useEffect(() => {
    let active = true;
    setLoading(true); setError("");
    const params = new URLSearchParams({ limit: "500" });
    if (debouncedSearch) params.set("q", debouncedSearch);
    if (siteId) params.set("source_id", siteId);
    if (jobId) params.set("job_id", jobId);
    Promise.all([
      api<any>(`/api/v1/items/grouped?${params}`),
      api<any>("/api/v1/sources"),
      api<any>("/api/v1/jobs"),
    ]).then(([g, s, j]) => {
      if (!active) return;
      setGroups(g.groups || []); setTotal(g.total); setTruncated(Boolean(g.truncated)); setSites(s.sources || []); setJobs(j.jobs || []);
      setApplied({ search: debouncedSearch, siteId, jobId });
    }).catch((e) => { if (active) setError(String(e)); }).finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [debouncedSearch, siteId, jobId]);
  const showLoading = useMinLoading(loading);
  const exportQuery = () => {
    const params = new URLSearchParams({ limit: "5000" });
    if (applied.search) params.set("q", applied.search);
    if (applied.siteId) params.set("source_id", applied.siteId);
    if (applied.jobId) params.set("job_id", applied.jobId);
    return params.toString();
  };
  const filtering = Boolean(search.trim() || siteId || jobId);
  const filtersPending = requestKey !== `${applied.search}|${applied.siteId}|${applied.jobId}`;
  const clearFilters = () => { setSearch(""); setSiteId(""); setJobId(""); };

  return (
    <>
      <header className="page-head">
        <div>
          <h1>Results</h1>
          <p>Job results grouped by job. Open a job result page for a sortable, searchable table with result details, or filter and export the current view.</p>
          <div className="docs-links"><a href={docsHref("extracting-fields")} target="_blank" rel="noreferrer">Recipe &amp; fields</a><a href={docsHref("entities")} target="_blank" rel="noreferrer">Data model</a></div>
        </div>
      </header>
      {error && <div className="error" role="alert">{error}</div>}
      <Tabs active="Results" tabs={[{ href: "/results", label: "Results" }, { href: "/runs", label: "Runs" }]} />

      <div className="row data-filters" role="search">
        <label className="search-field" style={{ flex: "1 1 260px" }}>
          <Search size={14} strokeWidth={2} aria-hidden="true" />
          <input value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Search job results…" aria-label="Search results" />
        </label>
        <select className="results-filter-select" value={jobId} onChange={(event) => setJobId(event.target.value)} aria-label="Filter by job">
          <option value="">All jobs</option>
          {jobs.map((job) => <option key={job.id} value={job.id}>{job.name}</option>)}
        </select>
        <select className="results-filter-select" value={siteId} onChange={(event) => setSiteId(event.target.value)} aria-label="Filter by source">
          <option value="">All sources</option>
          {sites.map((site) => <option key={site.id} value={site.id}>{site.name}</option>)}
        </select>
        {filtering && <button className="btn btn-small" type="button" onClick={clearFilters}>Clear filters</button>}
        {filtersPending && <span className="hint" role="status">Updating…</span>}
      </div>

      <div className="data-summary-row">
        <span className="hint">
          {filtering ? `${total} matching item${total === 1 ? "" : "s"}` : `${total} item${total === 1 ? "" : "s"} across ${groups.length} group${groups.length === 1 ? "" : "s"}`}
          {truncated ? " · showing the newest 500 items; narrow filters or open a job for the full table" : ""}
        </span>
        <div className="row">
          <a className={`btn ${filtersPending ? "is-disabled" : ""}`} aria-disabled={filtersPending} onClick={(event) => { if (filtersPending) event.preventDefault(); }} href={`/api/v1/items/export?format=csv&${exportQuery()}`}><Download size={14} strokeWidth={2} aria-hidden="true" />Export CSV</a>
          <a className={`btn ${filtersPending ? "is-disabled" : ""}`} aria-disabled={filtersPending} onClick={(event) => { if (filtersPending) event.preventDefault(); }} href={`/api/v1/items/export?format=json&${exportQuery()}`}><Download size={14} strokeWidth={2} aria-hidden="true" />Export JSON</a>
        </div>
      </div>

      {showLoading ? (
        <div className="panel"><SkeletonTable label="Loading job results…" rows={7} cols={2} /></div>
      ) : groups.length === 0 ? (
        <div className="panel">
          <EmptyState
            icon="file-text-color"
            title={filtering ? "No results match this view" : "No results yet"}
          >
            {filtering
              ? "Adjust the search or filters to see job results."
              : "Run a job; collected results will appear here grouped by job with an interactive detail table per job."}
          </EmptyState>
        </div>
      ) : groups.map((group, index) => {
        const isJob = Boolean(group.job);
        const previewItems = group.items.slice(0, 8);
        const title = group.job?.name || "Source samples";
        return (
          <details className="panel data-source data-job-group" key={group.job ? `job-${group.job.id}` : "source-samples"} open={index === 0 || Boolean(jobId || siteId)}>
            <summary>
              <div className="data-job-group-title">
                <span className="data-source-name" role="heading" aria-level={2}>{title}</span>
                {group.latest_fetched_at && <span className="small muted">latest {formatDateTime(group.latest_fetched_at)}</span>}
              </div>
              <span className="data-source-sources">
                {group.sources.map((source) => `${source.name} (${source.count})`).join(" · ")}
              </span>
              <span className="data-source-count">{group.count}</span>
              {group.job && (
                <Link className="data-source-link data-job-open-link" href={`/results/${group.job.id}`} onClick={(event) => event.stopPropagation()}>
                  Open results
                </Link>
              )}
            </summary>
            <div className="data-job-group-body">
              <div className="data-job-head">
                <span className="small muted">
                  {group.job?.description || (isJob ? "Results stored by this job's runs." : "Items collected outside a job run — source refreshes and samples.")}
                </span>
                <div className="row">
                  {group.job && <Link className="small" href={`/jobs/${group.job.id}`}>Open job</Link>}
                </div>
              </div>
              <table className="table data-items responsive-table">
                <thead><tr><th>Result</th><th>Source</th><th>Details</th></tr></thead>
                <tbody>
                  {previewItems.map((item) => (
                    <tr key={item.id}>
                      <td data-label="Result">
                        <a href={item.url} target="_blank" rel="noreferrer">{item.title || item.url}</a>
                        {item.content && <div className="small muted item-excerpt">{item.content.slice(0, 160)}</div>}
                      </td>
                      <td data-label="Source" className="small muted">{item.source_name || "—"}</td>
                      <td data-label="Details"><ItemDetails item={item} /></td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {group.job && group.count > previewItems.length && (
                <div className="row" style={{ marginTop: ".65rem" }}>
                  <Link className="btn btn-small" href={`/results/${group.job.id}`}>View all {group.count} results in interactive table</Link>
                </div>
              )}
            </div>
          </details>
        );
      })}
    </>
  );
}
