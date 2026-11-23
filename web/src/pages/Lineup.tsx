import { useMutation } from "@tanstack/react-query";
import { useState } from "react";
import { useNavigate, useParams } from "react-router-dom";

import type { Schemas } from "../api/client";
import { useClearLineup, useLineup, useMe, useRuleset, useSaveLineup } from "../api/hooks";
import { Shirt } from "../components/Shirt";
import { ShirtLegend, ShirtRows } from "../components/ShirtRows";
import { useElapsed, WaitBar } from "../components/WaitBar";
import { stamp } from "../format";
import type { Bounds, LineupPlayer, Role, Roles, Score } from "../lineup";
import { compare, describe, formation, fromRead, surname, swap } from "../lineup";
import { readScreenshots } from "./ScreenshotImport";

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
  const [filled, setFilled] = useState(false); // roles taken from screenshots, not saved yet
  const [captainRead, setCaptainRead] = useState(true); // the screenshots showed a captain
  const [reading, setReading] = useState(false); // screenshots being read: hold the editor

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
    if (reading) return;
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
    setFilled(false);
  };
  const fill = (r: { roles: Roles; captain: number | null }) => {
    setRoles(r.roles);
    setCaptain(r.captain);
    setCaptainRead(r.captain !== null);
    setSelected(null);
    setFilled(true);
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
      {rules.data && (
        <FromScreenshots round={data.round} players={players} bounds={bounds}
                         filled={filled} hasMatch={!!data.match} captainRead={captainRead}
                         onFill={fill} onReading={setReading} />
      )}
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
                <button className="linklike" disabled={reading} onClick={toAdvice}>terug naar het advies</button>
              </>
            )}
          </span>
        )}
        <div className="btn-row">
          <button className="btn" disabled={captain === null || save.isPending || reading} onClick={submit}>
            {save.isPending ? "Opslaan…" : "Opslaan"}
          </button>
          {onCancel && <button className="btn secondary" onClick={onCancel}>Annuleer</button>}
        </div>
      </div>
    </section>
  );
}

/** The round's lineup from Scorito screenshots (owner, 2026-11-23): read like the squad
 * import, matched to this round's 18 (`fromRead`), and put in the editor, not saved: you
 * check it on the pitch and tap Opslaan. Only where the server reads screenshots. */
function FromScreenshots({ round, players, bounds, filled, hasMatch, captainRead, onFill, onReading }: {
  round: number; players: LineupPlayer[]; bounds: Bounds; filled: boolean; hasMatch: boolean;
  captainRead: boolean; onFill: (r: { roles: Roles; captain: number | null }) => void;
  onReading: (busy: boolean) => void;
}) {
  const reads = !!useMe().data?.reads_screenshots;
  const [why, setWhy] = useState<string | null>(null);
  const [shown, setShown] = useState<number | null>(null); // another round on the screenshots
  const reading = useMutation({
    mutationFn: readScreenshots,
    onMutate: () => onReading(true),
    onSettled: () => onReading(false),
    // The round is the one you are editing (owner, 2026-11-23: the number often isn't on
    // the screenshots); another number read on them is only mentioned.
    onSuccess: (read) => {
      const r = fromRead(players, read.players, bounds);
      if ("why" in r) return setWhy(r.why);
      setShown(read.round !== null && read.round !== round ? read.round : null);
      onFill(r);
    },
  });
  if (!reads) return null;
  if (reading.isPending) return <ReadingInline />;
  const problem = why ?? reading.error?.message;
  return (
    <div className="from-shots">
      {filled && !problem ? (
        <p className={`notice ${shown === null ? "ok" : "warn"}`} role="status">
          Overgenomen uit je screenshots als ronde {round}{captainRead ? "" : "; de kapitein was niet te lezen"}.
          {shown !== null && ` Er stond ronde ${shown} op: klopt dat?`}
          {hasMatch && " De voorspelling staat er niet op: controleer die onderaan."} Controleer het en tik Opslaan.
        </p>
      ) : (
        <p className="faint" style={{ margin: 0 }}>
          Sneller: maak in de Scorito-app screenshots van ronde {round}: het veld, en de bank en tribune.
        </p>
      )}
      <label className="btn secondary">
        {filled ? "Andere screenshots" : "Uit Scorito-screenshots"}
        <input type="file" accept="image/png,image/jpeg,image/webp" multiple className="sr-only"
               onChange={(e) => {
                 const files = [...(e.target.files ?? [])];
                 e.target.value = "";
                 setWhy(null);
                 if (files.length) reading.mutate(files);
               }} />
      </label>
      {problem && <p className="notice error" role="alert">{problem} Je opstelling is niet veranderd.</p>}
    </div>
  );
}

function ReadingInline() {
  const elapsed = useElapsed();
  return (
    <div className="from-shots notice computing" style={{ background: "var(--card)" }}>
      <b>Je screenshots lezen…</b>
      <WaitBar elapsed={elapsed} expected={10} label="Je screenshots lezen" />
      <p className="faint" style={{ margin: 0 }} aria-live="polite">
        {elapsed < 20 ? "Dit duurt zo'n 10 seconden." : "Het duurt wat langer dan normaal. Nog even…"}
      </p>
    </div>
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

