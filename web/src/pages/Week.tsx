import { useEffect, useState } from "react";
import { Link } from "react-router-dom";

import type { PlayerLine, Week } from "../api/client";
import { api } from "../api/client";
import { useWeek } from "../api/hooks";
import { Shirt } from "../components/Shirt";
import { countdown, num, pct, stamp, when } from "../format";

/** "Deze week" (docs/web.md): deadline, news about your players, the lineup advice,
 * captain and match of the week, last round, then the sync details. */
export function WeekPage() {
  const [computing, setComputing] = useState(false);
  const week = useWeek(computing);
  const data = week.data;
  const waiting = !!data?.has_team && !data.recommendation;
  useEffect(() => setComputing(waiting), [waiting]);
  const rec = data?.recommendation;
  useEffect(() => {
    // Opening the page counts as seeing this advice ("changed since you last looked").
    if (rec && rec.changed_since_seen) {
      api.POST("/api/week/seen", { body: { recommendation_id: rec.id } }).catch(() => undefined);
    }
  }, [rec]);

  if (week.isPending) {
    return (
      <div aria-busy="true">
        <div className="skeleton" style={{ width: "45%", height: 26 }} />
        <div className="skeleton" style={{ width: "70%" }} />
        <div className="skeleton" style={{ height: 180, marginTop: 24 }} />
      </div>
    );
  }
  if (!data) {
    return <p className="notice error" role="alert">Kon je week niet laden. Probeer het zo opnieuw.</p>;
  }
  return (
    <>
      {week.isError && <p className="faint">Niet bijgewerkt: je ziet de laatst geladen gegevens.</p>}
      <Deadline week={data} />
      {!data.has_team ? (
        <NoTeam />
      ) : (
        <>
          <News week={data} />
          {rec ? (
            rec.status === "ok" ? (
              <Advice players={rec.players} />
            ) : (
              <p className="notice warn" role="status">
                Met je huidige selectie is geen geldige opstelling mogelijk (bijvoorbeeld te weinig
                fitte keepers of verdedigers). Werk je selectie bij.
              </p>
            )
          ) : (
            <p className="notice" style={{ background: "var(--card)" }} aria-busy="true">
              Advies wordt berekend…
            </p>
          )}
          {rec?.status === "ok" && <CaptainAndPrediction week={data} />}
          {rec?.transfer && <GoldenSubs week={data} />}
          <LastRound week={data} />
          <Footer week={data} />
        </>
      )}
    </>
  );
}

function useNow(intervalMs = 30_000) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), intervalMs);
    return () => clearInterval(id);
  }, [intervalMs]);
  return now;
}

function Deadline({ week }: { week: Week }) {
  const now = useNow();
  if (week.round === null || !week.deadline_at) {
    return <h1>Geen speelronde gepland</h1>;
  }
  return (
    <header>
      <h1>Speelronde {week.round}</h1>
      <div className="deadline">
        Deadline {when(week.deadline_at)} · <b>nog {countdown(week.deadline_at, now)}</b>
      </div>
      {week.deadline_moved_from && (
        <div className="moved">Verschoven, was {when(week.deadline_moved_from)}</div>
      )}
    </header>
  );
}

function NoTeam() {
  return (
    <section className="stack" style={{ marginTop: 28 }}>
      <h2>Welke 18 spelers heb je?</h2>
      <p className="muted">
        TopScout rekent je beste opstelling, kapitein en voorspelling uit voor jouw selectie. Geef hem
        één keer door; bij een wissel werk je hem bij.
      </p>
      <Link className="btn" to="/selectie">Kies je 18 spelers</Link>
      <p className="faint">Werkt op je telefoon, ook als je de Scorito-app gebruikt.</p>
      <Link className="btn secondary" to="/instellingen#sync">Op de laptop: sync vanaf Scorito</Link>
      <p className="faint">Met de bladwijzer op scorito.com, in één klik.</p>
    </section>
  );
}

const STATUS = { out: "valt af", doubtful: "twijfelachtig", available: "weer fit" } as const;
const REASON: Record<string, string> = { injury: "blessure", suspension: "schorsing", illness: "ziek" };

function News({ week }: { week: Week }) {
  if (!week.availability.length) return null;
  return (
    <section>
      <h3 className="section-title">Nieuws over je spelers</h3>
      <ul className="news">
        {week.availability.map((a) => {
          const bits = [
            a.status !== "available" && a.reason ? REASON[a.reason] ?? null : null,
            a.status !== "available" && a.expected_return
              ? `terug rond ${new Date(a.expected_return).toLocaleDateString("nl-NL", { day: "numeric", month: "short" })}`
              : null,
            `sinds ${stamp(a.changed_at)}`,
          ].filter(Boolean);
          return (
            <li key={a.player_id}>
              <span className={`dot ${a.status}`} aria-hidden="true" />
              <span>
                <b>{a.name}</b>{a.club && <span className="club-label">{a.club}</span>}{" "}
                {STATUS[a.status as keyof typeof STATUS] ?? a.status}
                <small>{bits.join(" · ")}</small>
              </span>
            </li>
          );
        })}
      </ul>
    </section>
  );
}

function tags(p: PlayerLine): { text: string; tone: "amber" | "red" }[] {
  const out: { text: string; tone: "amber" | "red" }[] = [];
  if (!p.on_market) out.push({ text: "niet op de markt", tone: "red" });
  if (p.availability === "out") out.push({ text: "valt af", tone: "red" });
  else if (p.availability === "doubtful") out.push({ text: "twijfel", tone: "amber" });
  const notes = (p.lineup ?? []).join(" ");
  if (/confirmed:(bench)/.test(notes)) out.push({ text: "op de bank", tone: "amber" });
  else if (/confirmed:absent/.test(notes)) out.push({ text: "niet in de selectie", tone: "red" });
  else if (/predicted:(bench|absent)/.test(notes) && p.role === "xi")
    out.push({ text: "bank verwacht", tone: "amber" });
  const fixtures = p.fixtures ?? [];
  if (fixtures.length > 1) out.push({ text: "2 wedstrijden", tone: "amber" });
  if (fixtures.length === 0 && p.on_market) out.push({ text: "speelt niet", tone: "red" });
  return out;
}

function lineupNote(notes: string[]): string {
  const n = notes[0];
  if (!n) return "nog geen opstelling bekend";
  const [kind, role] = n.split(":");
  const r = { starting: "basis", bench: "bank", absent: "niet in de selectie" }[role] ?? role;
  return `${kind === "confirmed" ? "bevestigd" : "voorspeld"}: ${r}`;
}

/** "Stijn van Gassel" -> "van Gassel": the surname, as on a shirt. */
function surname(name: string): string {
  const parts = name.trim().split(/\s+/);
  return parts.length > 1 ? parts.slice(1).join(" ") : name;
}

function status(p: PlayerLine): "red" | "amber" | null {
  const t = tags(p);
  if (t.some((x) => x.tone === "red")) return "red";
  return t.length ? "amber" : null;
}

function Token({ p, selected, onSelect, small = false }: {
  p: PlayerLine; selected: boolean; onSelect: () => void; small?: boolean;
}) {
  const dot = status(p);
  return (
    <button className={`token${small ? " small" : ""}`} aria-pressed={selected} onClick={onSelect}
            aria-label={`${p.name}, ${p.club ?? ""}, ${num(p.xp)} verwachte punten${p.captain ? ", kapitein" : ""}`}>
      <span className="kit">
        <Shirt club={p.club} size={small ? 36 : 46} />
        {p.captain && <span className="cap on-kit" aria-hidden="true">C</span>}
        {dot && <span className={`flag ${dot}`} aria-hidden="true" />}
      </span>
      <span className="tag-name">{surname(p.name)}</span>
      <span className="tag-xp">{num(p.xp)}</span>
    </button>
  );
}

function PlayerDetail({ p }: { p: PlayerLine }) {
  return (
    <div className="detail pitch-detail" aria-live="polite">
      <div className="detail-head">
        <b>{p.name}{p.captain && <span className="cap" aria-label="kapitein">C</span>}</b>
        <span className="muted">{p.club} · {p.position}</span>
      </div>
      {tags(p).length > 0 && (
        <div style={{ justifyContent: "flex-start" }}>
          {tags(p).map((t) => <span key={t.text} className={`tag ${t.tone}`} style={{ marginLeft: 0, marginRight: 6 }}>{t.text}</span>)}
        </div>
      )}
      {(p.fixtures ?? []).map((f, i) => (
        <div key={i}>
          <span>Wedstrijd</span>
          <b>{f.home ? "thuis" : "uit"} tegen {f.opponent}{f.kickoff_at ? `, ${when(f.kickoff_at)}` : ""}</b>
        </div>
      ))}
      <div><span>Kans op basis</span><b>{pct(p.p_start)}</b></div>
      <div><span>Opstelling</span><b>{lineupNote(p.lineup ?? [])}</b></div>
      {(p.fixtures ?? []).map((f, i) => (
        <div key={`m${i}`}>
          <span>Wedstrijdfactor aanval · nul · winst</span>
          <b className="num">×{num(f.attack, 2)} · ×{num(f.clean_sheet, 2)} · ×{num(f.result, 2)}</b>
        </div>
      ))}
      <div><span>Verwachte punten</span><b>{num(p.xp)}</b></div>
    </div>
  );
}

const LINES = ["FWD", "MID", "DEF", "GK"] as const;

/** The advice on a pitch: the XI in formation (forwards at the top), the bench and the
 * tribune below. Tap a player for the why. */
function Advice({ players }: { players: PlayerLine[] }) {
  const [selected, setSelected] = useState<number | null>(null);
  const xi = players.filter((p) => p.role === "xi");
  const bench = players.filter((p) => p.role === "bench");
  const tribune = players.filter((p) => p.role === "tribune");
  const byLine = (pos: string) =>
    xi.filter((p) => p.position === pos).sort((a, b) => (b.xp ?? 0) - (a.xp ?? 0));
  const formation = ["DEF", "MID", "FWD"].map((pos) => byLine(pos).length).join("-");
  const chosen = players.find((p) => p.player_id === selected);
  const pick = (id: number) => setSelected(selected === id ? null : id);
  return (
    <section>
      <div className="pitch-head">
        <h3 className="section-title" style={{ margin: 0 }}>Advies</h3>
        <span className="faint">Formatie {formation}</span>
      </div>
      <div className="pitch">
        {LINES.map((pos) => (
          <div key={pos} className="pitch-line">
            {byLine(pos).map((p) => (
              <Token key={p.player_id} p={p} selected={selected === p.player_id} onSelect={() => pick(p.player_id)} />
            ))}
          </div>
        ))}
      </div>
      {chosen && <PlayerDetail p={chosen} />}
      <div className="dugout">
        <div className="dugout-title">Bank <span>telt 50%</span></div>
        <div className="pitch-line">
          {bench.map((p) => (
            <Token key={p.player_id} p={p} small selected={selected === p.player_id} onSelect={() => pick(p.player_id)} />
          ))}
        </div>
        <div className="dugout-title">Tribune</div>
        <div className="pitch-line">
          {tribune.map((p) => (
            <Token key={p.player_id} p={p} small selected={selected === p.player_id} onSelect={() => pick(p.player_id)} />
          ))}
        </div>
      </div>
    </section>
  );
}

function CaptainAndPrediction({ week }: { week: Week }) {
  const rec = week.recommendation!;
  const captain = rec.players.find((p) => p.captain);
  const pred = rec.prediction;
  return (
    <section>
      <h3 className="section-title">Kapitein en voorspelling</h3>
      <div className="panel">
        <div className="split">
          <div className="big">
            {captain?.name ?? "–"}
            <span className="muted" style={{ display: "block", fontSize: 13, fontWeight: 400 }}>kapitein ×{rec.captain_factor ?? week.captain_factor}</span>
          </div>
          <div className="muted"><b className="num" style={{ color: "var(--fg)", fontSize: 18 }}>{num(rec.expected_points)}</b> verwacht</div>
        </div>
        {pred && (
          <div className="sub">
            Wedstrijd van de week: <b>{pred.home_club}–{pred.away_club} {pred.home}-{pred.away}</b>
          </div>
        )}
      </div>
    </section>
  );
}

function GoldenSubs({ week }: { week: Week }) {
  const t = week.recommendation!.transfer!;
  return (
    <section>
      <h3 className="section-title">Gouden wissels · nog {t.subs_left}</h3>
      <div className="panel">
        {t.subs_left === 0 ? (
          <span className="muted">Je hebt geen gouden wissels meer deze helft.</span>
        ) : t.swaps.length === 0 ? (
          <span className="muted">
            Houden: geen wissel levert meer op dan de bonus van {t.bonus} punten per ongebruikte wissel.
          </span>
        ) : (
          <>
            {t.swaps.map((s, i) => (
              <div key={i} className="split" style={{ padding: "4px 0" }}>
                <span>
                  <b>{s.out.name}</b>{s.out.club && <span className="club-label">{s.out.club}</span>}{" "}
                  <span className="muted">→</span> <b>{s.in.name}</b>
                  {s.in.club && <span className="club-label">{s.in.club}</span>}
                </span>
                <span className="faint">ronde {s.round}</span>
              </div>
            ))}
            <div className="sub">
              Levert naar verwachting <b>{num(t.gain_points, 0)}</b> punten meer op dan{" "}
              {t.swaps.length === 1 ? `de bonus van ${t.bonus}` : `${t.swaps.length}× de bonus van ${t.bonus}`} houden.
              {!t.exact && " (Benadering: de berekening liep tegen zijn tijdslimiet.)"}
            </div>
          </>
        )}
      </div>
      {!t.subs_used_known && (
        <p className="faint" style={{ margin: "6px 0 0" }}>
          Uitgaande van {t.subs_left} ongebruikte wissels. Sync vanaf Scorito om dat te controleren.
        </p>
      )}
    </section>
  );
}

function LastRound({ week }: { week: Week }) {
  const last = week.last_round;
  if (!last || last.recommended_points === null) return null;
  const pred =
    last.recommended_prediction_points === null
      ? ""
      : last.recommended_prediction_points > 0
        ? ` · voorspelling goed (${last.recommended_prediction_points})`
        : " · voorspelling fout";
  return (
    <section>
      <h3 className="section-title">Vorige ronde</h3>
      <p className="muted" style={{ margin: 0 }}>
        Ronde {last.round}: het advies scoorde <b style={{ color: "var(--fg)" }}>{num(last.recommended_points, 0)}</b> punten{pred}
        {last.status !== "scored" && " (nog niet alle wedstrijden gespeeld)"}
      </p>
    </section>
  );
}

function Footer({ week }: { week: Week }) {
  const asOf = week.recommendation?.data_as_of;
  return (
    <footer className="footer faint">
      <span>{asOf ? `Projecties van ${stamp(asOf)}` : ""}</span>
      <span>
        {week.squad_updated_at ? `Selectie van ${stamp(week.squad_updated_at)} · ` : ""}
        <Link to="/selectie">bijwerken</Link>
      </span>
    </footer>
  );
}
