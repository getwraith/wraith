import { egressInfo } from "@/lib/format";

export function EgressBadge({ mode, selector, showDetail = false }: { mode?: string | null; selector?: string | null; showDetail?: boolean }) {
  const info = egressInfo(mode);
  return (
    <span className={`egress-badge egress-${info.tone}`} title={info.detail}>
      <span className="egress-dot" aria-hidden="true" />
      <span>{info.short}{info.mode === "proxies" && selector ? ` · ${selector}` : ""}</span>
      {showDetail && <span className="egress-detail">{info.detail}</span>}
    </span>
  );
}
