// The two rows under a shirt's name (B2): "xP 68,0 93%" and "vs AZ +7%".
import { cleanup, render } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { ShirtRows } from "./components/ShirtRows";

afterEach(cleanup);

const rows = (props: Parameters<typeof ShirtRows>[0]) =>
  [...render(<ShirtRows {...props} />).container.querySelectorAll(".info")];

describe("ShirtRows", () => {
  it("labels the points, colours the start chance and the match", () => {
    const [xp, match] = rows({ xp: 68, start: 0.93, fixtures: [{ opponent: "AZ", home: true }], vsNormal: 0.07 });
    expect(xp.textContent).toBe("xP68,093%");
    expect(xp.querySelector(".start")?.className).toBe("start hi");
    expect(match.textContent).toBe("vs AZ+7%");
    expect(match.querySelector(".pct")?.className).toBe("pct flat");
  });

  it("is amber or red for a doubtful starter and a hard match away", () => {
    const [xp, match] = rows({ xp: 46, start: 0.44, fixtures: [{ opponent: "AJA", home: false }], vsNormal: -0.24 });
    expect(xp.querySelector(".start")?.className).toBe("start mid");
    expect(match.textContent).toBe("bij AJA−24%");
    expect(match.querySelector(".pct")?.className).toBe("pct down");
    expect(rows({ xp: 0, start: 0.04, fixtures: [], vsNormal: null })[0].querySelector(".start")?.className).toBe("start lo");
  });

  it("marks a second match and a player without a match", () => {
    const two = [{ opponent: "GAE", home: true }, { opponent: "HEE", home: false }];
    expect(rows({ xp: 88.6, start: 0.95, fixtures: two, vsNormal: 0.12 })[1].textContent).toBe("vs GAE +1+12%");
    expect(rows({ xp: null, start: null, fixtures: [], vsNormal: null }).map((r) => r.textContent)).toEqual(["xP–", "speelt niet"]);
  });
});
