import type { ReactNode } from "react";
import { Navigate, NavLink, Route, Routes, useLocation } from "react-router-dom";

import { ApiError } from "./api/client";
import { useMe } from "./api/hooks";
import { Join } from "./pages/Join";
import { Login } from "./pages/Login";
import { Picker } from "./pages/Picker";
import { Settings } from "./pages/Settings";
import { SyncLanding } from "./pages/Sync";
import { Verify } from "./pages/Verify";
import { WeekPage } from "./pages/Week";

function Tabs() {
  return (
    <nav className="tabs" aria-label="Hoofdmenu">
      <NavLink to="/" end>
        Deze week
      </NavLink>
      <NavLink to="/instellingen">Instellingen</NavLink>
    </nav>
  );
}

/** Pages behind sign-in. Signed out: `signedOut` in place (the front page at `/`), or to
 * /login and back here. */
function Private({ children, tabs = true, signedOut }: {
  children: ReactNode; tabs?: boolean; signedOut?: ReactNode;
}) {
  const me = useMe();
  const location = useLocation();
  if (me.isPending) {
    return (
      <main className="page" aria-busy="true">
        <div className="skeleton" style={{ width: "40%", height: 26 }} />
        <div className="skeleton" style={{ width: "60%" }} />
      </main>
    );
  }
  if (me.error instanceof ApiError && me.error.status === 401) {
    if (signedOut) return <>{signedOut}</>;
    const next = location.pathname + location.search;
    return <Navigate to={`/login?next=${encodeURIComponent(next)}`} replace />;
  }
  if (me.error) {
    return (
      <main className="page">
        <p className="notice error" role="alert">
          TopScout is even niet bereikbaar. Probeer het zo opnieuw.
        </p>
      </main>
    );
  }
  return (
    <>
      <main className="page">{children}</main>
      {tabs && <Tabs />}
    </>
  );
}

export function App() {
  return (
    <div className="app">
      <Routes>
        <Route path="/login" element={<Login />} />
        <Route path="/login/verify" element={<Verify />} />
        <Route path="/join/:code" element={<Join />} />
        <Route path="/sync" element={<SyncLanding />} />
        <Route path="/" element={<Private signedOut={<Login />}><WeekPage /></Private>} />
        <Route path="/selectie" element={<Private tabs={false}><Picker /></Private>} />
        <Route path="/instellingen" element={<Private><Settings /></Private>} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </div>
  );
}
