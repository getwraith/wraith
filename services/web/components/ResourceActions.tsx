"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { api } from "@/lib/api";

type WorkspaceOption = { id: number; name: string; slug: string };

/**
 * Per-resource actions shared by source, job and channel pages:
 * duplicate within the active workspace, or transfer to another workspace.
 */
export function ResourceActions({
  kind,
  id,
  name,
  onChanged,
  redirectAfterTransfer,
  redirectAfterDuplicate,
}: {
  kind: "sources" | "jobs" | "channels";
  id: number | string;
  name: string;
  onChanged?: () => void | Promise<void>;
  redirectAfterTransfer?: string;
  redirectAfterDuplicate?: string;
}) {
  const router = useRouter();
  const [workspaces, setWorkspaces] = useState<WorkspaceOption[]>([]);
  const [activeId, setActiveId] = useState<number | null>(null);
  const [target, setTarget] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    api<any>("/api/v1/workspaces")
      .then((data) => {
        setActiveId(data.active_workspace_id ?? null);
        setWorkspaces((data.workspaces || []).filter((item: any) => !item.archived));
      })
      .catch(() => setWorkspaces([]));
  }, []);

  const duplicate = async () => {
    setBusy(true); setError("");
    try {
      const response = await api<any>(`/api/v1/${kind}/${id}/duplicate`, { method: "POST", body: JSON.stringify({}) });
      const created = response.source || response.job || response.channel;
      if (redirectAfterDuplicate && created?.id) {
        router.push(`${redirectAfterDuplicate}/${created.id}`);
      } else if (onChanged) {
        await onChanged();
      }
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  };

  const transfer = async () => {
    if (!target) return;
    const destination = workspaces.find((item) => String(item.id) === target);
    if (!confirm(`Transfer ${name} to ${destination?.name || "another workspace"}? ${kind === "jobs" ? "Referenced sources and channels that do not exist there are copied first." : "Attached jobs must be detached first."}`)) return;
    setBusy(true); setError("");
    try {
      await api(`/api/v1/${kind}/${id}/transfer`, { method: "POST", body: JSON.stringify({ workspace_id: Number(target) }) });
      if (redirectAfterTransfer) router.push(redirectAfterTransfer);
      else if (onChanged) await onChanged();
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  };

  const targets = workspaces.filter((item) => item.id !== activeId);
  return (
    <span className="row resource-actions" style={{ gap: ".35rem", flexWrap: "wrap", alignItems: "center" }}>
      <button className="btn btn-small" type="button" disabled={busy} onClick={duplicate} title={`Duplicate ${name} in this workspace`}>Duplicate</button>
      {targets.length > 0 && (
        <>
          <select aria-label={`Transfer ${name} to workspace`} value={target} disabled={busy} onChange={(event) => setTarget(event.target.value)}>
            <option value="">Transfer to…</option>
            {targets.map((item) => <option key={item.id} value={String(item.id)}>{item.name}</option>)}
          </select>
          <button className="btn btn-small" type="button" disabled={busy || !target} onClick={transfer}>Transfer</button>
        </>
      )}
      {error && <span className="small tone-red" role="alert">{error}</span>}
    </span>
  );
}
