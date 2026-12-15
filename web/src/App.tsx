import type { ReactNode } from "react";
import { Navigate, NavLink, Route, Routes, useLocation } from "react-router-dom";

import { ApiError } from "./api/client";
import { useMe } from "./api/hooks";
import { GoldenSubsPage } from "./pages/GoldenSubs";
import { Join } from "./pages/Join";
import { LineupPage } from "./pages/Lineup";
import { Login } from "./pages/Login";
import { Picker } from "./pages/Picker";
import { RebuildSteps, RebuildSwap } from "./pages/RebuildSteps";
import { RoundsPage } from "./pages/Rounds";
import { ScreenshotImport } from "./pages/ScreenshotImport";
import { Settings } from "./pages/Settings";
import { SyncLanding } from "./pages/Sync";
import { Verify } from "./pages/Verify";
import { WeekPage } from "./pages/Week";

const ICON = {
  width: 18, height: 18, viewBox: "0 0 24 24", fill: "none", stroke: "currentColor",
  strokeWidth: 1.75, strokeLinecap: "round", strokeLinejoin: "round", "aria-hidden": true,
} as const;

function BallIcon() {
  return (
    <svg {...ICON}>
      <circle cx="12" cy="12" r="10" />
      <path d="M12 8l3.8 2.76-1.45 4.48h-4.7L8.2 10.76z" fill="currentColor" />
      <path d="M12 8v-3M7.62 3.01L12 5l4.38-1.99M15.8 10.76l2.86-.92M19.19 5.05l-.53 4.79 3.24 3.55M14.35 15.24l1.76 2.42M20.83 16.69l-4.72.97-2.37 4.19M9.65 15.24l-1.76 2.42M10.26 21.85l-2.37-4.19-4.72-.97M8.2 10.76l-2.86-.92M2.1 13.39l3.24-3.55-.53-4.79" />
    </svg>
  );
}

function CogIcon() {
  return (
    <svg {...ICON}>
      <path d="M12.22 2h-.44a2 2 0 0 0-2 2v.18a2 2 0 0 1-1 1.73l-.43.25a2 2 0 0 1-2 0l-.15-.08a2 2 0 0 0-2.73.73l-.22.38a2 2 0 0 0 .73 2.73l.15.1a2 2 0 0 1 1 1.72v.51a2 2 0 0 1-1 1.74l-.15.09a2 2 0 0 0-.73 2.73l.22.38a2 2 0 0 0 2.73.73l.15-.08a2 2 0 0 1 2 0l.43.25a2 2 0 0 1 1 1.73V20a2 2 0 0 0 2 2h.44a2 2 0 0 0 2-2v-.18a2 2 0 0 1 1-1.73l.43-.25a2 2 0 0 1 2 0l.15.08a2 2 0 0 0 2.73-.73l.22-.39a2 2 0 0 0-.73-2.73l-.15-.08a2 2 0 0 1-1-1.74v-.5a2 2 0 0 1 1-1.74l.15-.09a2 2 0 0 0 .73-2.73l-.22-.38a2 2 0 0 0-2.73-.73l-.15.08a2 2 0 0 1-2 0l-.43-.25a2 2 0 0 1-1-1.73V4a2 2 0 0 0-2-2z" />
      <circle cx="12" cy="12" r="3" />
    </svg>
  );
}

function Tabs() {
  return (
    <nav className="tabs" aria-label="Hoofdmenu">
      <NavLink to="/" end>
        <BallIcon />
        Deze week
      </NavLink>
      <NavLink to="/instellingen">
        <CogIcon />
        Instellingen
      </NavLink>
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
        <Route path="/selectie/screenshot" element={<Private tabs={false}><ScreenshotImport /></Private>} />
        <Route path="/gouden-wissels" element={<Private tabs={false}><GoldenSubsPage /></Private>} />
        <Route path="/opstelling/:ronde" element={<Private tabs={false}><LineupPage /></Private>} />
        <Route path="/wissels" element={<Private tabs={false}><RebuildSteps /></Private>} />
        <Route path="/wissels/wijzigen" element={<Private tabs={false}><RebuildSwap /></Private>} />
        <Route path="/rondes" element={<Private tabs={false}><RoundsPage /></Private>} />
        <Route path="/instellingen" element={<Private><Settings /></Private>} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </div>
  );
}
