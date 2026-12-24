# Wraith web brand assets

Source and build inputs for the Wraith web service. Runtime files served by the
app live in `../public/brand/` (`logo-wraith.webp`, `logo-wraith.png` and
`social-card.png`).

- `logo-wraith.webp` — resized final logo used as source for runtime copies.
- `logo-wraith.png` — 1024px transparent PNG export of the final logo.
- `../public/brand/logo-wraith.png` — 512px transparent PNG runtime version.
- `readme-turtle-source.webp` — Turtle source recipe screenshot in the web UI (matches the OpenCode MCP demo).
- `readme-turtle-job.webp` — Turtle job workflow and results timeline screenshot.
- `readme-turtle-results.webp` — Turtle job results table screenshot.
- `readme-opencode-terminal.webp` — static frame from a real OpenCode TUI session using Wraith MCP (sanitized public demo data).
- `readme-opencode-demo.gif` — OpenCode TUI demo at 5× speed, delta-optimized for GIF (sanitized public demo).
- `readme-opencode-demo.webm` — 60 fps WebM version of the same OpenCode TUI capture at 5× speed.
- `build_social_card.py` — regenerates `social-card.svg` from the logo + Space Grotesk (render it to `social-card.png` and copy to `../public/brand/`).
- `fonts/` — Space Grotesk build font + font licences.
- `palette.json` — brand palette reference.

Generated files (`social-card.svg`, `brand-preview.png`, `preview.html`,
`social-card.png`) are ignored by git.
