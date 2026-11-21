import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";

import type { SettingsOut } from "../api/client";
import { api, unwrap } from "../api/client";
import { useLinkTelegram, useLogout, useMe, useSettings } from "../api/hooks";
import { fragmentBookmarklet, postBookmarklet } from "../bookmarklet";

const PREFS: [keyof SettingsOut["prefs"], string, string][] = [
  ["nudge", "Herinnering op de deadlinedag", "Het advies, 's middags voor een avonddeadline."],
  ["advice_changes", "Advies gewijzigd", "Als het advies na je herinnering verandert: wie erin en eruit gaat, en waarom."],
  ["final_call", "Laatste oproep, 30 minuten voor de deadline", "Wie van je spelers in de eerste wedstrijd start."],
  ["availability", "Blessures en schorsingen", "Zodra de status van een van je spelers verandert."],
  ["deadline_moves", "Verschoven deadline", "Als een eerste wedstrijd verplaatst wordt."],
  ["captain", "Speelt je kapitein?", "Zodra de opstelling van zijn wedstrijd bekend is, met een vervanger als hij niet start."],
];
// Shown only while the news layer is open to this user (`news` in the settings).
const NEWS_PREFS: typeof PREFS = [
  ["captain_news", "Vroeg bericht over je kapitein", "Na de deadline, als een betrouwbare bron meldt dat hij niet start. De bevestigde opstelling volgt."],
];

/** A draggable bookmarklet. React 19 refuses to render `javascript:` hrefs (it swaps in
 * an error), so the href is set on the element itself after render. */
function Bookmarklet({ code, label }: { code: string; label: string }) {
  const ref = useRef<HTMLAnchorElement>(null);
  useEffect(() => {
    ref.current?.setAttribute("href", code);
  }, [code]);
  return (
    <a ref={ref} className="bookmarklet" draggable
       onClick={(e) => { e.preventDefault(); alert("Sleep deze knop naar je bladwijzerbalk."); }}>
      {label}
    </a>
  );
}

export function Settings() {
  const settings = useSettings();
  const me = useMe();
  const qc = useQueryClient();
  const navigate = useNavigate();
  const logout = useLogout();
  const [token, setToken] = useState<string | null>(null);
  const origin = window.location.origin;

  const setPrefs = useMutation({
    mutationFn: async (prefs: SettingsOut["prefs"]) =>
      unwrap(await api.PUT("/api/settings/prefs", { body: prefs })),
    onSuccess: (data) => qc.setQueryData(["settings"], data),
  });
  const linkTelegram = useLinkTelegram();
  const unlinkTelegram = useMutation({
    mutationFn: async () => {
      await api.DELETE("/api/settings/telegram");
    },
    onSuccess: () => qc.invalidateQueries({ queryKey: ["settings"] }),
  });
  const newToken = useMutation({
    mutationFn: async () => unwrap(await api.POST("/api/settings/import-token")),
    onSuccess: (out) => {
      setToken(out.token);
      qc.invalidateQueries({ queryKey: ["settings"] });
    },
  });
  const revokeToken = useMutation({
    mutationFn: async () => {
      await api.DELETE("/api/settings/import-token");
    },
    onSuccess: () => {
      setToken(null);
      qc.invalidateQueries({ queryKey: ["settings"] });
    },
  });

  const s = settings.data;
  return (
    <>
      <h1>Instellingen</h1>

      <section className="setting" aria-labelledby="tg">
        <h3 id="tg" className="section-title">Telegram</h3>
        {s?.telegram_linked ? (
          <div className="stack">
            <p style={{ margin: 0 }}>Gekoppeld{s.telegram_username ? ` als @${s.telegram_username}` : ""} ✓</p>
            <button className="btn danger" onClick={() => unlinkTelegram.mutate()}>Ontkoppelen</button>
          </div>
        ) : (
          <div className="stack">
            <p className="muted" style={{ margin: 0 }}>
              Herinneringen en blessurenieuws via Telegram. Koppelen opent de TopScout-bot; tik daar
              op Start.
            </p>
            <button className="btn" disabled={linkTelegram.isPending} onClick={() => linkTelegram.mutate()}>
              Koppel Telegram
            </button>
            {linkTelegram.error && <p className="notice error" role="alert">{linkTelegram.error.message}</p>}
          </div>
        )}
      </section>

      {s && (
        <section className="setting" aria-labelledby="em">
          <h3 id="em" className="section-title">E-mail</h3>
          <label className="switch">
            <span>
              Herinneringen per e-mail
              <small className="faint" style={{ display: "block", fontWeight: 400 }}>
                Naar {me.data?.email}. Kan ook naast Telegram.
              </small>
            </span>
            <input type="checkbox" role="switch" checked={s.prefs.email}
                   onChange={(e) => setPrefs.mutate({ ...s.prefs, email: e.target.checked })} />
          </label>
        </section>
      )}

      {s && (
        <section className="setting" aria-labelledby="notif">
          <h3 id="notif" className="section-title">Berichten</h3>
          <p className="faint" style={{ margin: "0 0 6px" }}>
            {s.telegram_linked || s.prefs.email
              ? `Via ${[s.telegram_linked && "Telegram", s.prefs.email && "e-mail"].filter(Boolean).join(" en ")}.`
              : "Koppel Telegram of zet e-mail aan om ze te krijgen."}
          </p>
          {[...PREFS, ...(s.news ? NEWS_PREFS : [])].map(([key, title, hint]) => (
            <label key={key} className="switch">
              <span>
                {title}
                <small className="faint" style={{ display: "block", fontWeight: 400 }}>{hint}</small>
              </span>
              <input type="checkbox" role="switch" checked={s.prefs[key]}
                     onChange={(e) => setPrefs.mutate({ ...s.prefs, [key]: e.target.checked })} />
            </label>
          ))}
        </section>
      )}

      <section className="setting" id="sync" aria-labelledby="bm">
        <h3 id="bm" className="section-title">Selectie bijwerken</h3>
        <div className="stack">
          <p className="muted" style={{ margin: 0 }}>
            Op de telefoon kies je je spelers met de hand. Op een laptop kan het met één klik vanaf
            scorito.com:
          </p>
          <ol className="muted" style={{ margin: 0, paddingLeft: 20 }}>
            <li>Sleep deze knop naar je bladwijzerbalk:</li>
          </ol>
          <p style={{ margin: "4px 0" }}>
            <Bookmarklet code={fragmentBookmarklet(origin)} label="TopScout sync" />
          </p>
          <ol className="muted" start={2} style={{ margin: 0, paddingLeft: 20 }}>
            <li>Open je team op scorito.com en wacht tot je spelers er staan.</li>
            <li>Klik op de bladwijzer. TopScout opent in een nieuw tabblad met je selectie.</li>
          </ol>
          <button className="btn secondary" onClick={() => navigate("/selectie")}>Spelers met de hand kiezen</button>
        </div>
        <details style={{ marginTop: 14 }}>
          <summary className="faint">Zonder nieuw tabblad (met importsleutel)</summary>
          <div className="stack" style={{ marginTop: 10 }}>
            <p className="faint" style={{ margin: 0 }}>
              Deze bladwijzer stuurt je team direct naar TopScout met een persoonlijke sleutel die
              alleen je selectie mag bijwerken. Een nieuwe sleutel maakt de oude ongeldig.
            </p>
            {token ? (
              <>
                <p style={{ margin: "4px 0" }}>
                  <Bookmarklet code={postBookmarklet(origin, token)} label="TopScout sync (direct)" />
                </p>
                <p className="faint" style={{ margin: 0 }}>Sleep hem nu; de sleutel wordt niet opnieuw getoond.</p>
              </>
            ) : (
              <button className="btn secondary" onClick={() => newToken.mutate()}>
                {s?.has_import_token ? "Nieuwe sleutel maken" : "Sleutel maken"}
              </button>
            )}
            {s?.has_import_token && (
              <button className="btn danger" onClick={() => revokeToken.mutate()}>Sleutel intrekken</button>
            )}
          </div>
        </details>
      </section>

      {me.data?.invite_code && (
        <section className="setting" aria-labelledby="inv">
          <h3 id="inv" className="section-title">Uitnodigen ({me.data.league})</h3>
          <p className="token">{`${origin}/join/${me.data.invite_code}`}</p>
          <button className="btn secondary"
                  onClick={() => navigator.clipboard.writeText(`${origin}/join/${me.data!.invite_code}`)}>
            Kopieer uitnodigingslink
          </button>
        </section>
      )}

      <section className="setting">
        <p className="faint" style={{ margin: "0 0 10px" }}>Ingelogd als {me.data?.email}</p>
        <button className="btn secondary"
                onClick={() => logout.mutate(undefined, { onSuccess: () => navigate("/login") })}>
          Uitloggen
        </button>
      </section>
    </>
  );
}
