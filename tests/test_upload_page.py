"""The builder's client logo upload (plan 4 task 6): static checks of the page. The flow itself is driven in a browser
with stubbed routes (see the task report); these pin the markup and the rules the page must keep."""
import re
from pathlib import Path

from studio import app as app_mod

STATIC = Path(app_mod.STATIC_DIR)


def text(name: str) -> str:
    return (STATIC / name).read_text(encoding="utf-8")


def test_upload_tile_markup():
    html = text("index.html")
    for needle in ('id="upload-logo"', 'id="upload-panel"', 'accept=".svg,.pdf,.png,.jpg,.jpeg"', 'maxlength="40"',
                   "This logo has no text", "The preview matches the PDF"):
        assert needle in html, needle
    # the tile is offered for client mockups only, and its "?" tip is the server's words
    assert "answers.purpose === 'client'" in html
    assert "$store.studio.logos.tip" in html


def test_upload_uses_form_data_and_no_html_sinks():
    js = text("app.js")
    assert "new FormData" in js
    assert "'/api/clients/logos'" in js
    assert "/confirm" in js
    assert "fetch('/api/clients/logos', {method: 'POST', body: formData})" in js  # no Content-Type: the browser sets it
    for name in ("index.html", "app.js"):
        src = text(name)
        for sink in ("x-html", "innerHTML", "alert(", "confirm(", "prompt("):
            assert sink not in src, (name, sink)


def test_logo_text_is_capped_and_never_shows_raw_detail():
    """The confirm route takes up to 200 characters and the registry 60: the box stops at 60, and a 422 without the
    server's `error` (FastAPI's own `detail`) is a plain line, never the raw detail."""
    html, js = text("index.html"), text("app.js")
    assert re.search(r'id="logo-text"[^>]*maxlength="60"|maxlength="60"[^>]*id="logo-text"', html)
    assert "Keep the logo text to 60 characters." in js
    assert ".detail" not in js


def test_client_words_go_only_to_the_logo_routes():
    """The client's name and the logo's text are sent only to the upload and confirm routes, and never kept in
    localStorage."""
    js = text("app.js")
    assert "storage.set('logos'" not in js and "storage.set(\"logos\"" not in js
    assert js.count("formData.append('client'") == 1
