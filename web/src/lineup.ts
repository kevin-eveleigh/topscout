// What you fielded in Scorito (docs/web.md, "Jouw opstelling"): the swap rule of the
// editor and the differences with the advice, in words.
import type { Schemas } from "./api/client";

export type LineupPlayer = Schemas["LineupPlayer"];
export type Comparison = Schemas["Comparison"];
export type Difference = Schemas["Difference"];
export type Score = Schemas["Score"];
export type Role = "xi" | "bench" | "tribune";
export type Roles = Record<number, Role>;
export type Bounds = Record<string, [number, number]>;

const ONE: Record<string, string> = { GK: "keeper", DEF: "verdediger", MID: "middenvelder", FWD: "aanvaller" };
const MANY: Record<string, string> = { GK: "keepers", DEF: "verdedigers", MID: "middenvelders", FWD: "aanvallers" };

/** "Stijn van Gassel" -> "van Gassel" */
export function surname(name: string): string {
  const parts = name.trim().split(/\s+/);
  return parts.length > 1 ? parts.slice(1).join(" ") : name;
}

/** "Šutalo" is found with "sutalo". */
export const fold = (s: string) => s.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();

function counts(players: { player_id: number; position: string }[], roles: Roles): Record<string, number> {
  const out: Record<string, number> = { GK: 0, DEF: 0, MID: 0, FWD: 0 };
  for (const p of players) if (roles[p.player_id] === "xi") out[p.position] = (out[p.position] ?? 0) + 1;
  return out;
}

/** "4-3-3" */
export function formation(players: { player_id: number; position: string }[], roles: Roles): string {
  const c = counts(players, roles);
  return [c.DEF, c.MID, c.FWD].join("-");
}

/** Swap two players' roles: the new roles, or why it can't ("Dan 2 keepers in de
 * basis"). A swap keeps 11 / 4 / 3, so only the formation can break. */
export function swap(
  players: { player_id: number; position: string }[], roles: Roles, a: number, b: number, bounds: Bounds,
): { roles: Roles } | { why: string } {
  const next: Roles = { ...roles, [a]: roles[b], [b]: roles[a] };
  const c = counts(players, next);
  for (const pos of ["GK", "DEF", "MID", "FWD"]) {
    const [lo, hi] = bounds[pos] ?? [0, 11];
    const n = c[pos];
    if (n < lo || n > hi) {
      return { why: `Dan ${n === 0 ? "geen" : n} ${n === 1 || n === 0 ? ONE[pos] : MANY[pos]} in de basis` };
    }
  }
  return { roles: next };
}

/** The entry against the advice in the server's shape, from the editor's state. */
export function compare(
  players: LineupPlayer[], roles: Roles, captain: number | null, prediction: Score | null,
  advicePrediction: Score | null, hasMatch: boolean,
): Comparison {
  const diffs = players
    .filter((p) => roles[p.player_id] !== p.advice_role || (p.player_id === captain) !== p.advice_captain)
    .map((p) => ({
      player_id: p.player_id, name: p.name, club: p.club, position: p.position,
      role: roles[p.player_id], captain: p.player_id === captain,
      advice_role: p.advice_role ?? "tribune", advice_captain: p.advice_captain,
    }));
  const same = (x: Score | null, y: Score | null) => x?.home === y?.home && x?.away === y?.away;
  const pred = hasMatch && !same(prediction, advicePrediction) ? { mine: prediction, advice: advicePrediction } : null;
  return { same: diffs.length === 0 && pred === null, players: diffs, prediction: pred };
}

const score = (s: Score | null | undefined) => (s ? `${s.home}-${s.away}` : "geen");

/** The differences in words, one per change: "Basis: Chery i.p.v. Taylor",
 * "Kapitein: Til i.p.v. Pepi", "Voorspelling: 1-1 i.p.v. 2-1". */
export function describe(cmp: Comparison): { label: string; mine: string; advice: string | null }[] {
  const out: { label: string; mine: string; advice: string | null }[] = [];
  const ps = cmp.players;
  const name = (p: Difference) => surname(p.name);
  const moved = (role: string) => {
    const into = ps.filter((p) => p.role === role && p.advice_role !== role);
    const from = ps.filter((p) => p.advice_role === role && p.role !== role);
    return { into, from };
  };
  const seen = new Set<number>();
  for (const [role, label] of [["xi", "Basis"], ["bench", "Bank"]] as const) {
    const { into, from } = moved(role);
    const todo = into.filter((p) => !seen.has(p.player_id));
    const gone = from.filter((p) => !seen.has(p.player_id));
    todo.forEach((p, i) => {
      out.push({ label, mine: name(p), advice: gone[i] ? name(gone[i]) : null });
      seen.add(p.player_id);
      if (gone[i]) seen.add(gone[i].player_id);
    });
  }
  const mineCap = ps.find((p) => p.captain);
  const adviceCap = ps.find((p) => p.advice_captain);
  if (mineCap || adviceCap) {
    out.push({ label: "Kapitein", mine: mineCap ? name(mineCap) : "geen", advice: adviceCap ? name(adviceCap) : null });
  }
  if (cmp.prediction) {
    out.push({ label: "Voorspelling", mine: score(cmp.prediction.mine), advice: score(cmp.prediction.advice) });
  }
  return out;
}

type ReadTile = Schemas["ReadPlayer"];
const SECTION_ROLE: Record<string, Role> = { basis: "xi", bank: "bench", tribune: "tribune" };
const names = (xs: string[]) => (xs.length > 3 ? `${xs.slice(0, 3).join(", ")} en nog ${xs.length - 3}` : xs.join(", "));

/** A round's lineup from Scorito screenshots (owner, 2026-11-23): every tile matched to
 * one of this round's 18, which also settles namesakes and most names the market match
 * missed. All or nothing: the roles must cover the 18 with the round's 11 / 4 / 3 and a
 * legal formation, else why not. The captain is null when it wasn't readable. */
export function fromRead(
  players: LineupPlayer[], read: ReadTile[], bounds: Bounds,
): { roles: Roles; captain: number | null } | { why: string } {
  // A tile on two screenshots counts once: the server merges only the sure matches.
  const twice = new Set<string>();
  const tiles = read.filter((t) => {
    if (t.player) return true;
    const key = `${fold(t.name.trim())}|${t.position}|${t.section}`;
    return !twice.has(key) && !!twice.add(key);
  });
  const free = new Map(players.map((p) => [p.player_id, p]));
  const at = new Map<ReadTile, number>();
  const take = (t: ReadTile, id: number) => { at.set(t, id); free.delete(id); };
  // The matches read for sure first, so a namesake can't take one of them; then the only
  // namesake in this squad.
  for (const t of tiles) if (t.player && free.has(t.player.player_id)) take(t, t.player.player_id);
  for (const t of tiles.filter((x) => !at.has(x))) {
    const ids = t.candidates.flatMap((c) => (free.has(c.player_id) ? [c.player_id] : []));
    if (new Set(ids).size === 1) take(t, ids[0]);
  }
  // Else, for a name the market didn't place (a player it did place outside these 18
  // means the squad here is out of date), the surname at that position.
  for (const t of tiles.filter((x) => !at.has(x) && !x.player)) {
    const name = fold(t.name.trim());
    if (name.length < 3) continue;
    const hits = [...free.values()].filter((p) => {
      const own = fold(surname(p.name));
      return p.position === t.position && own.length >= 3 && (own.includes(name) || name.includes(own));
    });
    if (hits.length === 1) take(t, hits[0].player_id);
  }
  // Else the one left: one tile and one player at that position, likewise unplaced.
  const open = tiles.filter((x) => !at.has(x));
  if (open.length === 1 && !open[0].player && free.size === 1 && [...free.values()][0].position === open[0].position) {
    take(open[0], [...free.keys()][0]);
  }

  const strangers = tiles.filter((x) => !at.has(x)).map((t) => `‘${t.name}’`);
  if (strangers.length) {
    return { why: `${names(strangers)} ${strangers.length === 1 ? "zit" : "zitten"} niet in je selectie van deze ronde.` };
  }
  if (free.size) {
    const missing = [...free.values()].map((p) => surname(p.name));
    return { why: `Niet iedereen staat op de screenshots: ${names(missing)} ${missing.length === 1 ? "ontbreekt" : "ontbreken"}.` };
  }
  const roles: Roles = {};
  for (const [t, id] of at) roles[id] = SECTION_ROLE[t.section] ?? "tribune";
  const want = (r: Role) => players.filter((p) => p.role === r).length;
  const got = (r: Role) => Object.values(roles).filter((x) => x === r).length;
  if (got("xi") !== want("xi") || got("bench") !== want("bench")) {
    return { why: `Op de screenshots staan ${got("xi")} in de basis en ${got("bench")} op de bank, niet ${want("xi")} en ${want("bench")}.` };
  }
  const c = counts(players, roles);
  if (!["GK", "DEF", "MID", "FWD"].every((pos) => c[pos] >= (bounds[pos]?.[0] ?? 0) && c[pos] <= (bounds[pos]?.[1] ?? 11))) {
    return { why: "Deze opstelling past niet in een toegestane formatie." };
  }
  const capTile = tiles.find((t) => t.captain && roles[at.get(t)!] === "xi");
  return { roles, captain: capTile ? at.get(capTile)! : null };
}
