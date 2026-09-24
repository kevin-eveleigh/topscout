// Dates in Europe/Amsterdam, numbers with a decimal comma (docs/web.md).
const TZ = "Europe/Amsterdam";

const dayTime = new Intl.DateTimeFormat("nl-NL", {
  timeZone: TZ,
  weekday: "short",
  day: "numeric",
  month: "short",
  hour: "2-digit",
  minute: "2-digit",
});
const time = new Intl.DateTimeFormat("nl-NL", { timeZone: TZ, hour: "2-digit", minute: "2-digit" });
const day = new Intl.DateTimeFormat("nl-NL", { timeZone: TZ, day: "numeric", month: "short" });

/** "vr 9 okt 20:00" */
export function when(iso: string): string {
  return dayTime.format(new Date(iso)).replace(/\./g, "").replace(",", "");
}

/** "14:20" today, else "12 sep" */
export function stamp(iso: string, now = new Date()): string {
  const d = new Date(iso);
  const sameDay = day.format(d) === day.format(now);
  return sameDay ? `vandaag ${time.format(d)}` : day.format(d).replace(".", "");
}

/** "2d 4u 12m", "3u 05m", "12m" */
export function countdown(iso: string, now = Date.now()): string {
  const ms = new Date(iso).getTime() - now;
  if (ms <= 0) return "gesloten";
  const m = Math.floor(ms / 60000);
  const d = Math.floor(m / 1440);
  const h = Math.floor((m % 1440) / 60);
  const mm = m % 60;
  if (d > 0) return `${d}d ${h}u ${mm}m`;
  if (h > 0) return `${h}u ${String(mm).padStart(2, "0")}m`;
  return `${mm}m`;
}

/** 8.4 -> "8,4" */
export function num(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined) return "–";
  return value.toLocaleString("nl-NL", { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

export function pct(value: number | null | undefined): string {
  return value === null || value === undefined ? "–" : `${Math.round(value * 100)}%`;
}

/** 4500000 -> "4,5M" */
export function price(value: number): string {
  return `${num(value / 1_000_000, 1)}M`;
}

export const POSITION_LABEL: Record<string, string> = {
  GK: "Keeper",
  DEF: "Verdediging",
  MID: "Middenveld",
  FWD: "Aanval",
};
