"use client";
import Link from "next/link";
import { Plus, Search } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { api } from "@/lib/api";
import { formatInterval } from "@/lib/format";
import { useMinLoading } from "@/lib/useMinLoading";
import { EmptyState, SkeletonTable } from "@/components/State";

export default function JobsPage() {
  const [jobs, setJobs] = useState<any[]>([]);
  const [query, setQuery] = useState("");
  const [statusFilter, setStatusFilter] = useState("all");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busyId, setBusyId] = useState<number | null>(null);
  const [loading, setLoading] = useState(true);
  const load = () => api<any>("/api/v1/jobs")
    .then((d) => setJobs(d.jobs || []))
    .catch((e) => setError(String(e)))
    .finally(() => setLoading(false));
  useEffect(() => { load(); }, []);
  const showLoading = useMinLoading(loading);
  const filtered = useMemo(() => jobs.filter((job) => {
    if (statusFilter === "enabled" && !job.enabled) return false;
    if (statusFilter === "paused" && job.enabled) return false;
    const needle = query.trim().toLowerCase();
    if (needle && !`${job.name} ${job.description || ""}`.toLowerCase().includes(needle)) return false;
    return true;
  }), [jobs, query, statusFilter]);
  const filtering = Boolean(query.trim() || statusFilter !== "all");
  const toggleJob = async (job: any) => {
    setBusyId(job.id); setError(""); setNotice("");
    try {
      await api(`/api/v1/jobs/${job.id}`, { method: "PATCH", body: JSON.stringify({ enabled: !job.enabled }) });
      setNotice(`${job.name} ${job.enabled ? "paused" : "enabled"}.`);
      await load();
    } catch (e) { setError(String(e)); } finally { setBusyId(null); }
  };
  return (
    <>
      <header className="page-head"><div><h1>Jobs</h1><p>A job runs sources, applies a workflow and queues delivery to channels.</p></div><Link className="btn primary" href="/jobs/new"><Plus size={14} strokeWidth={2} aria-hidden="true" />New job</Link></header>
      {error && <div className="error" role="alert">{error}</div>}
      {notice && <div className="success" role="status" aria-live="polite">{notice}</div>}
      <section className="panel">
        <div className="panel-head"><h2>Configured jobs</h2><span className="panel-note">{filtering ? `${filtered.length} of ${jobs.length}` : jobs.length}</span></div>
        {jobs.length > 0 && (
          <div className="row data-filters">
            <label className="search-field" style={{ flex: "1 1 240px" }}>
              <Search size={14} strokeWidth={2} aria-hidden="true" />
              <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search jobs…" aria-label="Search jobs" />
            </label>
            <select className="results-filter-select" value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)} aria-label="Filter by status">
              <option value="all">All statuses</option><option value="enabled">Enabled</option><option value="paused">Paused</option>
            </select>
            {filtering && <button className="btn btn-small" type="button" onClick={() => { setQuery(""); setStatusFilter("all"); }}>Clear</button>}
          </div>
        )}
        {showLoading ? <SkeletonTable label="Loading jobs…" rows={6} cols={6} /> : jobs.length === 0 ? (
          <EmptyState
            icon="rocket-color"
            title="No jobs yet"
            action={<Link className="btn primary" href="/jobs/new"><Plus size={14} strokeWidth={2} aria-hidden="true" />New job</Link>}
          >
            Build one manually or ask your MCP agent to turn a source into a repeatable job.
          </EmptyState>
        ) : filtered.length === 0 ? (
          <EmptyState icon="rocket-color" title="No jobs match this view" compact>Adjust the search or status filter.</EmptyState>
        ) : (
          <table className="table responsive-table">
            <thead><tr><th>Name</th><th>Status</th><th>Sources</th><th>Channels</th><th>Schedule</th><th>Latest</th><th>Actions</th></tr></thead>
            <tbody>
              {filtered.map((job) => (
                <tr key={job.id}>
                  <td data-label="Name"><Link href={`/jobs/${job.id}`}>{job.name}</Link><div className="small muted">{job.description}</div></td>
                  <td data-label="Status"><span className={`badge ${job.enabled ? "green" : ""}`}>{job.enabled ? "enabled" : "paused"}</span></td>
                  <td data-label="Sources" className="small">{job.source_ids.length}</td>
                  <td data-label="Channels" className="small">{job.channel_ids.length}</td>
                  <td data-label="Schedule" className="small cell-nowrap">{formatInterval(job.interval_minutes)}</td>
                  <td data-label="Latest" className="cell-nowrap">{job.latest_run ? <span className={`badge ${job.latest_run.status === "success" ? "green" : job.latest_run.status === "error" ? "red" : "amber"}`}>{job.latest_run.status}</span> : <span className="muted small">not run</span>}{job.latest_run && <span className="small muted"> {job.latest_run.items_found} found</span>}</td>
                  <td data-label="Actions"><div className="row" style={{ gap: ".3rem" }}><button className="btn btn-small" type="button" onClick={() => toggleJob(job)} disabled={busyId === job.id}>{job.enabled ? "Pause" : "Enable"}</button><Link className="btn btn-small" href={`/results/${job.id}`}>Results</Link></div></td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>
    </>
  );
}
