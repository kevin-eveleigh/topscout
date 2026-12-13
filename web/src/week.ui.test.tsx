// The weekly rebuild on Deze week (slice 8): a locked round is today's page; a free round
// shows the best 18, its choices and changes instead of "Nieuws over je spelers" (W14).
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import type { ReactNode } from "react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";


import type { Week } from "./api/client";
import type { Rebuild } from "./api/rebuild";
import { RebuildSteps } from "./pages/RebuildSteps";
import { WeekPage } from "./pages/Week";
import { WeekRebuild } from "./pages/WeekRebuild";

const { POST, GET } = vi.hoisted(() => ({ POST: vi.fn(), GET: vi.fn() }));
vi.mock("./api/client", async (actual) => ({
  ...(await actual<typeof import("./api/client")>()),
  api: { POST, GET },
}));

afterEach(cleanup);

let posted: { url: string; body: unknown }[] = [];
const replies: Record<string, unknown> = {};

const answer = (url: string) => {
  const body = replies[url] ?? {};
  const status = (body as { __status?: number }).__status ?? 200;
  return status === 200
    ? { data: body, response: new Response(null, { status }) }
    : { error: body, response: new Response(null, { status }) };
};

beforeEach(() => {
  posted = [];
  for (const k of Object.keys(replies)) delete replies[k];
  POST.mockReset().mockImplementation(async (url: string, opts?: { body?: unknown }) => {
    posted.push({ url, body: opts?.body ?? null });
    return answer(url);
  });
  GET.mockReset().mockImplementation(async (url: string) => answer(url));
});

function wrap(ui: ReactNode, data: Record<string, unknown> = {}) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } });
  qc.setQueryData(["me"], { reminders_dismissed: true, telegram_linked: true, email_reminders: true });
  for (const [k, v] of Object.entries(data)) qc.setQueryData([k], v);
  return render(<QueryClientProvider client={qc}><MemoryRouter>{ui}</MemoryRouter></QueryClientProvider>);
}

const P = (id: number, name: string, position: string, club = "PSV", price = 4_000_000) =>
  ({ player_id: id, name, club, position, price });

const POS = ["GK", "GK", "DEF", "DEF", "DEF", "DEF", "DEF", "MID", "MID", "MID", "MID", "MID", "MID",
             "FWD", "FWD", "FWD", "FWD", "FWD"];
const ROLE = ["xi", "tribune", "xi", "xi", "xi", "xi", "bench", "xi", "xi", "xi", "bench", "bench", "tribune",
              "xi", "xi", "xi", "bench", "tribune"];

function shirts() {
  return POS.map((position, i) => ({
    ...P(i + 1, `Speler ${String.fromCharCode(65 + i)}`, position), role: ROLE[i], captain: i === 13,
    xp: 60 - i, p_start: 0.9, vs_normal: 0, fixtures: [{ opponent: "AJA", home: true }],
    availability: i === 2 ? { status: "doubtful", reason: "injury", expected_return: null } : null,
    choice: i === 7 ? "lock" : null, in_base: i !== 14, departed: false,
  }));
}

function rebuild(over: Partial<Rebuild> = {}): Rebuild {
  const players = shirts();
  return {
    round: 18, last_free_round: 22, deadline_at: "2027-01-08T17:45:00Z", state: "ready", message: null,
    provisional: false, budget: 50_000_000, revision: 3, stale: false, broken: [],
    base: { round: 17, known: true, corrected: false, risen: [] },
    choices: [
      { player: P(8, "Speler H", "MID"), choice: "lock", round: 17, hand_pick_for: null },
      { player: P(40, "Quinten Timber", "MID", "FEY"), choice: "block", round: 18, hand_pick_for: null },
    ],
    notes: [], lineup_cleared: false, players,
    summary: { changes: 1, gain: 12, expected: 1098, cost: 49_600_000, budget: 50_000_000 },
    changes: [{
      out: P(30, "Oude Spits", "FWD", "AZ", 5_000_000), in: P(15, "Speler O", "FWD", "PSV", 5_400_000),
      net: 400_000, reason: { kind: "gain", status: null, text: "O +12 verwacht · thuis tegen AJA" }, dropped: null,
    }],
    checklist: {
      money_start: 600_000, done: 1, total: 3, extra: { lineup: false, captain: false, prediction: false },
      steps: [
        { out: P(31, "Weg Keeper", "GK"), in: P(1, "Speler A", "GK"), net: 0, done: true, money_after: null, fits_now: true, reason: null },
        { out: P(32, "Dure Back", "DEF", "AJA", 6_000_000), in: P(3, "Speler C", "DEF"), net: -2_000_000, done: false,
          money_after: 2_600_000, fits_now: true, reason: null },
        { out: P(30, "Oude Spits", "FWD", "AZ", 5_000_000), in: P(15, "Speler O", "FWD", "PSV", 6_000_000),
          net: 1_000_000, done: false, money_after: 1_600_000, fits_now: false, reason: null },
      ],
    },
    adopted: null, banner: null,
    ...over,
  } as Rebuild;
}

function week(round: number, rb: Rebuild | null): Week {
  const players = shirts().map((s) => ({ ...s, on_market: true, lineup_notes: [] }));
  return {
    round, deadline_at: "2027-01-08T17:45:00Z", deadline_moved_from: null, captain_factor: 2, has_team: true,
    last_synced_at: null, squad_updated_at: null,
    recommendation: { id: 1, status: "ok", players, prediction: { home_club: "AJA", away_club: "NEC", home: 2, away: 1 },
                      captain_factor: 2, expected_points: 1000 },
    selection: null,
    availability: [{ player_id: 3, name: "Speler C", club: "PSV", status: "doubtful", reason: "injury",
                     expected_return: null, changed_at: "2027-01-05T10:00:00Z" }],
    last_round: null,
    ...(rb ? { rebuild: rb } : {}),
  } as unknown as Week;
}

describe("Deze week by round (W14, R7)", () => {
  it("round 17 (locked) shows news about your players and no rebuild", () => {
    wrap(<WeekPage />, { week: week(17, null) });
    expect(screen.getByText("Nieuws over je spelers")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Alles overnemen" })).toBeNull();
  });

  it("round 18 (free) shows the rebuild and no news section", () => {
    wrap(<WeekPage />, { week: week(18, rebuild()) });
    expect(screen.queryByText("Nieuws over je spelers")).toBeNull();
    expect(screen.getByRole("button", { name: "Alles overnemen" })).toBeTruthy();
    expect(screen.getByText(/Wissels t.o.v. je 18 van ronde 17/)).toBeTruthy();
    expect(screen.getByText("O +12 verwacht · thuis tegen AJA")).toBeTruthy();
  });
});

describe("the rebuild", () => {
  it("marks locked and new players on the pitch for screen readers", () => {
    wrap(<WeekRebuild week={week(18, rebuild())} />);
    expect(screen.getByRole("button", { name: /^Speler H.*altijd kiezen/ })).toBeTruthy();
    expect(screen.getByRole("button", { name: /^Speler O.*nieuw/ })).toBeTruthy();
    expect(screen.getByRole("button", { name: /^Speler C.*twijfelachtig \(blessure\)/ })).toBeTruthy();
  });

  it("opens the player panel with the choice as a radio group and asks the cost", async () => {
    replies["/api/rebuild/cost"] = {
      player: 14, in_free: true,
      include: { status: "ok", points: 0, swap: [] },
      exclude: { status: "ok", points: 6, swap: [{ ...P(50, "Troy Parrott", "FWD", "AZ"), coming: true }] },
    };
    wrap(<WeekRebuild week={week(18, rebuild())} />);
    fireEvent.click(screen.getByRole("button", { name: /^Speler N,/ }));
    const group = screen.getByRole("radiogroup", { name: "Keuze voor Speler N" });
    expect(within(group).getByRole("radio", { name: "Vrij" }).getAttribute("aria-checked")).toBe("true");
    await waitFor(() => expect(screen.getByText(/6 punten minder/)).toBeTruthy());
    expect(screen.getByText(/Dan komt Troy Parrott \(AZ\) erin/)).toBeTruthy();
    fireEvent.click(within(group).getByRole("radio", { name: "Nooit kiezen" }));
    await waitFor(() => expect(posted.at(-1)).toEqual({
      url: "/api/rebuild/choice", body: { player_id: 14, choice: "block", revision: 3 },
    }));
  });

  it("lists your choices, carried ones with their round, and removes one", async () => {
    wrap(<WeekRebuild week={week(18, rebuild())} />);
    expect(screen.getByText(/uit ronde 17/)).toBeTruthy();
    expect(screen.getByText("Je keuzes gaan mee naar de volgende ronde, tot je ze weghaalt.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Keuze voor Quinten Timber weghalen" }));
    await waitFor(() => expect(posted.at(-1)?.body).toEqual({ player_id: 40, choice: "free", revision: 3 }));
  });

  it("says when another device changed it", async () => {
    replies["/api/rebuild/choice"] = { __status: 409, detail: { message: "Bijgewerkt op een ander apparaat.", code: "stale" } };
    wrap(<WeekRebuild week={week(18, rebuild())} />);
    fireEvent.click(screen.getByRole("button", { name: "Keuze voor Quinten Timber weghalen" }));
    await waitFor(() => expect(screen.getByText("Bijgewerkt op een ander apparaat.")).toBeTruthy());
  });

  it("before Scorito's prices, says when the free rounds start", () => {
    wrap(<WeekRebuild week={week(18, rebuild({ state: "before_prices", players: [], summary: null, checklist: null }))} />);
    expect(screen.getByText("Vrije wissels vanaf ronde 18")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Alles overnemen" })).toBeNull();
  });

  it("shows a provisional budget and a broken rule with the choices to remove", () => {
    wrap(<WeekRebuild week={week(18, rebuild({
      provisional: true,
      broken: [{ message: "dan 5 van PSV. Maximaal 4 per club.", players: [8] }],
    }))} />);
    expect(screen.getByText(/Voorlopig: Scorito heeft het budget/)).toBeTruthy();
    expect(screen.getByRole("alert").textContent).toContain("dan 5 van PSV");
    expect(within(screen.getByRole("alert")).getByRole("button", { name: "Keuze voor Speler H weghalen" })).toBeTruthy();
    expect((screen.getByRole("button", { name: "Alles overnemen" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("without a known 18, shows the whole team to buy", () => {
    wrap(<WeekRebuild week={week(18, rebuild({ base: { round: 17, known: false, corrected: false, risen: [] }, changes: [] }))} />);
    expect(screen.getByText("spelers kopen")).toBeTruthy();
    expect(screen.getByText(/We kennen je 18 van ronde 17 niet/)).toBeTruthy();
  });

  it("offers a new proposal after adopting and uses it", async () => {
    const banner = {
      at: "2027-01-07T13:05:00Z", reason: "nieuws over Speler C", gain: 3, squad: [1, 2, 3],
      changes: [{ out: P(3, "Speler C", "DEF"), in: P(60, "Ko Itakura", "DEF"), net: 0, reason: { kind: "gain", status: null, text: "" }, dropped: null }],
    };
    replies["/api/rebuild/adopt"] = week(18, rebuild());
    wrap(<WeekRebuild week={week(18, rebuild({ adopted: { at: "2027-01-05T20:00:00Z", squad: [] }, banner }))} />);
    expect(screen.getByText("Nieuw voorstel", { selector: "b" })).toBeTruthy();
    expect(screen.getByText("C eruit → Itakura erin")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Gebruiken" }));
    await waitFor(() => expect(posted.at(-1)).toEqual({ url: "/api/rebuild/adopt", body: { revision: 3, squad: [1, 2, 3] } }));
  });
});

describe("Per wissel (W10, R9)", () => {
  it("counts done changes, shows the money after each and marks one that doesn't fit now", async () => {
    wrap(<RebuildSteps />, { rebuild: rebuild(), week: week(18, rebuild()) });
    expect(screen.getByText("Wissels in Scorito · 1 van 3 gedaan")).toBeTruthy();
    expect(screen.getByText(/Nu over in Scorito/).textContent).toContain("€ 0,6 mln");
    expect(screen.getByRole("checkbox", { name: "Weg Keeper eruit, Speler A erin" }).getAttribute("aria-checked")).toBe("true");
    expect(screen.getByText("Over: € 2,6 mln")).toBeTruthy();
    expect(screen.getByText(/past nu niet/)).toBeTruthy();
    expect(screen.getByRole("checkbox", { name: "Voorspelling AJA–NEC 2-1" })).toBeTruthy();
    fireEvent.click(screen.getByRole("checkbox", { name: "Dure Back eruit, Speler C erin" }));
    await waitFor(() => expect(posted.at(-1)).toEqual({
      url: "/api/rebuild/tick", body: { out: 32, in: 3, done: true, revision: 3 },
    }));
  });

  it("says when the lineup was cleared by adopting", () => {
    wrap(<RebuildSteps />, { rebuild: rebuild({ lineup_cleared: true }), week: week(18, null) });
    expect(screen.getByText("Je opstelling voor ronde 18 is gewist: je team is veranderd.")).toBeTruthy();
  });
});
