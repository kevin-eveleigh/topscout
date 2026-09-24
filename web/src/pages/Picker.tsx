import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";

import type { MarketPlayer } from "../api/client";
import { api, unwrap } from "../api/client";
import { useRuleset, useWeek } from "../api/hooks";
import { POSITION_LABEL, price } from "../format";

/** The squad picker for friends who only use the Scorito app (docs/web.md). The shape
 * comes from /api/ruleset; prices are shown but not checked (they moved after the lock). */
export function Picker() {
  const rules = useRuleset();
  const week = useWeek();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const [chosen, setChosen] = useState<Map<number, MarketPlayer>>(new Map());
  const [seeded, setSeeded] = useState(false);
  const [q, setQ] = useState("");
  const [position, setPosition] = useState<string | null>(null);

  // Start from the current squad, when there is one.
  useEffect(() => {
    if (seeded || !week.data) return;
    const players = week.data.recommendation?.players ?? [];
    if (players.length) {
      setChosen(new Map(players.map((p) => [p.player_id, {
        player_id: p.player_id, name: p.name, club: p.club ?? "", position: p.position, price: 0,
      }])));  // prettier-ignore
    }
    setSeeded(true);
  }, [week.data, seeded]);

  const search = useQuery({
    queryKey: ["players", q, position],
    queryFn: async () =>
      unwrap(await api.GET("/api/players", { params: { query: { q, position: position ?? undefined } } })),
    placeholderData: (prev) => prev,
  });

  const counts = useMemo(() => {
    const c: Record<string, number> = {};
    for (const p of chosen.values()) c[p.position] = (c[p.position] ?? 0) + 1;
    return c;
  }, [chosen]);
  const need = rules.data?.positions ?? {};
  const complete =
    !!rules.data &&
    chosen.size === rules.data.squad_size &&
    Object.entries(need).every(([pos, n]) => counts[pos] === n);

  const save = useMutation({
    mutationFn: async () =>
      unwrap(await api.POST("/api/team/squad", { body: { player_ids: [...chosen.keys()] } })),
    onSuccess: (week) => {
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
  };

  return (
    <>
      <p><Link to="/">‹ Terug</Link></p>
      <h1>Jouw selectie</h1>
      <p className="muted">Kies de 18 spelers die je in Scorito hebt.</p>

      <div className="chips" role="group" aria-label="Positie">
        {Object.entries(need).map(([pos, n]) => (
          <button key={pos} className={`chip ${counts[pos] === n ? "full" : ""}`}
                  aria-pressed={position === pos}
                  onClick={() => setPosition(position === pos ? null : pos)}>
            {pos} {counts[pos] ?? 0}/{n}
          </button>
        ))}
      </div>

      {chosen.size > 0 && (
        <details open={chosen.size < 18}>
          <summary className="faint">{chosen.size} gekozen</summary>
          <ul className="lineup">
            {[...chosen.values()]
              .sort((a, b) => a.position.localeCompare(b.position) || a.name.localeCompare(b.name))
              .map((p) => (
                <li key={p.player_id} className="pick">
                  <span className="name">{p.name}<small>{POSITION_LABEL[p.position]} · {p.club}</small></span>
                  <button className="on" aria-label={`${p.name} verwijderen`} onClick={() => toggle(p)}>✓</button>
                </li>
              ))}
          </ul>
        </details>
      )}

      <label htmlFor="q" style={{ marginTop: 16 }}>Zoek speler of club</label>
      <input id="q" type="search" value={q} onChange={(e) => setQ(e.target.value)}
             placeholder="bijv. Pepi of PSV" autoComplete="off" />
      <ul className="lineup" aria-live="polite">
        {(search.data ?? []).map((p) => {
          const on = chosen.has(p.player_id);
          const full = !on && (counts[p.position] ?? 0) >= (need[p.position] ?? 0);
          return (
            <li key={p.player_id} className="pick">
              <span className="name">
                {p.name}
                <small>{POSITION_LABEL[p.position]} · {p.club} · {price(p.price)}</small>
              </span>
              <button className={on ? "on" : ""} disabled={full}
                      aria-label={on ? `${p.name} verwijderen` : `${p.name} toevoegen`}
                      onClick={() => toggle(p)}>
                {on ? "✓" : "+"}
              </button>
            </li>
          );
        })}
        {search.data?.length === 0 && <li className="faint" style={{ padding: 12 }}>Niemand gevonden.</li>}
      </ul>

      <div className="sticky-bar stack">
        {save.error && <p className="notice error" role="alert">{save.error.message}</p>}
        <button className="btn" disabled={!complete || save.isPending} onClick={() => save.mutate()}>
          {complete ? (save.isPending ? "Opslaan…" : "Selectie opslaan") : `Nog ${Math.max(0, (rules.data?.squad_size ?? 18) - chosen.size)} te kiezen`}
        </button>
      </div>
    </>
  );
}
