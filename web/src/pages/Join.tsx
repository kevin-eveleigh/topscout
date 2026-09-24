import { useQuery } from "@tanstack/react-query";
import { useParams } from "react-router-dom";

import { api, unwrap } from "../api/client";
import { EmailForm } from "./Login";

export function Join() {
  const { code = "" } = useParams();
  const invite = useQuery({
    queryKey: ["invite", code],
    queryFn: async () =>
      unwrap(await api.GET("/api/auth/invite/{code}", { params: { path: { code } } })),
  });
  return (
    <main className="page">
      <div style={{ marginTop: "14vh" }} className="stack">
        <div className="brand">Top<span>Scout</span></div>
        {invite.isPending && <div className="skeleton" />}
        {invite.data?.valid && (
          <>
            <h2>Je bent uitgenodigd voor {invite.data.league}</h2>
            <p className="muted">
              TopScout rekent elke speelronde je beste opstelling, kapitein en voorspelling uit voor
              je eigen Scorito-selectie, en seint je via Telegram als er iets verandert.
            </p>
            <EmailForm invite={code} cta="Maak mijn account" />
          </>
        )}
        {(invite.data && !invite.data.valid) || invite.error ? (
          <p className="notice error" role="alert">
            Deze uitnodiging is niet (meer) geldig. Vraag degene die je uitnodigde om een nieuwe link.
          </p>
        ) : null}
      </div>
    </main>
  );
}
