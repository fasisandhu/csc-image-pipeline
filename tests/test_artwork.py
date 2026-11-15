"""Artwork intake: uploaded client files are untrusted. Every input here is built in the test."""
import base64
import io
import re
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np
import pymupdf
import pytest
from PIL import Image, ImageDraw

from pipeline import artwork
from pipeline.artwork import (
    BAD_PDF, BAD_SVG, BG_KEPT, BG_REMOVED, EMPTY, LIVE_TEXT, MAX_PIXELS, MAX_SVG_DEPTH, MAX_UPLOAD_BYTES, MISMATCH,
    NO_ART, PDF_LOCKED, TOO_BIG, TOO_MANY_PIXELS, WRONG_TYPE, ArtworkError, clean_raster, clean_svg, garment_tone,
    ink_colours, ppi_at, rasterize_svg, read_pdf, ref_image, sharp_up_to_cm, sniff,
)

ROOT = Path(__file__).resolve().parent.parent
SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"
HEAD = f'<svg xmlns="{SVG_NS}" xmlns:xlink="{XLINK_NS}" viewBox="0 0 100 100">'


def encoded(img: Image.Image, fmt: str = "PNG") -> bytes:
    buf = io.BytesIO()
    img.save(buf, fmt)
    return buf.getvalue()


def refused(message: str, fn, *args):
    with pytest.raises(ArtworkError) as err:
        fn(*args)
    assert str(err.value) == message


def local(name: str) -> str:
    return name.rsplit("}", 1)[-1]


def assert_clean(out: bytes) -> ET.Element:
    """No script, no handlers, no href but #a, nothing that fetches: the Review Focus 1 invariants."""
    root = ET.fromstring(out)
    for el in root.iter():
        assert local(el.tag).casefold() not in {"script", "foreignobject"}
        for name, value in el.attrib.items():
            assert not local(name).casefold().startswith("on")
            if local(name).casefold() == "href":
                assert value == "#a"
    text = out.decode("utf-8")
    assert "@import" not in text.casefold()
    for m in re.finditer(r"url\s*\(", text, re.I):
        assert re.match(r"""\s*["']?\s*#""", text[m.end():]), text[m.start():m.start() + 60]
    for word in ("evil.example", "file:", "javascript", "c:/windows"):
        assert word not in text.casefold()
    return root


# --- sniff --------------------------------------------------------------------------------------

def test_sniff_types_and_extension_must_agree():
    png = encoded(Image.new("RGB", (4, 4), "red"))
    jpg = encoded(Image.new("RGB", (4, 4), "red"), "JPEG")
    gif = encoded(Image.new("RGB", (4, 4), "red"), "GIF")
    assert sniff(png, "x.png") == "png"
    assert sniff(png, "C:\\fakepath\\x.PNG") == "png"
    refused(MISMATCH, sniff, png, "x.svg")
    refused(MISMATCH, sniff, b"<html><body>hi</body></html>", "x.svg")
    refused(WRONG_TYPE, sniff, gif, "x.gif")
    refused(WRONG_TYPE, sniff, png, "logo")
    refused(EMPTY, sniff, b"", "x.png")
    refused(TOO_BIG, sniff, b"\x89PNG\r\n\x1a\n".ljust(MAX_UPLOAD_BYTES + 1, b"\0"), "x.png")
    assert sniff(jpg, "x.jpeg") == "jpeg"
    assert sniff(jpg, "x.jpg") == "jpeg"
    assert sniff(b"%PDF-1.7\n", "folder/x.pdf") == "pdf"
    prolog = '\ufeff<?xml version="1.0"?>\n<!-- made by hand -->\n<!DOCTYPE svg>\n' + HEAD + "</svg>"
    assert sniff(prolog.encode("utf-8"), "x.svg") == "svg"


# --- SVG ----------------------------------------------------------------------------------------

HOSTILE = f"""<?xml version="1.0"?>
<?xml-stylesheet href="http://evil.example/sheet.css"?>
<svg xmlns="{SVG_NS}" xmlns:xlink="{XLINK_NS}" viewBox="0 0 100 100" onload="alert(1)">
  <style>@import url(http://evil.example/a.css); .c {{ fill: url(http://evil.example/p.svg#g) }} .d {{ fill: url(#a) }}</style>
  <script>alert(1)</script>
  <foreignObject width="10" height="10"><div xmlns="http://www.w3.org/1999/xhtml">x</div></foreignObject>
  <image href="file:///C:/Windows/win.ini" width="10" height="10"/>
  <image xlink:href="http://evil.example/x.png" width="10" height="10"/>
  <a xlink:href="javascript:alert(1)"><circle r="5" onclick="alert(2)"/></a>
  <rect id="a" fill="#123456" width="10" height="10" style="stroke: red; fill: url('http://evil.example/q#g')"/>
  <use href="#a"/>
</svg>"""


def test_svg_is_sanitised():
    out, warnings = clean_svg(HOSTILE.encode("utf-8"))
    root = assert_clean(out)
    rects = [el for el in root.iter() if local(el.tag) == "rect" and el.get("fill") == "#123456"]
    assert rects and "stroke: red" in rects[0].get("style")
    assert [el.get("href") for el in root.iter() if local(el.tag) == "use"] == ["#a"]
    assert "url(#a)" in out.decode("utf-8")
    assert warnings == []


def tiny_png_b64() -> str:
    return base64.b64encode(encoded(Image.new("RGB", (2, 2), "red"))).decode()


@pytest.mark.parametrize("body", [
    # a mixed-case prefix still bound to the xlink namespace, and an upper-case local name
    f'<g xmlns:XLink="{XLINK_NS}"><image XLink:href="file:///C:/x.png" width="1" height="1"/></g>',
    '<image xlink:HREF="http://evil.example/x.png" width="1" height="1"/>',
    '<use href="http://evil.example/x.svg#a"/>',
    '<rect width="1" height="1" style="background:url(file:///C:/Windows/win.ini); fill: red"/>',
    '<style>@import url(http://evil.example/x.css);</style>',
    '<style><![CDATA[@import "http://evil.example/x.css"; .a { fill: URL( \'http://evil.example/p#g\' ) }]]></style>',
    f'<svg:script xmlns:svg="{SVG_NS}">alert(1)</svg:script>',
    '<html:script xmlns:html="http://www.w3.org/1999/xhtml">alert(1)</html:script>',
    '<html:iframe xmlns:html="http://www.w3.org/1999/xhtml" src="http://evil.example/"/>',  # any foreign element
    '<rect width="1" height="1" style="fill: \\75 rl(http://evil.example/x)"/>',  # CSS escape for "url"
    '<rect width="1" height="1" fill="url(http://evil.example/p.svg#g)"/>',
    '<rect width="1" height="1" style="background-image: image-set(\'http://evil.example/x.png\' 1x)"/>',
    '<rect width="1" height="1" style="fill: red; /* */ background: url(http://evil.example/x"/>',  # unclosed url(
    '<image href="data:image/svg+xml;base64,PHN2Zy8+" width="1" height="1"/>',
    '<g xml:base="http://evil.example/"><use href="#a"/></g>',
    '<a href="#a"><set attributeName="href" to="javascript:alert(1)"/></a>',
    '<a href="#a"><animate attributeName="xlink:href" values="javascript:alert(1)"/></a>',
])
def test_hostile_svg_variants_are_stripped(body):
    out, _ = clean_svg((HEAD + '<rect id="a" width="1" height="1"/>' + body + "</svg>").encode("utf-8"))
    root = assert_clean(out)
    assert all(local(el.tag) not in {"set", "animate"} for el in root.iter())


def test_embedded_raster_kept_only_when_png_or_jpeg_and_small():
    good = f'<image href="data:image/png;base64,{tiny_png_b64()}" width="1" height="1"/>'
    out, _ = clean_svg((HEAD + good + "</svg>").encode("utf-8"))
    hrefs = [v for el in ET.fromstring(out).iter() for k, v in el.attrib.items() if local(k) == "href"]
    assert hrefs == [f"data:image/png;base64,{tiny_png_b64()}"]
    liar = f'<image href="data:image/jpeg;base64,{tiny_png_b64()}" width="1" height="1"/>'  # PNG bytes called JPEG
    out, _ = clean_svg((HEAD + liar + "</svg>").encode("utf-8"))
    assert "base64" not in out.decode("utf-8")
    bomb = base64.b64encode(encoded(Image.new("1", (10000, 5000)))).decode()
    refused(TOO_MANY_PIXELS, clean_svg, (HEAD + f'<image href="data:image/png;base64,{bomb}"/>' + "</svg>").encode())


BILLION_LAUGHS = f"""<?xml version="1.0"?>
<!DOCTYPE svg [
  <!ENTITY a "lol">
  <!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;&a;&a;">
  <!ENTITY c "&b;&b;&b;&b;&b;&b;&b;&b;&b;&b;">
  <!ENTITY d "&c;&c;&c;&c;&c;&c;&c;&c;&c;&c;">
]>
<svg xmlns="{SVG_NS}"><text>&d;</text></svg>"""


@pytest.mark.parametrize("data", [
    BILLION_LAUGHS.encode("utf-8"),
    b"<svg><g></svg>",
    b'<html xmlns="http://www.w3.org/1999/xhtml"><body/></html>',
    f'<!doctype svg><svg xmlns="{SVG_NS}"/>'.encode(),
    f'<svg xmlns="{SVG_NS}"><image XLINK:href="file:///C:/x.png"/></svg>'.encode(),  # unbound prefix
    f'<x:svg xmlns:x="http://evil.example/ns"/>'.encode(),  # an "svg" root that is not SVG
    (HEAD + "</svg>").encode("utf-16"),
    (HEAD + "\x00</svg>").encode("utf-8"),
    (HEAD + "<g>" * MAX_SVG_DEPTH + "</g>" * MAX_SVG_DEPTH + "</svg>").encode(),
], ids=["billion-laughs", "broken", "html-root", "doctype-lowercase", "unbound-prefix", "foreign-svg", "utf16",
        "nul", "too-deep"])
def test_svg_with_doctype_or_broken_xml_is_refused(data):
    refused(BAD_SVG, clean_svg, data)


def test_hostile_text_cannot_stall_the_parsers():
    """Before the regexes were made possessive, 26 DOCTYPE groups took about 2.5 s and grew 2x per group (sniff runs on
    every upload), and 60k spaces inside url( took about 3.5 s and grew with the square."""
    started = time.perf_counter()
    refused(MISMATCH, sniff, ("<!DOCTYPE svg " + "[a]" * 26).encode(), "x.svg")
    out, _ = clean_svg((HEAD + '<rect width="1" height="1" style="fill: url(' + " " * 60_000 + 'x"/></svg>').encode())
    assert "style" not in out.decode()
    assert time.perf_counter() - started < 1.0


def test_svg_live_text_warns():
    _, warnings = clean_svg((HEAD + '<text x="0" y="50">ACME</text></svg>').encode())
    assert LIVE_TEXT in warnings


def test_vector_svg_background_removed(tmp_path):
    svg = tmp_path / "bg.svg"
    svg.write_text(f'<svg xmlns="{SVG_NS}" width="200" height="100" viewBox="0 0 200 100">'
                   '<rect width="200" height="100" fill="#FFFFFF"/><circle cx="100" cy="50" r="30" fill="#000000"/></svg>',
                   encoding="utf-8")
    rgba, warnings = rasterize_svg(svg)
    alpha = np.asarray(rgba)[..., 3]
    assert [alpha[0, 0], alpha[0, -1], alpha[-1, 0], alpha[-1, -1]] == [0, 0, 0, 0]
    assert alpha[alpha.shape[0] // 2, alpha.shape[1] // 2] == 255
    assert warnings == [BG_REMOVED]


def test_transparent_svg_is_cropped_to_its_ink(tmp_path):
    svg = tmp_path / "logo.svg"
    svg.write_text(f'<svg xmlns="{SVG_NS}" width="200" height="100"><rect x="50" y="25" width="100" height="50"/></svg>',
                   encoding="utf-8")
    rgba, warnings = rasterize_svg(svg)
    assert rgba.size == (600, 300) and warnings == []  # 1200 px across the 200-wide canvas, cropped to the rect
    empty = tmp_path / "empty.svg"
    empty.write_text(f'<svg xmlns="{SVG_NS}" width="200" height="100"><rect width="0" height="0"/></svg>',
                     encoding="utf-8")
    refused(NO_ART, rasterize_svg, empty)


def test_svg_that_crashes_the_renderer_is_refused(tmp_path):
    """A 150-step <use> chain overflows resvg's stack. It renders in a child process, so only that child dies."""
    chain = "".join(f'<g id="u{i}"><use href="#u{i - 1}"/></g>' for i in range(1, 150))
    svg = tmp_path / "chain.svg"
    svg.write_text(HEAD + f'<defs><rect id="u0" width="5" height="5"/>{chain}</defs><use href="#u149"/></svg>',
                   encoding="utf-8")
    refused(BAD_SVG, rasterize_svg, svg)


def test_render_child_never_gets_the_keys(tmp_path, monkeypatch):
    for key in ("GEMINI_API_KEY", "CLOUDFLARE_API_TOKEN", "STUDIO_OWNER_ANTHROPIC_API_KEY"):
        monkeypatch.setenv(key, "sentinel-not-a-key")
    seen, real_run = [], artwork.subprocess.run

    def spy(*args, **kwargs):
        seen.append(kwargs["env"])
        return real_run(*args, **kwargs)

    monkeypatch.setattr(artwork.subprocess, "run", spy)
    svg = tmp_path / "dot.svg"
    svg.write_text(f'<svg xmlns="{SVG_NS}" width="10" height="10"><circle cx="5" cy="5" r="3"/></svg>', encoding="utf-8")
    rgba, _ = rasterize_svg(svg)
    assert rgba.size == (720, 720)
    assert seen and "sentinel-not-a-key" not in seen[0].values()


def test_rasterize_svg_resanitises_its_input(tmp_path):
    """Whatever path a caller passes, resvg only ever sees cleaned SVG. Left alone, resvg reads absolute and relative
    image paths straight off the disk (probed: it ignores only file:// URIs)."""
    secret = tmp_path / "other-client.png"
    secret.write_bytes(encoded(Image.new("RGB", (50, 50), "red")))
    images = "".join(f'<image href="{href}" width="30" height="30"/>'  # top-left only, so no background removal
                     for href in (secret.as_posix(), str(secret), secret.as_uri()))
    svg = tmp_path / "sneaky.svg"
    svg.write_text(f'<svg xmlns="{SVG_NS}" width="100" height="100">{images}'
                   '<rect x="40" y="40" width="20" height="20" fill="#000"/></svg>', encoding="utf-8")
    rgba, _ = rasterize_svg(svg)
    assert rgba.size == (240, 240)  # only the rect: no image was read


# --- PDF ----------------------------------------------------------------------------------------

def test_vector_pdf_converts_to_svg():
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=300)
    page.draw_rect(pymupdf.Rect(50, 60, 200, 160), color=None, fill=(0.8, 0.1, 0.1))
    page.insert_text((60, 220), "ACME", fontsize=30)
    art = read_pdf(doc.tobytes())
    assert art.pages == 1 and art.vector is True and art.raster is None
    again, _ = clean_svg(art.svg)
    assert ET.fromstring(again) is not None and b"<text" not in art.svg  # text drawn as outlines
    preview = Image.open(io.BytesIO(art.page_png))
    preview.load()
    assert max(preview.size) == pytest.approx(1200, abs=1)
    assert art.warnings == []


def test_scanned_pdf_is_raster_artwork():
    """Review Focus 2: a full-page picture under an invisible OCR layer is a picture, not vector artwork."""
    scan = Image.new("RGB", (640, 480), "white")
    ImageDraw.Draw(scan).ellipse((120, 80, 520, 400), fill="#5A1F2B")
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    page.insert_image(page.rect, stream=encoded(scan))
    page.insert_text((72, 300), "ACME WORKS LOGO", fontsize=36, render_mode=3)
    assert page.get_text().strip()  # the OCR text is really there
    art = read_pdf(doc.tobytes())
    assert art.vector is False and art.svg is None
    assert Image.open(io.BytesIO(art.raster)).size == (640, 480)
    Image.open(io.BytesIO(art.page_png)).load()


def test_pdf_extra_pages_warn_and_locked_refused():
    doc = pymupdf.open()
    doc.new_page().draw_rect(pymupdf.Rect(50, 50, 150, 150), color=None, fill=(0, 0, 0))
    doc.new_page()
    art = read_pdf(doc.tobytes())
    assert art.pages == 2 and art.warnings == ["This PDF has 2 pages; only page 1 is used."]
    locked = doc.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw="owner", user_pw="user")
    refused(PDF_LOCKED, read_pdf, locked)
    refused(BAD_PDF, read_pdf, b"%PDF-1.7\nnot really a pdf")


def test_blank_pdf_has_no_art():
    doc = pymupdf.open()
    doc.new_page()
    refused(NO_ART, read_pdf, doc.tobytes())


def test_pdf_image_over_the_pixel_limit_refused(monkeypatch):
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_image(page.rect, stream=encoded(Image.new("RGB", (200, 100), "red")))
    monkeypatch.setattr(artwork, "MAX_PIXELS", 200 * 100 - 1)
    refused(TOO_MANY_PIXELS, read_pdf, doc.tobytes())


# --- raster -------------------------------------------------------------------------------------

def navy_disc(size: int = 200) -> Image.Image:
    """A navy disc on white, drawn 4x and scaled down so its edge is anti-aliased."""
    big = Image.new("RGB", (size * 4, size * 4), "white")
    ImageDraw.Draw(big).ellipse((size, size, size * 3, size * 3), fill="#1F2A44")
    return big.resize((size, size), Image.Resampling.LANCZOS)


def test_raster_keeps_transparency():
    img = Image.new("RGBA", (200, 200), (0, 0, 0, 0))
    ImageDraw.Draw(img).ellipse((50, 50, 149, 149), fill=(31, 42, 68, 255))
    rgba, warnings = clean_raster(encoded(img))
    alpha = np.asarray(rgba)[..., 3]
    assert warnings == [] and rgba.size == (100, 100)
    assert alpha[0, 0] == 0 and alpha[50, 50] == 255


def test_raster_uniform_background_removed():
    rgba, warnings = clean_raster(encoded(navy_disc()))
    alpha = np.asarray(rgba)[..., 3]
    assert [alpha[0, 0], alpha[0, -1], alpha[-1, 0], alpha[-1, -1]] == [0, 0, 0, 0]
    assert alpha[alpha.shape[0] // 2, alpha.shape[1] // 2] == 255
    assert ((alpha > 0) & (alpha < 255)).any()
    assert warnings == [BG_REMOVED]


def test_raster_background_kept_when_corners_disagree():
    img = navy_disc()
    ImageDraw.Draw(img).rectangle((0, 0, 9, 9), fill="red")
    rgba, warnings = clean_raster(encoded(img, "JPEG"))
    assert warnings == [BG_KEPT]
    assert rgba.size == (200, 200) and np.asarray(rgba)[..., 3].min() == 255


def test_halo_fringe_ignored_by_colours_and_tone():
    """Review Focus 5: a semi-transparent white fringe is not ink."""
    img = Image.new("RGBA", (300, 300), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.ellipse((47, 47, 252, 252), fill=(255, 255, 255, 120))
    draw.ellipse((50, 50, 249, 249), fill=(0x1F, 0x2A, 0x44, 255))
    assert ink_colours(img) == ["#1F2A44"]
    assert garment_tone(img) == "light"


def test_ink_colours_and_tone():
    img = Image.new("RGBA", (120, 120), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.rectangle((10, 10, 79, 109), fill="#EDE6D6")   # 70 columns
    draw.rectangle((80, 10, 109, 109), fill="#5A1F2B")  # 30 columns
    assert ink_colours(img) == ["#EDE6D6", "#5A1F2B"]
    assert garment_tone(img) == "dark"


def test_ink_colours_survive_anti_aliasing():
    big = Image.new("RGBA", (800, 800), (0, 0, 0, 0))
    draw = ImageDraw.Draw(big)
    draw.ellipse((0, 0, 799, 799), fill="#EDE6D6")
    draw.ellipse((200, 200, 599, 599), fill="#5A1F2B")
    img = big.resize((200, 200), Image.Resampling.LANCZOS)
    assert ink_colours(img) == ["#EDE6D6", "#5A1F2B"]


def test_raster_too_large_refused(monkeypatch):
    data = encoded(Image.new("1", (10000, 5000)))

    def no_decoding(*_):
        raise AssertionError("pixels were decoded before the size check")

    monkeypatch.setattr(Image.Image, "load", no_decoding)
    monkeypatch.setattr("PIL.ImageFile.ImageFile.load", no_decoding)
    refused(TOO_MANY_PIXELS, clean_raster, data)


def test_unreadable_raster_refused():
    png = encoded(navy_disc())
    refused(artwork.BAD_IMAGE, clean_raster, png[: len(png) // 2])
    refused(NO_ART, clean_raster, encoded(Image.new("RGBA", (20, 20), (0, 0, 0, 0))))


def test_resolution():
    assert ppi_at(600, 10.16) == 150.0
    assert sharp_up_to_cm(300) == pytest.approx(5.08)


def test_brand_ref_png_unchanged():
    png = ROOT / "brand" / "designs" / "png"
    made = ref_image(Image.open(png / "kilnworks-kw.png"))
    kept = Image.open(png / "kilnworks-kw_ref.png")
    assert made.size == kept.size
    assert np.array_equal(np.asarray(made.convert("RGB")), np.asarray(kept.convert("RGB")))
