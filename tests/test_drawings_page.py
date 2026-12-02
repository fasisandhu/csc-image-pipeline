"""Plan 5 task 8: the page's garment drawings come from data (the catalogue's own, else its kind's), not from a table
in the page's code."""
from __future__ import annotations

import re
from pathlib import Path

from pipeline import garments
from pipeline.compile import load_json

STATIC = Path(__file__).resolve().parents[1] / "studio" / "static"


def test_symbols_and_drawing_from_data():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    for sid in ("h-boxy", "t-tee", "j-jacket", "s-jersey"):
        assert f'<symbol id="{sid}"' in html, sid
    assert "$store.studio.drawing(" in html and "hoodie(" not in html
    assert "drawing(id)" in js and "styleNote(id)" in js and "HOODIES" not in js
    assert "$store.studio.styleNote(o.id)" in html and "styleNoteText()" in html
    assert "preview.style_note" in js


def test_every_style_drawing_has_a_symbol():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    symbols = set(re.findall(r'<symbol id="([^"]+)"', html))
    for cid, cat in garments.catalogues().items():
        assert garments.style_info(cat)["drawing"].lstrip("#") in symbols, cid


def test_fabric_labels():
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert "fabric: 'Fabric'" in js


def test_tile_note_is_a_short_readable_label():
    """Final fix wave P8: a style's tile shows the short label "Details unconfirmed" (x-text, at 11px or more); the
    full note stays in the preview, and the tile's title gives it on hover."""
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    css = (STATIC / "styles.css").read_text(encoding="utf-8")
    assert "const TILE_NOTE = 'Details unconfirmed';" in js
    assert "styleNote(id) { return (this.styles[id] || {}).note ? TILE_NOTE : ''; }" in js
    tile = next(line for line in html.splitlines() if 'class="tile-note"' in line)
    assert 'x-text="$store.studio.styleNote(o.id)"' in tile and ':title="$store.studio.styleNoteFull(o.id)"' in tile
    assert "innerHTML" not in js and "x-html" not in html
    sizes = [int(px) for px in re.findall(r"\.tile small\.tile-note \{[^}]*font-size:(\d+)px", css)]
    assert sizes and min(sizes) >= 11
    assert 'x-text="$store.studio.styleNoteText()"' in html  # the full note, in the preview
    tip = next(s for s in load_json("studio/questions/images.json")["sections"] if s["id"] == "catalogue")["tip"]
    page = (Path(__file__).resolve().parents[1] / "studio" / "guide" / "make-a-website-image.md").read_text()
    for copy in (tip, page):
        assert "marked “Details unconfirmed”" in copy and "with a note" not in copy
