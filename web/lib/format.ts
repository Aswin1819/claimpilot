// Small display helpers.

/** Today's date as YYYY-MM-DD in the user's local time zone (for <input type="date">). */
export function todayISO(): string {
  const d = new Date();
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

/** The API sends timestamps sometimes with and sometimes without an offset; treat bare ones as UTC. */
export function fmtDateTime(ts: string): string {
  const hasZone = /[zZ]|[+-]\d\d:\d\d$/.test(ts);
  const d = new Date(hasZone ? ts : ts + "Z");
  if (isNaN(d.getTime())) return ts;
  return d.toLocaleString(undefined, {
    year: "numeric",
    month: "short",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

export function capitalize(s: string | null | undefined): string {
  return s ? s[0].toUpperCase() + s.slice(1) : "";
}
