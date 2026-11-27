// What you fielded on the page: the editor's tap-to-swap (C1), the bar under the advice
// pitch and the switch to your own lineup (A2), and "Vorige ronde" against the advice (B2).
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import type { ReactNode } from "react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it } from "vitest";

import type { PlayerLine, Schemas, Week } from "./api/client";
import { LineupEditor } from "./pages/Lineup";
import { GoldenSubs, LastRound, YourLineup } from "./pages/Week";

afterEach(cleanup);

function wrap(ui: ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } });
  qc.setQueryData(["ruleset"], { formation: { GK: [1, 1], DEF: [3, 5], MID: [2, 5], FWD: [1, 4] } });
  return render(
    <QueryClientProvider client={qc}><MemoryRouter>{ui}</MemoryRouter></QueryClientProvider>,
  );
}

const SPEC: [number, string, string, "xi" | "bench" | "tribune"][] = [
  [1, "Stijn van Gassel", "GK", "xi"], [2, "Jari De Busser", "GK", "tribune"],
  [3, "Mateo Chávez", "DEF", "xi"], [4, "Ryan Flamingo", "DEF", "xi"], [5, "Anel Ahmedhodžić", "DEF", "xi"],
  [6, "Josip Šutalo", "DEF", "xi"], [7, "Lewis Schouten", "DEF", "bench"],
  [8, "Guus Til", "MID", "xi"], [9, "Quinten Timber", "MID", "xi"], [10, "Kenneth Taylor", "MID", "xi"],
  [11, "Tjaronn Chery", "MID", "bench"], [12, "Sem Steijn", "MID", "bench"], [13, "Ruben van Bommel", "MID", "tribune"],
  [14, "Ricardo Pepi", "FWD", "xi"], [15, "Troy Parrott", "FWD", "xi"], [16, "Thom van Bergen", "FWD", "xi"],
  [17, "Victor Edvardsen", "FWD", "bench"], [18, "Mika Godts", "FWD", "tribune"],
];

function lineup(): Schemas["Lineup"] {
  return {
    round: 10, deadline_at: "2026-10-30T19:00:00Z", deadline_passed: false, entered: false,
    source: null, updated_at: null, has_advice: true, differences: null,
    players: SPEC.map(([id, name, position, role]) => ({
      player_id: id, name, club: "PSV", position, role, captain: id === 14, advice_role: role,
      advice_captain: id === 14, xp: 40,
    })),
    prediction: { home: 2, away: 1 }, advice_prediction: { home: 2, away: 1 },
    match: { home_club: "PSV", away_club: "AZ", kickoff_at: null },
  };
}

const token = (name: RegExp) => screen.getByRole("button", { name });

describe("the editor (C1)", () => {
  it("swaps two players, greys a partner that breaks the formation, and counts differences", () => {
    wrap(<LineupEditor data={lineup()} onDone={() => {}} />);
    expect(screen.getByText("Gelijk aan het advies")).toBeTruthy();
    fireEvent.click(token(/^Kenneth Taylor/));
    expect(screen.getByRole("status").textContent).toContain("Taylor wisselen");
    expect(screen.getByText("De Busser kan niet: dan 2 keepers in de basis.")).toBeTruthy();
    expect(token(/^Jari De Busser/).getAttribute("aria-disabled")).toBe("true");
    fireEvent.click(token(/^Tjaronn Chery/));
    expect(token(/^Tjaronn Chery/).getAttribute("aria-label")).toContain("anders dan het advies");
    expect(screen.getByText(/1 verschil met het advies/)).toBeTruthy();
  });

  it("needs a captain once the captain leaves the XI", () => {
    wrap(<LineupEditor data={lineup()} onDone={() => {}} />);
    fireEvent.click(token(/^Ricardo Pepi/));
    fireEvent.click(token(/^Victor Edvardsen/));
    expect(screen.getByText(/Kies een kapitein/)).toBeTruthy();
    expect((screen.getByRole("button", { name: "Opslaan" }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(token(/^Guus Til/));
    fireEvent.click(screen.getByRole("button", { name: "Maak kapitein" }));
    expect((screen.getByRole("button", { name: "Opslaan" }) as HTMLButtonElement).disabled).toBe(false);
  });
});

function week(selection: Partial<NonNullable<Week["selection"]>> | null, factor = 2): Week {
  const players = SPEC.map(([id, name, position, role]) => ({
    player_id: id, name, club: "PSV", position, role, captain: id === 14, xp: 40, on_market: true,
    fixtures: [{}], lineup_notes: [],
  }));
  return {
    round: 10, captain_factor: factor,
    recommendation: { id: 1, status: "ok", players, prediction: null, captain_factor: factor },
    selection: selection && {
      status: "submitted", source: "manual", roles_known: true, updated_at: "2026-10-27T20:14:00Z",
      players: players.map((p) => ({
        ...p, role: p.player_id === 11 ? "xi" : p.player_id === 10 ? "bench" : p.role,
        captain: p.player_id === 8,
      })),
      advice_changed: false, ...selection,
    },
  } as unknown as Week;
}

const diff = (id: number, name: string, role: string, adviceRole: string, captain = false, adviceCaptain = false) => ({
  player_id: id, name, club: "PSV", position: "MID", role, captain, advice_role: adviceRole,
  advice_captain: adviceCaptain, points: null, advice_points: null,
});
const differences = {
  same: false, prediction: null,
  players: [diff(11, "Tjaronn Chery", "xi", "bench"), diff(10, "Kenneth Taylor", "bench", "xi"),
            diff(8, "Guus Til", "xi", "xi", true), diff(14, "Ricardo Pepi", "xi", "xi", false, true)],
};

describe("Deze week (A2)", () => {
  it("asks whether the advice stands like this in Scorito", () => {
    wrap(<YourLineup week={week(null)} selected={null} onPick={() => {}} />);
    expect(screen.getByText("Staat dit zo in Scorito?")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Ja, opgesteld" })).toBeTruthy();
    expect(screen.queryByText("Mijn opstelling")).toBeNull();
  });

  it("shows your own lineup on the pitch with its differences", () => {
    wrap(<YourLineup week={week({ matches_recommendation: false, differences })} selected={null} onPick={() => {}} />);
    expect(screen.getByText(/Je stelde anders op: 2 verschillen/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Mijn opstelling" }));
    expect(screen.getByText(/Basis:/).textContent).toBe("Basis: Chery i.p.v. Taylor");
    expect(screen.getByText(/Kapitein:/).textContent).toBe("Kapitein: Til i.p.v. Pepi");
    expect(token(/^Tjaronn Chery/).className).toContain("diff");
  });

  it("compares your lineup with the advice on expected points", () => {
    const withXp = (d: ReturnType<typeof diff>, mine: number, advice: number) =>
      ({ ...d, expected: mine, advice_expected: advice });
    const expected = {
      ...differences,
      players: [withXp(differences.players[0], 38.4, 19.2), withXp(differences.players[1], 21.6, 43.2),
                withXp(differences.players[2], 90.2, 45.1), withXp(differences.players[3], 52, 104)],
      prediction: { mine: { home: 1, away: 1 }, advice: { home: 2, away: 1 }, expected: 22.4, advice_expected: 31.6 },
      expected: { mine: 1004.6, advice: 1043.2 },
    };
    wrap(<YourLineup week={week({ matches_recommendation: false, differences: expected })} selected={null} onPick={() => {}} />);
    expect(screen.getByText(/Je stelde anders op/).textContent).toContain("−38 verwacht");
    fireEvent.click(screen.getByRole("button", { name: "Mijn opstelling" }));
    expect(screen.getByText(/^Verwacht:/).textContent).toBe("Verwacht: jij 1.005, het advies 1.043 · −38");
    expect(screen.getByText("Waar het verschil zit")).toBeTruthy();
    const chery = screen.getByText("Tjaronn Chery").closest("tr")!;
    expect(chery.textContent).toContain("basis38");
    expect(chery.textContent).toContain("bank19");
    expect(screen.getByText("Voorspelling").closest("tr")!.textContent).toBe("Voorspelling1-1222-132");
    expect(screen.queryByText(/Basis:/)).toBeNull();
  });

  it("says when the advice changed after you entered", () => {
    wrap(<YourLineup week={week({ matches_recommendation: false, differences, advice_changed: true })}
                     selected={null} onPick={() => {}} />);
    expect(screen.getByRole("button", { name: "Nieuw advies gebruiken" })).toBeTruthy();
  });

  it("confirms the advice used", () => {
    wrap(<YourLineup week={week({ matches_recommendation: true, differences: { same: true, players: [], prediction: null } })}
                     selected={null} onPick={() => {}} />);
    expect(screen.getByText(/✓ Zo opgesteld in Scorito/)).toBeTruthy();
  });
});

describe("what the lineups said about a player", () => {
  // jsdom has no scrollIntoView; the detail scrolls itself into view when it opens.
  Element.prototype.scrollIntoView = () => {};

  const detail = (id: number, over: Partial<PlayerLine>, factor = 2) => {
    const w = week(null, factor);
    Object.assign(w.recommendation!.players.find((p) => p.player_id === id)!, over);
    const { container } = wrap(<YourLineup week={w} selected={id} onPick={() => {}} />);
    return container.querySelector(".pitch-detail")!;
  };
  const tags = (el: Element) => [...el.querySelectorAll(".tag")].map((t) => t.textContent);
  const note = (kind: string, role: string) => ({ kind, role });

  it("tags a confirmed bench or absence, and a predicted one for a starter only", () => {
    expect(tags(detail(8, { lineup_notes: [note("confirmed", "bench")] }))).toEqual(["op de bank"]);
    cleanup();
    expect(tags(detail(8, { lineup_notes: [note("confirmed", "absent")] }))).toEqual(["niet in de selectie"]);
    cleanup();
    // An XI without its bench says he doesn't start, not that he is out of the squad.
    expect(tags(detail(8, { lineup_notes: [note("confirmed", "not_starting")] }))).toEqual(["niet in de basis"]);
    cleanup();
    expect(tags(detail(8, { lineup_notes: [note("predicted", "not_starting")] }))).toEqual(["bank verwacht"]);
    cleanup();
    expect(tags(detail(8, { lineup_notes: [note("predicted", "absent")] }))).toEqual(["bank verwacht"]);
    cleanup();
    expect(tags(detail(11, { lineup_notes: [note("predicted", "bench")] }))).toEqual([]); // on your bench anyway
    cleanup();
    expect(tags(detail(8, { lineup_notes: [note("predicted", "starting")] }))).toEqual([]);
  });

  it("counts the second match of a double round too", () => {
    const el = detail(8, {
      fixtures: [{ opponent: "AZ", home: true }, { opponent: "GAE", home: false }] as PlayerLine["fixtures"],
      lineup_notes: [note("confirmed", "starting"), note("confirmed", "bench")],
    });
    expect(tags(el)).toEqual(["op de bank", "2 wedstrijden"]);
  });

  // A start chance the lineup or an injury source moved away from his own 80%.
  const breakdown: NonNullable<PlayerLine["breakdown"]> = {
    start_chance: 0.3, sub_chance: 0.4, base_start: 0.8, base_sub: 0.1, pts_start: 30, pts_sub: 8,
    range: [0, 31], decay: 0.9, matches: [], prior_season: null,
    price_prior: { start: 0.6, sub: 0.2, k: 2 }, weighted: { starts: 4, subs: 1, total: 5 },
    rate_k: 4, per_start: { n: 6, parts: [] }, per_sub: { n: 6, parts: [] }, situation: null,
  };

  it("shows the server's ± and names the lineup in the calculation", () => {
    const el = detail(8, {
      xp: 12.3, vs_normal: -0.24, availability: "doubtful", breakdown,
      fixtures: [{ opponent: "AJA", home: false }] as PlayerLine["fixtures"],
      lineup_notes: [note("predicted", "bench")],
    });
    const line = el.querySelector(".matchline")!;
    expect(line.textContent).toBe("Uit tegen AJA−24% t.o.v. normaal");
    expect(line.querySelector("b")!.className).toBe("down");
    expect(el.querySelector(".formula")!.textContent).toContain("→ 30% (twijfelachtig, voorspeld: bank)");
    // The total is the model's xp, as under "Samen", not 30% × 30 + 40% × 8 = 12,2.
    const total = [...el.querySelectorAll(".formula")].at(-1)!;
    expect(total.querySelector("b")!.textContent).toBe("12,3");
  });

  it("counts the captain at the round's factor", () => {
    const captainLine = (el: Element) => [...el.querySelectorAll(".matchline")].at(-1)!.textContent;
    expect(captainLine(detail(14, { xp: 12.3, breakdown }))).toBe("Als kapitein telt hij dubbel24,6");
    cleanup();
    expect(captainLine(detail(14, { xp: 12.3, breakdown }, 3))).toBe("Als superkapitein telt hij ×336,9");
  });

  it("says when no lineup is known yet", () => {
    const el = detail(8, { xp: 12.3, availability: null, breakdown });
    expect(el.querySelector(".formula")!.textContent).toContain("→ 30% (nog geen opstelling bekend)");
  });
});

function last(over: Partial<NonNullable<Week["last_round"]>>): Week {
  return {
    last_round: {
      round: 9, status: "scored", done: true, unconfirmed: false, points_actual: null,
      prediction_points: null, recommended_points: 506, recommended_prediction_points: 0,
      advice: null, entered: false, source: null, differences: null, prediction_points_live: null,
      ...over,
    },
  } as unknown as Week;
}

describe("Vorige ronde (B2)", () => {
  it("asks what you fielded when nothing was entered", () => {
    wrap(<LastRound week={last({})} />);
    expect(screen.getByText(/het advies scoorde/).textContent).toContain("506");
    expect(screen.getByText("Wat stelde jij op?")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Invullen" }).getAttribute("href")).toBe("/opstelling/9");
  });

  it("puts your points next to the advice's, with only the differences", () => {
    wrap(<LastRound week={last({ entered: true, source: "manual", points_actual: 499, prediction_points: 0, differences })} />);
    expect(screen.getByText(/jij scoorde/).textContent).toContain("499");
    expect(screen.getByText("Waar het verschil zat")).toBeTruthy();
    expect(screen.getAllByText("−7").length).toBeGreaterThan(0);
    expect(screen.getByRole("link", { name: "Alle rondes →" }).getAttribute("href")).toBe("/rondes");
  });

  it("says you used the advice", () => {
    wrap(<LastRound week={last({ entered: true, points_actual: 506, prediction_points: 0,
                                 differences: { same: true, players: [], prediction: null } })} />);
    expect(screen.getByText(/je gebruikte het advies/)).toBeTruthy();
  });
});

describe("golden subs being re-solved", () => {
  it("shows the moving bar while the advice is recomputed for another count of subs", () => {
    const w = week(null);
    const transfer = { bonus: 10, count: 0, exact: true, options: [], recomputing: true, subs_left: 2, subs_used_known: true };
    wrap(<GoldenSubs week={{ ...w, recommendation: { ...w.recommendation!, transfer } } as Week} />);
    expect(screen.getByText("Advies wordt herberekend voor je 2 wissels…")).toBeTruthy();
    expect(screen.getByRole("progressbar", { name: "Advies wordt herberekend" })).toBeTruthy();
  });

  it("puts the advice in bold when keeping beats every swap", () => {
    const w = week(null);
    const transfer = { bonus: 250, count: 0, exact: true, options: [], recomputing: false, subs_left: 2, subs_used_known: true };
    wrap(<GoldenSubs week={{ ...w, recommendation: { ...w.recommendation!, transfer } } as Week} />);
    expect(screen.getByText("Houden").tagName).toBe("B");
    expect(screen.getByText(/geen wissel levert meer op dan de bonus van 250 punten/)).toBeTruthy();
  });
});
