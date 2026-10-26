import { Fragment, useState } from "react";
import { Link, useNavigate } from "react-router-dom";

import { useRounds } from "../api/hooks";
import { Delta, DiffTable } from "../components/Compare";
import { num } from "../format";

const points = (v: number | null) => (v === null ? "–" : num(v, v % 1 ? 1 : 0));

/** `/rondes`, "Alle rondes" (D1, owner 2026-10-26): every played round, your points next
 * to the advice's (lineup plus prediction). The season comparison counts only finished
 * rounds that have both (like for like). Tap a round for where the difference was. */
export function RoundsPage() {
  const rounds = useRounds();
  const navigate = useNavigate();
  const [open, setOpen] = useState<number | null>(null);
  const back = () => (window.history.length > 1 ? navigate(-1) : navigate("/"));
  const data = rounds.data;
  return (
    <>
      <p style={{ margin: "0 0 8px" }}>
        <button className="linklike" style={{ textDecoration: "none", color: "var(--accent)" }} onClick={back}>
          ‹ Terug
        </button>
      </p>
      <h1>Alle rondes</h1>
      {rounds.isPending ? (
        <div aria-busy="true"><div className="skeleton" style={{ height: 240, marginTop: 16 }} /></div>
      ) : !data ? (
        <p className="notice error" role="alert">{rounds.error?.message ?? "Kon de rondes niet laden."}</p>
      ) : (
        <>
          <div className="hsum" style={{ marginTop: 12 }}>
            <div className="faint">
              Seizoen {data.season} · {data.rounds.filter((r) => r.entered).length} van {data.rounds.length}{" "}
              rondes ingevuld · {data.advice_used}× het advies gebruikt
            </div>
            {data.points !== null && data.advice_points !== null ? (
              <>
                <div className="hsum-line">
                  <span className="big"><Delta v={data.points - data.advice_points} /></span>
                  <span className="muted">jij {points(data.points)} · advies {points(data.advice_points)}</span>
                </div>
                <div className="faint">
                  Over {data.compared} {data.compared === 1 ? "gespeelde ronde" : "gespeelde rondes"} die je invulde, opstelling + voorspelling
                </div>
              </>
            ) : (
              <p className="muted" style={{ margin: "6px 0 0" }}>
                Nog niets te vergelijken: vul bij een gespeelde ronde in wat je opstelde.
              </p>
            )}
          </div>
          {data.rounds.length === 0 ? (
            <p className="muted">Er is nog geen ronde gespeeld.</p>
          ) : (
            <table className="htable">
              <thead>
                <tr><th>Ronde</th><th>Jij</th><th>Advies</th><th>±</th></tr>
              </thead>
              <tbody>
                {data.rounds.map((r) => {
                  const canOpen = r.entered && !!r.differences && !r.differences.same;
                  const isOpen = open === r.round && canOpen;
                  const delta = r.points !== null && r.advice_points !== null ? r.points - r.advice_points : null;
                  return (
                    <Fragment key={r.round}>
                      <tr className={isOpen ? "open" : undefined}>
                        <td>
                          {canOpen ? (
                            <button className="row-btn" aria-expanded={isOpen}
                                    onClick={() => setOpen(isOpen ? null : r.round)}>
                              Ronde {r.round} <span className="gs-chev" aria-hidden="true">{isOpen ? "▾" : "▸"}</span>
                            </button>
                          ) : (
                            <>Ronde {r.round}</>
                          )}
                          {r.same_as_advice && <span className="same">= advies</span>}
                          {!r.done && <span className="faint"> · loopt nog</span>}
                        </td>
                        <td>
                          {r.entered ? (
                            <b>{points(r.points)}</b>
                          ) : r.has_advice ? (
                            <Link to={`/opstelling/${r.round}`}>Invullen</Link>
                          ) : (
                            <span className="miss">–</span>
                          )}
                        </td>
                        <td>{points(r.advice_points)}</td>
                        <td>{delta !== null && r.entered ? <Delta v={delta} /> : <span className="miss">–</span>}</td>
                      </tr>
                      {isOpen && (
                        <tr>
                          <td colSpan={4} className="exp">
                            <DiffTable cmp={r.differences!} delta={null} />
                            <Link className="more" to={`/opstelling/${r.round}`}>Wijzigen</Link>
                          </td>
                        </tr>
                      )}
                    </Fragment>
                  );
                })}
              </tbody>
            </table>
          )}
        </>
      )}
    </>
  );
}
