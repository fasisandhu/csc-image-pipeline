"""Plan 5 task 8: the page's garment drawings come from data (the catalogue's own, else its kind's), not from a table
in the page's code."""
from __future__ import annotations

import re
from pathlib import Path

from pipeline import garments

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
