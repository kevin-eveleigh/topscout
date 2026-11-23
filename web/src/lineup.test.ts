// The editor's swap rule and the differences with the advice in words (docs/web.md,
// "Jouw opstelling").
import { describe as group, expect, it } from "vitest";

import type { Schemas } from "./api/client";

import type { LineupPlayer, Roles } from "./lineup";
import { compare, describe, formation, fromRead, surname, swap } from "./lineup";

const BOUNDS = { GK: [1, 1], DEF: [3, 5], MID: [2, 5], FWD: [1, 4] } as Record<string, [number, number]>;

// 2 GK, 5 DEF, 6 MID, 5 FWD; the advice: 1 GK, 4 DEF, 3 MID, 3 FWD in the XI.
const SPEC: [number, string, string, "xi" | "bench" | "tribune"][] = [
  [1, "Stijn van Gassel", "GK", "xi"], [2, "Jari De Busser", "GK", "tribune"],
  [3, "Mateo Chávez", "DEF", "xi"], [4, "Ryan Flamingo", "DEF", "xi"], [5, "Anel Ahmedhodžić", "DEF", "xi"],
  [6, "Josip Šutalo", "DEF", "xi"], [7, "Lewis Schouten", "DEF", "bench"],
  [8, "Guus Til", "MID", "xi"], [9, "Quinten Timber", "MID", "xi"], [10, "Kenneth Taylor", "MID", "xi"],
  [11, "Tjaronn Chery", "MID", "bench"], [12, "Sem Steijn", "MID", "bench"], [13, "Ruben van Bommel", "MID", "tribune"],
  [14, "Ricardo Pepi", "FWD", "xi"], [15, "Troy Parrott", "FWD", "xi"], [16, "Thom van Bergen", "FWD", "xi"],
  [17, "Victor Edvardsen", "FWD", "bench"], [18, "Mika Godts", "FWD", "tribune"],
];
const players: LineupPlayer[] = SPEC.map(([id, name, position, role]) => ({
  player_id: id, name, club: null, position, role, captain: id === 14, advice_role: role,
  advice_captain: id === 14, xp: 40,
}));
const advice: Roles = Object.fromEntries(SPEC.map(([id, , , role]) => [id, role]));

group("swap", () => {
  it("swaps an XI player with a bench player of another line", () => {
    const r = swap(players, advice, 10, 7, BOUNDS); // Taylor (MID) for Schouten (DEF)
    expect("roles" in r && r.roles[10]).toBe("bench");
    expect("roles" in r && formation(players, r.roles)).toBe("5-2-3");
  });

  it("refuses a second keeper in the XI, with the reason", () => {
    expect(swap(players, advice, 10, 2, BOUNDS)).toEqual({ why: "Dan 2 keepers in de basis" });
  });

  it("refuses a lineup without a keeper", () => {
    expect(swap(players, advice, 1, 11, BOUNDS)).toEqual({ why: "Dan geen keeper in de basis" });
  });

  it("refuses dropping below the minimum of a line", () => {
    const r = swap(players, advice, 3, 11, BOUNDS); // a DEF out for a MID: still 3 DEF, fine
    expect("roles" in r).toBe(true);
    const r2 = "roles" in r ? swap(players, r.roles, 4, 12, BOUNDS) : r; // another DEF out: 2
    expect(r2).toEqual({ why: "Dan 2 verdedigers in de basis" });
  });
});

group("differences", () => {
  it("is the advice when nothing changed", () => {
    const cmp = compare(players, advice, 14, { home: 2, away: 1 }, { home: 2, away: 1 }, true);
    expect(cmp.same).toBe(true);
    expect(describe(cmp)).toEqual([]);
  });

  it("names a swap once, the captain and the prediction", () => {
    const swapped = { ...advice, 11: "xi", 10: "bench" } as Roles;
    const cmp = compare(players, swapped, 8, { home: 1, away: 1 }, { home: 2, away: 1 }, true);
    expect(cmp.same).toBe(false);
    expect(describe(cmp)).toEqual([
      { label: "Basis", mine: "Chery", advice: "Taylor" },
      { label: "Kapitein", mine: "Til", advice: "Pepi" },
      { label: "Voorspelling", mine: "1-1", advice: "2-1" },
    ]);
  });

  it("ignores the prediction without a match of the week", () => {
    const cmp = compare(players, advice, 14, { home: 1, away: 1 }, null, false);
    expect(cmp.same).toBe(true);
  });

  it("names a bench change between bench and tribune", () => {
    const moved = { ...advice, 13: "bench", 12: "tribune" } as Roles;
    const cmp = compare(players, moved, 14, null, null, false);
    expect(describe(cmp)).toEqual([{ label: "Bank", mine: "van Bommel", advice: "Steijn" }]);
  });

  it("takes the surname as on a shirt", () => {
    expect(surname("Stijn van Gassel")).toBe("van Gassel");
    expect(surname("Pepi")).toBe("Pepi");
  });
});

group("fromRead (a round's lineup from Scorito screenshots)", () => {
  const SECTION = { xi: "basis", bench: "bank", tribune: "tribune" } as const;
  // What the screenshots show: the advice, but Chery in the XI for Taylor, Parrott captain.
  const shown: Roles = { ...advice, 10: "bench", 11: "xi" };
  const market = (p: LineupPlayer) => ({ player_id: p.player_id, name: p.name, club: "PSV", club_name: "PSV", position: p.position, price: 0 });
  const tiles = (): Schemas["ReadPlayer"][] => players.map((p) => ({
    name: surname(p.name), position: p.position, club: "PSV", section: SECTION[shown[p.player_id]],
    captain: p.player_id === 15, status: "ok", player: market(p), candidates: [],
  }));

  it("takes the roles and the captain", () => {
    expect(fromRead(players, tiles(), BOUNDS)).toEqual({ roles: shown, captain: 15 });
  });

  it("settles a namesake and a name the market missed with this round's 18", () => {
    const t = tiles();
    const other = { ...market(players[6]), player_id: 99, name: "Jerdy Schouten" };
    t[6] = { ...t[6], status: "ambiguous", player: null, candidates: [market(players[6]), other] };
    t[4] = { ...t[4], name: "Ahmedhodzic", status: "missing", player: null };
    t[12] = { ...t[12], name: "B0mmel?", status: "missing", player: null }; // the one left over
    expect(fromRead(players, t, BOUNDS)).toEqual({ roles: shown, captain: 15 });
  });

  it("counts a tile on two screenshots once, also when the market wasn't sure", () => {
    const t = tiles();
    const other = { ...market(players[6]), player_id: 99, name: "Jerdy Schouten" };
    t[6] = { ...t[6], status: "ambiguous", player: null, candidates: [market(players[6]), other] };
    expect(fromRead(players, [...t, { ...t[6] }], BOUNDS)).toEqual({ roles: shown, captain: 15 });
  });

  it("lets a sure match go first, before a namesake can take that player", () => {
    const t = tiles();
    // Read first: 'Schouten' with this squad's Schouten and one outside it; later, a sure
    // Schouten tile. The namesake tile is someone outside the squad, so it is refused,
    // and the sure tile keeps its player.
    const outside = { ...market(players[6]), player_id: 99, name: "Jerdy Schouten" };
    const early = { ...t[6], status: "ambiguous" as const, player: null, candidates: [market(players[6]), outside] };
    t[6] = { ...t[6], name: "L. Schouten" }; // the sure one, told apart in the message
    expect(fromRead(players, [early, ...t], BOUNDS)).toEqual({ why: "‘Schouten’ zit niet in je selectie van deze ronde." });
    // Without the extra tile, order doesn't matter.
    expect(fromRead(players, [...t].reverse(), BOUNDS)).toEqual({ roles: shown, captain: 15 });
  });

  it("doesn't match a very short squad surname inside a longer read name", () => {
    const short = players.map((p) => (p.player_id === 18 ? { ...p, name: "Ro" } : p));
    const t = tiles();
    t[17] = { ...t[17], name: "Romero", status: "missing", player: null };
    t[16] = { ...t[16], name: "Edvardsn", status: "missing", player: null }; // two open: no "one left"
    expect("why" in fromRead(short, t, BOUNDS)).toBe(true);
  });

  it("says who is not in this round's squad, and who is missing", () => {
    const t = tiles();
    t[17] = { ...t[17], name: "Lang", player: { ...market(players[17]), player_id: 77, name: "Noa Lang" } };
    expect(fromRead(players, t, BOUNDS)).toEqual({ why: "‘Lang’ zit niet in je selectie van deze ronde." });
    // A golden sub not entered yet: read for sure as a namesake outside these 18 is not
    // matched to the squad's own Pepi by surname.
    const sold = tiles();
    sold[13] = { ...sold[13], player: { ...market(players[13]), player_id: 88, name: "Sergiño Pepi" } };
    expect(fromRead(players, sold, BOUNDS)).toEqual({ why: "‘Pepi’ zit niet in je selectie van deze ronde." });
    expect(fromRead(players, tiles().slice(0, 16), BOUNDS))
      .toEqual({ why: "Niet iedereen staat op de screenshots: Edvardsen, Godts ontbreken." });
  });

  it("refuses the wrong counts or formation, and leaves an unread captain open", () => {
    const t = tiles();
    t[1] = { ...t[1], section: "basis" }; // a second keeper in the XI, one too many
    expect("why" in fromRead(players, t, BOUNDS)).toBe(true);
    const swapped = tiles();
    swapped[1] = { ...swapped[1], section: "basis" };
    swapped[0] = { ...swapped[0], section: "tribune" }; // keeper for keeper: still legal
    swapped[14] = { ...swapped[14], captain: false };
    const r = fromRead(players, swapped, BOUNDS);
    expect("roles" in r && r.roles[2]).toBe("xi");
    expect("roles" in r && r.captain).toBe(null);
    const two = tiles();
    two[1] = { ...two[1], section: "basis" };
    two[13] = { ...two[13], section: "tribune" }; // two keepers for a striker
    expect(fromRead(players, two, BOUNDS)).toEqual({ why: "Deze opstelling past niet in een toegestane formatie." });
  });
});
