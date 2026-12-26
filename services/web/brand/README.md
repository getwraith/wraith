# Wraith web brand assets

Source and build inputs for the Wraith web service. Runtime files served by the
app live in `../public/brand/` (`logo-wraith.webp`, `logo-wraith.png` and
`social-card.png`).

- `logo-wraith.webp` — resized final logo used as source for runtime copies.
- `logo-wraith.png` — 1024px transparent PNG export of the final logo.
- `../public/brand/logo-wraith.png` — 512px transparent PNG runtime version.
- `readme-wraith-overview.webp` — fresh seeded workspace overview (collection posture, egress, agent connection and delivery).
- `readme-wraith-connect.webp` — Connect page with the MCP endpoint, readiness test and client snippets.
- `readme-turtle-source.webp` — Turtle iframe source recipe and sample preview in the web UI (matches the OpenCode MCP demo).
- `readme-turtle-job.webp` — Turtle job workflow, timeline and local delivery channels.
- `readme-turtle-results.webp` — Turtle job results table with the 14 persisted families.
- `readme-wraith-delivery.webp` — Delivery page with channel health, signed webhook setup and delivery log.
- `readme-wraith-runs.webp` — Runs history with filters and exports from the seeded demo.
- `readme-wraith-settings.webp` — Tabbed settings, tokens and workspace controls.
- `readme-opencode-terminal.webp` — poster frame from the single-tab OpenCode TUI session using the Wraith remote MCP server.
- `readme-opencode-demo.gif` — same single-tab OpenCode TUI capture at 5× speed, optimized for GIF.
- `readme-opencode-demo.webm` — WebM version of the single-tab OpenCode TUI capture at 5× speed.

The seeded demo workspace is created from a live scrape of the public Scrape
This Site turtle frames demo: one source, one Turtles job with three runs, two
delivery channels, two workspaces members, a proxy pool entry and a personal
OpenCode token. Screenshots and the terminal capture contain only that public
demo data.
- `build_social_card.py` — regenerates `social-card.svg` from the logo + Space Grotesk (render it to `social-card.png` and copy to `../public/brand/`).
- `fonts/` — Space Grotesk build font + font licences.
- `palette.json` — brand palette reference.

Generated files (`social-card.svg`, `brand-preview.png`, `preview.html`,
`social-card.png`) are ignored by git.
