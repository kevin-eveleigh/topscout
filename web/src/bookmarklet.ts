// The sync bookmarklet, generated for this app's origin (design: "How the app learns
// what friends actually submitted"; spike proposal 8).
//
// It runs on scorito.com in the user's own logged-in browser and reads their team
// through Scorito's API with their own session: `teamselection` (the 18),
// `weekselection` (roles, formation, captain) and, when the page loaded them,
// `matchofweekprediction` and `teamselectionsubstitute`. Nothing is parsed here; the
// server stores the raw responses and parses them (so a parser fix needs no new
// bookmarklet).
//
// - "fragment" (default): opens TopScout at /sync#<payload>; the signed-in web app posts
//   it. No token in the bookmarklet, and no request to our domain from scorito.com, so
//   Scorito's report-only CSP has nothing to report.
// - "post": POSTs straight to /api/import with the user's import token (D7).

const READER = `
if(!/(^|\\.)scorito\\.com$/.test(location.hostname))throw new Error('Open eerst je team op scorito.com.');
var route=location.pathname.match(/\\/footballmanager\\/(\\d+)\\/(\\d+)/);
if(!route)throw new Error('Open eerst de pagina met je TopCoach-team.');
var urls=performance.getEntriesByType('resource').map(function(e){return e.name});
var last=function(re){var m=urls.filter(function(u){return re.test(u)});return m.length?m[m.length-1]:null};
var week=last(/\\/v1\\.0\\/weekselection\\/\\d+/);
if(!week)throw new Error('Herlaad de Scorito-pagina, wacht tot je spelers er staan en probeer opnieuw.');
var key=Object.keys(localStorage).find(function(k){return k.indexOf('oidc.user:')===0});
var token=key&&JSON.parse(localStorage.getItem(key)||'{}').access_token;
if(!token)throw new Error('Je Scorito-login is niet leesbaar. Log opnieuw in en probeer het nog eens.');
var get=async function(u){var r=await fetch(u,{headers:{Authorization:'Bearer '+token}});if(!r.ok)throw new Error('Scorito gaf '+r.status+'. Herlaad en probeer opnieuw.');return r.json()};
var soft=async function(u){try{return u?await get(u):null}catch(e){return null}};
var phases=await get('https://footballmanager-query.scorito.com/v1.0/gamePhase/'+route[1]);
var open=phases.filter(function(p){return Date.parse(p.teamSelectionOpensAt)<=Date.now()}).sort(function(a,b){return Date.parse(b.teamSelectionOpensAt)-Date.parse(a.teamSelectionOpensAt)});
var phase=null,team=null;
for(var i=0;i<open.length&&!team;i++){var t=await soft('https://footballmanager-prediction-query.scorito.com/v1.0/teamselection/'+open[i].id+'/'+route[2]);if(t&&(t.selectedTeamPlayerEnrichedIds||[]).length){phase=open[i];team=t}}
if(!team)throw new Error('Scorito heeft geen opgeslagen team voor deze ronde. Sla je team op en probeer opnieuw.');
var payload={format:'topscout-sync',version:1,marketId:+route[1],roundOrder:+route[2],gamePhaseId:phase.id,
team:team,week:await get(week.split('?')[0]),
prediction:await soft(last(/\\/matchofweekprediction\\/\\d+/)),
substitutes:await soft(last(/\\/teamselectionsubstitute\\/\\d+/)),
at:new Date().toISOString()};
`;

function wrap(body: string): string {
  const code = `(async()=>{${body}})();`;
  return `javascript:${encodeURIComponent(code.replace(/\n/g, ""))}`;
}

export function fragmentBookmarklet(origin: string): string {
  // The tab opens at the click (a popup blocker only allows that), then gets its URL.
  return wrap(`
var w=window.open('about:blank','_blank');
try{${READER}
var b=btoa(unescape(encodeURIComponent(JSON.stringify(payload)))).replace(/\\+/g,'-').replace(/\\//g,'_').replace(/=+$/,'');
var to=${JSON.stringify(`${origin}/sync#`)}+b;
if(w){w.location.href=to}else{location.href=to}
}catch(e){if(w)w.close();alert('TopScout: '+e.message)}`);
}

export function postBookmarklet(origin: string, importToken: string): string {
  return wrap(`
try{${READER}
var r=await fetch(${JSON.stringify(`${origin}/api/import`)},{method:'POST',headers:{'Content-Type':'application/json',Authorization:'Bearer '+${JSON.stringify(importToken)}},body:JSON.stringify(payload)});
var j=await r.json().catch(function(){return{}});
if(!r.ok)throw new Error(j.detail||('TopScout gaf '+r.status));
alert('TopScout: selectie voor ronde '+j.round+' ontvangen'+(j.status==='locked'?' (na de deadline).':'.'));
}catch(e){alert('TopScout: '+e.message)}`);
}

/** The payload a fragment carries (base64url JSON), or null. */
export function decodeFragment(hash: string): Record<string, unknown> | null {
  const raw = hash.replace(/^#/, "");
  if (!raw) return null;
  try {
    const b64 = raw.replace(/-/g, "+").replace(/_/g, "/");
    const json = decodeURIComponent(escape(atob(b64 + "===".slice((b64.length + 3) % 4))));
    const value = JSON.parse(json);
    return value && typeof value === "object" && !Array.isArray(value) ? value : null;
  } catch {
    return null;
  }
}
