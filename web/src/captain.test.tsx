// "Kapitein en voorspelling", and its marked panel in a super-captain round.
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import type { Week } from "./api/client";
import { CaptainAndPrediction } from "./pages/Week";

afterEach(cleanup);

function week(factor: number): Week {
  return {
    captain_factor: factor,
    recommendation: {
      captain_factor: factor, expected_points: 812.4, prediction: null,
      players: [{ player_id: 7, name: "Sem Steijn", captain: true }],
    },
  } as unknown as Week;
}

describe("CaptainAndPrediction", () => {
  it("is the plain panel in a normal round", () => {
    const { container } = render(<CaptainAndPrediction week={week(2)} selected={null} onPick={() => {}} />);
    expect(screen.getByText("Kapitein en voorspelling")).toBeTruthy();
    expect(screen.getByText("kapitein ×2")).toBeTruthy();
    expect(container.querySelector(".panel.super")).toBeNull();
    expect(screen.queryByText(/Superkapitein/)).toBeNull();
  });

  it("is outlined and says superkapitein in a super-captain round", () => {
    const { container } = render(<CaptainAndPrediction week={week(3)} selected={null} onPick={() => {}} />);
    expect(screen.getByText("Superkapitein en voorspelling")).toBeTruthy();
    expect(screen.getByText("superkapitein ×3")).toBeTruthy();
    expect(screen.getByText("Superkapitein-weekend")).toBeTruthy();
    expect(container.querySelector(".panel.super")).not.toBeNull();
  });
});
