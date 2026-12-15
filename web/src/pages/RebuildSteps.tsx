import { useEffect, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";

import type { Week } from "../api/client";
import { useWeek } from "../api/hooks";
import type { Rebuild } from "../api/rebuild";
import { mln, STALE_MESSAGE, useAdopt, useSwap, useSwapOptions, useTick } from "../api/rebuild";
import { num, POSITION_LABEL, when } from "../format";
import { adviceFor, FreeRoundLineup } from "./Week";
import { ONE } from "./WeekRebuild";

/** "Stap voor stap" (W25, R9): the same two steps as Deze week. 1 · Spelers: the changes to
 * make in Scorito, cheapest first so the money stays enough (in the half's first free
 * round, the 18 to buy by position, W22), each with a tick that is kept, also on another
 * phone. 2 · Opstelling: the weekly lineup for the adopted 18. */
export function RebuildSteps() {
  const [computing, setComputing] = useState(false);
  const week = useWeek(computing);
  const data = week.data;
  const rb = data?.rebuild;
  const waiting = !!rb?.adopted && !!data && !adviceFor(data, rb.adopted.squad);
  useEffect(() => setComputing(waiting), [waiting]);
  const back = <p><Link to="/">‹ Deze week</Link></p>;
  if (week.isPending) return <div className="skeleton" style={{ height: 180 }} aria-busy="true" />;
  if (week.isError || !data) {
    return (
      <>
        {back}
        <p className="notice error" role="alert">Kon de wissels niet laden. Probeer het zo opnieuw.</p>
      </>
    );
  }
  if (!rb || rb.state !== "ready" || !rb.checklist) {
    return (
      <>
        {back}
        <p className="muted">Er zijn nu geen vrije wissels.</p>
      </>
    );
  }
  return <Steps week={data} rb={rb} />;
}

function StepBar({ step, rb }: { step: 1 | 2; rb: Rebuild }) {
  return (
    <>
      <p><Link to="/">‹ Deze week</Link></p>
      <h1 style={{ marginBottom: 2 }}>Stap voor stap</h1>
      <p className="deadline">Speelronde {rb.round}{rb.deadline_at && <> · deadline <b>{when(rb.deadline_at)}</b></>}</p>
      <nav className="rb-stepbar" aria-label="Stappen">
        <Link to="/wissels" aria-current={step === 1 ? "step" : undefined} className={step === 1 ? "on" : "done"}>
          1 · Spelers
        </Link>
        {rb.adopted ? (
          <Link to="/wissels?stap=2" aria-current={step === 2 ? "step" : undefined} className={step === 2 ? "on" : undefined}>
            2 · Opstelling
          </Link>
        ) : (
          <span aria-disabled="true">2 · Opstelling</span>
        )}
      </nav>
    </>
  );
}

function Steps({ week, rb }: { week: Week; rb: Rebuild }) {
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const step = params.get("stap") === "2" && rb.adopted ? 2 : 1;
  const [selected, setSelected] = useState<number | null>(null);
  const pick = (id: number) => setSelected((s) => (s === id ? null : id));
  if (step === 2) {
    return (
      <>
        <StepBar step={2} rb={rb} />
        <p className="muted" style={{ marginTop: 8 }}>Zet je 18 zo neer in Scorito: formatie, basis, bank en kapitein.</p>
        {rb.lineup_cleared && (
          <p className="rb-banner amber">Je opstelling voor ronde {rb.round} is gewist: je team is veranderd.</p>
        )}
        <FreeRoundLineup week={week} selected={selected} onPick={pick} />
        <div className="rb-actions">
          <button className="btn" onClick={() => navigate("/")}>Klaar</button>
        </div>
      </>
    );
  }
  return (
    <>
      <StepBar step={1} rb={rb} />
      <Players rb={rb} />
    </>
  );
}

const POS_ORDER = ["GK", "DEF", "MID", "FWD"];
const order = (pos: string) => POS_ORDER.indexOf(pos);

function Players({ rb }: { rb: Rebuild }) {
  const tick = useTick();
  const adopt = useAdopt();
  const navigate = useNavigate();
  const list = rb.checklist!;
  const emptied = !!rb.base?.emptied;
  const now = list.money_start;
  const adoptedSame = !!rb.adopted && !rb.banner;
  const stale = tick.stale || adopt.stale;
  const error = tick.error ?? adopt.error;
  const steps = emptied
    ? [...list.steps].sort((a, b) => order(a.in.position) - order(b.in.position) || (b.in.price ?? 0) - (a.in.price ?? 0))
    : list.steps;
  const next = () => {
    if (adoptedSame) navigate("/wissels?stap=2");
    else adopt.mutate(
      { revision: rb.revision, squad: rb.banner?.squad ?? rb.players.map((p) => p.player_id) },
      { onSuccess: () => navigate("/wissels?stap=2") },
    );
  };
  return (
    <>
      <h2 className="section-title" aria-live="polite">
        {emptied ? "Kopen" : "Wissels"} in Scorito · {list.done} van {list.total} {emptied ? "gekocht" : "gedaan"}
      </h2>
      <div className="rb-progress" role="progressbar" aria-label="Wissels gedaan" aria-valuemin={0}
           aria-valuemax={list.total} aria-valuenow={list.done}>
        <i style={{ width: `${list.total ? (list.done / list.total) * 100 : 0}%` }} />
      </div>
      <p className="faint" style={{ marginTop: 6 }}>
        Nu over in Scorito: <b style={{ color: "var(--fg)" }}>{mln(now)}</b>.{" "}
        {emptied ? "De volgorde maakt niet uit: alles samen past." : "In deze volgorde blijft je budget steeds genoeg."}
      </p>
      {now < 0 && (
        <p className="rb-banner amber" role="alert">
          Je budget staat nu op {mln(now)}: Scorito laat dat niet toe. Doe eerst een wissel die geld oplevert.
        </p>
      )}
      <ul className="rb-check">
        {steps.map((s, i) => {
          const label = s.out ? `${s.out.name} eruit, ${s.in.name} erin` : `${s.in.name} kopen`;
          const amber = !emptied && !s.done && !s.fits_now;
          return (
            <li key={`${s.out?.player_id ?? "koop"}-${s.in.player_id}`} className={s.done ? "done" : amber ? "amber" : undefined}>
              <button className="rb-box" role="checkbox" aria-checked={s.done} aria-label={label}
                      disabled={tick.isPending}
                      onClick={() => tick.mutate({ out: s.out?.player_id ?? null, in: s.in.player_id, done: !s.done,
                                                   revision: rb.revision })}>
                {s.done ? "✓" : emptied ? "" : i + 1}
              </button>
              <span className="rb-txt">
                {ONE[s.in.position]}: {s.out ? <><s>{s.out.name}</s> → </> : emptied ? "" : "koop "}<b>{s.in.name}</b>
                <small>
                  {emptied
                    ? `${s.in.club} · ${mln(s.net)}`
                    : <>{s.out ? `${s.out.club} eruit · ` : ""}{s.in.club} erin · {s.net >= 0 ? "kost" : "levert op"} {mln(Math.abs(s.net))}</>}
                  {s.done && (emptied ? " · gekocht" : " · gedaan")}
                  {amber && " · past nu niet: doe eerst een wissel die geld oplevert"}
                </small>
              </span>
              {!emptied && !s.done && s.money_after !== null && <span className="rb-money">Over: {mln(s.money_after)}</span>}
            </li>
          );
        })}
      </ul>
      {rb.adopted && (
        <p className="faint">Iets anders gekocht? <Link to="/wissels/wijzigen">Wijzigen</Link></p>
      )}
      {stale && <p className="notice warn" role="status">{STALE_MESSAGE}</p>}
      {error && !stale && <p className="notice error" role="alert">{error.message}</p>}
      <div className="rb-actions">
        <button className="btn" disabled={adopt.isPending || rb.broken.length > 0} onClick={next}>
          {adoptedSame ? "Volgende: opstelling ›" : "Alles overnemen en verder ›"}
        </button>
      </div>
      <p className="faint rb-note">Je vinkjes blijven bewaard, ook op een andere telefoon.</p>
    </>
  );
}

/** Je 18 wijzigen (W26): Eruit, then Erin, for when you bought someone else in Scorito. */
export function RebuildSwap() {
  const week = useWeek(false);
  const rb = week.data?.rebuild;
  const navigate = useNavigate();
  const [out, setOut] = useState<number | null>(null);
  const [inn, setInn] = useState<number | null>(null);
  const options = useSwapOptions(out, rb?.revision ?? 0);
  const swap = useSwap();
  const back = <p><Link to="/">‹ Deze week</Link></p>;
  if (week.isPending) return <div className="skeleton" style={{ height: 180 }} aria-busy="true" />;
  if (!rb?.adopted) {
    return (
      <>
        {back}
        <p className="muted">Neem eerst je 18 over; daarna kun je hier een speler wisselen.</p>
      </>
    );
  }
  const players = rb.players;
  const leaving = players.find((p) => p.player_id === out);
  const left = rb.budget - players.reduce((t, p) => t + p.price, 0) + (leaving?.price ?? 0);
  const reset = () => { setOut(null); setInn(null); };
  return (
    <>
      {back}
      <h1 style={{ marginBottom: 2 }}>Je 18 wijzigen</h1>
      <p className="deadline">Speelronde {rb.round} · zoals je ze in Scorito hebt</p>
      {leaving ? (
        <>
          <div className="rb-outrow">
            <span>Eruit: <b>{leaving.name}</b> ({leaving.club}, {mln(leaving.price)})</span>
            <button className="linklike" onClick={reset}>ongedaan</button>
          </div>
          <h2 className="section-title">Erin · {(ONE[leaving.position] ?? "").toLowerCase()}, tot {mln(left)}</h2>
          {options.isPending ? (
            <p className="faint">Even zoeken…</p>
          ) : options.isError ? (
            <p className="notice error" role="alert">{options.error.message}</p>
          ) : (
            <ul className="rb-erin">
              {options.data?.map((o) => (
                <li key={o.player_id}>
                  <button disabled={!o.fits} aria-pressed={inn === o.player_id} onClick={() => setInn(o.player_id)}>
                    <span>
                      <b>{o.name}</b> <span className="faint">{o.club}</span>{inn === o.player_id && " ✓"}
                      {o.why_not && <small>{o.why_not}</small>}
                    </span>
                    <span className="faint">{o.price ? mln(o.price) : ""} · xP {num(o.xp)}</span>
                  </button>
                </li>
              ))}
            </ul>
          )}
          {swap.stale && <p className="notice warn" role="status">{STALE_MESSAGE}</p>}
          {swap.error && !swap.stale && <p className="notice error" role="alert">{swap.error.message}</p>}
          <div className="rb-actions">
            <button className="btn" disabled={inn === null || swap.isPending}
                    onClick={() => swap.mutate({ out: out!, in: inn!, revision: rb.revision }, { onSuccess: () => navigate("/") })}>
              Opslaan
            </button>
            <button className="btn secondary" onClick={reset}>Annuleren</button>
          </div>
        </>
      ) : (
        <>
          <p className="muted" style={{ marginTop: 10 }}>Tik wie <b>eruit</b> ging; daarna kies je wie <b>erin</b> kwam.</p>
          {POS_ORDER.map((pos) => (
            <div key={pos}>
              <div className="rb-pos">{POSITION_LABEL[pos]}</div>
              <ul className="rb-erin">
                {players.filter((p) => p.position === pos).map((p) => (
                  <li key={p.player_id}>
                    <button onClick={() => setOut(p.player_id)}>
                      <span><b>{p.name}</b> <span className="faint">{p.club}</span></span>
                      <span className="faint">{mln(p.price)}</span>
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </>
      )}
    </>
  );
}
