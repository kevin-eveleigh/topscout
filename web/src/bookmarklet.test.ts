import { describe, expect, it } from "vitest";

import { decodeFragment, fragmentBookmarklet, postBookmarklet } from "./bookmarklet";

const code = (url: string) => decodeURIComponent(url.replace(/^javascript:/, ""));

describe("the bookmarklets", () => {
  it("are valid JavaScript", () => {
    for (const url of [fragmentBookmarklet("https://topscout.keyup.nl"), postBookmarklet("https://topscout.keyup.nl", "tsu_x")]) {
      expect(url.startsWith("javascript:")).toBe(true);
      expect(() => new Function(code(url))).not.toThrow();
    }
  });

  it("the default one carries no token and posts nothing to TopScout", () => {
    const js = code(fragmentBookmarklet("https://topscout.keyup.nl"));
    expect(js).toContain("/sync#");
    expect(js).not.toContain("/api/import");
    expect(js).not.toContain("tsu_");
  });

  it("the direct one posts to /api/import with its token", () => {
    const js = code(postBookmarklet("https://topscout.keyup.nl", "tsu_secret"));
    expect(js).toContain("https://topscout.keyup.nl/api/import");
    expect(js).toContain("tsu_secret");
  });
});

describe("the URL fragment", () => {
  it("round-trips a payload with non-ASCII names", () => {
    const payload = { format: "topscout-sync", name: "Søren Tengstedt", n: [1, 2, 3] };
    const b64 = btoa(unescape(encodeURIComponent(JSON.stringify(payload))))
      .replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
    expect(decodeFragment(`#${b64}`)).toEqual(payload);
  });

  it("rejects garbage", () => {
    expect(decodeFragment("")).toBeNull();
    expect(decodeFragment("#not-base64!!")).toBeNull();
    expect(decodeFragment(`#${btoa("[1,2]")}`)).toBeNull();
  });
});
