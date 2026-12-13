import { Link } from "react-router-dom";

import { useWeek } from "../api/hooks";
import type { Rebuild } from "../api/rebuild";
import { mln, STALE_MESSAGE, useAdopt, useRebuild, useStep, useTick } from "../api/rebuild";
import { when } from "../format";
import { ONE } from "./WeekRebuild";

/** "Per wissel" (W10, W16, R9): the changes to make in Scorito, cheapest first so the
 * money stays enough, each with a tick that is kept (also on another phone). Done rows
 * stay; ticks in any order are fine, and a row that doesn't fit right now turns amber. */
export function RebuildSteps() {
  const rebuild = useRebuild();
  const week = useWeek(false);
  const rb = rebuild.data;
  if (rebuild.isPending) return <div className="skeleton" style={{ height: 180 }} aria-busy="true" />;
  if (rebuild.isError || !rb) {
    return (
      <>
        <p><Link to="/">‹ Deze week</Link></p>
        <p className="notice error" role="alert">
          {rebuild.error?.message ?? "Kon de wissels niet laden. Probeer het zo opnieuw."}
        </p>
      </>
    );
  }
  return <Steps rb={rb} captain={week.data?.recommendation?.prediction ?? null} />;
}

type Prediction = { home_club: string; away_club: string; home: number; away: number } | null;

function Steps({ rb, captain: prediction }: { rb: Rebuild; captain: Prediction }) {
  const tick = useTick();
  const step = useStep();
  const adopt = useAdopt();
  const list = rb.checklist;
  const back = <p><Link to="/">‹ Deze week</Link></p>;
  if (rb.state !== "ready" || !list) {
    return (
      <>
        {back}
        <p className="muted">Er zijn nog geen wissels voor ronde {rb.round}.</p>
      </>
    );
  }
  const now = list.money_start;
  const captain = rb.players.find((p) => p.captain);
  const adoptedSame = !!rb.adopted && !rb.banner;
  const extra: [("lineup" | "captain" | "prediction"), string, string][] = [
    ["lineup", "Opstelling: 11 basis, 4 bank, 3 vulling", "zoals op het veld bij Deze week"],
    ["captain", `Kapitein ${captain?.name ?? "–"}`, "tot zijn aftrap te wijzigen"],
    ...(prediction
      ? [["prediction", `Voorspelling ${prediction.home_club}–${prediction.away_club} ${prediction.home}-${prediction.away}`, ""] as
          ["prediction", string, string]]
      : []),
  ];
  const stale = tick.stale || step.stale || adopt.stale;
  const error = tick.error ?? step.error ?? adopt.error;
  return (
    <>
      {back}
      <h1 style={{ marginBottom: 2 }}>Per wissel</h1>
      <p className="deadline">Speelronde {rb.round}{rb.deadline_at && <> · deadline <b>{when(rb.deadline_at)}</b></>}</p>
      <h2 className="section-title" aria-live="polite">
        Wissels in Scorito · {list.done} van {list.total} gedaan
      </h2>
      <div className="rb-progress" role="progressbar" aria-label="Wissels gedaan" aria-valuemin={0}
           aria-valuemax={list.total} aria-valuenow={list.done}>
        <i style={{ width: `${list.total ? (list.done / list.total) * 100 : 0}%` }} />
      </div>
      <p className="faint" style={{ marginTop: 6 }}>
        Nu over in Scorito: <b style={{ color: "var(--fg)" }}>{mln(now)}</b>. In deze volgorde blijft je budget steeds genoeg.
      </p>
      {now < 0 && (
        <p className="rb-banner amber" role="alert">
          Je budget staat nu op {mln(now)}: Scorito laat dat niet toe. Doe eerst een wissel die geld oplevert.
        </p>
      )}
      <ul className="rb-check">
        {list.steps.map((s, i) => {
          const label = s.out ? `${s.out.name} eruit, ${s.in.name} erin` : `${s.in.name} kopen`;
          const amber = !s.done && !s.fits_now;
          return (
            <li key={`${s.out?.player_id ?? "koop"}-${s.in.player_id}`} className={s.done ? "done" : amber ? "amber" : undefined}>
              <button className="rb-box" role="checkbox" aria-checked={s.done} aria-label={label}
                      disabled={tick.isPending}
                      onClick={() => tick.mutate({ out: s.out?.player_id ?? null, in: s.in.player_id, done: !s.done,
                                                   revision: rb.revision })}>
                {s.done ? "✓" : i + 1}
              </button>
              <span className="rb-txt">
                {ONE[s.in.position]}: {s.out ? <><s>{s.out.name}</s> → </> : "koop "}<b>{s.in.name}</b>
                <small>
                  {s.out ? `${s.out.club} eruit · ` : ""}{s.in.club} erin ·{" "}
                  {s.net >= 0 ? "kost" : "levert op"} {mln(Math.abs(s.net))}
                  {s.done && " · gedaan"}
                  {amber && " · past nu niet: doe eerst een wissel die geld oplevert"}
                </small>
              </span>
              {!s.done && s.money_after !== null && <span className="rb-money">Over: {mln(s.money_after)}</span>}
            </li>
          );
        })}
      </ul>
      <h2 className="section-title">Daarna</h2>
      <ul className="rb-check">
        {extra.map(([key, text, sub]) => {
          const done = !!list.extra[key];
          return (
            <li key={key} className={done ? "done" : undefined}>
              <button className="rb-box" role="checkbox" aria-checked={done} aria-label={text} disabled={step.isPending}
                      onClick={() => step.mutate({ name: key, done: !done, revision: rb.revision })}>
                {done ? "✓" : ""}
              </button>
              <span className="rb-txt">{text}{sub && <small>{sub}</small>}</span>
            </li>
          );
        })}
      </ul>
      {rb.lineup_cleared && (
        <p className="rb-banner amber">Je opstelling voor ronde {rb.round} is gewist: je team is veranderd.</p>
      )}
      {stale && <p className="notice warn" role="status">{STALE_MESSAGE}</p>}
      {error && !stale && <p className="notice error" role="alert">{error.message}</p>}
      <div className="rb-bar no-tabs">
        <p className="rb-bar-line">Je vinkjes blijven bewaard, ook op een andere telefoon.</p>
        <button className="btn" disabled={adoptedSame || adopt.isPending || rb.broken.length > 0}
                onClick={() => adopt.mutate({ revision: rb.revision, squad: rb.banner?.squad ?? rb.players.map((p) => p.player_id) })}>
          {adoptedSame ? "Overgenomen ✓" : "Alles overnemen"}
        </button>
      </div>
    </>
  );
}
