// Your team from Scorito screenshots (owner, 2026-11-02): pick them, check what was read,
// then save the squad with the round's lineup, or finish in the picker.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const { POST } = vi.hoisted(() => ({ POST: vi.fn() }));
vi.mock("./api/client", async (actual) => ({
  ...(await actual<typeof import("./api/client")>()),
  api: { POST, GET: vi.fn() },
}));

import { readDraft } from "./pages/Picker";
import { ScreenshotImport } from "./pages/ScreenshotImport";

const ok = (data: unknown) => ({ data, response: new Response(null, { status: 200 }) });
const mp = (player_id: number, name: string, position: string, club = "PSV") =>
  ({ player_id, name, club, club_name: club, position, price: 1_000_000 });
const tile = (p: ReturnType<typeof mp> | null, section: string, extra: object = {}) => ({
  name: p ? p.name.split(" ").pop() : "Nobody", position: p?.position ?? "FWD", club: p?.club ?? "PSV",
  section, captain: false, status: p ? "ok" : "missing", player: p, candidates: [], ...extra,
});

const KEEPER = mp(1, "Stijn van Gassel", "GK", "EXC");
const BACK = mp(2, "Lewis Schouten", "DEF", "AZ");
const NAMESAKE = mp(4, "Jerdy Schouten", "DEF", "PSV");
const STRIKER = mp(3, "Ricardo Pepi", "FWD");

function wrap() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } });
  qc.setQueryData(["me"], { user_id: 7, reads_screenshots: true });
  qc.setQueryData(["ruleset"], { squad_size: 3, positions: { GK: 1, DEF: 1, FWD: 1 } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={["/selectie/screenshot"]}>
        <Routes>
          <Route path="/selectie/screenshot" element={<ScreenshotImport />} />
          <Route path="/" element={<p>page /</p>} />
          <Route path="/selectie" element={<p>page /selectie</p>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

const choose = (n = 2) => fireEvent.change(screen.getByLabelText("Kies screenshots"), {
  target: { files: Array.from({ length: n }, (_, i) => new File(["png"], `s${i}.png`, { type: "image/png" })) },
});

beforeEach(() => {
  localStorage.clear();
  POST.mockReset();
});
afterEach(cleanup);

describe("screenshots from Scorito", () => {
  it("reads the team and saves the squad with the round's lineup", async () => {
    POST.mockResolvedValueOnce(ok({
      round: 12, lineup_round: 12, lineup_note: null,
      players: [tile(KEEPER, "basis"), tile(STRIKER, "basis", { captain: true }), tile(BACK, "bank")],
    }));
    POST.mockResolvedValueOnce(ok({ has_team: true }));
    wrap();
    choose();
    expect(await screen.findByText("3 van 3 herkend")).toBeTruthy();
    const [, sent] = POST.mock.calls[0];
    expect(sent.body.images).toHaveLength(2);
    expect(sent.body.images[0].media_type).toBe("image/png");
    expect(screen.getByText(/ronde 12, met Pepi als kapitein/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Selectie en opstelling opslaan" }));
    expect(await screen.findByText("page /")).toBeTruthy();
    expect(POST.mock.calls[1][1].body).toEqual({
      player_ids: [1, 3, 2], round: 12, xi: [1, 3], bench: [2], captain_player_id: 3,
    });
  });

  it("asks which namesake, and hands an unfinished squad to the picker", async () => {
    POST.mockResolvedValueOnce(ok({
      round: 12, lineup_round: null, lineup_note: "De kapitein is niet te lezen.",
      players: [
        tile(KEEPER, "basis"),
        tile(null, "basis", { name: "Schouten", position: "DEF", status: "ambiguous", candidates: [BACK, NAMESAKE] }),
        tile(null, "bank"),
      ],
    }));
    wrap();
    choose(1);
    expect(await screen.findByText("1 van 3 herkend")).toBeTruthy();
    expect(screen.getByText("De kapitein is niet te lezen.")).toBeTruthy();
    expect(screen.getByText(/Niet gevonden: ‘Nobody’/)).toBeTruthy();
    fireEvent.click(screen.getByLabelText(/Jerdy Schouten/));
    fireEvent.click(screen.getByRole("button", { name: /Verder in de keuzelijst \(2 van 3\)/ }));
    expect(screen.getByText("page /selectie")).toBeTruthy();
    expect(readDraft(7)?.players.map((p) => p.player_id)).toEqual([1, 4]);
  });

  it("takes three screenshots at most", () => {
    wrap();
    choose(4);
    expect(screen.getByRole("alert").textContent).toBe("Kies hooguit 3 screenshots.");
    expect(POST).not.toHaveBeenCalled();
  });
});
