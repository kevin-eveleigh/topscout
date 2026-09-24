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

export function Login() {
  return (
    <main className="page">
      <div style={{ marginTop: "18vh" }} className="stack">
        <div className="brand">Top<span>Scout</span></div>
        <p className="muted">Log in met je e-mailadres. Je krijgt een link, geen wachtwoord.</p>
        <EmailForm cta="Stuur inloglink" />
        <p className="faint">TopScout is alleen op uitnodiging.</p>
      </div>
    </main>
  );
}
