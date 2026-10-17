import { describe, expect, it } from "vitest";

import { parsePlan, places, planLink, planQuery, withoutOut } from "./goldenSubs";

describe("the golden-sub calculator's URL state", () => {
  it("round-trips a plan with its return guesses", () => {
    const state = { outs: [12, 34], ins: [56], returns: { 12: 14, 78: null } };
    expect(planQuery(state).toString()).toBe("uit=12%2C34&in=56&terug=12%3A14%2C78%3Aniet");
    expect(parsePlan(planQuery(state))).toEqual(state);
  });

  it("ignores what it cannot read", () => {
    const got = parsePlan(new URLSearchParams("uit=12,x,12,-3&terug=5:soon,6,:7,8:9"));
    expect(got).toEqual({ outs: [12], ins: [], returns: { 8: 9 } });
  });

  it("links an advised plan", () => {
    expect(planLink([1, 2], [3, 4])).toBe("/gouden-wissels?uit=1%2C2&in=3%2C4");
    expect(planLink([], [])).toBe("/gouden-wissels");
  });

  it("drops the in that only the removed out made room for", () => {
    const pos = (id: number) => ({ 1: "DEF", 2: "FWD", 3: "DEF", 4: "FWD" })[id] ?? "?";
    const state = { outs: [1, 2], ins: [3, 4], returns: { 9: 12 } };
    expect(withoutOut(state, 2, pos)).toEqual({ outs: [1], ins: [3], returns: { 9: 12 } });
  });

  it("names the open places", () => {
    expect(places({ FWD: 1 })).toBe("een aanvaller");
    expect(places({ DEF: 2, MID: 1 })).toBe("2 verdedigers en een middenvelder");
  });
});
