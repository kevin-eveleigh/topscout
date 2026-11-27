import { useState } from "react";

import type { Week } from "../api/client";
import { when } from "../format";

/** Opstellingsnieuws (docs/web.md, design DR1-DR13): what the media report about your
 * players, per player and match, grouped by round. Reports never change the advice or
 * the chances (DR8); a source that hasn't earned trust carries "gerucht" (DR10). */

type Feed = NonNullable<Week["news"]>;
type Block = Feed["groups"][number]["blocks"][number];
type Claim = Block["claims"][number];

const REASON: Record<string, string> = {
  injury: "blessure",
  illness: "ziek",
  suspension: "geschorst",
  personal: "persoonlijke reden",
  rotation: "rotatie",
  form: "vorm",
};

/** "verwacht op de bank", "valt af (blessure)": what a claim says, after its source. */
export function says(value: string, reason?: string | null): string {
  switch (value) {
    case "start": return "verwacht in de basis";
    case "bench": return "verwacht op de bank";
    case "not_in_squad": return "verwacht niet in de selectie";
    case "out": return reason && REASON[reason] ? `valt af (${REASON[reason]})` : "valt af";
    case "doubtful": return reason && REASON[reason] ? `twijfelachtig (${REASON[reason]})` : "twijfelachtig";
    case "available": return "weer fit";
    default: return value;
  }
}

/** The result pill that leads a report: its label and colour (green plays, amber maybe or
 * on the bench, red doesn't play). */
const PILL: Record<string, [string, "green" | "amber" | "red"]> = {
  start: ["Basis", "green"],
  bench: ["Bank", "amber"],
  not_in_squad: ["Niet in selectie", "red"],
  out: ["Valt af", "red"],
  doubtful: ["Twijfel", "amber"],
  available: ["Fit", "green"],
};

function pill(value: string, reason?: string | null): [string, string] {
  const [label, tone] = PILL[value] ?? [value, "gone"];
  const why = (value === "out" || value === "doubtful") && reason && REASON[reason];
  return [why ? `${label} (${why})` : label, tone];
}

const CONFIRMED: Record<string, string> = {
  starting: "basis",
  bench: "bank",
  absent: "niet in de selectie",
  not_starting: "niet in de basis",
};

const clock = new Intl.DateTimeFormat("nl-NL", { timeZone: "Europe/Amsterdam", hour: "2-digit", minute: "2-digit" });
const dayOf = new Intl.DateTimeFormat("nl-NL", { timeZone: "Europe/Amsterdam", day: "numeric", month: "numeric", year: "numeric" });

/** "14:05" today, else "do 14:05" (the stale and checked lines). */
export function at(iso: string, now = new Date()): string {
  const d = new Date(iso);
  if (dayOf.format(d) === dayOf.format(now)) return clock.format(d);
  return when(iso).replace(/ \d+ \w+ /, " ");
}

/** "3 u", "20 min", "2 d": how old a report is. */
export function age(iso: string, now = Date.now()): string {
  const m = Math.max(0, Math.round((now - new Date(iso).getTime()) / 60000));
  if (m < 60) return `${m} min`;
  if (m < 48 * 60) return `${Math.round(m / 60)} u`;
  return `${Math.round(m / 1440)} d`;
}

/** "zo 25 okt vs PSV 14:30" (home) or "… bij PSV …" (away). */
function match(b: Block): string {
  const parts = when(b.kickoff_at).split(" ");
  const time = parts.pop();
  return `${parts.join(" ")} ${b.home ? "vs" : "bij"} ${b.opponent} ${time}`;
}

export function reportsLabel(n: number): string {
  return n === 1 ? "1 bericht" : `${n} berichten`;
}

/** "gerucht" once for the section (owner, 2026-11-27, replacing DR10's badge per line):
 * while no source has earned trust every line would carry it, so only trust is marked. */
function rumourNote(news: Feed): string | null {
  const claims = news.groups.flatMap((g) => g.blocks.flatMap((b) => b.claims));
  const untrusted = claims.filter((c) => !c.trusted).length;
  if (!untrusted) return null;
  const who = untrusted === claims.length ? "Alle bronnen zijn" : "Bronnen zonder ‘betrouwbaar’ zijn";
  return `${who} nog geruchten: TopScout houdt bij hoe vaak ze gelijk krijgen.`;
}

export function Opstellingsnieuws({ news, now = Date.now() }: { news: Feed; now?: number }) {
  const checked = news.checked_at;
  const rumours = rumourNote(news);
  return (
    <section aria-labelledby="opstellingsnieuws">
      <h3 id="opstellingsnieuws" className="section-title">Opstellingsnieuws</h3>
      <p className="faint news-note">Berichten uit de media. Nog niet meegerekend in je advies en kansen.</p>
      {rumours && <p className="faint news-note">{rumours}</p>}
      {news.stale && (
        <p className="faint news-note">
          {checked ? `Niet alle bronnen bijgewerkt sinds ${at(checked, new Date(now))}` : "Niet alle bronnen bijgewerkt"}
        </p>
      )}
      {news.groups.length === 0 ? (
        <p className="faint">
          Geen opstellingsnieuws over je spelers{checked && !news.stale ? ` · bronnen bekeken om ${at(checked, new Date(now))}` : ""}
        </p>
      ) : (
        news.groups.map((g) => (
          <div key={`${g.round}-${g.ongoing}`}>
            <h4 className="news-round">Speelronde {g.round}{g.ongoing && " · nog te spelen"}</h4>
            <ul className="news">
              {g.blocks.map((b) => <NewsBlock key={`${b.player_id}-${b.fixture_id}`} b={b} now={now} />)}
            </ul>
          </div>
        ))
      )}
    </section>
  );
}

function NewsBlock({ b, now }: { b: Block; now: number }) {
  return (
    <li id={`news-${b.player_id}`} className="news-block">
      <span>
        <b>{b.name}</b>{b.club && <span className="club-label">{b.club}</span>}
        <small>{match(b)}</small>
        {b.confirmed && <span className="claim">Bevestigd: {CONFIRMED[b.confirmed] ?? b.confirmed}</span>}
        {b.claims.map((c) => <ClaimLine key={c.id} c={c} now={now} />)}
        {b.clash && <span className="claim faint">Bronnen zijn het oneens</span>}
        {b.history.length > 0 && (
          <details className="howto claim">
            <summary>Eerder ({b.history.length})</summary>
            <ul className="news-history">
              {b.history.map((h, i) => (
                <li key={i}>{h.source}: {says(h.value, h.reason)} · {at(h.at, new Date(now))}</li>
              ))}
            </ul>
          </details>
        )}
      </span>
    </li>
  );
}

function ClaimLine({ c, now }: { c: Claim; now: number }) {
  const [quote, setQuote] = useState(false);
  const [label, tone] = pill(c.value, c.reason);
  const withdrawn = Boolean(c.withdrawn_at);
  return (
    <div className="claim">
      <div className={`claim-line${withdrawn ? " withdrawn" : ""}`}>
        <span className={`pill ${withdrawn ? "gone" : tone}`}>{label}</span>
        {c.withdrawn_at ? (
          <s className="claim-src">{c.source} · ingetrokken {at(c.withdrawn_at, new Date(now))}</s>
        ) : (
          <span className="claim-src">{c.source} · {age(c.at, now)}</span>
        )}
        {c.mark === "right" && <span className="mark" role="img" aria-label="klopte">✓</span>}
        {c.mark === "wrong" && <span className="mark" role="img" aria-label="klopte niet">✗</span>}
        {c.trusted && <span className="trusted">betrouwbaar</span>}
      </div>
      <button type="button" className={`quote${quote ? " open" : ""}`} aria-expanded={quote} onClick={() => setQuote(!quote)}>
        “{c.quote}”
      </button>
      {quote && (
        <a className="article-link" href={c.url} target="_blank" rel="noopener noreferrer">Lees het artikel</a>
      )}
    </div>
  );
}
