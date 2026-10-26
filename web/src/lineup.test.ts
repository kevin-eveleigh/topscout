// The editor's swap rule and the differences with the advice in words (docs/web.md,
// "Jouw opstelling").
import { describe as group, expect, it } from "vitest";

import type { LineupPlayer, Roles } from "./lineup";
import { compare, describe, formation, surname, swap } from "./lineup";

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
