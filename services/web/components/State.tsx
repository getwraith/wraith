import type { CSSProperties, ReactNode } from "react";

export function Icon3D({
  name,
  size = 96,
  className = "",
}: {
  name: string;
  size?: number;
  className?: string;
}) {
  return (
    <img
      className={`icon3d ${className}`.trim()}
      src={`/3d/${name}.webp`}
      width={size}
      height={size}
      alt=""
      aria-hidden="true"
      draggable={false}
    />
  );
}

export function LogoLoader({ size = 64, className = "" }: { size?: number; className?: string }) {
  const glyph = Math.round(size * 0.66);
  return (
    <span className={`wraith-loader ${className}`.trim()} style={{ width: size, height: size }} aria-hidden="true">
      <img src="/brand/logo-wraith.webp" width={glyph} height={glyph} alt="" draggable={false} />
    </span>
  );
}

export function EmptyState({
  icon,
  title,
  children,
  action,
  compact = false,
}: {
  icon: string;
  title: string;
  children?: ReactNode;
  action?: ReactNode;
  compact?: boolean;
}) {
  return (
    <div className={`empty-state ${compact ? "compact" : ""}`.trim()}>
      <div className="empty-orb">
        <Icon3D name={icon} size={compact ? 54 : 86} />
      </div>
      <h3>{title}</h3>
      {children && <p className="muted small">{children}</p>}
      {action && <div className="empty-action">{action}</div>}
    </div>
  );
}

export function Skeleton({
  width = "100%",
  height = 12,
  className = "",
  style,
}: {
  width?: string | number;
  height?: number;
  className?: string;
  style?: CSSProperties;
}) {
  return (
    <span
      className={`skeleton ${className}`.trim()}
      style={{ width, height, ...style }}
      aria-hidden="true"
    />
  );
}

export function SkeletonStatus({ label }: { label: string }) {
  return (
    <div className="skeleton-status" role="status" aria-live="polite">
      <LogoLoader size={20} />
      <span>{label}</span>
    </div>
  );
}

const COLUMN_TEMPLATES: Record<number, string> = {
  2: "minmax(180px, 1.7fr) minmax(120px, 1fr)",
  3: "minmax(160px, 1.6fr) minmax(90px, 1fr) minmax(90px, 1fr)",
  4: "minmax(160px, 1.7fr) minmax(80px, 1fr) minmax(80px, 1fr) minmax(90px, 1fr)",
  5: "minmax(160px, 1.7fr) minmax(70px, .8fr) minmax(70px, .8fr) minmax(90px, 1fr) minmax(90px, 1fr)",
  7: "minmax(60px, .5fr) minmax(110px, 1.2fr) minmax(80px, .9fr) minmax(55px, .6fr) minmax(60px, .7fr) minmax(70px, .8fr) minmax(110px, 1.1fr)",
};

const WIDTHS: Record<number, string[]> = {
  2: ["72%", "56%"],
  3: ["68%", "38%", "30%"],
  4: ["70%", "42%", "38%", "44%"],
  5: ["68%", "36%", "30%", "42%", "40%"],
  7: ["46%", "66%", "54%", "34%", "34%", "40%", "58%"],
};

export function SkeletonTable({
  label,
  rows = 5,
  cols = 4,
}: {
  label?: string;
  rows?: number;
  cols?: number;
}) {
  const template = COLUMN_TEMPLATES[cols] || COLUMN_TEMPLATES[4];
  const widths = WIDTHS[cols] || WIDTHS[4];
  const rowWidths = widths.map((w, col) => {
    const pct = parseFloat(w);
    const jitter = 0.78 + ((col * 13 + rows * 7) % 5) * 0.09;
    return `${Math.min(96, Math.max(20, Math.round(pct * jitter)))}%`;
  });
  return (
    <div className="skeleton-table" role={label ? "status" : undefined} aria-live={label ? "polite" : undefined} aria-label={label ? undefined : "Loading"}>
      {label && <SkeletonStatus label={label} />}
      <div className="skeleton-table-head" style={{ gridTemplateColumns: template }} aria-hidden="true">
        {Array.from({ length: cols }).map((_, col) => (
          <Skeleton key={col} height={7} width={col === 0 ? "42%" : "56%"} />
        ))}
      </div>
      <div aria-hidden="true">
        {Array.from({ length: rows }).map((_, row) => (
          <div className="skeleton-table-row" key={row} style={{ gridTemplateColumns: template }}>
            {Array.from({ length: cols }).map((__, col) => (
              <Skeleton
                key={col}
                height={col === 0 ? 11 : 9}
                width={rowWidths[col]}
              />
            ))}
          </div>
        ))}
      </div>
    </div>
  );
}

export function SkeletonList({
  rows = 4,
  label,
}: {
  rows?: number;
  label?: string;
}) {
  return (
    <div className="skeleton-list" role={label ? "status" : undefined} aria-live={label ? "polite" : undefined}>
      {label && <SkeletonStatus label={label} />}
      <div aria-hidden="true">
        {Array.from({ length: rows }).map((_, row) => (
          <div className="skeleton-list-row" key={row}>
            <Skeleton height={10} width={`${68 - ((row * 11) % 22)}%`} />
            <Skeleton height={9} width={row % 2 === 0 ? 58 : 42} />
          </div>
        ))}
      </div>
    </div>
  );
}

export function SkeletonOverview({ label = "Loading workspace…" }: { label?: string }) {
  return (
    <div className="workspace" style={{ marginTop: "1.2rem" }}>
      <section className="panel">
        <div className="panel-head"><h2>Jobs</h2><Skeleton width={54} height={10} /></div>
        <SkeletonTable label={label} rows={5} cols={3} />
      </section>
      <aside className="panel">
        <div className="panel-head"><h2>Recent activity</h2><Skeleton width={54} height={10} /></div>
        <SkeletonList rows={5} />
      </aside>
    </div>
  );
}

export function SkeletonDetail({ label = "Loading…" }: { label?: string }) {
  return (
    <div role="status" aria-live="polite">
      <div className="skeleton-breadcrumb" aria-hidden="true">
        <Skeleton width={44} height={9} />
        <Skeleton width={8} height={8} />
        <Skeleton width={92} height={9} />
      </div>
      <header className="page-head">
        <div>
          <Skeleton width="min(320px, 62vw)" height={26} />
          <div style={{ marginTop: ".7rem" }}>
            <Skeleton width="min(440px, 78vw)" height={11} />
          </div>
          <div className="row" style={{ marginTop: ".75rem" }}>
            <Skeleton width={70} height={18} />
            <Skeleton width={160} height={10} />
          </div>
        </div>
        <div className="row">
          <Skeleton width={82} height={32} />
          <Skeleton width={82} height={32} />
          <Skeleton width={96} height={32} />
        </div>
      </header>
      <SkeletonStatus label={label} />
      <div className="workspace">
        <div className="stack">
          <section className="panel">
            <div className="panel-head"><Skeleton width={132} height={14} /><Skeleton width={58} height={9} /></div>
            <div className="skeleton-code" aria-hidden="true">
              {[44, 66, 52, 74, 36, 62, 48, 70, 30].map((width, index) => (
                <Skeleton key={index} height={10} width={`${width}%`} style={{ marginLeft: index > 0 && index % 3 !== 0 ? 18 : 0 }} />
              ))}
            </div>
            <div className="row" style={{ marginTop: ".9rem" }} aria-hidden="true">
              <Skeleton width={112} height={30} />
            </div>
          </section>
          <section className="panel">
            <div className="panel-head"><Skeleton width={110} height={14} /></div>
            <SkeletonTable rows={4} cols={4} />
          </section>
        </div>
        <aside className="stack">
          {[3, 4, 1].map((rows, panel) => (
            <section className="panel" key={panel}>
              <div className="panel-head"><Skeleton width={panel === 0 ? 90 : 72} height={14} /></div>
              <SkeletonList rows={rows} />
            </section>
          ))}
        </aside>
      </div>
    </div>
  );
}

export function SkeletonSettings({ label = "Checking account and MCP status…" }: { label?: string }) {
  return (
    <div className="grid">
      <section className="panel">
        <div className="panel-head"><h2>Account</h2></div>
        <SkeletonStatus label={label} />
        <Skeleton height={11} width="64%" />
        <div style={{ marginTop: ".65rem" }}><Skeleton height={10} width="46%" /></div>
      </section>
      <section className="panel">
        <div className="panel-head"><h2>MCP</h2><Skeleton width={72} height={10} /></div>
        <Skeleton height={12} width="70%" />
        <div style={{ marginTop: ".8rem" }}><Skeleton height={10} width="84%" /></div>
        <div style={{ marginTop: ".45rem" }}><Skeleton height={10} width="56%" /></div>
      </section>
    </div>
  );
}
