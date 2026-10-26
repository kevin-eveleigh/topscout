import { num } from "../format";

type Fixture = { opponent: string; home: boolean };

/** "+7%", "−24%" */
export function signedPct(v: number): string {
  const r = Math.round(v * 100);
  return `${r >= 0 ? "+" : "−"}${Math.abs(r)}%`;
}

/** The start chance's colour: green from 70%, amber from 40%, red below. */
export const startBand = (v: number) => (v >= 0.7 ? "hi" : v >= 0.4 ? "mid" : "lo");

/** The ± against his normal match: green from +10%, red from −10%, else grey (as the
 * player detail's "t.o.v. normaal"). */
export const matchBand = (v: number) => (v >= 0.1 ? "up" : v <= -0.1 ? "down" : "flat");

/** The two rows under a shirt's name (B2, owner 2026-10-26): "xP 68,0 93%" (the start
 * chance as coloured text) and "vs AZ +7%" (the match, with the points if he starts there
 * against his normal match; "+1" when his club plays twice). */
export function ShirtRows({ xp, start, fixtures, vsNormal }: {
  xp: number | null | undefined;
  start: number | null | undefined;
  fixtures: Fixture[];
  vsNormal: number | null | undefined;
}) {
  const f = fixtures[0];
  return (
    <>
      <span className="info">
        <span className="k">xP</span>{num(xp)}
        {start !== null && start !== undefined && (
          <span className={`start ${startBand(start)}`}>{Math.round(start * 100)}%</span>
        )}
      </span>
      <span className="info">
        {f ? `${f.home ? "vs" : "bij"} ${f.opponent}${fixtures.length > 1 ? " +1" : ""}` : "speelt niet"}
        {f && vsNormal !== null && vsNormal !== undefined && (
          <span className={`pct ${matchBand(vsNormal)}`}>{signedPct(vsNormal)}</span>
        )}
      </span>
    </>
  );
}

/** Above the pitch: what the rows under each shirt mean. */
export function ShirtLegend() {
  return (
    <p className="legend-top">
      <b>xP</b> verwachte punten · <b>%</b> kans op een basisplaats · <b>vs</b>/<b>bij</b> de
      tegenstander, met ± t.o.v. een normale wedstrijd. Tik op een speler voor meer informatie.
    </p>
  );
}
