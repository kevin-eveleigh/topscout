import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";

import type { Schemas } from "../api/client";
import { api, ApiError, unwrap } from "../api/client";
import { assumption, num, price, when } from "../format";
import type { PlanState } from "../goldenSubs";
import { parsePlan, places, planQuery, positionOne, withoutOut } from "../goldenSubs";

type Plan = Schemas["GoldenSubPlan"];
type CalcPlayer = Schemas["CalcPlayer"];
type CalcPlan = Schemas["CalcPlan"];

const POSITIONS = ["GK", "DEF", "MID", "FWD"] as const;
const GROUP: Record<string, string> = { GK: "Keepers", DEF: "Verdedigers", MID: "Middenvelders", FWD: "Aanvallers" };

/** "Wissel doorrekenen" (docs/web.md): a golden-sub plan the user picks, scored against
 * keeping the bonuses, with their own guess at an injured player's return. All golden
 * subs are for the next round (owner, 2026-10-17); the plan lives in the URL. */
export function GoldenSubsPage() {
  const [params, setParams] = useSearchParams();
  const state = parsePlan(params);
  const set = (next: PlanState) => setParams(planQuery(next), { replace: true });
  const [open, setOpen] = useState<string | null>(null); // "out" or a position to fill

  const plan = useQuery({
    queryKey: ["golden-sub-plan", state],
    queryFn: async () => unwrap(await api.POST("/api/team/golden-subs/plan", { body: state })),
    placeholderData: (prev) => prev,
    retry: (n, err) => !(err instanceof ApiError && err.status === 409) && n < 2,
    refetchInterval: (q) => (q.state.data?.search?.status === "queued" ? 3_000 : false),
  });
  const data = plan.data;

  if (plan.error instanceof ApiError && plan.error.status === 409) {
    return (
      <>
        <Back />
        <h1>Wissel doorrekenen</h1>
        <p className="muted">{plan.error.message}</p>
      </>
    );
  }
  if (!data) {
    return plan.isPending ? (
      <div aria-busy="true">
        <Back />
        <div className="skeleton" style={{ width: "55%", height: 26 }} />
        <div className="skeleton" style={{ width: "70%" }} />
        <div className="skeleton" style={{ height: 140, marginTop: 24 }} />
      </div>
    ) : (
      <>
        <Back />
        <p className="notice error" role="alert">TopScout is even niet bereikbaar. Probeer het zo opnieuw.</p>
      </>
    );
  }

  const byId = new Map(data.players.map((p) => [p.player_id, p]));
  const position = (id: number) => byId.get(id)?.position ?? "?";
  const stale = plan.isError;

  return (
    <div className="gs">
      <Back />
      <h1>Wissel doorrekenen</h1>
      <p className="muted" style={{ margin: "2px 0 0" }}>
        nog {data.subs_left} gouden {data.subs_left === 1 ? "wissel" : "wissels"} · ronde {data.horizon[0]} t/m{" "}
        {data.horizon[1]}
      </p>

      <h3 className="section-title">Je wissels</h3>
      <div className="panel">
        <div className="gs-side">
          <span className="gs-label">Eruit</span>
          {data.outs.map((id) => (
            <Chosen key={id} p={byId.get(id)} onRemove={() => set(withoutOut(state, id, position))} />
          ))}
          {data.outs.length < data.subs_left && (
            <button className="gs-add" aria-expanded={open === "out"} onClick={() => setOpen(open === "out" ? null : "out")}>
              + Speler eruit
            </button>
          )}
        </div>
        {open === "out" && (
          <SquadList
            data={data}
            byId={byId}
            onPick={(id) => {
              set({ ...state, outs: [...state.outs, id] });
              setOpen(null);
            }}
          />
        )}
        {data.outs.length > 0 && (
          <div className="gs-side" style={{ borderTop: "1px solid var(--line)", marginTop: 8, paddingTop: 8 }}>
            <span className="gs-label">Erin</span>
            {data.ins.map((id) => (
              <Chosen key={id} p={byId.get(id)} onRemove={() => set({ ...state, ins: state.ins.filter((p) => p !== id) })} />
            ))}
            {Object.entries(data.open).flatMap(([pos, n]) =>
              Array.from({ length: n }, (_, i) => (
                <button key={`${pos}${i}`} className="gs-add" aria-expanded={open === pos}
                        onClick={() => setOpen(open === pos ? null : pos)}>
                  + {positionOne(pos)} erin
                </button>
              )),
            )}
          </div>
        )}
        {open && open !== "out" && data.open[open] ? (
          <Candidates
            state={state}
            position={open}
            onPick={(id) => {
              set({ ...state, ins: [...state.ins, id] });
              setOpen(null);
            }}
          />
        ) : null}
        {data.subs_left > 0 && data.outs.length >= data.subs_left && (
          <small className="faint" style={{ display: "block", marginTop: 8 }}>
            Geen gouden wissels meer over voor nog een speler.
          </small>
        )}
      </div>

      {data.injured.length > 0 && <Injuries data={data} byId={byId} state={state} set={set} />}

      <Compare data={data} byId={byId} state={state} set={set} />

      <div className="footer">
        <span className="faint">Projecties van {when(data.data_as_of)}</span>
        <span className="faint">
          Gewisseld in Scorito? <Link to="/selectie">Werk je selectie bij</Link>
        </span>
      </div>

      <Verdict data={data} byId={byId} busy={plan.isFetching && plan.isPlaceholderData} stale={stale} />
    </div>
  );
}

function Back() {
  return (
    <p style={{ margin: "0 0 8px" }}>
      <Link to="/">‹ Terug</Link>
    </p>
  );
}

function Dot({ p }: { p?: CalcPlayer }) {
  const s = p?.availability?.status;
  return s === "out" || s === "doubtful" ? <span className={`dot ${s}`} aria-label={s === "out" ? "afwezig" : "twijfelachtig"} /> : null;
}

function Chosen({ p, onRemove }: { p?: CalcPlayer; onRemove: () => void }) {
  if (!p) return null;
  return (
    <span className="gs-chosen">
      <Dot p={p} />
      <b>{p.name}</b>
      {p.club && <span className="club-label">{p.club}</span>}
      <button className="gs-x" aria-label={`${p.name} uit het plan halen`} onClick={onRemove}>×</button>
    </span>
  );
}

function SquadList({ data, byId, onPick }: { data: Plan; byId: Map<number, CalcPlayer>; onPick: (id: number) => void }) {
  const first = useRef<HTMLButtonElement>(null);
  useEffect(() => first.current?.focus(), []);
  const squad = data.squad.map((id) => byId.get(id)).filter((p): p is CalcPlayer => !!p && !data.outs.includes(p.player_id));
  let firstSet = false;
  return (
    <div className="gs-list">
      {POSITIONS.map((pos) => {
        const group = squad.filter((p) => p.position === pos);
        if (!group.length) return null;
        return (
          <div key={pos}>
            <div className="gs-group">{GROUP[pos]}</div>
            <ul className="lineup">
              {group.map((p) => {
                const ref = firstSet ? undefined : first;
                firstSet = true;
                return (
                  <li key={p.player_id}>
                    <button ref={ref} className="gs-row" onClick={() => onPick(p.player_id)}>
                      <span className="name">
                        <Dot p={p} />
                        {p.name}
                        <small>{p.club}{p.price !== null && ` · ${price(p.price)}`}</small>
                      </span>
                      <span className="gs-pts">{num(p.points, 0)} ptn</span>
                    </button>
                  </li>
                );
              })}
            </ul>
          </div>
        );
      })}
    </div>
  );
}

function Candidates({ state, position, onPick }: { state: PlanState; position: string; onPick: (id: number) => void }) {
  const [q, setQ] = useState("");
  const search = useRef<HTMLInputElement>(null);
  useEffect(() => search.current?.focus(), []);
  const list = useQuery({
    queryKey: ["golden-sub-candidates", state, position, q],
    queryFn: async () =>
      unwrap(await api.POST("/api/team/golden-subs/candidates", {
        body: { ...state, position: position as "GK" | "DEF" | "MID" | "FWD", q },
      })),  // prettier-ignore
    placeholderData: (prev) => prev,
  });
  return (
    <div className="gs-list">
      <label htmlFor="gs-q" className="sr-only">Zoek {positionOne(position)} of club</label>
      <input id="gs-q" ref={search} type="search" value={q} onChange={(e) => setQ(e.target.value)}
             placeholder={`Zoek ${positionOne(position)} of club`} autoComplete="off" style={{ margin: "6px 0" }} />
      {list.isPending && <div className="skeleton" style={{ height: 120 }} />}
      {list.error && <p className="notice error" role="alert">{list.error.message}</p>}
      <ul className="lineup" aria-live="polite">
        {(list.data ?? []).map((c) => (
          <li key={c.player_id}>
            <button className={`gs-row${c.reason ? " off" : ""}`} aria-disabled={!!c.reason}
                    aria-describedby={c.reason ? `why-${c.player_id}` : undefined}
                    onClick={() => !c.reason && onPick(c.player_id)}>
              <span className="name">
                {c.name}
                <small>
                  {c.club} · {price(c.price)}
                  {c.reason && <span id={`why-${c.player_id}`} className="gs-why"> · {c.reason}</span>}
                </small>
              </span>
              <span className="gs-pts">{num(c.points, 0)} ptn</span>
            </button>
          </li>
        ))}
        {list.data?.length === 0 && <li className="faint" style={{ padding: 12 }}>Niemand gevonden.</li>}
      </ul>
    </div>
  );
}

function Injuries({ data, byId, state, set }: {
  data: Plan; byId: Map<number, CalcPlayer>; state: PlanState; set: (s: PlanState) => void;
}) {
  const rounds: number[] = [];
  for (let r = data.horizon[0]; r <= data.horizon[1]; r++) rounds.push(r);
  const guess = (id: number, back: number | null | undefined) => {
    const returns = { ...state.returns };
    if (back === undefined) delete returns[id];
    else returns[id] = back;
    set({ ...state, returns });
  };
  return (
    <>
      <h3 className="section-title">Blessures</h3>
      <div className="panel">
        {data.injured.map((inj) => {
          const p = byId.get(inj.player_id);
          if (!p) return null;
          const chosen = inj.guessed ? (inj.back ?? "niet") : null;
          return (
            <div key={inj.player_id} className="gs-injury">
              <div>
                <Dot p={p} />
                <b>{p.name}</b>
                {p.club && <span className="club-label">{p.club}</span>}
              </div>
              {assumption(p.availability) && (
                <small className="faint" style={{ display: "block" }}>Model: {assumption(p.availability)}</small>
              )}
              <div className="chips gs-chips" role="group" aria-label={`${p.name}: terug in ronde`}>
                <span className="gs-chips-label">Terug in ronde</span>
                {rounds.map((r) => (
                  <button key={r} className="chip" aria-pressed={chosen === r}
                          onClick={() => guess(inj.player_id, chosen === r ? undefined : r)}>
                    {r}
                  </button>
                ))}
                <button className="chip" aria-pressed={chosen === "niet"}
                        onClick={() => guess(inj.player_id, chosen === "niet" ? undefined : null)}>
                  niet
                </button>
              </div>
              {inj.guessed && (
                <small className="faint">
                  jouw schatting ·{" "}
                  <button className="linklike" style={{ fontSize: 13 }} onClick={() => guess(inj.player_id, undefined)}>
                    Model aanhouden
                  </button>
                </small>
              )}
            </div>
          );
        })}
      </div>
    </>
  );
}

function swapsText(plan: CalcPlan, byId: Map<number, CalcPlayer>, round: number): string {
  const name = (id: number) => byId.get(id)?.name ?? "?";
  const text = plan.swaps.map((s) => `${name(s.out)} → ${name(s.in)}`).join(", ");
  const later = [...new Set(plan.swaps.map((s) => s.round).filter((r) => r !== round))];
  return later.length ? `${text} (ronde ${later.join(" en ")})` : text;
}

function Compare({ data, byId, state, set }: {
  data: Plan; byId: Map<number, CalcPlayer>; state: PlanState; set: (s: PlanState) => void;
}) {
  const qc = useQueryClient();
  const search = useMutation({
    mutationFn: async () =>
      unwrap(await api.POST("/api/team/golden-subs/search", { body: { returns: state.returns } })),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["golden-sub-plan"] }),
  });
  const guessed = Object.keys(state.returns).length > 0;
  const rows: { key: string; label: string; detail?: string; gain: number; plan?: CalcPlan; mine?: boolean }[] = [
    { key: "keep", label: "Houden", gain: 0 },
  ];
  if (data.gain_points !== null) rows.push({ key: "mine", label: "Jouw plan", gain: data.gain_points, mine: true });
  const many = (kind: string) => data.compare.filter((c) => c.kind === kind).length > 1;
  for (const c of data.compare) {
    if (c.kind === "search" && !c.fresh && !guessed) continue; // made for guesses since cleared
    const name = c.kind === "advice" ? "Advies" : "Met jouw schattingen";
    rows.push({
      key: `${c.kind}${c.rank}`,
      label: many(c.kind) ? `${name} ${c.rank}` : name,
      detail: c.swaps.length ? swapsText(c, byId, data.round) : "houden is het beste",
      gain: c.gain_points,
      plan: c,
    });
  }
  rows.sort((a, b) => b.gain - a.gain);
  const load = (c: CalcPlan) =>
    set({ ...state, outs: c.swaps.map((s) => s.out), ins: c.swaps.map((s) => s.in) });
  const queued = data.search?.status === "queued" && data.search.fresh;
  const found = data.search?.status === "done" && data.search.fresh;
  return (
    <>
      <h3 className="section-title">
        Vergelijking{guessed && <span className="gs-sub"> · onder jouw schattingen</span>}
      </h3>
      <div className="panel gs-compare">
        {rows.map((r) => {
          const stale = r.plan?.kind === "search" && !r.plan.fresh;
          const canLoad = !!r.plan && r.plan.loadable && r.plan.swaps.length > 0 && !stale;
          const body = (
            <>
              <span className={stale ? "faint" : undefined}>
                {r.mine ? <b>{r.label}</b> : r.label}
                {r.detail && <small className="faint"> · {r.detail}</small>}
                {stale && <small className="faint"> · opnieuw zoeken</small>}
              </span>
              <span className={`num${r.mine ? " gs-mine" : ""}`}>
                {r.gain > 0 ? "+" : ""}{num(r.gain, 0)}
                {canLoad && <span className="gs-chev" aria-hidden="true">›</span>}
              </span>
            </>
          );
          return canLoad ? (
            <button key={r.key} className="gs-cmp" onClick={() => load(r.plan!)} aria-label={`${r.label} laden: ${r.detail}`}>
              {body}
            </button>
          ) : (
            <div key={r.key} className="gs-cmp">{body}</div>
          );
        })}
        {queued ? (
          <p className="muted" aria-busy="true" style={{ margin: "10px 0 0" }}>Zoekt… meestal binnen een minuut</p>
        ) : found ? null : (
          <>
            <button className="btn secondary" style={{ marginTop: 10 }} disabled={!guessed || search.isPending}
                    onClick={() => search.mutate()}>
              Zoek de beste met mijn schattingen
            </button>
            {!guessed && <small className="faint">Kies eerst een terugkeerronde bij een blessure.</small>}
            {data.search?.status === "failed" && data.search.fresh && (
              <small className="faint">Zoeken lukte niet, probeer het opnieuw.</small>
            )}
          </>
        )}
        {search.error && <p className="notice error" role="alert">{search.error.message}</p>}
      </div>
    </>
  );
}

function Verdict({ data, byId, busy, stale }: { data: Plan; byId: Map<number, CalcPlayer>; busy: boolean; stale: boolean }) {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const [confirming, setConfirming] = useState(false);
  const done = useMutation({
    mutationFn: async () =>
      unwrap(await api.POST("/api/team/golden-subs/done", { body: { outs: data.outs, ins: data.ins } })),
    onSuccess: (week) => {
      qc.setQueryData(["week"], week);
      navigate("/");
    },
  });
  const bonus = data.subs_left * data.bonus;
  const totals = (
    <div className="gs-tot">
      {data.plan_points !== null && <>Plan {num(data.plan_points, 0)} · </>}
      Houden {num(data.keep_points, 0)} (incl. {bonus} bonus)
    </div>
  );
  const name = (id: number) => byId.get(id)?.name ?? "?";
  let main;
  if (data.issues.length) {
    main = <div className="gs-issue" role="alert">{data.issues[0]}</div>;
  } else if (!data.outs.length) {
    main = <div className="gs-hint">Kies wie eruit gaat</div>;
  } else if (!data.complete) {
    main = <div className="gs-hint">Kies wie erin komt: {places(data.open)}</div>;
  } else {
    const gain = data.gain_points ?? 0;
    main = (
      <div className={`gs-gain${gain > 0 ? "" : " neg"}`}>
        {gain > 0 ? "+" : ""}{num(gain, 0)}{" "}
        <small>{gain > 0 ? "punten boven houden" : "punten · Houden is beter"}</small>
      </div>
    );
  }
  return (
    <div className={`gs-verdict${busy ? " busy" : ""}`}>
      <div aria-live="polite">
        {main}
        {totals}
        {stale && <small className="faint">Niet bijgewerkt</small>}
        {busy && <span className="sr-only">Rekenen…</span>}
      </div>
      {data.complete && !data.issues.length && (
        confirming ? (
          <div role="group" aria-label="Wissels vastleggen">
            <p style={{ margin: "6px 0 0" }}>
              <b>{data.outs.map(name).join(", ")} → {data.ins.map(name).join(", ")} vastleggen?</b>
            </p>
            <p className="gs-tot" style={{ margin: "2px 0 0" }}>
              Kost {data.outs.length} gouden {data.outs.length === 1 ? "wissel" : "wissels"} ({data.outs.length * data.bonus} bonus).
              Je selectie wordt bijgewerkt; een sync vanaf Scorito gaat voor.
            </p>
            <div className="btn-row" style={{ marginTop: 8 }}>
              <button className="btn secondary" onClick={() => setConfirming(false)}>Annuleren</button>
              <button className="btn" disabled={done.isPending} onClick={() => done.mutate()}>
                {done.isPending ? "Opslaan…" : "Vastleggen"}
              </button>
            </div>
          </div>
        ) : (
          <button className="btn secondary gs-done" onClick={() => setConfirming(true)}>Ik heb dit gedaan</button>
        )
      )}
      {done.error && <p className="notice error" role="alert">{done.error.message}</p>}
    </div>
  );
}
