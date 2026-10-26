import type { Comparison } from "../lineup";
import { num } from "../format";

const ROLE: Record<string, string> = { xi: "basis", bench: "bank", tribune: "tribune" };

const points = (v: number | null | undefined) => (v === null || v === undefined ? "–" : num(v, v % 1 ? 1 : 0));

/** "+41", "−7", "±0", in the accent, red or muted. */
export function Delta({ v }: { v: number }) {
  const r = Math.round(v * 10) / 10;
  const cls = r > 0 ? "up" : r < 0 ? "down" : "eq";
  const sign = r > 0 ? "+" : r < 0 ? "−" : "±";
  return <span className={`delta ${cls}`}>{sign}{num(Math.abs(r), r % 1 ? 1 : 0)}</span>;
}

/** "Waar het verschil zat" (B2, owner 2026-10-26): only the players whose role or
 * captaincy differed, what each counted as you fielded him and in the advice, then the
 * prediction when it differed. */
export function DiffTable({ cmp, delta, prediction }: {
  cmp: Comparison;
  delta: number | null;
  prediction?: { mine: number | null; advice: number | null };
}) {
  const score = (s: { home: number; away: number } | null | undefined) => (s ? `${s.home}-${s.away}` : "–");
  return (
    <div className="calc" style={{ marginTop: 8 }}>
      <table>
        <thead>
          <tr><th>Waar het verschil zat</th><th className="r">Jij</th><th className="r">Advies</th></tr>
        </thead>
        <tbody>
          {cmp.players.map((p) => (
            <tr key={p.player_id}>
              <td>{p.name}{p.club && <span className="club-label">{p.club}</span>}</td>
              <td className="r">{ROLE[p.role]}{p.captain && " C"}<br /><b className="num">{points(p.points)}</b></td>
              <td className="r">{ROLE[p.advice_role]}{p.advice_captain && " C"}<br /><b className="num">{points(p.advice_points)}</b></td>
            </tr>
          ))}
          {cmp.prediction && (
            <tr>
              <td>Voorspelling</td>
              <td className="r">{score(cmp.prediction.mine)}{prediction && <><br /><b className="num">{points(prediction.mine)}</b></>}</td>
              <td className="r">{score(cmp.prediction.advice)}{prediction && <><br /><b className="num">{points(prediction.advice)}</b></>}</td>
            </tr>
          )}
          {delta !== null && (
            <tr className="total"><td>Verschil</td><td className="r" colSpan={2}><Delta v={delta} /></td></tr>
          )}
        </tbody>
      </table>
    </div>
  );
}
