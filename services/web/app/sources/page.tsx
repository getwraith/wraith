"use client";
import Link from "next/link";
import { Plus } from "lucide-react";
import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { formatDate, formatInterval } from "@/lib/format";
import { useMinLoading } from "@/lib/useMinLoading";
import { EmptyState, SkeletonTable } from "@/components/State";

type Source = { id: number; name: string; base_url: string; engine: string; egress_mode?: string; enabled: boolean; interval_minutes: number; updated_at: string };
export default function SourcesPage() {
  const [sources, setSources] = useState<Source[]>([]);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  useEffect(() => {
    api<any>("/api/v1/sources")
      .then((d) => setSources(d.sources))
      .catch((e) => setError(String(e)))
      .finally(() => setLoading(false));
  }, []);
  const showLoading = useMinLoading(loading);
  return (
    <>
      <header className="page-head"><div><h1>Sources</h1><p>Recipes that collect items anonymously.</p></div><Link className="btn primary" href="/sources/new"><Plus size={14} strokeWidth={2} aria-hidden="true" />New source</Link></header>
      {error && <div className="error">{error}</div>}
      <section className="panel">
        <div className="panel-head"><h2>Configured sources</h2><span className="panel-note">{sources.length}</span></div>
        {showLoading ? <SkeletonTable label="Loading sources…" rows={6} cols={4} /> : sources.length === 0 ? (
          <EmptyState
            icon="folder-color"
            title="No sources yet"
            action={<Link className="btn primary" href="/sources/new"><Plus size={14} strokeWidth={2} aria-hidden="true" />New source</Link>}
          >
            Add a recipe manually or let your MCP agent inspect a target page and create the first source.
          </EmptyState>
        ) : (
          <table className="table"><thead><tr><th>Name</th><th>Egress</th><th>Schedule</th><th>Status</th><th>Updated</th></tr></thead><tbody>
            {sources.map((source) => <tr key={source.id}><td><Link href={`/sources/${source.id}`}>{source.name}</Link><div className="small muted mono">{source.base_url}</div></td><td><span className={`badge ${(source.egress_mode || "tor") === "direct" ? "amber" : ""}`}>{(source.egress_mode || "tor") === "direct" ? "direct · no anonymity" : source.egress_mode || "tor"}</span></td><td className="small cell-nowrap">{formatInterval(source.interval_minutes)}</td><td><span className={`badge ${source.enabled ? "green" : ""}`}>{source.enabled ? "enabled" : "paused"}</span></td><td className="muted small">{formatDate(source.updated_at)}</td></tr>)}
          </tbody></table>
        )}
      </section>
    </>
  );
}
