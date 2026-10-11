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

const ABSENT: Record<string, string> = { injury: "Geblesseerd", suspension: "Geschorst", illness: "Ziek" };

/** What the model assumes about a player who isn't fully available
 * (projections/model.py `_availability`): out without a date lasts the rest of the
 * half, a future date bounds it, a passed date still counts for a few days, and a
 * doubtful player only plays less in the next few days. */
export function assumption(
  a: { status: string; reason: string | null; expected_return: string | null } | null | undefined,
  now = new Date(),
): string | null {
  if (!a) return null;
  if (a.status === "doubtful") return "Twijfelachtig: alleen de komende dagen met minder speelkans gerekend.";
  if (a.status !== "out") return null;
  const what = (a.reason && ABSENT[a.reason]) ?? "Afwezig";
  if (!a.expected_return) return `${what}, geen hersteldatum: we gaan uit van afwezig tot het einde van de seizoenshelft.`;
  const date = day.format(new Date(a.expected_return)).replace(".", "");
  return new Date(a.expected_return) > now
    ? `${what}, verwacht terug ${date}: tot dan gerekend als afwezig.`
    : `${what}, hersteldatum ${date} verstreken: de komende dagen nog als afwezig gerekend.`;
}
