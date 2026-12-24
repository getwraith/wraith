"use client";
import Link from "next/link";
import { Download } from "lucide-react";
import { useEffect, useState } from "react";
import { Tabs } from "@/components/Tabs";
import { api } from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import { useMinLoading } from "@/lib/useMinLoading";
import { EmptyState, SkeletonTable } from "@/components/State";

export default function RunsPage() {
  const [runs, setRuns] = useState<any[]>([]);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  useEffect(() => {
    api<any>("/api/v1/runs?limit=100")
      .then((d) => setRuns(d.runs))
      .catch((e) => setError(String(e)))
      .finally(() => setLoading(false));
  }, []);
  const showLoading = useMinLoading(loading);
  return (
    <>
      <header className="page-head"><div><h1>Runs</h1><p>Run history for source refreshes and jobs. Inspect status and counts, or export runs for offline analysis.</p></div>
        <div className="row">
          <a className="btn" href="/api/v1/runs/export?format=csv"><Download size={14} strokeWidth={2} aria-hidden="true" />Export CSV</a>
          <a className="btn" href="/api/v1/runs/export?format=json"><Download size={14} strokeWidth={2} aria-hidden="true" />Export JSON</a>
        </div>
      </header>
      {error && <div className="error">{error}</div>}
      <Tabs active="Runs" tabs={[{ href: "/results", label: "Results" }, { href: "/runs", label: "Runs" }]} />
      <section className="panel">
        <div className="panel-head"><h2>Runs</h2><span className="panel-note">{runs.length} recent</span></div>
        {showLoading ? <SkeletonTable label="Loading runs…" rows={7} cols={7} /> : runs.length === 0 ? (
          <EmptyState icon="chart-color" title="No runs yet">
            The first source refresh or job run will be recorded here with its counts and status.
          </EmptyState>
        ) : (
          <table className="table">
            <thead><tr><th>Run</th><th>Scope</th><th>Status</th><th>Found</th><th>Selected</th><th>Delivered</th><th>Started</th></tr></thead>
            <tbody>{runs.map((run) => (
              <tr key={run.id}>
                <td className="mono">#{run.id}</td>
                <td className="small">{run.job_id ? <Link href={`/jobs/${run.job_id}`}>Job #{run.job_id}</Link> : run.source_id ? <Link href={`/sources/${run.source_id}`}>Source #{run.source_id}</Link> : run.kind === "job" ? <span className="muted">Removed job</span> : run.kind === "source" ? <span className="muted">Removed source</span> : run.kind}</td>
                <td><span className={`badge ${run.status === "success" ? "green" : run.status === "error" ? "red" : "amber"}`}>{run.status}</span></td>
                <td>{run.items_found}</td><td>{run.items_selected}</td><td>{run.items_delivered}</td>
                <td className="muted small">{formatDateTime(run.started_at)}</td>
              </tr>
            ))}</tbody>
          </table>
        )}
      </section>
    </>
  );
}
