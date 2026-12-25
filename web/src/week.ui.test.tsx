// The weekly rebuild on Deze week (slice 8): a locked round is today's page; a free round
// shows the best 18, its choices and changes instead of "Nieuws over je spelers" (W14).
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import type { ReactNode } from "react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";


import type { Week } from "./api/client";
import type { Rebuild } from "./api/rebuild";
import { RebuildSteps, RebuildSwap } from "./pages/RebuildSteps";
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

function wrap(ui: ReactNode, data: Record<string, unknown> = {}, at = "/") {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } });
  qc.setQueryData(["me"], { reminders_dismissed: true, telegram_linked: true, email_reminders: true });
  for (const [k, v] of Object.entries(data)) qc.setQueryData([k], v);
  return render(<QueryClientProvider client={qc}><MemoryRouter initialEntries={[at]}>{ui}</MemoryRouter></QueryClientProvider>);
}

const P = (id: number, name: string, position: string, club = "PSV", price = 4_000_000) =>
  ({ player_id: id, name, club, position, price });

const POS = ["GK", "GK", "DEF", "DEF", "DEF", "DEF", "DEF", "MID", "MID", "MID", "MID", "MID", "MID",
             "FWD", "FWD", "FWD", "FWD", "FWD"];
const ROLE = ["xi", "tribune", "xi", "xi", "xi", "xi", "bench", "xi", "xi", "xi", "bench", "bench", "tribune",
              "xi", "xi", "xi", "bench", "tribune"];

function shirts() {
  return POS.map((position, i) => ({
    ...P(i + 1, `Speler ${String.fromCharCode(65 + i)}`, position, "PSV", i === 1 ? 500_000 : 4_000_000),
    role: ROLE[i], captain: i === 13,
    xp: 60 - i, p_start: 0.9, vs_normal: 0, fixtures: [{ opponent: "AJA", home: true }],
    availability: i === 2 ? { status: "doubtful", reason: "injury", expected_return: null } : null,
    choice: i === 7 ? "lock" : null, in_base: i !== 14, departed: false,
  }));
}

function rebuild(over: Partial<Rebuild> = {}): Rebuild {
  const players = shirts();
  return {
    round: 18, last_free_round: 21, deadline_at: "2027-01-08T17:45:00Z", state: "ready", message: null,
    budget: 50_000_000, revision: 3, stale: false, broken: [],
    base: { round: 17, known: true, corrected: false, emptied: false, risen: [] },
    choices: [
      { player: P(8, "Speler H", "MID"), choice: "lock", round: 17, hand_pick_for: null },
      { player: P(40, "Quinten Timber", "MID", "FEY"), choice: "block", round: 18, hand_pick_for: null },
    ],
    notes: [], lineup_cleared: false, players,
    summary: { changes: 1, gain: 12, expected: 1098, cost: 49_600_000, budget: 50_000_000 },
    changes: [{
      out: P(30, "Oude Spits", "FWD", "AZ", 5_000_000), in: P(15, "Speler O", "FWD", "PSV", 5_400_000),
      net: 400_000, reason: { kind: "gain", status: null, text: "O +12 verwacht · thuis tegen AJA" }, dropped: null,
      again: false,
    }],
    prediction: { home_club: "PSV", away_club: "FEY", home: 3, away: 1 },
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

  it("shows a broken rule with the choices to remove", () => {
    wrap(<WeekRebuild week={week(18, rebuild({
      broken: [{ message: "dan 5 van PSV. Maximaal 4 per club.", players: [8] }],
    }))} />);
    expect(screen.getByRole("alert").textContent).toContain("dan 5 van PSV");
    expect(within(screen.getByRole("alert")).getByRole("button", { name: "Keuze voor Speler H weghalen" })).toBeTruthy();
    expect((screen.getByRole("button", { name: "Alles overnemen" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("without a known 18, shows the whole team to buy", () => {
    wrap(<WeekRebuild week={week(18, rebuild({ base: { round: 17, known: false, corrected: false, emptied: false, risen: [] }, changes: [] }))} />);
    expect(screen.getByText("kopen")).toBeTruthy();
    expect(screen.getByText(/We kennen je 18 van ronde 17 niet/)).toBeTruthy();
  });

  it("offers a new proposal after adopting and uses it", async () => {
    const banner = {
      at: "2027-01-07T13:05:00Z", reason: "nieuws over Speler C", gain: 3, squad: [1, 2, 3],
      changes: [{ out: P(3, "Speler C", "DEF"), in: P(60, "Ko Itakura", "DEF"), net: 0, reason: { kind: "gain", status: null, text: "" }, dropped: null, again: false }],
    };
    replies["/api/rebuild/adopt"] = week(18, rebuild());
    wrap(<WeekRebuild week={week(18, rebuild({ adopted: { at: "2027-01-05T20:00:00Z", squad: [] }, banner }))} />);
    expect(screen.getByText("Nieuw voorstel", { selector: "b" })).toBeTruthy();
    expect(screen.getByText("C eruit → Itakura erin")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Gebruiken" }));
    await waitFor(() => expect(posted.at(-1)).toEqual({ url: "/api/rebuild/adopt", body: { revision: 3, squad: [1, 2, 3] } }));
  });
});

const SQUAD = shirts().map((p) => p.player_id);
const adopted = { at: "2027-01-05T20:00:00Z", squad: SQUAD };

describe("two steps on Deze week (W24, W27)", () => {
  it("puts Alles overnemen and Stap voor stap under the changes, and locks step 2 until adopted", () => {
    wrap(<WeekRebuild week={week(18, rebuild())} />);
    const changes = screen.getByText(/Wissels t.o.v. je 18 van ronde 17/).closest("section")!;
    expect(within(changes).getByRole("button", { name: "Alles overnemen" })).toBeTruthy();
    expect(within(changes).getByRole("link", { name: "Stap voor stap ›" }).getAttribute("href")).toBe("/wissels");
    expect(screen.getByRole("heading", { name: "Je 18 voor ronde 18" })).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Je opstelling ronde 18" })).toBeTruthy();
    expect(screen.getByText(/Na stap 1: formatie, kapitein en voorspelling/)).toBeTruthy();
    // The match pick comes from the rebuild's own run, not last week's advice.
    expect(screen.getByText("PSV–FEY 3-1")).toBeTruthy();
  });

  it("after adopting, folds step 1 and shows the weekly lineup as step 2", () => {
    const rb = rebuild({ adopted });
    wrap(<WeekRebuild week={week(18, rb)} lineup={<p>de opstelling</p>} />);
    expect(screen.getByText("Overgenomen", { selector: "b" })).toBeTruthy();
    expect(screen.getByText(/1 van 3 gedaan in Scorito/)).toBeTruthy();
    expect(screen.getByRole("link", { name: "Wijzigen" }).getAttribute("href")).toBe("/wissels/wijzigen");
    expect(screen.queryByText(/Wissels t.o.v./)).toBeNull();
    expect(screen.getByText("de opstelling")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Bekijk" }));
    expect(screen.getByText(/Wissels t.o.v./)).toBeTruthy();
  });

  it("on Deze week, step 2 is the advice for the adopted 18 with captain and prediction", () => {
    wrap(<WeekPage />, { week: week(18, rebuild({ adopted })) });
    expect(screen.getByText("Kapitein en voorspelling")).toBeTruthy();
    expect(screen.queryByText("Advies wordt berekend…")).toBeNull();
  });

  it("waits for the advice when it is still for the old 18", () => {
    wrap(<WeekPage />, { week: week(18, rebuild({ adopted: { ...adopted, squad: [...SQUAD.slice(1), 99] } })) });
    expect(screen.getByText("Advies wordt berekend…")).toBeTruthy();
  });

  it("in the half's first free round, lists the 18 to buy with 'weer' (W22)", () => {
    wrap(<WeekRebuild week={week(18, rebuild({
      base: { round: 17, known: true, corrected: false, emptied: true, risen: [] },
      changes: shirts().map((p) => ({ out: null, in: P(p.player_id, p.name, p.position), net: p.price,
                                       reason: { kind: "buy", status: null, text: null }, dropped: null, again: p.in_base })),
    }))} />);
    expect(screen.getByText(/Scorito heeft alle teams leeggemaakt/)).toBeTruthy();
    const list = screen.getByText("Je nieuwe 18 · alles opnieuw kopen").closest("section")!;
    expect(within(list).getAllByText("weer", { selector: "li .rb-again" })).toHaveLength(17);
    expect(within(list).getByRole("button", { name: "Alles overnemen" })).toBeTruthy();
    expect(screen.getByText("verwacht deze ronde")).toBeTruthy();
    expect(screen.queryByRole("link", { name: "aanpassen" })).toBeNull();
    expect(document.querySelector(".rb-new")).toBeNull();
    // The €0,5 mln tribune spots only fill the 18 (owner, 2026-12-19); a dearer one does not.
    const fillers = within(list).getAllByText("tribune vulling").map((t) => t.closest("button")!.textContent);
    expect(fillers).toEqual([expect.stringContaining("Speler B")]);
  });

  it("marks a €0,5 mln tribune buy in the changes as tribune vulling", () => {
    wrap(<WeekRebuild week={week(19, rebuild({
      round: 19,
      changes: [{ out: P(30, "Oude Keeper", "GK", "AZ", 1_000_000), in: P(2, "Speler B", "GK", "PSV", 500_000),
                  net: -500_000, dropped: null, again: false, reason: { kind: "gain", status: null, text: "" } }],
    }))} />);
    const row = screen.getByText(/Wissels t.o.v./).closest("section")!;
    expect(within(row).getByText("tribune vulling").closest("button")!.textContent).toContain("Speler B");
  });

  it("in a later free round, shows a risen player Scorito took out and buying him back (W23)", () => {
    const back = P(50, "Stijger", "MID", "AJA", 6_500_000);
    wrap(<WeekRebuild week={week(19, rebuild({
      round: 19,
      base: { round: 18, known: true, corrected: false, emptied: false,
              risen: [{ ...back, old_price: 6_000_000, new_price: 6_500_000 }] },
      changes: [{ out: null, in: back, net: 6_500_000, dropped: back, again: true,
                  reason: { kind: "risen", status: null, text: "" } }],
    }))} />);
    expect(screen.getByText(/Scorito haalde Stijger uit je team/)).toBeTruthy();
    expect(screen.getByText("weg · € 6,0 → 6,5 mln")).toBeTruthy();
    expect(screen.getByText(/terugkopen/)).toBeTruthy();
  });
});

describe("Stap voor stap (W25, R9)", () => {
  it("step 1 counts done changes, shows the money after each and marks one that doesn't fit now", async () => {
    wrap(<RebuildSteps />, { week: week(18, rebuild()) });
    expect(screen.getByRole("link", { name: "1 · Spelers" })).toBeTruthy();
    expect(screen.getByText("Wissels in Scorito · 1 van 3 gedaan")).toBeTruthy();
    expect(screen.getByText(/Nu over in Scorito/).textContent).toContain("€ 0,6 mln");
    expect(screen.getByRole("checkbox", { name: "Weg Keeper eruit, Speler A erin" }).getAttribute("aria-checked")).toBe("true");
    expect(screen.getByText("Over: € 2,6 mln")).toBeTruthy();
    expect(screen.getByText(/past nu niet/)).toBeTruthy();
    fireEvent.click(screen.getByRole("checkbox", { name: "Dure Back eruit, Speler C erin" }));
    await waitFor(() => expect(posted.at(-1)).toEqual({
      url: "/api/rebuild/tick", body: { out: 32, in: 3, done: true, revision: 3 },
    }));
  });

  it("adopts and goes on to the lineup", async () => {
    replies["/api/rebuild/adopt"] = week(18, rebuild({ adopted }));
    wrap(<RebuildSteps />, { week: week(18, rebuild()) });
    fireEvent.click(screen.getByRole("button", { name: "Alles overnemen en verder ›" }));
    await waitFor(() => expect(posted.at(-1)?.url).toBe("/api/rebuild/adopt"));
  });

  it("step 2 shows the lineup and says when it was cleared", () => {
    wrap(<RebuildSteps />, { week: week(18, rebuild({ adopted, lineup_cleared: true })) }, "/wissels?stap=2");
    expect(screen.getByText("Je opstelling voor ronde 18 is gewist: je team is veranderd.")).toBeTruthy();
    expect(screen.getByText("Kapitein en voorspelling")).toBeTruthy();
  });
});

describe("Je 18 wijzigen (W26)", () => {
  it("takes one out, offers who fits in, and saves", async () => {
    replies["/api/rebuild/swap"] = [
      { ...P(70, "Te Duur", "MID", "AJA", 9_000_000), xp: 80, fits: false, why_not: "past niet in het budget" },
      { ...P(71, "Past Wel", "MID", "AZ", 4_000_000), xp: 50, fits: true, why_not: null },
    ];
    wrap(<RebuildSwap />, { week: week(18, rebuild({ adopted })) });
    fireEvent.click(screen.getByRole("button", { name: /Speler H/ }));
    expect(await screen.findByText("past niet in het budget")).toBeTruthy();
    expect((screen.getByRole("button", { name: /Te Duur/ }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: /Past Wel/ }));
    replies["/api/rebuild/swap"] = week(18, rebuild({ adopted }));
    fireEvent.click(screen.getByRole("button", { name: "Opslaan" }));
    await waitFor(() => expect(posted.at(-1)).toEqual({
      url: "/api/rebuild/swap", body: { out: 8, in: 71, revision: 3 },
    }));
  });

  it("asks to adopt first", () => {
    wrap(<RebuildSwap />, { week: week(18, rebuild()) });
    expect(screen.getByText(/Neem eerst je 18 over/)).toBeTruthy();
  });
});

describe("De ronde die je 18 vastzet (ronde 22)", () => {
  it("says for which rounds the squad locks, and only then", async () => {
    wrap(<WeekPage />, { week: { ...week(22, null), squad_locks: { first_round: 22, last_round: 34 } } });
    expect(await screen.findByText("Na deze deadline ligt je 18 vast voor ronde 22 t/m 34.")).toBeTruthy();
    cleanup();
    wrap(<WeekPage />, { week: week(23, null) });
    expect(screen.queryByText(/ligt je 18 vast/)).toBeNull();
  });
});
