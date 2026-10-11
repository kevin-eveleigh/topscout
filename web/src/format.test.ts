import { describe, expect, it } from "vitest";

import { assumption, countdown, num, when } from "./format";

describe("formatting", () => {
  it("shows Amsterdam time across the DST change", () => {
    expect(when("2026-10-23T18:00:00Z")).toMatch(/vr 23 okt 20:00/);
    expect(when("2026-10-30T19:00:00Z")).toMatch(/vr 30 okt 20:00/);
  });

  it("counts down", () => {
    const now = Date.parse("2026-10-07T12:00:00Z");
    expect(countdown("2026-10-09T16:12:00Z", now)).toBe("2d 4u 12m");
    expect(countdown("2026-10-07T15:05:00Z", now)).toBe("3u 05m");
    expect(countdown("2026-10-07T11:00:00Z", now)).toBe("gesloten");
  });

  it("uses a decimal comma", () => {
    expect(num(8.4)).toBe("8,4");
    expect(num(null)).toBe("–");
  });

  it("says what the model assumes about an unavailable player", () => {
    const now = new Date("2026-10-06T12:00:00Z");
    const out = { status: "out", reason: "injury", expected_return: null };
    expect(assumption(out, now)).toBe(
      "Geblesseerd, geen hersteldatum: we gaan uit van afwezig tot het einde van de seizoenshelft.",
    );
    expect(assumption({ ...out, reason: "suspension", expected_return: "2026-11-10" }, now)).toBe(
      "Geschorst, verwacht terug 10 nov: tot dan gerekend als afwezig.",
    );
    expect(assumption({ ...out, reason: null, expected_return: "2026-10-01" }, now)).toMatch(/^Afwezig, hersteldatum 1 okt verstreken/);
    expect(assumption({ ...out, status: "doubtful" }, now)).toMatch(/^Twijfelachtig/);
    expect(assumption(null, now)).toBeNull();
  });
});
