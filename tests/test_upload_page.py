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


# --- fix round 1 ---------------------------------------------------------------------------------------------------
def _method(js: str, name: str) -> str:
    """The body of a store method: from `name(` at the start of a line to the next method at the same indent."""
    m = re.search(r"\n      (?:async )?" + name + r"\(.*?\n      \}", js, re.S)
    assert m, name
    return m.group(0)


def test_client_tiles_say_which_upload_they_are():
    """A re-upload is how a wrong text is corrected: each client tile names its confirmed text (or "no text") and its
    upload time, from the logo list, so the old one can't be picked by mistake. The server's sub is the fallback."""
    js = text("app.js")
    body = _method(js, "clientSub")
    for needle in ("this.logos.items", "has_text", "no text", "clockText(", "raster artwork", "o.sub"):
        assert needle in body, needle
    assert "this.clientSub(o)" in _method(js, "rowText")  # the summary row says the same


def test_forms_show_the_pages_own_sentences():
    """The browser's own validation bubbles would hide the store's plain sentences (noName, noFile, previewFirst,
    textEmpty): both logo forms are novalidate."""
    html = text("index.html")
    for cls in ("up-form", "logo-card"):
        tag = re.search(r'<form class="' + cls + r'"[^>]*>', html)
        assert tag and " novalidate" in tag.group(0), cls


def test_confirm_reply_belongs_to_its_card():
    html, js = text("index.html"), text("app.js")
    later = re.search(r'<button type="button" class="btn"[^>]*closeCard\(\)[^>]*>', html, re.S)
    assert later and ':disabled="$store.studio.logos.confirming"' in later.group(0)
    pending = re.search(r"<button type=\"button\" class=\"rj\" :id=\"'logo-finish-'[^>]*>", html, re.S)
    assert pending and "$store.studio.logos.confirming" in pending.group(0)
    body = _method(js, "confirmLogo")
    after = body.split("await fetch(", 1)[1]  # once the reply is in: the card is touched only if it is still this one
    assert "L.card !== id" in after
    for line in after.splitlines():
        if "L.cardMsg =" in line:
            assert "if (L.card === id)" in line, line


def test_use_logo_loads_fresh_options_and_keeps_a_newer_pick():
    body = _method(text("app.js"), "useLogo")
    assert "clearTimeout(questionsTimer)" in body and "questionsTimer = null" in body
    assert "same(this.answers.design, designBefore)" in body


def test_unticking_no_text_restores_what_was_typed():
    js = text("app.js")
    assert "e.typed" in _method(js, "setNoText") and "e.typed" in _method(js, "setLogoText")
    assert "proposed_text" not in _method(js, "setNoText")


def test_a_new_choice_clears_the_last_confirm_note():
    """Live demo: "Confirmed, but it can't be used with these choices" stayed under the tiles after the person changed
    the colour and picked that very logo. The note speaks for the choices at Confirm time, so any pick clears it
    (useLogo sets its own note after its pick)."""
    js = text("app.js")
    pick = re.search(r"\n      pick\(s, o\) \{(.*?)\n      \},", js, re.S).group(1)
    assert "this.logos.note = { text: '', err: false };" in pick
    use = re.search(r"async useLogo\(logo, designBefore\) \{(.*?)\n      \},", js, re.S).group(1)
    assert use.index("this.pick(s, o);") < use.index("L.note = { text: LOGO_NOTES.picked")
