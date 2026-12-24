# Wraith web brand assets

Source and build inputs for the Wraith web service. Runtime files served by the
app live in `../public/brand/` (`logo-wraith.webp`, `logo-wraith.png` and
`social-card.png`).

- `logo-wraith.webp` — resized final logo used as source for runtime copies.
- `logo-wraith.png` — 1024px transparent PNG export of the final logo.
- `../public/brand/logo-wraith.png` — 512px transparent PNG runtime version.
- `readme-results.webp` — screenshot of the job results page used by the README.
- `readme-opencode-terminal.webp` — static frame from a real OpenCode TUI session using Wraith MCP (sanitized public demo data).
- `readme-opencode-demo.gif` — all captured OpenCode TUI frames at 3× speed, optimized with delta frames (sanitized public demo).
- `readme-opencode-demo.webm` — 60 fps WebM version of the same OpenCode TUI capture at 3× speed.
- `build_social_card.py` — regenerates `social-card.svg` from the logo + Space Grotesk (render it to `social-card.png` and copy to `../public/brand/`).
- `fonts/` — Space Grotesk build font + font licences.
- `palette.json` — brand palette reference.

Generated files (`social-card.svg`, `brand-preview.png`, `preview.html`,
`social-card.png`) are ignored by git.
