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
