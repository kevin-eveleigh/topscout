import { useMutation, useQueryClient } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";

import type { PlayerLine, Week } from "../api/client";
import { api, unwrap } from "../api/client";
import { useAdviceUsed, useEmailReminders, useLineup, useLinkTelegram, useMe, useWeek } from "../api/hooks";
import { Delta, DiffTable } from "../components/Compare";
import { Shirt } from "../components/Shirt";
import { useElapsed, WaitBar } from "../components/WaitBar";
import { matchBand, ShirtLegend, ShirtRows, signedPct } from "../components/ShirtRows";
import { assumption, countdown, num, POSITION_LABEL, stamp, when } from "../format";
import { planLink } from "../goldenSubs";
import { describe, surname } from "../lineup";
import { LineupEditor } from "./Lineup";
import { Opstellingsnieuws, reportsLabel } from "./WeekNews";
import { WeekRebuild } from "./WeekRebuild";

/** "Deze week" (docs/web.md): deadline, news about your players, the lineup advice,
 * captain and match of the week, Opstellingsnieuws (while the news layer is open to
 * you), golden subs, last round, then the sync details. */
export function WeekPage() {
  const [computing, setComputing] = useState(false);
  const week = useWeek(computing);
  const data = week.data;
  // No advice yet, or the golden subs being re-solved, or a free round's adopted 18 whose
  // advice is still being made: check every 5 s, not every minute.
  const waiting = !!data?.has_team && (!data.recommendation || !!data.recommendation.transfer?.recomputing
    || (!!data.rebuild?.adopted && !adviceFor(data, data.rebuild.adopted.squad)));
  useEffect(() => setComputing(waiting), [waiting]);
  const rec = data?.recommendation;
  // The player open on the pitch: tapped there, or the captain's name below it.
  const [selected, setSelected] = useState<number | null>(null);
  const pick = (id: number) => setSelected((s) => (s === id ? null : id));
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
      <RemindersPrompt />
      {data.squad_locks && <SquadLocks locks={data.squad_locks} />}
      {data.rebuild ? (
        // A free round (slice 8, W14): the best 18 to rebuild to, not today's advice; no
        // "Nieuws over je spelers" (the reasons sit on the changes).
        <>
          <WeekRebuild week={data} lineup={<FreeRoundLineup week={data} selected={selected} onPick={pick} />} />
          {data.news && <Opstellingsnieuws news={data.news} />}
          <LastRound week={data} />
          <Footer week={data} />
        </>
      ) : !data.has_team ? (
        <NoTeam />
      ) : (
        <>
          <News week={data} />
          {rec ? (
            rec.status === "ok" ? (
              <YourLineup week={data} selected={selected} onPick={pick} />
            ) : (
              <p className="notice warn" role="status">
                Met je huidige selectie is geen geldige opstelling mogelijk (bijvoorbeeld te weinig
                fitte keepers of verdedigers). Werk je selectie bij.
              </p>
            )
          ) : (
            <Computing />
          )}
          {rec?.status === "ok" && <CaptainAndPrediction week={data} selected={selected} onPick={pick} />}
          {data.news && <Opstellingsnieuws news={data.news} />}
          {rec?.transfer && <GoldenSubs week={data} />}
          <LastRound week={data} />
          <Footer week={data} />
        </>
      )}
    </>
  );
}

/** The round whose deadline locks the squad (round 22 in 2026-27): everything can still
 * change until then, and only golden subs after it. */
function SquadLocks({ locks }: { locks: NonNullable<Week["squad_locks"]> }) {
  return (
    <p className="notice warn" role="status">
      <b>Na deze deadline ligt je 18 vast voor ronde {locks.first_round} t/m {locks.last_round}.</b>{" "}
      Tot die tijd kun je in Scorito nog alles wijzigen. Kies dus spelers voor al die rondes, niet
      alleen voor deze.
    </p>
  );
}

/** A team, no advice yet: the solver runs on the server (a job), so leaving is fine and
 * the page polls every 5 s. A bar that keeps moving, so it doesn't look stuck (owner,
 * 2026-11-23). */
/** Whether the advice is for this squad (a free round's adopted 18 gets a fresh one). */
export function adviceFor(week: Week, squad: number[]): boolean {
  const rec = week.recommendation;
  if (!rec) return false;
  const ids = new Set(rec.players.map((p) => p.player_id));
  return squad.length > 0 && squad.every((id) => ids.has(id));
}

/** Step 2 of a free round (W24): the weekly opstelling for the adopted 18, with the same
 * words as every week, once its advice is made. */
export function FreeRoundLineup({ week, selected, onPick }: {
  week: Week; selected: number | null; onPick: (id: number) => void;
}) {
  const rec = week.recommendation;
  if (!rec || !adviceFor(week, week.rebuild?.adopted?.squad ?? [])) return <Computing />;
  if (rec.status !== "ok") {
    return (
      <p className="notice warn" role="status">
        Met deze 18 is geen geldige opstelling mogelijk. Kijk bij Je 18 wijzigen.
      </p>
    );
  }
  return (
    <>
      <YourLineup week={week} selected={selected} onPick={onPick} />
      <CaptainAndPrediction week={week} selected={selected} onPick={onPick} />
    </>
  );
}

function Computing() {
  const elapsed = useElapsed();
  return (
    <div className="notice computing" style={{ background: "var(--card)" }}>
      <b>Advies wordt berekend…</b>
      <WaitBar elapsed={elapsed} expected={20} label="Advies wordt berekend" />
      <p className="faint" style={{ margin: 0 }} aria-live="polite">
        {elapsed < 60
          ? "Je mag deze pagina sluiten: het advies staat klaar als je terugkomt."
          : "Het duurt langer dan normaal. Het advies verschijnt hier vanzelf."}
      </p>
    </div>
  );
}

/** The golden subs re-solved for another count of subs used (a server job, like the first
 * advice): the same moving bar (owner, 2026-11-27). */
function Recomputing({ what }: { what: string }) {
  const elapsed = useElapsed();
  return (
    <div className="computing">
      <span className="muted">Advies wordt herberekend voor {what}…</span>
      <WaitBar elapsed={elapsed} expected={20} label="Advies wordt herberekend" />
      {elapsed >= 60 && (
        <p className="faint" style={{ margin: 0 }} aria-live="polite">
          Het duurt langer dan normaal. Het advies verschijnt hier vanzelf.
        </p>
      )}
    </div>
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

/** No reminders yet: link Telegram, switch on email, or wave it away (both stay in
 * Instellingen). */
function RemindersPrompt() {
  const me = useMe();
  const qc = useQueryClient();
  const link = useLinkTelegram();
  const email = useEmailReminders();
  const dismiss = useMutation({
    mutationFn: async () => {
      await api.POST("/api/settings/telegram/dismiss");
    },
    onSuccess: () => qc.invalidateQueries({ queryKey: ["me"] }),
  });
  const d = me.data;
  if (!d || d.telegram_linked || d.email_reminders || d.telegram_prompt_dismissed) return null;
  const error = link.error ?? email.error;
  return (
    <section className="panel stack" style={{ marginTop: 16 }}>
      <p className="muted" style={{ margin: 0 }}>
        Herinneringen en blessurenieuws via Telegram of e-mail? Telegram koppelen opent de
        TopScout-bot; tik daar op Start.
      </p>
      <div className="btn-row">
        <button className="btn" disabled={link.isPending} onClick={() => link.mutate()}>
          Koppel Telegram
        </button>
        <button className="btn secondary" disabled={email.isPending} onClick={() => email.mutate(true)}>
          Per e-mail
        </button>
      </div>
      <button className="linklike" disabled={dismiss.isPending} onClick={() => dismiss.mutate()}>
        Niet nu
      </button>
      {error && <p className="notice error" role="alert">{error.message}</p>}
    </section>
  );
}

function NoTeam() {
  const reads = !!useMe().data?.reads_screenshots;
  return (
    <section className="stack" style={{ marginTop: 28 }}>
      <h2>Welke 18 spelers heb je?</h2>
      <p className="muted">
        TopScout rekent je beste opstelling, kapitein en voorspelling uit voor jouw selectie. Geef hem
        één keer door; bij een wissel werk je hem bij.
      </p>
      {reads && (
        <>
          <Link className="btn" to="/selectie/screenshot">Stuur screenshots uit de Scorito-app</Link>
          <p className="faint">Het snelst: wij lezen je team en je opstelling, jij controleert.</p>
        </>
      )}
      <Link className={`btn${reads ? " secondary" : ""}`} to="/selectie">Kies je 18 spelers</Link>
      <p className="faint">Per club aanvinken, op je telefoon.</p>
      <Link className="btn secondary" to="/instellingen#sync">Op de laptop: sync vanaf Scorito</Link>
      <p className="faint">Met de bladwijzer op scorito.com, in één klik.</p>
    </section>
  );
}

const STATUS = { out: "valt af", doubtful: "twijfelachtig", available: "weer fit" } as const;
const REASON: Record<string, string> = { injury: "blessure", suspension: "schorsing", illness: "ziek" };

export function News({ week }: { week: Week }) {
  if (!week.availability.length) return null;
  const reports = week.news?.counts ?? {};
  return (
    <section>
      <h3 className="section-title">Nieuws over je spelers</h3>
      <ul className="news">
        {week.availability.map((a) => {
          const bits = [
            a.status !== "available" && a.reason ? REASON[a.reason] ?? null : null,
            a.status !== "available" && a.expected_return
              ? `terug rond ${new Date(a.expected_return).toLocaleDateString("nl-NL", { day: "numeric", month: "short" })}`
              : a.status === "out" ? "terugkeer nog onbekend" : null,
            `sinds ${stamp(a.changed_at)}`,
          ].filter(Boolean);
          return (
            <li key={a.player_id}>
              <span className={`dot ${a.status}`} aria-hidden="true" />
              <span>
                <b>{a.name}</b>{a.club && <span className="club-label">{a.club}</span>}{" "}
                {STATUS[a.status as keyof typeof STATUS] ?? a.status}
                <small>{bits.join(" · ")}</small>
                {reports[a.player_id] ? (
                  <a className="news-jump" href={`#news-${a.player_id}`}>{reportsLabel(reports[a.player_id])} ↓</a>
                ) : null}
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
  // A lineup said so for at least one of his matches this round.
  const said = (kind: string, ...roles: string[]) =>
    (p.lineup_notes ?? []).some((n) => n.kind === kind && roles.includes(n.role));
  if (said("confirmed", "bench")) out.push({ text: "op de bank", tone: "amber" });
  else if (said("confirmed", "absent")) out.push({ text: "niet in de selectie", tone: "red" });
  // An XI without its bench: he may still be on it (owner, 2026-11-19).
  else if (said("confirmed", "not_starting")) out.push({ text: "niet in de basis", tone: "amber" });
  else if (said("predicted", "bench", "absent", "not_starting") && p.role === "xi")
    out.push({ text: "bank verwacht", tone: "amber" });
  const fixtures = p.fixtures ?? [];
  if (fixtures.length > 1) out.push({ text: "2 wedstrijden", tone: "amber" });
  if (fixtures.length === 0 && p.on_market) out.push({ text: "speelt niet", tone: "red" });
  return out;
}

const LINEUP_ROLE: Record<string, string> = {
  starting: "basis", bench: "bank", absent: "niet in de selectie", not_starting: "niet in de basis",
};

function lineupNote(notes: NonNullable<PlayerLine["lineup_notes"]>): string {
  const n = notes[0];
  if (!n) return "nog geen opstelling bekend";
  return `${n.kind === "confirmed" ? "bevestigd" : "voorspeld"}: ${LINEUP_ROLE[n.role] ?? n.role}`;
}

function status(p: PlayerLine): "red" | "amber" | null {
  const t = tags(p);
  if (t.some((x) => x.tone === "red")) return "red";
  return t.length ? "amber" : null;
}

function Token({ p, selected, onSelect, small = false, diff = false }: {
  p: PlayerLine; selected: boolean; onSelect: () => void; small?: boolean; diff?: boolean;
}) {
  const dot = status(p);
  return (
    <button className={`token${small ? " small" : ""}${diff ? " diff" : ""}`} aria-pressed={selected} onClick={onSelect}
            aria-label={`${p.name}, ${p.club ?? ""}, ${num(p.xp)} verwachte punten${p.captain ? ", kapitein" : ""}${diff ? ", anders dan het advies" : ""}`}>
      <span className="kit">
        <Shirt club={p.club} size={small ? 36 : 46} />
        {p.captain && <span className="cap on-kit" aria-hidden="true">C</span>}
        {dot && <span className={`flag ${dot}`} aria-hidden="true" />}
      </span>
      <span className="tag-name">{surname(p.name)}</span>
      <ShirtRows xp={p.xp} start={p.breakdown?.start_chance ?? p.p_start} fixtures={p.fixtures ?? []}
                 vsNormal={p.vs_normal} />
    </button>
  );
}

const PART_LABEL: Record<string, string> = {
  attack: "Goals en assists",
  clean_sheet: "De nul",
  conceded: "Tegengoals",
  result: "Winst",
  base: "Speeltijd, kaarten e.d.",
};
const ROLE_LABEL: Record<string, string> = { S: "basis", I: "invaller", "-": "niet gespeeld" };

function Percent({ v }: { v: number }) {
  return <>{Math.round(v * 100)}%</>;
}

/** Variant B (owner, 2026-09-25): the chances, what each outcome is worth, and how wide
 * the result can go; "Hoe is dit berekend?" opens the tables behind every number. */
function PlayerDetail({ p, reports = 0, captainFactor }: {
  p: PlayerLine; reports?: number; captainFactor: number;
}) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    // A block body: scrollIntoView returns a promise in newer browsers, and an effect
    // that returns one makes React call it as a cleanup when the detail closes.
    ref.current?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }, []);
  const b = p.breakdown;
  const f = (p.fixtures ?? [])[0];
  const head = (
    <div className="detail-head">
      <b>{p.name}{p.captain && <span className="cap" aria-label="kapitein">C</span>}</b>
      <span><span className="xp-label">Verwachte punten:</span> <span className="xp-big num">{num(p.xp)}</span></span>
    </div>
  );
  const sub = (
    <div className="muted" style={{ justifyContent: "flex-start", gap: 6 }}>
      {p.club} · {POSITION_LABEL[p.position] ?? p.position}
      {tags(p).map((t) => <span key={t.text} className={`tag ${t.tone}`}>{t.text}</span>)}
    </div>
  );
  if (!b) {
    return <div ref={ref} className="detail pitch-detail" aria-live="polite">{head}{sub}</div>;
  }
  const none = Math.max(0, 1 - b.start_chance - b.sub_chance);
  // The points if he starts in this match against his normal match.
  const vs = p.vs_normal ?? 0;
  const seg = (v: number) => ({ width: `${Math.max(v * 100, v > 0 ? 6 : 0)}%` });
  return (
    <div ref={ref} className="detail pitch-detail" aria-live="polite">
      {head}
      {sub}
      <div className="probbar" role="img"
           aria-label={`Start ${Math.round(b.start_chance * 100)}%, invaller ${Math.round(b.sub_chance * 100)}%, speelt niet ${Math.round(none * 100)}%`}>
        {b.start_chance > 0 && <span className="p-start" style={seg(b.start_chance)}>start <Percent v={b.start_chance} /></span>}
        {b.sub_chance > 0.02 && <span className="p-sub" style={seg(b.sub_chance)}><Percent v={b.sub_chance} /></span>}
        {none > 0.02 && <span className="p-none" style={seg(none)}><Percent v={none} /></span>}
      </div>
      {reports > 0 && (
        <a className="news-jump" href={`#news-${p.player_id}`}>{reportsLabel(reports)} in Opstellingsnieuws ↓</a>
      )}
      <div className="scen">
        <div>als hij start<b className="num">{num(b.pts_start)}</b></div>
        <div>als hij invalt<b className="num">{num(b.pts_sub)}</b></div>
        <div>speelt niet<b className="num">0</b></div>
      </div>
      <div className="spread">
        <span>Meestal tussen <b className="num">{num(b.range[0], 0)}</b> en <b className="num">{num(b.range[1], 0)}</b> punten</span>
        <span className="faint">8 van de 10 keer</span>
      </div>
      {f && (
        <div className="matchline">
          <span>{f.home ? "Thuis" : "Uit"} tegen {f.opponent}{f.kickoff_at && <small>{when(f.kickoff_at)}</small>}</span>
          <b className={matchBand(vs)}>{signedPct(vs)} t.o.v. normaal</b>
        </div>
      )}
      {p.captain && (
        <div className="matchline">
          <span>{captainFactor > 2 ? `Als superkapitein telt hij ×${captainFactor}` : "Als kapitein telt hij dubbel"}</span>
          <b className="up num">{num((p.xp ?? 0) * captainFactor)}</b>
        </div>
      )}
      <details className="howto">
        <summary>Hoe is dit berekend?</summary>
        <Calculation b={b} p={p} />
      </details>
    </div>
  );
}

function Calculation({ b, p }: { b: NonNullable<PlayerLine["breakdown"]>; p: PlayerLine }) {
  const k = b.price_prior.k;
  const adjusted = Math.abs(b.start_chance - b.base_start) > 0.005;
  return (
    <div className="calc">
      <h4>Kans op een basisplaats: <Percent v={b.start_chance} /></h4>
      <p className="faint">
        Zijn wedstrijden bij {p.club} dit seizoen, de laatste eerst. Elke eerdere wedstrijd telt
        ×{num(b.decay, 2)} van de volgende.
      </p>
      <table>
        <thead><tr><th>Wedstrijd</th><th>Rol</th><th className="r">Telt</th></tr></thead>
        <tbody>
          {b.matches.map((m, i) => (
            <tr key={i} className={m.role === "S" ? "" : "dim"}>
              <td>{new Date(m.kickoff_at).toLocaleDateString("nl-NL", { day: "numeric", month: "short" })} {m.home ? "thuis" : "uit"} {m.opponent}</td>
              <td>{ROLE_LABEL[m.role] ?? m.role}</td>
              <td className="r num">×{num(m.weight, 2)}</td>
            </tr>
          ))}
          <tr>
            <td>Vorig seizoen (telt half)</td>
            <td colSpan={2} className="r">
              {b.prior_season
                ? `${b.prior_season.matches} wedstrijden, gewicht ${num(b.prior_season.weight, 2)}`
                : "geen Eredivisie"}
            </td>
          </tr>
          <tr>
            <td>Schatting op prijs en positie</td>
            <td><Percent v={b.price_prior.start} /> basis</td>
            <td className="r num">×{num(k, 0)}</td>
          </tr>
        </tbody>
      </table>
      <p className="formula num">
        ({num(b.weighted.starts, 2)} basis + {num(k, 0)} × {num(b.price_prior.start, 2)}) ÷
        ({num(b.weighted.total, 2)} + {num(k, 0)}) = <b><Percent v={b.situation?.raw_start ?? b.base_start} /></b>
        {b.situation && <> → <b><Percent v={b.base_start} /></b> (situatie)</>}
        {adjusted && <> → <b><Percent v={b.start_chance} /></b> ({p.availability ? `${STATUS[p.availability as keyof typeof STATUS] ?? p.availability}, ` : ""}{lineupNote(p.lineup_notes ?? [])})</>}
      </p>
      {b.situation && (
        <p className="faint">
          Situatie: {[...b.situation.labels, "positie en prijs"].join(", ")}. Hoe zwaar die tellen
          is berekend op het seizoen 2024-25: zo vaak begonnen spelers in dezelfde situatie echt.
        </p>
      )}
      <p className="faint">Invallen gaat op dezelfde manier: <Percent v={b.sub_chance} />.</p>

      <PointsTable title="Punten per basisplaats" total={b.pts_start} block={b.per_start} k={b.rate_k} kind="basisplaatsen" />
      <PointsTable title="Punten per invalbeurt" total={b.pts_sub} block={b.per_sub} k={b.rate_k} kind="invalbeurten" short />

      <h4>Samen: {num(p.xp)} verwacht</h4>
      {/* The model's own total, not recomputed here from the rounded numbers above (they
          printed a different last digit for about one player in six). One match a round:
          Scorito has no double rounds (owner, 2026-11-21). */}
      <p className="formula num">
        <Percent v={b.start_chance} /> × {num(b.pts_start)} + <Percent v={b.sub_chance} /> × {num(b.pts_sub)} ={" "}
        <b>{num(p.xp)}</b>
      </p>
    </div>
  );
}

function PointsTable({ title, total, block, k, kind, short = false }: {
  title: string; total: number; k: number; kind: string; short?: boolean;
  block: NonNullable<PlayerLine["breakdown"]>["per_start"];
}) {
  return (
    <>
      <h4>{title}: {num(total)}</h4>
      {short ? (
        <p className="faint">Op dezelfde manier, over {num(block.n, block.n % 1 ? 1 : 0)} {kind}.</p>
      ) : (
        <p className="faint">
          Zijn eigen gemiddelde over {num(block.n, block.n % 1 ? 1 : 0)} {kind} (vorig seizoen telt
          half), gemengd met een schatting op prijs en positie die telt als {num(k, 0)} {kind}. Dan
          × de wedstrijdfactor: deze wedstrijd tegenover zijn gemiddelde wedstrijd.
        </p>
      )}
      <table>
        <thead><tr><th>Soort</th><th className="r">Eigen</th><th className="r">Schatting</th><th className="r">Samen</th><th className="r">×</th><th className="r">Nu</th></tr></thead>
        <tbody>
          {block.parts.map((r) => (
            <tr key={r.part}>
              <td>{PART_LABEL[r.part] ?? r.part}</td>
              <td className="r num">{r.own === null ? "–" : num(r.own)}</td>
              <td className="r num">{num(r.prior)}</td>
              <td className="r num">{num(r.blended)}</td>
              <td className="r num">{r.part === "base" ? "" : num(r.factor, 2)}</td>
              <td className="r num"><b>{num(r.value)}</b></td>
            </tr>
          ))}
          <tr className="total"><td colSpan={5}>Totaal</td><td className="r num"><b>{num(total)}</b></td></tr>
        </tbody>
      </table>
    </>
  );
}

const LINES = ["FWD", "MID", "DEF", "GK"] as const;

/** The advice on a pitch: the XI in formation (forwards at the top), the bench and the
 * tribune below. Tap a player for the why. */
/** The advice on the pitch, and what you fielded in Scorito (A2 with the C1 editor, owner
 * 2026-10-26): a bar under the dugout asks whether it stands like this in Scorito; once
 * entered, a switch shows your own lineup on the same pitch (amber: not as advised), and
 * "Anders…" or "Wijzigen" turns the pitch into the editor, in place. */
export function YourLineup({ week, selected, onPick }: {
  week: Week; selected: number | null; onPick: (id: number) => void;
}) {
  const rec = week.recommendation!;
  const sel = week.selection;
  const entered = !!sel?.roles_known;
  const [view, setView] = useState<"advice" | "mine">("advice");
  const [editing, setEditing] = useState(false);
  const used = useAdviceUsed();
  const lineup = useLineup(editing ? week.round : null);
  const round = week.round!;

  if (editing) {
    return (
      <section>
        <div className="pitch-head">
          <h3 className="section-title" style={{ margin: 0 }}>Jouw opstelling ronde {round}</h3>
        </div>
        {lineup.data ? (
          <LineupEditor key={lineup.data.updated_at ?? "new"} data={lineup.data} inTabs
                        onDone={() => { setEditing(false); setView("mine"); }} onCancel={() => setEditing(false)} />
        ) : lineup.isError ? (
          <p className="notice error" role="alert">{lineup.error.message}</p>
        ) : (
          <div className="skeleton" style={{ height: 320 }} aria-busy="true" />
        )}
      </section>
    );
  }

  const mine = entered && view === "mine";
  const roles = new Map((sel?.players ?? []).map((p) => [p.player_id, p]));
  const players: PlayerLine[] = mine
    ? rec.players.map((p) => ({ ...p, role: roles.get(p.player_id)?.role ?? "tribune",
                                captain: !!roles.get(p.player_id)?.captain }))  // fmt: skip
    : rec.players;
  const diff = mine ? new Set(sel?.differences?.players.map((p) => p.player_id)) : undefined;
  const lines = sel?.differences ? describe(sel.differences) : [];
  const n = lines.length;
  const head = entered && (
    <div className="lu-switch">
      <div className="seg" role="group" aria-label="Welke opstelling">
        <button aria-pressed={!mine} onClick={() => setView("advice")}>Advies</button>
        <button aria-pressed={mine} onClick={() => setView("mine")}>Mijn opstelling</button>
      </div>
      <button className="lu-link" onClick={() => setEditing(true)}>Wijzigen</button>
    </div>
  );
  const adviceUsed = () => used.mutate(round, { onSuccess: () => setView("advice") });
  // This round on expected points (owner, 2026-11-01, a friend's request): the totals
  // and the table "Vorige ronde" shows, rounded to whole points.
  const cmp = sel?.differences;
  const exp = cmp?.expected;
  const gap = exp ? Math.round(exp.mine) - Math.round(exp.advice) : null;
  let bar: ReactNode;
  if (mine && cmp && exp && gap !== null && !cmp.same) {
    const strong = (v: number) => <b style={{ color: "var(--fg)" }}>{num(Math.round(v), 0)}</b>;
    bar = (
      <>
        <p className="muted" style={{ margin: "8px 0 0" }}>
          Verwacht: jij {strong(exp.mine)}, het advies {strong(exp.advice)} · <Delta v={gap} />
        </p>
        <DiffTable cmp={cmp} delta={gap} expected
                   prediction={cmp.prediction ? { mine: cmp.prediction.expected ?? null, advice: cmp.prediction.advice_expected ?? null } : undefined} />
      </>
    );
  } else if (mine) {
    bar = n > 0 && (
      <ul className="lu-diffs">
        {lines.map((l) => (
          <li key={l.label + l.mine}>{l.label}: <b>{l.mine}</b>{l.advice && ` i.p.v. ${l.advice}`}</li>
        ))}
      </ul>
    );
  } else if (!entered) {
    bar = (
      <div className="confirm-bar">
        <span>Staat dit zo in Scorito?</span>
        <button className="btn compact" disabled={used.isPending} onClick={adviceUsed}>Ja, opgesteld</button>
        <button className="btn secondary compact" onClick={() => setEditing(true)}>Anders…</button>
      </div>
    );
  } else if (sel?.advice_changed) {
    bar = (
      <div className="confirm-bar">
        <span>Het advies is gewijzigd nadat je je opstelling invulde.</span>
        <button className="btn compact" disabled={used.isPending} onClick={adviceUsed}>Nieuw advies gebruiken</button>
        <button className="btn secondary compact" onClick={() => setEditing(true)}>Wijzigen</button>
      </div>
    );
  } else {
    const how = sel?.source === "sync" ? "Gesynct uit Scorito" : "Zo opgesteld in Scorito";
    bar = (
      <div className="confirm-bar">
        <span>
          {sel?.matches_recommendation ? `✓ ${how}` : `Je stelde anders op: ${n} ${n === 1 ? "verschil" : "verschillen"}`}
          {!sel?.matches_recommendation && gap !== null && ` · ${gap > 0 ? "+" : gap < 0 ? "−" : "±"}${num(Math.abs(gap), 0)} verwacht`}
          {sel?.updated_at && <span className="when"> · {stamp(sel.updated_at)}</span>}
          {!sel?.matches_recommendation && (
            <> · <button className="lu-link on-dark" onClick={() => setView("mine")}>Bekijk</button></>
          )}
        </span>
      </div>
    );
  }
  return (
    <Advice players={players} round={week.round} captainFactor={rec.captain_factor ?? week.captain_factor ?? 2}
            selected={selected} onPick={onPick}
            reports={week.news?.counts} title={mine ? "Mijn opstelling" : undefined} diff={diff} head={head}>
      {mine && n > 0 && <p className="faint" style={{ margin: "8px 0 0" }}>Amber: anders dan het advies.</p>}
      {bar}
      {used.isError && <p className="notice error" role="alert">{used.error.message}</p>}
    </Advice>
  );
}

function Advice({ players, round, captainFactor, selected, onPick: pick, reports, title, diff, head, children }: {
  players: PlayerLine[]; round: number | null; captainFactor: number; selected: number | null;
  onPick: (id: number) => void;
  reports?: Record<string, number>; title?: string; diff?: Set<number>; head?: ReactNode;
  children?: ReactNode;
}) {
  const xi = players.filter((p) => p.role === "xi");
  const bench = players.filter((p) => p.role === "bench");
  const tribune = players.filter((p) => p.role === "tribune");
  const byLine = (pos: string) =>
    xi.filter((p) => p.position === pos).sort((a, b) => (b.xp ?? 0) - (a.xp ?? 0));
  const formation = ["DEF", "MID", "FWD"].map((pos) => byLine(pos).length).join("-");
  const chosen = players.find((p) => p.player_id === selected);
  return (
    <section>
      <div className="pitch-head">
        <h3 className="section-title" style={{ margin: 0 }}>{title ?? "Advies opstelling"}{round !== null && ` ronde ${round}`}</h3>
        <span className="faint">Formatie {formation}</span>
      </div>
      <ShirtLegend />
      {head}
      <div className="pitch">
        {LINES.map((pos) => (
          <div key={pos} className="pitch-line">
            {byLine(pos).map((p) => (
              <Token key={p.player_id} p={p} selected={selected === p.player_id} onSelect={() => pick(p.player_id)}
                     diff={diff?.has(p.player_id)} />
            ))}
          </div>
        ))}
      </div>
      {chosen && <PlayerDetail key={chosen.player_id} p={chosen} reports={reports?.[chosen.player_id]}
                               captainFactor={captainFactor} />}
      <div className="dugout">
        <div className="dugout-title">Bank <span>telt 50%</span></div>
        <div className="pitch-line">
          {bench.map((p) => (
            <Token key={p.player_id} p={p} small selected={selected === p.player_id} onSelect={() => pick(p.player_id)}
                   diff={diff?.has(p.player_id)} />
          ))}
        </div>
        <div className="dugout-title">Tribune</div>
        <div className="pitch-line">
          {tribune.map((p) => (
            <Token key={p.player_id} p={p} small selected={selected === p.player_id} onSelect={() => pick(p.player_id)}
                   diff={diff?.has(p.player_id)} />
          ))}
        </div>
      </div>
      {children}
    </section>
  );
}

export function CaptainAndPrediction({ week, selected, onPick }: {
  week: Week; selected: number | null; onPick: (id: number) => void;
}) {
  const rec = week.recommendation!;
  const captain = rec.players.find((p) => p.captain);
  const pred = rec.prediction;
  const factor = rec.captain_factor ?? week.captain_factor;
  // A super-captain round (the captain counts more than double) gets a marked panel.
  const isSuper = factor !== null && factor !== undefined && factor > 2;
  return (
    <section>
      <h3 className="section-title">{isSuper ? "Superkapitein en voorspelling" : "Kapitein en voorspelling"}</h3>
      <div className={isSuper ? "panel super" : "panel"}>
        {isSuper && (
          <p className="super-note">
            <b>Superkapitein-weekend</b> · je kapitein telt deze ronde ×{factor} in plaats van ×2
          </p>
        )}
        <div className="split">
          <div className="big">
            {captain ? (
              <button className="name-btn" aria-expanded={selected === captain.player_id}
                      onClick={() => onPick(captain.player_id)}>
                {captain.name}
              </button>
            ) : "–"}
            <span className="muted" style={{ display: "block", fontSize: 13, fontWeight: 400 }}>{isSuper ? "superkapitein" : "kapitein"} ×{factor}</span>
          </div>
          <div className="muted">Totaal verwacht: <b className="num" style={{ color: "var(--fg)", fontSize: 18 }}>{num(rec.expected_points)}</b></div>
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

type Transfer = NonNullable<NonNullable<Week["recommendation"]>["transfer"]>;
type SwapPlayer = Transfer["options"][number]["swaps"][number]["out"];

function SwapName({ p }: { p: SwapPlayer }) {
  return (
    <span>
      <b>{p.name}</b>
      {p.club && <span className="club-label">{p.club}</span>}
    </span>
  );
}

/** What the model assumes about each unavailable player, said once: at his first
 * appearance across the options. */
function notesOnce(options: Transfer["options"]): string[][] {
  const seen = new Set<number>();
  return options.map((o) =>
    o.swaps.flatMap((s) =>
      [s.out, s.in].flatMap((p) => {
        const note = assumption(p.availability);
        if (!note || seen.has(p.player_id)) return [];
        seen.add(p.player_id);
        return [`${surname(p.name)} · ${note}`];
      }),
    ),
  );
}

function rounds(o: Transfer["options"][number]): string {
  const rs = [...new Set(o.swaps.map((s) => s.round))].sort((a, b) => a - b);
  return `ronde ${rs.join(" en ")}`;
}

/** How many golden subs the user used this half: saved on the team, and the advice
 * re-solves for the ones left (each unused one keeps its bonus). */
function SubsUsed({ t }: { t: Transfer }) {
  const qc = useQueryClient();
  const set = useMutation({
    mutationFn: async (used: number) =>
      unwrap(await api.PUT("/api/team/golden-subs", { body: { used } })),
    onSuccess: (week) => qc.setQueryData(["week"], week),
  });
  const used = t.subs_used_known ? t.count - t.subs_left : null;
  return (
    <div className="sub">
      <div className="chips" role="group" aria-label="Gouden wissels al gebruikt" style={{ margin: 0, alignItems: "center" }}>
        <span>Al gebruikt</span>
        {Array.from({ length: t.count + 1 }, (_, n) => (
          <button key={n} className="chip" aria-pressed={used === n} disabled={set.isPending}
                  onClick={() => set.mutate(n)}>
            {n === 0 ? "geen" : n}
          </button>
        ))}
      </div>
      <small className="faint" style={{ display: "block", marginTop: 6 }}>
        {used === null && `Nog niet doorgegeven: uitgaande van ${t.count} ongebruikte. `}
        {t.subs_left > 0 && `Ongebruikt houden levert ${t.subs_left * t.bonus} bonuspunten op.`}
      </small>
      {set.error && <p className="notice error" role="alert">{set.error.message}</p>}
    </div>
  );
}

export function GoldenSubs({ week }: { week: Week }) {
  const t = week.recommendation!.transfer!;
  const notes = notesOnce(t.options);
  return (
    <section>
      <h3 className="section-title">Gouden wissels · nog {t.subs_left}</h3>
      <div className="panel">
        {t.subs_left === 0 ? (
          <span className="muted">Je hebt geen gouden wissels meer deze seizoenshelft.</span>
        ) : t.recomputing ? (
          <Recomputing what={t.subs_left === 1 ? "je laatste wissel" : `je ${t.subs_left} wissels`} />
        ) : t.options.length === 0 ? (
          <span>
            <b>Houden</b>
            <span className="muted">: geen wissel levert meer op dan de bonus van {t.bonus} punten per ongebruikte wissel.</span>
          </span>
        ) : (
          <>
            {t.options.map((o, i) => (
              <div key={i} className="swap-option">
                <div className="split">
                  <span className={i === 0 ? undefined : "muted"}>
                    {i === 0 ? "Beste optie" : `Optie ${i + 1}`} <span className="faint">· {rounds(o)}</span>
                  </span>
                  <span className="num">
                    <b>+{num(o.gain_points, 0)}</b> <span className="faint">punten</span>
                  </span>
                </div>
                {o.swaps.map((s, j) => (
                  <div key={j} className="swap">
                    <SwapName p={s.out} />
                    <span className="muted">→</span>
                    <SwapName p={s.in} />
                  </div>
                ))}
                {notes[i].map((n) => (
                  <small key={n} className="swap-note">{n}</small>
                ))}
                {week.round !== null && o.swaps.every((s) => s.round === week.round) && (
                  <Link className="gs-load" to={planLink(o.swaps.map((s) => s.out.player_id), o.swaps.map((s) => s.in.player_id))}>
                    Doorrekenen
                  </Link>
                )}
              </div>
            ))}
            <div className="sub">
              Punten boven het houden van de bonus ({t.bonus} per ongebruikte wissel), tot het einde van de seizoenshelft.
              {t.options.some((o) => !o.exact) && " (Benadering: een berekening liep tegen zijn tijdslimiet.)"}
            </div>
          </>
        )}
        {t.subs_left > 0 && !t.recomputing && (
          <p style={{ margin: "8px 0 0" }}>
            <Link to="/gouden-wissels">Zelf een wissel doorrekenen</Link>
          </p>
        )}
        <SubsUsed t={t} />
      </div>
    </section>
  );
}

/** The round just played (B2, owner 2026-10-26): your points next to the advice's and,
 * when you fielded something else, only the players where the difference was. Nothing
 * entered: the advice's score and "Wat stelde jij op?". */
export function LastRound({ week }: { week: Week }) {
  const used = useAdviceUsed();
  const last = week.last_round;
  if (!last || last.recommended_points === null) return null;
  const done = last.done;
  // The prediction counts on the score so far while its match is on.
  const predictionPoints = last.advice ? (last.advice.prediction_points ?? null) : last.recommended_prediction_points;
  const total = last.recommended_points + (predictionPoints ?? 0);
  const minePrediction = last.prediction_points_live ?? last.prediction_points ?? null;
  const mine = last.entered && last.points_actual !== null ? last.points_actual + (minePrediction ?? 0) : null;
  const pending = !done && " (nog niet alle wedstrijden gespeeld)";
  const strong = (v: number) => <b style={{ color: "var(--fg)" }}>{num(v, v % 1 ? 1 : 0)}</b>;
  const cmp = last.differences;
  return (
    <section>
      <h3 className="section-title">{done ? "Vorige ronde" : "Huidige ronde"}</h3>
      {mine === null ? (
        <>
          <p className="muted" style={{ margin: 0 }}>
            Ronde {last.round}: het advies scoorde {strong(total)} punten{pending}
          </p>
          <p className="lu-q" style={{ margin: "8px 0" }}>Wat stelde jij op?</p>
          <div className="btn-row">
            <button className="btn compact" disabled={used.isPending} onClick={() => used.mutate(last.round)}>
              Advies gebruikt
            </button>
            <Link className="btn secondary compact" to={`/opstelling/${last.round}`}>Invullen</Link>
          </div>
          {used.isError && <p className="notice error" role="alert">{used.error.message}</p>}
        </>
      ) : cmp?.same ? (
        <p className="muted" style={{ margin: 0 }}>
          Ronde {last.round}: je gebruikte het advies · {strong(mine)} punten{pending}
        </p>
      ) : (
        <>
          <p className="muted" style={{ margin: 0 }}>
            Ronde {last.round}: jij scoorde {strong(mine)}, het advies {strong(total)} · <Delta v={mine - total} />{pending}
          </p>
          {cmp && (
            <DiffTable cmp={cmp} delta={mine - total} prediction={{ mine: minePrediction, advice: predictionPoints }} />
          )}
        </>
      )}
      {last.advice && (
        <PastAdviceList advice={last.advice} total={total} />
      )}
      <p className="lu-links">
        <Link to="/rondes">Alle rondes →</Link>
        {mine !== null && <Link to={`/opstelling/${last.round}`}>Wijzigen</Link>}
      </p>
    </section>
  );
}

type PastAdvice = NonNullable<NonNullable<Week["last_round"]>["advice"]>;

const points = (v: number | null) => (v === null ? "–" : num(v, v % 1 ? 1 : 0));

/** The advice that round, folded, as one table: each player with what he counted (the
 * captain's multiplied, the bench's halved), the prediction, and the total. */
function PastAdviceList({ advice, total }: {
  advice: PastAdvice; total: number;
}) {
  const row = (p: PastAdvice["players"][number]) => (
    <tr key={p.player_id}>
      <td>
        {p.name}
        {p.club && <span className="club-label">{p.club}</span>}
        {p.captain && <span className="cap" aria-label="kapitein">C</span>}
      </td>
      <td className="r num">{points(p.points)}</td>
    </tr>
  );
  const pred = advice.prediction;
  const predPoints = advice.prediction_points ?? null;
  const pending = advice.players.some((p) => p.points === null) || (!!pred && predPoints === null);
  return (
    <details className="howto">
      <summary>Bekijk het advies</summary>
      <div className="calc">
        <table>
          <tbody>
            {advice.players.filter((p) => p.role === "xi").map(row)}
            <tr className="group"><th colSpan={2}>Bank <span className="faint">telt 50%</span></th></tr>
            {advice.players.filter((p) => p.role === "bench").map(row)}
            {pred && (
              <>
                <tr className="group"><th colSpan={2}>Voorspelling</th></tr>
                <tr>
                  <td>
                    {pred.home_club}–{pred.away_club} <b>{pred.home}-{pred.away}</b>
                    {advice.score && (
                      <span className="faint">
                        {" "}· {advice.live ? "nu" : "uitslag"} {advice.score[0]}-{advice.score[1]}
                      </span>
                    )}
                  </td>
                  <td className="r num">{points(predPoints)}</td>
                </tr>
              </>
            )}
            <tr className="total"><td>Totaal</td><td className="r num"><b>{points(total)}</b></td></tr>
          </tbody>
        </table>
        {pending && <p className="faint" style={{ marginTop: 6 }}>– wedstrijd moet nog gespeeld worden</p>}
      </div>
    </details>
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
