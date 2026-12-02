"""Artwork intake: uploaded client files are untrusted. Every input here is built in the test."""
import base64
import io
import re
import subprocess
import sys
import time
import tracemalloc
import warnings
import xml.etree.ElementTree as ET
import zlib
from pathlib import Path

import numpy as np
import pymupdf
import pytest
from PIL import Image, ImageDraw

from pipeline import artwork
from pipeline.artwork import (
    BAD_PDF, BAD_SVG, BG_KEPT, BG_REMOVED, EMBEDDED_PICTURE, EMPTY, LIVE_TEXT, MAX_SVG_DEPTH, MAX_SVG_ELEMENTS,
    MAX_UPLOAD_BYTES, MISMATCH, NO_ART, PDF_LOCKED, PDF_SLOW, PNG_MAGIC, TOO_BIG, TOO_MANY_PIXELS, WRONG_TYPE,
    ArtworkError,
    clean_raster, clean_svg, garment_tone, ink_colours, ink_profile, ppi_at, rasterize_svg, read_pdf, ref_image,
    remove_background, sharp_up_to_cm, sniff, svg_has_picture,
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
    # an SVG in another encoding is an SVG we can't accept, not a misnamed file
    refused(BAD_SVG, sniff, (HEAD + "<text>caf\u00e9</text></svg>").encode("latin-1"), "x.svg")
    refused(BAD_SVG, sniff, (HEAD + "</svg>").encode("utf-16"), "x.svg")
    refused(MISMATCH, sniff, gif, "x.svg")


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
    '<image src="http://evil.example/x.png" width="1" height="1"/>',  # src is never an SVG attribute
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


def test_svg_picture_inside_is_raster_artwork():
    """Controller ruling: a picture inside a file makes it raster artwork (CLAUDE.md composites only real vectors)."""
    picture = (HEAD + f'<image href="data:image/png;base64,{tiny_png_b64()}" width="100" height="100"/></svg>').encode()
    _, warnings_ = clean_svg(picture)
    assert warnings_ == [EMBEDDED_PICTURE]
    assert svg_has_picture(picture) is True
    assert svg_has_picture((HEAD + '<rect width="1" height="1"/><use href="#a"/></svg>').encode()) is False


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


STALL_CHILD = """
import sys
sys.path.insert(0, sys.argv[1])
from pipeline import artwork
try:
    artwork.sniff(("<!DOCTYPE svg " + "[a]" * 40).encode(), "x.svg")
except artwork.ArtworkError:
    pass
head = '<svg xmlns="http://www.w3.org/2000/svg">'
out, _ = artwork.clean_svg((head + '<rect style="fill: url(' + " " * 1_000_000 + 'x"/></svg>').encode())
assert b"style" not in out
"""


def test_hostile_text_cannot_stall_the_parsers():
    """With backtracking regexes, 40 DOCTYPE groups take hours (2x per group; sniff runs on every upload) and 1M spaces
    inside url( about 1,000 s. Fixed, both take milliseconds. A child process keeps a regression from hanging the
    suite, and its 60 s limit is generous."""
    try:
        proc = subprocess.run([sys.executable, "-I", "-c", STALL_CHILD, str(ROOT)], capture_output=True, timeout=60)
    except subprocess.TimeoutExpired:
        pytest.fail("hostile text made a parser backtrack for over 60 s: a regex reading untrusted text is not linear")
    assert proc.returncode == 0, proc.stderr.decode()[-500:]


def test_svg_cleaning_stays_linear():
    """Dropping elements one by one was quadratic: 100k <g/><set/> pairs (1 MB) took 135 s."""
    pairs = 95_000  # about 1 MB
    started = time.perf_counter()
    out, _ = clean_svg((HEAD + "<g/><set/>" * pairs + "</svg>").encode())
    elapsed = time.perf_counter() - started
    assert out.count(b"<g />") == pairs and b"<set" not in out
    # linear takes ~0.3 s; the quadratic bug took 135 s. 10 s tolerates a busy machine and still catches it.
    assert elapsed < 10.0, f"cleaning 1 MB took {elapsed:.1f} s: dropping elements must be one pass per parent"


def test_svg_element_count_is_capped():
    refused(BAD_SVG, clean_svg, (HEAD + "<g/>" * MAX_SVG_ELEMENTS + "</svg>").encode())  # the root makes one more
    out, _ = clean_svg((HEAD + "<g/>" * (MAX_SVG_ELEMENTS - 1) + "</svg>").encode())
    assert out.count(b"<g />") == MAX_SVG_ELEMENTS - 1


ILLUSTRATOR_HEAD = ('<?xml version="1.0" encoding="utf-8"?>\n<!-- Generator: Adobe Illustrator 16.0.0 -->\n'
                    '<!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN" "http://www.w3.org/Graphics/SVG/1.1/DTD/svg11.dtd">\n')


def test_public_svg_doctype_is_allowed_and_removed():
    data = (ILLUSTRATOR_HEAD + HEAD + '<rect width="10" height="10" fill="#123456"/></svg>').encode()
    assert sniff(data, "logo.svg") == "svg"
    out, warnings_ = clean_svg(data)
    assert b"DOCTYPE" not in out and b"#123456" in out and warnings_ == []
    for doctype in ('<!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN" "svg11.dtd" [<!ELEMENT svg ANY>]>',  # not an entity
                    '<!DOCTYPE svg SYSTEM "file:///C:/Windows/win.ini">',  # not a public SVG DTD
                    '<!DOCTYPE svg PUBLIC "-//EVIL//DTD X//EN" "http://evil.example/x.dtd">'):
        refused(BAD_SVG, clean_svg, (doctype + HEAD + "</svg>").encode())


ADOBE_ENTITIES = {"ns_extend": "http://ns.adobe.com/Extensibility/1.0/", "ns_ai": "http://ns.adobe.com/AdobeIllustrator/10.0/",
                  "ns_graphs": "http://ns.adobe.com/Graphs/1.0/", "ns_vars": "http://ns.adobe.com/Variables/1.0/",
                  "ns_imrep": "http://ns.adobe.com/ImageReplacement/1.0/", "ns_sfw": "http://ns.adobe.com/SaveForWeb/1.0/",
                  "ns_pdf": "http://ns.adobe.com/pdf/1.3/", "ns_x": "adobe:ns:meta/"}


def illustrator_svg(subset: str) -> bytes:
    """The shape of an Illustrator export: namespace entities in the DTD, used in xmlns attributes and in a
    foreignObject switch that holds Illustrator's private data."""
    return ('<?xml version="1.0" encoding="utf-8"?>\n<!-- Generator: Adobe Illustrator 15.0.0, SVG Export Plug-In -->\n'
            '<!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN" "http://www.w3.org/Graphics/SVG/1.1/DTD/svg11.dtd" ['
            f'{subset}\n]>\n'
            '<svg version="1.1" xmlns:x="&ns_extend;" xmlns:i="&ns_ai;" xmlns:graph="&ns_graphs;" '
            f'xmlns="{SVG_NS}" xmlns:xlink="{XLINK_NS}" x="0px" y="0px" width="100px" height="100px" viewBox="0 0 100 100">\n'
            '<switch><foreignObject requiredExtensions="&ns_ai;" x="0" y="0" width="1" height="1">'
            '<i:pgfRef xlink:href="#adobe_illustrator_pgf"/></foreignObject>'
            '<g i:extraneous="self"><rect fill="#123456" width="50" height="50"/></g></switch>\n'
            '<i:pgf id="adobe_illustrator_pgf"><![CDATA[eJzt1MEJADAIA8F/]]></i:pgf>\n</svg>').encode()


def test_illustrator_entity_subset_is_expanded_and_removed():
    subset = "".join(f'\n\t<!ENTITY {name} "{value}">' for name, value in ADOBE_ENTITIES.items())
    data = illustrator_svg(subset)
    assert sniff(data, "logo.svg") == "svg"
    out, notes = clean_svg(data)
    text = out.decode()
    assert "DOCTYPE" not in text and "ENTITY" not in text and "&ns_" not in text
    assert "#123456" in text and "foreignObject" not in text and "pgf" not in text and notes == []


@pytest.mark.parametrize("subset", [
    '<!ENTITY a "lol"><!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;&a;&a;">',  # billion laughs starts with a nested reference
    '<!ENTITY ns_extend "x"><!ENTITY ns_ai "&ns_extend;">',  # a nested reference
    '<!ENTITY % p "x"><!ENTITY ns_extend "y">',  # a parameter entity
    '<!ENTITY ns_extend SYSTEM "file:///C:/Windows/win.ini">',  # an external entity
    '<!ENTITY ns_extend PUBLIC "-//X//EN" "http://evil.example/e">',
    '<!ELEMENT svg ANY><!ENTITY ns_extend "x">',
    '<!ATTLIST svg x CDATA "y"><!ENTITY ns_extend "x">',
    '<!-- a comment --><!ENTITY ns_extend "x">',
    '<!ENTITY ns_extend "x%y">',  # % inside a literal
    '<!ENTITY amp "x">',  # redefining a predefined entity
    "".join(f'<!ENTITY e{i} "x">' for i in range(51)),  # more than 50
    f'<!ENTITY ns_extend "{"x" * 257}">',  # a literal over 256 characters
], ids=["billion-laughs", "nested", "parameter", "system", "public", "element", "attlist", "comment", "percent",
        "predefined", "too-many", "too-long"])
def test_unsafe_entity_subsets_are_refused(subset):
    refused(BAD_SVG, clean_svg, illustrator_svg(subset))


def test_entity_expansion_is_capped():
    """Each &e; (3 characters) becomes 256: 40,000 of them would grow a 120 KB file to 10 MB."""
    doc = (f'<!DOCTYPE svg [<!ENTITY e "{"x" * 256}">]>' + HEAD + "<desc>" + "&e;" * 40_000 + "</desc></svg>").encode()
    refused(BAD_SVG, clean_svg, doc)
    small = (f'<!DOCTYPE svg [<!ENTITY e "{"x" * 256}">]>' + HEAD + "<desc>" + "&e;" * 10 + "</desc></svg>").encode()
    assert clean_svg(small)[0].count(b"x" * 256) == 10


def test_entity_expansion_runs_once_so_a_bare_amp_cannot_chain():
    """&&a;; becomes &b; once a is expanded. Replacing entity by entity expanded that &b; too, uncounted: 1 MB grew to
    307 M characters. Expanded text is never scanned again, so &b; reaches the parser undeclared: BAD_SVG."""
    subset = "<!ENTITY a \"b\"><!ENTITY b '" + '"' * 256 + "'>"
    chained = (f"<!DOCTYPE svg [{subset}]>" + HEAD + "<desc>" + "&&a;;" * 20_000 + "</desc></svg>").encode()
    started = time.perf_counter()
    refused(BAD_SVG, clean_svg, chained)
    assert time.perf_counter() - started < 10, "the chained expansion was built before it was refused"
    subset = "".join(f'<!ENTITY {name} "{value}">' for name, value in ADOBE_ENTITIES.items())
    assert b"#123456" in clean_svg(illustrator_svg(subset))[0]  # the real header still reads


def entity_svg(subset: str, body: str = "<rect/>") -> bytes:
    return (f"<!DOCTYPE svg [{subset}]>" + HEAD + body + "</svg>").encode()


def test_entity_names_are_capped_and_every_reference_is_found():
    """Names are capped at 64 characters (Illustrator's are at most 9). One fixed pattern finds every reference: a
    declared name is expanded, any other is left for the parser, which refuses it."""
    longest = "n" * 64
    assert b"<desc>LONG</desc>" in clean_svg(entity_svg(f'<!ENTITY {longest} "LONG">', f"<desc>&{longest};</desc>"))[0]
    refused(BAD_SVG, clean_svg, entity_svg(f'<!ENTITY {"n" * 65} "x">'))
    odd = {"a.b-c_d": "DOTTED", "tété": "ACCENT", "sup²": "SUPER", "a": "SHORT", "ab": "LONG", "a.b": "DOT"}
    subset = "".join(f'<!ENTITY {name} "{value}">' for name, value in odd.items())
    out, _ = clean_svg(entity_svg(subset, "<desc>" + "|".join(f"&{name};" for name in odd) + "&amp;&#38;</desc>"))
    assert "<desc>DOTTED|ACCENT|SUPER|SHORT|LONG|DOT&amp;&amp;</desc>" in out.decode()
    refused(BAD_SVG, clean_svg, entity_svg(subset, "<desc>&abc;</desc>"))  # undeclared
    refused(BAD_SVG, clean_svg, entity_svg(subset, f"<desc>&{'n' * 65};</desc>"))  # too long to be declared


ENTITY_NAME_CHILD = """
import sys, time
sys.path.insert(0, sys.argv[1])
from pipeline import artwork
head = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10">'
longest = ["p" * 62 + f"{i:02d}" for i in range(50)]
cases = {  # subset, body, expected result
    "two names sharing a 40K prefix": ("".join(f'<!ENTITY {"p" * 40_000}{i} "y">' for i in range(2)), "", "BAD_SVG"),
    "a 100K-character name": (f'<!ENTITY {"n" * 100_000} "y">', "", "BAD_SVG"),
    "two names sharing a 320K prefix (108 s before)": (
        "".join(f'<!ENTITY {"p" * 320_000}{i} "y">' for i in range(2)), "", "BAD_SVG"),
    "50 names of 64 characters, 5 MB of references": (
        "".join(f'<!ENTITY {name} "y">' for name in longest), "".join(f"&{name};" for name in longest) * 1_500,
        "expanded"),
}
for label, (subset, body, expected) in cases.items():
    data = f"<!DOCTYPE svg [{subset}]>{head}<desc>{body}</desc></svg>".encode()
    started = time.perf_counter()
    try:
        out, _ = artwork.clean_svg(data)
        result = "expanded" if b"<desc>" + b"y" * 75_000 + b"</desc>" in out else "accepted, not expanded"
    except artwork.ArtworkError as e:
        result = "BAD_SVG" if str(e) == artwork.BAD_SVG else str(e)
    elapsed = time.perf_counter() - started
    if result != expected:
        sys.exit(f"{label}: {result}; expected {expected}")
    if elapsed > 1:
        sys.exit(f"{label}: took {elapsed:.1f} s; entity names must be capped and matched by one fixed pattern")
"""


def test_long_entity_names_cannot_stall_the_studio():
    """_expand used to compile an alternation of the declared names per file. re compiles names sharing a long prefix
    in quadratic time, in the studio process: 640 KB took 108 s, a 10 MB file about 7 hours. Names are now capped at
    64 characters and found with one fixed pattern. A child process keeps a regression from hanging the suite."""
    try:
        proc = subprocess.run([sys.executable, "-I", "-c", ENTITY_NAME_CHILD, str(ROOT)], capture_output=True, timeout=60)
    except subprocess.TimeoutExpired:
        pytest.fail("long entity names stalled clean_svg for over 60 s: names must be capped and matched by a fixed "
                    "pattern, never compiled from the file")
    assert proc.returncode == 0, proc.stderr.decode()[-500:]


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
    """A 500-step <use> chain: on Windows it overflows resvg's stack (150 steps already did), on macOS resvg stops at
    its own node limit. Either way it runs in a child process, so only that child fails and the answer is BAD_SVG."""
    chain = "".join(f'<g id="u{i}"><use href="#u{i - 1}"/></g>' for i in range(1, 500))
    svg = tmp_path / "chain.svg"
    svg.write_text(HEAD + f'<defs><rect id="u0" width="5" height="5"/>{chain}</defs><use href="#u499"/></svg>',
                   encoding="utf-8")
    refused(BAD_SVG, rasterize_svg, svg)


def test_a_renderer_crash_is_a_plain_refusal(tmp_path, monkeypatch):
    """Whatever kills the render child (a stack overflow, a signal), the parent survives and says BAD_SVG.
    SIGKILL, not os.abort(): an abort makes macOS show a "Python quit unexpectedly" dialog on every run. Windows
    has no SIGKILL, so the child still aborts there."""
    monkeypatch.setattr(artwork, "_RENDER_CHILD", "import os, signal\nsys.stdin.buffer.read()\n"
                        "os.kill(os.getpid(), signal.SIGKILL) if hasattr(signal, 'SIGKILL') else os.abort()\n")
    svg = tmp_path / "dot.svg"
    svg.write_text(f'<svg xmlns="{SVG_NS}" width="10" height="10"><circle cx="5" cy="5" r="3"/></svg>', encoding="utf-8")
    refused(BAD_SVG, rasterize_svg, svg)


KEY_NAMES = ("GEMINI_API_KEY", "CLOUDFLARE_API_TOKEN", "STUDIO_OWNER_ANTHROPIC_API_KEY")


def test_children_never_get_the_keys(tmp_path, monkeypatch):
    for key in KEY_NAMES:
        monkeypatch.setenv(key, "sentinel-not-a-key")
    seen, real_popen = [], subprocess.Popen

    def spy(*args, **kwargs):
        seen.append(kwargs["env"])
        return real_popen(*args, **kwargs)

    monkeypatch.setattr(artwork.subprocess, "Popen", spy)
    svg = tmp_path / "dot.svg"
    svg.write_text(f'<svg xmlns="{SVG_NS}" width="10" height="10"><circle cx="5" cy="5" r="3"/></svg>', encoding="utf-8")
    rgba, _ = rasterize_svg(svg)
    assert rgba.size == (720, 720)
    assert read_pdf(vector_pdf()).vector is True
    assert len(seen) == 2  # the resvg child and the PDF child
    for env in seen:
        assert not set(KEY_NAMES) & set(env) and "sentinel-not-a-key" not in env.values()


TOUCH_OVER_CAP = ("over = (int(sys.argv[1]) + 256) * 1024 * 1024\nblock = bytearray(over)\n"
                  "block[::4096] = b'\\x01' * len(range(0, over, 4096))\nout.write(b'allocated')\nout.flush()\n")


def killed_at_mb(err: bytes) -> int:
    """The supervisor's own report of the footprint it killed the child at (macOS)."""
    found = re.search(rb"memory watch: killed at (\d+) MB", err)
    assert found, err[-300:]
    return int(found.group(1))


def test_child_memory_is_capped():
    """Each child is capped at CHILD_MEMORY_MB: a Windows job object or RLIMIT_AS refuses the allocation (MemoryError),
    and on macOS the supervisor kills it past the cap. The pages are touched, because macOS commits a large zeroed
    buffer only as it is written. Either way the child never finishes and the parent reads it as out of memory."""
    run = artwork._run_child(TOUCH_OVER_CAP, [str(artwork.CHILD_MEMORY_MB)], b"", 60)
    assert bytes(run.out) != b"allocated" and run.returncode != 0 and run.out_of_memory()
    if sys.platform == "darwin":
        assert run.memory_killed and killed_at_mb(run.err) <= artwork.CHILD_MEMORY_MB + 200
    run = artwork._run_child("block = bytearray(64 * 1024 * 1024)\nblock[::4096] = b'\\x01' * (16 * 1024)\n"
                             "out.write(b'fine')\nout.flush()\n", [], b"", 30)
    assert bytes(run.out) == b"fine" and not run.out_of_memory() and not run.memory_killed


@pytest.mark.skipif(sys.platform != "darwin", reason="the memory supervisor runs only on macOS")
def test_macos_cap_holds_while_the_studio_is_busy():
    """The supervisor is its own process: a parent thread holding the GIL (here, sorting millions of floats) can't
    stall its checks, so the child is still stopped near the cap. A watcher thread in the studio let it reach 3 GB."""
    import random
    import threading as _threading
    done = _threading.Event()

    def hog():
        values = [random.random() for _ in range(3_000_000)]
        while not done.is_set():
            sorted(values)

    busy = _threading.Thread(target=hog, daemon=True)
    busy.start()
    try:
        run = artwork._run_child(TOUCH_OVER_CAP.replace("+ 256", "+ 2048"), [str(artwork.CHILD_MEMORY_MB)], b"", 120)
    finally:
        done.set()
        busy.join()
    assert run.memory_killed and killed_at_mb(run.err) <= artwork.CHILD_MEMORY_MB + 200


@pytest.mark.skipif(sys.platform != "darwin", reason="the memory supervisor runs only on macOS")
def test_macos_child_whose_memory_cannot_be_read_never_gets_the_file(monkeypatch, tmp_path):
    """No footprint reading means no cap: the child is killed before the file is written to it, promptly, and the
    parent reports it like a crash (BAD_PDF, BAD_SVG), never as out of memory."""
    monkeypatch.setattr(artwork, "LIBPROC_PATH", str(tmp_path / "no-such-libproc.dylib"))
    started = time.perf_counter()
    run = artwork._run_child("data = sys.stdin.buffer.read()\nout.write(b'got %d' % len(data))\nout.flush()\n",
                             [], b"x" * 1000, 30)
    assert time.perf_counter() - started < 10
    assert run.uncapped and bytes(run.out) == b"" and run.returncode != 0 and not run.out_of_memory()
    assert b"the file was not sent" in run.err
    refused(BAD_PDF, read_pdf, vector_pdf())
    svg = tmp_path / "dot.svg"
    svg.write_text(f'<svg xmlns="{SVG_NS}" width="10" height="10"><circle cx="5" cy="5" r="3"/></svg>', encoding="utf-8")
    refused(BAD_SVG, rasterize_svg, svg)


@pytest.mark.skipif(sys.platform != "darwin", reason="the memory supervisor runs only on macOS")
def test_macos_supervisor_failure_mid_run_stops_the_child(monkeypatch):
    """Anything going wrong in the supervisor after the first reading (here a poll interval it can't sleep) kills the
    child: the run is a crash, never accepted, and it ends promptly instead of waiting for the child."""
    monkeypatch.setattr(artwork, "MEMORY_POLL_S", float("nan"))
    started = time.perf_counter()
    run = artwork._run_child("import time\nsys.stdin.buffer.read()\ntime.sleep(5)\nout.write(b'done')\nout.flush()\n",
                             [], b"file", 30)
    assert time.perf_counter() - started < 4
    assert run.uncapped and b"done" not in bytes(run.out) and run.returncode != 0 and not run.out_of_memory()


@pytest.mark.skipif(sys.platform == "win32", reason="checks the pid with a POSIX signal 0")
@pytest.mark.parametrize("ending", ["timeout", "overflow"])
def test_no_child_outlives_a_timeout_or_an_overflow(ending, monkeypatch, tmp_path):
    """The parent's kill takes the whole group: on macOS the supervisor and its child, never only the supervisor."""
    import os
    pid_file = tmp_path / "pid"
    code = ("import os, time\nopen(sys.argv[1], 'w').write(str(os.getpid()))\nsys.stdin.buffer.read()\n"
            "out.write(b'x' * 100)\nout.flush()\ntime.sleep(30)\n")
    started = time.perf_counter()
    if ending == "timeout":
        with pytest.raises(subprocess.TimeoutExpired):
            artwork._run_child(code, [str(pid_file)], b"", 3)
    else:
        monkeypatch.setattr(artwork, "_reply_cap", lambda: 10)
        run = artwork._run_child(code, [str(pid_file)], b"", 30)
        assert run.overflow
    # a surviving child would hold the reply pipes open for its 30 s sleep, so the call itself would take that long
    assert time.perf_counter() - started < 8
    pid = int(pid_file.read_text())
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        time.sleep(0.05)
    pytest.fail(f"child {pid} still running after the parent's kill")


def test_the_child_itself_gets_no_keys(monkeypatch):
    """The child's own environment, not just what the parent passed on: on macOS the child inherits the supervisor's,
    which is the same filtered set."""
    for name in KEY_NAMES + ("STUDIO_OWNER_CLAUDE_OAUTH_TOKEN",):
        monkeypatch.setenv(name, "sentinel-not-a-key")
    run = artwork._run_child("import json, os\nout.write(json.dumps(dict(os.environ)).encode())\nout.flush()\n",
                             [], b"", 30)
    import json
    env = json.loads(bytes(run.out))
    assert not set(KEY_NAMES) & set(env) and "sentinel-not-a-key" not in env.values()
    assert not any(k.startswith("STUDIO_") for k in env)


@pytest.mark.skipif(sys.platform != "darwin", reason="libproc is macOS")
def test_macos_footprint_reads_a_real_process(tmp_path):
    import os
    from pipeline import _supervise
    lib = _supervise.load(artwork.LIBPROC_PATH)
    assert lib is not None and _supervise.footprint(os.getpid(), lib) > 0
    assert _supervise.footprint(2 ** 22 + 12345, lib) is None  # no such process
    assert _supervise.load(str(tmp_path / "none.dylib")) is None


@pytest.mark.skipif(sys.platform != "darwin", reason="the memory supervisor runs only on macOS")
def test_macos_supervisor_has_its_own_deadline(tmp_path):
    """If the studio dies mid-run nobody enforces its timeout, so the supervisor stops the child at its own deadline
    (the timeout plus SUPERVISOR_GRACE_S; here a negative timeout leaves one second)."""
    marker = tmp_path / "done"
    code = "import time\nsys.stdin.buffer.read()\ntime.sleep(20)\nopen(sys.argv[1], 'w').write('done')\n"
    cmd = artwork._child_command(code, [str(marker)], 1 - artwork.SUPERVISOR_GRACE_S)
    started = time.perf_counter()
    proc = subprocess.run(cmd, input=b"", capture_output=True, timeout=30)
    from pipeline import _supervise
    assert proc.returncode == _supervise.UNWATCHABLE and time.perf_counter() - started < 6 and not marker.exists()


@pytest.mark.skipif(sys.platform != "darwin", reason="the memory supervisor runs only on macOS")
def test_macos_supervisor_starts_nothing_without_its_parent(tmp_path):
    """Started by anyone but the studio that asked (here the parent pid is wrong), it starts no child at all."""
    import os
    marker = tmp_path / "ran"
    cmd = artwork._child_command("open(sys.argv[1], 'w').write('ran')\n", [str(marker)], 10)
    parent_at = cmd.index(str(os.getpid()))
    cmd[parent_at] = "1"
    proc = subprocess.run(cmd, input=b"", capture_output=True, timeout=30)
    from pipeline import _supervise
    assert proc.returncode == _supervise.UNWATCHABLE and b"parent gone before start" in proc.stderr
    assert not marker.exists()


def test_child_exit_codes_pass_through():
    """A child's own exit code reaches the parent unchanged (on macOS through the supervisor)."""
    run = artwork._run_child("sys.exit(3)\n", [], b"", 30)
    assert run.returncode == 3 and not run.memory_killed and not run.uncapped


def test_filter_bomb_svg_hits_the_cap_not_the_machine(tmp_path):
    """Four nested blur filters over a huge region: under 1 KB, and it drove the render child past 2.9 GB."""
    svg = tmp_path / "filters.svg"
    svg.write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 400"><filter id="b" x="-100000%" '
                   'y="-100000%" width="200000%" height="200000%"><feGaussianBlur stdDeviation="1"/></filter>'
                   + '<g filter="url(#b)">' * 4 + '<rect width="100" height="400" fill="red"/>' + "</g>" * 4 + "</svg>",
                   encoding="utf-8")
    refused(TOO_MANY_PIXELS, rasterize_svg, svg)


PDF_CHILD_IMPORTS = """
import sys
sys.path.insert(0, sys.argv[1])
import pipeline._pdf_child
print(sorted(name for name in ("cv2", "numpy") if name in sys.modules))
"""


def test_pdf_child_imports_neither_cv2_nor_numpy():
    """numpy alone commits about 390 MB on Windows; the PDF child needs neither it nor cv2."""
    proc = subprocess.run([sys.executable, "-I", "-c", PDF_CHILD_IMPORTS, str(ROOT)], capture_output=True, text=True,
                          timeout=60)
    assert proc.stdout.strip() == "[]", proc.stderr[-500:]


def test_render_canvas_is_bounded(tmp_path):
    """resvg fits the art in 1200 x 4800: a sliver-thin viewBox (or nested opacity layers on it) can't ask for a huge
    canvas. Wide and ordinary art stays exactly 1200 wide. (Each rect fills half its canvas, so the corners disagree
    and nothing is taken for a background.)"""
    tall = tmp_path / "tall.svg"
    tall.write_text(f'<svg xmlns="{SVG_NS}" viewBox="0 0 1 100"><rect width="1" height="50"/></svg>', encoding="utf-8")
    assert rasterize_svg(tall)[0].size == (48, 2400)  # canvas 48 x 4800 (it was 333 x 33,333)
    wide = tmp_path / "wide.svg"
    wide.write_text(f'<svg xmlns="{SVG_NS}" viewBox="0 0 100 1"><rect width="50" height="1"/></svg>', encoding="utf-8")
    assert rasterize_svg(wide)[0].size == (600, 12)  # canvas 1200 x 12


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

def vector_pdf() -> bytes:
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=300)
    page.draw_rect(pymupdf.Rect(50, 60, 200, 160), color=None, fill=(0.8, 0.1, 0.1))
    page.insert_text((60, 220), "ACME", fontsize=30)
    return doc.tobytes()


def test_vector_pdf_converts_to_svg():
    art = read_pdf(vector_pdf())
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
    assert art.warnings == []  # a scan is plainly a picture; EMBEDDED_PICTURE is for pictures mixed into a page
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
    monkeypatch.setattr(artwork, "MAX_PIXELS", 200 * 100 - 1)  # the child gets the limit from the parent
    refused(TOO_MANY_PIXELS, read_pdf, doc.tobytes())


def fill_bomb(rect: bytes, ops: int = 20_000) -> bytes:
    """A 1.5 KB PDF whose content stream repeats one filled rectangle `ops` times."""
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=600)
    page.draw_rect(pymupdf.Rect(10, 10, 20, 20), color=None, fill=(0, 0, 0))
    doc.update_stream(page.get_contents()[0], b"0 0 0 rg\n" + (rect + b" re f\n") * ops, compress=True)
    return doc.tobytes(garbage=0)


def test_pdf_that_takes_too_long_is_refused(monkeypatch):
    """20,000 full-page fills: 65 s for MuPDF to draw the preview, in a process the studio can't interrupt. It runs in a
    child with a timeout, so the studio gets a plain refusal instead of freezing."""
    monkeypatch.setattr(artwork, "PDF_TIMEOUT_S", 3)
    started = time.perf_counter()
    refused(PDF_SLOW, read_pdf, fill_bomb(b"0 0 600 600"))
    assert time.perf_counter() - started < 20


def test_pdf_preview_zoom_is_bounded():
    """A tiny crop no longer means a huge zoom (it was 230x here and took 60 s): at most MAX_RENDER_ZOOM."""
    art = read_pdf(fill_bomb(b"10 10 5 5"))
    assert art.vector is True
    preview = Image.open(io.BytesIO(art.page_png))
    assert max(preview.size) <= artwork.MAX_RENDER_ZOOM * 11  # a 10.4 pt crop


def test_pdf_child_failures_are_plain_errors(monkeypatch):
    monkeypatch.setattr(artwork, "_PDF_CHILD", "import os; os._exit(3)")
    refused(BAD_PDF, read_pdf, vector_pdf())
    # on the reply channel itself (the prelude sends sys.stdout to stderr), so the error whitelist is what decides
    monkeypatch.setattr(artwork, "_PDF_CHILD", "out.write(b'{\"error\": \"<b>not ours</b>\"}\\n')\nout.flush()\n")
    refused(BAD_PDF, read_pdf, vector_pdf())  # only our own messages reach the page
    monkeypatch.setattr(artwork, "_PDF_CHILD", "out.write(b'garbage')\nout.flush()\n")
    refused(BAD_PDF, read_pdf, vector_pdf())


@pytest.mark.skipif(sys.platform != "win32", reason="the job object is Windows-only; elsewhere the cap is best-effort")
def test_child_without_its_memory_cap_never_runs(monkeypatch, tmp_path):
    """If the job object can't be applied, the child exits before reading anything: the plain crash error."""
    broken = artwork._CHILD_PRELUDE.replace("_k32.AssignProcessToJobObject(_job, _k32.GetCurrentProcess())", "False")
    assert broken != artwork._CHILD_PRELUDE
    monkeypatch.setattr(artwork, "_CHILD_PRELUDE", broken)
    refused(BAD_PDF, read_pdf, vector_pdf())
    svg = tmp_path / "dot.svg"
    svg.write_text(f'<svg xmlns="{SVG_NS}" width="10" height="10"><circle cx="5" cy="5" r="3"/></svg>', encoding="utf-8")
    refused(BAD_SVG, rasterize_svg, svg)


def picture_with_mask(img_size: tuple[int, int], mask_size: tuple[int, int], mask: bytes) -> bytes:
    """A PDF whose only image has its soft mask replaced by `mask` at `mask_size`."""
    doc = pymupdf.open()
    page = doc.new_page(width=200, height=200)
    page.insert_image(pymupdf.Rect(20, 20, 180, 180), stream=encoded(Image.new("RGBA", img_size, (90, 31, 43, 200))))
    smask = page.get_images(full=True)[0][1]
    doc.update_stream(smask, mask, compress=True)
    doc.xref_set_key(smask, "Width", str(mask_size[0]))
    doc.xref_set_key(smask, "Height", str(mask_size[1]))
    doc.xref_set_key(smask, "DecodeParms", "null")
    return doc.tobytes(garbage=0)


def test_pdf_pixel_total_counts_masks_and_every_image(monkeypatch):
    monkeypatch.setattr(artwork, "MAX_PIXELS", 10_000)
    # a 10x10 picture (100 px) whose soft mask is 200x200 (40,000 px): the mask is what MuPDF would decode
    refused(TOO_MANY_PIXELS, read_pdf, picture_with_mask((10, 10), (200, 200), b"\xff" * 200 * 200))
    # 30 images of 40x40: each 1,600 px is under the 10,000 limit, together 48,000 px are over it
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=600)
    for i in range(30):
        x, y = (i % 10) * 50, (i // 10) * 50
        page.insert_image(pymupdf.Rect(x, y, x + 40, y + 40), stream=encoded(Image.new("L", (40, 40), i * 8)))
    refused(TOO_MANY_PIXELS, read_pdf, doc.tobytes())


def test_pdf_soft_mask_of_another_size_is_resampled():
    mask = Image.new("L", (50, 40), 0)
    ImageDraw.Draw(mask).rectangle((25, 0, 49, 39), fill=255)  # left half clear, right half solid
    art = read_pdf(picture_with_mask((100, 80), (50, 40), mask.tobytes()))
    picture = Image.open(io.BytesIO(art.raster))
    assert art.vector is False and picture.size == (100, 80) and picture.mode == "RGBA"
    alpha = np.asarray(picture)[..., 3]
    assert alpha[40, 10] == 0 and alpha[40, 90] == 255


def picture_pdfs() -> dict[str, bytes]:
    logo = Image.new("RGB", (300, 150), "white")
    ImageDraw.Draw(logo).ellipse((20, 10, 280, 140), fill="#5A1F2B")
    on_white = pymupdf.open()
    page = on_white.new_page(width=612, height=792)
    page.draw_rect(page.rect, color=None, fill=(1, 1, 1))  # the white page background Canva and Word exports draw
    page.insert_image(pymupdf.Rect(206, 321, 406, 421), stream=encoded(logo))
    mixed = pymupdf.open()
    page = mixed.new_page(width=600, height=500)
    page.draw_rect(pymupdf.Rect(50, 50, 550, 450), color=None, fill=(0.1, 0.2, 0.6))
    page.insert_image(pymupdf.Rect(60, 60, 110, 110), stream=encoded(Image.new("RGB", (40, 40), "yellow")))
    inline = pymupdf.open()  # an inline image: get_images doesn't list it, get_svg_image embeds it
    page = inline.new_page(width=200, height=200)
    page.draw_rect(pymupdf.Rect(10, 10, 190, 190), color=(0, 0, 0), width=2)
    contents = page.get_contents()[0]
    inline.update_stream(contents, inline.xref_stream(contents)
                         + b"\nq 100 0 0 100 50 50 cm BI /W 2 /H 2 /CS /G /BPC 8 ID \x00\xff\xff\x00 EI Q\n")
    return {"picture on a white page": on_white.tobytes(), "vector with a small picture": mixed.tobytes(),
            "inline picture": inline.tobytes()}


@pytest.mark.parametrize("name", ["picture on a white page", "vector with a small picture", "inline picture"])
def test_pdf_with_any_picture_is_raster_artwork(name):
    art = read_pdf(picture_pdfs()[name])
    assert art.vector is False and art.svg is None
    assert EMBEDDED_PICTURE in art.warnings
    render = Image.open(io.BytesIO(art.raster))
    assert max(render.size) == pytest.approx(2400, abs=1)  # the cropped page, not one image out of it


def jpx_pdf(jpx: bytes, claimed: tuple[int, int]) -> bytes:
    """A full-page JPX picture whose image dictionary claims `claimed` as its size."""
    doc = pymupdf.open()
    page = doc.new_page(width=200, height=200)
    page.insert_image(page.rect, stream=encoded(Image.new("RGB", (10, 10), "red")))
    xref = page.get_images(full=True)[0][0]
    doc.update_stream(xref, jpx, compress=False)
    for key, value in (("Filter", "/JPXDecode"), ("DecodeParms", "null"), ("SMask", "null"),
                       ("Width", str(claimed[0])), ("Height", str(claimed[1]))):
        doc.xref_set_key(xref, key, value)
    return doc.tobytes(garbage=0)


def jpx(size: tuple[int, int], jp2: bool) -> bytes:
    img = Image.new("RGB", size, (90, 31, 43))
    ImageDraw.Draw(img).ellipse((size[0] // 4, size[1] // 4, size[0] * 3 // 4, size[1] * 3 // 4), fill="white")
    buf = io.BytesIO()
    img.save(buf, "JPEG2000", no_jp2=not jp2)
    return buf.getvalue()


@pytest.mark.parametrize("jp2", [False, True], ids=["j2k-codestream", "jp2-file"])
def test_jpx_size_comes_from_its_codestream(monkeypatch, jp2):
    """MuPDF decodes JPX at the size its codestream gives: a dictionary saying 10x10 over a 1000x1000 codestream
    returned a 10000x10000 raster before (the child peaked at 1.04 GB)."""
    monkeypatch.setattr(artwork, "MAX_PIXELS", 10_000)
    refused(TOO_MANY_PIXELS, read_pdf, jpx_pdf(jpx((1000, 1000), jp2), (10, 10)))
    monkeypatch.undo()
    art = read_pdf(jpx_pdf(jpx((200, 100), jp2), (200, 100)))  # an honest JPX still reads, as a scan
    assert art.vector is False and Image.open(io.BytesIO(art.raster)).size == (200, 100)


def test_jpx_without_a_readable_size_is_refused():
    refused(BAD_PDF, read_pdf, jpx_pdf(b"\x00\x00\x00\x0cjP  \r\n\x87\nnot a codestream", (10, 10)))


@pytest.mark.parametrize("form", ["{0} 0 R", "[{0} 0 R]"], ids=["indirect", "array-of-indirect"])
def test_jpx_behind_an_indirect_filter_is_still_sized(monkeypatch, form):
    data = jpx_pdf(jpx((1000, 1000), True), (10, 10))
    doc = pymupdf.open(stream=data)
    xref = doc[0].get_images(full=True)[0][0]
    name = doc.get_new_xref()
    doc.update_object(name, "/JPXDecode")
    doc.xref_set_key(xref, "Filter", form.format(name))
    from pipeline import _pdf_child
    assert _pdf_child._jpx_pixels(doc, xref) == 1_000_000  # sized from the codestream, before MuPDF decodes it
    monkeypatch.setattr(artwork, "MAX_PIXELS", 10_000)
    refused(TOO_MANY_PIXELS, read_pdf, doc.tobytes(garbage=0))


def test_jpx_soft_mask_is_sized_from_its_codestream(monkeypatch):
    """A 10x10 picture whose soft mask says 10x10 but is a 1000x1000 JPX codestream."""
    buf = io.BytesIO()
    Image.new("L", (1000, 1000), 200).save(buf, "JPEG2000")
    doc = pymupdf.open()
    page = doc.new_page(width=200, height=200)
    page.insert_image(pymupdf.Rect(20, 20, 180, 180), stream=encoded(Image.new("RGBA", (10, 10), (90, 31, 43, 200))))
    smask = page.get_images(full=True)[0][1]
    doc.update_stream(smask, buf.getvalue(), compress=False)
    for key, value in (("Filter", "/JPXDecode"), ("DecodeParms", "null"), ("Width", "10"), ("Height", "10")):
        doc.xref_set_key(smask, key, value)
    monkeypatch.setattr(artwork, "MAX_PIXELS", 10_000)
    refused(TOO_MANY_PIXELS, read_pdf, doc.tobytes(garbage=0))


def filter_fanout_pdf(fanout: int) -> bytes:
    """A 10x10 picture whose /Filter is a reference to an array of `fanout` references, each to an array of `fanout`
    references to /X: fanout squared lookups for a walk that follows them all."""
    raw = bytes(100)
    content = b"q 200 0 0 200 0 0 cm /Im0 Do Q"
    return b"".join([
        b"%PDF-1.7\n1 0 obj <</Type/Catalog/Pages 2 0 R>> endobj\n2 0 obj <</Type/Pages/Kids[3 0 R]/Count 1>> endobj\n",
        b"3 0 obj <</Type/Page/Parent 2 0 R/MediaBox[0 0 200 200]/Resources<</XObject<</Im0 4 0 R>>>>/Contents 5 0 R>>"
        b" endobj\n",
        b"4 0 obj <</Type/XObject/Subtype/Image/Width 10/Height 10/ColorSpace/DeviceGray/BitsPerComponent 8/Filter 6 0 R"
        + f"/Length {len(raw)}>>stream\n".encode() + raw + b"\nendstream endobj\n",
        f"5 0 obj <</Length {len(content)}>>stream\n".encode() + content + b"\nendstream endobj\n",
        b"6 0 obj [" + b"7 0 R " * fanout + b"] endobj\n",
        b"7 0 obj [" + b"8 0 R " * fanout + b"] endobj\n",
        b"8 0 obj /X endobj\ntrailer <</Root 1 0 R/Size 9>>\n%%EOF\n",
    ])


def test_filter_references_are_bounded(monkeypatch):
    """Two levels of 1,000 references in /Filter: following them all ran for the whole timeout (PDF_SLOW). A real
    chain names about four filters, so past 8 names and references in all the PDF is refused, at once."""
    from pipeline import _pdf_child
    monkeypatch.setattr(artwork, "PDF_TIMEOUT_S", 10)
    refused(BAD_PDF, read_pdf, filter_fanout_pdf(1_000))
    eight = "[" + " ".join(f"/F{i}" for i in range(8)) + "]"
    assert _pdf_child._filters(None, eight) == [f"F{i}" for i in range(8)]
    refused(BAD_PDF, _pdf_child._filters, None, eight.replace("]", " /F8]"))
    doc = pymupdf.open(stream=filter_fanout_pdf(1))  # 3 references and 1 name, three levels deep: within the bound
    assert _pdf_child._filters(doc, "6 0 R") == ["X"]
    doc = pymupdf.open(stream=filter_fanout_pdf(2))  # 1 + 2 + 4 references and 4 names
    refused(BAD_PDF, _pdf_child._filters, doc, "6 0 R")
    # a long run of digits in the value (here a string) no longer makes the token scan backtrack: 20,000 took 2 s
    digits = filter_fanout_pdf(1).replace(b"/Filter 6 0 R", b"/Filter [(" + b"1" * 1_000_000 + b")]")
    try:
        read_pdf(digits)  # MuPDF ignores the bogus filter; what matters is that the timeout is not reached
    except ArtworkError as e:
        assert str(e) != PDF_SLOW


def test_mupdf_overly_large_image_is_too_many_pixels():
    """MuPDF's own size refusal (a 25000^2 RGB inline picture raises it) is the pixel limit, not a damaged file."""
    from pipeline import _pdf_child
    assert _pdf_child._out_of_memory(RuntimeError("code=5: Overly large image"))
    assert not _pdf_child._out_of_memory(RuntimeError("code=2: syntax error in content stream"))


def huge_inline_picture() -> bytes:
    """A 2 KB PDF: a 25000 x 25000 (625 MP) grey inline picture, flate inside a flate content stream."""
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=600)
    page.draw_rect(pymupdf.Rect(10, 10, 590, 590), color=(0, 0, 0), width=2)
    squeeze, row_block, parts = zlib.compressobj(9), b"\x80" * (25_000 * 1_000), []
    for _ in range(25):
        parts.append(squeeze.compress(row_block))
    parts.append(squeeze.flush())
    contents = page.get_contents()[0]
    doc.update_stream(contents, doc.xref_stream(contents) + b"\nq 500 0 0 500 50 50 cm BI /W 25000 /H 25000 /CS /G "
                      b"/BPC 8 /F /Fl ID " + b"".join(parts) + b"\nEI Q\n", compress=True)
    return doc.tobytes(garbage=0)


def test_huge_inline_picture_is_refused_under_the_cap():
    """Inline pictures aren't listed by get_images; MuPDF loads them when it first reads the page (inside the
    child's memory cap), and the pixel total then refuses this one before anything else runs."""
    data = huge_inline_picture()
    assert len(data) < 4096
    refused(TOO_MANY_PIXELS, read_pdf, data)


def shading_beside_a_square() -> bytes:
    doc = pymupdf.open()
    page = doc.new_page(width=300, height=300)
    page.draw_rect(pymupdf.Rect(10, 10, 100, 100), color=None, fill=(0, 0, 0))
    shading = doc.get_new_xref()
    doc.update_object(shading, "<< /ShadingType 2 /ColorSpace /DeviceRGB /Coords [0 0 300 0] /Function "
                               "<< /FunctionType 2 /Domain [0 1] /C0 [1 0 0] /C1 [0 0 1] /N 1 >> >>")
    kind, value = doc.xref_get_key(page.xref, "Resources")
    doc.xref_set_key(int(value.split()[0]), "Shading", f"<< /S0 {shading} 0 R >>")
    contents = page.get_contents()[0]
    doc.update_stream(contents, doc.xref_stream(contents) + b"\nq 150 150 100 100 re W n /S0 sh Q\n")
    return doc.tobytes()


def test_gradient_beside_art_is_kept_in_the_area_and_preview():
    """The content area comes from MuPDF's bbox log, so a raw shading counts: it was cropped away before, with
    vector=True. A gradient is a picture inside the file, so the page is raster artwork."""
    art = read_pdf(shading_beside_a_square())
    assert art.vector is False and EMBEDDED_PICTURE in art.warnings
    preview = Image.open(io.BytesIO(art.page_png)).convert("RGB")
    sx, sy = preview.width / 300, preview.height / 300  # the area is the whole page: the log doesn't clip a shading
    r, g, b = preview.getpixel((int(200 * sx), int(100 * sy)))  # inside the gradient (page y is top-down)
    assert r + b > 2 * g + 100, (r, g, b)
    assert preview.getpixel((int(50 * sx), int(50 * sy))) == (0, 0, 0)  # the square


def test_inline_picture_alone_is_raster_artwork():
    doc = pymupdf.open()
    page = doc.new_page(width=200, height=200)
    page.draw_rect(pymupdf.Rect(0, 0, 1, 1), color=None, fill=None)  # an empty path, so the page has a content stream
    contents = page.get_contents()[0]
    doc.update_stream(contents, b"q 100 0 0 100 50 50 cm BI /W 2 /H 2 /CS /G /BPC 8 ID \x00\xff\xff\x00 EI Q\n")
    art = read_pdf(doc.tobytes())  # it read as NO_ART before
    assert art.vector is False and art.raster is not None and EMBEDDED_PICTURE in art.warnings


def test_child_reply_is_capped(monkeypatch):
    monkeypatch.setattr(artwork, "REPLY_SLACK_BYTES", 8192 - 4 * artwork.MAX_PIXELS)  # a reply cap of 8 KB
    refused(TOO_MANY_PIXELS, read_pdf, vector_pdf())  # the child sees its preview won't fit and says so
    monkeypatch.setattr(artwork, "_PDF_CHILD", "out.write(b'x' * 100_000)\nout.flush()\n")
    refused(TOO_MANY_PIXELS, read_pdf, vector_pdf())  # the parent stops reading past the cap


def sized_reply_child(total: int) -> str:
    """Child code whose reply (a header, then one 10x10 PNG header padded with zeros) is exactly `total` bytes."""
    png = PNG_MAGIC + b"\x00\x00\x00\rIHDR" + (10).to_bytes(4, "big") * 2 + b"\x08\x02\x00\x00\x00"
    size = total
    for _ in range(3):  # the header's length depends on the digits of the size it states
        head = b'{"pages": 1, "vector": false, "warnings": [], "sizes": [-1, -1, %d]}\n' % size
        size = total - len(head)
    return (f"import base64\nhead = base64.b64decode('{base64.b64encode(head).decode()}')\n"
            f"png = base64.b64decode('{base64.b64encode(png).decode()}')\n"
            f"out.write(head + png + bytes({size - len(png)}))\nout.flush()\n")


def test_reply_cap_follows_the_pixel_limit(monkeypatch):
    """An honest photo scan's PNG can pass 64 MB (a 33.7 MP photo made 73.6 MB), so the cap is sized from MAX_PIXELS:
    four bytes a pixel plus 16 MiB for the preview and the header."""
    assert artwork._reply_cap() == 4 * artwork.MAX_PIXELS + 16 * 1024 * 1024
    monkeypatch.setattr(artwork, "MAX_PIXELS", 1000)
    cap = artwork._reply_cap()
    assert cap == 4000 + 16 * 1024 * 1024
    monkeypatch.setattr(artwork, "_PDF_CHILD", sized_reply_child(cap))
    assert len(read_pdf(vector_pdf()).page_png) > 16 * 1024 * 1024  # just under the cap: read
    monkeypatch.setattr(artwork, "_PDF_CHILD", sized_reply_child(cap + 1))
    refused(TOO_MANY_PIXELS, read_pdf, vector_pdf())  # one byte over: refused


def test_reply_png_sizes_are_checked(monkeypatch):
    """Defence in depth: the parent reads each PNG's IHDR and refuses one over MAX_PIXELS, whatever the child said."""
    huge = PNG_MAGIC + b"\x00\x00\x00\rIHDR" + (100_000).to_bytes(4, "big") * 2 + b"\x08\x02\x00\x00\x00"
    reply = (b'{"pages": 1, "vector": false, "warnings": [], "sizes": [-1, %d, %d]}\n' % (len(huge), len(huge))
             + huge + huge)
    monkeypatch.setattr(artwork, "_PDF_CHILD", f"import base64\nout.write(base64.b64decode('{base64.b64encode(reply).decode()}'))"
                                               "\nout.flush()\n")
    refused(TOO_MANY_PIXELS, read_pdf, vector_pdf())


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


def test_pillow_bomb_warning_is_silenced():
    """Our own MAX_PIXELS decides; Pillow's DecompressionBombWarning (over 89.5 MP) is noise in the logs."""
    data = encoded(Image.new("1", (9600, 9600)))  # 92 MP
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        refused(TOO_MANY_PIXELS, clean_raster, data)
    assert not [w for w in caught if issubclass(w.category, Image.DecompressionBombWarning)]


def two_inks(width: int, height: int) -> Image.Image:
    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.rectangle((0, 0, width * 7 // 10 - 1, height - 1), fill="#EDE6D6")
    draw.rectangle((width * 7 // 10, 0, width - 1, height - 1), fill="#5A1F2B")
    return img


def traced_peak(fn, *args):
    """fn's result and the peak numpy/Python memory it allocated (tracemalloc sees numpy arrays, not Pillow's)."""
    tracemalloc.start()
    try:
        result = fn(*args)
        return result, tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


def test_ink_profile_of_a_large_image_is_bounded():
    """Colours and tone come from a <= 1.5 MP sample in float32: same answer, a fraction of the memory (the full-size
    float64 pass peaked at 1.34 GB for 10 MP)."""
    small = two_inks(500, 400)
    big = small.resize((5000, 4000), Image.Resampling.NEAREST)  # 20 MP, the same inks
    (colours, tone), peak = traced_peak(ink_profile, big)
    assert (colours, tone) == ink_profile(small) == (["#EDE6D6", "#5A1F2B"], "dark")
    assert (ink_colours(big), garment_tone(big)) == (colours, tone)
    assert peak < 150e6, f"ink_profile allocated {peak / 1e6:.0f} MB for 20 MP"


def test_remove_background_memory_is_bounded():
    big = navy_disc(400).resize((5000, 4000), Image.Resampling.NEAREST).convert("RGBA")  # opaque, 20 MP
    cleared, peak = traced_peak(remove_background, big)
    alpha = cleared.getchannel("A")
    assert alpha.getpixel((0, 0)) == 0 and alpha.getpixel((2500, 2000)) == 255
    assert peak < 300e6, f"remove_background allocated {peak / 1e6:.0f} MB for 20 MP"


def test_memory_error_is_a_plain_refusal(monkeypatch):
    def out_of_memory(*_args, **_kwargs):
        raise MemoryError

    monkeypatch.setattr(artwork, "_lab32", out_of_memory)
    refused(TOO_MANY_PIXELS, ink_profile, two_inks(50, 40))
    monkeypatch.setattr(artwork, "remove_background", out_of_memory)
    refused(TOO_MANY_PIXELS, clean_raster, encoded(navy_disc()))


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
