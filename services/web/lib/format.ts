const dateTimeFormatter = new Intl.DateTimeFormat(undefined, {
  year: "numeric",
  month: "short",
  day: "numeric",
  hour: "2-digit",
  minute: "2-digit",
});

const dateFormatter = new Intl.DateTimeFormat(undefined, {
  year: "numeric",
  month: "short",
  day: "numeric",
});

function toDate(value?: string | null): Date | null {
  if (!value) return null;
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? null : parsed;
}

export function formatDateTime(value?: string | null): string {
  const date = toDate(value);
  return date ? dateTimeFormatter.format(date) : "—";
}

export function formatDate(value?: string | null): string {
  const date = toDate(value);
  return date ? dateFormatter.format(date) : "—";
}


export function formatInterval(minutes?: number | null): string {
  const value = Number(minutes || 0);
  if (!Number.isFinite(value) || value <= 0) return "manual";
  if (value === 1440) return "daily";
  if (value === 60) return "hourly";
  if (value % 1440 === 0) return `every ${value / 1440} days`;
  if (value > 60 && value % 60 === 0) return `every ${value / 60} h`;
  return `every ${value} min`;
}

export function pluralize(count: number, singular: string, plural?: string): string {
  return `${count} ${count === 1 ? singular : (plural || `${singular}s`)}`;
}

export function countLabel(count: number, singular: string, plural?: string): string {
  return `${count} ${count === 1 ? singular : (plural || `${singular}s`)}`;
}

export type EgressMode = "tor" | "proxies" | "direct";

export function egressInfo(mode?: string | null): { mode: EgressMode; label: string; short: string; tone: "teal" | "amber" | "neutral"; detail: string } {
  const value = (mode || "tor") as EgressMode;
  if (value === "proxies") {
    return {
      mode: "proxies",
      label: "Vetted proxy pool",
      short: "Proxies",
      tone: "teal",
      detail: "Rotates through vetted proxy endpoints. Fails closed if no match is available.",
    };
  }
  if (value === "direct") {
    return {
      mode: "direct",
      label: "Direct — no anonymity",
      short: "Direct · no anonymity",
      tone: "amber",
      detail: "Bypasses anonymous egress. Target sites see this server's address.",
    };
  }
  return {
    mode: "tor",
    label: "Tor — anonymous (default)",
    short: "Tor · anonymous",
    tone: "teal",
    detail: "Traffic leaves through Tor with stream isolation. Fails closed without fallback.",
  };
}

export function intervalLabel(minutes?: number | null): string {
  const value = Number(minutes || 0);
  if (!Number.isFinite(value) || value <= 0) return "Manual";
  if (value === 1440) return "Daily";
  if (value === 60) return "Hourly";
  if (value === 10080) return "Weekly";
  return `Every ${formatInterval(value).replace(/^every /, "")}`;
}

export const SCHEDULE_PRESETS: Array<{ value: string; label: string; minutes: number }> = [
  { value: "manual", label: "Manual only", minutes: 0 },
  { value: "15", label: "Every 15 minutes", minutes: 15 },
  { value: "60", label: "Hourly", minutes: 60 },
  { value: "1440", label: "Daily", minutes: 1440 },
  { value: "10080", label: "Weekly", minutes: 10080 },
];

export function relativeTime(value?: string | null): string {
  const date = toDate(value);
  if (!date) return "—";
  const diff = Date.now() - date.getTime();
  const minutes = Math.round(diff / 60000);
  if (Math.abs(minutes) < 1) return "just now";
  if (Math.abs(minutes) < 60) return `${minutes} min ago`;
  const hours = Math.round(minutes / 60);
  if (Math.abs(hours) < 24) return `${hours} h ago`;
  const days = Math.round(hours / 24);
  if (Math.abs(days) < 14) return `${days} d ago`;
  return formatDate(value);
}
