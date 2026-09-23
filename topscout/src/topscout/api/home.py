# ruff: noqa: E501 -- the page is one HTML literal; wrapping it would only hurt readability.
"""The public landing page at `/`: a placeholder until slice 5 puts the PWA there."""

from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import HTMLResponse

router = APIRouter()

PAGE = """<!doctype html>
<html lang="nl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<meta name="color-scheme" content="light dark">
<title>TopScout</title>
<link rel="icon" href="data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100'><text y='.9em' font-size='90'>&#9917;</text></svg>">
<style>
:root { --bg: #f6f7f4; --fg: #1b1f1a; --muted: #5d665b; --accent: #1f7a3a; --card: #fff; --line: #dfe3dc; }
@media (prefers-color-scheme: dark) {
  :root { --bg: #111411; --fg: #e8ece6; --muted: #9aa597; --accent: #4cc36f; --card: #1a1e19; --line: #2a3028; }
}
* { box-sizing: border-box; }
body { margin: 0; min-height: 100vh; display: grid; place-items: center; padding: 24px 16px;
  background: var(--bg); color: var(--fg);
  font: 16px/1.55 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; }
main { max-width: 34rem; width: 100%; }
.badge { display: inline-block; font-size: 12px; letter-spacing: .06em; text-transform: uppercase;
  color: var(--accent); border: 1px solid var(--accent); border-radius: 999px; padding: 2px 10px; }
h1 { font-size: clamp(2.2rem, 8vw, 3.2rem); line-height: 1.05; margin: 16px 0 8px; letter-spacing: -.02em; }
h1 span { color: var(--accent); }
.lead { font-size: 1.15rem; color: var(--muted); margin: 0 0 28px; }
ul { list-style: none; padding: 0; margin: 0 0 28px; background: var(--card);
  border: 1px solid var(--line); border-radius: 12px; }
li { padding: 14px 16px; border-top: 1px solid var(--line); }
li:first-child { border-top: 0; }
li b { display: block; }
li small { color: var(--muted); font-size: .92rem; }
footer { color: var(--muted); font-size: .85rem; }
</style>
</head>
<body>
<main>
  <span class="badge">In ontwikkeling</span>
  <h1>Top<span>Scout</span></h1>
  <p class="lead">Beslissingshulp voor Scorito TopCoach: het beste team voor elke speelronde van de Eredivisie, exact uitgerekend.</p>
  <ul>
    <li><b>Exacte optimalisatie</b><small>Opstelling, transfers en kapitein worden met een solver bepaald, niet gegokt.</small></li>
    <li><b>Actuele data</b><small>Aftrapmomenten, deadlines, opstellingen en blessures worden automatisch bijgehouden.</small></li>
    <li><b>Projecties per speler</b><small>Verwachte punten per ronde, getoetst op het vorige seizoen.</small></li>
  </ul>
  <footer>TopScout is nog niet publiek beschikbaar.</footer>
</main>
</body>
</html>
"""


@router.get("/", response_class=HTMLResponse, include_in_schema=False)
def home() -> HTMLResponse:
    return HTMLResponse(PAGE, headers={"Cache-Control": "public, max-age=300"})
