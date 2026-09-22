// TopScout slice-1 probe. Run it as a bookmarklet on scorito.com while logged in.
// It only READS: your own team-selection responses (shape plus values), on a poule
// member's page the round data Scorito already loaded for that member (what you can
// see yourself), the Scorito API endpoints the page called, and whether a cross-origin
// POST is allowed.
// The single outbound request is a dummy {"probe":1} to httpbin.org, so the CSP test
// names no TopScout domain in Scorito's violation reports. Nothing is saved anywhere;
// the report is copied to your clipboard for you to paste back into the chat.
(async () => {
  const report = { probe: 'topscout-slice1', version: 2, at: new Date().toISOString(), page: location.pathname };
  const violations = [];
  document.addEventListener('securitypolicyviolation', (e) => {
    violations.push({ directive: e.violatedDirective, blocked: e.blockedURI, disposition: e.disposition });
  });

  // 1. The CSP this page actually runs under (headers can differ from <meta>).
  report.metaCsp = [...document.querySelectorAll('meta[http-equiv="Content-Security-Policy"]')].map((m) => m.content);
  report.userAgent = navigator.userAgent;
  report.standalone = window.matchMedia('(display-mode: standalone)').matches;

  // 2. Scorito API endpoints this page has called, ids collapsed to {n}.
  const apiHosts = /(^|\.)scorito\.com$/;
  const endpoints = new Set();
  for (const entry of performance.getEntriesByType('resource')) {
    try {
      const url = new URL(entry.name);
      if (apiHosts.test(url.hostname) && url.hostname !== location.hostname) {
        endpoints.add(`${url.hostname}${url.pathname}`.replace(/\d+/g, '{n}'));
      }
    } catch {}
  }
  report.endpoints = [...endpoints].sort();

  // 3. Shape of the lineup responses, if we're on a team page.
  const shape = (value, depth = 0) => {
    if (Array.isArray(value)) return value.length ? [`len=${value.length}`, shape(value[0], depth + 1)] : ['len=0'];
    if (value && typeof value === 'object') {
      if (depth > 4) return '{…}';
      return Object.fromEntries(Object.entries(value).map(([k, v]) => [k, shape(v, depth + 1)]));
    }
    return value; // scalar values are kept so roles and enums are readable
  };
  const typeCounts = (payload) =>
    Array.isArray(payload?.players)
      ? payload.players.reduce((acc, p) => ({ ...acc, [p.type]: (acc[p.type] || 0) + 1 }), {})
      : null;
  const route = location.pathname.match(/\/footballmanager\/(\d+)\/(\d+)/);
  const oidcKey = Object.keys(localStorage).find((k) => k.startsWith('oidc.user:'));
  const token = oidcKey ? JSON.parse(localStorage.getItem(oidcKey) || '{}').access_token : null;
  report.loggedIn = Boolean(token);
  if (route && token) {
    const headers = { Authorization: `Bearer ${token}` };
    const get = async (url) => {
      const r = await fetch(url, { headers });
      return r.ok ? r.json() : { httpStatus: r.status };
    };
    const weekUrls = performance.getEntriesByType('resource').map((e) => e.name).filter((u) => /\/v1\.0\/weekselection\/\d+/.test(u));
    const marketRoundId = Number(weekUrls.at(-1)?.match(/weekselection\/(\d+)/)?.[1]);
    if (marketRoundId) {
      const week = await get(`https://footballmanager-prediction-query.scorito.com/v1.0/weekselection/${marketRoundId}`);
      report.weekselection = shape(week);
      report.weekselectionTypeCounts = typeCounts(week); // which type is starter/bench/tribune
    } else {
      report.weekselection = 'not on this page: reload the team page, wait for players, rerun';
    }
    const phases = await get(`https://footballmanager-query.scorito.com/v1.0/gamePhase/${route[1]}`);
    report.gamePhases = Array.isArray(phases)
      ? phases.map((p) => ({ id: p.id, budget: p.transferBudget, opens: p.teamSelectionOpensAt, deadline: p.teamSelectionDeadline, golden: p.goldenSubstituteAmount, goldenBonus: p.goldenSubstituteBonusPoints }))
      : phases;
    const current = Array.isArray(phases) ? phases.filter((p) => Date.parse(p.teamSelectionOpensAt) <= Date.now()).at(-1) : null;
    if (current) {
      report.teamselection = shape(await get(`https://footballmanager-prediction-query.scorito.com/v1.0/teamselection/${current.id}/${route[2]}`));
    }
  }

  // 3b. On a poule member's page: what a rival's round data exposes (roles? captain?).
  const opponentUrl = performance.getEntriesByType('resource').map((e) => e.name)
    .filter((u) => /\/opponentprediction\/\d+\/\d+/.test(u)).at(-1);
  if (opponentUrl && token) {
    const r = await fetch(opponentUrl, { headers: { Authorization: `Bearer ${token}` } });
    const body = r.ok ? await r.json() : { httpStatus: r.status };
    report.opponentprediction = shape(body);
    report.opponentTypeCounts = typeCounts(body);
  }

  // 4. Can a bookmarklet POST cross-origin from here?
  try {
    const r = await fetch('https://httpbin.org/post', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ probe: 1 }),
    });
    report.crossOriginPost = { ok: r.ok, status: r.status };
  } catch (error) {
    report.crossOriginPost = { ok: false, error: String(error) };
  }
  await new Promise((resolve) => setTimeout(resolve, 300)); // let violation events arrive
  report.cspViolations = violations;

  const text = JSON.stringify(report, null, 1);
  try {
    await navigator.clipboard.writeText(text);
    alert('TopScout probe: report copied. Paste it into the chat.');
  } catch {
    console.log(text);
    alert('TopScout probe: clipboard blocked. The report is in the console (Cmd+Opt+J).');
  }
})();
