#!/usr/bin/env python3
"""Build the Wraith social card from the final logo and Space Grotesk."""
from __future__ import annotations

import base64
from pathlib import Path

from fontTools.pens.boundsPen import BoundsPen
from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.pens.transformPen import TransformPen
from fontTools.ttLib import TTFont

ROOT = Path(__file__).resolve().parent
FONT = ROOT / "fonts" / "SpaceGrotesk-600.ttf"
INK = "#0A1114"
BONE = "#F2F5F2"
TEAL = "#3ED9C6"
MIST = "#9FB6B4"


def glyph_paths(font: TTFont, text: str, cap_height: float, tracking: float):
    upm = font["head"].unitsPerEm
    cmap = font.getBestCmap()
    glyphs = font.getGlyphSet()
    hmtx = font["hmtx"]
    bounds = BoundsPen(glyphs)
    glyphs[cmap[ord("H")]].draw(bounds)
    y_min, y_max = bounds.bounds[1], bounds.bounds[3]
    scale = cap_height / (y_max - y_min)
    baseline = cap_height + y_min * scale
    x = 0.0
    out = []
    for char in text:
        glyph_name = cmap[ord(char)]
        advance = hmtx[glyph_name][0] * scale
        pen = SVGPathPen(glyphs)
        glyphs[glyph_name].draw(TransformPen(pen, (scale, 0, 0, -scale, x, baseline)))
        out.append(f'<path d="{pen.getCommands()}"/>')
        x += advance + tracking
    width = x - tracking if text else 0
    return "\n".join(out), width


def logo_uri() -> str:
    return "data:image/webp;base64," + base64.b64encode((ROOT / "logo-wraith.webp").read_bytes()).decode("ascii")


def social_card() -> str:
    font = TTFont(FONT)
    paths, _ = glyph_paths(font, "WRAITH", 132, 3.0)
    mark = f'<image href="{logo_uri()}" x="78" y="38" width="156" height="156" preserveAspectRatio="xMidYMid meet" />'
    lines = "".join(f'<path d="M{x} 0V630" />' for x in range(60, 1200, 80))
    rows = "".join(f'<path d="M0 {y}H1200" />' for y in range(50, 630, 80))
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="630" viewBox="0 0 1200 630">
  <rect width="1200" height="630" fill="{INK}"/>
  <g opacity=".22" stroke="{TEAL}" stroke-width="1">{lines}{rows}</g>
  {mark}
  <g transform="translate(82 238)" fill="{BONE}">{paths}</g>
  <text x="86" y="432" fill="{TEAL}" font-family="IBM Plex Mono, monospace" font-size="22" letter-spacing="5">ANONYMOUS COLLECTION STUDIO</text>
  <text x="86" y="502" fill="{BONE}" font-family="Space Grotesk, sans-serif" font-size="42" letter-spacing="-1">See without a trace.</text>
  <text x="86" y="560" fill="{MIST}" font-family="IBM Plex Mono, monospace" font-size="18">MCP-driven collection / generic items / durable delivery</text>
</svg>'''


if __name__ == "__main__":
    (ROOT / "social-card.svg").write_text(social_card() + "\n")
    print("social card generated")
