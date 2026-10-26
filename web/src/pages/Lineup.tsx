import { useState } from "react";
import { useNavigate, useParams } from "react-router-dom";

import type { Schemas } from "../api/client";
import { useClearLineup, useLineup, useRuleset, useSaveLineup } from "../api/hooks";
import { Shirt } from "../components/Shirt";
import { ShirtLegend, ShirtRows } from "../components/ShirtRows";
import { stamp } from "../format";
import type { Bounds, LineupPlayer, Role, Roles, Score } from "../lineup";
import { compare, describe, formation, surname, swap } from "../lineup";

type Lineup = Schemas["Lineup"];

const LINES = ["FWD", "MID", "DEF", "GK"] as const;
const POS_ORDER: Record<string, number> = { GK: 0, DEF: 1, MID: 2, FWD: 3 };
const WHERE: Record<Role, string> = {
  xi: "op de bank of tribune",
  bench: "in de basis of op de tribune",
  tribune: "in de basis of op de bank",
};

/** `/opstelling/:ronde` (docs/web.md): what you fielded in a round, on the same pitch as
 * the advice. Deze week edits the coming round in place with the same editor. */
export function LineupPage() {
  const round = Number(useParams().ronde);
  const navigate = useNavigate();
  const lineup = useLineup(Number.isFinite(round) ? round : null);
  const clear = useClearLineup();
  const back = () => (window.history.length > 1 ? navigate(-1) : navigate("/"));
  const data = lineup.data;
  return (
    <>
      <p style={{ margin: "0 0 8px" }}>
        <button className="linklike" style={{ textDecoration: "none", color: "var(--accent)" }} onClick={back}>
          ‹ Terug
        </button>
      </p>
      <h1>Opstelling ronde {Number.isFinite(round) ? round : "?"}</h1>
      {lineup.isPending ? (
        <div aria-busy="true"><div className="skeleton" style={{ height: 320, marginTop: 16 }} /></div>
      ) : !data ? (
        <p className="notice error" role="alert">{lineup.error?.message ?? "Kon deze ronde niet laden."}</p>
      ) : (
        <>
          <p className="muted" style={{ margin: "4px 0 0", fontSize: 14 }}>
            {data.deadline_passed ? "Wat je in Scorito had staan." : "Wat je in Scorito hebt staan."}
            {data.entered && data.updated_at ? (
              <>
                {" "}Ingevuld {stamp(data.updated_at)} ·{" "}
                <button className="linklike" disabled={clear.isPending}
                        onClick={() => clear.mutate(round, { onSuccess: back })}>Wissen</button>
              </>
            ) : data.has_advice ? " Begint bij het advies." : ""}
          </p>
          <LineupEditor key={`${round}-${data.updated_at ?? ""}`} data={data} onDone={back} />
        </>
      )}
    </>
  );
}

/** The editor (C1, owner 2026-10-26): tap a player, then the one to swap him with. A swap
 * keeps 11 / 4 / 3, so only the formation can break: such a partner is greyed with the
 * reason, like a candidate in the golden-sub calculator. */
export function LineupEditor({ data, onDone, onCancel, inTabs = false }: {
  data: Lineup; onDone: () => void; onCancel?: () => void; inTabs?: boolean;
}) {
  const rules = useRuleset();
  const save = useSaveLineup();
  const players = data.players;
  const start = (): Roles =>
    Object.fromEntries(players.map((p) => [p.player_id, (p.role ?? "tribune") as Role]));
  const [roles, setRoles] = useState<Roles>(start);
  const [captain, setCaptain] = useState<number | null>(
    () => players.find((p) => p.captain)?.player_id ?? null,
  );
  const [prediction, setPrediction] = useState<Score | null>(
    () => data.prediction ?? data.advice_prediction ?? (data.match ? { home: 1, away: 1 } : null),
  );
  const [selected, setSelected] = useState<number | null>(null);

  if (players.some((p) => p.role === null)) {
    return <p className="notice warn">Voor deze ronde is er geen advies om van uit te gaan.</p>;
  }
  const bounds = (rules.data?.formation ?? {}) as Bounds;
  const byId = new Map(players.map((p) => [p.player_id, p]));
  const chosen = selected !== null ? byId.get(selected) : undefined;

  // With a player chosen: who he can swap with, and why the others can't.
  const legal = new Set<number>();
  const refused = new Map<string, string[]>();
  if (chosen) {
    for (const p of players) {
      if (roles[p.player_id] === roles[chosen.player_id]) continue;
      const r = swap(players, roles, chosen.player_id, p.player_id, bounds);
      if ("roles" in r) legal.add(p.player_id);
      else refused.set(r.why, [...(refused.get(r.why) ?? []), surname(p.name)]);
    }
  }

  const tap = (id: number) => {
    if (selected === null || selected === id || roles[selected] === roles[id]) {
      setSelected(selected === id ? null : id);
      return;
    }
    const r = swap(players, roles, selected, id, bounds);
    if (!("roles" in r)) return;
    setRoles(r.roles);
    if (captain !== null && r.roles[captain] !== "xi") setCaptain(null);
    setSelected(null);
  };

  const toAdvice = () => {
    setRoles(Object.fromEntries(players.map((p) => [p.player_id, (p.advice_role ?? "tribune") as Role])));
    setCaptain(players.find((p) => p.advice_captain)?.player_id ?? null);
    setPrediction(data.advice_prediction ?? prediction);
    setSelected(null);
  };
  const cmp = compare(players, roles, captain, prediction, data.advice_prediction ?? null, !!data.match);
  const changes = describe(cmp).length;
  const ids = (role: Role) => players.filter((p) => roles[p.player_id] === role).map((p) => p.player_id);
  const submit = () =>
    save.mutate(
      { round: data.round, body: { xi: ids("xi"), bench: ids("bench"), captain_player_id: captain!, prediction } },
      { onSuccess: onDone },
    );
  const token = (p: LineupPlayer, small = false) => (
    <SwapToken key={p.player_id} p={p} small={small} captain={p.player_id === captain}
               diff={roles[p.player_id] !== p.advice_role || (p.player_id === captain) !== p.advice_captain}
               selected={selected === p.player_id} target={legal.has(p.player_id)}
               dim={!!chosen && roles[p.player_id] !== roles[chosen.player_id] && !legal.has(p.player_id)}
               onTap={() => tap(p.player_id)} />
  );
  const group = (role: Role) =>
    players
      .filter((p) => roles[p.player_id] === role)
      .sort((a, b) => POS_ORDER[a.position] - POS_ORDER[b.position] || (b.xp ?? 0) - (a.xp ?? 0));

  return (
    <section>
      <p className="lu-status" role="status">
        {chosen ? (
          <><b>{surname(chosen.name)}</b> wisselen: tik een speler {WHERE[roles[chosen.player_id]]}.</>
        ) : (
          "Tik een speler en dan de speler waarmee je hem wisselt."
        )}
      </p>
      <div className="pitch-head" style={{ marginTop: 8 }}>
        <span className="faint">Amber naam: anders dan het advies</span>
        <span className="faint">Formatie {formation(players, roles)}</span>
      </div>
      <ShirtLegend />
      <div className="pitch">
        {LINES.map((pos) => (
          <div key={pos} className="pitch-line">
            {group("xi").filter((p) => p.position === pos).map((p) => token(p))}
          </div>
        ))}
      </div>
      <div className="dugout">
        <div className="dugout-title">Bank <span>telt 50%</span></div>
        <div className="pitch-line">{group("bench").map((p) => token(p, true))}</div>
        <div className="dugout-title">Tribune</div>
        <div className="pitch-line">{group("tribune").map((p) => token(p, true))}</div>
      </div>
      {chosen && (
        <div className="sheet">
          <b>{chosen.name}</b>
          {roles[chosen.player_id] === "xi" && captain !== chosen.player_id && (
            <button className="chip" onClick={() => { setCaptain(chosen.player_id); setSelected(null); }}>
              Maak kapitein
            </button>
          )}
          <button className="lu-link" onClick={() => setSelected(null)}>Annuleer</button>
        </div>
      )}
      {[...refused].map(([why, names]) => (
        <p key={why} className="faint" style={{ margin: "6px 0 0" }}>{names.join(", ")} kan niet: {why.charAt(0).toLowerCase() + why.slice(1)}.</p>
      ))}
      {data.match && prediction && (
        <>
          <h3 className="section-title">Wedstrijd van de week</h3>
          <div className="panel pred">
            <span>{data.match.home_club}–{data.match.away_club}</span>
            <Stepper label={`Goals ${data.match.home_club}`} value={prediction.home}
                     onChange={(home) => setPrediction({ ...prediction, home })} />
            <span aria-hidden="true">-</span>
            <Stepper label={`Goals ${data.match.away_club}`} value={prediction.away}
                     onChange={(away) => setPrediction({ ...prediction, away })} />
          </div>
        </>
      )}
      <div className={inTabs ? "savebar in-tabs" : "savebar"}>
        {captain === null ? (
          <span className="bad">Kies een kapitein: tik een basisspeler en dan “Maak kapitein”.</span>
        ) : save.error ? (
          <span className="bad" role="alert">{save.error.message}</span>
        ) : (
          <span className="faint">
            {!data.has_advice ? "" : cmp.same ? "Gelijk aan het advies" : `${changes} ${changes === 1 ? "verschil" : "verschillen"} met het advies`}
            {data.has_advice && !cmp.same && (
              <>
                {" · "}
                <button className="linklike" onClick={toAdvice}>terug naar het advies</button>
              </>
            )}
          </span>
        )}
        <div className="btn-row">
          <button className="btn" disabled={captain === null || save.isPending} onClick={submit}>
            {save.isPending ? "Opslaan…" : "Opslaan"}
          </button>
          {onCancel && <button className="btn secondary" onClick={onCancel}>Annuleer</button>}
        </div>
      </div>
    </section>
  );
}

function SwapToken({ p, small, captain, diff, selected, target, dim, onTap }: {
  p: LineupPlayer; small: boolean; captain: boolean; diff: boolean; selected: boolean; target: boolean;
  dim: boolean; onTap: () => void;
}) {
  const cls = ["token", small && "small", diff && "diff", target && "target", dim && "dim"].filter(Boolean).join(" ");
  return (
    <button className={cls} aria-pressed={selected} aria-disabled={dim || undefined} onClick={onTap}
            aria-label={`${p.name}, ${p.club ?? ""}${captain ? ", kapitein" : ""}${diff ? ", anders dan het advies" : ""}`}>
      <span className="kit">
        <Shirt club={p.club} size={small ? 36 : 46} />
        {captain && <span className="cap on-kit" aria-hidden="true">C</span>}
      </span>
      <span className="tag-name">{surname(p.name)}</span>
      <ShirtRows xp={p.xp} start={p.p_start} fixtures={p.fixtures ?? []} vsNormal={p.vs_normal} />
    </button>
  );
}

function Stepper({ label, value, onChange }: { label: string; value: number; onChange: (v: number) => void }) {
  return (
    <span className="stepper" role="group" aria-label={label}>
      <button aria-label="min" disabled={value <= 0} onClick={() => onChange(value - 1)}>−</button>
      <b aria-live="polite">{value}</b>
      <button aria-label="plus" disabled={value >= 20} onClick={() => onChange(value + 1)}>+</button>
    </span>
  );
}

