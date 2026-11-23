// A new friend's first steps: the magic link (opened again while still signed in) and the
// squad picker: per club, per position from the pitch, by name, and its picks kept when the
// page is left before saving.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import type { ReactNode } from "react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const { GET, POST } = vi.hoisted(() => ({ GET: vi.fn(), POST: vi.fn() }));
vi.mock("./api/client", async (actual) => ({
  ...(await actual<typeof import("./api/client")>()),
  api: { GET, POST },
}));

import { Picker, readDraft } from "./pages/Picker";
import { Verify } from "./pages/Verify";
import { WeekPage } from "./pages/Week";

const ok = (data: unknown) => ({ data, response: new Response(null, { status: 200 }) });
const refused = (status: number, detail: unknown) =>
  ({ error: { detail }, response: new Response(null, { status }) });

const PLAYERS = [
  { player_id: 1, name: "Ricardo Pepi", club: "PSV", club_name: "PSV", position: "FWD", price: 2_000_000 },
  { player_id: 2, name: "Guus Til", club: "PSV", club_name: "PSV", position: "MID", price: 1_500_000 },
  { player_id: 3, name: "Josip Šutalo", club: "AJA", club_name: "Ajax", position: "DEF", price: 1_000_000 },
  { player_id: 4, name: "Troy Parrott", club: "AZ", club_name: "AZ", position: "FWD", price: 1_800_000 },
];

function wrap(ui: ReactNode, path: string, week: unknown = { has_team: false, recommendation: null }) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } });
  qc.setQueryData(["me"], { user_id: 7 });
  qc.setQueryData(["week"], week);
  qc.setQueryData(["ruleset"], { squad_size: 18, positions: { GK: 2, DEF: 6, MID: 5, FWD: 5 } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          {["/login/verify", "/selectie", "/", "/login"].map((at) => (
            <Route key={at} path={at} element={at === path ? ui : <p>page {at}</p>} />
          ))}
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  GET.mockReset();
  POST.mockReset();
});
afterEach(cleanup);

describe("the magic link", () => {
  it("takes you in when it was used before but you are still signed in here", async () => {
    POST.mockResolvedValue(refused(400, { code: "used", message: "Deze link is al gebruikt." }));
    GET.mockResolvedValue(ok({ user_id: 7, has_team: false }));
    wrap(<Verify />, "/login/verify");
    expect(await screen.findByText("page /selectie")).toBeTruthy();
    expect(screen.queryByText("Link al gebruikt")).toBeNull();
  });

  it("says the link was used when you are signed out", async () => {
    POST.mockResolvedValue(refused(400, { code: "used", message: "Deze link is al gebruikt." }));
    GET.mockResolvedValue(refused(401, "Niet ingelogd."));
    wrap(<Verify />, "/login/verify");
    expect(await screen.findByText("Link al gebruikt")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Nieuwe link aanvragen" })).toBeTruthy();
  });
});

describe("the squad picker", () => {
  const status = () => screen.getByRole("status").textContent;

  it("ticks players per club and keeps them after leaving the page, until saved or started over", async () => {
    GET.mockResolvedValue(ok(PLAYERS));
    const first = wrap(<Picker />, "/selectie");
    fireEvent.click(await screen.findByRole("button", { name: "PSV" }));
    const sheet = screen.getByRole("dialog", { name: "PSV" });
    expect(within(sheet).queryByText("Josip Šutalo")).toBeNull();
    fireEvent.click(within(sheet).getByRole("button", { name: "Ricardo Pepi toevoegen" }));
    fireEvent.click(within(sheet).getByRole("button", { name: "Klaar" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.getByRole("button", { name: "PSV, 1 gekozen" })).toBeTruthy();
    expect(status()).toBe("1 van 18");
    expect(screen.getByRole("button", { name: /^Ricardo Pepi, PSV/ })).toBeTruthy();
    first.unmount();

    wrap(<Picker />, "/selectie");
    expect(await screen.findByText(/staat nog klaar/)).toBeTruthy();
    expect(status()).toBe("1 van 18");
    fireEvent.click(screen.getByRole("button", { name: "Opnieuw beginnen" }));
    expect(status()).toBe("0 van 18");
    expect(readDraft(7)).toBeNull();
  });

  it("opens one position from an empty shirt on the pitch, filtered by club", async () => {
    GET.mockResolvedValue(ok(PLAYERS));
    wrap(<Picker />, "/selectie");
    await screen.findByRole("button", { name: "PSV" });
    expect(screen.getAllByRole("button", { name: "Aanvaller kiezen" })).toHaveLength(5);
    fireEvent.click(screen.getAllByRole("button", { name: "Aanvaller kiezen" })[0]);
    const sheet = screen.getByRole("dialog", { name: "Aanvaller kiezen" });
    expect(within(sheet).getByText("Troy Parrott")).toBeTruthy();
    expect(within(sheet).queryByText("Guus Til")).toBeNull();
    fireEvent.click(within(sheet).getByRole("button", { name: "AZ" }));
    expect(within(sheet).queryByText("Ricardo Pepi")).toBeNull();
    fireEvent.click(within(sheet).getByRole("button", { name: "Troy Parrott toevoegen" }));
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.getAllByRole("button", { name: "Aanvaller kiezen" })).toHaveLength(4);
  });

  it("finds a name without its accents", async () => {
    GET.mockResolvedValue(ok(PLAYERS));
    wrap(<Picker />, "/selectie");
    await screen.findByRole("button", { name: "PSV" });
    fireEvent.change(screen.getByLabelText("Zoek op naam"), { target: { value: "sutalo" } });
    expect(screen.getByRole("button", { name: "Josip Šutalo toevoegen" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "PSV" })).toBeNull();
  });

  it("drops picks older than a week", () => {
    const at = new Date(Date.now() - 8 * 86_400_000).toISOString();
    localStorage.setItem("ts.picker.7", JSON.stringify({ at, players: PLAYERS }));
    expect(readDraft(7)).toBeNull();
    expect(readDraft(7, new Date(at).getTime() + 86_400_000)?.players).toHaveLength(PLAYERS.length);
  });
});

describe("the first advice", () => {
  it("shows a bar that keeps moving while it is calculated", async () => {
    vi.useFakeTimers();
    try {
      const week = {
        has_team: true, recommendation: null, round: null, deadline_at: null, deadline_moved_from: null,
        availability: [], captain_factor: null, last_round: null, last_synced_at: null, news: null,
        selection: null, squad_updated_at: null,
      };
      GET.mockResolvedValue(ok(week));
      wrap(<WeekPage />, "/", week);
      await act(async () => { await vi.advanceTimersByTimeAsync(500); });
      const bar = screen.getByRole("progressbar", { name: "Advies wordt berekend" }).firstElementChild as HTMLElement;
      const early = parseFloat(bar.style.width);
      expect(screen.getByText(/Je mag deze pagina sluiten/)).toBeTruthy();
      await act(async () => { await vi.advanceTimersByTimeAsync(20_000); });
      expect(parseFloat(bar.style.width)).toBeGreaterThan(early);
      expect(parseFloat(bar.style.width)).toBeLessThan(100);
      await act(async () => { await vi.advanceTimersByTimeAsync(45_000); });
      expect(screen.getByText(/duurt langer dan normaal/)).toBeTruthy();
    } finally {
      vi.useRealTimers();
    }
  });
});
