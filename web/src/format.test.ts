import { describe, expect, it } from "vitest";

import { countdown, num, when } from "./format";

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
});
