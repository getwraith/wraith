"use client";
import Link from "next/link";
import { Plus } from "lucide-react";
import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { formatInterval } from "@/lib/format";
import { useMinLoading } from "@/lib/useMinLoading";
import { EmptyState, SkeletonOverview } from "@/components/State";

type Job = { id: number; name: string; enabled: boolean; interval_minutes?: number; latest_run?: { status: string; items_found: number } | null };
type Run = { id: number; kind: string; job_id?: number; source_id?: number; status: string; items_found: number; items_selected: number; started_at: string };

export default function Overview() {
  const [jobs, setJobs] = useState<Job[]>([]);
  const [runs, setRuns] = useState<Run[]>([]);
  const [mcp, setMcp] = useState<any>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  useEffect(() => {
    Promise.all([
      api<any>("/api/v1/jobs"),
      api<any>("/api/v1/runs?limit=5"),
      api<any>("/api/mcp/status").catch(() => null),
    ])
      .then(([j, r, m]) => { setJobs(j.jobs); setRuns(r.runs); setMcp(m); })
      .catch((e) => setError(String(e)))
      .finally(() => setLoading(false));
  }, []);
  const showLoading = useMinLoading(loading);
  return (
    <>
      <header className="page-head">
        <div><h1>Overview</h1><p>Workspace status. Build scrapers from your connected agent; use this UI to inspect sources, jobs and results, export data or make manual edits.</p></div>
        <div className="row">
          <Link className="btn" href="/sources/new"><Plus size={14} strokeWidth={2} aria-hidden="true" />Add source</Link>
          <Link className="btn" href="/jobs/new"><Plus size={14} strokeWidth={2} aria-hidden="true" />Build a job</Link>
        </div>
      </header>
      {error && <div className="error">{error}</div>}

      <section className="panel mcp-callout">
        <div className="mcp-callout-copy">
          <span className="eyebrow">MCP endpoint</span>
          <h2>Connect an agent</h2>
          <p className="muted">Use Claude Code, Codex, OpenCode, Mistral Vibe, Cursor or another MCP client to inspect pages, create recipes and run jobs. Create a personal token in Settings, then follow the setup on the Connect page.</p>
          <div className="mono small mcp-endpoint">{mcp?.url || "http://localhost:8765/mcp"}</div>
        </div>
        <div className="mcp-callout-actions">
          <Link className="btn primary" href="/connect">Connect an agent</Link>
        </div>
      </section>

      {showLoading ? (
        <SkeletonOverview label="Loading workspace…" />
      ) : (
          <div className="workspace" style={{ marginTop: "1.2rem" }}>
            <section className="panel">
              <div className="panel-head"><h2>Jobs</h2><Link href="/jobs">All jobs</Link></div>
              {jobs.length === 0 ? (
                <EmptyState
                  icon="rocket-color"
                  title="No jobs yet"
                  action={<Link className="btn primary" href="/jobs/new">Build a job</Link>}
                >
                  Create one manually or ask your MCP agent to inspect a source and build a job for you.
                </EmptyState>
              ) : (
                <table className="table"><thead><tr><th>Name</th><th>Status</th><th>Latest</th></tr></thead><tbody>
                  {jobs.slice(0, 6).map((job) => <tr key={job.id}><td><Link href={`/jobs/${job.id}`}>{job.name}</Link><div className="small muted">{formatInterval(job.interval_minutes)}</div></td><td><span className={`badge ${job.enabled ? "green" : ""}`}>{job.enabled ? "enabled" : "paused"}</span></td><td className="small muted cell-nowrap">{job.latest_run ? `${job.latest_run.status} · ${job.latest_run.items_found} found` : "not run"}</td></tr>)}
                </tbody></table>
              )}
            </section>
            <aside className="panel">
              <div className="panel-head"><h2>Recent activity</h2><Link href="/runs">All runs</Link></div>
              {runs.length === 0 ? (
                <EmptyState icon="chart-color" title="No runs yet" compact>
                  The first source refresh or job run will show up here.
                </EmptyState>
              ) : runs.map((run) => (
                <div className="revision" key={run.id}>
                  <span>
                    <span className={`badge ${run.status === "success" ? "green" : run.status === "error" ? "red" : "amber"}`}>{run.status}</span>{" "}
                    {run.job_id ? <Link href={`/jobs/${run.job_id}`}>Job #{run.job_id}</Link> : run.source_id ? <Link href={`/sources/${run.source_id}`}>Source #{run.source_id}</Link> : "Removed run"}
                  </span>
                  <span className="muted small">{run.job_id ? `${run.items_selected} selected · ` : ""}{run.items_found} found</span>
                </div>
              ))}
            </aside>
          </div>
      )}
    </>
  );
}
