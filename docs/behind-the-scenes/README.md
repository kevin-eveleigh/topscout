# Behind the scenes

Seven static pages that show how TopScout works, for people outside the project: the
product, the architecture, the projection model, the solver, the news layer and the design
choices. They replace the four separate explainer artifacts made during slices 1–7
(System Map, Projections, Solver Spike, News Layer), brought to one style and to the state
of 21 October 2026; updated on 27 October 2026 for "what you fielded" and the labelled
pitch (product, choices, system map, overview).

- `index.html` is the overview; every page links to every other through the top bar and
  a previous/next pager, in reading order.
- `site.css` holds the shared tokens (light and dark), layout and the SVG vocabulary the
  drawings use. Page-specific styles stay in each page's `<style>`.
- `img/` holds the design boards from the reviews, rendered to JPEG.
- No build step and no JavaScript framework: fonts come from Google Fonts, the charts on
  `projections.html` and `solver.html` are small inline scripts.

Production serves them at `/docs/behind-the-scenes/`: the Dockerfile copies this folder
into the web root and `topscout/api/web.py` serves a folder's `index.html`; the front page
links to them. Elsewhere, any static web server will do (`index.html` is the
entry).
When the facts change, update the page that owns them and the "state" date in its header.
