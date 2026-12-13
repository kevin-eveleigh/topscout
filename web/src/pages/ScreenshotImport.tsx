import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";

import type { MarketPlayer, Schemas } from "../api/client";
import { api, unwrap } from "../api/client";
import { useMe, useRuleset } from "../api/hooks";
import { useElapsed, WaitBar } from "../components/WaitBar";
import { POSITION_LABEL, price } from "../format";
import { fold } from "../lineup";
import { clubLabel, PickSheet, writeDraft } from "./Picker";

type Read = Schemas["ScreenshotOut"];
type Image = Schemas["ScreenshotImage"];
type Tile = Schemas["ReadPlayer"];

const LONG_EDGE = 1568; // what the model reads at; bigger only costs upload time
export const MAX_IMAGES = 3;
const SECTION_LABEL: Record<string, string> = { basis: "Basis", bank: "Bank", tribune: "Tribune" };
const EXPECTED_S = 10; // a read takes 8-10 s (spike, 2026-11-02)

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

/** One to three screenshots, scaled down in the browser, read by the server (nothing kept). */
export async function readScreenshots(files: File[]): Promise<Read> {
  if (files.length > MAX_IMAGES) throw new Error(`Kies hooguit ${MAX_IMAGES} screenshots.`);
  const images = await Promise.all(files.map(shrink));
  return unwrap(await api.POST("/api/team/screenshot", { body: { images } }));
}

/** Your team from screenshots of the Scorito app (owner, 2026-11-02, proposal C): the
 * server reads the tiles and matches them to the market; you check, then save the squad
 * (docs/web.md). The lineup is set later, after the advice (owner, 2026-11-23). */
export function ScreenshotImport() {
  const navigate = useNavigate();
  // From "aanpassen" on the weekly rebuild: these 18 become the base it counts from (R3).
  const [params] = useSearchParams();
  const asBase = params.get("herbouw") === "1";
  const qc = useQueryClient();
  const userId = useMe().data?.user_id;
  const rules = useRuleset();
  const [read, setRead] = useState<Read | null>(null);
  const [chosen, setChosen] = useState<Record<number, MarketPlayer>>({}); // tile index -> your pick
  const [problem, setProblem] = useState<string | null>(null);
  const [editing, setEditing] = useState<number | null>(null); // the tile whose player you swap

  const reading = useMutation({
    mutationFn: readScreenshots,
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

  // Every player we know per tile: the one you picked, else the one read for sure.
  const players = (read?.players ?? []).map((p, i) => chosen[i] ?? p.player ?? null);
  const resolved = players.filter((p): p is MarketPlayer => p !== null);
  const unique = [...new Map(resolved.map((p) => [p.player_id, p])).values()];
  const perPos: Record<string, number> = {};
  for (const p of unique) perPos[p.position] = (perPos[p.position] ?? 0) + 1;
  const need = rules.data?.positions ?? {};
  const complete =
    !!rules.data && unique.length === rules.data.squad_size &&
    Object.entries(need).every(([pos, n]) => perPos[pos] === n);  // prettier-ignore

  // The squad only (owner, 2026-11-23): the advice is solved for it, and you set the
  // round's lineup after seeing that advice. The sections and captain are just shown.
  const save = useMutation({
    mutationFn: async () =>
      unwrap(await api.POST("/api/team/squad", { body: { player_ids: unique.map((p) => p.player_id), rebuild_base: asBase } })),
    onSuccess: (week) => {
      if (userId !== undefined) writeDraft(userId, null);
      qc.setQueryData(["week"], week);
      qc.invalidateQueries({ queryKey: ["me"] });
      navigate("/");
    },
  });

  const toPicker = () => {
    if (userId !== undefined) writeDraft(userId, unique);
    navigate(asBase ? "/selectie?herbouw=1" : "/selectie");
  };

  if (reading.isPending) return <Reading />;

  if (!read) {
    return (
      <>
        <p><Link to="/selectie">‹ Terug</Link></p>
        <h1>Screenshots uit Scorito</h1>
        <p className="muted">Wij lezen je team, jij controleert. Daarna rekenen we je advies uit.</p>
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

  const known = players.filter(Boolean).length; // read, or picked by you since
  const unfound = read.players.filter((p, i) => p.status === "missing" && !players[i]);
  return (
    <>
      <p><button className="linklike" onClick={() => setRead(null)}>‹ Andere screenshots</button></p>
      <h1>{known} van {read.players.length} herkend</h1>
      {read.players.length === 0 ? (
        <p className="notice warn">Op deze screenshots vonden we geen spelers. Kies je team in Scorito en probeer het opnieuw.</p>
      ) : (
        <p className="muted">
          Klopt dit? Met je selectie rekenen we je advies uit; je opstelling kies je daarna zelf.
        </p>
      )}

      {read.players.map((p, i) => p.status === "ambiguous" && (
        <fieldset key={i} className="notice warn ask">
          <legend>We lazen ‘{p.name}’. Welke bedoel je?</legend>
          {p.candidates.map((c) => (
            <label key={c.player_id} className="choice">
              <input type="radio" name={`ask${i}`} checked={chosen[i]?.player_id === c.player_id}
                     onChange={() => setChosen({ ...chosen, [i]: c })} />
              <span>{c.name}<small>{POSITION_LABEL[c.position]} · {c.club_name || c.club}</small></span>
            </label>
          ))}
        </fieldset>
      ))}
      {unfound.length > 0 && (
        <div className="notice warn" style={{ marginTop: 12 }}>
          Niet gevonden:{" "}
          {unfound.map((p) => `‘${p.name}’ (${POSITION_LABEL[p.position] ?? p.position}, ${p.club})`).join(", ")}.
          Tik ze hieronder aan en kies ze zelf.
        </div>
      )}

      {read.players.length > 0 && (
        <p className="faint" style={{ marginTop: 12 }}>Klopt een speler niet? Tik hem aan om hem te wisselen.</p>
      )}
      {(["basis", "bank", "tribune"] as const).map((s) => {
        const here = read.players.map((p, i) => ({ p, i })).filter(({ p }) => p.section === s);
        return here.length > 0 && (
          <section key={s}>
            <h2 className="section-title">{SECTION_LABEL[s]} <span className="faint">{here.length}</span></h2>
            <div className="read-chips">
              {here.map(({ p, i }) => (
                <button key={i} type="button" className={`read-chip ${players[i] ? "ok" : "open"}`}
                        onClick={() => setEditing(i)}
                        aria-label={players[i] ? `${players[i]!.name}${p.captain ? ", kapitein" : ""}: wisselen`
                                               : `‘${p.name}’ kiezen`}>
                  {players[i] ? `✓ ${players[i]!.name}` : `${p.name}?`}
                  {p.captain && <b className="c" aria-hidden="true">C</b>}
                  <span className="edit" aria-hidden="true">✎</span>
                </button>
              ))}
            </div>
          </section>
        );
      })}

      <div className="sticky-bar stack">
        {save.error && <p className="notice error" role="alert">{save.error.message}</p>}
        {complete ? (
          <>
            <button className="btn" disabled={save.isPending} onClick={() => save.mutate()}>
              {save.isPending ? "Opslaan…" : "Selectie opslaan"}
            </button>
            <p className="faint">
              Of <button className="linklike" onClick={toPicker}>pas je selectie aan in de keuzelijst</button>.
            </p>
          </>
        ) : (
          read.players.length > 0 && (
            <>
              {read.players.some((p, i) => p.status === "ambiguous" && !players[i]) && (
                <p className="faint">Kies eerst wie je bedoelt, of maak je selectie af in de keuzelijst.</p>
              )}
              <button className="btn" onClick={toPicker}>Verder in de keuzelijst ({unique.length} van {rules.data?.squad_size ?? 18})</button>
            </>
          )
        )}
      </div>

      {editing !== null && read.players[editing] && (
        <SwapSheet tile={read.players[editing]} current={players[editing]}
                   taken={new Set(players.flatMap((p, j) => (p && j !== editing ? [p.player_id] : [])))}
                   onPick={(p) => { setChosen({ ...chosen, [editing]: p }); setEditing(null); }}
                   onClose={() => setEditing(null)} />
      )}
    </>
  );
}

/** While the screenshots are read: a bar that keeps moving (owner, 2026-11-23). Leaving
 * or reloading asks first, as the read would start over. */
function Reading() {
  const elapsed = useElapsed();
  useEffect(() => {
    const stay = (e: BeforeUnloadEvent) => {
      e.preventDefault();
      e.returnValue = ""; // older Chrome and Safari only ask with this set
    };
    window.addEventListener("beforeunload", stay);
    return () => window.removeEventListener("beforeunload", stay);
  }, []);
  const step = elapsed < 2 ? "Screenshots versturen…" : elapsed < 6 ? "Spelers lezen…" : "Spelers zoeken in de spelerslijst…";
  return (
    <main className="page center reading">
      <div>
        <h1>Je team lezen</h1>
        <WaitBar elapsed={elapsed} expected={EXPECTED_S} label="Je team lezen" />
        <p className="muted" aria-live="polite">
          {elapsed < 20 ? step : "Het duurt wat langer dan normaal. Nog even…"}
        </p>
        <p className="faint">Dit duurt zo'n {EXPECTED_S} seconden. Laat deze pagina open, anders begint het opnieuw.</p>
      </div>
    </main>
  );
}

/** One tile's player, swapped: the namesakes and the read club first, else search the
 * market. Players already on another tile can't be picked twice. */
function SwapSheet({ tile, current, taken, onPick, onClose }: {
  tile: Tile; current: MarketPlayer | null; taken: Set<number>;
  onPick: (p: MarketPlayer) => void; onClose: () => void;
}) {
  const [q, setQ] = useState("");
  const market = useQuery({
    queryKey: ["players"],
    queryFn: async () => unwrap(await api.GET("/api/players")),
    staleTime: 10 * 60_000,
  });
  const all = market.data ?? [];
  const samePos = (p: MarketPlayer) => p.position === tile.position;
  const near = [...new Map(
    [...tile.candidates, ...all.filter((p) => samePos(p) && p.club === tile.club)].map((p) => [p.player_id, p]),
  ).values()];  // prettier-ignore
  const found = q.trim()
    ? all.filter((p) => fold(`${p.name} ${p.club} ${p.club_name ?? ""}`).includes(fold(q.trim())))
        .sort((a, b) => Number(samePos(b)) - Number(samePos(a))).slice(0, 40)  // prettier-ignore
    : null;
  const row = (p: MarketPlayer) => {
    const on = p.player_id === current?.player_id;
    const twice = !on && taken.has(p.player_id);
    return (
      <li key={p.player_id} className="pick">
        <span className="name">{p.name}
          <small>{POSITION_LABEL[p.position]} · {clubLabel(p)} · {twice ? "staat er al in" : price(p.price)}</small>
        </span>
        <button className={on ? "on" : ""} disabled={twice} onClick={() => onPick(p)}
                aria-label={on ? `${p.name} houden` : `${p.name} kiezen`}>{on ? "✓" : "+"}</button>
      </li>
    );
  };
  const where = [POSITION_LABEL[tile.position] ?? tile.position, tile.club, SECTION_LABEL[tile.section]]
    .filter(Boolean).join(" · ");  // prettier-ignore
  return (
    <PickSheet title={`Wie is ‘${tile.name}’?`} sub={`Gelezen: ${where}`} onClose={onClose}
               filter={
                 <div style={{ padding: "6px 16px 0" }}>
                   <label htmlFor="swap-q" className="sr-only">Zoek op naam</label>
                   <input id="swap-q" type="search" value={q} onChange={(e) => setQ(e.target.value)}
                          placeholder="Zoek op naam of club" autoComplete="off" />
                 </div>
               }>
      {market.isError && (
        <p className="notice error" role="alert" style={{ marginTop: 12 }}>
          De spelerslijst kon niet laden. Probeer het zo opnieuw, of maak je selectie af in de keuzelijst.
        </p>
      )}
      {found ? (
        <ul className="lineup" aria-live="polite">
          {found.map(row)}
          {found.length === 0 && market.isSuccess && <li className="faint" style={{ padding: 12 }}>Niemand gevonden.</li>}
        </ul>
      ) : (
        <>
          {current && !near.some((p) => p.player_id === current.player_id) && (
            <ul className="lineup">{row(current)}</ul>
          )}
          {near.length > 0 && (
            <section>
              <h3 className="section-title group">{tile.candidates.length > 0 ? "Bedoel je" : clubLabel(near[0])}</h3>
              <ul className="lineup">{near.map(row)}</ul>
            </section>
          )}
          {market.isPending && <p className="faint">Spelers laden…</p>}
          <p className="faint" style={{ marginTop: 12 }}>Niet erbij? Zoek hierboven op naam.</p>
        </>
      )}
    </PickSheet>
  );
}
