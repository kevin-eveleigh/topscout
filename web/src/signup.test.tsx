// A new friend's first steps: the magic link (opened again while still signed in) and the
// squad picker keeping its picks when the page is left before saving.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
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

const ok = (data: unknown) => ({ data, response: new Response(null, { status: 200 }) });
const refused = (status: number, detail: unknown) =>
  ({ error: { detail }, response: new Response(null, { status }) });

const PLAYERS = [
  { player_id: 1, name: "Ricardo Pepi", club: "PSV", position: "FWD", price: 2_000_000 },
  { player_id: 2, name: "Guus Til", club: "PSV", position: "MID", price: 1_500_000 },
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
  it("keeps the picks after leaving the page, until saved or started over", async () => {
    GET.mockResolvedValue(ok(PLAYERS));
    const first = wrap(<Picker />, "/selectie");
    fireEvent.click(await screen.findByRole("button", { name: "Ricardo Pepi toevoegen" }));
    expect(screen.getByText("1 gekozen")).toBeTruthy();
    first.unmount();

    wrap(<Picker />, "/selectie");
    expect(await screen.findByText(/staat nog klaar/)).toBeTruthy();
    expect(screen.getByText("1 gekozen")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Opnieuw beginnen" }));
    expect(screen.queryByText("1 gekozen")).toBeNull();
    expect(readDraft(7)).toBeNull();
  });

  it("drops picks older than a week", () => {
    const at = new Date(Date.now() - 8 * 86_400_000).toISOString();
    localStorage.setItem("ts.picker.7", JSON.stringify({ at, players: PLAYERS }));
    expect(readDraft(7)).toBeNull();
    expect(readDraft(7, new Date(at).getTime() + 86_400_000)?.players).toHaveLength(2);
  });
});
