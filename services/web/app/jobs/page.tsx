"use client";
import Link from "next/link";
import { Plus } from "lucide-react";
import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { formatInterval } from "@/lib/format";
import { useMinLoading } from "@/lib/useMinLoading";
import { EmptyState, SkeletonTable } from "@/components/State";

export default function JobsPage() {
  const [jobs, setJobs] = useState<any[]>([]);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  useEffect(() => {
    api<any>("/api/v1/jobs")
      .then((d) => setJobs(d.jobs))
      .catch((e) => setError(String(e)))
      .finally(() => setLoading(false));
  }, []);
  const showLoading = useMinLoading(loading);
  return (
    <>
      <header className="page-head"><div><h1>Jobs</h1><p>A job runs sources, applies a workflow and queues delivery to channels.</p></div><Link className="btn primary" href="/jobs/new"><Plus size={14} strokeWidth={2} aria-hidden="true" />New job</Link></header>
      {error && <div className="error">{error}</div>}
      <section className="panel">
        <div className="panel-head"><h2>Configured jobs</h2><span className="panel-note">{jobs.length}</span></div>
        {showLoading ? <SkeletonTable label="Loading jobs…" rows={6} cols={5} /> : jobs.length === 0 ? (
          <EmptyState
            icon="rocket-color"
            title="No jobs yet"
            action={<Link className="btn primary" href="/jobs/new"><Plus size={14} strokeWidth={2} aria-hidden="true" />New job</Link>}
          >
            Build one manually or ask your MCP agent to turn a source into a repeatable job.
          </EmptyState>
        ) : (
          <table className="table"><thead><tr><th>Name</th><th>Sources</th><th>Channels</th><th>Schedule</th><th>Latest</th><th>Results</th></tr></thead><tbody>
            {jobs.map((job) => <tr key={job.id}><td><Link href={`/jobs/${job.id}`}>{job.name}</Link><div className="small muted">{job.description}</div></td><td className="small">{job.source_ids.length}</td><td className="small">{job.channel_ids.length}</td><td className="small cell-nowrap">{formatInterval(job.interval_minutes)}</td><td className="cell-nowrap">{job.latest_run ? <span className={`badge ${job.latest_run.status === "success" ? "green" : job.latest_run.status === "error" ? "red" : "amber"}`}>{job.latest_run.status}</span> : <span className="muted small">not run</span>}{job.latest_run && <span className="small muted"> {job.latest_run.items_found} found</span>}</td><td className="cell-nowrap"><Link href={`/results/${job.id}`}>Open results</Link></td></tr>)}
          </tbody></table>
        )}
      </section>
    </>
  );
}
