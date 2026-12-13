import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useRef, useState } from "react";
import type { ReactNode } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";

import type { MarketPlayer } from "../api/client";
import { api, unwrap } from "../api/client";
import { useMe, useRuleset, useWeek } from "../api/hooks";
import { EmptyShirt, Shirt } from "../components/Shirt";
import { POSITION_LABEL, price, stamp } from "../format";
import { fold, surname } from "../lineup";

/** Picks not saved yet, kept in this browser so they survive leaving the page (to look
 * up the squad in the Scorito app, say, while the phone drops the tab) for a week. */
const DRAFT_DAYS = 7;
type Draft = { at: string; players: MarketPlayer[] };
const draftKey = (userId: number) => `ts.picker.${userId}`;

export function readDraft(userId: number, now = Date.now()): Draft | null {
  try {
    const draft = JSON.parse(localStorage.getItem(draftKey(userId)) ?? "null") as Draft | null;
    if (!draft?.players?.length || now - new Date(draft.at).getTime() > DRAFT_DAYS * 86_400_000) return null;
    return draft;
  } catch {
    return null;
  }
}

export function writeDraft(userId: number, players: MarketPlayer[] | null) {
  try {
    if (players) localStorage.setItem(draftKey(userId), JSON.stringify({ at: new Date().toISOString(), players }));
    else localStorage.removeItem(draftKey(userId));
  } catch {
    // No storage (private mode): the picks just live as long as the page.
  }
}

const ORDER = ["GK", "DEF", "MID", "FWD"];
const PLURAL: Record<string, string> = { GK: "Keepers", DEF: "Verdedigers", MID: "Middenvelders", FWD: "Aanvallers" };
const ONE: Record<string, string> = { GK: "Keeper", DEF: "Verdediger", MID: "Middenvelder", FWD: "Aanvaller" };

/** "FC Utrecht" -> "Utrecht", so the tiles stay short. */
export const clubLabel = (p: MarketPlayer) => (p.club_name || p.club).replace(/^(FC|SC|sc)\s+/, "");

type Sheet = { club: string } | { position: string } | null;

/** The squad picker for friends who only use the Scorito app (docs/web.md). Tick players
 * per club, or tap an empty shirt on the pitch for one position, or search by name. The
 * shape comes from /api/ruleset; prices are shown but not checked (they moved after the lock). */
export function Picker() {
  const rules = useRuleset();
  const week = useWeek();
  const me = useMe().data;
  const userId = me?.user_id;
  const reads = !!me?.reads_screenshots;
  const navigate = useNavigate();
  // From "aanpassen" on the weekly rebuild: these 18 become the base it counts from (R3).
  const [params] = useSearchParams();
  const asBase = params.get("herbouw") === "1";
  const qc = useQueryClient();
  const [chosen, setChosen] = useState<Map<number, MarketPlayer>>(new Map());
  const [seeded, setSeeded] = useState(false);
  const [restored, setRestored] = useState<string | null>(null);
  const [q, setQ] = useState("");
  const [sheet, setSheet] = useState<Sheet>(null);

  // Start from the picks not saved yet, else the current squad, when there is one.
  const squad = (): Map<number, MarketPlayer> =>
    new Map((week.data?.recommendation?.players ?? []).map((p) => [p.player_id, {
      player_id: p.player_id, name: p.name, club: p.club ?? "", club_name: "", position: p.position, price: 0,
    }]));  // prettier-ignore
  useEffect(() => {
    if (seeded || !week.data || userId === undefined) return;
    const draft = readDraft(userId);
    if (draft) {
      setChosen(new Map(draft.players.map((p) => [p.player_id, p])));
      setRestored(draft.at);
    } else {
      setChosen(squad());
    }
    setSeeded(true);
  }, [week.data, userId, seeded]);

  // The whole market (some 500 players) at once: the clubs, the sheets and the search
  // all work from it.
  const market = useQuery({
    queryKey: ["players"],
    queryFn: async () => unwrap(await api.GET("/api/players")),
    staleTime: 10 * 60_000,
  });
  const clubs = useMemo(() => {
    const out = new Map<string, MarketPlayer>();
    for (const p of market.data ?? []) if (!out.has(p.club)) out.set(p.club, p);
    return [...out.values()].sort((a, b) => clubLabel(a).localeCompare(clubLabel(b)));
  }, [market.data]);

  const counts = useMemo(() => {
    const c: Record<string, number> = {};
    for (const p of chosen.values()) c[p.position] = (c[p.position] ?? 0) + 1;
    return c;
  }, [chosen]);
  const need = rules.data?.positions ?? {};
  const size = rules.data?.squad_size ?? 18;
  const complete =
    !!rules.data &&
    chosen.size === rules.data.squad_size &&
    Object.entries(need).every(([pos, n]) => counts[pos] === n);

  const save = useMutation({
    mutationFn: async () =>
      unwrap(await api.POST("/api/team/squad", { body: { player_ids: [...chosen.keys()], rebuild_base: asBase } })),
    onSuccess: (week) => {
      if (userId !== undefined) writeDraft(userId, null);
      qc.setQueryData(["week"], week);
      qc.invalidateQueries({ queryKey: ["me"] });
      navigate("/");
    },
  });

  const toggle = (p: MarketPlayer) => {
    const next = new Map(chosen);
    if (next.has(p.player_id)) next.delete(p.player_id);
    else if ((counts[p.position] ?? 0) < (need[p.position] ?? 0)) next.set(p.player_id, p);
    setChosen(next);
    if (userId !== undefined) writeDraft(userId, [...next.values()]);
  };

  const startOver = () => {
    if (userId !== undefined) writeDraft(userId, null);
    setChosen(squad());
    setRestored(null);
  };

  const row = (p: MarketPlayer, sub: string) => (
    <PickRow key={p.player_id} p={p} sub={sub} on={chosen.has(p.player_id)}
             full={(counts[p.position] ?? 0) >= (need[p.position] ?? 0)} onToggle={() => toggle(p)} />
  );
  const found = q.trim()
    ? (market.data ?? []).filter((p) => fold(`${p.name} ${p.club} ${p.club_name ?? ""}`).includes(fold(q.trim()))).slice(0, 40)
    : null;

  return (
    <>
      <p><Link to="/">‹ Terug</Link></p>
      <h1>Jouw selectie</h1>
      <p className="muted">Kies de {size} spelers die je in Scorito hebt: tik een club en vink ze aan.</p>
      {asBase && (
        <p className="faint">Met deze {size} vergelijkt TopScout de vrije wissels van deze ronde.</p>
      )}
      {reads && !restored && chosen.size === 0 && (
        <Link className="btn secondary" to={asBase ? "/selectie/screenshot?herbouw=1" : "/selectie/screenshot"} style={{ marginTop: 10 }}>
          Sneller: screenshots uit de Scorito-app
        </Link>
      )}
      {restored && (
        <p className="faint">
          Je keuze van {stamp(restored)} staat nog klaar.{" "}
          <button className="linklike" onClick={startOver}>Opnieuw beginnen</button>
        </p>
      )}

      <div className="tally" role="group" aria-label="Per positie">
        {ORDER.filter((pos) => pos in need).map((pos) => (
          <div key={pos} className={counts[pos] === need[pos] ? "full" : ""}>
            <small>{POSITION_LABEL[pos]}</small>
            <b>{counts[pos] ?? 0}/{need[pos]}</b>
            <span className="bar"><i style={{ width: `${(100 * (counts[pos] ?? 0)) / need[pos]}%` }} /></span>
          </div>
        ))}
      </div>

      <label htmlFor="q" className="sr-only">Zoek op naam</label>
      <input id="q" type="search" value={q} onChange={(e) => setQ(e.target.value)}
             placeholder="Of zoek op naam" autoComplete="off" />
      {found ? (
        <ul className="lineup" aria-live="polite">
          {found.map((p) => row(p, `${POSITION_LABEL[p.position]} · ${clubLabel(p)} · ${price(p.price)}`))}
          {found.length === 0 && <li className="faint" style={{ padding: 12 }}>Niemand gevonden.</li>}
        </ul>
      ) : (
        <div className="club-grid" role="group" aria-label="Clubs">
          {clubs.map((c) => {
            const n = [...chosen.values()].filter((p) => p.club === c.club).length;
            return (
              <button key={c.club} className={`club-tile${n ? " has" : ""}`} onClick={() => setSheet({ club: c.club })}
                      aria-label={n ? `${clubLabel(c)}, ${n} gekozen` : clubLabel(c)}>
                <Shirt club={c.club} size={34} />
                <span className="label">{clubLabel(c)}</span>
                {n > 0 && <span className="count" aria-hidden="true">{n}</span>}
              </button>
            );
          })}
          {market.isPending && <p className="faint">Clubs laden…</p>}
        </div>
      )}

      <div className="pitch-head">
        <h2 className="section-title" style={{ margin: 0 }}>Je selectie</h2>
        <span className="faint num" role="status">{chosen.size} van {size}</span>
      </div>
      <div className="pitch squad">
        {[...ORDER].reverse().filter((pos) => pos in need).map((pos) => {
          const mine = [...chosen.values()].filter((p) => p.position === pos)
            .sort((a, b) => a.name.localeCompare(b.name));
          const open = Math.max(0, need[pos] - mine.length);
          return (
            <div key={pos}>
              <div className="line-label">{PLURAL[pos]} <span>{mine.length}/{need[pos]}</span></div>
              <div className="pitch-line">
                {mine.map((p) => (
                  <button key={p.player_id} className="token" aria-label={`${p.name}, ${p.club}: ${PLURAL[pos].toLowerCase()} bekijken`}
                          onClick={() => setSheet({ position: pos })}>
                    <span className="kit"><Shirt club={p.club} size={40} /></span>
                    <span className="tag-name">{surname(p.name)}</span>
                  </button>
                ))}
                {Array.from({ length: open }, (_, i) => (
                  <button key={`open${i}`} className="token empty" aria-label={`${ONE[pos]} kiezen`}
                          onClick={() => setSheet({ position: pos })}>
                    <span className="kit"><EmptyShirt size={40} /></span>
                    <span className="tag-name">{ONE[pos].slice(0, 3).toUpperCase()}</span>
                  </button>
                ))}
              </div>
            </div>
          );
        })}
      </div>

      <div className="sticky-bar stack">
        {save.error && <p className="notice error" role="alert">{save.error.message}</p>}
        <button className="btn" disabled={!complete || save.isPending} onClick={() => save.mutate()}>
          {complete ? (save.isPending ? "Opslaan…" : "Selectie opslaan") : `Nog ${Math.max(0, size - chosen.size)} te kiezen`}
        </button>
      </div>

      {sheet && "club" in sheet && (() => {
        const players = (market.data ?? []).filter((p) => p.club === sheet.club);
        const first = players[0] ?? clubs.find((c) => c.club === sheet.club);
        const n = [...chosen.values()].filter((p) => p.club === sheet.club).length;
        return (
          <PickSheet title={first ? clubLabel(first) : sheet.club} sub={`${n} gekozen · ${chosen.size} van ${size} in totaal`}
                     onClose={() => setSheet(null)}>
            {ORDER.map((pos) => {
              const here = players.filter((p) => p.position === pos);
              return here.length > 0 && (
                <section key={pos}>
                  <h3 className="section-title group">{PLURAL[pos]}<span>jij {counts[pos] ?? 0}/{need[pos]}</span></h3>
                  <ul className="lineup">{here.map((p) => row(p, price(p.price)))}</ul>
                </section>
              );
            })}
          </PickSheet>
        );
      })()}
      {sheet && "position" in sheet && (
        <PositionSheet position={sheet.position} market={market.data ?? []} need={need[sheet.position] ?? 0}
                       mine={[...chosen.values()].filter((p) => p.position === sheet.position)
                         .sort((a, b) => a.name.localeCompare(b.name))}
                       row={row} onClose={() => setSheet(null)} />
      )}
    </>
  );
}

function PickRow({ p, sub, on, full, onToggle }: {
  p: MarketPlayer; sub: string; on: boolean; full: boolean; onToggle: () => void;
}) {
  return (
    <li className="pick">
      <span className="name">{p.name}<small>{sub}</small></span>
      <button className={on ? "on" : ""} disabled={!on && full} onClick={onToggle}
              aria-label={on ? `${p.name} verwijderen` : `${p.name} toevoegen`}>
        {on ? "✓" : "+"}
      </button>
    </li>
  );
}

/** One position, from an empty (or filled) shirt on the pitch: yours first, then the
 * players per club, with the clubs as a filter. */
function PositionSheet({ position, market, mine, need, row, onClose }: {
  position: string; market: MarketPlayer[]; mine: MarketPlayer[]; need: number;
  row: (p: MarketPlayer, sub: string) => ReactNode; onClose: () => void;
}) {
  const [club, setClub] = useState<string | null>(null);
  const here = market.filter((p) => p.position === position);
  const clubs = [...new Map(here.map((p) => [p.club, p])).values()]
    .sort((a, b) => clubLabel(a).localeCompare(clubLabel(b)));
  const full = mine.length >= need ? " · vol: haal er eerst één weg" : "";
  return (
    <PickSheet title={`${ONE[position]} kiezen`} sub={`Je hebt er ${mine.length} van de ${need}${full}`} onClose={onClose}
               filter={
                 <div className="chips" role="group" aria-label="Club">
                   <button className="chip" aria-pressed={club === null} onClick={() => setClub(null)}>Alle</button>
                   {clubs.map((c) => (
                     <button key={c.club} className="chip" aria-pressed={club === c.club}
                             onClick={() => setClub(club === c.club ? null : c.club)}>{c.club}</button>
                   ))}
                 </div>
               }>
      {club === null && mine.length > 0 && (
        <section>
          <h3 className="section-title group">Jouw {PLURAL[position].toLowerCase()}</h3>
          <ul className="lineup">{mine.map((p) => row(p, clubLabel(p)))}</ul>
        </section>
      )}
      {clubs.filter((c) => club === null || c.club === club).map((c) => (
        <section key={c.club}>
          <h3 className="section-title group">{clubLabel(c)}</h3>
          <ul className="lineup">{here.filter((p) => p.club === c.club).map((p) => row(p, price(p.price)))}</ul>
        </section>
      ))}
    </PickSheet>
  );
}

/** A sheet from the bottom over the picker: Escape or the backdrop closes it, and the
 * focus goes back to the club or shirt that opened it. */
export function PickSheet({ title, sub, filter, onClose, children }: {
  title: string; sub: string; filter?: ReactNode; onClose: () => void; children: ReactNode;
}) {
  const close = useRef<HTMLButtonElement>(null);
  const latest = useRef(onClose);
  latest.current = onClose;
  useEffect(() => {
    const opener = document.activeElement as HTMLElement | null;
    const overflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    close.current?.focus();
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && latest.current();
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("keydown", onKey);
      document.body.style.overflow = overflow;
      opener?.focus();
    };
  }, []);
  return (
    <div className="picksheet-backdrop" onClick={(e) => e.target === e.currentTarget && onClose()}>
      <div className="picksheet" role="dialog" aria-modal="true" aria-labelledby="picksheet-title">
        <div className="picksheet-head">
          <div>
            <h2 id="picksheet-title">{title}</h2>
            <p className="faint" style={{ margin: 0 }}>{sub}</p>
          </div>
          <button ref={close} className="picksheet-close" aria-label="Sluiten" onClick={onClose}>✕</button>
        </div>
        {filter}
        <div className="picksheet-body">{children}</div>
        <div className="picksheet-foot"><button className="btn" onClick={onClose}>Klaar</button></div>
      </div>
    </div>
  );
}
