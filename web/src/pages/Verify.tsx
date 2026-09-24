import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef } from "react";
import { Link, useNavigate } from "react-router-dom";

import { api, ApiError, unwrap } from "../api/client";

/** The magic link lands here. The token sits in the fragment and is posted, so a mail
 * scanner that opens the link can't use it up. */
export function Verify() {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const token = new URLSearchParams(window.location.hash.slice(1)).get("token") ?? "";
  const verify = useMutation({
    mutationFn: async () => unwrap(await api.POST("/api/auth/verify", { body: { token } })),
    onSuccess: (out) => {
      history.replaceState(null, "", window.location.pathname);
      qc.clear();
      const next = sessionStorage.getItem("ts.next");
      sessionStorage.removeItem("ts.next");
      navigate(next ?? (out.new_user ? "/selectie" : "/"), { replace: true });
    },
  });
  const started = useRef(false);
  useEffect(() => {
    if (!started.current) {
      started.current = true;
      verify.mutate();
    }
  }, [verify]);
  const code = verify.error instanceof ApiError ? verify.error.code : undefined;
  return (
    <main className="page center">
      {verify.error ? (
        <div className="stack" style={{ maxWidth: 360 }}>
          <h2>{code === "expired" ? "Link verlopen" : code === "used" ? "Link al gebruikt" : "Link werkt niet"}</h2>
          <p className="muted">{verify.error.message}</p>
          <Link className="btn" to="/login">Nieuwe link aanvragen</Link>
        </div>
      ) : (
        <p className="muted" aria-busy="true">Bezig met inloggen…</p>
      )}
    </main>
  );
}
