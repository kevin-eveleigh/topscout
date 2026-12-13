// Your team from Scorito screenshots (owner, 2026-11-02): pick them, check what was read,
// then save the squad with the round's lineup, or finish in the picker.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const { POST, GET } = vi.hoisted(() => ({ POST: vi.fn(), GET: vi.fn() }));
vi.mock("./api/client", async (actual) => ({
  ...(await actual<typeof import("./api/client")>()),
  api: { POST, GET },
}));

import { LineupEditor } from "./pages/Lineup";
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
  GET.mockReset();
  GET.mockResolvedValue(ok([KEEPER, BACK, NAMESAKE, STRIKER]));
});
afterEach(cleanup);

describe("screenshots from Scorito", () => {
  it("reads the team and saves the squad, not the lineup", async () => {
    POST.mockResolvedValueOnce(ok({
      round: 12,
      players: [tile(KEEPER, "basis"), tile(STRIKER, "basis", { captain: true }), tile(BACK, "bank")],
    }));
    POST.mockResolvedValueOnce(ok({ has_team: true }));
    wrap();
    choose();
    expect(await screen.findByText("3 van 3 herkend")).toBeTruthy();
    const [, sent] = POST.mock.calls[0];
    expect(sent.body.images).toHaveLength(2);
    expect(sent.body.images[0].media_type).toBe("image/png");
    expect(screen.getByText(/je opstelling kies je daarna zelf/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Selectie opslaan" }));
    expect(await screen.findByText("page /")).toBeTruthy();
    expect(POST.mock.calls[1][0]).toBe("/api/team/squad");
    expect(POST.mock.calls[1][1].body).toEqual({ player_ids: [1, 3, 2], rebuild_base: false });
  });

  it("asks which namesake, and hands an unfinished squad to the picker", async () => {
    POST.mockResolvedValueOnce(ok({
      round: 12,
      players: [
        tile(KEEPER, "basis"),
        tile(null, "basis", { name: "Schouten", position: "DEF", status: "ambiguous", candidates: [BACK, NAMESAKE] }),
        tile(null, "bank"),
      ],
    }));
    wrap();
    choose(1);
    expect(await screen.findByText("1 van 3 herkend")).toBeTruthy();
    expect(screen.getByText(/Niet gevonden: ‘Nobody’/)).toBeTruthy();
    fireEvent.click(screen.getByLabelText(/Jerdy Schouten/));
    fireEvent.click(screen.getByRole("button", { name: /Verder in de keuzelijst \(2 van 3\)/ }));
    expect(screen.getByText("page /selectie")).toBeTruthy();
    expect(readDraft(7)?.players.map((p) => p.player_id)).toEqual([1, 4]);
  });

  it("lets you pick a player it missed", async () => {
    POST.mockResolvedValueOnce(ok({
      round: 12,
      players: [tile(KEEPER, "basis"), tile(STRIKER, "basis", { captain: true }),
                tile(null, "bank", { name: "Schoutn", position: "DEF", club: "AZ" })],
    }));
    POST.mockResolvedValueOnce(ok({ has_team: true }));
    wrap();
    choose();
    fireEvent.click(await screen.findByRole("button", { name: "‘Schoutn’ kiezen" }));
    // The read club's defenders come first; a search finds the rest.
    fireEvent.click(await screen.findByRole("button", { name: "Lewis Schouten kiezen" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.getByText("3 van 3 herkend")).toBeTruthy();
    expect(screen.queryByText(/Niet gevonden/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Selectie opslaan" }));
    expect(await screen.findByText("page /")).toBeTruthy();
    expect(POST.mock.calls[1][1].body).toEqual({ player_ids: [1, 3, 2], rebuild_base: false });
  });

  it("swaps a wrong match in place", async () => {
    POST.mockResolvedValueOnce(ok({
      round: 12,
      players: [tile(KEEPER, "basis"), tile(NAMESAKE, "basis", { captain: true }), tile(STRIKER, "bank")],
    }));
    POST.mockResolvedValueOnce(ok({ has_team: true }));
    wrap();
    choose();
    fireEvent.click(await screen.findByRole("button", { name: "Jerdy Schouten, kapitein: wisselen" }));
    fireEvent.change(screen.getByLabelText("Zoek op naam"), { target: { value: "schouten" } });
    fireEvent.click(await screen.findByRole("button", { name: "Lewis Schouten kiezen" }));
    fireEvent.click(screen.getByRole("button", { name: "Selectie opslaan" }));
    expect(await screen.findByText("page /")).toBeTruthy();
    expect(POST.mock.calls[1][1].body).toEqual({ player_ids: [1, 2, 3], rebuild_base: false });
  });

  it("won't put a player in twice", async () => {
    POST.mockResolvedValueOnce(ok({
      round: 12,
      players: [tile(KEEPER, "basis"), tile(BACK, "basis"), tile(STRIKER, "bank")],
    }));
    wrap();
    choose();
    fireEvent.click(await screen.findByRole("button", { name: "Ricardo Pepi: wisselen" }));
    fireEvent.change(screen.getByLabelText("Zoek op naam"), { target: { value: "s" } });
    const twice = await screen.findByRole("button", { name: "Stijn van Gassel kiezen" });
    expect((twice as HTMLButtonElement).disabled).toBe(true);
  });

  it("hands a complete squad to the picker when you'd rather edit there", async () => {
    POST.mockResolvedValueOnce(ok({
      round: 12,
      players: [tile(KEEPER, "basis"), tile(STRIKER, "basis", { captain: true }), tile(BACK, "bank")],
    }));
    wrap();
    choose();
    fireEvent.click(await screen.findByRole("button", { name: "pas je selectie aan in de keuzelijst" }));
    expect(screen.getByText("page /selectie")).toBeTruthy();
    expect(readDraft(7)?.players.map((p) => p.player_id)).toEqual([1, 3, 2]);
  });

  it("keeps moving while it reads", async () => {
    vi.useFakeTimers();
    try {
      POST.mockReturnValueOnce(new Promise(() => {}));
      wrap();
      choose();
      await act(async () => { await vi.advanceTimersByTimeAsync(500); });
      const bar = screen.getByRole("progressbar").firstElementChild as HTMLElement;
      const early = parseFloat(bar.style.width);
      await act(async () => { await vi.advanceTimersByTimeAsync(8000); });
      expect(parseFloat(bar.style.width)).toBeGreaterThan(early);
      expect(parseFloat(bar.style.width)).toBeLessThan(100);
      await act(async () => { await vi.advanceTimersByTimeAsync(15000); });
      expect(screen.getByText(/duurt wat langer dan normaal/)).toBeTruthy();
    } finally {
      vi.useRealTimers();
    }
  });

  it("takes three screenshots at most", () => {
    wrap();
    choose(4);
    expect(screen.getByRole("alert").textContent).toBe("Kies hooguit 3 screenshots.");
    expect(POST).not.toHaveBeenCalled();
  });
});

describe("a round's lineup from screenshots", () => {
  // 1 GK in the XI and 1 on the tribune, 2 DEF, 2 FWD; the advice: Pepi captain.
  const SPEC: [number, string, string, "xi" | "bench" | "tribune"][] = [
    [1, "Stijn van Gassel", "GK", "xi"], [5, "Jari De Busser", "GK", "tribune"],
    [2, "Lewis Schouten", "DEF", "xi"], [6, "Mees de Wit", "DEF", "bench"],
    [3, "Ricardo Pepi", "FWD", "xi"], [7, "Troy Parrott", "FWD", "bench"],
  ];
  const data = (round = 10) => ({
    round, deadline_at: "2026-10-30T19:00:00Z", deadline_passed: true, entered: false, source: null,
    updated_at: null, has_advice: true, differences: null, prediction: null, advice_prediction: null, match: null,
    players: SPEC.map(([id, name, position, role]) => ({
      player_id: id, name, club: "PSV", position, role, captain: id === 3, advice_role: role,
      advice_captain: id === 3, xp: 40,
    })),
  });
  const show = (round: number | null, roles: Record<number, string>, captain: number) => ok({
    round,
    players: SPEC.map(([id, name, position]) => tile(mp(id, name, position), roles[id], { captain: id === captain })),
  });
  function editor() {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } });
    qc.setQueryData(["me"], { user_id: 7, reads_screenshots: true });
    qc.setQueryData(["ruleset"], { formation: { GK: [1, 1], DEF: [1, 2], MID: [0, 0], FWD: [1, 2] } });
    return render(
      <QueryClientProvider client={qc}><MemoryRouter><LineupEditor data={data()} onDone={() => {}} /></MemoryRouter></QueryClientProvider>,
    );
  }
  const shots = () => fireEvent.change(screen.getByLabelText("Uit Scorito-screenshots"), {
    target: { files: [new File(["png"], "s.png", { type: "image/png" })] },
  });

  it("fills the editor, not the database: you check and save", async () => {
    POST.mockResolvedValueOnce(show(10, { 1: "basis", 5: "tribune", 2: "basis", 6: "bank", 3: "bank", 7: "basis" }, 7));
    editor();
    shots();
    expect(await screen.findByText(/Overgenomen uit je screenshots/)).toBeTruthy();
    expect(POST).toHaveBeenCalledTimes(1); // the read only
    expect(screen.getByRole("button", { name: /^Troy Parrott.*kapitein/ })).toBeTruthy();
    expect(screen.getByText(/2 verschillen met het advies/)).toBeTruthy();
  });

  it("says the captain was unreadable only when it was", async () => {
    POST.mockResolvedValueOnce(show(10, { 1: "basis", 5: "tribune", 2: "basis", 6: "bank", 3: "bank", 7: "basis" }, 7));
    editor();
    shots();
    await screen.findByText(/Overgenomen uit je screenshots/);
    fireEvent.click(screen.getByRole("button", { name: /^Troy Parrott/ })); // the captain to the bench
    fireEvent.click(screen.getByRole("button", { name: /^Ricardo Pepi/ }));
    expect(screen.getByText(/Kies een kapitein/)).toBeTruthy();
    expect(screen.queryByText(/kapitein was niet te lezen/)).toBeNull();
  });

  it("holds Opslaan while reading, and drops the notice back at the advice", async () => {
    let answer: (v: unknown) => void = () => {};
    POST.mockReturnValueOnce(new Promise((r) => { answer = r; }));
    editor();
    shots();
    const opslaan = () => screen.getByRole("button", { name: "Opslaan" }) as HTMLButtonElement;
    await screen.findByText("Je screenshots lezen…");
    expect(opslaan().disabled).toBe(true);
    answer(show(10, { 1: "basis", 5: "tribune", 2: "basis", 6: "bank", 3: "bank", 7: "basis" }, 7));
    expect(await screen.findByText(/Overgenomen uit je screenshots/)).toBeTruthy();
    expect(opslaan().disabled).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "terug naar het advies" }));
    expect(screen.queryByText(/Overgenomen uit je screenshots/)).toBeNull();
  });

  it("fills the round you are editing, whatever round is on them (or none)", async () => {
    const roles = { 1: "basis", 5: "tribune", 2: "basis", 6: "bank", 3: "bank", 7: "basis" };
    POST.mockResolvedValueOnce(show(null, roles, 7));
    editor();
    shots();
    expect(await screen.findByText(/Overgenomen uit je screenshots als ronde 10\./)).toBeTruthy();
    expect(screen.queryByText(/Er stond ronde/)).toBeNull();
    cleanup();
    POST.mockResolvedValueOnce(show(9, roles, 7));
    editor();
    shots();
    expect(await screen.findByText(/Er stond ronde 9 op: klopt dat\?/)).toBeTruthy();
    expect(screen.getByText(/2 verschillen met het advies/)).toBeTruthy();
  });

  it("leaves the lineup alone when a player isn't in this round's squad", async () => {
    POST.mockResolvedValueOnce(ok({
      round: 10,
      players: SPEC.map(([id, name, position, role], i) => tile(i === 5 ? mp(77, "Noa Lang", "FWD") : mp(id, name, position),
        { xi: "basis", bench: "bank", tribune: "tribune" }[role], { captain: id === 3 })),
    }));
    editor();
    shots();
    expect((await screen.findByRole("alert")).textContent)
      .toBe("‘Lang’ zit niet in je selectie van deze ronde. Je opstelling is niet veranderd.");
    expect(screen.getByText("Gelijk aan het advies")).toBeTruthy();
  });
});
