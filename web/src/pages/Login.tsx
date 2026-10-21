import { useMutation } from "@tanstack/react-query";
import { type FormEvent, useState } from "react";
import { useSearchParams } from "react-router-dom";

import { api, unwrap } from "../api/client";

/** Sign in with a magic link. `invite` is set on /join/<code>. */
export function EmailForm({ invite, cta }: { invite?: string; cta: string }) {
  const [email, setEmail] = useState("");
  const [params] = useSearchParams();
  const send = useMutation({
    mutationFn: async () => {
      // Where to land after the link: kept on this device, the link itself stays short.
      const next = params.get("next");
      if (next?.startsWith("/")) sessionStorage.setItem("ts.next", next);
      return unwrap(await api.POST("/api/auth/request", { body: { email, invite } }));
    },
  });
  const submit = (e: FormEvent) => {
    e.preventDefault();
    send.mutate();
  };
  if (send.isSuccess) {
    return (
      <div className="notice ok" role="status">
        <b>Check je mail.</b>
        <br />
        We stuurden een link naar {email}. Hij werkt 15 minuten en één keer. Niets ontvangen? Kijk in
        je spam of <a href="" onClick={(e) => { e.preventDefault(); send.reset(); }}>probeer opnieuw</a>.
      </div>
    );
  }
  return (
    <form onSubmit={submit} className="stack">
      <div>
        <label htmlFor="email">E-mailadres</label>
        <input id="email" type="email" autoComplete="email" inputMode="email" required
               value={email} onChange={(e) => setEmail(e.target.value)} />
      </div>
      {send.error && <p className="notice error" role="alert">{send.error.message}</p>}
      <button className="btn" type="submit" disabled={send.isPending || !email}>
        {send.isPending ? "Versturen…" : cta}
      </button>
    </form>
  );
}

const INVITE_MAIL = "topscout@keyup.nl";

const FEATURES: [string, string][] = [
  ["Advies per speelronde", "Opstelling, formatie en kapitein uit jouw eigen 18 spelers, met de verwachte punten erbij."],
  ["Gouden wissels", "De drie beste wisselplannen, en wat het model aanneemt over geblesseerde spelers."],
  ["Altijd actueel", "Aftrap, deadlines, blessures, schorsingen en opstellingen worden automatisch bijgehouden. Schuift een wedstrijd, dan schuift de deadline mee."],
  ["Seintjes via Telegram", "Het advies op de deadlinedag, 30 minuten voor de deadline wie van je spelers start, en nieuws zodra een speler uitvalt."],
  ["Je selectie in twee minuten", "Kies je 18 spelers op je telefoon, of sync ze met één klik vanaf scorito.com."],
];

// Phone screenshots (dev data), 540 px wide; `height` keeps the layout from jumping.
const SCREENS = [
  { src: "/screens/advies.webp", height: 1169, caption: "Advies",
    alt: "Het advies voor een speelronde: opstelling en kapitein op het veld" },
  { src: "/screens/wissels.webp", height: 972, caption: "Gouden wissels",
    alt: "Kapitein, voorspelling en de drie beste plannen voor gouden wissels" },
  { src: "/screens/selectie.webp", height: 1169, caption: "Je selectie",
    alt: "Je 18 spelers kiezen op je telefoon" },
];

/** The front page for signed-out visitors (at `/` and `/login`): sign in first, then what
 * TopScout is, and how to ask for an invite. */
export function Login() {
  return (
    <main className="page landing">
      <header className="stack hero">
        <div className="brand-row">
          <div className="brand">Top<span>Scout</span></div>
          <span className="badge">Privé-bèta</span>
        </div>
        <p className="lead">Beslissingshulp voor Scorito TopCoach in de Eredivisie.</p>
        <p className="muted">Log in met je e-mailadres. Je krijgt een link, geen wachtwoord.</p>
        <EmailForm cta="Stuur inloglink" />
      </header>

      <section aria-labelledby="wat">
        <h2 id="wat">Wat is TopScout?</h2>
        <p>
          TopScout rekent elke speelronde de beste opstelling, kapitein en voorspelling uit voor
          jouw eigen TopCoach-selectie. Een rekenmodel schat per speler de verwachte punten, op
          basis van uitslagen, speeltijd, blessures en opstellingen. Een solver zoekt daarmee het
          beste team: exact uitgerekend, niet op gevoel.
        </p>
        <p className="muted">
          Je zet je opstelling zelf in Scorito; TopScout verandert daar niets. Andere deelnemers
          zien jouw selectie en advies niet.
        </p>
      </section>

      <section aria-label="Schermafbeeldingen">
        <div className="screens">
          {SCREENS.map(({ src, height, caption, alt }) => (
            <figure key={src}>
              <img src={src} alt={alt} loading="lazy" width={540} height={height} />
              <figcaption>{caption}</figcaption>
            </figure>
          ))}
        </div>
      </section>

      <section aria-labelledby="kan">
        <h2 id="kan">Wat het doet</h2>
        <ul className="features">
          {FEATURES.map(([title, text]) => (
            <li key={title}>
              <b>{title}</b>
              <span>{text}</span>
            </li>
          ))}
        </ul>
      </section>

      <section className="invite-card" aria-labelledby="uitnodiging">
        <h2 id="uitnodiging">Alleen op uitnodiging</h2>
        <p>
          TopScout is een privé-bèta voor een kleine groep spelers, en alleen op uitnodiging te
          gebruiken. Interesse? Mail naar{" "}
          <a href={`mailto:${INVITE_MAIL}?subject=${encodeURIComponent("Uitnodiging TopScout")}`}>
            {INVITE_MAIL}
          </a>{" "}
          en vraag een uitnodiging aan.
        </p>
      </section>

      <footer className="faint">
        <p>
          TopScout is een onafhankelijk hulpmiddel en niet verbonden aan Scorito. Je
          Scorito-wachtwoord heeft TopScout nooit nodig.
        </p>
        <p>
          <a href="/docs/behind-the-scenes/">Achter de schermen</a>: hoe TopScout werkt en
          waarom het zo gebouwd is (in het Engels).
        </p>
      </footer>
    </main>
  );
}
