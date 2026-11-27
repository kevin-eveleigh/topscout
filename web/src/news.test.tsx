// Opstellingsnieuws and the injury rows' link to it (slice 7: R22, DR1-DR13).
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import type { Week } from "./api/client";
import { News } from "./pages/Week";
import { age, Opstellingsnieuws, says } from "./pages/WeekNews";

afterEach(cleanup);

const NOW = Date.parse("2026-10-22T12:05:00Z"); // Thursday 14:05 in Amsterdam

const availability = [
  { player_id: 7, name: "Sem Steijn", club: "FEY", status: "doubtful", reason: "injury",
    expected_return: null, changed_at: "2026-10-21T08:00:00Z" },
];

function week(news?: Week["news"]): Week {
  return { availability, ...(news ? { news } : {}) } as unknown as Week;
}

type Feed = NonNullable<Week["news"]>;

const claim = (over: Partial<Feed["groups"][0]["blocks"][0]["claims"][0]> = {}) => ({
  id: 1, source: "1908.nl", trusted: false, kind: "role", value: "bench", reason: null,
  quote: "Steijn begint zondag op de bank, verwacht men in De Kuip.",
  url: "https://www.1908.nl/nieuws/steijn", at: "2026-10-22T09:05:00Z", withdrawn_at: null,
  mark: null, ...over,
});

const feed = (over: Partial<Feed> = {}): Feed => ({
  checked_at: "2026-10-22T12:05:00Z",
  stale: false,
  counts: { "7": 2 },
  groups: [{
    round: 9, ongoing: false,
    blocks: [{
      player_id: 7, name: "Sem Steijn", club: "FEY", fixture_id: 3, opponent: "PSV", home: true,
      kickoff_at: "2026-10-25T13:30:00Z", confirmed: null, clash: true,
      claims: [claim(), claim({ id: 2, source: "FR12", trusted: true, value: "start" })],
      history: [{ source: "1908.nl", kind: "role", value: "start", reason: null, at: "2026-10-20T09:00:00Z" }],
    }],
  }],
  ...over,
});

describe("the injury rows (R22)", () => {
  it("render exactly as before without news, or without reports for the player", () => {
    const plain = render(<News week={week()} />).container.innerHTML;
    cleanup();
    const noReports = render(<News week={week(feed({ counts: {} }))} />).container.innerHTML;
    expect(noReports).toBe(plain);
    expect(plain).not.toContain("<a");
    expect(plain).toContain("<b>Sem Steijn</b>");
  });

  it("link to a player's reports when he has some", () => {
    render(<News week={week(feed())} />);
    const link = screen.getByRole("link", { name: "2 berichten ↓" });
    expect(link.getAttribute("href")).toBe("#news-7");
  });
});

describe("Opstellingsnieuws", () => {
  it("is a labelled section with a heading per round and a list of blocks", () => {
    render(<Opstellingsnieuws news={feed()} now={NOW} />);
    const section = screen.getByRole("region", { name: "Opstellingsnieuws" });
    expect(within(section).getByRole("heading", { level: 4 }).textContent).toBe("Speelronde 9");
    expect(within(section).getAllByRole("list")[0].children).toHaveLength(1);
    expect(section.textContent).toContain("Nog niet meegerekend in je advies en kansen.");
    expect(section.textContent).toContain("zo 25 okt vs PSV 14:30");
    expect(screen.getByText("1908.nl · 3 u")).toBeTruthy();
    expect(section.textContent).toContain("Bronnen zijn het oneens");
  });

  it("leads each report with its result as a coloured pill", () => {
    const news = feed();
    news.groups[0].blocks[0].claims = [
      claim(),
      claim({ id: 2, value: "start" }),
      claim({ id: 3, kind: "availability", value: "out", reason: "injury" }),
      claim({ id: 4, kind: "availability", value: "doubtful", reason: "rotation" }),
      claim({ id: 5, kind: "availability", value: "available" }),
      claim({ id: 6, value: "not_in_squad" }),
    ];
    render(<Opstellingsnieuws news={news} now={NOW} />);
    const pills = [...document.querySelectorAll(".claim-line .pill")];
    expect(pills.map((p) => [p.textContent, p.classList[1]])).toEqual([
      ["Bank", "amber"],
      ["Basis", "green"],
      ["Valt af (blessure)", "red"],
      ["Twijfel (rotatie)", "amber"],
      ["Fit", "green"],
      ["Niet in selectie", "red"],
    ]);
  });

  it('says "gerucht" once for the section and marks only trusted sources', () => {
    const { rerender } = render(<Opstellingsnieuws news={feed()} now={NOW} />);
    expect(screen.queryByRole("button", { name: "gerucht" })).toBeNull();
    expect(screen.getByText(/Bronnen zonder ‘betrouwbaar’ zijn nog geruchten/)).toBeTruthy();
    expect(screen.getAllByText("betrouwbaar", { selector: ".trusted" })).toHaveLength(1); // FR12
    const none = feed();
    none.groups[0].blocks[0].claims = [claim()];
    rerender(<Opstellingsnieuws news={none} now={NOW} />);
    expect(screen.getByText(/Alle bronnen zijn nog geruchten/)).toBeTruthy();
    const all = feed();
    all.groups[0].blocks[0].claims = [claim({ trusted: true })];
    rerender(<Opstellingsnieuws news={all} now={NOW} />);
    expect(screen.queryByText(/geruchten/)).toBeNull();
  });

  it("opens the full quote and the article link on tap", () => {
    render(<Opstellingsnieuws news={feed()} now={NOW} />);
    const [quote] = screen.getAllByRole("button", { name: /Steijn begint zondag/ });
    expect(quote.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(quote);
    expect(quote.getAttribute("aria-expanded")).toBe("true");
    expect(screen.getByRole("link", { name: "Lees het artikel" }).getAttribute("href")).toBe(
      "https://www.1908.nl/nieuws/steijn",
    );
  });

  it("keeps replaced claims under Eerder", () => {
    render(<Opstellingsnieuws news={feed()} now={NOW} />);
    const history = screen.getByText("Eerder (1)").closest("details")!;
    expect(history.textContent).toContain("1908.nl: verwacht in de basis");
  });

  it("strikes a withdrawn claim and marks claims against the confirmed lineup", () => {
    const news = feed();
    const block = news.groups[0].blocks[0];
    block.confirmed = "bench";
    block.claims = [
      claim({ withdrawn_at: "2026-10-22T09:20:00Z" }),
      claim({ id: 3, source: "ED", value: "bench", mark: "right" }),
      claim({ id: 4, source: "VI", value: "out", mark: "wrong" }),
    ];
    render(<Opstellingsnieuws news={news} now={NOW} />);
    expect(screen.getByText("Bevestigd: bank", { exact: false })).toBeTruthy();
    const withdrawn = document.querySelector(".claim-line.withdrawn")!;
    expect(withdrawn.querySelector(".pill")?.className).toBe("pill gone");
    expect(withdrawn.querySelector("s")?.textContent).toBe("1908.nl · ingetrokken 11:20");
    expect(screen.getByRole("img", { name: "klopte" }).textContent).toBe("✓");
    expect(screen.getByRole("img", { name: "klopte niet" }).textContent).toBe("✗");
  });

  it("says when the sources were checked when there is nothing, and when they lag", () => {
    const { rerender } = render(<Opstellingsnieuws news={feed({ groups: [], counts: {} })} now={NOW} />);
    expect(screen.getByText("Geen opstellingsnieuws over je spelers · bronnen bekeken om 14:05")).toBeTruthy();
    rerender(<Opstellingsnieuws news={feed({ stale: true, checked_at: "2026-10-21T12:05:00Z" })} now={NOW} />);
    expect(screen.getByText("Niet alle bronnen bijgewerkt sinds wo 14:05")).toBeTruthy();
    expect(screen.getByText("1908.nl · 3 u")).toBeTruthy(); // the reports stay
  });
});

describe("wording", () => {
  it("says what each value means", () => {
    expect(says("out", "injury")).toBe("valt af (blessure)");
    expect(says("not_in_squad")).toBe("verwacht niet in de selectie");
    expect(age("2026-10-22T11:45:00Z", NOW)).toBe("20 min");
    expect(age("2026-10-20T12:05:00Z", NOW)).toBe("2 d");
  });
});
