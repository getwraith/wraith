"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { useParams } from "next/navigation";
import { Breadcrumbs } from "@/components/Breadcrumbs";
import { ResultsTable, type ResultField, type ResultItem, type ResultSource } from "@/components/ResultsTable";
import { api } from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import { useMinLoading } from "@/lib/useMinLoading";
import { SkeletonDetail } from "@/components/State";

type JobResultResponse = {
  job: {
    id: number;
    name: string;
    description: string;
    enabled: boolean;
    interval_minutes: number;
    latest_run?: {
      id: number;
      status: string;
      items_found: number;
      items_selected: number;
      started_at?: string | null;
    } | null;
  };
  items: ResultItem[];
  total: number;
  truncated: boolean;
  fields: ResultField[];
  sources: ResultSource[];
};

export default function JobResultsPage() {
  const { jobId } = useParams<{ jobId: string }>();
  const [data, setData] = useState<JobResultResponse | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const load = () => {
    setLoading(true);
    setError("");
    return api<JobResultResponse>(`/api/v1/jobs/${jobId}/results?limit=1000`)
      .then((response) => setData(response))
      .catch((e) => setError(String(e)))
      .finally(() => setLoading(false));
  };
  useEffect(() => { load(); }, [jobId]);
  const showLoading = useMinLoading(loading);

  if (showLoading || (!data && !error)) {
    return <SkeletonDetail label="Loading job results…" />;
  }
  if (!data) {
    return (
      <>
        <Breadcrumbs items={[{ label: "Results", href: "/results" }, { label: "Unavailable" }]} />
        <div className="error" role="alert">{error || "Job results could not be loaded."}</div>
      </>
    );
  }

  const latest = data.job.latest_run;
  return (
    <>
      <Breadcrumbs items={[{ label: "Results", href: "/results" }, { label: data.job.name }]} />
      <header className="page-head">
        <div>
          <h1>Results — {data.job.name}</h1>
          <p>{data.job.description || "Results collected by this job."}</p>
          <div className="row" style={{ marginTop: ".6rem" }}>
            <span className="badge">{data.total} result{data.total === 1 ? "" : "s"}</span>
            <span className="meta-text">{data.sources.length} source{data.sources.length === 1 ? "" : "s"}</span>
            {latest ? (
              <span className="meta-text">
                <span className={`badge ${latest.status === "success" ? "green" : latest.status === "error" ? "red" : "amber"}`}>{latest.status}</span>
                {" "}latest run #{latest.id} · {latest.items_selected} selected · {formatDateTime(latest.started_at)}
              </span>
            ) : <span className="meta-text">No runs yet</span>}
          </div>
        </div>
        <div className="row">
          <button className="btn" type="button" onClick={load}>Reload</button>
          <Link className="btn" href={`/jobs/${data.job.id}`}>Open job</Link>
        </div>
      </header>
      {error && <div className="error" role="alert">{error}</div>}
      {data.truncated && (
        <div className="egress-warning" style={{ marginBottom: ".8rem" }}>
          Showing the newest 1,000 of {data.total} results. Use the search or source filter to narrow the table, or use CSV/JSON export for the filtered result set.
        </div>
      )}
      <section className="panel">
        <div className="panel-head">
          <h2>Job results</h2>
          <span className="panel-note">Sortable, searchable table · expand a row for details</span>
        </div>
        <ResultsTable items={data.items} fields={data.fields} sources={data.sources} jobId={data.job.id} />
      </section>
    </>
  );
}
