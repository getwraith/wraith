"use client";
import Link from "next/link";
import { Plus } from "lucide-react";
import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { countLabel, egressInfo, formatInterval, formatDateTime, relativeTime } from "@/lib/format";
import { useMinLoading } from "@/lib/useMinLoading";
import { EmptyState, SkeletonOverview } from "@/components/State";

type Job = { id: number; name: string; enabled: boolean; interval_minutes?: number; latest_run?: { status: string; items_found: number } | null };
type Source = { id: number; name: string; egress_mode?: string; enabled: boolean };
type Run = { id: number; kind: string; job_id?: number; source_id?: number; status: string; items_found: number; items_new?: number; items_selected: number; started_at: string };
type Delivery = { id: number; channel_name?: string | null; job_name?: string | null; status: string; http_status?: number | null; created_at?: string | null };

export default function Overview() {
  const [jobs, setJobs] = useState<Job[]>([]);
  const [sources, setSources] = useState<Source[]>([]);
  const [runs, setRuns] = useState<Run[]>([]);
  const [deliveries, setDeliveries] = useState<Delivery[]>([]);
  const [mcp, setMcp] = useState<any>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  useEffect(() => {
    Promise.all([
      api<any>("/api/v1/jobs"),
      api<any>("/api/v1/sources"),
      api<any>("/api/v1/runs?limit=6"),
      api<any>("/api/v1/deliveries?limit=5"),
      api<any>("/api/mcp/status").catch(() => null),
    ])
      .then(([j, s, r, d, m]) => {
        setJobs(j.jobs || []);
        setSources(s.sources || []);
        setRuns(r.runs || []);
        setDeliveries(d.deliveries || []);
        setMcp(m);
      })
      .catch((e) => setError(String(e)))
      .finally(() => setLoading(false));
  }, []);
  const showLoading = useMinLoading(loading);
  const jobName = (id?: number | null) => jobs.find((job) => job.id === id)?.name || (id ? `Job #${id}` : "Removed job");
  const sourceName = (id?: number | null) => sources.find((source) => source.id === id)?.name || (id ? `Source #${id}` : "Removed source");
  const today = new Date().toDateString();
  const todayRuns = runs.filter((run) => run.started_at && new Date(run.started_at).toDateString() === today);
  const collectedToday = todayRuns.reduce((total, run) => total + (run.kind === "job" ? Number(run.items_selected || 0) : Number(run.items_new || 0)), 0);
  const activeJobs = jobs.filter((job) => job.enabled).length;
  const pausedJobs = jobs.length - activeJobs;
  const egressCounts = (["tor", "proxies", "direct"] as const).map((mode) => ({
    mode,
    info: egressInfo(mode),
    count: sources.filter((source) => (source.egress_mode || "tor") === mode).length,
  })).filter((entry) => entry.count > 0);
  const recentDeliveries = [...deliveries].sort((a, b) => String(b.created_at || "").localeCompare(String(a.created_at || "")));
  const lastDelivery = recentDeliveries[0];
  const attention = recentDeliveries.filter((delivery) => delivery.status === "error").length;
  const mcpReady = Boolean(mcp?.reachable && mcp?.configured);

  return (
    <>
      <header className="page-head">
        <div>
          <h1>Overview</h1>
          <p>Collection posture for this workspace. Build and run collectors from your MCP agent; use this UI to verify egress, inspect results, export data and manage delivery.</p>
        </div>
        <div className="row">
          <Link className="btn" href="/sources/new"><Plus size={14} strokeWidth={2} aria-hidden="true" />Add source</Link>
          <Link className="btn" href="/jobs/new"><Plus size={14} strokeWidth={2} aria-hidden="true" />Build a job</Link>
        </div>
      </header>
      {error && <div className="error" role="alert">{error}</div>}

      {showLoading ? (
        <SkeletonOverview label="Loading collection posture…" />
      ) : (
        <>
          <section className="posture-grid" aria-label="Collection posture">
            <article className="panel posture-card">
              <h2>Collection posture</h2>
              <div className="posture-stats">
                <div><strong>{collectedToday}</strong><span>results collected today</span></div>
                <div><strong>{activeJobs}</strong><span>{activeJobs === 1 ? "active job" : "active jobs"}{pausedJobs > 0 ? ` · ${pausedJobs} paused` : ""}</span></div>
                <div><strong>{sources.length}</strong><span>{sources.length === 1 ? "source" : "sources"} configured</span></div>
              </div>
              <div className="posture-egress">
                <span className="posture-label">Egress</span>
                {egressCounts.length === 0 ? (
                  <span className="muted small">No sources yet — add one to choose Tor, the proxy pool, or direct.</span>
                ) : (
                  egressCounts.map(({ mode, info, count }) => (
                    <span className={`egress-summary egress-${info.tone}`} key={mode} title={info.detail}>
                      <span className="egress-dot" aria-hidden="true" />
                      {countLabel(count, "source")} via {info.label}
                    </span>
                  ))
                )}
              </div>
            </article>

            <article className="panel posture-card">
              <div className="panel-head"><h2>Agent connection</h2><span className={`badge ${mcpReady ? "green" : "amber"}`}>{mcpReady ? "ready" : "needs attention"}</span></div>
              <p className="small muted">{mcpReady ? "Your MCP endpoint is reachable. Connect an agent with a personal token and provider snippet." : "Your agents cannot reach Wraith yet. Open Connect to test the endpoint and finish setup."}</p>
              <div className="mono small mcp-endpoint">{mcp?.url || "http://localhost:8765/mcp"}</div>
              <div className="row" style={{ marginTop: ".7rem" }}>
                <Link className="btn primary" href="/connect">{mcpReady ? "Connect an agent" : "Finish agent connection"}</Link>
                <Link className="btn" href="/settings?panel=tokens">Create a token</Link>
              </div>
            </article>

            <article className="panel posture-card">
              <div className="panel-head"><h2>Delivery</h2><Link href="/channels">Open delivery</Link></div>
              {lastDelivery ? (
                <>
                  <p className="small">
                    <span className={`badge ${lastDelivery.status === "ok" ? "green" : lastDelivery.status === "error" ? "red" : "amber"}`}>{lastDelivery.status}</span>{" "}
                    {lastDelivery.channel_name || "Channel"} · {relativeTime(lastDelivery.created_at)}
                    {lastDelivery.http_status ? ` · HTTP ${lastDelivery.http_status}` : ""}
                  </p>
                  <p className="small muted" style={{ marginTop: ".35rem" }}>
                    {attention > 0 ? `${countLabel(attention, "recent failure")} in the newest 5 attempts.` : "No failures in the newest 5 attempts."}
                  </p>
                </>
              ) : (
                <p className="small muted">No deliveries yet. Results are saved whether or not a channel is attached.</p>
              )}
            </article>
          </section>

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
                <table className="table responsive-table">
                  <thead><tr><th>Name</th><th>Status</th><th>Latest</th></tr></thead>
                  <tbody>
                    {jobs.slice(0, 6).map((job) => (
                      <tr key={job.id}>
                        <td data-label="Name"><Link href={`/jobs/${job.id}`}>{job.name}</Link><div className="small muted">{formatInterval(job.interval_minutes)}</div></td>
                        <td data-label="Status"><span className={`badge ${job.enabled ? "green" : ""}`}>{job.enabled ? "enabled" : "paused"}</span></td>
                        <td data-label="Latest" className="small muted cell-nowrap">{job.latest_run ? `${job.latest_run.status} · ${job.latest_run.items_found} found` : "not run"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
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
                    {run.job_id ? <Link href={`/results/${run.job_id}`}>{jobName(run.job_id)}</Link> : run.source_id ? <Link href={`/sources/${run.source_id}`}>{sourceName(run.source_id)}</Link> : "Removed run"}
                    <span className="muted small" style={{ display: "block", marginTop: ".15rem" }}>{formatDateTime(run.started_at)} · {relativeTime(run.started_at)}</span>
                  </span>
                  <span className="muted small cell-nowrap">{run.job_id ? `${run.items_selected} selected · ` : ""}{run.items_found} found</span>
                </div>
              ))}
            </aside>
          </div>
        </>
      )}
    </>
  );
}
