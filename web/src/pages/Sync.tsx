import { useEffect, useRef, useState } from "react";
import { Link, Navigate } from "react-router-dom";

import { ApiError } from "../api/client";
import { useMe, useSync } from "../api/hooks";
import { decodeFragment } from "../bookmarklet";

const KEY = "ts.sync";

/** The bookmarklet lands here with the team in the URL fragment (proposal 8). The
 * fragment never reaches a server; this page posts it with the user's session. Signed
 * out, the payload waits in sessionStorage while the user signs in. */
export function SyncLanding() {
  const me = useMe();
  const sync = useSync();
  const [paste, setPaste] = useState("");
  const [pasteError, setPasteError] = useState<string | null>(null);
  const sent = useRef(false);

  // Take the payload out of the address bar at once (it stays out of history).
  const [payload] = useState<Record<string, unknown> | null>(() => {
    const fromHash = decodeFragment(window.location.hash);
    if (fromHash) {
      sessionStorage.setItem(KEY, JSON.stringify(fromHash));
      history.replaceState(null, "", "/sync");
      return fromHash;
    }
    const kept = sessionStorage.getItem(KEY);
    return kept ? JSON.parse(kept) : null;
  });

  useEffect(() => {
    if (payload && me.data && !sent.current) {
      sent.current = true;
      sync.mutate({ payload, via: "bookmarklet" }, { onSettled: () => sessionStorage.removeItem(KEY) });
    }
  }, [payload, me.data, sync]);

  if (me.error instanceof ApiError && me.error.status === 401) {
    return <Navigate to="/login?next=/sync" replace />;
  }

  const submitPaste = () => {
    setPasteError(null);
    try {
      const value = JSON.parse(paste);
      sync.mutate({ payload: value, via: "paste" });
    } catch {
      setPasteError("Dat is geen geldige JSON. Plak precies wat de bladwijzer kopieerde.");
    }
  };

  return (
    <main className="page stack">
      <h1>Sync vanaf Scorito</h1>
      {sync.isPending && <p className="muted" aria-busy="true">Je team wordt verwerkt…</p>}
      {sync.isSuccess && (
        <div className="notice ok" role="status">
          <b>Selectie voor speelronde {sync.data.round} ontvangen ✓</b>
          <br />
          {sync.data.roster_created ? "Je selectie is bijgewerkt; het advies wordt opnieuw berekend." : "Je selectie was al bekend."}
          {sync.data.notes.length > 0 && <><br /><span className="faint">{sync.data.notes.join(" · ")}</span></>}
        </div>
      )}
      {sync.error && <p className="notice error" role="alert">{sync.error.message}</p>}
      {(sync.isSuccess || sync.error) && <Link className="btn" to="/">Naar deze week</Link>}

      {!payload && !sync.isPending && !sync.isSuccess && (
        <>
          <p className="muted">
            Gebruik de TopScout-bladwijzer op je teampagina op scorito.com. Die opent deze pagina met
            je team. Heb je een gekopieerde sync, plak hem dan hieronder.
          </p>
          <label htmlFor="paste">Geplakte sync</label>
          <textarea id="paste" value={paste} onChange={(e) => setPaste(e.target.value)} />
          {pasteError && <p className="notice error" role="alert">{pasteError}</p>}
          <button className="btn" disabled={!paste.trim()} onClick={submitPaste}>Versturen</button>
          <Link className="btn secondary" to="/instellingen#sync">De bladwijzer installeren</Link>
        </>
      )}
    </main>
  );
}
