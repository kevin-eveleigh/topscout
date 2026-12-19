import { useQuery } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";

import type { MarketPlayer, Week } from "../api/client";
import { api, unwrap } from "../api/client";
import type { Choice, Rebuild, RebuildChange, RebuildPlayer, RebuildShirt } from "../api/rebuild";
import {
  mln, points, signed, STALE_MESSAGE, useAdopt, useCandidates, useChoice, useCost, useHandPick,
} from "../api/rebuild";
import { Shirt } from "../components/Shirt";
import { ShirtRows } from "../components/ShirtRows";
import { countdown, num, POSITION_LABEL, stamp, when } from "../format";
import { surname } from "../lineup";

/** The weekly rebuild on Deze week (slice 8, W14, W24): in a free round, two steps. Step 1
 * "Je 18": the best 18 on the pitch, your choices, the changes from your 18 of the last
 * round (or, in the half's first free round, the 18 to buy: Scorito emptied every team,
 * W22), and "Alles overnemen" / "Stap voor stap ›". Step 2 "Je opstelling": the weekly
 * lineup for that 18, passed in by Deze week once it is adopted. */

export const ONE: Record<string, string> = {
  GK: "Keeper", DEF: "Verdediger", MID: "Middenvelder", FWD: "Aanvaller",
};
const ONE_LOWER: Record<string, string> = {
  GK: "keeper", DEF: "verdediger", MID: "middenvelder", FWD: "aanvaller",
};
const OUT_WORD: Record<string, string> = { injury: "geblesseerd", suspension: "geschorst", illness: "ziek" };
const REASON_WORD: Record<string, string> = { injury: "blessure", suspension: "schorsing", illness: "ziek" };

export function LockIcon({ size = 13 }: { size?: number }) {
  return (
    <svg className="ico" width={size} height={size} viewBox="0 0 16 16" aria-hidden="true">
      <rect x="3" y="7" width="10" height="7.5" rx="1.6" fill="currentColor" />
      <path d="M5.2 7V5.2a2.8 2.8 0 0 1 5.6 0V7" fill="none" stroke="currentColor" strokeWidth="1.8" />
    </svg>
  );
}

export function BlockIcon({ size = 13 }: { size?: number }) {
  return (
    <svg className="ico" width={size} height={size} viewBox="0 0 16 16" aria-hidden="true">
      <circle cx="8" cy="8" r="6" fill="none" stroke="currentColor" strokeWidth="1.9" />
      <path d="M3.9 12.1 12.1 3.9" stroke="currentColor" strokeWidth="1.9" />
    </svg>
  );
}

/** "geblesseerd (enkel)", "twijfelachtig (ziek)": a kept player's news line (R13). */
export function availabilityText(a: NonNullable<RebuildShirt["availability"]>): string {
  const back = a.expected_return
    ? ` · terug rond ${new Date(a.expected_return).toLocaleDateString("nl-NL", { day: "numeric", month: "short" })}`
    : "";
  if (a.status === "out") return `${OUT_WORD[a.reason ?? ""] ?? "valt af"}${back}`;
  const word = REASON_WORD[a.reason ?? ""];
  return `twijfelachtig${word ? ` (${word})` : ""}${back}`;
}

const CHOICE_WORDS: Record<string, string> = { lock: "altijd kiezen", block: "nooit kiezen" };

/** In the half's first free round every player is bought new (W22): no "nieuw" badge. */
function shirtLabel(p: RebuildShirt, emptied: boolean): string {
  const bits = [
    p.name, p.club ?? "", ONE_LOWER[p.position] ?? p.position, `${num(p.xp)} verwacht`,
    p.p_start !== null && p.p_start !== undefined ? `${Math.round(p.p_start * 100)}% basis` : null,
    p.captain ? "kapitein" : null,
    p.choice ? CHOICE_WORDS[p.choice] : null,
    !p.in_base && !emptied ? "nieuw" : null,
    p.availability ? availabilityText(p.availability) : null,
  ];
  return bits.filter(Boolean).join(", ");
}

function RebuildToken({ p, selected, onSelect, small = false, emptied }: {
  p: RebuildShirt; selected: boolean; onSelect: () => void; small?: boolean; emptied: boolean;
}) {
  const dot = p.availability?.status === "out" ? "red" : p.availability ? "amber" : null;
  return (
    <button className={`token${small ? " small" : ""}`} aria-pressed={selected} onClick={onSelect}
            aria-label={shirtLabel(p, emptied)}>
      <span className="kit">
        <Shirt club={p.club} size={small ? 36 : 46} />
        {p.captain && <span className="cap on-kit" aria-hidden="true">C</span>}
        {dot && <span className={`flag ${dot}`} aria-hidden="true" />}
        {!p.in_base && !emptied && <span className="rb-new" aria-hidden="true">nieuw</span>}
        {p.choice === "lock" && <span className="rb-lockb" aria-hidden="true"><LockIcon size={11} /></span>}
      </span>
      <span className="tag-name">{surname(p.name)}</span>
      <ShirtRows xp={p.xp} start={p.p_start} fixtures={p.fixtures ?? []} vsNormal={p.vs_normal} />
    </button>
  );
}

const LINES = ["FWD", "MID", "DEF", "GK"] as const;

function RebuildPitch({ players, selected, onPick, emptied }: {
  players: RebuildShirt[]; selected: number | null; onPick: (id: number) => void; emptied: boolean;
}) {
  const xi = players.filter((p) => p.role === "xi");
  const byLine = (pos: string) => xi.filter((p) => p.position === pos).sort((a, b) => b.xp - a.xp);
  const formation = ["DEF", "MID", "FWD"].map((pos) => byLine(pos).length).join("-");
  const row = (list: RebuildShirt[], small = false) => (
    <div className="pitch-line">
      {list.map((p) => (
        <RebuildToken key={p.player_id} p={p} small={small} selected={selected === p.player_id} emptied={emptied}
                      onSelect={() => onPick(p.player_id)} />
      ))}
    </div>
  );
  return (
    <>
      <div className="pitch-head">
        <span className="faint">Formatie {formation}</span>
        <span className="faint">xP verwacht · % kans op basis</span>
      </div>
      <div className="pitch">{LINES.map((pos) => <div key={pos}>{row(byLine(pos))}</div>)}</div>
      <div className="dugout">
        <div className="dugout-title">Bank <span>telt 50%</span></div>
        {row(players.filter((p) => p.role === "bench"), true)}
        <div className="dugout-title">Vulling <span>tribune · telt niet mee</span></div>
        {row(players.filter((p) => p.role === "tribune"), true)}
      </div>
    </>
  );
}

type Panelled = { player_id: number; name: string; club: string | null; position: string; price?: number | null };

/** The player panel (W7, W18, W20): Altijd kiezen · Vrij · Nooit kiezen, the cost in whole
 * points (computed on tap, R8), "Zelf een ander kiezen", and a kept player's news (R13). */
function PlayerPanel({ p, rb, shirt, onClose }: {
  p: Panelled; rb: Rebuild; shirt: RebuildShirt | undefined; onClose: () => void;
}) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    ref.current?.scrollIntoView?.({ block: "start", behavior: "smooth" });
  }, [p.player_id]);
  const current = (rb.choices.find((c) => c.player.player_id === p.player_id)?.choice ?? "free") as Choice;
  const choice = useChoice();
  const pick = useHandPick();
  const [handOpen, setHandOpen] = useState(false);
  const cost = useCost(p.player_id, rb.revision);
  const candidates = useCandidates(p.player_id, rb.revision, handOpen);
  const inDraft = !!shirt;
  const base = rb.players.some((s) => s.player_id === p.player_id && s.in_base) ||
    rb.changes.some((c) => c.out?.player_id === p.player_id);  // prettier-ignore
  const set = (v: Choice) => {
    setHandOpen(false);
    choice.mutate({ player_id: p.player_id, choice: v, revision: rb.revision });
  };
  const opts: [Choice, ReactNode, string][] = [
    ["lock", <><LockIcon />Altijd kiezen</>, "Altijd kiezen"],
    ["free", "Vrij", "Vrij"],
    ["block", <><BlockIcon />Nooit kiezen</>, "Nooit kiezen"],
  ];
  const name = surname(p.name);
  const swapName = (side: "include" | "exclude", coming: boolean) => {
    const s = cost.data?.[side].swap.find((x) => x.coming === coming && x.player_id !== p.player_id);
    return s ? `${s.name} (${s.club ?? "?"})` : null;
  };
  let line: ReactNode = <span className="faint">Even rekenen…</span>;
  const c = cost.data;
  if (cost.isError) line = <span>{cost.error.message}</span>;
  else if (c) {
    const out = shirt?.availability?.status === "out";
    if (current === "lock") {
      line = c.include.points
        ? <>Altijd kiezen kost <b>{points(c.include.points)} minder</b> verwacht.{out && " Hij is geblesseerd."}</>
        : <>Altijd kiezen kost niets: hij zit al in je beste 18. Hij blijft erin als de cijfers veranderen.{out && " Hij is geblesseerd."}</>;
    } else if (current === "block") {
      const instead = swapName("exclude", true);
      line = c.exclude.points
        ? <>Nooit kiezen kost <b>{points(c.exclude.points)} minder</b> verwacht.{instead && ` In zijn plaats: ${instead}.`}</>
        : <>Nooit kiezen kost nu niets: hij zit niet in je beste 18.</>;
    } else if (c.in_free) {
      const instead = swapName("exclude", true);
      line = c.exclude.status === "impossible"
        ? <>Zonder {name} past geen team.</>
        : <>Zonder {name}: <b>{points(c.exclude.points ?? 0)} minder</b> verwacht.{instead && ` Dan komt ${instead} erin.`}{" "}
            {inDraft && (
              <button className="linklike rb-link" aria-expanded={handOpen} onClick={() => setHandOpen((o) => !o)}>
                Zelf een ander kiezen
              </button>
            )}
          </>;
    } else {
      const leaving = swapName("include", false);
      line = c.include.status === "impossible"
        ? <>Met {name} past geen team.</>
        : base
          ? <>{name} houden: <b>{points(c.include.points ?? 0)} minder</b> verwacht.{leaving && ` Dan gaat ${leaving} eruit.`}</>
          : <>{name} erbij: <b>{points(c.include.points ?? 0)} minder</b> verwacht{leaving ? `, in plaats van ${leaving}` : ""}.</>;
    }
  }
  const error = choice.error ?? pick.error;
  return (
    <div ref={ref} className="detail pitch-detail rb-panel" aria-live="polite">
      <div className="detail-head">
        <div>
          <b>{p.name}</b>
          <div className="muted" style={{ justifyContent: "flex-start" }}>
            {p.club} · {POSITION_LABEL[p.position] ?? p.position}
            {p.price ? ` · ${mln(p.price)}` : ""}
          </div>
        </div>
        <button className="rb-x" aria-label="Sluiten" onClick={onClose}>×</button>
      </div>
      {shirt?.availability && (
        <p className={`rb-news ${shirt.availability.status}`}>
          <span className={`dot ${shirt.availability.status}`} aria-hidden="true" />
          {name} {availabilityText(shirt.availability)}
        </p>
      )}
      {shirt && (
        <p className="faint" style={{ margin: "4px 0 0" }}>
          xP {num(shirt.xp)}
          {shirt.p_start !== null && shirt.p_start !== undefined && ` · ${Math.round(shirt.p_start * 100)}% basis`}
          {shirt.fixtures?.[0] && ` · ${shirt.fixtures[0].home ? "thuis tegen" : "uit tegen"} ${shirt.fixtures[0].opponent}`}
        </p>
      )}
      <div className="rb-seg" role="radiogroup" aria-label={`Keuze voor ${p.name}`}>
        {opts.map(([v, label, words]) => (
          <button key={v} role="radio" aria-checked={current === v} aria-label={words}
                  className={current === v ? "on" : ""} disabled={choice.isPending} onClick={() => set(v)}>
            {label}
          </button>
        ))}
      </div>
      <p className="rb-cost">{line}</p>
      {handOpen && (
        <div className="rb-hand">
          <p className="faint" style={{ margin: 0 }}>
            Kies zelf wie er in zijn plek komt ({ONE_LOWER[p.position]}). Die zet je op Altijd kiezen, {name} op Nooit kiezen.
          </p>
          {candidates.isPending ? (
            <p className="faint">Even rekenen…</p>
          ) : candidates.isError ? (
            <p className="notice error" role="alert">{candidates.error.message}</p>
          ) : (
            <ul>
              {candidates.data?.map((o) => (
                <li key={o.player_id}>
                  <button disabled={pick.isPending}
                          onClick={() => pick.mutate({ tapped: p.player_id, pick: o.player_id, revision: rb.revision },
                                                     { onSuccess: () => setHandOpen(false) })}>
                    <span><b>{o.name}</b> <span className="faint">{o.club} · {o.price ? mln(o.price) : ""}</span></span>
                    <span className={`num${o.points ? " neg" : ""}`}>
                      {o.points === null ? "–" : o.points ? `−${o.points}` : "±0"}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
      {(choice.stale || pick.stale) && <p className="notice warn" role="status">{STALE_MESSAGE}</p>}
      {error && !(choice.stale || pick.stale) && <p className="notice error" role="alert">{error.message}</p>}
    </div>
  );
}

/** Jouw keuzes (W17, W19, W20): the choices as pills, carried over until removed, and a
 * search for any player, also outside your 18. */
function Choices({ rb, onPick }: { rb: Rebuild; onPick: (p: Panelled) => void }) {
  const [q, setQ] = useState("");
  const choice = useChoice();
  const term = q.trim();
  const search = useQuery({
    queryKey: ["players", term],
    enabled: term.length >= 2,
    staleTime: 60_000,
    queryFn: async () => unwrap(await api.GET("/api/players", { params: { query: { q: term } } })),
  });
  const chosen = new Map(rb.choices.map((c) => [c.player.player_id, c.choice]));
  return (
    <section>
      <h3 className="section-title">Jouw keuzes: altijd en nooit kiezen</h3>
      {rb.choices.length ? (
        <div className="rb-pills">
          {rb.choices.map((c) => (
            <span key={c.player.player_id} className={`pill rb-pill ${c.choice}`}>
              <button className="rb-pill-name" onClick={() => onPick(c.player)}>
                {c.choice === "lock" ? <LockIcon size={11} /> : <BlockIcon size={11} />} {c.player.name}
                {c.round !== null && c.round !== undefined && c.round < rb.round && (
                  <span className="rb-from"> · uit ronde {c.round}</span>
                )}
              </button>
              <button className="rb-pill-x" aria-label={`Keuze voor ${c.player.name} weghalen`}
                      disabled={choice.isPending}
                      onClick={() => choice.mutate({ player_id: c.player.player_id, choice: "free", revision: rb.revision })}>
                ×
              </button>
            </span>
          ))}
        </div>
      ) : (
        <p className="faint" style={{ margin: 0 }}>Tik een speler om hem altijd of nooit te kiezen.</p>
      )}
      <label className="rb-search">
        <span className="sr-only">Speler zoeken</span>
        <input type="search" placeholder="Speler zoeken, ook buiten je 18" value={q} autoComplete="off"
               onChange={(e) => setQ(e.target.value)} />
      </label>
      {term.length >= 2 && search.data && (
        search.data.length ? (
          <ul className="rb-results">
            {search.data.slice(0, 6).map((m: MarketPlayer) => (
              <li key={m.player_id}>
                <button onClick={() => { onPick(m); setQ(""); }}>
                  <span><b>{m.name}</b> <span className="faint">{m.club} · {ONE_LOWER[m.position]} · {mln(m.price)}</span></span>
                  {chosen.get(m.player_id) && (
                    <span className={`pill rb-pill ${chosen.get(m.player_id)}`}>
                      {chosen.get(m.player_id) === "lock" ? "altijd" : "nooit"}
                    </span>
                  )}
                </button>
              </li>
            ))}
          </ul>
        ) : (
          <p className="faint">Geen speler gevonden.</p>
        )
      )}
      <p className="faint rb-note">Je keuzes gaan mee naar de volgende ronde, tot je ze weghaalt.</p>
      {choice.stale && <p className="notice warn" role="status">{STALE_MESSAGE}</p>}
    </section>
  );
}

function ReasonLine({ c }: { c: RebuildChange }) {
  if (!c.reason.text) return null;
  return (
    <span className="rb-why">
      {c.reason.status && <span className={`dot ${c.reason.status}`} aria-hidden="true" />}
      {c.reason.text}
    </span>
  );
}

/** Scorito's lowest price: a tribune spot at it only fills the 18 (owner, 2026-12-19). */
const FILLER_PRICE = 500_000;

function isFiller(p: { role?: string | null; price?: number | null } | undefined): boolean {
  return !!p && p.role === "tribune" && p.price !== null && p.price !== undefined && p.price <= FILLER_PRICE;
}

function FillerTag() {
  return <span className="rb-again rb-filler">tribune vulling</span>;
}

function PlayerName({ p, strike = false, onPick, filler = false }: {
  p: RebuildPlayer; strike?: boolean; onPick: (p: Panelled) => void; filler?: boolean;
}) {
  return (
    <button className={strike ? "rb-out" : "rb-in"} onClick={() => onPick(p)}>
      {strike ? <s>{p.name}</s> : <b>{p.name}</b>}{filler && <FillerTag />}
      <small>{p.club} · {p.price ? mln(p.price) : ""}</small>
    </button>
  );
}

/** "weg · € 6,0 → 6,5 mln": a player Scorito took out after his price rose (W23). */
function droppedLine(rb: Rebuild, id: number): string {
  const r = rb.base?.risen.find((x) => x.player_id === id);
  return r ? `weg · ${mln(r.old_price).replace(" mln", "")} → ${mln(r.new_price).replace("€ ", "")}` : "door Scorito gehaald";
}

/** The changes from your 18 of the last round (W15, W21, W23), each with its reason. */
function Changes({ rb, onPick, children }: { rb: Rebuild; onPick: (p: Panelled) => void; children?: ReactNode }) {
  const base = rb.base!;
  const target = base.corrected ? "je gecorrigeerde 18" : `je 18 van ronde ${base.round}`;
  return (
    <section>
      <div className="rb-sec-row">
        <h3 className="section-title" style={{ margin: 0 }}>Wissels t.o.v. {target}</h3>
        <Link className="rb-link" to="/selectie?herbouw=1">aanpassen</Link>
      </div>
      {rb.changes.length ? (
        <>
          <ul className="rb-chg">
            {rb.changes.map((c) => (
              <li key={`${c.out?.player_id ?? "koop"}-${c.in?.player_id}`}>
                {c.out ? <PlayerName p={c.out} strike onPick={onPick} /> : (
                  <span className="rb-out">
                    {c.dropped ? <s>{c.dropped.name}</s> : <span>koop</span>}
                    <small>{c.dropped ? droppedLine(rb, c.dropped.player_id) : ONE_LOWER[c.in?.position ?? ""]}</small>
                  </span>
                )}
                <span className="rb-arrow" aria-hidden="true">→</span>
                {c.in && (c.dropped && c.dropped.player_id === c.in.player_id ? (
                  <button className="rb-in" onClick={() => onPick(c.in!)}>
                    <b>{c.in.name}</b><small>terugkopen · {c.in.price ? mln(c.in.price) : ""}</small>
                  </button>
                ) : <PlayerName p={c.in} onPick={onPick}
                                filler={isFiller(rb.players.find((s) => s.player_id === c.in!.player_id))} />)}
                <ReasonLine c={c} />
              </li>
            ))}
          </ul>
          <p className="faint rb-note">Tik op een speler om hem te houden of te laten.</p>
        </>
      ) : (
        <p className="muted">Geen wissels: {target} is de beste.</p>
      )}
      {children}
    </section>
  );
}

const ROLE_WORD: Record<string, string> = { xi: "basis", bench: "bank", tribune: "tribune" };

/** The half's first free round (W22): Scorito emptied every team, so the 18 to buy, by
 * position; "weer" marks a player who was in your 18 of the last round. */
function BuyList({ rb, onPick, children }: { rb: Rebuild; onPick: (p: Panelled) => void; children?: ReactNode }) {
  const again = rb.changes.filter((c) => c.again).length;
  return (
    <section>
      <h3 className="section-title">Je nieuwe 18 · alles opnieuw kopen</h3>
      {again > 0 && (
        <p className="faint" style={{ margin: 0 }}>
          <span className="rb-again">weer</span> zat ook in je 18 van ronde {rb.base?.round} ({again} {again === 1 ? "speler" : "spelers"}).
        </p>
      )}
      {(["GK", "DEF", "MID", "FWD"] as const).map((pos) => {
        const list = rb.players.filter((p) => p.position === pos);
        if (!list.length) return null;
        return (
          <div key={pos}>
            <div className="rb-pos">{POSITION_LABEL[pos] ?? pos}</div>
            <ul className="rb-buy">
              {list.map((p) => (
                <li key={p.player_id}>
                  <button onClick={() => onPick(p)}>
                    <span>
                      <b>{p.name}</b>{p.in_base && <span className="rb-again">weer</span>}
                      {isFiller(p) && <FillerTag />}
                      <small>{p.club}{isFiller(p) ? "" : ` · ${ROLE_WORD[p.role ?? ""] ?? ""}`}</small>
                    </span>
                    <span className="rb-price">{mln(p.price)}</span>
                  </button>
                </li>
              ))}
            </ul>
          </div>
        );
      })}
      {children}
    </section>
  );
}

function Summary({ rb }: { rb: Rebuild }) {
  const s = rb.summary!;
  const known = rb.base?.known && !rb.base.emptied;
  return (
    <div className="rb-summary" aria-live="polite">
      {known ? (
        <>
          <div><b>{s.changes}</b><span>{s.changes === 1 ? "wissel" : "wissels"}</span></div>
          <div>
            <b>{s.gain === null ? "–" : signed(s.gain)}</b>
            <span>verwacht t.o.v. {rb.base?.corrected ? "je 18" : `ronde ${rb.base?.round}`}</span>
          </div>
        </>
      ) : (
        <>
          <div><b>18</b><span>kopen</span></div>
          <div><b>{num(s.expected, 0)}</b><span>verwacht deze ronde</span></div>
        </>
      )}
      <div><b>{mln(s.cost).replace(" mln", "")}</b><span>van {mln(s.budget).replace("€ ", "")}</span></div>
    </div>
  );
}

/** "Nieuw voorstel" after adopting (W9): the exact difference and "Gebruiken". */
function NewProposal({ rb }: { rb: Rebuild }) {
  const b = rb.banner!;
  const adopt = useAdopt();
  const [open, setOpen] = useState(false);
  const n = b.changes.length;
  return (
    <div className="rb-banner info" role="status">
      <b>Nieuw voorstel</b> ({b.at ? stamp(b.at) : "nu"}, {b.reason}): {n} {n === 1 ? "wissel" : "wissels"} anders,{" "}
      <b>{signed(b.gain)}</b> verwacht.
      {(open || n === 1) && (
        <ul className="rb-mini">
          {b.changes.map((c) => (
            <li key={`${c.out?.player_id}-${c.in?.player_id}`}>
              {c.out ? `${surname(c.out.name)} eruit → ` : "koop "}{c.in ? `${surname(c.in.name)} erin` : ""}
            </li>
          ))}
        </ul>
      )}
      <div className="rb-banner-actions">
        <button className="linklike" disabled={adopt.isPending}
                onClick={() => adopt.mutate({ revision: rb.revision, squad: b.squad })}>
          Gebruiken
        </button>
        {n > 1 && (
          <button className="linklike" aria-expanded={open} onClick={() => setOpen((o) => !o)}>Bekijk</button>
        )}
      </div>
      {adopt.stale && <p style={{ margin: "6px 0 0" }}>{STALE_MESSAGE}</p>}
      {adopt.error && !adopt.stale && <p style={{ margin: "6px 0 0" }}>{adopt.error.message}</p>}
    </div>
  );
}

function StepHead({ n, title, state }: { n: number; title: string; state?: "done" | "off" }) {
  return (
    <div className={`rb-step${state === "off" ? " off" : ""}`}>
      <span className={`rb-step-n${state ? ` ${state}` : ""}`} aria-hidden="true">{state === "done" ? "✓" : n}</span>
      <h2>{title}</h2>
    </div>
  );
}

/** Step 2 before the 18 is in TopScout (W24): what comes, and the match pick (W27). */
function LineupLater({ rb }: { rb: Rebuild }) {
  const pred = rb.prediction;
  return (
    <div className="rb-later">
      Na stap 1: formatie, kapitein en voorspelling voor je {rb.base?.emptied ? "nieuwe " : ""}18, zoals elke week.
      {pred && (
        <div className="sub">
          Wedstrijd van de week: <b>{pred.home_club}–{pred.away_club} {pred.home}-{pred.away}</b>
        </div>
      )}
    </div>
  );
}

/** Before Scorito's prices for the half are in (W8, first row). */
function BeforePrices({ rb }: { rb: Rebuild }) {
  return (
    <section className="rb-empty">
      <b>Vrije wissels vanaf ronde {rb.round}</b>
      <p className="muted">
        Scorito zet de prijzen voor de tweede seizoenshelft rond 18 december klaar. Dan maakt TopScout je
        beste 18 voor ronde {rb.round}.
      </p>
      <p className="faint">
        Ronde {rb.round}: deadline {rb.deadline_at ? when(rb.deadline_at) : "–"} · vrije wissels t/m ronde {rb.last_free_round}
      </p>
    </section>
  );
}

export function WeekRebuild({ week, lineup }: { week: Week; lineup?: ReactNode }) {
  const rb = week.rebuild!;
  const [selected, setSelected] = useState<Panelled | null>(null);
  const [showDone, setShowDone] = useState(false);
  const adopt = useAdopt();
  const choice = useChoice();
  const now = Date.now();
  const pickId = (id: number) => {
    const s = rb.players.find((p) => p.player_id === id);
    setSelected((cur) => (cur?.player_id === id ? null : s ?? null));
  };
  const pickBrief = (p: Panelled) => setSelected((cur) => (cur?.player_id === p.player_id ? null : p));

  if (rb.state === "before_prices") return <BeforePrices rb={rb} />;
  if (rb.state === "no_projections") {
    return <p className="notice warn" role="status">{rb.message ?? "Nog geen verwachtingen voor deze ronde."}</p>;
  }
  const running = week.last_round && !week.last_round.done ? week.last_round.round : null;
  const adoptedSame = !!rb.adopted && !rb.banner;
  const squad = rb.banner?.squad ?? rb.players.map((p) => p.player_id);
  const shirt = selected ? rb.players.find((p) => p.player_id === selected.player_id) : undefined;
  const emptied = !!rb.base?.emptied;
  const noBase = rb.base && !rb.base.known && !emptied;
  const list = rb.checklist;
  const open = !adoptedSame || showDone;
  const actions = rb.players.length > 0 && (
    <>
      <div className="rb-actions">
        <button className="btn" disabled={adoptedSame || adopt.isPending || rb.broken.length > 0}
                onClick={() => adopt.mutate({ revision: rb.revision, squad })}>
          {adoptedSame ? "Overgenomen ✓" : rb.banner ? "Nieuw voorstel overnemen" : "Alles overnemen"}
        </button>
        <Link className="btn secondary" to="/wissels">Stap voor stap ›</Link>
      </div>
      {!rb.adopted && (
        <p className="faint rb-note">
          Alles overnemen zet deze 18 in TopScout{emptied ? "; koop ze daarna in Scorito" : ""}.
        </p>
      )}
      {adopt.stale && <p className="notice warn" role="status">{STALE_MESSAGE}</p>}
      {adopt.error && !adopt.stale && <p className="notice error" role="alert">{adopt.error.message}</p>}
    </>
  );
  return (
    <>
      <p className="faint" style={{ margin: "4px 0 0" }}>
        Vrije wissels · je mag al je 18 spelers wisselen{rb.deadline_at && ` · nog ${countdown(rb.deadline_at, now)}`}
      </p>
      {running !== null && (
        <p className="faint" style={{ margin: "4px 0 0" }}>
          Ronde {running} loopt: je selectie en score staan onder Huidige ronde.
        </p>
      )}
      {emptied && (
        <div className="rb-banner amber">
          Winterstop: Scorito heeft alle teams leeggemaakt. Iedereen kiest zijn 18 opnieuw met {mln(rb.budget)}.
        </div>
      )}
      {!emptied && (rb.base?.risen.length ?? 0) > 0 && (
        <div className="rb-banner amber">
          Na ronde {rb.base?.round} veranderden de prijzen. Scorito haalde{" "}
          {rb.base!.risen.map((r) => surname(r.name)).join(", ")} uit je team: {rb.base!.risen.length === 1 ? "zijn" : "hun"} prijs steeg.
          Terugkopen kan, tegen de nieuwe prijs.
        </div>
      )}
      {noBase && (
        <div className="rb-banner info">
          We kennen je 18 van ronde {rb.base?.round} niet, dus je ziet de hele 18. Had je al een team?{" "}
          <Link to="/selectie?herbouw=1">Vul je 18 in</Link> of <Link to="/selectie/screenshot?herbouw=1">stuur screenshots</Link>,
          dan zie je alleen de wissels.
        </div>
      )}
      {rb.notes.map((n) => <div key={n} className="rb-banner info">{n}</div>)}

      <StepHead n={1} title={`Je 18 voor ronde ${rb.round}`} state={adoptedSame ? "done" : undefined} />
      {adoptedSame && (
        <div className="rb-done">
          <span>
            <b>Overgenomen</b>{rb.adopted?.at ? ` ${stamp(rb.adopted.at)}` : ""}
            {list ? ` · ${list.done} van ${list.total} ${emptied ? "gekocht" : "gedaan"} in Scorito` : ""}
          </span>
          <span className="rb-done-links">
            <Link to="/wissels">Stap voor stap</Link>
            <Link to="/wissels/wijzigen">Wijzigen</Link>
            <button className="linklike" aria-expanded={showDone} onClick={() => setShowDone((o) => !o)}>
              {showDone ? "Verberg" : "Bekijk"}
            </button>
          </span>
        </div>
      )}
      {open && (
        <>
          {rb.stale && <p className="faint">Niet bijgewerkt: je ziet het laatst berekende team.</p>}
          {rb.broken.length > 0 && (
            <div className="rb-banner red" role="alert">
              {rb.broken.map((b) => <p key={b.message} style={{ margin: 0 }}>Geen geldige 18 met je keuzes: {b.message}</p>)}
              <div className="rb-pills" style={{ marginTop: 8 }}>
                {rb.choices.filter((c) => rb.broken.some((b) => b.players.includes(c.player.player_id))).map((c) => (
                  <button key={c.player.player_id} className={`pill rb-pill ${c.choice}`} disabled={choice.isPending}
                          aria-label={`Keuze voor ${c.player.name} weghalen`}
                          onClick={() => choice.mutate({ player_id: c.player.player_id, choice: "free", revision: rb.revision })}>
                    {c.choice === "lock" ? <LockIcon size={11} /> : <BlockIcon size={11} />} {c.player.name} ×
                  </button>
                ))}
              </div>
              <p style={{ margin: "4px 0 0", fontSize: 13 }}>Tik op een × om die keuze weg te halen.</p>
            </div>
          )}
          {rb.banner && <NewProposal rb={rb} />}
          {rb.summary && <Summary rb={rb} />}
          <section className={rb.broken.length ? "rb-dim" : undefined}>
            {rb.players.length > 0 && (
              <RebuildPitch players={rb.players} selected={selected?.player_id ?? null} onPick={pickId} emptied={emptied} />
            )}
          </section>
          {selected && (
            <PlayerPanel key={selected.player_id} p={selected} rb={rb} shirt={shirt} onClose={() => setSelected(null)} />
          )}
          <Choices rb={rb} onPick={pickBrief} />
          {emptied && rb.summary ? (
            <BuyList rb={rb} onPick={pickBrief}>{actions}</BuyList>
          ) : rb.base?.known && rb.summary ? (
            <Changes rb={rb} onPick={pickBrief}>{actions}</Changes>
          ) : (
            actions
          )}
        </>
      )}
      {rb.lineup_cleared && (
        <div className="rb-banner amber">Je opstelling voor ronde {rb.round} is gewist: je team is veranderd.</div>
      )}

      <StepHead n={2} title={`Je opstelling ronde ${rb.round}`} state={rb.adopted ? undefined : "off"} />
      {rb.adopted ? lineup : <LineupLater rb={rb} />}
    </>
  );
}
