# Wraith web brand assets

Source and build inputs for the Wraith web service. Runtime files served by the
app live in `../public/brand/` (`logo-wraith.webp`, `logo-wraith.png` and
`social-card.png`).

- `logo-wraith.webp` — resized final logo used as source for runtime copies.
- `logo-wraith.png` — 1024px transparent PNG export of the final logo.
- `../public/brand/logo-wraith.png` — 512px transparent PNG runtime version.
- `readme-results.webp` — screenshot of the job results page used by the README.
- `readme-opencode-terminal.webp` — static OpenCode + Wraith MCP terminal demo screenshot (sanitized dummy data).
- `readme-opencode-demo.gif` — animated OpenCode + Wraith MCP terminal demo (sanitized dummy data).
- `build_social_card.py` — regenerates `social-card.svg` from the logo + Space Grotesk (render it to `social-card.png` and copy to `../public/brand/`).
- `fonts/` — Space Grotesk build font + font licences.
- `palette.json` — brand palette reference.

Generated files (`social-card.svg`, `brand-preview.png`, `preview.html`,
`social-card.png`) are ignored by git.
