import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";

import type { MarketPlayer, Schemas } from "../api/client";
import { api, unwrap } from "../api/client";
import { useMe, useRuleset } from "../api/hooks";
import { POSITION_LABEL } from "../format";
import { surname } from "../lineup";
import { writeDraft } from "./Picker";

type Read = Schemas["ScreenshotOut"];
type Image = Schemas["ScreenshotImage"];

const LONG_EDGE = 1568; // what the model reads at; bigger only costs upload time
const MAX_IMAGES = 3;
const SECTION_LABEL: Record<string, string> = { basis: "Basis", bank: "Bank", tribune: "Tribune" };

/** A screenshot, scaled down to a JPEG in the browser; as it is when that fails. */
export async function shrink(file: File): Promise<Image> {
  try {
    const bitmap = await createImageBitmap(file);
    const scale = Math.min(1, LONG_EDGE / Math.max(bitmap.width, bitmap.height));
    const canvas = document.createElement("canvas");
    canvas.width = Math.round(bitmap.width * scale);
    canvas.height = Math.round(bitmap.height * scale);
    const ctx = canvas.getContext("2d");
    if (!ctx) throw new Error("no canvas");
    ctx.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
    return { media_type: "image/jpeg", data: canvas.toDataURL("image/jpeg", 0.85).split(",")[1] };
  } catch {
    const data = await new Promise<string>((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result).split(",")[1] ?? "");
      reader.onerror = () => reject(reader.error);
      reader.readAsDataURL(file);
    });
    const type = (["image/png", "image/jpeg", "image/webp"] as const).find((t) => t === file.type);
    if (!type) throw new Error("Dit is geen screenshot (png of jpg).");
    return { media_type: type, data };
  }
}

/** Your team from screenshots of the Scorito app (owner, 2026-11-02, proposal C): the
 * server reads the tiles and matches them to the market; you check, then save the squad
 * and, when the screenshots show it all, that round's lineup and captain (docs/web.md). */
export function ScreenshotImport() {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const userId = useMe().data?.user_id;
  const rules = useRuleset();
  const [read, setRead] = useState<Read | null>(null);
  const [chosen, setChosen] = useState<Record<number, number>>({}); // index -> player id
  const [problem, setProblem] = useState<string | null>(null);

  const reading = useMutation({
    mutationFn: async (files: File[]) => {
      const images = await Promise.all(files.map(shrink));
      return unwrap(await api.POST("/api/team/screenshot", { body: { images } }));
    },
    onSuccess: (out) => {
      setRead(out);
      setChosen({});
    },
  });

  const pick = (list: FileList | null) => {
    const files = [...(list ?? [])];
    setProblem(null);
    if (files.length === 0) return;
    if (files.length > MAX_IMAGES) return setProblem(`Kies hooguit ${MAX_IMAGES} screenshots.`);
    reading.mutate(files);
  };

  // Every player we know: the ones read for sure plus the namesakes you chose.
  const players = (read?.players ?? []).map((p, i) =>
    p.player ?? p.candidates.find((c) => c.player_id === chosen[i]) ?? null);  // prettier-ignore
  const resolved = players.filter((p): p is MarketPlayer => p !== null);
  const unique = [...new Map(resolved.map((p) => [p.player_id, p])).values()];
  const perPos: Record<string, number> = {};
  for (const p of unique) perPos[p.position] = (perPos[p.position] ?? 0) + 1;
  const need = rules.data?.positions ?? {};
  const complete =
    !!rules.data && unique.length === rules.data.squad_size &&
    Object.entries(need).every(([pos, n]) => perPos[pos] === n);  // prettier-ignore
  const withLineup = complete && read?.lineup_round != null;

  const save = useMutation({
    mutationFn: async (lineup: boolean) => {
      const ids = (s: string) =>
        (read?.players ?? []).flatMap((p, i) => (p.section === s && players[i] ? [players[i]!.player_id] : []));
      const captain = (read?.players ?? []).findIndex((p) => p.captain);
      const body = lineup
        ? { player_ids: unique.map((p) => p.player_id), round: read!.lineup_round, xi: ids("basis"),
            bench: ids("bank"), captain_player_id: players[captain]?.player_id ?? null }  // prettier-ignore
        : { player_ids: unique.map((p) => p.player_id) };
      return unwrap(await api.POST("/api/team/screenshot/save", { body }));
    },
    onSuccess: (week) => {
      if (userId !== undefined) writeDraft(userId, null);
      qc.setQueryData(["week"], week);
      qc.invalidateQueries({ queryKey: ["me"] });
      navigate("/");
    },
  });

  const toPicker = () => {
    if (userId !== undefined) writeDraft(userId, unique);
    navigate("/selectie");
  };

  if (reading.isPending) {
    return (
      <main className="page center">
        <p className="muted" aria-busy="true">Je team lezen… dit duurt zo'n 10 seconden.</p>
      </main>
    );
  }

  if (!read) {
    return (
      <>
        <p><Link to="/selectie">‹ Terug</Link></p>
        <h1>Screenshots uit Scorito</h1>
        <p className="muted">Wij lezen je team, jij controleert. Daarna staan je selectie en je opstelling erin.</p>
        <ol className="steps">
          <li>Open de Scorito-app en ga naar je team.</li>
          <li>Maak een screenshot van het veld, scroll omlaag en maak er een van de bank en de tribune.</li>
          <li>Kies ze hier allebei.</li>
        </ol>
        <label className="btn" style={{ marginTop: 16 }}>
          Kies screenshots
          <input type="file" accept="image/png,image/jpeg,image/webp" multiple className="sr-only"
                 onChange={(e) => pick(e.target.files)} />
        </label>
        {(problem || reading.error) && (
          <p className="notice error" role="alert" style={{ marginTop: 12 }}>{problem ?? reading.error?.message}</p>
        )}
        <p className="faint" style={{ marginTop: 12 }}>
          De screenshots bewaren we niet. Liever zelf kiezen? <Link to="/selectie">Kies je spelers</Link>.
        </p>
      </>
    );
  }

  const known = read.players.filter((p) => p.status === "ok").length;
  const captain = read.players.findIndex((p) => p.captain);
  return (
    <>
      <p><button className="linklike" onClick={() => setRead(null)}>‹ Andere screenshots</button></p>
      <h1>{known} van {read.players.length} herkend</h1>
      {read.players.length === 0 ? (
        <p className="notice warn">Op deze screenshots vonden we geen spelers. Kies je team in Scorito en probeer het opnieuw.</p>
      ) : (
        <p className="muted">
          {withLineup
            ? `Ook je opstelling voor ronde ${read.lineup_round}, met ${players[captain] ? surname(players[captain]!.name) : "?"} als kapitein.`
            : read.lineup_note ?? "Klopt dit?"}
        </p>
      )}

      {read.players.map((p, i) => p.status === "ambiguous" && (
        <fieldset key={i} className="notice warn ask">
          <legend>We lazen ‘{p.name}’. Welke bedoel je?</legend>
          {p.candidates.map((c) => (
            <label key={c.player_id} className="choice">
              <input type="radio" name={`ask${i}`} checked={chosen[i] === c.player_id}
                     onChange={() => setChosen({ ...chosen, [i]: c.player_id })} />
              <span>{c.name}<small>{POSITION_LABEL[c.position]} · {c.club_name || c.club}</small></span>
            </label>
          ))}
        </fieldset>
      ))}
      {read.players.some((p) => p.status === "missing") && (
        <div className="notice warn" style={{ marginTop: 12 }}>
          Niet gevonden:{" "}
          {read.players.filter((p) => p.status === "missing")
            .map((p) => `‘${p.name}’ (${POSITION_LABEL[p.position] ?? p.position}, ${p.club})`).join(", ")}.
          Die kies je zelf in de keuzelijst.
        </div>
      )}

      {(["basis", "bank", "tribune"] as const).map((s) => {
        const here = read.players.map((p, i) => ({ p, i })).filter(({ p }) => p.section === s);
        return here.length > 0 && (
          <section key={s}>
            <h2 className="section-title">{SECTION_LABEL[s]} <span className="faint">{here.length}</span></h2>
            <div className="read-chips">
              {here.map(({ p, i }) => (
                <span key={i} className={`read-chip ${players[i] ? "ok" : "open"}`}>
                  {players[i] ? `✓ ${players[i]!.name}` : `${p.name}?`}
                  {p.captain && <b className="c" aria-label="kapitein">C</b>}
                </span>
              ))}
            </div>
          </section>
        );
      })}

      <div className="sticky-bar stack">
        {save.error && <p className="notice error" role="alert">{save.error.message}</p>}
        {complete ? (
          <>
            <button className="btn" disabled={save.isPending} onClick={() => save.mutate(withLineup)}>
              {save.isPending ? "Opslaan…" : withLineup ? "Selectie en opstelling opslaan" : "Selectie opslaan"}
            </button>
            {withLineup && save.error && (
              <button className="btn secondary" onClick={() => save.mutate(false)}>Alleen de selectie opslaan</button>
            )}
          </>
        ) : (
          read.players.length > 0 && (
            <>
              {read.players.some((p, i) => p.status === "ambiguous" && !chosen[i]) && (
                <p className="faint">Kies eerst wie je bedoelt, of maak je selectie af in de keuzelijst.</p>
              )}
              <button className="btn" onClick={toPicker}>Verder in de keuzelijst ({unique.length} van {rules.data?.squad_size ?? 18})</button>
              <p className="faint">Je opstelling vul je daarna in bij Deze week.</p>
            </>
          )
        )}
      </div>
    </>
  );
}
